import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from argon2 import PasswordHasher

import auth_v5
import db
import v5_app


def request(method, path, *, token=None, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=v5_app.app)
        headers = dict(kwargs.pop("headers", {}) or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, headers=headers, **kwargs)

    return asyncio.run(send())


@pytest.fixture(autouse=True)
def isolated_user_data_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_DB_V5", str(tmp_path / "user-data-v5.sqlite3"))
    monkeypatch.setenv("TITAN_DB", str(tmp_path / "legacy-unopened.sqlite3"))
    monkeypatch.setattr(auth_v5, "_hasher", PasswordHasher(time_cost=1, memory_cost=1024,
                                                           parallelism=1))
    monkeypatch.setattr(auth_v5, "_dummy_hash", auth_v5._hasher.hash("dummy-password-value"))
    db.initialize_db()


def account(username):
    created = request("POST", "/api/v5/auth/register",
                      json={"username": username, "password": "correct-horse-battery"})
    assert created.status_code == 201
    logged_in = request("POST", "/api/v5/auth/login",
                        json={"username": username, "password": "correct-horse-battery"})
    assert logged_in.status_code == 200
    return logged_in.json()["access_token"]


def new_search_payload(name="Momentum", filters=None):
    return {"name": name, "filters": filters or {
        "logic": "AND",
        "conditions": [
            {"field": "score", "op": "gte", "value": 65},
            {"field": "market", "op": "in", "value": ["KOSPI", "KOSDAQ"]},
        ],
    }}


def test_watchlist_full_crud_and_item_operations():
    token = account("watch_owner")
    created = request("POST", "/api/v5/watchlists", token=token,
                      json={"name": "  Core  "})
    assert created.status_code == 201
    payload = created.json()["watchlist"]
    watchlist_id = payload["id"]
    assert payload["name"] == "Core"
    assert created.json()["items"] == []

    listed = request("GET", "/api/v5/watchlists", token=token)
    assert listed.status_code == 200
    assert listed.json()["watchlists"][0]["item_count"] == 0
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}", token=token).status_code == 200

    added = request("POST", f"/api/v5/watchlists/{watchlist_id}/items", token=token,
                    json={"market": "US", "symbol": "brk.b"})
    assert added.status_code == 201
    assert added.json()["item"]["symbol"] == "BRK.B"
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}/items", token=token).json() == {
        "items": [added.json()["item"]]
    }
    duplicate = request("POST", f"/api/v5/watchlists/{watchlist_id}/items", token=token,
                        json={"market": "US", "symbol": "BRK.B"})
    assert duplicate.status_code == 409

    renamed = request("PATCH", f"/api/v5/watchlists/{watchlist_id}", token=token,
                      json={"name": "Long Term"})
    assert renamed.status_code == 200
    assert renamed.json()["watchlist"]["name"] == "Long Term"
    assert request("DELETE", f"/api/v5/watchlists/{watchlist_id}/items/US/BRK.B",
                   token=token).status_code == 204
    assert request("DELETE", f"/api/v5/watchlists/{watchlist_id}", token=token).status_code == 204
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}", token=token).status_code == 404


def test_watchlist_duplicate_name_and_invalid_market_symbols_are_rejected():
    token = account("watch_validation")
    assert request("POST", "/api/v5/watchlists", token=token,
                   json={"name": "Core"}).status_code == 201
    assert request("POST", "/api/v5/watchlists", token=token,
                   json={"name": "Core"}).status_code == 409
    response = request("POST", "/api/v5/watchlists/not-real/items", token=token,
                       json={"market": "OTHER", "symbol": "abc"})
    assert response.status_code == 422
    invalid_korean = request("POST", "/api/v5/watchlists/not-real/items", token=token,
                             json={"market": "KOSPI", "symbol": "12345"})
    assert invalid_korean.status_code == 422
    invalid_us = request("POST", "/api/v5/watchlists/not-real/items", token=token,
                         json={"market": "US", "symbol": "ABC;DROP"})
    assert invalid_us.status_code == 422


def test_watchlists_require_auth_and_ignore_forged_owner_or_tier():
    token = account("watch_auth")
    assert request("GET", "/api/v5/watchlists").status_code == 401
    forged = request("POST", "/api/v5/watchlists?user_id=somebody&plan=PRO", token=token,
                     json={"name": "Core", "user_id": "somebody", "plan": "PRO"})
    assert forged.status_code == 422
    created = request("POST", "/api/v5/watchlists?user_id=somebody&plan=PRO", token=token,
                      json={"name": "Core"})
    assert created.status_code == 201
    assert request("GET", "/api/v5/auth/me", token=token).json()["user"]["plan"] == "FREE"


def test_watchlist_foreign_owner_cannot_read_update_delete_or_remove_item():
    owner = account("watch_owner_a")
    other = account("watch_owner_b")
    created = request("POST", "/api/v5/watchlists", token=owner, json={"name": "Private"})
    watchlist_id = created.json()["watchlist"]["id"]
    request("POST", f"/api/v5/watchlists/{watchlist_id}/items", token=owner,
            json={"market": "KOSPI", "symbol": "005930"})

    assert request("GET", "/api/v5/watchlists", token=other).json()["watchlists"] == []
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}", token=other).status_code == 404
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}/items", token=other).status_code == 404
    assert request("PATCH", f"/api/v5/watchlists/{watchlist_id}", token=other,
                   json={"name": "Stolen"}).status_code == 404
    assert request("DELETE", f"/api/v5/watchlists/{watchlist_id}/items/KOSPI/005930",
                   token=other).status_code == 404
    assert request("DELETE", f"/api/v5/watchlists/{watchlist_id}", token=other).status_code == 404
    assert request("GET", f"/api/v5/watchlists/{watchlist_id}", token=owner).status_code == 200


def test_saved_search_full_crud_and_filter_update():
    token = account("search_owner")
    created = request("POST", "/api/v5/saved-searches", token=token,
                      json=new_search_payload())
    assert created.status_code == 201
    search = created.json()["saved_search"]
    search_id = search["id"]
    assert search["filter_schema_version"] == 1
    assert search["filters"]["conditions"][0] == {
        "field": "score", "op": "gte", "value": 65
    }
    assert request("GET", "/api/v5/saved-searches", token=token).json()["saved_searches"]
    assert request("GET", f"/api/v5/saved-searches/{search_id}", token=token).status_code == 200

    renamed = request("PATCH", f"/api/v5/saved-searches/{search_id}", token=token,
                      json={"name": "High score"})
    assert renamed.status_code == 200
    changed_filters = {"logic": "OR", "conditions": [
        {"field": "risk_grade", "op": "eq", "value": "낮음"},
        {"field": "rr", "op": "between", "value": [1.5, 4]},
    ]}
    updated = request("PATCH", f"/api/v5/saved-searches/{search_id}", token=token,
                      json={"filters": changed_filters})
    assert updated.status_code == 200
    assert updated.json()["saved_search"]["name"] == "High score"
    assert updated.json()["saved_search"]["filters"] == changed_filters
    assert request("DELETE", f"/api/v5/saved-searches/{search_id}", token=token).status_code == 204
    assert request("GET", f"/api/v5/saved-searches/{search_id}", token=token).status_code == 404


def test_saved_search_foreign_owner_cannot_access_mutate_or_delete():
    owner = account("search_owner_a")
    other = account("search_owner_b")
    created = request("POST", "/api/v5/saved-searches", token=owner,
                      json=new_search_payload())
    search_id = created.json()["saved_search"]["id"]
    assert request("GET", "/api/v5/saved-searches", token=other).json()["saved_searches"] == []
    assert request("GET", f"/api/v5/saved-searches/{search_id}", token=other).status_code == 404
    assert request("PATCH", f"/api/v5/saved-searches/{search_id}", token=other,
                   json={"name": "Hijacked"}).status_code == 404
    assert request("DELETE", f"/api/v5/saved-searches/{search_id}", token=other).status_code == 404
    assert request("GET", f"/api/v5/saved-searches/{search_id}", token=owner).status_code == 200


@pytest.mark.parametrize("condition", [
    {"field": "foreign_flow", "op": "gt", "value": 100},
    {"field": "theme_id", "op": "eq", "value": "semis"},
    {"field": "price", "op": "exec", "value": "1"},
    {"field": "score", "op": "gte", "value": "70 OR 1=1"},
    {"field": "score; DROP TABLE users--", "op": "eq", "value": 1},
    {"field": "delayed", "op": "eq", "value": 1},
])
def test_saved_search_rejects_unsupported_fields_operators_and_sql_values(condition):
    token = account("search_validation")
    response = request("POST", "/api/v5/saved-searches", token=token,
                       json=new_search_payload(filters={"conditions": [condition]}))
    assert response.status_code == 422
    with db.connect_db() as connection:
        assert connection.execute("select count(*) from users").fetchone()[0] == 1
        assert connection.execute("select count(*) from saved_searches").fetchone()[0] == 0


def test_saved_search_filter_limits_and_pro_fields_cannot_be_injected():
    token = account("search_bounds")
    invalid_range = new_search_payload(filters={"conditions": [
        {"field": "score", "op": "between", "value": [90, 10]},
    ]})
    assert request("POST", "/api/v5/saved-searches", token=token,
                   json=invalid_range).status_code == 422
    too_many = new_search_payload(filters={"conditions": [
        {"field": "score", "op": "gte", "value": 1} for _ in range(21)
    ]})
    assert request("POST", "/api/v5/saved-searches", token=token,
                   json=too_many).status_code == 422
    assert request("POST", "/api/v5/saved-searches?plan=PRO", token=token,
                   json=new_search_payload()).status_code == 201
    assert request("GET", "/api/v5/auth/me", token=token).json()["user"]["plan"] == "FREE"


def test_database_reinitialization_preserves_existing_user_records():
    token = account("preserve_data")
    created = request("POST", "/api/v5/watchlists", token=token,
                      json={"name": "Existing"})
    list_id = created.json()["watchlist"]["id"]
    request("POST", "/api/v5/saved-searches", token=token,
            json=new_search_payload("Existing search"))
    db.initialize_db()
    assert request("GET", f"/api/v5/watchlists/{list_id}", token=token).status_code == 200
    assert len(request("GET", "/api/v5/saved-searches", token=token).json()["saved_searches"]) == 1


def test_concurrent_duplicate_item_adds_are_atomic():
    token = account("parallel_items")
    created = request("POST", "/api/v5/watchlists", token=token,
                      json={"name": "Concurrent"})
    list_id = created.json()["watchlist"]["id"]

    def add():
        return request("POST", f"/api/v5/watchlists/{list_id}/items", token=token,
                       json={"market": "KOSDAQ", "symbol": "035720"}).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: add(), range(2)))
    assert sorted(results) == [201, 409]
    items = request("GET", f"/api/v5/watchlists/{list_id}/items", token=token).json()["items"]
    assert len(items) == 1
