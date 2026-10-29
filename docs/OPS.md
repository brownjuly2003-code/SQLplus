# Эксплуатация: алерты, метрики и runbooks

Один узел, systemd. Процесс api — `sqlplus.service` (`sqlplus serve`,
`127.0.0.1:8000`). Таймеры: `sqlplus-reap.timer` (reaper),
`sqlplus-purge.timer` (retention purge), `sqlplus-alerts.timer` (алерты,
каждые 5 минут) и `sqlplus-metrics.timer` (метрики в журнал, каждые
15 минут). Юниты лежат в `deploy/systemd/`, установка описана в
`docs/DEPLOY.md`. Команды CLI — `docs/API.md` «Maintenance CLI», контракт
наблюдаемости — `docs/ARCHITECTURE.md` §10.

## Обозначения

Команды CLI запускаются так же, как их запускают юниты: от пользователя
`sqlplus.service` и с его `EnvironmentFile=`. Значения подставьте из
`systemctl cat sqlplus.service`:

```sh
svc() {
  sudo systemd-run --quiet --pipe --wait --collect \
    --uid=<User> -p EnvironmentFile=<EnvironmentFile> \
    -p WorkingDirectory=<каталог установки> "$@"
}
SQLPLUS=<каталог установки>/api/.venv/bin/sqlplus
ALEMBIC=<каталог установки>/api/.venv/bin/alembic
```

`systemd-run --wait` возвращает код выхода команды. Окружение читает сам
systemd, поэтому значения не попадают ни в argv, ни в историю shell.
`psql assist` здесь означает `sudo -u postgres psql -X -d assist` на узле
базы. Запросы ниже только читают; исключение — явно названные действия.

## Алерты

`sqlplus-alerts.service` запускает `$SQLPLUS maintenance alerts`. Exit 1
означает, что хотя бы один алерт не `ok`. Тогда юнит падает, и `OnFailure=`
запускает уведомитель оператора. Сбой самой команды, в том числе выход за
`TimeoutStartSec=`, тоже вызывает уведомитель. Последний результат и ручная
проверка:

```sh
systemctl list-timers 'sqlplus-*'
journalctl -u sqlplus-alerts.service -n 8 --no-pager -o cat
svc "$SQLPLUS" maintenance alerts; echo "exit=$?"
```

| Алерт | Когда `firing` | Runbook |
|---|---|---|
| `assist_unavailable` | Процесс api не ответил на `GET /health/ready` (`checks.api=unavailable`) или ответил не HTTP 200 с телом ready (`not_ready`). Либо собственная проверка CLI нашла `checks.assist=unavailable` или `checks.migrations` не `ok` | «`assist` недоступен». Если `api=not_ready`, а `assist=ok` и `migrations=ok`, — «Пул исчерпан» |
| `queue_timeout` | За последние 15 минут хотя бы один run закончился `failed/queue_timeout`: он ждал target дольше `queue_timeout_ms` | «Пул исчерпан» |
| `timeout_share` | `timeout` — больше 10 % terminal runs, закончившихся за 15 минут (`timeouts × 100 > runs × 10`; без runs — `ok`) | «Цель недоступна», затем «Пул исчерпан» |

- `unknown` у `queue_timeout` и `timeout_share` значит, что журнал не
  прочитан: `assist` недоступна или её revision не равна head. Тогда
  `assist_unavailable` всегда `firing`.
- Окно отсчитывается по часам `assist`, run попадает в него по
  `finished_at`. Поэтому алерт гаснет через 15 минут после последнего
  события, а не сразу после исправления. Сразу проверить можно командой
  `metrics --window-minutes 5`.
- В счёт не входят:
  - `aborted/deadline_reaper` — это не timeout statement;
  - отказ очереди у admin test и grant audit подключения и у describe: run
    у них нет, есть только HTTP 503;
  - 503 при drain и при недоступной `assist`: run не создан.

## Метрики

```sh
svc "$SQLPLUS" maintenance metrics
svc "$SQLPLUS" maintenance metrics --window-minutes 60
journalctl -u sqlplus-metrics.service --since -2h -o cat
journalctl -u sqlplus-metrics.service --since today -o cat | grep '"error_class":"queue_timeout"'
```

Без `--window-minutes` окно — 15 минут. Строки вывода:

- `window` — итоги окна: `finished`, `running`, `overdue`;
- `finished` — terminal runs окна по `connection_id`, `kind`, `status` и
  `error_class`;
- `running` — runs в работе по `connection_id` и `kind`. `overdue` среди них —
  runs, у которых `deadline_at` прошёл больше чем на `reaper_grace_ms`; их
  прервёт следующий `maintenance reap`.

В выводе только id, закрытые enum, счётчики и время. Имя подключения по id
даёт `psql assist`:
`SELECT id, name, is_active, max_concurrency FROM connection WHERE id = <id>;`.

## Runbook: пул исчерпан

Пулов два.

- **Target.** На подключение одновременно идут не больше `max_concurrency`
  runs (по умолчанию 4, допустимо 1..32), у пользователя по всем
  подключениям — не больше `max_concurrent_runs` (4). Run сверх лимита ждёт
  слот, на подключении — в порядке FIFO, но не дольше `queue_timeout_ms`:
  10 000 мс, если `default_budget` подключения не задаёт меньше. Не
  дождавшийся run заканчивается `failed/queue_timeout` с HTTP 503.
- **`assist` процесса api.** До 8 соединений. Запрос ждёт соединение не
  дольше timeout готовности (`SQLPLUS_READY_TIMEOUT_S`, по умолчанию 3 с).

**Симптом.**

- `queue_timeout` в `firing` — исчерпан target-пул одного или нескольких
  подключений.
- `assist_unavailable` с `checks: {api: not_ready, assist: ok,
  migrations: ok}` — база отвечает новому соединению CLI, а пул api
  соединение не выдаёт: `/health/ready` берёт его из того же пула.

**Диагностика.**

1. Какие подключения: `svc "$SQLPLUS" maintenance metrics --window-minutes 60`.
   Смотрите строки `finished` с `error_class=queue_timeout` и строки
   `running` с теми же `connection_id`. Если `running` около
   `max_concurrency`, пул занят собственными runs.
2. Кто держит слоты — в `psql assist`:
   ```sql
   SELECT connection_id, user_id, kind, count(*),
          min(started_at) AS oldest, max(deadline_at) AS last_deadline
   FROM run WHERE status = 'running'
   GROUP BY connection_id, user_id, kind ORDER BY count(*) DESC;
   SELECT id, max_concurrency, default_budget -> 'queue_timeout_ms' AS queue_timeout_ms
   FROM connection WHERE id = <connection_id>;
   ```
   Если у одного `user_id` четыре running runs, его новые runs ждут лимита
   пользователя, а не пула подключения.
3. Что происходит на target — в psql на сервере target, ролью с
   `pg_read_all_stats`:
   ```sql
   SELECT pid, usename, state, wait_event_type, wait_event,
          now() - query_start AS running_for
   FROM pg_stat_activity WHERE application_name = 'sqlplus'
   ORDER BY query_start;
   ```
4. Пул `assist`: `curl -sS http://127.0.0.1:8000/health/ready`, затем
   соединения api в `psql assist`:
   ```sql
   SELECT state, count(*), max(now() - state_change) AS longest
   FROM pg_stat_activity
   WHERE datname = 'assist' AND usename = '<роль из SQLPLUS_DATABASE_URL>'
   GROUP BY state;
   ```
   Восемь соединений, которые минутами держатся `active` или
   `idle in transaction`, — пул исчерпан. Сколько ответов 503 было за
   полчаса: `journalctl -u sqlplus.service --since -30min -o cat | grep -c '"status":503'`.

**Действия.**

- Всплеск тяжёлых запросов. Runs закончатся сами по своим deadline: view,
  preview и drill — 20 с, export — 120 с. Running с `overdue` больше 0
  прервёт `sqlplus-reap.timer`; сразу — `svc "$SQLPLUS" maintenance reap`.
- Запрос на target висит дольше statement timeout. Для его session с
  `application_name = 'sqlplus'` выполните `SELECT pg_cancel_backend(<pid>);`,
  не помогло — `pg_terminate_backend(<pid>)`.
- Очередь у одного подключения держится. Поднимите `max_concurrency` через
  `PATCH /api/v1/admin/connections/{connection_id}` с
  `{"max_concurrency": N}` (экран администратора «Подключения»), но только
  если target выдержит нагрузку. Иначе ужесточите budget отчётов этого
  подключения.
- Пул `assist`. Соединения api, которые больше минуты стоят
  `idle in transaction`, закройте в `psql assist`:
  ```sql
  SELECT pg_terminate_backend(pid) FROM pg_stat_activity
  WHERE datname = 'assist' AND usename = '<роль>'
    AND state = 'idle in transaction' AND now() - state_change > interval '1 minute';
  ```
  Если ready не вернулся, выполните `sudo systemctl restart sqlplus.service`:
  drain идёт до 30 с, незавершённые runs становятся `cancelled`.

**Проверка.**

- `curl -fsS http://127.0.0.1:8000/health/ready` возвращает
  `{"status":"ready","checks":{"assist":"ok","migrations":"ok"}}`.
- `svc "$SQLPLUS" maintenance metrics --window-minutes 5` — новых
  `queue_timeout` нет.
- Через 15 минут `svc "$SQLPLUS" maintenance alerts` завершается с exit 0.

## Runbook: `assist` недоступен

**Симптом.** `assist_unavailable` в `firing`. Что именно сломано, видно по
`checks`. При остановленном api алерт тоже срабатывает: CLI работает вне
процесса api.

| `checks` | Значит | Куда смотреть |
|---|---|---|
| `api=unavailable` | Процесс api не отвечает на порту | `systemctl status sqlplus.service`, `journalctl -u sqlplus.service -n 100 --no-pager` |
| `api=not_ready`, `assist=ok`, `migrations=ok` | Пул api не выдаёт соединение | Runbook «Пул исчерпан» |
| `assist=unavailable` | База не принимает соединение, или проверка revision не уложилась в timeout готовности | PostgreSQL |
| `migrations=missing` или `mismatch` | В базе нет `alembic_version`, или revision не равна head приложения | Миграции |

**Диагностика.**

```sh
systemctl status sqlplus.service
journalctl -u sqlplus.service --since -1h -o cat \
  | grep -E '"message_key":"(assist.unavailable|health.not_ready|health.ready)"'
curl -sS http://127.0.0.1:8000/health/ready
pg_isready -h <host assist> -p <port> -d assist
systemctl status <юнит кластера PostgreSQL>   # например postgresql@16-main
journalctl -u <юнит кластера PostgreSQL> -n 100 --no-pager
df -h <PGDATA>
svc "$ALEMBIC" -c api/alembic.ini heads
```

Событие `health.*` или `assist.unavailable` api пишет, когда меняется
состояние ready. `/health/ready` опрашивает каждый запуск алерта, поэтому
время перехода видно в журнале. Кто держит `alembic_version` и какая
revision в базе — в `psql assist`:

```sql
SELECT l.pid, l.mode, l.granted, a.usename, a.state, now() - a.xact_start AS xact_for
FROM pg_locks l JOIN pg_stat_activity a USING (pid)
WHERE l.relation = 'alembic_version'::regclass;
SELECT version_num FROM alembic_version;
```

**Действия.**

- api не запущен или упал: `sudo systemctl restart sqlplus.service`.
  Причину покажет `journalctl -u sqlplus.service`. `SettingsError` при
  старте называет переменную, но не её значение.
- База остановлена или диск заполнен: запустите кластер
  (`sudo systemctl start <юнит кластера>`), освободите место. Если ready не
  вернулся за минуту после того, как база поднялась, выполните
  `sudo systemctl restart sqlplus.service`.
- Висит блокировка `alembic_version` или transaction:
  `SELECT pg_terminate_backend(<pid>);`.
- `missing` или `mismatch` после обновления:
  `svc "$ALEMBIC" -c api/alembic.ini upgrade head`, затем
  `sudo systemctl restart sqlplus.service`. Если `upgrade head` не находит
  revision базы, базу уже обновила более новая версия приложения: верните
  эту версию, откат схемы — только по `docs/DEPLOY.md`.
- База потеряна. Восстановите ночной dump в новую базу `assist` с той же
  локалью (`docs/DATA_MODEL.md` «Локаль базы assist»). `SQLPLUS_SECRET_KEY`
  и `SQLPLUS_SECRET_KEY_VERSION` нужны те, что действовали на момент dump:
  без них секреты подключений не расшифровать. Затем
  `svc "$ALEMBIC" -c api/alembic.ini upgrade head` и старт api. Ревизии,
  запечатанные после dump, верните из экспорта в Git командой
  `svc "$SQLPLUS" revisions import …`. Порядок команд — `docs/DEPLOY.md`.
  Dump возвращает sessions, ссылки сброса, пароли и `is_active`
  пользователей на момент dump. Поэтому сразу после старта выполните
  `svc "$SQLPLUS" sessions revoke-all`, а деактивации и сброс паролей,
  сделанные после dump, повторите.
- После падения api его runs остаются `running`; их прервёт reaper.
  `metrics` покажет `overdue` 0 после следующего `reap`.

**Проверка.**

- `curl -fsS http://127.0.0.1:8000/health/ready` возвращает тело ready.
- `svc "$SQLPLUS" maintenance alerts`: `assist_unavailable` — `ok`.
  `queue_timeout` и `timeout_share` могут гореть ещё 15 минут по runs
  инцидента.
- Момент восстановления:
  `journalctl -u sqlplus.service -o cat | grep '"message_key":"health.ready"' | tail -1`.

## Runbook: ключ секретов скомпрометирован

**Симптом.** Алерта на это нет. Повод для runbook — `SQLPLUS_SECRET_KEY`
оказался вне keyring: в репозитории или артефакте (`python tools/secret_scan.py`
находит присваивание), в копии env-файла, в backup рядом с dump, в логах или
на скомпрометированном узле.

**Что защищает ключ:**

- пароли подключений с `secret_provider=local_aead`;
- непустые `extension.auth_ref`;
- MAC ссылок сброса пароля и курсоров пагинации.

**Чего ключ не защищает:**

- cookie sessions — в базе только их SHA-256;
- пароли пользователей — они хранятся как Argon2id;
- подключения `env` — их пароль лежит в переменной окружения
  `SQLPLUS_TARGET_PASSWORD_*`.

Ключ вместе с любой копией `assist` раскрывает пароли target, поэтому одной
ротации ключа мало.

**Диагностика.** В `psql assist` (печатаются только версии и счётчики):

```sql
SELECT secret_provider, secret_payload ->> 'key_version' AS key_version, count(*)
FROM connection GROUP BY 1, 2 ORDER BY 1, 2;
SELECT auth_ref ->> 'key_version' AS key_version, count(*)
FROM extension WHERE auth_ref IS NOT NULL GROUP BY 1;
```

Активная версия — `SQLPLUS_SECRET_KEY_VERSION` в `EnvironmentFile=`; если её
нет, версия 1. Новая версия `N` должна быть больше активной и каждой
версии из запросов выше.

**Действия.**

1. `sudo systemctl stop sqlplus.service`: rotate идёт только при
   остановленных workers. Пока api стоит, `assist_unavailable`
   (`api=unavailable`) в `firing` — это ожидаемо.
2. Сгенерируйте новый ключ сразу в файл, доступный только root, а не в
   терминал:
   ```sh
   sudo sh -c 'umask 077; printf "SQLPLUS_NEW_SECRET_KEY=%s\n" "$(python3 -c "import secrets; print(secrets.token_urlsafe(32))")" > /root/sqlplus-new-key.env'
   ```
3. Перешифруйте секреты:
   ```sh
   svc -p EnvironmentFile=/root/sqlplus-new-key.env "$SQLPLUS" secrets rotate \
     --new-key-version <N> --new-key-env SQLPLUS_NEW_SECRET_KEY
   ```
   При успехе печатается
   `rotated key_version <старая> -> <N>: connections=<c> extensions=<e>`.
   Ошибка откатывает всё.
4. В `EnvironmentFile=` замените `SQLPLUS_SECRET_KEY` значением из
   `/root/sqlplus-new-key.env` и задайте `SQLPLUS_SECRET_KEY_VERSION=<N>`.
   Удалите временный файл: `sudo shred -u /root/sqlplus-new-key.env`.
   Новый ключ положите в keyring backup.
5. `sudo systemctl start sqlplus.service`.
6. Смените пароли target. На каждом сервере target выполните
   `ALTER ROLE <role> PASSWORD '…'`, затем в SQLplus —
   `PATCH /api/v1/admin/connections/{connection_id}` с `secret_provider` и
   `secret` (экран «Подключения»). Для `env` задайте новое значение
   переменной `SQLPLUS_TARGET_PASSWORD_*` в `EnvironmentFile=` и выполните
   `sudo systemctl restart sqlplus.service`. Токены расширений смените у их
   сервиса и запишите полем `auth` через
   `PATCH /api/v1/admin/extensions/{extension_id}`.
7. Если узел скомпрометирован или ключом могли выпустить ссылку сброса,
   выполните `svc "$SQLPLUS" sessions revoke-all`. Команда закрывает все
   sessions, гасит выданные ссылки (`reset_epoch`) и печатает число
   закрытых sessions. Ссылки, подписанные старым ключом, после шага 5 не
   проходят и без неё.
8. Сразу после ротации снимите свежий `pg_dump` базы `assist`. Старые dumps
   расшифровываются только старым ключом, а после шага 6 содержат
   недействительные пароли. Храните их вместе со старым ключом до конца
   срока хранения или удалите.

**Проверка.**

- `curl -fsS http://127.0.0.1:8000/health/ready` — ready.
- `POST /api/v1/admin/connections/{connection_id}/test` (проверка на экране
  «Подключения») возвращает `ok=true` у каждого подключения.
- Запросы версий выше показывают только `<N>` у `local_aead` и у
  `auth_ref`.
- Если ключ нашли в репозитории, `python tools/secret_scan.py` даёт PASS.
  Удаление ключа из истории ротацию не заменяет.

## Runbook: цель недоступна

**Симптом.** `timeout_share` в `firing`. Или в `metrics` у одного
`connection_id` растёт число `failed` с `error_class=connection` (connect,
reset, сеть; HTTP 503) либо `timeout` (deadline statement или общий;
HTTP 504). Отдельного алерта по `connection` в §10 нет.

**Диагностика.**

1. Какое подключение и какой класс:
   `svc "$SQLPLUS" maintenance metrics --window-minutes 60`. Затем в
   `psql assist`:
   `SELECT id, name, host, port, dbname, sslmode, is_active FROM connection WHERE id = <connection_id>;`.
2. Проверка из SQLplus: `POST /api/v1/admin/connections/{connection_id}/test`
   (экран «Подключения»). Ответ — `ok=true` с `latency_ms`, либо 503
   `connection`, либо 504 `timeout`.
3. С узла api: `pg_isready -h <host> -p <port> -d <dbname>` и
   `getent hosts <host>`. Для `sslmode` verify-* проверьте срок и цепочку CA
   (`SQLPLUS_TARGET_SSLROOTCERT`).
4. На target:
   - `pg_stat_activity` по `application_name = 'sqlplus'` (запрос из
     runbook «Пул исчерпан»);
   - `SHOW max_connections;` и текущее число sessions;
   - роль подключения:
     `SELECT rolcanlogin, rolvaliduntil FROM pg_roles WHERE rolname = '<username>';`;
   - `pg_hba.conf` и журнал сервера. SQLplus входит только по
     SCRAM-SHA-256: роли нужен SCRAM-пароль, строке `pg_hba.conf` — метод
     `scram-sha-256`. Вход по `trust`, `peer`, cleartext или md5 тоже даёт
     `connection`.

**Действия.**

- Сеть, DNS и сервер target чините на их стороне.
- Простой затянулся: деактивируйте подключение
  (`PATCH /api/v1/admin/connections/{connection_id}` с `{"is_active": false}`).
  Тогда пользователи сразу получают отказ и не ждут timeout. После
  восстановления верните `{"is_active": true}`.
- Сменились пароль, host или port target: `PATCH` с `secret_provider` и
  `secret`. Новый host или port принимается только вместе с secret.
  Сменился CA — замените файл `SQLPLUS_TARGET_SSLROOTCERT`: libpq читает его
  при каждом новом соединении.
- После восстановления target перезапуск SQLplus не нужен. Соединение,
  сломанное во время простоя, закрывается при возврате в пул, и следующий
  run открывает новое. Первые runs после простоя ещё могут упасть с
  `connection`. Если test уже даёт `ok=true`, а новые runs всё равно падают
  с `connection`, выполните `sudo systemctl restart sqlplus.service`: target
  pools создаются заново.
- Target не лежит, а медленный (`timeout`, а не `connection`): runbook
  «Пул исчерпан».

**Проверка.**

- `POST …/test` возвращает `ok=true`.
- `svc "$SQLPLUS" maintenance metrics --window-minutes 15`: у этого
  `connection_id` новые runs `succeeded`, новых `connection` и `timeout`
  нет.
- `svc "$SQLPLUS" maintenance alerts` завершается с exit 0. Доля timeout
  гаснет через 15 минут после последнего timeout.
