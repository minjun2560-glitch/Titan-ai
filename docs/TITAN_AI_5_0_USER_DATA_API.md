# TITAN AI 5.0 Watchlist and Saved Search API

These authenticated endpoints are part of the development-only `v5_app:app`
ASGI application. All endpoints require the session `Authorization: Bearer`
header. The owner is taken from the session's database user; request bodies and
query strings cannot select an owner or alter the user's plan.

## Watchlists

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v5/watchlists` | Create a list |
| `GET` | `/api/v5/watchlists` | List the caller's lists |
| `GET` | `/api/v5/watchlists/{watchlist_id}` | Read a list and its items |
| `PATCH` | `/api/v5/watchlists/{watchlist_id}` | Rename a list |
| `DELETE` | `/api/v5/watchlists/{watchlist_id}` | Delete a list and cascade-delete its items |
| `POST` | `/api/v5/watchlists/{watchlist_id}/items` | Add one market/symbol pair |
| `GET` | `/api/v5/watchlists/{watchlist_id}/items` | List items |
| `DELETE` | `/api/v5/watchlists/{watchlist_id}/items/{market}/{symbol}` | Remove one item |

Create a list:

```json
{"name":"Core"}
```

Add a symbol:

```json
{"market":"KOSPI","symbol":"005930"}
```

KOSPI/KOSDAQ symbols require six digits. US tickers are normalized to uppercase
and limited to letters, digits, dot, and dash. The database primary key
`(watchlist_id, market, symbol)` prevents duplicates. Duplicate list names or
items return `409`. A missing or foreign-owned list returns the same `404`.
Deleting a list cascades to its items. FREE users can use these basic APIs.

## Saved searches

| Method | Path | Purpose |
| --- | --- | --- |
| `POST` | `/api/v5/saved-searches` | Save a named filter document |
| `GET` | `/api/v5/saved-searches` | List the caller's saved searches |
| `GET` | `/api/v5/saved-searches/{search_id}` | Read one saved search |
| `PATCH` | `/api/v5/saved-searches/{search_id}` | Change its name and/or filters |
| `DELETE` | `/api/v5/saved-searches/{search_id}` | Delete it |

Example:

```json
{
  "name":"Momentum",
  "filters":{
    "logic":"AND",
    "conditions":[
      {"field":"score","op":"gte","value":65},
      {"field":"market","op":"in","value":["KOSPI","KOSDAQ"]}
    ]
  }
}
```

Filter schema version 1 accepts only the current analyzer result fields
`price`, `score`, `chg`, `adx`, `risk_grade`, `atr_pct`, `rr`, `delayed`, and
the analysis market (`market`). Numeric fields allow `eq`, `gt`, `gte`, `lt`,
`lte`, and `between`; `market` and `risk_grade` allow `eq`/`in`; `delayed`
allows boolean `eq`. A document has 1–20 flat conditions and `AND` or `OR`
logic. Values are type/range checked. Investor-flow and theme filters are
rejected because the current scanner does not provide those search inputs.
Saved documents are stored as JSON and are not executed as SQL or code.

The current stage stores and edits filter documents; it does not run a scan
using them. SQL statements use bound values, and dynamic update column names
come only from server-side constants selected by field-presence checks.

## Data ownership and storage

Every query includes `WHERE user_id = current_user.id`; list and item reads,
updates, and deletes first establish ownership. Foreign-owned and nonexistent
IDs return the same `404`. DB tables already have user foreign keys with
`ON DELETE CASCADE`, per-user unique names, indexes on `user_id`, and the
watchlist item uniqueness primary key. The V5 schema stays at version 4; no
migration or destructive data operation was needed. Writes that require
read-check-write use `BEGIN IMMEDIATE`, and the SQLite connection uses a
10-second busy timeout.

All user-data APIs are available to FREE users. The server does not accept a
client-supplied plan. No PRO-only endpoints or watchlist/search quotas are
implemented in this stage; set per-user quotas and pagination before opening
registration publicly.
