# Capability: execution

## Requirement: target не вызывается до commit run=running
Executor SHALL commit `run.status=running` до обращения к target. Недоступный `assist` SHALL давать fail-closed HTTP 503 и `error_class=service_unavailable` без DNS/connect к target (`docs/EXEC_PIPELINE.md` §11; `docs/SECURITY.md` SI-18; `docs/API.md` health/run).

### Scenario: SEC-S3B-01 / SI-18 — assist down не трогает target
- **GIVEN** target probe считает DNS/connect; `assist` остановлен
- **WHEN** вызывают run, preview и export
- **THEN** HTTP 503 и `error_class=service_unavailable`; probe target равен 0; `run` не создан либо lost commit разрешён только по `trace_id` без target side effect

### Scenario: SEC-S3B-01 — HTTP view run creates before target access
- **GIVEN** опубликованная ревизия, `can_view` и target probe; отдельно assist pool недоступен либо INSERT не подтверждён
- **WHEN** вызывают `POST /api/v1/reports/{slug}/run`
- **THEN** успешный путь создаёт ровно один committed `running` run до target lease; отказ даёт JSON 503 `service_unavailable`, probe остаётся нулевым и второй run не создаётся

## Requirement: HTTP view guard resolves only an authorized publication
`POST /api/v1/reports/{slug}/run` SHALL use one composed session → CSRF → role-any → `can_view` guard, refreshing idle only after acceptance. It SHALL use the current published revision and SHALL NOT require connection `can_use`; publication already checked that permission. Unknown slug, unpublished report and missing `can_view` SHALL all answer `403 denied` after authentication, without target access or a resource-existence oracle (`docs/API.md` guard and run row; `docs/SECURITY.md` SI-02).

### Scenario: view guard order and false-reject control
- **GIVEN** viewer with published `can_view` but no connection ACL, and three denied cases: unknown slug, unpublished report and no `can_view`
- **WHEN** viewer runs with valid CSRF; separately CSRF is absent
- **THEN** authorized viewer gets HTTP 200 full NDJSON; all three denied cases get the same 403 envelope and do not refresh idle; absent CSRF gets `403 csrf` before the resource stage

## Requirement: HTTP view run frames committed execution and status
`POST /api/v1/reports/{slug}/run` SHALL accept only strict `RunRequest`, load the published revision contracts, and call `open_run_stream` before response start. An omitted `timeout_ms` SHALL use the resolved budget; an explicit `null` SHALL return `400 invalid_request`, while a valid positive integer may lower the budget. Pre-header errors SHALL use a JSON §12 envelope; the body SHALL iterate inside `async with stream` as `application/x-ndjson; charset=utf-8`. `GET /api/v1/runs/{trace_id}` SHALL return the exact `RunStatus` DTO only to owner or admin; a foreign run and an absent run SHALL share `404 not_found`. A malformed path UUID SHALL get router-boundary `404 not_found` under `docs/API.md` identifier rules.

### Scenario: status owner, admin, foreign and terminal read-back
- **GIVEN** one owner run that has just emitted its trailer, an admin, a foreign user and an unknown trace
- **WHEN** each requests `GET /api/v1/runs/{trace_id}`
- **THEN** owner and admin receive the complete terminal DTO at HTTP 200; foreign and unknown traces receive indistinguishable 404 envelopes; malformed UUID receives router-boundary 404

### Scenario: view timeout override distinguishes omission from null
- **GIVEN** one authorized published report with an effective timeout budget
- **WHEN** the viewer runs with no `timeout_ms`, a valid positive integer and explicit `timeout_ms:null`
- **THEN** the first two execute normally, but explicit null returns `400 invalid_request` before run creation

### Scenario: HTTP stream closes on disconnect
- **GIVEN** the ASGI response has sent its header and holds an admission slot and target lease
- **WHEN** `http.disconnect` cancels the body task repeatedly
- **THEN** within a bounded wait both admission slots are free and the connection is back in the pool; terminal cancellation classification is owned by S3b5

## Requirement: BEGIN READ ONLY — defense in depth, не sandbox
Каждая target transaction SHALL начинаться с `BEGIN READ ONLY` и `SET LOCAL` бюджетов. Это SHALL NOT считаться доказательством отсутствия side effects: DDL в test harness SHALL получать SQLSTATE 25006; user function без `EXECUTE` SHALL не выполняться (`docs/EXEC_PIPELINE.md` §7; `docs/SECURITY.md` SI-04; `docs/EVIDENCE.md` S1b3-4).

### Scenario: SEC-S3B-02 — CREATE TABLE после READ ONLY даёт 25006
- **GIVEN** transaction inspector включён; low-level harness может обойти AST только для одного DDL control; у side-effect user function `EXECUTE` отозван
- **WHEN** выполняют разрешённый SELECT; после `BEGIN READ ONLY` напрямую посылают `CREATE TABLE`; отдельно вызывают функцию обычным product path
- **THEN** control даёт HTTP 200 и видит read-only transaction; DDL получает SQLSTATE `25006`, объект не создан; function attempt до header даёт HTTP 502 и `error_class=driver`; side effect отсутствует

### Scenario: SEC-S3B-02 — library part: read-only transaction и safe driver failure
- **GIVEN** target library начинает transaction для validated SELECT, а fixture function не имеет `EXECUTE` у `northwind_ro`
- **WHEN** harness после `BEGIN READ ONLY` посылает DDL; отдельно wrapper исполняет SELECT control и вызов function
- **THEN** DDL получает SQLSTATE `25006` и объект отсутствует; control видит `transaction_read_only=on`; function даёт typed `driver` до header без raw server text

## Requirement: target wrapper строится из sealed descriptor и normalized sort
Descriptor SHALL исполнять `SELECT q.* FROM (<bind_sql>) AS q LIMIT %(__sqlplus_descriptor_limit)s` с typed author binds и integer `0`. Data wrapper SHALL использовать только `psycopg.sql`: `Identifier` для каждого visible column, enum-derived normalized `ORDER BY`, `query_limit`, `offset` и `cell_cap+1` service binds. До psycopg он SHALL mask secret и unauthorized PII type-preserving `CASE`, а затем bounds text/varchar/json/jsonb, base64 bytea без newline и arrays; fixed-width types остаются typed (`docs/EXEC_PIPELINE.md` §5; `docs/SECURITY.md` SEC-S3B-06, SI-06, SI-07).

### Scenario: wrapper shape — descriptor, projection и stable order
- **GIVEN** validated SQL с typed author bind, visible/hidden `none`/`pii`/`secret` columns, normalized sort и effective budget
- **WHEN** library строит descriptor и data wrapper для каждого kind и обоих `can_view_pii`
- **THEN** descriptor limit bound равен 0; data projection не содержит hidden column, preserves `Identifier` names and normalized `ORDER BY`, masks before bounds, and binds `query_limit`, `offset` and `cell_cap+1` without concatenating names

## Requirement: canonical descriptor использует fixed built-in OID table
Library SHALL map only the fixed PostgreSQL built-in OIDs and their arrays to canonical `pg_type`, ignoring typmod. A domain over a supported base type SHALL use that base type because RowDescription returns its OID; a domain over an unsupported type and an array over a domain remain unsupported. It SHALL NFC-normalize ordered `{name, pg_type}` columns and calculate the DATA_MODEL schema object hash through the shared `sqlplus.jcs.sha256_hex`; OIDs never enter the hash. Any other OID SHALL stop before header as typed `driver` with `message_key=run.unsupported_output_type`; a differing stored fingerprint SHALL return typed `schema_drift` with the seen hash (`docs/EXEC_PIPELINE.md` §10.1; `docs/DATA_MODEL.md`).

### Scenario: canonical descriptor — supported matrix, refusal и drift
- **GIVEN** PostgreSQL descriptors for every supported scalar and array, plus domains over supported and unsupported base types, arrays over domains, enums, composites, ranges, multiranges and extension/unsupported types
- **WHEN** library canonicalizes descriptors and compares their fingerprint with a stored revision fingerprint
- **THEN** each supported scalar/array and domain over a supported base type has its fixed canonical type regardless of typmod or OID order in another database; unsupported domain and array over domain return `driver/run.unsupported_output_type` before header; changing column name/order/type changes the hash and a stored mismatch returns `schema_drift` with the seen hash

## Requirement: бюджеты, очередь и deadline ограничивают каждый run
Каждый run SHALL быть ограничен overall deadline, statement/lock/idle timeout, row/byte/cell caps, per-user и per-connection concurrency и bounded FIFO queue. Client override SHALL только уменьшать budget; повышение SHALL давать HTTP 400 и `error_class=invalid_request` (`docs/EXEC_PIPELINE.md` §§4.3, 6; `docs/SECURITY.md` SI-05).

### Scenario: SEC-S3B-03 / SI-05 — statement/overall timeout даёт timeout
- **GIVEN** heavy SELECT и controllable budgets
- **WHEN** исчерпывают statement или overall timeout
- **THEN** до header HTTP 504 и `error_class=timeout`; после header HTTP 200 с trailer `timeout`; terminal `run.status=failed` и `run.error_class=timeout`

### Scenario: SEC-S3B-03 / UX-7 — HTTP answers distinguish outcomes
- **GIVEN** a heavy published SELECT, an empty result, an invalid parameter and a denied report
- **WHEN** calls use `timeout_ms=100` for the heavy query and ordinary budgets for the controls
- **THEN** timeout is JSON 504 before header or an HTTP 200 error trailer after it with terminal `failed/timeout`; empty result succeeds with `complete_empty`, parameter error is 400 `invalid_parameter`, and denial is 403 `denied`

### Scenario: SEC-S3B-04 — занятые слоты дают queue_timeout без lease
- **GIVEN** user/connection slots заняты
- **WHEN** ждут bounded FIFO timeout, затем освобождают slot
- **THEN** rejected waiter даёт HTTP 503 и `error_class=queue_timeout`; target lease для него не выдаётся; `run.status=failed`; следующий control после освобождения даёт HTTP 200

### Scenario: SEC-S3B-04 — library admission FIFO, release and deadline
- **GIVEN** a committed running run, a per-user slot limit and a per-connection FIFO with occupied slots
- **WHEN** waiters enter in order, one queue budget expires, the holder releases, and another overall deadline precedes its queue budget
- **THEN** the user slot is taken first; dequeue and lease issuance are atomic under one admission lock; the surviving waiters acquire in FIFO order; expired waiters have no target lease and release both reservations; queue expiry is `queue_timeout`, earlier overall expiry is `timeout`; a control run after release succeeds

### Scenario: SEC-S3B-04 — watcher withdraws an acquiring waiter
- **GIVEN** a waiter holds both admission reservations while the S2c2 registry is acquiring a target connection
- **WHEN** `cancel_waiter(task)` marks it cancelled before registry `__aenter__` returns and admission confirms issuance under its lock
- **THEN** acquisition is interrupted, any concurrent connection is returned idle without a statement, no lease is issued, both reservations are released, and the run becomes `cancelled/cancelled`; after issuance the hook is a no-op

## Requirement: S3b3 stream bounds, completeness and terminal ownership
The service SHALL open admission, registry lease, read-only transaction, descriptor/schema comparison and named cursor before emitting a header. It SHALL fetch at most 500 rows per call and serialize one row at a time. It SHALL reserve the largest bounded trailer, count header and emitted row LF bytes but not trailer in `byte_count`, and never emit a row beyond `result_cap` or one that does not fit. Exact UTF-8 `cell_cap` SHALL preserve code points and fit the `…[truncated]` marker; oversized decimal-string, bytea and array values SHALL use the marker as a whole, not a prefix. A zero-progress nonempty result exceeding `byte_cap` SHALL fail. The successful trailer SHALL follow target cleanup and a won terminal CAS (`docs/EXEC_PIPELINE.md` §§4.1, 7–8, 11.2).

Raw `asyncio.CancelledError` during open or row iteration SHALL release the cursor, transaction, registry lease and admission slots without a core terminal write; the S3b5 canceller owns the terminal cause, and until then the reaper finishes the running row. A consumer SHALL use `async with stream` or `finally: await stream.aclose()`; a bare `break` from `async for` does not close it. An early explicit close SHALL record `cancelled` with sent counts. Stored terminal error classes SHALL use every §12 message key, status and retryable flag; an unknown stored class SHALL map to `driver`. The trailer reserve SHALL cover the longest §12 error trailer.

### Scenario: raw cancellation at each suspension point
- **GIVEN** a committed running run waiting for the user slot, connection FIFO, registry lease, target transaction, descriptor, or a row fetch
- **WHEN** its task receives raw `asyncio.CancelledError`
- **THEN** every acquired resource and slot is released, no target backend stays idle in transaction, a control run on the same connection succeeds, and the row remains `running` for the canceller or reaper

### Scenario: repeated cancellation during resource release
- **GIVEN** a committed running run holds a real target lease and emits a header, or waits in the connection FIFO before a lease; an admission lock or pool return is delayed
- **WHEN** its anyio task group is cancelled and each suspending await in the cancelled scope raises again
- **THEN** cleanup continues outside that scope until the cursor, transaction, lease, FIFO registration and both admission slots are released; the target connection is idle or closed, a control lease succeeds, the FIFO waiter received no lease, and the run row remains `running` for the watcher or reaper

### Scenario: real registry stream uses autocommit connections
- **GIVEN** a committed running run, a real S2c2 target registry over `northwind`, a real assist connection, and a two-row SELECT
- **WHEN** the service opens and consumes the stream through the registry and named target cursor
- **THEN** it emits a header, both rows and a success trailer; the run is `succeeded/complete`, both admission slots are free, and the returned pool connection is idle and remains autocommit

### Scenario: early break and stored terminal error framing
- **GIVEN** a stream consumed under `async with`, and separately a lost terminal CAS with any stored §12 error class
- **WHEN** the consumer breaks after the header, or the stored outcome is read back
- **THEN** block exit releases resources and records `cancelled` with zero sent rows and the header byte count; read-back yields that class's §12 key in an error trailer within the reserved byte budget, while an unknown class yields `driver`

### Scenario: UX-5 — bounded NDJSON records and exact reasons
- **GIVEN** a 501-row result with `row_cap=500`, plus a page-size-limited run and exact-at-cap controls
- **WHEN** the service emits header, rows and trailer
- **THEN** only 500 rows are serialized; a discovered 501st gives `truncated/row_cap`, or `page_size` when the effective page is smaller; exact row, byte and cell cap values remain complete; every record ends in LF and reasons match observed caps only

### Scenario: SEC-S3B-05 / M-MEM-VIEW — library serialization bounds
- **GIVEN** `repeat('x', 50000000)`, 1–4-byte UTF-8 boundaries, numeric, bytea and array cells
- **WHEN** the wrapper and stream run under the cell and byte caps while RSS is sampled by ACCEPTANCE §7.2
- **THEN** psycopg receives at most `cell_cap+1` PostgreSQL characters for the large cell; bounded output fits exactly, `truncated_cells` is sorted and unique, oversized non-string wire values become the whole marker, and peak RSS is at most baseline + 150 × 1024 × 1024

### Scenario: byte cap, error framing and CAS race
- **GIVEN** an open stream with an insufficient first-row budget, a positive-progress byte limit, and a competing terminal writer
- **WHEN** the service reaches each boundary
- **THEN** zero progress gives an error trailer and `failed/byte_cap`; positive progress gives `succeeded/truncated` with `byte_cap`; a successful trailer follows a visible terminal run row; a lost CAS yields the stored terminal error class, while an assist write/read-back failure ends at EOF without a trailer; a pre-header failure keeps its typed §12 error

## Requirement: masking и type-specific wire bound до psycopg
Masking и type-specific bound SHALL выполняться в SELECT wrapper до передачи variable-width value в psycopg. Python SHALL затем применять точный UTF-8 `cell_cap` и `byte_cap`. Raw 50e6 SHALL NOT попадать в process output (`docs/EXEC_PIPELINE.md` §§5, 7, 13; `docs/SECURITY.md` SI-07; `docs/ACCEPTANCE.md` §7.2).

### Scenario: SEC-S3B-05 / SI-07 / M-MEM-VIEW — raise budget 400, caps truncated, RSS в пороге
- **GIVEN** client посылает повышенный timeout; fixtures превышают row/cell caps, включая variable-width cell `repeat('x', 50e6)`
- **WHEN** повышают runtime budget; отдельно превышают row/cell cap и измеряют value на границе psycopg и RSS процесса api по протоколу `docs/ACCEPTANCE.md` §7.2
- **THEN** raise даёт HTTP 400 и `error_class=invalid_request`; caps дают HTTP 200, `run.status=succeeded`, `run.completeness=truncated` и exact reasons; psycopg получает только server-bounded projection; peak RSS ≤ baseline + 150 × 1024 × 1024; сырые 50e6 символов в ответе отсутствуют

### Scenario: SEC-S3B-06 / SI-06 — disclosure одинакова для view/preview/drill/export
- **GIVEN** result содержит `none`, `pii`, `secret` sentinels; table-driven `can_view_pii=false|true`
- **WHEN** прогоняют общий wrapper для view, preview, drill и export в обоих permission cases
- **THEN** HTTP 200; `secret` всегда `***` и `masked=true`; `pii` raw только при `can_view_pii=true`; raw sentinel отсутствует в output, errors и links

### Scenario: SEC-S3B-06 / SI-06 — library part: wrapper never yields masked raw cells
- **GIVEN** table-driven visible `none`, `pii` and `secret` sentinel columns for view, preview, drill and export with both PII permissions
- **WHEN** library builds and executes the common data wrapper
- **THEN** `secret` and unauthorized PII raw sentinels never leave the wrapper; descriptor `pg_type` is retained and the server-side mask bitmap marks those headers as `masked=true`

### Scenario: SEC-S3B-06 — HTTP view masks from the published columns
- **GIVEN** the same sealed none, PII and secret columns, with `can_view_pii` false and true
- **WHEN** both authorized viewers run the report
- **THEN** header label and format come from the published revision; secret remains `***`, PII is raw only when permitted, and no masked sentinel appears in the HTTP body

## Requirement: target transaction fixes tokenizer assumptions locally
Target library SHALL issue `BEGIN READ ONLY`, then transaction-local `statement_timeout`, `lock_timeout` and `idle_in_transaction_session_timeout` from validated effective integers through bound `set_config(..., true)`, plus timezone UTC and `standard_conforming_strings=on`. It SHALL name the server cursor `sqlplus_` plus the 32 lowercase hexadecimal trace-id characters; author SQL SHALL never set these values (`docs/EXEC_PIPELINE.md` §7.2; `docs/SECURITY.md` SEC-S3B-02).

### Scenario: target transaction — local settings survive hostile session defaults
- **GIVEN** a target session has session-level `standard_conforming_strings=off` before library transaction start and a valid budget/trace id
- **WHEN** library opens its target transaction
- **THEN** `transaction_read_only=on`, all three local timeout values, UTC and `standard_conforming_strings=on` are observed; a backslash in a standard string is literal and the generated cursor name contains only the fixed prefix plus trace hex

## Requirement: run хранит params_hash, не значения параметров
Structured logs и `run` SHALL NOT содержать parameter values, result cells или raw SQL. `run.params_hash` SHALL быть каноническим хэшем inputs (`docs/SECURITY.md` SI-17; `docs/EXEC_PIPELINE.md` §4; `docs/DATA_MODEL.md` канонизация).

### Scenario: SEC-S3B-07 / SI-17 — sentinel параметра не попадает в лог и run row
- **GIVEN** parameter sentinel влияет на predicate, но не projection
- **WHEN** выполняют run и собирают DB row, error envelope и structured logs
- **THEN** HTTP 200; sentinel отсутствует; `run.params_hash` заполнен; allowlist логов не содержит parameter values, SQL и cells

### Scenario: SEC-S3B-07 / SI-17 — library part: hash inputs не раскрывает значение
- **GIVEN** два bounded плоских parameter objects отличаются только distinctive sentinel value
- **WHEN** library нормализует NFC, вычисляет `params_hash` и создаёт `run`
- **THEN** hashes различаются; в returned value, exception и allowlisted log record sentinel отсутствует, а `run` содержит только lowercase SHA-256 hash

### Scenario: SEC-S3B-07 — HTTP predicate uses a private bound parameter
- **GIVEN** a published SQL predicate takes a distinctive parameter sentinel absent from the projection
- **WHEN** two HTTP runs send different sentinel values
- **THEN** results and stored `params_hash` differ, while the sentinel is absent from the run row, structured logs and error envelope

## Requirement: обрыв клиента отменяет statement и возвращает пул
Production watcher SHALL вызывать `await connection.cancel_safe()`. Обрыв сокета SHALL переводить `run.status=cancelled` и `run.error_class=cancelled` за порог `M-CANCEL` (≤ 5 с): statement не active, транзакция закрыта, тот же `connection_id` пул обслуживает control (`docs/EXEC_PIPELINE.md` §9; `docs/ACCEPTANCE.md` §7.3; `docs/EVIDENCE.md` S1b3-3).

### Scenario: SEC-S3B-08 / M-CANCEL — disconnect даёт cancelled за 5 с
- **GIVEN** долгий query уже получил target lease; named cursor связан с `trace_id`
- **WHEN** разрывают client socket и ждут cleanup, затем короткий control того же `connection_id`
- **THEN** HTTP response n/a; `GET /runs/{trace_id}` HTTP 200 с `status=cancelled` и `error_class=cancelled`; условия 4.1–4.3 `docs/ACCEPTANCE.md` §7.3 истинны за ≤ 5 с; control `succeeded` без рестарта api

### Scenario: SEC-S3B-08 — HTTP watcher starts after commit
- **GIVEN** HTTP run committed `running` and its body is still waiting for admission, or is fetching a named cursor
- **WHEN** the real client disconnects or the committed overall deadline expires
- **THEN** an independent watcher records the first cause and cancels the run without waiting for a response body read; disconnect gives `cancelled/cancelled`, deadline gives `failed/timeout`, and the status endpoint reports that outcome

## Requirement: watcher owns cancellation cause and ordered cleanup
Immediately after run commit, an independent watcher SHALL observe ASGI disconnect and the deadline derived from committed `deadline_at`. The first cause SHALL be immutable. Before target lease issuance it SHALL withdraw the waiter under the admission lock, release user and connection reservations, and finish the run by terminal CAS without target connect or pool reset. After lease issuance it SHALL call async `cancel_safe()`, await the active operation, roll back, reset or close the target connection on error, release the slots, and only then attempt terminal CAS. A losing CAS SHALL preserve the reaper's outcome. SQLSTATE `57014` SHALL be `cancelled` for client or shutdown cause and `timeout` for statement or overall deadline; a lost connection SHALL be `connection` (`docs/EXEC_PIPELINE.md` §§9.1, 11.2, 12).

### Scenario: queued disconnect and deadline do not contact target
- **GIVEN** a committed run waits for a user slot or target FIFO lease
- **WHEN** disconnect wins, and separately the overall deadline wins before queue timeout
- **THEN** the waiter and reservations are released without DNS/connect/reset; the terminal rows are respectively `cancelled/cancelled` and `failed/timeout`; another valid queued run still acquires its slot

### Scenario: cancellation after lease cleans before terminal CAS
- **GIVEN** an active named cursor fetch and a leased target connection
- **WHEN** disconnect, shutdown or overall deadline wins
- **THEN** watcher calls `cancel_safe()`, waits for the operation, rolls back, resets or closes the connection, releases both slots, then writes the cause-based terminal CAS; a reaper winner is never overwritten, and a short control query on that pool succeeds

### Scenario: SQLSTATE 57014 and explicit close use the recorded cause
- **GIVEN** a fetch or an early stream close after a recorded client, shutdown or deadline cause
- **WHEN** psycopg reports `57014`, or the consumer closes the stream
- **THEN** client/shutdown records `cancelled/cancelled`, deadline records `failed/timeout`, and connection loss remains `failed/connection`

## Requirement: graceful shutdown drains admitted runs
The serving launcher SHALL own SIGTERM or its Windows equivalent before Uvicorn exits. It SHALL atomically close admission to new view, preview, drill and export runs, giving HTTP 503 without a target lease. Already active runs SHALL have 30 seconds to finish normally. After that grace period, the launcher SHALL cancel the remainder with cause `shutdown`, await their cleanup and terminal updates, and only then set `server.should_exit`; process exit SHALL occur within 35 seconds of the signal. On Windows the launcher SHALL install and verify a `SelectorEventLoop` (`docs/EXEC_PIPELINE.md` §§7, 9.2).

The client of a shutdown-cancelled run is still connected, so after `cancel_safe()` its body SHALL have 2 seconds to end its own response: HTTP 499 `cancelled` before the response starts, or the `cancelled` trailer after the NDJSON header; the run SHALL NOT surface as HTTP 500 `internal`. A body that does not settle in that window SHALL be cancelled; a disconnect has no window. If cleanup outlasts the 4-second wait that follows the cancel, the exit SHALL still proceed, and that run stays `running` for the reaper (`docs/EXEC_PIPELINE.md` §11.3).

### Scenario: shutdown cancels active work and rejects new work
- **GIVEN** a real socket server with a long active run and another authorized viewer
- **WHEN** the launcher receives a termination signal
- **THEN** a new run gets 503 without target connect, the active run gets `cancelled/cancelled` after the grace period, and the process exits within 35 seconds after cleanup

### Scenario: normal completion while draining is retained
- **GIVEN** an admitted run can finish during the 30-second drain window
- **WHEN** shutdown starts and that run completes before the grace period ends
- **THEN** it remains `succeeded`, its terminal row is not changed to `cancelled`, and the launcher may exit after all active runs finish

### Scenario: a shutdown-cancelled client sees cancelled, not internal
- **GIVEN** a connected client of an export before its first row, and separately of a view after its NDJSON header
- **WHEN** the grace period ends and the launcher cancels them with cause `shutdown`
- **THEN** the export gets HTTP 499 with `error_class=cancelled`, the view's last NDJSON line is a `cancelled` error trailer, both rows are `cancelled/cancelled`, and the log has no `http.unhandled`; a body that ignores the cancel past the window is cancelled, and a cleanup that outlasts the wait does not hold the exit

### Scenario: SEC-S3B-09 — reaper и normal completion не перезаписывают друг друга
- **GIVEN** normal completion и reaper состязаются за один running row
- **WHEN** управляемо переставляют порядок compare-and-set
- **THEN** `GET /runs/{trace_id}` HTTP 200; ровно один terminal outcome (`succeeded`/`failed`/`cancelled`/`aborted`); второй UPDATE не меняет `finished_at`/`error_class`

### Scenario: SEC-S3B-09 — library part: terminal CAS имеет одного победителя
- **GIVEN** один `running` row и two ordered database transactions для normal completion и reaper
- **WHEN** сначала выполняют reaper CAS, затем completion CAS, и отдельно в обратном порядке
- **THEN** ровно один UPDATE возвращает row; проигравший возвращает zero rows и не меняет `finished_at`, counters или `error_class`

## Requirement: parameter adapter принимает только sealed wire forms
`sqlplus.execution` SHALL принимать плоский object максимум из 100 names и возвращать
typed mapping для `sqlplus.sqlcheck.validate_sql(...).bind_sql`. Sealed name имеет
grammar `[A-Za-z_][A-Za-z0-9_]{0,127}` и не имеет prefix `__sqlplus_`; sealed
`allowed_values` — NFC-normalized scalar list максимум из 1000 entries и 256 KiB
JCS UTF-8. До hash object
нормализуется Unicode NFC один раз в keys и string values. Object больше 256 KiB
UTF-8, non-object получает `invalid_parameter` с `details.name=null`; nested
object/array, non-finite number и int, не представимый IEEE-754 double exactly,
lone surrogate string получают тот же class с минимальным name в code-point
order. Все остальные
refusals имеют `details.name` parameter name и не содержат value.

### Scenario: parameter adaptation — strict forms, defaults и allowed values
- **GIVEN** sealed specs для nine `CANONICAL_PARAMETER_TYPES`, optional null,
  required default и `allowed_values`
- **WHEN** adapter получает valid edge values и отдельно malformed, out-of-range
  или wrong JSON forms
- **THEN** smallint/integer принимают only JSON int in int16/int32 range;
  bigint принимает `0|-?[1-9][0-9]*` in int64 and numeric принимает
  `-?(0|[1-9][0-9]*)(\.[0-9]+)?` max 256 chars; both reject JSON number,
  exponent, plus, whitespace and underscores; boolean is only bool; date is
  ISO `YYYY-MM-DD`; timestamptz has RFC 3339 offset and is UTC; uuid is lowercase
  canonical; text/default is at most 64 KiB UTF-8. Missing non-null default fills,
  explicit null is accepted only for optional, and `numeric` allowed values compare
  by Decimal value (`"1.0" == "1.00"`), timestamptz by instant, UUID by value and
  NFC text by code points.

### Scenario: parameter adaptation — deterministic refusal order
- **GIVEN** raw names include unknown, a missing required spec and a null required spec
- **WHEN** adapter prepares the request
- **THEN** it rejects unknown names first, then fills defaults, then rejects missing
  required names and finally required null; prefix `__sqlplus_` and more than 100
  contract/request parameters are rejected as `invalid_parameter`

## Requirement: parameter hash preparation is separable from adaptation
`prepare_parameter_hash(parameters, specs)` SHALL return an immutable NFC effective
object (with non-null defaults) and its `params_hash` after only whole-object
bounding. `adapt_prepared(prepared, specs)` SHALL subsequently perform the ordered
unknown/default/missing-required/required-null/type/allowed-value passes. The
one-call adapter MAY compose these two public stages.

### Scenario: prepared invalid value retains its audit hash
- **GIVEN** a bounded parameter object whose value has the wrong sealed type
- **WHEN** the caller prepares its hash, creates a running run, then adapts it
- **THEN** preparation succeeds without exposing the value; adaptation returns
  `invalid_parameter` only after the run has its `params_hash`, and the caller can
  finish that row as failed with `invalid_parameter`

### Scenario: required passes precede every type pass
- **GIVEN** required integer parameters `a` and `b`, with `a` null or malformed and
  `b` absent
- **WHEN** the prepared object is adapted
- **THEN** the refusal names `b`; all missing required names are considered before
  required null, all required null before type adaptation, and each failed pass
  chooses the smallest name in code-point order

## Requirement: timestamptz wire form is bounded RFC 3339
The timestamptz adapter SHALL accept only `YYYY-MM-DD` plus `T|t`, `HH:MM:SS`, an
optional one-to-six-digit fractional part, and `Z|z` or a `+|-HH:MM` offset. It
checks calendar/time/offset ranges before constructing a datetime and normalizes a
representable value to UTC. It refuses a space separator, a leap second, offset
components outside their ranges, a year outside 0001--9999, and fractions longer
than six digits as `invalid_parameter`.

### Scenario: timestamptz preserves strict accepted and refused boundaries
- **GIVEN** lower-case `t`/`z`, one and six fraction digits, offsets `+23:59` and
  `-23:59`, invalid offset minutes, leap second and UTC-overflowing edge values
- **WHEN** each value is adapted
- **THEN** each valid representable value is UTC; malformed, over-precise and
  UTC-overflowing values return `invalid_parameter` with the parameter name

## Requirement: params_hash uses bounded RFC 8785 JCS inputs
`params_hash` SHALL be lowercase SHA-256 of RFC 8785 JCS UTF-8 from the NFC
bounded raw parameter object after non-null defaults are inserted and before type
adaptation. Thus wrong type and unknown scalar values are hashed before their later
adapter refusal. Bigint/numeric remain their lexical decimal strings in JCS. The
shared `sqlplus.jcs` covers JSON null/bool/string/number/array/object, sorts object
keys by UTF-16 code units, emits ES `JSON.stringify` escaping and ES2015 IEEE-754
number form, and rejects lone surrogates, NaN, infinities and inexact Python ints.

### Scenario: params_hash — canonical JCS is stable and sensitive
- **GIVEN** RFC 8785 number vectors, keys U+E000 and U+1F600, NFC/NFD equivalent
  input and the schema object `{"columns":[{"name":"café","pg_type":"text"}]}`
- **WHEN** the library serializes and hashes them
- **THEN** number strings follow ES2015, UTF-16 key sorting is used, NFC/NFD and key
  order produce equal hashes, a changed value produces a different hash, defaults
  are present, and the schema hash is
  `54918b6cace34c26268c7fdc784c5a9e17a99ad341d62c68a40910b1dcdbee98`

## Requirement: budget resolution is monotonic and auditable
The execution library SHALL start with profile defaults, then accept only positive
connection defaults and sealed revision `budget`/`export_budget` that do not raise
an already resolved value.
It stores effective caps/timeouts plus `connection_max_concurrency` and
`max_concurrent_runs` in the audit object. Runtime accepts only `page_size` for
view/drill and `timeout_ms` for view. A raised/non-positive/unknown runtime or
stored budget key is `invalid_request`; offset is an exact int in
`0..2147483647` and strictly below effective `row_cap`. `page_size` is positive
and is clamped, rather than rejected, to `row_cap-offset`. Preview and export have
no client offset: their library offset is fixed at zero. Connection concurrency is
bounded to `1..32` and user concurrency to `1..16`.

### Scenario: budget resolution — profile, restrictive layers and page derivation
- **GIVEN** each profile and successively stricter connection, revision and runtime values
- **WHEN** the library resolves a view, preview, drill and export budget
- **THEN** it preserves the strictest value; view/drill derive
  `remaining_row_cap=row_cap-offset`, `result_cap=min(page_size, remaining_row_cap)`
  and `query_limit=result_cap+1`; export has no page and uses
  `result_cap=row_cap`, `query_limit=row_cap+1`; preview uses profile page size

### Scenario: budget resolution — raises and invalid pagination are refused
- **GIVEN** any layer attempts a raise, zero/negative value, invalid offset or
  runtime key outside the profile allowance
- **WHEN** the budget is resolved
- **THEN** it raises `invalid_request` before target contact

## Requirement: every paged profile caps audit page size at row_cap
After connection and revision restrictions, each non-export profile SHALL store a
`page_size` no greater than its effective `row_cap`. Preview has no runtime page
override and uses `min(200, row_cap)`; view and drill also apply the remaining cap
after offset.

### Scenario: preview page size follows a lowered row cap
- **GIVEN** preview row_cap is lowered below 200 first by the connection and then by
  the sealed revision budget
- **WHEN** the library resolves preview
- **THEN** `page_size`, `result_cap` and `remaining_row_cap` equal the lowered cap

## Requirement: sort normalization preserves sealed stable suffix
The execution library SHALL return normalized sort items, not SQL. It accepts at
most 16 unique client columns only when each exists in immutable
`revision_column` and is sortable, and only `asc|desc` plus `first|last` enums.
It removes client occurrences of sealed tie-breaker columns, then appends every
tie-breaker exactly once in contract order with sealed direction/null placement.

### Scenario: sort normalization — default and stable keys
- **GIVEN** immutable sortable columns and a default contract with ordinary and
  tie-breaker columns
- **WHEN** client sends empty sort, only keys, a key with opposite direction, or
  ordinary prefix plus a key
- **THEN** empty sort is the complete default, key-only is the suffix, client key
  direction/nulls is ignored, ordinary prefix order is preserved and suffix occurs once

### Scenario: sort normalization — invalid shapes fail closed
- **GIVEN** more than 16 items, duplicate columns, unknown/non-sortable column or invalid enum
- **WHEN** normalization runs
- **THEN** every case returns `invalid_parameter` with `details.name="sort"`

## Requirement: run rows are created and terminated by database-owned time
The execution library SHALL create one committed `running` run row with new UUID
trace, valid revision/draft target combination, effective budget, `params_hash`
and lowercase SHA-256 `sql_hash`; view/drill/export receive sealed revision text
and preview receives saved draft text. One INSERT reads database `clock_timestamp()`
once and returns `started_at` plus `deadline_at=started_at+overall_timeout_ms`;
the application auth clock is never used. Unconfirmed insert/commit raises the
service-unavailable library error after at most one read by the generated trace,
never a second INSERT. Terminal outcomes use conditional `status='running'` CAS
only: succeeded with complete/complete_empty/truncated and null class, failed with
an allowed error class, cancelled/cancelled, or aborted/deadline_reaper.

### Scenario: run lifecycle — create, constraints and every terminal outcome
- **GIVEN** a migrated fresh assist database and valid run inputs
- **WHEN** library creates each kind, writes every allowed terminal outcome and
  separately attempts an invalid target combination
- **THEN** created row is committed running with `deadline_at > started_at`; each
  valid outcome writes once; PostgreSQL CHECK constraints reject the invalid row

## Requirement: run creation requires an idle connection and independent recovery
Before INSERT, `create_run` SHALL require the assist connection transaction status
to be IDLE. A closed or broken connection, or one whose status is `UNKNOWN`, SHALL
raise `AssistUnavailable` without inserting; a live connection in another status
shall raise a programming error without inserting. If commit is not confirmed, it
SHALL never read the writer connection. It MAY confirm the trace only through the
separately supplied `recovery_connection()`; without that factory it raises
`AssistUnavailable`.

### Scenario: failed commit acknowledgement cannot expose an uncommitted run
- **GIVEN** a caller transaction, an INSERT whose commit acknowledgement fails, and
  an independent observer connection, and closed or backend-terminated writer
  connections
- **WHEN** creation is attempted inside the caller transaction, without recovery,
  with a separate recovery factory after a lost acknowledgement, and through each
  unavailable writer connection
- **THEN** the caller transaction gets a programming error and the observer sees no
  row; unavailable writers and no-recovery raise `AssistUnavailable`; only the
  separate recovery factory may return the committed trace

### Scenario: async run creation preserves the same confirmation rule
- **GIVEN** an async assist connection, a separate async recovery connection and a simulated lost commit acknowledgement
- **WHEN** `create_run_async` attempts one INSERT and independent trace read-back
- **THEN** it returns only a confirmed committed row, never issues a second INSERT, and refuses closed or caller-transaction connections before target access

### Scenario: reaper — stable cutoff only advances expired running rows
- **GIVEN** running rows before, at and after an injected cutoff plus a terminal row
- **WHEN** reaper reads database operation time once or receives the injected cutoff
  and performs its parameterized CAS
- **THEN** only deadline strictly before cutoff becomes `aborted/deadline_reaper`;
  rows at/after cutoff and terminal rows remain unchanged, and the predicate contains
  no `clock_timestamp()`

## Requirement: серия таймаутов восстанавливает тот же пул
После десяти `error_class=timeout` на одном `connection_id` контрольный короткий run SHALL завершаться `succeeded` через тот же пул за ≤ 10 с без рестарта api (`docs/ACCEPTANCE.md` §7.4).

### Scenario: M-POOL — десять timeout на C, control через C за 10 с
- **GIVEN** `connection_id=C` для `conn_nw_1m`; запрос на этой базе не укладывается в `timeout_ms=100`
- **WHEN** выполняют десять последовательных запусков через C, затем короткий `order_lines_1m` через тот же C
- **THEN** все одиннадцать `run.connection_id` равны C; десять дают `error_class=timeout`; control `status=succeeded`; `recover_s ≤ 10`; процесс api не перезапускали

## Requirement: очередь подключения и слоты пользователя под нагрузкой ×1M
Одновременных target-запросов одного подключения SHALL быть не больше `connection.max_concurrency`; остальные ждут в FIFO подключения не дольше `queue_timeout_ms` и получают `queue_timeout` (HTTP 503 до первого byte). Слот пользователя (`max_concurrent_runs`) SHALL заниматься до FIFO подключения: запросы одного пользователя сверх его слотов не стоят в FIFO впереди других (`docs/EXEC_PIPELINE.md` §7.1, `docs/ACCEPTANCE.md` §7.7, `plan.md` S13).

### Scenario: UI-6 / S13 — max_concurrency=2 и пять запросов на ×1M
- **GIVEN** подключение к `northwind_1m` с `max_concurrency=2` и `queue_timeout_ms=7000`; тяжёлый join `order_details` без индекса не укладывается в view `timeout_ms=5000`
- **WHEN** пять пользователей запускают его с шагом 0,3 с
- **THEN** у target не больше двух активных backend; первые два допущены сразу, третий и четвёртый — после 3–7 с ожидания, все четыре `failed/timeout`; пятый через 7–9 с получает HTTP 503 и `failed/queue_timeout`; у пяти run один `connection_id`

### Scenario: S13 — один пользователь не блокирует других
- **GIVEN** подключение F к `northwind_1m` с `max_concurrency=4`, у пользователей `max_concurrent_runs=4`
- **WHEN** пользователь A отправляет в F восемь тяжёлых запросов с `timeout_ms=3000`, через 0,6 с пользователь B — короткий запрос в F, через 1 с пользователь C — короткий `order_lines_1m` через другое подключение
- **THEN** первые четыре запроса A допущены сразу, остальные четыре — не раньше чем через 2,5 с, все восемь `timeout`; B допущен не позже 1,5 с после первого завершения A (FIFO запросов дал бы около 3 с); C допущен быстрее 2 с; B и C возвращают строки заказа 10248

### Scenario: S13 — пять одновременных пользователей и первая страница ×1M
- **GIVEN** `order_lines_1m` (`REF-3` на ×1M) с пустым `order_id`; подключение с `max_concurrency=4`
- **WHEN** пять пользователей одновременно открывают первую страницу
- **THEN** каждый получает HTTP 200 и 100 строк, первая — заказ 10248; trailer `truncation_reasons=["page_size"]`; run `succeeded/truncated`, `row_count=100`; p95 худшего `duration_ms` раунда из 20 повторов записан в `docs/PERF.md`

## Requirement: S12-DISC-01 — ошибки, исключения и NOTICE не раскрывают значения
Текст ошибки target, значение report parameter и сообщение исключения после первого byte SHALL NOT попадать в response, строку `run`, `GET /runs/{trace_id}` и stdout/stderr процесса api: остаются только `error_class` и `message_key`. View и preview с ошибкой после header SHALL давать trailer `driver`; export — envelope 502 `driver` до первого byte и обрыв файла после него. NOTICE и WARNING target session SHALL NOT попадать в stdout/stderr процесса. Единственный echo input — `details.name` у `invalid_parameter` для ключа запроса, которого нет среди parameters ревизии (`docs/API.md` «Error envelope»; `docs/SECURITY.md` §6.3).

### Scenario: S12-DISC-01 — ошибка target цитирует PII
- **GIVEN** viewer без `can_view_pii` с правом export; report, чья строка 1 (в другом report — строка 600) падает cast-ошибкой, которая цитирует значение PII-колонки
- **WHEN** выполняют view первого report, export обоих и preview автора с SQL первого
- **THEN** view и preview — HTTP 200, header и trailer `driver`; export строки 1 — HTTP 502 `driver`; export строки 600 — HTTP 200 и partial CSV из 501 строки с `***` в PII-колонке; каждый run `failed`/`driver`; sentinel отсутствует в response, `run`, `GET /runs/{trace_id}` и stdout/stderr

### Scenario: S12-DISC-01 — значения и ключи parameters
- **GIVEN** report с text-параметром в predicate и integer-параметром
- **WHEN** выполняют view и export с sentinel в text-параметре, view с sentinel в integer-параметре и view с sentinel как лишним ключом
- **THEN** view — три row, export — три строки CSV; integer — HTTP 400 `invalid_parameter` и `details` ровно `{"name":"upto"}`; лишний ключ — HTTP 400 и `details.name` равен ключу; в четырёх `run`, их `GET /runs/{trace_id}` и stdout/stderr sentinel отсутствует

### Scenario: S12-DISC-01 — исключение после первого byte и NOTICE target
- **GIVEN** сериализация строки бросает `RuntimeError` с sentinel; отдельно pooled target connection выполняет `DO` с `RAISE NOTICE` и `RAISE WARNING` с sentinel
- **WHEN** выполняют view и export; notices собирает handler теста
- **THEN** view — HTTP 200, header и trailer `driver`; export — HTTP 200 и файл из одного header; run `failed`/`driver`; handler видит оба сообщения; sentinel отсутствует в response, `run`, `GET /runs/{trace_id}` и stdout/stderr
