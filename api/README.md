# sqlplus API

HTTP process for SQLplus. Python 3.13, `uv`, src layout `api/src/sqlplus/`.
Third-party packages are wheel-only (pins from ADR-001 S1c).

Required environment (missing or empty aborts startup on stderr; values are
never printed):

- `SQLPLUS_DATABASE_URL` — PostgreSQL URL of the `assist` database
- `SQLPLUS_SECRET_KEY` — non-empty secret (encoding is defined in S2c)

## Sync

From the repository root:

```
uv sync --directory api --frozen
```

Wheel-only check of every third-party package (does not install this project):

```
uv sync --directory api --frozen --no-build --no-install-project
```

The same check with `--locked` is what the repository gate runs.

## Test

From `api/`:

```
uv run --frozen pytest -q
```

From the repository root with explicit paths:

```
uv run --project api --frozen python -m pytest -q api/tests/test_health.py
```

These tests do not need PostgreSQL.

## Run

Windows and macOS, from the repository root:

```
uv run --directory api --frozen sqlplus serve --host 127.0.0.1 --port 8000
```

On Windows the process installs `asyncio.WindowsSelectorEventLoopPolicy` before
any event loop is created (`SelectorEventLoop`; Proactor is incompatible with
async psycopg 3.3). On macOS the install is a no-op.

`GET /health/live` is public, does not probe `assist`, and does not set a
cookie. JSON responses use `application/json; charset=utf-8`. Each response
carries `X-SQLplus-Trace-Id`. Access records are application-owned JSON lines
on stdout (uvicorn's access log is disabled).
