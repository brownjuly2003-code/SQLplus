# S12 — значения в ошибках, выводе процесса и на старте (S12-DISC-01, API)

Срез 2026-10-24 поверх `95b7aa3`, без MyFlow. Web-часть пункта —
accessibility tree, DOM, query cache и storage браузера — отдельный срез
S12-DISC-01b, [s12-disclosure-web.md](s12-disclosure-web.md).

- [x] Корпус sentinel по каналам API: ошибки target до и после header,
      partial CSV, значения и ключи parameters, исключение после первого
      byte, NOTICE target, stdout и stderr процесса.
- [x] Старт `serve`, команды CLI и alembic с malformed `SQLPLUS_DATABASE_URL`.
- [x] RED на HEAD, мутации, весь API-набор.

## Находки

1. Malformed `SQLPLUS_DATABASE_URL` раскрывал своё содержимое. Ошибка разбора
   libpq цитирует token, который не разобрала: в URI — весь password, если за
   `%` не идут две hex-цифры (`invalid percent-encoded token: "50%off"`), в
   key=value — token без `=` или неизвестную опцию, например часть password с
   пробелом без кавычек (`password=abc def` → `missing "=" after "def"`).
   `load_settings` принимал любую непустую строку. `serve` падал на открытии
   pool в lifespan, Starlette передавал `traceback.format_exc()` в uvicorn, и
   тот печатал token в stderr (exit 3). `alembic/env.py` разбирал key=value
   строку через `conninfo_to_dict`, и `ProgrammingError` с token попадал в
   traceback alembic. Остальные команды CLI ловят любое исключение одной
   строкой `sqlplus: <command> failed` и token не печатали.
2. Остальные каналы утечки не дали, корпус фиксирует существующие controls:
   - ошибку target, которая цитирует значение (`invalid input syntax for type
     integer: "…"`), `target_error` сводит к классу по SQLSTATE: view и
     preview — trailer `driver`, export до первого byte — 502 `driver`, после —
     partial CSV из masked rows;
   - в `run` хранится только `params_hash`, `invalid_parameter` называет
     parameter, а не значение;
   - ключ запроса, которого нет среди parameters ревизии, возвращается в
     `details.name`. Это echo собственного input caller: в `run`,
     `GET /runs/{trace_id}` и вывод процесса он не попадает, а экран отчёта
     такие ключи не отправляет — `validateRevisionSearch` отклоняет URL с ними
     до запроса;
   - исключение после первого byte `RunStream` сводит к trailer `driver` (CSV —
     к обрыву файла) и закрывает run `failed`; до ASGI server оно не доходит;
   - psycopg заменяет notice processor libpq, который печатает NOTICE и
     WARNING в stderr; SQLplus своего notice handler не регистрирует.

## Решение

Решения принял оркестратор по делегированию владельца:

- `load_settings` проверяет `SQLPLUS_DATABASE_URL` разбором libpq до pool и до
  любой команды CLI. Отказ — одна строка stderr с именем переменной и
  ожидаемой формой, без значения и без текста libpq. Alembic так же проверяет
  key=value строку; URI он передаёт SQLAlchemy, и libpq исходную строку не
  разбирает.
- `details.name` по-прежнему возвращает необъявленный ключ: поведение не
  меняется, `docs/API.md` описывает его как echo собственного input caller.
- S12-DISC-01 разделён: этот срез — API (DISC-01a); accessibility tree, DOM,
  query cache и блок drill при logout — S12-DISC-01b; `Cache-Control` ответов
  API — S12-WEB-01.

## Исправление

- `api/src/sqlplus/config.py`: `valid_conninfo` (разбор libpq без исключения
  наружу) и `DATABASE_URL_FORM`. `load_settings` отказывает в malformed строке
  через `SettingsError` без cause и печатает одну строку
  `SQLPLUS_DATABASE_URL must be a libpq connection string: a postgresql:// URI
  (percent-encode reserved characters) or key=value pairs`; `serve` и каждая
  команда CLI выходят с кодом 1.
- `api/src/sqlplus/alembic/env.py`: key=value строка проверяется
  `valid_conninfo` до `conninfo_to_dict`, отказ — `RuntimeError` того же
  текста.
- Документы: `docs/specs/operations.md` (requirement S12-DISC-01 со
  scenario), `docs/specs/execution.md` (requirement S12-DISC-01, три
  scenarios), `docs/API.md` («Error envelope»: echo необъявленного ключа),
  `api/README.md` (`SQLPLUS_DATABASE_URL`), `docs/SECURITY.md` (§6.3, строка
  S12-DISC-01 в §10), `plan.md`.

## Тесты

`api/tests/test_disclosure_s12.py` — 14 случаев на PostgreSQL 16 с одним
sentinel `S12Disc01RawSentinel`. «Нигде» значит: ни в body и headers
response, ни в `GET /runs/{trace_id}`, ни в `row_to_json` одной строки `run`,
ни в stdout/stderr процесса (`capfd`, уровень file descriptors).

- Ошибка target со значением PII column (`pii` masked): view — header и
  trailer `driver`; export, упавший на первой row, — 502 `driver`; export,
  упавший на row 600, — 200 и partial CSV: header и 501 masked row
  (`1,***,1`) до обрыва.
- Preview того же SQL — header и trailer `driver`.
- Parameters: text-параметр со sentinel выбирает три row view и export и в
  ответ не попадает; integer-параметр со sentinel — 400 `invalid_parameter` с
  `details` = `{"name": "upto"}`; необъявленный ключ-sentinel — 400, sentinel
  только в `details.name`, run `failed`/`invalid_parameter`.
- `RuntimeError` со sentinel при сериализации row, run и export: trailer
  `driver`, файл из одного header, run `failed`/`driver`.
- `DO` с `RAISE NOTICE` и `RAISE WARNING` на lease target pool: handler теста
  получает оба сообщения, NOTICE после снятия handler не выводится никуда,
  stdout/stderr чисты.
- Malformed `SQLPLUS_DATABASE_URL` в четырёх формах — URI с `%zz` в password,
  неизвестная опция, `password` без `=`, незакрытая кавычка: `SettingsError`
  без `__cause__` и `__context__`, stderr — ровно одна строка; `serve` в
  subprocess — exit 1, stdout пуст, stderr — та же строка;
  `alembic upgrade head` с тремя key=value формами — `RuntimeError` того же
  текста, sentinel нет в traceback.

## Проверки 2026-10-24

- Пробы на HEAD: malformed URI и key=value — token в stderr `serve` (exit 3) и
  в `ProgrammingError` alembic.
- RED на iMac: HEAD `95b7aa3` с новым модулем, ещё без теста NOTICE — 8
  failed (четыре случая `load_settings`, `serve` и три случая alembic), 5
  characterization-тестов прошли, 31 с.
- GREEN на iMac: `test_disclosure_s12.py` с тестами старта и конфигурации
  (`test_config.py`, `test_config_s2b3.py`, `test_uvicorn_logging.py`,
  `test_migrations.py`, `test_cli_repair_s2b3.py`, `test_health.py`,
  `test_health_ready.py`) — 158 passed, exit 0, 27 с.
- Мутации в клонах (`IMAC_E2E_TREE`) — 11 из 12 убиты, выживший эквивалентен:
  - `load_settings` без проверки формы — упали четыре случая `load_settings`
    и `serve`; в stderr `serve` — `invalid percent-encoded token:
    "S12Disc01RawSentinel%zz"`;
  - `valid_conninfo` всегда `True` — упали они же и три случая alembic;
  - отказ без строки stderr и отказ со значением в тексте — по пять случаев;
  - `alembic/env.py` без проверки — три случая alembic;
  - текст driver в `StreamError` после header — тест ошибки target (view) и
    тест preview; в ошибке первой row CSV — тест ошибки target (export до
    первого byte);
  - текст исключения в trailer — случай run; исключение, которое не сводится
    к `driver` и уходит в ASGI server, — оба случая;
  - значение вместо имени parameter в `_adapt_effective` — тест parameters;
  - notice handler target connection, который печатает в stderr, — тест
    NOTICE;
  - эквивалентная, выжила: `_adapt_value` поднимает `InvalidParameter` со
    значением — `_adapt_effective` это имя отбрасывает и называет
    `spec.name`.
- Весь API-набор на iMac — 1732 passed и 1 skipped (`test_loop.py`,
  Windows-only), exit 0, 680 с.
- Windows: корневые тесты — 255 passed и 1 skipped; `ruff check .`,
  `ruff format --check .`, `git diff --check`, `tools/api_index.py --check`
  (51 endpoint, 21 класс ошибок) и `tools/web_gate.py static` (tsc, Prettier,
  `api:check` — OpenAPI не изменился) — без замечаний; `test_loop.py` —
  1 passed.
- Не запускались: браузерный набор и `tools/web_gate.py build` (web не
  менялся), `tools/ddl_check.py` (схема `assist` не менялась).

## Границы

- Проверяется только форма строки: строка, которую разобрал libpq, может не
  подключаться. Ошибку connect процесс api не печатает: loggers psycopg
  заглушены, ready отвечает `unavailable`.
- `alembic upgrade head` печатает ошибку connect psycopg и SQLAlchemy: host,
  port и user. Не закодированный `@` в password URI libpq и SQLAlchemy
  считают концом credentials: остаток password попадает в host такой ошибки,
  а после следующего `:` — в port.
- Partial CSV — штатный исход обрыва после первого byte (`docs/API.md`,
  export); его строки уже masked.
- Drill идёт через тот же `open_run_stream` и `RunStream`; отдельного
  drill-случая в корпусе нет.
- Accessibility tree, DOM, query cache и storage браузера — S12-DISC-01b;
  cache headers ответов API — S12-WEB-01.
