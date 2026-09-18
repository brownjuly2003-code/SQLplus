# Capability: operations

## Requirement: Windows Selector loop и fail-closed health
Процесс api SHALL устанавливать `WindowsSelectorEventLoopPolicy` до создания loop. `GET /health/live` SHALL отвечать без `assist`; `GET /health/ready` SHALL проверять пул `assist` и миграции и SHALL давать HTTP 503, если `assist` недоступен (`docs/EXEC_PIPELINE.md` §7; `docs/EVIDENCE.md` S1b3-1; `docs/API.md` health; `plan.md` S2a).

### Scenario: health ready 503 при недоступном assist
- **GIVEN** процесс api запущен; `assist` остановлен
- **WHEN** вызывают `GET /health/live` и `GET /health/ready`
- **THEN** live даёт HTTP 200; ready даёт HTTP 503 и `error_class=service_unavailable`; Windows policy — Selector, не Proactor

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
