# Capability: catalog

## Requirement: viewer видит только published в каталоге и палитре
Каталог и `Ctrl+K` SHALL отдавать viewer только published reports. Draft, retired и чужой unpublished SHALL NOT появляться в `Page<ReportCard>` и в палитре. Direct draft metadata без `can_edit` SHALL давать HTTP 403 и `error_class=denied` (`docs/ACCEPTANCE.md` UX-2; `docs/API.md` Catalog; `docs/SCREENS.md` §1).

### Scenario: UX-2 — viewer не видит draft в каталоге и Ctrl+K
- **GIVEN** draft `ux2_hidden` создан API без publish; `acc_author` его видит
- **WHEN** `acc_viewer` открывает каталог `/` и палитру `Ctrl+K` с title draft
- **THEN** HTTP 200 каталога не содержит `ux2_hidden`; поиск и палитра не предлагают slug; UI не показывает draft card; `acc_author` видит тот же draft в каталоге

### Scenario: SEC-S4A-01 — direct draft endpoint 403 для viewer
- **GIVEN** viewer имеет ACL только к published report; рядом unpublished draft
- **WHEN** открывают catalog list и прямой draft endpoint
- **THEN** catalog даёт HTTP 200 без draft item; direct draft даёт HTTP 403 и `error_class=denied`; SQL/metadata draft не раскрыты
