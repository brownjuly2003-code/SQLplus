# sqlplus API

HTTP process for SQLplus. Python 3.13, `uv`, src layout `api/src/sqlplus/`.
Third-party packages are wheel-only (pins from ADR-001 S1c).

Required environment (missing or empty aborts startup on stderr; values are
never printed):

- `SQLPLUS_DATABASE_URL` — libpq connection string of the `assist` database:
  a `postgresql://` URI (percent-encode reserved characters of the password)
  or `key=value` pairs. A value libpq cannot parse aborts startup and every
  CLI command with one stderr line that names the variable and the expected
  form: the parse error of libpq would quote the offending token, a password
  included (S12-DISC-01).
- `SQLPLUS_SECRET_KEY` — master key, exactly 32 bytes as canonical
  unpadded base64url (43 characters, no `=`; decision D7). Generate one with
  `python -c "import secrets; print(secrets.token_urlsafe(32))"`. A missing
  or malformed key aborts startup with one stderr line that names the
  variable and the expected form, never the value.

Optional:

- `SQLPLUS_READY_TIMEOUT_S` — bound for `GET /health/ready` (seconds, default
  `3`). Also used as the assist pool checkout timeout and as libpq
  `connect_timeout` (integer seconds, minimum 1). Unset or empty means `3`; a
  value that is not a positive finite number aborts startup with
  `SQLPLUS_READY_TIMEOUT_S must be a positive finite number of seconds` on
  stderr (the value itself is never printed).
- `SQLPLUS_PUBLIC_ORIGIN` — public origin of reset links (decision D8):
  `http` or `https`, a host and an optional port 1..65535, nothing else (no
  userinfo, path other than `/`, query or fragment). The host is an ASCII
  DNS name (IDN as punycode), a dotted-quad IPv4 address or a bracketed
  IPv6 address without a zone id. It is normalized to lower case, IPv6 to
  its compressed form, and the scheme's default port is dropped
  (`https://Example.COM:443/` → `https://example.com`). Required only by
  `sqlplus admin reset-link`; a malformed value names the variable, never
  the value. The scheme also selects HSTS: with an `https` origin the API
  and the web shell send `Strict-Transport-Security: max-age=31536000`, with
  `http` or unset neither does, and a reverse proxy adds none of its own
  (`deploy/nginx/sqlplus.conf`, S14a3b).
- `SQLPLUS_SECRET_KEY_VERSION` — version of the active `SQLPLUS_SECRET_KEY`
  (decision D10): a canonical positive decimal integer 1..2147483647 (no
  sign, spaces, leading zeros or `_`). Unset or empty means `1`. Every local
  secret envelope carries this version; a malformed value aborts startup and
  every CLI command except the four `sqlplus maintenance` commands, which read only `SQLPLUS_DATABASE_URL` and `SQLPLUS_READY_TIMEOUT_S`,
  with one stderr line naming the variable, never the value. The envelope key is `HKDF-SHA256(master, "sqlplus:v1:secret-envelope")`,
  never the master key itself.
- `SQLPLUS_TARGET_SSLROOTCERT` — trust anchor of target connects with
  `sslmode` `verify-ca` or `verify-full` (S12-TARGET-01). `system` (the
  default; unset or empty means the same) is the trust store of the OpenSSL
  libpq is built with, which `SSL_CERT_FILE` and `SSL_CERT_DIR` of the process
  can point elsewhere. Otherwise an absolute path to a PEM file with at least
  one CA certificate; a relative path, an unreadable file or one without a
  certificate aborts startup with `SQLPLUS_TARGET_SSLROOTCERT must be "system"
  or an absolute path to a readable PEM file of CA certificates` on stderr (the
  value itself is never printed). libpq reads the file at every new physical
  connect, so replacing it rotates the CA; a session opened before keeps
  serving runs until a PATCH of its connection or for at most one hour: no
  lease is issued on an older pooled session (S12-TARGET-03).
- `SQLPLUS_WEB_ROOT` — the web build (`web/dist` after `npm run build`)
  that `sqlplus serve` answers every path outside `/api` and `/health` from
  (S14a). Unset or empty: the process serves the API only. Otherwise an
  absolute path to a directory with `index.html`; anything else aborts
  startup and every CLI command except the four `sqlplus maintenance` commands, which read only `SQLPLUS_DATABASE_URL` and `SQLPLUS_READY_TIMEOUT_S`,
  with `SQLPLUS_WEB_ROOT must be an absolute
  path to the web build directory with index.html` on stderr (the value
  itself is never printed). The build is read once at start: a build file by
  its exact path, with an explicit media type (html, js, css, woff2, svg,
  png, ico, txt) and, under `assets/`, `Cache-Control: public,
  max-age=31536000, immutable`; a missing file under `assets/`, and every
  method but GET and HEAD, is a plain 404; any other path gets `index.html`
  with `no-store`, and the client router shows its own page for an unknown
  route. Hidden files and links out of the build are not served, and a
  request path never reaches the file system. The shell sends the header profile of `preview.headers` in
  `web/vite.config.ts` (CSP without inline execution, `nosniff`,
  `Referrer-Policy: no-referrer`) and HSTS by the API's rule: only for an
  https `SQLPLUS_PUBLIC_ORIGIN`. A new build is served after a restart.

Passwords are not placed in URLs. libpq reads them from pgpass
(`%APPDATA%\postgresql\pgpass.conf` on Windows, `~/.pgpass` on macOS).
This is the assist connection only. Target credentials come exclusively from
the write-only connection secret at connect time, and target connects
neutralize pgpass, `PGPASSWORD` and `PGOPTIONS`. Their TLS profile is the
connection row's and this process's: a remote host (anything but `localhost`,
a loopback address or a socket directory) needs `sslmode=verify-full`, and
explicit keywords make `PGHOSTADDR`, `PGSSLCERT`/`PGSSLKEY`/`PGSSLCERTMODE`
(and `~/.postgresql/postgresql.crt`), `PGGSSENCMODE`, `PGREQUIREAUTH`,
`PGSSLMINPROTOCOLVERSION`, `PGCHANNELBINDING` and, for verify modes,
`PGSSLROOTCERT` and `~/.postgresql/root.crt` irrelevant. The API process must
still not set `PGSERVICE` (libpq has no value that turns a service file off)
or `PGTARGETSESSIONATTRS`, and should not set `PGDATESTYLE`, `PGTZ`, `PGGEQO`
or `PGCLIENTENCODING`: libpq passes them on as target session settings. A
connection stored before S12-TARGET-01 with a remote host and a weaker
`sslmode` stays listed and can be renamed or deactivated, but its test and
audit fail with `connection.tls_required` and its runs with a plain
`connection` error until it is patched to `verify-full`.

Every target login is SCRAM-SHA-256 (`require_auth=scram-sha-256`,
S12-TARGET-05): the target role needs a SCRAM password (`password_encryption =
scram-sha-256`, the default since PostgreSQL 14) and a pg_hba line with
`scram-sha-256` (or `md5`, which runs SCRAM for such a password). A cleartext
or md5 password request, trust, peer and certificate-only logins fail with a
`connection` error, so the password never leaves in a form a server could
reuse, and no cluster lets SQLplus in under the identity of the API process.

An `env` secret names only a variable `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` of
at most 128 characters (S12-TARGET-06), so a connection can never read
`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL` or another variable of the API
process; give each target password its own variable and a long random value.
A connection stored earlier with another name stays listed and can be renamed
or deactivated, but its test, audit and runs fail without the environment
being read until it is patched to such a name. A PATCH that changes `host` or
`port` must carry the secret too (`connection.secret_required`): the stored
password never follows a connection to a new endpoint.

The grant audit of a connection is a snapshot taken at `checked_at`
(S12-TARGET-03): SQLplus never refreshes it by itself, so rerun it after
changing the grants of the target role. PostgreSQL applies a REVOKE on tables,
schemas or functions at the next statement of every pooled session, but
`NOLOGIN`, `REVOKE CONNECT`, `VALID UNTIL`, a new password or a pg_hba change
reach new sessions only; SQLplus issues no lease on a pooled session older
than one hour. To cut SQLplus off a target at once, deactivate the connection
(every API process then refuses new runs without contacting the target) or
end the sessions of its role with `pg_terminate_backend`; each such idle
session then fails one run with a connection error.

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

## Build

From the repository root:

```
uv build --directory api --build-constraints build-constraints.txt --require-hashes
```

`build-constraints.txt` pins the build backend (`hatchling`, equal to
`[build-system]`) and what it pulls in, with hashes; after a change of
`[build-system]` regenerate it as its header says. The wheel holds `src/sqlplus` — with `alembic/env.py`, `script.py.mako` and
every revision — and `THIRD-PARTY-NOTICES.txt` in `.dist-info/licenses/`; the
sdist holds the same sources, `uv.lock` and the notices. `alembic -c
api/alembic.ini` runs the migrations of the installed package
(`script_location = sqlplus:alembic`): editable in `api/.venv`, the wheel after
`uv sync --frozen --no-dev --no-editable`. `tests/test_s14a_wheel.py` checks
both archives and that install; after a lock change regenerate the notices
with `python tools/notices.py api --site-packages <site-packages of that
install>`; a package that ships no licence file takes a reviewed upstream
text from `docs/security/s12-licenses/notice-texts.json`, without one the
generator fails. A release build is made from a clean clone of its tag and
is recorded and verified by `tools/provenance.py`
([s14a-supply.md](../s14a-supply.md), «Доработка по ревью»).

## Migrations

Alembic revision `0001` is a frozen copy of the executable SQL that
`docs/DATA_MODEL.md` had in S2a; `0002` adds `app_user.reset_epoch`
(S12-AUTH-02) and `0003` the trigger `connection_env_var_trg`
(S12-TARGET-06). The document shows the schema at head, the revisions ship
inside the `sqlplus` wheel and none reads that document at runtime;
`tests/test_migrations.py` compares the head catalog with its DDL. `env.py` takes the URL from `SQLPLUS_DATABASE_URL`
(never from `alembic.ini`, never logged) and uses psycopg 3.

From the repository root, with `SQLPLUS_DATABASE_URL` set to the `assist`
database (no password in the URL):

```
uv run --directory api --frozen alembic upgrade head
uv run --directory api --frozen alembic downgrade base
```

`downgrade base` drops every object created by `0003`, `0002` and `0001` (tables,
functions, triggers, types, sequences) and leaves `alembic_version`.

## Test

From `api/`:

```
uv run --frozen pytest -q
```

From the repository root with explicit paths:

```
uv run --project api --frozen python -m pytest -q api/tests/test_health.py
```

Tests that do not need PostgreSQL keep working without a reachable `assist`.

PostgreSQL tests create throw-away databases named `sqlplus_test_<16 hex>`
and drop them with `DROP DATABASE … WITH (FORCE)` even on failure. They never
touch any other database name.

Admin URL: `SQLPLUS_TEST_ADMIN_URL`, default
`postgresql://postgres@localhost:5432/postgres` (password via pgpass). If the
server is unreachable the PostgreSQL tests fail; opt out with
`SQLPLUS_TEST_SKIP_PG=1` (skip reason is printed).

The northwind target uses the same server host and port as the admin URL; tests do not read `SQLPLUS_PGHOST` or `SQLPLUS_PGPORT`.

Windows (EDB 16 on 5432) from the repository root:

```
uv run --directory api --frozen pytest -q
```

macOS (Postgres.app 16 on 5433):

```
SQLPLUS_TEST_ADMIN_URL=postgresql://postgres@localhost:5433/postgres uv run --directory api --frozen pytest -q
```

Do not point these tests at PostgreSQL 14 on port 55432.

## Run

Windows and macOS, from the repository root:

```
uv run --directory api --frozen sqlplus serve --host 127.0.0.1 --port 8000
```

On Windows the process installs `asyncio.WindowsSelectorEventLoopPolicy` before
any event loop is created (`SelectorEventLoop`; Proactor is incompatible with
async psycopg 3.3). On macOS the install is a no-op.

The assist pool is created with `open=False` and opened in the FastAPI lifespan
with `wait=False`. Startup does not wait for `assist`. The pool is closed on
shutdown.

`GET /health/live` is public, does not probe `assist`, and does not set a
cookie. It stays HTTP 200 while `assist` is down.

`GET /health/ready` is public and does not set a cookie. Success is HTTP 200
`{"status":"ready","checks":{"assist":"ok","migrations":"ok"}}` when the assist
pool yields a connection and the database Alembic revision equals the
application head. Otherwise HTTP 503 with the four-field error envelope
(`error_class`=`service_unavailable`, `details.message_key`=`health.not_ready`,
`details.checks` with the same keys, `trace_id` equal to `X-SQLplus-Trace-Id`).

Closed check values, nothing else:

- `assist`: `ok` | `unavailable`
  - `unavailable` — the pool gave no connection within the readiness timeout,
    or the revision check on the connection it gave did not complete
    (timeout, lost connection, permission denied, any SQL error other than a
    missing `alembic_version` table)
- `migrations`: `ok` | `missing` | `mismatch` | `unknown`
  - `missing` — no `alembic_version` table (SQLSTATE `42P01`) or no row
  - `mismatch` — the revision was read and the set of versions is not exactly
    the application head (older, newer or unknown to the app)
  - `unknown` — not checked because `assist` is `unavailable`

The only pairs are therefore `ok`/`ok`, `ok`/`missing`, `ok`/`mismatch` and
`unavailable`/`unknown`.

Bodies and logs never include DSN, host, port, user, SQL, SQLSTATE, or
exception text. `psycopg` / `psycopg.pool` loggers are silenced by the process.

JSON responses use `application/json; charset=utf-8`. Each response carries
`X-SQLplus-Trace-Id`. Access records are application-owned JSON lines on
stdout (uvicorn's access log is disabled).

## Endpoints and OpenAPI

S10 extensions: admin registry CRUD and enabled-only author/admin discovery
are implemented; credentials are encrypted and write-only. See
[s10-extensions-api.md](../s10-extensions-api.md). The ask route now enforces
session/CSRF/role/report/connection guards. Without the optional X1 adapter,
enabled extensions return safe 503; no provider probe or ext-run is performed.
See [s10-extension-guard.md](../s10-extension-guard.md).

S10 retention: `POST /api/v1/admin/retention/purge` handles one admin + CSRF
protected batch, with dry-run and SKIP LOCKED; see [s10-retention.md](../s10-retention.md).

S10 run journal: `GET /api/v1/admin/runs` is admin-only and returns
`Page<AdminRun>` with the existing run status fields plus nullable user login,
report id (the value of the `report_id` filter), report slug and connection
name. Filters cover user/report/connection, status,
error class, completeness, exact trace and a half-open UTC start-time interval.
Signed D11 cursors preserve `started_at DESC, trace_id DESC`, including ties;
unknown, duplicate or invalid query fields return 400. Preview runs resolve the
draft's report; extension runs without a report or connection remain visible.
The journal reads only assist metadata and never returns parameters, budgets,
SQL text, credentials or secret provider payloads. Verification and remaining
S10 work: [s10-runs.md](../s10-runs.md); the `/admin/runs` screen:
[s10-runs-ui.md](../s10-runs-ui.md).

Every `docs/API.md` index row is routed (`sqlplus.routes`, one module
per API.md section); no indexed route currently uses the generic 501 handler.
The extension success path still requires optional X1. Path identifiers (`slug`,
bigint ids, `trace_id`, `kind`) are Starlette path convertors with the
API.md rules: a malformed value does not match the route and gets the same
404 `not_found` as an unknown route, never 400/422. A path that differs from
an index path only by a trailing `/` or a trailing newline is an unknown
route too (404, no redirect).

## Auth (S2b1–S2b3)

Implemented rows: `POST /api/v1/auth/login`, `POST /api/v1/auth/logout`,
`POST /api/v1/auth/logout-all`, `GET /api/v1/auth/me`,
`GET /api/v1/auth/csrf`, `PUT /api/v1/auth/password`,
`POST /api/v1/auth/password/reset` (`sqlplus.routes.auth`). Contract:
`docs/specs/auth.md`.

- Request bodies are parsed strictly by `sqlplus.strict_json` (media type
  `application/json`, strict UTF-8, no duplicate keys, unknown fields,
  NaN/Infinity, lone surrogates or U+0000; raw body at most 1 MiB, the
  rule in `docs/API.md`); every failure is 400 `invalid_request`, never
  422.
- Passwords: Argon2id (`sqlplus.passwords.Passwords`, library defaults),
  run in worker threads behind a small `anyio.CapacityLimiter`. Unknown or
  inactive logins verify a dummy hash. Five wrong passwords lock the user
  for 15 minutes. S12-AUTH-01: a login during the lock checks no password,
  verifies the dummy hash and answers the same 401 as a wrong password or an
  unknown login; there is no 423. The attempt is counted first, in a short
  transaction under the user row lock (`FOR UPDATE`); Argon2 runs after its
  commit with no row lock and no assist connection held, and the session is
  issued in a second locked transaction only if the verified hash is still
  current and the user active.
- Sessions (`sqlplus.sessions`): 32-byte secrets as unpadded base64url; the
  database keeps SHA-256 only. Idle 30 minutes, absolute 12 hours. Cookie
  line: `__Host-sqlplus_session=<token>; HttpOnly; Secure; SameSite=Lax; Path=/`.
  `presented_token` reads every Cookie field itself: the exact name (only SP
  and HTAB trimmed, no unquoting); two values for the name are no session
  (S12-WEB-01).
- Guard order (`sqlplus.sessions`): session → CSRF → role gate. The CSRF
  stage covers every authenticated POST/PUT/PATCH/DELETE: SHA-256 of
  `X-CSRF-Token` against this session's `csrf_hash`, constant time; a
  missing or foreign token is 403 `csrf`. `require_role(...)` answers 403
  `denied`. `SessionGuard` refreshes the idle window only after every stage
  accepted; a rejected request moves nothing.
- Logout revokes the current session, logout-all every session of the user;
  both answer 204 and clear the cookie with
  `__Host-sqlplus_session=""; Max-Age=0; HttpOnly; Secure; SameSite=Lax; Path=/`.
- Password policy (D5, `sqlplus.passwords.violates_password_policy`): a new
  password is 15..1024 characters, otherwise 400 `auth.password_policy`.
  `PUT /api/v1/auth/password` runs session → CSRF, then one transaction:
  the user row and the presented session are locked and re-checked, a wrong
  `current_password` is 400 `auth.current_password_invalid` (D6), success
  sets the new hash, revokes every session of the user and issues a new
  one (200 `AuthSession`).
- `sqlplus.users.change_user` handles display-name, role and activity edits.
  A role change or deactivation revokes every session in the same transaction;
  renaming and reactivation revoke and revive nothing. S10 connects it to
  `PATCH /api/v1/admin/users/{user_id}` with strict, nonempty partial bodies.
- S10 users: admin-only list/create/patch/reset-link endpoints return safe
  metadata. The list supports role/activity/literal substring filters and
  signed keyset cursors; login uniqueness is case-insensitive. Creation uses
  the shared 15..1024-character password policy. Reset links use
  `SQLPLUS_PUBLIC_ORIGIN`, a fragment token and a 60..86400-second lifetime
  (default 900); changing the password or deactivating the user
  invalidates the link, and a reactivation does not revive it. Coverage:
  `tests/test_admin_users_s10.py`, `tests/test_auth_races_s12.py`.
- Every auth timestamp comes from `app.state.clock` (UTC); tests replace
  the clock and `app.state.passwords`, never through the environment.
  Lock-then-clock: the clock is read only after the row is locked
  (`FOR SHARE OF s` in the session stage, `FOR UPDATE OF s` for the idle
  refresh, CSRF rotation and logout, `FOR UPDATE` of the user row in login,
  logout-all, password change and `change_user`), and the decision is
  taken in that same transaction. Lock order is the user row first, then
  session rows. The idle refresh of a mutating request, logout,
  logout-all, password change and the reset-link issue also compare the
  row's `csrf_hash` with the accepted token under that lock, so a rotation
  that committed after the CSRF stage read the row is 403 `csrf`; the
  reset-link issue re-locks the admin session after the user row, so a
  request accepted before `sessions revoke-all` mints no link
  (S12-AUTH-02).
- Password reset (`sqlplus.reset_tokens`): token `<user_id>.<exp>.<mac>`,
  canonical decimals, HMAC-SHA256 under a key derived with
  `sqlplus.keys.hkdf_sha256` (RFC 5869). The MAC binds the current
  `password_changed_at`, the SHA-256 of the current password hash and
  `reset_epoch`, so a reset or password change kills every earlier link,
  and so do a deactivation and `sessions revoke-all`, which raise the
  epoch. The endpoint is
  public, answers one 400 `auth.reset_token_invalid` for every token
  failure, applies the password policy only to an accepted token, revokes
  every session of the user and answers 204 without a session.
- Every revocation writes `revoked_at = greatest(now, created_at)`.
- Assist pool timeout or connection failure is 503 `service_unavailable`.

## Operator CLI

Sync psycopg with `SQLPLUS_DATABASE_URL`; `SQLPLUS_SECRET_KEY` must be valid.
The four `sqlplus maintenance` commands (reap, purge, metrics, alerts) read
only `SQLPLUS_DATABASE_URL` and `SQLPLUS_READY_TIMEOUT_S`: they check neither
the master key and its version nor the web build or the target trust anchor.
Exit 0 on success; every failure is exit 1 with one `sqlplus: ...` line on
stderr (a failed connect to the assist database is `... the assist database
is unavailable`; any later driver error is `sqlplus: <command> failed` with
the full command path, e.g. `sqlplus: admin create failed`). An
argument error is exit 2 with one line that never repeats an argv value;
`--help` is unchanged. Ctrl+C (also at the password prompt) prints one line
`sqlplus: interrupted` and exits 130. The password, `--login` and `--display-name` follow
the HTTP text rule (`sqlplus.strict_json.is_contract_text`: no U+0000,
encodable as UTF-8). No password, hash, token, key or DSN is ever printed.

- `sqlplus admin create --login L --display-name N [--password-stdin]` —
  creates an active `admin`. Without `--password-stdin` the password is
  entered twice at a prompt; with it, stdin is read as strict UTF-8 (at most
  4 × 1024 + 2 bytes, exactly one trailing `\n` or `\r\n` dropped). Login
  1..128 and display name 1..256 characters, without surrounding
  whitespace; the password policy is 15..1024 characters. An existing login
  (case-insensitive) is exit 1 and creates nothing. Prints nothing on
  success.
- `sqlplus admin reset-link --login L [--expires-in-seconds N]` — needs
  `SQLPLUS_PUBLIC_ORIGIN`; `N` is 60..86400 (default 900). Prints exactly
  two lines: `reset_url` (`<origin>/login#reset_token=<token>`) and
  `expires_at` (RFC 3339). The link is the intended output; keep it out of
  logs.
- `sqlplus sessions revoke-all` — locks every user row, revokes every
  session with `revoked_at IS NULL` (expired ones included), raises every
  `reset_epoch` in the same transaction, which kills every outstanding
  reset link, and prints only the number of sessions revoked.
- `sqlplus secrets rotate --new-key-version N --new-key-env ENV_NAME` —
  re-encrypts every local secret envelope (`connection` with
  `secret_provider = 'local_aead'`, non-null `extension.auth_ref`) from the
  current key (`SQLPLUS_SECRET_KEY` / `SQLPLUS_SECRET_KEY_VERSION`) to the
  key held in the variable named by `ENV_NAME` (`^[A-Z_][A-Z0-9_]{0,127}$`,
  a valid key different from the current one) with fresh nonces and version
  `N` (canonical integer, greater than the active and every stored
  version). Run it with the API stopped: it takes the maintenance lock
  without waiting (`maintenance lock is held` otherwise), works in one
  transaction and rolls everything back on any error, then decrypts every
  rotated row with the new key as a control. Prints only
  `rotated key_version 1 -> 2: connections=3 extensions=1`. After success
  set `SQLPLUS_SECRET_KEY` to the new key and `SQLPLUS_SECRET_KEY_VERSION=N`
  before starting the API, and back up the new key: an `assist` backup is
  useless without the matching key. Rotating the master key also
  invalidates outstanding reset links.
- `sqlplus revisions export-all --output-dir DIR` — writes every sealed
  revision as `DIR/<slug>/<revision_id>.json` the way `revisions export`
  writes one (docs/API.md «Git-format export/import»); `DIR` must exist. A
  revision already recorded in `git_export` at that path, with its file in
  place, is skipped, so a repeat exports only new revisions. Prints one
  canonical JSON line `{"exported":N,"skipped":M}`.

```
printf '%s\n' "$PASSWORD" | uv run --directory api --frozen sqlplus admin create --login admin --display-name "Admin" --password-stdin
uv run --directory api --frozen sqlplus admin reset-link --login admin --expires-in-seconds 900
uv run --directory api --frozen sqlplus sessions revoke-all
SQLPLUS_NEW_KEY="$NEW_KEY" uv run --directory api --frozen sqlplus secrets rotate --new-key-version 2 --new-key-env SQLPLUS_NEW_KEY
uv run --directory api --frozen sqlplus revisions export-all --output-dir /var/lib/sqlplus/revisions
```

The app does not serve `/openapi.json`, `/docs` or `/redoc`. Compare the
document `app.openapi()` builds with the API.md index (no environment, no
database):

```
uv run --directory api --frozen python ../tools/openapi_diff.py
```

It prints each difference and `<n> differences (<m> operations)`; exit 0 only
when there are none.
