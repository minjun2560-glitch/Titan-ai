"""Authenticated V5 watchlist and saved-search APIs."""

import json
import re
import sqlite3
import uuid
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

import db
from auth_v5 import current_user


router = APIRouter(prefix="/api/v5", tags=["v5-user-data"])
_US_SYMBOL = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,9}$")


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class WatchlistInput(StrictModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class WatchlistItemInput(StrictModel):
    market: Literal["KOSPI", "KOSDAQ", "US"]
    symbol: str = Field(min_length=1, max_length=10)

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


class SearchCondition(StrictModel):
    field: str
    op: str
    value: Any


class SearchFilters(StrictModel):
    logic: Literal["AND", "OR"] = "AND"
    conditions: list[SearchCondition] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def validate_supported_conditions(self):
        for condition in self.conditions:
            _validate_condition(condition.field, condition.op, condition.value)
        return self


class SavedSearchCreate(StrictModel):
    name: str = Field(min_length=1, max_length=80)
    filters: SearchFilters

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value


class SavedSearchPatch(StrictModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=80)
    filters: Optional[SearchFilters] = None

    @field_validator("name")
    @classmethod
    def clean_name(cls, value):
        if value is None:
            return value
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    @model_validator(mode="after")
    def require_update(self):
        if not self.model_fields_set or (
            "name" in self.model_fields_set and self.name is None
        ) or ("filters" in self.model_fields_set and self.filters is None):
            raise ValueError("provide a non-null name and/or filters to update")
        return self


_NUMERIC_BOUNDS = {
    "score": (0.0, 100.0),
    "price": (0.0, 1_000_000_000.0),
    "chg": (-1000.0, 1000.0),
    "adx": (0.0, 100.0),
    "atr_pct": (0.0, 1000.0),
    "rr": (0.0, 10000.0),
}
_ENUM_VALUES = {
    "market": {"KOSPI", "KOSDAQ", "US"},
    "risk_grade": {"낮음", "보통", "높음", "매우 높음"},
}


def _validate_condition(field: str, op: str, value: Any):
    """Whitelist only fields emitted by the current analyzer and market route."""
    if field in _NUMERIC_BOUNDS:
        if op not in {"eq", "gt", "gte", "lt", "lte", "between"}:
            raise ValueError(f"operator is not supported for {field}")
        low, high = _NUMERIC_BOUNDS[field]
        values = value if op == "between" else [value]
        if op == "between" and (not isinstance(value, list) or len(value) != 2):
            raise ValueError("between requires a two-number array")
        parsed = []
        for item in values:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                raise ValueError(f"{field} requires numeric values")
            number = float(item)
            if not (low <= number <= high):
                raise ValueError(f"{field} value is outside the supported range")
            parsed.append(number)
        if op == "between" and parsed[0] > parsed[1]:
            raise ValueError("between lower bound must not exceed upper bound")
        return
    if field in _ENUM_VALUES:
        allowed = _ENUM_VALUES[field]
        if op == "eq":
            values = [value]
        elif op == "in" and isinstance(value, list) and 1 <= len(value) <= len(allowed):
            values = value
        else:
            raise ValueError(f"operator is not supported for {field}")
        if any(not isinstance(item, str) or item not in allowed for item in values):
            raise ValueError(f"unsupported value for {field}")
        return
    if field == "delayed":
        if op != "eq" or not isinstance(value, bool):
            raise ValueError("delayed supports only boolean eq")
        return
    raise ValueError(f"unsupported search field: {field}")


def _not_found():
    # Same response for absent and other users' resources to avoid ID probing.
    raise HTTPException(404, "리소스를 찾을 수 없습니다.")


def _watchlist(connection, watchlist_id: str, user_id: str):
    row = connection.execute(
        """SELECT id,user_id,name,created_at,updated_at FROM watchlists
           WHERE id=? AND user_id=?""",
        (watchlist_id, user_id),
    ).fetchone()
    if row is None:
        _not_found()
    return dict(row)


def _watchlist_items(connection, watchlist_id: str):
    return [dict(row) for row in connection.execute(
        """SELECT market,symbol,added_at FROM watchlist_items
           WHERE watchlist_id=? ORDER BY market,symbol""",
        (watchlist_id,),
    ).fetchall()]


def _saved_search(connection, search_id: str, user_id: str):
    row = connection.execute(
        """SELECT id,user_id,name,filter_schema_version,filters_json,created_at,updated_at
           FROM saved_searches WHERE id=? AND user_id=?""",
        (search_id, user_id),
    ).fetchone()
    if row is None:
        _not_found()
    result = dict(row)
    result["filters"] = json.loads(result.pop("filters_json"))
    return result


def _integrity_conflict(exc):
    if isinstance(exc, sqlite3.IntegrityError):
        raise HTTPException(409, "중복되거나 유효하지 않은 데이터입니다.") from None
    raise exc


@router.post("/watchlists", status_code=status.HTTP_201_CREATED)
def create_watchlist(payload: WatchlistInput, user=Depends(current_user)):
    watchlist_id = str(uuid.uuid4())
    try:
        with db.connect_db() as connection:
            connection.execute(
                "INSERT INTO watchlists(id,user_id,name) VALUES(?,?,?)",
                (watchlist_id, user["id"], payload.name),
            )
            return {"watchlist": _watchlist(connection, watchlist_id, user["id"]), "items": []}
    except sqlite3.IntegrityError as exc:
        _integrity_conflict(exc)


@router.get("/watchlists")
def list_watchlists(user=Depends(current_user)):
    with db.connect_db() as connection:
        rows = connection.execute(
            """SELECT w.id,w.name,w.created_at,w.updated_at,
                      (SELECT count(*) FROM watchlist_items i WHERE i.watchlist_id=w.id) AS item_count
               FROM watchlists w WHERE w.user_id=? ORDER BY w.created_at,w.id""",
            (user["id"],),
        ).fetchall()
        return {"watchlists": [dict(row) for row in rows]}


@router.get("/watchlists/{watchlist_id}")
def get_watchlist(watchlist_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        item = _watchlist(connection, watchlist_id, user["id"])
        item["items"] = _watchlist_items(connection, watchlist_id)
        return {"watchlist": item}


@router.patch("/watchlists/{watchlist_id}")
def rename_watchlist(watchlist_id: str, payload: WatchlistInput,
                     user=Depends(current_user)):
    try:
        with db.connect_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _watchlist(connection, watchlist_id, user["id"])
            connection.execute(
                "UPDATE watchlists SET name=?,updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=? AND user_id=?",
                (payload.name, watchlist_id, user["id"]),
            )
            return {"watchlist": _watchlist(connection, watchlist_id, user["id"])}
    except sqlite3.IntegrityError as exc:
        _integrity_conflict(exc)


@router.delete("/watchlists/{watchlist_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_watchlist(watchlist_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _watchlist(connection, watchlist_id, user["id"])
        connection.execute("DELETE FROM watchlists WHERE id=? AND user_id=?",
                           (watchlist_id, user["id"]))
    return None


@router.post("/watchlists/{watchlist_id}/items", status_code=status.HTTP_201_CREATED)
def add_watchlist_item(watchlist_id: str, payload: WatchlistItemInput,
                       user=Depends(current_user)):
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _watchlist(connection, watchlist_id, user["id"])
        try:
            connection.execute(
                "INSERT INTO watchlist_items(watchlist_id,market,symbol) VALUES(?,?,?)",
                (watchlist_id, payload.market, payload.symbol),
            )
        except sqlite3.IntegrityError as exc:
            _integrity_conflict(exc)
        item = connection.execute(
            "SELECT market,symbol,added_at FROM watchlist_items WHERE watchlist_id=? AND market=? AND symbol=?",
            (watchlist_id, payload.market, payload.symbol),
        ).fetchone()
        return {"item": dict(item)}


@router.get("/watchlists/{watchlist_id}/items")
def list_watchlist_items(watchlist_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        _watchlist(connection, watchlist_id, user["id"])
        return {"items": _watchlist_items(connection, watchlist_id)}


@router.delete("/watchlists/{watchlist_id}/items/{market}/{symbol}",
               status_code=status.HTTP_204_NO_CONTENT)
def remove_watchlist_item(watchlist_id: str, market: Literal["KOSPI", "KOSDAQ", "US"],
                          symbol: str, user=Depends(current_user)):
    symbol = symbol.upper()
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _watchlist(connection, watchlist_id, user["id"])
        cursor = connection.execute(
            "DELETE FROM watchlist_items WHERE watchlist_id=? AND market=? AND symbol=?",
            (watchlist_id, market, symbol),
        )
        if cursor.rowcount == 0:
            _not_found()
    return None


@router.post("/saved-searches", status_code=status.HTTP_201_CREATED)
def create_saved_search(payload: SavedSearchCreate, user=Depends(current_user)):
    search_id = str(uuid.uuid4())
    filters_json = json.dumps(payload.filters.model_dump(mode="json"),
                              ensure_ascii=False, separators=(",", ":"))
    try:
        with db.connect_db() as connection:
            connection.execute(
                """INSERT INTO saved_searches(id,user_id,name,filter_schema_version,filters_json)
                   VALUES(?,?,?,1,?)""",
                (search_id, user["id"], payload.name, filters_json),
            )
            return {"saved_search": _saved_search(connection, search_id, user["id"])}
    except sqlite3.IntegrityError as exc:
        _integrity_conflict(exc)


@router.get("/saved-searches")
def list_saved_searches(user=Depends(current_user)):
    with db.connect_db() as connection:
        rows = connection.execute(
            """SELECT id FROM saved_searches WHERE user_id=? ORDER BY created_at,id""",
            (user["id"],),
        ).fetchall()
        return {"saved_searches": [
            _saved_search(connection, row[0], user["id"]) for row in rows
        ]}


@router.get("/saved-searches/{search_id}")
def get_saved_search(search_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        return {"saved_search": _saved_search(connection, search_id, user["id"])}


@router.patch("/saved-searches/{search_id}")
def update_saved_search(search_id: str, payload: SavedSearchPatch,
                        user=Depends(current_user)):
    updates, values = [], []
    if "name" in payload.model_fields_set:
        updates.append("name=?")
        values.append(payload.name)
    if "filters" in payload.model_fields_set:
        updates.extend(["filter_schema_version=1", "filters_json=?"])
        values.append(json.dumps(payload.filters.model_dump(mode="json"),
                                 ensure_ascii=False, separators=(",", ":")))
    updates.append("updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')")
    try:
        with db.connect_db() as connection:
            connection.execute("BEGIN IMMEDIATE")
            _saved_search(connection, search_id, user["id"])
            connection.execute(
                f"UPDATE saved_searches SET {', '.join(updates)} WHERE id=? AND user_id=?",
                (*values, search_id, user["id"]),
            )
            return {"saved_search": _saved_search(connection, search_id, user["id"])}
    except sqlite3.IntegrityError as exc:
        _integrity_conflict(exc)


@router.delete("/saved-searches/{search_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_saved_search(search_id: str, user=Depends(current_user)):
    with db.connect_db() as connection:
        connection.execute("BEGIN IMMEDIATE")
        _saved_search(connection, search_id, user["id"])
        connection.execute("DELETE FROM saved_searches WHERE id=? AND user_id=?",
                           (search_id, user["id"]))
    return None
