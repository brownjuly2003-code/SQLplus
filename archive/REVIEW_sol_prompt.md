# Перепроверка архитектурного решения по проекту SQLplus

Ты — независимый архитектор-ревьюер. Режим: read-only, ничего не пиши в файлы. Ответ — в stdout, markdown, на русском (код/идентификаторы — как есть).

## Контекст

В cwd (D:/SQLplus) лежат два файла — прочитай оба целиком:
- `task.txt` — исходная идея заказчика (интерфейс к PostgreSQL, БД `Assist` с отчётами/суботчётами, drill-down, 5 аналитиков, 3 без SQL).
- `astra.md` — ресёрч и рекомендация другой модели (Metabase OSS first, SQLPage second, Appsmith third, custom React только по доказанному gap).

Заказчик просит: принять решение по архитектуре и составить план работы по проекту слайсами с графом зависимостей. Он явно хочет **проект** (папка SQLplus), а не только «поставьте Metabase». Профиль заказчика: senior data analyst / data engineer, сильные стороны — SQL и Python, не фронтендер. Команда-цель: 2 SQL-автора + 3 пользователя без SQL.

## Черновик решения (его нужно проверить и оспорить)

1. Идея принята как *data application*: metadata-driven граф отчётов с drill-down, управляемый из PostgreSQL. Отклонены: отдельная БД `Assist`, её автосоздание при подключении, `CALL`-процедуры как API отчёта, жёсткая иерархия «отчёт/суботчёт» (вместо неё граф `report_link`).
2. **База проекта — SQLPage (v0.46.x, MIT, один бинарник) как UI-runtime + схема `assist` в целевой БД.** Обоснование: (а) SQL-first — SQL-автор расширяет систему только SQL и миграциями, без фронтенд-кода; (б) URL несёт состояние → back/breadcrumb/ссылки бесплатно; (в) bind-параметры нативно; (г) один бинарник, MIT; (д) заказчик — SQL/Python-человек, React-стек ему дорог в сопровождении.
3. **Metabase отклонён как база проекта** (AGPL, чужая app-db, граф drill-down живёт в GUI-настройках карточек, а не в данных; RLS/application permissions платные), но оставлен как time-boxed gate-spike (1 день) в слайсе 0: если Metabase закрывает 3-уровневый сценарий и роли без кода, честный ответ — не строить, и план это допускает.
4. Custom React + AG Grid — только v2 по доказанному gap SQLPage.
5. Отчёт = функция `reporting.<slug>(params) RETURNS TABLE`, версионируется в Git через миграции; в `assist` — только метаданные: `report`, `report_parameter`, `report_link`, `report_acl`, `report_run_audit`, `schema_version`. Статус draft/published, revision.
6. Generic страница `report.sql?slug=…`: форма параметров строится из `assist.report_parameter`, вызов отчёта, таблица с серверной пагинацией, ссылки drill-down из `assist.report_link`, запись audit. Открытый вопрос: динамический диспетчер `assist.run_report(slug, params jsonb) RETURNS SETOF jsonb` (PL/pgSQL `EXECUTE … USING`) + компонент `dynamic` **против** «одна `.sql`-страница SQLPage на отчёт» (SQLPage-native, без динамического SQL, но без generic-рендера).
7. Безопасность: роли owner `NOLOGIN` / migrator / runtime; только bind-параметры; `statement_timeout`, лимит строк; ACL проверяется в SQL страницы по залогиненному пользователю; RLS через `SET LOCAL app.user_id` — если SQLPage даёт транзакцию на запрос.

## Черновик слайсов (для проверки графа)

- S0 Gate: скелет репо + Metabase spike (time-box 1 день) на эталонном сценарии (продажи по дню → заказы по дню+региону → строки заказа, back восстанавливает фильтры); ADR с решением.
- S1 Foundation: docker-compose (PostgreSQL 17 + SQLPage), демо-данные (sales/orders/order_items), роли, миграционный раннер (plain SQL + `schema_version` + advisory lock, идемпотентно), схема `assist` v1.
- S2 Report contract: конвенция функций `reporting.*`, 3 эталонных отчёта, регистрация в `assist`, execution policy (timeout, max_rows).
- S3 SQLPage shell: `index.sql` (каталог по ACL), layout, auth (login, users, password hash), сессия.
- S4 Generic report page: форма параметров из метаданных, валидация типов, вызов, таблица + серверная пагинация, `truncated`, audit.
- S5 Drill-down: `report_link` → ссылки в строках, mapping полей → параметров, breadcrumb из URL, NULL-семантика.
- S6 Charts + export: chart-компонент SQLPage, CSV-export с тем же ACL и лимитом.
- S7 Authoring workflow: как автор добавляет отчёт (migration + insert), draft/published, CI (миграции на чистую БД, smoke).
- S8 Hardening: тесты ACL/RLS, timeout/cancel UX, тест на 100k строк, backup/upgrade, threat checklist, документация.
- Граф: S0→S1→S2; S1→S3; S2,S3→S4; S4→S5; S4→S6; S2,S4→S7; S5,S6,S7→S8.

## Что нужно от тебя

**Q1. Вердикт по п.2–3.** Правильно ли строить проект на SQLPage и отклонить Metabase как базу? Или честнее «Metabase и точка, проект SQLplus не нужен»? Или custom стек? Дай один чёткий вердикт с аргументами, а не перечень опций.

**Q2. Факты о SQLPage (актуальная версия, сентябрь 2026) — подтверди или опровергни каждый, с указанием источника (docs/README/changelog) или пометкой «по памяти, проверить»:**
- bind-параметры для `$param`/`:param` (не конкатенация);
- варианты аутентификации: компонент `authentication` (hash паролей), basic auth, OIDC/SSO; `sqlpage.user_info`;
- транзакционная семантика запроса: одна транзакция на HTTP-запрос? работает ли `SET LOCAL` / `set_config(..., true)` между statement'ами одной страницы;
- `sqlpage.run_sql`, компонент `dynamic` (рендер компонентов из JSON), `sqlpage.variables`, `sqlpage.fetch`;
- один экземпляр SQLPage = одна БД (нет мульти-БД);
- настройки пула соединений и таймаутов; способ задать `statement_timeout`;
- стриминг больших результатов, компонент `csv` для экспорта, `table` с ссылками/markdown в ячейках, серверная пагинация;
- компонент `chart` (движок?) и `form` (типы полей, required, default);
- hot-reload `.sql`, docker-образ, размер/производительность.

**Q3. Дизайн п.6:** динамический диспетчер (`RETURNS SETOF jsonb` + `dynamic`) vs «страница на отчёт». Что выбрать для v1 и почему; какие подводные камни у динамического (типы колонок, форматирование, сортировка, безопасность `EXECUTE`).

**Q4. Слайсы и граф:** что лишнее, чего не хватает, где неверные зависимости, что стоит поставить раньше (например, auth до generic page или после). Предложи исправленный список.

**Q5. Альтернативы:** есть ли на GitHub (состояние на сентябрь 2026) решение, **существенно** лучше SQLPage для сценария «SQL-first, metadata-driven каталог отчётов с drill-down, PostgreSQL, self-host, MIT/Apache»? Назови только если реально лучше, с обоснованием; иначе скажи «нет».

## Формат ответа

1. `## Вердикт` — 5–10 строк.
2. `## Поправки к решению` — нумерованный список: что менять, почему, уверенность (high/medium/low).
3. `## Факты SQLPage` — таблица: факт | подтверждено/опровергнуто/не уверен | источник.
4. `## Дизайн generic-страницы` — рекомендация и подводные камни.
5. `## Исправленные слайсы и граф` — список слайсов + граф зависимостей в виде `A → B`.
6. `## Риски` — top-5 с митигацией.
7. `## Альтернативы` — ответ на Q5.

Не пиши код проекта. Не создавай файлы.
