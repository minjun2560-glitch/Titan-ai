"""Exact conversion helpers for domestic investor-flow measures."""

from decimal import Decimal


_QUANTITY_FACTORS = {
    "share": Decimal("1"), "shares": Decimal("1"), "주": Decimal("1"),
    "thousand_shares": Decimal("1000"), "천주": Decimal("1000"),
}
_AMOUNT_FACTORS = {
    "krw": Decimal("1"), "원": Decimal("1"),
    "krw_thousand": Decimal("1000"), "천원": Decimal("1000"),
    "krw_million": Decimal("1000000"), "백만원": Decimal("1000000"),
}


def normalize_metric(metric_code: str, value, source_unit: str):
    """Return (canonical Decimal or None, canonical unit), preserving input elsewhere."""
    if metric_code in ("net_quantity", "net_buy_quantity"):
        factors, canonical = _QUANTITY_FACTORS, "shares"
    elif metric_code in ("net_amount", "net_buy_amount"):
        factors, canonical = _AMOUNT_FACTORS, "KRW"
    else:
        raise ValueError(f"Unsupported investor metric: {metric_code}")

    try:
        lookup_unit = source_unit if any("가" <= char <= "힣" for char in source_unit) else source_unit.lower()
        factor = factors[lookup_unit]
    except KeyError as exc:
        raise ValueError(f"Unsupported unit for {metric_code}: {source_unit}") from exc
    if value is None:
        return None, canonical
    return Decimal(str(value)) * factor, canonical
