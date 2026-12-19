import asyncio
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from argon2 import PasswordHasher

import auth_v5
import db
import v5_app
from alerts_v5 import ALERT_LIMITS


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
def isolated_alert_db(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_DB_V5", str(tmp_path / "alerts-v5.sqlite3"))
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


def payload(name="Samsung price threshold", **overrides):
    result = {
        "name": name,
        "market": "KOSPI",
        "symbol": "005930",
        "condition": {"field": "price", "op": "gte", "value": 100000},
        "enabled": True,
    }
    result.update(overrides)
    return result


def test_alert_create_list_detail_update_disable_enable_and_delete():
    token = account("alert_crud")
    created = request("POST", "/api/v5/alerts", token=token, json=payload())
    assert created.status_code == 201
    response = created.json()
    alert = response["alert"]
    alert_id = alert["id"]
    assert alert["market"] == "KOSPI"
    assert alert["symbol"] == "005930"
    assert alert["condition"] == {"field": "price", "op": "gte", "value": 100000}
    assert alert["enabled"] is True
    assert response["limit"] == ALERT_LIMITS["FREE"]
    assert response["remaining"] == ALERT_LIMITS["FREE"] - 1
    assert alert["data_policy"] == {
        "missing": "skip_without_notification",
        "delayed": "preserve_delayed_flag_when_evaluated",
        "evaluation": "not_implemented",
    }

    listed = request("GET", "/api/v5/alerts", token=token)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()["alerts"]] == [alert_id]
    assert request("GET", f"/api/v5/alerts/{alert_id}", token=token).json()["alert"] == alert

    disabled = request("PATCH", f"/api/v5/alerts/{alert_id}", token=token,
                       json={"enabled": False})
    assert disabled.status_code == 200
    assert disabled.json()["alert"]["enabled"] is False
    modified = request("PATCH", f"/api/v5/alerts/{alert_id}", token=token,
                       json={"name": "ADX threshold", "market": "US", "symbol": "BRK.B",
                             "condition": {"field": "adx", "op": "lte", "value": 25}})
    assert modified.status_code == 200
    assert modified.json()["alert"]["market"] == "US"
    assert modified.json()["alert"]["condition"] == {"field": "adx", "op": "lte", "value": 25}
    enabled = request("PATCH", f"/api/v5/alerts/{alert_id}", token=token,
                      json={"enabled": True})
    assert enabled.json()["alert"]["enabled"] is True
    assert request("DELETE", f"/api/v5/alerts/{alert_id}", token=token).status_code == 204
    assert request("GET", f"/api/v5/alerts/{alert_id}", token=token).status_code == 404


def test_alerts_require_auth_and_ignore_or_reject_forged_owner_and_plan():
    token = account("alert_auth")
    assert request("GET", "/api/v5/alerts").status_code == 401
    assert request("POST", "/api/v5/alerts", token=token,
                   json=payload(user_id="victim", plan="PRO")).status_code == 422
    created = request("POST", "/api/v5/alerts?user_id=victim&plan=PRO", token=token,
                      json=payload())
    assert created.status_code == 201
    assert created.json()["limit"] == ALERT_LIMITS["FREE"]
    assert request("GET", "/api/v5/auth/me", token=token).json()["user"]["plan"] == "FREE"


def test_foreign_alert_id_is_indistinguishable_from_missing_for_all_operations():
    owner = account("alert_owner_a")
    other = account("alert_owner_b")
    alert_id = request("POST", "/api/v5/alerts", token=owner, json=payload()).json()["alert"]["id"]
    missing = "00000000-0000-0000-0000-000000000000"
    foreign_get = request("GET", f"/api/v5/alerts/{alert_id}", token=other)
    missing_get = request("GET", f"/api/v5/alerts/{missing}", token=other)
    assert foreign_get.status_code == missing_get.status_code == 404
    assert foreign_get.json() == missing_get.json()
    assert request("PATCH", f"/api/v5/alerts/{alert_id}", token=other,
                   json={"enabled": False}).status_code == 404
    assert request("DELETE", f"/api/v5/alerts/{alert_id}", token=other).status_code == 404
    assert request("GET", f"/api/v5/alerts/{alert_id}", token=owner).status_code == 200


@pytest.mark.parametrize("overrides", [
    {"market": "OTHER"},
    {"market": "KOSDAQ", "symbol": "12345"},
    {"market": "US", "symbol": "ABC;DROP"},
    {"condition": {"field": "foreign_flow", "op": "gte", "value": 1}},
    {"condition": {"field": "price", "op": "exec", "value": 1}},
    {"condition": {"field": "price", "op": "gte", "value": "10 OR 1=1"}},
    {"condition": {"field": "price", "op": "gte", "value": 10**400}},
    {"condition": {"field": "score", "op": "gte", "value": 101}},
    {"condition": {"field": "risk_grade", "op": "changed", "value": "높음"}},
    {"condition": {"field": "risk_grade; DROP TABLE alerts--", "op": "changed"}},
    {"enabled": "true"},
    {"name": "   "},
])
def test_invalid_alert_inputs_are_rejected_without_sql_execution(overrides):
    token = account("alert_validation")
    response = request("POST", "/api/v5/alerts", token=token, json=payload(**overrides))
    assert response.status_code == 422
    with db.connect_db() as connection:
        assert connection.execute("select count(*) from alerts").fetchone()[0] == 0
        assert connection.execute("select count(*) from users").fetchone()[0] == 1


def test_risk_grade_change_rule_is_supported_without_value():
    token = account("alert_risk")
    created = request("POST", "/api/v5/alerts", token=token,
                      json=payload(condition={"field": "risk_grade", "op": "changed"}))
    assert created.status_code == 201
    assert created.json()["alert"]["condition"] == {"field": "risk_grade", "op": "changed"}


def test_free_alert_limit_is_server_enforced_and_disable_does_not_bypass_it():
    token = account("alert_limit")
    for index in range(ALERT_LIMITS["FREE"]):
        response = request("POST", "/api/v5/alerts", token=token,
                           json=payload(name=f"Alert {index}"))
        assert response.status_code == 201
    last = request("GET", "/api/v5/alerts", token=token).json()["alerts"][-1]
    request("PATCH", f"/api/v5/alerts/{last['id']}", token=token, json={"enabled": False})
    rejected = request("POST", "/api/v5/alerts", token=token, json=payload(name="Over limit"))
    assert rejected.status_code == 409
    assert request("GET", "/api/v5/alerts", token=token).json()["remaining"] == 0


def test_plan_limit_comes_from_active_database_entitlement_only():
    token = account("alert_pro_test")
    with db.connect_db() as connection:
        connection.execute("update entitlements set plan='PRO' where user_id=(select id from users)")
    created = request("POST", "/api/v5/alerts", token=token, json=payload())
    assert created.status_code == 201
    assert created.json()["limit"] == ALERT_LIMITS["PRO"]
    with db.connect_db() as connection:
        connection.execute("update entitlements set ends_at='2000-01-01T00:00:00Z' where user_id=(select id from users)")
    expired = request("GET", "/api/v5/alerts", token=token)
    assert expired.json()["limit"] == ALERT_LIMITS["FREE"]


def test_existing_alert_rows_survive_db_reinitialization():
    token = account("alert_preserve")
    alert_id = request("POST", "/api/v5/alerts", token=token, json=payload()).json()["alert"]["id"]
    db.initialize_db()
    with db.connect_db() as connection:
        assert connection.execute("pragma user_version").fetchone()[0] == 4
        assert connection.execute("select count(*) from alerts where id=?", (alert_id,)).fetchone()[0] == 1
    assert request("GET", f"/api/v5/alerts/{alert_id}", token=token).status_code == 200


def test_concurrent_alert_creation_cannot_exceed_free_limit():
    token = account("alert_concurrent")
    for index in range(ALERT_LIMITS["FREE"] - 1):
        assert request("POST", "/api/v5/alerts", token=token,
                       json=payload(name=f"Existing {index}")).status_code == 201

    def create(index):
        return request("POST", "/api/v5/alerts", token=token,
                       json=payload(name=f"Concurrent {index}")).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(create, range(2)))
    assert sorted(results) == [201, 409]
    with db.connect_db() as connection:
        assert connection.execute("select count(*) from alerts").fetchone()[0] == ALERT_LIMITS["FREE"]


def test_concurrent_same_name_rules_create_separate_stable_ids():
    token = account("alert_duplicate")

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: request(
            "POST", "/api/v5/alerts", token=token,
            json=payload(name="Same name"),
        ), range(2)))
    assert [response.status_code for response in responses] == [201, 201]
    assert len({response.json()["alert"]["id"] for response in responses}) == 2
