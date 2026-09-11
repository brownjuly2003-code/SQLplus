# SQLplus — план работ v2 (слайсы и граф зависимостей)

Основание: `docs/ARCHITECTURE.md` v2, `docs/ADR-001-platform.md`, решения владельца `archive/answers.txt`. История: `archive/plan_v1.md`.
Размеры: S ≈ полдня, M ≈ 1–2 дня, L ≈ 3–4 дня одного человека с ИИ-ассистентом. Всего 16 слайсов, ориентир 30–40 рабочих дней до релиз-кандидата.
Правила: один агент серийно; слайс = одна MyFlow-задача, один коммит, полный гейт; слайс закрыт только по наблюдаемому DoD. Простые слайсы (помечены `opus-high`) — writer Opus high; остальные — по умолчанию оркестратора. Ревью-точки (R) обязательны.

## Граф зависимостей

```mermaid
graph TD
  S0[S0 Acceptance + среда + Northwind] --> S1[S1 Контракты: OpenAPI, схема assist, экраны · R1 sol]
  S1 --> S2[S2 Backend foundation: auth, роли, подключения]
  S2 --> S3[S3 Governed executor]
  S3 --> S4[S4 Каталог и авторство API]
  S2 --> S5[S5 Frontend foundation: shell, login, каталог]
  S3 --> S6[S6 Экран отчёта: форма, грид, график, состояния]
  S4 --> S6
  S5 --> S6
  S6 --> S7[S7 Авторский редактор · R2 cxkm]
  S6 --> S8[S8 Drill-down и URL-состояние]
  S6 --> S9[S9 Экспорт CSV]
  S5 --> S10[S10 Админка и журнал запусков]
  S4 --> S10
  S7 --> S11[S11 Точка расширения NL]
  S8 --> S12[S12 Security hardening · R3 security-review]
  S9 --> S12
  S10 --> S12
  S11 --> S12
  S9 --> S13[S13 Нагрузка и бюджеты]
  S8 --> S13
  S12 --> S14[S14 Ops: упаковка, миграции, бэкап, CI]
  S13 --> S14
  S14 --> S15[S15 Release candidate: чистая установка на iMac, документация · R4 sol]
```

Критический путь: S0 → S1 → S2 → S3 → S4 → S6 → S7 → S11 → S12 → S14 → S15.
Порядок серийной работы: S0, S1, S2, S3, S4, S5, S6, S7, S8, S9, S10, S11, S12, S13, S14, S15.

## Фаза 0 — Основание без кода продукта

### S0 — Acceptance contract, среда, данные · M · `opus-high`
- `docs/ACCEPTANCE.md`: 8 пунктов UX-контракта + 9 критериев «современного интерфейса» (ARCHITECTURE §8) как pass/fail с порогами; эталонный сценарий на Northwind: «Продажи по месяцам и категориям → заказы за месяц по категории → строки заказа → Back → Back»; роли admin/author/viewer; kill-criteria.
- Среда: PostgreSQL 16.15 службой Windows (EDB), кластер с базами `assist` и `northwind`, роли `assist_app` (rw на `assist`) и `northwind_ro` (read-only); на iMac — Postgres.app 16 с теми же скриптами. Скрипты `env/pg_init.sql`, `env/README.md`.
- Northwind PG (`pthom/northwind_psql`) + `env/northwind_amplify.sql` (размножение заказов ×N: 100k и 1M строк `order_details`, даты сдвигаются, ключи уникальны).
- Скелет репо: `git init`, `api/`, `web/`, `env/`, `docs/`, `.gitignore`, `README.md`; лицензии зависимостей — `docs/LICENSES.md` (из ADR-001).
- DoD: `psql` под `northwind_ro` читает и не может писать; размноженная база даёт заявленные объёмы; `ACCEPTANCE.md` — у каждого критерия процедура и порог; на iMac те же скрипты проходят.
- Зависимости: нет.

### S1 — Контракты (design freeze) · L · **R1: третий проход sol**
- `docs/API.md` + `api/openapi.yaml` v1 (черновик руками, потом генерируется FastAPI): auth (`login`, `logout`, `me`), catalog (`GET /reports`, `GET /reports/{slug}`), run (`POST /reports/{slug}/run` с `{params, sort, offset, kind}` → конверт §4 ARCHITECTURE), drill (`POST /reports/{slug}/drill`), export, authoring (reports/revisions/params/columns/links/publish/preview), admin (users, connections, runs), ext (`/ext/nl/ask`), health.
- `docs/DATA_MODEL.md` + `api/migrations/0001` (Alembic, черновик DDL): все таблицы §3, триггеры immutability, CHECK-и, индексы, вычисляемый статус ревизии.
- `docs/SCREENS.md`: 7 экранов текстом и ASCII-макетами: login, каталог, отчёт (таблица/график, форма, breadcrumb, состояния), редактор автора, история ревизий, админка (пользователи, подключения, журнал), вкладка «Спросить». Для каждого — какие эндпоинты и URL-параметры.
- `docs/EXEC_PIPELINE.md`: конвейер §4 по шагам с error_class, бюджеты по умолчанию, обёртка сортировки/пагинации, поведение при отмене.
- Проверки предположений §12 ARCHITECTURE: `pglast` на корпусе SQL (20 кейсов), psycopg серверный курсор + `READ ONLY` + `SET LOCAL` + отмена при разрыве (скрипт-проба на Northwind, не продукт).
- DoD: sol-ревью контрактов без high-дефектов; пробы §12 задокументированы с результатом; владелец утвердил `SCREENS.md`.
- Зависимости: S0.

## Фаза 1 — Вертикальный срез

### S2 — Backend foundation · M
- `api/`: `uv`-проект (Python по ADR-001), FastAPI, конфиг из env (`SQLPLUS_DATABASE_URL`, `SQLPLUS_SECRET_KEY`), структурные логи с `trace_id`, `/api/health`.
- Alembic-миграции control plane из S1; пул к `assist`.
- Auth: argon2id, серверные сессии, cookie `HttpOnly/Secure/SameSite`, CSRF, rate limit на login; роли admin/author/viewer как зависимость FastAPI.
- Реестр подключений: CRUD (admin), шифрование секрета, `test connection`, пул на подключение (lazy, лимит), read-only проверка при добавлении (`SHOW transaction_read_only`, попытка `CREATE TEMP TABLE` должна упасть).
- Тесты: pytest + тестовая база; негативные — доступ без сессии, чужая роль, неверный пароль N раз.
- DoD: `uv run pytest` зелёный; `curl` без cookie → 401; admin добавляет `northwind` через API, секрет не возвращается ни одним эндпоинтом (тест grep по ответам).
- Зависимости: S1.

### S3 — Governed executor · L
- Модуль `exec`: валидация SQL (`pglast`: один statement, SELECT/WITH, запрет `INTO`/`FOR UPDATE`/`COPY`), обёртка `SELECT * FROM (<sql>) q ORDER BY … LIMIT :cap+1 OFFSET :off` с allowlist сортировки и `key_columns`, транзакция `READ ONLY` + `SET LOCAL statement_timeout/lock_timeout/idle_in_transaction_session_timeout`, серверный курсор, `row_cap+1`, `byte_cap`, отмена при разрыве клиента, `completeness`, `trace_id`, двухфазная запись `run`, reaper.
- Классы ошибок: `invalid_parameter`, `denied`, `sql_rejected`, `timeout`, `byte_cap`, `connection`, `driver` — каждый с тестом.
- Тесты на Northwind: типы колонок сохраняются (date, numeric, text, bool, uuid, array), NULL-параметры, 100k с `row_cap=500`, таймаут 100 мс, обрыв клиента → запрос исчезает из `pg_stat_activity` ≤ 5 с, `run` для упавшего запуска остаётся с `error_class`.
- DoD: все тесты зелёные; `docs/EXEC_PIPELINE.md` совпадает с реализацией (ревью diff).
- Зависимости: S2.

### S4 — Каталог и авторство API · M
- Эндпоинты authoring из S1: создать отчёт, новая ревизия (immutable), параметры, `preview` (уменьшенный бюджет, только author/admin), автозахват колонок из описания курсора, правка метаданных колонок, `key_columns`/`default_sort`, публикация/retire через `publication_event` в одной транзакции, история ревизий, ACL.
- Каталог: список по ACL и статусу, папки, поиск по названию.
- Экспорт/импорт в Git-формат (`sqlplus export/import`, YAML+SQL на ревизию) — CLI-команды.
- DoD: сценарий API-тестом: author создаёт отчёт → preview → колонки захвачены → публикует → viewer видит и запускает → author публикует r2 → r1 `retired`, `publication_event` содержит 3 записи; попытка `UPDATE report_revision` в тесте → ошибка триггера; экспорт → импорт на чистой базе даёт тот же `sql_hash`.
- Зависимости: S3.

### S5 — Frontend foundation · M
- `web/`: Vite + React + TypeScript strict, Tailwind v4 + shadcn/ui, TanStack Router (file-based) + Query, `openapi-typescript` из `/openapi.json`, темы light/dark/system, командная палитра (`Ctrl+K`) как shell-компонент, layout, страница login, каталог (список, папки, поиск), страница 404/403.
- Решение TS 7 vs 6 по совместимости плагинов (ADR-001) — фиксируется в `web/README.md`.
- Playwright: smoke «login → каталог → открыть отчёт по палитре» (пока на заглушке отчёта).
- DoD: `npm run build` без предупреждений типов; Playwright smoke зелёный; axe без критичных нарушений на login и каталоге; скриншоты обеих тем в `docs/img/`.
- Зависимости: S2.

### S6 — Экран отчёта · L
- Один metadata-driven маршрут `/r/$slug`: форма параметров из `report_parameter` (типы → контролы shadcn; required; default; список значений), `ReportGrid` (AG Grid Community, Infinite Row Model → `POST run` с `offset/sort`), `ReportChart` (ECharts по `chart_config`), состояние `params/sort/offset` в URL (TanStack Router search params, типизированные).
- Пять состояний: пусто, обрезано (`completeness=truncated` + подсказка про экспорт/фильтры), таймаут, нет прав, неверный параметр — каждое своим компонентом.
- Отклик: первая страница на Northwind×100k ≤ 2 с (порог из `ACCEPTANCE.md`).
- DoD: `ACCEPTANCE.md` п.1, 2, 5, 7, 8 и критерии «современного интерфейса» 1, 2, 3, 5, 6 проходят на эталонном отчёте «Продажи по месяцам»; Playwright покрывает пять состояний; клавиатурная навигация по гриду проверена.
- Зависимости: S3, S4, S5.

### S7 — Авторский редактор · L · **R2: `/cxkm` ревью diff**
- Маршрут `/authoring/$slug`: CodeMirror 6 с подсветкой PostgreSQL, панель параметров, кнопка «Предпросмотр» (тот же `ReportGrid` с бюджетом preview), захват колонок → таблица метаданных колонок (label, format, visible, sortable, sensitivity, key), `default_sort`, визуализация и `chart_config` (форма, не JSON руками), ACL, публикация с подтверждением, история ревизий с diff SQL, откат = публикация прежней как новой.
- Валидация SQL показывает позицию ошибки парсера.
- DoD: `ACCEPTANCE.md` п.1 целиком через UI: автор создаёт три эталонных отчёта Northwind без деплоя и без правки frontend; viewer их видит после публикации; попытка опубликовать без `key_columns` → понятная ошибка.
- Зависимости: S6.

## Фаза 2 — Drill, экспорт, администрирование, расширение

### S8 — Drill-down и URL-состояние · M
- Редактор связей в авторском экране (колонка-триггер → целевой отчёт → mapping колонок на параметры); в гриде — ячейки-ссылки, меню при нескольких связях, NULL → без ссылки.
- Backend `drill`: проверка пары (revision, target, mapping) против опубликованных `report_link`; иначе `denied`.
- URL: `path` со стеком ≤ 5 шагов; breadcrumb; Back восстанавливает параметры, сортировку и `offset` родителя.
- DoD: `ACCEPTANCE.md` п.3, 4: три уровня Northwind, Back×2, ссылка из адресной строки открывается коллегой с тем же состоянием; подмена `target` в запросе → 403; колонка с `sensitivity=pii` не предлагается как триггер.
- Зависимости: S6.

### S9 — Экспорт CSV · S · `opus-high`
- `POST /reports/{slug}/export`: та же ревизия и ACL, `can_export`, `export_budget` (свои `row_cap`/`byte_cap`/`timeout_ms`), потоковый ответ из серверного курсора, маскирование `pii`/`secret`, `run.kind=export`, отмена при разрыве.
- UI: кнопка в гриде, уведомление об обрезке.
- DoD: `ACCEPTANCE.md` п.6; 1M строк с `export_budget.row_cap=200k` → файл 200k строк и пометка «обрезано»; память процесса api во время экспорта не растёт более чем на 100 МБ (замер); без `can_export` → 403.
- Зависимости: S6.

### S10 — Админка и журнал запусков · M · `opus-high`
- Маршруты `/admin/users`, `/admin/connections` (создать, проверить, отключить; секрет вводится и никогда не показывается), `/admin/runs` (фильтры по пользователю, отчёту, `error_class`, `completeness`; ссылка на trace_id), `/admin/extensions`.
- DoD: admin заводит viewer, подключение и видит его первый запуск в журнале; author не видит `/admin/*` (403 и скрытие пункта меню); журнал показывает упавший запуск с `error_class=timeout`.
- Зависимости: S4, S5.

### S11 — Точка расширения NL · S
- `extension` CRUD (admin), контракт `POST {base_url}/v1/ask` (§9 ARCHITECTURE) в `docs/EXTENSIONS.md`, backend-прокси с таймаутом и `run.kind=ext`, вкладка «Спросить»: вопрос → ответ → таблица (если есть `rows`) → «Сохранить как черновик» (создаёт ревизию из `sql`, открывает редактор).
- Заглушка-сервис `env/nl_stub.py` (FastAPI, 30 строк), возвращающая фиксированный ответ по контракту — только для тестов.
- DoD: при выключенном расширении вкладки нет; со стабом «сохранить как черновик» открывает редактор с SQL и захваченными колонками после предпросмотра; недоступность сервиса → понятная ошибка, остальной продукт работает.
- Зависимости: S7.

## Фаза 3 — Готовность к продакшену

### S12 — Security hardening · M · **R3: `/security-review`**
- `docs/SECURITY.md`: threat model STRIDE по §7 ARCHITECTURE; таблица «угроза → контроль → тест».
- Корпус атак на валидацию SQL (multi-statement, комментарии, `;` в строках, `SELECT … INTO`, `pg_sleep` в бюджете, `COPY`, DDL в CTE, функции-обёртки), на параметры (тип, размер, unicode), на сортировку (инъекция имени колонки), на drill (подмена target/mapping), на сессии (fixation, CSRF), на экспорт (обход ACL и бюджета), на секреты (утечка в логах/ответах).
- Заголовки (CSP, HSTS), `npm audit`/`uv` аудит, SBOM.
- DoD: все кейсы корпуса — тесты зелёные; `/security-review` без high; SBOM в артефактах CI.
- Зависимости: S8, S9, S10, S11.

### S13 — Нагрузка и бюджеты · M
- `docs/PERF.md`: Northwind×1M; 5 одновременных пользователей; тяжёлый запрос (join без индекса) → таймаут; серия таймаутов → пул восстанавливается ≤ 10 с; память api при 3 параллельных экспортах; TTFB первой страницы.
- Матрица PostgreSQL 16/17/18 для executor-тестов (iMac и Windows).
- DoD: все пороги `ACCEPTANCE.md` pass; регрессия бюджетов защищена тестом с порогами.
- Зависимости: S8, S9.

### S14 — Ops: упаковка, миграции, бэкап, CI · M · `opus-high`
- `uv build`; frontend статика через FastAPI (`/`) или nginx-пример; systemd-юнит; compose-файл как альтернатива для прод; `.env.example`; `docs/DEPLOY.md`.
- Alembic upgrade/downgrade репетиция на копии `assist`; `pg_dump`/restore control plane; экспорт ревизий в Git по cron.
- CI (GitHub Actions): `ruff`, `mypy`, pytest с PostgreSQL 16 service, `npm run build`, Playwright, `npm audit`, лицензии.
- Апгрейд Node на 26 LTS, если вышел.
- DoD: CI зелёный на чистом раннере; restore + upgrade + acceptance smoke проходят; чистая установка по `DEPLOY.md` укладывается в 30 минут.
- Зависимости: S12, S13.

### S15 — Release candidate · M · **R4: sol финальная сверка**
- Чистая установка на iMac по `DEPLOY.md` (Postgres.app), Northwind, три эталонных отчёта через UI, полный прогон `ACCEPTANCE.md` вручную и Playwright.
- Документация: `README.md` (5-минутный старт), `docs/AUTHORING.md`, `docs/ADMIN.md`, `docs/USER.md` (для viewer, с картинками), `CHANGELOG.md`, тег `v1.0.0-rc1`.
- Список v2-гэпов (`docs/V2_GAPS.md`): тенанты, OIDC, keyset, чувствительные параметры, RLS, планировщик, реальная NL-интеграция.
- DoD: acceptance на iMac 100 % pass; sol-сверка документации и границ v1 без high; владелец подписывает релиз.
- Зависимости: S14.

## Ревью-точки

| Точка | Когда | Кто | Что |
|---|---|---|---|
| R1 | конец S1 | sol xhigh | контракты API, модель данных, экраны, конвейер — до первой строки кода продукта |
| R2 | конец S7 | `/cxkm` | diff вертикального среза (backend + frontend) |
| R3 | конец S12 | `/security-review` + sol | threat model и корпус атак |
| R4 | конец S15 | sol xhigh | документация, границы v1, готовность |

## Риски и митигации

| Риск | Митигация | Слайс |
|---|---|---|
| Frontend поглощает время владельца | Замороженный набор из 7 экранов, metadata-driven отчёт, типы из OpenAPI, ИИ-writer, Playwright на одном сценарии | S1, S5–S7 |
| `pglast` не покрывает диалект или пропускает не-SELECT | Проба в S1 до кода; корпус атак в S12; read-only транзакция как вторая линия | S1, S3, S12 |
| Бюджеты не спасают от тяжёлых запросов (CPU цели) | `statement_timeout` на каждом запуске + лимит пула на подключение + журнал для админа | S3, S13 |
| TypeScript 7 ломает тулчейн | Решение в S5 с fallback на 6.x | S5 |
| AG Grid Infinite Row Model недостаточно (группировка, пивот) | Осознанно вне v1; Enterprise только по письменному gap в `V2_GAPS.md` | S6, S15 |
| Секреты подключений утекают через логи/ответы | Тест-grep по всем ответам и логам, `secret_ref` вместо значения, шифрование ключом из env | S2, S12 |
| Northwind слишком «чистый», реальные схемы сложнее | Матрица типов в S3; принимать в v2 схемы с schema-qualified именами и кавычками (тест уже в S3) | S3 |
| Внешний NL-сервис меняет контракт | Версия в URL `/v1/`, контракт в `docs/EXTENSIONS.md`, стаб в тестах | S11 |

## Журнал
- 2026-09-10 — план v2 (Claude Fable 5.1) после решений владельца: FastAPI + React, отдельная база `assist`, авторство в интерфейсе, Northwind, без Docker. v1 в `archive/plan_v1.md`. Ожидает R1-ревью sol контрактов после S1; до S1 — сверка самого плана sol (третий проход).
