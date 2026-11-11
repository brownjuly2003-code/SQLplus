# Установка и эксплуатация SQLplus v1

SQLplus v1 ставит и эксплуатирует владелец на своей инфраструктуре
([LICENSES.md](LICENSES.md), «Модель поставки v1»). Один процесс
`sqlplus serve` отдаёт API и web shell. Метаданные хранятся в базе `assist`
на PostgreSQL 16, отчёты читают целевые базы PostgreSQL. Compose и
контейнеры отклонены решением владельца 2026-10-28
([V2_GAPS.md](V2_GAPS.md)).

Два способа установки:

- **Сервер** (§2): Ubuntu 24.04, systemd, nginx с TLS — для команды
  пользователей. Примеры лежат в [`deploy/`](../deploy), решения по ним — в
  [s14a-deploy.md](../s14a-deploy.md).
- **Локально** (§3): тот же процесс на `http://localhost:8000` для одного
  человека на его машине (macOS, Linux, Windows). Так выполняется
  `M-INSTALL` ([ACCEPTANCE.md](ACCEPTANCE.md) §8).

## Содержание

1. [Требования](#1-требования)
2. [Установка на сервер](#2-установка-на-сервер)
3. [Локальная установка](#3-локальная-установка)
4. [Проверка установки](#4-проверка-установки)
5. [Обновление версии](#5-обновление-версии)
6. [Репетиция миграций на копии](#6-репетиция-миграций-на-копии)
7. [Резервная копия и восстановление](#7-резервная-копия-и-восстановление)
8. [Ключ секретов](#8-ключ-секретов)
9. [Обслуживание по расписанию](#9-обслуживание-по-расписанию)
10. [Журналы](#10-журналы)
11. [Ограничения примера](#11-ограничения-примера)

## 1. Требования

Всё из таблицы установлено и проверено до начала установки. В 30 минут
`M-INSTALL` эта подготовка не входит (`ACCEPTANCE.md` §8.1).

| требование | как проверить | примечание |
|---|---|---|
| PostgreSQL 16, запущен | `psql -c 'SHOW server_version'` → `16.x` | сборка с ICU: в EDB, Postgres.app и пакете Ubuntu 24.04 она есть |
| Python 3.13 | `python3.13 --version` | на сервере — вне `/home` и `/root` (§2) |
| uv | `uv --version` | проверено на 0.8.23 |
| Node 24 LTS | `node --version` → `v24.x`, не ниже 24.21.0 | `web/package.json`, `engines` |
| git | `git --version` | |
| сеть или кэш | uv и npm ставят зависимости | |
| только сервер: nginx, сертификат TLS, root | `nginx -v` → 1.24 из Ubuntu 24.04 | цепочка и ключ сертификата для имени, которое откроют пользователи |

Docker не нужен. Репозиторий клонируют до установки, клон в 30 минут не
входит. Ставьте тег релиза:

```sh
git clone <адрес репозитория> /opt/sqlplus      # на сервере; локально — любой каталог
git -C /opt/sqlplus checkout v1.0.0-rc1
```

## 2. Установка на сервер

Раскладка одна для всех файлов `deploy/`:

| что | где |
|---|---|
| checkout, владелец root | `/opt/sqlplus` |
| venv API | `/opt/sqlplus/api/.venv` |
| сборка web | `/opt/sqlplus/web/dist` |
| системный пользователь | `sqlplus`, группа `sqlplus`, shell `/usr/sbin/nologin` |
| настройки | `/etc/sqlplus/sqlplus.env`, 0640 root:sqlplus |
| юниты | `/etc/systemd/system/` |
| процесс | `127.0.0.1:8000`, журнал — journald |
| nginx | `/etc/nginx/conf.d/sqlplus.conf` |
| сертификат | `/etc/ssl/sqlplus/fullchain.pem`, ключ `/etc/ssl/sqlplus/privkey.pem` |

Python 3.13 нужен вне `/home` и `/root`. `bin/python` venv — ссылка на
базовый интерпретатор, а `ProtectHome=yes` в юнитах скрывает домашние
каталоги, и интерпретатор оттуда сервис не запустит. В Ubuntu 24.04 свой
Python 3.12, поэтому подходит `python3.13` из PPA deadsnakes
(`/usr/bin/python3.13`) или `uv python install 3.13` с
`UV_PYTHON_INSTALL_DIR` под `/opt`.

Команды ниже выполняются от root (`sudo -i`).

### 2.1 Пользователь и база `assist`

```sh
useradd --system --user-group --no-create-home --home-dir /nonexistent \
  --shell /usr/sbin/nologin sqlplus
sudo -u postgres createuser sqlplus
sudo -u postgres createdb --owner=sqlplus --encoding=UTF8 \
  --locale-provider=icu --icu-locale=und --locale=C --template=template0 assist
```

Локаль ICU `und` обязательна: на ней держатся регистронезависимая
уникальность login и имён (в том числе кириллицы) и порядок каталога
([DATA_MODEL.md](DATA_MODEL.md), «Локаль базы assist»). Локаль готовой
базы не меняется, её можно только пересоздать с переносом данных.

Процесс входит в `assist` через socket по peer-аутентификации: строка
`local all all peer` из `pg_hba.conf` пакета Ubuntu пускает пользователя ОС
`sqlplus` под ролью `sqlplus` без пароля. Если `assist` на другом сервере,
роли нужен пароль SCRAM, а в строке подключения — `sslmode=verify-full` и
`sslrootcert=`. Пароль держите в pgpass (0600, владелец `sqlplus`, вне
`/home` и `/root`), путь к нему — строкой `PGPASSFILE=` в файле настроек.

### 2.2 Зависимости API и сборка web

```sh
cd /opt/sqlplus/api
UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --compile-bytecode \
  --python /usr/bin/python3.13
cd /opt/sqlplus/web
npm ci --ignore-scripts
npm run build
```

- `--frozen` ставит ровно версии из `uv.lock`: их закрепляют license policy
  и снимок поставки ([LICENSES.md](LICENSES.md)).
- `UV_PYTHON_DOWNLOADS=never` и `--python` не дают uv скачать свой Python
  в домашний каталог root. Проверка: `readlink -f /opt/sqlplus/api/.venv/bin/python`
  указывает вне `/home` и `/root`, а
  `runuser -u sqlplus -- /opt/sqlplus/api/.venv/bin/python --version`
  печатает `Python 3.13.x`.
- `--ignore-scripts`: npm под root не выполняет lifecycle-скрипты
  зависимостей. В lock такой скрипт есть только у `fsevents`, и тот нужен
  только на macOS.
- Выпуск собирают из чистого clone тега со сверкой commit и записывают
  манифест `tools/provenance.py` — правило в
  [s14a-supply.md](../s14a-supply.md), «Доработка по ревью». `uv sync` здесь
  собирает пакет SQLplus из checkout сам: build-зависимости он берёт без
  hash-закрепления `api/build-constraints.txt`, флага для них у `uv sync`
  нет.

### 2.3 Настройки и ключ

```sh
install -d -m 0750 -o root -g sqlplus /etc/sqlplus
test -e /etc/sqlplus/sqlplus.env || install -m 0640 -o root -g sqlplus \
  /opt/sqlplus/deploy/sqlplus.env.example /etc/sqlplus/sqlplus.env
/opt/sqlplus/api/.venv/bin/python - /etc/sqlplus/sqlplus.env <<'EOF'
import re, secrets, sys
path = sys.argv[1]
with open(path, encoding="utf-8") as stream:
    text = stream.read()
line = "SQLPLUS_SECRET_KEY=" + secrets.token_urlsafe(32)
text, count = re.subn(r"(?m)^SQLPLUS_SECRET_KEY=$", lambda _: line, text)
if count != 1:
    sys.exit("sqlplus.env: no empty SQLPLUS_SECRET_KEY= line; the file is unchanged")
with open(path, "w", encoding="utf-8") as stream:
    stream.write(text)
EOF
```

Ключ создаёт и вписывает в файл один процесс Python. Значения нет ни в
аргументах команд, которые другие пользователи сервера видят в списке
процессов, ни на экране. Владелец и права файла остаются прежними.
Повторный запуск всего блока ничего не портит: файл, который уже есть,
шаблоном не заменяется, а ключ в нём не перезаписывается — Python выходит
с сообщением.

Затем откройте `/etc/sqlplus/sqlplus.env` редактором. Каждая переменная
описана в самом файле.

| переменная | значение в этой раскладке |
|---|---|
| `SQLPLUS_DATABASE_URL` | `postgresql:///assist?host=/var/run/postgresql` |
| `SQLPLUS_SECRET_KEY` | уже записан командой выше |
| `SQLPLUS_PUBLIC_ORIGIN` | `https://<имя>` — то же имя, что в `server_name` nginx (§2.6) |
| `SQLPLUS_WEB_ROOT` | `/opt/sqlplus/web/dist` (уже в примере) |
| `SQLPLUS_TARGET_PASSWORD_<ИМЯ>` | по переменной на каждую цель с секретом из env ([ADMIN.md](ADMIN.md)) |

Сразу сохраните копию ключа вне хоста, например в менеджере паролей, с
пометкой версии (по умолчанию 1). Резервная копия `assist` без этого ключа
бесполезна (§7, §8). Других переменных в файл не добавляйте, кроме
`PGPASSFILE`: libpq применяет переменные `PG*` и к подключениям к целям
([api/README.md](../api/README.md)).

### 2.4 Схема `assist` и первый администратор

CLI запускается от пользователя `sqlplus` с тем же файлом настроек, что и
сервис:

```sh
as_sqlplus() {
  systemd-run --quiet --uid=sqlplus --gid=sqlplus --pty --wait --collect \
    -p EnvironmentFile=/etc/sqlplus/sqlplus.env "$@"
}
as_sqlplus /opt/sqlplus/api/.venv/bin/alembic -c /opt/sqlplus/api/alembic.ini upgrade head
as_sqlplus /opt/sqlplus/api/.venv/bin/sqlplus admin create --login admin \
  --display-name 'Администратор'
```

Пароль `admin create` спрашивает дважды. Политика — от 15 до 1024
символов. Остальных пользователей создаёт администратор в интерфейсе
([ADMIN.md](ADMIN.md)).

### 2.5 Юниты

```sh
install -m 0644 /opt/sqlplus/deploy/systemd/*.service \
  /opt/sqlplus/deploy/systemd/*.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now sqlplus.service \
  sqlplus-{reap,purge,revisions,backup,alerts,metrics}.timer
```

`sqlplus.service` запускает `sqlplus serve --host 127.0.0.1 --port 8000`.
SIGTERM получает только главный процесс: он 30 секунд даёт runs
закончиться, отменяет оставшиеся и закрывает соединения. Код укладывает
всю остановку в 44 секунды; SIGKILL приходит через 60 секунд, если процесс
ещё жив. Пул `assist` открывается лениво: сервис стартует и тогда, когда
PostgreSQL ещё не готов, а `/health/ready` отвечает 503, пока база
недоступна.

Что запускают таймеры — §9. Юнит таймера, который упал, вызывает
уведомитель `sqlplus-notify@.service`; проверьте его сразу после установки
(§9.1).

Все юниты стоят после `postgresql.service` только порядком: при выключении
хоста SQLplus останавливается раньше кластера, и api успевает записать
итоги runs. В Ubuntu кластер `postgresql@16-main.service` стоит перед
`postgresql.service`. Если `assist` на этом хосте запускает другой юнит,
назовите его всем юнитам SQLplus:

```sh
for unit in sqlplus sqlplus-{reap,purge,revisions,backup,alerts,metrics}; do
  mkdir -p /etc/systemd/system/$unit.service.d
  printf '[Unit]\nAfter=<юнит кластера>\n' > /etc/systemd/system/$unit.service.d/cluster.conf
done
systemctl daemon-reload
```

### 2.6 nginx и TLS

```sh
install -d -m 0755 /etc/ssl/sqlplus
install -m 0644 fullchain.pem /etc/ssl/sqlplus/fullchain.pem
install -m 0600 privkey.pem /etc/ssl/sqlplus/privkey.pem
sed 's/sqlplus\.example\.com/<имя>/g' /opt/sqlplus/deploy/nginx/sqlplus.conf \
  > /etc/nginx/conf.d/sqlplus.conf
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
```

nginx — единственный вход: терминирует TLS, переводит HTTP на HTTPS и
проксирует всё в `127.0.0.1:8000`. Своих заголовков ответа он не добавляет,
поэтому профиль заголовков API и shell, включая HSTS, остаётся
единственным. Обязательное ограничение частоты `POST /api/v1/auth/login`
([SECURITY.md](SECURITY.md) §5.1) задано в самом примере: с одного адреса
6 запросов проходят сразу, дальше 10 в минуту, остальные получают 429.
В access log пишется путь без query string: в query лежат параметры
отчётов.

## 3. Локальная установка

Один процесс на `127.0.0.1` для одного человека. nginx здесь нет, и
ограничения частоты входа тоже нет: процесс не принимает подключения
извне. Для команды пользователей нужен §2.

Команды — из корня checkout, shell POSIX (macOS, Linux). Отличия Windows —
в конце раздела. `<порт>` и `<суперпользователь>` — ваш кластер
PostgreSQL 16.

### 3.1 Роль и база `assist`

```sh
createuser --host=localhost --port=<порт> --username=<суперпользователь> --pwprompt sqlplus
createdb --host=localhost --port=<порт> --username=<суперпользователь> --owner=sqlplus \
  --encoding=UTF8 --locale-provider=icu --icu-locale=und --locale=C \
  --template=template0 assist
```

Пароль роли запишите в pgpass строкой
`localhost:<порт>:*:sqlplus:<пароль>`: файл `~/.pgpass` с правами 0600
(на Windows — `%APPDATA%\postgresql\pgpass.conf`). `*` вместо имени базы
нужен для копии `assist_rehearsal` (§6). В строку подключения пароль не
кладут.

### 3.2 Зависимости и сборка

```sh
uv sync --directory api --frozen --no-dev
(cd web && npm ci --ignore-scripts && npm run build)
```

### 3.3 Настройки

Ключ создаётся один раз и хранится вместе с остальными настройками в файле,
который читаете только вы:

```sh
umask 077
mkdir -p ~/.config/sqlplus
key=$(api/.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')
cat > ~/.config/sqlplus/env <<EOF
export SQLPLUS_DATABASE_URL='postgresql://sqlplus@localhost:<порт>/assist'
export SQLPLUS_SECRET_KEY='$key'
export SQLPLUS_PUBLIC_ORIGIN='http://localhost:8000'
export SQLPLUS_WEB_ROOT='$PWD/web/dist'
EOF
unset key
. ~/.config/sqlplus/env
```

Новый ключ при каждом запуске не генерируйте: секреты подключений,
сохранённые с прежним ключом, перестанут открываться.

### 3.4 Схема и первый администратор

```sh
api/.venv/bin/alembic -c api/alembic.ini upgrade head
api/.venv/bin/sqlplus admin create --login admin --display-name 'Администратор'
```

### 3.5 Запуск

```sh
api/.venv/bin/sqlplus serve --host 127.0.0.1 --port 8000
```

Откройте `http://localhost:8000`, а не `http://127.0.0.1:8000`. Cookie
сессии помечена `Secure`, и по обычному HTTP браузер принимает её только
для имени `localhost`. Остановка — Ctrl+C: процесс так же даёт runs
30 секунд и завершается. Если процесс был убит, перед следующей работой
выполните `api/.venv/bin/sqlplus maintenance reap` (§9).

### 3.6 Windows

- Настройки — переменные PowerShell: `$env:SQLPLUS_DATABASE_URL = '...'`
  и так далее, или переменные пользователя Windows. Ключ создаётся той же
  командой через `api\.venv\Scripts\python.exe -c ...`.
- Исполняемые файлы — `api\.venv\Scripts\alembic.exe` и
  `api\.venv\Scripts\sqlplus.exe`.
- Остановка — Ctrl+C или Ctrl+Break.

## 4. Проверка установки

1. `curl -fsS http://127.0.0.1:8000/health/ready` возвращает
   `{"status":"ready","checks":{"assist":"ok","migrations":"ok"}}`.
   Ответ 503 перечисляет, что не готово: `assist` недоступна или ревизия
   схемы не та ([api/README.md](../api/README.md), «Run»).
2. Администратор входит через форму входа и видит каталог.
3. Сервер: `systemctl status sqlplus.service`,
   `systemctl list-timers 'sqlplus-*'`, через nginx —
   `curl -fsS https://<имя>/health/ready`.

На этом установка закончена; часы `M-INSTALL` останавливаются здесь.
Подключение к цели, права и первый отчёт настраиваются уже в интерфейсе:
[ADMIN.md](ADMIN.md) и [AUTHORING.md](AUTHORING.md).

## 5. Обновление версии

1. Сделайте резервную копию `assist`:
   `systemctl start sqlplus-backup.service` (§7.2).
2. Если в новой версии есть новые ревизии Alembic, отрепетируйте их на
   копии (§6).
3. Остановите таймеры и сервис:
   `systemctl stop sqlplus-{reap,purge,revisions,backup,alerts,metrics}.timer sqlplus.service`.
   Таймер алертов, оставленный включённым, сообщит об остановленном api.
4. Обновите код и зависимости:
   `git -C /opt/sqlplus fetch --tags && git -C /opt/sqlplus checkout <тег>`,
   затем команды §2.2.
5. Примените миграции командой из §2.4:
   `as_sqlplus /opt/sqlplus/api/.venv/bin/alembic -c /opt/sqlplus/api/alembic.ini upgrade head`.
6. Обновите юниты из `deploy/systemd/` (§2.5), если они изменились, и
   выполните `systemctl daemon-reload`.
7. Запустите сервис и таймеры:
   `systemctl start sqlplus.service sqlplus-{reap,purge,revisions,backup,alerts,metrics}.timer`.
   Проверьте по §4.

Сборка web читается один раз при старте: после `npm run build` и после
`uv sync` нужен перезапуск сервиса.

Откат: `alembic downgrade <ревизия прежней версии>` выполняют кодом новой
версии, потому что сценарий downgrade есть только в нём. После этого
переключаются на прежний тег. Если сомневаетесь, восстановите копию из шага 1
(§7.3).

## 6. Репетиция миграций на копии

Репетиция проходит на копии `assist` новым кодом. Рабочая база в ней не
участвует, и сервис можно не останавливать:

```sh
install -d -m 0700 -o sqlplus -g sqlplus /var/backups/sqlplus
runuser -u sqlplus -- pg_dump --format=custom --file=/var/backups/sqlplus/rehearsal.dump \
  'postgresql:///assist?host=/var/run/postgresql'
sudo -u postgres createdb --owner=sqlplus --encoding=UTF8 \
  --locale-provider=icu --icu-locale=und --locale=C --template=template0 assist_rehearsal
runuser -u sqlplus -- pg_restore --no-owner --exit-on-error \
  --dbname='postgresql:///assist_rehearsal?host=/var/run/postgresql' \
  /var/backups/sqlplus/rehearsal.dump

git -C /opt/sqlplus worktree add /opt/sqlplus-next <новый тег>
(cd /opt/sqlplus-next/api && UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev \
  --python /usr/bin/python3.13)
rehearse() {
  runuser -u sqlplus -- env \
    SQLPLUS_DATABASE_URL='postgresql:///assist_rehearsal?host=/var/run/postgresql' \
    /opt/sqlplus-next/api/.venv/bin/alembic -c /opt/sqlplus-next/api/alembic.ini "$@"
}
rehearse current
rehearse upgrade head
rehearse downgrade -1
rehearse upgrade head
rehearse current

sudo -u postgres dropdb assist_rehearsal
git -C /opt/sqlplus worktree remove /opt/sqlplus-next
rm /var/backups/sqlplus/rehearsal.dump
```

Каждая команда должна завершиться с кодом 0, а последний `current` —
показать head новой версии. Этой же копией заодно проверяется резервная
копия (§7).

Локально (§3) — то же из корня checkout, роль и порт из §3.1:

```sh
. ~/.config/sqlplus/env
pg_dump --format=custom --file=rehearsal.dump "$SQLPLUS_DATABASE_URL"
createdb --host=localhost --port=<порт> --username=<суперпользователь> --owner=sqlplus \
  --encoding=UTF8 --locale-provider=icu --icu-locale=und --locale=C \
  --template=template0 assist_rehearsal
pg_restore --no-owner --exit-on-error \
  --dbname='postgresql://sqlplus@localhost:<порт>/assist_rehearsal' rehearsal.dump

git worktree add ../sqlplus-next <новый тег>
uv sync --directory ../sqlplus-next/api --frozen --no-dev
rehearse() {
  SQLPLUS_DATABASE_URL='postgresql://sqlplus@localhost:<порт>/assist_rehearsal' \
    ../sqlplus-next/api/.venv/bin/alembic -c ../sqlplus-next/api/alembic.ini "$@"
}
rehearse current
rehearse upgrade head
rehearse downgrade -1
rehearse upgrade head
rehearse current

dropdb --host=localhost --port=<порт> --username=<суперпользователь> assist_rehearsal
git worktree remove ../sqlplus-next
rm rehearsal.dump
```

## 7. Резервная копия и восстановление

### 7.1 Что хранить

| что | где | без этого |
|---|---|---|
| база `assist` | файл `pg_dump --format=custom`, ежедневно (`/var/lib/sqlplus/backups`, §7.2), копия вне хоста | отчёты, ревизии, пользователи, права, подключения и журнал запусков потеряны |
| экспорт ревизий | Git `/var/lib/sqlplus/revisions`, ежедневно (§9), копия вне хоста | ревизии, запечатанные после dump, не вернуть |
| ключ секретов и его версия | вне хоста, отдельно от копий базы | конверты секретов в копии не открываются (§8) |
| прежние ключи | пока жива хоть одна копия, сделанная с ними | старую копию нельзя восстановить |
| `/etc/sqlplus/sqlplus.env` | вне хоста, как секрет: в нём ключ | |
| пароли целей `SQLPLUS_TARGET_PASSWORD_*` | там же | подключения с секретом из env не открываются |
| сертификат TLS и его ключ | по правилам вашего CA | |

Цели SQLplus не копирует: это ваши базы с вашим собственным бэкапом.
Ориентиры: RPO 24 часа (копия раз в сутки), RTO 2 часа (восстановление на
чистом кластере по §7.3).

### 7.2 Резервная копия

Копию делает `sqlplus-backup.timer` (§2.5) раз в сутки; ночь, когда хост
был выключен, догоняется сразу после загрузки. `pg_dump --format=custom`
пишет `/var/lib/sqlplus/backups/assist-<время UTC>.dump` (0600, владелец
`sqlplus`), из этих файлов остаются 14 последних. Внеочередная копия,
например перед обновлением:

```sh
systemctl start sqlplus-backup.service
ls -l /var/lib/sqlplus/backups
```

`pg_dump` получает `SQLPLUS_DATABASE_URL` в командной строке, а её видит
любой пользователь хоста. Поэтому пароля в строке нет: peer или pgpass
(§2.1). `pg_dump` должен быть той же основной версии, что и сервер, или
новее. В файле есть конверты секретов, но нет ни ключа, ни открытых
секретов. Копию переносите вне хоста своим средством. Свежая ли копия,
проверяйте каждый день: [OPS.md](OPS.md), «Ночной dump».

### 7.3 Восстановление на чистом кластере

1. Поставьте PostgreSQL 16 и создайте роль и базу, как в §2.1. Если
   SQLplus на хосте уже установлен, остановите его таймеры, как в §5 шаг
   3: ночной dump недовосстановленной базы вытеснил бы хорошую копию.
   Запустите их после шага 6.
2. Восстановите файл:

   ```sh
   runuser -u sqlplus -- pg_restore --no-owner --exit-on-error \
     --dbname='postgresql:///assist?host=/var/run/postgresql' <файл>.dump
   ```

3. Положите `/etc/sqlplus/sqlplus.env` с тем ключом и той версией ключа,
   которые действовали в момент копии.
4. Если код новее копии, выполните `upgrade head` (§2.4). Иначе
   `alembic current` должен показать head.
5. До запуска сервиса отзовите все сессии из копии:
   `as_sqlplus /opt/sqlplus/api/.venv/bin/sqlplus sessions revoke-all`.
   Иначе cookie, который отозвали уже после копии, снова пройдёт
   проверку, пока сессия не истечёт.
6. Закройте вход всем, кроме себя, запустите сервис и проверьте по §4. В
   `/admin/connections` проверьте подключение с локальным секретом:
   проверка проходит, только если ключ подошёл. Если после копии кого-то
   деактивировали, отзывали права или сбрасывали пароли, повторите это и
   только затем откройте вход. Как закрыть и открыть вход в nginx —
   [OPS.md](OPS.md), runbook «`assist` недоступен», «Восстановление из
   dump».

С другим ключом сервис стартует, но подключения с локальным секретом не
открываются, пока не задан ключ этой копии: проверка подключения отвечает
503 `secrets.unavailable`. Восстановленную копию со старым ключом переводят
на текущий ключ ротацией (§8.2).

### 7.4 Локальная установка

Копия — из корня checkout, в каталог, который читаете только вы:

```sh
. ~/.config/sqlplus/env
mkdir -p -m 0700 ~/sqlplus-backups
pg_dump --format=custom \
  --file=$HOME/sqlplus-backups/assist-$(date -u +%Y%m%dT%H%M%SZ).dump \
  "$SQLPLUS_DATABASE_URL"
```

Восстановление — шаги §7.3 с локальными командами:

1. На чистом кластере создайте роль и базу по §3.1. Если порт другой,
   поправьте его в pgpass и в `SQLPLUS_DATABASE_URL`.
2. Верните `~/.config/sqlplus/env` с ключом и версией ключа этой копии и
   выполните `. ~/.config/sqlplus/env`.
3. `pg_restore --no-owner --exit-on-error --dbname="$SQLPLUS_DATABASE_URL" <файл>.dump`.
4. `api/.venv/bin/alembic -c api/alembic.ini current` показывает head, иначе
   `upgrade head`.
5. `api/.venv/bin/sqlplus sessions revoke-all`.
6. Запуск по §3.5, проверка по §4 и проверка подключения с локальным
   секретом в `/admin/connections`.

## 8. Ключ секретов

### 8.1 Хранение

`SQLPLUS_SECRET_KEY` — 32 случайных байта, из них выводится ключ конвертов
(HKDF), сам ключ нигде в базе не хранится. Он лежит только в файле
настроек и в копии вне хоста. В Git ему не место: secret scan
(`tools/secret_scan.py`) отклоняет присваивание `SQLPLUS_SECRET_KEY` и
`SQLPLUS_TARGET_PASSWORD_*` со значением. Секреты из env
(`SQLPLUS_TARGET_PASSWORD_*`) этим ключом не шифруются.

### 8.2 Ротация

Плановая ротация, при смене администратора или по подозрению на утечку:

```sh
systemctl stop sqlplus-{reap,purge,revisions,backup,alerts,metrics}.timer sqlplus.service
install -d -m 0700 -o sqlplus -g sqlplus /var/backups/sqlplus
runuser -u sqlplus -- pg_dump --format=custom \
  --file=/var/backups/sqlplus/assist-before-rotate.dump \
  'postgresql:///assist?host=/var/run/postgresql'
umask 077
printf 'SQLPLUS_NEW_KEY=%s\n' \
  "$(/opt/sqlplus/api/.venv/bin/python -c 'import secrets; print(secrets.token_urlsafe(32))')" \
  > /etc/sqlplus/rotate.env
as_sqlplus -p EnvironmentFile=/etc/sqlplus/rotate.env \
  /opt/sqlplus/api/.venv/bin/sqlplus secrets rotate \
  --new-key-version <N> --new-key-env SQLPLUS_NEW_KEY
```

`<N>` — следующая версия: больше текущей `SQLPLUS_SECRET_KEY_VERSION` и
любой версии в базе. Сервис на время ротации остановлен: процесс со
старым ключом после неё не откроет ни одного конверта и откажется их
писать. Maintenance lock команда берёт без ожидания: если в этот момент
кто-то пишет секрет, она сразу выходит с `maintenance lock is held`.
Перешифрование идёт одной транзакцией: ошибка до commit ничего в базе не
меняет, старый ключ остаётся рабочим. При успехе команда печатает
`rotated key_version <старая> -> <N>: connections=… extensions=…`.

Сообщение `committed, but the control decrypt with the new key failed`
значит другое: commit прошёл, и конверты в базе уже под версией `<N>`.
Старый ключ к ним не подходит. Не повторяйте ротацию и не возвращайте
прежний env: сохраните ключ из `rotate.env` и выполните шаги 1–3 ниже.
Если подключение с локальным секретом на шаге 3 не открывается,
остановите сервис и восстановите копию `assist-before-rotate.dump` по §7.3
со старым ключом.

После успеха:

1. В `/etc/sqlplus/sqlplus.env` замените `SQLPLUS_SECRET_KEY` значением из
   `rotate.env` и задайте `SQLPLUS_SECRET_KEY_VERSION=<N>`; затем
   `shred -u /etc/sqlplus/rotate.env`.
2. Сохраните новый ключ вне хоста с пометкой версии.
3. Запустите сервис и таймеры, проверьте подключение с локальным
   секретом, сразу сделайте новую копию (§7.2).

Ротация заодно отзывает все выданные ссылки сброса пароля.

### 8.3 Вывод старого ключа

Старый ключ открывает только копии, сделанные до ротации. Держите его
рядом с ними, с пометкой версии, пока жива хоть одна такая копия. После
удаления последней из них уничтожьте все экземпляры старого ключа.

Если ключ скомпрометирован, сначала сделайте ротацию. Затем удалите копии,
сделанные со старым ключом, или восстановите каждую нужную в отдельной
базе и переведите её на новый ключ. И смените пароли целей, хранившиеся
локальными секретами: тот, у кого был старый ключ и любая копия, их
открывает. Порядок действий описан в runbook [OPS.md](OPS.md).

## 9. Обслуживание по расписанию

| юнит | когда | команда | что делает |
|---|---|---|---|
| `sqlplus-reap.timer` | каждые 5 минут | `sqlplus maintenance reap` | переводит в `aborted` runs, чей deadline прошёл, а процесс упал или был убит |
| `sqlplus-purge.timer` | раз в сутки; пропущенный день — после загрузки | `sqlplus maintenance purge --batch-size 1000 --max-batches 100` | удаляет завершённые runs старше 180 дней и сессии старше 30 дней после истечения |
| `sqlplus-revisions.timer` | раз в сутки; пропущенный день — после загрузки | `sqlplus revisions export-all`, затем `git commit` | выгружает запечатанные ревизии в локальный Git `/var/lib/sqlplus/revisions`; commit — только если что-то изменилось |
| `sqlplus-backup.timer` | раз в сутки; пропущенная ночь — после загрузки | `pg_dump --format=custom` | копия `assist`, 14 последних (§7.2) |
| `sqlplus-alerts.timer` | каждые 5 минут; пропущенный проход не догоняется | `sqlplus maintenance alerts` | алерты из [OPS.md](OPS.md); падает, если хоть один не `ok` |
| `sqlplus-metrics.timer` | каждые 15 минут; пропущенный проход не догоняется | `sqlplus maintenance metrics --window-minutes 15` | пишет в журнал счётчики runs за 15 минут ([OPS.md](OPS.md)) |

Сроки хранения — таблица `retention_policy` в `assist`. Ревизии, события
публикации и записи экспорта в Git не удаляются никогда. Сколько удалит
следующий проход, показывает `sqlplus maintenance purge --dry-run`. Формат
вывода описан в [API.md](API.md), «Maintenance CLI».

Репозиторий экспорта принадлежит `sqlplus`: смотрите его как
`sudo -u sqlplus git -C /var/lib/sqlplus/revisions log` (от root git
откажет из-за чужого владельца). Remote и push юнит не настраивает: копию
вне хоста делайте своим средством, как и копию dump.

Локально таймеров нет. Ту же работу выполняет cron (или планировщик
заданий Windows):

```text
*/5 * * * * . $HOME/.config/sqlplus/env && <checkout>/api/.venv/bin/sqlplus maintenance reap > /dev/null
17 3 * * *  . $HOME/.config/sqlplus/env && <checkout>/api/.venv/bin/sqlplus maintenance purge
```

### 9.1 Уведомитель

Юнит таймера, который завершился ошибкой или не уложился в свой
`TimeoutStartSec=`, через `OnFailure=` запускает
`sqlplus-notify@<имя юнита>.service`. Уведомитель из примера пишет статус
упавшего юнита вместе с последними 12 строками его журнала в journald, с
тегом `sqlplus-alert` и приоритетом `crit`. Замените в нём `systemd-cat`
своей почтой или webhook. Он работает от root, без файла настроек и с тем
же hardening, что и остальные юниты. Почта через SMTP-relay и webhook под
ним работают, а локальный MTA, которому нужны setgid-помощник и запись в
спул, — нет.

Проверка после установки и после каждой замены команды:

```sh
systemctl stop sqlplus.service
systemctl start sqlplus-alerts.service   # ошибка ожидаема: api остановлен
journalctl -t sqlplus-alert -n 20 --no-pager
systemctl start sqlplus.service
```

Через несколько секунд после второй команды `journalctl` показывает статус
`sqlplus-alerts.service`: алерт `assist_unavailable` в состоянии `firing`,
`checks.api` — `unavailable`. Пока алерт горит, уведомление повторяется на
каждом проходе, раз в 5 минут ([OPS.md](OPS.md), «Алерты»). Поэтому на
время плановых работ с остановленным api останавливайте и
`sqlplus-alerts.timer`, как в §5 и §8.2.

## 10. Журналы

- Процесс пишет в stdout строки JSON о каждом запросе; на сервере их
  собирает journald (`journalctl -u sqlplus.service`). DSN, пароли,
  ключи, SQL и текст исключений в журнал не попадают.
- nginx пишет `/var/log/nginx/sqlplus-access.log` в JSON: путь без query
  string, статус, длительность, `trace_id` ответа. `sqlplus-error.log` —
  только уровень `crit`: на уровне `error` nginx цитирует строку запроса
  вместе с query.
- Уведомитель пишет записи с тегом `sqlplus-alert`:
  `journalctl -t sqlplus-alert` (§9.1).
- Метрики, алерты и runbooks — [OPS.md](OPS.md).

## 11. Ограничения примера

- За балансировщиком задайте в nginx `set_real_ip_from` и
  `real_ip_header`. Иначе лимит входа считается по адресу балансировщика,
  один на всех.
- Офис за одним NAT делит один лимит: 10 входов в минуту на всех.
- Пример слушает только IPv4. Прежде чем добавить `listen [::]:443`,
  переключите ключ зоны лимита на префикс /64: у одного клиента IPv6
  целый /64.
- Адрес клиента в access log хранится столько, сколько его держит
  logrotate пакета nginx (в Ubuntu — 14 дней).
- Собственные ответы nginx (429, 502, 504) идут без профиля заголовков API.
- Уведомитель из примера пишет только в журнал этого хоста. Чтобы о сбое
  узнали, замените его команду (§9.1) или отправляйте записи с тегом
  `sqlplus-alert` дальше своим сборщиком журналов.
- HTTP/2, `MemoryDenyWriteExecute=`, `PrivateUsers=` и `ProcSubset=` не
  включены до проверки входа, потоков и отмены под ними на реальном хосте.
