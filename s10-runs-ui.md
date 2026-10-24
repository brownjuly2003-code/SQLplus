# S10 — интерфейс журнала запусков

Состояние на 2026-10-23: экран `/admin/runs` реализован и проверен.
HEAD — `3e96664`; изменения локальные, без commit/push, вместе с прежними
срезами S10 (users, connections, runs API). Работа вне MyFlow: `.myflow/`
не менялся, в `state.json` по-прежнему устаревшая задача ACL1/EXECUTING_SLICE.

## Реализация

- Маршрут `/admin/runs`: admin guard до запроса (иначе `/403`). Search
  проверяет `runsSearch` (`web/src/lib/admin-runs.ts`): ids int64 > 0, enum,
  trace UUID, RFC 3339 UTC с реальной датой, cursor без управляющих символов,
  прямой интервал. Неизвестный ключ (например, `limit`) открывает страницу
  «Параметры ссылки неверны» без запроса. `user_id`/`report_id` добавлены
  в id-ключи кодека URL (`report-state.ts`): остаются строками.
- Форма: состояние, класс ошибки, полнота, Trace ID и «Начало с/до» в местном
  времени (datetime-local с секундами); в URL — UTC. Нетронутое поле сохраняет
  исходный instant с микросекундами. Неверный trace, неполное время и обратный
  период дают inline-ошибку без запроса. На узком экране форма — в Sheet.
- Список по 50 из `GET /api/v1/admin/runs`, прежняя страница видна во время
  загрузки (`aria-busy`). Колонки: запуск и вид, начало и длительность,
  пользователь, отчёт, подключение, результат, объём. Timeout, queue_timeout,
  schema_drift и truncated несут `data-message-key` `run.*` (SCREENS §2.3),
  пустой результат — `admin.empty`. Ошибка — «Повторить загрузку»,
  на дальней странице ещё «В начало списка». После смены страницы, снятия
  фильтра или перехода из карточки фокус встаёт на заголовок «Запуски».
- Отбор по пользователю/отчёту/подключению — кнопки «Убрать фильтр «…»»;
  имена берутся из строк, увиденных за визит.
- Карточка в Sheet читает `GET /api/v1/runs/{trace_id}`: trace, вид,
  пользователь, отчёт, черновик/ревизия, подключение, длительность, начало
  и окончание (с UTC), срок, строки и объём, хеш SQL, отпечаток схемы;
  у running — «Обновить состояние». «Показать в журнале» ведёт к запускам
  пользователя, отчёта, подключения и к одному запуску. Escape возвращает
  фокус на кнопку строки.
- API: в `AdminRun` добавлен nullable `report_id` (тот же join, что для
  `report_slug`): без него фильтр по отчёту из интерфейса невозможен.
  Обновлены `docs/API.md`, `docs/specs/admin.md` (S10-RUNS-03), generated types.
- Тестам добавлено действие `reap` в `web/tests/report_controls.py`:
  просроченный running-запуск `orders` от acc_viewer и вызов штатного `reap_runs`.

## Проверки

- iMac API после `report_id`: `pytest -q tests/test_admin_runs_s10.py
  tests/test_openapi_diff.py tests/test_endpoint_stubs.py ../tests` —
  **343 passed, 1 skipped**, 59.53 с, `SQLPLUS_S10_EXIT=0`
  (`.tmp/s10-runs-ui-api.log`).
- iMac браузер, `tests/admin-runs.spec.ts` (13 тестов): реальные успех,
  timeout, drift и aborted/deadline_reaper в строке и карточке; фильтры,
  переходы и пустой результат в URL; проверка trace/времени без запроса;
  6 неверных ссылок; 51 запуск и порядок страниц после reload; viewer/author
  — 403 на экране и API; клавиатура, обе темы, 390 px, axe.
  Итог на финальном коде — **13 passed**, 42.6 с (`.tmp/s10-runs-ui-e2e-final.log`).
- Скриншоты: users + connections + runs — **34 passed**, 1.9 мин
  (`.tmp/s10-runs-ui-e2e-shots.log`; навигация получила третью вкладку).
  Снимки `docs/img/s10-runs-*.png` и обновлённые `s10-users-*`,
  `s10-connections-*` просмотрены.
- Весь браузерный набор: **288 passed, 1 failed**, 16.2 мин
  (`.tmp/s10-runs-ui-e2e-full.log`). Упал `authoring-history.spec.ts:1119`
  на входе: в поле пароля после `fill` оказался лишний `h`. Повтор спека —
  **14 passed** (`.tmp/s10-runs-ui-e2e-history.log`); экран входа срез не менял.
- Windows: `python tools/web_gate.py static` — exit 0; `pytest -q
  tests/test_specs_coverage.py tests/test_api_index.py` — **17 passed**;
  `git diff --check` прошёл. Runner каждый раз останавливал свой PG16,
  PG14 listener не менялся.
- Попытки браузерного спека: 1-я — 12/13: axe `color-contrast` incomplete
  (`elmPartiallyObscuring`) на заголовке карточки из двух текстовых узлов.
  Склеил строки, 4-я — 12/13 на переносе описания Sheet фильтров: добавлена
  прямая проверка контраста по образцу `admin-connections.spec.ts`. 5-я — 11/13:
  тест читал устаревшие строки, `:focus` не видел поле внутри datetime-local.
  Исправлены тесты, 6-я — 13/13. Вторая и третья — диагностика одного теста.

## Границы и следующая работа

- Осталось в S10: `/admin/extensions` с guard `/api/ext/*` и вкладкой
  «Спросить»; retention purge (`POST /api/v1/admin/retention/purge` пока
  заглушка) и его действие на экране Runs; DoD «admin заводит viewer
  и подключение и видит его первый запуск» как один сценарий. Общий DoD S10 открыт.
- Рекомендуемый следующий срез — retention purge: сервер (SEC-S10-03)
  и действие на экране Runs по SCREENS §8.3 (dry-run, отдельное подтверждение,
  `has_more` — новое действие). Затем extensions, затем приёмка DoD S10.
- Сервер сам не вызывает `reap_runs`: aborted от reaper появляется, только
  когда reaper вызван (в тестах — fixture control).
- Выбранный запуск не хранится в URL (в схеме SCREENS для `/admin/runs`
  такого ключа нет); ссылка на один запуск — «Только этот запуск» (`trace_id`).
- `GET /runs/{trace_id}` не типизирован в OpenAPI; `RunStatusBody` в client.ts
  выведен из `AdminRun` вручную.
- После reload с пустым результатом кнопка отбора показывает `№ id` вместо имени.
- В axe карточки допущены два адресно проверяемых incomplete: Radix focus guard
  (`aria-hidden-focus`) и `elmPartiallyObscuring` с контрастом не ниже 4.5:1.
- M-MEM-EXPORT на ×1M остаётся S13/S15.

Runner: `.tmp/s10-users-run.ps1 -Mode api|e2e -Specs ... [-Screenshots]`.
Несколько спеков передавать через `powershell -NoProfile -Command '& … -Specs a,b'`:
`-File` склеивает список в одну строку («Invalid spec argument»).
