# HANDOFF — SQLplus

Обновлено 2026-09-19. S2a2 (Alembic `0001` по `docs/DATA_MODEL.md` и
`/health/ready`) закрыт коммитом, в котором лежит этот файл. Следующая
работа — S2a3 (заглушки эндпоинтов `docs/API.md` и `tools/openapi_diff.py`).
glm-5.3 и grok недоступны: ревью идёт через Codex, ремонт пишет `opus-high`
(пункт 5 ниже).

## Как продолжить

Команды — из `D:\SQLplus`, `MF = python C:/Users/uedom/.claude/skills/myflow_new/scripts/myflow_new.py`.

1. `$MF continue` — последний checkpoint, фаза, живые job'ы. Расхождение
   `.myflow` ↔ git ↔ процессы — `$MF reconcile`.
2. Слайс: `$MF next --new-turn --task <T>` → `$MF writer --task <T>
   --prompt .myflow/writer/<T>.md --detach` → одно ожидание `$MF job wait
   <id> --max 3600` в фоне → `$MF done <T> --detach` → `$MF review-run
   --detach` → `$MF gate --full` → `git diff --cached --check` → scoped
   commit → `$MF attach-commit <T> --summary-file .myflow/summary-<T>.md`.
3. Push в `origin/main` (github.com/brownjuly2003-code/SQLplus, private)
   после каждого закрытого слайса. Владелец разрешил 2026-09-18: «Комиты и
   пуши тоже на тебе».
4. Шаг гейта `git diff --check` не видит неотслеживаемые файлы (дефект
   контура записан 2026-09-18). До исправления перед коммитом обязателен
   `git diff --cached --check`.
5. Роли на 2026-09-19: glm-5.3 и grok недоступны (слова владельца; glm
   падает с `unrecognized_model`). Ревью — `$MF review-run --use codex
   --detach`, писатель — `$MF writer --task <T> --prompt <файл> --use
   opus-high --detach`. Config ролей не менялся. Перед возвратом glm —
   `python C:/Users/uedom/.claude/skills/myflow_new/scripts/glm_setup.py
   --check`.
6. Пока идут `writer`, `review-run` или `gate`, рабочее дерево не трогать,
   HANDOFF.md тоже. Правку дерева во время ревью контроллер приписывает
   ревьюеру и отбрасывает вердикт (2026-09-19, раздел S2a2). Статусные
   документы править до `gate --full`: коммит обязан совпасть с деревом
   гейта.
7. Ожидание job'а — `Monitor` с until-loop по `.myflow/jobs/<id>.json`
   (`status` ≠ `running`), а не фоновый `job wait`. 2026-09-19 так прошли
   четыре ожидания подряд, ни одно не снято. Слово `codex` сразу после `(`,
   `;` или `|` в Bash-команде guard считает вызовом CLI и блокирует. Поэтому
   длинные заметки — файлом: `--note-file`, `workorder --notes`.

## S2a2: результат

- Alembic в `api/`: `api/alembic.ini` без `sqlalchemy.url`, миграции —
  пакет `sqlplus/alembic` внутри wheel. `env.py` берёт
  `SQLPLUS_DATABASE_URL` и не печатает его. Revision `0001` — статичная
  копия DDL `docs/DATA_MODEL.md`, выполняется через psycopg
  (`exec_driver_sql`). Downgrade — явные DROP в обратном порядке.
- Тесты с PostgreSQL (`api/tests/test_migrations.py`) проверяют три вещи:
  - каталог после `0001` совпадает с DDL документа;
  - каждый из 14 блоков `sql-test` падает с ожидаемым SQLSTATE или
    constraint, а число блоков проверяется;
  - проходит round trip upgrade → downgrade base → upgrade.

  Корневой `tests/test_s2a2_migration_static.py` сверяет копию DDL без
  базы.
- `/health/ready` при готовности отдаёт 200
  `{"status":"ready","checks":{…}}`, иначе 503 в четырёхпольном конверте
  `service_unavailable` с `details.checks`. Допустимы только пары `ok/ok`,
  `ok/missing`, `ok/mismatch` и `unavailable/unknown`:
  - `mismatch` — только для прочитанной revision;
  - любая иная ошибка после checkout (timeout, обрыв, `42501`, прочий SQL)
    — `unavailable/unknown`.

  Пул `assist` открывается без ожидания, `/health/live` работает без базы,
  логгеры psycopg заглушены. Timeout — `SQLPLUS_READY_TIMEOUT_S`, по
  умолчанию 3 с. На невалидное значение — своё сообщение, само значение не
  печатается.
- Спека `docs/specs/operations.md` расширена до кода: 68 requirement /
  99 scenario.
- Тесты `api/`: 55 passed на PostgreSQL 16 (5432). С S2a2 гейту нужен
  локальный PostgreSQL. `SQLPLUS_TEST_ADMIN_URL` по умолчанию
  `postgresql://postgres@localhost:5432/postgres`, пароль только через
  pgpass. Явный отказ — `SQLPLUS_TEST_SKIP_PG=1`.
- Проход 1 написал grokw (решения оркестратора G1–G7 в detail), ремонт 1 —
  `opus-high`.
- Ревью шло через Codex: glm-5.3 упал на `unrecognized_model`.
  - Проход 1 — две находки Codex и две оркестратора. От Codex: sev 6
    (ложный `mismatch`) и sev 5 (macOS-команда без `export`). От
    оркестратора: сообщение для невалидного timeout и непроверенное число
    блоков `sql-test`. Развилки закрыты решениями G8–G9 в detail, ремонт
    применил все четыре.
  - Проход 2: все четыре опровергнуты как исправленные, новых находок нет.
- Вердикт Codex прохода 1 контроллер отбросил как «ревьюер изменил
  дерево». Дерево менял оркестратор: во время ревью он дописал HANDOFF.md
  (`git diff-tree` двух хэшей показывает только этот файл). Вердикт записан
  вручную: `review --findings … --reviewer codex+orchestrator`, находки
  оркестратора помечены в тексте. Дефект контура записан через `defect
  --area review`.

## S2a2: решения и заготовки

- Решения оркестратора в detail S2a2 — они действуют для кода `api/`.
  - G1–G7, до прохода 1:
    - 503 от `/health/ready` — четырёхпольный конверт
      `service_unavailable`, в `details` лежат `message_key` и `checks`;
    - состояния проверок — закрытые наборы;
    - пул `assist` создаётся с `open=False` и открывается с `wait=False`;
    - логгеры `psycopg` и `psycopg.pool` заглушены: их тексты несут host,
      port и user;
    - DDL `0001` лежит статичной строкой и выполняется через psycopg, а не
      через `text()` SQLAlchemy;
    - downgrade — явными DROP;
    - негативные `sql-test` берутся хелперами `tools/ddl_check.py`;
    - тестовые базы `sqlplus_test_<hex>` сносятся через
      `DROP DATABASE … WITH (FORCE)`.
  - G8–G9, после прохода 1: классификация probe (`mismatch` — только для
    прочитанной revision) и сообщение для невалидного
    `SQLPLUS_READY_TIMEOUT_S`.
- Отказ glm-5.3:
  `[claude-code:unrecognized_model] {"model":"glm-5.3","query_source":"sdk"}`
  (`.myflow/reviews/S2a2-glm-5.3-1.err`). Его должна гасить
  `CLAUDE_CODE_DISABLE_UNKNOWN_MODEL_WINDOW_ENFORCEMENT=1` в
  `~/.claude-glm/settings.json`. Перед возвратом glm — `glm_setup.py
  --check`.
- Detail S2a3 поправлен заранее:
  - `api_index` даёт 22 error class;
  - заглушка 501 собирает конверт напрямую;
  - malformed id идёт тем же 404-путём, что и неизвестный маршрут S2a1.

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
  20 → 90 с на холодном старте, неточный комментарий) применены;
  проход 3 чистый. Полный гейт GREEN на дереве `f032e362cc`.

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
- Код продукта: `api/` в `main` — S2a1 (`/health/live`) и S2a2 (Alembic
  `0001`, `/health/ready`). Заглушек роутеров ещё нет (S2a3). `web/` ещё
  не создан.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`, S1aR `cdf060f`, S1b1 `d29ff7c`,
S1b2 `14af3b7`, S1b3 `5f677d3`, S1b4 `a65fdd0`, S1b5 `0112120`,
S1c `32850bc`, S1d `5eb108f`, S2a1 `75e5d9a`, S2a2 — коммит с этим
файлом. Описание результатов — `README.md`.

## Машины и ограничения

- Последнее указание владельца: на Windows не разворачивать WSL, Docker
  и подобное окружение; для этого использовать Mac. Не запускать локальные
  `bash`/WSL и не переносить старые shell-команды ожидания на Windows.
- Память Windows: 15,5 ГБ. 2026-09-18 Claude Code дважды снимал фоновое
  ожидание job'а: при 80–87 % занятости и при 75 %; 2026-09-19 — при 79 %
  (ожидание ревью Codex). Сами job'ы (detached runner) выживали. Снятое ожидание не перезапускать без слова владельца;
  статус проверять разово (`$MF job status <id>`). Перед длинным прогоном
  проверять свободную память.
- Кто делит с нами память: 5 сессий Claude Code (≈0,65 ГБ каждая), grok-
  писатели других проектов, pytest соседних проектов (`D:\AB-TEST-new`,
  `D:\Auto_BI_new`, до 0,9 ГБ). Чужую сессию Claude Code закрывает только
  владелец: классификатор auto-режима блокирует `taskkill` чужого дерева.
- Playwright MCP у grok выключен 2026-09-18 (решение владельца, ради
  памяти). Он приходил из `~/.claude.json` и поднимал на каждого
  grok-писателя цепочку node ≈170 МБ. В обоих `~/.grok*/config.toml`
  стоит `disabled_mcp_servers = ["playwright"]`, рядом бэкапы
  `config.toml.bak-20260918-playwright`. Проверка — `grok mcp doctor
  --json`. Вернуть — `GROK_HOME=<дом> grok mcp enable playwright`.
  У Claude Code Playwright остался.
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
  2026-09-19 glm-5.3 и grok недоступны (слова владельца; glm падает с
  `unrecognized_model`), владелец указал на Codex. В S2a2 ревью шло через
  `review-run --use codex`, ремонт писал `writer --use opus-high`. Config
  ролей не менялся.
- reviewer2 — fable medium.

Дефекты контроллера: `D:/Runbook/issues/issues21.md` и журнал `defect`.
Проверять фактические шаги и exit codes: статус GREEN сам по себе не
доказывает gate. Локальные коммиты — после свежей проверки, staging только
явных путей.
