"""Persistence helpers for canonical provider records in the isolated v5 DB."""

from typing import Iterable, Sequence

import db
from .schemas import InvestorFlow, MarketInvestorFlow, MarketBar, ThemeAggregate, ThemeMembership


def _provenance_values(record):
    p = record.provenance
    return (p.source, p.as_of, p.retrieved_at, int(p.is_delayed), p.coverage, p.quality)


def save_investor_flows(records: Iterable[InvestorFlow], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO investor_flows
            (market,symbol,trade_date,investor_type,net_buy,unit,source,as_of,
             retrieved_at,is_delayed,coverage,quality)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                r.market, r.symbol, r.trade_date, r.investor_type, r.net_buy,
                r.unit, *_provenance_values(r),
            ) for r in records],
        )


def save_market_investor_flows(records: Iterable[MarketInvestorFlow], db_path=None):
    with db.connect_db(db_path) as connection:
        connection.executemany(
            """INSERT INTO market_investor_flows
            (market,trade_date,investor_type,net_buy,unit,source,as_of,
             retrieved_at,is_delayed,coverage,quality)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            [(
                r.market, r.trade_date, r.investor_type, r.net_buy, r.unit,
                *_provenance_values(r),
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
            ORDER BY trade_date, investor_type""",
            (market, symbol, start, end),
        ).fetchall()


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
