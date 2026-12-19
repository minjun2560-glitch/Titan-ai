"""Validated, read-only adapter from V5 market bars to the analysis engine.

This module never fetches market data. It reads only the isolated V5 SQLite
database and keeps source provenance alongside the OHLCV frame. Freshness is
not inferred from timestamps because an exchange calendar policy is not yet
available; returned snapshots are therefore not approved for alert evaluation.
"""

from __future__ import annotations

import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional

import pandas as pd

import db


MARKETS = frozenset({"KOSPI", "KOSDAQ", "US"})
OHLCV_COLUMNS = ("open", "high", "low", "close", "volume")
# engine.analyze drops rows until SMA60, ATR, RSI, ADX, HH20, VWAP20 and BB
# values exist; at least 80 rows must remain after that warm-up.
MIN_ENGINE_ROWS = 80
MIN_RAW_BARS = 139
_SYMBOL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]{0,9}$")


class MarketDataError(ValueError):
    """Stored market bars are absent or unsafe for analysis."""


class MarketDataNotFound(MarketDataError):
    """No V5 bars exist for the requested market and symbol."""


class InvalidMarketData(MarketDataError):
    """Stored bars failed schema, provenance or numeric validation."""


@dataclass(frozen=True)
class BarProvenance:
    trade_date: str
    source: str
    as_of: str
    retrieved_at: Optional[str]
    is_delayed: bool
    quality: str
    unit: str


@dataclass(frozen=True)
class AnalysisSnapshot:
    market: str
    symbol: str
    frame: pd.DataFrame
    source: str
    as_of: str
    retrieved_at: Optional[str]
    is_delayed: bool
    quality: str
    unit: str
    bar_provenance: tuple[BarProvenance, ...]
    freshness: str = "unknown"
    evaluation_eligible: bool = False


def _validate_identifier(market: str, symbol: str) -> tuple[str, str]:
    if market not in MARKETS:
        raise ValueError("unsupported market")
    if not isinstance(symbol, str) or not _SYMBOL.fullmatch(symbol.strip()):
        raise ValueError("invalid symbol")
    symbol = symbol.strip()
    is_korean_symbol = bool(re.fullmatch(r"\d{6}", symbol))
    is_korean_index = symbol in {"KS11", "KQ11"}
    if market in {"KOSPI", "KOSDAQ"} and not (is_korean_symbol or is_korean_index):
        raise ValueError("Korean market symbols must contain six digits")
    return market, symbol.upper() if market == "US" else symbol


def _validate_benchmark_symbol(market: str, benchmark_symbol: str) -> str:
    """Require an explicitly supported market/index pair before any DB read."""
    expected = {"KOSPI": "KS11", "KOSDAQ": "KQ11"}
    if market not in MARKETS:
        raise ValueError("unsupported market")
    if market == "US":
        raise ValueError("US benchmark symbol is not configured")
    if benchmark_symbol != expected[market]:
        raise ValueError(f"{market} requires benchmark symbol {expected[market]}")
    return expected[market]


def _validate_benchmark_dates(instrument: AnalysisSnapshot, benchmark: AnalysisSnapshot) -> None:
    """Require every instrument date in its 60-session comparison window."""
    if benchmark.frame.index[-1] < instrument.frame.index[-1]:
        raise InvalidMarketData("benchmark does not cover the instrument's latest date")
    required_dates = instrument.frame.index[-61:]
    if len(required_dates) != 61:
        raise InvalidMarketData("instrument lacks the 60-session comparison window")
    missing = required_dates.difference(benchmark.frame.index)
    if len(missing):
        dates = ", ".join(day.strftime("%Y-%m-%d") for day in missing[:3])
        raise InvalidMarketData(f"benchmark is missing required instrument dates: {dates}")


def _timestamp(value, field: str, required: bool) -> Optional[str]:
    if value is None or not str(value).strip():
        if required:
            raise InvalidMarketData(f"missing {field}")
        return None
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        raise InvalidMarketData(f"invalid {field}") from None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise InvalidMarketData(f"{field} must include a timezone")
    return parsed.isoformat()


def _trade_date(value) -> tuple[str, pd.Timestamp]:
    raw = str(value)
    try:
        parsed = date.fromisoformat(raw)
    except (TypeError, ValueError):
        raise InvalidMarketData("invalid trade_date") from None
    if parsed.isoformat() != raw:
        raise InvalidMarketData("trade_date must use YYYY-MM-DD")
    return raw, pd.Timestamp(parsed)


def _number(value, field: str) -> float:
    if value is None or isinstance(value, bool):
        raise InvalidMarketData(f"missing or invalid {field}")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise InvalidMarketData(f"invalid {field}") from None
    if not math.isfinite(result):
        raise InvalidMarketData(f"non-finite {field}")
    return result


def load_snapshot(
    market: str,
    symbol: str,
    *,
    db_path=None,
    min_bars: int = MIN_RAW_BARS,
) -> AnalysisSnapshot:
    """Read and validate one symbol's V5 bars; performs no network access.

    A snapshot is an analysis input only. ``evaluation_eligible`` remains
    false until a market-specific freshness policy is implemented.
    """
    market, symbol = _validate_identifier(market, symbol)
    if isinstance(min_bars, bool) or not isinstance(min_bars, int) or min_bars < MIN_RAW_BARS:
        raise ValueError(f"min_bars must be an integer >= {MIN_RAW_BARS}")

    # Parameter binding is used for all caller-controlled values. Read rows in
    # deterministic order, then explicitly reject duplicate trade dates.
    with db.connect_db(db_path) as connection:
        rows = connection.execute(
            """SELECT market,symbol,trade_date,open,high,low,close,volume,
                      unit,source,as_of,retrieved_at,is_delayed,quality
               FROM market_bars
               WHERE market=? AND symbol=?
               ORDER BY trade_date ASC""",
            (market, symbol),
        ).fetchall()
    if not rows:
        raise MarketDataNotFound("no V5 market bars found")

    dates: list[pd.Timestamp] = []
    frames: list[dict[str, float]] = []
    provenance: list[BarProvenance] = []
    seen_dates: set[str] = set()
    series_signature = None
    for row in rows:
        trade_day, index_day = _trade_date(row["trade_date"])
        if trade_day in seen_dates:
            raise InvalidMarketData("duplicate trade_date")
        seen_dates.add(trade_day)

        source = row["source"]
        unit = row["unit"]
        quality = row["quality"]
        if not isinstance(source, str) or not source.strip():
            raise InvalidMarketData("missing source")
        if not isinstance(unit, str) or not unit.strip():
            raise InvalidMarketData("missing unit")
        if quality not in {"measured", "estimated"}:
            raise InvalidMarketData("bar quality is not usable")
        as_of = _timestamp(row["as_of"], "as_of", required=True)
        retrieved_at = _timestamp(row["retrieved_at"], "retrieved_at", required=False)
        delayed = row["is_delayed"]
        if delayed not in (0, 1):
            raise InvalidMarketData("invalid is_delayed")

        signature = (source.strip(), unit.strip(), quality)
        if series_signature is None:
            series_signature = signature
        elif signature != series_signature:
            raise InvalidMarketData("inconsistent source, unit or quality across bars")

        values = {column: _number(row[column], column) for column in OHLCV_COLUMNS}
        if any(values[column] <= 0 for column in ("open", "high", "low", "close")):
            raise InvalidMarketData("OHLC prices must be greater than zero")
        if values["volume"] <= 0:
            raise InvalidMarketData("volume must be greater than zero")
        if (values["high"] < values["low"]
                or values["high"] < max(values["open"], values["close"])
                or values["low"] > min(values["open"], values["close"])):
            raise InvalidMarketData("invalid OHLC relationship")

        dates.append(index_day)
        frames.append(values)
        provenance.append(BarProvenance(
            trade_date=trade_day,
            source=source.strip(),
            as_of=as_of,
            retrieved_at=retrieved_at,
            is_delayed=bool(delayed),
            quality=quality,
            unit=unit.strip(),
        ))

    if len(frames) < min_bars:
        raise InvalidMarketData(f"insufficient bars: need at least {min_bars}")

    frame = pd.DataFrame(frames, index=pd.DatetimeIndex(dates, name="date"), columns=OHLCV_COLUMNS)
    if not frame.index.is_monotonic_increasing or frame.index.has_duplicates:
        raise InvalidMarketData("trade dates are not unique and ascending")

    latest = provenance[-1]
    return AnalysisSnapshot(
        market=market,
        symbol=symbol,
        frame=frame,
        source=latest.source,
        as_of=latest.as_of,
        retrieved_at=latest.retrieved_at,
        is_delayed=any(item.is_delayed for item in provenance),
        quality=latest.quality,
        unit=latest.unit,
        bar_provenance=tuple(provenance),
    )


def prepare_engine_inputs(
    market: str,
    symbol: str,
    benchmark_symbol: str,
    *,
    db_path=None,
) -> tuple[AnalysisSnapshot, AnalysisSnapshot]:
    """Load an instrument and benchmark series explicitly from V5 storage."""
    market, symbol = _validate_identifier(market, symbol)
    benchmark_symbol = _validate_benchmark_symbol(market, benchmark_symbol)
    instrument = load_snapshot(market, symbol, db_path=db_path)
    benchmark = load_snapshot(market, benchmark_symbol, db_path=db_path)
    _validate_benchmark_dates(instrument, benchmark)
    return instrument, benchmark


def analyze_snapshot(snapshot: AnalysisSnapshot, benchmark: AnalysisSnapshot, *, engine_module=None, **kwargs):
    """Explicitly invoke the existing pure analysis functions on validated inputs.

    This function performs no fetch, scan, scheduling or alert evaluation.
    """
    if snapshot.market != benchmark.market:
        raise InvalidMarketData("instrument and benchmark markets differ")
    _validate_benchmark_dates(snapshot, benchmark)
    if snapshot.evaluation_eligible is not False:
        raise InvalidMarketData("unexpected evaluation eligibility state")
    if engine_module is None:
        import engine as engine_module
    indicators = engine_module.indicators(snapshot.frame.copy())
    return engine_module.analyze(
        snapshot.symbol,
        snapshot.symbol,
        indicators,
        benchmark.frame[["close"]].copy(),
        **kwargs,
    )
