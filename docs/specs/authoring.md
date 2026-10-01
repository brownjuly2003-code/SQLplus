# Capability: authoring

## Requirement: presentation имеет закрытую схему и типизированные ссылки
`visualization` SHALL быть `table|chart`. `chart` SHALL требовать `chart_config`; `table` MAY иметь config для переключения вида. Config SHALL иметь ровно `type`, `x`, `y`, `series`, `stacked`: `type=bar|line`, `x/y` — имена колонок, `series` — имя либо null, `stacked` — boolean (true только с series). Ссылки SHALL указывать на visible nonsensitive scalar columns; `y` SHALL быть numeric; `x/series` SHALL быть text/varchar/uuid/boolean, numeric или date/timestamp/timestamptz. Unknown fields, callbacks, HTML и произвольные ECharts options SHALL отклоняться. `format` SHALL быть null либо закрытым object: `plain`, `text`, `number`, `percent`, `date`, `datetime`, `boolean`; только number/percent имеют обязательный strict integer `decimals=0..6`. Совместимость типов — `docs/API.md` Presentation.

### Scenario: R1-A07 — REF-1 config сохраняется и переносится в revision
- **GIVEN** preview захватил `month:date`, `sales_amount:numeric`, `category_name:varchar`, все visible с sensitivity none
- **WHEN** сохраняют canonical REF-1 bar config из `docs/ACCEPTANCE.md`, затем seal и Git round-trip; отдельно проверяют line и series null
- **THEN** PUT HTTP 200 и seal HTTP 201; chart config и допустимые formats переносятся без изменения; legacy plain/text сохраняют совместимость

### Scenario: R1-A07 — malformed presentation не изменяет draft или revision
- **GIVEN** config с unknown key/type, несуществующей/hidden/sensitive колонкой, nonnumeric y либо несовместимым format
- **WHEN** выполняют PUT; отдельно inject metadata перед seal и импортируют canonical Git JSON
- **THEN** PUT HTTP 400 invalid_request и draft не изменён; seal HTTP 422 sql_rejected с seal.invalid_presentation без revision; CLI import завершается ненулевым кодом без новых report/draft/revision

## Requirement: draft save с optimistic version, проигравший не пишет
`PUT` draft SHALL требовать expected `version`. Два PUT с одной version SHALL давать ровно один HTTP 200; второй SHALL давать HTTP 409 и `error_class=conflict` без изменения body (`docs/DATA_MODEL.md` draft; `docs/API.md` Authoring).

### Scenario: SEC-S4A-02 — второй PUT той же version даёт 409
- **GIVEN** два editors прочитали одну `version`
- **WHEN** выполняют два PUT с одинаковой expected version
- **THEN** один HTTP 200, второй HTTP 409 и `error_class=conflict`; проигравшее body ничего не меняет; `report_draft.version` увеличена только победителем

### Scenario: SEC-S7-05 — stale form в UI не перезаписывает чужой draft
- **GIVEN** второй editor сохранил новую version
- **WHEN** первый сохраняет stale form и затем reload
- **THEN** HTTP 409 и `error_class=conflict`; UI показывает чужие изменения (`draft.conflict`) и не перезаписывает их; `report_draft.sql_text` равен версии второго editor

## Requirement: pii и secret не становятся link trigger или mapping source
Колонка с `sensitivity=pii|secret` или `visible=false` SHALL NOT быть `is_link_trigger` или source в `LinkSpec.mapping`. PUT SHALL давать HTTP 400 и `error_class=invalid_request`; seal injected draft SHALL NOT создавать revision (`docs/SECURITY.md` SI-08; `docs/DATA_MODEL.md` CHECK).

### Scenario: SEC-S4A-03 / SI-08 — sensitive column не сохраняется как trigger
- **GIVEN** table-driven source column: `sensitivity=pii`, `secret` либо `visible=false`
- **WHEN** используют колонку как trigger или source mapping и сохраняют; отдельно повторяют validation на seal
- **THEN** HTTP 400 и `error_class=invalid_request`; draft/link/revision не изменены; положительный контроль `visible=true`/`sensitivity=none` проходит HTTP 200

## Requirement: save и preview требуют can_edit и can_use
Save и preview SHALL требовать role author/admin, `can_edit` и connection `can_use`. Снятие только одного права SHALL давать HTTP 403 и `error_class=denied` без обращения к target (`docs/ACCEPTANCE.md` UX-8; `docs/API.md` Authoring; `docs/SECURITY.md` SI-02).

### Scenario: SEC-S4A-04 — без can_edit или can_use save/preview 403
- **GIVEN** table-driven отсутствие `can_edit` или connection `can_use`; валидные role и CSRF
- **WHEN** выполняют save и preview
- **THEN** оба controls дают HTTP 200; каждый negative даёт HTTP 403 и `error_class=denied`; target на negative не вызывается

## Requirement: author публикует эталоны без правки web/
Автор SHALL создавать и публиковать отчёт через `/authoring` без изменения файлов `web/` и без деплоя. Новый отчёт SHALL открываться тем же `/r/$slug`. Seal без `sort_contract` SHALL не создавать revision (`docs/ACCEPTANCE.md` UX-1, UI-9; `docs/SCREENS.md` Author editor).

### Scenario: UX-1 — три эталона через UI, diff web/ пуст
- **GIVEN** роль `acc_author`; дерево `web/` зафиксировано хешем относительно HEAD слайса
- **WHEN** в `/authoring` создают `REF-3`, `REF-2`, `REF-1` по `docs/ACCEPTANCE.md` §4 без `revision_link`, делают preview, seal и publish; `acc_viewer` открывает каталог и `/r/sales_by_month_category`
- **THEN** ни один файл под `web/` не изменён; viewer видит три title; `/r/sales_by_month_category` рендерит грид колонок §4.1, не 404 и не заглушку; seal без `sort_contract` даёт HTTP 422 и `error_class=sql_rejected` и не создаёт `report_revision`

## Requirement: preview соблюдает disclosure даже для author без can_view_pii
Author preview SHALL маскировать `secret` всегда и `pii` при отсутствии `can_view_pii`. Raw sentinel SHALL NOT попадать в editor state и logs (`docs/SECURITY.md` SI-06; `docs/EXEC_PIPELINE.md` §5).

### Scenario: SEC-S7-01 — preview маскирует pii и secret без can_view_pii
- **GIVEN** author имеет `can_edit`/`can_use`, но не `can_view_pii`; draft с PII/secret sentinels
- **WHEN** выполняют preview draft
- **THEN** HTTP 200; обе sensitive cells masked (`***`, `masked=true`); raw отсутствует в editor state и logs; `run.kind=preview`

## Requirement: seal и publish в UI не ослабляют server refusal
Seal без total sort SHALL отклоняться. Publish без `can_publish` SHALL давать HTTP 403 и `error_class=denied`. ACL editor без `can_manage_acl` SHALL не раскрывать и не менять ACL (`docs/API.md` Authoring; `docs/SCREENS.md` §4).

### Scenario: SEC-S7-02 — seal без sort_contract или с sensitive trigger
- **GIVEN** draft не имеет total sort либо пытается sensitive link trigger
- **WHEN** вызывают seal через UI
- **THEN** HTTP 422 и `error_class=sql_rejected` для sort/seal validation либо prior PUT HTTP 400 и `error_class=invalid_request` для trigger; UI не ослабляет metadata; `report_revision` не создана

### Scenario: SEC-S7-03 — publish без can_publish даёт 403
- **GIVEN** editor имеет `can_edit`, не `can_publish`; валидный CSRF
- **WHEN** нажимают publish
- **THEN** HTTP 403 и `error_class=denied`; UI не скрывает server refusal (`run.denied`); `publication_event` не создан

### Scenario: SEC-S7-04 — ACL editor без can_manage_acl недоступен
- **GIVEN** editor не имеет `can_manage_acl`
- **WHEN** открывают и сохраняют ACL editor прямым URL и API
- **THEN** GET/PUT дают HTTP 403 и `error_class=denied`; ACL не раскрыт и не изменён; UI `/authoring/$slug?tab=acl` показывает denied, не форму
