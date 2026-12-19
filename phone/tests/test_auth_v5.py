import asyncio
import sqlite3

import httpx
import pytest
from argon2 import PasswordHasher

import auth_v5
import db
import v5_app


def request(method, path, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=v5_app.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(send())


@pytest.fixture(autouse=True)
def isolated_auth_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_DB_V5", str(tmp_path / "auth-v5.sqlite3"))
    monkeypatch.setenv("TITAN_DB", str(tmp_path / "legacy-unopened.sqlite3"))
    monkeypatch.setattr(auth_v5, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024,
                                                           parallelism=1))
    monkeypatch.setattr(auth_v5, "_dummy_hash", auth_v5._hasher.hash("dummy-password-value"))
    db.initialize_db()


def register(username="titan_user", password="correct-horse-battery"):
    return request("POST", "/api/v5/auth/register",
                   json={"username": username, "password": password})


def login(username="titan_user", password="correct-horse-battery"):
    return request("POST", "/api/v5/auth/login",
                   json={"username": username, "password": password})


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_register_persists_only_argon_hash_and_free_entitlement():
    response = register()
    assert response.status_code == 201
    assert response.json()["user"]["username"] == "titan_user"
    assert response.json()["user"]["plan"] == "FREE"

    with db.connect_db() as connection:
        row = connection.execute("select password_hash,email from users").fetchone()
        entitlement = connection.execute("select plan from entitlements").fetchone()[0]
    assert row["password_hash"].startswith("$argon2id$")
    assert row["password_hash"] != "correct-horse-battery"
    assert row["email"].endswith("@users.invalid")
    assert entitlement == "FREE"


def test_duplicate_username_is_rejected_case_insensitively():
    assert register().status_code == 201
    response = register(username="TITAN_USER")
    assert response.status_code == 409
    assert response.json()["detail"] == "사용자명을 사용할 수 없습니다."


def test_password_and_username_input_validation():
    assert request("POST", "/api/v5/auth/register",
                   json={"username": "ab", "password": "too-short"}).status_code == 422
    assert request("POST", "/api/v5/auth/register",
                   json={"username": "valid_user", "password": "short"}).status_code == 422
    assert request("POST", "/api/v5/auth/register", json={
        "username": "valid_user", "password": "correct-horse-battery", "email": "a@b.c",
    }).status_code == 422


def test_login_session_me_and_session_token_hash_storage():
    assert register().status_code == 201
    response = login()
    assert response.status_code == 200
    payload = response.json()
    token = payload["access_token"]
    assert payload["token_type"] == "bearer"
    assert len(token) >= 60
    assert payload["user"]["plan"] == "FREE"
    assert request("GET", "/api/v5/auth/me", headers=bearer(token)).json() == {
        "user": payload["user"]
    }
    with db.connect_db() as connection:
        session = connection.execute("select token_hash,expires_at,revoked_at from sessions").fetchone()
    assert session["token_hash"] != token
    assert len(session["token_hash"]) == 64
    assert session["expires_at"] == payload["expires_at"]
    assert session["revoked_at"] is None


def test_wrong_password_and_unknown_user_have_same_response():
    assert register().status_code == 201
    wrong = login(password="incorrect-password-long")
    unknown = login(username="unknown_user", password="incorrect-password-long")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_invalid_and_missing_bearer_tokens_are_rejected():
    assert request("GET", "/api/v5/auth/me").status_code == 401
    assert request("GET", "/api/v5/auth/me", headers=bearer("x" * 64)).status_code == 401


def test_expired_session_is_rejected():
    assert register().status_code == 201
    token = login().json()["access_token"]
    with db.connect_db() as connection:
        connection.execute("update sessions set expires_at='2000-01-01T00:00:00Z'")
    assert request("GET", "/api/v5/auth/me", headers=bearer(token)).status_code == 401


def test_logout_revokes_session_immediately():
    assert register().status_code == 201
    token = login().json()["access_token"]
    response = request("POST", "/api/v5/auth/logout", headers=bearer(token))
    assert response.status_code == 204
    assert request("GET", "/api/v5/auth/me", headers=bearer(token)).status_code == 401


def test_me_uses_authenticated_owner_and_never_accepts_client_identity():
    assert register().status_code == 201
    token_one = login().json()["access_token"]
    assert register("other_user").status_code == 201
    other_id = login("other_user").json()["user"]["id"]
    response = request("GET", f"/api/v5/auth/me?user_id={other_id}", headers=bearer(token_one))
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "titan_user"
    assert response.json()["user"]["id"] != other_id


def test_login_failures_are_rate_limited():
    assert register().status_code == 201
    for _ in range(auth_v5.LOGIN_MAX_FAILURES):
        response = login(password="incorrect-password-long")
        assert response.status_code == 401
    limited = login()
    assert limited.status_code == 429


def test_registration_is_rate_limited_by_client_address():
    for index in range(auth_v5.REGISTER_MAX_REQUESTS):
        assert register(username=f"user_{index}").status_code == 201
    assert register(username="user_extra").status_code == 429


def test_sessions_cascade_with_user_and_keep_foreign_key():
    assert register().status_code == 201
    login()
    with db.connect_db() as connection:
        user_id = connection.execute("select id from users").fetchone()[0]
        connection.execute("delete from users where id=?", (user_id,))
        assert connection.execute("select count(*) from sessions").fetchone()[0] == 0
        assert connection.execute("pragma foreign_key_check").fetchall() == []


def test_existing_41_api_paths_remain_available_from_v5_app():
    assert request("GET", "/api/status").status_code == 200
    assert request("GET", "/api/scan/INVALID").status_code == 405
