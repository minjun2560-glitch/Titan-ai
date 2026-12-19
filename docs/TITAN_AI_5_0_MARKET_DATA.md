# TITAN AI 5.0 market data foundation

## Isolation and migration

The 5.0 database remains selected only through `TITAN_DB_V5` (or its separate
default path). `phone/db.py` rejects a resolved path equal to legacy
`TITAN_DB`; it never opens or migrates the 4.1 database. Schema version 2 is
applied after the existing version 1 account/watchlist schema. Each version is
recorded in `schema_migrations`; repeating initialization is safe. A database
with a newer version is rejected before schema changes. Version 3 rebuilds the
two investor-flow tables to preserve existing rows while adding a per-measure
key, status, and source-unit fields. Legacy rows whose finality was not
recorded are retained as `net_buy` and marked `preliminary`; no units or final
state are inferred from old records.

## Tables

- `investor_flows`: domestic stock-level metric rows, keyed by market, symbol,
  date, investor type, metric code and source. Markets are KOSPI/KOSDAQ;
  investor types are individual, foreign and institution. `metric_value` is
  canonical; `original_value`/`original_unit` preserve the provider value and
  unit. Values are stored as decimal text to avoid SQLite float conversion.
- `market_investor_flows`: same per-metric key and representation at market
  scope, separate from per-stock values.
- `theme_memberships`: dated market/theme/symbol membership with validity
  interval and source metadata.
- `theme_aggregates`: either `constituent_aggregate` values (turnover and
  stock-investor flow sums) or `fund_flow` values for a named fund/ETF key.
  Database checks prohibit mixing these kinds in a row.
- `market_bars`: KOSPI/KOSDAQ/US OHLCV and turnover with currency and units.

All rows store source, source `as_of`, retrieval time, delayed flag, coverage,
unit where applicable, and `measured`/`estimated`/`missing` quality. Investor
metrics additionally use per-measure `status`: `preliminary`, `final`,
`missing`, `unavailable`, or `error`. Only preliminary/final rows can have a
numeric value; the other states store NULL. A final row cannot be downgraded by
a later preliminary/missing/error record. New final data can replace a
non-final state; corrections to a final record require a separately designed
audited correction path. US bars are supported; investor-flow storage
deliberately rejects US values until a verified source and scope exist.

`providers/units.py` uses `Decimal` conversion and retains source value/unit.
Current domestic conversion rules normalize `천주` to shares, `천원` to KRW,
and `백만원` to KRW. Unsupported unit combinations fail validation rather
than being guessed. `providers/runtime.py` contains an in-memory call manager:
provider-specific settings control enablement, request pace, bounded retries,
exponential backoff, in-flight de-duplication, cache TTL and error events.
Hana is disabled by default with its documented 10 requests/second setting;
KIS is disabled and its rate is unset until verified. No HTTP transport is
provided. `provider_errors` stores sanitized error metadata when the manager
is wired to `repository.persist_provider_error`.

## Provider boundary

`phone/providers/schemas.py` defines immutable canonical records;
`interfaces.py` declares structural Protocols for investor flows, market
prices, theme membership/constituent sums and actual fund flows;
`units.py` normalizes supported measures without losing source units;
`runtime.py` manages local call policies; `repository.py` persists and queries
those records. No network provider, HTTP transport, or credentials are
included. Deterministic mock implementations exist only in
`phone/tests/test_market_data.py`.

This is storage and interface groundwork, not a live data integration. Any
future source must have its permitted use/republication scope reviewed, report
its market coverage and timestamps, and keep estimated values explicitly
marked. Fund subscriptions must not be inferred from the sum of constituent
trading activity.
