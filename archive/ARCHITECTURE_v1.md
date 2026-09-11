# SQLplus — архитектурное решение v1 (АРХИВ, заменено v2)

> Заархивировано 2026-09-10. Это решение «SQLPage как единственный runtime» было принято до ответов владельца (`answers.txt`) и заменено `docs/ARCHITECTURE.md` v2 (FastAPI + React, отдельная база `assist`, авторство в интерфейсе). Сохранено для трассируемости ревью в `docs/reviews/`.

Статус: принято 2026-09-10. Автор решения — Claude Fable 5.1; независимая перепроверка — codex gpt-5.6-sol, effort xhigh, два прохода (`docs/reviews/REVIEW_sol.md`; запрос первого — `archive/REVIEW_sol_prompt.md`).
Исходники: `archive/task.txt` (идея), `archive/astra.md` (ресёрч и рекомендация «Metabase first»).

## 0. Что изменилось после перепроверки sol

Проход 1 (ревью черновика):

| Поправка sol | Решение |
|---|---|
| Metabase отклонять по несовпадению модели, а не по AGPL/app-db | Принято, §2 |
| S0 должен проверять и Metabase, и предположения о SQLPage | Принято: S0 = контракт приёмки, S1 = сравнительный gate |
| Пин `v0.46.1` + digest образа | Принято |
| v1 — тонкая `.sql`-страница на отчёт, а не `RETURNS SETOF jsonb` + `dynamic` | Принято, §6; диспетчер — кандидат на v2 |
| Добавить `report_revision` (immutable) и `report_column` | Принято, §4 |
| Не строить своё управление паролями; OIDC при наличии IdP | Принято: штатный `authentication` + `sqlpage.hash_password`, OIDC если есть IdP |
| RLS через `SET LOCAL` — не контракт до теста | Принято жёстче: per-user RLS исключена из v1 безусловно (§7) |
| Противоречие «read-only transaction + запись audit» | Транзакция не read-only; runtime пишет только через `SECURITY DEFINER`-функции `assist.*` (§7) |
| URL-state не бесплатен: breadcrumb строится, PII в URL нельзя | Принято: `sensitivity` у параметров и колонок, в v1 чувствительные параметры запрещены (§8) |
| Свой migration runner не нужен — `dbmate` | Принято |
| PostgreSQL в dev = версия целевой БД | Принято: `TARGET_PG_VERSION` обязателен, дефолта нет, образ по digest |
| `:param` не считать эквивалентом `$param` | Принято: в v1 только `$param`; `:param` для POST — гипотеза, проверяется в S1 |
| `table` не делает серверную пагинацию | `ORDER BY default_sort, key LIMIT max_rows+1 OFFSET` в SQL страницы |

Проход 2 (сверка переписанных документов, 15 дефектов) — все приняты: публикация стала append-only (`publication_event`, миграция вместо императивного скрипта), стабильный sort contract с tie-breaker, общий `app_user` для обоих auth-режимов, export-политика в модели, двухфазный audit, `allowed_values_source` вместо исполняемого SQL в метаданных, триггер проверяет только формат `route`, DoD слайсов сделаны наблюдаемыми, у M1 появился DoD.

## 1. Решение в одном абзаце

SQLplus — metadata-driven data application над PostgreSQL, а не BI-платформа.
Control plane (каталог отчётов, immutable ревизии, публикации, параметры, колонки, граф drill-down, права, аудит) — схема `assist` в той же базе, что и данные.
Отчёт — типизированная SQL-функция `reporting.<slug>(...) RETURNS TABLE` плюс тонкая SQLPage-страница `sqlpage/r/<slug>.sql`; и то, и другое версионируется в Git, публикация тоже идёт миграцией.
Интерфейс рендерит SQLPage v0.46.1 (MIT, один Rust-бинарник): страницы описываются SQL, значения идут bind-параметрами, нечувствительное состояние экрана живёт в URL.
SQL-авторы расширяют систему только SQL и Git; фронтенд-кода в проекте нет.
Metabase остаётся kill-switch: если сравнительный gate (S1) покажет, что он закрывает контракт приёмки без кода и с воспроизводимостью, SQLPage-ветка не запускается.
Собственный React-интерфейс — только v2, по документированному повторяющемуся разрыву.

## 2. Что принято из исходной идеи, что отклонено

| Исходная идея | Решение | Почему |
|---|---|---|
| Интерфейс, управляемый из БД; SQL-авторы дописывают отчёты | Принято — ядро продукта | Расширение = SQL + Git, а не настройка карточек в GUI |
| Отчёт / суботчёт, детализация | Принято как граф `report_link` | Один отчёт бывает и корневым, и детальным |
| Отдельная БД `Assist` | Отклонено → схема `assist` в целевой БД | SQLPage работает с одной БД; cross-database = FDW/второе соединение без выгоды. Мульти-БД — v2, отдельными экземплярами |
| Автосоздание БД при подключении | Отклонено → явные миграции (`dbmate`) | `CREATE DATABASE` требует `CREATEDB`/superuser и не работает в транзакции; runtime-роли DDL не даём |
| Хранимые процедуры (`CALL`) как API отчёта | Отклонено → функции `RETURNS TABLE` | Отчёт — реляционный результат; `CALL` не композируется |
| SQL отчёта в таблице | Отклонено → Git; в `assist` метаданные, immutable ревизии и события публикации | Воспроизводимость, ревью, откат |
| Готовое решение (Metabase) вместо разработки | Отклонено как база проекта, оставлено как kill-switch в S1 | Не из-за AGPL: для внутреннего deployment это не препятствие. Причина — источник истины для карточек, переходов и публикации живёт в GUI/app-db Metabase, а не в SQL-модели проекта; row/column security и application permissions платные |
| Custom React + AG Grid | Отложено в v2 | Для 5 пользователей и SQL/Python-владельца сопровождение фронтенда дороже пользы |

## 3. Компоненты

- SQLPage — единственный runtime. Общие фрагменты (`_lib/guard.sql`, `_lib/shell.sql`, `_lib/paginate.sql`) подключаются через `sqlpage.run_sql` с путями только из кода.
- PostgreSQL — данные, `assist`, `reporting`. Один экземпляр SQLPage = одна БД. Версия dev/CI = версия целевой БД (`TARGET_PG_VERSION`).
- Git — источник истины для миграций, страниц и публикаций. Деплой = `dbmate up` + обновление файлов SQLPage + `scripts/check_routes.py`.
- docker-compose — `postgres:${TARGET_PG_VERSION}@sha256:<digest>` + `sqlpage@sha256:<digest v0.46.1>` + демо-данные.

## 4. Модель `assist` (v1)

`app_user` (общий principal), `session`, `report` (`published_revision_id`), `report_revision` (immutable: `function_name`, `route`, `visualization`, `chart_config`, `default_sort`, `max_rows`, `timeout_ms`, `export_allowed`, `export_max_rows`, `export_timeout_ms`, `git_ref`), `publication_event` (append-only), `report_parameter` (`allowed_values_source`, `sensitivity` v1 = `none`), `report_column` (`is_key` ровно одна, `is_link_trigger`, `sensitivity`), `report_link`, `report_acl`, `report_run_audit` (две фазы).
Статус ревизии вычисляемый (`v_revision_status`). Публикация — миграция от `scripts/publish.py`. Sort contract: `default_sort` + `is_key`. `allowed_values_source` — имя allowlisted объекта `reporting.*`.

## 5. Контракт отчёта

Функция `reporting.<slug>(...) RETURNS TABLE … STABLE SECURITY INVOKER SET search_path = pg_catalog, public` + метаданные в той же миграции + страница `sqlpage/r/<slug>.sql` по шаблону + миграция публикации. Пагинация `LIMIT max_rows+1 OFFSET`.

## 6. Почему страница на отчёт, а не generic-диспетчер

Динамический `assist.run_report(slug, params jsonb) RETURNS SETOF jsonb` + `dynamic` отклонён: jsonb теряет типы/точность/порядок колонок, `ORDER BY` нельзя bind'ить, `EXECUTE` требует `SECURITY DEFINER`, ошибки метаданных всплывают только в runtime, JSON-обёртка убивает стриминг.

## 7. Безопасность

Роли `sqlplus_owner NOLOGIN` / `sqlplus_migrator` / `sqlplus_runtime` (без прямого `INSERT`/`UPDATE`/DDL; четыре `SECURITY DEFINER`-функции `open_session`, `close_session`, `log_run_start`, `log_run_finish`); `ALTER ROLE … SET statement_timeout='5s', lock_timeout='1s'`; двухфазный audit + reaper; только bind (`$x`; `:x` — гипотеза S1); auth через компонент `authentication` + `sqlpage.hash_password` или OIDC; per-user RLS исключена из v1; `sqlpage.fetch` не используется; PII: `sensitivity` у параметров (v1 только `none`) и колонок.

## 8. UX-контракт

1. Автор публикует отчёт без правки общих страниц. 2. Viewer видит только опубликованные. 3. Drill только по `report_link`, произвольный target → 403. 4. Back/breadcrumb из URL. 5. 100k строк не уезжают в браузер. 6. CSV — та же ревизия, своя политика. 7. Таймаут/пусто/ошибка параметра/отказ различимы. 8. Права на сервере.

## 9. Что проверялось в gate S1

Bind `$x` и гипотеза `:x`; транзакция на запрос и `set_config`; ошибка cast → статус; `query_canceled`; statement'ы после ошибки; отмена при отключении клиента; `authentication`/OIDC; `table` + `LIMIT/OFFSET`; `csv` на 100k/1M; `chart`; hot-reload; нагрузка.

## 10. Критерии перехода к v2

Custom UI (React + TypeScript + Vite, AG Grid Community, shadcn/ui, ECharts; backend FastAPI) — только по документированному разрыву: multi-pane, клиентская интерактивность, per-user RLS или чувствительные параметры, каталог нескольких БД.

> Причина замены на v2: владелец потребовал современный интерфейс, авторство в приложении, подключение к чужим базам без DDL и точку расширения для внешнего NL-сервиса — все четыре критерия §10 оказались известны до начала работ.
