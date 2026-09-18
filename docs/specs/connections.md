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

## Requirement: изоляция author — отдельные target roles, не RLS
Per-user RLS и tenant isolation SHALL NOT существовать в v1 и SHALL NOT упоминаться как control. Author с `can_use` SHALL считаться privileged data principal зоны; доступ к другой зоне без `can_use` SHALL быть `denied` (`docs/SECURITY.md` SI-01, SI-21).

### Scenario: SEC-S2C-07 / SI-01 / SI-21 — canary зоны A не открывает зону B
- **GIVEN** author имеет `can_use` только зоны A; роль A видит отдельный canary
- **WHEN** делают preview canary в A и тот же intent в зоне B
- **THEN** A даёт HTTP 200 (широкая власть роли A доказана); B даёт HTTP 403 и `error_class=denied`; target B не вызван
