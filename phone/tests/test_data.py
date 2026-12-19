import sys
import types

import pandas as pd
import pytest

import data


def test_standardize_rejects_missing_market_columns():
    with pytest.raises(data.DataError, match="비어"):
        data._standardize(pd.DataFrame())


def test_kr_history_records_provider_failure(monkeypatch):
    provider = types.ModuleType("FinanceDataReader")

    def fail(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    provider.DataReader = fail
    monkeypatch.setitem(sys.modules, "FinanceDataReader", provider)

    with pytest.raises(RuntimeError, match="provider unavailable"):
        data.kr_history("005930")

    assert "provider unavailable" in data.STATUS["krx"]["last_error"]


def test_kr_history_rejects_empty_provider_result(monkeypatch):
    provider = types.ModuleType("FinanceDataReader")
    provider.DataReader = lambda *args, **kwargs: pd.DataFrame(
        columns=["Open", "High", "Low", "Close", "Volume"]
    )
    monkeypatch.setitem(sys.modules, "FinanceDataReader", provider)

    with pytest.raises(data.DataError, match="비어"):
        data.kr_history("005930")

    assert "비어" in data.STATUS["krx"]["last_error"]


def test_us_history_uses_stooq_after_yfinance_failure(monkeypatch):
    yahoo = types.ModuleType("yfinance")

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            raise RuntimeError("yfinance unavailable")

    yahoo.Ticker = Ticker
    monkeypatch.setitem(sys.modules, "yfinance", yahoo)

    class Response:
        text = (
            "Date,Open,High,Low,Close,Volume\n"
            "2024-01-02,10,12,9,11,1000\n"
        )

        def raise_for_status(self):
            return None

    monkeypatch.setattr(data.requests, "get", lambda *args, **kwargs: Response())

    result = data.us_history("AAPL", days=10)

    assert list(result.columns) == ["open", "high", "low", "close", "volume"]
    assert len(result) == 1
    assert data.STATUS["yfinance"]["last_error"].startswith("RuntimeError")
    assert data.STATUS["stooq"]["last_error"] is None


def test_us_history_rejects_bad_fallback_payload(monkeypatch):
    yahoo = types.ModuleType("yfinance")

    class Ticker:
        def __init__(self, symbol):
            self.symbol = symbol

        def history(self, **kwargs):
            raise RuntimeError("yfinance unavailable")

    yahoo.Ticker = Ticker
    monkeypatch.setitem(sys.modules, "yfinance", yahoo)

    class Response:
        text = "<html>provider error</html>"

        def raise_for_status(self):
            return None

    monkeypatch.setattr(data.requests, "get", lambda *args, **kwargs: Response())

    with pytest.raises(data.DataError, match="Stooq CSV 응답이 아닙니다"):
        data.us_history("AAPL", days=10)

    assert "Stooq CSV" in data.STATUS["stooq"]["last_error"]
