# Capability: operations

## Requirement: Windows Selector loop и fail-closed health
Процесс api SHALL устанавливать `WindowsSelectorEventLoopPolicy` до создания loop. `GET /health/live` SHALL отвечать без `assist`; `GET /health/ready` SHALL проверять пул `assist` и миграции и SHALL давать HTTP 503, если `assist` недоступен (`docs/EXEC_PIPELINE.md` §7; `docs/EVIDENCE.md` S1b3-1; `docs/API.md` health; `plan.md` S2a).

### Scenario: health ready 503 при недоступном assist
- **GIVEN** процесс api запущен; `assist` остановлен
- **WHEN** вызывают `GET /health/live` и `GET /health/ready`
- **THEN** live даёт HTTP 200; ready даёт HTTP 503 и `error_class=service_unavailable`; Windows policy — Selector, не Proactor

## Requirement: X-SQLplus-Trace-Id и allowlist access-лога
Каждый HTTP response SHALL нести заголовок `X-SQLplus-Trace-Id` со значением lowercase canonical UUID `trace_id` этого request. Тот же `trace_id` SHALL присутствовать в каждом structured JSON-логе, изданном пока request обслуживается. Access record SHALL писаться приложением (uvicorn access log SHALL быть выключен) одной JSON-строкой на stdout и SHALL содержать только поля allowlist `docs/SECURITY.md` §6.2: timestamp, severity, service/version, `trace_id`, route template без query string, method, status, duration, safe `message_key`. SHALL NOT содержать bodies, headers, raw URL query, cookies, имена или значения переменных окружения, DSN, ключ, raw SQL, client IP или user-agent (`docs/API.md` §Конвенции; `docs/SECURITY.md` §6.2, SI-17). Необработанное исключение внутри route SHALL давать HTTP 500 с четырёхпольным конвертом `error_class=internal`, тем же `trace_id` в заголовке и теле, `Content-Type: application/json; charset=utf-8`; текст исключения, stack и значения SHALL NOT попадать в тело, stdout или stderr; для этого request SHALL быть ровно одна allowlist-запись со status 500 и тем же `trace_id`. Method, который индекс эндпоинтов не объявляет для path, SHALL обрабатываться как неизвестный маршрут: HTTP 404, `error_class=not_found`, без заголовка `Allow` (`docs/API.md` §Конвенции).

### Scenario: header trace_id совпадает с allowlist access record
- **GIVEN** процесс api запущен с валидными `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY`
- **WHEN** вызывают `GET /health/live` с query-sentinel, cookie-sentinel и header-sentinel
- **THEN** HTTP 200 и `{status:"ok"}`; `X-SQLplus-Trace-Id` — lowercase UUID 8-4-4-4-12; на stdout одна JSON access-запись с тем же `trace_id`, route template `/health/live` и status 200; query, cookie, header, DSN password, ключ и client address в записи и в остальном captured output отсутствуют

### Scenario: unhandled exception даёт 500 internal и тот же trace_id
- **GIVEN** процесс api запущен с валидными `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY`; маршрут возбуждает исключение с текстом-sentinel
- **WHEN** вызывают этот маршрут
- **THEN** HTTP 500; `Content-Type: application/json; charset=utf-8`; конверт `error_class=internal` с четырьмя полями; `X-SQLplus-Trace-Id` равен `trace_id` тела; текст sentinel отсутствует в теле и в captured stdout/stderr; ровно одна JSON access-запись со status 500 и тем же `trace_id`

### Scenario: необъявленный method известного path — 404 not_found
- **GIVEN** процесс api запущен с валидными `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY`
- **WHEN** вызывают `POST /health/live`
- **THEN** HTTP 404; `Content-Type: application/json; charset=utf-8`; конверт `error_class=not_found` с четырьмя полями; `X-SQLplus-Trace-Id` равен `trace_id` тела; заголовка `Allow` нет

## Requirement: миграции поднимают иммутабельный DDL DATA_MODEL
Alembic SHALL создавать все таблицы `docs/DATA_MODEL.md` включая triggers immutability и CHECK `run.status`/`completeness`. `UPDATE report_revision` вне HTTP SHALL получать ошибку триггера (`docs/DATA_MODEL.md` DDL; `plan.md` S2a).

### Scenario: alembic upgrade/downgrade и trigger на report_revision
- **GIVEN** чистая база `assist`
- **WHEN** выполняют `alembic upgrade head`, `downgrade base`, снова `upgrade head`, затем `UPDATE report_revision`
- **THEN** upgrade/downgrade exit 0; UPDATE даёт SQLSTATE 55000; список таблиц совпадает с `docs/DATA_MODEL.md`

## Requirement: graceful shutdown за 35 с отменяет outstanding runs
Admission SHALL закрываться по SIGTERM (Windows — эквивалент graceful, не `taskkill /F`): новые SQL runs и asks SHALL получать HTTP 503. После drain 30 с незавершённые SHALL становиться `cancelled`/`cancelled`. `exit_s` до исчезновения pid SHALL быть ≤ 35 с (`docs/ACCEPTANCE.md` §7.5; `docs/EXEC_PIPELINE.md` §9.2; `docs/EVIDENCE.md` S1b3-5).

### Scenario: M-SHUTDOWN — SIGTERM drain 30 с, exit ≤ 35 с
- **GIVEN** долгий SQL `run.status=running`; если X1 установлен — параллельно active extension ask
- **WHEN** посылают graceful shutdown и пока process жив шлют новую операцию
- **THEN** новая операция даёт HTTP 503; outstanding после drain имеет `status=cancelled` и `error_class=cancelled`; естественно завершившиеся outcomes сохранены; `exit_s ≤ 35`

## Requirement: чистая установка по DEPLOY.md ≤ 30 минут
Часы `M-INSTALL` SHALL включать только императивные шаги `DEPLOY.md` после prerequisites §8.1. Стоп SHALL требовать `GET /health/ready` HTTP 200, UI login bootstrap-admin и процесс api способом `DEPLOY.md` (`docs/ACCEPTANCE.md` §8).

### Scenario: M-INSTALL — ready 200 и UI login за ≤ 30 минут
- **GIVEN** PostgreSQL 16, Python 3.13, Node 24 и git уже в PATH; репозиторий склонирован; базы `assist`/`northwind*` ещё нет
- **WHEN** стартуют часы на первой императивной команде `DEPLOY.md` и выполняют документ без правки кода
- **THEN** `GET /health/ready` HTTP 200; bootstrap-admin входит через UI login на оболочку (не 5xx, не форма логина); стоп − старт ≤ 30 минут астрономических
