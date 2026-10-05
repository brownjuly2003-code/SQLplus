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

### Scenario: S8a — values называют только раскрываемые колонки source-строки
- **GIVEN** link с trigger `name` и mapping `category` ← `category_id`; у source есть `pii`-колонка и скрытая колонка; viewer имеет `can_view_pii`
- **WHEN** POST drill с `values` без trigger либо без mapping source, с NULL в trigger, с неизвестной, `pii` или скрытой колонкой; control добавляет другую раскрываемую колонку строки
- **THEN** каждый отказ — HTTP 400 и `error_class=invalid_request`, `run` не создан; control даёт HTTP 200

### Scenario: S8a — mapped values проходят adapter параметров target
- **GIVEN** target с required `category: integer` и optional `label: text` с default; один link отображает только `category`, другой — оба параметра
- **WHEN** POST drill со строкой вместо integer, с NULL для required-параметра, с NULL для optional-параметра и по link без mapping optional-параметра
- **THEN** нарушение типа и required — HTTP 400 и `error_class=invalid_parameter` с `details.name` параметра target; mapped NULL даёт HTTP 200 и остаётся NULL; параметр вне mapping получает default

### Scenario: S8a — sort, offset и page_size относятся к target
- **GIVEN** valid link; target отдаёт три строки и разрешает sort по `id`
- **WHEN** POST drill с `sort` по `id desc`, `offset=1`, `page_size=1`; отдельно с `offset` не меньше `row_cap`, с `page_size=0`, с полем `timeout_ms` и с sort по несортируемой колонке
- **THEN** control даёт HTTP 200, `page={offset:1,size:1}`, вторую строку обратного порядка и `truncation_reasons=[page_size]`; `offset`, `page_size` и `timeout_ms` — HTTP 400 и `error_class=invalid_request`; sort — HTTP 400 и `error_class=invalid_parameter`

## Requirement: sensitive values не входят в drill params и URL
`pii`/`secret` SHALL NOT быть trigger или mapping source. NULL в триггере SHALL не строить ссылку. `path` SHALL быть ≤ 5 (`docs/SECURITY.md` SI-08; `docs/SCREENS.md` §1.1; `docs/ACCEPTANCE.md` UX-4).

### Scenario: SEC-S8-04 — mapping pii/secret и dangling отклоняются
- **GIVEN** независимые fixtures: valid source `none`; неизвестный source alias; sources `pii` и `secret`; injected dangling и injected sensitive mappings ниже application validation
- **WHEN** на fresh draft выполняют PUT каждого mapping; valid control затем seal/drill; отдельно seal каждого injected draft
- **THEN** `none`: PUT HTTP 200, seal HTTP 201, drill HTTP 200; неизвестный alias и `pii`/`secret`: PUT HTTP 400 и `error_class=invalid_request`, version и children неизменны; injected dangling и sensitive seal: HTTP 400 и `error_class=invalid_request`, revision не создана; raw sensitive values отсутствуют в params и URL

### Scenario: S8a — descriptor выдаётся только для исполнимой ссылки
- **GIVEN** source с links на targets: доступный по user ACL, доступный по role ACL, без `can_view`, с другим `param_contract_hash` и снятый с публикации; отдельно rows с NULL trigger и с обрезанной ячейкой
- **WHEN** viewer выполняет view-run source, затем меняют ACL и публикацию targets и run повторяют
- **THEN** HTTP 200; `row.links[]` содержит descriptors только доступных опубликованных targets с exact shape и следует за изменением ACL и публикации; NULL либо обрезанный trigger и обрезанная mapping source убирают только свой descriptor, NULL другой mapping source передаётся как null

### Scenario: S8a — link через sensitive или скрытую колонку не выдаётся и не исполняется
- **GIVEN** в `revision_link` ниже application validation вставлены links с `pii` либо скрытой колонкой в trigger и в mapping source; рядом valid link; viewers с `can_view_pii` и без него
- **WHEN** каждый viewer выполняет view-run source и POST drill с `link_id` каждого вставленного link
- **THEN** run даёт HTTP 200 и descriptor только valid link, raw `pii` в `params` отсутствует; каждый drill по вставленному link — HTTP 403 и `error_class=denied`, `run` не создан

## Requirement: Back и breadcrumb восстанавливают params/sort/offset из URL
URL SHALL содержать `slug`, `params`, `sort`, `offset` и `path` (стек ≤ 5). Back и breadcrumb SHALL восстанавливать фильтры, сортировку и блок. Клавиатурный Enter на trigger SHALL инициировать drill (`docs/ACCEPTANCE.md` UX-4, UI-5; `docs/SCREENS.md` Report).

### Scenario: UX-4 — Back×2 восстанавливает REF-1 из URL
- **GIVEN** `acc_viewer` прошёл канон `REF-1` → `REF-2` → `REF-3` с заданными params/sort/offset
- **WHEN** нажимают Back×2 и отдельно открывают скопированный URL в новой вкладке той же сессии коллегой с правом
- **THEN** грид `REF-1` показывает ту же сортировку и тот же блок offset; `path.length ≤ 5`; коллега видит то же; UI URL содержит canonical `params`/`sort`/`offset`/`path`
