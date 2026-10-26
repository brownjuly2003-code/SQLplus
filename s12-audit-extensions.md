# S12 — grant audit и extensions `dblink`, `postgres_fdw` (вариант к находке 3 ревью 2026-10-24)

Срез 2026-10-26 поверх `9e487a4`, без MyFlow. Находка —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md), residual —
[s12-review-docs.md](s12-review-docs.md).

- [x] Решить, нужен ли grant audit флаг установленного `dblink` или
      `postgres_fdw`.
- [x] Закрепить решение тестом на настоящей базе и мутациями.
- [x] Записать решение в `SECURITY.md`, `API.md` и спецификацию.

## Вопрос

`DISCARD ALL` не закрывает соединения `dblink` и кэш `postgres_fdw`, и
следующий lease той же pooled session их застаёт (residual в `SECURITY.md`).
Ревью предложило warning grant audit, когда в базе цели установлено одно из
этих extensions.

## Решение

Решение принял оркестратор: флага нет, контракт `GrantAudit` прежний.

- Run добирается до соединения `dblink` только через функцию, которую target
  role может выполнить: прямой вызов `dblink*` validator отклоняет, значит это
  функция extension с `EXECUTE` или wrapper над ней. Такие функции audit уже
  перечисляет в `functions`, и любой элемент даёт
  `write_capability_warning=true`.
- Extension, функции которого role выполнять не может, run ничего не даёт.
  Флаг на установку был бы ложной тревогой, а реальный доступ audit
  показывает и без него.
- Foreign table `postgres_fdw` — grant `SELECT`, audit перечисляет её в
  `tables` без warning. Кэш соединения разделён по user mapping, а все leases
  pool идут под одной target role: следующий lease получает соединение того
  же mapping, которое открыл бы сам.

## Исправление

Код не менялся.

- `docs/SECURITY.md`: residual S12-TARGET-02 называет, что именно
  показывает audit; строка SEC-S2C-09 в §7 и ссылка в матрице SI-03.
- `docs/API.md`: абзац после состава `GrantAudit`.
- `docs/specs/connections.md`: scenario SEC-S2C-09.
- `docs/SPECS_INDEX.md`: строка SEC-S2C-09; `tests/test_specs_coverage.py`:
  во вселенной SEC 74 ID.
- `s12-review-docs.md` и строка 3 ревью: вариант отклонён со ссылкой сюда.

## Тесты

`api/tests/test_grant_audit_extensions_s12.py`, своя база: `dblink` и
`postgres_fdw` в schema `ext` с `USAGE` role, TEMP отозван, role читает одну
table:

- default `EXECUTE` — `ext.dblink(text,text)`, `ext.dblink_connect(text,text)`,
  `ext.dblink_disconnect(text)` и `ext.postgres_fdw_disconnect_all()` в
  `functions`, warning;
- `REVOKE EXECUTE` со всех функций `ext` — `functions=[]`, одна table, без
  warning;
- SECURITY DEFINER wrapper над `ext.dblink`, выданный role, — единственная
  функция, warning;
- foreign table и `SELECT` — две tables с `SELECT`, без функций и warning.

## Проверки 2026-10-26

- На iMac, PostgreSQL 16 с `dblink` и `postgres_fdw`: новый файл — 4 passed.
  RED на HEAD нет: код не менялся, тест закрепляет прежнее поведение.
- Мутации audit — по прогону нового файла на копии дерева, все четыре убиты,
  каждую ловит свой случай: функции, принадлежащие extension, исключены из
  `functions`; исключены SECURITY DEFINER; foreign tables исключены из
  `tables`; `functions` не даёт warning.
- Весь API-набор на iMac — 1823 passed и 1 skipped за 395 с.
- Windows: корневой `tests/` — 255 passed и 1 skipped; `ruff format --check`
  и `ruff check` (0.15.22) чисты; `git diff --check` чист.

## Границы

- Extension в `pg_catalog` audit не показывает: этот schema он пропускает
  целиком. Прямые вызовы `dblink*` validator отклоняет по имени в любом
  schema; wrapper в `pg_catalog` может создать только superuser базы цели.
- Функция на untrusted language (`plpython3u` и т. п.) открывает
  соединения и без `dblink`, и флаг установки её бы не заметил. Audit
  перечисляет её так же, если role может её выполнить.
