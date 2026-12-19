"""Isolated TITAN AI 5.0 SQLite schema foundation.

This module is intentionally not imported by server.py. Initializing the v5
database is an explicit operation and never opens, copies, or migrates the
legacy scans database.
"""

import os
import sqlite3
from pathlib import Path
from typing import Union


SCHEMA_VERSION = 4
DEFAULT_DB_PATH = Path(__file__).resolve().with_name("titan-ai-5.0.sqlite3")
PathLike = Union[str, os.PathLike]

_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS entitlements (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    plan TEXT NOT NULL DEFAULT 'FREE' CHECK (plan IN ('FREE', 'PRO')),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'inactive', 'pending', 'expired')),
    source TEXT NOT NULL DEFAULT 'system'
        CHECK (source IN ('system', 'admin', 'subscription')),
    starts_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    ends_at TEXT,
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS watchlists (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS watchlist_items (
    watchlist_id TEXT NOT NULL REFERENCES watchlists(id) ON DELETE CASCADE,
    market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ', 'US')),
    symbol TEXT NOT NULL CHECK (length(trim(symbol)) > 0),
    added_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    PRIMARY KEY (watchlist_id, market, symbol)
);

CREATE TABLE IF NOT EXISTS saved_searches (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    filter_schema_version INTEGER NOT NULL DEFAULT 1 CHECK (filter_schema_version > 0),
    filters_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (user_id, name)
);

CREATE TABLE IF NOT EXISTS alerts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    rule_schema_version INTEGER NOT NULL DEFAULT 1 CHECK (rule_schema_version > 0),
    rule_json TEXT NOT NULL,
    is_enabled INTEGER NOT NULL DEFAULT 1 CHECK (is_enabled IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE INDEX IF NOT EXISTS idx_watchlists_user ON watchlists(user_id);
CREATE INDEX IF NOT EXISTS idx_saved_searches_user ON saved_searches(user_id);
CREATE INDEX IF NOT EXISTS idx_alerts_user_enabled ON alerts(user_id, is_enabled);

CREATE TRIGGER IF NOT EXISTS users_default_free_entitlement
AFTER INSERT ON users
BEGIN
    INSERT INTO entitlements(user_id, plan, status, source)
    VALUES (NEW.id, 'FREE', 'active', 'system');
END;
"""

# Each migration is applied in order and recorded only after its SQL succeeds.
# Version 1 is the isolated account/watchlist schema; version 2 adds market
# data, version 3 normalizes investor measures, and version 4 adds sessions.
_MIGRATIONS = {
    2: """
    CREATE TABLE IF NOT EXISTS investor_flows (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        symbol TEXT NOT NULL CHECK (length(trim(symbol)) > 0),
        trade_date TEXT NOT NULL,
        investor_type TEXT NOT NULL CHECK (
            investor_type IN ('individual', 'foreign', 'institution')
        ),
        net_buy REAL,
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        PRIMARY KEY (market, symbol, trade_date, investor_type, source),
        CHECK ((quality = 'missing' AND net_buy IS NULL) OR
               (quality != 'missing' AND net_buy IS NOT NULL))
    );
    CREATE INDEX IF NOT EXISTS idx_investor_flows_lookup
        ON investor_flows(market, symbol, trade_date DESC, investor_type);
    CREATE INDEX IF NOT EXISTS idx_investor_flows_market_date
        ON investor_flows(market, trade_date DESC, investor_type);

    CREATE TABLE IF NOT EXISTS market_investor_flows (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        trade_date TEXT NOT NULL,
        investor_type TEXT NOT NULL CHECK (
            investor_type IN ('individual', 'foreign', 'institution')
        ),
        net_buy REAL,
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        PRIMARY KEY (market, trade_date, investor_type, source),
        CHECK ((quality = 'missing' AND net_buy IS NULL) OR
               (quality != 'missing' AND net_buy IS NOT NULL))
    );
    CREATE INDEX IF NOT EXISTS idx_market_investor_flows_date
        ON market_investor_flows(market, trade_date DESC, investor_type);

    CREATE TABLE IF NOT EXISTS theme_memberships (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        theme_id TEXT NOT NULL CHECK (length(trim(theme_id)) > 0),
        theme_name TEXT NOT NULL CHECK (length(trim(theme_name)) > 0),
        symbol TEXT NOT NULL CHECK (length(trim(symbol)) > 0),
        valid_from TEXT NOT NULL,
        valid_to TEXT,
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        PRIMARY KEY (market, theme_id, symbol, valid_from, source),
        CHECK (valid_to IS NULL OR valid_to >= valid_from)
    );
    CREATE INDEX IF NOT EXISTS idx_theme_memberships_lookup
        ON theme_memberships(market, theme_id, valid_from DESC);
    CREATE INDEX IF NOT EXISTS idx_theme_memberships_symbol
        ON theme_memberships(market, symbol, valid_from DESC);

    CREATE TABLE IF NOT EXISTS theme_aggregates (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        theme_id TEXT NOT NULL CHECK (length(trim(theme_id)) > 0),
        theme_name TEXT NOT NULL CHECK (length(trim(theme_name)) > 0),
        trade_date TEXT NOT NULL,
        flow_kind TEXT NOT NULL CHECK (
            flow_kind IN ('constituent_aggregate', 'fund_flow')
        ),
        aggregate_key TEXT NOT NULL CHECK (length(trim(aggregate_key)) > 0),
        constituent_turnover REAL,
        individual_net_buy REAL,
        foreign_net_buy REAL,
        institution_net_buy REAL,
        fund_net_flow REAL,
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        PRIMARY KEY (market, theme_id, trade_date, flow_kind, aggregate_key, source),
        CHECK (
            (flow_kind = 'constituent_aggregate' AND fund_net_flow IS NULL) OR
            (flow_kind = 'fund_flow' AND
             constituent_turnover IS NULL AND individual_net_buy IS NULL AND
             foreign_net_buy IS NULL AND institution_net_buy IS NULL AND
             (fund_net_flow IS NOT NULL OR quality = 'missing'))
        ),
        CHECK (quality != 'missing' OR (
            constituent_turnover IS NULL AND individual_net_buy IS NULL AND
            foreign_net_buy IS NULL AND institution_net_buy IS NULL AND
            fund_net_flow IS NULL
        ))
    );
    CREATE INDEX IF NOT EXISTS idx_theme_aggregates_lookup
        ON theme_aggregates(market, theme_id, trade_date DESC, flow_kind);

    CREATE TABLE IF NOT EXISTS market_bars (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ', 'US')),
        symbol TEXT NOT NULL CHECK (length(trim(symbol)) > 0),
        trade_date TEXT NOT NULL,
        open REAL,
        high REAL,
        low REAL,
        close REAL,
        volume REAL,
        turnover REAL,
        currency TEXT NOT NULL CHECK (length(trim(currency)) > 0),
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        PRIMARY KEY (market, symbol, trade_date, source),
        CHECK (high IS NULL OR low IS NULL OR high >= low),
        CHECK (quality != 'missing' OR (
            open IS NULL AND high IS NULL AND low IS NULL AND close IS NULL AND
            volume IS NULL AND turnover IS NULL
        ))
    );
    CREATE INDEX IF NOT EXISTS idx_market_bars_lookup
        ON market_bars(market, symbol, trade_date DESC);
    """,
    3: """
    ALTER TABLE investor_flows RENAME TO investor_flows_v2;
    CREATE TABLE investor_flows (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        symbol TEXT NOT NULL CHECK (length(trim(symbol)) > 0),
        trade_date TEXT NOT NULL,
        investor_type TEXT NOT NULL CHECK (
            investor_type IN ('individual', 'foreign', 'institution')
        ),
        metric_code TEXT NOT NULL CHECK (length(trim(metric_code)) > 0),
        metric_value TEXT,
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        original_value TEXT,
        original_unit TEXT NOT NULL CHECK (length(trim(original_unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        status TEXT NOT NULL CHECK (
            status IN ('preliminary', 'final', 'missing', 'unavailable', 'error')
        ),
        PRIMARY KEY (market, symbol, trade_date, investor_type, metric_code, source),
        CHECK (
            (status IN ('preliminary', 'final') AND metric_value IS NOT NULL AND
             original_value IS NOT NULL AND quality IN ('measured', 'estimated')) OR
            (status IN ('missing', 'unavailable', 'error') AND
             metric_value IS NULL AND original_value IS NULL AND quality = 'missing')
        )
    );
    INSERT INTO investor_flows
    (market,symbol,trade_date,investor_type,metric_code,metric_value,unit,
     original_value,original_unit,source,as_of,retrieved_at,is_delayed,coverage,
     quality,status)
    SELECT market,symbol,trade_date,investor_type,'net_buy',
           CASE WHEN net_buy IS NULL THEN NULL ELSE CAST(net_buy AS TEXT) END,
           unit,
           CASE WHEN net_buy IS NULL THEN NULL ELSE CAST(net_buy AS TEXT) END,
           unit,source,as_of,retrieved_at,is_delayed,coverage,quality,
           CASE WHEN quality='missing' THEN 'missing' ELSE 'preliminary' END
    FROM investor_flows_v2;
    DROP TABLE investor_flows_v2;
    CREATE INDEX idx_investor_flows_lookup
        ON investor_flows(market, symbol, trade_date DESC, investor_type, metric_code);
    CREATE INDEX idx_investor_flows_market_date
        ON investor_flows(market, trade_date DESC, investor_type, metric_code);

    ALTER TABLE market_investor_flows RENAME TO market_investor_flows_v2;
    CREATE TABLE market_investor_flows (
        market TEXT NOT NULL CHECK (market IN ('KOSPI', 'KOSDAQ')),
        trade_date TEXT NOT NULL,
        investor_type TEXT NOT NULL CHECK (
            investor_type IN ('individual', 'foreign', 'institution')
        ),
        metric_code TEXT NOT NULL CHECK (length(trim(metric_code)) > 0),
        metric_value TEXT,
        unit TEXT NOT NULL CHECK (length(trim(unit)) > 0),
        original_value TEXT,
        original_unit TEXT NOT NULL CHECK (length(trim(original_unit)) > 0),
        source TEXT NOT NULL CHECK (length(trim(source)) > 0),
        as_of TEXT NOT NULL,
        retrieved_at TEXT NOT NULL,
        is_delayed INTEGER NOT NULL CHECK (is_delayed IN (0, 1)),
        coverage TEXT NOT NULL,
        quality TEXT NOT NULL CHECK (quality IN ('measured', 'estimated', 'missing')),
        status TEXT NOT NULL CHECK (
            status IN ('preliminary', 'final', 'missing', 'unavailable', 'error')
        ),
        PRIMARY KEY (market, trade_date, investor_type, metric_code, source),
        CHECK (
            (status IN ('preliminary', 'final') AND metric_value IS NOT NULL AND
             original_value IS NOT NULL AND quality IN ('measured', 'estimated')) OR
            (status IN ('missing', 'unavailable', 'error') AND
             metric_value IS NULL AND original_value IS NULL AND quality = 'missing')
        )
    );
    INSERT INTO market_investor_flows
    (market,trade_date,investor_type,metric_code,metric_value,unit,original_value,
     original_unit,source,as_of,retrieved_at,is_delayed,coverage,quality,status)
    SELECT market,trade_date,investor_type,'net_buy',
           CASE WHEN net_buy IS NULL THEN NULL ELSE CAST(net_buy AS TEXT) END,
           unit,
           CASE WHEN net_buy IS NULL THEN NULL ELSE CAST(net_buy AS TEXT) END,
           unit,source,as_of,retrieved_at,is_delayed,coverage,quality,
           CASE WHEN quality='missing' THEN 'missing' ELSE 'preliminary' END
    FROM market_investor_flows_v2;
    DROP TABLE market_investor_flows_v2;
    CREATE INDEX idx_market_investor_flows_date
        ON market_investor_flows(market, trade_date DESC, investor_type, metric_code);

    CREATE TABLE provider_errors (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        provider TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        error_kind TEXT NOT NULL,
        error_code TEXT,
        occurred_at TEXT NOT NULL,
        attempt INTEGER NOT NULL CHECK (attempt > 0),
        will_retry INTEGER NOT NULL CHECK (will_retry IN (0, 1))
    );
    CREATE INDEX idx_provider_errors_time ON provider_errors(provider, occurred_at DESC);
    """,
    4: """
    ALTER TABLE users ADD COLUMN username TEXT;
    UPDATE users
       SET username = 'legacy-' || lower(hex(id))
     WHERE username IS NULL;
    CREATE UNIQUE INDEX idx_users_username ON users(username COLLATE NOCASE);

    CREATE TABLE sessions (
        id TEXT PRIMARY KEY,
        user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        token_hash TEXT NOT NULL UNIQUE CHECK (length(token_hash) = 64),
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        revoked_at TEXT
    );
    CREATE INDEX idx_sessions_user_expires ON sessions(user_id, expires_at);

    CREATE TABLE auth_rate_limits (
        bucket_key TEXT PRIMARY KEY,
        window_started_at INTEGER NOT NULL,
        attempts INTEGER NOT NULL CHECK (attempts >= 0),
        blocked_until INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_auth_rate_limits_blocked ON auth_rate_limits(blocked_until);
    CREATE INDEX idx_auth_rate_limits_window ON auth_rate_limits(window_started_at);
    """,
}


def _legacy_db_path():
    """Resolve the v4 path for collision checks only; never open it."""
    return Path(os.getenv("TITAN_DB", "titan.db")).expanduser().resolve()


def get_db_path(db_path: PathLike = None) -> Path:
    """Return the v5 path and reject accidental reuse of the v4 DB path."""
    if db_path is None:
        configured = os.getenv("TITAN_DB_V5")
        selected = Path(configured).expanduser() if configured else DEFAULT_DB_PATH
    else:
        selected = Path(db_path).expanduser()

    resolved = selected.resolve()
    if resolved == _legacy_db_path():
        raise ValueError("TITAN_DB_V5 must not share the legacy TITAN_DB path")
    return resolved


def connect_db(db_path: PathLike = None) -> sqlite3.Connection:
    """Connect only to the explicitly selected v5 database."""
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=10.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    return connection


def initialize_db(db_path: PathLike = None) -> Path:
    """Create the v5 schema at its isolated path; never migrates v4 data."""
    path = get_db_path(db_path)
    connection = connect_db(path)
    try:
        current_version = connection.execute("PRAGMA user_version").fetchone()[0]
        if current_version > SCHEMA_VERSION:
            raise RuntimeError(
                f"Database schema {current_version} is newer than supported "
                f"schema {SCHEMA_VERSION}"
            )
        if current_version == 0:
            connection.executescript(_SCHEMA)
            connection.execute(
                "INSERT OR IGNORE INTO schema_migrations(version) VALUES (1)"
            )
            current_version = 1
        for version in range(current_version + 1, SCHEMA_VERSION + 1):
            sql = _MIGRATIONS.get(version)
            if sql is None:
                raise RuntimeError(f"Missing database migration {version}")
            connection.executescript("BEGIN IMMEDIATE;\n" + sql)
            connection.execute(
                "INSERT INTO schema_migrations(version) VALUES (?)", (version,)
            )
            connection.commit()
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return path
