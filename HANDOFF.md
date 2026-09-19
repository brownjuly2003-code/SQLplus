# HANDOFF — SQLplus

Обновлено 2026-09-19. S2b1 (login, сессии и guard) закрыт коммитом, в
котором лежит этот файл. Здесь владелец попросил поставить точку. Следующая
работа — S2b2 (CSRF и role gate, logout, смена пароля), затем S2b3 (раздел
«Фаза 1»). Начать: `$MF continue`, затем `$MF next --new-turn --task S2b2`.
`scope allow` для S2b2 и S2b3 заведён заранее. glm-5.3 и grok недоступны:
ревью идёт через Codex, писатель — `opus-high` (пункт 5 ниже).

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
   `git diff --cached --check`. С 2026-09-19 статические шаги гейта
   (`whitespace`, `ruff`, `ruff-format`, `api-index`, `api-sync`) имеют
   `level: both`: `gate --full` перепроверяет их на дереве коммита, в том
   числе после правки статусных документов.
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

## S2b1: результат

- Реализованы три строки `API.md`: `POST /api/v1/auth/login`,
  `GET /api/v1/auth/me` и `GET /api/v1/auth/csrf`. Остальные 46 не-health
  строк по-прежнему отвечают 501. `openapi_diff` —
  `0 differences (51 operations)`.
- Новые модули в `api/src/sqlplus/`:
  - `clock.py` — часы приложения (D1);
  - `strict_json.py` — строгие JSON-тела;
  - `passwords.py` — Argon2id с seam для тестов и `anyio.CapacityLimiter`
    на 2 слота;
  - `sessions.py` — секреты (D2), строка cookie (D4) и `SessionGuard`.

  `stub_router` принимает `handlers` — реальный обработчик строки индекса.
  `db.assist_connection` отвечает 503, если отказал пул или соединение.
- Строгое тело:
  - только `application/json`, параметры media type допустимы;
  - strict UTF-8 без BOM, один object;
  - raw body не больше 1 MiB, правило записано в `API.md` «Base path и
    представления» и действует для всех строгих JSON-тел;
  - запрещены duplicate keys, неизвестные поля, NaN/Infinity, lone
    surrogate и U+0000.

  Любая ошибка даёт 400 `invalid_request` (`request.invalid`), 422 нет.
- Login выполняется одной транзакцией с `SELECT … FOR UPDATE` по
  `lower(login)`.
  - Неизвестный и неактивный user проходят dummy verify и получают тот же
    401.
  - Пятая неверная попытка ставит lock на 15 минут; во время lock ответ
    423 без Argon2.
  - Тест 10 параллельных попыток сначала проходил и без `FOR UPDATE`.
    Писатель расширил окно гонки медленным verify через seam; теперь тест
    без блокировки падает.
- Два решения писателя записаны в спеку:
  - после истёкшего lock первая неверная попытка начинает новое окно
    (`failed_attempts=1`);
  - неактивный user получает 401 даже при действующем lock: 423 только для
    active.
- Guard:
  - стадия session: cookie → SHA-256 → одна выборка session и user;
  - idle refresh — отдельная транзакция после всех стадий; S2b2 вставляет
    между ними CSRF и role gate.

  Ответы login и `/auth/csrf` несут `Cache-Control: no-store`.
- Правило lock-then-clock (ремонт F-S2b1-1): часы читаются только после
  блокировки строки, в той же транзакции, где принимается решение.
  - Стадия session: `FOR SHARE OF s`.
  - Idle refresh и ротация CSRF: `FOR UPDATE OF s` с повторной проверкой
    сроков.
  - Login: `FOR UPDATE` строки user.

  Без этого запрос, задержанный между стадией и refresh, продлевал уже
  истёкшую сессию.
- Спека `docs/specs/auth.md`: +4 requirement и +6 scenario (строгое тело с
  лимитом 1 MiB, часы приложения и задержанный refresh, строка cookie,
  истёкший lock и неактивный user). Всего 74 requirement / 110 scenario.
  Тесты `api/`: 201 passed на PostgreSQL 16.
- Писатель `opus-high`: основной заход 630 с, ремонт 210 с.
- Оркестратор до `done` проверил дифф пробами:
  - регистр и параметры media type;
  - 20 000 уровней вложенности, тело 65 KiB;
  - cookie non-ASCII, в кавычках и два `sqlplus_session`;
  - HEAD.

  Дефектов нет. Оркестратор сам дописал в спеку два решения писателя и
  добавил тест на неактивного user с lock.
- Ревью шло через Codex, три прохода.
  - Проход 1 — две находки, обе исправил писатель:
    - F-S2b1-1, sev 9: guard брал `now` до обращений к БД, и задержанный
      refresh оживлял уже истёкшую сессию;
    - F-S2b1-2, sev 6: лимит тела 64 KiB нигде не был описан. Теперь лимит
      1 MiB, и он записан в контракт.
  - Проход 2 — обе находки признаны исправленными. Новая F-S2b1-5, sev 6:
    стадия session принимала решение уже после выхода из транзакции.
    Контроллер счёл её спором с ремонтом F-S2b1-1. Оркестратор принял
    находку без второго голоса (`--second-voice-skipped`), исправил сам и
    добавил тест со шпионом соединения (`repair --confirm`).
  - Проход 3 — F-S2b1-5 признана исправленной, новых находок нет.
- Заметки на будущее (не дефекты S2b1):
  - Idle refresh сейчас выполняет `SessionGuard`, до обработчика. Когда
    появится resource ACL (S4b), refresh должен идти после решения ACL:
    SECURITY §5.2 запрещает продлевать окно при отказе.
  - Login держит соединение assist, пока ждёт row lock и слот Argon2
    (пул 8, слотов 2). Поток login-запросов может исчерпать пул и дать 503
    другим эндпоинтам. Защита — ingress rate limit, проверяется в S12.
  - Если в Cookie несколько `sqlplus_session`, Starlette берёт последнее
    значение. Это cookie tossing с соседнего поддомена. Кандидат S12:
    отказ при дубликатах или префикс `__Host-`; префикс требует правки
    контракта.
  - Лимит 1 MiB общий для всех строгих JSON-тел. SQL в теле (до 262 144
    байт), целиком записанный через `\u`-escape, превысит его. Слайс, в
    котором SQL впервые придёт в JSON-теле (S4a, draft), должен
    перепроверить лимит.

## S2a3: результат

- `api/src/sqlplus/routes/` — по модулю на раздел `API.md`. 49 не-health
  строк индекса — заглушки: они отвечают 501 четырёхпольным конвертом
  `not_implemented` (`details.message_key=http.not_implemented`). В OpenAPI
  501 не объявлен; у `/health/ready` объявлен 503 с `ErrorEnvelope`.
- Path id проверяют Starlette-convertor'ы при маршрутизации, по правилам
  `API.md`: slug, bigint 1..9223372036854775807 (точная регулярка), trace_id
  lowercase UUID, kind. Malformed значение даёт тот же 404 `not_found`, что
  неизвестный маршрут, — никогда 400 или 422.
- Путь с `/` в конце — неизвестный маршрут: `redirect_slashes=False`, 307
  нет.
- Путь с переводом строки в конце отсекает `TrailingNewlineGuard`. Причина:
  `$` в регулярках Starlette пропускает финальный `\n`. Подкласс `APIRoute`
  с `\Z` не помогает — FastAPI 0.141 пересобирает регулярку включённых
  маршрутов.
- Заглушки не объявляют параметров и тела, поэтому FastAPI не валидирует
  запрос и не добавляет 422 и `HTTPValidationError`. 422 есть только у пяти
  строк контракта: preview, seal, run, drill, export.
- `tools/openapi_diff.py` строит приложение с placeholder `Settings`, без
  окружения, lifespan и базы. Он сравнивает `app.openapi()` с
  `parse_contract` из `tools/api_index.py`:
  - пары METHOD/PATH;
  - success status и множество error statuses;
  - ссылку каждой ошибки на `ErrorEnvelope` и саму схему конверта.

  Итог — `0 differences (51 operations)`, exit 0 только без расхождений.
  `/openapi.json`, `/docs` и `/redoc` по-прежнему дают 404.
- Спека `docs/specs/operations.md` — 70 requirement / 104 scenario. Тесты
  `api/`: 154 passed на PostgreSQL 16.
- Писатель `opus-high` сделал два захода до `done`: во втором он исправил
  то, что оркестратор нашёл пробой TestClient, — перевод строки в конце пути
  и 307 на `/`.
- Ревью шло через Codex.
  - Проход 1 — одна находка, sev 6 `contradiction`: в сценарии спеки стоял
    `GET` вместо `PATCH` для `/admin/users/{user_id}`. Оркестратор исправил
    её сам (`repair --confirm`).
  - Проход 2 — находка опровергнута как исправленная, новых нет.
- Следствие для S2b: `api/tests/test_endpoint_stubs.py` ждёт 501 от всех
  49 строк. Слайс, который реализует строку, правит этот тест через
  `scope allow`.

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

S2b (plan.md) разбит на три задачи. У всех `spec_refs: auth`, у S2b3 ещё
`operations`. Задачи заведены 2026-09-19; S2b1 закрыт, S2b2 и S2b3 открыты.

- S2b1 — login (Argon2id, lockout с `FOR UPDATE`), выпуск session и CSRF,
  cookie, guard сессии с idle refresh, `GET /auth/me`, `GET /auth/csrf`,
  строгие JSON-тела (400 `invalid_request`, без 422).
- S2b2 — CSRF и role gate в guard, logout, logout-all, смена пароля,
  политика пароля, сервисная операция смены роли и активности с отзывом
  сессий.
- S2b3 — сброс пароля подписанным токеном; CLI `sqlplus admin create`,
  `sqlplus admin reset-link`, `sqlplus sessions revoke-all`; формат
  `SQLPLUS_SECRET_KEY`.

Решения оркестратора по пробелам контрактов записаны в detail задач:

- D1 — все auth-времена идут из инжектируемых часов приложения, а не из
  default базы;
- D2 — секреты session и CSRF по 32 байта в unpadded base64url, hash —
  SHA-256 строки;
- D3 — `session.ip` и `user_agent` остаются NULL;
- D4 — у cookie нет `Max-Age`/`Expires`, срок держит сервер;
- D5 — политика пароля: 15..1024 символов (NIST SP 800-63B-4);
- D6 — неверный `current_password` при смене пароля даёт 400
  `invalid_request`, а не 401;
- D7 — `SQLPLUS_SECRET_KEY` — 32 байта в unpadded base64url; ключ токена
  сброса выводится из него через HKDF;
- D8 — `SQLPLUS_PUBLIC_ORIGIN` задаёт origin ссылки сброса.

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
- Пробел контракта: формат `SQLPLUS_SECRET_KEY` закрывает S2b3 (решение
  D7). Откуда берётся текущий `key_version`, по-прежнему не определено ни в
  API.md, ни в DATA_MODEL; это определяет S2c и обновляет контракты.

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
- Код продукта: `api/` в `main` — S2a1 (`/health/live`), S2a2 (Alembic
  `0001`, `/health/ready`), S2a3 (маршруты всех строк `API.md`) и S2b1
  (login, `/auth/me`, `/auth/csrf`). 46 строк пока заглушки 501. `web/`
  ещё не создан.

## Завершённые слайсы

S0a `8abf08d`, S0b `ae64950`, S0c `3aefc0d`;
S1a1 `79496ea`, S1a2 `a3471b5`, S1a3 `3709dfe`,
S1a4 `cdfa37a`, S1a5 `315b898`, S1aR `cdf060f`, S1b1 `d29ff7c`,
S1b2 `14af3b7`, S1b3 `5f677d3`, S1b4 `a65fdd0`, S1b5 `0112120`,
S1c `32850bc`, S1d `5eb108f`, S2a1 `75e5d9a`, S2a2 `6e883bd`,
S2a3 `3152115`, S2b1 — коммит с этим файлом. Описание результатов —
`README.md`.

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
  `unrecognized_model`), владелец указал на Codex. В S2a2, S2a3 и S2b1 ревью
  шло через `review-run --use codex`, писатель — `writer --use opus-high`.
  Config ролей не менялся.
- reviewer2 — fable medium.

Дефекты контроллера: `D:/Runbook/issues/issues21.md` и журнал `defect`.
Проверять фактические шаги и exit codes: статус GREEN сам по себе не
доказывает gate. Локальные коммиты — после свежей проверки, staging только
явных путей.
