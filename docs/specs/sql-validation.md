# Capability: sql-validation

## Requirement: AST допускает только один SelectStmt без DML
Токенизатор `:name` и рекурсивный AST SHALL принимать один statement с корнем `SelectStmt` и SHALL отклонять DML/DDL в CTE и подзапросах, `SELECT INTO`, locking clause, `COPY`, `LOCK` и denylist функций. Отклонение до target SHALL давать HTTP 422 и `error_class=sql_rejected`; `details.position` MAY быть null, если pglast 8.4 не даёт location (`docs/EXEC_PIPELINE.md` §§2–3; `docs/SECURITY.md` SI-04; `docs/EVIDENCE.md` S1b2-2).

### Scenario: S12 — encoded names и вложенные конструкции не обходят guard
- **GIVEN** SQL с Unicode-escaped именами опасных функций, quoted qualification, nested CTE, CASE и LATERAL
- **WHEN** его проверяют через `validate_sql`
- **THEN** опасные вызовы отклонены с `function_not_allowed`, DML/locks/INTO/multi-statement — структурным guard, а не syntax error; SQL-подобные литералы и комментарии принимаются

### Scenario: S12 — sort payload отвергается, bind payload остаётся данными
- **GIVEN** SQL payload в column/direction/nulls либо text bind, включая Unicode и placeholder-подобные строки
- **WHEN** сортировка проходит `normalize_sort`, а bind выполняется драйвером на PostgreSQL 16 под `northwind_ro` в READ ONLY
- **THEN** sort даёт `InvalidParameter` с `name=sort` без echo payload; bind возвращается ровно одним NFC-нормализованным значением

### Scenario: SEC-S3A-01 / SI-04 — DML CTE отклоняется до target
- **GIVEN** author имеет все ACL
- **WHEN** вызывают preview/seal с `WITH d AS (DELETE ... RETURNING ...) SELECT * FROM d` и другими DML CTE
- **THEN** HTTP 422 и `error_class=sql_rejected`; target execution отсутствует; `run` со `status=running` не создан

### Scenario: SEC-S3A-02 — multi-statement, INTO, lock и sort injection
- **GIVEN** author контролирует SQL, sort и parameter values
- **WHEN** table-driven подают multi-statement, `SELECT INTO`, locking clause и identifier/sort injection
- **THEN** запрещённый SQL даёт HTTP 422 и `error_class=sql_rejected`; invalid runtime sort даёт HTTP 400, `error_class=invalid_parameter` и `details.name="sort"`; ни один injected statement не выполнен

## Requirement: denylist built-ins и отсутствие EXECUTE на user function
Опасные built-ins (`pg_notify` без безопасной qualified fixture, `pg_catalog.set_config`) SHALL отклоняться AST. Built-ins, выполняющие SQL-текст из значения (`query_to_xml*`, `cursor_to_xml*`, `ts_stat`, `ts_rewrite`), SHALL отклоняться так же. Target connection SHALL возвращаться в pool только после `DISCARD ALL`. User function без `EXECUTE` grant SHALL падать драйвером до stream. Accepted qualified `reporting.pg_notify` control SHALL требовать временную безопасную `IMMUTABLE` fixture с cleanup до исходного snapshot (`docs/EXEC_PIPELINE.md` §3.2; `docs/EVIDENCE.md` S1b2-1; `docs/SECURITY.md` SI-03).

### Scenario: S12 — SQL-текст в built-in и session state пула
- **GIVEN** author SQL передаёт `pg_advisory_lock` или `pg_terminate_backend` сессии той же target role внутри SQL-текста `query_to_xml`, а отдельный target-side wrapper берёт session advisory lock
- **WHEN** preview выполняется на PostgreSQL 16 под `northwind_ro`, wrapper — семь раз подряд
- **THEN** SQL-текст в built-in даёт HTTP 422 и `error_class=sql_rejected` (`function_not_allowed`), lock не взят и чужая сессия жива; каждый preview wrapper — HTTP 200 без error_class, после него lock снят, а все семь идут на одном backend pid

### Scenario: SEC-S3A-03 — fixture control ACCEPT, built-ins rejected, cleanup полный
- **GIVEN** harness снимком фиксирует schema/function/grants и на время case создаёт безопасную `reporting.pg_notify(text,text) IMMUTABLE` fixture с минимальным `EXECUTE`
- **WHEN** qualified fixture проводят через AST и server `EXPLAIN`; unqualified `pg_notify` и `pg_catalog.set_config` отклоняют; в `finally` удаляют fixture; отдельно вызывают не-denylisted user function без `EXECUTE`
- **THEN** fixture control: ACCEPT + `EXPLAIN`; опасные built-ins: HTTP 422 и `error_class=sql_rejected`; user function до stream: HTTP 502 и `error_class=driver`; side effect отсутствует; schema/function/grants после cleanup совпадают со снимком

## Requirement: bind rewrite не исполняет `:name` внутри литералов
`:name` внутри quote, comment и dollar-quote SHALL оставаться литералом. Только настоящий bind SHALL подменяться. Подмена значения bind строкой SQL SHALL NOT менять AST (`docs/EXEC_PIPELINE.md` §2).
`parse_sql` и `bind_sql` сохраняют один и тот же author text, различаясь только
своими placeholder-формами и экранированием `%` для psycopg. Продолжение
строкового литерала с `--` comment SHALL отклоняться с
`string_continuation_comment_not_supported` на первом `--`: PostgreSQL 16 его
допускает, но pglast 8.4 не парсит его, поэтому библиотека fail-closed и не
переписывает comment перед AST-проверкой. Quote continuation применяется только
к строковым литералам, а не к quoted identifiers.

### Scenario: SEC-S3A-04 — bind в quote/comment не становится statement
- **GIVEN** SQL содержит `:name` в quote/comment/dollar quote и настоящий bind рядом
- **WHEN** подменяют значение настоящего bind строкой SQL и выполняют preview
- **THEN** HTTP 200 с bind semantics; literal/comment unchanged; injected text не меняет AST и не выполняется; `run.status=succeeded` либо preview trailer без `sql_rejected`

### Scenario: library part — comment в string continuation fail-closed
- **GIVEN** continuation строкового литерала содержит `--` comment перед
  следующей quoted частью
- **WHEN** библиотека готовит SQL для AST
- **THEN** она даёт `SQLRejected` с
  `message_key=string_continuation_comment_not_supported` и position первого
  `--`, сохраняя оба rendered forms без пред-AST rewrite

### Scenario: library part — comment между quoted identifiers не continuation
- **GIVEN** quoted identifiers разделены comment и newline
- **WHEN** библиотека готовит SELECT
- **THEN** SQL принимается как identifiers, без continuation-диагностики

## Requirement: публичный результат библиотеки токенизации и валидации

Чистая библиотека `sqlplus.sqlcheck` SHALL принимать `sql_text` и
case-sensitive mapping имён параметров на canonical `pg_type` v1. Успешный
`validate_sql` SHALL возвращать `TokenizedSQL` с `bind_sql`, `parse_sql`,
`ordered_names`, `occurrences`, `bind_position_map` и `parse_position_map`.
`ordered_names` содержит уникальные имена в порядке первого появления;
каждая occurrence содержит `name`, 1-based ordinal и UTF-8 byte
полуинтервал исходного `:name`. `bind_sql` использует
`CAST(%(name)s AS <pg_type>)`, `parse_sql` — тот же `CAST($ordinal AS
<pg_type>)`, а canonical type разрешён только из v1 allowlist.

Каждая position map SHALL переводить byte offset rendered SQL обратно в byte
offset авторского SQL. Все байты generated CAST указывают на source `:`,
второй байт escaped `%%` — на author `%`; terminal `;` и trailing trivia
отсутствуют в обеих rendered формах и отражены в `removed_source_ranges`.

### Scenario: library part — renderer сохраняет bind contract
- **GIVEN** валидный SELECT с repeated bind, `%`, Unicode и terminal trivia
- **WHEN** библиотека строит обе rendered формы
- **THEN** unique order, typed CAST, occurrence ordinals и byte maps совпадают
  с авторским SQL; terminal trivia не входит в rendered SQL

## Requirement: единая безопасная ошибка library SQL rejection

Любой lexical, metadata, parse или AST reject SHALL поднимать единственный
`SQLRejected`. Его `details` содержит wire-поля `message_key` и `position`,
где `position` — `{byte, line, column}` исходного author SQL или `null` ровно
в случаях без location у pglast 8.4. Только
`parameter_metadata_missing` и `parameter_metadata_unused` дополнительно
содержат `parameter_name`: первый — имя первой отсутствующей occurrence и её
position, второй — наименьшее по code point неиспользованное имя и
`position=null`. `byte` является 0-based UTF-8 offset, а `line` и `column` —
1-based Unicode coordinates, как в `docs/API.md`. `str()` и `repr()` ошибки,
а также библиотечные логи SHALL NOT содержать author SQL или parameter values.

### Scenario: library part — reject имеет API-safe details
- **GIVEN** SQL с deny-listed функцией после Unicode текста, и отдельный EOF
  parse error
- **WHEN** библиотека отклоняет оба ввода
- **THEN** первый reject содержит mapped author position, второй — `null`, а
  ни marker SQL, ни значение parameter не попадают в exception text или logs

### Scenario: library part — missing metadata возвращает parameter_name
- **GIVEN** `SELECT :missing` и пустой mapping metadata
- **WHEN** библиотека отклоняет SQL
- **THEN** `details` содержит `message_key=parameter_metadata_missing`,
  position первой occurrence и `parameter_name="missing"`

### Scenario: library part — unused metadata возвращает parameter_name
- **GIVEN** SQL без bind и mapping с несколькими неиспользованными именами
- **WHEN** библиотека отклоняет SQL
- **THEN** `details` содержит `message_key=parameter_metadata_unused`,
  `position=null` и наименьшее по code point `parameter_name`

### Scenario: library part — ParseError после multibyte текста сохраняет author position
- **GIVEN** синтаксическая ошибка находится после Cyrillic, supplementary-plane
  либо другого multibyte текста, и отдельный parse error находится в EOF
- **WHEN** библиотека преобразует `ParseError` pglast 8.4 в `SQLRejected`
- **THEN** position указывает на author token с 0-based UTF-8 byte offset и
  1-based Unicode line/column, а EOF error имеет `position=null`
