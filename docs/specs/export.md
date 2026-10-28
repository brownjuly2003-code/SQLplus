# Capability: export

## Requirement: CSV той же published-ревизии и отдельный can_export
Export SHALL идти той же published revision, что и view. Он SHALL требовать `can_view`, `can_export` и `export_allowed`. Без `can_export` SHALL быть HTTP 403 и `error_class=denied`, zero CSV bytes и target не вызван. Completeness клиент SHALL читать из terminal `RunStatus` (`docs/ACCEPTANCE.md` UX-6; `docs/API.md` Export; `docs/EXEC_PIPELINE.md` §10).

### Scenario: UX-6 — CSV той же ревизии, 200000 строк truncated
- **GIVEN** `acc_viewer` с `can_export` на published `order_lines_1m`; `export_budget.row_cap=200000`
- **WHEN** вызывают `POST /api/v1/reports/{slug}/export` и ждут terminal `GET /runs/{trace_id}`
- **THEN** HTTP 200 CSV stream; `run.kind=export`; ровно 200000 строк данных; `run.completeness=truncated`; UI принимает файл только после terminal status; view той же revision не меняет `export_budget`

### Scenario: SEC-S9-01 — без can_export 403 и zero bytes
- **GIVEN** viewer имеет `can_view`, но не `can_export`; control отличается только flag
- **WHEN** вызывают export
- **THEN** control даёт HTTP 200; negative даёт HTTP 403 и `error_class=denied`; zero CSV bytes; target не вызывается

## Requirement: disclosure и formula-guard применяются к CSV
`secret` SHALL быть `***`; `pii` raw только при `can_view_pii`. Поля, начинающиеся с `=`, `+`, `-`, `@`, SHALL получать leading apostrophe после disclosure; тот же apostrophe SHALL стоять перед этими символами внутри field после `;`, TAB, CR или LF и идущих за ними `"`. Masked huge PII SHALL считаться в `byte_cap` по размеру marker (`docs/SECURITY.md` SI-06, SI-07; `docs/EXEC_PIPELINE.md` §10).

### Scenario: SEC-S9-02 — CSV маскирует pii и secret без can_view_pii
- **GIVEN** CSV содержит none/PII/secret sentinels; user без PII right
- **WHEN** экспортируют и ждут terminal status
- **THEN** CSV HTTP 200, status HTTP 200 succeeded; none raw; PII/secret=`***`; raw sentinels отсутствуют в файле и logs

### Scenario: SEC-S9-03 — masked PII проходит byte_cap, raw упирается
- **GIVEN** огромное raw PII маскируется в короткий marker рядом с tight byte cap
- **WHEN** экспортируют без и с `can_view_pii`
- **THEN** без права HTTP 200 по размеру masked bytes; с правом HTTP 422 и `error_class=byte_cap` до bytes либо bounded truncated outcome; raw не появляется в error и log

### Scenario: SEC-S9-04 — formula prefix экранируется apostrophe
- **GIVEN** header/data начинаются с `=`, `+`, `-`, `@` или содержат их после `;`, TAB, CR, LF и возможных `"`
- **WHEN** экспортируют и открывают bytes как RFC 4180
- **THEN** HTTP 200; каждый field начинается с safe apostrophe после disclosure conversion, и такой же apostrophe стоит перед prefix после каждого `;`, TAB, CR и LF

## Requirement: обрыв export-stream отменяет run, UI не принимает partial
Разрыв сокета во время export SHALL давать `run.status=cancelled` и `run.error_class=cancelled`. UI SHALL NOT принимать partial file (`docs/ACCEPTANCE.md` UX-6; `docs/EXEC_PIPELINE.md` §9).

### Scenario: SEC-S9-05 — disconnect export даёт cancelled
- **GIVEN** export stream активен
- **WHEN** разрывают client socket и затем читают status
- **THEN** HTTP n/a; status endpoint HTTP 200 с `status=cancelled` и `error_class=cancelled`; partial file не принимается UI

### Scenario: S9b — подтверждение и проверка файла в браузере
- **GIVEN** опубликованный отчёт с `can_export` и `export_allowed`
- **WHEN** пользователь подтверждает экспорт применённых параметров и сортировки
- **THEN** UI показывает ожидание сразу; EOF ещё не разрешает скачивание;
  файл принимается после `succeeded`, совпадения revision/trace и byte_count;
  `truncated` явно помечается, `complete_empty` сохраняет только заголовок
- **AND** отказ HTTP, ошибка потока или статуса, другая ревизия, неверный размер,
  `failed`, `cancelled` или `aborted` не создают скачивание; отмена и уход
  со страницы прерывают запрос и исключают позднее сохранение

## Requirement: RSS api на CSV ×1M не выше baseline + 100 MiB
Пиковый RSS процесса api при CSV `REF-3` на ×1M с `export_budget.row_cap=200000` SHALL быть ≤ baseline + 100 × 1024 × 1024 по протоколу `docs/ACCEPTANCE.md` §7.2.

### Scenario: M-MEM-EXPORT — peak RSS ≤ baseline + 100 MiB
- **GIVEN** api готов (`GET /health/ready` HTTP 200), нет `run.status=running`; baseline — медиана пяти RSS
- **WHEN** выполняют CSV export `order_lines_1m` с `row_cap=200000` и сэмплируют RSS ≥ 2 Hz
- **THEN** `peak ≤ baseline + 100 × 1024 × 1024`; `run.status` terminal; сырой unbounded cell в процессе отсутствует

### Scenario: M-MEM-EXPORT / S13 — три CSV одновременно в той же границе
- **GIVEN** api готов, нет `run.status=running`; baseline — медиана пяти RSS; у трёх пользователей `can_export` на `order_lines_1m`
- **WHEN** три пользователя одновременно выполняют CSV export `order_lines_1m` с `row_cap=200000`, RSS сэмплируется ≥ 2 Hz
- **THEN** каждый файл — заголовок и 200 000 строк; три run `export/succeeded/truncated` с `row_count=200000` и `byte_count`, равным размеру файла; `peak ≤ baseline + 100 × 1024 × 1024`
