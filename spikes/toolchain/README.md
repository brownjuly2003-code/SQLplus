# S1b1 — проба тулчейна

Дата прогона: 2026-09-12. Итог: **PASS на Windows и Intel iMac**.

## Гипотеза

Стек из `ARCHITECTURE.md` устанавливается только из готовых бинарных пакетов
на Python 3.13 и собирается на Node 24 LTS на обеих машинах. Один и тот же
frontend проходит строгую проверку типов TypeScript 7 и последней TypeScript 6.
Проба одноразовая и не импортируется кодом продукта.

## Среда

| | Windows | iMac |
|---|---|---|
| ОС | Windows 11 Home Single Language, build 26200 | macOS 13.7.8, x86_64 |
| Python | 3.13.7 | 3.13.13, установлен через uv |
| uv | 0.8.23, `C:\Users\uedom\AppData\Local\Programs\Python\Python313\Scripts\uv.exe` | 0.11.21, `~/.local/bin/uv` |
| Node | 24.21.0 portable, `.tools/node-v24.21.0-win-x64` | 24.21.0, `~/.local/node24` |
| npm | 11.19.0 | 11.19.0 |
| PostgreSQL | EDB 16.15, `localhost:5432` | Postgres.app 16.15, `localhost:5433` |

Системный Windows Node 22.20.0 не менялся. Windows zip Node проверен по
SHA-256 `158f7685b44de51f6c0df1d153526cbcd3e1bc739a8dfc607721cef75de9e541`;
macOS tarball — по
`1462cb3b3046b815cf8ea436d3da450ec1a9f11dac7e5a46b0ada5305d7e8097`.
Оба взяты с `nodejs.org/dist/v24.21.0`.

## Закреплённые версии

Backend lock: FastAPI 0.141.1, Pydantic 2.13.5, psycopg/binary 3.3.5,
psycopg_pool 3.3.1, pglast 8.4, argon2-cffi 25.1.0,
argon2-cffi-bindings 25.1.0, Alembic 1.20.0, Uvicorn 0.52.4,
httpx2 2.12.0, pytest 9.1.1 и Ruff 0.16.7.

Frontend lock: Vite 8.3.0, React/React DOM 19.2.8, Tailwind CSS и
`@tailwindcss/vite` 4.3.3, TanStack Router 1.170.35, TanStack Query 5.102.8,
AG Grid Community/React 36.1.0, ECharts 6.1.0, TypeScript 7.0.2 и
TypeScript 6.0.3 под npm alias `typescript6`.

## Команды

Windows, из корня репозитория:

```powershell
uv sync --directory spikes/toolchain/backend --no-build
uv run --directory spikes/toolchain/backend pytest -q
uv run --directory spikes/toolchain/backend ruff format --check .
uv run --directory spikes/toolchain/backend ruff check .

$npm = 'D:\SQLplus\.tools\node-v24.21.0-win-x64\npm.cmd'
Push-Location spikes/toolchain/frontend
& $npm ci
& $npm run build:ts7
& $npm run build:ts6
Pop-Location
```

Portable Node установлен без изменения `PATH`: официальный
`SHASUMS256.txt` и zip скачаны через `Invoke-WebRequest`, хеш проверен через
`Get-FileHash -Algorithm SHA256`, архив раскрыт через `Expand-Archive` в
`.tools/`.

iMac: файлы скопированы в свежий
`~/sqlplus_spikes/toolchain-s1b1-20260912-run2`, затем один SSH-вызов оставался
прикреплённым до явного маркера:

```powershell
ssh -o BatchMode=yes julia@192.168.1.133 `
  sh /Users/julia/sqlplus_spikes/toolchain-s1b1-20260912-run2/run_macos.sh
```

`run_macos.sh` проверяет слушатели 5433/55432, ставит официальный Node в
`~/.local/node24` без Homebrew, вызывает `uv python install 3.13`, выполняет
wheel-only sync, тесты, Ruff, `npm ci`, обе сборки и повторно сверяет PID.
Финальный вызов завершился маркером `DONE status=0`.

## Результаты backend

Проверки подтверждают импорты всех пакетов, разбор параметризованного `SELECT`
через pglast, Argon2 hash/verify, ответ `GET /health` и реальное подключение
psycopg как `northwind_ro`. `SELECT count(*) FROM orders` вернул 830.

| Проверка | Windows | iMac |
|---|---:|---:|
| `uv sync --no-build` | PASS, только wheels | PASS, только wheels |
| pytest | 5 passed, 1.37 s | 5 passed, 12.25 s |
| Ruff format/check | PASS | PASS |

Начальный red-контроль завершился `ModuleNotFoundError: app`; после добавления
минимального FastAPI-приложения тот же тест стал зелёным. Единственное
предупреждение pytest приходит из Starlette 1.6: устаревший alias
`anyio.abc.BlockingPortal`; на результат тестов оно не влияет.

## Результаты frontend

Начальный red-контроль завершился `TS2307` для отсутствующего
`ToolchainShowcase`. После добавления компонента, использующего Router, Query,
Tailwind, AG Grid и ECharts, обе версии TypeScript прошли без type errors.

| Машина | Компилятор | Wall time | Vite build | JS / gzip | CSS / gzip |
|---|---|---:|---:|---:|---:|
| Windows | TS 7.0.2 | 7.46 s | 3.97 s | 2,532.96 / 777.44 kB | 6.84 / 2.31 kB |
| Windows | TS 6.0.3 | 4.33 s | 0.85 s | 2,532.96 / 777.44 kB | 6.84 / 2.31 kB |
| iMac | TS 7.0.2 | 6.41 s | 1.68 s | 2,532.96 / 777.44 kB | 6.84 / 2.31 kB |
| iMac | TS 6.0.3 | 4.01 s | 1.06 s | 2,532.96 / 777.44 kB | 6.84 / 2.31 kB |

`npm ci`: Windows 7.86 s, iMac 13 s, по 0 известных уязвимостей. Vite 8.3 и
все плагины совместимы с обеими версиями TypeScript. Предупреждение о чанке
больше 500 kB ожидаемо для одной демонстрационной точки входа с полными AG Grid
и ECharts; продукту потребуется code splitting, но это не блокирует тулчейн.
На macOS npm также сообщил о неразрешённом install script опционального
`fsevents`; production build прошёл без него.

Предыдущий последовательный Windows-прогон дал 2.87 s для TS 7 и 6.68 s для
TS 6, то есть поменял порядок. Короткие wall-time замеры подтверждают
совместимость, но не доказывают преимущество производительности компилятора.

Пакет `typescript@7.0.2` фактически предоставляет только бинарник `tsc`:
`tsgo` и `tsserver` отсутствуют. Пакет `typescript@6.0.3` предоставляет `tsc`
и `tsserver`.

## Проблемы и обходы

1. Последний `argon2-cffi-bindings` 26.1.0 не имеет wheel для CPython 3.13 на
   Intel macOS. `--no-build` закономерно завершился ошибкой. Закреплён последний
   совместимый 25.1.0 с `cp39-abi3` x86_64/universal2 wheels; после этого
   исходных сборок не было.
2. Один Mac sync исчерпал три попытки из-за временного DNS-сбоя к
   `files.pythonhosted.org`. Отдельная проверка DNS и того же URL прошла, после
   чего чистый snapshot завершился успешно. Изменений кода для сети нет.
3. Без `dist/` в ignore Tailwind 4.3 повторно сканировал предыдущий output и
   раздувал CSS с 6.84 до 12.67 kB. После исключения `dist/` последовательные
   сборки дают идентичные имена, размеры и хеш-содержимое артефактов.

## Рекомендация «TS 7 vs 6»

Для первой версии продукта выбрать **TypeScript 6.0.3**. Обе версии собирают
одинаковый результат, а разница времени меняет знак между машинами. TS 6 при
этом сохраняет `tsserver`; пакет TS 7 не даёт ни `tsgo`, ни `tsserver`, поэтому
его преимущество для текущего Vite-стека не доказано. Повторно оценить TS 7
после появления полного language-service toolchain.

## Расхождения с контрактами

- В архитектурном списке `argon2-cffi` не было ограничения транзитивного
  bindings. Для Intel macOS нужен pin 25.1.0 до появления wheel у новой версии.
- Выбор TypeScript ранее оставался открытым. Evidence этой пробы поддерживает
  TS 6.0.3; решение переносится в S1c без правки контрактов в S1b.
- Остальной заявленный стек подтвердился без изменений. На финальном Mac-прогоне
  PID нашего PG16 на 5433 остался 24623, чужого PG14 на 55432 — 9086.
