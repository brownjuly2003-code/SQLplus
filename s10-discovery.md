# S10 — обнаружение включённых расширений

Срез 2026-10-23 поверх незакоммиченных изменений S10. Без commit/push.

## Изменения

- `GET /api/v1/extensions` реализован вместо 501, доступен author/admin.
- Возвращает только enabled rows: extension_id (строка), kind, name.
  Адрес сервиса, auth_ref и auth_configured не выбираются для ответа.
- Фильтр kind=nl, limit 1..100 (default 50), D11 cursor.
  Порядок kind,lower(name),id; курсор подписан и привязан к фильтру.
- Неизвестные/повторные параметры и некорректный cursor дают 400.
- Отключение исключает запись уже из следующего запроса страницы.
- Обновлены OpenAPI DTO, generated TypeScript и учёт оставшихся заглушек.

## Проверки

- До реализации тест на iMac получил ожидаемый 501 вместо 200.
- Новый набор: роли, пустой реестр, сортировка/пагинация, disabled,
  отключение между страницами, смена фильтра и подделка cursor,
  неверные query parameters, точный безопасный DTO.
- `python tools/web_gate.py static`: exit 0 (typecheck, Prettier, api:check).
- Scoped Ruff с `--extend-select E402`: exit 0.
- iMac: `pytest -q tests/test_extensions_discovery_s10.py
  tests/test_endpoint_stubs.py tests/test_openapi_diff.py`: **113 passed**,
  17.53 с, `SQLPLUS_S10_EXIT=0`; собственный PG16 остановлен runner.
  Первый общий прогон: 112 passed, одна ошибка устаревшего числа заглушек;
  после сверки маршрутов счётчик исправлен с 7 на 6.

## Осталось

- Admin CRUD реестра, guard `/api/ext/*`, подключение discovery к UI.
- Затем общий DoD S10. Discovery отдельно не завершает S10.
- Полный API-набор и браузерные тесты в этом срезе не запускались.
