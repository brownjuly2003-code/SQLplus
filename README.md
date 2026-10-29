# SQLplus

Metadata-driven интерфейс аналитических отчётов над PostgreSQL. SQL-авторы описывают отчёты в интерфейсе (SQL с параметрами, колонки, связи drill-down), остальные пользователи открывают каталог, фильтруют, проваливаются по связям и выгружают CSV. Backend — FastAPI, frontend — React, метаданные — в собственной базе `assist`. Внешний NL-сервис подключается как опция.

Статус (2026-10-01): фаза 0 завершена, R1 PASS. Backend реализует auth и сессии, подключения и ACL, валидацию SQL и выполнение отчётов, каталог и draft API, seal, publish/retire, историю и ACL отчётов, экспорт/импорт ревизий. Завершены S5a/S5b, S6a и S6b: интерфейс в `web/` с входом/reset, темами, Ctrl+K, мобильной навигацией, каталогом и экраном отчёта. Форма строится из metadata; AG Grid подгружает NDJSON по страницам, параметры/сортировка/позиция сохраняются в URL. S6b включает закрытый presentation contract, безопасный ECharts-график, точное форматирование и семь отдельных состояний результата. Полная браузерная приёмка — 81/81, включая WCAG 2.2 A/AA. M-FIRST на Windows ×100k: p95 клиента 622 мс ≤1000, сервера 35 мс ≤300; 3 прогрева и 20 замеров на 101 285 строках. Актуальное состояние и доказательства — [docs/SESSION_HANDOFF.md](docs/SESSION_HANDOFF.md).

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
| `docs/OPS.md` | Эксплуатация: алерты и метрики запусков по таймеру, runbooks — пул исчерпан, `assist` недоступен, ключ секретов скомпрометирован, цель недоступна |
| `docs/CONTRACTS_INDEX.md` | 19 таблиц/189 полей, DTO и enums, 51 endpoint → исполнение/security/UI/приёмка; R1 — `docs/reviews/REVIEW_astra_R1.md` |
| `docs/EVIDENCE.md` | Evidence gate S1c: 17 находок пяти проб, изменения контрактов, kill-criteria и решение GO |
| `docs/specs/` | Durable specs: 14 capability-файлов, requirement со scenario в формате GIVEN/WHEN/THEN (текущий счёт — `myflow_new specs check`); на них ссылаются задачи фаз 1–3; слайс кода дополняет спеку до кода |
| `docs/SPECS_INDEX.md` | Capability → слайсы плана; покрытие 114 ID (UX, UI, M-*, SEC-*, SI) сценариями; расхождения контрактов; проверка — `tests/test_specs_coverage.py` |
| `plan.md` | **План v3**: после S1c остаётся 21 слайс (35–59 рабочих дней с резервом), граф зависимостей, DoD, ревью-точки R1–R4 и риски |
| `env/` | Среда: установщики PostgreSQL 16 (Windows — EDB, iMac — Postgres.app), роли и гранты, сборка Northwind ×1/×100k/×1M, `verify_env.py`; реальный вывод обеих машин — в `env/README.md` |
| `spikes/` | Одноразовые пробы S1b до кода продукта; S1b1 подтвердил toolchain и рекомендует TypeScript 6.0.3, S1b2 доказал tokenizer/pglast на 121 SQL, S1b3 — execution/cancellation, S1b4 — bounded serialization, S1b5 — NDJSON datasource и AG Grid |
| `api/` | FastAPI/Python 3.13, `uv`, PostgreSQL 16: auth/CSRF, подключения и секреты, run/NDJSON, каталог/draft, seal/publication, история, ACL, Git-экспорт/импорт ревизий. Синхронизация, миграции, тесты и запуск — [api/README.md](api/README.md) |
| `web/` | React/TypeScript frontend S5a/S5b/S6a/S6b: вход/reset, каталог, форма, грид и график отчёта, URL, темы, Ctrl+K, сессии/CSRF, WCAG A/AA и M-FIRST. Запуск и проверки — [web/README.md](web/README.md) |
| `tests/` | pytest-проверки слайсов фазы 0, статическая сверка миграции S2a2 с `docs/DATA_MODEL.md` и покрытие спек; живую базу и сеть не трогают |
| `docs/reviews/` | Независимые ревью: codex sol (три прохода, третий — по v2 с разбором решений), grok-4.6 |
| `archive/` | Исходная идея (`task.txt`), ресёрч готовых решений (`astra.md`), ответы владельца, архитектура и план v1/v2, промпты ревью |
| `docs/SESSION_HANDOFF.md` | Приёмка S6b, команды проверок, M-FIRST и разбор axe incomplete |
| `HANDOFF.md` | Указатель на актуальную передачу и архив прежних этапов |

Запуск backend — [api/README.md](api/README.md), интерфейса — [web/README.md](web/README.md). Доказательства S6b и границы реализованного — [docs/SESSION_HANDOFF.md](docs/SESSION_HANDOFF.md).
