# Среда PostgreSQL 16 для SQLplus (S0b)

Две машины, один набор скриптов. Кода продукта (`api/`, `web/`) нет. Пароли в git не входят.

## Что где стоит

| | Windows (разработка) | iMac (чистые прогоны) |
|---|---|---|
| ОС | Windows 11 Home 25H2, Intel Core Ultra 5 125H, ~16 GB | macOS 13.7.8, Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz, 8 GiB (`hw.memsize=8589934592`), system python3 3.9.6 |
| Дистрибутив | EDB PostgreSQL **16.15-2**, служба `postgresql-x64-16` | Postgres.app **v2.9.6** (PG 16.15), кластер `var-16-sqlplus` |
| Порт | **5432** | **5433** (если свободен; иначе первый свободный из 5433–5437). Предустановленный PG14 не трогаем и порт его не занимаем |
| Каталог данных | `C:\Program Files\PostgreSQL\16\data` | `$HOME/Library/Application Support/Postgres/var-16-sqlplus` |
| Бинарники | `C:\Program Files\PostgreSQL\16\bin` | `/Applications/Postgres.app/Contents/Versions/16/bin` (запасной путь: `~/Applications/Postgres.app/...`) |
| Роли | `postgres` (суперпользователь), `assist_app` (LOGIN, владелец `assist`), `northwind_ro` (LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION) | те же |
| Базы | `assist` (OWNER `assist_app`, UTF8), `northwind` (UTF8) | те же |
| Пароли | `%APPDATA%\postgresql\pgpass.conf` (`C:\Users\uedom\AppData\Roaming\postgresql\pgpass.conf`) | `~/.pgpass` (режим 600) |

На iMac уже крутится чужой PostgreSQL 14 (EDB, `/Applications/PostgreSQL 14`) и прод-бот `~/atv2`. Скрипт `install_pg_macos.sh` его не останавливает, не перезапускает, не меняет `pg_hba` и data dir.

## Установщики (закреплённые URL и SHA-256)

Windows EDB 16.15-2:

- URL: `https://get.enterprisedb.com/postgresql/postgresql-16.15-2-windows-x64.exe`
- размер: 366 835 832 байт
- SHA-256: `378b35a317ae6c96aaf37af2f81652ccc15dd6fdae31e17ef5ef20b6adf442d8`
- снято 2026-09-11 на этой машине после HTTP-скачивания в `%TEMP%`

macOS Postgres.app v2.9.6 (только 16):

- URL: `https://github.com/PostgresApp/PostgresApp/releases/download/v2.9.6/Postgres-2.9.6-16.dmg`
- размер: 112 949 293 байт
- SHA-256: `2689dc64d6a02e0a66e4585616919060d8fbf5bb06886fccc05b7f87638bf081`
- снято 2026-09-11 на Windows после HTTP-скачивания в `%TEMP%`
- на iMac те же размер и SHA-256 напечатал только прогон 1 `install_pg_macos.sh` (скачал DMG и скопировал Postgres.app в `/Applications`); прогон 2 DMG не качал — ветка «уже установлен»

Для dev — только эти сборки 16; другой дистрибутив и Docker не используем. Исключение — кластеры 17 и 18 матрицы S13 (решение владельца 2026-10-28), раздел «Матрица PostgreSQL 17/18». Если закреплённая ссылка не скачивается — в этот файл пишется точная ошибка и работа останавливается.

## Пароли

Генерируются при первой установке, пишутся **только** в pgpass:

- Windows: `%APPDATA%\postgresql\pgpass.conf` (каталог создаётся скриптом)
- macOS: `~/.pgpass`, `chmod 600`; существующие строки (в том числе от PG14) не затираются, только upsert наших `host:port:db:user`

Формат libpq: `хост:порт:база:пользователь:пароль`. Для `postgres` база `*`, для `assist_app` — `assist`, для `northwind_ro` — `northwind`. Дублируются `localhost` и `127.0.0.1`.

Не печатать, не коммитить, не класть в `.env`. В `.gitignore` уже есть `pgpass.conf` и `*.pgpass`.

На macOS `install_pg_macos.sh` пишет `~/.pgpass` **до** `initdb`: если потом `pg_ctl`/`pg_isready` упадут, повторный запуск возьмёт тот же пароль, а не сгенерирует новый. Если каталог `var-16-sqlplus` уже есть (`PG_VERSION`), а строки суперпользователя `localhost:<порт>:*:postgres:` в `~/.pgpass` нет — скрипт останавливается с ERROR и не трогает кластер. Два выхода: восстановить строку в `~/.pgpass` или удалить **наш** data dir (`$HOME/Library/Application Support/Postgres/var-16-sqlplus`). Data dir PostgreSQL 14 не трогать. Временный `--pwfile` для `initdb` снимается и при ошибке.

На Windows `install_pg_windows.ps1` пишет `%APPDATA%\postgresql\pgpass.conf` **до** запуска установщика. Если служба `postgresql-x64-16` уже есть, а строки суперпользователя в pgpass нет — ERROR без сброса пароля и без правок `pg_hba`. Два выхода: восстановить строки в pgpass или переустановить сознательно.

## Как запускать

Из корня репозитория. Скрипты идемпотентны.

### Windows (эта машина, оболочка с правами администратора)

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File env\install_pg_windows.ps1
```

Если служба `postgresql-x64-16` уже есть — скрипт только поднимает её в Running: не меняет пароли, `pg_hba`, `postgresql.conf` и не перезапускает службу ради учётных данных. Нет строки суперпользователя в pgpass — ERROR с двумя выходами (восстановить строки в pgpass или переустановить сознательно). Пароли первой установки пишутся в pgpass **до** запуска установщика.

Затем роли и базы (пароли читаются из pgpass, в командную строку чата их не копировать):

```powershell
python -c @"
import os
import subprocess
import sys
from pathlib import Path

p = Path(os.environ['APPDATA']) / 'postgresql' / 'pgpass.conf'

def pw(user, db='*'):
    for line in p.read_text(encoding='utf-8').splitlines():
        if not line or line.startswith('#'):
            continue
        h, port, d, u, password = line.split(':', 4)
        if h == 'localhost' and u == user and (db == '*' or d == db):
            return password
    raise SystemExit('missing ' + user)

psql = r'C:\Program Files\PostgreSQL\16\bin\psql.exe'
env = os.environ.copy()
env['PGPASSWORD'] = pw('postgres')

def run_psql(args):
    # subprocess.run + exit code only: check_call traceback would print argv
    # (it carries -v assist_pw= / ro_pw=).
    proc = subprocess.run(args, env=env)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)

run_psql(
    [
        psql,
        '-X',
        '-h',
        'localhost',
        '-p',
        '5432',
        '-U',
        'postgres',
        '-d',
        'postgres',
        '-v',
        'ON_ERROR_STOP=1',
        '-v',
        'assist_pw=' + pw('assist_app', 'assist'),
        '-v',
        'ro_pw=' + pw('northwind_ro', 'northwind'),
        '-f',
        r'D:\SQLplus\env\pg_init.sql',
    ]
)
run_psql(
    [
        psql,
        '-X',
        '-h',
        'localhost',
        '-p',
        '5432',
        '-U',
        'postgres',
        '-d',
        'northwind',
        '-v',
        'ON_ERROR_STOP=1',
        '-f',
        r'D:\SQLplus\env\pg_grants_northwind.sql',
    ]
)
"@
```

Проверка:

```powershell
python env\verify_env.py
```

`psql` ищется в PATH, затем в `C:\Program Files\PostgreSQL\16\bin`. Переопределение: `--psql`, `--host`, `--port` (по умолчанию 5432), `--superuser` (по умолчанию `postgres`).

### iMac (ssh `julia@192.168.1.133`)

С Windows:

```powershell
ssh -o BatchMode=yes -o ConnectTimeout=15 julia@192.168.1.133 "mkdir -p ~/sqlplus_env"
scp -o BatchMode=yes env/install_pg_macos.sh env/pg_init.sql env/pg_grants_northwind.sql env/verify_env.py env/README.md julia@192.168.1.133:~/sqlplus_env/
ssh -o BatchMode=yes julia@192.168.1.133 "cd ~/sqlplus_env && bash install_pg_macos.sh"
```

`install_pg_macos.sh` качает DMG (если нет), ставит Postgres.app в `/Applications` (если нет прав — в `~/Applications`), делает `initdb --auth=scram-sha-256 --encoding=UTF8 --locale=en_US.UTF-8` в `var-16-sqlplus`, стартует **наш** кластер через `pg_ctl` на свободном порту (предпочтительно 5433). GUI не используется.

Дальше на iMac (порт подставить тот, который напечатал установщик; обычно 5433):

```bash
cd ~/sqlplus_env
# пароли из ~/.pgpass, в историю их не echo
python3 - <<'PY'
import os
import subprocess
import sys
from pathlib import Path

candidates = (
    str(Path.home() / "Applications/Postgres.app/Contents/Versions/16/bin/psql"),
    "/Applications/Postgres.app/Contents/Versions/16/bin/psql",
)
psql = None
for candidate in candidates:
    if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
        psql = candidate
        break
if not psql:
    raise SystemExit("psql not found under Postgres.app 16")

p = Path.home() / ".pgpass"
port = os.environ.get("SQLPLUS_PGPORT", "5433")

def pw(user, db="*"):
    for line in p.read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        h, po, d, u, pw = line.split(":", 4)
        if h == "localhost" and po == port and u == user and (db == "*" or d == db):
            return pw
    raise SystemExit("missing " + user)

env = os.environ.copy()
env["PGPASSWORD"] = pw("postgres")

def run_psql(args):
    # subprocess.run + exit code only: check_call traceback would print argv
    # (it carries -v assist_pw= / ro_pw=).
    proc = subprocess.run(args, env=env)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)

run_psql(
    [
        psql,
        "-X",
        "-h",
        "localhost",
        "-p",
        port,
        "-U",
        "postgres",
        "-d",
        "postgres",
        "-v",
        "ON_ERROR_STOP=1",
        "-v",
        "assist_pw=" + pw("assist_app", "assist"),
        "-v",
        "ro_pw=" + pw("northwind_ro", "northwind"),
        "-f",
        "pg_init.sql",
    ]
)
run_psql(
    [
        psql,
        "-X",
        "-h",
        "localhost",
        "-p",
        port,
        "-U",
        "postgres",
        "-d",
        "northwind",
        "-v",
        "ON_ERROR_STOP=1",
        "-f",
        "pg_grants_northwind.sql",
    ]
)
sys.exit(0)
PY
python3 verify_env.py --port 5433
```

`verify_env.py` рассчитан на системный Python 3.9 iMac (без `match` и без аннотаций `X | Y`).

## Старт / стоп

Windows:

```powershell
Start-Service postgresql-x64-16
Stop-Service postgresql-x64-16
```

Если машина тормозит — ручной старт службы (не стартует вместе с Windows):

```powershell
sc.exe config postgresql-x64-16 start= demand
```

Вернуть автозапуск: `sc.exe config postgresql-x64-16 start= auto`. В PowerShell `sc` — алиас `Set-Content`, поэтому нужен `sc.exe`.

iMac (только наш кластер, не PG14):

```bash
BIN="/Applications/Postgres.app/Contents/Versions/16/bin"
DATA="$HOME/Library/Application Support/Postgres/var-16-sqlplus"
"$BIN/pg_ctl" -D "$DATA" -l "$DATA/server.log" -w start
"$BIN/pg_ctl" -D "$DATA" stop
```

## Матрица PostgreSQL 17/18 (S13)

Executor-тесты идут на 16, 17 и 18 на обеих машинах (ADR-001: целевые
16–18; решение владельца 2026-10-28). Кластеры 17 и 18 стоят рядом с dev 16 и
его не трогают: бинарники и данные в домашнем каталоге, свой порт, `pg_ctl`
от текущего пользователя, без службы и без `/Applications`. Порты на обеих
машинах: 17 — **5434**, 18 — **5435**. Порты 5432, 5433, 55432 и 55434
`env/pg_matrix.py` не принимает.

Архивы, сняты 2026-10-28:

| | URL | размер | SHA-256 |
|---|---|---|---|
| Windows, EDB 17.11-2 | `https://get.enterprisedb.com/postgresql/postgresql-17.11-2-windows-x64-binaries.zip` | 340 722 468 | `2f868d77832f5cbc62182a0ca57f02df14d33d85ce0d0bbaaeb0de3a7029bd2b` |
| Windows, EDB 18.6-2 | `https://get.enterprisedb.com/postgresql/postgresql-18.6-2-windows-x64-binaries.zip` | 343 811 176 | `41bb1496f60666d3745ae8a855753b877d14fa9e34667f266867635b790fc323` |
| iMac, Postgres.app v2.9.6 (17.11) | `https://github.com/PostgresApp/PostgresApp/releases/download/v2.9.6/Postgres-2.9.6-17.dmg` | 119 621 638 | `b38bb00b8c8702a568270aab85995c550f7f93d1503b818efdc5ff9a519b7168` |
| iMac, Postgres.app v2.9.6 (18.6) | `https://github.com/PostgresApp/PostgresApp/releases/download/v2.9.6/Postgres-2.9.6-18.dmg` | 122 517 005 | `9fc7d0dc08cf46dfd94bb32cbaaad81b41b37847a42d6dcb2f9fbd292813defb` |

Где лежат:

| | Windows | iMac |
|---|---|---|
| бинарники | `C:\Users\uedom\sqlplus_pg\<major>\pgsql\bin` | `~/sqlplus_pg/<major>/Postgres.app/Contents/Versions/<major>/bin` |
| данные | `C:\Users\uedom\sqlplus_pg\<major>\data` | `~/sqlplus_pg/<major>/data` |

Windows: из zip распакованы только `pgsql/bin`, `pgsql/lib` и `pgsql/share`
(без pgAdmin, StackBuilder, `doc`, `include`), после сверки SHA-256.

iMac: GitHub оттуда недоступен (`curl: (6) Could not resolve host:
github.com`, 2026-10-28), поэтому DMG скачаны на Windows, скопированы `scp`,
и SHA-256 сверен на обеих машинах. Затем `hdiutil attach -readonly -nobrowse`,
`ditto` Postgres.app в `~/sqlplus_pg/<major>/` и `hdiutil detach`. `spctl
--assess`: accepted, Notarized Developer ID (Jakob Egger). Скрипты `env/` и
`env/data/northwind.sql` скопированы в `~/sqlplus_pg/env`.

```bash
# Windows, из корня репозитория
python env/pg_matrix.py --major 17 --bin C:/Users/uedom/sqlplus_pg/17/pgsql/bin --data C:/Users/uedom/sqlplus_pg/17/data --port 5434
# iMac, system python3 3.9
/usr/bin/python3 ~/sqlplus_pg/env/pg_matrix.py --major 17 --bin ~/sqlplus_pg/17/Postgres.app/Contents/Versions/17/bin --data ~/sqlplus_pg/17/data --port 5434
# остановка — та же команда с --stop
```

`pg_matrix.py` идемпотентен. Он пишет строки pgpass для обоих хостов, причём
пароли генерирует и не печатает. Затем `initdb` (`--auth=scram-sha-256
--encoding=UTF8`, локаль как у dev 16: `English_United States.1252` на
Windows, `en_US.UTF-8` на iMac), `pg_ctl start`, `pg_init.sql` (роли, `assist`
с ICU `und`). Дальше `northwind`, `northwind_100k` и `northwind_1m` через
`build_northwind.py`; базу, у которой счётчики уже совпадают, он
пропускает. В конце — `verify_env.py --major <major>` без `--northwind` и с
ним. Есть каталог данных, но нет строки суперпользователя в pgpass — ERROR без
`initdb`, как у `install_pg_*`.

Тесты выбирают кластер двумя переменными:

```bash
SQLPLUS_TEST_ADMIN_URL=postgresql://postgres@localhost:5434/postgres SQLPLUS_TEST_PG_MAJOR=17 \
  uv run --directory api --frozen pytest -q tests/...
```

`require_postgres()` (`api/tests/pgutil.py`) требует сервер именно этой
версии, по умолчанию 16. На iMac —
`bash .myflow/orchestrator/imac_e2e.sh --pg-major=17 --api-pytest ...`:
harness поднимает кластер на время прогона и останавливает его после.

Первая находка матрицы: в PostgreSQL 17 `pg_database.daticulocale`
переименован в `datlocale`. Теперь `verify_env.py` и
`api/tests/test_locale_case_folding.py` выбирают колонку по версии сервера.

## `pg_grants_northwind.sql`

Повторно прогоняется на любой northwind-подобной базе (S0c — после загрузки и на вариантах ×100k / ×1M): `REVOKE ALL`/`TEMPORARY` на БД у `PUBLIC` и `northwind_ro`, `CONNECT` только `northwind_ro`, `USAGE`+`SELECT` на `public`, `REVOKE EXECUTE` на уже существующие функции `public` у `PUBLIC`. `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO northwind_ro`. Глобальный default `EXECUTE` у `PUBLIC` снимается **без** `IN SCHEMA`: `ALTER DEFAULT PRIVILEGES FOR ROLE <current_user> REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` (иначе новые функции останутся исполнимыми). Имя базы берётся из `current_database()`, хардкода `northwind` нет.

## Замечания по этому билду EDB 16.15-2 (Windows)

- `--help` открывает GUI и не печатает опции в консоль (таймаут). Имена флагов подтверждены самим установщиком: `--mode unattended` принимается, `--mode=unattended` — `Unknown option`. `--prefix`/`--datadir` со пробелом в `Program Files` ломает `Start-Process` (установщик видит `Files\PostgreSQL\16`); для этого билда оставлены дефолтные пути.
- `--enable-components server,commandlinetools --disable-components pgAdmin,stackbuilder`: pgAdmin не установлен; `stackbuilder.exe` всё же лежит в `bin` (часть пакета CLI).
- `initcluster.ps1` пишет `postgresql.conf` с UTF-8 BOM; postgres 16 отвергает файл (`syntax error ... line 1`). `install_pg_windows.ps1` снимает BOM перед стартом службы.
- Если служба уже есть, скрипт только поднимает её в Running. Пароли, `pg_hba` и `postgresql.conf` не трогает. Нет postgres в pgpass — ERROR (восстановить строки или переустановить сознательно), без сброса пароля. На первой установке pgpass пишется до запуска установщика.

## ICU locale for assist

`assist` создаётся с `LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C'
TEMPLATE template0 ENCODING 'UTF8'`, OWNER `assist_app`. Это обеспечивает
Unicode case-insensitive поиск, уникальность login/connection/extension names
и единый порядок каталога на Windows и macOS. API и browser tests задают
ту же локаль явно в `api/tests/pgutil.py`. PostgreSQL 16 должен иметь ICU
(EDB и Postgres.app включают `und-x-icu`). Northwind* остаются libc `C`.
`verify_env.py` читает `pg_database` и требует provider `i`, ICU locale `und`;
повторный запуск idempotent `pg_init.sql` не мигрирует существующую базу.

Locale provider существующей базы нельзя изменить на месте. Перед операцией
остановите API и другие клиенты assist. Команды ниже выполняет оператор из
корня репозитория; authentication суперпользователя — через pgpass.
На Windows `psql`, `pg_dump`, `pg_restore` находятся в
`C:\Program Files\PostgreSQL\16\bin` и могут отсутствовать в PATH. Перед
первой командой добавьте каталог в начало PATH текущей PowerShell session:

```powershell
$env:PATH = 'C:\Program Files\PostgreSQL\16\bin;' + $env:PATH
```

На macOS binaries находятся в `/Applications/Postgres.app/Contents/Versions/16/bin`
(при установке в домашний каталог — `~/Applications/Postgres.app/Contents/Versions/16/bin`),
как в разделе «### iMac …» выше; добавьте соответствующий каталог в PATH
текущей session. Здесь порт 5432; для отдельного кластера iMac замените его
на 5433 во всех командах.

### Пустая assist: пересоздание

Пустая `assist` — обычное состояние разработчика: schema живёт в throwaway
test databases. Убедитесь, что данных для сохранения нет, затем выполните
три шага:

1. Удалите только assist. Команда завершается ошибкой, пока к базе подключён
   клиент, поэтому сначала остановите API и другие клиенты:

   ```text
   psql -X -h localhost -p 5432 -U postgres -d postgres -v ON_ERROR_STOP=1 -c "DROP DATABASE assist;"
   ```

2. Выполните шаг «роли и базы» раздела «## Как запускать» для своей платформы:
   «### Windows …» или «### iMac …». Приведённый там Python launcher читает
   пароли из pgpass и запускает `env/pg_init.sql`, который создаёт assist
   заново с ICU locale. Скрипт идемпотентен: существующие роли, базы
   `northwind*` и их grants сохраняются, пароли ролей остаются равными
   значениям из pgpass.

3. Запустите проверку:

   ```powershell
   python env/verify_env.py
   ```

   На iMac из `~/sqlplus_env`: `python3 verify_env.py --port 5433`.
   Строка `PASS assist_icu_locale` подтверждает результат.

### Assist с данными: dump, новая ICU база, restore

PowerShell 5.1; backup хранится в OS temp. Не продолжайте после ненулевого
exit code любой команды. После остановки клиентов сделайте dump, сохраните
исходную базу под именем `assist_libc_backup`, создайте новую assist и
восстановите данные. Имя backup должно быть свободным.

```powershell
$localeBackup = Join-Path ([System.IO.Path]::GetTempPath()) 'assist-loc1.dump'
pg_dump -h localhost -p 5432 -U postgres -d assist --format=custom --file=$localeBackup
psql -X -h localhost -p 5432 -U postgres -d postgres -v ON_ERROR_STOP=1 -c "ALTER DATABASE assist RENAME TO assist_libc_backup;"
psql -X -h localhost -p 5432 -U postgres -d postgres -v ON_ERROR_STOP=1 -c "CREATE DATABASE assist OWNER assist_app ENCODING 'UTF8' LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE template0;"
pg_restore -h localhost -p 5432 -U postgres -d assist --exit-on-error $localeBackup
python env/verify_env.py
```

На macOS выполните те же PostgreSQL команды, задав файл backup как
`localeBackup="${TMPDIR:-/tmp}/assist-loc1.dump"` и используя
`--file="$localeBackup"` / `"$localeBackup"`. Сохраняйте старую базу и dump
до проверки schema, данных, ACL, поиска и приложения. Restore может выявить
старые дубликаты кириллических login/имён: unique index новой ICU базы
откажется их принять; согласуйте исправление данных до переключения клиентов.
При ошибке не запускайте API на частично восстановленной базе.

### Обновление ICU

После обновления библиотеки ICU PostgreSQL может предупредить о mismatch
collation version. Для assist сначала перестройте зависимые индексы, затем
обновите записанную версию default collation (один REFRESH индексы не чинит):

```text
psql -X -h localhost -p 5432 -U postgres -d assist -v ON_ERROR_STOP=1 -c "REINDEX DATABASE assist;"
psql -X -h localhost -p 5432 -U postgres -d postgres -v ON_ERROR_STOP=1 -c "ALTER DATABASE assist REFRESH COLLATION VERSION;"
```

Если используются дополнительные именованные ICU collations, перестройте
зависящие от них объекты и выполните `ALTER COLLATION ... REFRESH VERSION`.

## Прогон verify_env.py — Windows

Дата: **2026-09-11** (ремонт 2). Команда: `python env/verify_env.py` (после `install_pg_windows.ps1` + `pg_init.sql` + `pg_grants_northwind.sql`).

Повтор `install_pg_windows.ps1` (служба уже была, ветка «только Running»):

```
[sqlplus-pg] service postgresql-x64-16 exists; ensuring Running (no reinstall, no password reset)
[sqlplus-pg] service postgresql-x64-16 is Running
```

```
PASS server_version_num
PASS northwind_ro_select_1
PASS northwind_ro_select_probe
PASS northwind_ro_create_temp_denied
PASS northwind_ro_insert_probe_denied
PASS northwind_ro_create_table_denied
PASS northwind_ro_execute_denied
PASS northwind_ro_execute_new_denied
PASS assist_app_create_table
PASS assist_app_insert
PASS assist_app_select
PASS assist_app_drop
PASS northwind_ro_role_flags
SUMMARY: 13 passed, 0 failed
```

Факт с сервера той же даты: `server_version=16.15`, `server_version_num=160015`, `port=5432`, `data_directory=C:/Program Files/PostgreSQL/16/data`, `psql (PostgreSQL) 16.15`. Служба `postgresql-x64-16` в состоянии Running. Новая проверка `northwind_ro_execute_new_denied` — функция, созданная суперпользователем *после* `pg_grants_northwind.sql`.

## Прогон verify_env.py — iMac

Дата: **2026-09-11**. Хост: `julia@192.168.1.133`. Команда: `python3 verify_env.py --port 5433` (после `install_pg_macos.sh` + `pg_init.sql` + `pg_grants_northwind.sql` в `~/sqlplus_env`). Прогон оркестратора (писатель ssh не открывает).

История (коротко):

- Прогон 1 (2026-09-11T06:58:23Z, до repair): скачал и проверил закреплённый DMG (размер 112 949 293 байт, SHA-256 `2689dc64d6a02e0a66e4585616919060d8fbf5bb06886fccc05b7f87638bf081`), скопировал Postgres.app в `/Applications/Postgres.app`, затем упал на багах скрипта (`$(install_app)` захватывал `log`/`hdiutil` в stdout, `mkdir /Volumes/SQLPlus-PostgresApp-16` — Permission denied).
- Прогон 2 (2026-09-11T07:22:39Z → 07:22:48Z): первая успешная установка — ветка «уже установлен» (`Postgres.app with PG16 already at /Applications/Postgres.app`), `initdb` в `var-16-sqlplus` на порту **5433**.
- Прогон 3 (2026-09-11T08:24:11Z → 08:24:15Z): повторно применены починенные SQL и `verify_env.py` после review pass 1. Ветка идемпотентности: кластер уже есть, pgpass переиспользован.

Факт с сервера прогона 3: `postgres (PostgreSQL) 16.15 (Postgres.app)`, бинарники `/Applications/Postgres.app/Contents/Versions/16/bin`.

```
PASS server_version_num
PASS northwind_ro_select_1
PASS northwind_ro_select_probe
PASS northwind_ro_create_temp_denied
PASS northwind_ro_insert_probe_denied
PASS northwind_ro_create_table_denied
PASS northwind_ro_execute_denied
PASS northwind_ro_execute_new_denied
PASS assist_app_create_table
PASS assist_app_insert
PASS assist_app_select
PASS assist_app_drop
PASS northwind_ro_role_flags
SUMMARY: 13 passed, 0 failed
```

`verify exit code: 0`.

Вывод `install_pg_macos.sh` прогона 3 (идемпотентная ветка; stdout и stderr шли разными ssh-каналами и слиты локально — строки `lsof` оказались **перед** заголовком `existing postgres listeners`):

```
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
[sqlplus-pg] existing postgres listeners (must keep):
[sqlplus-pg] Postgres.app with PG16 already at /Applications/Postgres.app
[sqlplus-pg] using port 5433 data dir /Users/julia/Library/Application Support/Postgres/var-16-sqlplus
[sqlplus-pg] pgpass merged into /Users/julia/.pgpass (chmod 600, not printed)
[sqlplus-pg] cluster already exists at /Users/julia/Library/Application Support/Postgres/var-16-sqlplus
[sqlplus-pg] cluster already running
[sqlplus-pg] Postgres.app 16 cluster ready on localhost:5433
[sqlplus-pg] existing postgres listeners (must keep):
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
```

### PG14 не затронут (до / после прогона 3)

Команда: `lsof -nP -iTCP -sTCP:LISTEN | grep -i postgres`

BEFORE (2026-09-11T08:24:11Z):

```
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
```

AFTER (2026-09-11T08:24:15Z):

```
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
```

Чужой PostgreSQL 14 по-прежнему слушает `127.0.0.1:55432` (тот же pid 33454); наш кластер — `127.0.0.1:5433` и `[::1]:5433`.

### Железо iMac (уточнение `ACCEPTANCE.md` §6.2, не пересмотр порогов)

Снято оркестратором в прогоне 3:

- `sysctl -n machdep.cpu.brand_string` → `Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz`
- `sysctl -n hw.memsize` → `8589934592` (8 GiB)
- macOS `13.7.8`
- `python3 --version` → `Python 3.9.6`

## Northwind

Три одинаковые по схеме базы на каждой машине: `northwind` (канон), `northwind_100k` (N = 47 → 101 285 строк `order_details`), `northwind_1m` (N = 465 → 1 002 075). После загрузки дампа `orders.order_id` и `order_details.order_id` расширяются до `integer`. Данные **не входят в git** (`env/data/` в `.gitignore`). Лицензия и список изменений: `env/NORTHWIND_LICENSE.md`.

Закреплённый дамп `pthom/northwind_psql` коммит `cd0ef28d66369fbe177778e604e4be0f153c9e5c`:

- URL: `https://raw.githubusercontent.com/pthom/northwind_psql/cd0ef28d66369fbe177778e604e4be0f153c9e5c/northwind.sql`
- размер: 349 810 байт
- SHA-256: `0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c`

Схема клонов (детерминированно, `env/northwind_amplify.sql`): оригинал — строки с `order_id < 100000`; клон k = 1..N−1: `order_id' = order_id + k * 100000`, даты `order_date` / `required_date` / `shipped_date` сдвигаются на `k * 21` день (`NULL` остаётся `NULL`), все даты ≤ 2026-06-30. Справочники не клонируются.

#### Windows

Из корня репозитория (служба `postgresql-x64-16` на `localhost:5432`, пароли в pgpass):

```powershell
python env\build_northwind.py --host localhost --port 5432
python env\verify_env.py --northwind
```

Только скачать дамп (без загрузки в кластер): `python env\northwind_fetch.py`.
Пересоздать одну базу без размножения: `python env\northwind_fetch.py --load --db northwind`.

#### iMac

Писатель ssh/scp не открывает — эту последовательность выполняет оркестратор. Только **наш** кластер Postgres.app 16 на `localhost:5433`.

Предустановленный PostgreSQL 14 (порт 55432) не трогать.

Системный python3 3.9, без venv и pip. Логи скриптов — в stderr.

С Windows скопировать в `~/sqlplus_env` (плоско, без каталога `env/`):

- `env/northwind_fetch.py`
- `env/northwind_amplify.sql`
- `env/build_northwind.py`
- `env/pg_grants_northwind.sql`
- `env/verify_env.py`
- `env/NORTHWIND_LICENSE.md`
- `env/README.md`

Затем на iMac:

```bash
cd ~/sqlplus_env
python3 build_northwind.py --host localhost --port 5433
python3 verify_env.py --host localhost --port 5433 --northwind
```

### Прогон build + verify — Windows

Дата: **2026-09-11** (ремонт 2). Хост: эта машина, EDB PostgreSQL 16.15, `localhost:5432`.

```powershell
python env\build_northwind.py --host localhost --port 5432
python env\verify_env.py --northwind
```

`build_northwind.py` (stdout; строки `NOTICE` amplify шли в stderr):

```
northwind elapsed_s=3.228 orders=830 order_details=2155 customers=91 products=77 categories=8
northwind_100k elapsed_s=5.397 orders=39010 order_details=101285 customers=91 products=77 categories=8
northwind_1m elapsed_s=57.979 orders=385950 order_details=1002075 customers=91 products=77 categories=8
```

`verify_env.py --northwind`:

```
PASS server_version_num
PASS northwind_exists
PASS northwind_orders
PASS northwind_order_details
PASS northwind_customers
PASS northwind_products
PASS northwind_categories
PASS northwind_orders_order_id_integer
PASS northwind_order_details_order_id_integer
PASS northwind_ro_select_all_tables
PASS northwind_ro_create_temp_denied
PASS northwind_ro_insert_denied
PASS northwind_ro_no_write_privileges
PASS northwind_100k_exists
PASS northwind_100k_orders
PASS northwind_100k_order_details
PASS northwind_100k_customers
PASS northwind_100k_products
PASS northwind_100k_categories
PASS northwind_100k_orders_order_id_integer
PASS northwind_100k_order_details_order_id_integer
PASS northwind_100k_ro_select_all_tables
PASS northwind_100k_ro_create_temp_denied
PASS northwind_100k_ro_insert_denied
PASS northwind_100k_ro_no_write_privileges
PASS northwind_1m_exists
PASS northwind_1m_orders
PASS northwind_1m_order_details
PASS northwind_1m_customers
PASS northwind_1m_products
PASS northwind_1m_categories
PASS northwind_1m_orders_order_id_integer
PASS northwind_1m_order_details_order_id_integer
PASS northwind_1m_ro_select_all_tables
PASS northwind_1m_ro_create_temp_denied
PASS northwind_1m_ro_insert_denied
PASS northwind_1m_ro_no_write_privileges
SUMMARY: 37 passed, 0 failed
```

`verify_env.py` без флага (поведение S0b, после загрузки данных) — `SUMMARY: 13 passed, 0 failed`. `git status --porcelain` не показывает `env/data/`.

#### Отрицательный контроль write-privileges (Windows)

Живой прогон на PG16 `localhost:5432` после пересборки. База `nw_negctl_daec9b7f` (не одна из трёх northwind), таблицы `t1(id int)` и `t2(id int)`, затем `env/pg_grants_northwind.sql`. Каталожная проверка `_write_privileges` от суперпользователя; база снята в `finally`.

```
throwaway database: nw_negctl_daec9b7f
after grants: PASS (no write privileges)
after GRANT INSERT ON t1: FAIL public.t1:INSERT
after GRANT UPDATE (id) ON t2: FAIL public.t2:UPDATE
northwind after negctl: PASS (grants did not leak)
dropped nw_negctl_daec9b7f
```

`GRANT UPDATE (id) ON t2` — права на отдельный столбец. ACL этой базы на `northwind` / `northwind_100k` / `northwind_1m` не перетекли (`pg_default_acl` и ACL объектов — per database).

#### Повтор amplify на northwind_100k (Windows)

Второй прогон `env/northwind_amplify.sql -v factor=47` на уже размноженной `northwind_100k` после пересборки. Скрипт в одной транзакции (`BEGIN` до `DROP CONSTRAINT`, `COMMIT` после проверки покрытия месяцев).

```
counts before: orders=39010 order_details=101285
amplify exit: 3
amplify error: ERROR: duplicate key value violates unique constraint "pk_orders" DETAIL: Key (order_id)=(110248) already exists.
counts after: orders=39010 order_details=101285
fk order_details -> orders: 1
fk name: fk_order_details_orders
```

Счётчики не изменились; FK `fk_order_details_orders` на месте (откат снятия ограничения вместе со вставками).

### Прогон build + verify — iMac

Дата: **2026-09-11** (ремонт 2, прогон оркестратора 3; UTC `2026-09-11T11:51:17Z`–`2026-09-11T11:51:55Z`). Хост: iMac, Postgres.app 16.15, `localhost:5433`. Писатель ssh не открывает. Команды как на iMac из `~/sqlplus_env`.

Слушатели PostgreSQL **до** (`2026-09-11T11:51:17Z`):

```
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
```

```bash
python3 build_northwind.py --host localhost --port 5433
python3 verify_env.py --host localhost --port 5433 --northwind
python3 verify_env.py --host localhost --port 5433
```

`build_northwind.py --host localhost --port 5433` (`2026-09-11T11:51:18Z`; `NOTICE` amplify — stderr):

```
[sqlplus-nw] dump present, SHA-256 ok
[sqlplus-nw] recreating database northwind
[sqlplus-nw] loading dump into northwind
[sqlplus-nw] widening order_id to integer on northwind
[sqlplus-nw] amplify factor=1 on northwind
[sqlplus-nw] psql:/Users/julia/sqlplus_env/northwind_amplify.sql:43: NOTICE:  northwind amplify: factor=1, order_id += k * 100000, dates += k * 21 days, k=1..factor-1, originals order_id < 100000
[sqlplus-nw] applying grants on northwind
[sqlplus-nw] ANALYZE northwind
[sqlplus-nw] pgpass upserted for northwind (password not printed)
northwind elapsed_s=1.563 orders=830 order_details=2155 customers=91 products=77 categories=8
[sqlplus-nw] recreating database northwind_100k
[sqlplus-nw] loading dump into northwind_100k
[sqlplus-nw] widening order_id to integer on northwind_100k
[sqlplus-nw] amplify factor=47 on northwind_100k
[sqlplus-nw] psql:/Users/julia/sqlplus_env/northwind_amplify.sql:43: NOTICE:  northwind amplify: factor=47, order_id += k * 100000, dates += k * 21 days, k=1..factor-1, originals order_id < 100000
[sqlplus-nw] applying grants on northwind_100k
[sqlplus-nw] ANALYZE northwind_100k
[sqlplus-nw] pgpass upserted for northwind_100k (password not printed)
northwind_100k elapsed_s=4.208 orders=39010 order_details=101285 customers=91 products=77 categories=8
[sqlplus-nw] recreating database northwind_1m
[sqlplus-nw] loading dump into northwind_1m
[sqlplus-nw] widening order_id to integer on northwind_1m
[sqlplus-nw] amplify factor=465 on northwind_1m
[sqlplus-nw] psql:/Users/julia/sqlplus_env/northwind_amplify.sql:43: NOTICE:  northwind amplify: factor=465, order_id += k * 100000, dates += k * 21 days, k=1..factor-1, originals order_id < 100000
[sqlplus-nw] applying grants on northwind_1m
[sqlplus-nw] ANALYZE northwind_1m
[sqlplus-nw] pgpass upserted for northwind_1m (password not printed)
northwind_1m elapsed_s=26.726 orders=385950 order_details=1002075 customers=91 products=77 categories=8
```

`build exit code: 0`.

`verify_env.py --host localhost --port 5433 --northwind` (`2026-09-11T11:51:51Z`):

```
PASS server_version_num
PASS northwind_exists
PASS northwind_orders
PASS northwind_order_details
PASS northwind_customers
PASS northwind_products
PASS northwind_categories
PASS northwind_orders_order_id_integer
PASS northwind_order_details_order_id_integer
PASS northwind_ro_select_all_tables
PASS northwind_ro_create_temp_denied
PASS northwind_ro_insert_denied
PASS northwind_ro_no_write_privileges
PASS northwind_100k_exists
PASS northwind_100k_orders
PASS northwind_100k_order_details
PASS northwind_100k_customers
PASS northwind_100k_products
PASS northwind_100k_categories
PASS northwind_100k_orders_order_id_integer
PASS northwind_100k_order_details_order_id_integer
PASS northwind_100k_ro_select_all_tables
PASS northwind_100k_ro_create_temp_denied
PASS northwind_100k_ro_insert_denied
PASS northwind_100k_ro_no_write_privileges
PASS northwind_1m_exists
PASS northwind_1m_orders
PASS northwind_1m_order_details
PASS northwind_1m_customers
PASS northwind_1m_products
PASS northwind_1m_categories
PASS northwind_1m_orders_order_id_integer
PASS northwind_1m_order_details_order_id_integer
PASS northwind_1m_ro_select_all_tables
PASS northwind_1m_ro_create_temp_denied
PASS northwind_1m_ro_insert_denied
PASS northwind_1m_ro_no_write_privileges
SUMMARY: 37 passed, 0 failed
```

`verify --northwind exit code: 0`.

`verify_env.py --host localhost --port 5433` без флага (проверки S0b после загрузки):

```
PASS server_version_num
PASS northwind_ro_select_1
PASS northwind_ro_select_probe
PASS northwind_ro_create_temp_denied
PASS northwind_ro_insert_probe_denied
PASS northwind_ro_create_table_denied
PASS northwind_ro_execute_denied
PASS northwind_ro_execute_new_denied
PASS assist_app_create_table
PASS assist_app_insert
PASS assist_app_select
PASS assist_app_drop
PASS northwind_ro_role_flags
SUMMARY: 13 passed, 0 failed
```

`verify exit code: 0`.

Дамп на iMac (`data/northwind.sql` в `~/sqlplus_env`):

```
-rw-------  1 julia  staff  349810 Sep 11 12:39 data/northwind.sql
0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c  data/northwind.sql
```

Слушатель PostgreSQL 14 на `127.0.0.1:55432` сохраняет pid **33454** до и после прогона (кластер не трогали). Наш кластер — `127.0.0.1:5433` и `[::1]:5433`, pid 40147.

Слушатели PostgreSQL **после** (`2026-09-11T11:51:55Z`):

```
postgres  33454 julia    6u  IPv4 0x212bdb125cf8ac5f      0t0  TCP 127.0.0.1:55432 (LISTEN)
postgres  40147 julia    7u  IPv6 0x212bdb03f402f707      0t0  TCP [::1]:5433 (LISTEN)
postgres  40147 julia    8u  IPv4 0x212bdb125ecb4f9f      0t0  TCP 127.0.0.1:5433 (LISTEN)
```

Счётчики совпадают с Windows по каждой базе: `northwind` 830/2155/91/77/8, `northwind_100k` 39010/101285/91/77/8, `northwind_1m` 385950/1002075/91/77/8 (`orders` / `order_details` / `customers` / `products` / `categories`).
