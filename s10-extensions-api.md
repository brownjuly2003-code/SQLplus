# S10 — административный API расширений

Срез 2026-10-23 поверх текущего WIP S10. Без commit/push и MyFlow.
Предыдущий срез: [discovery](s10-discovery.md).

## Реализовано

- GET/POST `/api/v1/admin/extensions`, GET/PATCH/DELETE по extension_id.
- Только admin; изменяющие запросы требуют CSRF до разбора тела.
- Список: enabled, limit 1..100, подписанный D11 cursor; порядок
  kind,lower(name),id. Курсор привязан к endpoint и фильтру.
- Строгие JSON и модели: kind=nl неизменяем, имя trim 1..256,
  URL http/https с hostname, без userinfo, некорректного порта и пробелов.
- Auth хранится через существующий row-bound AES-GCM envelope.
  В ответах только auth_configured; auth=null очищает, отсутствие сохраняет.
  Изменение/очистка секрета берёт maintenance lock перед row lock,
  устаревшая версия ключа даёт 503 без частичной записи.
- Имена уникальны без учёта регистра; конфликт create/patch — 409.
  Enabled запись нельзя удалить (409); отключённая удаляется с пустым 204.
- Включение/отключение отражается в discovery на следующем запросе.
- OpenAPI и generated TypeScript обновлены. Осталась одна заглушка:
  POST `/api/ext/{kind}/v1/ask`.

## Проверки

- Red до реализации: create вернул 501 вместо 201 на iMac.
- iMac: `pytest -q tests/test_admin_extensions_s10.py
  tests/test_extensions_discovery_s10.py tests/test_endpoint_stubs.py
  tests/test_openapi_diff.py`: **145 passed**, 34.27 с, SQLPLUS_S10_EXIT=0.
- Затем два дополнительных теста этого же набора: stale key version
  (create/replace/clear без частичной записи) и duplicate JSON без утечки
  токена: **2 passed**, 2.69 с, SQLPLUS_S10_EXIT=0.
- Проверены decrypt сохранённого auth, замена/очистка, безопасный DTO,
  default disabled, lifecycle, роли/CSRF, пагинация, конфликт и rollback,
  невалидные URL/patch/query, missing row и связь с discovery.
- `python tools/web_gate.py static`: exit 0, typecheck/Prettier/api:check.
- Runner остановил собственный PG16, listener PG14 не менялся.
- Полный API-набор и браузерные тесты не запускались; UI ещё не добавлен.

## Следующее

- Guard `/api/ext/*` и интерфейс реестра; discovery подключить к shell.
- Общий DoD S10 остаётся открыт. Реальный NL adapter/save-to-draft — X1.
