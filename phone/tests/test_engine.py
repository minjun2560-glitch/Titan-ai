import numpy as np
import pandas as pd
import pytest

import engine


@pytest.fixture
def market_history():
    index = pd.date_range("2024-01-02", periods=180, freq="B")
    steps = np.arange(len(index), dtype=float)
    close = 100 + steps * 0.18 + np.sin(steps / 4) * 1.5
    return pd.DataFrame(
        {
            "open": close - np.cos(steps / 3) * 0.25,
            "high": close + 1.0,
            "low": close - 1.0,
            "close": close,
            "volume": 100_000 + steps * 500,
        },
        index=index,
    )


def test_indicators_calculate_moving_averages_and_volume_ratio(market_history):
    result = engine.indicators(market_history)

    assert result.loc[market_history.index[4], "sma5"] == pytest.approx(
        market_history.close.iloc[:5].mean()
    )
    assert pd.isna(result.loc[market_history.index[58], "sma60"])
    assert result.loc[market_history.index[59], "sma60"] == pytest.approx(
        market_history.close.iloc[:60].mean()
    )
    assert result.iloc[-1].vol_ratio > 0
    assert result.iloc[-1].adx >= 0


def test_analysis_keeps_existing_risk_and_backtest_fields(market_history):
    analyzed = engine.analyze(
        "005930",
        "삼성전자",
        engine.indicators(market_history),
        market_history[["close"]],
    )

    assert {"score", "risk_grade", "entry", "stop", "target", "rr", "scenarios"} <= analyzed.keys()
    assert analyzed["stop"] < analyzed["price"] < analyzed["target"]
    assert analyzed["rr"] == pytest.approx(
        (analyzed["target"] - analyzed["price"])
        / (analyzed["price"] - analyzed["stop"])
    )
    assert analyzed["flow_available"] is False
    assert analyzed["factors"]["flow"] is None


def test_backtest_applies_entry_exit_costs_and_returns_legacy_metrics(monkeypatch):
    index = pd.date_range("2024-01-02", periods=30, freq="B")
    close = np.array([100.0] * 15 + [80.0] * 15)
    frame = pd.DataFrame(
        {
            "open": close.copy(),
            "close": close,
            "sma20": np.full(30, 95.0),
            "sma60": np.full(30, 90.0),
            "mh": np.ones(30),
            "rsi": np.full(30, 60.0),
        },
        index=index,
    )
    monkeypatch.setenv("FEE_BPS", "15")
    monkeypatch.setenv("SELL_TAX_BPS", "18")

    result = engine.backtest(frame, "KOSPI")
    fee, tax = 15 / 10_000, 18 / 10_000
    # The close below SMA20 is known only at that close. The existing model
    # therefore carries the position through the 20% gap and exits next open.
    expected = (1 - fee) * 0.8 * (1 - fee - tax) - 1

    assert result["full"]["trades"] == 1
    assert result["full"]["cum"] == pytest.approx(expected)
    assert result["cost"] == {"fee": fee, "sell_tax": tax}
    assert {"full", "in_sample", "out_sample", "buyhold_full", "buyhold_oos", "cost", "note"} <= result.keys()
