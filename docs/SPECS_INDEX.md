# Durable specs — индекс capability

Каталог `docs/specs/` содержит только capability-файлы в формате OpenSpec
(`# Capability:` / `## Requirement:` / `### Scenario:` с GIVEN/WHEN/THEN).
Индекс и таблица покрытия живут здесь, а не в `docs/specs/README.md`:
каждый `.md` под `docs/specs/` разбирается `specs check` как capability.

Вселенная покрытия (переизвлекается тестом из контрактов, не из этой таблицы):
`docs/ACCEPTANCE.md` UX-1..UX-8 (§9), UI-1..UI-9 (§10), метрики M-* (§7, §8);
`docs/SECURITY.md` SEC-* (§7.1–§7.12) и SI-01..SI-21 (§4). REF-1..REF-3 —
фикстуры внутри сценариев; ADR-C2/ADR-C5 закрыты S1c и вне вселенной.

## Capability и слайсы Phase 1–3

Слайсы, чья MyFlow-задача `kind: code` SHALL нести файл в `spec_refs`.

| Capability | Файл | Слайсы (`spec_refs`) |
|---|---|---|
| auth | docs/specs/auth.md | S2b, S10, S12 |
| connections | docs/specs/connections.md | S2c, S10, S12 |
| sql-validation | docs/specs/sql-validation.md | S3a, S12 |
| execution | docs/specs/execution.md | S3b, S12, S13, S14a |
| catalog | docs/specs/catalog.md | S4a, S5b |
| authoring | docs/specs/authoring.md | S4a, S7a, S7b, ACL1 |
| publication | docs/specs/publication.md | S4b, S7b, ACL1 |
| drill | docs/specs/drill.md | S7b, S8, S12 |
| export | docs/specs/export.md | S9, S12, S13 |
| admin | docs/specs/admin.md | S10, S12, S14b |
| extensions | docs/specs/extensions.md | S10, X1 |
| ui-shell | docs/specs/ui-shell.md | S5a, S5b, S6b, S12, S14a |
| report-screen | docs/specs/report-screen.md | S6a, S6b, S13, S15 |
| operations | docs/specs/operations.md | S2a, S13, S14a, S14b, S15 |

## Покрытие вселенной ACCEPTANCE и SECURITY

Одна строка на ID вселенной. ID буквально входит в заголовок или тело
блока Scenario указанного файла.

| ID | Файл | Сценарий |
|---|---|---|
| UX-1 | docs/specs/authoring.md | UX-1 — три эталона через UI, diff web/ пуст |
| UX-2 | docs/specs/catalog.md | UX-2 — viewer не видит draft в каталоге и Ctrl+K |
| UX-3 | docs/specs/drill.md | UX-3 — канон REF-1 → REF-2 → REF-3, чужой target не исполняется |
| UX-4 | docs/specs/drill.md | UX-4 — Back×2 восстанавливает REF-1 из URL |
| UX-5 | docs/specs/report-screen.md | UX-5 — 101285 строк не уезжают в браузер |
| UX-6 | docs/specs/export.md | UX-6 — CSV той же ревизии, 200000 строк truncated |
| UX-7 | docs/specs/report-screen.md | UX-7 — четыре исхода попарно различны |
| UX-8 | docs/specs/report-screen.md | UX-8 — UI-скрытие не пропускает POST run без can_view |
| UI-1 | docs/specs/report-screen.md | UI-1 — unknown count, sort reset, abort, truncated |
| UI-2 | docs/specs/report-screen.md | UI-2 — новая вкладка восстанавливает форму, sort и offset |
| UI-3 | docs/specs/ui-shell.md | UI-3 — переключение light/dark/system на shell |
| UI-4 | docs/specs/ui-shell.md | UI-4 — Ctrl+K открывает отчёт по title |
| UI-5 | docs/specs/report-screen.md | UI-5 — Tab и стрелки без мыши на REF-1 |
| UI-6 | docs/specs/report-screen.md | UI-6 — семь честных состояний, включая drift и queue |
| UI-7 | docs/specs/report-screen.md | UI-7 / M-FIRST — p95 Windows ≤ 1000/300 мс на ×100k |
| UI-8 | docs/specs/ui-shell.md | UI-8 — axe A/AA ноль violations на login/shell/catalog |
| UI-9 | docs/specs/report-screen.md | UI-9 — третий отчёт тем же экраном, без per-report страницы |
| M-CANCEL | docs/specs/execution.md | SEC-S3B-08 / M-CANCEL — disconnect даёт cancelled за 5 с |
| M-FIRST | docs/specs/report-screen.md | UI-7 / M-FIRST — p95 Windows ≤ 1000/300 мс на ×100k |
| M-INSTALL | docs/specs/operations.md | M-INSTALL — ready 200 и UI login за ≤ 30 минут |
| M-MEM-EXPORT | docs/specs/export.md | M-MEM-EXPORT — peak RSS ≤ baseline + 100 MiB |
| M-MEM-VIEW | docs/specs/execution.md | SEC-S3B-05 / SI-07 / M-MEM-VIEW — raise budget 400, caps truncated, RSS в пороге |
| M-POOL | docs/specs/execution.md | M-POOL — десять timeout на C, control через C за 10 с |
| M-SHUTDOWN | docs/specs/operations.md | M-SHUTDOWN — SIGTERM drain 30 с, exit ≤ 35 с |
| SI-01 | docs/specs/connections.md | SEC-S2C-07 / SI-01 / SI-21 — canary зоны A не открывает зону B |
| SI-02 | docs/specs/connections.md | SEC-S2C-01 / SI-02 — save и preview без can_use не открывают target |
| SI-03 | docs/specs/connections.md | SEC-S2C-03 / SI-03 — northwind_ro без superuser, TEMP и createdb |
| SI-04 | docs/specs/sql-validation.md | SEC-S3A-01 / SI-04 — DML CTE отклоняется до target |
| SI-05 | docs/specs/execution.md | SEC-S3B-03 / SI-05 — statement/overall timeout даёт timeout |
| SI-06 | docs/specs/execution.md | SEC-S3B-06 / SI-06 — disclosure одинакова для view/preview/drill/export |
| SI-07 | docs/specs/execution.md | SEC-S3B-05 / SI-07 / M-MEM-VIEW — raise budget 400, caps truncated, RSS в пороге |
| SI-08 | docs/specs/authoring.md | SEC-S4A-03 / SI-08 — sensitive column не сохраняется как trigger |
| SI-09 | docs/specs/auth.md | SEC-S2B-02 / SI-09 — lockout после пяти неверных паролей |
| SI-10 | docs/specs/auth.md | SEC-S2B-01 / SI-10 — login не принимает attacker-fixed cookie |
| SI-11 | docs/specs/auth.md | SEC-S2B-03 / SI-11 — idle и absolute expiry не реактивируются |
| SI-12 | docs/specs/auth.md | SEC-S2B-06 / SI-12 — POST без CSRF-токена не доходит до ACL |
| SI-13 | docs/specs/auth.md | SEC-S2B-07 / SI-13 — sentinels не попадают в тело и логи |
| SI-14 | docs/specs/connections.md | SEC-S2C-05 / SI-14 — CRUD не раскрывает secret в ответах и логах |
| SI-15 | docs/specs/connections.md | SEC-S2C-06 / SI-15 — bad tag откатывает rotate, valid меняет version |
| SI-16 | docs/specs/auth.md | SEC-S2B-08 / SI-16 — HTTP bootstrap даёт 404 |
| SI-17 | docs/specs/execution.md | SEC-S3B-07 / SI-17 — sentinel параметра не попадает в лог и run row |
| SI-18 | docs/specs/execution.md | SEC-S3B-01 / SI-18 — assist down не трогает target |
| SI-19 | docs/specs/admin.md | SEC-S10-06 / SI-19 — violating fixture nonzero, clean SBOM |
| SI-20 | docs/specs/extensions.md | SEC-S10-05 / SI-20 — ext 503, catalog и ready 200 |
| SI-21 | docs/specs/connections.md | SEC-S2C-07 / SI-01 / SI-21 — canary зоны A не открывает зону B |
| SEC-S10-01 | docs/specs/admin.md | SEC-S10-01 — author на admin API и UI получает 403 |
| SEC-S10-02 | docs/specs/admin.md | SEC-S10-02 — чужой trace 404, journal author 403 |
| SEC-S10-03 | docs/specs/admin.md | SEC-S10-03 — purge без CSRF 403, valid не трогает running |
| SEC-S10-04 | docs/specs/admin.md | SEC-S10-04 — admin responses без secret sentinels |
| SEC-S10-05 | docs/specs/extensions.md | SEC-S10-05 / SI-20 — ext 503, catalog и ready 200 |
| SEC-S10-06 | docs/specs/admin.md | SEC-S10-06 / SI-19 — violating fixture nonzero, clean SBOM |
| SEC-S10-07 | docs/specs/admin.md | SEC-S10-07 — новый origin без auth не сохраняется |
| SEC-S2B-01 | docs/specs/auth.md | SEC-S2B-01 / SI-10 — login не принимает attacker-fixed cookie |
| SEC-S2B-02 | docs/specs/auth.md | SEC-S2B-02 / SI-09 — lockout после пяти неверных паролей |
| SEC-S2B-03 | docs/specs/auth.md | SEC-S2B-03 / SI-11 — idle и absolute expiry не реактивируются |
| SEC-S2B-04 | docs/specs/auth.md | SEC-S2B-04 — logout и logout-all отзывают cookie |
| SEC-S2B-05 | docs/specs/auth.md | SEC-S2B-05 — смена пароля, роли и deactivation отзывают sessions |
| SEC-S2B-06 | docs/specs/auth.md | SEC-S2B-06 / SI-12 — POST без CSRF-токена не доходит до ACL |
| SEC-S2B-07 | docs/specs/auth.md | SEC-S2B-07 / SI-13 — sentinels не попадают в тело и логи |
| SEC-S2B-08 | docs/specs/auth.md | SEC-S2B-08 / SI-16 — HTTP bootstrap даёт 404 |
| SEC-S2B-09 | docs/specs/auth.md | SEC-S2B-09 — cross-site навигация не ротирует CSRF |
| SEC-S2C-01 | docs/specs/connections.md | SEC-S2C-01 / SI-02 — save и preview без can_use не открывают target |
| SEC-S2C-02 | docs/specs/connections.md | SEC-S2C-02 — viewer с can_use не проходит role/resource guard |
| SEC-S2C-03 | docs/specs/connections.md | SEC-S2C-03 / SI-03 — northwind_ro без superuser, TEMP и createdb |
| SEC-S2C-04 | docs/specs/connections.md | SEC-S2C-04 — write/TEMP grants дают warning, не silent safe |
| SEC-S2C-05 | docs/specs/connections.md | SEC-S2C-05 / SI-14 — CRUD не раскрывает secret в ответах и логах |
| SEC-S2C-06 | docs/specs/connections.md | SEC-S2C-06 / SI-15 — bad tag откатывает rotate, valid меняет version |
| SEC-S2C-07 | docs/specs/connections.md | SEC-S2C-07 / SI-01 / SI-21 — canary зоны A не открывает зону B |
| SEC-S2C-08 | docs/specs/connections.md | SEC-S2C-08 — restore без верного keyring не расшифровывает |
| SEC-S2C-09 | docs/specs/connections.md | SEC-S2C-09 — функции dblink и postgres_fdw, доступные role, видны в audit |
| SEC-S2C-10 | docs/specs/connections.md | SEC-S2C-10 — `MAINTAIN` PostgreSQL 17+ виден в audit |
| SEC-S3A-01 | docs/specs/sql-validation.md | SEC-S3A-01 / SI-04 — DML CTE отклоняется до target |
| SEC-S3A-02 | docs/specs/sql-validation.md | SEC-S3A-02 — multi-statement, INTO, lock и sort injection |
| SEC-S3A-03 | docs/specs/sql-validation.md | SEC-S3A-03 — fixture control ACCEPT, built-ins rejected, cleanup полный |
| SEC-S3A-04 | docs/specs/sql-validation.md | SEC-S3A-04 — bind в quote/comment не становится statement |
| SEC-S3B-01 | docs/specs/execution.md | SEC-S3B-01 / SI-18 — assist down не трогает target |
| SEC-S3B-02 | docs/specs/execution.md | SEC-S3B-02 — CREATE TABLE после READ ONLY даёт 25006 |
| SEC-S3B-03 | docs/specs/execution.md | SEC-S3B-03 / SI-05 — statement/overall timeout даёт timeout |
| SEC-S3B-04 | docs/specs/execution.md | SEC-S3B-04 — занятые слоты дают queue_timeout без lease |
| SEC-S3B-05 | docs/specs/execution.md | SEC-S3B-05 / SI-07 / M-MEM-VIEW — raise budget 400, caps truncated, RSS в пороге |
| SEC-S3B-06 | docs/specs/execution.md | SEC-S3B-06 / SI-06 — disclosure одинакова для view/preview/drill/export |
| SEC-S3B-07 | docs/specs/execution.md | SEC-S3B-07 / SI-17 — sentinel параметра не попадает в лог и run row |
| SEC-S3B-08 | docs/specs/execution.md | SEC-S3B-08 / M-CANCEL — disconnect даёт cancelled за 5 с |
| SEC-S3B-09 | docs/specs/execution.md | SEC-S3B-09 — reaper и normal completion не перезаписывают друг друга |
| SEC-S4A-01 | docs/specs/catalog.md | SEC-S4A-01 — direct draft endpoint 403 для viewer |
| SEC-S4A-02 | docs/specs/authoring.md | SEC-S4A-02 — второй PUT той же version даёт 409 |
| SEC-S4A-03 | docs/specs/authoring.md | SEC-S4A-03 / SI-08 — sensitive column не сохраняется как trigger |
| SEC-S4A-04 | docs/specs/authoring.md | SEC-S4A-04 — без can_edit или can_use save/preview 403 |
| SEC-S4A-05 | docs/specs/catalog.md | SEC-S4A-05 — slug не раскрывается viewer |
| SEC-S4B-01 | docs/specs/publication.md | SEC-S4B-01 — can_edit без can_publish не публикует |
| SEC-S4B-02 | docs/specs/publication.md | SEC-S4B-02 — table-driven admin не обходит applicable ACL |
| SEC-S4B-03 | docs/specs/publication.md | SEC-S4B-03 — удаление последнего manager даёт 409 |
| SEC-S4B-04 | docs/specs/publication.md | SEC-S4B-04 — несовместимый hash цели не публикуется |
| SEC-S4B-05 | docs/specs/publication.md | SEC-S4B-05 — same body replay, иной body conflict |
| SEC-S4B-06 | docs/specs/publication.md | SEC-S4B-06 — прямой UPDATE sealed row даёт SQLSTATE 55000 |
| SEC-S4B-07 | docs/specs/publication.md | SEC-S4B-07 — link и publish не раскрывают невидимый report |
| SEC-S6-01 | docs/specs/report-screen.md | SEC-S6-01 — DOM и network без raw PII/secret |
| SEC-S6-02 | docs/specs/report-screen.md | SEC-S6-02 — sentinel отсутствует в URL после drill Back |
| SEC-S6-03 | docs/specs/report-screen.md | SEC-S6-03 — снятие can_view очищает stale rows |
| SEC-S6-04 | docs/specs/ui-shell.md | SEC-S6-04 / SI-19 — CSP блокирует inline, HSTS есть, cookie exact |
| SEC-S7-01 | docs/specs/authoring.md | SEC-S7-01 — preview маскирует pii и secret без can_view_pii |
| SEC-S7-02 | docs/specs/authoring.md | SEC-S7-02 — seal без sort_contract или с sensitive trigger |
| SEC-S7-03 | docs/specs/authoring.md | SEC-S7-03 — publish без can_publish даёт 403 |
| SEC-S7-04 | docs/specs/authoring.md | SEC-S7-04 — ACL editor без can_manage_acl недоступен |
| SEC-S7-05 | docs/specs/authoring.md | SEC-S7-05 — stale form в UI не перезаписывает чужой draft |
| SEC-S8-01 | docs/specs/drill.md | SEC-S8-01 — POST drill с чужим link_id даёт 403 |
| SEC-S8-02 | docs/specs/drill.md | SEC-S8-02 — drill без target can_view даёт 403 |
| SEC-S8-03 | docs/specs/drill.md | SEC-S8-03 — stale published или hash не исполняет mapping |
| SEC-S8-04 | docs/specs/drill.md | SEC-S8-04 — mapping pii/secret и dangling отклоняются |
| SEC-S8-05 | docs/specs/drill.md | SEC-S8-05 — extra target_report_id/mapping в DrillRequest 400 |
| SEC-S9-01 | docs/specs/export.md | SEC-S9-01 — без can_export 403 и zero bytes |
| SEC-S9-02 | docs/specs/export.md | SEC-S9-02 — CSV маскирует pii и secret без can_view_pii |
| SEC-S9-03 | docs/specs/export.md | SEC-S9-03 — masked PII проходит byte_cap, raw упирается |
| SEC-S9-04 | docs/specs/export.md | SEC-S9-04 — formula prefix экранируется apostrophe |
| SEC-S9-05 | docs/specs/export.md | SEC-S9-05 — disconnect export даёт cancelled |
| SEC-X1-01 | docs/specs/extensions.md | SEC-X1-01 — viewer ask 403, upstream не вызван |
| SEC-X1-02 | docs/specs/extensions.md | SEC-X1-02 — ask без can_edit не отправляет draft |
| SEC-X1-03 | docs/specs/extensions.md | SEC-X1-03 — stub видит только allowlisted body и headers |
| SEC-X1-04 | docs/specs/extensions.md | SEC-X1-04 — hostile SQL в answer не меняет draft и target |
| SEC-X1-05 | docs/specs/extensions.md | SEC-X1-05 — stub timeout не повреждает core |

## Расхождения контрактов

1. Устаревшая формулировка «произвольный / подмена target → 403» стоит в
   трёх местах: `docs/ACCEPTANCE.md` §2 (сводная строка UX-3: «Drill только
   по `revision_link`; произвольный target → 403»), тот же текст в заголовке
   `docs/ACCEPTANCE.md` §9 UX-3 и `plan.md` S8 DoD («подмена `target` →
   403»). Оперативный контракт — `docs/ACCEPTANCE.md`
   §9 UX-3 шаги 2–3 и `docs/API.md` DrillRequest: чужой `link_id` или снятый
   `can_view` → HTTP 403 и `error_class=denied`; произвольный `target` или
   `mapping` в request отклоняется как unknown field → HTTP 400 и
   `error_class=invalid_request` до execution. Durable spec
   `docs/specs/drill.md` следует этому разделению 403(`denied`)/400(`invalid_request`),
   не сводке §2, не заголовку §9 и не DoD плана.
