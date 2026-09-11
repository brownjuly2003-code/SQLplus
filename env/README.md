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

Другую мажорную версию, другой дистрибутив и Docker не используем. Если закреплённая ссылка не скачивается — в этот файл пишется точная ошибка и работа останавливается.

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

## `pg_grants_northwind.sql`

Повторно прогоняется на любой northwind-подобной базе (S0c — после загрузки и на вариантах ×100k / ×1M): `REVOKE ALL`/`TEMPORARY` на БД у `PUBLIC` и `northwind_ro`, `CONNECT` только `northwind_ro`, `USAGE`+`SELECT` на `public`, `REVOKE EXECUTE` на уже существующие функции `public` у `PUBLIC`. `ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT ON TABLES TO northwind_ro`. Глобальный default `EXECUTE` у `PUBLIC` снимается **без** `IN SCHEMA`: `ALTER DEFAULT PRIVILEGES FOR ROLE <current_user> REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC` (иначе новые функции останутся исполнимыми). Имя базы берётся из `current_database()`, хардкода `northwind` нет.

## Замечания по этому билду EDB 16.15-2 (Windows)

- `--help` открывает GUI и не печатает опции в консоль (таймаут). Имена флагов подтверждены самим установщиком: `--mode unattended` принимается, `--mode=unattended` — `Unknown option`. `--prefix`/`--datadir` со пробелом в `Program Files` ломает `Start-Process` (установщик видит `Files\PostgreSQL\16`); для этого билда оставлены дефолтные пути.
- `--enable-components server,commandlinetools --disable-components pgAdmin,stackbuilder`: pgAdmin не установлен; `stackbuilder.exe` всё же лежит в `bin` (часть пакета CLI).
- `initcluster.ps1` пишет `postgresql.conf` с UTF-8 BOM; postgres 16 отвергает файл (`syntax error ... line 1`). `install_pg_windows.ps1` снимает BOM перед стартом службы.
- Если служба уже есть, скрипт только поднимает её в Running. Пароли, `pg_hba` и `postgresql.conf` не трогает. Нет postgres в pgpass — ERROR (восстановить строки или переустановить сознательно), без сброса пароля. На первой установке pgpass пишется до запуска установщика.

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
