# Capability: report-screen

## Requirement: грид — Infinite Row Model без выгрузки всего набора
Экран `/r/$slug` SHALL использовать AG Grid Community Infinite Row Model: unknown row count, reset при сортировке, abort устаревших запросов, terminal `row_cap`. Клиенту в каждом ответе SHALL сериализоваться не больше `row_cap` строк. Enterprise / Server-Side Row Model SHALL NOT использоваться (`docs/ACCEPTANCE.md` UI-1, UX-5; `docs/EXEC_PIPELINE.md` §§7–8; `docs/SCREENS.md` §5).

### Scenario: UI-1 — unknown count, sort reset, abort, truncated
- **GIVEN** `acc_viewer`, `order_lines_100k`, пустой `order_id`
- **WHEN** открывают грид, сортируют по `line_amount`, наблюдают сеть; при `row_cap` меньшем набора смотрят UI
- **THEN** грид не показывает total count как точное число; новые запросы идут с `offset=0`, старые abort; UI сообщает truncated, не бесконечный spinner; запросов с `offset >= row_cap` нет

### Scenario: UX-5 — 101285 строк не уезжают в браузер
- **GIVEN** носитель `order_lines_100k` (101285 потенциальных строк), дефолтный view-бюджет
- **WHEN** `acc_viewer` запускает view и перехватывает NDJSON/CSV тела первого и последующих блоков
- **THEN** ни один ответ не содержит больше `row_cap` строк; браузер не получает весь набор; `run.completeness=truncated` при исчерпании `row_cap`

### Scenario: S6a — short pages fill one grid block without gaps
- **GIVEN** real NDJSON pages end with `page_size` or `byte_cap` and positive progress
- **WHEN** the datasource fills an Infinite Row Model block
- **THEN** subsequent POST offsets advance by `stats.row_count`; only a complete block or terminal result reaches the grid; `row_cap` and cell-only truncation terminate without another request

## Requirement: params, sort и offset живут в canonical URL
Открытие ссылки в новой вкладке SHALL давать семантически тот же экран. Codec SHALL быть canonical JSON/base64url, включая `nulls` (`docs/ACCEPTANCE.md` UI-2; `docs/SCREENS.md` §1.1; `docs/EVIDENCE.md` S1b5-2).

### Scenario: UI-2 — новая вкладка восстанавливает форму, sort и offset
- **GIVEN** `acc_viewer` на `REF-1` задал даты, сортировку и прокрутил блок
- **WHEN** копируют URL и открывают новую вкладку той же сессии
- **THEN** видимые параметры формы, порядок строк и первый ключ грида совпадают; полной перезагрузки SPA нет; URL содержит `params`/`sort`/`offset`

### Scenario: S6a — production codec preserves nulls and path and rejects invalid state
- **GIVEN** canonical JSON/base64url params, sort with explicit nulls and up to five typed path frames
- **WHEN** a new tab decodes the URL or receives malformed, oversized or unknown state
- **THEN** valid state round-trips without loss; invalid state shows `route.invalid_search` and does not call execution; revision parameter names and sensitivity are checked before run

## Requirement: форма и грид навигируются с клавиатуры
Tab SHALL доходить до полей параметров и кнопки запуска; стрелки SHALL двигать фокус ячейки; ловушки фокуса SHALL NOT быть (`docs/ACCEPTANCE.md` UI-5; `docs/SCREENS.md` Report).

### Scenario: UI-5 — Tab и стрелки без мыши на REF-1
- **GIVEN** `acc_viewer`, `REF-1` API-фикстура
- **WHEN** идут Tab до `from_date`/`to_date` и кнопки запуска, затем стрелки в гриде
- **THEN** порядок фокуса осмысленный; ячейка фокуса перемещается; ловушки фокуса нет; Enter на ячейке без link MAY не менять маршрут

## Requirement: timeout, empty, invalid_parameter и denied различимы
Четыре исхода v1 SHALL не маскироваться друг под друга. Семь UI-состояний S6b SHALL иметь свой `error_class`/`completeness` и `message_key` (`docs/ACCEPTANCE.md` UX-7, UI-6; `docs/SCREENS.md` §2).

### Scenario: UX-7 — четыре исхода попарно различны
- **GIVEN** `/r/$slug` эталона; фикстуры empty, timeout, неверного параметра и ACL/draft denial
- **WHEN** `acc_viewer` воспроизводит четыре исхода S6a
- **THEN** empty: `run.completeness=complete_empty` и `run.empty`, не error; timeout: `error_class=timeout` и `run.timeout`; invalid parameter: HTTP 400, `error_class=invalid_parameter` и имя в `details.name`; denied: HTTP 403, `error_class=denied` и `run.denied`, не пустой грид

### Scenario: UI-6 — семь честных состояний, включая drift и queue
- **GIVEN** фикстуры семи состояний S6b (`docs/ACCEPTANCE.md` UI-6 таблица)
- **WHEN** гоняют по одному Playwright-тесту на состояние
- **THEN** семь UI различны; drift даёт `error_class=schema_drift`; очередь — `error_class=queue_timeout`; классы не маскируются под empty

## Requirement: первая страница укладывается в M-FIRST
Клиентский и серверный p95 первой страницы SHALL независимо удовлетворять таблице `docs/ACCEPTANCE.md` §7.6. На ×1M дополнительно SHALL держаться независимость масштаба.

### Scenario: UI-7 / M-FIRST — p95 Windows ≤ 1000/300 мс на ×100k
- **GIVEN** сессия `acc_viewer` установлена до замера; носитель `order_lines_100k`; 3 warm-up отбрасываются
- **WHEN** делают 20 прогонов: `page.goto` URL отчёта → первая ячейка данных; читают `run.duration_ms` первого `kind=view` с `offset=0`
- **THEN** клиентский p95 ≤ 1000 мс и серверный p95 ≤ 300 мс на Windows §6.1 (iMac: 2000/600); nearest-rank индекс 19; вариативность регресса ±15 % только same-machine same-volume

### Scenario: UI-7 / S13 — M-FIRST ×1M и независимость масштаба
- **GIVEN** носители `order_lines_100k` и `order_lines_1m` (1 002 075 потенциальных строк, `order_id` пустой) на одной машине; сессия `acc_viewer` установлена до замера; по 3 warm-up на объём
- **WHEN** в одном прогоне делают по 20 замеров ×100k и ×1M той же процедурой
- **THEN** оба объёма укладываются в пороги машины §7.6; `p95_server(×1M) ≤ max(2 × p95_server(×100k), p95_server(×100k) + 50 мс)`; клиентский и серверный p95 ×100k отличаются от записи S6b той же машины не больше чем на 15 %; результат записан в `docs/PERF.md`

## Requirement: один metadata-driven экран /r/$slug
Новый отчёт SHALL NOT требовать правки frontend. В `web/` SHALL NOT быть маршрута/компонента, чьё имя совпадает со slug эталона (`docs/ACCEPTANCE.md` UI-9, UX-1).

### Scenario: UI-9 — третий отчёт тем же экраном, без per-report страницы
- **GIVEN** API-фикстура без связей открывается `/r/$slug`; в S7a автор создаёт канон через UI
- **WHEN** открывают три эталона и просматривают дерево `web/`
- **THEN** все рендерит `/r/$slug`; в `web/` нет компонента/маршрута со slug эталона; не 404 и не заглушка на S6a

## Requirement: disclosure в DOM и запрет PII в URL
Grid/chart SHALL показывать только `***` для secret и для pii без `can_view_pii`. Raw sentinel SHALL NOT входить в URL, history, breadcrumb и link params. После снятия `can_view` UI SHALL очищать stale rows (`docs/SECURITY.md` SI-06, SI-08; `docs/SCREENS.md` Report).

### Scenario: SEC-S6-01 — DOM и network без raw PII/secret
- **GIVEN** report возвращает PII/secret sentinels; viewer без PII right
- **WHEN** открывают grid/chart и inspect DOM, query cache, network records
- **THEN** run HTTP 200; только `***`, `masked=true`; raw sentinel отсутствует

### Scenario: SEC-S6-02 — sentinel отсутствует в URL после drill Back
- **GIVEN** source row содержит sensitive sentinel и безопасный link
- **WHEN** переходят по link, Back, reload/share URL и открывают новую вкладку
- **THEN** run/drill HTTP 200; sentinel отсутствует в URL, history, breadcrumb, link params и request logs

### Scenario: SEC-S6-03 — снятие can_view очищает stale rows
- **GIVEN** cached successful block, затем у user снят `can_view`
- **WHEN** reload/sort и пытаются открыть report
- **THEN** HTTP 403 и `error_class=denied`; UI очищает stale rows и показывает denied state без data flash

## Requirement: права проверяются на сервере, скрытие кнопки не control
Запрос без права SHALL отвергаться backend независимо от клиента. 403 CSRF SHALL NOT засчитываться как 403 ACL (`docs/ACCEPTANCE.md` UX-8, §5.5).

### Scenario: UX-8 — UI-скрытие не пропускает POST run без can_view
- **GIVEN** `acc_viewer` без `can_view` на draft-only slug; control после publish с тем же `RunRequest`
- **WHEN** вызывают `POST .../run` с валидными session и CSRF, минуя UI
- **THEN** HTTP 403 и `error_class=denied`; target не вызван; после publish control даёт HTTP 200; CSRF-негатив отдельно даёт `error_class=csrf` и не засчитывается как ACL
