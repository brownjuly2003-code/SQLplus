# SQLplus — текущая передача

Обновлено 2026-09-30. S6a прошёл приёмку. Исходная база этапа —
`390c4c2`, ветка `main`; до начала этапа дерево было чистым.

## Реализовано

- S5a/S5b foundation: React/TypeScript strict, Router/Query, auth/CSRF в памяти,
  темы, Ctrl+K, каталог с URL-фильтрами и пагинацией, reset flow.
- S6a: единый `/r/$slug`, форма по metadata и wire bounds;
  bigint/numeric остаются строками, поддержаны Unicode/enum/boolean/date/uuid.
- Canonical JSON/base64url `params/sort/offset/path`: ≤64 KiB, path ≤5,
  metadata validation до запуска; new tab, reload и Back сохраняют состояние.
- AG Grid Community/React 36.1.0, Infinite Row Model; sort reset и abort.
  Дефолтный view cap 500, меньший бюджет ревизии учитывается. Short byte-pages
  добираются по row count; row cap и cell-only truncation terminal.
- NDJSON принимается только после trailer и EOF; terminal error дочитывается.
  Footer считает уникальные row indices; empty/invalid/timeout/denied различны.
- Golos Text и AG Grid icon font локальны, CSP без `data:`/`unsafe-inline`.
  Theme vars задаются на внутреннем `.ag-theme-quartz`; лицензия в assets.

## Свежая проверка и границы доказательств

Команды из `web/` (Node 24 из `.tools/` первым в PATH):

```powershell
npm run build
npm run format:check
npm run api:check
node node_modules/@playwright/test/cli.js test --global-timeout 360000
```

- Build/typecheck: exit 0; Vite warning — report chunk 1121,18 kB (gzip 313,01 kB).
- Полный Playwright: **63 passed**, exit 0, 145 с; все 63 выполнены.
  Все 22 проверки отчёта прошли: 14 integration, 3 codec, 4 stream, 1 screen.
- Draft status проверяется в строке «Закрытый черновик», независимо от других draft.
- Logout red-green: удаление cache до перехода создавало два GET каталога без
  сессии, чьи 401 перезаписывали `/login`. Теперь principal сбрасывается перед
  переходом, cache очищается после него; явный выход и protected 401 проверены.
- `format:check`, `api:check`, scoped Ruff: exit 0. Pytest ниже: 122 passed,
  exit 0; одно стороннее предупреждение Starlette/AnyIO о deprecated alias.
- На этом хосте PowerShell reads зависали; native cmd/Node выполнили проверки.
  Причина host delay не установлена. Пользователь снял прежний лимит 5/5.
- Перед коммитом проверяются scoped diff, LF и размер активных handoff docs.
- Red-green до compact: базовый экран, byte-cap footer и drain error trailer.

```powershell
& '.\api\.venv\Scripts\python.exe' -m pytest -q api/tests/test_openapi_frontend_s5a.py api/tests/test_openapi_diff.py api/tests/test_endpoint_stubs.py tests/test_specs_coverage.py --tb=short
& '.\api\.venv\Scripts\python.exe' -m ruff check web/tests/api_fixture.py web/tests/report_fixture.py
```

Полный backend/regression gate в S6a не запускался.

| Требование S6a | Свежие доказательства |
|---|---|
| Metadata / wire types / третий отчёт | screen + metadata/parameters integration; 3 канона, PII masked в DOM/network |
| UI-1 / UX-5: grid, caps, abort | byte/cell/100k/sort integration: offsets 0…400, 500 rows, нет запросов ≥cap |
| UI-2: полный URL round-trip | codec + new tab/Back/reload integration; params/nulls/path/offset, SPA marker |
| UX-7 / UX-8: исходы и права | empty, HTTP 400 invalid, timeout, HTTP 403 ACL; CSRF отдельно; draft → publish HTTP 200 |
| UI-5 / темы / CSP | 3 report axe-аудита: violations/incomplete пусты; keyboard, no overflow, local fonts loaded |
| Общий regression gate | 63/63 browser, 122 contract/spec; build/typecheck, api:check, Prettier, Ruff |

Скриншоты `docs/img/s6a-report-{light,dark,mobile}.png` визуально проверены:
обе темы, иконки сортировки и 390×844 без page overflow. Снимки S5b, пересозданные
общим набором, исключаются из scoped коммита S6a.

## Журнал axe incomplete

axe-core 4.13.0, теги `wcag2a`, `wcag2aa`, `wcag21a`, `wcag21aa`,
`wcag22a`, `wcag22aa`; правила не отключены. Полные JSON и результаты проверки
фокуса сохраняются в `web/test-results/` и attachments Playwright.

| Сцена | Результат incomplete | Разбор |
|---|---|---|
| Login/catalog light/dark; mobile catalog dark | Пусто | Pass |
| Palette light/dark; mobile Sheet dark | `aria-hidden-focus` / `focusable-modal-open` | Pass после явной проверки ниже |

При открытой модалке axe не проверяет event-driven удержание фокуса и
возвращает incomplete для скрытого `#root` и двух focus guards Radix.
Тест допускает только этот check на этих hidden nodes, перебирает Tab и
Shift+Tab через границы модалки и пробует `.focus()` на каждом target и
каждом relatedNode. Фокус остаётся внутри видимого dialog. Все прочие
incomplete, новые checks или выход фокуса делают тест красным.

## Следующий атомарный этап

S6b: сначала закрыть R1-A07 — kinds и точную chart schema, unknown-key policy,
column/type validation и безопасное отображение ECharts без callbacks/HTML;
синхронизировать API, SCREENS, CONTRACTS_INDEX и REF-1/2/3 fixtures.
Затем график, семь состояний и p95. Drill/editor/export/admin позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В этом этапе Grok, MyFlow, агенты, push и deploy не использовались.
