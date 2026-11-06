# Capability: operations

## Requirement: Windows Selector loop и fail-closed health
Процесс api SHALL устанавливать `WindowsSelectorEventLoopPolicy` до создания loop. `GET /health/live` SHALL отвечать без `assist`; `GET /health/ready` SHALL проверять пул `assist` и миграции и SHALL давать HTTP 503, если `assist` недоступен (`docs/EXEC_PIPELINE.md` §7; `docs/EVIDENCE.md` S1b3-1; `docs/API.md` health; `plan.md` S2a).

Пул `assist` SHALL создаваться как `psycopg_pool.AsyncConnectionPool` с `open=False` и открываться в FastAPI lifespan с `wait=False`; процесс SHALL закрывать пул на shutdown. Старт процесса SHALL NOT зависеть от доступности `assist`. `GET /health/live` SHALL отвечать HTTP 200, пока `assist` недоступен, и по-прежнему SHALL NOT делать DB probe.

`GET /health/ready` при успехе SHALL возвращать HTTP 200 и тело ровно `{"status":"ready","checks":{"assist":"ok","migrations":"ok"}}`. При любой неготовности SHALL возвращать HTTP 503 четырёхпольным error envelope (`docs/API.md` «Error envelope»): `error_class`=`service_unavailable`, безопасный `message` без деталей среды, `details`=`{"message_key":"health.not_ready","checks":{"assist":<state>,"migrations":<state>}}`, `trace_id` равный заголовку `X-SQLplus-Trace-Id`, `Content-Type: application/json; charset=utf-8`. Ответ 503 SHALL собираться envelope-хелпером напрямую; SHALL NOT возбуждать `HTTPException(503)`.

`checks.assist` SHALL быть ровно одним из `ok`, `unavailable`. `checks.migrations` SHALL быть ровно одним из `ok`, `missing`, `mismatch`, `unknown`. `missing` — нет таблицы `alembic_version` или в ней нет строки. `mismatch` — revision в базе не равна application head (старше, новее или неизвестна приложению). `unknown` — не проверялась, потому что `assist`=`unavailable`. `unavailable` — пул не дал соединение за timeout готовности, либо проверка revision на выданном соединении не завершилась: timeout, потеря соединения, permission denied, любая SQL-ошибка кроме отсутствующей таблицы `alembic_version` (SQLSTATE `42P01`); такой исход SHALL давать `assist`=`unavailable`, `migrations`=`unknown`. `mismatch` SHALL выставляться только если `SELECT version_num FROM alembic_version` вернул хотя бы одну строку, то есть revision БЫЛА ПРОЧИТАНА, и множество версий не равно ровно {application head}. `missing` SHALL выставляться только при SQLSTATE `42P01` на этом запросе или нуле строк. Иные комбинации и иные строки SHALL NOT появляться. Тело ответа и любой лог SHALL NOT содержать DSN, host, port, user, SQL, SQLSTATE или текст исключения. Логгеры `psycopg` и `psycopg.pool` SHALL быть заглушены процессом api/cli (`NullHandler`, `propagate=False`).

Готовность SHALL ограничиваться одним timeout: по умолчанию 3 с, опционально `SQLPLUS_READY_TIMEOUT_S`. Не заданная или пустая `SQLPLUS_READY_TIMEOUT_S` SHALL давать 3 с. Значение, не являющееся положительным конечным числом (не число, `nan`, `inf`, `-inf`, ≤ 0), SHALL прерывать старт `SettingsError` с сообщением `SQLPLUS_READY_TIMEOUT_S must be a positive finite number of seconds` один раз в stderr; сообщение SHALL NOT содержать само значение.

### Scenario: health ready 503 при недоступном assist
- **GIVEN** процесс api запущен; `assist` остановлен
- **WHEN** вызывают `GET /health/live` и `GET /health/ready`
- **THEN** live даёт HTTP 200; ready даёт HTTP 503 и `error_class=service_unavailable`; Windows policy — Selector, не Proactor

### Scenario: health ready 200 на мигрированной базе
- **GIVEN** процесс api запущен; `assist` принимает соединения; Alembic revision базы равна application head
- **WHEN** вызывают `GET /health/ready`
- **THEN** HTTP 200 и тело `{"status":"ready","checks":{"assist":"ok","migrations":"ok"}}`

### Scenario: health ready 503 missing без alembic_version
- **GIVEN** процесс api запущен; `assist` принимает соединения; таблицы `alembic_version` нет (или в ней нет строки)
- **WHEN** вызывают `GET /health/ready`
- **THEN** HTTP 503; `error_class=service_unavailable`; `details.message_key=health.not_ready`; `details.checks.assist=ok`; `details.checks.migrations=missing`

### Scenario: health ready 503 unavailable при недостижимом assist
- **GIVEN** процесс api запущен; `assist` не принимает соединения (закрытый порт)
- **WHEN** вызывают `GET /health/live` и `GET /health/ready`
- **THEN** live даёт HTTP 200 без DB probe; ready даёт HTTP 503 за timeout готовности; `details.checks.assist=unavailable`; `details.checks.migrations=unknown`; тело и captured stdout/stderr не содержат DSN, host, port, user, SQL, SQLSTATE или текст исключения

### Scenario: health ready 503 unavailable при зависшей проверке revision
- **GIVEN** мигрированная база; вторая сессия держит `LOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE`; `SQLPLUS_READY_TIMEOUT_S=1`
- **WHEN** вызывают `GET /health/ready`
- **THEN** HTTP 503 за timeout плюс небольшой запас; `details.checks` = `{assist: unavailable, migrations: unknown}`; `/health/live` по-прежнему HTTP 200

## Requirement: формат SQLPLUS_SECRET_KEY и SQLPLUS_PUBLIC_ORIGIN
`SQLPLUS_SECRET_KEY` SHALL быть ровно 32 bytes в canonical unpadded base64url — 43 characters без `=` padding (генерация: `python -c "import secrets; print(secrets.token_urlsafe(32))"`; решение D7). `load_settings` SHALL валидировать ключ при старте: неверная длина, `=` padding, символ вне base64url alphabet или non-canonical последний character SHALL прерывать старт `SettingsError`, чьё сообщение и ровно одна stderr-строка называют переменную и ожидаемую форму и SHALL NOT содержать значение. Проверка остаётся в `load_settings`, не в модели `Settings`: документ, который строит `tools/openapi_diff.py` с placeholder-ключом без окружения, работает без изменений. Версия активного ключа — optional `SQLPLUS_SECRET_KEY_VERSION` (решение D10, `docs/specs/connections.md`): canonical positive decimal integer 1..2147483647 без знака, пробелов, leading zeros и `_`; не заданная или пустая — 1; некорректное значение прерывает старт `SettingsError`, называющим переменную и форму, но не значение. `SQLPLUS_PUBLIC_ORIGIN` (решение D8) — public origin для reset links: scheme `http`/`https`, host, optional port 1..65535 и ничего больше — без userinfo, path кроме пустого или `/`, query и fragment (символы `?` и `#` запрещены даже с пустым компонентом: `https://host?` и `https://host#` некорректны); значение нормализуется к lowercase scheme/host, `http://host/` равен `http://host`. Host SHALL быть ровно одним из: LDH DNS name (labels 1..63 из букв, цифр и дефисов, без ведущего или завершающего дефиса, без пустого label и завершающей точки, всего не более 253 characters, последний label не из одних цифр; IDN — только в punycode), dotted-quad IPv4 или IPv6 в квадратных скобках без zone id, который нормализуется в compressed lower-case форму в скобках. Default port схемы (443 для `https`, 80 для `http`) отбрасывается: `https://x:443` равен `https://x`, а `http://x:443` сохраняет port. Значение с пробелом, управляющим или non-ASCII character и значение, на котором сам URL parser падает `ValueError`, — тот же `SettingsError`. Переменная требуется только там, где выдаётся ссылка (CLI `sqlplus admin reset-link`, HTTP reset-link endpoint): отсутствующее или пустое значение не мешает загрузке настроек, а некорректное прерывает её `SettingsError`, называющим переменную и форму, но не значение.

### Scenario: malformed key и origin называют переменную, не значение
- **GIVEN** валидные `SQLPLUS_DATABASE_URL` и 43-character canonical ключ
- **WHEN** подставляют ключ неверной длины, с `=`, с символом вне alphabet, с non-canonical последним character; затем валидный ключ с некорректным `SQLPLUS_PUBLIC_ORIGIN` (без scheme, с userinfo, path, query, fragment, пустыми `?` или `#`, port вне 1..65535, host `...`, `-`, `a..b`, с завершающей точкой, IPv4 вне dotted-quad, IPv6 без скобок или с zone id, IDN не в punycode, незакрытая или невалидная IPv6-скобка)
- **THEN** каждый вариант прерывает загрузку настроек `SettingsError` с одной stderr-строкой, называющей переменную и ожидаемую форму; значение отсутствует в output

### Scenario: валидный ключ проходит, origin опционален и нормализуется
- **GIVEN** 43-character canonical base64url ключ
- **WHEN** загружают настройки без `SQLPLUS_PUBLIC_ORIGIN`, с пустым значением и с `https://Example.COM:8443/`; нормализуют `https://[2001:DB8:0:0:0:0:0:1]:9443`, `https://x:443`, `http://x:80`, `http://x:443` и punycode-host
- **THEN** загрузка успешна; origin соответственно отсутствует, отсутствует и равен `https://example.com:8443`; нормализованные формы — `https://[2001:db8::1]:9443`, `https://x`, `http://x`, `http://x:443`, punycode без изменений

## Requirement: S12-DISC-01 — формат SQLPLUS_DATABASE_URL
`load_settings` SHALL проверять разбором libpq, что `SQLPLUS_DATABASE_URL` — connection string libpq (URI `postgresql://` или пары key=value), до создания pool `assist` и до любой команды CLI. Строка, которую libpq не разбирает, SHALL прерывать старт `SettingsError` без cause и context, чьё сообщение и ровно одна stderr-строка — `SQLPLUS_DATABASE_URL must be a libpq connection string: a postgresql:// URI (percent-encode reserved characters) or key=value pairs`; `sqlplus serve` SHALL завершаться с кодом 1 без traceback. Alembic `env.py` SHALL так же отказывать в key=value строке, которую libpq не разбирает, `RuntimeError` с тем же текстом. Ни сообщение, ни traceback SHALL NOT содержать часть значения: ошибка разбора libpq цитирует token, который не разобрала, в том числе password (`invalid percent-encoded token`).

### Scenario: malformed SQLPLUS_DATABASE_URL называет переменную, не значение
- **GIVEN** валидный `SQLPLUS_SECRET_KEY`; `SQLPLUS_DATABASE_URL` с sentinel — URI с неверным percent-encoding в password, key=value с неизвестной опцией, без `=` и с незакрытой кавычкой
- **WHEN** загружают настройки; запускают `sqlplus serve` с URI; запускают `alembic upgrade head` с каждой key=value строкой
- **THEN** HTTP n/a; `SettingsError` без cause и context с одной stderr-строкой формы, stdout пуст; `serve` — exit 1, stderr — та же одна строка; alembic — `RuntimeError` того же текста; sentinel отсутствует в сообщениях, output и traceback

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

## Requirement: OpenAPI приложения равен индексу эндпоинтов API.md
Документ, который строит `app.openapi()`, SHALL содержать ровно пары (METHOD, PATH) таблицы «Индекс эндпоинтов» `docs/API.md` (51 строка, health включительно), для каждой операции ровно один success status её строки и ровно множество error statuses её строки; error responses SHALL ссылаться на схему четырёхпольного error envelope. Документ SHALL NOT содержать FastAPI-ответ валидации (`HTTPValidationError`, 422 вне строки индекса) и SHALL NOT объявлять `501`. Приложение SHALL NOT отдавать документ по HTTP: `/openapi.json`, `/docs`, `/redoc` — неизвестные маршруты (404 `not_found`). Эндпоинт, ещё не реализованный своим слайсом, SHALL отвечать HTTP 501 четырёхпольным конвертом `error_class=not_implemented` (`details.message_key=http.not_implemented`), собранным envelope-хелпером напрямую; `not_implemented` — временная заготовка и SHALL NOT объявляться в OpenAPI. `tools/openapi_diff.py` SHALL строить приложение с placeholder `Settings` без окружения, lifespan, базы и сети, сравнивать документ с `tools/api_index.py` `parse_contract`, проверять, что `components.schemas.ErrorEnvelope` имеет ровно свойства `error_class`, `message`, `details`, `trace_id` и все четыре required, печатать каждое расхождение и `0 differences (<n> operations)` при равенстве; exit code 0 только без расхождений (`docs/API.md` «Индекс эндпоинтов»; `plan.md` S2a).

### Scenario: openapi_diff пуст на текущем приложении
- **GIVEN** приложение `create_app(Settings(...))` с placeholder-значениями; переменные `SQLPLUS_*` не заданы
- **WHEN** запускают `uv run --directory api --frozen python ../tools/openapi_diff.py`
- **THEN** stdout `0 differences (51 operations)`; exit code 0; пул `assist` не создавался

### Scenario: openapi_diff ловит пропавший маршрут и изменённый status
- **GIVEN** контракт, в котором удалена одна строка индекса, и приложение, у одной операции которого изменён success status
- **WHEN** сравнивают их функцией diff
- **THEN** расхождений не ноль: лишняя операция приложения и несовпавший success status названы по METHOD и PATH

### Scenario: необъявленный эндпоинт-заглушка отвечает 501 not_implemented
- **GIVEN** процесс api запущен
- **WHEN** вызывают `POST /api/v1/reports/{slug}/run` с well-formed `slug` и телом, не являющимся JSON
- **THEN** HTTP 501; конверт `error_class=not_implemented` с четырьмя полями; `trace_id` равен `X-SQLplus-Trace-Id`; никогда 422

## Requirement: malformed path identifier — 404 not_found
Router SHALL проверять path-идентификаторы до handler по `docs/API.md` §Идентификаторы и время: `slug` `^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`; bigint ID (`revision_id`, `user_id`, `connection_id`, `extension_id`) — положительное base-10 без `+` и leading zero в границах 1..9223372036854775807; `trace_id` — lowercase canonical UUID 8-4-4-4-12; `kind` `^[a-z][a-z0-9_-]{0,31}$`. Значение, нарушающее правило, SHALL NOT совпадать с route и SHALL давать тот же ответ, что неизвестный маршрут: HTTP 404, конверт `error_class=not_found`, `details.message_key=http.not_found`, без `Allow`; никогда 400 или 422. Завершающий перевод строки после идентификатора (`1\n`, `abc\n`) SHALL считаться нарушением его правила. Path, отличающийся от path индекса только завершающим `/` или завершающим переводом строки (включая пути без идентификаторов, например `/health/live/`, `/health/live\n`), SHALL быть неизвестным маршрутом: HTTP 404 `not_found` с тем же телом, без redirect и без заголовка `Location`. Граничные well-formed значения (`1`, `9223372036854775807`, slug из 128 символов, kind из 32 символов, lowercase UUID) SHALL доходить до handler.

### Scenario: malformed identifier даёт 404, граничный well-formed — handler
- **GIVEN** процесс api запущен
- **WHEN** вызывают `PATCH /api/v1/admin/users/0`, `…/01`, `…/+1`, `…/9223372036854775808`, `GET /api/v1/runs/<UUID в верхнем регистре>`, `GET /api/v1/reports/-x`, `POST /api/ext/Bad/v1/ask`; затем те же маршруты с `1`, `9223372036854775807`, lowercase UUID, slug из 128 символов, kind из 32 символов
- **THEN** первые дают HTTP 404 `error_class=not_found` с телом, совпадающим с ответом неизвестного маршрута кроме `trace_id`; вторые доходят до handler (заглушка — HTTP 501 `not_implemented`); ни один ответ не 400 и не 422

### Scenario: завершающий перевод строки или `/` — неизвестный маршрут без redirect
- **GIVEN** процесс api запущен
- **WHEN** вызывают `PATCH /api/v1/admin/users/1%0A`, `GET /api/v1/reports/abc%0A`, `GET /api/v1/reports/abc/draft%0A`, `GET /health/live%0A`, `GET /api/v1/reports/`, `GET /api/v1/reports/abc/`, `GET /health/live/`
- **THEN** каждый даёт HTTP 404 `error_class=not_found` с телом, совпадающим с ответом неизвестного маршрута кроме `trace_id`, без заголовка `Location`; те же path без `%0A` и без `/` доходят до handler (`/health/live` — 200, заглушки — 501)

## Requirement: миграции поднимают иммутабельный DDL DATA_MODEL
Alembic SHALL создавать все таблицы `docs/DATA_MODEL.md` включая triggers immutability и CHECK `run.status`/`completeness`. `UPDATE report_revision` вне HTTP SHALL получать ошибку триггера (`docs/DATA_MODEL.md` DDL; `plan.md` S2a).

### Scenario: alembic upgrade/downgrade и trigger на report_revision
- **GIVEN** чистая база `assist`
- **WHEN** выполняют `alembic upgrade head`, `downgrade base`, снова `upgrade head`, затем `UPDATE report_revision`
- **THEN** upgrade/downgrade exit 0; UPDATE даёт SQLSTATE 55000; список таблиц совпадает с `docs/DATA_MODEL.md`

## Requirement: graceful shutdown за 35 с отменяет outstanding runs
Admission SHALL закрываться по SIGTERM (Windows — эквивалент graceful, не `taskkill /F`): новые SQL runs и asks SHALL получать HTTP 503. После drain 30 с незавершённые SHALL становиться `cancelled`/`cancelled`. `exit_s` до исчезновения pid SHALL быть ≤ 35 с, если отмены укладываются в своё ожидание (cleanup после cancel — до 4 с) (`docs/ACCEPTANCE.md` §7.5; `docs/EXEC_PIPELINE.md` §9.2; `docs/EVIDENCE.md` S1b3-5). Отмена, которая не уложилась, SHALL NOT задерживать выход сверх таймаутов кода — в сумме 44 с; её run SHALL оставаться `running` для reaper. systemd SHALL добивать группу процессов через `TimeoutStopSec=60`.

Это SHALL выполняться для процесса, который запускает развёртывание: console script `sqlplus serve`; на Windows эквивалент — `CTRL_BREAK_EVENT` группе его процессов. Повторный сигнал во время drain SHALL NOT ускорять выход; код выхода SHALL быть 0. Клиент, который ещё подключён к отменённой операции, SHALL получить HTTP 499 `cancelled` до начала ответа либо trailer `cancelled` после NDJSON header, но не HTTP 500 `internal`. В core без X1 ask всегда даёт HTTP 503 `extension_unavailable`: ему нечего дожидаться, active ask проверяет X1.

### Scenario: M-SHUTDOWN — SIGTERM drain 30 с, exit ≤ 35 с
- **GIVEN** долгий SQL `run.status=running`; если X1 установлен — параллельно active extension ask
- **WHEN** посылают graceful shutdown и пока process жив шлют новую операцию
- **THEN** новая операция даёт HTTP 503; outstanding после drain имеет `status=cancelled` и `error_class=cancelled`; естественно завершившиеся outcomes сохранены; `exit_s ≤ 35`

### Scenario: M-SHUTDOWN — сигнал ОС процессу `sqlplus serve`
- **GIVEN** `sqlplus serve` запущен console script отдельным процессом; идёт export без первой строки и view, который закончится сам за 3 с
- **WHEN** ОС доставляет SIGTERM (Windows — `CTRL_BREAK_EVENT`), через секунду второй такой же сигнал, и пока процесс жив приходят новые run и export
- **THEN** новые получают HTTP 503 `service_unavailable` и через 1 с, и через 25 с; view — HTTP 200 без error trailer и `succeeded`; export через 30 с — HTTP 499 `cancelled` и `cancelled/cancelled`; все процессы дерева исчезают в окне 30–35 с от сигнала, код выхода 0; в логе нет `http.unhandled` и traceback

## Requirement: reaper и retention purge по расписанию
Таймер развёртывания SHALL запускать `sqlplus maintenance reap` и `sqlplus maintenance purge` (`docs/API.md` «Maintenance CLI»). Reap SHALL переводить в `aborted/deadline_reaper` только `running` runs с `deadline_at` раньше времени `assist` минус `reaper_grace_ms` и SHALL NOT трогать terminal rows (`docs/EXEC_PIPELINE.md` §11.3). Purge SHALL выполнять пакеты admin purge для `run` и `session`, каждый своей transaction, и SHALL заканчивать entity, когда строк не осталось, пакет ничего не удалил или пройдено `--max-batches` пакетов; running runs и immutable history SHALL сохраняться (`docs/DATA_MODEL.md` Retention). Строка entity SHALL печататься сразу после её пакетов; отсутствие политики SHALL давать exit 1 без удаления по этой entity.

### Scenario: reap прерывает только просроченные running
- **GIVEN** running run с `deadline_at` сутки назад, running run с `deadline_at` через 23 ч и старый succeeded run
- **WHEN** выполняют `sqlplus maintenance reap` дважды
- **THEN** первый раз печатает `1`: просроченный — `aborted/deadline_reaper` с `finished_at`, второй running и succeeded не изменились; второй раз печатает `0`

### Scenario: purge пакетами до конца, с пределом и при чужой блокировке
- **GIVEN** три terminal runs старше 180 дней, свежий terminal run, старый running run, истёкшая больше 30 дней и активная session
- **WHEN** выполняют purge с `--batch-size 2`; отдельно — с `--batch-size 1 --max-batches 2` дважды; отдельно — пока другая transaction держит `FOR UPDATE` одну eligible строку
- **THEN** первый удаляет три runs за 2 пакета и одну session, свежий и running остаются; с пределом первый запуск удаляет 2 и печатает `has_more=true`, второй — последний; при блокировке второй пакет ничего не удаляет, цикл кончается на нём с `has_more=true`, заблокированная строка остаётся

### Scenario: dry-run, отсутствие политики и ошибки CLI
- **GIVEN** три старых terminal runs; отдельно — удалённая политика `session`; отдельно — недоступная `assist`
- **WHEN** выполняют purge с `--dry-run --batch-size 2`, затем purge без политики, затем reap и purge без базы, затем purge с `--batch-size` или `--max-batches` вне `1..10000` или не каноническими цифрами
- **THEN** dry-run печатает `matched=2`, `deleted=0` за один пакет и ничего не удаляет; без политики строка `run` уже в stdout, затем одна строка о политике `session` и exit 1; без базы — одна строка о недоступности без DSN, host и user, exit 1; неверное число — exit 2 и одна строка без значения; `10000` для обоих принимается

## Requirement: выгрузка всех sealed ревизий в каталог
`sqlplus revisions export-all --output-dir DIR` SHALL записывать каждую sealed revision в `DIR/<slug>/<revision_id>.json` тем же canonical файлом через temporary sibling и atomic replace, что `revisions export`, и SHALL фиксировать upsert `git_export` после каждого файла (`docs/API.md` «Git-format export/import»). Revision, у которой `git_export.path` равен этому пути и файл на месте, SHALL пропускаться: повтор без новых ревизий ничего не пишет. Slug не формы `report_slug_shape_ck` и путь длиннее 1024 символов SHALL давать exit 1 до записи файла этой revision; stdout SHALL быть одной canonical JSON строкой счётчиков.

### Scenario: export-all выгружает новое и пропускает выгруженное
- **GIVEN** три sealed revisions двух отчётов и пустой каталог
- **WHEN** выполняют `sqlplus revisions export-all --output-dir DIR` дважды; затем удаляют один файл, выгружают одну revision командой `revisions export` в другой путь, добавляют revision и выполняют export-all снова
- **THEN** первый раз stdout `{"exported":3,"skipped":0}`, файлы `DIR/<slug>/<id>.json` побайтно равны выгрузке `revisions export`, `git_export.path` указывает на них; второй — `{"exported":0,"skipped":3}`, файлы и `exported_at` не изменились; третий — `{"exported":3,"skipped":1}`: удалённый, перенаправленный и новый

### Scenario: export-all — каталог, slug, база и аргументы
- **GIVEN** sealed revisions; отдельно — снятый `report_slug_shape_ck` и slug `../escape`, `nested/escape` или `.hidden`; отдельно — недоступная `assist`
- **WHEN** выполняют export-all в отсутствующий каталог, в файл и с пустым `--output-dir`; с таким slug первым и вторым по порядку revisions; без базы; без значения `--output-dir` или с лишним аргументом
- **THEN** каталог — exit 1 и одна строка `--output-dir is not a directory`, ничего не записано; slug — exit 1 и одна строка, вне `DIR` нет файлов, выгруженная до него revision и её строка `git_export` остаются; без базы — одна строка о недоступности без DSN, host и user; аргументы — exit 2 и одна строка

## Requirement: пример развёртывания — systemd и nginx
`deploy/` SHALL описывать одну раскладку: checkout `/opt/sqlplus`, настройки `/etc/sqlplus/sqlplus.env` (0640 root:sqlplus), системный user `sqlplus`, units в `/etc/systemd/system`, nginx — `/etc/nginx/conf.d/sqlplus.conf` (`s14a-deploy.md`). `sqlplus.env.example` SHALL называть каждую переменную `api/src/sqlplus/config.py` и семейство `SQLPLUS_TARGET_PASSWORD_*` и SHALL NOT содержать значение секрета: обязательные переменные пусты. `sqlplus.service` SHALL запускать `sqlplus serve` только на 127.0.0.1 и SHALL посылать SIGTERM главному процессу; SIGKILL SHALL NOT приходить раньше самой долгой остановки, которую допускают таймауты кода: drain 30 с, отмена 4 с, закрытие uvicorn 4 с, затем teardown lifespan — повторная отмена 4 с, пулы целей 1 с и пул `assist` 1 с, всего 44 с, — плюс запас. Units, которые обращаются к `assist`, SHALL стоять после `postgresql.service` только порядком, без `Wants=` и `Requires=`: `assist` может быть удалённой. Таймеры SHALL запускать reap каждые 5 минут и purge раз в сутки с догоном пропущенного дня; maintenance SHALL NOT зависеть от web build и CA целевых подключений. Таймер ревизий SHALL раз в сутки выгружать sealed ревизии командой `revisions export-all` в локальный Git-репозиторий своего state-каталога и делать commit только при изменении, без push; таймер backup SHALL раз в сутки с догоном снимать `pg_dump --format=custom` базы `assist` в свой state-каталог с правами 0600 и SHALL хранить 14 последних полных дампов, не удаляя их по возрасту. nginx SHALL ограничивать `POST /api/v1/auth/login` по адресу клиента ответом HTTP 429 (`docs/SECURITY.md` §5.1), SHALL писать в access log путь без query string, SHALL проксировать всё в `sqlplus serve` без файлов и без добавленных заголовков ответа, SHALL сам задавать `X-Forwarded-For` и `X-Forwarded-Proto` и SHALL ждать upstream дольше самого длинного бюджета run (`docs/EXEC_PIPELINE.md` §6).

### Scenario: пример развёртывания совпадает с API
- **GIVEN** `deploy/` и исходники `api/src/sqlplus`
- **WHEN** выполняют `tests/test_s14a_deploy.py`, затем `nginx -t` и `systemd-analyze verify` (`.github/workflows/deploy-check.yml`)
- **THEN** HTTP n/a; ключи env example равны переменным `config.py`, значений секретов нет, secret scan чист; `TimeoutStopSec` равен 44 с остановки из исходников плюс 16 с запаса; у каждого unit с `assist` в `After=` есть `postgresql.service`, а в зависимостях его нет; `proxy_read_timeout` больше 120 + 30 + 4 с; `client_max_body_size` не меньше 1 MiB; `nginx -t` и verify без предупреждений

### Scenario: выгрузка ревизий в Git и ночной pg_dump
- **GIVEN** `sqlplus-revisions.service` и `sqlplus-backup.service` из `deploy/systemd`, `git` и `sh` на машине теста
- **WHEN** шаги git юнита ревизий выполняют в пустом каталоге, затем после двух выгруженных файлов и временного файла оборванной записи, затем без изменений и после ещё одного файла; шаги переименования и ротации юнита backup выполняют рядом с 16 старыми дампами и посторонними файлами при часовом поясе UTC+14, затем в каталоге с тремя дампами
- **THEN** HTTP n/a; команды юнитов совпадают с `cli.py` (`revisions export-all --output-dir`) и флагами `pg_dump`; коммитов 0, 1, 1, 2 — на ветке `main`, автор SQLplus, временный файл не в индексе, `push` нет; полный дамп получает имя по времени UTC, остаются 14 новейших, посторонние файлы (дамп под другим именем, чужой `.partial`) не тронуты, из трёх дампов ни один не удалён

### Scenario: седьмой быстрый login с одного адреса получает 429
- **GIVEN** nginx по `deploy/nginx/sqlplus.conf` перед `sqlplus serve`; один адрес клиента
- **WHEN** подряд без пауз отправляют семь `POST /api/v1/auth/login`
- **THEN** первые шесть доходят до API (HTTP 401 `unauthenticated` или 200); седьмой получает HTTP 429 от nginx, не доходя до API, и UI показывает `auth.rate_limited` «Слишком много попыток входа с этого адреса. Подождите минуту и повторите.»; запись access log содержит путь без query string и статус 429

## Requirement: метрики запусков и алерты по таймеру
Таймер развёртывания SHALL запускать `sqlplus maintenance alerts`; метрики SHALL читаться командой `sqlplus maintenance metrics` (`docs/API.md` «Maintenance CLI», runbooks — `docs/OPS.md`). Обе команды SHALL работать вне процесса api и SHALL печатать только id, закрытые enum, счётчики и время, но не параметры, SQL, логины, имена подключений, DSN и секреты. Окно SHALL отсчитываться по часам `assist` в абсолютном времени (UTC), быть полуоткрытым по `finished_at` и SHALL NOT быть шире суток; metrics SHALL читать все строки одним snapshot с `lock_timeout`, равным timeout готовности, и `statement_timeout` 30 с, а при их срабатывании SHALL печатать одну строку без вывода метрик и давать exit 1. Команды `maintenance` SHALL читать из окружения только `SQLPLUS_DATABASE_URL` и `SQLPLUS_READY_TIMEOUT_S`. Алерты `docs/ARCHITECTURE.md` §10: `assist_unavailable` SHALL срабатывать, если api не ответил ready на `GET /health/ready` в один общий срок на connect, TLS, заголовки и тело, собственная проверка CLI не нашла `assist` на head миграций или не прочитала журнал `run` (`checks.journal`); `queue_timeout` — при хотя бы одном `failed/queue_timeout` за 15 минут; `timeout_share` — когда `timeout` больше 10 % terminal runs за 15 минут. Без журнала на head run-алерты SHALL быть `unknown`. Алерт не в `ok` SHALL давать exit 1.

### Scenario: metrics считает runs по подключению, kind, status и классу ошибки
- **GIVEN** terminal runs двух подключений 5–9, 20 и 120 минут назад (succeeded, timeout, queue_timeout и cancelled без подключения), running run внутри deadline и running run, просроченный на двое суток
- **WHEN** выполняют `sqlplus maintenance metrics`, затем с `--window-minutes 30`
- **THEN** строка `window` даёт `finished=5`, `running=2`, `overdue=1`, затем по строке на группу, id подключения строкой, группа без подключения последней; окно 30 минут добавляет run 20-минутной давности; в выводе нет параметров, SQL, логина и имени подключения

### Scenario: полуоткрытое окно, один snapshot и overdue по grace reaper
- **GIVEN** четыре timeout runs за микросекунду до начала окна, в начале, за микросекунду до конца и в конце; отдельно — running run, который другая transaction завершает между запросами metrics; отдельно — grace reaper в час и running runs с deadline 2 ч назад, 30 минут назад и через час
- **WHEN** считают окно; выполняют metrics; выполняют metrics, затем `sqlplus maintenance reap`
- **THEN** в окне два run: начало включено, конец нет; metrics печатает `finished=0`, `running=1` — состояние на начало snapshot, хотя в базе run уже `failed`; `running=3`, `overdue=1`, и reap печатает `1`

### Scenario: алерты в норме, queue_timeout и доля timeout
- **GIVEN** api отвечает ready, журнал пуст; затем `failed/queue_timeout` 16 и 14 минут назад; отдельно — 10 минут назад timeouts среди terminal runs: 1 из 10, 1 из 9, 2 из 19 и 1 timeout с 8 succeeded и 1 `aborted/deadline_reaper`, плюс пять timeouts 16 минут назад и пять running
- **WHEN** выполняют `sqlplus maintenance alerts`
- **THEN** пустой журнал — три `ok` и exit 0 после одного `GET /health/ready`; run 16 минут назад даёт `count=0`, 14 минут назад — `firing`, exit 1 и stderr `not ok: queue_timeout`; ровно 10 % и 1 из 10 с reaped — `ok`, 1 из 9 и 2 из 19 — `firing`; timeouts вне окна и running в долю не входят

### Scenario: assist_unavailable при api не ready, остановленном или зависшем
- **GIVEN** api отвечает 503, 200 с телом `/health/live`, чужим телом, не JSON, 503 с телом ready или телом больше 4096 байт; отдельно — порт закрыт или принимает соединение без ответа; отдельно — настоящий `sqlplus serve`, дерево процессов которого убито
- **WHEN** выполняют alerts с `--api-url` этого api
- **THEN** `checks.api` — `not_ready` или `unavailable`, `assist_unavailable` — `firing`, exit 1; `queue_timeout` и `timeout_share` по-прежнему считаются по журналу; молчащий api ждут не дольше timeout готовности плюс 2 с; тело ответа api в вывод не попадает

### Scenario: один срок пробы api при ответе по байту
- **GIVEN** сервер отдаёт по байту каждые 0,1 с — быстрее socket timeout 1 с — в заголовках, в теле, в TLS handshake или в заголовках после завершённого handshake
- **WHEN** пробу api запускают с timeout 1 с
- **THEN** проба возвращает `unavailable` меньше чем за 1,5 с, и сервер видит закрытое соединение меньше чем через 2,5 с

### Scenario: assist_unavailable без assist, вне head и при зависшей проверке revision
- **GIVEN** DSN на закрытый порт; отдельно — `alembic_version` удалена, пуста или с чужой revision; отдельно — другая transaction держит `ACCESS EXCLUSIVE` на `alembic_version`, timeout готовности 1 с
- **WHEN** выполняют alerts
- **THEN** `checks` — `assist=unavailable, migrations=unknown`; `migrations=missing`; `migrations=mismatch`; во всех трёх `journal=unknown`; run-алерты `unknown` с `from` и `to` null; exit 1, stderr перечисляет все алерты не в `ok`; зависшая проверка кончается меньше чем за 6 с; DSN, host и user в вывод не попадают

### Scenario: заблокированный журнал в alerts и metrics
- **GIVEN** api ready, `assist` на head; другая transaction держит `ACCESS EXCLUSIVE` на `run`, timeout готовности 1 с; отдельно — запрос окна metrics дольше `statement_timeout` (в тесте 300 мс)
- **WHEN** выполняют alerts; выполняют metrics
- **THEN** alerts: `checks` — `api=ok, assist=ok, migrations=ok, journal=unavailable`, `assist_unavailable` — `firing`, run-алерты `unknown`, exit 1 меньше чем за 8 с; metrics: stdout пуст, одна строка `sqlplus: maintenance metrics: the run journal read timed out`, exit 1 меньше чем за 6 с при блокировке и меньше чем за 4 с при долгом запросе

### Scenario: maintenance не зависят от настроек api
- **GIVEN** `SQLPLUS_WEB_ROOT` без `index.html`, CA целевых подключений не PEM, неверная `SQLPLUS_SECRET_KEY_VERSION` и мусор в `SQLPLUS_PUBLIC_ORIGIN` при отсутствующем `SQLPLUS_SECRET_KEY`; отдельно — без `SQLPLUS_DATABASE_URL` или с `SQLPLUS_READY_TIMEOUT_S=0`
- **WHEN** выполняют reap, purge, metrics и alerts
- **THEN** при неверных настройках api все четыре завершаются с exit 0, хотя полная загрузка настроек их отклоняет; без DSN или с нулевым timeout — exit 1 и одна строка с именем переменной без значения

### Scenario: окна и cutoff reaper через переход на летнее время
- **GIVEN** часы `assist` в зоне America/New_York: 01:30 EST 1 ноября 2026 года (второе 01:30 перевода назад) и 03:00:02 EDT 14 марта 2027 года (через 2 с после перевода вперёд)
- **WHEN** считают окно metrics на 15 и 1440 минут; считают cutoff reaper
- **THEN** окно кончается в тот же момент и длится ровно 15 минут или 24 часа; cutoff — 06:59:57 UTC, на 5 с раньше часов, а не час спустя

### Scenario: ready 503, пока пул assist исчерпан
- **GIVEN** api ready; все 8 соединений пула `assist` процесса заняты
- **WHEN** запрашивают `GET /health/ready`, затем возвращают соединения и запрашивают снова
- **THEN** через timeout готовности — 503 `health.not_ready` с `checks` `assist=unavailable, migrations=unknown`; после возврата — 200 ready

### Scenario: аргументы, metrics без assist и планы запросов
- **GIVEN** `--window-minutes` `0`, `+2`, ` 2`, `2_0`, `02`, `1441`, `x` или пустое; `--api-url` без схемы, `ftp`, с path, query, fragment, userinfo, портом 0, 65536, `08000`, `+80`, переводом строки или пробелом; недоступная `assist`
- **WHEN** выполняют metrics и alerts; строят EXPLAIN запросов окна и running с `enable_seqscan=off`
- **THEN** неверный аргумент — exit 2 и одна строка без значения; `1440`, `http://localhost` и `https://[::1]:8443` принимаются, `--api-url` по умолчанию — адрес `sqlplus serve`; metrics без assist — exit 1 и одна строка о недоступности без DSN; окно — Index Cond `finished_at >=` и `<` по `run_retention_idx`, running — индекс по `status = 'running'`, Seq Scan нет

## Requirement: чистая установка по DEPLOY.md ≤ 30 минут
Часы `M-INSTALL` SHALL включать только императивные шаги `DEPLOY.md` после prerequisites §8.1. Стоп SHALL требовать `GET /health/ready` HTTP 200, UI login bootstrap-admin и процесс api способом `DEPLOY.md` (`docs/ACCEPTANCE.md` §8).

### Scenario: M-INSTALL — ready 200 и UI login за ≤ 30 минут
- **GIVEN** PostgreSQL 16, Python 3.13, Node 24 и git уже в PATH; репозиторий склонирован; базы `assist`/`northwind*` ещё нет
- **WHEN** стартуют часы на первой императивной команде `DEPLOY.md` и выполняют документ без правки кода
- **THEN** `GET /health/ready` HTTP 200; bootstrap-admin входит через UI login на оболочку (не 5xx, не форма логина); стоп − старт ≤ 30 минут астрономических
