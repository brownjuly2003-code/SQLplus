# S12 — reset pool и prepared statements psycopg (S12-TARGET-04)

Срез 2026-10-24 поверх `c882932`, без MyFlow.

- [x] Пробы: что делает `DISCARD ALL` с prepared statements psycopg на одной
      pooled connection.
- [x] Влияние на run, preview и export.
- [x] Target connections без автоматических prepared statements.
- [x] RED на HEAD, мутации, весь API-набор.

## Находки

Дефект нашли мутации S12-TARGET-03: мутацию «`_discard` не закрывает
session» не убивали тесты отзыва логина. Пробы на iMac (PostgreSQL 16,
psycopg 3.3.5) его подтвердили:

1. Reset target pool — `DISCARD ALL` (S12-TARGET-02) — удаляет на сервере все
   prepared statements session. psycopg сам готовит statement при шестом
   выполнении одного текста (`prepare_threshold=5`), а свой cache по
   `DISCARD` сбрасывает только в `validate`. `validate` идёт лишь для текста,
   которого ещё нет в cache (`psycopg/_cursor_base.py`), то есть только при
   первом `DISCARD ALL` connection. `EXEC_PIPELINE.md` §7.1 утверждал, что
   psycopg очищает cache по `DISCARD`.
2. На connection, которая отдаёт leases без транзакции, statement,
   выполненный в шестой раз, становится prepared, следующий reset удаляет его
   на сервере, и седьмое выполнение падает с
   `InvalidSqlStatementName: prepared statement "_pg3_0" does not exist`. Сам
   `DISCARD ALL` тоже становится prepared и падает на седьмом reset, после
   чего psycopg_pool закрывает connection и открывает новую.
3. Run, preview и export это не затрагивает. Единственный lease в production
   (`execution/stream.py`) сразу открывает `target_transaction_async`, а она
   всегда заканчивается `rollback()`, который очищает cache psycopg (счётчики
   и имена) и отправляет `DEALLOCATE ALL`. Проба: десять runs одного report на
   одной pooled connection — все `complete`. Под удар попал бы любой будущий
   lease без транзакции, например проверка живости `SELECT 1` перед lease
   (кандидат S13): каждая седьмая проверка закрывала бы здоровую connection.
4. Тесты S12-TARGET-03 выдают leases без транзакции. Под мутацией «`_discard`
   не закрывает session» старую session закрывал упавший reset, поэтому тесты
   отзыва логина проходили.

## Решение

Решение принял оркестратор: target pool connection не готовит statements
автоматически (`prepare_threshold=None` в `configure` pool). Prepared
statements и раньше не переживали run, потому что его `rollback()` очищает
cache psycopg. Reset по-прежнему один — `DISCARD ALL`.

## Исправление

- `api/src/sqlplus/targets.py`: `configure` target pool ставит
  `conn.prepare_threshold = None`; комментарий reset больше не утверждает,
  что psycopg очищает cache по `DISCARD`.
- Документы: `docs/EXEC_PIPELINE.md` §7.1 (исправлено утверждение о cache
  psycopg), `docs/specs/connections.md` (requirement S12-TARGET-04 со
  scenario, ссылка в requirement pool), `docs/SECURITY.md` (строка таблицы
  S12-TARGET-02), `plan.md`.

## Тесты

- `api/tests/test_target_side_effects_s12.py`: двенадцать leases без
  транзакции на одной pooled connection PostgreSQL 16 (fixture `target` из
  `test_target_grants_s12.py`) — один connect, один backend pid,
  `prepare_threshold` — `None` и пустой `pg_prepared_statements` в каждом
  lease. Комментарий к семи preview в `test_pool_drops_session_state_before_reuse`
  больше не ссылается на cache psycopg.

## Проверки 2026-10-24

- RED на iMac: HEAD `c882932` с новым тестом — 1 failed: седьмой lease
  получил `InvalidSqlStatementName: prepared statement "_pg3_0" does not
  exist`.
- Focused на iMac: `test_target_side_effects_s12.py`,
  `test_target_grants_s12.py`, `test_targets_s2c2.py`,
  `test_target_tls_s12.py` и `test_preview_s4a.py` — 164 passed, exit 0,
  182 с.
- Мутации в клонах (`IMAC_E2E_TREE`), все три убиты:
  - `configure` без `prepare_threshold=None` — новый тест упал;
  - `prepare_threshold = 100` — новый тест упал на проверке порога: за
    двенадцать leases порог 100 не достигается;
  - мутацию S12-TARGET-03 «`_discard` не закрывает session» поверх
    исправления теперь убивают три теста `test_target_grants_s12.py`: тест
    границы и оба теста отзыва логина (`NOLOGIN` и `REVOKE CONNECT`).
- Весь API-набор на iMac — 1718 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 777 с.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) — без замечаний; `test_loop.py` —
  1 passed.
- Не запускались: браузерный набор и `tools/web_gate.py build` (web не
  менялся), `tools/ddl_check.py` (схема `assist` не менялась).

## Границы

- Отключён только автоматический prepare target connections. Явного
  `prepare=True` в коде нет, а с `prepare_threshold=None` psycopg не выполнил
  бы и его.
- Pool базы `assist` не меняется: он не делает `DISCARD ALL`.
- `FETCH` server-side cursor psycopg шлёт мимо cache prepared statements,
  поэтому streaming от настройки не зависит.
