# S10 — управление подключениями

Состояние на 2026-10-22: срез подключений реализован и проверен.
HEAD — `3e96664`; изменения локальные, без commit/push.
Прежний WIP пользователей сохранён: [s10-users.md](s10-users.md).
Работа выполнена вне MyFlow, `.myflow/` не менялся.

## Реализация

- `/admin/connections` доступен только admin; навигация Users/Connections.
- Список по 20 записей: search/is_active/cursor в URL, явные empty/error,
  повтор загрузки. `connection_id` открывает Sheet и переживает reload.
- Создание через существующий S2c API: сервер проверяет соединение и права
  до сохранения. Редактируются metadata, SSL, concurrency и восемь бюджетов.
- Секрет local_aead/env вводится только для записи, очищается после любого
  ответа. Смена секрета/активности требует подтверждения.
- Отдельные test connection и grant audit: ошибки видны; аудит показывает
  схемы, таблицы, функции, TEMP/superuser/createdb и предупреждение о записи.
- ACL ролей и отдельных пользователей: поиск пользователя, редактирование
  и полная замена с подтверждением. Сохраняется семантика S2c.
- Таблица прокручивается в своей области, мобильная карточка — вертикально;
  закрытие карточки возвращает фокус открывшей кнопке.
- Новые page/lib/navigation и 11 browser tests. Client содержит безопасные
  DTO для старых untyped OpenAPI-ответов S2c. Backend, зависимости и generated
  contract в этом срезе не менялись; их WIP относится к прежнему users.

## Свежие проверки

- Windows: `python tools/web_gate.py static` — exit 0: TypeScript,
  Prettier, соответствие OpenAPI. После изменения README его отдельная
  проверка Prettier также прошла.
- iMac, build + Chromium: `tests/admin-connections.spec.ts`,
  `tests/admin-users.spec.ts`, `tests/foundation.spec.ts` — **50 passed**,
  `SQLPLUS_S10_EXIT=0`, 134 с с подготовкой браузера.
  Лог: `.tmp/s10-connections-browser-green.log`.
- Проверены create/test/audit, rotation, отключение и отмена подтверждения,
  очистка секрета при 409, реальная ошибка соединения, ACL роли/пользователя,
  budgets/metadata, фильтры/pagination/reload и запрет author/viewer.
- Axe: zero violations на списке/карточке при 1440/light и 390/dark.
  Incomplete модального фокуса проверяется адресно полным Tab/Shift+Tab
  и попыткой фокуса скрытых элементов, по образцу foundation tests.
  Для единственного color-contrast incomplete строки о секрете проверяются
  точные rule/target/message, непрозрачный фон карточки, contrast >= 4.5:1
  по вычисленным sRGB-цветам и отсутствие перекрытий текстовых фрагментов.
  Другие incomplete не разрешены; axe rules/targets не исключены.
- iMac, `pytest -q tests/test_admin_connections_s2c3.py
  tests/test_admin_users_s10.py tests/test_openapi_diff.py ../tests` —
  **265 passed, 1 skipped**, exit 0, 62.47 с.
  Лог: `.tmp/s10-connections-api-green.log`.
- Runner остановил свой PG16 после обоих прогонов; PG14 не изменился.
- Просмотрены `docs/img/s10-connections-{list-,}{1440,390}.png` и обновлённые
  `s10-users-{1440,390}.png`. Full-page снимки Sheet включают фон за пределами
  viewport; карточка занимает viewport и имеет собственную прокрутку.
- Два прохода self-review завершены. `git diff --check` — exit 0.
  Полные API/Playwright-наборы не повторялись; граница проверки — указанные
  спеки и корневые tests. Предыдущий полный gate — в `s9b-export.md`.

## Диагностика и оставшаяся работа

Browser: 1) обёртка прервана PowerShell stderr redirect до тестов;
2) RED по отсутствующей таблице до реализации; 3) 45/48 passed;
4) 49/50 passed; 5) 50/50 passed. Исправлен отступ admin navigation,
аудит ждёт загрузки/анимации, incomplete проверяются адресно.
Попытки этого browser-среза исчерпаны; зелёный результат не повторять
без нового изменения/отдельного среза. Static после расширения проверки
контраста выявил строгие TS array types; они исправлены, проверка зелёная.
Остаются прежние предупреждения Vite о chunk >500 kB и Starlette/AnyIO.

Существующий PUT connection ACL не имеет optimistic locking: одновременные
сохранения могут перезаписать друг друга; серверный контракт не расширялся.
Следующие части S10 — журнал запусков, расширения и retention; общий DoD
S10 открыт. M-MEM-EXPORT на ×1M относится к S13/S15.

Runner: `.tmp/s10-users-run.ps1 -Mode api|e2e -Specs ... [-Screenshots]`.
Он держит SSH до `SQLPLUS_S10_EXIT`, использует disposable copy на iMac;
API и E2E запускать последовательно. Тесты с БД — на iMac.

По поручению владельца hh-бот в `/Users/julia/atv2` остановлен до работы
над SQLplus; дерево PID 46964 завершено, очереди сохранены.
Marker: `/Users/julia/atv2/_bot_off_1022_sqlplus_user.json`;
backup: `/Users/julia/atv2/_bak_bot_off_1022_sqlplus_user`. Бот не возобновлялся.
