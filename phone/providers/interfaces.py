"""Provider boundaries. Concrete network integrations are intentionally absent."""

from typing import Protocol, Sequence, runtime_checkable

from .schemas import InvestorFlow, MarketInvestorFlow, MarketBar, ThemeAggregate, ThemeMembership


@runtime_checkable
class InvestorFlowProvider(Protocol):
    def fetch_stock_flows(self, market: str, symbols: Sequence[str], start: str, end: str) -> Sequence[InvestorFlow]: ...
    def fetch_market_flows(self, market: str, start: str, end: str) -> Sequence[MarketInvestorFlow]: ...


@runtime_checkable
class MarketPriceProvider(Protocol):
    def fetch_bars(self, market: str, symbols: Sequence[str], start: str, end: str) -> Sequence[MarketBar]: ...


@runtime_checkable
class ThemeProvider(Protocol):
    def fetch_memberships(self, market: str) -> Sequence[ThemeMembership]: ...
    def fetch_constituent_aggregates(self, market: str, trade_date: str) -> Sequence[ThemeAggregate]: ...


@runtime_checkable
class FundFlowProvider(Protocol):
    """Reports actual fund/ETF subscriptions separately from constituent sums."""

    def fetch_fund_flows(self, market: str, trade_date: str) -> Sequence[ThemeAggregate]: ...
