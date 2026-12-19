# TITAN AI 5.0 market data foundation

## Isolation and migration

The 5.0 database remains selected only through `TITAN_DB_V5` (or its separate
default path). `phone/db.py` rejects a resolved path equal to legacy
`TITAN_DB`; it never opens or migrates the 4.1 database. Schema version 2 is
applied after the existing version 1 account/watchlist schema. Each version is
recorded in `schema_migrations`; repeating initialization is safe. A database
with a newer version is rejected before schema changes.

## Tables

- `investor_flows`: domestic stock-level flows, keyed by market, symbol, date,
  investor type and source. Markets are KOSPI/KOSDAQ; investor types are
  individual, foreign and institution.
- `market_investor_flows`: same investor categories at market scope, separate
  from per-stock values.
- `theme_memberships`: dated market/theme/symbol membership with validity
  interval and source metadata.
- `theme_aggregates`: either `constituent_aggregate` values (turnover and
  stock-investor flow sums) or `fund_flow` values for a named fund/ETF key.
  Database checks prohibit mixing these kinds in a row.
- `market_bars`: KOSPI/KOSDAQ/US OHLCV and turnover with currency and units.

All rows store source, source `as_of`, retrieval time, delayed flag, coverage,
unit where applicable, and `measured`/`estimated`/`missing` quality. Missing
numeric values remain SQL NULL. US bars are supported; the investor-flow table
deliberately rejects US values until a verified source and scope exist.

## Provider boundary

`phone/providers/schemas.py` defines immutable canonical records;
`interfaces.py` declares structural Protocols for investor flows, market
prices, theme membership/constituent sums and actual fund flows;
`repository.py` persists and queries those records. No network provider or
credentials are included. Deterministic mock implementations exist only in
`phone/tests/test_market_data.py`.

This is storage and interface groundwork, not a live data integration. Any
future source must have its permitted use/republication scope reviewed, report
its market coverage and timestamps, and keep estimated values explicitly
marked. Fund subscriptions must not be inferred from the sum of constituent
trading activity.
