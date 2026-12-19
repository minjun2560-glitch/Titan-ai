from datetime import date, timedelta

import pytest

import db
import engine
from providers.analysis_adapter import (
    InvalidMarketData,
    MarketDataNotFound,
    analyze_snapshot,
    load_snapshot,
    prepare_engine_inputs,
)


AS_OF = "2025-03-04T06:30:00+00:00"
RETRIEVED = "2025-03-04T06:31:00+00:00"


@pytest.fixture
def v5_db(tmp_path):
    path = tmp_path / "adapter-v5.sqlite3"
    db.initialize_db(path)
    return path


def _insert(path, *, market="KOSPI", symbol="005930", trade_date,
            open_=100.0, high=103.0, low=99.0, close=102.0, volume=1000.0,
            unit="KRW/share", source="fixture", as_of=AS_OF,
            retrieved_at=RETRIEVED, delayed=1, quality="measured"):
    with db.connect_db(path) as connection:
        # Bypass CHECK constraints only in this fixture helper so the adapter
        # itself receives adversarial rows. NOT NULL and primary-key checks
        # remain active; these databases are always temporary.
        connection.execute("PRAGMA ignore_check_constraints=ON")
        try:
            turnover = close * volume
        except TypeError:
            turnover = 0
        connection.execute(
            """INSERT INTO market_bars
            (market,symbol,trade_date,open,high,low,close,volume,turnover,currency,
             unit,source,as_of,retrieved_at,is_delayed,coverage,quality)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (market, symbol, trade_date, open_, high, low, close, volume,
             turnover, "KRW", unit, source, as_of, retrieved_at,
             delayed, "test", quality),
        )


def _series(path, symbol="005930", *, market="KOSPI", count=139,
            source="fixture", start=date(2024, 1, 1)):
    first = start
    for offset in range(count):
        day = (first + timedelta(days=offset)).isoformat()
        close = 100.0 + offset * 0.1
        _insert(path, market=market, symbol=symbol, trade_date=day,
                open_=close - 0.2, high=close + 1, low=close - 1,
                close=close, source=source)


def test_normal_bars_are_dataframe_ohlcv_sorted_with_provenance(v5_db):
    # Deliberately insert out of order; DB read and output must be ascending.
    _series(v5_db, count=140)
    result = load_snapshot("KOSPI", "005930", db_path=v5_db)
    assert list(result.frame.columns) == ["open", "high", "low", "close", "volume"]
    assert result.frame.index.is_monotonic_increasing
    assert len(result.frame) == 140
    assert (result.market, result.symbol, result.source) == ("KOSPI", "005930", "fixture")
    assert result.as_of == AS_OF
    assert result.retrieved_at == RETRIEVED
    assert result.is_delayed is True
    assert result.quality == "measured"
    assert result.unit == "KRW/share"
    assert result.freshness == "unknown" and not result.evaluation_eligible


def test_duplicate_trade_date_from_different_source_is_rejected(v5_db):
    _insert(v5_db, trade_date="2025-01-02")
    _insert(v5_db, trade_date="2025-01-02", source="other")
    with pytest.raises(InvalidMarketData, match="duplicate trade_date"):
        load_snapshot("KOSPI", "005930", db_path=v5_db)


@pytest.mark.parametrize("bad", ["not-a-number", float("nan"), float("inf"), -float("inf")])
def test_invalid_numeric_ohlcv_is_rejected(v5_db, bad):
    _insert(v5_db, trade_date="2025-01-02", close=bad)
    with pytest.raises(InvalidMarketData):
        load_snapshot("KOSPI", "005930", db_path=v5_db)


@pytest.mark.parametrize("values", [
    (100, 98, 99, 100, 1000),  # high < low/open
    (100, 103, 101, 100, 1000),  # low > close
    (0, 103, 99, 100, 1000),  # nonpositive price
    (100, 103, 99, 100, 0),
    (100, 103, 99, 100, -1),
])
def test_invalid_ohlc_or_volume_is_rejected(v5_db, values):
    open_, high, low, close, volume = values
    _insert(v5_db, trade_date="2025-01-02", open_=open_, high=high,
            low=low, close=close, volume=volume)
    with pytest.raises(InvalidMarketData):
        load_snapshot("KOSPI", "005930", db_path=v5_db)


def test_insufficient_bars_is_rejected(v5_db):
    _series(v5_db, count=138)
    with pytest.raises(InvalidMarketData, match="insufficient bars"):
        load_snapshot("KOSPI", "005930", db_path=v5_db)


@pytest.mark.parametrize("column,value,message", [
    ("source", "", "missing source"),
    ("as_of", "", "missing as_of"),
    ("retrieved_at", "", None),
])
def test_provenance_missing_fields_are_handled(v5_db, column, value, message):
    _series(v5_db, count=139)
    with db.connect_db(v5_db) as connection:
        connection.execute("PRAGMA ignore_check_constraints=ON")
        connection.execute(f"UPDATE market_bars SET {column}=?", (value,))
    if message:
        with pytest.raises(InvalidMarketData, match=message):
            load_snapshot("KOSPI", "005930", db_path=v5_db)
    else:
        result = load_snapshot("KOSPI", "005930", db_path=v5_db, min_bars=MIN_BARS_FOR_TEST)
        assert result.retrieved_at is None
        assert result.bar_provenance[0].retrieved_at is None


MIN_BARS_FOR_TEST = 139


@pytest.mark.parametrize("quality", ["missing", "error", "unavailable"])
def test_missing_or_unsupported_quality_is_rejected(v5_db, quality):
    if quality == "missing":
        _insert(v5_db, trade_date="2025-01-02", open_=None, high=None,
                low=None, close=None, volume=None, quality="missing")
    else:
        _insert(v5_db, trade_date="2025-01-02")
        with db.connect_db(v5_db) as connection:
            connection.execute("PRAGMA ignore_check_constraints=ON")
            connection.execute("UPDATE market_bars SET quality=?", (quality,))
    with pytest.raises(InvalidMarketData):
        load_snapshot("KOSPI", "005930", db_path=v5_db, min_bars=MIN_BARS_FOR_TEST)


def test_delayed_flag_is_preserved(v5_db):
    _series(v5_db, count=139)
    result = load_snapshot("KOSPI", "005930", db_path=v5_db)
    assert result.is_delayed is True
    assert all(item.is_delayed for item in result.bar_provenance)


def test_missing_symbol_is_not_found(v5_db):
    with pytest.raises(MarketDataNotFound):
        load_snapshot("KOSPI", "005930", db_path=v5_db)


def test_benchmark_and_instrument_are_loaded_separately(v5_db):
    _series(v5_db, count=139)
    _series(v5_db, symbol="KS11", count=139)
    instrument, benchmark = prepare_engine_inputs(
        "KOSPI", "005930", "KS11", db_path=v5_db
    )
    assert instrument.symbol == "005930"
    assert benchmark.symbol == "KS11"
    assert benchmark.frame.index[-1] >= instrument.frame.index[-1]


def test_benchmark_without_engine_comparison_window_is_rejected(v5_db):
    _series(v5_db, count=139)
    _series(v5_db, symbol="KS11", count=139, start=date(2024, 5, 1))
    with pytest.raises(InvalidMarketData, match="missing required instrument dates"):
        prepare_engine_inputs("KOSPI", "005930", "KS11", db_path=v5_db)


def test_missing_date_inside_required_comparison_window_is_rejected(v5_db):
    _series(v5_db, count=145)
    _series(v5_db, symbol="KS11", count=145)
    required_missing = (date(2024, 1, 1) + timedelta(days=120)).isoformat()
    with db.connect_db(v5_db) as connection:
        connection.execute(
            "DELETE FROM market_bars WHERE market='KOSPI' AND symbol='KS11' AND trade_date=?",
            (required_missing,),
        )
    with pytest.raises(InvalidMarketData, match="missing required instrument dates"):
        prepare_engine_inputs("KOSPI", "005930", "KS11", db_path=v5_db)


def test_benchmark_ending_before_instrument_is_rejected(v5_db):
    _series(v5_db, count=150)
    _series(v5_db, symbol="KS11", count=139, start=date(2023, 12, 1))
    with pytest.raises(InvalidMarketData, match="latest date"):
        prepare_engine_inputs("KOSPI", "005930", "KS11", db_path=v5_db)


@pytest.mark.parametrize("market,symbol", [("KOSPI", "KQ11"), ("KOSDAQ", "KS11"), ("US", "SPY")])
def test_mismatched_or_unconfigured_benchmark_rejected_before_query(
    market, symbol, monkeypatch, v5_db
):
    import providers.analysis_adapter as adapter

    def query_must_not_run(*args, **kwargs):
        raise AssertionError("benchmark mapping must be checked before database access")

    monkeypatch.setattr(adapter, "load_snapshot", query_must_not_run)
    stock = "005930" if market == "KOSPI" else "010950" if market == "KOSDAQ" else "AAPL"
    with pytest.raises(ValueError, match="requires benchmark|not configured"):
        adapter.prepare_engine_inputs(market, stock, symbol, db_path=v5_db)


def test_kosdaq_accepts_only_kq11(v5_db):
    _series(v5_db, symbol="010950", market="KOSDAQ", count=139)
    _series(v5_db, symbol="KQ11", market="KOSDAQ", count=139)
    instrument, benchmark = prepare_engine_inputs(
        "KOSDAQ", "010950", "KQ11", db_path=v5_db
    )
    assert instrument.market == benchmark.market == "KOSDAQ"
    assert benchmark.symbol == "KQ11"


def test_existing_analysis_engine_accepts_adapter_inputs(v5_db):
    _series(v5_db, count=145)
    _series(v5_db, symbol="KS11", count=145)
    instrument, benchmark = prepare_engine_inputs(
        "KOSPI", "005930", "KS11", db_path=v5_db
    )
    result = analyze_snapshot(instrument, benchmark, engine_module=engine)
    assert result["code"] == "005930"
    assert result["date"] == instrument.frame.index[-1].strftime("%Y-%m-%d")
    assert result["delayed"] is True


def test_market_and_symbol_values_are_validated_before_query(v5_db):
    with pytest.raises(ValueError, match="unsupported market"):
        load_snapshot("US;DROP TABLE market_bars", "AAPL", db_path=v5_db)
    with pytest.raises(ValueError, match="six digits"):
        load_snapshot("KOSPI", "AAPL", db_path=v5_db)


def test_stale_freshness_is_never_assumed(v5_db):
    _series(v5_db, count=139)
    result = load_snapshot("KOSPI", "005930", db_path=v5_db)
    assert result.freshness == "unknown"
    assert result.evaluation_eligible is False
