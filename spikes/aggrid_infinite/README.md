# S1b5 — AG Grid Infinite Row Model

## Цель

Одноразовая mini-app проверяет AG Grid Community 36.1 с Infinite Row Model,
NDJSON datasource из `docs/EXEC_PIPELINE.md` §8, отмену устаревших запросов и
восстановление состояния из URL. Код пробы не импортируется продуктом.

## Среда

Финальный прогон выполнен 2026-09-12 на Windows нативно, без WSL и Docker.

| Компонент | Версия |
|---|---:|
| Python | 3.13.7 |
| portable Node | 24.21.0 |
| npm | 11.19.0 |
| React / React DOM | 19.2.8 |
| TypeScript | 6.0.3 |
| Vite | 8.3.0 |
| AG Grid Community / React | 36.1.0 |
| Playwright | 1.63.0 |
| Chromium | 153.0.8010.12 (Playwright build 1243) |

Node берётся только из
`D:\SQLplus\.tools\node-v24.21.0-win-x64`. Playwright browser хранится в
игнорируемом `.playwright-browsers/` внутри пробы.

## Устройство пробы

`backend.py` поднимает `ThreadingHTTPServer` и принимает
`POST /api/rows?dataset=100|1000&latency_ms=N&cap=N`. JSON body содержит ровно
`{offset, limit, sort}`; dataset детерминирован, сортировка допускает один из
`id`, `name`, `value` с направлением `asc`/`desc`.

Успешный ответ имеет content type
`application/x-ndjson; charset=utf-8`, обязательный `header`, позиционные `row`
records с `links` и `truncated_cells`, затем успешный `trailer`. Каждый record
заканчивается LF. Frontend проверяет порядок, page coordinates, row indices,
row count, trailer и framing до вызова AG Grid callback.

Полный промежуточный block возвращает `truncated/page_size`; adapter передаёт
его с `lastRow=-1`. EOF возвращает `complete`/`complete_empty` и точный
`lastRow`. Достижение настроенного cap возвращает `truncated/row_cap`; в этой
пробе это terminal outcome с `lastRow=cap` и баннером «обрезано».

## Запуск

Из корня репозитория:

```powershell
python spikes\aggrid_infinite\run_checks.py
```

Runner проверяет Python 3.13 и portable Node 24, выполняет `npm ci`, если lock
изменился или dependencies отсутствуют, при необходимости устанавливает
Chromium, выбирает свободные backend/Vite ports, запускает backend, выполняет
TypeScript check и Playwright, затем останавливает backend. Vite lifecycle
контролирует Playwright `webServer`.

## Результаты

Тесты были записаны до реализации. Начальный bounded red-run завершился exit 1:
Playwright не дождался отсутствующего Vite app за 60 секунд. Финальный точный
DoD command завершился exit 0: **6 passed (6.1 s)**, wall time runner — 8.54 s.

| Свойство | Результат | Наблюдаемое доказательство |
|---|---|---|
| Unknown row count | PASS | После block 0 callback хранит `lastRow=-1`; block 900 на EOF задаёт `1000` |
| Sort reset | PASS | После scroll к block 200 новый sort вызывает request `offset=0`; первые значения соответствуют новому порядку |
| Cancellation / stale guard | PASS | Playwright задерживает старый route, видит network abort; counters равны `aborted=1`, `ignored=1`, применён только новый sort |
| Terminal cap | PASS | При `cap=150` последний request начинается с 100, `lastRow=150`, есть alert «обрезано», offset ≥150 не запрашивается |
| Keyboard navigation | PASS | Фокус проходит `0:id` → `0:name` → `1:name` клавишами стрелок |
| URL reload | PASS | `sort=value:desc&offset=320` восстанавливает sort, block 300 и viewport row 320 после reload |

Python-файлы также проходят Ruff, TypeScript — `tsc --noEmit`.

## Gotchas AG Grid 36.1

- `cacheBlockSize=100` должен совпадать с максимальным backend `limit`.
  `maxBlocksInCache=4` ограничивает только сохранённые blocks, а не итоговый
  row count.
- `infiniteInitialRowCount=1001` позволяет сразу восстановить глубокий offset.
  Это virtual extent, не известный row count; datasource всё равно передаёт
  `lastRow=-1` до EOF.
- Sort в Infinite Row Model сам уничтожает старый cache. Дополнительный
  `purgeInfiniteCache()` из `onSortChanged` может создать лишний запрос.
  `refreshInfiniteCache()` сохраняет показанные rows до reload и не подходит
  для строгого sort reset; ручная смена query criteria требует purge.
- У `getRows` нет встроенного `AbortSignal`. Adapter хранит controller каждого
  block, при sort отменяет все и увеличивает generation. Даже для уничтоженного
  block после abort нужен `failCallback()`: иначе
  `maxConcurrentDatasourceRequests=1` удерживает новый request. Generation guard
  не позволяет позднему completion вызвать success/fail для новой выдачи.
- `getFirstDisplayedRowIndex()` включает невидимые buffered rows. Shareable
  viewport offset вычисляется из `getVerticalPixelRange().top / rowHeight`.
- Partial block принимается только после валидного trailer. Error trailer,
  неверный content type, оборванная строка без LF и EOF без trailer вызывают
  `failCallback()` без публикации rows.

## Расхождения с контрактами

- S1b5 требует terminal `truncated/row_cap`, `lastRow=cap` и прекращение
  запросов. `docs/EXEC_PIPELINE.md` §8 строки 804–815 и `docs/SCREENS.md` строки
  315–320 требуют продолжать datasource после любого `truncated`, включая
  добор следующими POST, и останавливаться только на `complete`/`complete_empty`
  или error. Проба реализует требование S1b5: `page_size` остаётся nonterminal,
  `row_cap` terminal. В S1c нужно выбрать это различие по
  `truncation_reasons` либо изменить постановку cap-пробы.
- Проба кодирует URL sort как `column:direction`. Продуктовый контракт
  `docs/SCREENS.md` §1.1 требует canonical JSON/base64url для `UrlSort` и также
  добавляет `nulls`; здесь доказана семантика round-trip, не production codec.
- Synthetic backend доказывает browser/datasource contract, но не SQL wrapper,
  database ordering или server-side cancellation; эти свойства принадлежат
  другим S1b-пробам.
