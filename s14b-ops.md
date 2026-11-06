# S14b1 — метрики запусков, алерты и runbooks

Срез 2026-10-28 поверх `6a8e14d`, без MyFlow. Контракт —
`docs/ARCHITECTURE.md` §10 и `plan.md` S14b. Нужны метрики запусков по
`status`, `error_class` и подключению. Алерты: доля `timeout` больше 10 % за
15 минут, очередь дольше `queue_timeout`, недоступная `assist`. Runbooks —
в `docs/OPS.md`. До среза ни метрик, ни алертов не было. В журнале процесса
api были только события `http.access` и смены состояния ready.

- [x] `sqlplus maintenance metrics [--window-minutes N]` — счётчики runs
  одного snapshot, строки canonical JSON.
- [x] `sqlplus maintenance alerts [--api-url ORIGIN]` — три алерта §10, по
  строке на алерт, exit 1, если хотя бы один не `ok`.
- [x] `/health/ready` сверен с тестами (`test_health_ready.py`,
  `test_ready_probe.py`): он проверяет пул `assist` и revision. Новый тест
  подтверждает, что исчерпанный пул даёт 503. Продукт не менялся.
- [x] `api/tests/test_ops_s14b.py` — 56 тестов, считая параметры.
- [x] Docs: `docs/OPS.md` (новый), `docs/API.md` «Maintenance CLI»,
  `docs/specs/operations.md`, строка `docs/OPS.md` в таблице `README.md`.
- [x] Доработка по ревью Codex (2026-11-01): семь находок и переход на
  летнее время в окнах и cutoff reaper (раздел «Доработка по ревью»).
- [ ] Юниты `sqlplus-alerts.*`, `sqlplus-metrics.*` и уведомитель —
  оркестратор, в `deploy/systemd/` (раздел «Юниты»).
- [x] Репетиция RPO 24 ч / RTO 2 ч с замером — S14a5 (2026-10-29), ручное
  воспроизведение каждого алерта — iMac 2026-11-06 (раздел «Прогоны»).

## Решение

- **Вне процесса api.** Алерты считает CLI, который запускает таймер.
  Сигнал — exit status, уведомитель оператора подключается через
  `OnFailure=`. Поэтому `assist_unavailable` срабатывает и при лежащем api.
- **Без admin endpoint.** Он работал бы в процессе api и молчал бы как раз
  тогда, когда api лежит. Кроме того, ACL, OpenAPI и `API.md` получили бы
  новую поверхность ради данных, которые CLI и так читает из `assist`.
- **Без новых зависимостей.** Используются http.client, psycopg и
  `sqlplus.jcs`; `prometheus_client` не нужен.
- **Отказ очереди — строка `run`.** Путь в коде: `create_run_async` →
  `open_run_stream` → `finish_run_async` с `failed/queue_timeout`. Тест S13
  `test_two_slots_run_two_queue_two_and_time_out_the_fifth` видит эту строку
  через настоящий `sqlplus serve` и `GET /runs/{trace_id}`. Менять журнал не
  пришлось.
- **Отказы без run.** Ни один из них в алерт не входит, это записано в
  `OPS.md`:
  - отказ очереди у admin test, grant audit и describe подключения —
    только HTTP 503;
  - 503 при drain;
  - 503 при недоступной `assist`.
- **Окно метрик.** Время — по часам `assist` (`clock_timestamp()`), в UTC.
  Окно полуоткрыто по `finished_at`, длина 1..1440 минут.
- **Один snapshot.** Все строки метрик читает одна transaction REPEATABLE
  READ READ ONLY, поэтому итоги строки `window` — суммы групп.
- **Группы и порядок.** Группы — по `connection_id`, `kind`, `status` и
  `error_class`. Сортировка `COLLATE "C"` даёт один порядок на любом
  кластере. Ids выводятся строками, как в API.
- **`overdue` по cutoff reaper.** Grace reaper стал константой
  `REAPER_GRACE` в `runs.py`, и `reap_runs` берёт её же. Поэтому `overdue` —
  ровно то, что прервёт следующий `reap`.
- **`assist_unavailable` из двух проверок.**
  - Ответ api на `GET /health/ready`. http.client не берёт proxy из
    окружения и не идёт по redirect. `ok` — только HTTP 200 с телом ready
    не больше 4096 bytes, полученный целиком в один срок.
  - Собственная проверка CLI. Её `connect_timeout` и `statement_timeout`
    равны timeout готовности; revision классифицирует `classify_revisions`
    из `db.py`, тот же, что у `probe_ready`. Чтение журнала `run` тоже
    входит в проверку: `checks.journal`.
- **Сигнатура исчерпанного пула.** `api=not_ready` при `assist=ok` и
  `migrations=ok` значит, что пул `assist` процесса api исчерпан или сломан.
  По этой паре `OPS.md` ведёт в runbook «Пул исчерпан».
- **`unknown` вне head.** Run-алерты считаются, только если `assist` на
  head; иначе они `unknown`, потому что схема вне head может не совпасть с
  запросом.
- **Порог `queue_timeout` — `count > 0` за 15 минут.** §10 говорит «очередь
  > `queue_timeout`», а каждый такой run ждал дольше.
- **Порог `timeout_share`.** Считается целыми числами:
  `timeouts × 100 > runs × 10`, так что ровно 10 % не срабатывает.
  Знаменатель — все terminal runs окна. `aborted/deadline_reaper` — не
  timeout. Пустое окно — `ok`.
- **Стоимость запросов.** Окно читается по range Index Cond на
  `run_retention_idx`, running — по индексу на `status = 'running'`; EXPLAIN
  ниже. Пределы времени — в разделе «Доработка по ревью», п. 2.
- **Период таймера.** Таймер раз в 5 минут при окне в 15, так что событие
  видно примерно в трёх запусках подряд. Дедупликация уведомлений — дело
  уведомителя.

## Доработка по ревью (2026-11-01)

Ревью Codex 2026-10-28: 1 high, 5 medium, 1 low. Исправлены все семь.
Где менялось поведение, тесты написаны до кода (RED в «Прогонах»), на
каждое новое правило — мутация.

1. **(high) Sessions отзываются до открытия api.** В `OPS.md` восстановление
   из dump расписано пятью шагами. Вход закрыт в nginx: `allow <адрес>;` и
   `deny all;` в блоке 443, `nginx -t` и reload; api и так слушает только
   `127.0.0.1`. Затем restore и `upgrade head`, `sessions revoke-all` до
   старта, старт и повтор деактиваций, отзыва прав и сбросов паролей. Вход
   открывается последним. При компрометации ключа `revoke-all` выполняется
   до `systemctl start`. Пока вход закрыт, ищутся пароли, сменённые за время
   утечки (`app_user.password_changed_at`). Условие этого шага осталось
   прежним: одним ключом ссылку сброса не подделать. MAC связывает
   `password_changed_at`, хэш пароля и `reset_epoch`, а их в ссылке нет,
   так что нужна ещё и копия `assist`. Шаг 6 `DEPLOY.md` §7.3 ссылается на
   этот порядок.
2. **(medium) Пределы времени `metrics`.** Первый запрос snapshot-transaction
   задаёт `set_config('lock_timeout', <timeout готовности>, true)` и
   `set_config('statement_timeout', '30000', true)`, то есть SET LOCAL на
   одну transaction. Блокировку `run` команда ждёт не дольше timeout
   готовности, как и проверка revision. Каждый запрос идёт не дольше 30 с.
   Вместе с connect это не больше 93 с, в пределах `TimeoutStartSec=120`
   юнита. `LockNotAvailable` и `QueryCanceled` дают одну строку
   `maintenance metrics: the run journal read timed out`, пустой stdout и
   exit 1. Журнальные запросы `alerts` ограничивает `statement_timeout`
   сессии из `probe_assist`, равный timeout готовности: в PostgreSQL он
   включает и ожидание блокировок. Отдельный `lock_timeout` там тест от него
   не отличит, поэтому его нет.
3. **(medium) Один срок пробы api.** `probe_api` работает в потоке-демоне,
   главный поток ждёт его через `join(timeout)`. Когда срок вышел,
   `_Deadline.expire()` делает `shutdown(SHUT_RDWR)` всем сокетам пробы.
   Это не `close`, поэтому номер дескриптора не уйдёт другому сокету, пока
   worker ещё работает. Сокет регистрируется до `connect`, TLS-сокет — до
   handshake (`do_handshake_on_connect=False`): после `wrap_socket` у
   исходного сокета дескриптора уже нет. В тесте сервер отдаёт по байту
   каждые 0,1 с при socket timeout 1 с: в заголовках, в теле, в TLS
   handshake и в заголовках после handshake.
4. **(medium) Настройки maintenance: одно правило для четырёх команд.**
   `config.load_database_settings()` проверяет и отдаёт только
   `SQLPLUS_DATABASE_URL` и `SQLPLUS_READY_TIMEOUT_S`, теми же функциями,
   что и `load_settings()`. Изменение локальное: новая модель и функция,
   `_connect` принимает обе модели. Ручным командам `OPS.md` ничего снимать
   не нужно. `UnsetEnvironment=` юнитов остаётся защитой от будущей
   регрессии, и в юниты алертов и метрик добавлен тот же список. `admin`,
   `sessions`, `secrets` и `revisions` по-прежнему загружают все настройки.
5. **(medium) Сбой чтения журнала.** Появился check `journal`. `ok` —
   журнал прочитан. `unavailable` — `_alert_window` вернул `None` (timeout,
   блокировка, ошибка driver). `unknown` — чтение не начиналось, потому что
   `assist` или `migrations` не `ok`. `assist_unavailable` горит, если хотя
   бы один check не `ok`. Так `OPS.md` («тогда `assist_unavailable` —
   `firing`») и код снова совпадают. Значения — закрытый enum без текста
   ошибки.
6. **(medium) Ротация.** По `OPS.md` после любой ошибки сначала смотрят
   версии envelopes запросами «Диагностики». Версии прежние — ротация
   откатилась: env не трогают и повторяют. Версии `<N>` — это
   `committed, but the control decrypt with the new key failed` или обрыв
   на commit. Тогда новый ключ сохраняют, env-файл приводят к базе до
   старта api и проверяют подключения. Код не менялся.
7. **(low) Secret scan.**
   `cd /opt/sqlplus && sudo api/.venv/bin/python tools/secret_scan.py --allowlist docs/security/s12-secrets/allowlist.json`.
   Без allowlist скан красный на тестовых sentinels.

Ответы на вопросы среза (раздел «Решения владельца» ниже) применены.
Четвёртого алерта нет, `target_unavailable` записан в `V2_GAPS.md`, а
runbook «Цель недоступна» показывает, как отказ `connection` виден в
`metrics`. `1 из 1 timeout → firing` и `queue_timeout count > 0` остаются
контрактом. В `OPS.md` записано поведение уведомлений v1: сообщение на
каждом неудачном запуске, раз в 5 минут, без сообщения о восстановлении.
Уведомления о смене состояния — в `V2_GAPS.md`. Ещё в `OPS.md` добавлены
проверки ночного dump, которых `OnFailure=` не даёт: возраст свежего файла
и `systemctl list-timers`.

**Находка по ходу: переход на летнее время.** Кластер на Windows работает в
`America/New_York`, а 1 ноября 2026 года там переводят часы. Окно 1440
минут оказалось 25-часовым. psycopg возвращает `timestamptz` в TimeZone
сессии, а вычитание `timedelta` из aware-datetime с `ZoneInfo` считает по
стенным часам. В повторённый час после перевода назад окно алертов
растягивалось до 75 минут. В первые 15 минут после перевода вперёд оно было
пустым: `from` позже `to`. Тот же расчёт стоял в cutoff reaper. В первые
5 с после перевода вперёд cutoff уходил на час вперёд, и reaper прерывал
живые runs, которым до deadline оставалось меньше часа. Исправлено через
`.astimezone(timezone.utc)` в `observability.database_now` и в
`execution/runs.py` `reap_runs`. Тесты берут фиксированные моменты обоих
переходов и поддельное соединение. Тест сравнивает с UTC-моментом: по
PEP 495 `==` между зонами для момента в «складке» всегда ложно.

## Юниты

Юниты лежат в `deploy/systemd/` (2026-11-01): `sqlplus-alerts.service` и
`sqlplus-alerts.timer`, `sqlplus-metrics.service` и `sqlplus-metrics.timer`,
`sqlplus-notify@.service`. `OnFailure=sqlplus-notify@%n.service` есть у
всех юнитов таймеров: reap, purge, revisions, backup, alerts и metrics. У
`sqlplus.service` его нет: упавший api ловит таймер алертов. Установка и
проверка уведомителя — `docs/DEPLOY.md` §2.5 и §9.1, пример уведомителя —
`docs/OPS.md` «Алерты». Тесты — блок «alerts, metrics and the notifier» в
`tests/test_s14a_deploy.py`.

Отличия от черновика, который лежал здесь:

- Нет `WorkingDirectory=`. Миграции CLI находит в пакете
  (`script_location = "sqlplus:alembic"`), как у reap и purge.
- `Wants=` и `After=network-online.target postgresql.service`, как у reap:
  с локальным PostgreSQL проход при загрузке ждёт кластер, а при выключении
  хоста останавливается раньше него. Ни один из этих юнитов и уведомитель
  не ссылаются на `sqlplus.service`; тест проверяет все три.
- Hardening — тот же блок, что у `sqlplus.service`.
- `--api-url` не задан. Тест сверяет значение CLI по умолчанию с адресом,
  который `sqlplus.service` передаёт `sqlplus serve`.
- `TimeoutStartSec=` больше самого долгого прохода при timeout готовности
  3 с и меньше периода таймера: у alerts 60 с при 17 с и периоде 5 минут, у
  metrics 120 с при 93 с и периоде 15 минут. Самый долгий проход тест
  считает из констант кода и сверяет с комментарием юнита.
- Уведомитель работает от root без `EnvironmentFile=`. Пользователь
  `sqlplus` не читает журнал системного юнита, а root и без capabilities
  доходит до менеджера по его private socket, без D-Bus. Мастер-ключ в
  окружение уведомителя не попадает. Hardening тот же, только без `User=`.
- Команда уведомителя:
  `systemctl status --full --no-pager --lines=12 -- "%i" 2>&1 | systemd-cat -t sqlplus-alert -p crit`.
  - `%i`, а не `%I`: имя упавшего юнита нужно как есть, а `%I` заменил бы
    `-` на `/`.
  - `--` и кавычки: имя идёт одним аргументом и не читается как ключ.
  - `--full`: строки журнала не обрезаются по ширине и тогда, когда ту же
    команду запускают в терминале.
  - `2>&1`: ошибки systemctl тоже попадают в записи с тегом.
  - Exit 3, который `systemctl status` возвращает для упавшего юнита,
    уведомитель не роняет: код пайпа — у `systemd-cat`.
  - `TimeoutStartSec=1min` останавливает и зависшую почту или webhook.
- У уведомителя нет `OnFailure=` и `[Install]`: упавший уведомитель не
  запускает другой, а сам он стартует только через `OnFailure=`.

## Мутации

`observability.py`, `cli.py` и `runs.py`, по одной мутации. Файл каждый раз
восстанавливался. Прогон `test_ops_s14b.py` на Windows:

| мутация | её убивает |
|---|---|
| `finished_at >=` → `>` | `test_the_window_is_half_open_on_finished_at` |
| `finished_at <` → `<=` | `test_the_window_is_half_open_on_finished_at` |
| в окне нет `status <> 'running'` | `test_metrics_and_alert_queries_use_the_run_indexes` |
| в running нет `status = 'running'` | `test_metrics_count_runs_by_connection_kind_status_and_class` |
| доля: `>` → `>=` | `test_timeout_share_…[1-9-0-ok]` |
| `deadline_reaper` считается timeout | `test_timeout_share_…[1-8-1-ok]` |
| queue срабатывает при `> 1` | `test_queue_alert_fires_on_a_rejection_within_15_minutes` |
| окно алертов 15 → 30 минут | `test_alerts_are_ok_on_a_ready_api_and_a_quiet_journal` |
| ответ api не входит в `assist_unavailable` | `test_assist_alert_fires_when_nothing_listens_or_the_api_hangs` |
| любое тело HTTP 200 — ready | `test_assist_alert_reads_health_ready_of_the_api[live-body]` |
| статус ответа ready не проверяется | `…[ready-body-503]` |
| размер тела ready не проверяется | `…[oversized]`; в пакетном прогоне упёрся в timeout 400 с, отдельный прогон убил за 11 с |
| timeout запроса к api ×10 | `test_assist_alert_fires_when_nothing_listens_or_the_api_hangs` |
| у проверки CLI нет `statement_timeout` | `test_alerts_bound_a_hung_revision_check_by_the_ready_timeout` |
| нет `alembic_version` → `unavailable` | `test_alerts_off_the_migration_head_…[DROP TABLE alembic_version-missing]` |
| run-алерты считаются вне head | `test_alerts_off_the_migration_head_…[DROP TABLE alembic_version-missing]` |
| `overdue` без grace reaper | `test_overdue_running_runs_are_what_the_next_reap_aborts` |
| `connection_id` числом | `test_metrics_count_runs_by_connection_kind_status_and_class` |
| без REPEATABLE READ | сначала выжила; убил добавленный `test_metrics_lines_are_one_snapshot` |
| `match` вместо `fullmatch` для origin | `test_api_url_is_an_http_origin[http://127.0.0.1:8000/]` |
| `MAX_WINDOW_MINUTES` 1440 → 14400 | `test_window_minutes_are_canonical_digits_up_to_1440[1441]` |
| окно не каноническими цифрами | `test_window_minutes_are_canonical_digits_up_to_1440[0]` |
| exit 0 при горящем алерте | `test_queue_alert_fires_on_a_rejection_within_15_minutes` |
| другой `--api-url` по умолчанию | `test_default_api_url_is_where_sqlplus_serve_listens` |

Причина зависания пакетного прогона мутации «размер тела» не найдена;
вероятнее всего, это нагрузка параллельных агентов на хосте.

### Доработка по ревью

Харнесс — `.myflow/orchestrator/s14b1f_mutate.py`. Он делает одну точную
замену (ровно одно вхождение), гоняет выбранные тесты и восстанавливает
байты файла со сверкой SHA-256. Все 18 мутаций убиты, прогон занял 188 с.

| мутация | её убивает |
|---|---|
| S1–S4: `load_settings()` вместо `load_database_settings()` в reap, purge, metrics, alerts | `test_maintenance_commands_read_only_the_database_settings[<команда>]` |
| S5: timeout готовности не проверяется | `test_maintenance_commands_still_check_what_they_read[…-zero-ready-timeout]` |
| S6: DSN не проверяется | `…[…-no-database-url]` |
| T1: без `lock_timeout` | `test_metrics_give_up_on_a_locked_journal_within_the_ready_timeout` |
| T2: без `statement_timeout` | `test_metrics_bound_every_journal_statement` |
| T3: timeout не перехватывается | оба теста выше |
| J1: `journal` не входит в `assist_unavailable` | `test_alerts_fire_on_a_locked_journal_and_name_it` |
| J2: `journal` всегда `ok` | `test_alerts_fire_on_a_locked_journal_and_name_it` |
| P1: `join()` без срока | `test_the_api_probe_cuts_off_a_trickling_peer_at_one_deadline[headers, body]` |
| P2: нет `deadline.expire()` | тот же, `[headers, body]` |
| P3: `socket.create_connection` вместо `_Deadline.connect` | тот же, `[headers, body]` |
| P4: TLS-сокет не регистрируется | тот же, `[tls-headers]` — сначала выжила |
| P5: сокет не регистрируется до `connect` | тот же, `[headers, body]` |
| D1: `database_now` без перевода в UTC | `test_windows_are_absolute_time_across_a_dst_change` (4 случая) |
| D2: cutoff reaper без перевода в UTC | `test_reap_cutoff_is_absolute_time_just_after_clocks_spring_forward` |

P4 сначала выжила. CPython задаёт `do_handshake` общий срок, равный socket
timeout, поэтому застрявший handshake кончается сам и без регистрации
TLS-сокета. Регистрация нужна после handshake: заголовки читаются через
TLS-сокет, а у исходного сокета после `wrap_socket` дескриптора нет. Её
поймал добавленный случай `tls-headers` — настоящий TLS-сервер с
сертификатом из `tlsutil.issue`, проба доверяет тестовому CA.

Не покрыт отказ `_Deadline.track()` для сокета, созданного после срока.
Для проверки нужен `getaddrinfo`, который висит дольше срока, а в тесте
его без подмены резолвера не получить. Сам отказ — одна проверка флага под
той же блокировкой, что и `expire()`.

### Юниты

Харнесс — `.myflow/orchestrator/s14b1u_mutate.py`, устроен как у доработки
по ревью, но гоняет `tests/test_s14a_deploy.py` системным Python из корня.
Мутирует юниты, а U8, U9 и U18–U20 — `sqlplus.service` и константы кода,
из которых тесты считают адрес и самый долгий проход. Все 45 мутаций
убиты, прогон занял 323 с.

| мутация | её убивает |
|---|---|
| U1, U3: нет `OnFailure=` у backup и revisions; U2: `%N` вместо `%n` у reap | `test_timer_units_hand_a_failure_to_the_notifier[<юнит>]` |
| U4, U5: `sqlplus.service` в `After=` и `Wants=` алертов; U6: `Requires=sqlplus.service` у уведомителя | `test_timer_units_and_the_notifier_never_wait_for_the_api[<юнит>]` |
| U7: явный `--api-url`; U8: `sqlplus.service` на порту 8001; U9: `SERVE_PORT = 8001` в `cli.py` | `test_alerts_unit_probes_the_api_where_sqlplus_service_listens` (U8 — и тест прокси nginx: он идёт на тот же адрес) |
| U10, U11: окно metrics 60 минут или по умолчанию; U12, U13: таймер metrics `*:0/10` и `*:0/7` | `test_metrics_unit_counts_the_window_of_its_timer_period` (U12, U13 — и тест таймеров) |
| U14–U16: `TimeoutStartSec` 10 с и 5 минут у alerts, 90 с у metrics; U17: «at most 15 s» в комментарии | `test_alerts_and_metrics_passes_end_before_their_next_tick` |
| U18–U20: в коде timeout готовности 5 с, запас api 3 с, statement timeout 40 с | тот же (U18 — и тест примера env-файла) |
| U21, U22: у таймера alerts нет `AccuracySec=` или есть `Persistent=true`; U23: alerts `*:0/15`; U24, U25: у metrics `AccuracySec=1min` или `Persistent=true` | `test_timers_run_alerts_every_5_and_metrics_every_15_minutes_no_catch_up` |
| U26–U33: у уведомителя `User=sqlplus`, `EnvironmentFile=`, нет `ProtectSystem=`, есть `CAP_DAC_READ_SEARCH` и `OnFailure=`, нет `TimeoutStartSec=`, есть `[Install]`, `Type=simple` | `test_notifier_runs_as_root_without_the_settings_under_the_hardening` |
| U34–U40: без `2>&1`, приоритет `err`, `--lines=50`, `%I`, `&&` вместо `\|`, тег `sqlplus`, `/usr/bin/sh` | `test_notifier_logs_the_status_of_the_failed_unit_whatever_systemctl_exits` (U37, U40 — и тест инструментов юнитов) |
| U41: алерты без `SQLPLUS_TARGET_SSLROOTCERT` в `UnsetEnvironment=`; U43: `Restart=on-failure` | `test_maintenance_units_need_neither_web_build_nor_target_ca[sqlplus-alerts.service]` |
| U42: алерты без `ProtectHome=`; U45: metrics с `User=root` | `test_services_share_user_env_file_and_hardening[<юнит>]` |
| U44: metrics без `postgresql.service` в `After=` | `test_units_start_after_a_local_postgresql_and_stop_before_it[sqlplus-metrics.service]` |

## Прогоны

- **RED на `6a8e14d`.** Файл тестов на месте, кода S14b1 нет: 50 failed и
  1 passed. Проходит `test_ready_reports_an_exhausted_assist_pool_as_unavailable`:
  он подтверждает контракт `/health/ready`, а не новую функцию. Пять
  случаев добавлены при мутациях: `ready-body-503`, `oversized`, зависшая
  revision, overdue и reap, один snapshot. На HEAD они тоже красные:
  команд там нет.
- **GREEN на Windows.** `test_ops_s14b.py` на итоговом дереве: 56 passed
  за 255 с. Значение `--api-url` с паролем в userinfo заменено на userinfo
  без пароля: иначе понадобилась бы новая запись allowlist `secret_scan`.
- **Смежные тесты.**
  - `test_maintenance_s14a.py`, `test_ready_probe.py`,
    `test_health_ready.py`, `test_endpoint_stubs.py`, `test_openapi_diff.py`:
    139 passed за 120 с.
  - Тесты reaper (`-k "reap or reaper"` в `test_admin_runs_s10.py`,
    `test_execution_s3b1.py`, `test_run_s3b5.py`): 3 passed.
  - Корневые `tests/test_specs_coverage.py`, `tests/test_api_index.py`,
    `tests/test_secret_scan.py`: 129 passed и 1 skipped за 416 с.
- **Линтер.** `ruff` 0.15.22: format и check чистые.
- **Secret scan.**
  `python tools/secret_scan.py --allowlist docs/security/s12-secrets/allowlist.json`
  даёт `PASS files=548 allowlisted=10`. Без `--allowlist` скан красный уже
  на HEAD: 8 reviewed sentinels прежних срезов.
- **EXPLAIN на локальном PostgreSQL 16.15 (Windows).** Throwaway-база,
  1 100 040 runs: 1M за 90 дней, 100k за последние сутки и 40 running.
  Insert занял 160 с, затем `VACUUM ANALYZE`.

  | запрос | план | строк | время |
  |---|---|---|---|
  | окно 15 минут | Index Scan по `run_retention_idx`, Index Cond `finished_at >= … AND finished_at < …` | 945 | 0,85 мс |
  | окно 1440 минут | Bitmap Index Scan по `run_retention_idx` с тем же range, Parallel Bitmap Heap Scan | 110 900 | 341 мс |
  | running | Index Scan по `run_status_started_idx`, `status = 'running'` | 40 | 0,13 мс |

  Seq Scan нет ни в одном плане. Весь `metrics()` вместе с connect на
  нагруженной машине: 16–192 мс на окне 15 минут, 281–1029 мс на окне
  1440 минут. База удалена по выходе.

### Доработка по ревью (Windows, PostgreSQL 16 `postgresql-x64-16`)

- **RED до кода.** `test_ops_s14b.py`: 25 failed и 48 passed. Красные —
  новые тесты и `journal` в прежних `checks`. Затем красными были 5
  DST-тестов: 4 окна и cutoff reaper.
- **GREEN.** `test_ops_s14b.py` и `test_maintenance_s14a.py`: 103 passed
  за 78 с.
- **Смежные наборы.** `test_admin_runs_s10.py`, `test_cli_repair_s2b3.py`,
  `test_config.py`, `test_config_s2b3.py`, `test_execution_s3b1*.py`,
  `test_health.py`, `test_health_ready.py`, `test_ready_probe.py`,
  `test_ready_timeout_config.py`, `test_cli_secrets_s2c1.py`: 357 passed.
- **Корневой `tests/test_specs_coverage.py`** с новыми сценариями
  `docs/specs/operations.md`: 13 passed.
- **Линтер и типы.** `ruff` 0.15.22: format и check чистые. mypy ratchet:
  PASS, 202 ошибки, как в baseline.

### Юниты (Windows, системный Python 3.13)

- **RED до юнитов.** `tests/test_s14a_deploy.py` с новыми тестами: 24
  failed и 43 passed — файлов юнитов ещё не было.
- **GREEN.** 67 passed. Поведение уведомителя тест проверяет, запуская его
  `ExecStart` через `sh` с заглушками `systemctl` (exit 3 и строка в
  stderr) и `systemd-cat`.
- **Линтер.** `ruff` 0.15.22: format и check чистые.

### Алерты вручную (iMac, 2026-11-06)

Шаги 1, 6 и 7 раздела «Открыто» прошли одним скриптом
`.myflow/orchestrator/s14b_alerts.sh` (вне репозитория, `nohup` на Mac) на
дереве `5a1cc76`, сразу после `imac_e2e.sh --api-pytest`. Шаги 2–5 не
делались: репетицию RPO и RTO закрыл S14a5, алертам хватает пустой базы
`assist_s14b_drill`. В `~/.pgpass` пароль `assist_app` есть только для базы
`assist`. Скрипт кладёт в `$D` копию файла с той же строкой для
`assist_s14b_drill` и ставит `PGPASSFILE`. Пароли не попадают ни в argv, ни
в вывод.

| проверка | ожидалось | получено |
|---|---|---|
| исходное состояние | три `ok`, exit=0 | так |
| api остановлен | `checks.api=unavailable`, exit=1 | так; после `serve` — exit=0 |
| `assist` недоступна для CLI (порт 5999) | `api=ok`, `assist=unavailable`, `migrations=unknown`, run-алерты `unknown`, exit=1; host, порта и user в выводе нет | так, и `journal=unknown` |
| зависшая проверка revision (lock `alembic_version`) | 6–8 с, `api=not_ready`, `assist=unavailable`, exit=1 | 7 с, так; после lock — exit=0 |
| `queue_timeout` | `firing`, count=1, exit=1 | так; после DELETE — exit=0 |
| `timeout_share`, 2 из 12 | `firing`, exit=1 | так |
| `timeout_share`, 2 из 20 (ровно 10 %) | `ok`, exit=0 | так |

Уборка: база удалена, кластер 5433 остановлен (его запускал сам скрипт),
`$D` удалён.

## Открыто

### Юниты и проверки на Linux

- Цепочку `OnFailure=` проверить на первом Linux-развёртывании по
  `docs/DEPLOY.md` §9.1. На iMac systemd нет, а `systemd-analyze verify` в
  `deploy-check.yml` проверяет файлы юнитов, но ничего не запускает.
- `ci_local.py --runner linux` (DoD S14b). Весь API-набор на iMac по
  `5a1cc76` (2026-11-06): 2040 passed, 1 failed, 4 skipped. Упал тест
  очереди S13 `test_two_slots_run_two_queue_two_and_time_out_the_fifth`
  под чужой нагрузкой Mac: тот же файл на `73c140d`, коммите зелёного
  evidence, падает так же, а отдельно тест проходит на обоих.
- Браузерные проверки не нужны: UI не менялся.

### Репетиция RPO 24 ч / RTO 2 ч на iMac

Выполнена в S14a5 (2026-10-29) другим путём — по `docs/DEPLOY.md` §7.4
дословно, в песочнице со своими кластерами, а не по шагам 1–5 ниже: RTO
157 с на журнале 1 000 000 runs, потеряно ровно окно от копии до потери —
[s14a-install.md](s14a-install.md). Шаги 1–5 остаются запасным вариантом
на дереве e2e; шаг 6 нужен для алертов.

Условия:

- Дерево — `~/sqlplus_e2e/repo` сразу после прогона
  `imac_e2e.sh --api-pytest` по дереву со S14b1: venv там уже собран.
- Пока идут репетиция и проверка алертов, `imac_e2e.sh` не запускать. Его
  `remote.sh` убивает процессы этого дерева и останавливает PG16, если
  запустил его сам.
- Только отдельная база `assist_s14b_drill` кластера 5433. Общую `assist`
  и порт 5432 не трогать.
- Пароли `postgres`, `assist_app` и `northwind_ro` берутся из `~/.pgpass`,
  в argv, env и вывод они не попадают. Cookie и CSRF лежат в `$D/auth.h`
  с правами 600.
- Все шаги идут в одной сессии bash: функции и переменные шага 1 нужны
  дальше.

**Шаг 1. Подготовка, вне замера.**

```sh
export PATH="$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
cd ~/sqlplus_e2e/repo
BIN=/Applications/Postgres.app/Contents/Versions/16/bin
PGD="$HOME/Library/Application Support/Postgres/var-16-sqlplus"
SQ=$PWD/api/.venv/bin/sqlplus AL=$PWD/api/.venv/bin/alembic PY=$PWD/api/.venv/bin/python
export PGHOST=localhost PGPORT=5433
API=http://127.0.0.1:8765
D=$HOME/s14b_drill; umask 077; mkdir -p "$D"
STARTED=0
"$BIN/pg_ctl" -D "$PGD" status >/dev/null || { "$BIN/pg_ctl" -D "$PGD" -l "$PGD/server.log" -w start && STARTED=1; }
"$BIN/psql" -X -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE assist_s14b_drill OWNER assist_app ENCODING 'UTF8' LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE template0;"
# Печатает assist_app; иначе в ~/.pgpass нет строки assist_app для этой базы.
"$BIN/psql" -X -w -U assist_app -d assist_s14b_drill -Atc 'SELECT current_user'
"$PY" - "$D/env.sh" <<'EOF'
import secrets, sys
with open(sys.argv[1], "w") as f:
    f.write("export SQLPLUS_DATABASE_URL='postgresql://assist_app@localhost:5433/assist_s14b_drill'\n")
    f.write(f"export SQLPLUS_SECRET_KEY='{secrets.token_urlsafe(32)}'\n")
    f.write("export SQLPLUS_SECRET_KEY_VERSION=1\n")
    f.write(f"export DRILL_PW='{secrets.token_urlsafe(18)}'\n")
EOF
. "$D/env.sh"
"$AL" -c api/alembic.ini upgrade head
serve() {
  "$SQ" serve --port 8765 >> "$D/serve.log" 2>&1 &
  SERVE=$!
  for _ in $(seq 60); do curl -fs -o /dev/null "$API/health/ready" && return 0; sleep 1; done
  echo "api not ready in 60 s"; return 1
}
login() {  # Cookie и X-CSRF-Token сессии drill.admin -> $D/auth.h
  "$PY" - "$D/auth.h" <<'EOF'
import http.client, json, os, sys
c = http.client.HTTPConnection("127.0.0.1", 8765, timeout=30)
body = json.dumps({"login": "drill.admin", "password": os.environ["DRILL_PW"]})
c.request("POST", "/api/v1/auth/login", body, {"Content-Type": "application/json"})
r = c.getresponse()
session = json.loads(r.read())
if r.status != 200:
    sys.exit(f"login: HTTP {r.status}")
cookie = next(v.split(";", 1)[0] for k, v in r.getheaders()
              if k.lower() == "set-cookie" and v.startswith("__Host-sqlplus_session="))
with open(sys.argv[1], "w") as f:
    f.write(f"Cookie: {cookie}\nX-CSRF-Token: {session['csrf_token']}\n")
EOF
}
serve
printf '%s\n' "$DRILL_PW" | "$SQ" admin create --login drill.admin --display-name "Drill admin" --password-stdin
login
# Пароль northwind_ro из ~/.pgpass сразу в тело запроса, мимо argv и вывода.
"$PY" - "$D/conn.json" <<'EOF'
import json, os, sys
def fields(line):
    out, cur, escaped = [], "", False
    for ch in line:
        if escaped:
            cur, escaped = cur + ch, False
        elif ch == "\\":
            escaped = True
        elif ch == ":":
            out, cur = out + [cur], ""
        else:
            cur += ch
    return out + [cur]
for line in open(os.path.expanduser("~/.pgpass"), encoding="utf-8"):
    f = fields(line.rstrip("\n"))
    if (len(f) == 5 and f[3] == "northwind_ro" and f[0] in ("localhost", "*")
            and f[1] in ("5433", "*") and f[2] in ("northwind", "*")):
        break
else:
    sys.exit("no ~/.pgpass entry for northwind_ro on localhost:5433")
with open(sys.argv[1], "w") as out:
    json.dump({"name": "drill-northwind", "host": "localhost", "port": 5433,
               "dbname": "northwind", "username": "northwind_ro",
               "secret_provider": "local_aead", "secret": {"password": f[4]}}, out)
EOF
curl -sS -o "$D/conn-out.json" -w '%{http_code}\n' -H @"$D/auth.h" -H 'Content-Type: application/json' --data @"$D/conn.json" "$API/api/v1/admin/connections"   # 201
rm "$D/conn.json"
CONN=$("$PY" -c 'import json, sys; print(json.load(open(sys.argv[1]))["connection_id"])' "$D/conn-out.json")
```

**Шаг 2. Журнал реального размера, вне замера, около 3 минут.** Без него
restore меряет почти пустую базу. Строки сдвинуты на час назад, чтобы не
задеть окно алертов.

```sh
"$BIN/psql" -X -U postgres -d assist_s14b_drill -v ON_ERROR_STOP=1 <<'SQL'
INSERT INTO run (trace_id, user_id, connection_id, kind, params_hash, budget,
    status, completeness, started_at, deadline_at, finished_at, duration_ms, error_class)
SELECT gen_random_uuid(), u.id, c.id, 'ext', repeat('a', 64), '{}'::jsonb, s.status,
    CASE WHEN s.status = 'succeeded' THEN 'complete' END,
    t.started, t.started + interval '20 seconds', t.started + interval '1 second', 1000,
    s.error_class
FROM generate_series(1, 1000000) AS g
CROSS JOIN (SELECT id FROM app_user WHERE login = 'drill.admin') AS u
CROSS JOIN (SELECT id FROM connection WHERE name = 'drill-northwind') AS c
CROSS JOIN LATERAL (SELECT now() - g * interval '90 days' / 1000000 - interval '1 hour' AS started) AS t
CROSS JOIN LATERAL (SELECT
    CASE WHEN g % 100 < 85 THEN 'succeeded' WHEN g % 100 < 98 THEN 'failed'
         WHEN g % 100 < 99 THEN 'cancelled' ELSE 'aborted' END AS status,
    CASE WHEN g % 100 < 85 THEN NULL WHEN g % 100 < 95 THEN 'timeout'
         WHEN g % 100 < 98 THEN 'queue_timeout' WHEN g % 100 < 99 THEN 'cancelled'
         ELSE 'deadline_reaper' END AS error_class) AS s;
VACUUM ANALYZE run;
SQL
```

**Шаг 3. Ночной dump, изменение после него и авария.**

```sh
date -u +%FT%TZ | tee "$D/t_dump"
time "$BIN/pg_dump" -U postgres -d assist_s14b_drill --format=custom --file="$D/assist.dump"
ls -l "$D/assist.dump"
printf '%s\n' "$DRILL_PW" | "$SQ" admin create --login drill.after --display-name "After dump" --password-stdin
kill -TERM $SERVE; wait $SERVE
"$BIN/psql" -X -U postgres -d postgres -v ON_ERROR_STOP=1 -c "ALTER DATABASE assist_s14b_drill RENAME TO assist_s14b_drill_lost;"
date -u +%FT%TZ | tee "$D/t_disaster"   # старт часов RTO
```

**Шаг 4. Восстановление** по `docs/OPS.md` «`assist` недоступен» → «База
потеряна».

```sh
"$BIN/psql" -X -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE assist_s14b_drill OWNER assist_app ENCODING 'UTF8' LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE template0;"
time "$BIN/pg_restore" -U postgres -d assist_s14b_drill --exit-on-error "$D/assist.dump"
"$AL" -c api/alembic.ini upgrade head
serve
"$SQ" sessions revoke-all
login
# "ok":true — секреты подключения открылись тем же ключом.
curl -sS -X POST -H @"$D/auth.h" "$API/api/v1/admin/connections/$CONN/test"; echo
date -u +%FT%TZ | tee "$D/t_restored"   # стоп часов RTO
"$BIN/psql" -X -U postgres -d assist_s14b_drill -Atc "SELECT login FROM app_user ORDER BY id"   # drill.admin есть, drill.after нет
"$BIN/psql" -X -U postgres -d assist_s14b_drill -Atc "SELECT count(*) FROM run"                # 1000000
"$SQ" maintenance alerts --api-url "$API"; echo "exit=$?"                                        # exit=0
```

**Шаг 5. Записать в HANDOFF:**

- RTO = `t_restored − t_disaster`, должно быть ≤ 2 ч;
- время `pg_dump` и `pg_restore`, размер dump;
- RPO репетиции = `t_disaster − t_dump`; потерян `drill.after`.

RPO 24 ч держится, только если dump снимается каждые сутки и его сбой
виден. Если в `deploy/` есть таймер ночного dump, ему нужен тот же
`OnFailure=`; если таймера нет, RPO держит внешний backup оператора.
Ревизии, запечатанные после dump, возвращает экспорт в Git
(`revisions export`, затем `revisions import`), это часть RPO из §10.

### Каждый алерт вручную, один раз (iMac)

**Шаг 6.** Та же сессия после шага 4: api слушает `$API`, база
`assist_s14b_drill` восстановлена. `A` — один проход алертов:

```sh
A() { "$SQ" maintenance alerts --api-url "$API"; echo "exit=$?"; }
A   # три ok, exit=0
```

**`assist_unavailable`, api остановлен.** `kill -TERM $SERVE; wait $SERVE;
A` даёт `checks.api=unavailable` и exit=1. Затем `serve; A` — exit=0.

**`assist_unavailable`, `assist` недоступна для CLI.** Кластер не
останавливать: на нём чужие базы. На порту 5999 ничего не слушает.

```sh
SQLPLUS_DATABASE_URL='postgresql://assist_app@localhost:5999/assist_s14b_drill' SQLPLUS_READY_TIMEOUT_S=1 "$SQ" maintenance alerts --api-url "$API"; echo "exit=$?"
```

Ожидается: `api=ok`, `assist=unavailable`, `migrations=unknown`, оба
run-алерта `unknown`, exit=1. В выводе нет host, порта и user.

**`assist_unavailable`, зависшая проверка revision.**

```sh
printf 'BEGIN;\nLOCK TABLE alembic_version IN ACCESS EXCLUSIVE MODE;\nSELECT pg_sleep(30);\nCOMMIT;\n' | "$BIN/psql" -X -U postgres -d assist_s14b_drill >/dev/null &
LOCKER=$!; sleep 2; time A
wait $LOCKER; A
```

Первый проход за 6–8 с: `api=not_ready` (проверка api ждёт тот же lock и
отвечает 503), `assist=unavailable`, `migrations=unknown`, run-алерты
`unknown`, exit=1. Второй — exit=0.

**`queue_timeout`.** Строка с теми же `status` и `error_class`, что
оставляет настоящий отказ очереди (её видит тест S13 в API-наборе). Kind
`ext`, чтобы не нужны были revision и `sql_hash`.

```sh
"$BIN/psql" -X -U postgres -d assist_s14b_drill -v ON_ERROR_STOP=1 -c "INSERT INTO run (trace_id, user_id, kind, params_hash, budget, status, started_at, deadline_at, finished_at, duration_ms, error_class) SELECT gen_random_uuid(), id, 'ext', repeat('a', 64), '{}'::jsonb, 'failed', now() - interval '1 second', now() + interval '1 day', now(), 1000, 'queue_timeout' FROM app_user WHERE login = 'drill.admin';"
A   # queue_timeout firing, count=1, exit=1
"$BIN/psql" -X -U postgres -d assist_s14b_drill -c "DELETE FROM run WHERE error_class = 'queue_timeout' AND finished_at > now() - interval '15 minutes';"
A   # exit=0
```

Без DELETE тот же проход через 15 минут тоже даёт exit=0: окно пустеет само.

**`timeout_share`.** Сначала 2 timeout из 12 runs (16,7 %), затем ещё 8
succeeded: 2 из 20, ровно 10 %.

```sh
ins() { "$BIN/psql" -X -U postgres -d assist_s14b_drill -v ON_ERROR_STOP=1 -c "INSERT INTO run (trace_id, user_id, kind, params_hash, budget, status, completeness, started_at, deadline_at, finished_at, duration_ms, error_class) SELECT gen_random_uuid(), u.id, 'ext', repeat('a', 64), '{}'::jsonb, CASE WHEN g <= $1 THEN 'failed' ELSE 'succeeded' END, CASE WHEN g <= $1 THEN NULL ELSE 'complete' END, now() - interval '1 second', now() + interval '1 day', now(), 1000, CASE WHEN g <= $1 THEN 'timeout' END FROM generate_series(1, $2) AS g CROSS JOIN (SELECT id FROM app_user WHERE login = 'drill.admin') AS u;"; }
ins 2 12; A   # timeout_share firing, timeouts=2, runs=12, exit=1
ins 0 8;  A   # timeouts=2, runs=20: ok, exit=0
```

### Уборка

**Шаг 7.** После шага 6:

```sh
kill -TERM $SERVE; wait $SERVE
"$BIN/psql" -X -U postgres -d postgres -c "DROP DATABASE assist_s14b_drill WITH (FORCE);" -c "DROP DATABASE assist_s14b_drill_lost WITH (FORCE);"
[ "$STARTED" = 1 ] && "$BIN/pg_ctl" -D "$PGD" -m fast -w stop
rm -rf "$D"
```

### Решения владельца

Ответы получены с брифом доработки 2026-10-28 и применены (раздел
«Доработка по ревью»).

- Алерт `target_unavailable` (`failed/connection` по подключению). В §10
  его нет. **Ответ:** в v1 четвёртого алерта нет, строка в `V2_GAPS.md`;
  runbook «Цель недоступна» показывает, как отказ виден в `metrics`.
- Минимальная выборка для `timeout_share`. Сейчас один timeout из одного
  run — 100 % и `firing`; ночью это может разбудить из-за одного отчёта.
  Вариант: считать долю от 20 runs. **Ответ:** оставить, это контракт.
- Порог очереди: сейчас `count > 0` за 15 минут. Вариант — N отказов.
  **Ответ:** оставить, это контракт.
- Повтор уведомлений: таймер раз в 5 минут повторяет `firing`, пока окно
  не опустеет. **Ответ:** в v1 так и есть, записано в `OPS.md`;
  уведомления о смене состояния и восстановлении — в `V2_GAPS.md`.
