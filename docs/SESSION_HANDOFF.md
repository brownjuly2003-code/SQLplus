# SQLplus — текущая передача

Обновлено 2026-10-01. S6b принят: график, семь состояний, WCAG и M-FIRST Windows.
S7a (редактор автора) идёт через MyFlow: S7a0 закоммичен, S7a1 прошёл ревью
и ждёт зелёного полного gate. Ветка `main`; база S6b — `a0fb8f9`.

## S7a: состояние и продолжение

- S7a0 — `90fc167`. Playwright в gate не пишет tracked-файлы: скриншоты и
  M-FIRST JSON только с `SQLPLUS_UPDATE_SCREENSHOTS=1` /
  `SQLPLUS_UPDATE_EVIDENCE=1`. Таймауты 15/90/180 с, queue-тест держит запрос
  через `page.route` и берёт CSRF страницы.
- `f40ead8`: `tools/web_gate.py e2e` сначала собирает `web/dist`; раньше
  focused-спеки быстрого gate шли на устаревшем бандле.
- S7a1 — в рабочем дереве, не закоммичен: `/authoring/new`, `/authoring/$slug`,
  CodeMirror 6 в open shadow root (CSP `style-src 'self'`), Save/Ctrl+S,
  диалог конфликта версий, подтверждение ухода с несохранёнными изменениями,
  вкладки в URL. Slug `new` в любом регистре зарезервирован: API 400,
  [API](API.md), [authoring spec](specs/authoring.md). Ревью Codex: 4 находки
  исправлены, второй проход — 0 новых. Быстрый gate зелёный.
- Полный gate S7a1 дважды красный только из-за нагрузки машины (свободно
  меньше 3 ГБ RAM): в каждой попытке падали разные timing-тесты — Argon2-логин
  503, statement timeout 5 с на 101k-target, p95 M-FIRST. Зелёными были
  1412–1413 тестов. Бюджет перезапуска шагов поднят: `gate.rerun_failed=2`.

Продолжение из корня репозитория,
`MF = python C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`:

1. Освободить машину (от 6 ГБ свободной RAM, без чужих тяжёлых прогонов),
   затем `$MF gate --full --detach` и дождаться результата `$MF job wait <id>`.
2. Gate зелёный → закоммитить файлы S7a1 из `git status` с текстом
   `.myflow/orchestrator/S7a1-commit.txt`; заменить строку evidence в
   `.myflow/summary-S7a1.md`; `$MF attach-commit S7a1 --summary-file
   .myflow/summary-S7a1.md`; `git push`.
3. `$MF next` → S7a2 (параметры и Preview), писатель `sol-high`:
   `$MF writer --task S7a2 --prompt .myflow/writer/S7a2.md --detach`.
   Detail S7a2 уже содержит уроки S7a0/S7a1 и `false_reject_risk`;
   scope для двух общих fixtures выдан заранее.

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
- OpenAPI requestBody/refs/discriminators, SCREENS, API, authoring spec
  и fixtures согласованы. REF-1/_100k: bar config; REF-2/3 и копии: null.

- 85 draft/seal/Git, 24 create/preview, 124 contract/spec, 3 metadata browser
  checks прошли; behavioral red: 62 failed / 15 passed. Build, api:check и
  Prettier прошли. Старый BLE001 `app.py` подтверждён на HEAD; scoped Ruff
  использовал per-file ignore. Полный backend gate не запускался.

## График/formats S6b — локальный коммит `bce9c5f`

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

## Приёмка S6b — свежая проверка

- `npm test -- --global-timeout 420000`: **81 passed**, exit 0, 242,83 с.
  Каталог, auth/reset, URL/grid, charts, keyboard и все WCAG A/AA audits pass.
- `report-results.spec.ts`: семь отдельных состояний — empty, truncated,
  timeout, denied, invalid_parameter, schema_drift, queue_timeout.
  Drift/queue используют второй guarded `sqlplus_test_*`; ACL восстанавливается.
  Исправлен текст `run.queue_timeout` по SCREENS после красного browser test.
- `report-performance.spec.ts`: M-FIRST ×100k Windows, `acc_viewer` до таймера,
  пустой order_id, default PK sort; 3 прогрева +20, nearest-rank 19-е значение.
  Baseline: **101 285** order_details, PostgreSQL 16.15, `northwind_ro`, read-only.
  **Клиент p95 621,8212 мс ≤1000; сервер p95 35 мс ≤300.** Сервер — terminal
  `GET run.duration_ms` первого view offset=0; между прогонами active_runs=0.
  Выборка/железо/версии/SHA256 — [JSON](evidence/s6b-m-first-windows-100k.json).
- Build/typecheck, `format:check`, `api:check`, Ruff трёх fixtures прошли.
  Новые light/dark/mobile captures просмотрены; overlap/page overflow нет.
  Служебные пересозданные PNG исключаются из коммита. Полный backend gate
  в этом продолжении не запускался; старые backend evidence — выше и в архиве.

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

Следующий шаг — полный gate и коммит S7a1, затем S7a2–S7a5 (раздел выше).
×1M и iMac остаются S13/S15, их показатели не проверены. Cap 500; пользователь
снял прежний лимит 5/5 проверок. Drill/export/admin позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В S6b Grok, MyFlow, агенты, push и deploy не использовались;
S7a идёт через MyFlow с писателем sol (Codex), коммиты пушатся.
