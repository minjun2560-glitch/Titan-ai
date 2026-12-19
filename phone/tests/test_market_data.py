import pytest

import db
from providers import (
    DataProvenance, FundFlowProvider, InvestorFlow, InvestorFlowProvider,
    MarketBar, MarketInvestorFlow, MarketPriceProvider, ThemeAggregate,
    ThemeMembership, ThemeProvider, repository,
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
        return [InvestorFlow(market, symbol, start, "foreign", 1250000.0,
                             "KRW", provenance()) for symbol in symbols]

    def fetch_market_flows(self, market, start, end):
        return [MarketInvestorFlow(market, start, "foreign", None, "KRW",
                                   provenance(quality="missing"))]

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
    assert rows[0]["net_buy"] == 1250000.0
    assert rows[0]["source"] == "mock-fixture"
    assert rows[0]["as_of"] == "2025-03-04T06:30:00+00:00"
    assert rows[0]["retrieved_at"] == "2025-03-04T06:31:00+00:00"
    assert rows[0]["is_delayed"] == 1


def test_same_day_symbol_duplicate_is_rejected(market_db):
    record = InvestorFlow("KOSPI", "005930", "2025-03-04", "foreign", 10,
                          "KRW", provenance())
    repository.save_investor_flows([record], market_db)
    with pytest.raises(db.sqlite3.IntegrityError):
        repository.save_investor_flows([record], market_db)


def test_market_is_part_of_investor_flow_key(market_db):
    rows = [InvestorFlow(market, "000001", "2025-03-04", "individual", amount,
                         "KRW", provenance())
            for market, amount in (("KOSPI", 10), ("KOSDAQ", -20))]
    repository.save_investor_flows(rows, market_db)
    assert repository.get_investor_flows("KOSPI", "000001", "2025-03-04", "2025-03-04", market_db)[0]["net_buy"] == 10
    assert repository.get_investor_flows("KOSDAQ", "000001", "2025-03-04", "2025-03-04", market_db)[0]["net_buy"] == -20


def test_market_level_flow_keeps_missing_as_null(market_db):
    flow = MockMarketProvider().fetch_market_flows("KOSPI", "2025-03-04", "2025-03-04")[0]
    repository.save_market_investor_flows([flow], market_db)
    with db.connect_db(market_db) as connection:
        row = connection.execute("select * from market_investor_flows").fetchone()
    assert row["net_buy"] is None
    assert row["quality"] == "missing"


def test_theme_membership_is_queryable_at_historical_date(market_db):
    record = MockMarketProvider().fetch_memberships("KOSPI")[0]
    repository.save_theme_memberships([record], market_db)
    rows = repository.get_theme_members("KOSPI", "semis", "2025-02-01", market_db)
    assert [row["symbol"] for row in rows] == ["005930"]
    assert repository.get_theme_members("KOSPI", "semis", "2024-12-31", market_db) == []


def test_theme_fund_flows_and_constituent_totals_are_distinct(market_db):
    provider = MockMarketProvider()
    records = provider.fetch_constituent_aggregates("KOSPI", "2025-03-04")
    records += provider.fetch_fund_flows("KOSPI", "2025-03-04")
    repository.save_theme_aggregates(records, market_db)
    rows = repository.get_theme_aggregates("KOSPI", "semis", "2025-03-04", market_db)
    by_kind = {row["flow_kind"]: row for row in rows}
    assert by_kind["constituent_aggregate"]["constituent_turnover"] == 3000000
    assert by_kind["constituent_aggregate"]["fund_net_flow"] is None
    assert by_kind["fund_flow"]["fund_net_flow"] == 500000
    assert by_kind["fund_flow"]["constituent_turnover"] is None


def test_market_bars_support_us_prices_without_us_investor_flow(market_db):
    bar = MarketBar("US", "AAPL", "2025-03-04", "USD", "shares", provenance(),
                    close=220, volume=100, turnover=22000)
    repository.save_bars([bar], market_db)
    with db.connect_db(market_db) as connection:
        row = connection.execute("select * from market_bars where market='US'").fetchone()
        assert row["close"] == 220
        with pytest.raises(db.sqlite3.IntegrityError):
            connection.execute(
                """insert into investor_flows
                (market,symbol,trade_date,investor_type,net_buy,unit,source,as_of,
                 retrieved_at,is_delayed,coverage,quality)
                values ('US','AAPL','2025-03-04','foreign',1,'USD','fixture',
                '2025-03-04T00:00:00Z','2025-03-04T00:00:00Z',1,'none','estimated')"""
            )


def test_missing_fund_flow_is_null_and_not_zero(market_db):
    missing = ThemeAggregate("KOSPI", "semis", "Semiconductors", "2025-03-04",
                             "fund_flow", "ETF:unknown", "KRW",
                             provenance(quality="missing"))
    repository.save_theme_aggregates([missing], market_db)
    row = repository.get_theme_aggregates("KOSPI", "semis", "2025-03-04", market_db)[0]
    assert row["fund_net_flow"] is None
    assert row["quality"] == "missing"
