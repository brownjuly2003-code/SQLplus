# SQLplus — архитектурное решение v3

Статус: **принято** 2026-09-10 (v3 после третьего прохода sol по v2; v2 → v3 без изменения решений владельца).
История: v1 (SQLPage) — `archive/ARCHITECTURE_v1.md`; v2 — `archive/ARCHITECTURE_v2.md`; ревью — `docs/reviews/REVIEW_sol.md` (три прохода), `docs/reviews/REVIEW_grok.md`; ресёрч — `archive/astra.md`; выбор платформы — `docs/ADR-001-platform.md`.

## 0. Решения владельца (неизменны с v2) и что уточнила v3

| # | Решение владельца | Уточнение v3 |
|---|---|---|
| 1 | FastAPI-backend + React-frontend; SQLPage и Metabase сняты | — |
| 2 | Control plane — отдельная база `assist` + реестр подключений | Добавлены ACL подключений и write-only секреты с версионированным шифрованием |
| 3 | Авторы пишут SQL в интерфейсе; ревизии неизменяемы | Введён изменяемый **draft-workspace** и атомарная операция **seal** → immutable aggregate (ревизия + её параметры, колонки, связи) |
| 4 | Современный интерфейс по проверяемым критериям | — |
| 5 | PostgreSQL 16 службой Windows + Postgres.app на iMac, без Docker | — |
| 6 | Northwind + размножение | Northwind не хранится в репо (Ms-PL): скрипт скачивает и ставит license notice |
| 7 | Роли admin / author / viewer | Автор признан **привилегированным data principal** (§7); права разделены на view/export/edit/publish/manage_acl и на использование подключения |
| 8 | v1: одна установка, N подключений, без тенантов | Обещание «тенант без смены модели» снято: тенант в v2 потребует `tenant` + membership + tenant-scoped ключи (§11) |
| 9 | NL_SQL_new — отдельный сервис, опция | Убран с критического пути: в ядре только схема `extension`, маршрут и тест отсутствующего сервиса; интеграция — независимый трек |
| 10 | Кода до утверждения архитектуры и плана нет | Порядок: контракты → R1 → одноразовые spikes (не продукт) → evidence gate → реализация |

Полный список правок v3 по дефектам sol — `docs/reviews/REVIEW_sol.md`, проход 3, и журнал `plan.md`.

## 1. Решение в одном абзаце

SQLplus — **metadata-driven data application над PostgreSQL** для команды, где часть аналитиков пишет SQL, а часть только пользуется отчётами.
Авторы описывают отчёт в интерфейсе: SQL с типизированными параметрами, колонки, связи «клик по строке → дочерний отчёт»; публикация запечатывает всё это в неизменяемую ревизию. Пользователи без SQL открывают каталог, фильтруют, видят таблицу или график, проваливаются по связям, возвращаются назад с сохранённым состоянием, выгружают CSV.
Метаданные, права и журнал запусков живут в собственной базе `assist`; данные читаются из целевых PostgreSQL через read-only подключения с бюджетами по строкам, байтам и времени. Backend на FastAPI исполняет отчёты и охраняет границу; frontend на React показывает всё в одном metadata-driven интерфейсе. Внешний NL-сервис подключается как опция через точку расширения (§9); в v1 реализован только реестр расширений, сам прокси — трек X1, не сделан ([V2_GAPS.md](V2_GAPS.md)).

## 2. Компоненты

```
┌────────────────────┐  HTTPS/JSON  ┌──────────────────────────┐   psycopg pool (rw)  ┌──────────────────┐
│ sqlplus-web        │ ───────────▶ │ sqlplus-api  (FastAPI)   │ ───────────────────▶ │ PostgreSQL       │
│ React + TS (SPA)   │ ◀─────────── │  auth · catalog · exec   │                      │  db: assist      │
│ AG Grid · ECharts  │   OpenAPI    │  drill · export · admin  │   psycopg pools (ro) │  (control plane) │
└────────────────────┘              │  ext (опция)             │ ───────────────────▶ ┌──────────────────┐
                                    └──────────────────────────┘                      │ Target PG 16+ #1 │
                                                │ HTTP (опция, отдельный трек)         │ Target PG 16+ #N │
                                                ▼                                      └──────────────────┘
                                    ┌──────────────────────────┐
                                    │ NL-сервис (внешний)      │
                                    └──────────────────────────┘
```

| Компонент | Технологии (версии — ADR-001) | Ответственность |
|---|---|---|
| `sqlplus-api` | Python 3.13, FastAPI, Pydantic v2, psycopg 3 + psycopg_pool, Alembic, argon2-cffi, pglast, `uv` | Auth и сессии; каталог, draft-workspace и seal; governed-исполнение; drill-валидация; экспорт; admin; контракт расширений; OpenAPI |
| `sqlplus-web` | Vite, React, TypeScript, Tailwind + shadcn/ui, AG Grid Community, ECharts, TanStack Query + Router, CodeMirror 6, `openapi-typescript`, Playwright | 7 экранов; один metadata-driven экран отчёта; состояние в URL; типы из OpenAPI |
| `assist` | PostgreSQL 16, Alembic-миграции из `sqlplus-api` | Пользователи, сессии, подключения, ACL, отчёты, drafts, ревизии, публикации, запуски, расширения |
| Целевые БД | PostgreSQL 16–18, read-only роль от админа цели | Данные. SQLplus не требует DDL и объектов в целевой базе |
| NL-сервис | внешний | Опция. Контракт §9 |

## 3. Модель control plane (`assist`)

### 3.1 Identity и доступ

| Таблица | Ключевые поля |
|---|---|
| `app_user` | `id`, `login`, `display_name`, `role` (`admin`/`author`/`viewer`), `password_hash` (argon2id), `password_changed_at`, `is_active`, `failed_attempts`, `locked_until`, `created_at` |
| `session` | `id`, `user_id`, `token_hash`, `csrf_hash`, `created_at`, `last_seen_at`, `expires_at`, `idle_expires_at`, `revoked_at`, `ip`, `user_agent` |
| `connection` | `id`, `name`, `host`, `port`, `dbname`, `username`, `sslmode`, `secret_provider` (`local_aead`/`env`), `secret_payload` (versioned AEAD envelope: `key_version`, nonce, ciphertext, tag; **write-only**), `default_budget` jsonb, `max_concurrency`, `is_active`, `grant_audit` jsonb (§7) |
| `connection_acl` | `connection_id`, `role` или `user_id`, `can_use` (preview/авторство на этом подключении) |
| `report_acl` | `report_id`, `role` или `user_id`, `can_view`, `can_view_pii`, `can_export`, `can_edit`, `can_publish`, `can_manage_acl` |

Инварианты: viewer видит только published; `can_edit` не даёт `can_publish`; использовать подключение для preview/публикации можно только с `connection_acl.can_use`; `secret_payload` не возвращается ни одним эндпоинтом и не пишется в логи (тест-grep).

### 3.2 Отчёты: draft-workspace и immutable aggregate

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `report` | каталог | `id`, `connection_id`, `slug`, `title`, `description`, `folder`, `owner_id`, `published_revision_id`, `created_at` |
| `report_draft` | **изменяемое** рабочее пространство (одно на отчёт) | `report_id`, `version` (optimistic lock), `sql_text`, `visualization`, `chart_config`, `sort_contract` jsonb, `budget` jsonb, `export_budget` jsonb, `export_allowed`, `base_revision_id`, `updated_by`, `updated_at`, `last_preview_at`, `schema_fingerprint` |
| `draft_parameter` / `draft_column` / `draft_link` | дети draft, изменяемые | как у ревизии ниже |
| `report_revision` | **immutable aggregate** после seal | `id`, `report_id`, `revision_no`, `sql_text`, `sql_hash`, `bind_sql` (после rewrite `:name`→bind), `visualization`, `chart_config`, `sort_contract`, `budget`, `export_budget`, `export_allowed`, `param_contract_hash`, `schema_fingerprint`, `sealed_by`, `sealed_at`, `note` |
| `revision_parameter` | `revision_id`, `name`, `pg_type`, `ui_type`, `required`, `default_value`, `allowed_values`, `sensitivity`, `position` |
| `revision_column` | `revision_id`, `name`, `pg_type`, `label`, `format`, `visible`, `sortable`, `is_link_trigger`, `sensitivity`, `position` |
| `revision_link` | `revision_id` (source), `trigger_column`, `target_report_id`, `target_param_contract_hash`, `mapping` jsonb, `label`, `mode` |
| `publication_event` | append-only | `id`, `report_id`, `revision_id`, `action` (`publish`/`retire`), `actor_id`, `at`, `idempotency_key`, `note` |

Инварианты:
- **Seal** = одна транзакция: валидация draft (§4.1–4.3), копирование draft и детей в `report_revision` + `revision_*`, вычисление `sql_hash`, `param_contract_hash` (имена, типы, required параметров), `schema_fingerprint` (имена и типы колонок из последнего preview). Триггеры запрещают `UPDATE`/`DELETE` на `report_revision` и всех `revision_*`. Правка = новый draft (копия из ревизии через `base_revision_id`) → новый seal.
- **Публикация** = `publication_event(publish)` + `report.published_revision_id` + `retire` предыдущей, с `idempotency_key`; конфликт версий draft → 409.
- **Sort contract** (§4.3) обязателен для seal; колонки результата должны иметь уникальные явные имена.
- **Совместимость drill**: `revision_link.target_param_contract_hash` фиксирует контракт параметров цели на момент seal источника. Публикация новой ревизии цели с другим `param_contract_hash` **блокируется**, пока существуют опубликованные источники, ссылающиеся на старый контракт; UI показывает, какие связи надо обновить.
- `sensitivity` параметров в v1 только `none` (CHECK).

### 3.3 Запуски и прочее

| Таблица | Ключевые поля |
|---|---|
| `run` | `trace_id`, `user_id`, `revision_id` (или `draft_id` для preview), `connection_id`, `kind` (`view`/`preview`/`drill`/`export`/`ext`), `params_hash`, `budget` jsonb, `status` (`running`/`succeeded`/`failed`/`cancelled`/`aborted`), `completeness` (`complete`/`complete_empty`/`truncated`, NULL пока не succeeded), `started_at`, `deadline_at`, `finished_at`, `row_count`, `byte_count`, `duration_ms`, `error_class`, `sql_hash`, `schema_fingerprint_seen` |
| `extension` | `id`, `kind` (`nl`), `name`, `base_url`, `auth_ref` (write-only, как секреты), `enabled` |
| `git_export` | `revision_id`, `exported_at`, `path` |
| `retention_policy` | `entity` (`run`/`session`), `keep_days` |

Инварианты `run`: строка создаётся до исполнения со `status='running'` и `deadline_at`; терминальное обновление условное (`WHERE status='running'`), поэтому reaper (`aborted` для `now() > deadline_at + grace`) не гоняется с нормальным завершением. Если `assist` недоступен, запуск **не начинается** (fail-closed).

## 4. Что такое отчёт и как он исполняется

### 4.1 Плейсхолдеры и валидация SQL
- Автор пишет `:name`. Перед парсингом **токенизатор** (не regex) проходит SQL, различая строки `'…'`, идентификаторы `"…"`, комментарии `--`/`/* */`, dollar-quoted `$$…$$`/`$tag$…$tag$` и `::cast`; только вне них `:name` заменяется на bind-плейсхолдер драйвера. Результат хранится как `bind_sql`.
- `pglast` парсит `bind_sql`; проверка **рекурсивная по AST**: ровно один statement; корень `SelectStmt`; в CTE и подзапросах нет `InsertStmt`/`UpdateStmt`/`DeleteStmt`/`MergeStmt`; нет `SELECT … INTO`, `FOR UPDATE/SHARE`, `COPY`, `LOCK`, set-config функций из deny-list (`set_config`, `pg_sleep` по бюджету не запрещён, но учитывается таймаутом).
- Валидация — защита от ошибок автора, не sandbox (§7).

### 4.2 Конвейер `POST /reports/{slug}/run`
1. **Guard**: сессия (не revoked, не idle-expired) → CSRF → пользователь → `report_acl.can_view` → published-ревизия (`preview` — draft, только `can_edit` + `connection_acl.can_use`).
2. **Параметры**: тип через psycopg-адаптеры по `pg_type`, `required`, `allowed_values` → `invalid_parameter` (400, имя параметра).
3. **Обёртка**: `SELECT <visible cols с маскированием §7> FROM (<bind_sql>) AS q ORDER BY <sort_contract> LIMIT :cap+1 OFFSET :off`. SQL автора не модифицируется.
4. **Исполнение**: соединение из пула подключения (semaphore `max_concurrency`, очередь с таймаутом `queue_timeout_ms`); `BEGIN READ ONLY`; `SET LOCAL statement_timeout/lock_timeout/idle_in_transaction_session_timeout`; серверный курсор, чтение батчами по 500 строк; **cancellation watcher**: разрыв HTTP-клиента → `pg_cancel_backend`-эквивалент через `connection.cancel()` из отдельной задачи, соединение возвращается в пул чистым.
5. **Бюджет байт**: `byte_cap` считается по **сериализованному** представлению (UTF-8 JSON) инкрементально по батчам; отдельный `cell_cap` (по умолчанию 64 KB) обрезает одну ячейку с маркером `…[truncated]`; превышение `byte_cap` → `completeness=truncated`, страница отдаётся тем, что успело влезть. Ответ стримится (NDJSON или chunked JSON), полная страница в памяти не материализуется.
6. **Schema drift**: описание курсора сравнивается с `schema_fingerprint` ревизии; несовпадение → `error_class=schema_drift`, отчёт помечается в каталоге, админ видит в журнале.
7. **Результат**: `{trace_id, columns[], rows[], page{offset,size}, completeness, stats{duration_ms,row_count,byte_count}, links[]}`; терминальный `run` через условный `UPDATE`.

Классы ошибок: `invalid_parameter`, `denied`, `sql_rejected`, `timeout`, `byte_cap`, `queue_timeout`, `schema_drift`, `connection`, `driver`, `cancelled`.

### 4.3 Sort contract и пагинация
- `sort_contract` = упорядоченный список `{column, direction, nulls}` + **обязательный** tie-breaker из `key_columns` (тоже с direction/nulls). Все колонки — из результата с уникальными явными алиасами (проверка по описанию курсора на preview: дубликаты и `?column?` → seal запрещён).
- Уникальность `key_columns` не доказывается для произвольного SELECT: на preview выполняется эвристика `count(*) = count(DISTINCT (k1,…))` на выборке preview-бюджета; результат показывается автору как предупреждение, не гарантия. Документированное ограничение: при изменяемых данных между OFFSET-страницами snapshot меняется; `complete` относится к странице, не к набору. Keyset — v2.
- Пользовательская сортировка — только колонки с `sortable=true`, всегда с добавлением tie-breaker.

## 5. Drill-down и состояние в URL
- Клик по ячейке `is_link_trigger` → frontend формирует переход по `revision_link.mapping`; backend на `kind='drill'` проверяет пару (source revision published, target report published, `target_param_contract_hash` совпадает с текущей ревизией цели), иначе `denied`.
- URL: `slug`, параметры, `sort`, `offset`, `path` (стек ≤ 5 шагов). Back и breadcrumb — из URL. Только `sensitivity='none'`-значения (v1: все параметры).
- NULL в ключе → без ссылки; несколько связей → меню.

## 6. Авторство
- Draft-workspace: SQL (CodeMirror 6), параметры, **предпросмотр** (`kind=preview`, уменьшенный бюджет, только на подключениях с `can_use`), автозахват колонок и `schema_fingerprint`, правка метаданных колонок, `sort_contract`, визуализация, связи (с проверкой контракта цели), ACL (только `can_manage_acl`).
- Optimistic lock по `report_draft.version` (409 при конфликте); `idempotency_key` на seal/publish.
- Seal → ревизия; publish → событие; история ревизий с diff; откат = draft из старой ревизии → seal → publish.
- Экспорт/импорт в Git-формат — резерв.

## 7. Безопасность

- **Граница — привилегии роли подключения и backend.** Автор с `can_use` на подключение — **привилегированный data principal**: он может выполнить любой SELECT и вызвать любую функцию, доступную роли (joins, inference, тяжёлые вычисления). Следствия: (а) роли подключений выдаются по зонам данных, подключение = зона; (б) grants минимальны: `CONNECT`, `USAGE` на нужные схемы, `SELECT` на нужные таблицы, `REVOKE EXECUTE` на пользовательские функции по умолчанию, `REVOKE TEMP`; (в) при добавлении подключения backend делает **grant audit** (каталоги `pg_class`/`pg_proc`/`information_schema`: список схем/таблиц/функций, доступных роли, флаги `superuser`, `createdb`, `TEMP`) и показывает админу; подключение с write-привилегиями помечается предупреждением, а не отклоняется по ложному capability-тесту.
- `BEGIN READ ONLY` всегда; это блокирует DML/DDL в транзакции, но **не** является sandbox для всех побочных эффектов (dblink, `pg_notify`, функции с внешними вызовами) — отсюда минимизация `EXECUTE`.
- Бюджеты: `statement_timeout`, `lock_timeout`, `row_cap`, `byte_cap`, `cell_cap`, `max_concurrency` на подключение, `max_concurrent_runs` на пользователя, `queue_timeout_ms`; общий дедлайн запроса включая очередь.
- **Disclosure policy** (единая для view, drill, export, preview): `secret` — никогда не возвращается (заменяется `***`); `pii` — маскируется, если у пользователя нет `report_acl.can_view_pii`; маскирование применяется в обёртке SELECT (§4.2 шаг 3) **до** сериализации, `byte_cap` считается после маскирования; `pii`/`secret` не могут быть `is_link_trigger`, не попадают в URL.
- **Auth state machine**: argon2id; `failed_attempts`/`locked_until` (5 попыток → 15 мин); сессия ротируется при login; idle expiry и absolute expiry; `revoked_at` при logout, `logout-all`, деактивации пользователя, смене пароля или роли; CSRF: токен, привязанный к сессии (`csrf_hash`), обязателен на всех изменяющих запросах; cookie `HttpOnly; Secure; SameSite=Lax`.
- **Секреты подключений**: `secret_provider` + `secret_payload` (AEAD envelope с `key_version`); ключ из `SQLPLUS_SECRET_KEY`; ротация — CLI `secrets rotate` (перешифровка всех payload новой версией); backup `assist` без ключа бесполезен — процедура восстановления ключа входит в `DEPLOY.md` и репетируется.
- **Bootstrap/recovery**: CLI `admin create` для первого admin; сброс пароля — admin выдаёт одноразовую ссылку; компрометация ключа — `secrets rotate` + `sessions revoke-all`; аварийное отключение всех сессий — CLI.
- Заголовки (CSP без inline, HSTS в prod), аудит зависимостей и лицензий в CI, SBOM.
- Per-user RLS в целевой БД — не в v1.
- Threat model (STRIDE) и security-инварианты фиксируются **в S1 до кода** (`docs/SECURITY.md` v0), негативные тесты добавляются в каждом слайсе, финальный adversarial-аудит — S12.

## 8. Frontend: критерии «современного интерфейса» (проверяемо)

| Критерий | Проверка |
|---|---|
| Плотная таблица с серверной подгрузкой | AG Grid Community Infinite Row Model + block datasource; unknown row count, reset при смене сортировки, отмена устаревших запросов, truncated-семантика — проверяются spike'ом в S1b, не в S6 |
| Состояние в URL | Открыть ссылку в новой вкладке → тот же экран |
| Темы light/dark/system | shadcn tokens; скриншоты |
| Командная палитра `Ctrl+K` | Playwright |
| Клавиатурная навигация | AG Grid keyboard nav; фокус форм |
| Честные состояния: пусто, обрезано, таймаут, нет прав, неверный параметр, drift | по одному тесту |
| Отклик: первая страница по протоколу бенчмарка `ACCEPTANCE.md` (железо, warm-up, p95) | Playwright timing |
| Доступность AA, aria | axe |
| Один metadata-driven экран отчёта | новый отчёт без деплоя |

Избегаем: Next.js/RSC, Redux, GraphQL, CSS-in-JS, свой design system, AG Grid Enterprise, экраны на отчёт, бизнес-логика в клиенте.

## 9. Точка расширения NL (опция, вне критического пути)
- В ядре: таблица `extension`, маршрут `/api/ext/{kind}/…` за guard, вкладка «Спросить», которая видна только при `enabled`, и тест «сервис отсутствует → остальной продукт работает».
- Интеграция (прокси к внешнему сервису по контракту `POST {base_url}/v1/ask`, «сохранить как черновик») — независимый трек `X1` в `plan.md`, не входит в релиз-кандидат.
- Никаких общих пакетов; версия контракта в URL.

## 10. Среда, деплой, эксплуатация
- **Разработка**: Windows — PostgreSQL 16.15 службой (EDB); базы `assist` и `northwind` в одном кластере; Python 3.13 через `uv`; Node 24 LTS (baseline не меняется до RC). Без Docker и WSL.
- **Чистые прогоны**: iMac — Postgres.app 16, те же скрипты.
- **Прод**: checkout тега, `uv sync --frozen --no-dev` в `api/.venv` и `npm run build` в `web/dist`; `sqlplus serve` за nginx как единственным ingress (TLS, лимит частоты login), systemd-юниты и таймеры maintenance — `deploy/`, процедура — `docs/DEPLOY.md`. Wheel и sdist (`uv build`) — проверяемые артефакты поставки с notices и provenance, установка по ним в v1 не описана. Compose отклонён владельцем 2026-10-28. Alembic upgrade/downgrade репетируются на копии (`docs/DEPLOY.md` §6).
- **Graceful shutdown**: на SIGTERM новые запуски отклоняются (503), активные получают до `drain_timeout` (30 с), затем `cancel` → `status=cancelled`; экспорты — так же.
- **Наблюдаемость и SLO**: `/health/live`, `/health/ready` (пул `assist`, миграции применены); метрики запусков по `status`/`error_class`/подключению; алерты: доля `timeout` > 10 % за 15 мин, очередь > `queue_timeout`, `assist` недоступен; runbook в `docs/OPS.md`. RPO для `assist` — 24 ч (`pg_dump` ночью + экспорт ревизий в Git), RTO — 2 ч (репетируется в S14).
- **Retention**: `run` — 180 дней, `session` — 30 дней после истечения; колонки `session.ip` и `session.user_agent` в v1 не заполняются (найдено в S14a3b), а заполненные удалялись бы вместе с сессией; purge-задача; доступ к журналу — только admin.
- **CSV**: UTF-8 с опциональным BOM, `numeric` как текст без экспоненты, timestamps в ISO 8601 с указанием TZ, arrays/`bytea` как текстовое PG-представление, защита от formula injection (префикс `'` для `=`, `+`, `-`, `@`), маскирование по disclosure policy; финальная completeness экспорта доступна по `GET /runs/{trace_id}` (стрим не может сообщить её заранее).

## 11. Границы v1 и v2
В v1 нет: тенантов, чувствительных параметров, per-user RLS, keyset-пагинации, планировщика, сохранённых видов, пивота, OIDC, реальной NL-интеграции.
Тенанты в v2 потребуют `tenant`, membership, tenant-scoped уникальности (`slug`, `login`), tenant-scoped ACL и `tenant_id` в `session`/`extension` — это изменение модели, оно не «бесплатно».

## 12. Что проверяется одноразовыми spikes до реализации (S1b; код spikes не входит в продукт)

| Предположение | Проба |
|---|---|
| Токенизатор `:name` + `pglast` рекурсивная валидация | корпус ≥ 40 кейсов: строки, комментарии, `$$`, `::cast`, `:name` внутри строк, DML в CTE, `SELECT INTO`, `FOR UPDATE`, multi-statement, unicode |
| psycopg: `BEGIN READ ONLY` + `SET LOCAL` + серверный курсор + `connection.cancel()` из другой задачи | Northwind |
| Отмена при разрыве **HTTP**-клиента | минимальный ASGI-сервер + сокет-клиент, обрыв во время долгого запроса, проверка `pg_stat_activity` и возврата соединения в пул |
| `byte_cap`/`cell_cap` на огромной ячейке (`repeat('x', 50e6)`) | память процесса не растёт выше порога |
| AG Grid Infinite Row Model: unknown row count, reset при sort, отмена устаревших блоков, truncated | мини-приложение на 100 строк |
| Northwind PG: типы, объёмы, скрипт размножения до 1M | S0 |
| Тулчейн: Python 3.13 wheels для psycopg/pydantic-core на Windows и macOS Intel; TypeScript 6 vs 7; Vite 8 | сборка «hello world» обоих проектов на обеих машинах |
