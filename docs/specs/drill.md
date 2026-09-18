# Capability: drill

## Requirement: drill только по immutable revision_link
`POST` drill SHALL исполняться, только если source revision published, target report published и `target_param_contract_hash` совпадает с текущим контрактом цели. Target и mapping SHALL браться только из server `revision_link`. Чужой `link_id` SHALL давать HTTP 403 и `error_class=denied`; extra DTO fields `target`/`mapping`/`target_report_id` SHALL давать HTTP 400 и `error_class=invalid_request` до execution (`docs/ACCEPTANCE.md` UX-3; `docs/API.md` DrillRequest; `docs/SECURITY.md` §7.9).

### Scenario: UX-3 — канон REF-1 → REF-2 → REF-3, чужой target не исполняется
- **GIVEN** связи канона созданы в S7b (`docs/ACCEPTANCE.md` §4.4); `acc_viewer`; валидные session и CSRF
- **WHEN** выполняют сценарий §3.2 шаги 1–3, затем подменяют только `link_id`, отдельно снимают target `can_view`, отдельно добавляют DTO field `target`/`mapping`
- **THEN** штатный drill даёт HTTP 200 и `run.kind=drill`; чужой `link_id` и снятие `can_view` дают HTTP 403 и `error_class=denied`; extra fields дают HTTP 400 и `error_class=invalid_request`; ни один отрицательный case не вызывает target

### Scenario: SEC-S8-01 — POST drill с чужим link_id даёт 403
- **GIVEN** есть valid link; attacker подставляет `link_id` связи другой source revision
- **WHEN** POST drill с чужим `link_id`
- **THEN** HTTP 403 и `error_class=denied`; target не вызывается; `run` со `status=running` на target не создан

### Scenario: SEC-S8-02 — drill без target can_view даёт 403
- **GIVEN** link valid, но user не имеет target `can_view`
- **WHEN** POST drill с теми же values и CSRF, что control
- **THEN** control даёт HTTP 200; negative даёт HTTP 403 и `error_class=denied`; ни одной target row

### Scenario: SEC-S8-03 — stale published или hash не исполняет mapping
- **GIVEN** source или target больше не current published либо hash stale
- **WHEN** replay старого link request
- **THEN** HTTP 403 и `error_class=denied`; stale mapping не выполняется

### Scenario: SEC-S8-05 — extra target_report_id/mapping в DrillRequest 400
- **GIVEN** client знает target report и mapping
- **WHEN** добавляют unknown `target_report_id`/`mapping` в `DrillRequest`
- **THEN** HTTP 400 и `error_class=invalid_request`; backend использует только immutable server link

## Requirement: sensitive values не входят в drill params и URL
`pii`/`secret` SHALL NOT быть trigger или mapping source. NULL в триггере SHALL не строить ссылку. `path` SHALL быть ≤ 5 (`docs/SECURITY.md` SI-08; `docs/SCREENS.md` §1.1; `docs/ACCEPTANCE.md` UX-4).

### Scenario: SEC-S8-04 — mapping pii/secret и dangling отклоняются
- **GIVEN** независимые fixtures: valid source `none`; неизвестный source alias; sources `pii` и `secret`; injected dangling и injected sensitive mappings ниже application validation
- **WHEN** на fresh draft выполняют PUT каждого mapping; valid control затем seal/drill; отдельно seal каждого injected draft
- **THEN** `none`: PUT HTTP 200, seal HTTP 201, drill HTTP 200; неизвестный alias и `pii`/`secret`: PUT HTTP 400 и `error_class=invalid_request`, version и children неизменны; injected dangling и sensitive seal: HTTP 400 и `error_class=invalid_request`, revision не создана; raw sensitive values отсутствуют в params и URL

## Requirement: Back и breadcrumb восстанавливают params/sort/offset из URL
URL SHALL содержать `slug`, `params`, `sort`, `offset` и `path` (стек ≤ 5). Back и breadcrumb SHALL восстанавливать фильтры, сортировку и блок. Клавиатурный Enter на trigger SHALL инициировать drill (`docs/ACCEPTANCE.md` UX-4, UI-5; `docs/SCREENS.md` Report).

### Scenario: UX-4 — Back×2 восстанавливает REF-1 из URL
- **GIVEN** `acc_viewer` прошёл канон `REF-1` → `REF-2` → `REF-3` с заданными params/sort/offset
- **WHEN** нажимают Back×2 и отдельно открывают скопированный URL в новой вкладке той же сессии коллегой с правом
- **THEN** грид `REF-1` показывает ту же сортировку и тот же блок offset; `path.length ≤ 5`; коллега видит то же; UI URL содержит canonical `params`/`sort`/`offset`/`path`
