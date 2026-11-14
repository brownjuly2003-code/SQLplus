# S15 — приёмка релиз-кандидата на iMac

Срез 2026-11-11/14, без MyFlow, в main. Контракт — `plan.md` S15: чистая
установка на iMac по `docs/DEPLOY.md`, Northwind, три эталонных отчёта
через UI, полный прогон `docs/ACCEPTANCE.md` вручную и Playwright; DoD —
100 % строк §9–§10 на iMac (`ACCEPTANCE.md` §12), sol без high, подпись
владельца.

- [x] API-набор на iMac (`imac_e2e.sh --api-pytest`), код `8c8aea0`,
  2026-11-11: 2041 passed, 4 skipped, 0 failed, 15:45.
- [x] web-e2e на iMac, код `8c8aea0`, 2026-11-11: 328 passed за 18,5 мин,
  run `20261111154658-16025`. Первый прогон всего набора без падений.
- [x] R4 sol — три прохода, последний без находок
  ([s15-r4-review.md](s15-r4-review.md)).
- [x] Повтор `M-INSTALL` на iMac по `DEPLOY.md` §3, checkout `a07a3a8`,
  2026-11-14: 73 с от первой команды §3.1 до входа через форму, порог
  30 минут.
- [ ] `M-FIRST` ×100k и ×1M на iMac с записью evidence (UI-7, строка S15
  в §12) — ждёт Mac в покое: на нём идут прогоны других проектов.
- [ ] Ручная часть прогона и подпись тега `v1.0.0-rc1` — владелец.

После `8c8aea0` менялись только `.md`: правки R4 — в документах, код
web-e2e и API-набора тот же.

## Строки §9–§10

Носители — по трассировке `ACCEPTANCE.md` §12; все спеки и тесты ниже входят
в прогоны iMac 2026-11-11 и прошли.

| Строка | Что проверено | Носители |
|---|---|---|
| UX-1 | три эталона §4 через `/authoring`, без правки `web/` | `authoring-acceptance.spec.ts` |
| UX-2 | viewer не видит draft: каталог, палитра, `/r/`, run | `catalog.spec.ts`, `foundation.spec.ts` (палитра), `report-integration.spec.ts` (draft run → denied до публикации), pytest S4b |
| UX-3 | drill только по `revision_link`, чужой target → 403 | `authoring-links-acceptance.spec.ts`, `report-drill-acceptance.spec.ts`, `test_drill_s8a.py` |
| UX-4 | Back×2 и breadcrumb из URL | `report-drill-acceptance.spec.ts`, `report-state.spec.ts` (кадры пути) |
| UX-5 | 101 285 строк не уезжают в браузер | `report-integration.spec.ts` («101285-row target stops at 500»), `test_execution_s3b1.py` |
| UX-6 | CSV той же ревизии, 200 000 строк, `truncated` | `report-export-acceptance.spec.ts`, `report-export.spec.ts`, `test_export_s9a.py` |
| UX-7 | пусто, таймаут, неверный параметр, отказ различимы | `report-integration.spec.ts` (states), `report-results.spec.ts` |
| UX-8 | права на сервере | `report-integration.spec.ts` (permissions), `authoring-acl.spec.ts`, `admin-*.spec.ts`, `csrf-fetch-site.spec.ts`, pytest S2b–S12 |
| UI-1 | Infinite Row Model, блоки без дыр, обрезка терминальна | `report-integration.spec.ts` (grid), `report-stream.spec.ts` |
| UI-2 | params, sort, offset в URL, новая вкладка | `report-integration.spec.ts` (URL), `report-state.spec.ts` |
| UI-3 | light, dark, system | `foundation.spec.ts` («light, dark and live system theme») |
| UI-4 | Ctrl+K по каталогу с ACL | `foundation.spec.ts` («Ctrl+K searches…») |
| UI-5 | клавиатура: форма, грид, drill | `report-integration.spec.ts` (accessibility), `report-drill-acceptance.spec.ts` |
| UI-6 | семь состояний, включая drift и очередь | `report-results.spec.ts` (семь тестов), `admin-runs.spec.ts` |
| UI-7 | `M-FIRST` обоих объёмов на iMac | `report-performance.spec.ts`: в обычном прогоне — правило масштаба, pass; evidence §7.6 — открыто |
| UI-8 | WCAG 2.2 A/AA, обе темы | `foundation.spec.ts` (сцены × темы, мобильная оболочка), axe в спеках `/r/`, `/authoring`, `/admin` |
| UI-9 | один metadata-driven экран | `authoring-acceptance.spec.ts`, `report-integration.spec.ts` («three reports share one screen») |

Northwind и три эталона через UI — тот же `authoring-acceptance.spec.ts`
(«UX-1: REF-3 → REF-2 → REF-1 entirely through author UI»): автор создаёт
эталоны в редакторе на Northwind фикстуры, viewer открывает каталог, грид,
график и маскирование PII.

## `M-INSTALL`, 2026-11-14 10:19:14 UTC

Скрипты и песочница — те же, что в S14a5 ([s14a-install.md](s14a-install.md),
«Как шла репетиция»): `HOME=~/sqlplus_s14a5/home`, свой кластер на порту
5436, команды `install.sh` сверены с текущим `DEPLOY.md` §3 дословно.
Bundle main@`a07a3a8` скопирован в `~/sqlplus_s14a5/sqlplus.bundle`, затем
`prereq.sh a07a3a8`, `install.sh`, `stop.sh`.

Prerequisites §8.1 до часов: PostgreSQL 16.15 (Homebrew), Python 3.13.13,
uv 0.11.21, Node 24.21.0, git 2.39.2, macOS 13.7.8.

| шаг | с |
|---|---|
| §3.1 `createuser`, `createdb`, строка pgpass | 0 |
| §3.2 `uv sync --directory api --frozen --no-dev` (кэш) | 9 |
| §3.2 `npm ci --ignore-scripts` и `npm run build` | 36 |
| §3.3 ключ и файл настроек | 1 |
| §3.4 `alembic upgrade head` (0001–0003) и `admin create` | 17 |
| §3.5 `sqlplus serve --host 127.0.0.1 --port 8000` | 0 |
| §4.1 `/health/ready` → 200 `{"status":"ready",…}` | 1 |
| §4.2 вход `admin` через форму, оболочка на `/` | 9 |
| всего | 73 |

Стоп по §8.3: ready 200, вход bootstrap-admin на оболочку, процесс api —
`sqlplus serve` из venv. Против 557 с S14a5 быстрее в основном `npm ci`
(36 с против 332): кэш npm тёплый, а Mac 2026-10-29 был в swap. Время
машинное, без чтения текста; на Mac в это время шла VM colima
`autobi-linux` другого проекта.

## Открыто

- `M-FIRST` на iMac: `bash .myflow/orchestrator/imac_e2e.sh --evidence
  web/tests/report-performance.spec.ts`, когда `mac_avail.sh` показывает
  ≥ 4300 МБ и свободный lock. Пишет `docs/evidence/s6b-m-first-imac-100k.json`
  (первая запись S6b для iMac) и `s13-m-first-imac-1m.json`; пороги iMac —
  2000/600 мс. Результат — в `docs/PERF.md` и сюда.
- Нужен ли ручной `M-INSTALL` с секундомером сверх скрипта — вопрос
  владельцу (`ACCEPTANCE.md` §12 пишет «ручной»).
- Дата записи `CHANGELOG.md` — после M-FIRST; тег подписывает владелец.
