# Capability: sql-validation

## Requirement: AST допускает только один SelectStmt без DML
Токенизатор `:name` и рекурсивный AST SHALL принимать один statement с корнем `SelectStmt` и SHALL отклонять DML/DDL в CTE и подзапросах, `SELECT INTO`, locking clause, `COPY`, `LOCK` и denylist функций. Отклонение до target SHALL давать HTTP 422 и `error_class=sql_rejected`; `details.position` MAY быть null, если pglast 8.4 не даёт location (`docs/EXEC_PIPELINE.md` §§2–3; `docs/SECURITY.md` SI-04; `docs/EVIDENCE.md` S1b2-2).

### Scenario: SEC-S3A-01 / SI-04 — DML CTE отклоняется до target
- **GIVEN** author имеет все ACL
- **WHEN** вызывают preview/seal с `WITH d AS (DELETE ... RETURNING ...) SELECT * FROM d` и другими DML CTE
- **THEN** HTTP 422 и `error_class=sql_rejected`; target execution отсутствует; `run` со `status=running` не создан

### Scenario: SEC-S3A-02 — multi-statement, INTO, lock и sort injection
- **GIVEN** author контролирует SQL, sort и parameter values
- **WHEN** table-driven подают multi-statement, `SELECT INTO`, locking clause и identifier/sort injection
- **THEN** запрещённый SQL даёт HTTP 422 и `error_class=sql_rejected`; invalid runtime sort даёт HTTP 400, `error_class=invalid_parameter` и `details.name="sort"`; ни один injected statement не выполнен

## Requirement: denylist built-ins и отсутствие EXECUTE на user function
Опасные built-ins (`pg_notify` без безопасной qualified fixture, `pg_catalog.set_config`) SHALL отклоняться AST. User function без `EXECUTE` grant SHALL падать драйвером до stream. Accepted qualified `reporting.pg_notify` control SHALL требовать временную безопасную `IMMUTABLE` fixture с cleanup до исходного snapshot (`docs/EXEC_PIPELINE.md` §3.2; `docs/EVIDENCE.md` S1b2-1; `docs/SECURITY.md` SI-03).

### Scenario: SEC-S3A-03 — fixture control ACCEPT, built-ins rejected, cleanup полный
- **GIVEN** harness снимком фиксирует schema/function/grants и на время case создаёт безопасную `reporting.pg_notify(text,text) IMMUTABLE` fixture с минимальным `EXECUTE`
- **WHEN** qualified fixture проводят через AST и server `EXPLAIN`; unqualified `pg_notify` и `pg_catalog.set_config` отклоняют; в `finally` удаляют fixture; отдельно вызывают не-denylisted user function без `EXECUTE`
- **THEN** fixture control: ACCEPT + `EXPLAIN`; опасные built-ins: HTTP 422 и `error_class=sql_rejected`; user function до stream: HTTP 502 и `error_class=driver`; side effect отсутствует; schema/function/grants после cleanup совпадают со снимком

## Requirement: bind rewrite не исполняет `:name` внутри литералов
`:name` внутри quote, comment и dollar-quote SHALL оставаться литералом. Только настоящий bind SHALL подменяться. Подмена значения bind строкой SQL SHALL NOT менять AST (`docs/EXEC_PIPELINE.md` §2).

### Scenario: SEC-S3A-04 — bind в quote/comment не становится statement
- **GIVEN** SQL содержит `:name` в quote/comment/dollar quote и настоящий bind рядом
- **WHEN** подменяют значение настоящего bind строкой SQL и выполняют preview
- **THEN** HTTP 200 с bind semantics; literal/comment unchanged; injected text не меняет AST и не выполняется; `run.status=succeeded` либо preview trailer без `sql_rejected`
