from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import threading

import pytest

import db
from providers import (
    DataProvenance, FundFlowProvider, InvestorFlow, InvestorFlowProvider,
    MarketBar, MarketInvestorFlow, MarketPriceProvider, ThemeAggregate,
    ThemeMembership, ThemeProvider, repository,
)
from providers.runtime import (
    ProviderCallManager, ProviderConfigurationError, ProviderPolicy,
    ProviderRateLimitError, TransientProviderError,
)


def provenance(*, quality="measured"):
    return DataProvenance(
        source="mock-fixture",
        as_of="2025-03-04T06:30:00+00:00",
        retrieved_at="2025-03-04T06:31:00+00:00",
        is_delayed=True,
        coverage="fixture:KOSPI:2025-03-04",
        quality=quality,
    )


class MockMarketProvider:
    """Deterministic fixture provider used only by tests."""

    def fetch_stock_flows(self, market, symbols, start, end):
        assert market == "KOSPI"
        return [
            InvestorFlow.from_source(market, symbol, start, "foreign", metric,
                                     value, source_unit, provenance(), "final")
            for symbol in symbols
            for metric, value, source_unit in (
                ("net_quantity", "12.5", "천주"),
                ("net_amount", "218525.716", "천원"),
            )
        ]

    def fetch_market_flows(self, market, start, end):
        return [MarketInvestorFlow.from_source(
            market, start, "foreign", "net_amount", None, "백만원",
            provenance(quality="missing"), "missing",
        )]

    def fetch_bars(self, market, symbols, start, end):
        return [MarketBar(market, symbol, start, "KRW", "shares", provenance(),
                          close=1000, volume=20, turnover=20000)
                for symbol in symbols]

    def fetch_memberships(self, market):
        return [ThemeMembership(market, "semis", "Semiconductors", "005930",
                                "2025-01-01", None, provenance())]

    def fetch_constituent_aggregates(self, market, trade_date):
        return [ThemeAggregate(market, "semis", "Semiconductors", trade_date,
                               "constituent_aggregate", "all-members", "KRW",
                               provenance(), constituent_turnover=3000000,
                               foreign_net_buy=1200000)]

    def fetch_fund_flows(self, market, trade_date):
        return [ThemeAggregate(market, "semis", "Semiconductors", trade_date,
                               "fund_flow", "ETF:1234", "KRW", provenance(),
                               fund_net_flow=500000)]


@pytest.fixture
def market_db(tmp_path):
    path = tmp_path / "market.sqlite3"
    db.initialize_db(path)
    return path


def test_provider_contracts_and_mock_provider(market_db):
    provider = MockMarketProvider()
    assert isinstance(provider, InvestorFlowProvider)
    assert isinstance(provider, MarketPriceProvider)
    assert isinstance(provider, ThemeProvider)
    assert isinstance(provider, FundFlowProvider)

    flows = provider.fetch_stock_flows("KOSPI", ["005930"], "2025-03-04", "2025-03-04")
    repository.save_investor_flows(flows, market_db)
    rows = repository.get_investor_flows("KOSPI", "005930", "2025-03-04", "2025-03-04", market_db)
    assert {row["metric_code"] for row in rows} == {"net_quantity", "net_amount"}
    quantity = next(row for row in rows if row["metric_code"] == "net_quantity")
    amount = next(row for row in rows if row["metric_code"] == "net_amount")
    assert quantity["metric_value"] == "12500.0"
    assert quantity["unit"] == "shares"
    assert quantity["original_value"] == "12.5"
    assert quantity["original_unit"] == "천주"
    assert amount["metric_value"] == "218525716.000"
    assert amount["unit"] == "KRW"
    assert amount["original_value"] == "218525.716"
    assert amount["original_unit"] == "천원"
    assert amount["source"] == "mock-fixture"
    assert amount["as_of"] == "2025-03-04T06:30:00+00:00"
    assert amount["retrieved_at"] == "2025-03-04T06:31:00+00:00"
    assert amount["is_delayed"] == 1


def test_duplicate_metric_is_blocked_but_quantity_and_amount_coexist(market_db):
    repository.save_investor_flows(
        MockMarketProvider().fetch_stock_flows("KOSPI", ["005930"], "2025-03-04", "2025-03-04"),
        market_db,
    )
    with db.connect_db(market_db) as connection:
        assert connection.execute("select count(*) from investor_flows").fetchone()[0] == 2
        original = connection.execute("select * from investor_flows limit 1").fetchone()
        with pytest.raises(db.sqlite3.IntegrityError):
            connection.execute(
                """insert into investor_flows
                (market,symbol,trade_date,investor_type,metric_code,metric_value,
                 unit,original_value,original_unit,source,as_of,retrieved_at,
                 is_delayed,coverage,quality,status)
                values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                tuple(original),
            )


def test_market_is_part_of_stock_flow_key_and_market_scope_is_separate(market_db):
    records = [
        InvestorFlow.from_source(market, "000001", "2025-03-04", "individual",
                                 "net_quantity", amount, "shares", provenance(), "final")
        for market, amount in (("KOSPI", 10), ("KOSDAQ", -20))
    ]
    repository.save_investor_flows(records, market_db)
    assert repository.get_investor_flows("KOSPI", "000001", "2025-03-04", "2025-03-04", market_db)[0]["metric_value"] == "10"
    assert repository.get_investor_flows("KOSDAQ", "000001", "2025-03-04", "2025-03-04", market_db)[0]["metric_value"] == "-20"

    market_flow = MockMarketProvider().fetch_market_flows("KOSPI", "2025-03-04", "2025-03-04")[0]
    market_quantity = MarketInvestorFlow.from_source(
        "KOSPI", "2025-03-04", "foreign", "net_quantity", 500,
        "shares", provenance(), "final",
    )
    repository.save_market_investor_flows([market_flow, market_quantity], market_db)
    market_rows = repository.get_market_investor_flows(
        "KOSPI", "2025-03-04", "2025-03-04", market_db,
    )
    assert {row["metric_code"] for row in market_rows} == {"net_amount", "net_quantity"}
    market_row = next(row for row in market_rows if row["metric_code"] == "net_amount")
    assert market_row["metric_value"] is None
    assert market_row["status"] == "missing"
    assert market_row["original_unit"] == "백만원"


def test_final_flow_replaces_preliminary_but_is_never_downgraded(market_db):
    preliminary = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_quantity", "100",
        "shares", provenance(), "preliminary",
    )
    final = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_quantity", "80",
        "shares", provenance(), "final",
    )
    later_preliminary = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_quantity", "120",
        "shares", provenance(), "preliminary",
    )
    repository.save_investor_flows([preliminary], market_db)
    repository.save_investor_flows([final], market_db)
    repository.save_investor_flows([later_preliminary], market_db)
    row = repository.get_investor_flows("KOSPI", "005930", "2025-03-04", "2025-03-04", market_db)[0]
    assert row["metric_value"] == "80"
    assert row["status"] == "final"


def test_missing_and_unavailable_are_distinct_and_have_null_values(market_db):
    missing = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_amount", None,
        "KRW", provenance(quality="missing"), "missing",
    )
    unavailable = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_quantity", None,
        "shares", provenance(quality="missing"), "unavailable",
    )
    repository.save_investor_flows([missing, unavailable], market_db)
    rows = repository.get_investor_flows("KOSPI", "005930", "2025-03-04", "2025-03-04", market_db)
    assert {row["status"] for row in rows} == {"missing", "unavailable"}
    assert all(row["metric_value"] is None and row["original_value"] is None for row in rows)


def test_error_status_is_stored_without_fabricated_measurement(market_db):
    record = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_amount", None,
        "KRW", provenance(quality="missing"), "error",
    )
    repository.save_investor_flows([record], market_db)
    row = repository.get_investor_flows(
        "KOSPI", "005930", "2025-03-04", "2025-03-04", market_db,
    )[0]
    assert row["status"] == "error"
    assert row["metric_value"] is None


def test_runtime_error_sink_persists_sanitized_provider_failure(market_db):
    manager = ProviderCallManager(
        {"mock": ProviderPolicy(enabled=True, requests_per_second=100,
                                 max_retries=0)},
        sleep=lambda _: None,
        error_sink=lambda event: repository.persist_provider_error(event, market_db),
    )

    with pytest.raises(TransientProviderError):
        manager.call(
            "mock", "investor-flows", {"market": "KOSPI"},
            lambda: (_ for _ in ()).throw(TransientProviderError("test failure", code="TMO")),
        )

    with db.connect_db(market_db) as connection:
        row = connection.execute("select * from provider_errors").fetchone()
    assert row["provider"] == "mock"
    assert row["endpoint"] == "investor-flows"
    assert row["error_code"] == "TMO"
    assert row["attempt"] == 1
    assert row["will_retry"] == 0


def test_theme_membership_and_distinct_theme_flow_kinds(market_db):
    provider = MockMarketProvider()
    repository.save_theme_memberships(provider.fetch_memberships("KOSPI"), market_db)
    rows = repository.get_theme_members("KOSPI", "semis", "2025-02-01", market_db)
    assert [row["symbol"] for row in rows] == ["005930"]
    assert repository.get_theme_members("KOSPI", "semis", "2024-12-31", market_db) == []

    aggregates = provider.fetch_constituent_aggregates("KOSPI", "2025-03-04")
    aggregates += provider.fetch_fund_flows("KOSPI", "2025-03-04")
    repository.save_theme_aggregates(aggregates, market_db)
    result = repository.get_theme_aggregates("KOSPI", "semis", "2025-03-04", market_db)
    by_kind = {row["flow_kind"]: row for row in result}
    assert by_kind["constituent_aggregate"]["fund_net_flow"] is None
    assert by_kind["fund_flow"]["constituent_turnover"] is None


def test_us_bars_supported_without_us_investor_flow(market_db):
    bar = MarketBar("US", "AAPL", "2025-03-04", "USD", "shares", provenance(),
                    close=220, volume=100, turnover=22000)
    repository.save_bars([bar], market_db)
    with db.connect_db(market_db) as connection:
        assert connection.execute("select close from market_bars where market='US'").fetchone()[0] == 220
    us_flow = InvestorFlow.from_source(
        "US", "AAPL", "2025-03-04", "foreign", "net_quantity", "1", "shares",
        provenance(), "final",
    )
    with pytest.raises(db.sqlite3.IntegrityError):
        repository.save_investor_flows([us_flow], market_db)


def test_unit_conversion_is_decimal_exact():
    amount, unit = InvestorFlow.from_source(
        "KOSPI", "005930", "2025-03-04", "foreign", "net_amount",
        "218525.716", "천원", provenance(), "final",
    ).metric_value, "KRW"
    assert amount == Decimal("218525716.000")
    assert unit == "KRW"


def test_provider_call_limiter_is_independent_and_configuration_guarded():
    now = [0.0]
    waits = []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    policy = ProviderPolicy(enabled=True, requests_per_second=2, jitter_fraction=0)
    manager = ProviderCallManager({"hana": policy, "kis": ProviderPolicy(enabled=False)},
                                 clock=lambda: now[0], sleep=sleep)
    manager.call("hana", "flow", {"symbol": "005930"}, lambda: "one", cache_ttl_seconds=0)
    manager.call("hana", "flow", {"symbol": "000660"}, lambda: "two", cache_ttl_seconds=0)
    assert waits == [0.5]
    with pytest.raises(ProviderConfigurationError):
        manager.call("kis", "flow", {}, lambda: None)


def test_retries_are_bounded_exponential_and_recorded():
    waits = []
    attempts = [0]
    manager = ProviderCallManager(
        {"mock": ProviderPolicy(enabled=True, requests_per_second=100,
                                 max_retries=2, base_backoff_seconds=0.25,
                                 max_backoff_seconds=1, jitter_fraction=0)},
        sleep=waits.append,
    )

    def operation():
        attempts[0] += 1
        if attempts[0] < 3:
            raise TransientProviderError("temporary", code="TEMP")
        return "ok"

    assert manager.call("mock", "stock-flow", {"market": "KOSPI"}, operation) == "ok"
    assert attempts[0] == 3
    assert 0.25 in waits and 0.5 in waits
    assert [event.will_retry for event in manager.error_events] == [True, True]


def test_rate_limit_retry_after_and_error_without_retry():
    waits = []
    attempts = [0]
    manager = ProviderCallManager(
        {"mock": ProviderPolicy(enabled=True, requests_per_second=100,
                                 max_retries=1, jitter_fraction=0)},
        sleep=waits.append,
    )

    def limited():
        attempts[0] += 1
        if attempts[0] == 1:
            raise ProviderRateLimitError(retry_after=3, code="429")
        return "ok"

    assert manager.call("mock", "query", {}, limited) == "ok"
    assert 3 in waits
    assert manager.error_events[0].will_retry is True


def test_inflight_requests_are_deduplicated_without_cache():
    manager = ProviderCallManager(
        {"mock": ProviderPolicy(enabled=True, requests_per_second=100,
                                 cache_ttl_seconds=0)},
        sleep=lambda _: None,
    )
    started = threading.Event()
    release = threading.Event()
    calls = [0]

    def operation():
        calls[0] += 1
        started.set()
        release.wait(timeout=2)
        return {"rows": [1]}

    params = {"market": "KOSPI", "symbol": "005930"}
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(manager.call, "mock", "flows", params, operation)
        assert started.wait(timeout=1)
        second = pool.submit(manager.call, "mock", "flows", params, operation)
        release.set()
        assert first.result(timeout=2) == {"rows": [1]}
        assert second.result(timeout=2) == {"rows": [1]}
    assert calls[0] == 1


def test_cache_key_reuses_response_until_ttl_expires():
    now = [0.0]
    calls = [0]
    manager = ProviderCallManager(
        {"mock": ProviderPolicy(enabled=True, requests_per_second=100,
                                 cache_ttl_seconds=5)},
        clock=lambda: now[0], sleep=lambda _: None,
    )

    def operation():
        calls[0] += 1
        return calls[0]

    assert manager.call("mock", "bars", {"symbol": "AAPL"}, operation) == 1
    assert manager.call("mock", "bars", {"symbol": "AAPL"}, operation) == 1
    now[0] = 5.1
    assert manager.call("mock", "bars", {"symbol": "AAPL"}, operation) == 2
    assert calls[0] == 2
