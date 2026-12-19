"""Persistence helpers for canonical provider records in the isolated v5 DB."""

from typing import Iterable

import db
from .schemas import InvestorFlow, MarketInvestorFlow, MarketBar, ThemeAggregate, ThemeMembership


def _provenance_values(record):
    p = record.provenance
    return (p.source, p.as_of, p.retrieved_at, int(p.is_delayed), p.coverage, p.quality)


def _flow_values(record):
    value = record.metric_value
    original = record.original_value
    return (
        record.metric_code,
        None if value is None else str(value),
        record.unit,
        None if original is None else str(original),
        record.original_unit,
        *_provenance_values(record),
        record.status,
    )


def save_investor_flows(records: Iterable[InvestorFlow], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO investor_flows
            (market,symbol,trade_date,investor_type,metric_code,metric_value,unit,
             original_value,original_unit,source,as_of,retrieved_at,is_delayed,
             coverage,quality,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(market,symbol,trade_date,investor_type,metric_code,source)
            DO UPDATE SET metric_value=excluded.metric_value, unit=excluded.unit,
                original_value=excluded.original_value,
                original_unit=excluded.original_unit, as_of=excluded.as_of,
                retrieved_at=excluded.retrieved_at, is_delayed=excluded.is_delayed,
                coverage=excluded.coverage, quality=excluded.quality,
                status=excluded.status
            WHERE investor_flows.status != 'final'
              AND (excluded.status='final' OR
                   (investor_flows.status='preliminary' AND
                    excluded.status='preliminary' AND excluded.as_of>investor_flows.as_of))""",
            [(
                r.market, r.symbol, r.trade_date, r.investor_type, *_flow_values(r),
            ) for r in records],
        )


def save_market_investor_flows(records: Iterable[MarketInvestorFlow], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO market_investor_flows
            (market,trade_date,investor_type,metric_code,metric_value,unit,
             original_value,original_unit,source,as_of,retrieved_at,is_delayed,
             coverage,quality,status)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(market,trade_date,investor_type,metric_code,source)
            DO UPDATE SET metric_value=excluded.metric_value, unit=excluded.unit,
                original_value=excluded.original_value,
                original_unit=excluded.original_unit, as_of=excluded.as_of,
                retrieved_at=excluded.retrieved_at, is_delayed=excluded.is_delayed,
                coverage=excluded.coverage, quality=excluded.quality,
                status=excluded.status
            WHERE market_investor_flows.status != 'final'
              AND (excluded.status='final' OR
                   (market_investor_flows.status='preliminary' AND
                    excluded.status='preliminary' AND excluded.as_of>market_investor_flows.as_of))""",
            [(
                r.market, r.trade_date, r.investor_type, *_flow_values(r),
            ) for r in records],
        )


def save_bars(records: Iterable[MarketBar], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO market_bars
            (market,symbol,trade_date,open,high,low,close,volume,turnover,currency,
             unit,source,as_of,retrieved_at,is_delayed,coverage,quality)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                r.market, r.symbol, r.trade_date, r.open, r.high, r.low, r.close,
                r.volume, r.turnover, r.currency, r.unit, *_provenance_values(r),
            ) for r in records],
        )


def save_theme_memberships(records: Iterable[ThemeMembership], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO theme_memberships
            (market,theme_id,theme_name,symbol,valid_from,valid_to,source,as_of,
             retrieved_at,is_delayed,coverage)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                r.market, r.theme_id, r.theme_name, r.symbol, r.valid_from,
                r.valid_to, r.provenance.source, r.provenance.as_of,
                r.provenance.retrieved_at, int(r.provenance.is_delayed),
                r.provenance.coverage,
            ) for r in records],
        )


def save_theme_aggregates(records: Iterable[ThemeAggregate], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO theme_aggregates
            (market,theme_id,theme_name,trade_date,flow_kind,aggregate_key,
             constituent_turnover,individual_net_buy,foreign_net_buy,
             institution_net_buy,fund_net_flow,unit,source,as_of,retrieved_at,
             is_delayed,coverage,quality)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                r.market, r.theme_id, r.theme_name, r.trade_date, r.flow_kind,
                r.aggregate_key, r.constituent_turnover, r.individual_net_buy,
                r.foreign_net_buy, r.institution_net_buy, r.fund_net_flow,
                r.unit, *_provenance_values(r),
            ) for r in records],
        )


def get_investor_flows(market: str, symbol: str, start: str, end: str, db_path=None):
    with db.connect_db(db_path) as connection:
        return connection.execute(
            """SELECT * FROM investor_flows
            WHERE market=? AND symbol=? AND trade_date BETWEEN ? AND ?
            ORDER BY trade_date, investor_type, metric_code""",
            (market, symbol, start, end),
        ).fetchall()


def get_market_investor_flows(market: str, start: str, end: str, db_path=None):
    with db.connect_db(db_path) as connection:
        return connection.execute(
            """SELECT * FROM market_investor_flows
            WHERE market=? AND trade_date BETWEEN ? AND ?
            ORDER BY trade_date, investor_type, metric_code""",
            (market, start, end),
        ).fetchall()


def log_provider_error(provider: str, endpoint: str, error_kind: str,
                       occurred_at: str, attempt: int, will_retry: bool,
                       error_code: str = None, db_path=None):
    with db.connect_db(db_path) as connection:
        connection.execute(
            """INSERT INTO provider_errors
            (provider,endpoint,error_kind,error_code,occurred_at,attempt,will_retry)
            VALUES (?,?,?,?,?,?,?)""",
            (provider, endpoint, error_kind, error_code, occurred_at, attempt,
             int(will_retry)),
        )


def persist_provider_error(event, db_path=None):
    """Compatible error sink for ProviderCallManager; excludes tokens/payloads."""
    log_provider_error(
        provider=event.provider,
        endpoint=event.endpoint,
        error_kind=event.error_kind,
        occurred_at=event.occurred_at,
        attempt=event.attempt,
        will_retry=event.will_retry,
        error_code=event.error_code,
        db_path=db_path,
    )


def get_theme_members(market: str, theme_id: str, on_date: str, db_path=None):
    with db.connect_db(db_path) as connection:
        return connection.execute(
            """SELECT * FROM theme_memberships
            WHERE market=? AND theme_id=? AND valid_from<=?
              AND (valid_to IS NULL OR valid_to>=?)
            ORDER BY symbol""",
            (market, theme_id, on_date, on_date),
        ).fetchall()


def get_theme_aggregates(market: str, theme_id: str, trade_date: str, db_path=None):
    with db.connect_db(db_path) as connection:
        return connection.execute(
            """SELECT * FROM theme_aggregates
            WHERE market=? AND theme_id=? AND trade_date=?
            ORDER BY flow_kind, aggregate_key""",
            (market, theme_id, trade_date),
        ).fetchall()
