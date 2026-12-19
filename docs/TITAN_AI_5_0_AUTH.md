# TITAN AI 5.0 Authentication API (development only)

The auth endpoints are exposed by the separate `phone/v5_app.py` ASGI entry
point under `/api/v5/auth/`. It reuses the existing `/api/` route objects but
does not run the legacy server startup hook, which starts the 4.1 scanner. The
existing `phone/server.py` and its API handlers are unchanged. This module is
not enabled on the operating service and has not been deployed.

## Endpoints

Registration accepts only a username and password:

```http
POST /api/v5/auth/register
Content-Type: application/json

{"username":"titan_user","password":"use-a-long-unique-passphrase"}
```

Success returns `201` with a user object containing `id`, `username`,
`created_at`, `plan`, and `entitlement_status`. Passwords must be 12–128
characters. Usernames are case-insensitive, 3–32 ASCII letters/digits/
underscores. Duplicate names return `409`.

```http
POST /api/v5/auth/login
Content-Type: application/json

{"username":"titan_user","password":"use-a-long-unique-passphrase"}
```

Success returns a `bearer` token, its UTC `expires_at` (seven days after
creation), and the same user object. Use the token for the authenticated
endpoints:

```http
GET /api/v5/auth/me
Authorization: Bearer <access_token>

POST /api/v5/auth/logout
Authorization: Bearer <access_token>
```

`/me` derives identity and FREE/PRO entitlement from the session and database;
it does not accept a client-supplied user ID or plan. Logout returns `204` and
sets `revoked_at`, so the token is immediately rejected by `/me` and other
session-protected operations. Invalid, revoked, expired, or absent tokens
return `401`. Unknown usernames and incorrect passwords share the same `401`
body.

## Storage and protections

Migration v4 adds a case-insensitive unique username index, `sessions`, and
`auth_rate_limits` to the isolated V5 database. It preserves existing V3 rows;
old accounts receive a non-login `legacy-<hex-id>` username, and their password
hashes/entitlements remain intact. New users receive the existing FREE
entitlement through the database trigger.

Passwords use the `argon2-cffi` Argon2id implementation. Login tokens are
cryptographically random (`token_urlsafe(48)`); SQLite stores only their
SHA-256 digest, creation/expiry and revocation timestamps. Responses and stored
user records never include password hashes or tokens. The token is sent only in
the JSON login response and subsequently in the `Authorization` header; it is
not accepted in a URL or cookie. There is no cookie authentication, CSRF
surface, or CORS middleware (cross-origin browser access is denied by default).
Application code ignores `X-Forwarded-For` and keys limits from the ASGI peer
address. Login permits ten attempts per username and 50 attempts per peer IP
per 15-minute window; registration permits five requests per peer IP per hour.
The user bucket resets after successful authentication. Hashed rate-limit
buckets older than one hour are pruned during authentication writes.

The service does not itself enforce TLS. Public access must use HTTPS, and
Uvicorn/proxy forwarded-header trust must be restricted to known proxy IPs;
otherwise upstream proxy configuration could replace the ASGI peer address.
Avoid storing bearer tokens in browser local storage; prefer short-lived
in-memory use. A stolen token is replayable until its seven-day expiry or
explicit logout. There is no refresh-token rotation or all-device logout yet.

The existing users table requires an email column for backward compatibility.
Registration does not request or collect an email; it writes a reserved
non-routable `<username>@users.invalid` placeholder that is never returned.
Before a public launch, a separate migration should remove that legacy column
requirement and rate-limit policy should be reviewed for deployment topology.
There are not yet authenticated watchlist, alert, or saved-search endpoints.
`current_user` provides the trusted owner identity, but every future data query
must filter by this server-derived `user.id`; do not add routes that select by a
client-supplied owner ID. No PRO-only routes exist yet, and entitlement is only
read from the database. The session table currently retains expired/revoked
rows; a retention period and cleanup policy should be chosen before scale-up.

## Local setup

Install the dependencies in `phone/requirements-dev.txt`, then set a V5-only
database path and keep it separate from `TITAN_DB`:

```powershell
$env:TITAN_DB_V5 = (Join-Path $PWD "titan-ai-v5-dev.sqlite3")
$env:TITAN_DB = (Join-Path $PWD "legacy-not-used-by-v5.sqlite3")
python -m uvicorn v5_app:app --app-dir phone --host 127.0.0.1 --port 8000
```

No authentication secret needs to be configured; tokens are generated from
the operating system cryptographic random source. Deploy only behind HTTPS,
and configure trusted proxy handling before relying on client IP rate limits.
Do not enable public registration until separate security review, monitoring,
abuse controls, and database backup procedures are ready. No real accounts or
external auth services are used in tests.
