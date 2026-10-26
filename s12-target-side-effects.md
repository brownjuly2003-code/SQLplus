# S12 — side effects доступных функций (S12-TARGET-02)

Срез 2026-10-23 поверх S10/S12 WIP, без commit/push и MyFlow.

- [x] Воспроизвести обход deny-list через built-in с SQL-текстом на PostgreSQL 16.
- [x] Закрыть обход в AST и сбрасывать session state пулового соединения.
- [x] Показать мутацией, что тест пула отличает сброс от закрытия соединения.
- [x] Прогнать весь API-набор и записать границы.

## Находка

Deny-list AST (`set_config`, `pg_advisory_*`, `pg_terminate_backend`,
`dblink*` и другие) проверяет только сам запрос. `query_to_xml('SELECT …')`
и ещё шесть built-ins выполняют SQL-текст из значения, поэтому любое
запрещённое имя проходило внутри строкового литерала. На iMac/PostgreSQL 16
до исправления через обычный preview автора:

- `query_to_xml('SELECT pg_advisory_lock(K)', …)` — 200; после run пуловое
  соединение `sqlplus` продолжало держать session advisory lock: `ROLLBACK`
  его не снимает, а pool не делал reset, хотя `EXEC_PIPELINE.md` §9 его
  требует;
- `query_to_xml('SELECT pg_terminate_backend(pid)', …)` — 200; отдельная
  сессия `northwind_ro` получила `AdminShutdown`. Все пользователи одного
  connection работают одной target role, так что автор мог обрывать чужие
  запуски.

## Исправление

- `api/src/sqlplus/sqlcheck.py`: в deny-list добавлены `query_to_xml`,
  `query_to_xmlschema`, `query_to_xml_and_xmlschema`, `cursor_to_xml`,
  `cursor_to_xmlschema`, `ts_stat`, `ts_rewrite` — по тем же правилам
  qualification, что и прежние имена (unqualified или `pg_catalog`).
  `ts_rewrite` запрещён целиком, включая форму без SQL-текста.
- `api/src/sqlplus/targets.py`: reset callback target pool выполняет
  `DISCARD ALL` при каждом возврате соединения. Ошибка reset закрывает
  соединение (поведение `psycopg_pool`), логгер `psycopg.pool` приглушён.
- `docs/EXEC_PIPELINE.md` §3.2 и §7.1, `docs/specs/sql-validation.md`
  (requirement и новый scenario), `docs/SECURITY.md` — таблица среза.

## Тесты

`api/tests/test_target_side_effects_s12.py`, 34 случая:
28 комбинаций семи built-ins на четырёх уровнях вложенности, 3 false-reject
controls (`reporting.query_to_xml`, `table_to_xml`, обычный tsquery) и три
проверки через HTTP preview на PostgreSQL 16: lock не взят, чужая сессия
жива, а target-side wrapper с `pg_advisory_lock` семь раз подряд идёт на одном
backend pid, и после каждого run lock снят. Семь раз — больше порога prepare
psycopg (5): reuse проверен и после того, как `DISCARD ALL` удалил prepared
statements.

## Проверки 2026-10-23

- RED на iMac до исправления: 28 библиотечных случаев и все три проверки на
  PG16 красные; после перестановки проверок эффекта — `['sqlplus'] == []`
  (lock в pool) и `AdminShutdown` у сессии-жертвы.
- После исправления на iMac: новый файл вместе с `test_sql_adversarial_s12.py`,
  `test_sqlcheck_s3a.py`, `test_targets_s2c2.py`, `test_preview_s4a.py` —
  340 passed, exit 0. Весь API-набор — 1612 passed и 1 skipped
  (`test_loop.py`, Windows-only), exit 0, 320 с.
- Мутация в клоне (`IMAC_E2E_TREE`): reset, который падает и тем закрывает
  соединение, — красный тест пула (`7 == 1`: семь разных pid).
  Отказ deny-list без исправления показан RED-прогоном.
- Windows: корневые тесты — 253 passed и 1 skipped; `ruff check .`,
  `ruff format --check .` и `git diff --check` — без замечаний.

## Границы

- Target-side wrapper (функция в базе цели с `EXECUTE` для target role)
  по-прежнему может выполнить любое действие этой роли внутри run: deny-list
  его не видит. Pool reset ограничивает последствия текущим run, но не
  предотвращает `pg_terminate_backend` или `dblink_exec` из wrapper. Это
  residual author risk: контроль — grant audit и права target role.
- Соединения `dblink` и кэш `postgres_fdw` reset не закрывает: проба
  2026-10-26 на PostgreSQL 16.15 (находка 3 ревью 2026-10-24) —
  [s12-review-docs.md](s12-review-docs.md). `EXEC_PIPELINE.md` §7.1 и
  комментарий reset в `targets.py` до 2026-10-26 утверждали обратное.
- Не проверялись: SECURITY DEFINER/`search_path` у функций цели,
  PostgreSQL 17/18.
- Весь браузерный набор на iMac (дерево этого среза, 15,5 мин): 303 passed,
  1 failed — `report-export.spec.ts:445` (S9b), axe `color-contrast` 4.31
  у кнопки диалога экспорта после смены темы. Отдельно тот же тест
  `--repeat-each=3` — 3 passed. Вероятно, axe снимает цвета посреди
  CSS-transition под нагрузкой: в этом спеке нет ожидания
  `getAnimations()`, которое есть в `admin-connections` и `admin-runs`.
  К изменениям среза (backend) не относится; спек не менялся, пункт открыт.
