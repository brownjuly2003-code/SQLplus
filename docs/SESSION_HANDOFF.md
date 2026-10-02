# SQLplus — текущая передача

Обновлено 2026-10-02. S7a2 завершён: полный gate GREEN с первой попытки,
коммит `7ba3d8a`, push в `origin/main`. Ветка `main`.

## S7a: состояние и продолжение

- S7a0 — `90fc167`; `f40ead8` обеспечивает свежий build перед focused E2E.
- S7a1 — `47a0837`: `/authoring/new`, `/authoring/$slug`, CodeMirror 6
  PostgreSQL, Save/Ctrl+S с optimistic version, конфликт с локальным и
  серверным SQL, подтверждение ухода с несохранёнными изменениями, вкладки
  в URL. Viewer и author без can_edit получают 403; slug `new` зарезервирован.
- S7a2 — `7ba3d8a`: редактор параметров на Design (тот же full-replacement
  PUT), Preview и Ctrl+Enter с сохранением, ограниченный NDJSON в AG Grid с
  маскированием до React state, captured columns и fingerprint из черновика
  (переживают reload), позиции `sql_rejected` в CodeMirror, ключевые состояния,
  сброс устаревшего захвата, `params` в URL. Плюс контраст hover-строки отчёта
  и загрузка компонента отчёта параллельно с metadata.
- Полный gate S7a2, дерево `0d4968e691`: **190 корневых, 1226 API и 113
  браузерных тестов прошли** без повторов; Ruff, format, typecheck, API
  contract, env, DDL и build прошли.
- Ревью S7a2: opus-cli три прохода, Codex один; новые находки по проходам
  4 → 0 → 0 → 0, максимум severity 6, исправлено семь с подтверждающими тестами.
- Playwright запускает preview по `SQLPLUS_WEB_URL`; проверено
  `http://localhost:5173`. Таймауты и пороги сохранены.

Следующая задача — S7a3: метаданные колонок, sort contract, визуализация и
бюджеты. Работа идёт через MyFlow (`/myflow_new`, состояние в `.myflow/`):
писатель glm-5.3 xhigh (решение владельца 2026-10-02), ревьюер Codex
(gpt-6-astra). Перед `next` сверить stale detail S7a3 с HEAD.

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

Исторические детали schema gate S6b сохранены в коммите `75529e0`.

## График/formats S6b

Коммит `bce9c5f`: ECharts bar/line и stacking по закрытому mapping, точное
форматирование bigint/numeric, masked/null = `—`, ISO date/datetime. График
использует загруженные строки; unsafe/nonfinite и duplicate pairs поясняются.
Light/dark/mobile captures и исторические результаты — в `docs/img/` и приёмке ниже.

## Историческая приёмка S6b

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
  Служебные пересозданные PNG исключаются из коммита. На этапе S6b полный backend gate
  не запускался; текущий полный gate S7a1 — выше.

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

Следующий этап — S7a3, затем S7a4–S7a5 (раздел выше).
×1M и iMac остаются S13/S15, их показатели не проверены. Cap 500; пользователь
задаёт действующий бюджет проверок в AGENTS.md. Drill/export/admin позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В S6b Grok, MyFlow, агенты, push и deploy не использовались;
S7a1 завершён Codex через сохранённый legacy gate. S7a2 прошёл через MyFlow,
коммиты S7a1 и S7a2 отправлены в `origin/main` 2026-10-02; deploy не выполнялся.
