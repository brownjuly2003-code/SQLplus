# S14a3b — пример развёртывания: env, systemd, nginx

Срез 2026-10-28 поверх `6a8e14d`, без MyFlow. Вторая часть S14a3 (упаковка),
остальной чек-лист — [s14a-shutdown.md](s14a-shutdown.md). До среза у
`sqlplus serve` (S14a3a) и команд `sqlplus maintenance` (S14a2) не было
юнитов, а у обязательного ограничения частоты входа (`docs/SECURITY.md` §5.1)
— примера ingress. Доработка 2026-10-29 поверх `1c09bc0`
(`s14a3b-followup.md`): две находки ревью Codex этого коммита (A), команда
`sqlplus revisions export-all` (B), таймеры выгрузки ревизий в Git и
`pg_dump` (C).

- [x] `deploy/sqlplus.env.example`: все семь `*_VAR` из `config.py` и
  семейство `SQLPLUS_TARGET_PASSWORD_<NAME>`. У каждой переменной —
  обязательна или нет, текст `*_FORM`, default; у ключа — команда генерации
  из `KEY_FORM`. Обязательные пусты. Файл — `EnvironmentFile` systemd.
- [x] `deploy/systemd/`: `sqlplus.service` (`sqlplus serve` на
  `127.0.0.1:8000`), `sqlplus-reap.service` и `.timer` (каждые 5 минут),
  `sqlplus-purge.service` и `.timer` (раз в сутки, `Persistent=true`).
- [x] `deploy/nginx/sqlplus.conf`: TLS, редирект с HTTP, `limit_req` на
  `location = /api/v1/auth/login` с HTTP 429, журнал с `$uri`, ответ без
  буферизации, `proxy_read_timeout 180s`, тело до 2 МБ в памяти,
  `X-Forwarded-*` задаёт nginx; файлов и своих заголовков нет.
- [x] `tests/test_s14a_deploy.py` — 30 тестов на системном Python; числа и
  имена сверяются с исходниками API через `ast`, без `import sqlplus`.
- [x] `.gitattributes`: `/deploy/** text eol=lf`.
- [x] Ревью Codex `1c09bc0`: `After=postgresql.service` у трёх юнитов
  (только порядок); вся остановка `sqlplus serve` — 44 с по частям из
  исходников, `TimeoutStopSec=60` с запасом 16 с.
- [x] `sqlplus revisions export-all --output-dir DIR` (B): все sealed ревизии
  в `DIR/<slug>/<revision id>.json` путём `revisions export`, повторный запуск
  выгружает 0; 18 тестов в `api/tests/test_cli_revisions_export_all_s14a3b.py`;
  `docs/API.md`, `api/README.md`, `docs/specs/operations.md`.
- [x] `.github/workflows/deploy-check.yml`: тот же тест, `nginx -t` с
  одноразовым сертификатом, `systemd-analyze verify` юнитов.
- [x] Docs: `api/README.md` (HSTS по `SQLPLUS_PUBLIC_ORIGIN`),
  `docs/SECURITY.md` §5.1 (пример обязательного control),
  `docs/specs/operations.md` (требование и два сценария).
- [ ] Прогон `deploy-check` — оркестратор, `ci_local.py --runner linux`.
- [ ] `docs/DEPLOY.md` — S14a4, по раскладке ниже.

## Раскладка

Одна на все файлы `deploy/`, тест и workflow; `docs/DEPLOY.md` описывает её
же.

| что | где и как |
|---|---|
| checkout | `/opt/sqlplus`, владелец root; процесс только читает |
| Python 3.13 | вне `/home` и `/root` (их скрывает `ProtectHome=yes`, а `bin/python` venv — ссылка на базовый интерпретатор): `python3.13` из deadsnakes или `uv python install` с `UV_PYTHON_INSTALL_DIR` под `/opt` |
| venv API | `/opt/sqlplus/api/.venv`: `uv sync --frozen --no-dev --compile-bytecode` в `api/` |
| сборка web | `/opt/sqlplus/web/dist` (`npm ci`, `npm run build` в `web/`) |
| пользователь | системный `sqlplus` с группой `sqlplus`, shell `/usr/sbin/nologin`, home `/nonexistent` |
| настройки | `/etc/sqlplus/sqlplus.env` из примера, 0640 root:sqlplus; каталог `/etc/sqlplus` 0750 root:sqlplus |
| юниты | `/etc/systemd/system/`: `sqlplus.service`, `sqlplus-reap.{service,timer}`, `sqlplus-purge.{service,timer}` |
| процесс | `127.0.0.1:8000`; журнал — journald |
| nginx | `/etc/nginx/conf.d/sqlplus.conf`; `/etc/nginx/sites-enabled/default` удалён |
| TLS | `/etc/ssl/sqlplus/fullchain.pem`, ключ `/etc/ssl/sqlplus/privkey.pem` |
| журналы nginx | `/var/log/nginx/sqlplus-access.log` (JSON) и `sqlplus-error.log` |
| `assist` на этом хосте | `postgresql:///assist?host=/var/run/postgresql`, peer-аутентификация роли `sqlplus` |
| CLI оператора | `systemd-run --uid=sqlplus --gid=sqlplus -p EnvironmentFile=/etc/sqlplus/sqlplus.env --pty --wait --collect /opt/sqlplus/api/.venv/bin/sqlplus …` |

## Решение

### env

- Обязательные `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY` пусты: старт
  падает строкой «… is missing or empty», и значение из примера не станет
  общим ключом. Тест запрещает значение ключа, 43 символа base64url где
  угодно, даже в комментарии, кавычки и mode, отличный от 0640.
- Правила systemd: строка `KEY=value`, комментарий — только с начала строки,
  `$` не раскрывается. В файле нет `export`, отступов, CRLF, не-ASCII и
  обратного слеша: в значении он escape, а до v254 в конце комментария
  продолжал комментарий на следующую строку.
- LF и после checkout на Windows: с `core.autocrlf=true` (default Git for
  Windows, на этой машине — системный gitconfig) файлы `deploy/` без правила
  `.gitattributes` пришли бы с CRLF — тест отверг бы их, а копия на хост
  унесла бы CR.
- Заданы два значения раскладки: `SQLPLUS_PUBLIC_ORIGIN=https://sqlplus.example.com`
  (ссылка сброса; https включает HSTS у API и shell, nginx свой не добавляет)
  и `SQLPLUS_WEB_ROOT=/opt/sqlplus/web/dist`.
- `SQLPLUS_TARGET_SSLROOTCERT` пуст (default `system`), комментарий называет
  `/etc/ssl/certs/ca-certificates.crt`: `system` — хранилище OpenSSL, с
  которым собран libpq, а libpq из `psycopg[binary]` несёт свой OpenSSL.
- Других переменных нет. Исключение — строка `PGPASSFILE` для удалённой
  `assist`: `HOME=/nonexistent`, `~/.pgpass` нет, пароль в URL не кладётся
  (`api/README.md`). Прочие `PG*` libpq применил бы и к целям, а
  `FORWARDED_ALLOW_IPS` uvicorn читает из окружения. Тест сверяет набор
  ключей с `config.py`.

### `sqlplus.service`

- `Type=exec`: старт падает, если бинарь не запустился (нет venv, неверный
  путь); `sd_notify` uvicorn не шлёт.
- Только `127.0.0.1:8000`: ingress один — nginx с TLS. Тест сверяет адрес
  `ExecStart` с `proxy_pass` nginx.
- `KillSignal=SIGTERM` и `KillMode=mixed`: сигнал получает главный процесс, он
  drain'ит; SIGKILL всей группе — только после `TimeoutStopSec`.
- Самую долгую остановку тест собирает из исходников по частям, и те же
  части с секундами названы в комментарии юнита (ревью Codex: 38 с первого
  варианта не считали teardown lifespan). До выхода uvicorn: grace drain
  30 с (`DrainingServer`), ожидание отмены 4 с (`_CANCEL_WAIT_SECONDS`),
  `timeout_graceful_shutdown` 4 с. После — `finally` lifespan в `app.py`:
  `drain(0)` отменяет оставшееся и ждёт ещё 4 с, пулы целей 1 с
  (`TargetPoolRegistry.close` закрывает все сразу через `gather`, у каждого
  `pool.close(timeout=1.0)`), пул `assist` 1 с. Итого 44 с. Тест требует,
  чтобы `finally` ждал ровно эти три вызова, а `RunSupervisor.drain` —
  ровно два `asyncio.timeout` (grace и ожидание отмены): новое ожидание вне
  счёта валит тест.
- `TimeoutStopSec=60` = 44 с + запас 16 с на то, что таймаут кода не
  ограничивает: тик uvicorn и `sleep(0.1)` в его shutdown, teardown
  `asyncio.run` (отмена оставшихся задач, `shutdown_default_executor` с
  потоками `getaddrinfo`), выход интерпретатора. Это предохранитель
  процесса, не окно drain: run, чья отмена дольше ожидания, остаётся
  `running`, его закрывает reaper (`docs/EXEC_PIPELINE.md` §9.2, §11.3) —
  как и run после SIGKILL. Тест требует точного равенства сумме с запасом
  (изменённый таймаут кода заставит пересчитать число) и не больше 90 с,
  default systemd. Реальный M-SHUTDOWN уходил за 30,6–31,4 с
  (s14a-web-shell.md): 44 с — только когда отмена не укладывается.
- `Restart=on-failure`, `RestartSec=5s`, не больше пяти стартов за 60 с:
  ошибка настройки не крутится бесконечно, юнит становится failed.
- `After=network.target postgresql.service` — только порядок, без `Wants=`
  и `Requires=`: `assist` может быть на другом хосте, а рестарт локального
  кластера не должен останавливать API (ревью Codex). Выключая хост, systemd
  останавливает юниты в обратном порядке `After=`: `sqlplus` — раньше
  кластера, и drain ещё пишет терминальные статусы runs в `assist`. На
  Ubuntu `postgresql.service` — агрегатор (oneshot `/bin/true`), а каждый
  `postgresql@.service` стоит `Before=` него, так что порядок доходит до
  кластера. Кластер, запущенный мимо агрегатора, — drop-in с
  `After=postgresql@16-main.service` (DEPLOY.md); юниты держат общее имя, тест
  запрещает `postgresql@` в директивах. С удалённой `assist` юнита нет, и
  `After=` ничего не делает: пул открывается лениво, `/health/ready` отвечает
  503, пока базы нет.
- Hardening по тому, что нужно процессу: он не пишет на диск (читает venv,
  сборку, настройки и CA-файлы), говорит с PostgreSQL по Unix-socket и TCP и с
  nginx по loopback. Отсюда `ProtectSystem=strict` без `ReadWritePaths`,
  `PrivateTmp`, `PrivateDevices`, `ProtectHome=yes`, пустой
  `CapabilityBoundingSet` (порт 8000 не привилегированный), `NoNewPrivileges`,
  `RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6`,
  `SystemCallFilter=@system-service` с `SystemCallErrorNumber=EPERM` (лишний
  вызов — ошибка в журнале, а не SIGSYS), `UMask=0077` и `LimitCORE=0`: core
  dump держал бы мастер-ключ и пароли целей.
- Не включены: `MemoryDenyWriteExecute=` — запрещает W+X-страницы, нужные
  замыканиям libffi; argon2-cffi-bindings их по коду не создаёт, но поломка
  проявилась бы не на старте, а на первом входе. `PrivateUsers=` — теряются
  дополнительные группы: CA-файл или pgpass, читаемые по группе, перестали
  бы открываться. `ProcSubset=pid` — прячет `/proc/stat`, `/proc/meminfo`;
  кто из зависимостей и метрик S14b их читает, срез не проверял.
  `IPAddressDeny=` и `SocketBind*` — цели на любых адресах. `MemoryMax=` —
  предел зависит от нагрузки экспорта (S13), неверный убивает runs.

### Таймеры maintenance

- reap — `OnCalendar=*:0/5`, `TimeoutStartSec=4min`: зависший проход
  остановлен до следующего тика (тест: меньше периода).
- purge — `OnCalendar=daily`, `Persistent=true`: день, когда хост был
  выключен, догоняется после загрузки. Default CLI выписаны явно,
  `--batch-size 1000 --max-batches 100`, чтобы журнал показывал пределы
  запуска; тест сверяет их с `add_argument` в `cli.py`. `--dry-run` нет,
  `TimeoutStartSec=1h`.
- Оба — `Type=oneshot` с тем же пользователем, env и hardening, без
  `[Install]` и `Restart`. `UnsetEnvironment=SQLPLUS_WEB_ROOT
  SQLPLUS_TARGET_SSLROOTCERT`: CLI проверяет все настройки при старте, а
  maintenance не отдаёт shell и не открывает target-соединений — пересборка
  `web/dist` или замена CA-файла не роняет reaper.
- `Wants=`/`After=network-online.target` и `After=postgresql.service` (только
  порядок, как у сервиса): с локальным PostgreSQL догон purge после загрузки
  (`Persistent=true`) ждёт кластер, а выключение хоста останавливает идущий
  проход раньше кластера. Первый вариант порядка не задавал, и догон мог
  упасть, пока база стартует (ревью Codex).

### nginx

- http-include в `conf.d`. `sites-enabled/default` удаляется: он
  `default_server` на :80 и отдаёт файлы `/var/www/html`.
- Редирект :80 → https на `$server_name`, а не на `Host` клиента.
  `error_log … crit`: на уровне `error` nginx пишет строку запроса с query, в
  том числе при отказе `limit_req`.
- Журнал — JSON (`escape=json`) с `$uri`; `$request`, `$request_uri`, `$args`,
  `$query_string`, заголовки и cookie запрещены тестом. Адрес клиента
  остаётся, чтобы найти источник 429; `trace_id` — из ответа API.
- Вход: зона `$binary_remote_addr` (не `X-Forwarded-For`, его пишет клиент),
  `rate=10r/m`, в `location = /api/v1/auth/login` — `burst=5 nodelay` и
  `limit_req_status 429` (default 503 клиент показал бы как «сервис
  недоступен»). С одного адреса сразу проходят 6 запросов, дальше один в
  6 с. 1 + burst = 6 не меньше порога lockout `MAX_FAILED_ATTEMPTS` = 5: пять
  неверных паролей одного user доходят до API, и lockout §5.1 работает как в
  тестах API. Сверху — 600 попыток в час с адреса на все логины. `nodelay` —
  отказ сразу, без очереди открытых соединений. 10 МБ зоны — около 160 тыс.
  адресов. `$uri` нормализован: `//`, `%6c`, `./` в пути login тоже под
  лимитом; путь со `/` на конце — 404 API (`redirect_slashes=False`).
- Как клиент показывает 429: ответ nginx — не envelope, `web/src/lib/messages.ts`
  даёт `common.error`, «Не удалось выполнить действие.», без «Код:» (код
  дописывается только к trace id из envelope).
- Потоки NDJSON и CSV: `proxy_buffering off` (строки идут клиенту сразу и не
  попадают во временные файлы nginx), `gzip off`, `proxy_http_version 1.1`
  (обрыв chunked-ответа upstream доходит до клиента ошибкой, а не концом).
  `proxy_ignore_client_abort on` тест запрещает: обрыв клиента должен дойти
  до API, который отменяет run.
- `proxy_read_timeout 180s` больше самой долгой тишины upstream, 154 с:
  потолок `overall_timeout_ms` 120 с (`execution/budget.py` и
  `CONNECTION_BUDGET_CEILINGS` в `routes/admin.py`; `EXEC_PIPELINE.md` §6
  подтверждает) + `cancel_safe` psycopg 3.3.5 — 30 с по умолчанию + settle
  4 с (`_DEADLINE_SETTLE_SECONDS`). Тест считает 154 из исходников и пина
  psycopg.
- `client_max_body_size 2m` не меньше cap API 1 МиБ (`MAX_BODY_BYTES`): тело
  до 2 МБ получает ответ API, а не 413 nginx. `client_body_buffer_size 2m` —
  тело держится в памяти, не во временном файле.
- Заголовки к upstream. API не читает ни адрес клиента, ни `X-Forwarded-*`,
  ни `Host` (сессии адрес не пишут — «Находки»). uvicorn с default
  `run_serve` (`proxy_headers=True`, `forwarded_allow_ips=127.0.0.1`) берёт
  `X-Forwarded-For` и `-Proto` только от loopback, то есть от nginx. nginx
  задаёт их сам: `X-Forwarded-For $remote_addr` (перезапись; с
  `$proxy_add_x_forwarded_for` осталось бы значение клиента) и
  `X-Forwarded-Proto $scheme`. `Forwarded`, `X-Forwarded-Host`, `-Port`,
  `-Prefix` и `X-Real-IP` — пустые: пустой заголовок nginx не передаёт.
  `Host` — default `$proxy_host`. Все `proxy_set_header` — на уровне server:
  один заголовок в location отменил бы наследование набора.
- Нет `root`, `alias`, `try_files`, `add_header`: shell и API отдаёт
  `sqlplus serve`, профиль заголовков один (s14a-web-shell.md), HSTS ставят
  API и shell.
- Только IPv4: зона по полному адресу, а у одного клиента IPv6 — /64.
- TLS: 1.2 и 1.3, ECDHE с AEAD, `ssl_session_tickets off`; HTTP/2 не включён
  — потоки и отмена через h2 не проверялись.

### `deploy-check.yml`

- Как `secret-scan.yml`: actions по SHA, `permissions: contents: read`,
  concurrency с `cancel-in-progress`, `paths-ignore: '**.md'`,
  `timeout-minutes: 15`, `runs-on: ubuntu-24.04`, `shell: bash` (`-o
  pipefail` для `| tee`).
- Шаги: проверка Ubuntu 24.04 (на macOS-хосте ci_local без `--runner linux`
  шаг падает с подсказкой, а не проходит пустым), тест, установка `nginx`,
  `openssl`, `systemd` без запуска сервисов (`policy-rc.d` → 101), `nginx -t`
  с одноразовым EC-сертификатом на путях примера, `systemd-analyze verify
  --man=no --recursive-errors=no` с пользователем `sqlplus`, заглушкой
  `ExecStart` и env-файлом на местах раскладки. Красный шаг — по коду выхода
  и по `[warn]`…`[emerg]` в выводе `nginx -t` или имени юнита в выводе
  verify: без `--recursive-errors=no` verify выходит с 0 и при
  предупреждениях.
- ci_local.py: контейнер ubuntu 24.04 с sudo без пароля, `apt-get update`
  нужен; `sudo` сбрасывает `DEBIAN_FRONTEND`, поэтому `sudo env …`. Режим
  `auto` выбирает Linux только по lock под Linux или services/`docker build`,
  для этого репо — native: нужен `--runner linux`.

### `sqlplus revisions export-all`

- Каждый файл идёт путём `revisions export`: `revision_git.export_payload`,
  `_write_revision_file` (canonical JSON во временный файл рядом, fsync,
  `os.replace`), upsert `git_export`. Upsert вынесен в `_GIT_EXPORT_UPSERT`,
  одиночный экспорт пишет им же. В `cli.py` — парсер и функция рядом с
  `revisions export`, строка в `_COMMANDS`, импорт `SLUG_REGEX`: S14b1 правит
  `cli.py` параллельно.
- Раскладка `DIR/<slug>/<revision id>.json`. slug — один сегмент пути:
  `report_slug_shape_ck` (`alembic/versions/0001_assist_schema.py:200–204`)
  держит его в `[A-Za-z0-9][A-Za-z0-9_-]{0,127}` — без `/` и `.`, с буквы или
  цифры; тот же `SLUG_REGEX` проверяет API (`routes/base.py:41`).
  `report_slug_ci_uq` (`lower(slug)`, строка 211) не даёт двух slug,
  различающихся только регистром: на ФС без регистра каталоги не сольются.
  Команда сверяет slug с `SLUG_REGEX` ещё раз до того, как строит путь:
  снятый constraint не выведет файл за `DIR` (тест снимает его).
- Путь длиннее 1024 символов (CHECK `git_export.path`) — отказ до записи
  файла.
- Пропуск: строка `git_export` называет тот же путь (после `resolve()`), и
  файл на месте. Ревизии неизменяемы (`report_revision_immutable_trg`,
  строки 889–891, запрещает UPDATE и DELETE), а из `report` в выгрузку идут
  slug, title, description и папка, которые API после создания не меняет
  (меняется только `published_revision_id`, `report_publish.py`): повтор
  дал бы те же байты. Файла нет или записан другой путь — выгрузить снова,
  upsert перенаправит `git_export.path`.
- Порядок — по `report_revision.id`, commit после каждого файла: сбой на
  середине оставляет выгруженное записанным, следующий запуск продолжает.
- `try/except` вокруг `export_payload` нет: строку только что прочитали, а
  удалить её не даст триггер — ветка была бы мёртвой.
- Ошибки — как у остальных команд: exit 1 и одна строка `sqlplus: revisions
  export-all: …` (каталога нет, это файл или значение пустое; slug — не имя
  файла; путь длиннее 1024; база недоступна — строка `_connect`); exit 2 —
  ошибки аргументов; `_require_text` (NUL, непарный суррогат) — как у
  `--output`. Вывод — одна canonical JSON-строка `{"exported":N,"skipped":M}`,
  без путей и секретов.

## Находки

- `session.ip` и `session.user_agent` есть в схеме
  (`0001_assist_schema.py:76–77`), retention в `docs/ARCHITECTURE.md`
  (строка 172) говорит «IP/user-agent — вместе с сессией», но API их не
  пишет: в `api/src` других упоминаний нет. Поэтому `X-Forwarded-For` сейчас ни на что
  в API не влияет. Если запись появится, адрес брать из `scope["client"]`
  (uvicorn подставит его из заголовка nginx), не из заголовка.
- Отдельного текста о частоте входа в UI нет: 429 — общее «Не удалось
  выполнить действие.».
- `docs/EXEC_PIPELINE.md` §9.2 и спека M-SHUTDOWN обещают выход не позднее
  35 с от сигнала. Это верно, пока отмены укладываются в ожидание; худший
  случай по таймаутам кода — 44 с: teardown lifespan ждёт отмену второй раз
  и закрывает пулы уже после выхода uvicorn.

## Мутации

Скрипт в scratch, по одной мутации в процессе pytest, файл каждый раз
восстановлен, хэши сверены в конце; прогон `test_s14a_deploy.py` на Windows:

| мутация | её убивает |
|---|---|
| env: переменная выпала, лишняя, дважды; строка семейства без `#`; `config.py`: новая переменная | `test_env_example_names_every_setting_of_config_py` |
| env: «at most 64»; `targets.py`: префикс или длина другие | `test_env_example_documents_the_target_password_family` |
| env: Required → Optional, чужой текст формы, default 5; `config.py`: другой default, другой `KEY_FORM` | `test_env_example_says_required_or_optional_form_and_default` |
| env: значение ключа, 43 символа в комментарии, кавычки, mode 0644 | `test_env_example_carries_no_secret` (значение — и secret scan) |
| env: `export`, отступ, обратный слеш, не-ASCII, CRLF | разбор файла — все тесты env |
| env: web root или origin `http` | `test_env_example_matches_the_layout_and_the_ingress` |
| файл `deploy/nginx/server.key`; лишний юнит | `test_deploy_files_pass_the_secret_scan`, `test_unit_directory_holds_…` |
| `.gitattributes`: `deploy/` без `eol=lf` | `test_deploy_files_keep_lf_on_a_windows_checkout` |
| `Type=simple`, `0.0.0.0`, `Restart=always`, `default.target`, `Environment=`, комментарий после значения, строка с `\` | `test_service_runs_serve_on_loopback_only` |
| SIGINT, `KillMode=control-group`, `TimeoutStopSec` 30 (первый проход), 45, 61 и 90; grace 40 с, graceful 12 с, cancel wait 12 с; lifespan `drain(5)`, `drain()`, `drain(grace_seconds=2)`, закрытие пула цели 3 с, пула `assist` 3 с и без `timeout`, лишний `await` в `finally`, пулы целей по одному, граница отмены ×2, grace без `asyncio.timeout`; в комментарии юнита — другая секунда части (lifespan drain, uvicorn), выпавшая часть, «worst case 38 s», запас 7 с, нет reaper, нет «safety cap» | `test_service_stops_by_sigterm_and_kills_only_after_the_whole_stop` |
| нет `postgresql.service` в `After=` (у каждого из трёх юнитов), `Before=` вместо `After=`, `Requires=`, `Wants=`, `BindsTo=`, `PartOf=`, `Requisite=` на него, `postgresql@16-main.service` вместо общего имени | `test_units_start_after_a_local_postgresql_and_stop_before_it` |
| `User=root`, `EnvironmentFile=-`, нет `ProtectSystem`, `ProtectHome=read-only`, `ReadWritePaths`, директива дважды | `test_services_share_user_env_file_and_hardening` |
| reap `Type=simple`, reap сохраняет CA; purge с `[Install]`, `Restart`, без `TimeoutStartSec` | `test_maintenance_units_need_neither_web_build_nor_target_ca` |
| reap 10 мин, reap запускает purge | `test_reap_unit_is_one_pass_shorter_than_its_period` |
| purge `--dry-run`, 10 пакетов; `cli.py`: default 50 | `test_purge_unit_spells_out_the_batch_bounds_and_deletes` |
| таймеры: 15 мин, weekly, без `Persistent`, `multi-user.target`, `Unit=`, CRLF | `test_timers_run_reap_every_5_minutes_…` |
| `uvicorn.Config(proxy_headers=False)` | `test_uvicorn_trusts_forwarded_headers_from_loopback_only` |
| лишний top-level блок, третий server, редирект на `$host`, :80 проксирует, другой сертификат, TLSv1.1, `server_tokens on`, `listen 443` без `ssl`, разные `server_name` | `test_nginx_is_an_http_include_with_a_redirect_and_a_tls_server` |
| зона по XFF, 30r/m, 1r/s, burst 3, без `nodelay`, чужая зона, 503 или без `limit_req_status`, лимит на всех путях, префиксный location; lockout после 8, другой путь login | `test_login_is_limited_per_client_address_with_429` |
| `escape=default`, `$request_uri`, `$args`, user agent, `Set-Cookie`, битый JSON, `combined`, `error_log error`, нет `access_log` на :80 | `test_access_log_names_the_path_never_the_query` |
| порт 8001, HTTP/1.0, `proxy_buffering on`, `gzip on`, 150 с, тело 512k, буфер 16k; бюджет 200 с, потолок 200 с, `cancel_safe` 60 с, settle 40 с, cap 4 МиБ | `test_tls_server_proxies_streams_longer_than_the_longest_run` |
| psycopg 3.3.6 в `pyproject.toml` | `test_the_cancel_wait_is_the_one_of_the_pinned_psycopg` |
| `$proxy_add_x_forwarded_for`, XFP литералом, `X-Real-IP` проходит, `Host $host`, заголовок в location | `test_forwarded_headers_come_from_nginx_never_from_the_client` |
| `root`, `try_files`, `add_header` HSTS, HSTS в комментарии, `proxy_ignore_client_abort on` | `test_nginx_serves_no_file_and_adds_no_header` |
| action по тегу, `contents: write`, без cancel, `.md` на push, без timeout, `ubuntu-latest`, весь `tests/`, `\|\| true`, без `shell: bash`, `nginx -T`, verify без `--recursive-errors=no`, ключ в `/tmp` | `test_workflow_runs_the_checks_on_ubuntu_with_pinned_actions` |

Две мутации сначала выжили. CRLF в env: `read_text` переводит CRLF в LF, и
проверка `"\r"` ничего не видела — тест читает байты. `nginx -T`: «nginx -t»
есть в имени шага — тест сверяет только строки `run`.

Доработка B: мутации `cli.py`, по одной на прогон
`test_cli_revisions_export_all_s14a3b.py` с `-x` (локальный PostgreSQL 16),
файл каждый раз восстановлен, хэш сверен; R0 — `cli.py` из `43335fc`.

| мутация | её убивает |
|---|---|
| R0: команды нет | все 18 тестов |
| E1 проверки slug нет; E2 `re.match` вместо `fullmatch` | `test_export_all_refuses_a_slug_that_is_not_one_file_name` |
| E3 пустой `--output-dir` (рабочий каталог); E4 файл вместо каталога (`exists`) | `test_export_all_needs_an_existing_directory` |
| E5 проверки длины нет; E6 граница 1025 | `test_export_all_refuses_a_path_git_export_cannot_hold` |
| E7 пропуск без проверки файла; E8 пропуск без сверки пути; E15 upsert `DO NOTHING` | `test_export_all_exports_new_missing_and_moved_revisions_only` |
| E9 пропуска нет; E10 пропуск засчитан выгрузкой; E12 плоская раскладка `DIR/<slug>-<id>.json`; E13 обратный порядок; E14 запись мимо `_write_revision_file`; E16 нет записи `git_export`; E17 вывод — `dict` Python; E18 каталог slug не создаётся; E19 `mkdir` без `exist_ok` | `test_export_all_writes_each_sealed_revision_and_then_skips_it` |
| E11 нет commit после файла | `test_export_all_keeps_the_files_it_recorded_before_a_failure` |
| E20 `--output-dir` необязателен | `test_export_all_argument_errors_are_one_line` |
| E21 нет `_require_text` | `test_export_all_output_dir_outside_text_rule_is_refused` |

Первый прогон мутаций B недействителен: в первом тесте список вызовов
записи перекрывала переменная цикла, тест падал и на чистом коде и «убивал»
все мутации сам. Список переименован; скрипт теперь сначала гоняет чистый
код и без зелёного baseline мутации не запускает.

## Прогоны

- Windows, системный Python 3.13.7, pytest 9.1.1. RED (тест до `deploy/` и
  workflow): 24 failed и 2 passed за 5,58 с — прошли два теста исходников API
  (`uvicorn.Config`, пин psycopg). GREEN: 26 passed за 1,11 с; после правок
  по мутациям и теста `.gitattributes` — 27 passed за 1,58 с.
- Мутации: 130, все убиты, 158 с. Первый вариант скрипта — подпроцесс pytest
  на мутацию — под нагрузкой машины (`python -c pass` 5,9 с, `import pytest`
  24 с) прошёл 28 мутаций за 32 мин, прогон S9 превысил 300 с; скрипт
  переведён в один процесс.
- `tests/test_specs_coverage.py` — 13 passed за 1,41 с.
- `python tools/secret_scan.py --allowlist docs/security/s12-secrets/allowlist.json`
  — PASS, files=554, allowlisted=8. Без `--allowlist` — FAIL findings=8 и на
  базе: это восемь проверенных строк allowlist в старых файлах.
- `ci_local.py --repo <worktree> --list`: `deploy-check/examples` — 8 шагов,
  runner native; ruff 0.15.22 format и check — чисто.
- Доработка A (2026-10-29, Windows, те же Python и pytest): новые тесты на
  юнитах `1c09bc0` — RED, 4 failed и 26 passed за 3,48 с (`45 == 44 + 16`;
  `postgresql.service` нет в `After=` трёх юнитов); после правки юнитов —
  30 passed за 1,39 с. Мутации A — 30 (S8 и S9 переписаны под 60 с, O1–O10,
  B1–B11, C1–C7), все убиты, 104 с.
- Доработка B (Windows, `api/.venv` по `uv.lock`, локальный PostgreSQL
  16.15): `uv run --directory api --frozen pytest -q
  tests/test_cli_revisions_export_all_s14a3b.py` на `cli.py` из `43335fc` —
  RED, 18 failed за 9,08 с; с командой — 18 passed за 11,33 с. Мутации B —
  22 (R0, E1–E21), все убиты, 1180 с: машину делят другие сессии, один
  прогон файла шёл от 7 до 289 с (таймингов в тестах нет). Итог вместе с
  одиночным экспортом (`tests/test_cli_revision_git_s4b.py`, общий upsert) —
  20 passed за 27,64 с.

## Открыто

- Прогон `deploy-check`: `ci_local.py --repo D:/SQLplus --runner linux`.
  Только он подтверждает `nginx -t` nginx 1.24 из Ubuntu 24.04 на примере и
  `systemd-analyze verify` systemd 255 без предупреждений по пяти юнитам.
- Только реальный хост (M-INSTALL, S14a5): старт под hardening — вход
  (argon2), run к цели по TLS, экспорт; `systemctl stop` при активном run за
  ≤ 35 с, если отмена укладывается (предел юнита — 60 с); `systemctl
  poweroff` с локальным кластером: терминальные статусы runs записаны, в
  журнале `sqlplus` остановлен раньше `postgresql@16-main`; проходы reap и
  purge; седьмой быстрый вход — 429, строка access log
  без query; `SQLPLUS_TARGET_SSLROOTCERT=system` с OpenSSL из
  `psycopg[binary]` на хранилище Ubuntu; HSTS в браузере по TLS;
  `systemd-run -p EnvironmentFile=` для CLI.
- `docs/DEPLOY.md` (S14a4) по раскладке: Python 3.13 вне `/home` и `/root`;
  `useradd --system --user-group --no-create-home --home-dir /nonexistent
  --shell /usr/sbin/nologin sqlplus`; права `/etc/sqlplus`; ключ и его копия
  вне хоста; `assist` через socket и peer (роль `sqlplus`) или удалённо с
  `sslmode=verify-full` и `PGPASSFILE`; `alembic upgrade head` из
  `/opt/sqlplus/api` под `sqlplus` тем же `systemd-run`; `daemon-reload` и
  `enable --now` сервиса и двух таймеров; удалить `sites-enabled/default`;
  сертификат и ключ (0600 root) по путям примера; одно имя в `server_name` и
  `SQLPLUS_PUBLIC_ORIGIN`; рестарт после пересборки web и `uv sync`;
  `secrets rotate` при остановленном сервисе.
- Там же ограничения примера: за балансировщиком — `set_real_ip_from` и
  `real_ip_header`, иначе лимит ляжет на адрес балансировщика; офис за NAT
  делит 10 входов в минуту; IPv6 — после ключа зоны по /64; адрес клиента в
  access log живёт по logrotate пакета nginx (Ubuntu — 14 дней); ответы
  самого nginx (429, 502, 504) — без профиля заголовков API; кластер,
  запущенный мимо `postgresql.service` (`systemctl enable
  postgresql@16-main` при выключенном агрегаторе), — drop-in
  `After=postgresql@16-main.service` для каждого юнита `sqlplus`.
- `MemoryDenyWriteExecute=`, `ProcSubset=pid`, HTTP/2 — после реального
  прогона входа, потоков и отмены под ними.
- export-all рядом с одиночным `revisions export` в другой путь: одиночный
  перенаправляет `git_export.path`, следующий export-all выгрузит ревизию
  снова (те же байты) и вернёт путь. Для `docs/DEPLOY.md`: каталог выгрузки
  ведёт один export-all.
- slug из имён, зарезервированных Windows (`CON`, `NUL`, …), `SLUG_REGEX`
  пропускает; на Linux это обычные каталоги, export-all на Windows с ними не
  проверялся.
- Полный набор API-тестов с командой — на iMac (оркестратор).
- Находки выше — оркестратору: запись `session.ip`/`user_agent` или правка
  ARCHITECTURE.md; текст UI для 429.
