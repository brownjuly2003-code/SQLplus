# S12 — Grant audit и pool после изменения прав (S12-TARGET-03)

Срез 2026-10-24 поверх `c0a91d5`, без MyFlow.

- [x] Пробы на PostgreSQL 16: pooled session после REVOKE на объект, отзыва
      логина и `pg_terminate_backend`.
- [x] Политика снимка: что обновляет audit, как SQLplus предупреждает и что
      блокирует.
- [x] Граница возраста pooled session при выдаче lease.
- [x] RED на HEAD, мутации, весь API-набор.

## Находки

Пробы и RED на HEAD `c0a91d5` (iMac, PostgreSQL 16 кластера 5433):

1. Grant audit — снимок прав target role на `checked_at`: его пишут create и
   `POST grant-audit`, а изменений grants на target после этого он не видит.
   Так задумано (SI-03: предупреждение, а не enforcement), но кто обновляет
   снимок и что SQLplus делает со старым, документы не говорили.
2. Права на объекты PostgreSQL проверяет на каждом statement: после
   `REVOKE SELECT` та же pooled session (тот же pid) получает
   `InsufficientPrivilege`, после `GRANT` — снова строки.
3. Отзыв логина — `NOLOGIN`, `REVOKE CONNECT`, `VALID UNTIL` в прошлом —
   открытые sessions не завершает: pooled session продолжает отвечать, новый
   connect получает FATAL. Возраст session ограничивали только defaults
   psycopg_pool 3.3.1: `max_lifetime` (3600 с, jitter до −5 %) проверяется при
   возврате connection в pool, а не при выдаче, а `max_idle` (600 с) закрывает
   не больше одной idle connection за период. Поэтому idle session с истёкшим
   `max_lifetime`, открытая до отзыва логина, получала следующий lease и
   закрывалась только при его возврате, а `max_idle` убирает idle connections
   по одной. Код, документы и тесты границы не задавали.
4. Session, завершённая `pg_terminate_backend`, остаётся в pool idle:
   следующий lease получает её и падает `OperationalError` (run —
   `run.connection_unavailable`), lease после него открывает новый connect.
5. PATCH и deactivate уже доходили до каждого процесса API: каждый lease
   перечитывает committed row и сравнивает fingerprint connect-полей, а PATCH
   connect-полей и secret очищает `grant_audit` в той же транзакции. Эти
   контроли RED подтвердил: 12 тестов-доказательств прошли на HEAD.

## Решение

Политику принял оркестратор по делегированию владельца:

- Обновление: audit — датированный снимок. Его пишут только create и явный
  `POST grant-audit`; PATCH, который меняет `host`, `port`, `dbname`,
  `username` или `sslmode`, и любая запись secret, даже того же пароля,
  очищают его; фонового обновления и обновления при run нет.
- Предупреждение: warnings снимка и видимый `checked_at`; флага «снимок
  устарел» по возрасту нет, UI не меняется.
- Блокировка: run по содержимому audit не отказывает (SI-03). Рычаги —
  deactivate и PATCH connection в SQLplus, которые доходят до каждого процесса
  API через committed row, и REVOKE на объекты на target, который действует
  сразу. Отзыв логина доходит не позже чем через час: lease не выдаётся на
  pooled session, открытую `POOL_MAX_LIFETIME_S` (3600 с) назад или раньше;
  сразу — `pg_terminate_backend` sessions роли SQLplus.
- Проверки живости перед lease нет: idle session, закрытая сервером, роняет
  один run. Это residual, кандидат S13.

## Исправление

- `api/src/sqlplus/targets.py`: константа `POOL_MAX_LIFETIME_S = 3600.0`;
  `lease()` сверяет возраст полученной из pool connection по `_created_at`
  (psycopg_pool ставит его сразу после connect и configure) и на session не
  моложе границы lease не выдаёт: `_discard` закрывает её и освобождает слот,
  lease берёт следующую connection или новый connect. `max_lifetime`
  psycopg_pool не передаётся: его default равен границе и по-прежнему
  закрывает session при возврате.
- Документы: `docs/specs/connections.md` (requirement S12-TARGET-03 с тремя
  scenario, граница в requirement pool и в S12-TARGET-01),
  `docs/SECURITY.md` (блок среза, остаточный риск S12-TARGET-01, §1.3,
  STRIDE B3, §10), `docs/EXEC_PIPELINE.md` §7.1, `docs/API.md` (абзац
  S12-TARGET-03), `api/README.md` (ротация CA, снимок audit и рычаги),
  `plan.md`.

## Тесты

`api/tests/test_target_grants_s12.py` (15 случаев; на тест — две роли и две
базы PostgreSQL 16 с `REVOKE CONNECT FROM PUBLIC`):

- матрица PATCH: 8 очищают audit (`host`, `port`, `dbname`, `username`,
  `sslmode`, новый и тот же local secret, env secret), 9 сохраняют (`name`,
  `max_concurrency`, `is_active`, `default_budget` и прежние значения пяти
  connect-полей) — в ответе PATCH и в GET;
- fingerprint покрывает каждое connect-поле и только их;
- PATCH `username`, `dbname`, `host`, `sslmode`, secret и `max_concurrency`
  при двух процессах API (второй `TargetPoolRegistry`): session процесса
  PATCH закрыта до ответа, session второго — на его следующем lease, новая
  session — с новыми ролью и базой;
- переименование меняет session только процесса PATCH, второй registry
  переиспользует свою;
- deactivate: оба registry — `TargetInactive` без connect, idle session
  второго закрыта, lease, выданный до commit, дорабатывает, и его session
  закрыта при возврате;
- `REVOKE SELECT` — отказ на той же pooled session, `GRANT` — снова доступ;
- lease не выдаётся на session старше границы (в тесте граница — 1 с);
- `NOLOGIN` и `REVOKE CONNECT`: до границы session отвечает, первый lease
  после неё — `TargetConnectionFailed`, старая session закрыта;
- `pg_terminate_backend` после `NOLOGIN`: ни прежняя session, ни новый
  connect lease не обслуживают.

## Проверки 2026-10-24

- RED на iMac: HEAD `c0a91d5` с новым модулем — 3 failed и 12 passed. HEAD
  выдал lease на session старше границы (тот же pid) и после `NOLOGIN` и
  `REVOKE CONNECT` ответил на старой session вместо `TargetConnectionFailed`;
  прошли тесты-доказательства PATCH, fingerprint, deactivate, REVOKE на объект
  и `pg_terminate_backend`.
- Focused на iMac: новый модуль, `test_targets_s2c2.py`,
  `test_admin_connections_s2c3.py` и `test_target_tls_s12.py` — 128 passed,
  exit 0.
- Мутации в клонах (`IMAC_E2E_TREE`), все 23 убиты новым модулем:
  - снимок: PATCH не очищает audit при смене каждого из пяти connect-полей,
    очищает при записи прежнего значения, не очищает при записи secret, не
    очищает никогда;
  - процессы: PATCH без `invalidate`, fingerprint не сравнивается, заменённый
    или inactive pool не закрывается;
  - fingerprint без каждого из восьми полей;
  - граница: проверки нет, `_discard` не закрывает session или не освобождает
    slot.

  Мутацию «`_discard` не закрывает session» убил только тест границы. Тесты
  отзыва логина под ней прошли: проба показала, что на седьмом reset
  `DISCARD ALL` одной connection psycopg отвечает
  `prepared statement "_pg3_0" does not exist`, и pool сам заменяет
  connection (дефект — в «Границах»).
- Проба API: десять runs одного report на одной pooled connection — все
  `complete`.
- Весь API-набор на iMac — 1717 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 537 с.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) — без замечаний; `test_loop.py` —
  1 passed.
- Не запускались: браузерный набор и `tools/web_gate.py build` (web не
  менялся), `tools/ddl_check.py` (схема `assist` не менялась).

## Границы

- Снимок не видит изменений grants на target после `checked_at`: после них
  admin повторяет audit.
- Отзыв логина без `pg_terminate_backend` доходит до SQLplus не позже чем
  через час; сразу — deactivate connection или `pg_terminate_backend`
  sessions роли SQLplus. Граница действует при выдаче lease: run, начатый до
  неё, дорабатывает в своём бюджете.
- Проверки живости перед lease нет: после `pg_terminate_backend`, рестарта
  target или `idle_session_timeout` каждая закрытая сервером idle session
  роняет один run с `run.connection_unavailable`. Проверка перед lease —
  кандидат S13.
- Граница — константа модуля, а не настройка deployment.
- `_created_at` — внутренний атрибут connection psycopg, который ставит
  psycopg_pool: без него каждый lease падает, и при обновлении пакетов это
  покажут тесты среза.
- Reset `DISCARD ALL` (S12-TARGET-02) расходится с автоматическими prepared
  statements psycopg (`prepare_threshold=5`): psycopg замечает DISCARD только
  при первом выполнении его текста. На connection, которая отдаёт leases без
  транзакции, statement, выполненный в шестой раз, становится prepared,
  следующий reset удаляет его на сервере, и седьмое выполнение падает с
  `InvalidSqlStatementName`; так же падает и сам reset, и pool закрывает
  connection. Run это не затрагивает: `target_transaction_async` всегда
  заканчивается `rollback()`, а он очищает cache psycopg. Исправление —
  следующий срез.
