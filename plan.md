# SQLplus — план работ v3 (слайсы и граф зависимостей)

Основание: `docs/ARCHITECTURE.md` v3, `docs/ADR-001-platform.md`, решения владельца `archive/answers.txt`, ревью `docs/reviews/REVIEW_sol.md` (проход 3). История: `archive/plan_v1.md`, `archive/plan_v2.md`.
Размеры: S ≈ полдня, M ≈ 1–2 дня, L ≈ 3–4 дня одного человека с ИИ-ассистентом. Всего 27 слайсов ядра + 1 опциональный трек. После S1c остаётся **21 слайс: 1 S + 16 M + 4 L**; номинально это 28,5–48,5 рабочего дня, с 20-процентным резервом на интеграцию и проверки — **35–59 рабочих дней** до релиз-кандидата.
Правила: один агент серийно; слайс = одна MyFlow-задача, один коммит, полный гейт; слайс закрыт только по наблюдаемому DoD. Простые слайсы (`opus-high`) — writer Opus high; остальные — оркестратор. Ревью-точки R обязательны. Gate R1/S1c пройден: следующие слайсы могут создавать код продукта (`api/`, `web/`). Пробы S1b живут в `spikes/` и в продукт не входят.

## Граф зависимостей

```mermaid
graph TD
  subgraph P0[Фаза 0 — без кода продукта]
    S0a[S0a Acceptance contract] --> S1a[S1a Контракты · R1 Astra]
    S0b[S0b Среда PG16 Win+iMac] --> S0c[S0c Northwind + размножение]
    S0c --> S1b
    S1a --> S1b[S1b Пробы spikes]
    S1b --> S1c[S1c Evidence gate · R1b targeted self-review]
  end
  subgraph P1[Фаза 1 — вертикальный срез]
    S1c --> S2a[S2a Backend skeleton + миграции]
    S2a --> S2b[S2b Auth и сессии]
    S2b --> S2c[S2c Подключения, секреты, ACL]
    S2a --> S3a[S3a Bind rewrite + AST-валидация]
    S2c --> S3b[S3b Executor runtime]
    S3a --> S3b
    S3b --> S4a[S4a Каталог и draft-workspace API]
    S4a --> S4b[S4b Seal, publish, ACL API]
    S2b --> S5a[S5a Frontend foundation]
    S4a --> S5b[S5b Каталог UI]
    S5a --> S5b
    S3b --> S6a[S6a Экран отчёта: форма, грид, URL]
    S4b --> S6a
    S5b --> S6a
    S6a --> S6b[S6b График, состояния, a11y]
    S6b --> S7a[S7a Редактор автора · R2 cxkm]
    S7a --> S7b[S7b Связи, ACL, история]
  end
  subgraph P2[Фаза 2 — drill, экспорт, админ]
    S7b --> S8[S8 Drill-down и URL path]
    S6b --> S9[S9 Экспорт CSV]
    S4b --> S10[S10 Админка, журнал, реестр расширений]
    S5b --> S10
    S2c --> S10
  end
  subgraph P3[Фаза 3 — готовность]
    S8 --> S12[S12 Security audit · R3]
    S9 --> S12
    S10 --> S12
    S8 --> S13[S13 Нагрузка и бюджеты]
    S9 --> S13
    S12 --> S14a[S14a Упаковка, миграции, бэкап, shutdown]
    S13 --> S14a
    S14a --> S14b[S14b CI, наблюдаемость, runbooks]
    S14b --> S15[S15 Release candidate · R4 sol]
  end
  S7a -.-> X1[X1 NL-интеграция · опциональный трек]
  S10 -.-> X1
```

Критический путь: S0a → S1a → S1b → S1c → S2a → S2b → S2c → S3b → S4a → S4b → S6a → S6b → S7a → S7b → S8 → S12 → S14a → S14b → S15.
Порядок серийной работы: S0a, S0b, S0c, S1a, S1b, S1c, S2a, S2b, S2c, S3a, S3b, S4a, S5a, S5b, S4b, S6a, S6b, S7a, S7b, S8, S9, S10, S12, S13, S14a, S14b, S15; X1 — в любой момент после S7a и S10, не блокирует релиз.

## Фаза 0 — Основание без кода продукта

### S0a — Acceptance contract · S · `opus-high` · **завершён 2026-09-11**
- `docs/ACCEPTANCE.md`: 8 пунктов UX-контракта и 9 критериев современного интерфейса (ARCHITECTURE §8) как pass/fail; эталонный сценарий на Northwind «Продажи по месяцам и категориям → заказы за месяц по категории → строки заказа → Back → Back»; роли admin/author/viewer.
- **Протокол измерений**: железо (Windows-машина и iMac отдельно), объём данных (Northwind ×100k и ×1M), 3 прогона warm-up, метрика p95 из 20 повторов, допустимая вариативность ±15 %, baseline памяти процесса до нагрузки.
- **Протокол установки**: prerequisites (PostgreSQL 16 уже установлен, Python 3.13, Node 24), с какого состояния начинается отсчёт 30 минут.
- Kill-criteria ADR (§«Две оси»): если после S1c доказанная capability по C2 или C5 ниже 4 — ADR пересматривается.
- DoD: у каждого критерия процедура, порог, протокол; владелец утвердил файл.
- Зависимости: нет.

### S0b — Среда · S · `opus-high` · **завершён 2026-09-11**
- Windows: PostgreSQL 16.15 службой (EDB), кластер с базами `assist` и `northwind`, роли `assist_app` (rw на `assist`) и `northwind_ro` (`CONNECT`, `USAGE`, `SELECT`, `REVOKE TEMP`, `REVOKE EXECUTE` на пользовательские функции). iMac: Postgres.app 16, те же скрипты через ssh.
- Репозиторий: `git init`, только `docs/`, `env/`, `spikes/`, `.gitignore`, `README.md`. `api/` и `web/` не создаются.
- Скрипты `env/pg_init.sql`, `env/README.md`.
- DoD: `psql` под `northwind_ro` читает, `CREATE TEMP TABLE` и `INSERT` падают; на iMac тот же скрипт проходит; `git log` содержит один коммит без кода продукта.
- Зависимости: нет.

### S0c — Northwind и размножение · S · `opus-high` · **завершён 2026-09-11**
- `env/northwind_fetch.py`: скачивает `pthom/northwind_psql` по закреплённому коммиту, проверяет sha256, ставит `env/NORTHWIND_LICENSE.md` (Ms-PL, происхождение). Данные **не хранятся в репо**.
- `env/northwind_amplify.sql`: заказы ×N до 100k и 1M строк `order_details`, даты сдвигаются, ключи уникальны, статистика после `ANALYZE`.
- DoD: обе базы (`×100k`, `×1M`) собираются на обеих машинах; объёмы совпадают с заявленными; `git status` не содержит данных.
- Зависимости: S0b.

### S1a — Контракты (только документы) · L · **R1: Astra xhigh — design gate** · **завершён 2026-09-12**
- `docs/API.md`: все эндпоинты (auth, catalog, run, drill, export, `GET /runs/{trace_id}`, authoring: draft/seal/publish/acl/history, admin: users/connections/runs/extensions, `ext`, health) с телами запросов/ответов, кодами и `error_class`. Файла `openapi.yaml` нет — он генерируется в S2a из кода и сверяется с этим документом.
- `docs/DATA_MODEL.md`: все таблицы ARCHITECTURE §3 как DDL-текст с CHECK, триггерами immutability, индексами; инварианты draft/seal/publish; `run` state machine с условным terminal-update.
- `docs/EXEC_PIPELINE.md`: конвейер §4 по шагам, токенизатор `:name`, рекурсивные правила AST, sort contract, `byte_cap`/`cell_cap`, очередь и дедлайны, cancellation watcher, schema drift, дефолтные бюджеты.
- `docs/SECURITY.md` v0: минимальный threat model STRIDE по §7, security-инварианты (автор = privileged data principal, disclosure policy, session state machine, секреты write-only), список негативных тестов по слайсам.
- `docs/SCREENS.md`: 7 экранов текстом и ASCII-макетами, для каждого эндпоинты и URL-параметры.
- `docs/EXTENSIONS.md`: контракт `POST {base_url}/v1/ask` и поведение при отсутствии сервиса.
- DoD: R1 — независимое Astra xhigh ревью без high-дефектов; medium либо исправлены, либо явно перенесены в `plan.md`; `SCREENS.md` принят оркестратором по делегированию владельца. **Ни одной строки кода.**
- Зависимости: S0a.

### S1b — Пробы (одноразовый код в `spikes/`) · M · **завершён 2026-09-12**
- R1-A04/A05: подтвердить typed parameter CAST (integer 1/40000, nullable NULL) и datasource adapter: getRows(0,100), byte-short responses 40+40+20, затем (100,200); EOF на 40, ошибка/abort второго POST, нулевой progress. Pass: нет gaps/duplicates, один grid callback на диапазон; SQL descriptor стабилен. Повторить integration controls в S3a/S6a.
- По таблице ARCHITECTURE §12: токенизатор + `pglast` на корпусе ≥ 40 кейсов; psycopg `READ ONLY` + `SET LOCAL` + серверный курсор + `connection.cancel()` из другой задачи; **ASGI-over-socket spike** с реальным разрывом клиента, cancellation watcher, проверка `pg_stat_activity` и возврата соединения в пул; `byte_cap`/`cell_cap` на ячейке 50 МБ с замером памяти; AG Grid Infinite Row Model мини-приложение (unknown row count, reset при sort, отмена устаревших блоков, truncated); сборка hello-world `api`/`web` на Python 3.13 и Node 24 на Windows и iMac (wheels psycopg/pydantic-core, TS 7 vs 6, Vite 8).
- Каждая проба — `spikes/<name>/README.md` с гипотезой, командой запуска, результатом pass/fail и цифрами.
- DoD: все README заполнены; ни одна проба не импортируется из продукта (продукта ещё нет).
- Зависимости: S1a, S0c.

### S1c — Evidence gate · S · **R1b: targeted self-review** · **завершён 2026-09-12**
- Результаты S1b вносятся в контракты S1a; таблица «предположение → результат → изменение контракта» в `docs/EVIDENCE.md`; решение TS 7 vs 6 фиксируется; пересчёт оценок слайсов и диапазона дней; проверка kill-criteria ADR (S0a).
- DoD: целевой self-review подтверждает соответствие контрактов evidence; `plan.md` обновлён; оркестратор принял делегированное владельцем решение GO на код.
- Зависимости: S1b.

## Фаза 1 — Вертикальный срез

### S2a — Backend skeleton и миграции · M
- `api/`: `uv`-проект на Python 3.13 с точными backend pins из ADR-001 S1c, включая `argon2-cffi-bindings==25.1.0`; FastAPI, конфиг из env (`SQLPLUS_DATABASE_URL`, `SQLPLUS_SECRET_KEY`), структурные логи с `trace_id`, `/health/live`, `/health/ready`.
- На Windows установить `WindowsSelectorEventLoopPolicy` до создания event loop; Proactor несовместим с async psycopg 3.3.
- Alembic `0001` по `DATA_MODEL.md`: все таблицы §3 включая `extension`, `retention_policy`; триггеры immutability на `report_revision` и `revision_*`; CHECK на `run.status`/`completeness`.
- Роутеры-заглушки для всех эндпоинтов `API.md` (501), чтобы сгенерированный `/openapi.json` сверялся с документом.
- DoD: wheel-only sync с pins S1c и `uv run pytest` зелёные; Windows runtime использует Selector loop; `alembic upgrade head` затем `alembic downgrade base` затем `upgrade head` проходят на чистой базе; тест «`UPDATE report_revision` → ошибка триггера»; diff `/openapi.json` против `API.md` (скрипт) пуст по путям и кодам.
- Зависимости: S1c.

### S2b — Auth и сессии · M
- argon2id; session state machine из §7: ротация при login, idle и absolute expiry, `revoked_at` (logout, logout-all, деактивация, смена пароля/роли), lockout `failed_attempts`/`locked_until`; CSRF-токен, привязанный к сессии; cookie `HttpOnly; Secure; SameSite=Lax`; роли как зависимость FastAPI.
- CLI: `sqlplus admin create`, `sqlplus sessions revoke-all`, одноразовая ссылка сброса пароля.
- DoD: негативные тесты: fixation, CSRF без токена → 403, 6-я попытка → 423 на 15 мин (с S12-AUTH-01 — тот же 401, что неверный пароль), смена пароля инвалидирует другие сессии, деактивированный пользователь → 401 на следующем запросе; `curl` без cookie → 401.
- Зависимости: S2a.

### S2c — Подключения, секреты, ACL подключений · M
- Реестр: CRUD (admin), `secret_provider`/`secret_payload` как versioned AEAD envelope, поле write-only, `sqlplus secrets rotate`; `test connection`; пул на подключение (lazy, `max_concurrency`); **grant audit** при добавлении и по кнопке (схемы/таблицы/функции, `superuser`, `TEMP`), предупреждение при write-привилегиях; `connection_acl`.
- DoD: секрет не встречается ни в одном ответе и логе (тест-grep по всем ответам и stdout); `secrets rotate` перешифровывает и старый ключ больше не расшифровывает; grant audit для `northwind_ro` показывает только `SELECT`; проверка зависимости `connection_acl.can_use` на реальных ACL: author с правом допущен, без права получает `denied`, целевое подключение не открывается. HTTP preview с положительным контролем и 403 проверяется в S4a, когда существует этот API (`ACCEPTANCE.md` §9, UX-8).
- Зависимости: S2b.

### S3a — Bind rewrite и AST-валидация · M
- Токенизатор `:name` (строки, идентификаторы, комментарии, dollar-quoting, `::cast`) → `bind_sql`; `pglast` рекурсивная проверка (один statement, корень `SelectStmt`, DML в CTE/подзапросах, `INTO`, `FOR UPDATE/SHARE`, `COPY`, `LOCK`, deny-list функций).
- Корпус S1b (121 SQL case / 233 tests) становится тестами; `details.position` nullable для AST nodes и EOF, которым pglast 8.4 не даёт location. Accepted qualified `reporting.pg_notify` проверяется через временную безопасную `IMMUTABLE` fixture с минимальным grant и обязательным cleanup.
- DoD: полный корпус S1b зелёный, включая `:name` внутри строк и комментариев, `$tag$…$tag$`, `WITH d AS (DELETE …)`, multi-statement, unicode-идентификаторы; каждый accepted case проходит server `EXPLAIN`, fixture/schema/grants после теста восстановлены.
- Зависимости: S2a.

### S3b — Executor runtime · L
- Обёртка с маскированием и `sort_contract`; отдельный descriptor и type-specific server wire bound до psycopg; очередь с `queue_timeout_ms` и общий дедлайн; `BEGIN READ ONLY` + `SET LOCAL`; именованный серверный курсор батчами; потоковая сериализация с инкрементальным `byte_cap` и точным UTF-8 `cell_cap`; cancellation watcher вызывает `await cancel_safe()`; `run` lifecycle (`running` → терминальный условный `UPDATE`), `deadline_at`, `reaper_grace_ms=5000`; schema drift по descriptor; fail-closed при недоступном `assist`.
- Классы ошибок §4.2 — каждый с тестом.
- DoD: на Northwind ×100k: типы сохраняются (date, numeric, text, bool, uuid, array); `row_cap=500` → ровно 500 строк и terminal `truncated`; таймаут 100 мс → `timeout`; low-level `CREATE TABLE` после `BEGIN READ ONLY` → SQLSTATE 25006 до schema ACL, объект отсутствует; обрыв клиента сопоставляется по cursor name/PID (active query может быть `FETCH`) и прекращает statement, снимает транзакцию и позволяет тому же пулу обслужить control за ≤ 5 с (`M-CANCEL`); ячейка 50 МБ ограничена на server wire до psycopg, даёт `cell_cap`, RSS не выше baseline + 150 МБ; reaper и normal completion не перезаписывают друг друга; `assist` остановлен → 503 без обращения к цели.
- Зависимости: S2c, S3a.

### S4a — Каталог и draft-workspace API · M
- `report`, `report_draft` и дети: создать, редактировать с optimistic lock (`version`, 409), `preview` (только `can_edit` + `connection_acl.can_use`, уменьшенный бюджет), автозахват колонок и `schema_fingerprint`, проверка уникальности алиасов, эвристика уникальности `key_columns`, редактирование метаданных колонок и `sort_contract`.
- Каталог: список по ACL и статусу, папки, поиск.
- DoD: два параллельных `PUT` draft с одной `version` → один 200, один 409; preview возвращает колонки с типами; SELECT с дублирующимися алиасами → `sql_rejected` с именем колонки; save/preview с `can_edit` и `can_use` успешны, снятие только одного права даёт 403/`denied` без обращения к цели (UX-8 и `SEC-S4A-04`).
- Зависимости: S3b.

### S4b — Seal, publish, ACL, история · M
- `seal` (одна транзакция, `sql_hash`, `param_contract_hash`), `publish`/`retire` через `publication_event` с `idempotency_key`, `report_acl` (`can_view`, `can_view_pii`, `can_export`, `can_edit`, `can_publish`, `can_manage_acl`), история ревизий, откат (draft из старой ревизии), блокировка публикации при несовместимом `param_contract_hash` у опубликованных источников drill; экспорт/импорт ревизий в Git-формат (CLI).
- DoD: сценарий API-тестом: author создаёт draft → preview → seal → publish → viewer видит и запускает → новый draft → seal → publish → r1 retired, `publication_event` содержит 3 записи; повторный publish с тем же `idempotency_key` → тот же результат без второго события; `can_edit` без `can_publish` → 403 на publish; экспорт → импорт на чистой базе даёт тот же `sql_hash`.
- Зависимости: S4a.

### S5a — Frontend foundation · M · **завершён 2026-09-30**
- `web/`: Vite 8.3.0 + React 19.2.8 + TypeScript **6.0.3** strict, Tailwind 4.3.3 + shadcn/ui, TanStack Router 1.170.35 + Query 5.102.8, `openapi-typescript` из офлайн-экспорта `create_app().openapi()` (HTTP `/openapi.json` отключён), темы light/dark/system, командная палитра `Ctrl+K`, layout, login, 404/403.
- DoD: `npm run build` без ошибок и предупреждений типов; Playwright «login → shell»; axe без критичных нарушений; скриншоты обеих тем в `docs/img/`.
- Зависимости: S2b.

### S5b — Каталог UI · S · `opus-high` · **завершён 2026-09-30**
- R1-A06: reset-mode `/login` по SCREENS §3: success, expired/replayed token, active-session case; fragment очищается, token не логируется.
- Список, папки, поиск, статусы; палитра открывает отчёт по названию.
- DoD: Playwright «login → каталог → открыть отчёт по палитре» (отчёт пока заглушка); viewer не видит неопубликованные.
- Проверка: 41 Playwright test, включая URL-фильтры, папки за первой страницей, пагинацию после reload и полный reset flow; 122 контрактных/spec-теста, build/typecheck, api:check, Prettier и scoped Ruff. Скриншоты — `docs/img/s5b-catalog-{light,dark,mobile}.png`; границы — `docs/SESSION_HANDOFF.md`.
- Зависимости: S5a, S4a.

### S6a — Экран отчёта: форма, грид, URL · L · **завершён 2026-09-30**
- Маршрут `/r/$slug`: форма параметров из `revision_parameter`, `ReportGrid` на AG Grid Community Infinite Row Model по паттерну из S1b (`POST run` с `offset/sort`), состояние `params/sort/offset` в canonical JSON/base64url URL, пользовательская сортировка только по `sortable` с tie-breaker. `row_cap` и cell-only truncation terminal; `page_size`/`byte_cap` продолжают datasource при progress.
- DoD: `ACCEPTANCE.md` п.1, 2, 7, 8 и критерии 1, 2, 5 на эталонном отчёте; смена сортировки сбрасывает кэш блоков и отменяет устаревшие запросы (Playwright с перехватом сети); production codec round-trip включает `nulls` и полный `params/sort/offset/path`; открытие URL в новой вкладке даёт тот же экран; запросов с `offset >= row_cap` нет.
- Проверка: 63 Playwright test, включая 22 проверки отчёта и light/dark/mobile axe/CSP/font checks; 122 контрактных/spec-теста, build/typecheck, api:check, Prettier и scoped Ruff. Исправлены неоднозначный draft selector и гонка очистки cache при logout; auth assertions сохранены. Доказательства и границы — `docs/SESSION_HANDOFF.md`.
- Зависимости: S3b, S4b, S5b.

### S6b — График, честные состояния, доступность · M · **завершён 2026-10-01**
- **R1-A07 (severity 5), schema gate.** Закрытая schema API/SCREENS: Visualization table/chart; ChartConfig ровно type/x/y/series/stacked, bar/line; ColumnFormat с explicit kinds. Unknown fields запрещены; PUT, seal и Git import проверяют column/type/visibility/sensitivity и format compatibility. REF-1 и масштабная копия имеют canonical bar config, REF-2/3 — null. Safe ECharts mapping задан без metadata callbacks/HTML. Этот gate предшествует chart/editor implementation; реализация chart и приёмка S6b ниже остаются отдельной работой.
- `ReportChart` (ECharts по `chart_config`); семь состояний: пусто, обрезано, таймаут, нет прав, неверный параметр, schema drift, очередь переполнена; клавиатурная навигация; axe AA.
- DoD: по одному Playwright-тесту на состояние; критерии 3, 6, 8 `ACCEPTANCE.md`; p95 первой страницы на ×100k по протоколу S0a.
- Проверка: ECharts 6.1.0, safe bar/line mapping по загруженным строкам, точное decimal/percent rendering, таблица доступна при ошибке графика. Полная браузерная приёмка — 81/81, включая семь отдельных state tests, catalog regression, keyboard и WCAG 2.2 A/AA. Build/typecheck, api:check, Prettier и Ruff fixtures прошли; light/dark/mobile screenshots проверены. M-FIRST Windows ×100k: 101 285 строк, 3 прогрева +20, nearest-rank p95 клиента 622 мс ≤1000 и сервера 35 мс ≤300. Выборка и provenance — `docs/evidence/s6b-m-first-windows-100k.json`; ×1M/iMac остаются S13/S15.
- Зависимости: S6a.

### S7a — Редактор автора · L · **завершён 2026-10-04** · **R2: `/cxkm` ревью diff**
- `/authoring/$slug`: CodeMirror 6 с PostgreSQL-подсветкой, параметры, предпросмотр (`ReportGrid` с preview-бюджетом), захват колонок → метаданные (label, format, visible, sortable, sensitivity, key), `sort_contract` с обязательным tie-breaker, визуализация и `chart_config` формой, seal и publish с подтверждением; конфликт версий → диалог.
- DoD: `ACCEPTANCE.md` п.1 через UI: автор создаёт три эталонных отчёта Northwind без деплоя; seal без `sort_contract` → понятная ошибка; ошибка парсера показана с позицией; второй редактор получает 409 и видит чужие изменения.
- Проверка: `web/tests/authoring-acceptance.spec.ts` доказывает UX-1/UI-9: REF-3 → REF-2 → REF-1 `_ui` через author UI, viewer catalog/grid/chart/PII, Seal без sort без revision, позицию парсера и 409 с чужим SQL; отсутствие reference slug в именах и коде web/src, неизменность SHA-256 дерева web/ и git status, выравнивание статуса под действиями на desktop/mobile. Снимки редактора — `docs/img/s7a-authoring-{light,dark,mobile}.png`.
- Зависимости: S6b.

### S7b — Связи, ACL, история ревизий · M · **завершён 2026-10-04**
- Редактор связей (колонка-триггер → целевой отчёт → mapping на параметры цели, проверка контракта), редактор ACL (только `can_manage_acl`), история ревизий с diff SQL, откат.
- DoD: несовместимая цель показывается как ошибка до seal; ACL-редактор недоступен без `can_manage_acl`; откат создаёт draft из r1 с тем же `sql_text`.
- Проверка: `web/tests/authoring-links-acceptance.spec.ts` на трёх носителях `_s7b` с содержимым §4.1–§4.3: связи `REF-1`→`REF-2` и `REF-2`→`REF-3` созданы в редакторе связей и опубликованы — у published-ревизии источника одна связь с trigger, mapping, label и `mode=navigate` из §4 и hash текущего контракта цели, `is_link_trigger` только у триггера. Цель с изменённым до Seal контрактом показана ошибкой во вкладке «Связи», Seal не отправляет запросов и не создаёт ревизию, «Обновить контракт» с полным mapping снимает отказ. Автор с одним `can_edit` видит во вкладке ACL отказ без запросов к ACL, прямой GET — 403 `denied`. Откат `REF-1` к r1 даёт draft с SQL r1 побайтно и без связи, опубликованной остаётся r2. Viewer получает `can_view` через редактор ACL и открывает три отчёта из каталога. Компонентные спеки — `authoring-links.spec.ts`, `authoring-acl.spec.ts`, `authoring-history.spec.ts`; снимки — `docs/img/s7b-{links-light,acl-dark,history-light,history-mobile}.png`.
- Зависимости: S7a.

## Фаза 2 — Drill, экспорт, администрирование

### S8 — Drill-down и URL path · M · **завершён 2026-10-05**
- Backend `kind='drill'`: проверка (source published, target published, `target_param_contract_hash` = текущий контракт цели), иначе `denied`. UI: ячейки-ссылки, меню при нескольких связях, NULL → без ссылки; `path` ≤ 5 шагов, breadcrumb, Back восстанавливает параметры, сортировку и `offset`.
- DoD: `ACCEPTANCE.md` п.3, 4: три уровня Northwind, Back×2, ссылка из адресной строки открывается коллегой; подмена `target` → 403; публикация цели с новым контрактом при живом источнике → 409 с перечнем источников; `pii`-колонка не предлагается как триггер.
- Проверка: `web/tests/report-drill-acceptance.spec.ts` на трёх носителях `_s8` с содержимым и связями §4.1–§4.3, 8 сценариев: шесть под `acc_viewer`, публикация цели и выбор триггера — в редакторе под `acc_author`. Три уровня из каталога с сортировкой и `offset=40`, Back×2 и breadcrumb возвращают параметры, сортировку и offset; скопированный адрес `REF-3` открывает в другой сессии тот же экран одним `/run`, без `can_view` — `/403`. Подмена: `link_id` другой ревизии и тело `REF-1` на адресе другого отчёта → 403 `denied`; поля `target`, `target_slug`, `mapping` → 400 `invalid_request` (DTO их не содержит, поэтому отказ — по телу, а не 403); после снятия `can_view` с цели та же ссылка → 403 `denied`. В отказах run не создаётся (`GET /runs/{trace_id}` → 404). NULL-триггер без ссылки; цепочка до `REF-3` одной клавиатурой; Publish ревизии `REF-3` с новым обязательным параметром → 409 со списком источников; `pii`-колонки нет среди триггеров, `PUT draft` со связью на неё → 400. Серверные правила — `api/tests/test_drill_s8a.py`, экран и предел `path` ≤ 5 — `web/tests/report-drill.spec.ts`; снимки — `docs/img/s8b-drill-{light,dark,mobile}.png`.
- Зависимости: S7b.

### S9 — Экспорт CSV · M
- `POST /reports/{slug}/export`: `can_export`, `export_budget`, потоковый ответ, disclosure policy, CSV-правила §10 (BOM, `numeric`, ISO 8601 с TZ, arrays/`bytea`, защита от formula injection), `run.kind=export`, отмена при разрыве; `GET /runs/{trace_id}` отдаёт финальную `completeness`; UI — кнопка и уведомление по статусу после завершения.
- DoD: `ACCEPTANCE.md` п.6; ×1M с `row_cap=200k` → 200 000 строк данных, `GET /runs/{trace_id}` → `truncated`, UI показывает пометку; ячейка `=1+1` экспортируется как `'=1+1`; память процесса не выше baseline + 100 МБ по протоколу S0a; без `can_export` → 403; `pii` без `can_view_pii` замаскирован в файле.
- S9a: сервер реализован (`b29a7a0`). S9b: интерфейс и UX-6 реализованы; результаты проверки — [s9b-export.md](s9b-export.md).
- Открытая часть DoD: M-MEM-EXPORT на ×1M по протоколу §7.2 `ACCEPTANCE.md`; выполняется в S13/S15 и не заменяется функциональной приёмкой UX-6.
- Зависимости: S6b.

### S10 — Админка, журнал, реестр расширений · M · `opus-high`
- Retention API реализован и проверен: [s10-retention.md](s10-retention.md).
  Интерфейс dry-run/подтверждения на Runs реализован: [s10-retention-ui.md](s10-retention-ui.md).
  Discovery API расширений реализован: [s10-discovery.md](s10-discovery.md).
  Admin CRUD расширений реализован: [s10-extensions-api.md](s10-extensions-api.md).
  Core guard реализован: [s10-extension-guard.md](s10-extension-guard.md).
  Discovery в shell и core-состояние `/ask`: [s10-discovery-ui.md](s10-discovery-ui.md).
  UI управления реестром: [s10-extensions-ui.md](s10-extensions-ui.md).
  Функциональный DoD S10 подтверждён: [s10-acceptance.md](s10-acceptance.md),
  новый сквозной тест + 48 браузерных регрессионных тестов. Следующий серийный
  этап — S12; transport и форма вопроса остаются X1.
- Реализованы пользователи, подключения и журнал запусков. `/admin/users` — создание, фильтры и pagination, имя/роль/активность, отзыв сессий и одноразовая ссылка сброса. `/admin/connections` — список, карточка, создание, metadata и лимиты, смена секрета, test, grant audit и ACL. Журнал запусков: сервер `GET /api/v1/admin/runs` (фильтры, D11 pagination, безопасные DTO) и экран `/admin/runs` — фильтры в URL, карточка запуска, переходы к связанным запускам, реальные timeout, schema drift и aborted от reaper. Проверки и границы — [s10-users.md](s10-users.md), [s10-connections.md](s10-connections.md), [s10-runs.md](s10-runs.md), [s10-runs-ui.md](s10-runs-ui.md).
- `/admin/users` (создание, деактивация, сброс пароля), `/admin/connections` (создание, grant audit, `connection_acl`, отключение; секрет вводится и не показывается), `/admin/runs` (фильтры по пользователю, отчёту, `status`, `error_class`, `completeness`, подключению; trace_id), `/admin/extensions` (единственный владелец CRUD `extension`), retention purge как admin-команда. Маршрут `/api/ext/{kind}/…` за guard с ответом 503 при отсутствии сервиса; вкладка «Спросить» скрыта при `enabled=false`.
- DoD: admin заводит viewer и подключение и видит его первый запуск в журнале; author → `/admin/*` 403 и пункт меню скрыт; журнал показывает `aborted` от reaper и `timeout`; расширение выключено → вкладки нет; включено без сервиса → 503 и остальной продукт работает (Playwright).
- Зависимости: S4b, S5b, S2c.

### X1 — NL-интеграция (опциональный трек, не гейт релиза) · S
- Прокси к внешнему сервису по `docs/EXTENSIONS.md` с таймаутом, `run.kind=ext`; вкладка «Спросить»: вопрос → ответ → таблица → «Сохранить как черновик» (создаёт draft с `sql_text`, открывает редактор); заглушка `env/nl_stub.py` только для тестов.
- DoD: со стабом «сохранить как черновик» открывает редактор с SQL; после предпросмотра колонки захвачены; сервис недоступен → понятная ошибка.
- Зависимости: S7a, S10. Никто от X1 не зависит.

## Фаза 3 — Готовность к продакшену

### S12 — Security audit · M · **R3: `/security-review` + sol**
- Authenticated plaintext secrets: strict JSON и finite numbers после AES-GCM; 15 новых cases. На iMac/PostgreSQL 16 — 114 passed с codec/rotation/repair регрессией, включая TEMPLATE restore с нужным keyring. Детали — `docs/SECURITY.md` §7.2.
- Сбой посреди ротации, перенос envelope и файловый backup (S12-CRYPTO-02): убитый процесс `secrets rotate` и завершённый backend в фазе UPDATE ничего не фиксируют, повтор успешен; envelope чужой строки отклоняется; `pg_dump`/`pg_restore` без keyring не открывает секреты, с keyring — открывает и ротируется. 4 новых теста, весь API-набор на iMac — 1578 passed и 1 skipped, две мутации убиты; границы — `docs/SECURITY.md` §7.2.
- Side effects доступных функций (S12-TARGET-02): built-ins с SQL-текстом (`query_to_xml*`, `cursor_to_xml*`, `ts_stat`, `ts_rewrite`) обходили deny-list — на PG16 preview оставлял session advisory lock в pool и обрывал чужую сессию той же роли. Они добавлены в deny-list, target pool делает `DISCARD ALL` при возврате соединения. 34 новых случая, весь API-набор на iMac — 1612 passed и 1 skipped; residual risk target-side wrappers остаётся — [s12-target-side-effects.md](s12-target-side-effects.md).
- Единый ответ входа (S12-AUTH-01): lock отвечает тем же `401`, что неверный пароль и неизвестный login (класса `423 locked` в контракте нет), каждая attempt выполняет одну проверку Argon2id, и она идёт без блокировки строки user. 7 новых тестов, RED на HEAD и три мутации убиты, весь API-набор на iMac — 1619 passed и 1 skipped; замер и принятый residual risk — `docs/SECURITY.md` §5.1, [s12-auth-uniform.md](s12-auth-uniform.md).
- Гонки session, CSRF и reset links (S12-AUTH-02): ротация CSRF, закоммиченная во время запроса, пропускала старый token — idle refresh, logout, logout-all, password change и выдача reset link теперь сверяют `csrf_hash` под блокировкой строки session; ссылка, выданная до деактивации, оживала после реактивации, а `sessions revoke-all` ссылки не гасил — их MAC связывает новое поле `app_user.reset_epoch` (ревизия `0002`), а выдача, принятая guard до `revoke-all`, ссылку не выпускает. 16 случаев гонок и replay, RED на HEAD, 10 мутаций убиты, весь API-набор на iMac — 1637 passed и 1 skipped; residual окно принятого запроса — `docs/SECURITY.md` §5.2, [s12-auth-races.md](s12-auth-races.md).
- TLS удалённого target (S12-TARGET-01): удалённый host сохранялся и подключался с любым `sslmode`, включая default `prefer`, а якорь доверия, client certificate, GSS и адрес connect задавали PG* переменные процесса. Теперь удалённый host (не `localhost`, не loopback IP и не каталог Unix socket) — только `verify-full` по `SQLPLUS_TARGET_SSLROOTCERT` (`system` или PEM-файл CA): create и PATCH отвечают `400 connection.tls_required`, строка, сохранённая до среза, не подключается, TLS profile connect задан явно. 65 новых случаев, RED на HEAD, 28 мутаций убиты, весь API-набор на iMac — 1702 passed и 1 skipped; residual — `system` store и отсутствие CRL, [s12-target-tls.md](s12-target-tls.md).
- Grant audit и pool после изменения прав (S12-TARGET-03): audit — снимок на `checked_at`, его обновляют только create и явный `POST grant-audit`, PATCH connect-полей и запись secret его очищают, run по снимку не блокируется (SI-03). PATCH и deactivate доходят до каждого процесса API через committed row; отзыв логина на target действует только на новые sessions, поэтому lease не выдаётся на pooled session старше часа (`POOL_MAX_LIFETIME_S`). 15 новых случаев, RED на HEAD, 23 мутации убиты, весь API-набор на iMac — 1717 passed и 1 skipped; residual — нет проверки живости перед lease, [s12-target-grants.md](s12-target-grants.md).
- Reset pool и prepared statements psycopg (S12-TARGET-04): reset `DISCARD ALL` удалял на сервере statements, которые psycopg сам готовит при шестом выполнении текста, а psycopg замечает `DISCARD` только при первом выполнении его текста — lease без транзакции падал на седьмом выполнении с `InvalidSqlStatementName`. Runs не затронуты (их `rollback()` очищает cache psycopg); target pool connections больше не готовят statements автоматически (`prepare_threshold=None`). RED на HEAD, 3 мутации убиты, весь API-набор на iMac — 1718 passed и 1 skipped — [s12-target-reset.md](s12-target-reset.md).
- Значения в ошибках, выводе процесса и на старте (S12-DISC-01, API): malformed `SQLPLUS_DATABASE_URL` раскрывал своё содержимое — ошибка разбора libpq цитирует token, в том числе password, `serve` печатал её в traceback старта, alembic — в `ProgrammingError`. Теперь `load_settings` проверяет строку разбором libpq до pool и до любой команды CLI и отвечает одной строкой stderr с именем переменной и формой, alembic так же отказывает в key=value строке. Остальные каналы — ошибки target до и после header, partial CSV, значения и ключи parameters, исключение после первого byte, NOTICE target — корпус sentinel подтвердил без исправлений; `details.name` по-прежнему возвращает необъявленный ключ запроса (echo input caller, `docs/API.md`). 14 новых случаев, RED на HEAD, 11 из 12 мутаций убиты (выживший эквивалентен), весь API-набор на iMac — 1732 passed и 1 skipped; web-часть — S12-DISC-01b, cache headers — S12-WEB-01 — [s12-disclosure.md](s12-disclosure.md).
- Кэш и CORS ответов API (S12-WEB-01, часть 1): `Cache-Control: no-store` несли только ответы auth; теперь его ставит `TraceAccessMiddleware` на каждый response — JSON, потоки NDJSON и CSV, ошибки и health. CORS не включён: ни одного `Access-Control-*` при чужом `Origin`, preflight — `404 not_found`. RED на HEAD, 6 мутаций убиты, весь API-набор на iMac — 1735 passed и 1 skipped; cookie scope и XSS-корпус — следующая часть — [s12-web-cache-cors.md](s12-web-cache-cors.md).
- Scope session cookie (S12-WEB-01, часть 2): cookie называется `__Host-sqlplus_session`, и соседний subdomain не может её подложить; session stage читает поля `Cookie` сам — имя побайтно, без Unicode whitespace, регистра и раскавычивания, два значения — `401`. RED на HEAD, 11 мутаций убиты, весь API-набор на iMac — 1757 passed и 1 skipped, `foundation.spec.ts` в браузере — 29 passed; XSS-корпус — следующая часть — [s12-web-cookie-scope.md](s12-web-cookie-scope.md).
- Вход в target (S12-TARGET-05): профиль connect `require_auth=!gss,!sspi` отдавал пароль открытым текстом или md5 серверу, который его просит, и пускал сервер без пароля (trust, peer). Так admin через `env_var` читал `SQLPLUS_SECRET_KEY`, а через локальный кластер — `assist` под identity процесса API. Теперь каждый target connect требует завершённого обмена SCRAM-SHA-256 (`require_auth=scram-sha-256`). 11 новых случаев, RED на HEAD, 5 мутаций убиты, весь API-набор на iMac — 1768 passed и 1 skipped. Префикс имени `env` и secret при смене host или port — S12-TARGET-06 — [s12-target-auth.md](s12-target-auth.md).
- Имя переменной `env` и secret при смене endpoint (S12-TARGET-06): `env_var` принимал любую переменную процесса API (`SQLPLUS_SECRET_KEY`, `SQLPLUS_DATABASE_URL`), а PATCH host или port без secret отдавал сохранённый secret новому endpoint. Теперь имя — только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` до 128 символов: create и PATCH с другим — `400 request.invalid`, строка со старым именем отказывает до чтения окружения, триггер `connection_env_var_trg` (ревизия `0003`) не даёт записать его в обход API; новый host или port — только вместе с secret (`400 connection.secret_required`), форма просит секрет до запроса. 25 новых случаев, RED на HEAD, 16 мутаций убиты, весь API-набор на iMac — 1793 passed и 1 skipped, спеки connections в браузере — 16 passed — [s12-target-env.md](s12-target-env.md).
- XSS-корпус и CSP overlay (S12-WEB-01, часть 3): враждебные строки в metadata, гриде, графике, связях, палитре, меню, admin-списках и ошибках остаются текстом без CSP-нарушений — 10 тестов `web/tests/xss-corpus.spec.ts` (заготовка агента, доведена на iMac). `message_key` из prototype (`constructor`) печатал исходник функции — теперь `Object.hasOwn`. Модальные overlay Radix вставляли `<style>` блокировки прокрутки, CSP его отклонял — `react-style-singleton` подменён модулем на constructed stylesheet, CSP не ослаблен. С `no-store` (`eb1d55a`) Chromium не отдаёт тесту тело потока NDJSON — тесты читают запись потока в странице (`web/tests/stream-body.ts`), конец запроса Preview — по `requestfailed` тоже; тесты прокрутки 100k не прокручивают дальше запрошенного блока. Форма подключения больше не теряет ввод на фоновом refetch (дефект S10). RED на HEAD, убиты 2 мутации корпуса и 2 мутации формы, весь браузерный набор — 319 passed — [s12-web-xss.md](s12-web-xss.md).
- Вкладка после конца session (S12-DISC-01b): кэш матчей TanStack Router переживал logout, logout-all и 401 — следующий читатель вкладки получал страницу прежнего по Back или Forward без запроса к серверу. Теперь при показе `/login` `web/src/router.tsx` сбрасывает матчи router, queries, блок drill и notice отката. `redirect` после 401 больше не теряет адрес: на `/login` уводит только первый из одновременных 401, а `stringifySearch` пишет текст state, прочитанный из URL, обратно как пришёл. Маскирование pii и secret в DOM, accessibility tree, адресах, storage и CSV подтверждено без исправлений — 3 теста `web/tests/disclosure-browser.spec.ts` (заготовка агента, доведена на iMac). RED на HEAD, убиты 4 мутации, 2 выжившие эквивалентны, весь браузерный набор — 323 passed — [s12-disclosure-web.md](s12-disclosure-web.md).
- Документы по находкам 3 и 10 ревью 2026-10-24: на PostgreSQL 16.15 `DISCARD ALL` не закрывает соединения `dblink` и кэш `postgres_fdw` — документы утверждали обратное, исправлены, residual в `SECURITY.md`; чужой trace — `404`, как неизвестный, `SECURITY.md` SEC-S10-02 и `API.md` под код — [s12-review-docs.md](s12-review-docs.md).
- Находка 7 ревью 2026-10-24, slug oracle viewer: `GET /api/v1/reports/{slug}` отвечает viewer одним `403 denied` на неизвестный slug, unpublished report и published без `can_view`; author и admin — `404` (SEC-S4A-05) — [s12-slug-oracle.md](s12-slug-oracle.md).
- Находка 6 ревью 2026-10-24, links без ACL цели: автор ставит link только на report, который видит, как `GET report`; новая невидимая цель — `400`, как неизвестный id, seal невидимой цели — `409`, как stale hash, до проверки mapping; `409` publish называет только видимые reports (SEC-S4B-07) — [s12-link-target-acl.md](s12-link-target-acl.md).
- Находка 8 ревью 2026-10-24, token extension при смене origin: PATCH, который переносит `base_url` row с сохранённым token на другой scheme, host или порт, без `auth` — `400 extension.auth_required`, ничего не записано; форма реестра просит token до запроса (SEC-S10-07) — [s12-extension-origin.md](s12-extension-origin.md).
- Находка 9 ревью 2026-10-24, ротация CSRF cross-site навигацией: `GET /api/v1/auth/csrf` ротирует token только без `Sec-Fetch-Site` либо с `same-origin` или `none`, другое значение — `403 csrf`, token открытой вкладки остаётся (SEC-S2B-09) — [s12-csrf-fetch-site.md](s12-csrf-fetch-site.md).
- Вариант к находке 3 ревью 2026-10-24, warning grant audit при установленных `dblink` или `postgres_fdw`: отклонён, код не менялся — audit уже перечисляет функции этих extensions и wrappers, которые role может выполнить, и ставит `write_capability_warning`; закреплено тестом на своей базе (SEC-S2C-09) — [s12-audit-extensions.md](s12-audit-extensions.md).
- Заметки к R3: перечень ошибок `GET /runs/{trace_id}` — `400`, `401`, `404`, `503` без недостижимого `403`; `409` publish без видимых reports редактор показывает своим текстом без списка; `403` чужого trace в `docs/specs/admin.md` исправлен на `404` — [s12-r3-notes.md](s12-r3-notes.md).
- R3: `/security-review` и sol (`gpt-6.1-sol`) по ветке `c568338..151a74f` — без high, medium и low. Проба в Excel нашла обход formula guard CSV (medium): Excel режет файл по `;` локали и по TAB и не учитывает кавычки внутри такой ячейки. Теперь apostrophe встаёт и после `;`, TAB, CR, LF (SEC-S9-04), в Excel 0 формул вместо 7 и 3 — [s12-r3-review.md](s12-r3-review.md), [s12-csv-formula.md](s12-csv-formula.md).
- Secret scan (S12-SUPPLY-01): `tools/secret_scan.py` по рабочему дереву и всей истории всех refs, включая разрешения merge и commit messages, — 0 находок вне allowlist из 6 sentinels тестов и документов; находка называет место, правило и SHA-256, но не значение. Workflow `secret-scan.yml`, 113 CLI-тестов, 29 мутаций убиты — [s12-secret-scan.md](s12-secret-scan.md).
- License policy (S12-SUPPLY-01, SEC-S10-06) утверждена оркестратором по поручению владельца для установки владельцем на своей инфраструктуре: `docs/security/s12-licenses/policy.json` v2 — permissive licenses общим списком, copyleft (GPL pglast, LGPL psycopg, MPL dev-инструментов) только у названных пакетов, 7 Python-пакетов без SPDX — по записям `reviewed` с точной версией. Снимок — `license-policy=PASS`, job `verify` перенесён на ubuntu и идёт в `ci_local.py`; 44 новых CLI-теста, 17 мутаций убиты; ADR-001: pglast — GPL-3.0-or-later, не BSD — [s12-license-policy.md](s12-license-policy.md).
- Ревью 2026-10-24 — безопасность коммитов S12, авторизация и IDOR: 10 находок, две закрыты S12-TARGET-05, ещё две — S12-TARGET-06, по 3 и 10 исправлены документы, вариант warning к 3 отклонён с тестом, 6, 7, 8 и 9 закрыты. Заготовки XSS-корпуса и DISC-01b перенесены в S12-WEB-01 часть 3 и S12-DISC-01b — [s12-review-2026-10-24.md](s12-review-2026-10-24.md).
- HTTP log injection и concurrent trace isolation: 17 новых adversarial cases, 46 passed с регрессией на Windows; границы S12-AUDIT-01 — `docs/SECURITY.md` §6.2.
- Advisory audit и SBOM выполнены, Vite/shadcn исправлены; license/CI gate открыт — [s12-supply.md](s12-supply.md).
- Офлайн-проверка audit/SBOM, явной license policy и экспорт всех Python pins: 60 CLI tests passed, snapshot web=522/api=40; утверждение license policy открыто — [s12-supply-check.md](s12-supply-check.md).
- CI workflow: проверка сохранённого snapshot и отдельный fresh-audit со сбором advisories/SBOM; локально оба аудита без advisories, actionlint pass. GitHub-run не выполнен, policy поставки не применяется.
- Частичные результаты: [заголовки API](s12-api-headers.md), [adversarial SQL](s12-sql-adversarial.md). Полный DoD S12 ещё открыт.
- `docs/SECURITY.md` v1: STRIDE дополнен, таблица «угроза → контроль → тест»; adversarial-корпус сверх слайсовых негативных тестов: SQL (multi-statement, `;` в строках, `SELECT … INTO`, DDL/DML в CTE, функции-обёртки, `pg_sleep` в бюджете), параметры (тип, размер, unicode), сортировка (инъекция имени), drill (подмена target/mapping/контракта), сессии, экспорт (обход ACL и бюджета), секреты (утечка в логах/ответах/бэкапе), disclosure policy во всех четырёх путях.
- Заголовки (CSP без inline, HSTS), аудит зависимостей (`uv`, `npm audit`), лицензии, SBOM.
- DoD: корпус зелёный; `/security-review` без high; sol без high; SBOM в артефактах.
- Зависимости: S8, S9, S10.

### S13 — Нагрузка и бюджеты · M
- `docs/PERF.md` по протоколу S0a: ×1M; 5 одновременных пользователей; тяжёлый join без индекса → `timeout`; серия таймаутов → пул восстанавливается ≤ 10 с; `max_concurrency=2` и 5 запросов → очередь и `queue_timeout`; один пользователь не блокирует других (fairness); 3 параллельных экспорта — память; матрица PostgreSQL 16/17/18 для executor-тестов (iMac и Windows).
- DoD: все пороги `ACCEPTANCE.md` pass с p95 и вариативностью; регрессия бюджетов защищена тестом.
- S13a, S13b (2026-10-27): тесты нагрузки на ×1M через отдельный процесс api — `M-POOL`, очередь `max_concurrency=2` с `queue_timeout`, fairness, пять одновременных пользователей, `M-MEM-EXPORT` для одного и трёх экспортов — и parity дефолтов бюджета с `EXEC_PIPELINE.md` §6.1–6.2 и `ACCEPTANCE.md` §7.7. На iMac под чужой нагрузкой — 10 passed, 13 мутаций убиты — [s13-load.md](s13-load.md).
- S13c–S13e (2026-10-28): замеры по протоколу §7 на iMac в покое — все пороги pass, [docs/PERF.md](docs/PERF.md); M-FIRST на Windows на ×100k и ×1M — пороги и правило масштаба pass; матрица PostgreSQL 16/17/18 — на iMac весь API-набор pass на трёх версиях, на Windows падают только бюджеты времени тестов под чужой нагрузкой, и на 16 тоже; grant audit видит привилегию `MAINTAIN` PostgreSQL 17 (SEC-S2C-10) — [s13-load.md](s13-load.md).
- 2026-11-07, решения владельца: ±15 % M-FIRST по серверу — A/B кода S6b и HEAD в одном окне на Windows (`web/tests/mfirst_ab.py`, `ACCEPTANCE.md` §7.6), +3,2 % — pass; клиент к записи S6b — +11,5 %, pass; матрица PostgreSQL засчитана по iMac, executor-тесты на Windows сняты — [docs/PERF.md](docs/PERF.md). Открытых частей DoD S13 нет.
- Зависимости: S8, S9.

### S14a — Упаковка, миграции, бэкап, shutdown · L
- `uv build`; статика frontend через FastAPI или nginx-пример с обязательным ограничением частоты `POST /api/v1/auth/login` по клиенту (S12-AUTH-01, `docs/SECURITY.md` §5.1); systemd-юнит; compose как альтернатива; `.env.example`; `docs/DEPLOY.md` с процедурой восстановления ключа секретов; application-owned graceful shutdown до `server.should_exit` (503 новым, общий drain 30 с для runs/export/active extension asks, затем cancel); retention purge по расписанию; Alembic upgrade/downgrade репетиция на копии; `pg_dump`/restore `assist` + `secrets` доступны после восстановления; экспорт ревизий в Git по cron.
- DoD: restore на чистом кластере + ключ → приложение открывает подключения; SIGTERM во время долгого run и active ask → новые запросы получают 503, незавершённые terminal `cancelled`, процесс завершился ≤ 35 с; purge удаляет `run` старше `keep_days`; чистая установка по `DEPLOY.md` укладывается в 30 минут по протоколу S0a.
- S14a1 (2026-10-28): `M-SHUTDOWN` через console script `sqlplus serve` и сигнал ОС (SIGTERM на iMac, `CTRL_BREAK_EVENT` на Windows) — 503 новым, export отменён через 30 с с HTTP 499, процесс исчез через 30,4–30,7 с, код 0; находка — клиент отменённого по shutdown run получал HTTP 500 `internal`, исправлено в watcher — [s14a-shutdown.md](s14a-shutdown.md).
- S14a2 (2026-10-28): `sqlplus maintenance reap` и `sqlplus maintenance purge` для таймера развёртывания — один проход reaper; пакеты admin purge для `run` и `session`, каждый своей transaction, до конца, с пределом `--max-batches` и без ожидания чужой блокировки; строка canonical JSON на entity сразу после её пакетов; пакет вынесен в `sqlplus.retention`, route S10 зовёт его же. На iMac весь API-набор pass, 6 мутаций убиты — [s14a-maintenance.md](s14a-maintenance.md).
- S14a3a (2026-10-28): HTML shell из процесса `sqlplus serve` — при `SQLPLUS_WEB_ROOT` пути вне `/api` и `/health` отдаются из снимка `web/dist`, сделанного при старте, с профилем `preview.headers` и HSTS по правилу API; файл сборки — по точному пути, отсутствующее под `/assets/` — 404, любой другой путь — `index.html` для клиентского роутера. Шесть браузерных спеков проходят на production-раздаче без Vite preview (69 passed), 10 мутаций убиты — [s14a-web-shell.md](s14a-web-shell.md).
- S14a3b (2026-10-28): `deploy/` — пример env со всеми переменными `config.py` без значений секретов, systemd-юниты `sqlplus serve` и таймеры reap/purge, пример nginx как единственного ingress с ограничением частоты login (HTTP 429), проверки — `tests/test_s14a_deploy.py` и `deploy-check.yml` (`nginx -t`, `systemd-analyze verify`) — [s14a-deploy.md](s14a-deploy.md). Ревью Codex: порядок относительно локального PostgreSQL (high) и бюджет остановки (medium) — в доработке вместе с `sqlplus revisions export-all` и таймерами экспорта ревизий и ночного `pg_dump`.
- S14a3c (2026-10-28): notices поставки для api и `web/dist`, manifest provenance артефактов, состав wheel и sdist, `delivery.yml`; Alembic находит миграции через установленный пакет — [s14a-supply.md](s14a-supply.md). Ревью Codex: 1 high (пакет без текста лицензии в браузерной поставке), 2 medium — в доработке.
- S14a4 (2026-10-29): `docs/DEPLOY.md` — установка на сервер (роль и база, `uv sync --frozen --no-dev`, сборка web, env и ключ, миграции и первый администратор, юниты, nginx и TLS), локальная установка, обновление версии, репетиция миграций на копии, копия и восстановление (с локальным вариантом), ключ секретов и ротация, обслуживание по расписанию, журналы.
- S14a5 (2026-10-29): на iMac по `DEPLOY.md` дословно. `M-INSTALL` — 557 с от первой команды §3.1 до входа через форму (порог 30 мин; машинное время, Mac под чужой нагрузкой). Restore §7.4 на чистом кластере с ключом копии — RTO 157 с на журнале 1 000 000 runs, сессия до копии — 401, проверка подключения 200. Тот же файл с другим ключом — 503 `secrets.unavailable`. §6 на копии: `upgrade`/`downgrade -1`/`upgrade` и сверх того `downgrade base` — [s14a-install.md](s14a-install.md).
- Открытая часть: доработки S14a3b и S14a3c по ревью, затем `DEPLOY.md` под них (таймеры копии и экспорта ревизий, бюджет остановки); ручной повтор `M-INSTALL` — в S15; active ask при shutdown — X1.
- Зависимости: S12, S13.

### S14b — CI, наблюдаемость, runbooks · M · `opus-high`
- CI — только локальный `ci_local.py` (решение владельца 2026-10-28: бюджета на GitHub Actions нет), job в `.github/workflows`: `ruff`, `mypy`, pytest с PostgreSQL 16 service, `npm run build`, Playwright, аудит зависимостей и лицензий; Node остаётся 24 LTS до RC.
- Метрики запусков по `status`/`error_class`/подключению, `/health/ready` проверяет пул `assist` и миграции; алерты §10; `docs/OPS.md`: runbooks (пул исчерпан, `assist` недоступен, ключ скомпрометирован, цель недоступна), репетиция RPO 24 ч / RTO 2 ч с замером.
- DoD: CI зелёный на чистом раннере — полный прогон `ci_local.py --runner linux` PASS, каждый job в свежем контейнере ubuntu 24.04; RTO-репетиция уложилась в 2 ч и задокументирована; каждый алерт воспроизведён вручную один раз.
- S14b1 (2026-10-28): `sqlplus maintenance metrics` и `sqlplus maintenance alerts` вне процесса api — runs по подключению, kind, status и классу ошибки за окно по часам `assist`, три алерта §10 с `unknown` без журнала на head; runbooks `docs/OPS.md` — [s14b-ops.md](s14b-ops.md). Ревью Codex: 1 high (порядок отзыва sessions в runbooks восстановления и компрометации), 5 medium — в доработке.
- Открытая часть: доработки S14b1; юниты алертов и уведомителя в `deploy/`; CI-workflow (S14b2); ручное воспроизведение алертов на iMac. Репетиция RTO — в S14a5: 157 с ([s14a-install.md](s14a-install.md)).
- Зависимости: S14a.

### S15 — Release candidate · M · **R4: sol финальная сверка**
- Чистая установка на iMac по `DEPLOY.md`, Northwind, три эталонных отчёта через UI, полный прогон `ACCEPTANCE.md` вручную и Playwright.
- Документация: `README.md` (5-минутный старт), `docs/AUTHORING.md`, `docs/ADMIN.md`, `docs/USER.md`, `CHANGELOG.md`, `docs/V2_GAPS.md` (тенанты как изменение модели, OIDC, keyset, чувствительные параметры, RLS, планировщик, NL-интеграция если X1 не сделан), тег `v1.0.0-rc1`.
- DoD: acceptance на iMac 100 % pass; sol без high; после PASS полного CI оркестратор ставит annotated-тег без криптоподписи и отправляет его вместе с main (решение владельца от 2026-11-14 — ниже).
- S15 (2026-11-11/14): версия `1.0.0rc1` / `1.0.0-rc1`, полный `ci_local.py --runner linux` PASS и push. На iMac по коду `8c8aea0`: API-набор 2041 passed, 4 skipped; web-e2e 328 passed — все носители строк §9–§10, включая три эталона через UI на Northwind. Повтор `M-INSTALL` по `DEPLOY.md` §3 — 73 с. R4 sol — три прохода: 2 high, 1 medium, 1 low и затем 1 high, 1 medium, 1 low исправлены, третий проход — без находок ([s15-r4-review.md](s15-r4-review.md), [s15-acceptance.md](s15-acceptance.md)).
- Решения 2026-11-14, по поручению владельца: третий проход R4 на high засчитан; повтор `M-INSTALL` скриптом засчитан; тег `v1.0.0-rc1` ставит оркестратор, annotated без криптоподписи; worktree агентов удалены, ветки оставлены ([s15-acceptance.md](s15-acceptance.md), «Решения»).
- `M-FIRST` iMac, 2026-11-16, `3d24775`: evidence записаны, 1 passed / 1 failed. Абсолютные пороги и масштаб пройдены; повтор клиента ×100k 289 → 1628 мс не прошёл ±15 %. Причина двух клиентских выбросов не установлена; диагностический запуск не начался из-за занятого Mac ([docs/PERF.md](docs/PERF.md)).
- `M-FIRST` iMac, 2026-11-17, `eb79a1b`: после инструментированной диагностики штатный S13 — 1 passed, exit 0, 73 с. ×100k 271/44 мс, ×1M 284/42 мс; клиент −6,0 % к сохранённой первой записи S6b, пороги и масштаб pass. UI-7 закрыт, дата `CHANGELOG.md` — 2026-11-17. Причина прежних выбросов не установлена, они не воспроизвелись; старый failed evidence сохранён ([docs/PERF.md](docs/PERF.md)).
- S15 закрыт 2026-11-17: полный CI по `cf2234d`, run `SQLplus_20261117-032344` — 10 из 10 jobs, 58 passed, 0 failed, 0 uncovered; SSH-маркер и CLI exit 0, штамп PASS совпадает с деревом коммита. Main и annotated-тег `v1.0.0-rc1` на `cf2234d` отправлены в origin атомарно. `OnFailure=` остаётся проверкой первого Linux-развёртывания владельца ([s15-acceptance.md](s15-acceptance.md)).
- Зависимости: S14b.

## Ревью-точки

| Точка | Когда | Кто | Что |
|---|---|---|---|
| R1 | конец S1a | Astra xhigh | контракты, модель, конвейер, security-инварианты, экраны — **до любого кода** |
| R1b | S1c | targeted self-review | соответствие контрактов результатам проб, kill-criteria ADR; accuracy, coverage, evidence, plan consistency, format |
| R2 | конец S7a | `/cxkm` | diff вертикального среза |
| R3 | конец S12 | `/security-review` + sol | threat model и adversarial-корпус |
| R4 | конец S15 | sol xhigh | документация, границы v1, готовность |

## Риски и митигации

| Риск | Митигация | Слайс |
|---|---|---|
| Пробы опровергают контракт (cancellation, byte_cap, AG Grid) | Пробы до кода; S1c переписывает контракты; kill-criteria ADR | S1b, S1c |
| Frontend поглощает время владельца | 7 экранов заморожены, metadata-driven отчёт, типы из OpenAPI, ИИ-writer, Playwright | S1a, S5–S7 |
| Токенизатор/`pglast` пропускает не-SELECT | корпус S1b → тесты S3a; `READ ONLY` и минимальные grants как вторая и третья линии; adversarial S12 | S3a, S2c, S12 |
| Автор как privileged principal исследует лишнее | подключения по зонам данных, `connection_acl`, grant audit, журнал | S2c, S10 |
| Бюджеты не спасают CPU цели | `statement_timeout`, `max_concurrency`, очередь, fairness-тест | S3b, S13 |
| TypeScript 7 не даёт нужный language service | S1c выбрал и закрепил TypeScript 6.0.3; пересмотр только отдельным решением | S1b, S1c, S5a |
| Схема цели меняется под опубликованным отчётом | `schema_fingerprint`, `schema_drift` в журнале и каталоге | S3b, S10 |
| Секреты утекают или теряются | write-only AEAD envelope, тест-grep, `secrets rotate`, репетиция восстановления ключа | S2c, S14a |
| Оценка оставшейся работы оптимистична | S1c пересчитал 21 слайс в 28,5–48,5 дня и добавил 20 % резерва: 35–59; M/L дробятся на проверяемые scoped-коммиты | S1c |
| Внешний NL-сервис меняет контракт | версия в URL, стаб в тестах, трек X1 вне релиза | X1 |

## Журнал

- 2026-10-05 — S9a: серверная часть экспорта. `POST /reports/{slug}/export` отдаёт потоковый CSV published-ревизии под `export_budget`: права `can_view` + `can_export` + `export_allowed`, disclosure policy, CSV-правила `docs/EXEC_PIPELINE.md` §13 с защитой от formula injection, preflight по `byte_cap` до первого байта, `run.kind=export`, отмена при разрыве, финальная `completeness` в `GET /runs/{trace_id}`. Доказательства — `api/tests/test_export_s9a.py` (в том числе 200 001 строка источника → 200 000 строк данных и `truncated`, память процесса в пределах baseline + 100 МиБ на этом наборе). S9 не завершён: кнопка, уведомление по статусу и приёмка UX-6 через интерфейс — S9b; замеры ×1M — S13/S15. Сделан вне контроллера MyFlow, проверки шли на iMac.
- 2026-10-05 — S8 завершён: сервер drill (S8a: `POST /reports/{slug}/drill`, descriptors связей в строках результата), экран (S8b: ячейки-ссылки, меню, `path`, breadcrumb, Back) и приёмка (S8c). `web/tests/report-drill-acceptance.spec.ts` доказывает UX-3, UX-4 и клавиатурный drill UI-5 на носителях `_s8`, которые спек создаёт через API со связями §4.1–§4.2 и в конце снимает с публикации; создание связей редактором доказано в S7b. Продуктовый код S8c не менял. S8a, S8b и S8c сделаны вне контроллера MyFlow, проверки шли на iMac. Далее S9.
- 2026-10-04 — S7b завершён: вкладки «Связи» (S7b1) и «Права доступа» (S7b2) редактора, предусловие `PUT /acl` (ACL1), экран истории ревизий с diff и откатом (S7b3) и приёмка (S7b4). `web/tests/authoring-links-acceptance.spec.ts` доказывает связи канона через редактор связей и три контроля DoD на носителях `_s7b`, которые спек создаёт через API без связей и после проверок снимает с публикации через UI Retire, восстанавливая ACL. S7b3 и S7b4 сделаны вне контроллера MyFlow, проверки шли на iMac. Далее S8.
- 2026-10-04 — S7a завершён: `web/tests/authoring-acceptance.spec.ts` доказывает UX-1/UI-9 и DoD negatives; helpers переиспользованы без правки существующих specs. Отчёты `_ui` в Northwind без связей; после проверок UI Retire и восстановление ACL. Исправлено выравнивание строк publication под кнопками; снимки light/dark/mobile находятся в docs/img и перезаписываются только с `SQLPLUS_UPDATE_SCREENSHOTS=1`. Далее LOC1, затем S7b.
- 2026-09-12 — S1c завершён: 17 расхождений пяти spike README сведены в `docs/EVIDENCE.md` и перенесены в контракты. Выбраны TypeScript 6.0.3 и `argon2-cffi-bindings==25.1.0`; `reaper_grace_ms=5000` сохранён; S14a повышен M→L. ADR-C2=4, ADR-C5=5, Custom axis B=114; kill не сработал, GO на S2a. Остаётся 1 S + 16 M + 4 L: 28,5–48,5 дня номинально, 35–59 с резервом. R1b — targeted self-review по accuracy, coverage, evidence, plan consistency и format.
- 2026-09-12 — S1aR завершён: полный R1 Astra xhigh и focused verification PASS; 13 findings исправлены, R1-A07 отложен до реализации S6b/S7a с причиной и blocking DoD выше. CONTRACTS_INDEX: 51 endpoint, 19 таблиц/189 полей. Mac: env 13/13, DDL 38/38, pytest 144 passed/1 Windows skip; локальный Windows-specific test 1 passed. Доказательства — docs/reviews/REVIEW_astra_R1.md. Следующий слайс S1b1; product code до S1c запрещён.
- 2026-09-12 — по новому указанию владельца R1 выполняет Astra xhigh; локальное окружение WSL/Docker не разворачивать, проверки Unix выполнять на Mac. Решения по контрактам и экранам делегированы оркестратору; evidence gate S1c остаётся обязательным.
- 2026-09-12 — подготовка S1aR: F-S0a-16 — S2c проверяет зависимость connection ACL, полный HTTP save/preview перенесён в S4a без ослабления отрицательного и положительного контроля; S3b согласован с `M-CANCEL` (прекращение выполнения, отсутствие транзакции, reuse того же пула ≤ 5 с). R1 ещё не пройден.
- 2026-09-10 — план v2 после решений владельца (FastAPI + React, `assist`, авторство в интерфейсе, Northwind, без Docker). `archive/plan_v2.md`.
- 2026-09-10 — план v3 по третьему проходу sol (`docs/reviews/REVIEW_sol.md`): S0 и S1 разделены (acceptance / среда / данные; контракты → R1 → пробы → evidence gate), код продукта только после R1b; исправлены рёбра (S5b ← S4a, S8 ← S7b, владелец расширений — S10); NL вынесен в опциональный трек X1 вне критического пути; threat model перенесён в S1a; крупные слайсы разбиты (27 + X1); DoD переписаны под протоколы измерений S0a; оценка 45–70 дней с пересчётом после S1c. Следующий шаг — S0a.
