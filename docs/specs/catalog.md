# Capability: catalog

## Requirement: Unicode search и порядок независимы от локали платформы
База assist и тестовые базы SHALL использовать PostgreSQL 16 ICU `und`
(`LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE template0`).
Каталог и `Ctrl+K` SHALL искать case-insensitive по slug, title и description
для латиницы и кириллицы на каждой платформе. Порядок SHALL определяться
ICU Unicode collation по `lower(folder), lower(title), id`; signed cursor
SHALL продолжать тот же порядок без пропусков и дублей.

### Scenario: LOC1 — кириллица в search и Unicode порядке
- **GIVEN** доступны reports в одной папке с titles «операции», «Продажи по месяцам», «сводки», «Январь»
- **WHEN** пользователь ищет «продажи» и «ПРОДАЖИ» в каталоге или палитре, затем проходит каталог с cursor
- **THEN** оба search находят «Продажи по месяцам»; порядок страниц — «операции» < «Продажи по месяцам» < «сводки» < «Январь» без дублей и пропусков; target connection не открывается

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

## Requirement: viewer не отличает неизвестный slug от закрытого report
`GET /api/v1/reports/{slug}` SHALL отвечать viewer одним и тем же HTTP 403 `denied` на неизвестный slug, unpublished report и published report без `can_view`, как run (`docs/specs/execution.md`). Author и admin SHALL получать на неизвестный slug HTTP 404 `not_found`: занятый slug author узнаёт и по `409 conflict` create, admin видит весь каталог (`docs/API.md` Catalog; `docs/SECURITY.md` SEC-S4A-05; ревью 2026-10-24, находка 7).

### Scenario: SEC-S4A-05 — slug не раскрывается viewer
- **GIVEN** report owner, второй author без прав, viewer без `can_view`; report сначала unpublished, затем published
- **WHEN** второй author и viewer запрашивают report и неизвестный slug; viewer — ещё и published report без `can_view`
- **THEN** viewer на все три получает HTTP 403 `denied` с одинаковым конвертом, кроме `trace_id`; второй author — 403 `denied` на report и 404 `not_found` на неизвестный slug

## Requirement: каталог сохраняет фильтры и пагинацию в URL
Каталог SHALL использовать ACL-filtered `GET /api/v1/reports` для folder/status/search и opaque cursor. Search SHALL обновляться с debounce; изменение любого filter SHALL удалять cursor. «Показать ещё» SHALL дополнять список без дублей. Папки SHALL собираться из всех страниц доступного каталога, включая папки за пределами первой страницы; target connection SHALL NOT открываться (`docs/SCREENS.md` §4; `plan.md` S5b).

### Scenario: S5b — filters, reload, Back и следующая страница
- **GIVEN** доступных reports больше одной страницы, есть published/draft/retired и папка за пределами первой страницы
- **WHEN** выбирают folder/status, ищут по title/slug/description, загружают следующую страницу и меняют filter; затем выполняют reload и Back
- **THEN** URL отражает filters/cursor, следующая страница добавляет rows, filter удаляет cursor, reload/Back восстанавливают filters; viewer не видит draft/retired, author с can_edit видит их

### Scenario: S5b — продолжение пагинации после reload с cursor
- **GIVEN** URL содержит cursor, после reload в cache есть только запрошенная страница
- **WHEN** дважды нажимают «Показать ещё», затем возвращаются Back
- **THEN** каждая загрузка сохраняет предыдущие видимые rows без дублей; Back убирает последнюю добавленную страницу

## Requirement: каталог показывает честные состояния и работает на узком экране
Catalog SHALL различать `catalog.empty` и `catalog.no_matches`, отображать `catalog.schema_drift` у соответствующего report и давать accessible error с ручным retry. Narrow layout SHALL использовать folder select и прокрутку таблицы без переполнения страницы; report links SHALL открываться Enter (`docs/SCREENS.md` §4).

### Scenario: S5b — empty, no matches, invalid cursor и mobile drift
- **GIVEN** principal без reports либо published report со schema_drift и narrow viewport
- **WHEN** открывают каталог, применяют search, передают invalid cursor и выбирают folder
- **THEN** empty/no_matches имеют разные message keys; invalid cursor даёт focused alert и retry/reset; drift остаётся видимым, страница не переполняется; Enter на report link открывает маршрут отчёта
