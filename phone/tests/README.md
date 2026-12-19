# TITAN AI tests

Run tests from the `phone` directory. A local virtual environment is recommended.

```powershell
cd phone
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

On macOS/Linux, replace the interpreter path with `.venv/bin/python`.

`requirements-dev.txt` installs the minimum app and test libraries, including Argon2 for the V5 auth tests; provider SDKs in the production `requirements.txt` are not needed because tests replace provider calls with deterministic fakes.

Tests use deterministic OHLCV fixtures and stub provider responses; they do not contact live market-data services. API contract tests send HTTP requests through HTTPX's ASGI transport and verify paths, methods, response shapes, and status codes. They deliberately do not enter FastAPI lifespan, which starts the production scanner loop. SQLite schema tests create disposable databases under pytest's temporary directory and never open or copy the legacy `TITAN_DB` database.

Authentication API tests use a fresh temporary V5 database per test, fake users, and a low-cost test Argon2 configuration. They never create a real account or use an external identity provider.

Watchlist and saved-search API tests also use temporary V5 databases and test sessions. They do not run the saved filters against live market data or call external providers.

Alert API tests use temporary V5 databases and test-only accounts. Alert rules are stored and validated only; tests do not evaluate live data or send notifications.

The GitHub Actions workflow `.github/workflows/titan-ai-5.0-tests.yml` runs this suite on Python 3.11 for every push to `titan-ai-5.0` and supports manual dispatch. A failing pytest process fails the job. The current Render runtime is Python 3.11.9; confirm the Actions log's reported patch version before release.
