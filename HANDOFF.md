# HANDOFF — SQLplus

Обновлено 2026-09-18. S2a1 (`api/`: uv-проект, конфиг, JSON-логи,
`/health/live`, Windows Selector loop) закрыт коммитом, в котором лежит этот
файл. Следующая работа — S2a2 (Alembic `0001` и `/health/ready`).

## Как продолжить

Команды — из `D:\SQLplus`, `MF = python C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.

1. `$MF continue` — последний checkpoint, фаза, живые job'ы. Расхождение
   `.myflow` ↔ git ↔ процессы — `$MF reconcile`.
2. Слайс: `$MF next --new-turn --task S2a2` → `$MF writer --task S2a2
   --prompt .myflow/writer/S2a2.md --detach` → одно ожидание `$MF job wait
   <id> --max 3600` в фоне → `$MF done S2a2 --detach` → `$MF review-run
   --detach` → `$MF gate --full` → `git diff --cached --check` → scoped
   commit → `$MF attach-commit S2a2 --summary-file .myflow/summary-S2a2.md`.
3. Push в `origin/main` (github.com/brownjuly2003-code/SQLplus, private)
   после каждого закрытого слайса. Владелец разрешил 2026-09-18: «Комиты и
   пуши тоже на тебе».
4. Шаг гейта `git diff --check` не видит неотслеживаемые файлы (дефект
   контура записан 2026-09-18). До исправления перед коммитом обязателен
   `git diff --cached --check`.

## S2a1: результат

- `api/`: uv-проект `sqlplus` (src layout, точные pins S1c, `httpx2==2.12.0`
  в dev-группе для Starlette TestClient, `api/uv.lock`), модули `config`
  (env, `SecretStr`, ошибка называет переменную без значения), `log`
  (JSON-строка на stdout, allowlist SECURITY §6.2, `trace_id` через
  contextvar), `app` (`/health/live`, `X-SQLplus-Trace-Id`, 404-конверт,
  своя access-запись), `loop` (Selector loop на Windows), `cli`
  (`sqlplus serve`, access log uvicorn выключен).
- Требование «X-SQLplus-Trace-Id и allowlist access-лога» добавлено в
  `docs/specs/operations.md` до кода.
- Тесты `api/tests/` без PostgreSQL (23 passed); как синхронизировать,
  тестировать и запускать — `api/README.md`.
- Пробел контракта закрыт решением оркестратора (detail S2a1, пункты A–F):
  в `docs/API.md` добавлен класс `internal` (500) и правило «method, не
  объявленный для path, — неизвестный маршрут, `404 not_found`, без
  `Allow`». Карта `HTTPException` — явный список: 400 → `invalid_request`,
  401 → `unauthenticated`, 423 → `locked`, 404/405 → `not_found`, всё
  прочее → 500 `internal`. У 400 два класса; `invalid_parameter` выдаёт
  только проверка параметров отчёта.
- Ревью glm-5.3: проход 1 — пять находок (500 без конверта и trace-заголовка,
  заглушённый `uvicorn.error`, 405 без charset, дрейф трёх транзитивных
  пакетов lock, подпись в README), все применены; проход 2 — пять
  опровергнуты как исправленные, две мелкие (таймаут теста занятого порта
  20 → 90 с на холодном старте, неточный комментарий) применены.
- Для S2a3 при старте поправить detail: `api_index` теперь даёт 22 error
  class; заглушка 501 собирает конверт напрямую, а не через
  `HTTPException` (карта S2a1 отдала бы 500 `internal`).

## S1d: результат

- Исполнитель grokw (grok-4.6 xhigh) создал 14 capability-файлов в
  `docs/specs/`: auth, connections, sql-validation, execution, catalog,
  authoring, publication, drill, export, admin, extensions, ui-shell,
  report-screen, operations. Итого 67 requirement / 92 scenario;
  `specs check` — OK.
- Индекс и матрица покрытия лежат в `docs/SPECS_INDEX.md`, а не в
  `docs/specs/README.md`. Причина: контроллер (`mf_specs.py`, `specs_files`)
  разбирает каждый `.md` под `docs/specs/` как capability. README без
  `## Requirement:` валит `specs check`. В `docs/specs/` кладутся только
  файлы `<capability>.md`. Дефект контура записан через `defect --area specs`.
- Вселенная покрытия (тест извлекает её из контрактов заново):
  8 UX + 9 UI + 7 M-* + 69 SEC-* + 21 SI = 114 ID. Каждый ID покрыт хотя бы
  одним scenario. Тест `tests/test_specs_coverage.py` — 13 passed, включая
  in-memory негативы на каждое семейство правил.
- Контракты в S1d не менялись. `spikes/aggrid_infinite/run_checks.py`
  только отформатирован: он был закоммичен в S1b5 без `ruff format` и валил
  fast-гейт. Scope allow записан.
- Ревью glm-5.3, проход 1: три находки, все применены в ремонте 1 —
  устаревший раздел S1d в этом файле, неполная цитата расхождения в
  SPECS_INDEX, два недостающих негативных теста.
- Расхождение контрактов (раздел «Расхождения контрактов» в
  `docs/SPECS_INDEX.md`): «произвольный / подмена target → 403» стоит в
  `docs/ACCEPTANCE.md` §2 и заголовке §9 UX-3 и в DoD S8 `plan.md`.
  Рабочий текст — §9 UX-3 шаги 2–3 и DrillRequest в `API.md`: 403 `denied`
  для чужого `link_id`, 400 `invalid_request` для лишних полей. Спека
  `docs/specs/drill.md` следует `API.md`. Поправить формулировку в detail
  задачи S8 при её заведении.

## Фаза 1: заведённые задачи и настройка гейта

S2a (plan.md) разбит на три задачи, 1 задача = 1 коммит,
`spec_refs: operations`:

- S2a1 — `api/` uv-проект (`sqlplus`, src layout, точные pins ADR-001),
  конфиг из env, JSON-логи с `trace_id` по allowlist SECURITY §6.2,
  `/health/live`, Selector loop на Windows.
- S2a2 — Alembic `0001` из DDL `docs/DATA_MODEL.md` (статичная копия).
  Тест эквивалентности каталога с DDL документа, все `sql-test` блоки,
  round trip upgrade/downgrade/upgrade, `/health/ready`.
- S2a3 — заглушки всех 49 не-health эндпоинтов (501 в runtime, в OpenAPI не
  объявлен). Проверка path-идентификаторов даёт 404, плюс
  `tools/openapi_diff.py` против `API.md`.

Проверено на uv 0.8.23: `uv sync --no-build` отказывается ставить editable
сам проект. Проверка «только wheels» делается командой
`uv sync --directory api --frozen --no-build --no-install-project`, тесты —
`uv run --directory api --frozen pytest -q`.

Гейт под `api/` настроен 2026-09-18, после коммита S1d (`config set`,
причины записаны в журнал):

- `gate.focus_cmd` = `uv run --project api --frozen python -m pytest -q
  {focused_tests}`: focused-тесты идут из корня репозитория в venv `api`,
  корневым тестам нужен только pytest + stdlib.
- fast `api-sync` = `uv sync --directory api --locked --no-build
  --no-install-project`: lock соответствует `pyproject.toml`, все сторонние
  пакеты ставятся из wheels. full `api-pytest` = `uv run --directory api
  --frozen pytest -q`. Оба шага — с `if_exists: api/pyproject.toml`.
- Форматировать и линтовать корневым `python -m ruff` (0.15.22), который
  проверяет гейт, а не ruff 0.16.7 из venv.
- Остальные слайсы фазы 1–3 заводить по мере подхода. Переносить DoD из
  `plan.md` и `spec_refs` из `docs/SPECS_INDEX.md`. Требования для пунктов
  DoD, которых ещё нет в capability-спеке, писать в самом слайсе до кода.
  Пример: в S2a1/S2a3 — `operations.md`, trace-id/log allowlist, OpenAPI
  = API.md, 404 на malformed id.
- Пробел контракта для S2c: формат и версия ключа `SQLPLUS_SECRET_KEY`
  (кодировка 32 байт, откуда берётся текущий `key_version`) не определены
  ни в API.md, ни в DATA_MODEL. S2c должен определить это и обновить
  контракты.

## Проверенное состояние фазы 0

- S1c: все 17 находок пяти spike README отражены в `docs/EVIDENCE.md` и
  документах-владельцах. Выбраны TypeScript 6.0.3 и
  `argon2-cffi-bindings==25.1.0`; ADR-C2=4, ADR-C5=5, Custom axis B=114.
  Kill-criteria не сработал; GO на S2a. Осталось 21 ядровой слайс:
  1 S + 16 M + 4 L, 35–59 рабочих дней с 20 % резервом.
- S1b1–S1b5: toolchain, SQL tokenizer/pglast (121 case), execution и
  cancellation, byte/cell caps, AG Grid Infinite Row Model. Цифры и команды —
  в `spikes/*/README.md` и `docs/EVIDENCE.md`.
- R1 Astra: 13 findings исправлены, открытых high нет. R1-A07 блокирует
  S6b/S7a до exact chart schema; причина и DoD — в plan S6b.
- CONTRACTS_INDEX: 51 endpoint, 19 таблиц/189 полей; `docs/API.md` — 22 error class (класс `internal` добавлен в S2a1).
- Полный `pytest tests` на Windows гонять только из окружения, где
  `shutil.which("bash")` находит Git Bash (`C:\Program Files\Git\usr\bin`),
  а не WSL-shim из System32. Из Bash-инструмента Claude Code это так
  (проверено 2026-09-18).
- Код продукта: `api/` появился в S2a1 (`/health/live`, без миграций и
  без заглушек роутеров). `web/` ещё не создан.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`, S1aR `cdf060f`, S1b1 `d29ff7c`,
S1b2 `14af3b7`, S1b3 `5f677d3`, S1b4 `a65fdd0`, S1b5 `0112120`,
S1c `32850bc`, S1d `5eb108f`; S2a1 — коммит, в котором лежит этот файл.
Описание результатов — `README.md`.

## Машины и ограничения

- Последнее указание владельца: на Windows не разворачивать WSL, Docker
  и подобное окружение; для этого использовать Mac. Не запускать локальные
  `bash`/WSL и не переносить старые shell-команды ожидания на Windows.
- Память Windows: 15,5 ГБ. 2026-09-18 при 87 % занятости Claude Code снял
  фоновое ожидание job'а. Сам job (detached runner) выжил. Перед длинным
  прогоном проверять свободную память. Соседние прогоны pytest других
  проектов (например, `D:\Auto_BI_new`) делят с нами машину.
- Windows: уже установлен EDB PostgreSQL 16.15, порт 5432.
  Системный Node 22 не заменять; Node 24.21.0 лежит в `.tools/`.
  uv 0.8.23 — в Scripts системного Python 3.13.7.
- iMac: `julia@192.168.1.133`, macOS 13.7.8, Intel Core i5-7500 3.40 GHz,
  RAM 8 GiB (`hw.memsize=8589934592`), системный Python 3.9.6.
- Наш кластер iMac: Postgres.app 16.15, порт 5433,
  `~/Library/Application Support/Postgres/var-16-sqlplus`;
  бинарники `/Applications/Postgres.app/Contents/Versions/16/bin`.
- iMac toolchain: Node 24.21.0 в `~/.local/node24`, uv 0.11.21 в
  `~/.local/bin`, управляемый Python 3.13.13.
- Не трогать чужой PostgreSQL 14 на `127.0.0.1:55432` и бота `~/atv2`.
  Исторические PID не считать текущими; перед экспериментом проверить
  слушатели, после — сохранность чужого кластера.
- Файлы среды на Mac — `~/sqlplus_env`; подробные команды и результаты
  обеих машин — `env/README.md`. Сборка Northwind пересоздаёт базы:
  не запускать её только ради повторного подтверждения старого результата.
- Пароли — только pgpass; данные `env/data/` и секреты не входят в Git.
- Удалённую проверку держать в одном SSH-вызове до завершения с явным
  итогом; не опрашивать лог повторными SSH-командами.

## Контроллер и роли

Состояние вне Git: `.myflow/state.json`, `checkpoint.md`, `tasks.json`,
`blocked.md`; отчёты — `.myflow/reviews/` и `.myflow/reports/`.
Контроллер: `C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.
Сначала сверять эти файлы с Git, затем выбирать незавершённую задачу.

Роли с 2026-09-18 (решение владельца, записано через `roles set`):

- writer — `grokw` (grok-4.6 xhigh, `GROK_HOME=.grok-work`); запасной —
  `grok`.
- reviewer — `glm-5.3` (Codex недоступен). Codex остался в цепочке только
  запасным, по возвращении не нужен без нового указания.
- reviewer2 — fable medium.

Дефекты контроллера: `D:/Runbook/issues/issues21.md` и журнал `defect`.
Проверять фактические шаги и exit codes: статус GREEN сам по себе не
доказывает gate. Локальные коммиты — после свежей проверки, staging только
явных путей.
