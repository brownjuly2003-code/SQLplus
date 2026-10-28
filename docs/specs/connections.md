# Capability: connections

## Requirement: D11 cursor админского списка защищает endpoint, filters и keyset

`GET /api/v1/admin/connections` is the first paginated metadata endpoint and
uses the shared D11 cursor helper. Its normalized filter object is exactly
`{"is_active": boolean|null, "search": string|null}`, serialized as compact
UTF-8 JSON with sorted keys. A cursor payload is canonical compact JSON with
exactly `{"e":"admin.connections","f":base64url(sha256(filters)),"k":[lower_name,connection_id],"v":1}`;
the payload and HMAC-SHA256 MAC are both canonical unpadded base64url, joined
by one dot. The HMAC key is `HKDF-SHA256(master,
"sqlplus:v1:list-cursor")`. Parser, MAC, endpoint, filter hash, payload shape
and positive final `connection_id` are all checked before the list query;
failure is `400 invalid_request` without echoing the cursor.

The list allows only one value for each of `is_active`, `search`, `cursor` and
`limit`; duplicate or unknown list query keys are `invalid_request`.
`limit` defaults to 50 and is an ASCII decimal in 1..100. `is_active` is
exactly `true` or `false`. `search` is contract text of 1..256 characters and
is a case-insensitive literal substring of `name`: it uses `lower`/`strpos`,
never SQL `LIKE`, so `%` and `_` have no wildcard meaning. Order and keyset
predicate are PostgreSQL `lower(name), connection_id`, with no `OFFSET`.

### Scenario: D11 — страницы принимают только свой signed cursor и literal search
- **GIVEN** admin создал ASCII connections для трёх страниц, а также mixed-case,
  Unicode, `%` и `_` names
- **WHEN** он проходит pages с предыдущим `next_cursor`, затем посылает cursor с
  изменённым payload/MAC, с другим filter или endpoint, либо duplicate/unknown
  query key
- **THEN** предыдущий cursor даёт следующую ordered page; каждый чужой/forged
  cursor и некорректный query даёт `400 invalid_request`; `%` и `_` находят
  только literal names

## Requirement: create connection тестирует sealed submitted values до записи

Connection create and patch use strict JSON bodies and validate every string
against the connection DDL limits (including non-blank `btrim` values), port
1..65535, the six DDL `sslmode` values, max concurrency 1..32 and the exact
provider-secret pairing. `local_aead.secret` is exactly a non-empty
`{"password": string}`; `env.secret` is exactly `{"env_var": string}` whose
name `fullmatch`es `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` within 128 characters
(requirement S12-TARGET-06). `default_budget` only contains positive JSON
integers (never bool) and no value exceeds the largest profile default from
the one implementation table: `row_cap=200000`, `byte_cap=67108864`,
`cell_cap=65536`, `timeout_ms=60000`, `overall_timeout_ms=120000`,
`lock_timeout=1000`, `idle_in_transaction_session_timeout=65000`,
`queue_timeout_ms=10000`. The ceiling and value 1 are valid controls.

Create first checks the case-insensitive name conflict, then obtains the
shared maintenance lock and reserves an identity id (also for `env`), seals a
local secret with the S2c1 helper when applicable, tests and audits the
submitted row, and only then inserts with `OVERRIDING SYSTEM VALUE`. A typed
test/audit failure rolls back everything; a unique race is `409 conflict`.

`SecretsUnavailable` from `lock_for_write`, `envelope_for_new_row` or target
secret resolution maps to `503 service_unavailable` with
`details.message_key=secrets.unavailable`; it rolls back the assist transaction
and starts no later target contact.

### Scenario: create failure не оставляет connection
- **GIVEN** valid request forms and a stale keyring, missing env secret, bad
  credential, silent target and case-insensitive duplicate name controls
- **WHEN** admin creates a connection
- **THEN** valid profiles including every budget key at 1 and its ceiling are
  accepted; helper/secret error is `503 service_unavailable`, bad credential is
  `503 connection`, silent target is `504 timeout`, duplicate is `409 conflict`
  before target contact, and every failure leaves the row count unchanged

## Requirement: PATCH соблюдает lock order и retire pool после commit

PATCH with a new secret takes the maintenance lock before its row `FOR UPDATE`
and reseals local credentials through `envelope_for_row`; patch never contacts
the target. Connection/credential changes clear `grant_audit`; every
successful patch commits before exactly one pool invalidation. DTOs use the
explicit `ConnectionAdmin` allowlist and never expose a secret payload,
envelope component, plaintext or `env_var`. Test and audit work for inactive
connections without a pool lease; audit stores precisely its returned object.

### Scenario: LOC1 — имя, отличающееся только регистром кириллицы, даёт 409
- **GIVEN** connections named «Продажи» and «Другое» and an authenticated admin
- **WHEN** the admin PATCHes the second connection's name to «продажи»
- **THEN** the response is HTTP `409` with `error_class=conflict` and `details.message_key=resource.conflict`; both names remain unchanged, no target connection is opened, and the unique index rejects a direct insert named «продажи» with `UniqueViolation`

### Scenario: PATCH меняет committed row без stale audit или stale pool
- **GIVEN** existing connection, live target pool and a name conflict control
- **WHEN** admin PATCHes a target/credential field, disables the connection, or
  sends empty/incomplete secret pair
- **THEN** empty/incomplete request is `400`, unknown row is `404`, conflict is
  `409`; a credential write holds maintenance lock before `FOR UPDATE`, target
  change clears audit, commit precedes one invalidation, and next inactive lease
  is refused without target contact

## Requirement: admin diagnostics используют locked row и не раскрывают secret

`GET` one/list returns the explicit `ConnectionAdmin` allowlist only;
`secret_configured` is true and `grant_audit` is the stored object or `{}`.
`POST test` and `POST grant-audit` ignore their body and work on inactive
connections using direct target contacts, never a pool lease. Grant audit holds
the row `FOR UPDATE` while it contacts the target, then stores exactly the
returned object. A concurrent PATCH waits and subsequently clears an audit of
old connectivity, so a stale audit is never stored. Unknown id is `404`; an
unopenable secret is `503 service_unavailable` with
`details.message_key=secrets.unavailable`.

### Scenario: diagnostics сохраняют current audit без secret storage in DTO
- **GIVEN** active and inactive connections, включая one with an unopenable
  local envelope
- **WHEN** admin GETs, tests or repeats grant audit and a concurrent PATCH is
  attempted during audit
- **THEN** diagnostics use the current locked row, persist the returned audit,
  ignore a body, return `404` for an unknown id, map unopenable
  secret to `503 service_unavailable`, and expose only `secret_configured`

## Requirement: can_use независим от report ACL и не обходится ролью
`connection` SHALL быть зоной данных: `report_acl` и `connection_acl.can_use` независимы. Authoring save/preview SHALL требовать `can_use`; published `kind=view` SHALL требовать `can_view` и SHALL NOT требовать `can_use`. Role admin SHALL NOT обходить applicable ACL (`docs/SECURITY.md` SI-01, SI-02; `docs/API.md` guard order).

### Scenario: SEC-S2C-01 / SI-02 — save и preview без can_use не открывают target
- **GIVEN** author имеет report right, но не `can_use` на connection; control отличается только ACL
- **WHEN** выполняют draft save и preview на этом connection
- **THEN** оба controls дают HTTP 200; каждый negative даёт HTTP 403 и `error_class=denied`; target connect count на negative равен 0

### Scenario: SEC-S2C-02 — viewer с can_use не проходит role/resource guard
- **GIVEN** viewer и author имеют `can_use`, но только author имеет нужный role и report right
- **WHEN** вызывают `PUT /api/v1/reports/{slug}/draft`
- **THEN** author получает HTTP 200; viewer получает HTTP 403 и `error_class=denied`; порядок role → resource → connection сохранён, connection lookup на viewer не вызван

## Requirement: admin connection ACL строго заменяется и возвращается канонически
`GET` и `PUT /api/v1/admin/connections/{connection_id}/acl` доступны только
после `session → [CSRF для PUT] → role admin`. `PUT` принимает строго
`{"entries": ConnectionAclEntry[]}` и целиком заменяет ACL в одной assist
transaction: connection row блокируется `FOR UPDATE`, старые entries удаляются
и новые вставляются. `ConnectionAclEntry` содержит ровно `role` (`admin`,
`author` или `viewer`) **либо** `user_id` (канонический положительный bigint
string существующего user), и обязательный boolean `can_use`; оба, ни одного,
лишние поля, duplicate principal в request или неизвестный user дают
`400 invalid_request` без изменения ACL. Empty list допустим. `GET` и успешный
`PUT` возвращают `{connection_id,entries}`; entries всегда упорядочены role
(`admin`, `author`, `viewer`), затем user principal по числовому `user_id`.
ACL management не зависит от `is_active`. Unknown connection на этих admin
endpoints даёт `404`.

### Scenario: admin ACL — round trip, fixed order, replacement и empty list
- **GIVEN** admin и active либо inactive connection с role и user principals
- **WHEN** admin PUTs unordered entries, GETs их, заменяет подмножество и PUTs
  empty list
- **THEN** оба success response имеют canonical order; principal, отсутствующий
  в replacement, исчезает; empty list сохраняется и GET/PUT inactive connection
  также дают `200`

### Scenario: admin ACL — invalid body не меняет ACL
- **GIVEN** connection с исходным ACL
- **WHEN** admin PUTs duplicate principal, unknown user, both/neither principal,
  role вне enum, JSON number/non-canonical/zero/out-of-range `user_id` либо
  extra/malformed field
- **THEN** response `400 invalid_request`, а последующий GET возвращает
  неизменённый ACL

### Scenario: admin ACL — session, CSRF и role предшествуют row lookup
- **GIVEN** admin, author и viewer sessions и известная либо unknown connection
- **WHEN** они GET/PUT ACL, включая PUT author/viewer без `X-CSRF-Token`
- **THEN** GET/PUT author/viewer с valid CSRF дают `403 denied`; PUT без CSRF
  даёт `403 csrf` до role; valid admin request к unknown id даёт `404`

## Requirement: connection can_use является четвёртой fail-closed стадией guard
Reusable `connection_acl.can_use` читает connection `is_active` и matching ACL
в одном statement/snapshot и разрешает только active connection, у которого
есть `can_use=true` entry с `user_id=actor` **или** `role=actor.role`.
`can_use=false` не является deny entry: он ничего не grant/revoke; совпадение
по второму principal остаётся effective. Admin bypass отсутствует. Factory
dependency принимает request-to-connection-id extractor (sync или async), не
открывает target. Она строит одну composed dependency с порядком `session →
CSRF → role → resource stages` в заданном порядке `→ connection can_use`.
Extractor может читать cached request body. Роль обязательна при создании
factory.

Idle window обновляется ровно один раз, только после принятия всех стадий.
Отказ на session, CSRF, role, resource или connection стадии не меняет
`last_seen_at` и `idle_expires_at` (SECURITY §5.2). Второй composed guard в
одном request является programming error и fail-closed отвечает `500 internal`.
Вне `/admin/*` unknown id, inactive
connection, active connection без matching entry и active connection только с
matching `can_use=false` неотличимы: все дают одинаковый `403 denied` envelope
без target data и без target/pool attempt.

### Scenario: can_use — любой effective principal разрешает доступ
- **GIVEN** author с matching user entry, matching role entry или обоими
- **WHEN** test-only guarded route получает connection id
- **THEN** каждый вариант даёт `200`; revoke одного из двух matching entries
  сохраняет доступ через другой и target не открывается

### Scenario: can_use — четыре отказа не создают oracle
- **GIVEN** unknown id, inactive connection с matching true entry, active
  connection без entry и active connection только с matching false entry
- **WHEN** author вызывает guarded route для каждого id
- **THEN** каждый ответ `403 denied` имеет одинаковый envelope, а target pool
  counter и registry остаются без изменений

### Scenario: can_use — ACL зоны и admin bypass отсутствуют
- **GIVEN** author имеет `can_use` только connection A, а admin не имеет entry
- **WHEN** author вызывает route для A и B, а admin — для B
- **THEN** author получает `200` для A и `403 denied` для B; admin также
  получает `403 denied`, и B не открывается

### Scenario: can_use — role и resource stage short-circuit до ACL
- **GIVEN** viewer с matching `can_use`, author и recording resource stage с
  spy на ACL function
- **WHEN** viewer вызывает route, role которой допускает только author/admin,
  либо resource stage author route отказывает/принимает
- **THEN** viewer получает `403 denied`, ACL spy не вызван и target не открыт;
  при resource отказе порядок log равен только `[resource]`, а при принятии —
  `[resource, can_use]` и response `200`

### Scenario: can_use — отказ не продлевает idle window
- **GIVEN** author session с управляемыми часами, unknown, inactive с true
  entry, no entry, false-only entry и refusing resource stage; также viewer с
  matching `can_use`
- **WHEN** после advance author проходит каждый отказ, POST без CSRF, а viewer
  получает role refusal; затем author проходит allowed control
- **THEN** каждый отказ сохраняет обе session timestamps без изменений;
  allowed control единожды задаёт `last_seen_at=now` и
  `idle_expires_at=min(expires_at, now + 30 minutes)`

### Scenario: can_use — double guard fails closed
- **GIVEN** author с matching `can_use` и test-only route с composed
  connection guard и отдельным `require_role`
- **WHEN** author вызывает route
- **THEN** response `500 internal`, route никогда не отвечает `200`, а target
  counter и registry не меняются

## Requirement: target role минимальна, grant audit не объявляет unsafe safe
Target role SHALL иметь минимальные `CONNECT`, `USAGE`, `SELECT`; `TEMP` и default `EXECUTE` на user functions SHALL быть отозваны. Grant audit SHALL перечислять effective grants и flags; write capability SHALL давать `write_capability_warning=true` и SHALL NOT быть ложным reject (`docs/SECURITY.md` SI-03; `docs/DATA_MODEL.md` Grant audit).

### Scenario: SEC-S2C-03 / SI-03 — northwind_ro без superuser, TEMP и createdb
- **GIVEN** connection использует `northwind_ro` из S0b
- **WHEN** создают connection и повторяют grant audit
- **THEN** create даёт HTTP 201; grant audit даёт HTTP 200; `superuser=false`, `createdb=false`, `can_temp=false`; доступ только ожидаемым schemas/tables/functions

### Scenario: SEC-S2C-04 — write/TEMP grants дают warning, не silent safe
- **GIVEN** fixture role имеет write, TEMP или extra function grant
- **WHEN** создают connection и запускают grant audit
- **THEN** create даёт HTTP 201; grant audit даёт HTTP 200; `write_capability_warning=true`, избыточные grants перечислены, connection не объявлен safe

### Scenario: SEC-S2C-09 — функции dblink и postgres_fdw, доступные role, видны в audit
- **GIVEN** в базе цели `dblink` и `postgres_fdw` установлены в schema с `USAGE` target role, TEMP отозван, role читает одну table
- **WHEN** grant audit идёт с default `EXECUTE` функций extension; после `REVOKE EXECUTE` со всех функций schema; с SECURITY DEFINER wrapper над `dblink`, выданным role; с foreign table `postgres_fdw` и `SELECT`
- **THEN** с default `EXECUTE` функции `dblink*` и `postgres_fdw_disconnect_all()` перечислены и `write_capability_warning=true`; без `EXECUTE` — `functions=[]` и warning нет, отдельного флага установленного extension нет; wrapper — единственная функция и warning; foreign table — `SELECT` без warning
- **Verification**: `api/tests/test_grant_audit_extensions_s12.py`.

### Scenario: SEC-S2C-10 — `MAINTAIN` PostgreSQL 17+ виден в audit
- **GIVEN** target на PostgreSQL 17 или новее; role читает одну table, TEMP отозван, рядом materialized view
- **WHEN** grant audit идёт без `MAINTAIN`; с `GRANT MAINTAIN` на materialized view; с членством role в `pg_maintain`
- **THEN** без `MAINTAIN` — table с `SELECT` и warning нет; с grant — materialized view с `MAINTAIN` и `write_capability_warning=true`; с `pg_maintain` — `MAINTAIN` у каждой table и warning; на PostgreSQL 16 audit `MAINTAIN` не спрашивает
- **Verification**: `api/tests/test_grant_audit_maintain_s13.py`; на 17 и 18 — `imac_e2e.sh --pg-major=17|18`.

## Requirement: секреты только versioned AEAD envelope, write-only
Connection secret и non-null `extension.auth_ref` SHALL храниться только как versioned AES-256-GCM envelope; `env` SHALL хранить только `env_var`. Plaintext SHALL жить только во время request/CLI. HTTP DTO SHALL отдавать `secret_configured`/`auth_configured` и SHALL NOT отдавать envelope, nonce, ciphertext, tag или `env_var` (`docs/SECURITY.md` SI-14; `docs/DATA_MODEL.md` «Секреты и ротация»).

### Scenario: SEC-S2C-05 / SI-14 — CRUD не раскрывает secret в ответах и логах
- **GIVEN** уникальные sentinels во всех secret/provider forms
- **WHEN** выполняют create/patch/get/list/test connection и create/patch/get/list extension и проверяют DB shape, responses и logs
- **THEN** create даёт HTTP 201; patch/get/list/test дают HTTP 200 только с `secret_configured`/`auth_configured`; plaintext, envelope и `env_var` нигде не раскрыты; DB row содержит envelope, не plaintext

## Requirement: secrets rotate атомарна и не печатает key
`sqlplus secrets rotate` SHALL работать offline под exclusive maintenance lock и атомарно перешифровывать все local envelopes с новыми nonces. Ошибка SHALL откатывать всё. Key value SHALL NOT попадать в argv/output. Backup `assist` без соответствующего versioned keyring SHALL быть непригоден (`docs/SECURITY.md` SI-15).

### Scenario: SEC-S2C-06 / SI-15 — bad tag откатывает rotate, valid меняет version
- **GIVEN** два независимых fixtures старой key version: один с injected bad tag, второй со всеми валидными envelopes
- **WHEN** на bad-tag fixture вызывают failing rotation, на fresh valid — successful `secrets rotate`
- **THEN** HTTP n/a; bad-tag: exit nonzero и все rows неизменны на старой версии; valid: exit 0, все rows новой версии с unique nonce, old key не decrypts; key values и secrets отсутствуют в output

### Scenario: SEC-S2C-08 — restore без верного keyring не расшифровывает
- **GIVEN** backup `assist` содержит local envelopes; доступны отсутствующий, неверный и соответствующий versioned keyring
- **WHEN** в изолированной среде восстанавливают backup и запускают `secrets rotate` с каждым old-key case и новым key
- **THEN** HTTP n/a; без/с неверным old key exit nonzero, rows неизменны и secrets не раскрыты; с соответствующим keyring exit 0, все envelopes получают новую version и проходят контрольное decrypt

## Requirement: keyring — активный master key и его версия (D10)
Активный master key SHALL быть `SQLPLUS_SECRET_KEY` (D7), его версия — optional `SQLPLUS_SECRET_KEY_VERSION`: canonical positive decimal integer 1..2147483647 без знака, пробелов, leading zeros и `_`; не заданная или пустая переменная SHALL давать 1. Некорректное значение SHALL прерывать старт API и каждую CLI command `SettingsError`, который называет переменную и ожидаемую форму и SHALL NOT содержать значение. `--new-key-version` у `sqlplus secrets rotate` SHALL проверяться тем же validator (`sqlplus.keys.parse_key_version`). AEAD key SHALL выводиться, а не совпадать с master: `K_env = HKDF-SHA256(master, info "sqlplus:v1:secret-envelope")`, 32 bytes, тем же HKDF helper S2b3 (domain separation от reset-token key). AEAD library — `pycryptodomex==3.23.0` (D9, `docs/ADR-001-platform.md`). Смена master key также инвалидирует все выданные reset links: их key выводится из того же master (`docs/SECURITY.md` SI-14, SI-15).

### Scenario: malformed SQLPLUS_SECRET_KEY_VERSION называет переменную, не значение
- **GIVEN** валидные `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY`
- **WHEN** загружают настройки с `SQLPLUS_SECRET_KEY_VERSION` = `0`, `-1`, `01`, `+1`, `1.0`, ` 1`, `2147483648`, `abc`; FALSE-REJECT CONTROL — без переменной, с пустой, с `1`, `2`, `2147483647`
- **THEN** HTTP n/a; каждое malformed значение даёт `SettingsError`, сообщение называет `SQLPLUS_SECRET_KEY_VERSION` и форму и не содержит значения; control даёт версию 1, 1, 1, 2, 2147483647

## Requirement: envelope codec — строгий разбор, row-bound AAD, один модуль
`sqlplus.secrets` SHALL быть единственным codec для `connection.secret_payload` (сейчас) и `extension.auth_ref` (S10). `seal` SHALL давать ровно `{"key_version": int, "nonce": str, "ciphertext": str, "tag": str}`: nonce — 12 random bytes из `secrets`, tag — 16 bytes, все три — canonical unpadded base64url (повторное кодирование decoded bytes воспроизводит строку); AAD — UTF-8 `sqlplus:v1:<table>:<row_id>:<column>`; plaintext — UTF-8 JSON object (connection: `{"password": …}`). `open` SHALL разбирать envelope строго до любой crypto: ровно четыре ключа, `key_version` — положительный JSON integer (не bool, не string, не float), canonical base64url, точные длины nonce и tag; envelope, чей `key_version` отличается от активной версии, SHALL отклоняться. Tag SHALL проверяться authenticated decrypt библиотеки (`decrypt_and_verify`), не ручным сравнением. Каждый отказ SHALL быть одним типом исключения (`SecretsUnavailable`), текст которого не содержит частей envelope, key, AAD и plaintext; вызывающий код отображает его в 503 `service_unavailable` с `details.message_key=secrets.unavailable` (HTTP — S2c3) `seal` и `open` SHALL NOT бросать ничего, кроме `SecretsUnavailable`: проверка текста plaintext итеративна (без recursion limit), а `RecursionError`/`ValueError`/`TypeError` сериализации и разбора JSON отображаются в `SecretsUnavailable` (`docs/SECURITY.md` SI-14, SI-17).

### Scenario: round trip, уникальные nonces и AAD binding
- **GIVEN** keyring версии 1 и plaintext с sentinel password для connection и auth config для extension
- **WHEN** выполняют `seal`/`open` для строки connection и строки extension, 1000 `seal` подряд и `open` envelope, перенесённого на другой row id, другую таблицу или другую колонку
- **THEN** HTTP n/a; round trip возвращает исходный plaintext; 1000 nonces уникальны; перенесённый envelope отклоняется `SecretsUnavailable`; каждый envelope проходит DB CHECK `connection_secret_payload_ck`/`extension_auth_ref_ck`

### Scenario: bad tag, wrong key, wrong version и malformed shapes отклоняются без утечки
- **GIVEN** валидный envelope и sentinels (key, plaintext, nonce, ciphertext)
- **WHEN** открывают его с изменённым tag, с изменённым битом ciphertext, чужим ключом, чужой версией и формы: лишний/отсутствующий ключ, `key_version` 0, -1, `"1"`, `true`, 1.5, padded или non-canonical base64url, nonce 11 или 13 bytes, tag 15 bytes
- **THEN** HTTP n/a; каждый случай даёт `SecretsUnavailable`; текст исключения не содержит ни одного sentinel

### Scenario: глубокая вложенность plaintext — round trip или SecretsUnavailable, не RecursionError
- **GIVEN** object, чьё значение — 600 вложенных arrays (принимается HTTP strict parser), и object глубже, чем может закодировать `json` (100 000 уровней)
- **WHEN** выполняют `seal`/`open`
- **THEN** HTTP n/a; FALSE-REJECT CONTROL — 600 уровней проходят round trip; 100 000 уровней дают `SecretsUnavailable`, не `RecursionError`

## Requirement: запись envelope из API под shared maintenance lock
Helper записи envelope (S2c3, S10) SHALL в транзакции вызывающего кода сначала брать `pg_advisory_xact_lock_shared(8318549216623551843)` — единственная константа maintenance lock секретов (`sqlplus.secrets.MAINTENANCE_LOCK_KEY`, ASCII `sqlp_sec`), затем SHALL отказывать в записи, если любой сохранённый local envelope (connection и extension) имеет `key_version`, отличный от активной версии: процесс работает со stale или чужим keyring после rotate → тот же 503 `secrets.unavailable`, ничего не записано. Helper SHALL работать только в transaction уровня READ COMMITTED: он читает `current_setting('transaction_isolation')` до проверки версии и на любом другом уровне (REPEATABLE READ, SERIALIZABLE) отказывает тем же `SecretsUnavailable`, ничего не записано, — snapshot такой transaction может предшествовать rotate, и проверка версии его бы не увидела; вызов вне transaction — programming error (`RuntimeError`). Rotate пустых таблиц не оставляет сохранённой версии, поэтому процесс со старым key не обнаруживается, пока нет ни одного envelope; это покрыто правилом, что API workers во время rotate остановлены и стартуют только с новым key; если envelopes старой версии всё же записаны, восстановление — `secrets rotate` со старыми key и версией как текущим keyring и новой, более высокой версией. Новая строка SHALL сначала получать id (`nextval` identity sequence), строить AAD с этим id, шифровать и вставляться с `OVERRIDING SYSTEM VALUE`; пропуски sequence допустимы (`docs/DATA_MODEL.md` «Секреты и ротация»).

### Scenario: SEC-S2C-05 extension — helper хранит envelope, не plaintext
- **GIVEN** мигрированная assist DB, keyring версии 1 и sentinel auth config
- **WHEN** helper выдаёт id и envelope новой extension, строку вставляют с `OVERRIDING SYSTEM VALUE`; отдельно в базе уже есть envelope версии 2
- **THEN** HTTP n/a; `auth_ref` — envelope версии 1, открывается с AAD своего id и не содержит sentinel; при сохранённой версии 2 helper даёт `SecretsUnavailable` и ничего не записано

### Scenario: helper пишет только при READ COMMITTED — snapshot до rotate не обходит проверку
- **GIVEN** fixture с local envelopes версии 1; REPEATABLE READ transaction прочитала `connection` до успешного `secrets rotate --new-key-version 2`
- **WHEN** эта transaction вызывает helper для новой строки; отдельно helper вызывают в SERIALIZABLE transaction, в READ COMMITTED со stale keyring версии 1 после rotate и — FALSE-REJECT CONTROL — в READ COMMITTED с активным keyring версии 2
- **THEN** HTTP n/a; первые три случая дают `SecretsUnavailable`, в базе только envelopes версии 2; control выдаёт envelope версии 2 и строка вставляется

## Requirement: secrets rotate — аргументы, try-lock, откат и контрольное decrypt
`sqlplus secrets rotate --new-key-version <N> --new-key-env <ENV_NAME>` SHALL брать текущий key и версию из `SQLPLUS_SECRET_KEY`/`SQLPLUS_SECRET_KEY_VERSION`. `ENV_NAME` SHALL соответствовать `^[A-Z_][A-Z0-9_]{0,127}$` и называть переменную процесса с валидным D7 key, отличным от текущего; `N` — canonical positive integer (тот же validator), больше активной версии и каждого сохранённого `key_version`. Любое нарушение SHALL давать non-zero exit до чтения строк `FOR UPDATE`. Одна assist transaction: `pg_try_advisory_xact_lock(8318549216623551843)` — не получен → non-zero exit `maintenance lock is held` без ожидания; затем `connection` c `secret_provider = 'local_aead'` и `extension` с non-null `auth_ref` `ORDER BY id FOR UPDATE`; каждый envelope SHALL иметь активную версию (чужая или смешанная → non-zero exit, rollback); open текущим key с AAD строки, seal новым key, свежим nonce и версией N, UPDATE всего envelope. Env-provider rows и NULL `auth_ref` не трогаются. Любая ошибка read/decrypt/encrypt/update SHALL откатывать всё. После commit — контрольное decrypt каждой перешифрованной строки новым key; сбой — non-zero exit, который об этом говорит. Success печатает только `rotated key_version <old> -> <N>: connections=<n> extensions=<m>`; ошибки — одна строка stderr; ни key, ни plaintext, ciphertext, nonce, tag, AAD, ни env name. Общая ошибка driver — `sqlplus: secrets rotate failed`; Ctrl+C в любой operator command — одна строка `sqlplus: interrupted`, exit 130 (`docs/API.md` «Security operations CLI»; `docs/SECURITY.md` SI-15).

### Scenario: занятый maintenance lock и некорректные аргументы ничего не меняют
- **GIVEN** fixture с local envelopes версии 1; открытая write transaction держит shared lock через helper
- **WHEN** вызывают `secrets rotate`; отдельно — с `--new-key-version` `+2`, ` 2`, `02`, `2_0`, `1`, `0`, равным сохранённой версии, с malformed `ENV_NAME`, с переменной без валидного key, с key, равным текущему
- **THEN** HTTP n/a; exit nonzero, при занятом lock stderr — `maintenance lock is held`; rows неизменны; output не содержит sentinels

### Scenario: пустые таблицы и большой N — FALSE-REJECT CONTROL
- **GIVEN** мигрированная assist DB без local envelopes; валидные текущий и новый keys
- **WHEN** вызывают `secrets rotate --new-key-version 2` и на другой fixture `--new-key-version 2147483647`
- **THEN** HTTP n/a; exit 0, output `rotated key_version 1 -> 2: connections=0 extensions=0`; большой N принят, rows получают версию 2147483647

## Requirement: изоляция author — отдельные target roles, не RLS
Per-user RLS и tenant isolation SHALL NOT существовать в v1 и SHALL NOT упоминаться как control. Author с `can_use` SHALL считаться privileged data principal зоны; доступ к другой зоне без `can_use` SHALL быть `denied` (`docs/SECURITY.md` SI-01, SI-21).

### Scenario: SEC-S2C-07 / SI-01 / SI-21 — canary зоны A не открывает зону B
- **GIVEN** author имеет `can_use` только зоны A; роль A видит отдельный canary
- **WHEN** делают preview canary в A и тот же intent в зоне B
- **THEN** A даёт HTTP 200 (широкая власть роли A доказана); B даёт HTTP 403 и `error_class=denied`; target B не вызван

## Requirement: runtime target secret и connect не используют ambient libpq credentials
Runtime target connection SHALL получать пароль только из connection row: `local_aead`
открывается через `sqlplus.secrets.open(keyring, "connection", row_id,
"secret_payload", envelope)` и берёт непустой `password`; `env` берёт
непустое значение process variable с именем из `env_var`, только если имя
проходит правило S12-TARGET-06; другое имя SHALL давать `SecretsUnavailable`
до чтения окружения. Отсутствующий/пустой пароль и любой отказ envelope SHALL
давать только `SecretsUnavailable` до attempt target connect. Connect SHALL передавать keyword parameters `host`,
`hostaddr=""`, `port`, `dbname`, `user`, `password`, `sslmode`,
`sslcertmode=disable`, `gssencmode=disable`, `require_auth=scram-sha-256`,
`ssl_min_protocol_version=TLSv1.2`, `channel_binding=prefer`,
`connect_timeout`, `application_name="sqlplus"`, `options=""` и только для
`verify-ca`/`verify-full` — `sslrootcert` из `SQLPLUS_TARGET_SSLROOTCERT`
(S12-TARGET-01); DSN с паролем и log этих значений запрещены.
Для target connect libpq не получает пароль или options из pgpass, `PGPASSWORD`
либо `PGOPTIONS`: код передаёт непустой password и neutralizes эти three sources
на время libpq call. Явные значения так же отключают `PGHOSTADDR` (psycopg
подставляет адрес, разрешённый им самим, а каталог socket остаётся socket),
`PGSSLCERT`/`PGSSLKEY`/`PGSSLCERTMODE` и `~/.postgresql/postgresql.crt`,
`PGGSSENCMODE`, `PGREQUIREAUTH`, `PGSSLMINPROTOCOLVERSION`, `PGCHANNELBINDING`,
а в verify-режимах — `PGSSLROOTCERT` и `~/.postgresql/root.crt`. В слабых
режимах локального target root file окружения лишь заставляет libpq проверять
CA. Deployment SHALL NOT set `PGSERVICE` (у libpq нет значения, которое
выключает service file) и `PGTARGETSESSIONATTRS` in the API process. Остальные
PG* переменные TLS profile не ослабляют: они могут ужесточить или сорвать
connect, а `PGDATESTYLE`, `PGTZ`, `PGGEQO` и `PGCLIENTENCODING` libpq передаёт
как настройки target session (run сам ставит `timezone=UTC`), поэтому
deployment SHOULD NOT задавать и их. Plaintext существует
только внутри connect call; copy password in `conn.info.password` у live libpq
connection неизбежна. (`docs/SECURITY.md` SI-14, SI-17, SEC-S2C-03/04.)

### Scenario: target secret failure и ambient credentials не открывают target
- **GIVEN** connection с empty/bad `local_aead`, unset/empty `env`, отдельные
  sentinels в `PGPASSWORD`, pgpass и `PGOPTIONS`
- **WHEN** service test, audit или first pool lease пытается получить target
- **THEN** secret failures дают `SecretsUnavailable` и target connect count 0;
  empty secret не берёт `PGPASSWORD`; wrong stored password не заменяется pgpass;
  `PGOPTIONS` не достигает server `search_path`; exception и captured logs не
  содержат secret, env name, host, user, dbname, SQLSTATE или driver text

## Requirement: S12-TARGET-01 — удалённый target только с verify-full и якорем SQLplus
Host connection SHALL считаться локальным, только если в нём нет запятой и он
равен ровно `localhost`, является loopback IP literal либо каталогом Unix
socket (начинается с `/` или `@`). Любой другой host удалённый, в том числе
`LOCALHOST`, `localhost.`, `127.1`, `0.0.0.0` и список hosts, и SHALL
использовать только `sslmode=verify-full`. Create с удалённым host и другим
`sslmode`, включая default `prefer`, SHALL давать HTTP 400 `invalid_request`
с `details.message_key=connection.tls_required` до проверки имени, secret и
target contact. PATCH, который пишет `host` или `sslmode`, SHALL проверять
пару, получающуюся после записи, под блокировкой строки и тем же ответом без
изменений; PATCH других полей строки, сохранённой до среза (rename,
deactivate, port вместе с secret по S12-TARGET-06), SHALL проходить. Connect такой строки SHALL отказывать до
открытия secret и до DNS/connect: test и grant audit — HTTP 503
`error_class=connection` с `connection.tls_required`, pool lease — обычный
`TargetConnectionFailed` (run — `connection`), target connect count 0.

Verify-режимы SHALL проверять сервер по `SQLPLUS_TARGET_SSLROOTCERT`: `system`
(default; unset и empty означают то же) — trust store OpenSSL, с которым собран
libpq, либо абсолютный путь к PEM-файлу хотя бы с одним сертификатом CA.
Relative path, нечитаемый файл, каталог и файл без сертификата (например,
только CRL) SHALL останавливать startup одной строкой stderr с именем
переменной без значения. Слабые режимы `sslrootcert` не получают: с root file
libpq проверял бы CA и для `require`, а `system` ниже `verify-full` он
отвергает. libpq читает файл при каждом physical connect: замена файла —
ротация CA для новых connects; PATCH connection инвалидирует её pool, а lease
не выдаётся на pooled connection старше часа (S12-TARGET-03). Пароль
ротируется PATCH secret (commit, затем invalidation), `env` provider —
перезапуском процесса (`docs/SECURITY.md` S12-TARGET-01).

### Scenario: S12-TARGET-01 — create и PATCH не сохраняют удалённый host без verify-full
- **GIVEN** admin, заглушки target test/audit и удалённый host
- **WHEN** create идёт без `sslmode` и с каждым режимом слабее `verify-full`, а
  PATCH меняет host или sslmode так, что пара становится удалённой без
  verify-full
- **THEN** каждый ответ — HTTP 400 `error_class=invalid_request` с
  `connection.tls_required`, строка и число connections не меняются, заглушки
  не вызваны; `verify-full`, loopback IP и каталог socket с любым режимом —
  HTTP 201/200

### Scenario: S12-TARGET-01 — строка, сохранённая до среза, не достигает target
- **GIVEN** connection с удалённым host и `sslmode=prefer`, записанная напрямую
- **WHEN** admin вызывает test и grant audit, pool выдаёт lease, а PATCH меняет
  name, is_active, port без secret и с secret, затем sslmode
- **THEN** test и audit — HTTP 503 `error_class=connection` с
  `connection.tls_required`, lease — `TargetConnectionFailed`, connect count не
  растёт, secret не открыт; rename, deactivate и port с secret — HTTP 200, port
  без secret — HTTP 400 с `connection.secret_required`, `sslmode=require` —
  HTTP 400, `verify-full` — HTTP 200

### Scenario: S12-TARGET-01 — сервер проверяется якорем SQLplus, не окружением
- **GIVEN** TLS double на 127.0.0.1, который записывает полученный пароль, и
  сертификаты от configured CA, от другого CA, с чужим именем и self-signed
- **WHEN** connection test, admin endpoints и pool подключаются к нему с разными
  `sslmode`, `SQLPLUS_TARGET_SSLROOTCERT` и `PGSSLROOTCERT` процесса
- **THEN** пароль получает только сервер configured CA с верным именем
  (`verify-ca` — и с чужим именем, `require` — любой); `system` не доверяет
  `PGSSLROOTCERT`, но следует `SSL_CERT_FILE`; заменённый файл действует со
  следующего connect; все четыре admin connect и pool используют настройку

### Scenario: S12-TARGET-01 — PG* процесса не меняют TLS profile connect
- **GIVEN** `PGSSLCERT`/`PGSSLKEY` с client certificate, `PGHOSTADDR` при host —
  каталоге socket, `PGGSSENCMODE=require`, `PGREQUIREAUTH=gss`,
  `PGSSLCERTMODE=require`, `PGCHANNELBINDING=require`
- **WHEN** target connect идёт к TLS double или к локальному PostgreSQL 16
- **THEN** client certificate не предъявлен, socket host не стал TCP-connect к
  `PGHOSTADDR`, а connect к PostgreSQL 16 с каждым значением успешен

## Requirement: D12 ограничивает один target test/audit budget
`ConnectionTest` и `GrantAudit` SHALL разделять один module constant D12 overall
budget 10 seconds, который tests заменяют только явным seam, не environment.
Каждый physical connect получает remaining budget, округлённый вверх в
`connect_timeout`, минимум 2 seconds. Test измеряет monotonic latency и на
success возвращает ровно `{ok: true, latency_ms: int, server_version: str}`
после `SHOW server_version`. Refused, DNS, authentication, SSL и reset дают
typed `connection` с key `connection.failed`; истёкший D12 даёт typed `timeout`
с key `connection.timeout`. Они не содержат driver text или target identity.
После D12 нет settle window: если libpq сообщает connect timeout на границе
bound, результат всё равно `timeout`, а не `connection`.

Grant audit SHALL использовать одну read-only target transaction в том же D12,
`checked_at` из application clock в RFC 3339 UTC `Z` с microseconds, и вернуть
`server_version`, `current_user`, `superuser`, `createdb`, `can_temp`.
Он перечисляет только effective grants current user: schemas кроме system/temp
families с `USAGE`/`CREATE`; relations kinds table/partitioned table/view/
materialized view/foreign table в этих schemas с table или applicable column
privileges; functions/procedures в этих schemas с `EXECUTE`. Names SHALL быть
respectively `format('%I',
schema)`, `format('%I.%I', relation)` и `oid::regprocedure::text`; privilege
arrays upper-case and sorted, result arrays sorted by name. Warning SHALL быть
true для superuser, createdb, TEMP, database CREATE, schema CREATE, любого
table privilege кроме SELECT либо любой function EXECUTE, но SHALL NOT reject.

### Scenario: SEC-S2C-03 / SI-03 service — northwind_ro audit is minimal
- **GIVEN** local PostgreSQL 16 `northwind` и `northwind_ro` из S0b
- **WHEN** runtime executes connection test and grant audit with its pgpass
  password resolved only by the test fixture
- **THEN** test succeeds; audit has `superuser=false`, `createdb=false`,
  `can_temp=false`, only `public` with `USAGE`, every relation exactly
  `SELECT`, no functions and `write_capability_warning=false`

### Scenario: SEC-S2C-04 / SI-03 service — effective write grants warn
- **GIVEN** throw-away `sqlplus_test_` roles separately have INSERT, TEMP,
  EXECUTE and a control has only CONNECT/USAGE/SELECT
- **WHEN** each runs grant audit
- **THEN** each extra grant is listed and gives warning true; the control gives
  warning false; no role/database outside the `sqlplus_test_` fixtures changes

### Scenario: connection and deadline failures preserve typed, silent boundary
- **GIVEN** wrong password, closed port and a local TCP peer that accepts but
  never speaks, with a shortened explicit D12 seam
- **WHEN** target test or audit runs
- **THEN** wrong password/closed port give `connection`; stalled peer gives
  `timeout` within D12 plus a scheduling margin; all messages and logs omit
  fixture host, username, database, password, SQLSTATE and driver text

## Requirement: lazy target pool is beneath admission and retires by fingerprint
Application lifespan SHALL create and shutdown one target pool registry on
`app.state`. A pool is lazy on first lease only, `min_size=0`,
`max_size=connection.max_concurrency`, and keyed by connection id plus a
fingerprint of host, port, dbname, username, sslmode, provider, payload and
`max_concurrency`. Changed fingerprint SHALL create a new pool;
`invalidate(connection_id)` immediately closes the old pool to new admission,
including already queued waiters, while already issued connections remain usable
until their contexts return. Idle retirement SHALL close and leave no retained
registry entry. An inactive connection SHALL give a typed refusal without target
connect. A lease caller supplies its own overall bound: expiry before issuance,
whether a healthy pool is full or a physical connect is still pending, gives
typed `queue_timeout`; the pending case SHALL NOT retire a healthy pool. This
layer neither queues, reorders nor counts per-user runs: S3b owns the bounded
FIFO admission queue. No lease is issued on a pooled connection opened
`POOL_MAX_LIFETIME_S` ago or earlier (requirement S12-TARGET-03), and a
pooled connection never prepares statements automatically (requirement
S12-TARGET-04).

The internal lease signature SHALL be
`lease(connection_id, load_row, *, timeout_s)`, where `load_row` is an async
committed-row reader and may return `None`. Every attempt reads the registry
generation, calls `load_row` outside the registry lock within the remaining
lease bound, and uses its result only if that generation is still current under
the lock. `invalidate(connection_id)` increments that generation and retires
the live entry before it returns. Every attempt that retires the live entry
because of a newer loaded row (a changed fingerprint, or a missing/inactive
row) SHALL increment the generation under the same lock; the attempt that
installs the replacement binds to the new generation. `load_row` SHALL read
with a fresh snapshot on every call and never reuse a transaction, cache or
snapshot opened before that call. A retry after `PoolClosed`, `PoolTimeout`, a
retirement, or a stale issuance SHALL reload the row; it SHALL NOT recreate a
pool from a cached row. Missing/inactive rows retire any live entry and give
`TargetInactive` with no target connect. A row whose id differs from
`connection_id` is a programming error before target connect; loader errors
propagate unchanged. Once a connection is issued, every exception from the
lease body propagates as the same object, with no retry or second yield;
bookkeeping still releases its retired entry. Returning a connection never
commits: an open or failed transaction is rolled back; a connection that is
broken, still active or whose rollback fails is closed; in every case the
connection is handed back with `putconn`, so its pool slot is freed. Release
errors never replace the body exception.

Every physical pool connect SHALL resolve its secret in psycopg_pool's async
`kwargs` callback, so the registry, conninfo, pool kwargs, fingerprint,
exception and log never retain plaintext. A new physical connect failure SHALL
be delivered promptly as typed `connection` (or `SecretsUnavailable`), retire
the failed pool and prevent background retries; it SHALL NOT become
`queue_timeout`. Pool name contains no target values and `psycopg.pool` logging
is silenced to preserve SI-17. The registry SHALL retain only a safe failure
code, never a driver exception, traceback or connect kwargs. A pool physical
connect reaching `POOL_CONNECT_TIMEOUT_S` is typed `timeout` without a settle
window.

Every target physical connect SHALL use the target connection class that waits
for write-readiness after `connect_start()` and before its first libpq
`connect_poll()`. Thus a refused port is typed `connection` on every supported
host platform, rather than being delayed to the target deadline. Pool-close
tasks SHALL remain strongly referenced until completion and their exceptions
are retrieved. After a successful connect, a lazy pool grows again only when a
client is waiting (or `min_size` requires it), so one lease does not fill the
pool to `max_size`.

### Scenario: lazy pool, failure, retirement and full-pool control
- **GIVEN** active/inactive rows, `max_concurrency=2`, a target connect counter
  seam, short caller lease bounds and a held lease
- **WHEN** a first lease, third concurrent lease, failed new physical connect,
  decrease/increase of `max_concurrency`, fingerprint change, invalidate with
  a queued waiter and inactive lease are exercised
- **THEN** no connect precedes first lease; full pool or pending healthy connect
  at the caller bound gives `queue_timeout`; actual connect failure gives
  `connection`, has no later background attempts and leaks no sentinel; old
  held lease survives fingerprint change/invalidation but a queued waiter never
  receives its old connection; each changed concurrency limit creates a pool
  of that exact size; idle retirement is removed; inactive row is refused with
  connect count 0

### Scenario: committed-row generation reload and lease-body boundary
- **GIVEN** a mutable committed row loader, a held old-fingerprint lease and a
  confirmed pending waiter (`requests_waiting > 0`)
- **WHEN** a concurrent lease changes the fingerprint, or `invalidate` runs
  while the holder changes the row or deactivates it; separately, a loader's
  first old result is overtaken by an invalidate
- **THEN** every retry reloads the current row; the waiter uses only the new
  fingerprint, never recreates the old pool; a deactivated waiter gives
  `TargetInactive` without increasing connect count; and a stale first result
  never creates an old pool. `ValueError`, `PoolTimeout`, `PoolClosed` and
  `TargetQueueTimeout` raised in a lease body emerge as the identical object,
  including when invalidated during that body.

### Scenario: replacements and broken lease release preserve the live pool
- **GIVEN** a held pool A, a confirmed waiter whose second load is gated, and
  committed replacements B then C with distinct `max_concurrency`; separately,
  a single-slot pool with a broken connection or a rollback that raises
- **WHEN** B and C replace the live entry while the gated B result is stale, or
  the lease returns its broken/rollback-failed connection
- **THEN** the waiter completes against the C entry with C's exact
  `max_concurrency`; a stale active result after inactive retirement creates no
  pool; and the only pool slot is returned so a subsequent lease succeeds,
  while the original body error remains the same object

## Requirement: S12-TARGET-03 — grant audit — снимок, pool не продлевает отзыв на target
Grant audit SHALL быть снимком одной конфигурации connect на `checked_at` и
предупреждением, а не enforcement: его обновляют только create и `POST
grant-audit`. PATCH, который меняет host, port, dbname, username или sslmode
либо пишет secret (в том числе тот же пароль или provider `env`), SHALL
очищать его в той же транзакции; name, max_concurrency, is_active,
default_budget и запись прежнего значения connect-поля SHALL его сохранять.
SQLplus SHALL NOT обновлять снимок в фоне или при run и SHALL NOT отказывать
run по его содержимому; после изменения grants на target admin повторяет
audit.

Каждый lease SHALL читать committed row (`load_row`), поэтому после commit
PATCH или deactivate ни один новый lease ни в одном процессе API не получает
session старой конфигурации: процесс PATCH закрывает idle sessions до ответа,
другой процесс — на своём следующем lease (changed fingerprint или inactive
row, `TargetInactive` без target connect). Run, получивший lease до commit,
дорабатывает на своей session, и она закрывается при возврате.

PostgreSQL проверяет права на объекты на каждом statement, а NOLOGIN, REVOKE
CONNECT, VALID UNTIL, смена пароля и pg_hba действуют только на новые
sessions. Lease SHALL NOT выдаваться на pooled session, открытую
`POOL_MAX_LIFETIME_S` (3600 seconds) назад или раньше: такая session
закрывается, её slot возвращается в pool, и lease продолжает в пределах своего
bound — на другой или новой session либо с отказом connect.

### Scenario: S12-TARGET-03 — PATCH очищает снимок только при смене connect
- **GIVEN** connections с сохранённым audit и заглушками target test/audit
- **WHEN** admin PATCHes host, port (вместе с тем же secret, S12-TARGET-06),
  dbname, username, sslmode новым значением, secret новым и тем же паролем и
  provider `env`; отдельно — name,
  max_concurrency, is_active, default_budget и пять connect-полей прежним
  значением
- **THEN** первые восемь ответов и GET содержат `grant_audit={}`, остальные
  девять — прежний снимок; fingerprint меняется с каждым из восьми
  connect-полей и не зависит от id и is_active

### Scenario: S12-TARGET-03 — изменение connection доходит до каждого процесса API
- **GIVEN** connection на PostgreSQL 16, idle session в registry процесса PATCH
  и в отдельном registry с тем же committed-row loader, но без `invalidate`
- **WHEN** PATCH меняет username, dbname, host, sslmode, secret или
  max_concurrency; отдельно — только name и default_budget; отдельно —
  is_active=false при held lease
- **THEN** session процесса PATCH закрыта до ответа; session другого registry
  жива до его следующего lease, который получает новую session с новой ролью
  или базой и закрывает старую; rename закрывает session только процесса
  PATCH, другой registry продолжает свою; после deactivate оба registry дают
  `TargetInactive` без target connect, held lease дорабатывает, и его session
  закрыта при возврате

### Scenario: S12-TARGET-03 — отзыв на target и граница lifetime
- **GIVEN** pooled session роли с SELECT на таблицу и короткая граница
  `POOL_MAX_LIFETIME_S` как test seam
- **WHEN** DBA делает REVOKE SELECT, затем GRANT; отдельно — NOLOGIN или
  REVOKE CONNECT; отдельно — граница проходит без отзыва; отдельно — NOLOGIN и
  `pg_terminate_backend` session
- **THEN** REVOKE отказывает на той же session, GRANT возвращает доступ на ней
  же; после отзыва логина session отвечает до границы, первый lease после неё —
  `TargetConnectionFailed`, а старая session закрыта; без отзыва старая session
  заменяется новой, которая затем переиспользуется; после terminate ни один
  lease не получает работающую session

## Requirement: S12-TARGET-04 — reset pool и prepared statements psycopg
Reset `DISCARD ALL` (S12-TARGET-02) удаляет на сервере prepared statements, а
psycopg замечает `DISCARD` только при первом выполнении его текста. Target
pool connection SHALL NOT готовить statements автоматически
(`prepare_threshold=None`), поэтому ни lease без транзакции, ни run не
выполняют statement, который psycopg считает prepared, а сервер уже удалил.

### Scenario: S12-TARGET-04 — leases без транзакции на одной session
- **GIVEN** pooled connection на PostgreSQL 16 с `max_concurrency=1`
- **WHEN** двенадцать leases подряд выполняют один и тот же statement без
  транзакции
- **THEN** все двенадцать идут на одном backend pid после одного connect,
  `prepare_threshold` каждой connection — `None`, а `pg_prepared_statements`
  пуст

## Requirement: S12-TARGET-05 — target login только по SCRAM-SHA-256
Каждый target connect (service test, grant audit, pool lease) SHALL передавать
`require_auth=scram-sha-256`: сервер должен завершить обмен SCRAM-SHA-256.
Запрос cleartext- или md5-пароля SHALL NOT получать пароль, а session, которую
сервер открыл без обмена (trust, peer, GSS, SSPI), SHALL NOT продолжаться. Оба
случая — `TargetConnectionFailed`: test и audit — HTTP 503
`error_class=connection` с `connection.failed`, create — тот же ответ без
строки, run — `connection`. Правило одно для локальных и удалённых host.
Target role SHALL хранить пароль как SCRAM, а pg_hba SHALL давать ей
`scram-sha-256` (`md5` при SCRAM-пароле тоже выполняет SCRAM)
(`docs/SECURITY.md` S12-TARGET-05).

### Scenario: S12-TARGET-05 — запрос пароля и вход без обмена не дают ни пароля, ни session
- **GIVEN** wire double, который просит cleartext- или md5-пароль либо сразу
  пускает клиента (trust), и admin
- **WHEN** service test, grant audit и pool lease подключаются к double, а
  admin создаёт connection на double, который пускает без обмена
- **THEN** три точки connect — HTTP n/a, `TargetConnectionFailed`: double видит
  startup target role и не получает пароля, клиент не продолжает session;
  create — HTTP 503 `error_class=connection` с `connection.failed`, строки нет

### Scenario: S12-TARGET-05 — вход SCRAM в PostgreSQL 16 — FALSE-REJECT CONTROL
- **GIVEN** тестовый кластер PostgreSQL 16 с pg_hba `scram-sha-256` и target
  role с SCRAM-паролем
- **WHEN** service test подключается к нему
- **THEN** HTTP n/a; test возвращает `ok=true`

## Requirement: S12-TARGET-06 — `env` называет только пароль target, новый endpoint требует secret
`env_var` SHALL `fullmatch` `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` и быть не
длиннее 128 символов; хвостовой перевод строки, строчные буквы, не-ASCII,
пробелы и один префикс SHALL отвергаться. Create и PATCH с другим именем —
HTTP 400 `invalid_request` с `request.invalid`, имя в ответе не повторяется,
ничего не записано. Строка, сохранённая с другим именем до среза, SHALL давать
`SecretsUnavailable` до чтения окружения: test и grant audit — HTTP 503
`service_unavailable` с `secrets.unavailable`, lease — `SecretsUnavailable`
(run — `connection`), target connect count 0; rename и deactivate такой
строки SHALL проходить. Триггер `connection_env_var_trg` (ревизия `0003`,
`DATA_MODEL.md`) SHALL отвергать с SQLSTATE `23514` запись `secret_provider`
или `secret_payload`, после которой provider `env` называет другую
переменную, и SHALL NOT проверять UPDATE других столбцов.

PATCH, где `host` или `port` отличается от сохранённого значения, без пары
`secret_provider` + `secret` SHALL давать HTTP 400 `invalid_request` с
`connection.secret_required` под блокировкой строки после проверки TLS
(S12-TARGET-01) и до проверки имени; ни одно поле тела не записывается.
Прежнее значение — не смена: HTTP 200, снимок audit сохраняется. Другие
connect-поля без secret — HTTP 200 с `grant_audit={}` (S12-TARGET-03). PATCH
SHALL NOT обращаться к target и проверять, что переменная задана
(`docs/SECURITY.md` S12-TARGET-06).

### Scenario: S12-TARGET-06 — create и PATCH принимают только имя пароля target
- **GIVEN** admin, заглушки target test/audit и 13 других имён:
  `SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`, `PGPASSWORD`, имя до среза,
  один префикс, строчные буквы, лишний символ спереди, `-`, `Ä`, пробел,
  хвостовой `\n` и 129 символов
- **WHEN** admin создаёт connection с каждым именем и PATCHes им существующую
  `env` connection, затем создаёт connection с именем ровно в 128 символов
- **THEN** каждый отказ — HTTP 400 `invalid_request` с `request.invalid` без
  имени в ответе, число строк и строка не меняются; 128 символов — HTTP 201

### Scenario: S12-TARGET-06 — сохранённое другое имя не открывает переменную
- **GIVEN** connections с `env_var=SQLPLUS_SECRET_KEY` и именем до среза,
  записанные с выключенным триггером, и запись чтений окружения
- **WHEN** resolve_password, test, grant audit и pool lease получают пароль, а
  admin переименовывает и деактивирует строку, затем PATCHes её `env_var` на
  имя с префиксом
- **THEN** HTTP 503 `service_unavailable` с `secrets.unavailable` у test и
  audit, lease — `SecretsUnavailable`, окружение не прочитано, target connect
  count 0; rename, deactivate и новое имя — HTTP 200; имя с префиксом —
  FALSE-REJECT CONTROL: переменная прочитана

### Scenario: S12-TARGET-06 — новый host или port без secret не сохраняется
- **GIVEN** connection на `localhost` с audit, заглушки target и счётчик connect
- **WHEN** admin PATCHes новый port, новый host, оба и их вместе с name,
  is_active, dbname или max_concurrency без secret; удалённый host без
  verify-full; прежние host и port; dbname, username и sslmode без secret;
  новый port и host с secret `local_aead` и с `env` на незаданную переменную
- **THEN** первые пять — HTTP 400 с `connection.secret_required` и строка не
  изменена, удалённый host — HTTP 400 с `connection.tls_required`; прежние
  значения — HTTP 200 и прежний audit; остальные — HTTP 200 с
  `grant_audit={}`; заглушки не вызваны, счётчик connect не вырос

### Scenario: S12-TARGET-06 — ревизия 0003 сохраняет старые строки и закрывает новые
- **GIVEN** пустая база на ревизии `0002` и строка `env` с
  `env_var=SQLPLUS_SECRET_KEY`
- **WHEN** выполняется `alembic upgrade head`, строку переименовывают, затем
  вставляют такую же и переписывают её `secret_payload` тем же значением
- **THEN** HTTP n/a; upgrade и rename проходят, INSERT и UPDATE `secret_payload`
  — `CheckViolation` с `constraint_name=connection_env_var_trg`; строка с
  префиксом вставляется
