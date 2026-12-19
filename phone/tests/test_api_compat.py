import sqlite3

import pandas as pd
from fastapi.encoders import jsonable_encoder

import server


def endpoint(path, method):
    route = next(
        route
        for route in server.app.routes
        if getattr(route, "path", None) == path
        and method in getattr(route, "methods", set())
    )
    return route.endpoint


def test_status_response_keeps_existing_keys(monkeypatch):
    monkeypatch.setattr(server, "SCAN", {"KOSPI": {"running": False}})
    monkeypatch.setattr(server.data, "STATUS", {"krx": {"last_ok": "2024-01-01T00:00:00"}})

    assert endpoint("/api/status", "GET") is server.status
    payload = jsonable_encoder(server.status())
    assert {"scan", "sources", "now", "note"} <= payload.keys()
    assert payload["scan"]["KOSPI"]["running"] is False


def test_scan_endpoint_keeps_started_response_without_live_collection(monkeypatch):
    monkeypatch.setattr(server, "scan", lambda market: None)

    assert endpoint("/api/scan/{market}", "POST") is server.start
    assert jsonable_encoder(server.start("KOSDAQ")) == {"started": True}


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

    assert endpoint("/api/top10/{market}", "GET") is server.top10
    assert jsonable_encoder(server.top10("US")) == {
        "scanned_at": "2024-01-01T12:00:00",
        "asof": "2024-01-01",
        "rows": [],
    }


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

    assert endpoint("/api/stock/{market}/{code}", "GET") is server.stock
    payload = jsonable_encoder(server.stock("US", "AAPL"))
    assert {"analysis", "candles", "backtest"} == payload.keys()
    assert payload["analysis"]["code"] == "AAPL"
    assert len(payload["candles"]) == 2
    assert len(payload["candles"][0]) == 7
    assert payload["backtest"] == {"full": None}


def test_unsupported_market_still_returns_not_found():
    assert endpoint("/api/top10/{market}", "GET") is server.top10

    try:
        server.top10("INVALID")
    except server.HTTPException as exc:
        assert exc.status_code == 404
    else:
        raise AssertionError("unsupported markets must remain 404")
