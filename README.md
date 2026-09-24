# SQLplus

Metadata-driven интерфейс аналитических отчётов над PostgreSQL. SQL-авторы описывают отчёты в интерфейсе (SQL с параметрами, колонки, связи drill-down), остальные пользователи открывают каталог, фильтруют, проваливаются по связям и выгружают CSV. Backend — FastAPI, frontend — React, метаданные — в собственной базе `assist`. Внешний NL-сервис подключается как опция.

Статус (2026-09-24): закрыты S0a–S0c, S1a1–S1aR, S1b1–S1b5, evidence gate S1c и durable specs S1d — фаза 0 завершена. R1 PASS; все 17 находок проб перенесены в контракты, ADR-C2=4 и ADR-C5=5, дан GO на код продукта. Требования для задач фаз 1–3 — 14 capability-спек в `docs/specs/`. Закрыты семь слайсов кода: S2a и S2b завершены, S2c идёт. S2a1 (`75e5d9a`) — backend skeleton в `api/`: uv-проект, конфиг, JSON-логи, `/health/live`, Windows Selector loop. S2a2 (`6e883bd`) — Alembic `0001` из `docs/DATA_MODEL.md` и fail-closed `/health/ready`; с него тестам `api/` нужен локальный PostgreSQL 16. S2a3 (`3152115`) — маршруты всех 51 строк индекса `docs/API.md`: не-health эндпоинты без реализации отвечают 501 `not_implemented`, malformed path id и путь с `/` или переводом строки в конце дают 404 `not_found`, а `tools/openapi_diff.py` сверяет OpenAPI приложения с индексом (`0 differences (51 operations)`). S2b1 (`4a344aa`) — login с Argon2id и lockout (`FOR UPDATE`), серверные сессии с idle 30 минут и absolute 12 часов, cookie `sqlplus_session`, guard сессии, `GET /api/v1/auth/me` и `/auth/csrf`; JSON-тела разбираются строго, ошибка даёт 400 `invalid_request`, а не 422. S2b2 (`c22d47f`) — стадии guard session → CSRF → role gate (403 `csrf` и `denied`, отказ не продлевает сессию), logout и logout-all (204, cookie очищается теми же атрибутами), password policy 15..1024 символов и `PUT /api/v1/auth/password`: смена пароля отзывает все сессии пользователя и выдаёт новую; сервисная операция `sqlplus.users.change_user` отзывает сессии при смене роли и деактивации. S2b3 (`f7d6ab2`) — сброс пароля одноразовой подписанной ссылкой: `POST /api/v1/auth/password/reset` отвечает 204 и отзывает все сессии пользователя, любой отказ token — одно 400; операторский CLI `sqlplus admin create`, `admin reset-link` и `sessions revoke-all` без секретов в выводе; форматы `SQLPLUS_SECRET_KEY` (32 байта в base64url) и `SQLPLUS_PUBLIC_ORIGIN`. S2c1 — keyring (`SQLPLUS_SECRET_KEY_VERSION`) и AES-256-GCM envelope секретов подключений и расширений (`pycryptodomex`, ключ через HKDF, AAD привязан к строке), офлайн-команда `sqlplus secrets rotate`: перешифровка всех envelope в одной транзакции под maintenance lock с откатом при любой ошибке. Exact chart schema остаётся блокирующим DoD S6b.

На Windows не разворачивать WSL, Docker и подобное окружение: для этого использовать Mac. Системный Node 22 не заменять; параметры Mac и ограничения — в `HANDOFF.md`.

| Документ | Что внутри |
|---|---|
| `docs/ARCHITECTURE.md` | **Решение v3**: компоненты, модель `assist` (draft-workspace → seal → immutable ревизии), конвейер исполнения, drill-down с версионированным контрактом, авторство, безопасность, критерии современного интерфейса, точка расширения NL, среда и эксплуатация, пробы до кода |
| `docs/ADR-001-platform.md` | Выбор платформы: ограничения владельца, матрица SQLPage / Metabase / Appsmith / собственный стек по двум осям, проверенные версии стека |
| `docs/ACCEPTANCE.md` | Контракт приёмки (S0a): протоколы измерений, эталонные отчёты, матрица требований → слайс → проверка |
| `docs/DATA_MODEL.md` | DDL базы `assist`, инварианты draft/seal/publish и состояния run; проверка — `tools/ddl_check.py` |
| `docs/EXEC_PIPELINE.md` | Валидация SQL, бюджеты, очередь, потоковая выдача, отмена и schema drift |
| `docs/API.md` | HTTP-контракт и индекс эндпоинтов; проверка — `tools/api_index.py`, OpenAPI приложения против индекса — `tools/openapi_diff.py` |
| `docs/SECURITY.md` | Threat model, security-инварианты и негативные тесты |
| `docs/SCREENS.md` | Семь экранов, состояния, URL, API и критерии UX/UI |
| `docs/EXTENSIONS.md` | Реестр расширений, прокси NL и поведение без внешнего сервиса |
| `docs/CONTRACTS_INDEX.md` | 19 таблиц/189 полей, DTO и enums, 51 endpoint → исполнение/security/UI/приёмка; R1 — `docs/reviews/REVIEW_astra_R1.md` |
| `docs/EVIDENCE.md` | Evidence gate S1c: 17 находок пяти проб, изменения контрактов, kill-criteria и решение GO |
| `docs/specs/` | Durable specs: 14 capability-файлов, requirement со scenario в формате GIVEN/WHEN/THEN (текущий счёт — `myflow_new specs check`); на них ссылаются задачи фаз 1–3; слайс кода дополняет спеку до кода |
| `docs/SPECS_INDEX.md` | Capability → слайсы плана; покрытие 114 ID (UX, UI, M-*, SEC-*, SI) сценариями; расхождения контрактов; проверка — `tests/test_specs_coverage.py` |
| `plan.md` | **План v3**: после S1c остаётся 21 слайс (35–59 рабочих дней с резервом), граф зависимостей, DoD, ревью-точки R1–R4 и риски |
| `env/` | Среда: установщики PostgreSQL 16 (Windows — EDB, iMac — Postgres.app), роли и гранты, сборка Northwind ×1/×100k/×1M, `verify_env.py`; реальный вывод обеих машин — в `env/README.md` |
| `spikes/` | Одноразовые пробы S1b до кода продукта; S1b1 подтвердил toolchain и рекомендует TypeScript 6.0.3, S1b2 доказал tokenizer/pglast на 121 SQL, S1b3 — execution/cancellation, S1b4 — bounded serialization, S1b5 — NDJSON datasource и AG Grid |
| `api/` | Backend: FastAPI на Python 3.13, `uv`, pins S1c. Конфиг из env, JSON-логи с `trace_id`, Alembic `0001` (схема `assist`), `/health/live` и `/health/ready`, login, сессии и `/auth/me`/`/auth/csrf` (S2b1), CSRF и role gate, logout, logout-all и смена пароля (S2b2), сброс пароля и операторский CLI (S2b3), keyring, шифрование секретов и `secrets rotate` (S2c1), заглушки остальных эндпоинтов `docs/API.md` (501). Синхронизация, миграции, тесты (нужен PostgreSQL 16) и запуск — `api/README.md` |
| `tests/` | pytest-проверки слайсов фазы 0, статическая сверка миграции S2a2 с `docs/DATA_MODEL.md` и покрытие спек; живую базу и сеть не трогают |
| `docs/reviews/` | Независимые ревью: codex sol (три прохода, третий — по v2 с разбором решений), grok-4.6 |
| `archive/` | Исходная идея (`task.txt`), ресёрч готовых решений (`astra.md`), ответы владельца, архитектура и план v1/v2, промпты ревью |
| `HANDOFF.md` | Где остановилась работа и как продолжить: MyFlow, роли, iMac-часть, очередь задач |

Дальше: остаток S2c — runtime и проверка подключения (S2c2), admin API подключений (S2c3), ACL (S2c4); затем S3a — bind rewrite и AST-валидация SQL. Как синхронизировать и запустить `api/` — `api/README.md`. Точное состояние и ограничения — в `HANDOFF.md`.
