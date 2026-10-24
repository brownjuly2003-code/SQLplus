# S12 — гонки session, CSRF и reset links (S12-AUTH-02)

Срез 2026-10-24 поверх `b0e9588`, без MyFlow.

- [x] Пробы гонок и replay на HEAD: что из S12-AUTH-02 воспроизводится.
- [x] Повторная проверка CSRF под блокировкой строки session.
- [x] Поколение reset links `app_user.reset_epoch` (ревизия `0002`).
- [x] Выдача reset link повторно проверяет session admin в своей transaction.
- [x] RED на HEAD, мутации, весь API-набор, браузерные specs reset links.

## Находки

Пробы на HEAD `b0e9588` (iMac, PostgreSQL 16, управляемые часы, запрос
удержан в последнем шаге guard — idle refresh):

1. Ротация CSRF, закоммиченная после CSRF stage запроса, не отказывала ему:
   session stage читает строку под `FOR SHARE` и отпускает её, CSRF stage
   сверяет header с прочитанным `csrf_hash`, а idle refresh под
   `FOR UPDATE` повторял только проверку активности. Старый token проходил —
   и в guard, и в собственной transaction logout, logout-all и password
   change.
2. Reset link, выданная до деактивации, снова работала после реактивации: MAC
   связывает `password_changed_at` и hash пароля, но не деактивацию.
3. `sqlplus sessions revoke-all` не гасил выданные reset links. Ссылки
   нигде не хранятся и не видны admin, поэтому ссылка, выпущенная через
   скомпрометированную admin session, переживала incident response.

Контроли прошли и на HEAD: revocation (logout-all, password change, смена
роли, деактивация) во время удержанного запроса даёт `401`; два параллельных
reset одной ссылкой — один `204` и один `400`; смена роли ссылку не трогает.

## Исправление

- `api/src/sqlplus/sessions.py`: `lock_active_session` принимает принятый
  CSRF hash и под `FOR UPDATE` строки session требует, чтобы строка всё ещё
  его несла, иначе `403 csrf`. Idle refresh передаёт его для изменяющих
  методов (`accepted_csrf`).
- `api/src/sqlplus/routes/auth.py`: logout, logout-all и password change
  передают CSRF hash в свою повторную блокировку строки session; reset
  сверяет MAC с текущим `reset_epoch`.
- `api/src/sqlplus/routes/admin.py`: выдача reset link после блокировки
  строки user блокирует и проверяет session admin (тот же порядок: user row,
  затем session row), поэтому запрос, принятый guard до commit `revoke-all`
  или отзыва этой session, ссылку не выпускает.
- `api/src/sqlplus/reset_tokens.py`: сообщение MAC
  `sqlplus:v2:reset:…:<hash hex>:<reset_epoch>`; ссылки формата `v1` после
  обновления недействительны (срок жизни ссылки — не больше суток).
- `api/src/sqlplus/users.py`: деактивация поднимает `reset_epoch`.
- `api/src/sqlplus/cli.py`: `sessions revoke-all` в той же transaction
  поднимает `reset_epoch` каждого user; вывод — по-прежнему число
  отозванных sessions; `admin reset-link` связывает ссылку с текущим
  `reset_epoch`.
- `api/src/sqlplus/alembic/versions/0002_reset_epoch.py`: колонка
  `reset_epoch integer NOT NULL DEFAULT 0` и `app_user_reset_epoch_ck`;
  `0001` не менялась.
- `tests/test_s2a2_migration_static.py`: `0001` закреплена SHA-256 своего
  SQL; ревизии образуют одну цепочку статического SQL, добавленные колонки и
  constraints есть в DDL `docs/DATA_MODEL.md`. Совпадение каталога head с
  DDL по-прежнему проверяет `api/tests/test_migrations.py`.
- Документы: `docs/DATA_MODEL.md` (DDL, ревизии, инвариант, sql-test,
  изменение относительно ARCHITECTURE), `docs/API.md` (guard, users,
  CLI), `docs/SECURITY.md` (статус, SI-16, §5.2, §5.3, таблица S12),
  `docs/specs/auth.md` (четыре scenario), `docs/specs/admin.md`,
  `docs/CONTRACTS_INDEX.md`, `api/README.md`, `plan.md`.

## Тесты

- `api/tests/test_auth_races_s12.py`: ротация CSRF во время guard admin
  `PATCH` и перед transaction logout, logout-all и password change — `403
  csrf` без изменений; revocation четырьмя путями во время запроса — `401`;
  реактивация не возвращает старую ссылку; ссылка, выданная при неактивном
  user, работает после реактивации; смена роли ссылку сохраняет;
  `revoke-all` гасит все ссылки, а выданная после него работает; выдача
  ссылки, удержанная за guard, после `revoke-all` и после деактивации admin
  даёт `401`; одна ссылка двумя параллельными reset — один `204`.
- `api/tests/test_keys_reset_tokens.py`: сообщение `v2` с epoch, другой
  epoch и ссылка `v1` отклоняются.
- `api/tests/test_auth_reset_s2b3.py`, `web/tests/api_fixture.py`: ссылки
  выпускаются с текущим `reset_epoch`.

## Проверки 2026-10-24

- RED на iMac: HEAD `b0e9588` с новым `test_auth_races_s12.py` — 8 failed и
  8 passed: обе ротации CSRF (guard и три handler), реактивация, `revoke-all`
  и выдача ссылки после `revoke-all` и после деактивации admin; контроли
  прошли.
- Мутации в клонах (`IMAC_E2E_TREE`), все десять убиты: refresh без сверки
  CSRF; logout, logout-all и password change без неё — каждый своим случаем;
  деактивация и `revoke-all` без подъёма `reset_epoch`; MAC без epoch (плюс
  два unit-теста токена); проверка и выдача ссылки с epoch 0; выдача ссылки
  без повторной проверки session admin.
- Весь API-набор на iMac — 1637 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 330 с; среди них `test_migrations.py` (каталог head
  против DDL, sql-test `app_user_reset_epoch_ck`, upgrade → downgrade base →
  upgrade).
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок), `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) и `tools/web_gate.py build` — без
  замечаний; `test_loop.py` — 1 passed.
- Браузерные specs ссылок и входа на iMac (`reset.spec.ts`,
  `admin-users.spec.ts`, `foundation.spec.ts`) — 43 passed, exit 0.
- Не запускались: `tools/ddl_check.py` (на Windows нет локального
  PostgreSQL 16; тот же DDL и sql-test прошли в `test_migrations.py` на iMac)
  и весь браузерный набор.

## Границы

- Запрос, чей idle refresh завершился до commit revocation, дорабатывает от
  имени принятой identity: handler бизнес-операции строку session повторно
  не блокирует (кроме logout, logout-all, password change и выдачи reset
  link). Его результат — новый user, смена роли — виден в списке
  пользователей `/admin/users`; incident response после `revoke-all` его
  проверяет (`docs/SECURITY.md` §5.2).
- Деактивация admin гасит только его собственные ссылки; ссылки, которые он
  выдал другим, гасит `revoke-all`.
- Ссылки формата `v1`, выданные до обновления, недействительны; база на
  `0001` до `alembic upgrade head` даёт `/health/ready` 503 `mismatch`.
- Многовкладочный клиент, ротирующий CSRF в одной вкладке, и раньше получал
  `403 csrf` в другой на следующем изменяющем запросе; теперь так же
  отвечает и запрос, который был в пути в момент ротации.
