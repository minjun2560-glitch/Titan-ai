"""Authenticated CRUD for V5 alert rule definitions (no evaluation or delivery)."""

import json
import math
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator, model_validator

import db
from auth_v5 import current_user


router = APIRouter(prefix="/api/v5/alerts", tags=["v5-alerts"])
ALERT_LIMITS = {"FREE": 10, "PRO": 100}
ALERT_SCHEMA_VERSION = 1
MISSING_DATA_POLICY = "skip_without_notification"
DELAYED_DATA_POLICY = "preserve_delayed_flag_when_evaluated"
_US_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,9}$")
_NUMERIC_LIMITS = {
    "price": (0.0, 1_000_000_000.0),
    "chg": (-100.0, 1000.0),
    "score": (0.0, 100.0),
    "adx": (0.0, 100.0),
}
_NUMERIC_OPERATORS = {"eq", "gt", "gte", "lt", "lte", "between"}


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AlertCondition(StrictModel):
    field: Literal["price", "chg", "score", "adx", "risk_grade"]
    op: str
    value: Optional[Any] = None

    @model_validator(mode="after")
    def validate_supported_condition(self):
        if self.field == "risk_grade":
            if self.op != "changed" or ("value" in self.model_fields_set and self.value is not None):
                raise ValueError("risk_grade supports only changed without a value")
            return self

        if self.op not in _NUMERIC_OPERATORS:
            raise ValueError(f"unsupported operator for {self.field}")
        lower, upper = _NUMERIC_LIMITS[self.field]
        values = self.value if self.op == "between" else [self.value]
        if self.op == "between" and (not isinstance(self.value, list) or len(self.value) != 2):
            raise ValueError("between requires two numeric values")
        parsed = []
        for item in values:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise ValueError(f"{self.field} requires numeric values")
            try:
                number = float(item)
            except (OverflowError, ValueError):
                raise ValueError(f"{self.field} value is outside the supported range") from None
            if not math.isfinite(number) or not lower <= number <= upper:
                raise ValueError(f"{self.field} value is outside the supported range")
            parsed.append(number)
        if self.op == "between" and parsed[0] > parsed[1]:
            raise ValueError("between lower bound must not exceed upper bound")
        return self


class AlertCreate(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    market: Literal["KOSPI", "KOSDAQ", "US"]
    symbol: str = Field(min_length=1, max_length=10)
    condition: AlertCondition
    enabled: StrictBool = True

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, value):
        return value.strip().upper()

    @model_validator(mode="after")
    def validate_market_symbol(self):
        if self.market in ("KOSPI", "KOSDAQ") and not re.fullmatch(r"\d{6}", self.symbol):
            raise ValueError("Korean market symbols must contain exactly six digits")
        if self.market == "US" and not _US_SYMBOL.fullmatch(self.symbol):
            raise ValueError("invalid US ticker symbol")
        return self


class AlertPatch(StrictModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    market: Optional[Literal["KOSPI", "KOSDAQ", "US"]] = None
    symbol: Optional[str] = Field(default=None, min_length=1, max_length=10)
    condition: Optional[AlertCondition] = None
    enabled: Optional[StrictBool] = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @field_validator("symbol")
    @classmethod
    def uppercase_symbol(cls, value):
        return value.strip().upper() if value is not None else None

    @model_validator(mode="after")
    def require_valid_update(self):
        if not self.model_fields_set:
            raise ValueError("provide at least one field to update")
        if any(getattr(self, key) is None for key in self.model_fields_set):
            raise ValueError("update fields must not be null")
        return self


def _not_found():
    raise HTTPException(404, "리소스를 찾을 수 없습니다.")


def _effective_plan(connection, user_id: str) -> str:
    row = connection.execute(
        "SELECT plan,status,starts_at,ends_at FROM entitlements WHERE user_id=?",
        (user_id,),
    ).fetchone()
    if row is None:
        return "FREE"
    now = datetime.now(timezone.utc)
    try:
        starts_at = datetime.fromisoformat(row[2].replace("Z", "+00:00"))
        ends_at = datetime.fromisoformat(row[3].replace("Z", "+00:00")) if row[3] else None
    except ValueError:
        return "FREE"
    if (row[0] == "PRO" and row[1] == "active" and starts_at <= now
            and (ends_at is None or ends_at > now)):
        return "PRO"
    return "FREE"


def _alert(connection, alert_id: str, user_id: str):
    row = connection.execute(
        """SELECT id,user_id,name,rule_schema_version,rule_json,is_enabled,created_at,updated_at
           FROM alerts WHERE id=? AND user_id=?""",
        (alert_id, user_id),
    ).fetchone()
    if row is None:
        _not_found()
    result = dict(row)
    rule = json.loads(result.pop("rule_json"))
    result.pop("user_id", None)
    result["market"] = rule["market"]
    result["symbol"] = rule["symbol"]
    result["condition"] = rule["condition"]
    result["enabled"] = bool(result.pop("is_enabled"))
    result["data_policy"] = {
        "missing": MISSING_DATA_POLICY,
        "delayed": DELAYED_DATA_POLICY,
        "evaluation": "not_implemented",
    }
    return result


def _write_rule(alert: AlertPatch, current: dict):
    rule = {
        "market": current["market"],
        "symbol": current["symbol"],
        "condition": current["condition"],
    }
    if "market" in alert.model_fields_set:
        rule["market"] = alert.market
    if "symbol" in alert.model_fields_set:
        rule["symbol"] = alert.symbol
    if "condition" in alert.model_fields_set:
        rule["condition"] = alert.condition.model_dump(exclude_none=True)
    # Validate combined market/symbol after partial updates too.
    AlertCreate(
        name=alert.name if "name" in alert.model_fields_set else current["name"],
        market=rule["market"], symbol=rule["symbol"],
        condition=AlertCondition.model_validate(rule["condition"]),
        enabled=alert.enabled if "enabled" in alert.model_fields_set else current["enabled"],
    )
    return rule


def _insert_alert(connection, user_id: str, payload: AlertCreate):
    alert_id = str(uuid.uuid4())
    rule = {
        "market": payload.market,
        "symbol": payload.symbol,
        "condition": payload.condition.model_dump(exclude_none=True),
    }
    connection.execute(
        """INSERT INTO alerts(id,user_id,name,rule_schema_version,rule_json,is_enabled)
           VALUES(?,?,?,?,?,?)""",
        (alert_id, user_id, payload.name, ALERT_SCHEMA_VERSION,
         json.dumps(rule, ensure_ascii=False, separators=(",", ":")), int(payload.enabled)),
    )
    return alert_id


@router.post("", status_code=status.HTTP_201_CREATED)
def create_alert(payload: AlertCreate, user=Depends(current_user)):
    try:
        with db.connect_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            plan = _effective_plan(connection, user["id"])
            limit = ALERT_LIMITS[plan]
            count = connection.execute(
                "SELECT count(*) FROM alerts WHERE user_id=?", (user["id"],)
            ).fetchone()[0]
            if count >= limit:
                raise HTTPException(409, "사용자별 알림 생성 한도에 도달했습니다.")
            alert_id = _insert_alert(connection, user["id"], payload)
            return {"alert": _alert(connection, alert_id, user["id"]),
                    "limit": limit, "remaining": limit - count - 1}
    except sqlite3.IntegrityError:
        raise HTTPException(409, "중복되거나 유효하지 않은 알림입니다.") from None


@router.get("")
def list_alerts(user=Depends(current_user)):
    with db.connect_db() as connection:
        plan = _effective_plan(connection, user["id"])
        limit = ALERT_LIMITS[plan]
        rows = connection.execute(
            "SELECT id FROM alerts WHERE user_id=? ORDER BY created_at,id",
            (user["id"],),
        ).fetchall()
        alerts = [_alert(connection, row[0], user["id"]) for row in rows]
        return {"alerts": alerts, "limit": limit, "remaining": max(0, limit - len(alerts))}


@router.get("/{alert_id}")
def get_alert(alert_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        return {"alert": _alert(connection, alert_id, user["id"])}


@router.patch("/{alert_id}")
def update_alert(alert_id: str, payload: AlertPatch, user=Depends(current_user)):
    try:
        with db.connect_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            current = _alert(connection, alert_id, user["id"])
            try:
                rule = _write_rule(payload, current)
            except ValueError as exc:
                raise HTTPException(422, "알림의 시장·종목·조건 조합이 유효하지 않습니다.") from None
            name = payload.name if "name" in payload.model_fields_set else current["name"]
            enabled = payload.enabled if "enabled" in payload.model_fields_set else current["enabled"]
            connection.execute(
                """UPDATE alerts SET name=?,rule_schema_version=?,rule_json=?,is_enabled=?,
                   updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND user_id=?""",
                (name, ALERT_SCHEMA_VERSION,
                 json.dumps(rule, ensure_ascii=False, separators=(",", ":")),
                 int(enabled), alert_id, user["id"]),
            )
            return {"alert": _alert(connection, alert_id, user["id"])}
    except sqlite3.IntegrityError:
        raise HTTPException(409, "알림 이름이 중복되었거나 데이터가 유효하지 않습니다.") from None


@router.delete("/{alert_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_alert(alert_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _alert(connection, alert_id, user["id"])
        connection.execute("DELETE FROM alerts WHERE id=? AND user_id=?",
                           (alert_id, user["id"]))
    return None
