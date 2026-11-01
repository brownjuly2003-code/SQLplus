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
- [x] `tests/test_s14a_deploy.py` — 42 теста на системном Python; числа и
  имена сверяются с исходниками API через `ast`, без `import sqlplus`.
- [x] `.gitattributes`: `/deploy/** text eol=lf`.
- [x] Ревью Codex `1c09bc0`: `After=postgresql.service` у трёх юнитов
  (только порядок); вся остановка `sqlplus serve` — 44 с по частям из
  исходников, `TimeoutStopSec=60` с запасом 16 с.
- [x] `sqlplus revisions export-all --output-dir DIR` (B): все sealed ревизии
  в `DIR/<slug>/<revision id>.json` путём `revisions export`, повторный запуск
  выгружает 0; 18 тестов в `api/tests/test_cli_revisions_export_all_s14a3b.py`;
  `docs/API.md`, `api/README.md`, `docs/specs/operations.md`.
- [x] `sqlplus-revisions.{service,timer}` (C): раз в сутки export-all в
  `/var/lib/sqlplus/revisions` и commit в локальный Git-репозиторий, только
  если что-то изменилось, без push. `sqlplus-backup.{service,timer}`: раз в
  сутки `pg_dump --format=custom` в `/var/lib/sqlplus/backups`, хранятся 14
  последних дампов. Тест гоняет шаги git и sh юнитов на машине теста.
- [x] `.github/workflows/deploy-check.yml`: тот же тест, `nginx -t` с
  одноразовым сертификатом, `systemd-analyze verify` юнитов; `git` и
  `postgresql-client` ставятся до тестов.
- [x] Docs: `api/README.md` (HSTS по `SQLPLUS_PUBLIC_ORIGIN`),
  `docs/SECURITY.md` §5.1 (пример обязательного control),
  `docs/specs/operations.md` (требование и два сценария).
- [ ] Мутации доработки C (58: юнит revisions, юнит backup, их таймеры,
  workflow) — не прогнаны: сессия оркестратора закрылась раньше (см.
  «Прогоны»).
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
| юниты | `/etc/systemd/system/`: `sqlplus.service`, `sqlplus-reap.{service,timer}`, `sqlplus-purge.{service,timer}`, `sqlplus-revisions.{service,timer}`, `sqlplus-backup.{service,timer}` |
| пакеты сервера | `git`; `postgresql-client` (`/usr/bin/pg_dump`), major не ниже сервера `assist` |
| ревизии в Git | `/var/lib/sqlplus/revisions` (`StateDirectory=`, 0700 `sqlplus`; `/var/lib/sqlplus` — root 0755): локальный репозиторий, ветка `main`, `<slug>/<revision id>.json` |
| дампы `assist` | `/var/lib/sqlplus/backups/assist-<UTC>Z.dump`, 0600 `sqlplus`, 14 последних (`StateDirectory=`, 0700) |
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

### Таймеры revisions и backup

- Как maintenance: `Type=oneshot`, тот же пользователь, env-файл и
  hardening, `After=network-online.target postgresql.service` только
  порядком, `TimeoutStartSec=1h`, без `[Install]` и `Restart`; таймеры
  `OnCalendar=daily`, `Persistent=true`. Несколько `ExecStart=` у oneshot
  идут по очереди, первый сбой останавливает юнит.
- Каждый пишет только в свой `StateDirectory=` (`sqlplus/revisions`,
  `sqlplus/backups`) и в нём работает (`WorkingDirectory=`): systemd создаёт
  каталог до старта для `sqlplus` с `StateDirectoryMode=0700` и открывает
  его на запись под `ProtectSystem=strict`; `/var/lib/sqlplus` — root 0755.
  Тест hardening пускает `StateDirectory` только этим двум юнитам.
- `UnsetEnvironment=`: у revisions — всё, кроме обязательных
  `SQLPLUS_DATABASE_URL` и `SQLPLUS_SECRET_KEY` (CLI проверяет их при старте)
  и `SQLPLUS_READY_TIMEOUT_S` (connect timeout `_connect`); у backup — всё,
  кроме URL: ключа в окружении `pg_dump` нет. Семейство
  `SQLPLUS_TARGET_PASSWORD_<NAME>` по имени не снять — оно остаётся в
  окружении git и `pg_dump`, которые его не читают.
- revisions, четыре шага: `git -c init.defaultBranch=main init --quiet`
  (повтор не трогает существующий репозиторий); `sqlplus revisions export-all
  --output-dir /var/lib/sqlplus/revisions`; `git add --all -- .
  ":(exclude)*/.*.tmp"` — временный файл оборванной записи
  (`.<имя>.<random>.tmp` из `mkstemp` в `_write_revision_file`, шаблон тест
  берёт из `cli.py`) в индекс не попадает; `sh -c 'git diff --cached --quiet
  || git … commit'` — commit только при изменениях, пустых нет.
- Автор — `-c user.name=SQLplus -c user.email=sqlplus@localhost` в самой
  команде: home у `sqlplus` — `/nonexistent`. `GIT_CONFIG_NOSYSTEM=1` и
  `GIT_CONFIG_GLOBAL=/dev/null`: системный и пользовательский config git
  (хуки, подпись, `core.*`) не действуют. safe.directory не нужен:
  репозиторий принадлежит `sqlplus`, git работает от него же. root получит
  «dubious ownership» — смотреть репозиторий как `sudo -u sqlplus git -C
  /var/lib/sqlplus/revisions log`.
- `-c gc.autoDetach=false`: commit запускает авто-gc, отсоединённый
  процесс systemd убил бы с концом oneshot; так gc идёт внутри юнита.
- Push, remote и credentials — оператора: тест запрещает `push`, `fetch`,
  `pull`, `remote`, `clone`, `submodule` в командах юнита.
- backup: `pg_dump --no-password --format=custom --file=.assist.dump.partial
  --dbname=${SQLPLUS_DATABASE_URL}`. `${…}` в скобках systemd подставляет
  одним аргументом при любом содержимом, `$NAME` без скобок делит по
  пробелам — тест его запрещает. `--no-password` — отказ вместо ожидания
  пароля. Пароля в URL нет (peer или `PGPASSFILE`, как в env-примере):
  командную строку видит любой пользователь хоста. custom — сжатый формат
  для `pg_restore` с выбором объектов и `--jobs`.
- Имя получает только полный дамп: `mv -- .assist.dump.partial
  "assist-$(date -u +%Y%m%dT%H%M%SZ).dump"` (в юните `$$` и `%%` —
  экранирование systemd). Оборванный дамп остаётся `.partial`, следующая
  ночь его перезапишет. 0600 — от `UMask=0077`.
- Хранятся 14 последних по имени: `set -- assist-*Z.dump; while [ "$#" -gt
  14 ]; do rm -- "$1"; shift; done` — glob отсортирован, UTC-имена идут по
  времени. Не по возрасту: остановившийся backup не удалит последний
  хороший дамп. Файлы под другим именем (ручной дамп, `.partial`) ротация не
  трогает. Тест выполняет переименование и ротацию в `sh` этой машины с
  TZ на 14 ч впереди UTC.
- RPO 24 ч (`plan.md` S14b) — при ежедневном успехе; копия дампов вне хоста
  и ключ отдельно от них — оператор (DEPLOY.md).
- `git` и `postgresql-client` — пакеты сервера: `systemd-analyze verify`
  ищет `/usr/bin/git`, `/usr/bin/pg_dump` и `/bin/sh` на диске, поэтому
  `deploy-check.yml` ставит их до тестов. Тест сверяет набор запускаемых
  юнитами бинарников с этим списком; шаги с git и sh вне CI без этих
  инструментов пропускаются, в CI (`CI` задан) — падают.

### Таймеры alerts и metrics, уведомитель (S14b1)

- `sqlplus-alerts` (каждые 5 минут) и `sqlplus-metrics` (каждые 15 минут)
  устроены как reap: тот же пользователь, env-файл, `UnsetEnvironment=` и
  hardening, порядок после `postgresql.service`. Таймеры без
  `Persistent=`: пропущенный проход не догоняется.
- `OnFailure=sqlplus-notify@%n.service` у всех юнитов таймеров. Пример
  уведомителя `sqlplus-notify@.service` работает от root без env-файла и
  пишет статус упавшего юнита в журнал с тегом `sqlplus-alert`.
- Решения, тесты и мутации — `s14b-ops.md`, раздел «Юниты».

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
  шаг падает с подсказкой, а не проходит пустым), установка `nginx`,
  `openssl`, `systemd`, `git`, `postgresql-client` без запуска сервисов
  (`policy-rc.d` → 101) — раньше теста, он гоняет шаги git и sh юнитов;
  тест, `nginx -t` с одноразовым EC-сертификатом на путях примера,
  `systemd-analyze verify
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

Доработка C: 58 мутаций (R1–R28 юнит revisions, K1–K22 юнит backup, T1–T5
таймеры, X1–X3 workflow) прогнал оркестратор 2026-11-01 на main после
cherry-pick (`589637c`), по одной на прогон `test_s14a_deploy.py`, файл
каждый раз восстановлен, хэши сверены; все убиты.

| мутация | её убивает |
|---|---|
| R1 нет `postgresql.service` в `After=`, R2 `Wants=` на него; K1, K2 — то же у backup (`Requires=`) | `test_units_start_after_a_local_postgresql_and_stop_before_it` |
| R3 web root не снят, R4 снят ключ, R5 снят connect timeout, R22 `Type=simple`, R23 `[Install]`, R24 `Restart=on-failure`, R25 и K21 без `TimeoutStartSec`; K3 ключ не снят, K4 снят URL базы | `test_revisions_and_backup_units_unset_what_they_do_not_use` |
| R6 `StateDirectoryMode=0750`, R7 `StateDirectory=sqlplus`, R8 `ReadWritePaths`, R9 `WorkingDirectory` выше, R26 `User=root`; K17 0755, K18 `UMask=0027`, K19 backup в каталоге ревизий | `test_services_share_user_env_file_and_hardening` |
| R10 export-all в другой каталог, R11 `--output`, R17 gc в фоне, R18 системный git config, R27 нет шага export; R12, R13, R14, R15, R16, R20 — и следующий тест | `test_revisions_unit_exports_into_its_repository_and_never_pushes` |
| R12 commit и push, R13 временные файлы не исключены, R14 другой шаблон исключения, R15 commit без проверки изменений, R16 commit только без изменений, R19 другой автор, R20 `init` без имени ветки, R28 другое сообщение | `test_revisions_unit_commits_each_change_once_and_no_temporary_file` |
| R21 git из `/usr/local`, K20 `pg_dump` одного major, K22 ротация через `/usr/bin/sh`; K6, K9, K13 — и тесты backup | `test_units_start_sqlplus_and_the_installed_tools_only` |
| K5 plain format, K7 без `--no-password`, K8 дамп сразу в итоговое имя, K11 хранить 13, K12 хранить 15, K16 ротация до переименования; K6 URL без скобок, K9 одиночный `%` в формате даты, K13 удаление по возрасту | `test_backup_unit_dumps_assist_in_custom_format_into_its_directory` |
| K10 местное время в имени, K14 ротация считает любой `assist-*.dump`, K15 переименованный дамп вне ротации; K6, K8, K9, K11–K13, K16 | `test_backup_unit_names_a_complete_dump_by_utc_time_and_keeps_the_newest_14` |
| T1 revisions weekly, T2 backup без догона, T3 таймер backup запускает export, T4 `multi-user.target`, T5 backup в 03:00 | `test_timers_export_revisions_and_dump_assist_daily_with_catch_up` |
| X1 apt без git, X2 apt без postgresql-client, X3 тесты до установки пакетов | `test_workflow_runs_the_checks_on_ubuntu_with_pinned_actions` |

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
- Доработка C (Windows, те же Python и pytest; git и sh — Git for Windows):
  новые тесты на юнитах и workflow `370da0c` — RED, 15 failed и 27 passed за
  6,39 с; с двумя таймерами — 42 passed за 3,79 с. Прогон мутаций (216: 158
  прежних, 58 новых) остановлен в конце сессии на N40, через 32 мин: в
  выводе 80 прежних (S11–S32, A1–A18, N1–N40), все убиты своими тестами;
  с N21 в процессе прогона падали и
  два теста с подпроцессами git и sh (машину грузили другие сессии; причина
  не выяснена, после остановки оба зелёные). Итог после остановки:
  `python -m pytest -q tests/test_s14a_deploy.py tests/test_specs_coverage.py
  tests/test_api_index.py` — 59 passed за 63,52 с (та же нагрузка); ruff
  0.15.22 format и check — чисто; secret scan `--allowlist` — PASS,
  files=561, allowlisted=9 (девятая — sentinel URL теста export-all, то же
  значение, что уже в allowlist); `ci_local.py --list` — `deploy-check/examples`
  8 шагов, установка пакетов до тестов.
- Интеграция в main (оркестратор, 2026-11-01): три коммита — cherry-pick без
  конфликтов (`6647851`, `a6ae661`, `589637c`). Windows, системный Python
  3.13.7: `tests/test_s14a_deploy.py`, `tests/test_api_index.py`,
  `tests/test_specs_coverage.py` — 59 passed за 1,93 с; `api/.venv`, служба
  PostgreSQL 16: `test_cli_revisions_export_all_s14a3b.py` и
  `test_cli_revision_git_s4b.py` — 20 passed за 61,55 с. Мутации C — 58,
  все убиты, 970 с (baseline 42 passed за 49 с: машину делили другие
  сессии). Харнесс первого прохода (`s14a3b_scratch/mutate.py`) не
  сохранился; для прогона C написан заменитель с теми же путями и одним
  подпроцессом pytest на мутацию — прежние 158 мутаций он не содержит, они
  убиты раньше (таблицы выше).

## Открыто

- Прогон `deploy-check`: `ci_local.py --repo D:/SQLplus --runner linux`.
  Только он подтверждает `nginx -t` nginx 1.24 из Ubuntu 24.04 на примере и
  `systemd-analyze verify` systemd 255 без предупреждений по девяти файлам
  юнитов (с `/usr/bin/git` и `/usr/bin/pg_dump` из пакетов Ubuntu), а шаги
  git и sh юнитов — с git 2.43 и dash.
- Только реальный хост (M-INSTALL, S14a5): старт под hardening — вход
  (argon2), run к цели по TLS, экспорт; `systemctl stop` при активном run за
  ≤ 35 с, если отмена укладывается (предел юнита — 60 с); `systemctl
  poweroff` с локальным кластером: терминальные статусы runs записаны, в
  журнале `sqlplus` остановлен раньше `postgresql@16-main`; проходы reap и
  purge; седьмой быстрый вход — 429, строка access log
  без query; `SQLPLUS_TARGET_SSLROOTCERT=system` с OpenSSL из
  `psycopg[binary]` на хранилище Ubuntu; HSTS в браузере по TLS;
  `systemd-run -p EnvironmentFile=` для CLI; первые запуски revisions и
  backup — `StateDirectory`, `git init` и commit под hardening, `pg_dump` от
  `sqlplus` через socket и peer, `pg_restore --list` дампа; какой `pg_dump`
  выберет `/usr/bin/pg_dump` (pg_wrapper) для удалённого `assist` 17 или 18.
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
- Там же о revisions и backup: пакеты `git` и `postgresql-client` (major
  `pg_dump` не ниже сервера `assist`; для 17 и 18 — клиент из PGDG);
  `enable --now` ещё двух таймеров; репозиторий ревизий смотреть и пушить
  как `sudo -u sqlplus git -C /var/lib/sqlplus/revisions …`, remote и его
  credentials — оператора, юнит не пушит; дампы
  `/var/lib/sqlplus/backups/assist-<UTC>Z.dump` копировать вне хоста, ключ
  хранить отдельно от них; восстановление — `pg_restore` в пустую базу;
  ручной дамп в этот каталог — не под именем `assist-*Z.dump`, иначе он
  войдёт в 14; URL `assist` без пароля; большой `assist` — drop-in с
  `TimeoutStartSec=` больше часа.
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
- reap и purge снимают только `SQLPLUS_WEB_ROOT` и
  `SQLPLUS_TARGET_SSLROOTCERT`, revisions — ещё origin и версию ключа;
  выровнять maintenance — отдельное решение, в доработку не входило.
- export-all ничего не расшифровывает, но `load_settings` требует
  `SQLPLUS_SECRET_KEY` у любой команды CLI, поэтому ключ остаётся в
  окружении revisions. Убрать его — правка `load_settings` под команды без
  секретов.
- Находки выше — оркестратору: запись `session.ip`/`user_agent` или правка
  ARCHITECTURE.md; текст UI для 429.
