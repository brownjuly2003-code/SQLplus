# S12 — вход в target только по SCRAM-SHA-256 (S12-TARGET-05)

Срез 2026-10-24 поверх `38cadb3`, без MyFlow. Находки — два независимых
ревью 2026-10-24 (агенты A и D); их полный список и решения по остальным —
[s12-review-2026-10-24.md](s12-review-2026-10-24.md). Имя переменной `env`
только с префиксом и secret при смене host или port — следующий срез
S12-TARGET-06.

- [x] Что target connect отдаёт тому, кто просит пароль, и кого пускает без
  пароля.
- [x] `require_auth=scram-sha-256` для каждого target.
- [x] RED на профиле HEAD, мутации, весь API-набор.

## Находки

1. Admin создаёт connection с provider `env`, где `env_var` — любая
   переменная процесса API (`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`), и
   удалённым host с публичным сертификатом: `verify-full` по `system` его
   пропускает. Connection test при create или `POST …/test` отдаёт значение
   переменной как cleartext-пароль, потому что `require_auth=!gss,!sspi`
   разрешал метод `password`. Так Admin получает master key — актив Operator
   (§1.2). Проба агента A доставила sentinel.
2. Тот же профиль пускал сервер, который вообще не спрашивает пароль: trust и
   peer для клиента выглядят как метод `none`. Admin создаёт connection на
   каталог socket или `localhost` с `dbname=assist`, username процесса API
   (peer) или `postgres` (trust) и `sslmode=disable`. Test проходит, Admin
   выдаёт себе `can_use`, и preview читает `app_user.password_hash`, чужие
   drafts и `secret_payload`; при trust и superuser доступен ещё
   `pg_read_file()`. Это нарушает §1.3 («доступ target не даёт доступ к
   `assist`») и границу Admin/Operator. Проба агента D: настоящий
   `connect_target` с `sslmode=disable` и `prefer` соединялся, пароль не
   отправлялся.
3. PATCH host или port без secret отдаёт сохранённый пароль новому endpoint;
   при прежнем профиле — открытым текстом. Этот срез убирает cleartext, отказ
   без secret — S12-TARGET-06.
4. Локальный host `@name` (abstract socket) или socket в каталоге с правами
   1777 может занять любой локальный процесс. При прежнем профиле он получил
   бы пароль открытым текстом.

## Решение

Решение принял оркестратор:

- каждый target connect идёт с `require_auth=scram-sha-256`: сервер должен
  завершить обмен SCRAM-SHA-256. libpq не отвечает на запрос cleartext- или
  md5-пароля, отвергает AuthenticationOk без обмена (trust, peer, GSS, SSPI) и
  сам проверяет подпись сервера, поэтому сервер, который не знает пароля,
  session не получает;
- правило одно для локальных и удалённых host, поэтому локальный listener
  (находка 4) тоже получает только обмен SCRAM;
- `channel_binding=prefer` не меняется;
- проверки `used_password` после connect нет: при `require_auth=scram-sha-256`
  libpq без завершённого SCRAM connect не завершает;
- плата: target role хранит пароль как SCRAM (`password_encryption =
  scram-sha-256`, default PostgreSQL 14+), а `pg_hba` даёт ей
  `scram-sha-256` (`md5` при SCRAM-пароле тоже выполняет SCRAM). Роль с
  md5-паролем, trust, peer, cert без пароля и pgbouncer с `auth_type=md5` —
  `503 connection`.

## Исправление

- `api/src/sqlplus/targets.py`: `_connect_kwargs` — `require_auth=scram-sha-256`.
- `api/tests/tlsutil.py`: wire double спрашивает выбранный вход — SCRAM (по
  умолчанию), cleartext, md5 или trust — и записывает ответ клиента.
- `api/tests/test_target_tls_s12.py`: сигнал «клиент прошёл TLS» — начатый
  вход SCRAM вместо полученного пароля, keywords profile, новое имя теста
  self-signed посредника.
- Документы: `docs/SECURITY.md` (§1.3, таблица S12-TARGET-01, блок среза,
  §10), `docs/specs/connections.md` (keywords connect, requirement
  S12-TARGET-05), `docs/API.md` (profile connect), `api/README.md`, `plan.md`.

## Тесты

`api/tests/test_target_auth_s12.py`, 11 случаев:

- cleartext- и md5-запрос пароля в service test, grant audit и lease pool —
  `TargetConnectionFailed`, double видит startup `northwind_ro` и не получает
  ничего;
- сервер, который пускает без обмена, в тех же трёх точках —
  `TargetConnectionFailed`, клиент не продолжает session;
- create admin на такой сервер — `503 connection.failed`, строки нет, клиент
  не продолжает session;
- FALSE-REJECT CONTROL: вход в PostgreSQL 16 тестового кластера по
  `scram-sha-256` проходит.

## Проверки 2026-10-24

- iMac, PostgreSQL 16, focused: `test_target_auth_s12.py`,
  `test_target_tls_s12.py`, `test_targets_s2c2.py` — 108 passed.
- RED на профиле HEAD (`!gss,!sspi`) — 16 failed: 10 новых случаев и 6
  keywords profile; FALSE-REJECT CONTROL прошёл.
- Мутации (`require_auth`), 5 из 5 убиты:
  - `!gss,!sspi,!none` — 6 failed (cleartext и md5);
  - `password,scram-sha-256` — 3 failed (cleartext);
  - `md5,scram-sha-256` — 3 failed (md5);
  - `scram-sha-256,none` — 4 failed (вход без обмена и create).
- Весь API-набор на iMac — 1768 passed и 1 skipped за 578 с.
- Windows:
  - `ruff check` и `ruff format --check` (185 files), `git diff --check`;
  - `tools/api_index.py --check` — 51 endpoints, 21 error classes;
  - корневые тесты — 255 passed и 1 skipped, в том числе покрытие specs;
  - `test_loop.py` — 1 passed;
  - `web_gate.py static` — exit 0.

## Границы

- Слабый TLS локального host: процесс, занявший socket или порт, видит
  данные session, но не пароль.
- SCRAM не защищает слабый пароль от offline-перебора: сервер, которому
  отдан обмен, сам выбирает salt и число итераций. Поэтому смена host или
  port без secret закрывается отдельно (S12-TARGET-06).
- Даже с SCRAM Admin не должен адресовать произвольную переменную процесса:
  её существование видно по ответу, а слабое значение можно подобрать.
  Префикс имени — S12-TARGET-06.
