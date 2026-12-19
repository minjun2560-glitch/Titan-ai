import sqlite3

import pytest

import db


EXPECTED_TABLES = {
    "schema_migrations",
    "users",
    "entitlements",
    "watchlists",
    "watchlist_items",
    "saved_searches",
    "alerts",
    "investor_flows",
    "market_investor_flows",
    "theme_memberships",
    "theme_aggregates",
    "market_bars",
    "sessions",
    "auth_rate_limits",
}


def table_names(path):
    with sqlite3.connect(path) as connection:
        return {
            row[0]
            for row in connection.execute(
                "select name from sqlite_master where type='table'"
            )
        }


def test_v5_database_initializes_separate_future_account_tables(tmp_path):
    legacy_path = tmp_path / "v41-scans.sqlite3"
    v5_path = tmp_path / "titan-v5.sqlite3"
    with sqlite3.connect(legacy_path) as connection:
        connection.execute("create table scans(market text primary key)")

    db.initialize_db(v5_path)

    assert EXPECTED_TABLES <= table_names(v5_path)
    assert "scans" not in table_names(v5_path)
    assert table_names(legacy_path) == {"scans"}


def test_v5_schema_initialization_is_idempotent(tmp_path):
    path = tmp_path / "titan-v5.sqlite3"

    db.initialize_db(path)
    db.initialize_db(path)

    with sqlite3.connect(path) as connection:
        assert connection.execute("pragma user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert connection.execute("select count(*) from schema_migrations").fetchone()[0] == db.SCHEMA_VERSION


def test_watchlist_items_require_owner_and_valid_market(tmp_path):
    path = tmp_path / "titan-v5.sqlite3"
    db.initialize_db(path)
    with db.connect_db(path) as connection:
        connection.execute(
            "insert into users(id,email,password_hash) values(?,?,?)",
            ("u1", "one@example.com", "test-hash"),
        )
        entitlement = connection.execute(
            "select plan,status,source from entitlements where user_id=?", ("u1",)
        ).fetchone()
        assert tuple(entitlement) == ("FREE", "active", "system")
        connection.execute(
            "insert into watchlists(id,user_id,name) values(?,?,?)",
            ("w1", "u1", "Core"),
        )
        connection.execute(
            "insert into watchlist_items(watchlist_id,market,symbol) values(?,?,?)",
            ("w1", "US", "AAPL"),
        )

        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "insert into watchlist_items(watchlist_id,market,symbol) values(?,?,?)",
                ("w1", "INVALID", "X"),
            )


def test_v5_path_refuses_to_equal_legacy_titan_db(tmp_path, monkeypatch):
    legacy_path = tmp_path / "legacy.sqlite3"
    monkeypatch.setenv("TITAN_DB", str(legacy_path))
    monkeypatch.setenv("TITAN_DB_V5", str(legacy_path))

    with pytest.raises(ValueError, match="must not share"):
        db.get_db_path()


def test_user_email_is_case_insensitive_and_owned_rows_cascade(tmp_path):
    path = tmp_path / "titan-v5.sqlite3"
    db.initialize_db(path)
    with db.connect_db(path) as connection:
        user_columns = {
            row[1] for row in connection.execute("pragma table_info(users)")
        }
        assert "password_hash" in user_columns
        assert "password" not in user_columns

        connection.execute(
            "insert into users(id,email,password_hash) values(?,?,?)",
            ("u1", "one@example.com", "encoded-hash"),
        )
        connection.execute(
            "insert into watchlists(id,user_id,name) values(?,?,?)",
            ("w1", "u1", "Core"),
        )
        connection.execute(
            "insert into saved_searches(id,user_id,name,filters_json) values(?,?,?,?)",
            ("s1", "u1", "Momentum", "{}"),
        )
        connection.execute(
            "insert into alerts(id,user_id,name,rule_json) values(?,?,?,?)",
            ("a1", "u1", "Breakout", "{}"),
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                "insert into users(id,email,password_hash) values(?,?,?)",
                ("u2", "ONE@example.com", "other-hash"),
            )

        connection.execute("delete from users where id=?", ("u1",))

        assert connection.execute("select count(*) from entitlements").fetchone()[0] == 0
        assert connection.execute("select count(*) from watchlists").fetchone()[0] == 0
        assert connection.execute("select count(*) from saved_searches").fetchone()[0] == 0
        assert connection.execute("select count(*) from alerts").fetchone()[0] == 0


def test_database_rejects_schema_version_from_the_future(tmp_path):
    path = tmp_path / "future-schema.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("create table sentinel(id integer primary key)")
        connection.execute("pragma user_version = 99")

    with pytest.raises(RuntimeError, match="newer than supported"):
        db.initialize_db(path)

    assert table_names(path) == {"sentinel"}


def test_v1_database_migrates_to_v2_idempotently(tmp_path):
    path = tmp_path / "v1.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(db._SCHEMA)
        connection.execute("insert into schema_migrations(version) values (1)")
        connection.execute("pragma user_version = 1")
        connection.commit()

    db.initialize_db(path)
    db.initialize_db(path)

    with db.connect_db(path) as connection:
        assert connection.execute("pragma user_version").fetchone()[0] == db.SCHEMA_VERSION
        assert [row[0] for row in connection.execute(
            "select version from schema_migrations order by version"
        )] == [1, 2, 3, 4]


def test_v2_investor_flow_rows_are_preserved_without_guessing_finality(tmp_path):
    path = tmp_path / "v2-with-flows.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(db._SCHEMA)
        connection.execute("insert into schema_migrations(version) values (1)")
        connection.execute("pragma user_version = 1")
        connection.commit()
        connection.executescript("BEGIN IMMEDIATE;\n" + db._MIGRATIONS[2])
        connection.execute("insert into schema_migrations(version) values (2)")
        connection.execute(
            """insert into investor_flows
            (market,symbol,trade_date,investor_type,net_buy,unit,source,as_of,
             retrieved_at,is_delayed,coverage,quality)
            values ('KOSPI','005930','2025-03-04','foreign',123.5,'KRW',
                    'legacy-provider','2025-03-04T06:30:00Z',
                    '2025-03-04T06:31:00Z',1,'legacy-coverage','measured')"""
        )
        connection.execute(
            """insert into market_investor_flows
            (market,trade_date,investor_type,net_buy,unit,source,as_of,
             retrieved_at,is_delayed,coverage,quality)
            values ('KOSDAQ','2025-03-04','individual',NULL,'KRW',
                    'legacy-provider','2025-03-04T06:30:00Z',
                    '2025-03-04T06:31:00Z',1,'legacy-coverage','missing')"""
        )
        connection.execute("pragma user_version = 2")
        connection.commit()

    db.initialize_db(path)
    with db.connect_db(path) as connection:
        stock = connection.execute("select * from investor_flows").fetchone()
        market = connection.execute("select * from market_investor_flows").fetchone()
        assert stock["metric_code"] == "net_buy"
        assert stock["metric_value"] == "123.5"
        assert stock["original_unit"] == "KRW"
        assert stock["status"] == "preliminary"
        assert stock["source"] == "legacy-provider"
        assert market["metric_value"] is None
        assert market["status"] == "missing"


def test_v3_migration_adds_username_and_sessions_without_losing_accounts(tmp_path):
    path = tmp_path / "v3-account.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.executescript(db._SCHEMA)
        connection.execute("insert into schema_migrations(version) values (1)")
        connection.execute("pragma user_version = 1")
        connection.commit()
        for version in (2, 3):
            connection.executescript("BEGIN IMMEDIATE;\n" + db._MIGRATIONS[version])
            connection.execute("insert into schema_migrations(version) values (?)", (version,))
            connection.commit()
        connection.execute(
            "insert into users(id,email,password_hash) values(?,?,?)",
            ("legacy-id", "legacy@example.invalid", "argon-hash"),
        )
        connection.execute("pragma user_version = 3")
        connection.commit()

    db.initialize_db(path)
    db.initialize_db(path)
    with db.connect_db(path) as connection:
        user = connection.execute("select * from users where id='legacy-id'").fetchone()
        assert user["username"] == "legacy-6c65676163792d6964"
        assert user["password_hash"] == "argon-hash"
        assert connection.execute("pragma user_version").fetchone()[0] == 4
        assert connection.execute("select count(*) from sessions").fetchone()[0] == 0
