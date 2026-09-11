# SQLplus — план работ по слайсам

Основание: `docs/ARCHITECTURE.md` (решение, §0 — поправки после двух проходов ревью sol), `docs/REVIEW_sol.md`, `archive/astra.md`, `archive/task.txt`.
Размеры: S ≈ полдня, M ≈ 1–2 дня, L ≈ 3–4 дня одного человека с ассистентом.
Слайс закрыт = коммит + наблюдаемый DoD + отметка в журнале внизу.
Правило: один агент, серийно; параллельные ветки графа — лишь допустимый порядок, не одновременная работа.

## Граф зависимостей

```mermaid
graph LR
  S0[S0 Acceptance contract] --> S1[S1 Comparative gate: Metabase vs SQLPage + ADR-001]
  S1 -- "SQLPage GO" --> S2[S2 Foundation: compose, dbmate, роли, assist v1]
  S1 -. "Metabase GO" .-> M1[M1 Metabase deployment + acceptance tests]
  S2 --> S3[S3 Identity & authorization]
  S2 --> S4[S4 Report/revision contract]
  S3 --> S5[S5 Первый end-to-end отчёт]
  S4 --> S5
  S5 --> S6[S6 Drill graph + breadcrumb]
  S5 --> S7[S7 Execution & scale]
  S6 --> S8[S8 Chart + CSV export]
  S7 --> S8
  S6 --> S9[S9 Release hardening + docs]
  S7 --> S9
  S8 --> S9
  S9 -.-> V2[v2-gate после эксплуатации]
```

Критический путь: S0 → S1 → S2 → S4 → S5 → S6 → S8 → S9.
Порядок серийной работы: S0, S1, S2, S3, S4, S5, S6, S7, S8, S9.
S3 и S4 независимы друг от друга и закрываются каждый своим DoD (S3 — на тестовом route, S4 — на уровне БД); интеграция viewer×draft×страница проверяется в S5.

## Слайсы

### S0 — Acceptance contract · S
Цель: зафиксировать, что считается «работает», до выбора инструмента.
- `docs/ACCEPTANCE.md`: 8 пунктов UX-контракта (`ARCHITECTURE.md` §8) как observable pass/fail; эталонный drill-flow «продажи по дню → заказы по дню+региону → строки заказа → Back → Back»; роли author/viewer; 100k-строчный dataset; export-политика; численные бюджеты (TTFB на 100k с `LIMIT` ≤ 2 с; RSS контейнера SQLPage при CSV на 1M ≤ 256 MB; восстановление пула после серии таймаутов ≤ 10 с; cold start ≤ 5 с); kill-criteria для SQLPage и для Metabase.
- Демо-схема `demo.*` (customers, orders, order_items, regions) как SQL-генератор, ~200k строк в `order_items` и режим 1M для нагрузочных проверок — одна и та же для обоих кандидатов.
- Скелет репо: `git init`, `db/migrations/`, `sqlpage/`, `docker/`, `docs/`, `tests/`, `scripts/`, `README.md`; `TARGET_PG_VERSION` зафиксирован в `.env.example` (версия целевой БД, без дефолта).
- DoD: у каждого критерия однозначная процедура проверки и порог; генератор данных запускается на чистой PostgreSQL указанной версии.
- Зависимости: нет.

### S1 — Comparative gate + ADR-001 · M (time-box 2 дня)
Цель: одно решение с evidence matrix.
- **Metabase OSS** (docker, ≤ 1 день): 3 отчёта на native SQL с variables/field filters, custom destination с mapping двух значений и NULL, author/viewer на бесплатных data/collection permissions, Back с фильтрами, 100k строк, backup/restore app-db.
- **SQLPage v0.46.1** (≤ 1 день), проверки из `ARCHITECTURE.md` §9: bind `$x` в `log_statement` и гипотеза `:x` для POST; транзакция на запрос + `set_config` concurrent-тест; поведение при ошибке cast параметра (статус/рендер, можно ли отдать 400); отличимость `query_canceled`; выполняются ли statement'ы после упавшего (судьба `log_run_finish`); отмена запроса в PostgreSQL при отключении клиента во время CSV; `authentication`/`hash_password`; прямой URL без сессии; `table` + `LIMIT/OFFSET`; `csv` на 100k/1M (память, TTFB по бюджетам S0); `chart`; hot-reload; cold start и 5 concurrent.
- `docs/ADR-001-platform.md`: matrix «критерий × кандидат × evidence», одно решение.
- DoD: ADR подписан. **Metabase GO** → ветка M1, S2–S9 не запускаются. **SQLPage GO** → S2. В `ARCHITECTURE.md` §7 записаны результаты: per-report timeout через `SET LOCAL` (да/нет), механизм 400 на ошибку параметра, судьба audit при ошибке. RLS в v1 не рассматривается независимо от результата.
- Зависимости: S0.

### M1 — Metabase track (только при Metabase GO) · M
- Воспроизводимый deployment (compose, пин версии, backup/restore app-db), PostgreSQL-объекты отчётов (`reporting.*` всё равно в Git), группы/permissions, конвенция именования вопросов и destination, runbook.
- DoD: чистое развёртывание из репо за одну команду; три эталонных отчёта и роли проходят все 8 пунктов `ACCEPTANCE.md`; backup → restore на чистом хосте → тот же acceptance-прогон зелёный; permissions-матрица author/viewer подтверждена негативными тестами.
- Зависимости: S1.

### S2 — Reproducible foundation · M
- `docker/compose.yml`: `postgres:${TARGET_PG_VERSION}@sha256:<digest>` (compose падает без переменной), `sqlpage@sha256:<digest v0.46.1>`, healthcheck, volume, egress SQLPage закрыт.
- `dbmate` как мигратор (`db/migrations/`, `schema_migrations`), `scripts/migrate.sh`, `make up / make migrate / make reset`.
- Миграция `0001_roles_and_schemas.sql`: `sqlplus_owner NOLOGIN`, `sqlplus_migrator`, `sqlplus_runtime`; `ALTER ROLE … SET statement_timeout/lock_timeout`; схемы `assist`, `reporting`; grants по §7.
- Миграция `0002_assist.sql`: таблицы §4 (`app_user`, `session`, `report`, `report_revision`, `publication_event`, `report_parameter`, `report_column`, `report_link`, `report_acl`, `report_run_audit`), view `v_revision_status`, CHECK (`sensitivity='none'` у параметров, ровно одна `is_key` на ревизию), триггеры: запрет `UPDATE` на `report_revision`, формат `route`, `function_name` ∈ `reporting.*`; `SECURITY DEFINER`-функции `open_session`, `close_session`, `log_run_start`, `log_run_finish` (фиксированный `search_path`, `REVOKE FROM PUBLIC`).
- Демо-данные из S0 как `0003_demo.sql` (только dev-профиль).
- `scripts/check_routes.py`: каждый `route` из `assist` существует в `sqlpage/r/`.
- DoD: `make reset && make migrate && make migrate` → второй `migrate` no-op; повторный `make reset && make migrate` на чистом volume проходит без ручного DDL; под `sqlplus_runtime` `CREATE TABLE`, прямой `INSERT` в audit и `UPDATE report_revision` отклоняются; `SELECT assist.log_run_start(...)` проходит.
- Зависимости: S1 (SQLPage GO).

### S3 — Identity & authorization · M
- `app_user` — общий principal. Если есть IdP: OIDC-конфиг SQLPage, `sqlpage.user_info` → `oidc_subject`, автосоздание principal при первом входе. Иначе: `login.sql`/`logout.sql` на компоненте `authentication`, `sqlpage.hash_password`, `assist.open_session()`/`close_session()`, seed author+viewer.
- `sqlpage/_lib/guard.sql`: cookie → сессия → user/role → 302 на login; единая проверка ACL по `report_id` и статуса ревизии (`v_revision_status`) для каталога, отчёта и export. `_lib/shell.sql` — меню.
- `index.sql`: опубликованные отчёты по ACL; author видит и draft с пометкой.
- Тестовый route `sqlpage/r/_probe.sql` (за guard, без отчёта) для негативных тестов до появления реальных страниц.
- DoD: `tests/test_auth.py` (httpx): `_probe.sql` без cookie → 302 login; подмена/просроченный cookie → 401; viewer и author получают правильную роль в `_probe`; `index.sql` для viewer не содержит draft-отчётов (seed-данные).
- Зависимости: S2.

### S4 — Report/revision contract · M
- `docs/REPORT_CONTRACT.md`: сигнатура функции (`STABLE SECURITY INVOKER`, `search_path`), три артефакта + публикация (§5), шаблон `sqlpage/_template/report.sql`, sort contract (`default_sort` + `is_key`), `allowed_values_source`, чек-лист ревью.
- `scripts/new_report.py <slug>` — генерирует миграцию и страницу из шаблона; `scripts/publish.py <slug>` — **генерирует миграцию** `NNNN_publish_<slug>_r<N>.sql` (`publication_event`, `published_revision_id`, retire предыдущей) с `git_ref` из `git rev-parse`.
- Первая функция `reporting.sales_by_day(date,date,text)` + `reporting.dim_regions()` + метаданные (draft) как миграция `0004_report_sales_by_day.sql`.
- `tests/test_reports.py`: колонки функции совпадают с `report_column`; параметры — с `report_parameter`; ровно одна `is_key`; NULL-регион = все регионы; `v_revision_status` = `draft` до публикации.
- DoD (уровень БД, без страниц): после `publish.py` + `dbmate up` статус ревизии `published`, повторная публикация r2 переводит r1 в `retired` только через `publication_event`; `dbmate rollback` возвращает draft; `git checkout <git_ref>` + чистый `dbmate up` воспроизводит то же опубликованное состояние.
- Зависимости: S2.

### S5 — Первый end-to-end отчёт · L
- `sqlpage/r/sales_by_day.sql` по шаблону: guard (ACL + статус ревизии) → `form` (типы, required, default; варианты статически из `reporting.dim_regions()`) → валидация типов способом, подтверждённым в S1 → `log_run_start()` → `SELECT … FROM reporting.sales_by_day(...) ORDER BY <default_sort>, <is_key> LIMIT $max_rows+1 OFFSET` → `table` с label/format из `report_column` → `truncated` → `log_run_finish()`.
- Состояния: success / invalid parameter / denied / empty / timeout — разные сообщения, `error_class` в audit; при ошибке запроса строка `log_run_start` остаётся с `finished_at IS NULL`, reaper (`scripts/audit_reaper.sql`, cron/CI) помечает `aborted`.
- DoD: `ACCEPTANCE.md` п.1, 2, 5, 7, 8 на одном отчёте; viewer на draft-ревизию → 403 (интеграция S3×S4); пять состояний воспроизведены тестами `tests/test_report_page.py`; audit содержит start+finish для успешного и только start для упавшего запуска; скриншоты в `docs/img/`.
- Зависимости: S3, S4.

### S6 — Drill graph + breadcrumb · M
- Отчёты `reporting.orders_by_day_region(date,text)` и `reporting.order_lines(bigint)` + страницы + `report_link` (day+region → orders; order_id → lines).
- В `table` колонка `is_link_trigger` → markdown-ссылка `r/<target>.sql?p_x=…&from=<encoded parent URL>`; `mapping` из `report_link`; NULL в ключе → без ссылки; несколько ссылок → кнопки; `from` содержит только параметры с `sensitivity='none'` (в v1 — все) плюс sort/page.
- `_lib/breadcrumb.sql`: цепочка из `from` (глубина ≤ 5), каждая пара source→target валидируется по `report_link`, иначе 403.
- DoD: `ACCEPTANCE.md` п.3, 4: трёхуровневый сценарий, Back×2 восстанавливает фильтры, сортировку и страницу; подмена target в URL → 403; колонка с `sensitivity != 'none'` не принимается как trigger (CHECK/тест).
- Зависимости: S5.

### S7 — Execution & scale · M
- Allowlisted sort (`?sort=col&dir=asc` только из `report_column.sortable`, всегда + `is_key`), `max_rows` per ревизии, per-report `timeout_ms` через `SET LOCAL` **только если** S1 подтвердил транзакцию на запрос; иначе — role-level и поле информационное.
- Pool budget (`max_database_pool_connections`, acquire timeout) под 5 пользователей; исчерпание пула — понятная ошибка.
- Тесты `tests/test_scale.py` на `order_lines` 100k и 1M: TTFB, RSS SQLPage, браузер получает ≤ `max_rows+1`; таймаут воспроизводится и отличим от пустого результата; отключение клиента во время длинного запроса → запрос исчезает из `pg_stat_activity` ≤ 5 с; серия из 10 таймаутов → пул восстанавливается.
- DoD: все измерения в `docs/PERF.md` с pass/fail по бюджетам из `ACCEPTANCE.md`.
- Зависимости: S5.

### S8 — Chart + CSV export · S
- `visualization='chart'`: компонент `chart` с `chart_config` ревизии, тот же SQL-источник; линейный график продаж по дню.
- `sqlpage/export/<slug>.sql`: `csv`, тот же guard и published-ревизия, `can_export` из `report_acl`, `export_max_rows`/`export_timeout_ms` из `report_revision`, чувствительные колонки маскируются, audit `kind='export'` в две фазы.
- DoD: `ACCEPTANCE.md` п.6; прямой export-URL без `can_export` → 403; 100k обрезается по `export_max_rows` с уведомлением; отмена при отключении клиента (по S7).
- Зависимости: S6, S7.

### S9 — Release hardening + docs · M
- CI (`make check` + GitHub Actions): `ruff`, `sqlfluff` на миграциях, compose up, `dbmate up` на чистую БД, `check_routes.py`, `tests/*`, smoke httpx на `index.sql` и каждый published `r/<slug>.sql`; падает на отчёте без `report_column`/`is_key`, без `SECURITY INVOKER`, с `route` без файла.
- Backup/restore `assist` + `dbmate rollback/up` на копии; репетиция апгрейда SQLPage (digest → следующий тег) и PostgreSQL minor с прогоном smoke.
- Threat checklist §7 → `docs/SECURITY.md`; `docs/AUTHORING.md` (добавить отчёт, drill-down, опубликовать, отозвать); `README.md` (запуск за 5 минут).
- DoD: восстановленный с бэкапа экземпляр проходит весь `ACCEPTANCE.md`; CI зелёный на чистом раннере.
- Зависимости: S6, S7, S8.

### v2-gate · S (после 2–4 недель эксплуатации)
- Собрать gap-лист: multi-pane, pivot/группировка, per-user RLS, отчёты с чувствительными параметрами, вторая БД, дублирование в `r/*.sql` (кандидат на handler-contract из §6).
- Решение по `ARCHITECTURE.md` §10.

## Риски и митигации

| Риск | Митигация | Слайс |
|---|---|---|
| Metabase закрывает всё бесплатно — разработка не нужна | Сравнительный gate до кода, kill-switch в ADR-001 | S1 |
| Ошибка параметра/таймаут неразличимы или audit теряется при ошибке | Проверка в gate; двухфазный audit + reaper | S1, S5 |
| Обход ACL прямым URL отчёта/экспорта | Единый `_lib/guard.sql`, минимальные права runtime, негативные тесты | S3, S5, S8 |
| Большой результат исчерпывает пул/память несмотря на стриминг | `statement_timeout` на роли, `LIMIT+1`, capped export, бюджеты и тест на 1M, cancellation | S7, S8 |
| Метаданные расходятся с реальными колонками функции | Immutable ревизии, `report_column`, CI-smoke каждого published отчёта | S4, S9 |
| Недетерминированная пагинация | Sort contract: `default_sort` + обязательный `is_key` | S4, S7 |
| Дублирование `r/*.sql` разрастается в самодельную BI | Шаблон + `new_report.py`; generic runtime только по измеренному gap в v2 | S4, v2 |
| Апгрейд SQLPage/PostgreSQL ломает поведение | Пин digest обоих образов, репетиция апгрейда в CI | S2, S9 |

## Журнал
- 2026-09-10 — план v1 (Claude). Решение `docs/ARCHITECTURE.md`; ревью sol проход 1 (`docs/REVIEW_sol.md`) — слайсы перестроены; проход 2 — 15 дефектов исправлены (immutable ревизии через `publication_event` и миграции публикации, sort contract, общий `app_user`, export-политика в модели, двухфазный audit, RLS вне v1, PII-ограничение v1, наблюдаемые DoD S2–S5 и M1, cancellation и бюджеты в S0/S7).
