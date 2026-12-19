"""Development-only username/password sessions for TITAN AI 5.0."""

import hashlib
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

import db


router = APIRouter(prefix="/api/v5/auth", tags=["v5-auth"])
_hasher = PasswordHasher()
_dummy_hash = _hasher.hash(secrets.token_urlsafe(32))
_USERNAME = re.compile(r"^[A-Za-z0-9_]{3,32}$")
SESSION_TTL = timedelta(days=7)
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_MAX_FAILURES = 10  # maximum attempts per username and source IP
LOGIN_MAX_IP_ATTEMPTS = 50
REGISTER_WINDOW_SECONDS = 60 * 60
REGISTER_MAX_REQUESTS = 5


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value):
        if not _USERNAME.fullmatch(value):
            raise ValueError("username must use 3-32 ASCII letters, digits, or underscores")
        return value


class RegisterRequest(Credentials):
    pass


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def validate_username(cls, value):
        if not _USERNAME.fullmatch(value):
            raise ValueError("invalid username")
        return value


def _now():
    return datetime.now(timezone.utc)


def _iso(value):
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _bucket_key(scope: str, value: str) -> str:
    return hashlib.sha256(f"{scope}\0{value}".encode("utf-8")).hexdigest()


def _request_ip(request: Request) -> str:
    # Do not trust forwarded headers; deployments behind proxies must configure
    # trusted proxy handling before enabling public authentication.
    return request.client.host if request.client else "unknown"


def _consume_registration_limit(request: Request):
    now = int(time.time())
    key = _bucket_key("register", _request_ip(request))
    limited = False
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM auth_rate_limits WHERE window_started_at < ? AND blocked_until <= ?",
            (now - REGISTER_WINDOW_SECONDS, now),
        )
        row = connection.execute(
            "SELECT window_started_at,attempts,blocked_until FROM auth_rate_limits WHERE bucket_key=?",
            (key,),
        ).fetchone()
        if row and row[2] > now:
            limited = True
        else:
            if not row or now - row[0] >= REGISTER_WINDOW_SECONDS:
                started, attempts = now, 1
            else:
                started, attempts = row[0], row[1] + 1
            blocked_until = now + REGISTER_WINDOW_SECONDS if attempts > REGISTER_MAX_REQUESTS else 0
            connection.execute(
                """INSERT INTO auth_rate_limits(bucket_key,window_started_at,attempts,blocked_until)
                   VALUES(?,?,?,?) ON CONFLICT(bucket_key) DO UPDATE SET
                   window_started_at=excluded.window_started_at, attempts=excluded.attempts,
                   blocked_until=excluded.blocked_until""",
                (key, started, attempts, blocked_until),
            )
            limited = bool(blocked_until)
    if limited:
        raise HTTPException(429, "요청이 너무 많습니다. 잠시 후 다시 시도해 주세요.")


def _login_bucket(request: Request, username: str) -> str:
    return _bucket_key("login", f"{_request_ip(request)}\0{username.casefold()}")


def _consume_login_attempt(request: Request, username: str):
    """Atomically limit both one username and all names from a source IP."""
    now = int(time.time())
    user_key = _login_bucket(request, username)
    ip_key = _bucket_key("login-ip", _request_ip(request))
    limits = ((user_key, LOGIN_MAX_FAILURES), (ip_key, LOGIN_MAX_IP_ATTEMPTS))
    limited = False
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            "DELETE FROM auth_rate_limits WHERE window_started_at < ? AND blocked_until <= ?",
            (now - REGISTER_WINDOW_SECONDS, now),
        )
        rows = {
            key: connection.execute(
                "SELECT window_started_at,attempts,blocked_until FROM auth_rate_limits WHERE bucket_key=?",
                (key,),
            ).fetchone()
            for key, _ in limits
        }
        if any(row and row[2] > now for row in rows.values()):
            limited = True
        else:
            for key, maximum in limits:
                row = rows[key]
                if not row or now - row[0] >= LOGIN_WINDOW_SECONDS:
                    started, attempts = now, 1
                else:
                    started, attempts = row[0], row[1] + 1
                blocked_until = now + LOGIN_WINDOW_SECONDS if attempts >= maximum else 0
                connection.execute(
                    """INSERT INTO auth_rate_limits(bucket_key,window_started_at,attempts,blocked_until)
                       VALUES(?,?,?,?) ON CONFLICT(bucket_key) DO UPDATE SET
                       window_started_at=excluded.window_started_at, attempts=excluded.attempts,
                       blocked_until=excluded.blocked_until""",
                    (key, started, attempts, blocked_until),
                )
    if limited:
        raise HTTPException(429, "로그인 시도가 제한되었습니다. 잠시 후 다시 시도해 주세요.")


def _clear_login_attempts(request: Request, username: str):
    with db.connect_db() as connection:
        connection.execute("DELETE FROM auth_rate_limits WHERE bucket_key=?",
                           (_login_bucket(request, username),))


def _public_user(connection, user_id: str):
    row = connection.execute(
        """SELECT u.id,u.username,u.created_at,e.plan,e.status AS entitlement_status
           FROM users u JOIN entitlements e ON e.user_id=u.id WHERE u.id=?""",
        (user_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "인증이 필요합니다.")
    return dict(row)


def current_user(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "인증이 필요합니다.", headers={"WWW-Authenticate": "Bearer"})
    token = authorization[7:]
    if len(token) < 40 or len(token) > 256:
        raise HTTPException(401, "유효하지 않거나 만료된 세션입니다.",
                            headers={"WWW-Authenticate": "Bearer"})
    digest, now = _token_hash(token), _iso(_now())
    with db.connect_db() as connection:
        row = connection.execute(
            """SELECT s.id,s.user_id FROM sessions s JOIN users u ON u.id=s.user_id
               WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.is_active=1""",
            (digest, now),
        ).fetchone()
        if row is None:
            raise HTTPException(401, "유효하지 않거나 만료된 세션입니다.",
                                headers={"WWW-Authenticate": "Bearer"})
        return _public_user(connection, row[1])


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest, request: Request):
    _consume_registration_limit(request)
    username = payload.username
    password_hash = _hasher.hash(payload.password)
    user_id = str(uuid.uuid4())
    # The v1-v3 users table requires an email column. This reserved, non-routable
    # placeholder stores no contact information and is never returned by the API.
    compatibility_email = f"{username.casefold()}@users.invalid"
    try:
        with db.connect_db() as connection:
            connection.execute(
                "INSERT INTO users(id,username,email,password_hash) VALUES(?,?,?,?)",
                (user_id, username, compatibility_email, password_hash),
            )
            user = _public_user(connection, user_id)
    except Exception as exc:
        import sqlite3
        if isinstance(exc, sqlite3.IntegrityError):
            raise HTTPException(409, "사용자명을 사용할 수 없습니다.") from None
        raise
    return {"user": user}


@router.post("/login")
def login(payload: LoginRequest, request: Request):
    username = payload.username
    _consume_login_attempt(request, username)
    with db.connect_db() as connection:
        row = connection.execute(
            "SELECT id,password_hash,is_active FROM users WHERE username=? COLLATE NOCASE",
            (username,),
        ).fetchone()
    stored_hash = row[1] if row and row[2] else _dummy_hash
    valid = False
    try:
        valid = _hasher.verify(stored_hash, payload.password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        valid = False
    if not row or not row[2] or not valid:
        raise HTTPException(401, "사용자명 또는 비밀번호가 올바르지 않습니다.",
                            headers={"WWW-Authenticate": "Bearer"})
    _clear_login_attempts(request, username)
    token = secrets.token_urlsafe(48)
    created_at = _now()
    expires_at = created_at + SESSION_TTL
    with db.connect_db() as connection:
        connection.execute(
            """INSERT INTO sessions(id,user_id,token_hash,created_at,expires_at)
               VALUES(?,?,?,?,?)""",
            (str(uuid.uuid4()), row[0], _token_hash(token), _iso(created_at), _iso(expires_at)),
        )
        user = _public_user(connection, row[0])
    return {"access_token": token, "token_type": "bearer", "expires_at": _iso(expires_at),
            "user": user}


@router.get("/me")
def me(user=Depends(current_user)):
    return {"user": user}


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(authorization: Optional[str] = Header(default=None), user=Depends(current_user)):
    token = authorization[7:]
    with db.connect_db() as connection:
        connection.execute(
            "UPDATE sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
            (_iso(_now()), _token_hash(token)),
        )
    return None
