# S1b3 — исполнение, отмена и ASGI disconnect

Дата прогона: 2026-09-12. Windows: **PASS**. Intel iMac: **PASS**.

## Гипотеза и границы

Проба проверяет §§7–9 `docs/EXEC_PIPELINE.md` на PostgreSQL 16 и реальных
Northwind-данных. Код подключается к `northwind_1m` только как `northwind_ro`;
роль `postgres` используется только для чтения `pg_stat_activity`.

Проверяемые инварианты:

- async psycopg работает в `BEGIN READ ONLY` со всеми нормативными
  `SET LOCAL`; named server-side cursor получает не более 500 строк за fetch;
- `cancel_safe()` вызывается из другой asyncio task; `pg_sleep(30)` и тяжёлый
  cross join на 1 002 075 строках отменяются с SQLSTATE `57014`;
- `statement_timeout=100 ms` отображается в `error_class=timeout`, а DDL в
  read-only транзакции отклоняется с `25006`;
- после 50 чередующихся cancel/timeout один и тот же pool остаётся чистым и не
  увеличивает число backend-соединений;
- настоящий raw TCP клиент обрывает NDJSON response под uvicorn. Pass по
  `M-CANCEL`: активный statement прекращён, `xact_start` снят, run имеет
  `cancelled`, короткий `SELECT 1` проходит через тот же target pool не позже
  5 секунд;
- graceful shutdown сначала закрывает admission с 503, ждёт нормативные
  30 секунд, отменяет оставшийся run и завершает процесс не позже 35 секунд.

Тяжёлая нагрузка — `count(*)` декартова произведения `order_details` с собой в
`northwind_1m`. Она заведомо не завершается до момента отмены. Streaming probe
использует named cursor над `generate_series` с `pg_sleep(0.1)` на строку;
первый `FETCH 500` остаётся active около 50 секунд без отмены.

## Как запустить

Windows, из корня репозитория (PostgreSQL 16 на `localhost:5432`, пароль берёт
libpq из `%APPDATA%\postgresql\pgpass.conf`):

```powershell
uv run --directory spikes/exec_runtime pytest -q
uv run --directory spikes/exec_runtime ruff format --check .
uv run --directory spikes/exec_runtime ruff check .
```

Intel iMac: clean snapshot запускает `./run_macos.sh`. Скрипт использует
`~/.local/bin/uv`, наш PostgreSQL 16 на 5433 и до/после сверяет PID нашего
listener и чужого PostgreSQL 14 на 55432.

## Windows — среда

| Компонент | Версия |
|---|---|
| OS | Windows 11, build 26200 |
| Python | 3.13.7 |
| PostgreSQL | 16.15, порт 5432 |
| psycopg / psycopg_pool | 3.3.5 / 3.3.1 |
| Starlette / uvicorn | 1.6.0 / 0.52.4 |

Перед сериями сделано 3 warm-up, затем 20 измеряемых повторов. p95 —
nearest-rank p95 из 20 значений. Полный `pytest -q`: **6 passed in 38.31s**.

| Проверка | Результат | Verdict |
|---|---:|---|
| named cursor batches | 500 + 250, затем EOF | PASS |
| `transaction_read_only` | `on` | PASS |
| `statement_timeout` / `lock_timeout` / idle timeout | 5000 / 1000 / 5000 ms | PASS |
| `pg_sleep(30)` cancel p50 / p95 / max | 23.2228 / 26.5149 / 26.6149 ms | PASS |
| heavy Northwind cancel p50 / p95 / max | 33.7216 / 127.7233 / 128.1012 ms | PASS |
| timeout 100 ms | SQLSTATE 57014, `timeout` | PASS |
| write in READ ONLY | SQLSTATE 25006 | PASS |
| pool cleanup | 50/50 reuse; 25 cancel + 25 timeout | PASS |
| pool connections | max 1; после close 0 | PASS |
| raw-socket M-CANCEL p50 / p95 / max | 22.9644 / 27.3578 / 27.9406 ms | PASS |
| M-CANCEL outcomes | 20/20 inactive + no xact + reuse + cancelled | PASS |
| Windows shutdown | CTRL_BREAK; 503; cancelled; 30.2362 s | PASS |

Ruff format/check: **PASS**.

## Intel iMac — результаты

Snapshot: `~/sqlplus_spikes/exec-runtime-s1b3-20260912-run1`. Среда: macOS
13.7.8 x86_64, Python 3.13.13, uv 0.11.21, PostgreSQL 16.15 на 5433;
версии Python-пакетов совпали с Windows. Полный `pytest -q`:
**6 passed in 51.37s**.

| Проверка | Результат | Verdict |
|---|---:|---|
| named cursor batches / READ ONLY / SET LOCAL | 500 + 250; все настройки подтверждены | PASS |
| `pg_sleep(30)` cancel p50 / p95 / max | 4.2283 / 5.0310 / 5.6854 ms | PASS |
| heavy Northwind cancel p50 / p95 / max | 20.0209 / 47.7509 / 116.8360 ms | PASS |
| timeout / write | SQLSTATE 57014 / 25006 | PASS |
| pool cleanup | 50/50 reuse; max 1; после close 0 | PASS |
| raw-socket M-CANCEL p50 / p95 / max | 7.3116 / 11.8627 / 12.0950 ms | PASS |
| M-CANCEL outcomes | 20/20 inactive + no xact + reuse + cancelled | PASS |
| macOS shutdown | SIGTERM; 503; cancelled; 30.2758 s | PASS |

Ruff format/check: **PASS**. Скрипт закончил `DONE status=0`. Наш PG16 сохранил
PID 24623 на 5433, чужой PG14 — PID 9086 на 55432.

## Расхождения с контрактами

1. На Windows psycopg 3.3 не поддерживает стандартный Proactor event loop:
   соединение завершается сообщением `Psycopg cannot use the
   'ProactorEventLoop'`. Проба использует `SelectorEventLoop` с
   `SelectSelector`; это обязательная настройка runtime в S1c.
2. Для named cursor PostgreSQL показывает в `pg_stat_activity.query` активный
   `FETCH FORWARD 500 FROM "<cursor>"`, а не исходный SELECT. M-CANCEL следует
   сопоставлять с уникальным именем курсора и PID run; пустой query или
   исчезновение pooled PID по-прежнему не требуются.
3. Асинхронная безопасная форма API в psycopg 3.3 — `await cancel_safe()`.
   Синхронный `cancel()` не подходит для cancellation task Windows; S1c должен
   закрепить `cancel_safe()` как фактический вызов §9.
4. `NOTIFY` разрешён PostgreSQL внутри read-only транзакции и не доказывает
   SQLSTATE 25006. Проба использует `CREATE TABLE`: read-only guard срабатывает
   до проверки schema ACL, объект не создаётся.
5. Стандартный обработчик SIGTERM uvicorn сразу начинает закрывать listener и
   не может гарантировать 503 в фазе drain. Проба передаёт сигнал приложению,
   которое атомарно закрывает admission, а `server.should_exit` выставляет
   после drain/cancel. Этот ownership нужен production launcher в S1c.
