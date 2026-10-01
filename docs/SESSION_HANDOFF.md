# SQLplus — текущая передача

Обновлено 2026-10-01. S6a принят; schema gate и график/formats S6b проверены.
База S6b — `a0fb8f9`, ветка `main`; до начала gate дерево было чистым.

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

## Schema gate S6b — локальный коммит `75529e0`

- Общий `presentation.py`: visualization table/chart; закрытый config
  type/x/y/series/stacked, bar/line; explicit format kinds и type compatibility.
  PUT, seal и Git import запрещают unknown keys, hidden/sensitive columns
  и nonnumeric y. Seal: 422 sql_rejected / seal.invalid_presentation.
- PUT requestBody описан в OpenAPI; вложенные definitions перенесены в
  components/schemas. Все refs/discriminator mappings разрешимы.
- API, SCREENS, CONTRACTS_INDEX, authoring spec и REF fixtures согласованы.
  REF-1 и _100k имеют canonical bar config; REF-2/3 и их копии — null.

- 85 draft/seal/Git, 24 create/preview, 124 contract/spec, 3 metadata browser
  checks прошли; behavioral red: 62 failed / 15 passed. Build, api:check и
  Prettier прошли. Старый BLE001 `app.py` подтверждён на HEAD; scoped Ruff
  использовал per-file ignore. Полный backend gate не запускался.

## График/formats S6b — свежая проверка

- ECharts 6.1.0 lazy chunk; bar/line и stacking только по закрытому mapping.
  Canvas/richText tooltip сохраняет wire text; callbacks/HTML из metadata нет.
- Toggle доступен с клавиатуры; таблица остаётся доступной. График использует
  загруженные строки без дополнительных run; gaps выравниваются по категориям.
  Duplicate pairs, unsafe/nonfinite numbers и truncated fields дают пояснение.
- BigInt decimal/percent formatter не теряет bigint/numeric precision;
  masked/null = `—`, date/datetime сохраняют ISO/offset.
- Red: неверный decimal rendering и отсутствие default-chart canvas;
  green после реализации. Затем **32 passed**, exit 0, 92,33 с:
  `report-chart-data`, `report-presentation`, `report`, `report-integration`,
  `report-state`, `report-stream` через Playwright CLI.
- `npm run build`, `format:check`, `api:check` и Ruff `report_fixture.py`
  прошли. Vite warnings: report 1125,47 kB / gzip 314,93 kB;
  chart 536,81 kB / gzip 181,72 kB. Threshold не менялся.
- `docs/img/s6b-report-{light,dark,mobile}.png` визуально проверены:
  legend сверху без overlap; sticky header наверху; 390×844 без page overflow.
  Три chart axe audits: violations/incomplete пусты; CSP/keyboard checks pass.

## Ранее принятый S6a

S6a: 63/63 Playwright (22 report checks) и 122 contract/spec tests;
build/typecheck, api:check, Prettier, scoped Ruff. Проверены wire types,
PII masking, caps/abort, URL new tab/Back/reload, четыре исхода и ACL/CSRF,
keyboard и три axe-аудита отчёта. Полный backend gate не запускался.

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

S6b: семь отдельных state tests (`ACCEPTANCE.md` UI-6), затем M-FIRST
×100k Windows (§7.6: 3 warmups + 20, nearest-rank p95 ≤1000/300 мс).
Для drift/queue использовать guarded fixture target и отдельный connection,
не менять Northwind/канонические connections. Весь S6b ещё открыт. Cap 500;
пользователь снял прежний лимит 5/5 проверок. Drill/editor/export/admin
позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В этом этапе Grok, MyFlow, агенты, push и deploy не использовались.
