# S9b — экспорт CSV в интерфейсе

Состояние на 2026-10-22: реализация, UX-6 и общая проверка завершены.
Полный браузерный набор: **255/255 passed**, `SQLPLUS_S9B_EXIT=0`.
Проверки выполнены вручную вне контроллера MyFlow. Push не выполнялся.
Исходный HEAD перед S9b — `a8a7c84e`; backend в этом срезе не менялся.

## Реализация

- Экспорт применённых параметров и сортировки: подтверждение, BOM для Excel,
  ожидание terminal RunStatus, проверка trace/revision/byte_count перед
  скачиванием, отказ от неполных файлов, отмена и прекращение при уходе.
- UX-6: ×1M с лимитом 200000 строк и пометкой усечения, PII по правам,
  formula guard, явная сортировка, revision_id/sql_hash и kind=export.
- Клавиатура, обе темы, экран 390 px и axe: пустые violations/incomplete.
- AG Grid: только overlay пустой таблицы опущен до z-index 1; прозрачный
  слой больше не перекрывает закреплённые заголовки при проверке контраста.
  Слой загрузки не менялся. Обход clipping в тесте удалён.
- Просмотренные снимки: `docs/img/s9b-export-1440.png` (светлая тема),
  `docs/img/s9b-export-390.png` (тёмная). Код после снимков не менялся.
- README, SCREENS, export spec и plan отражают фактический статус.

## Свежая общая проверка

Все нижеперечисленные проверки завершились с exit 0:

- iMac: `uv run --project api --frozen pytest -q tests` — **193 passed,
  1 skipped**; в `api/`: `uv run --frozen pytest -q` — **1310 passed,
  1 skipped** за 298.47 с. API skip — Windows event loop.
- Windows: `uv run --directory api --frozen pytest -q tests/test_loop.py`
  — **1 passed**; проверка платформенного runtime выполнена на Windows.
- Windows runner `.tmp/s9b-native-live-run.ps1` → iMac: build и **255/255 Playwright**,
  13.3 минуты (801 с с подготовкой серверов). В том числе 13 тестов
  экспорта и 3 UX-6. Журнал: `.tmp/s9b-full-attempt4.log`.
- M-FIRST в этом наборе: p95 client 265.75 ms, server 34 ms;
  пороги 2000/600 ms соблюдены. Evidence-файлы не перезаписывались.
- Windows: Ruff check; Ruff format (154 файла); API index (51 endpoint,
  22 error classes); `python tools/web_gate.py static` (typecheck,
  Prettier, api:check). README после правки отдельно прошёл Prettier.
- `git diff --check` — без ошибок.
- iMac, PostgreSQL 16 на 5433: `env/verify_env.py --port 5433`
  — **14 passed**; `tools/ddl_check.py docs/DATA_MODEL.md --port 5433`
  — **38 passed**. Запуск: `.tmp/s9b-environment-remote.sh`.
  На Windows эти две команды первоначально отказали из-за выключенного
  PostgreSQL на 5432; перенос на настроенный iMac устранил препятствие.
- Сборка имеет прежнее предупреждение Vite о chunk >500 kB; API pytest —
  DeprecationWarning Starlette/AnyIO. Ошибок проверок из-за них нет.
- Runner остановил только поднятый им PG16; чужой PG14 listener не изменился.

## Режим браузера и счёт попыток

Для полного набора обязателен штатный `web/playwright.config.ts`:
**headless: false**. Временный headless-runner `.tmp/s9b-run.ps1`
годится для сохранённой целевой приёмки, но не для общего gate.
Указание владельца о видимом Chromium сохранено в архиве HANDOFF.

Продолжение общей проверки использовало 4 запуска:

1. Headless, полный набор: 253 passed / 2 failed. Узкий редактор:
   вкладка links видима на 0.993301 вместо 1. Таблица: строка 300 исчезла
   из DOM после прокрутки; итоговый статус уже содержал 500 строк.
2. Диагностика headless, четыре сценария: 3 passed / 1 failed.
   Геометрия links: right=370.4375 при границе контейнера 370,
   scrollLeft=11. Таблица прошла. Диагностические вставки были только
   во временной копии тестов на iMac, не в рабочем дереве проекта.
3. Штатный Chromium, те же четыре сценария: **4 passed**, 32.8 с.
4. Штатный Chromium, полный набор: **255 passed**. Тесты и продуктовый
   код для устранения этих отказов не менялись. Повторы не требуются.

Логи этапов 1–3: `.tmp/s9b-full-attempt1.log`,
`.tmp/s9b-diagnostic-attempt2.log`, `.tmp/s9b-native-focus-attempt3.log`.

Прежние срезы сохраняют собственные счётчики: первоначальная реализация
5/5 (последний запуск — Vite timeout); диагностика старта 3 запуска,
startup-spec 1 passed; целевая приёмка 5/5 с итогом **38/38 passed**
в `.tmp/s9b-acceptance-attempt5.log`. RED до реализации и два прохода
self-review кода экспорта были выполнены ранее и не повторялись.

## Следующий шаг и границы

Следующий функциональный срез — S10: администрирование; начинать с
пользователей согласно `plan.md` и `docs/specs/admin.md`.
M-MEM-EXPORT на ×1M по §7.2 ACCEPTANCE остаётся в S13/S15: UX-6 и замер
RSS pytest S9a на 200001 строк не заменяют этот протокол. Поэтому общий
DoD S9 по памяти пока не закрыт, хотя S9b завершён.
Состояние `.myflow/` не менялось; перед запуском контроллера его задачи
нужно сверить с локальными коммитами, как указано в архивной передаче.
