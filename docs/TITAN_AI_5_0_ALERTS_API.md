# TITAN AI 5.0 Alert Rule API

This API stores alert definitions only. It does not monitor prices, evaluate
conditions, or send push, email, or SMS messages. All routes require a valid
Bearer session and use the session's `current_user.id` for ownership.

| Method | Path | Operation |
| --- | --- | --- |
| `POST` | `/api/v5/alerts` | Create a rule |
| `GET` | `/api/v5/alerts` | List the caller's rules and current quota |
| `GET` | `/api/v5/alerts/{alert_id}` | Read one rule |
| `PATCH` | `/api/v5/alerts/{alert_id}` | Update rule fields and/or `enabled` |
| `DELETE` | `/api/v5/alerts/{alert_id}` | Delete a rule |

Example create request:

```json
{
  "name": "Samsung price threshold",
  "market": "KOSPI",
  "symbol": "005930",
  "condition": {"field": "price", "op": "gte", "value": 100000},
  "enabled": true
}
```

Success returns `201` with an `alert` object, its `data_policy`, the server-side
`limit`, and remaining quota. The stored `alerts.is_enabled` column controls
the returned `enabled` value. Updates may change name, market, symbol,
condition, or enabled state. Extra fields such as `user_id` and `plan` are
rejected; query-string IDs or plans do not affect ownership or quota.

## Supported rule conditions

Only fields present in the current analyzer response are accepted:

| Field | Allowed operators | Value |
| --- | --- | --- |
| `price` | `eq`, `gt`, `gte`, `lt`, `lte`, `between` | Quote-currency numeric value |
| `chg` | `eq`, `gt`, `gte`, `lt`, `lte`, `between` | Percent change in percentage points |
| `score` | `eq`, `gt`, `gte`, `lt`, `lte`, `between` | 0–100 |
| `adx` | `eq`, `gt`, `gte`, `lt`, `lte`, `between` | 0–100 |
| `risk_grade` | `changed` | No value |

Numeric values are finite and range-checked; `between` requires two ascending
values. Korean symbols require six digits. US symbols are restricted to
letters, digits, dot, and dash. No raw SQL, expressions, investor-flow fields,
or theme fields are accepted. Conditions are stored as JSON and never
evaluated as code or SQL.

If an evaluator is added later, missing values must skip the rule and produce
no notification. Delayed values may be evaluated only with their delayed
source status preserved. For now, `data_policy.evaluation` is
`not_implemented`; the API does not read market data or fire an alert. `risk_grade`
`changed` is stored for a future evaluator and has no current baseline or
change detection.

## Quotas and storage

Server-side total rule limits are **10 per FREE user** and **100 per PRO user**.
The effective plan comes from an active DB entitlement whose start/end dates
are valid. Client-supplied plan values are ignored or rejected. No API grants
PRO status; new users retain the existing FREE entitlement. Disabled rules
still count toward the per-user limit.

No DB migration was needed. Existing schema version 4 already contains
`alerts(id,user_id,name,rule_schema_version,rule_json,is_enabled,created_at,
updated_at)`, a user foreign key with cascade delete, per-user unique names,
and an `(user_id,is_enabled)` index. The creation quota check and insert run in
one `BEGIN IMMEDIATE` transaction, so parallel requests cannot exceed the
limit. Alert names are not unique in the existing schema, so repeated names
create separate rules identified by their IDs. Foreign-owned and nonexistent
IDs return the same `404`.
