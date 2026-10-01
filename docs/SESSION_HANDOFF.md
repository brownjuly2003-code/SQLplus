# SQLplus — текущая передача

Обновлено 2026-10-01. S6a прошёл приёмку; schema gate R1-A07 S6b проверен.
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

## Schema gate S6b: реализация и свежие доказательства

- Общий `presentation.py`: visualization table/chart; закрытый config
  type/x/y/series/stacked, bar/line; explicit format kinds и type compatibility.
  PUT, seal и Git import запрещают unknown keys, hidden/sensitive columns
  и nonnumeric y. Seal: 422 sql_rejected / seal.invalid_presentation.
- PUT requestBody описан в OpenAPI; вложенные definitions перенесены в
  components/schemas. Все refs/discriminator mappings разрешимы.
- API, SCREENS, CONTRACTS_INDEX, authoring spec и REF fixtures согласованы.
  REF-1 и _100k имеют canonical bar config; REF-2/3 и их копии — null.

```powershell
api/.venv/Scripts/python.exe -m pytest -q api/tests/test_presentation_s6b.py api/tests/test_authoring_s4b_seal.py api/tests/test_cli_revision_git_s4b.py --tb=short
```

- **85 passed**, exit 0, 21,62 с после окончательной OpenAPI-правки.
  Behavioral red до реализации: 62 failed / 15 passed.
- Create/preview regression: 24 passed; OpenAPI/frontend/spec subset:
  124 passed (включая оба новых contract tests); exit 0.
- Playwright metadata subset: **3 passed**, exit 0; проверены шесть fixtures,
  invalid URL и прежний PII masking. Frontend chart пока не реализован.
- Из `web/`: `npm run build`, `npm run format:check`, `npm run api:check`
  прошли; report chunk warning прежний: 1121,18 kB / gzip 313,01 kB.
- Scoped Ruff прошёл с per-file ignore старого BLE001 в `app.py`;
  эта ошибка подтверждена и на HEAD. Lint config и middleware не менялись.
  Pytest имеет сторонний Starlette/AnyIO DeprecationWarning.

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

S6b: `ReportChart` по safe mapping SCREENS §5; format rendering,
семь состояний, keyboard/axe AA и p95 первой страницы ×100k Windows.
Schema gate не означает завершение S6b. Продуктовый cap 500 сохраняется;
пользователь снял прежний лимит 5/5 проверок. Drill/editor/export/admin
позднее, `/ask` скрыт.
Production deployment не настроен: CSP/HSTS доказаны на Vite preview;
проверка реального HTTPS входит в последующие deployment/security гейты.

Рабочее окружение: Windows PowerShell 5.1, UTF-8/LF, локальный PostgreSQL 16,
Node 24.21.0 в `.tools/node-v24.21.0-win-x64`. Fixture создаёт и удаляет только
guarded `sqlplus_test_*`, Northwind читает через `northwind_ro`. При аварии — из `web/`
`node scripts/e2e-api.mjs --cleanup`. API и браузерные тесты запускать
последовательно. В этом этапе Grok, MyFlow, агенты, push и deploy не использовались.
