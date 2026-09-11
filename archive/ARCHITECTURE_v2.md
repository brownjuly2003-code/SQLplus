# SQLplus — архитектурное решение v2

Статус: **принято** 2026-09-10 (v2 после ответов владельца, `archive/answers.txt`).
История: v1 (SQLPage-runtime) — `archive/ARCHITECTURE_v1.md`; ревью v1 — `docs/REVIEW_sol.md` (два прохода codex sol), `docs/REVIEW_grok.md` (grok-4.6); ресёрч готовых решений — `archive/astra.md`; выбор платформы с взвешенной матрицей — `docs/ADR-001-platform.md`.

## 0. Решения владельца, на которых стоит v2

| # | Решение | Следствие |
|---|---|---|
| 1 | Python-backend (FastAPI) + React-frontend; SQLPage и Metabase сняты | Свой runtime, полный контроль UX и политики |
| 2 | Control plane — **отдельная база** `assist` + реестр целевых подключений | Продукт подключается к чужой PostgreSQL без DDL; секреты целей отделены от метаданных |
| 3 | Авторы пишут SQL **в интерфейсе**; ревизии неизменяемы, draft → publish | Отчёт = параметризованный SELECT-текст в control plane; Git — резервный экспорт |
| 4 | «Современный интерфейс» = плотная серверная таблица, состояние в URL, темы, командная палитра, клавиатура, честные состояния | Проверяемые критерии в `ACCEPTANCE.md`, не вкус |
| 5 | PostgreSQL 16 службой Windows + Postgres.app на iMac; Docker не используется в разработке | Compose только для прод-деплоя, опционально |
| 6 | Northwind (PG-вариант) + скрипт размножения до 100k/1M строк | Один датасет для функциональных и нагрузочных проверок |
| 7 | Роли `admin` / `author` / `viewer` | Admin управляет подключениями и пользователями |
| 8 | v1: одна установка, один control plane, N целевых подключений, без мульти-тенантности | Тенант появится в v2 без смены модели (все таблицы уже имеют `connection_id`) |
| 9 | NL_SQL_new — **отдельный сервис, опция в интерфейсе**, без общего кода | В v1 только точка расширения: вкладка, контракт вызова, «сохранить как черновик» |
| 10 | Кода до утверждения архитектуры и плана нет | Этот документ + ADR-001 + `plan.md` → третий проход sol → работа |

## 1. Решение в одном абзаце

SQLplus — **metadata-driven data application над PostgreSQL** для команды, где часть аналитиков пишет SQL, а часть только пользуется отчётами.
Авторы описывают отчёт в интерфейсе: SQL-текст с типизированными параметрами, колонки, связи «клик по строке → дочерний отчёт». Пользователи без SQL открывают каталог, заполняют понятные фильтры, видят таблицу или график, проваливаются по связям, возвращаются назад с сохранённым состоянием, выгружают CSV.
Все метаданные, права и журнал запусков живут в собственной базе `assist`; данные читаются из целевых PostgreSQL через read-only подключения с бюджетами по строкам, байтам и времени.
Backend на Python и FastAPI исполняет отчёты и охраняет границу; frontend на React показывает всё это в одном metadata-driven интерфейсе. Внешний NL-сервис подключается как опция через тот же API.

## 2. Компоненты

```
┌────────────────────┐  HTTPS/JSON  ┌──────────────────────────┐   psycopg pool (rw)  ┌──────────────────┐
│ sqlplus-web        │ ───────────▶ │ sqlplus-api  (FastAPI)   │ ───────────────────▶ │ PostgreSQL       │
│ React + TS (SPA)   │ ◀─────────── │  auth · catalog · exec   │                      │  db: assist      │
│ AG Grid · ECharts  │   OpenAPI    │  drill · export · admin  │   psycopg pools (ro) │  (control plane) │
└────────────────────┘              │  ext (NL option)         │ ───────────────────▶ ┌──────────────────┐
                                    └──────────────────────────┘                      │ Target PG 16+ #1 │
                                                │ HTTP (опция)                         │ Target PG 16+ #N │
                                                ▼                                      └──────────────────┘
                                    ┌──────────────────────────┐
                                    │ NL_SQL_new (внешний)     │
                                    └──────────────────────────┘
```

| Компонент | Технологии | Ответственность |
|---|---|---|
| `sqlplus-api` | Python 3.13, FastAPI, Pydantic v2, psycopg 3 + psycopg_pool, Alembic, argon2-cffi, `uv` | Аутентификация и сессии; каталог и авторство; governed-исполнение; drill-валидация; экспорт; администрирование; контракт расширений; OpenAPI |
| `sqlplus-web` | Vite, React, TypeScript strict, Tailwind + shadcn/ui, AG Grid Community, Apache ECharts, TanStack Query + Router, CodeMirror 6, `openapi-typescript`, Playwright | Один metadata-driven экран отчёта, каталог, авторский редактор, админка, вкладка NL; состояние в URL; типы из OpenAPI |
| `assist` (control plane) | PostgreSQL 16, Alembic-миграции из `sqlplus-api` | Пользователи, сессии, подключения, отчёты, ревизии, публикации, параметры, колонки, связи, ACL, запуски |
| Целевые БД | PostgreSQL 16+, read-only роль, выданная админом цели | Данные. SQLplus не требует DDL, расширений и объектов в целевой базе |
| NL-сервис | внешний, свой процесс и деплой | Отвечает на вопрос; SQLplus показывает результат и умеет сохранить SQL как черновик |

Точные версии зафиксированы в `docs/ADR-001-platform.md` §«Стек» по состоянию на 2026-09-10.

## 3. Модель control plane (`assist`)

| Таблица | Назначение | Ключевые поля |
|---|---|---|
| `app_user` | principal | `id`, `login`, `display_name`, `role` (`admin`/`author`/`viewer`), `password_hash` (argon2id), `is_active`, `created_at` |
| `session` | серверные сессии | `id`, `user_id`, `token_hash`, `expires_at`, `ip`, `user_agent` |
| `connection` | реестр целевых БД | `id`, `name`, `host`, `port`, `dbname`, `username`, `secret_ref` (шифртекст или ссылка на secret store), `sslmode`, `default_budget` jsonb, `is_active` |
| `report` | каталог | `id`, `connection_id`, `slug`, `title`, `description`, `folder`, `owner_id`, `published_revision_id` (NULL = не опубликован), `created_at` |
| `report_revision` | **неизменяемая** ревизия | `id`, `report_id`, `revision_no`, `sql_text`, `sql_hash`, `visualization` (`table`/`chart`), `chart_config` jsonb, `default_sort` jsonb, `key_columns` text[], `budget` jsonb (`row_cap`, `byte_cap`, `timeout_ms`), `export_budget` jsonb, `export_allowed`, `created_by`, `created_at`, `note` |
| `report_parameter` | параметры ревизии | `revision_id`, `name`, `pg_type`, `ui_type`, `required`, `default_value`, `allowed_values` (статический список или slug lookup-отчёта), `sensitivity` (v1: `none`), `position` |
| `report_column` | колонки ревизии, автозахват + правки автора | `revision_id`, `name`, `pg_type`, `label`, `format`, `visible`, `sortable`, `is_link_trigger`, `sensitivity` (`none`/`pii`/`secret`), `position` |
| `report_link` | граф drill-down | `id`, `source_revision_id`, `trigger_column`, `target_report_id`, `mapping` jsonb `{source_col: target_param}`, `label`, `mode` (`navigate`/`new_tab`) |
| `publication_event` | append-only журнал | `id`, `report_id`, `revision_id`, `action` (`publish`/`retire`), `actor_id`, `at`, `note` |
| `report_acl` | права | `report_id`, `role` или `user_id`, `can_view`, `can_export` |
| `run` | запуск (аудит) | `trace_id`, `user_id`, `revision_id`, `connection_id`, `kind` (`view`/`preview`/`export`/`drill`), `params_hash`, `budget` jsonb, `started_at`, `finished_at`, `completeness` (`complete`/`complete_empty`/`truncated`), `row_count`, `byte_count`, `duration_ms`, `error_class`, `sql_hash` |
| `extension` | внешние сервисы | `id`, `kind` (`nl`), `name`, `base_url`, `auth_ref`, `enabled` |
| `git_export` | резервная копия | `revision_id`, `exported_at`, `path` |

Инварианты:
- `report_revision` после вставки не изменяется (триггер запрещает `UPDATE`). Правка = новая ревизия. Статус ревизии вычисляемый: `published` = текущая в `report.published_revision_id`; `retired` = была опубликована; иначе `draft`.
- Публикация = транзакция: `publication_event(publish)` + смена `published_revision_id` + `publication_event(retire)` для предыдущей. Только `author` с правом на отчёт или `admin`.
- Ровно один набор `key_columns` на ревизию (уникальный tie-breaker для детерминированной пагинации); без него публикация запрещена.
- `sensitivity` параметров в v1 — только `none` (CHECK): чувствительные значения не попадают в URL. Колонки с `pii`/`secret` не могут быть `is_link_trigger`, в экспорте маскируются.
- Все сущности несут `connection_id` прямо или через `report`, чтобы v2 мог добавить тенант без переделки.
- Секреты целевых БД шифруются ключом из окружения (`SQLPLUS_SECRET_KEY`); в API и логах никогда не возвращаются.

## 4. Что такое отчёт и как он исполняется

**Отчёт = один параметризованный SELECT** (допустим `WITH … SELECT`), написанный автором в интерфейсе. Параметры — именованные плейсхолдеры `:name`, backend переводит их в bind-параметры драйвера; конкатенации значений нет по построению.

Конвейер запуска (`POST /api/reports/{slug}/run`):

1. **Guard**: сессия → пользователь → ACL на отчёт → published-ревизия (author может запускать свои draft как `preview`).
2. **Валидация параметров** по `report_parameter`: тип (`::pg_type` на стороне Python через psycopg-адаптеры), `required`, `allowed_values`; ошибка → HTTP 400 с именем параметра.
3. **Валидация SQL** (на публикации и повторно при запуске по `sql_hash`): ровно один statement, только `SELECT`/`WITH`, без `INTO`, `FOR UPDATE`, `COPY`; парсер PostgreSQL-грамматики (`pglast`), не regex.
4. **Обёртка**: `SELECT * FROM (<sql_text>) AS q ORDER BY <sort из allowlist report_column.sortable>, <key_columns> LIMIT :row_cap + 1 OFFSET :offset`. Сортировка и пагинация не трогают SQL автора. Опционально `SELECT count(*) FROM (<sql_text>) q` со своим бюджетом, иначе «больше N».
5. **Исполнение**: соединение из пула подключения; транзакция `READ ONLY`; `SET LOCAL statement_timeout`, `lock_timeout`, `idle_in_transaction_session_timeout`; `search_path` фиксирован; серверный курсор, чтение до `row_cap + 1` строк и до `byte_cap` байт; отмена запроса при отключении клиента.
6. **Результат**: `{trace_id, columns[{name, pg_type, label, format}], rows, page{offset, size}, completeness, stats{duration_ms, row_count, byte_count}, links[...]}`. `truncated` и `complete_empty` — честные состояния, не ошибки.
7. **Аудит**: строка `run` создаётся до исполнения (`started_at`), закрывается после (`finished_at`, `completeness`, `error_class`); обе записи в `assist`, вне транзакции целевой БД. Незакрытые строки старше `timeout_ms × 2` помечает reaper как `aborted`.

Преимущества перед v1: типы колонок сохраняются (psycopg отдаёт OID и Python-типы), сортировка и пагинация универсальны, SQL автора никогда не модифицируется, стриминг и отмена управляются backend'ом.

Ошибки различимы на уровне `error_class`: `invalid_parameter`, `denied`, `sql_rejected`, `timeout`, `byte_cap`, `connection`, `driver`. Frontend показывает каждый класс своим состоянием.

## 5. Drill-down и состояние в URL

- Клик по ячейке колонки с `is_link_trigger` → frontend строит переход по `report_link.mapping`; **backend** на `run` с `kind='drill'` проверяет, что пара (source revision, target report, mapping) существует и опубликована, иначе `denied`.
- URL отчёта содержит: `slug`, параметры, `sort`, `offset`, и `path` — сжатый список предыдущих шагов `[{slug, params, sort, offset}]` глубиной ≤ 5. Back и breadcrumb восстанавливают состояние из URL; ссылку можно переслать коллеге, он увидит то же (при своих правах).
- NULL в ключевом значении → ссылка не строится. Несколько связей на одну колонку → меню.
- В URL только параметры с `sensitivity='none'` (в v1 — все).

## 6. Авторство

- Редактор SQL (CodeMirror 6, подсветка PostgreSQL), панель параметров (тип, обязательность, значение по умолчанию, список значений), **предпросмотр** с уменьшенным бюджетом (например `row_cap=200`, `timeout_ms=5000`) на выбранном подключении.
- После первого успешного предпросмотра колонки захватываются из описания курсора (`name`, `pg_type`) в `report_column`; автор правит `label`, `format`, `visible`, `sortable`, `sensitivity`, задаёт `key_columns`, `default_sort`, связи и визуализацию.
- Публикация создаёт неизменяемую ревизию; история ревизий с diff SQL; откат = публикация прежней ревизии как новой (события в `publication_event`).
- Экспорт в Git: `sqlplus export --out ./reports/` пишет YAML+SQL на ревизию (резерв, ревью в PR, перенос между установками); импорт создаёт draft.
- Права: `author` видит и правит только свои отчёты и отчёты, где ему выдано право; `admin` — все.

## 7. Безопасность

- **Граница — целевая БД и backend, не frontend.** Подключение к цели делается ролью, которую выдал администратор цели: `CONNECT`, `USAGE`, `SELECT` на нужное; SQLplus документирует минимальный набор прав и никогда не просит DDL.
- Транзакция `READ ONLY` блокирует запись даже через волатильные функции; `statement_timeout` и `lock_timeout` на каждый запуск; `byte_cap` защищает память backend; серверный курсор — память не растёт с размером результата.
- SQL-валидация парсером на публикации: один statement, только чтение. Это защита от ошибок автора, а не от злонамеренного автора: автор с правом публикации видит то же, что видит роль подключения. Разделение доступа между авторами — через разные подключения/роли, не через фильтрацию SQL.
- Параметры — только bind; сортировка — только колонки из `report_column.sortable`; имена никогда не берутся из запроса пользователя.
- Пароли — argon2id; сессии — случайный токен, в БД только его hash; cookie `HttpOnly; Secure; SameSite=Lax`; CSRF-токен на изменяющих запросах; rate limit на login; блокировка после N неудач.
- Секреты подключений — шифрование симметричным ключом из окружения; ротация ключа — команда CLI; в логах и API только `secret_ref`.
- Чувствительные колонки маскируются в экспорте, не попадают в drill и в URL; в v1 нет чувствительных параметров.
- Заголовки безопасности (CSP без inline-скриптов, HSTS в prod), зависимости — `uv lock`/`npm audit` в CI, SBOM при релизе.
- Per-user RLS в целевой БД — **не в v1**. Если понадобится, backend умеет `SET LOCAL app.user_id` в той же транзакции (у нас есть транзакция на запрос, в отличие от v1), но включается отдельным решением.
- Threat model — `docs/SECURITY.md` (слайс S12) по STRIDE: identity, SQL-инъекция через параметры/сортировку, утечка через экспорт, DoS бюджетами, кража секретов подключений, подмена drill-target.

## 8. Frontend: что значит «современный интерфейс» (проверяемо)

| Критерий | Проверка |
|---|---|
| Плотная таблица с серверной подгрузкой, без загрузки всего набора | AG Grid Community, Infinite Row Model + серверный datasource; 100k строк — сеть ≤ `row_cap` на страницу |
| Состояние в URL: параметры, сортировка, страница, drill-путь | Открыть ссылку в новой вкладке → тот же экран |
| Тёмная и светлая темы, системная по умолчанию | shadcn/ui tokens; скриншоты обеих |
| Командная палитра (`Ctrl+K`): отчёты, действия | Playwright: открыть отчёт по названию с клавиатуры |
| Клавиатурная навигация в таблице и формах | AG Grid keyboard nav; фокус-порядок форм |
| Честные состояния: пусто, обрезано, таймаут, нет прав, неверный параметр | Пять разных экранов, каждый с тестом |
| Отклик: первая страница ≤ 2 с на 100k (Northwind×), переходы без полной перезагрузки | Playwright timing |
| Доступность: контраст AA, aria на гриде и формах | axe в Playwright |
| Один metadata-driven экран отчёта; новый отчёт не требует правки frontend | Добавление отчёта через UI, без деплоя |

Чего избегаем: Next.js/RSC, Redux, GraphQL, CSS-in-JS, собственный design system, AG Grid Enterprise, экраны «на каждый отчёт», бизнес-логика в клиенте.

## 9. Точка расширения NL (v1 — контракт, не интеграция)

- Таблица `extension` + вкладка «Спросить» в интерфейсе (видна, если есть `enabled` расширение вида `nl`).
- Контракт: `POST {base_url}/v1/ask` `{question, connection_id, identity{user_id, role}, budget}` → `{answer_text, sql?, columns?, rows?, trace_id, warnings[]}`. Backend SQLplus — единственный, кто ходит во внешний сервис; frontend его не знает.
- «Сохранить как черновик»: из `sql` ответа создаётся draft-ревизия, дальше обычный цикл авторства и публикации; выполняться SQL будет через governed-конвейер SQLplus, не через внешний сервис.
- Никаких общих пакетов и импортов; версия контракта в URL (`/v1/`). Отсутствие сервиса не влияет на остальной продукт.

## 10. Среда, деплой, эксплуатация

- **Разработка**: Windows — PostgreSQL 16 службой (установщик EDB), два кластера не нужны: базы `assist` и `northwind` в одном кластере, разные роли. Python через `uv`, Node LTS. Без Docker и WSL.
- **Чистые прогоны**: iMac (macOS 13, Intel, 8 ГБ) — Postgres.app с PostgreSQL 16, те же миграции и Northwind; там же приёмочные прогоны релиз-кандидата.
- **Прод** (за пределами v1-разработки): `uv build` + статика frontend, отдаётся FastAPI или nginx; systemd-юнит; compose-файл как альтернатива, не как основа. Миграции control plane — Alembic; upgrade/rollback репетируются в S14.
- **Наблюдаемость**: структурные логи с `trace_id`, метрики запусков (длительность, completeness, error_class), health `/api/health` с проверкой пула control plane.
- **Резервное копирование**: `pg_dump` базы `assist` + экспорт ревизий в Git; целевые БД SQLplus не бэкапит.

## 11. Границы v1 и критерии v2

В v1 нет: мульти-тенантности, чувствительных параметров, per-user RLS, keyset-пагинации, планировщика и рассылок, сохранённых пользовательских видов, пивота, SSO/OIDC, реальной NL-интеграции.
В v2 рассматриваются по журналу эксплуатации (2–4 недели после релиза): что просили пользователи, где упирались бюджеты, какие расширения нужны. Модель данных уже готова к тенанту (`connection_id` везде) и к OIDC (`app_user` без привязки к паролю по смыслу).

## 12. Что проверяется до старта работ (переносится в `plan.md` S0–S1)

| Предположение | Проверка |
|---|---|
| `pglast` парсит целевой диалект PG 16 и надёжно отделяет SELECT от прочего | тесты на корпусе SQL, включая CTE, `SELECT … INTO`, `COPY`, комментарии, `;` в строках |
| psycopg 3 серверный курсор + `READ ONLY` + `SET LOCAL` в одной транзакции; отмена при закрытии соединения | интеграционный тест на Northwind |
| AG Grid Community Infinite Row Model покрывает серверную сортировку/пагинацию без Enterprise | подтверждено в ADR-001 §Стек; smoke в S6 |
| Northwind PG-вариант: типы и объёмы; скрипт размножения даёт 1M строк в `order_details` | S0 |
| PostgreSQL 16 на Windows 11 службой и Postgres.app 16 на macOS 13 Intel доступны | ADR-001 §Стек, установка в S0 |
