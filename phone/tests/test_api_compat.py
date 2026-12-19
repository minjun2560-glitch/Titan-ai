import asyncio
import sqlite3

import httpx
import pandas as pd

import server


def request(method, path):
    async def send():
        transport = httpx.ASGITransport(app=server.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test"
        ) as client:
            return await client.request(method, path)

    # ASGITransport does not run lifespan startup; the market scanner loop
    # cannot start as a side effect of a route integration test.
    return asyncio.run(send())


def test_status_response_keeps_existing_keys(monkeypatch):
    monkeypatch.setattr(server, "SCAN", {"KOSPI": {"running": False}})
    monkeypatch.setattr(server.data, "STATUS", {"krx": {"last_ok": "2024-01-01T00:00:00"}})

    response = request("GET", "/api/status")

    assert response.status_code == 200
    payload = response.json()
    assert {"scan", "sources", "now", "note"} <= payload.keys()
    assert payload["scan"]["KOSPI"]["running"] is False


def test_scan_endpoint_keeps_started_response_without_live_collection(monkeypatch):
    monkeypatch.setattr(server, "scan", lambda market: None)

    # The 4.1 endpoint is POST-only; GET remains a 405 to preserve that contract.
    assert request("GET", "/api/scan/KOSDAQ").status_code == 405
    response = request("POST", "/api/scan/KOSDAQ")

    assert response.status_code == 200
    assert response.json() == {"started": True}


def test_top10_response_keeps_saved_scan_shape(tmp_path, monkeypatch):
    db_path = tmp_path / "legacy-api-fixture.sqlite3"
    monkeypatch.setattr(server, "DB", str(db_path))
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "create table scans(market text primary key, ts text, payload text)"
        )
        connection.execute(
            "insert into scans values(?,?,?)",
            ("US", "2024-01-01T12:00:00", '{"asof":"2024-01-01","rows":[]}'),
        )

    response = request("GET", "/api/top10/US")

    assert response.status_code == 200
    assert response.json() == {
        "scanned_at": "2024-01-01T12:00:00",
        "asof": "2024-01-01",
        "rows": [],
    }


def test_top10_missing_result_keeps_existing_not_found_status(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "DB", str(tmp_path / "empty-scans.sqlite3"))

    response = request("GET", "/api/top10/KOSPI")

    assert response.status_code == 404
    assert "스캔 결과" in response.json()["detail"]


def test_stock_response_keeps_analysis_candles_and_backtest(monkeypatch):
    index = pd.date_range("2024-01-01", periods=2, freq="B")
    history = pd.DataFrame(index=index)
    indicators = pd.DataFrame(
        {
            "open": [9.0, 10.0],
            "high": [11.0, 12.0],
            "low": [8.0, 9.0],
            "close": [10.0, 11.0],
            "sma20": [9.0, 10.0],
            "sma60": [8.0, 9.0],
        },
        index=index,
    )
    monkeypatch.setattr(server, "source", lambda market: (None, lambda code: history, lambda m: history))
    monkeypatch.setattr(server.engine, "indicators", lambda frame: indicators)
    monkeypatch.setattr(server.engine, "analyze", lambda *args, **kwargs: {"code": "AAPL", "score": 75.0})
    monkeypatch.setattr(server.engine, "backtest", lambda *args, **kwargs: {"full": None})

    response = request("GET", "/api/stock/US/AAPL")

    assert response.status_code == 200
    payload = response.json()
    assert {"analysis", "candles", "backtest"} == payload.keys()
    assert payload["analysis"]["code"] == "AAPL"
    assert len(payload["candles"]) == 2
    assert len(payload["candles"][0]) == 7
    assert payload["backtest"] == {"full": None}


def test_unsupported_market_still_returns_not_found():
    response = request("GET", "/api/top10/INVALID")

    assert response.status_code == 404
