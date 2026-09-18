# Capability: extensions

## Requirement: disabled или down NL не ломает core и readiness
Route extension SHALL изолироваться от catalog, health и SQL runs. Disabled или отсутствующий upstream SHALL давать HTTP 503 и `error_class=extension_unavailable`; core controls SHALL оставаться HTTP 200; readiness SHALL NOT зависеть от extension (`docs/EXTENSIONS.md` §§6–7; `docs/SECURITY.md` SI-20).

### Scenario: SEC-S10-05 / SI-20 — ext 503, catalog и ready 200
- **GIVEN** extension disabled либо upstream отсутствует
- **WHEN** вызывают ext route, затем catalog, health и core run
- **THEN** ext даёт HTTP 503 и `error_class=extension_unavailable`; core controls дают HTTP 200; `GET /health/ready` HTTP 200 не зависит от extension

## Requirement: ask разрешён только author/admin с can_edit на draft context
`POST /api/ext/nl/v1/ask` SHALL быть запрещён viewer. Non-null draft context SHALL требовать `can_edit`. Negative SHALL не вызывать upstream (`docs/EXTENSIONS.md` §3; `docs/API.md` ExtAskRequest).

### Scenario: SEC-X1-01 — viewer ask 403, upstream не вызван
- **GIVEN** viewer session и author control
- **WHEN** POST `/api/ext/nl/v1/ask`
- **THEN** author даёт HTTP 200; viewer даёт HTTP 403 и `error_class=denied`; upstream на negative не вызван; `run.kind=ext` на negative не создан

### Scenario: SEC-X1-02 — ask без can_edit не отправляет draft
- **GIVEN** author не имеет `can_edit` указанного report
- **WHEN** ask с `report_slug`/`draft_version`
- **THEN** HTTP 403 и `error_class=denied`; draft/SQL не отправлены upstream

## Requirement: outbound payload минимален и не содержит credentials
Upstream body SHALL содержать ровно `question`, `connection_context`, `draft_context`. Headers SHALL быть ровно `Host,Content-Length,Content-Type,Accept,X-SQLplus-Trace-Id` плюс `Authorization` только в auth fixture. Logs SHALL NOT содержать question/answer/auth (`docs/EXTENSIONS.md` §§4–5; `docs/SECURITY.md` SI-17).

### Scenario: SEC-X1-03 — stub видит только allowlisted body и headers
- **GIVEN** stub записывает full body и case-insensitive header map; fixtures без/с extension auth и без/с разрешённым draft context; sentinels во всех исключённых fields
- **WHEN** выполняют ask для каждого fixture
- **THEN** HTTP 200; body keys ровно `question,connection_context,draft_context`; non-null `draft_context` keys ровно `title,description,sql_text,parameters`; headers ровно allowlist плюс `Authorization` только в auth fixture; application logs не содержат question/answer/auth

## Requirement: upstream SQL не сохраняется и не исполняется автоматически
Typed upstream response SHALL считаться untrusted. Suggestion SHALL NOT сохраняться в draft и SHALL NOT исполняться на target, пока author явно не сохранит через обычные guards (`docs/EXTENSIONS.md` §5; `docs/SECURITY.md` SI-20).

### Scenario: SEC-X1-04 — hostile SQL в answer не меняет draft и target
- **GIVEN** stub возвращает script markup, hostile SQL и misleading metadata
- **WHEN** получают answer/suggestion и ничего не подтверждают
- **THEN** HTTP 200; UI escaped; draft/target/`run.sql_hash` не изменены и SQL не исполнен; дальнейший save проходит обычные AST/ACL guards

## Requirement: timeout/invalid upstream не портит pool
Ask failure SHALL давать HTTP 503 с `error_class=connection` либо `extension_unavailable` по стадии контракта. Core route и pool SHALL оставаться здоровыми (`docs/EXTENSIONS.md` §7).

### Scenario: SEC-X1-05 — stub timeout не повреждает core
- **GIVEN** stub timeout/reset/invalid response; параллельно core route healthy
- **WHEN** выполняют ask и core request
- **THEN** ask даёт HTTP 503 и `error_class=connection` либо `extension_unavailable` по стадии; core HTTP 200; pool и readiness не повреждены
