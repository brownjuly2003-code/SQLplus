# Capability: connections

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
