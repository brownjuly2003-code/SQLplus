# S10 — управление пользователями

Состояние на 2026-10-22: срез пользователей реализован и проверен.
Исходный HEAD — `3e96664`; изменения локальные, без commit/push.
Работа выполнена вне MyFlow, состояние `.myflow/` не менялось.

## Реализация

- Четыре admin API: список, создание, PATCH имени/роли/активности,
  выпуск одноразовой ссылки сброса. Строгие тела, CSRF и admin guard;
  ответы содержат только безопасные metadata.
- Список: role/is_active/search, буквальный поиск по имени/логину,
  подписанная keyset pagination по lower(login), id. Создание:
  case-insensitive uniqueness и общая парольная политика 15–1024 символа.
- Смена роли/деактивация и отзыв сессий проходят в одной транзакции.
  Изменение имени/no-op не отзывают сессии; reactivation не оживляет их.
- Reset URL использует public origin, fragment и текущий password state;
  lifetime 60–86400 секунд, default 900. Повтор после reset невалиден.
- `/admin/users`: URL-фильтры, страницы по 20, create/edit Dialog,
  подтверждение изменения доступа, отдельные empty/error состояния.
  Изменение своего доступа возвращает на вход.
- Временный пароль очищается после ответа; reset URL живёт только в
  открытом диалоге, получает фокус/выделение для копирования.
- На узком экране фильтры открываются в Sheet, таблица прокручивается
  внутри своей области. Используется существующая тема интерфейса.
- OpenAPI types обновлены штатным генератором; plan, API/web README,
  SCREENS и admin spec отражают частичное выполнение S10.

## Свежие проверки

- iMac, focused API: `tests/test_admin_users_s10.py`, `test_auth_s2b2.py`,
  `test_endpoint_stubs.py`, `test_admin_connections_s2c3.py`,
  `test_openapi_diff.py` — **186 passed**, exit 0, 54.50 с.
- iMac, build и штатный видимый Chromium: `tests/admin-users.spec.ts`,
  `tests/foundation.spec.ts`, `tests/reset.spec.ts` — **43 passed**,
  включая 10 новых users tests, `SQLPLUS_S10_EXIT=0`, 81 с с подготовкой.
  Лог: `.tmp/s10-users-browser-green.log`.
- Проверены создание и вход viewer, подтверждение/отмена изменения роли,
  отзыв чужой сессии, деактивация, фильтры/reload/empty, duplicate login,
  очистка пароля, настоящий reset flow, запрет author/viewer, invalid URL,
  pagination/reload/reset cursor и выход при смене собственной роли.
- Клавиатура, светлая тема 1440 px, тёмная 390 px: axe violations/incomplete
  пусты. Снимки просмотрены: `docs/img/s10-users-1440.png`,
  `docs/img/s10-users-390.png`; продуктовый код после снимков не менялся.
- iMac: корневые `pytest -q ../tests` — **193 passed, 1 skipped**,
  exit 0, 6.83 с. Runner остановил свой PG16; чужой PG14 не изменился.
- Windows: scoped Ruff check/format четырёх изменённых API-файлов;
  API index — 51 endpoint, 22 error classes. Web static включает
  TypeScript, Prettier и соответствие сгенерированного OpenAPI.
- Полные API/Playwright-наборы в этом срезе не повторялись: свежая
  проверка ограничена пользователями и затронутой смежной функциональностью.
  Последний полный gate предыдущего среза описан в `s9b-export.md`.

## Диагностика и границы

API: RED до реализации; второй запуск дал 175 passed / 7 failed
(ошибка настройки fixture в новых тестах и старые ожидания 501).
После исправлений третий запуск — 186 passed. Browser: ошибочный line filter
сначала не нашёл тестов; затем получен RED по отсутствующей таблице.
Первый запуск после реализации и расширения сценариев — 43/43 passed.
Два прохода self-review выполнены; незакрытых дефектов среза не найдено.
Попытка Ruff с API-конфигурацией на внешнем `web/tests/api_fixture.py`
дала 7 замечаний к прежним импортам/noqa/timezone; эти строки не менялись.
Сам fixture проверен реальным запуском браузерного набора.
Сохраняются прежние предупреждения Vite о chunk >500 kB и Starlette/AnyIO.

Следующая часть S10 — подключения: проверить существующий сервер S2c,
затем реализовать экран и его приёмку. Журнал, расширения, retention
и общий DoD S10 остаются открыты. M-MEM-EXPORT на ×1M — в S13/S15;
функциональные проверки экспорта его не заменяют.

Временный runner: `.tmp/s10-users-run.ps1 -Mode api|e2e -Specs ...`;
`-Screenshots` сохраняет снимки в remote docs/img. Он держит SSH до
`SQLPLUS_S10_EXIT`, использует disposable copy на iMac; два remote run
одновременно не запускать. Тесты с БД остаются на iMac, не на Windows.
