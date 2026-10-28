# Capability: ui-shell

## Requirement: темы light, dark и system на оболочке
Shell SHALL поддерживать три режима shadcn tokens: `light`, `dark`, `system`. Скриншоты обеих явных тем SHALL существовать в `docs/img/` (`docs/ACCEPTANCE.md` UI-3; `docs/SCREENS.md` §1; `plan.md` S5a).

### Scenario: UI-3 — переключение light/dark/system на shell
- **GIVEN** `acc_viewer` прошёл login на оболочку
- **WHEN** переключают light, dark и system и снимают скриншоты явных тем
- **THEN** UI URL/state темы применяется без полной перезагрузки SPA; скриншоты light и dark лежат в `docs/img/`; контраст текста не ниже порога UI-8

## Requirement: командная палитра Ctrl+K открывает отчёт с клавиатуры
Палитра SHALL открываться chord `Ctrl+K` (не замена `Meta+K`) и переходить на маршрут отчёта по title. Viewer SHALL NOT видеть unpublished (`docs/ACCEPTANCE.md` UI-4, UX-2; `docs/SCREENS.md` Catalog).

### Scenario: UI-4 — Ctrl+K открывает отчёт по title
- **GIVEN** login principal, которому каталог что-то показывает (`acc_author` видит свой draft API либо viewer видит published)
- **WHEN** шлют `Control+K` в page, вводят title и Enter
- **THEN** UI переходит на маршрут отчёта без мыши; в S5b содержимое MAY быть заглушкой; в S6a title канона `REF-1` даёт URL `/r/sales_by_month_category` и грид, не заглушку; unpublished не предлагается viewer

## Requirement: production CSP без inline и HSTS на всех страницах
Production responses SHALL задавать CSP без inline execution и HSTS. Security headers SHALL NOT ослабляться для admin/author pages. Cookie flags SHALL оставаться exact (`docs/SECURITY.md` SI-13, SI-19; `docs/ACCEPTANCE.md` UI-8).

API data responses SHALL задавать `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'` и `X-Content-Type-Options: nosniff`, включая ошибки и streaming. При настроенном HTTPS `SQLPLUS_PUBLIC_ORIGIN` API SHALL задавать `Strict-Transport-Security: max-age=31536000`; HTTP или отсутствующий origin SHALL NOT включать HSTS. Недоверенные `Forwarded`/`X-Forwarded-Proto` SHALL NOT выбирать профиль. Это не заменяет CSP отдельно обслуживаемого HTML frontend.

### Scenario: S12 API — профиль на успешных ответах, ошибках и потоке
- **GIVEN** HTTP, HTTPS или отсутствующий public origin
- **WHEN** клиент получает health, 404, 500 или NDJSON с подставленным proxy header
- **THEN** CSP/nosniff присутствуют; HSTS определяется только public origin; тело потока сохранено

### Scenario: SEC-S6-04 / SI-19 — CSP блокирует inline, HSTS есть, cookie exact
- **GIVEN** production header profile и страницы viewer/author/admin
- **WHEN** загружают shell/report, пытаются inline script/style и inspect headers/cookie
- **THEN** page HTTP 200; CSP не допускает inline; HSTS присутствует; cookie flags exact; payload не выполняется

## Requirement: production-раздача HTML shell процессом `sqlplus serve`
При заданном `SQLPLUS_WEB_ROOT` (`api/README.md`) `sqlplus serve` SHALL отвечать на пути вне `/api` и `/health` из снимка сборки `web/dist`, сделанного при старте: файл сборки — по точному пути с явным media type; отсутствующий файл под `/assets/` и любой метод, кроме GET и HEAD, — 404; любой иной путь — `index.html`, и неизвестный маршрут, в том числе slug с точкой, показывает клиентский роутер. Путь запроса SHALL NOT доходить до файловой системы; скрытые файлы и ссылки за пределы сборки SHALL NOT отдаваться. Ответы shell SHALL нести профиль `preview.headers` файла `web/vite.config.ts`: CSP без inline execution, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`; HSTS `max-age=31536000` — по правилу API, только при HTTPS `SQLPLUS_PUBLIC_ORIGIN`. `index.html` SHALL отдаваться с `Cache-Control: no-store`, файлы `assets/` — `public, max-age=31536000, immutable`. Пути `/api` и `/health` SHALL оставаться ответами API с его профилем.

### Scenario: shell, файлы сборки и границы раздачи
- **GIVEN** сборка с `index.html`, файлами `assets/`, файлом `.md`, скрытыми файлами и ссылкой за пределы сборки; HTTP, HTTPS или отсутствующий public origin
- **WHEN** запрашивают клиентские маршруты, `/apiary` и slug с точкой, файлы `assets/`, `.md`, скрытые файлы, traversal с `..` и обратным слешем, ссылку, путь в другом регистре — вне `assets/` и под ним, методы POST, PUT, PATCH, DELETE и OPTIONS, HEAD, `/api`, `/api/v1/…`, `/health` и `/health/live`; отдельно удаляют сборку после старта
- **THEN** вне `assets/` каждый путь, кроме файла сборки, — HTTP 200 `index.html` с профилем shell и `no-store`, содержимое `.md`, скрытого файла и файла за пределами сборки не отдаётся; файлы `assets/` — HTTP 200 с явным типом и `immutable`; прочее под `assets/` и методы, кроме GET и HEAD, — HTTP 404 `text/plain` с профилем shell; HEAD — заголовки GET без тела; `/api…` и `/health…` — JSON API с CSP API; HSTS только при HTTPS origin; удалённая сборка отдаётся из памяти

### Scenario: браузерные тесты на production-раздаче
- **GIVEN** API fixture с `SQLPLUS_WEB_ROOT=web/dist` и `SQLPLUS_WEB_URL=http://localhost:8765` — сам процесс API, без Vite preview
- **WHEN** выполняют `foundation.spec.ts`, `catalog.spec.ts`, `csrf-fetch-site.spec.ts`, `report-export.spec.ts`, `report-stream.spec.ts` и `admin-users.spec.ts`
- **THEN** все проходят: inline script и style не выполняются, страницы viewer, author и admin — HTTP 200 с одним CSP, slug с точкой показывает страницу «Страница не найдена»; HSTS нет, потому что origin fixture — HTTP

## Requirement: S12-WEB-01 — ответы API не кэшируются и не читаются чужим origin
Каждый response API SHALL нести `Cache-Control: no-store`: JSON, потоки NDJSON и CSV, конверты ошибок до и после session guard, health. Ни один response SHALL NOT нести заголовков `Access-Control-*`, какой бы `Origin` ни назвал запрос; preflight `OPTIONS` SHALL обрабатываться как неизвестный маршрут: HTTP 404 `not_found` без `Allow` (`docs/API.md` §Конвенции; `docs/SECURITY.md` SI-19, §10 S12-WEB-01).

### Scenario: S12-WEB-01 — no-store на каждом классе ответа
- **GIVEN** viewer с правом export на published report и admin
- **WHEN** запрашивают me без session, неверный и верный login viewer, me, csrf, каталог, report, run, его status, export, run без CSRF, неизвестный report, admin-список от имени viewer, preflight, login admin, шесть admin- и author-списков, `/health/live` и `/health/ready`; отдельно без database — health, 404, 500 и NDJSON
- **THEN** успешные запросы — HTTP 200 (run — NDJSON, export — CSV); me без session и неверный login — 401; run без CSRF — 403 `csrf`; admin-список от имени viewer — 403 `denied`; неизвестный report от имени viewer — 403 `denied`, как закрытый (`docs/specs/catalog.md`); preflight — 404; у каждого response `Cache-Control: no-store`

### Scenario: S12-WEB-01 — чужой Origin не получает разрешения
- **GIVEN** каждый запрос предыдущего scenario с `Origin: https://evil.example`; preflight с `Access-Control-Request-Method: POST` и `Access-Control-Request-Headers: content-type, x-csrf-token`
- **WHEN** читают заголовки ответов
- **THEN** ни у одного нет `Access-Control-*`; preflight — HTTP 404 `not_found` без `Allow`

## Requirement: оболочка проходит WCAG 2.2 A/AA на login, shell и каталоге
Login, shell и каталог SHALL не иметь axe violations с тегами wcag2a/aa, wcag21a/aa, wcag22a/aa независимо от impact. `incomplete` с этими тегами SHALL разбираться явно (`docs/ACCEPTANCE.md` UI-8; `plan.md` S5a/S6b).

### Scenario: UI-8 — axe A/AA ноль violations на login/shell/catalog
- **GIVEN** отрисованы login, shell и каталог (не скелетон); обе явные темы
- **WHEN** гоняют axe-core с тегами `wcag2a`,`wcag2aa`,`wcag21a`,`wcag21aa`,`wcag22a`,`wcag22aa`
- **THEN** `violations[]` с пересечением тегов пуст независимо от `impact`; каждый `incomplete` с этими тегами разобран; «0 critical» само по себе не считается pass
