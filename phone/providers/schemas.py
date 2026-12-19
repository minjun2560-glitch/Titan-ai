"""Canonical, provider-neutral market data records.

All timestamps are ISO-8601 strings including an explicit timezone. Missing
measurements use ``None`` and ``quality='missing'``; they are never coerced to
zero. The schema distinguishes measured and estimated values.
"""

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, Optional

DataQuality = Literal["measured", "estimated", "missing"]
FlowStatus = Literal["preliminary", "final", "missing", "unavailable", "error"]
FlowKind = Literal["constituent_aggregate", "fund_flow"]
Market = Literal["KOSPI", "KOSDAQ", "US"]


@dataclass(frozen=True)
class DataProvenance:
    source: str
    as_of: str
    retrieved_at: str
    is_delayed: bool
    coverage: str
    quality: DataQuality = "measured"


@dataclass(frozen=True)
class InvestorFlow:
    market: Literal["KOSPI", "KOSDAQ"]
    symbol: str
    trade_date: str
    investor_type: Literal["individual", "foreign", "institution"]
    metric_code: str
    metric_value: Optional[Decimal]
    unit: str
    provenance: DataProvenance
    status: FlowStatus
    original_value: Optional[Decimal]
    original_unit: str

    @classmethod
    def from_source(cls, market, symbol, trade_date, investor_type, metric_code,
                    value, source_unit, provenance, status):
        from .units import normalize_metric
        normalized, normalized_unit = normalize_metric(metric_code, value, source_unit)
        return cls(market, symbol, trade_date, investor_type, metric_code,
                   normalized, normalized_unit, provenance, status,
                   None if value is None else Decimal(str(value)), source_unit)

    def __post_init__(self):
        _validate_flow_measure(self.metric_value, self.original_value, self.status, self.provenance)


@dataclass(frozen=True)
class MarketInvestorFlow:
    market: Literal["KOSPI", "KOSDAQ"]
    trade_date: str
    investor_type: Literal["individual", "foreign", "institution"]
    metric_code: str
    metric_value: Optional[Decimal]
    unit: str
    provenance: DataProvenance
    status: FlowStatus
    original_value: Optional[Decimal]
    original_unit: str

    @classmethod
    def from_source(cls, market, trade_date, investor_type, metric_code,
                    value, source_unit, provenance, status):
        from .units import normalize_metric
        normalized, normalized_unit = normalize_metric(metric_code, value, source_unit)
        return cls(market, trade_date, investor_type, metric_code,
                   normalized, normalized_unit, provenance, status,
                   None if value is None else Decimal(str(value)), source_unit)

    def __post_init__(self):
        _validate_flow_measure(self.metric_value, self.original_value, self.status, self.provenance)


@dataclass(frozen=True)
class MarketBar:
    market: Market
    symbol: str
    trade_date: str
    currency: str
    unit: str
    provenance: DataProvenance
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    close: Optional[float] = None
    volume: Optional[float] = None
    turnover: Optional[float] = None


@dataclass(frozen=True)
class ThemeMembership:
    market: Literal["KOSPI", "KOSDAQ"]
    theme_id: str
    theme_name: str
    symbol: str
    valid_from: str
    valid_to: Optional[str]
    provenance: DataProvenance


@dataclass(frozen=True)
class ThemeAggregate:
    market: Literal["KOSPI", "KOSDAQ"]
    theme_id: str
    theme_name: str
    trade_date: str
    flow_kind: FlowKind
    aggregate_key: str
    unit: str
    provenance: DataProvenance
    constituent_turnover: Optional[float] = None
    individual_net_buy: Optional[float] = None
    foreign_net_buy: Optional[float] = None
    institution_net_buy: Optional[float] = None
    fund_net_flow: Optional[float] = None

    def __post_init__(self):
        if self.flow_kind == "fund_flow":
            if self.fund_net_flow is None and self.provenance.quality != "missing":
                raise ValueError("fund_flow requires a measured fund_net_flow")
            if any(value is not None for value in (
                self.constituent_turnover, self.individual_net_buy,
                self.foreign_net_buy, self.institution_net_buy,
            )):
                raise ValueError("fund flow cannot contain constituent aggregates")
        elif self.flow_kind == "constituent_aggregate" and self.fund_net_flow is not None:
            raise ValueError("constituent aggregate cannot contain fund_net_flow")


def _validate_flow_measure(value, original_value, status, provenance):
    if status in ("preliminary", "final"):
        if value is None or original_value is None:
            raise ValueError(f"{status} flow requires both normalized and source values")
        if provenance.quality == "missing":
            raise ValueError("available flow cannot have missing quality")
    elif value is not None or original_value is not None:
        raise ValueError(f"{status} flow must keep values null")
    elif provenance.quality != "missing":
        raise ValueError(f"{status} flow requires missing quality")
