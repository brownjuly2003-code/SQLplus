# S10 — guard вызова расширений

Срез 2026-10-23 поверх текущего WIP S10, без commit/push и MyFlow.
Предыдущий срез: [реестр](s10-extensions-api.md).

## Поведение

- POST `/api/ext/{kind}/v1/ask` заменяет прежний ответ 501.
- Порядок: session → CSRF → author/admin → строгий DTO → report can_edit
  и точная версия/connection → active connection can_use → lookup registry.
  Admin также обязан иметь connection ACL; отказ ACL не продлевает idle.
- Контекст проверяется по metadata, без чтения SQL/parameters черновика.
  Несуществующий report — 404; нет can_edit — 403; неверная версия либо
  несовпадение connection — 400 до поиска расширения.
- Question: непустая строка ≤65536 UTF-8 bytes; strict bigint connection_id,
  slug, positive integer draft_version; неизвестные поля запрещены.
  Optional context передаётся парой; два null означают отсутствие context.
- Нет kind/name: 503 extension_unavailable / not_configured; disabled row:
  такой же класс с reason=disabled. Имена сравниваются без учёта регистра.
- В core пока нет X1-адаптера. Enabled row возвращает 503 с reason=unreachable
  и message_key=extension.adapter_unavailable. Это доступность адаптера,
  а не результат сетевой проверки провайдера. Provider не вызывается,
  секреты не расшифровываются, target metadata и ext-run не создаются.
- OpenAPI ExtAskRequest и generated TypeScript обновлены.

## Проверки

- До реализации тест на iMac получил 501 вместо ожидаемого 503.
- iMac: `pytest -q tests/test_extensions_guard_s10.py
  tests/test_extensions_discovery_s10.py tests/test_admin_extensions_s10.py
  tests/test_endpoint_stubs.py tests/test_openapi_diff.py`:
  **166 passed**, 46.58 с, SQLPLUS_S10_EXIT=0.
- Проверены роли/CSRF, ACL/inactive connection, отсутствие idle refresh
  после ACL refusal, report ACL/version/connection, UTF-8 byte boundary,
  request validation, все три registry состояния, unknown/malformed kind.
- После каждого extension refusal catalog/auth-me/readiness — 200;
  run table пуста, target connect counter равен 0; вопрос не попал в лог.
- Runner остановил свой PG16, PG14 listener не менялся.
- `python tools/web_gate.py static`: exit 0 (typecheck, Prettier, api:check).
- Scoped Ruff с `--extend-select E402` и `git diff --check`: exit 0.
- Полный API-набор, реальное SQL-выполнение после отказа и браузерный DoD
  не запускались; HTTP transport, success response и audit относятся к X1.

## Следующее

- Интерфейс реестра, discovery в shell и скрытие «Спросить» без enabled rows.
- Общий DoD S10 остаётся открыт; X1 — отдельный опциональный трек.
