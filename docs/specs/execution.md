# Capability: execution

## Requirement: target не вызывается до commit run=running
Executor SHALL commit `run.status=running` до обращения к target. Недоступный `assist` SHALL давать fail-closed HTTP 503 и `error_class=service_unavailable` без DNS/connect к target (`docs/EXEC_PIPELINE.md` §11; `docs/SECURITY.md` SI-18; `docs/API.md` health/run).

### Scenario: SEC-S3B-01 / SI-18 — assist down не трогает target
- **GIVEN** target probe считает DNS/connect; `assist` остановлен
- **WHEN** вызывают run, preview и export
- **THEN** HTTP 503 и `error_class=service_unavailable`; probe target равен 0; `run` не создан либо lost commit разрешён только по `trace_id` без target side effect

## Requirement: BEGIN READ ONLY — defense in depth, не sandbox
Каждая target transaction SHALL начинаться с `BEGIN READ ONLY` и `SET LOCAL` бюджетов. Это SHALL NOT считаться доказательством отсутствия side effects: DDL в test harness SHALL получать SQLSTATE 25006; user function без `EXECUTE` SHALL не выполняться (`docs/EXEC_PIPELINE.md` §7; `docs/SECURITY.md` SI-04; `docs/EVIDENCE.md` S1b3-4).

### Scenario: SEC-S3B-02 — CREATE TABLE после READ ONLY даёт 25006
- **GIVEN** transaction inspector включён; low-level harness может обойти AST только для одного DDL control; у side-effect user function `EXECUTE` отозван
- **WHEN** выполняют разрешённый SELECT; после `BEGIN READ ONLY` напрямую посылают `CREATE TABLE`; отдельно вызывают функцию обычным product path
- **THEN** control даёт HTTP 200 и видит read-only transaction; DDL получает SQLSTATE `25006`, объект не создан; function attempt до header даёт HTTP 502 и `error_class=driver`; side effect отсутствует

## Requirement: бюджеты, очередь и deadline ограничивают каждый run
Каждый run SHALL быть ограничен overall deadline, statement/lock/idle timeout, row/byte/cell caps, per-user и per-connection concurrency и bounded FIFO queue. Client override SHALL только уменьшать budget; повышение SHALL давать HTTP 400 и `error_class=invalid_request` (`docs/EXEC_PIPELINE.md` §§4.3, 6; `docs/SECURITY.md` SI-05).

### Scenario: SEC-S3B-03 / SI-05 — statement/overall timeout даёт timeout
- **GIVEN** heavy SELECT и controllable budgets
- **WHEN** исчерпывают statement или overall timeout
- **THEN** до header HTTP 504 и `error_class=timeout`; после header HTTP 200 с trailer `timeout`; terminal `run.status=failed` и `run.error_class=timeout`

### Scenario: SEC-S3B-04 — занятые слоты дают queue_timeout без lease
- **GIVEN** user/connection slots заняты
- **WHEN** ждут bounded FIFO timeout, затем освобождают slot
- **THEN** rejected waiter даёт HTTP 503 и `error_class=queue_timeout`; target lease для него не выдаётся; `run.status=failed`; следующий control после освобождения даёт HTTP 200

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

## Requirement: run хранит params_hash, не значения параметров
Structured logs и `run` SHALL NOT содержать parameter values, result cells или raw SQL. `run.params_hash` SHALL быть каноническим хэшем inputs (`docs/SECURITY.md` SI-17; `docs/EXEC_PIPELINE.md` §4; `docs/DATA_MODEL.md` канонизация).

### Scenario: SEC-S3B-07 / SI-17 — sentinel параметра не попадает в лог и run row
- **GIVEN** parameter sentinel влияет на predicate, но не projection
- **WHEN** выполняют run и собирают DB row, error envelope и structured logs
- **THEN** HTTP 200; sentinel отсутствует; `run.params_hash` заполнен; allowlist логов не содержит parameter values, SQL и cells

## Requirement: обрыв клиента отменяет statement и возвращает пул
Production watcher SHALL вызывать `await connection.cancel_safe()`. Обрыв сокета SHALL переводить `run.status=cancelled` и `run.error_class=cancelled` за порог `M-CANCEL` (≤ 5 с): statement не active, транзакция закрыта, тот же `connection_id` пул обслуживает control (`docs/EXEC_PIPELINE.md` §9; `docs/ACCEPTANCE.md` §7.3; `docs/EVIDENCE.md` S1b3-3).

### Scenario: SEC-S3B-08 / M-CANCEL — disconnect даёт cancelled за 5 с
- **GIVEN** долгий query уже получил target lease; named cursor связан с `trace_id`
- **WHEN** разрывают client socket и ждут cleanup, затем короткий control того же `connection_id`
- **THEN** HTTP response n/a; `GET /runs/{trace_id}` HTTP 200 с `status=cancelled` и `error_class=cancelled`; условия 4.1–4.3 `docs/ACCEPTANCE.md` §7.3 истинны за ≤ 5 с; control `succeeded` без рестарта api

### Scenario: SEC-S3B-09 — reaper и normal completion не перезаписывают друг друга
- **GIVEN** normal completion и reaper состязаются за один running row
- **WHEN** управляемо переставляют порядок compare-and-set
- **THEN** `GET /runs/{trace_id}` HTTP 200; ровно один terminal outcome (`succeeded`/`failed`/`cancelled`/`aborted`); второй UPDATE не меняет `finished_at`/`error_class`

## Requirement: серия таймаутов восстанавливает тот же пул
После десяти `error_class=timeout` на одном `connection_id` контрольный короткий run SHALL завершаться `succeeded` через тот же пул за ≤ 10 с без рестарта api (`docs/ACCEPTANCE.md` §7.4).

### Scenario: M-POOL — десять timeout на C, control через C за 10 с
- **GIVEN** `connection_id=C` для `conn_nw_1m`; запрос на этой базе не укладывается в `timeout_ms=100`
- **WHEN** выполняют десять последовательных запусков через C, затем короткий `order_lines_1m` через тот же C
- **THEN** все одиннадцать `run.connection_id` равны C; десять дают `error_class=timeout`; control `status=succeeded`; `recover_s ≤ 10`; процесс api не перезапускали
