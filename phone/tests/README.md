# TITAN AI tests

Run tests from the `phone` directory. A local virtual environment is recommended.

```powershell
cd phone
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

On macOS/Linux, replace the interpreter path with `.venv/bin/python`.

`requirements-dev.txt` installs the minimum app and test libraries; provider SDKs in the production `requirements.txt` are not needed because tests replace provider calls with deterministic fakes.

Tests use deterministic OHLCV fixtures and stub provider responses; they do not contact live market-data services. API contract tests verify existing paths, methods, and JSON-compatible response shapes by invoking their registered route endpoints directly. They deliberately do not enter FastAPI lifespan, which starts the production scanner loop. SQLite schema tests create disposable databases under pytest's temporary directory and never open or copy the legacy `TITAN_DB` database.

The current Render runtime is Python 3.11.9. The local run recorded for this change used Python 3.15.3; run the suite on the deployment Python version in CI before release.
