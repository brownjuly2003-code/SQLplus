# S12 — документы по находкам 3 и 10 ревью 2026-10-24

Срез 2026-10-26 поверх `f69861c`, без MyFlow. Находки —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md). Поведение кода не
меняется: исправлены документы, комментарий reset в `targets.py` и docstring
теста S12-TARGET-02.

- [x] Находка 3: проба `DISCARD ALL` с `dblink` и `postgres_fdw` на
      PostgreSQL 16, документы под результат.
- [x] Находка 10: чужой trace — `404`, документы под код.

## Находка 3 — `DISCARD ALL` и соединения extensions

Документы утверждали, что reset pool `DISCARD ALL` закрывает соединения
`dblink`: `EXEC_PIPELINE.md` §7.1, таблица S12-TARGET-02 в `SECURITY.md`,
комментарий reset в `targets.py`, docstring
`test_target_side_effects_s12.py`. В тестовой Northwind этих extensions нет,
и проверки не было (`s12-target-side-effects.md`, «Границы»).

Проба на iMac, PostgreSQL 16.15 (Postgres.app), `dblink` 1.2,
`postgres_fdw` 1.1. Проба — временный тест вне набора: создаёт свою базу,
ставит в неё оба extension и удаляет базу после себя
(`DROP DATABASE … WITH (FORCE)`). В одной session superuser открывает
named и unnamed соединения `dblink`, запрос через foreign table
`postgres_fdw` и session advisory lock, затем выполняет `DISCARD ALL`.

| Момент                                                        | `dblink_get_connections()` | `postgres_fdw_get_connections()` | advisory lock | backends в базе пробы |
| ------------------------------------------------------------- | -------------------------- | -------------------------------- | ------------- | --------------------- |
| До `DISCARD ALL`                                              | `{probe}`                  | `probe_loop`, valid              | 1             | 4                     |
| После `DISCARD ALL`, тот же backend pid                       | `{probe}`                  | `probe_loop`, valid              | 0             | 4                     |
| После `dblink_disconnect()` и `postgres_fdw_disconnect_all()` | `NULL`                     | —                                | 0             | 1                     |

После `DISCARD ALL` named и unnamed соединения `dblink` отвечают на запрос
(`SELECT 7` и `SELECT 8`). Соединения — память backend этих extensions: хука
на `DISCARD` у них нет, закрывают их только свои функции disconnect.

Что это значит для pool. Прямой вызов `dblink*` отклоняет AST
(`EXEC_PIPELINE.md` §3.2). Соединение `dblink`, открытое target-side wrapper,
следующий lease той же pooled session может использовать только через
wrapper; живёт оно до `POOL_MAX_LIFETIME_S` (час). Кэш `postgres_fdw`
разделён по user mapping, а все leases pool идут под одной target role:
следующий lease получает соединение того же user mapping, которое открыл бы
сам.

### Решение

Решение принял оркестратор: residual в `SECURITY.md`, в коде без изменений.

- Disconnect в reset закрыл бы соединения только там, где target role может
  выполнять функции extension и знает их schema, и добавил бы запрос к
  каждому возврату соединения. Wrapper с SECURITY DEFINER открывает
  соединение и без права target role на функции `dblink`.
- Warning grant audit, когда в базе цели установлены `dblink` или
  `postgres_fdw`, — изменение контракта audit. Вынесено в решения вместе с
  находками 6–9. Отклонено 2026-10-26: audit уже перечисляет доступные role
  функции extension и wrappers и ставит warning — [s12-audit-extensions.md](s12-audit-extensions.md).

### Исправление

- `docs/EXEC_PIPELINE.md` §7.1: `dblink` убран из того, что снимает reset;
  абзац о соединениях extensions.
- `docs/SECURITY.md`, таблица S12-TARGET-02: строка wrapper и residual под
  таблицей.
- `api/src/sqlplus/targets.py`: комментарий reset.
- `api/tests/test_target_side_effects_s12.py`: docstring.
- `s12-target-side-effects.md`, «Границы»: результат пробы.

## Находка 10 — чужой trace

`_run_status_stage` (`api/src/sqlplus/routes/run.py`) выбирает строку `run`
с условием `user_id = principal OR role = admin`: чужой trace отвечает тем
же `404 not_found`, что неизвестный. Так проверяет
`test_run_s3b4.py::test_run_masking_and_status_owner_admin_foreign`, так
задаёт `docs/specs/execution.md`. `SECURITY.md` SEC-S10-02 обещал
`403 denied`.

### Исправление

- `docs/SECURITY.md` SEC-S10-02: чужой trace — `404 not_found`, как
  неизвестный.
- `docs/API.md`, сводная таблица endpoints и «Run endpoints»: то же в
  колонке доступа.

Перечень ошибок endpoint не менялся: он повторяет объявление `Op` в
`routes/run.py`, из которого строится OpenAPI. Отмечено для R3-ревью: в этом
перечне есть `403 denied`, хотя guard принимает все три роли, и нет `400`,
которым `_run_status_stage` отвечает на query string.

## Проверки 2026-10-26

- Проба на iMac — результат в таблице выше, exit 0, база пробы удалена.
- Windows: `ruff format --check` и `ruff check` изменённых `.py` (ruff
  0.15.22) — чисто, корневой `tests/` — 255 passed и 1 skipped,
  `git diff --check` чисто. API-набор не запускался: в `.py` изменились
  только комментарий и docstring.
