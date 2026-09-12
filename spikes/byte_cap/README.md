# S1b4 — `byte_cap` / `cell_cap` и память

Дата прогона: 2026-09-12. Windows: **PASS**. Intel iMac: **PASS**.

## Гипотеза и границы

Проба проверяет `docs/EXEC_PIPELINE.md` §7.3 и строку 4 таблицы
`docs/ARCHITECTURE.md` §12. Серверный cursor читает батчами по 500 строк,
маскирование выполняется до ограничения ячейки, каждая row кодируется отдельно,
а `byte_cap` проверяется до записи целой row в `NullSink`. Полная страница в
памяти не собирается.

Порог view: `peak RSS <= baseline + 150 MiB`. На каждый сценарий запускается
отдельный worker: пять baseline samples с интервалом 1 с, три warm-up, 20
измеряемых повторов с RSS sampling каждые 20 мс и три after samples. На Windows
RSS включает venv launcher и дочерний настоящий Python; на macOS — единственный
Python process. Поэтому сравнивается одна и та же граница runtime на обеих ОС.

Сценарии:

1. raw `repeat('x', 50000000)`, который psycopg получает целиком;
2. тот же value после server-side `left(..., 65537)`;
3. потенциальные 100 000 rows x 1 MB, server-bounded cell и `byte_cap=8 MiB`;
4. полные 100 000 обычных `order_details` из `northwind_100k`;
5. отрицательный контроль: `fetchall()` + `json.dumps()` для 100 rows x 1 MB.

`cell_cap=65536` считается в UTF-8 bytes. Marker `…[truncated]` не разрезает
code point. Отдельный probe ограничивает PostgreSQL textual representation
`text`, `bytea`, `jsonb` и array до `cell_cap+1` символов, после чего Python
применяет точный byte cap.

## Как запустить

Windows, PostgreSQL 16 на `localhost:5432`:

```powershell
uv run --directory spikes/byte_cap pytest -q
uv run --directory spikes/byte_cap ruff format --check .
uv run --directory spikes/byte_cap ruff check .
```

Intel iMac запускает clean snapshot через `./run_macos.sh`. Скрипт использует
`~/.local/bin/uv`, PostgreSQL 16 на 5433 и сверяет до/после listener нашего
PG16 и чужого PG14 на 55432.

## Windows — результаты

Среда: Windows 11 build 26200, Python 3.13.7, uv 0.8.23, PostgreSQL 16.15,
psycopg 3.3.5, psutil 7.2.2. Полный `pytest -q`: **4 passed in 105.32s**;
Ruff format/check: **PASS**.

RSS дан в MiB как `baseline / peak / after / delta`.

| Workload | RSS, MiB | p95, ms | Результат | Verdict |
|---|---:|---:|---|---|
| raw client truncation, 1 x 50 MB | 42.1211 / 185.9023 / 90.5352 / 143.7812 | 676.1069 | 1 row, 65 608 bytes, `cell_cap` | PASS, запас 6.22 MiB |
| server truncation, 1 x 50 MB | 41.9727 / 42.8984 / 42.8984 / 0.9258 | 181.2267 | 1 row, driver видит 65 537 chars | PASS, adopted |
| streamed 100k x 1 MB | 41.9844 / 105.9766 / 42.7031 / 63.9922 | 285.7393 | 127 rows, 8 332 760 bytes, `byte_cap+cell_cap` | PASS, adopted |
| streamed normal 100k | 41.8672 / 42.3828 / 42.3828 / 0.5156 | 1568.0790 | 100 000 rows, complete | PASS, adopted |
| naive 100 x 1 MB | 41.9258 / 329.6172 / 43.2852 / 287.6914 | 708.3823 | JSON 100 000 501 bytes | FAIL ожидаемо |

## Intel iMac — результаты

Snapshot: `~/sqlplus_spikes/byte-cap-s1b4-20260912-run1`. Среда: macOS 13.7.8
x86_64, 8 GiB RAM, Python 3.13.13, uv 0.11.21, PostgreSQL 16.15, psycopg 3.3.5,
psutil 7.2.2. Полный `pytest -q`: **4 passed in 142.93s**; Ruff format/check:
**PASS**; runner закончил `DONE status=0`.

| Workload | RSS, MiB | p95, ms | Результат | Verdict |
|---|---:|---:|---|---|
| raw client truncation, 1 x 50 MB | 31.6602 / 175.5586 / 175.1367 / 143.8984 | 624.1266 | 1 row, 65 608 bytes, `cell_cap` | PASS, запас 6.10 MiB |
| server truncation, 1 x 50 MB | 31.6367 / 32.7813 / 32.3750 / 1.1445 | 302.2809 | 1 row, driver видит 65 537 chars | PASS, adopted |
| streamed 100k x 1 MB | 31.5703 / 99.0234 / 32.2461 / 67.4531 | 300.8180 | 127 rows, 8 332 760 bytes, `byte_cap+cell_cap` | PASS, adopted |
| streamed normal 100k | 31.5078 / 32.1953 / 32.1953 / 0.6875 | 2794.5737 | 100 000 rows, complete | PASS, adopted |
| naive 100 x 1 MB | 31.6875 / 402.4336 / 141.6406 / 370.7461 | 984.5069 | JSON 100 000 501 bytes | FAIL ожидаемо |

Для обоих прогонов type probe дал одинаковую границу: `bytea`, `jsonb` и array
пришли в driver как 65 537 UTF-8 bytes, Unicode `text` — как 131 074 bytes
(65 537 двухбайтовых символов); после Python truncation каждый value занял не
более 65 536 bytes и получил marker. На Mac PG16 сохранил PID 24623, чужой PG14
— PID 9086.

## Расхождения с контрактами

1. Порядок §7.3 «psycopg adaptation, затем `cell_cap`» не даёт устойчивой
   границы: raw case формально прошёл на обеих машинах, но оставил только около
   6 MiB запаса; на Mac allocator удержал почти весь peak и после нагрузки.
   S1c должен поставить server-side wire bound перед передачей variable-width
   value в psycopg. Header/type берётся из отдельного descriptor query, поэтому
   bounded data projection не меняет `pg_type` контракта.
2. SQL `left()` считает символы, а cap — UTF-8 bytes. Wrapper берёт не больше
   `cell_cap+1` символов (worst case — около 256 KiB), затем Python ставит
   точный byte cap и marker. Полагаться на один `left(..., 65536)` нельзя.
3. Type-specific решение для S1c: text и `json/jsonb` ограничиваются по их
   PostgreSQL text; `bytea` сначала переводится в base64 без переносов строк;
   array — в `to_json(array)::text`, а complete bounded value разбирается назад
   в JSON array. Oversized binary/array остаётся строковым marker, как уже
   требует `truncated_cells`. Эти production expressions и сохранение wire type
   должны стать integration tests S3b; probe доказал их общий memory bound.
