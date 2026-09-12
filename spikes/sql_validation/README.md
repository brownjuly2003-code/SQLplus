# S1b2 — проба SQL tokenizer + pglast

Дата прогона: 2026-09-12. Итог: **PASS на Windows и Intel iMac**.

## Гипотеза

Однопроходный state machine может безопасно превратить авторские `:name` в две
формы SQL, сохранить UTF-8 byte position maps и не распознавать параметры внутри
строк, идентификаторов, комментариев, dollar quotes и array slices. Рекурсивный
обход `pglast` должен отклонять все запрещённые AST-узлы и функции, а `bind_sql`
должен без искажения проходить через psycopg 3.3 с непустым service mapping.

Проба одноразовая, лежит только в `spikes/sql_validation/` и не импортируется
кодом продукта.

## Реализация

- `tokenizer.py` различает standard/E/U& strings, U&/обычные quoted identifiers,
  line comments, вложенные block comments и case-sensitive dollar quotes.
- Имена параметров case-sensitive, ASCII, длиной до 128 символов. Рендерер
  строит typed `CAST(%(name)s AS type)` и `CAST($n AS type)` только из canonical
  allowlist типов, сверяет missing/unused metadata и сохраняет occurrences.
- Обе RLE-карты работают в UTF-8 bytes: созданный `CAST` указывает на исходный
  `:`, два байта `%%` — на исходный `%`, удалённый terminator/trivia хранится
  отдельным source range.
- `validator.py` требует один `RawStmt` с корнем `SelectStmt`, рекурсивно
  запрещает DML, `SELECT INTO`, locking clauses и весь function deny-list.
- `check_driver.py` для каждого принятого case выполняет `EXPLAIN` через
  `northwind_ro`. Он также извлекает фактический extended-protocol SQL psycopg и
  побайтно сравнивает авторский подзапрос с `parse_sql`.

## Команды

Windows, из корня репозитория:

```powershell
uv sync --directory spikes/sql_validation --no-build
uv run --directory spikes/sql_validation pytest -q
uv run --directory spikes/sql_validation ruff format --check .
uv run --directory spikes/sql_validation ruff check .
uv run --directory spikes/sql_validation python measure.py
```

Intel iMac: файлы скопированы в свежий snapshot
`~/sqlplus_spikes/sql-validation-s1b2-20260912-run1`, затем один SSH-вызов
оставался прикреплённым до завершения:

```powershell
ssh -o BatchMode=yes julia@192.168.1.133 `
  "sh /Users/julia/sqlplus_spikes/sql-validation-s1b2-20260912-run1/run_macos.sh"
```

Скрипт использует только Postgres.app 16 на 5433, проверяет слушатели до и после,
делает wheel-only `uv sync`, запускает pytest/Ruff/benchmark и печатает
`DONE status=0`.

## Результаты

| Метрика | Windows 11 | macOS 13.7.8 x86_64 |
|---|---:|---:|
| Python | 3.13.7 | 3.13.13 |
| pglast | 8.4 | 8.4 |
| psycopg | 3.3.5 | 3.3.5 |
| Корпус | 121 (60 accept / 61 reject) | тот же |
| pytest | 233 passed, 0 failed, 0 skipped | 233 passed, 0 failed, 0 skipped |
| Полный pipeline p50 | 0,0988 мс | 0,2029 мс |
| Полный pipeline p95 | 0,2319 мс | 0,5076 мс |
| Ruff format/check | PASS | PASS |

Benchmark выполняет 100 раундов по всем 121 cases. Одна выборка включает
tokenizer, pglast parse, рекурсивную AST-проверку и построение исходной позиции
для ожидаемого reject. Порог производительности контрактом не задан.

На Mac PG16/5433 сохранил PID 24623, чужой PG14/55432 — PID 9086. Финальный
вывод завершился `DONE status=0`.

Отдельные наблюдаемые controls подтвердили исходные результаты для modulo,
LIKE, `%` внутри standard/E/dollar strings и комментариев, как с авторскими
параметрами, так и без них. Все 60 accepted cases прошли `EXPLAIN` под
`northwind_ro`; 45 scalar controls дополнительно выполнены и сверены по значению.

## Полная таблица корпуса

`Факт=PASS` означает совпадение verdict, stable message key и исходного UTF-8
byte offset. Для accepted дополнительно указан успешный server `EXPLAIN`.

| Case | Ожидалось | Факт |
|---|---|---|
| `basic_select` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `basic_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `repeated_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `case_sensitive_names` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `standard_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `standard_doubled_quote` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `standard_backslash` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `escape_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `escape_doubled_quote` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `unicode_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `quoted_identifier` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `unicode_quoted_identifier` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `line_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `block_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `nested_block_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `dollar_empty` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `dollar_tag` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `dollar_tag_contains_empty` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `dollar_tag_case` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `cast_operator` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `cast_function` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_slice_literal` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_slice_omitted_lower` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_parameter_subscript` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_parameter_upper` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_two_parameter_bounds` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_nested_parentheses` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `array_nested_brackets` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `unicode_adjacency` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `unicode_alias` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_modulo_no_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_modulo_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_like_no_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_like_parameter` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_standard_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_escape_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_dollar_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_block_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `percent_line_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `terminal_semicolon` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `terminal_semicolon_trivia` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `eof_line_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `identifier_with_native_shape` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `native_in_standard_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `native_in_escape_string` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `native_in_line_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `native_in_block_comment` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `native_in_dollar_quote` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `read_only_cte` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `union` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `intersect` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `except` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `values` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `lateral` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `window_function` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `pg_sleep_allowed` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `pg_sleep_for_allowed` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `pg_sleep_until_allowed` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `safe_qualified_pg_notify` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `safe_quoted_pg_notify` | ACCEPT | PASS: ACCEPT + EXPLAIN |
| `empty_sql` | REJECT `one_select_statement_required` @ null | PASS: REJECT @ null |
| `comments_only` | REJECT `one_select_statement_required` @ null | PASS: REJECT @ null |
| `nul_character` | REJECT `nul_character_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `unterminated_standard_string` | REJECT `unterminated_standard_string` @ 7 | PASS: REJECT @ 7 |
| `unterminated_escape_string` | REJECT `unterminated_escape_string` @ 7 | PASS: REJECT @ 7 |
| `unterminated_unicode_string` | REJECT `unterminated_unicode_string` @ 7 | PASS: REJECT @ 7 |
| `unterminated_quoted_identifier` | REJECT `unterminated_quoted_identifier` @ 12 | PASS: REJECT @ 12 |
| `unterminated_block_comment` | REJECT `unterminated_block_comment` @ 9 | PASS: REJECT @ 9 |
| `unterminated_dollar_quote` | REJECT `unterminated_dollar_quote` @ 7 | PASS: REJECT @ 7 |
| `native_placeholder_one` | REJECT `native_placeholder_reserved` @ 7 | PASS: REJECT @ 7 |
| `native_placeholder_two` | REJECT `native_placeholder_reserved` @ 7 | PASS: REJECT @ 7 |
| `left_boundary_letter` | REJECT `parameter_left_boundary_required` @ 8 | PASS: REJECT @ 8 |
| `left_boundary_digit` | REJECT `parameter_left_boundary_required` @ 8 | PASS: REJECT @ 8 |
| `left_boundary_unicode` | REJECT `parameter_left_boundary_required` @ 9 | PASS: REJECT @ 9 |
| `parameter_name_too_long` | REJECT `parameter_name_too_long` @ 7 | PASS: REJECT @ 7 |
| `metadata_missing` | REJECT `parameter_metadata_missing` @ 7 | PASS: REJECT @ 7 |
| `metadata_unused` | REJECT `parameter_metadata_unused` @ null | PASS: REJECT @ null |
| `slice_name_is_not_parameter` | REJECT `parameter_metadata_unused` @ null | PASS: REJECT @ null |
| `metadata_type_not_allowed` | REJECT `parameter_type_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `multiple_statements` | REJECT `multiple_statements_not_allowed` @ 8 | PASS: REJECT @ 8 |
| `double_terminator` | REJECT `multiple_statements_not_allowed` @ 8 | PASS: REJECT @ 8 |
| `root_insert` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `root_update` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `root_delete` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `root_merge` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `writable_cte_delete` | REJECT `data_modification_not_allowed` @ null | PASS: REJECT @ null |
| `writable_cte_insert` | REJECT `data_modification_not_allowed` @ null | PASS: REJECT @ null |
| `insert_in_subquery` | REJECT `parse_error` @ 22 | PASS: REJECT @ 22 |
| `select_into` | REJECT `select_into_not_allowed` @ 14 | PASS: REJECT @ 14 |
| `for_update` | REJECT `row_locking_not_allowed` @ null | PASS: REJECT @ null |
| `for_share` | REJECT `row_locking_not_allowed` @ null | PASS: REJECT @ null |
| `for_no_key_update` | REJECT `row_locking_not_allowed` @ null | PASS: REJECT @ null |
| `for_key_share` | REJECT `row_locking_not_allowed` @ null | PASS: REJECT @ null |
| `copy` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `lock` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `ddl` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `call` | REJECT `one_select_statement_required` @ 0 | PASS: REJECT @ 0 |
| `set_config` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_catalog_set_config` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_advisory_lock` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_advisory_unlock` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `dblink` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `public_dblink_exec` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `extensions_dblink` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `reporting_dblink` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `lo_import` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_read_file` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_read_binary_file` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_ls_dir` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_stat_file` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_terminate_backend` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_cancel_backend` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_reload_conf` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_notify` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `quoted_pg_notify` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `nested_pg_notify` | REJECT `function_not_allowed` @ 15 | PASS: REJECT @ 15 |
| `pg_notify_after_parameter` | REJECT `function_not_allowed` @ 12 | PASS: REJECT @ 12 |
| `txid_current` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_current_xact_id` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `pg_current_xact_id_if_assigned` | REJECT `function_not_allowed` @ 7 | PASS: REJECT @ 7 |
| `parse_error` | REJECT `parse_error` @ null | PASS: REJECT @ null |

## Расхождения с контрактами

1. В чистой Northwind нет `reporting.pg_notify(text,text)`, хотя §3.2 требует
   этот accepted false-positive control, а S1b2 требует серверный `EXPLAIN` для
   каждого accepted case. Тест создаёт безопасную `IMMUTABLE` fixture на время
   module run, выдаёт минимальные права `northwind_ro`, затем возвращает schema,
   function и grants в исходное состояние. S1c должен явно закрепить fixture как
   часть протокола проверки или разрешить для этого case AST-only проверку.
2. pglast 8.4 не даёт location у `InsertStmt`/`UpdateStmt`/`DeleteStmt`/
   `MergeStmt` и `LockingClause`; syntax error at EOF также приходит с
   `location=None`. Поэтому writable CTE, row locks и EOF parse error корректно
   возвращают `position=null`, как допускает §3.3. `SELECT INTO` имеет только
   location target `RangeVar`, а `FuncCall.location` точно отображается через
   карту, включая вызов после расширенного typed placeholder.

Provisional правило §2.5 для `%` подтверждено без изменения: каждый авторский
`%` нужно удваивать только в `bind_sql`, если wrapper всегда передаёт непустой
service mapping. Normative `docs/*.md` во время S1b2 не изменялись.

## Итог

**PASS.** State machine, две SQL-формы, UTF-8 position maps, recursive AST guard,
deny-list и psycopg rendering доказаны на обеих целевых машинах.
