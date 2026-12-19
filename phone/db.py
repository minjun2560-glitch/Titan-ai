"""Isolated TITAN AI 5.0 SQLite schema foundation.

This module is intentionally not imported by server.py. Initializing the v5
database is an explicit operation and never opens, copies, or migrates the
legacy scans database.
"""

import os
import sqlite3
from pathlib import Path
from typing import Union


SCHEMA_VERSION = 1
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
        connection.executescript(_SCHEMA)
        connection.execute(
            "INSERT OR IGNORE INTO schema_migrations(version) VALUES (?)",
            (SCHEMA_VERSION,),
        )
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return path
