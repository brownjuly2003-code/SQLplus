# SQLplus v1 — HTTP API

Статус: контракт S1a, уточнённый evidence gate S1c. Документ задаёт внешний HTTP-контракт v1 для
`sqlplus-api`. Источники истины для модели и исполнения:
`ARCHITECTURE.md`, `DATA_MODEL.md`, `EXEC_PIPELINE.md` и `ACCEPTANCE.md`.
OpenAPI генерируется из кода в S2a и обязан совпадать с разделом
«Индекс эндпоинтов» по method, path и response status.

## Конвенции

### Base path и представления

- JSON API живёт под `/api/v1`. Маршрут расширения сохраняет отдельную
  версию внешнего контракта: `/api/ext/{kind}/v1/ask`. Health endpoints
  находятся вне base path: `/health/live` и `/health/ready`.
- JSON кодируется UTF-8 без BOM. Request с JSON использует
  `application/json`; обычный JSON response —
  `application/json; charset=utf-8`.
- View, preview и drill при успехе используют
  `application/x-ndjson; charset=utf-8`. Export после успешного preflight
  использует `text/csv; charset=utf-8`. Точные streaming-границы описаны
  ниже и в `EXEC_PIPELINE.md` §§8, 13.
- Каждый response получает `X-SQLplus-Trace-Id`. Это UUID запроса; для
  execution endpoints он равен `run.trace_id`. До создания `run` тот же
  идентификатор остаётся только в response и structured log.
- Каждый response несёт `Cache-Control: no-store`: JSON, потоки NDJSON и CSV,
  конверты ошибок до и после session guard, health. Ни browser, ни shared
  cache ответ не хранят (S12-WEB-01).
- CORS не включён: ни один response не несёт заголовков `Access-Control-*`,
  какой бы `Origin` ни назвал запрос. Preflight `OPTIONS` — метод, которого
  индекс не объявляет: `404 not_found` без `Allow`.
- Неизвестные JSON fields и duplicate object keys запрещены. Ошибка JSON
  syntax либо query/body DTO возвращает `400 invalid_request`; validation
  runtime execution inputs после разрешения ревизии возвращает
  `400 invalid_parameter` для report parameters и sort.
- Raw JSON request body ограничен 1 MiB (1 048 576 bytes) для каждого
  endpoint со strict JSON body. Больший body даёт `400 invalid_request`
  (`details.message_key=request.invalid`), остаток не читается. Пробелы
  JSON входят в лимит, но ниже него не влияют на результат.
- Path parameters проверяет router до DTO. Значение, не соответствующее wire
  rule идентификатора, не совпадает с route и возвращает `404 not_found`, а не
  `400 invalid_request`.
- Method, который индекс эндпоинтов не объявляет для path, обрабатывается как
  неизвестный маршрут: `404 not_found` в четырёхпольном конверте, никогда
  HTTP 405 и без заголовка `Allow`.
- Маршруты API — только под `/api` и `/health`. При заданном
  `SQLPLUS_WEB_ROOT` остальные пути отдаёт HTML shell, а не API
  (`docs/specs/ui-shell.md`); без него они — неизвестный маршрут.

### Идентификаторы и время

| Вид | Wire type | Правило |
|---|---|---|
| `user_id`, `report_id`, `connection_id`, `revision_id`, `link_id`, `extension_id`, `event_id` | string | Положительный PostgreSQL `bigint` как base-10 без знака `+` и leading zero |
| `trace_id` | string | Lowercase canonical UUID 8-4-4-4-12 |
| `slug` | string | `^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$`; сравнение без учёта регистра, в response сохраняется исходное написание |
| `kind` | string | `^[a-z][a-z0-9_-]{0,31}$`; well-formed, но неизвестное значение проходит в extension lookup |
| `version`, `revision_no`, `position` | integer | JSON integer в границах модели; `version` и `revision_no` положительны, `position` неотрицателен |
| timestamp | string | RFC 3339 UTC с суффиксом `Z`; точность microseconds |
| date | string | ISO 8601 `YYYY-MM-DD` |

`bigint` никогда не передаётся JSON number: это исключает потерю точности в
JavaScript. `null` используется только там, где колонка модели допускает
NULL или поле явно объявлено nullable.

### Session, CSRF, role и ACL

Cookie называется `__Host-sqlplus_session`; это opaque random token. Сервер
хранит только hash. Атрибуты: `HttpOnly; Secure; SameSite=Lax; Path=/`, без
`Domain`: префикс `__Host-` требует их, и browser не примет cookie с этим
именем от соседнего subdomain. Сервер ищет cookie во всех полях `Cookie` по
точному имени: без Unicode whitespace, другого регистра и percent-decoding;
значение не раскавычивается. Два значения этого имени дают
`401 unauthenticated`, а не выбор одного (`docs/SECURITY.md` §5.3). Login
всегда ротирует session. Idle expiry, absolute expiry, revoke или
`is_active=false` дают `401 unauthenticated`.

CSRF token возвращают login, password change и `GET /api/v1/auth/csrf`.
Клиент передаёт его в `X-CSRF-Token`. Заголовок обязателен для каждого
аутентифицированного `POST`, `PUT`, `PATCH` и `DELETE`; login и одноразовый
password reset являются публичными исключениями. `GET` CSRF не требует.
Ошибка даёт `403 csrf` и не засчитывается как ACL-проверка.

`GET /api/v1/auth/csrf` ротирует token, только если заголовка
`Sec-Fetch-Site` нет либо он один и равен `same-origin` или `none` (адрес
набран пользователем). Другое значение или несколько заголовков дают
`403 csrf` после session stage, и token не меняется: cross-site навигация
несёт cookie `SameSite=Lax`, и её ротация обнуляла token открытой вкладки
(ревью 2026-10-24, находка 9).

Guard выполняется строго в порядке:

1. session и активность principal;
2. CSRF, если method изменяющий;
3. role gate, если endpoint ограничен ролью;
4. resource ACL и затем `connection_acl`, если они нужны.

Отсутствующий для endpoint этап пропускается без перестановки остальных.
Этапы 1–2 читают строку session без блокировки; последний шаг принятого
guard — продление idle expiry под `FOR UPDATE` этой строки — повторяет оба
решения: revoke, deactivation или ротация CSRF, закоммиченные раньше этой
блокировки, дают `401 unauthenticated` либо `403 csrf`. Logout, logout-all,
password change и выдача reset link повторяют их ещё раз под блокировкой в
своей transaction. Остальной запрос, принятый guard до такого commit,
завершается от имени принятой identity (S12-AUTH-02, `SECURITY.md` §5.2).
Role `admin` открывает `/admin/*`, но не обходит `report_acl` или
`connection_acl` при работе с отчётами. Отказ role/ACL возвращает
`403 denied` без target data.

### Error envelope

Ошибка до начала stream имеет единственную форму:

```json
{
  "error_class": "invalid_request",
  "message": "Краткое безопасное описание",
  "details": {"message_key": "request.invalid"},
  "trace_id": "018f47e2-6d2c-7a70-8d6b-1dc93f124001"
}
```

Все четыре поля обязательны; `details` всегда object, хотя может быть пустым.
Для `invalid_parameter` он содержит `name: string|null`: точное имя report
parameter, `"sort"` для runtime sort либо null для ошибки всего parameters
object. Если ошибку вызвал ключ запроса, которого нет среди parameters
ревизии, `name` — этот ключ после NFC: echo собственного input caller, в
`run`, `GET /runs/{trace_id}` и логи он не попадает. Значение rejected input
в envelope не возвращается.
Для `sql_rejected` `details` содержит стабильный `message_key` и обязательное
`position`: `{byte: integer, line: integer, column: integer}|null`. pglast 8.4
возвращает null для writable DML nodes, `LockingClause` и syntax error в EOF;
отсутствие позиции в этих случаях не меняет `error_class`.
Raw SQL values, passwords, secret envelopes и auth configuration в envelope
не попадают. После NDJSON header ошибка идёт только error trailer при HTTP
200. После CSV response start JSON/trailer невозможен; terminal outcome
читается через `GET /api/v1/runs/{trace_id}`.

### Idempotency и optimistic locking

`Idempotency-Key` — обязательный ASCII header длиной 1–256 bytes для seal,
publish и retire. Scope совпадает с ограничениями модели:

- seal: `(report_id, Idempotency-Key)`;
- publish/retire: `(report_id, action, Idempotency-Key)`.

Ключи сохраняются столько же, сколько `report_revision` и
`publication_event`: в v1 они не purge-ятся. Replay с тем же semantic body
возвращает сохранённый outcome и тот же success status; reuse ключа с иным
`version` для seal либо иным `revision_id` внутри одного
`(report_id, action, Idempotency-Key)` для publish/retire даёт
`409 idempotency_conflict`. Разные actions имеют независимые scopes: publish
может записать retire прежней ревизии и publish новой с одним ключом.

Optimistic lock передаётся полем `version` в JSON body; `If-Match` в v1 не
используется. `PUT draft`, seal и rollback сравнивают ожидаемую
`report_draft.version`. Несовпадение до execution даёт `409 conflict`.
Preview сравнивает version после target descriptor до NDJSON header и ещё
раз при успешном terminal metadata commit. Первая гонка возвращает JSON
`409 draft_conflict` без NDJSON bytes; гонка после header — HTTP 200 с error
trailer `draft_conflict`. В обоих случаях run=`failed/draft_conflict`,
захвата metadata нет. Успешный preview атомарно фиксирует columns/fingerprint,
`last_preview_at`, `version + 1` и terminal succeeded run; UI перечитывает draft.

`PUT /api/v1/reports/{slug}/acl` принимает optional `expected_entries` — ACL,
прочитанный клиентом. После блокировки report и повторной проверки
`can_manage_acl` отдельное чтение сравнивает его с текущим stored ACL.
Несовпадение даёт `409 conflict`, `message_key=acl.changed`, без записи.
UI всегда передаёт precondition; отсутствие поля сохраняет unconditional
replacement для прежних клиентов. Это защита только клиентов, передающих поле.

### Pagination

Metadata lists используют opaque `cursor` и `limit`: default 50, range
1..100. Response имеет `{items: T[], next_cursor: string|null}`. Cursor
связан с endpoint, filters и стабильным порядком; подмена либо reuse с иными
filters даёт `400 invalid_request`. Каталог сортируется по normalized folder,
normalized title и `report_id`; остальные lists — по своему timestamp/id,
указанному в endpoint.

**D11 — shared list cursor.** Первый producer — admin connections; S4a и S10
используют тот же helper. Wire form — canonical unpadded
`base64url(payload) + "." + base64url(mac)`. `payload` — compact UTF-8 JSON
with exact keys `v`, `e`, `f`, `k`: format version `1`, endpoint identifier,
base64url SHA-256 of the canonical normalized filters JSON, and the last sort
key. `mac` is HMAC-SHA256 of the payload bytes with
`K_cursor = HKDF-SHA256(master, info "sqlplus:v1:list-cursor")`. The decoder
requires the canonical form, exact payload shape, matching endpoint/filter
hash and a valid MAC; malformed, forged, foreign-endpoint or other-filter
cursors are `400 invalid_request`.

Execution использует OFFSET pagination: `offset` default 0 и `page_size`
default 100. `row_cap` — абсолютная граница всего результата:
`remaining_row_cap=row_cap-offset`, effective page size не превышает остаток.
`offset >= row_cap` отклоняется как 400 `invalid_request` до обращения к
target. Snapshot между requests не удерживается; `complete` относится к одной
странице.

## Индекс эндпоинтов

| METHOD | PATH | Доступ | Успех | Ошибки |
|---|---|---|---|---|
| POST | /api/v1/auth/login | public | 200 | 400 invalid_request, 401 unauthenticated, 503 service_unavailable |
| POST | /api/v1/auth/logout | session + CSRF | 204 | 401 unauthenticated, 403 csrf, 503 service_unavailable |
| POST | /api/v1/auth/logout-all | session + CSRF | 204 | 401 unauthenticated, 403 csrf, 503 service_unavailable |
| GET | /api/v1/auth/me | session | 200 | 401 unauthenticated, 503 service_unavailable |
| GET | /api/v1/auth/csrf | session | 200 | 401 unauthenticated, 403 csrf, 503 service_unavailable |
| PUT | /api/v1/auth/password | session + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 503 service_unavailable |
| POST | /api/v1/auth/password/reset | reset token | 204 | 400 invalid_request, 503 service_unavailable |
| GET | /api/v1/reports | session + row ACL | 200 | 400 invalid_request, 401 unauthenticated, 503 service_unavailable |
| GET | /api/v1/connections | author/admin + connection ACL | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| POST | /api/v1/reports | author/admin + connection ACL | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| GET | /api/v1/reports/{slug} | report ACL | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/draft | author/admin + can_edit | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| PUT | /api/v1/reports/{slug}/draft | author/admin + can_edit + connection ACL | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| POST | /api/v1/reports/{slug}/preview | author/admin + can_edit + connection ACL | 200 | 400 invalid_request, 400 invalid_parameter, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 draft_conflict, 422 sql_rejected, 422 byte_cap, 502 driver, 503 connection, 503 queue_timeout, 503 service_unavailable, 504 timeout |
| POST | /api/v1/reports/{slug}/seal | author/admin + can_edit + connection ACL | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 409 idempotency_conflict, 422 sql_rejected, 503 service_unavailable |
| POST | /api/v1/reports/{slug}/publish | author/admin + can_publish + connection ACL | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 409 idempotency_conflict, 503 service_unavailable |
| POST | /api/v1/reports/{slug}/retire | author/admin + can_publish + connection ACL | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 409 idempotency_conflict, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/acl | author/admin + can_manage_acl | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/acl/principals | author/admin + can_manage_acl | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| PUT | /api/v1/reports/{slug}/acl | author/admin + can_manage_acl | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/history | author/admin + can_edit | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/revisions/{revision_id} | author/admin + can_edit | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/reports/{slug}/revisions/{revision_id}/diff | author/admin + can_edit | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| POST | /api/v1/reports/{slug}/rollback | author/admin + can_edit + connection ACL | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| POST | /api/v1/reports/{slug}/run | can_view + published | 200 | 400 invalid_request, 400 invalid_parameter, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 schema_drift, 422 sql_rejected, 422 byte_cap, 502 driver, 503 connection, 503 queue_timeout, 503 service_unavailable, 504 timeout |
| POST | /api/v1/reports/{slug}/drill | can_view source/target + published | 200 | 400 invalid_request, 400 invalid_parameter, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 schema_drift, 422 sql_rejected, 422 byte_cap, 502 driver, 503 connection, 503 queue_timeout, 503 service_unavailable, 504 timeout |
| POST | /api/v1/reports/{slug}/export | can_view + can_export + export_allowed | 200 | 400 invalid_request, 400 invalid_parameter, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 schema_drift, 422 sql_rejected, 422 byte_cap, 502 driver, 503 connection, 503 queue_timeout, 503 service_unavailable, 504 timeout |
| GET | /api/v1/runs/{trace_id} | run owner/admin; чужой trace — 404, как неизвестный | 200 | 400 invalid_request, 401 unauthenticated, 404 not_found, 503 service_unavailable |
| GET | /api/v1/admin/users | admin | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| POST | /api/v1/admin/users | admin + CSRF | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 409 conflict, 503 service_unavailable |
| PATCH | /api/v1/admin/users/{user_id} | admin + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| POST | /api/v1/admin/users/{user_id}/reset-link | admin + CSRF | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/admin/connections | admin | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| POST | /api/v1/admin/connections | admin + CSRF | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 409 conflict, 503 connection, 503 service_unavailable, 504 timeout |
| GET | /api/v1/admin/connections/{connection_id} | admin | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| PATCH | /api/v1/admin/connections/{connection_id} | admin + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| POST | /api/v1/admin/connections/{connection_id}/test | admin + CSRF | 200 | 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 503 connection, 503 service_unavailable, 504 timeout |
| POST | /api/v1/admin/connections/{connection_id}/grant-audit | admin + CSRF | 200 | 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 503 connection, 503 service_unavailable, 504 timeout |
| GET | /api/v1/admin/connections/{connection_id}/acl | admin | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| PUT | /api/v1/admin/connections/{connection_id}/acl | admin + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 503 service_unavailable |
| GET | /api/v1/admin/runs | admin | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| GET | /api/v1/admin/extensions | admin | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| POST | /api/v1/admin/extensions | admin + CSRF | 201 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 409 conflict, 503 service_unavailable |
| GET | /api/v1/admin/extensions/{extension_id} | admin | 200 | 401 unauthenticated, 403 denied, 404 not_found, 503 service_unavailable |
| PATCH | /api/v1/admin/extensions/{extension_id} | admin + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| DELETE | /api/v1/admin/extensions/{extension_id} | admin + CSRF | 204 | 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 409 conflict, 503 service_unavailable |
| POST | /api/v1/admin/retention/purge | admin + CSRF | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 503 service_unavailable |
| GET | /api/v1/extensions | author/admin + enabled registry | 200 | 400 invalid_request, 401 unauthenticated, 403 denied, 503 service_unavailable |
| POST | /api/ext/{kind}/v1/ask | author/admin + connection ACL + enabled extension | 200 | 400 invalid_request, 401 unauthenticated, 403 csrf, 403 denied, 404 not_found, 503 connection, 503 extension_unavailable, 503 service_unavailable |
| GET | /health/live | public | 200 | — |
| GET | /health/ready | public | 200 | 503 service_unavailable |

## Классы ошибок

| error_class | HTTP status | Значение |
|---|---|---|
| invalid_request | 400 | JSON, query, cursor или DTO нарушает HTTP-контракт; это не adaptation параметров отчёта |
| invalid_parameter | 400 | Report parameter отсутствует, неизвестен, имеет неверный type/range или нарушает allowed_values, либо runtime sort невалиден; `details.name` содержит parameter name, `"sort"` или null для всего parameters object |
| unauthenticated | 401 | Cookie отсутствует/невалидна, session истекла/revoked либо credentials неверны; login не раскрывает существование login и действующий lockout |
| csrf | 403 | `X-CSRF-Token` отсутствует, не совпадает с session или истёк вместе с ней |
| denied | 403 | Role, ownership, report ACL, connection ACL, published state или immutable drill link не разрешает действие |
| not_found | 404 | Path identifier malformed на router boundary либо ресурс не существует после applicable guard-проверок; ответ не раскрывает чужой ресурс |
| conflict | 409 | Optimistic version, slug/name, current publication, link compatibility или иной resource-state precondition конфликтует; PUT report ACL: `acl.changed` при stale precondition, `resource.conflict` при снятии последнего effective manager |
| schema_drift | 409 | Descriptor published execution не совпал с sealed `schema_fingerprint`; run=`failed` |
| draft_conflict | 409 | Version preview изменилась между target execution и assist update; run=`failed`; до header JSON 409, после header HTTP 200 с error trailer |
| idempotency_conflict | 409 | Тот же scoped `Idempotency-Key` повторён с другим semantic body |
| sql_rejected | 422 | Tokenizer, recursive AST, placeholder, alias или seal validation отклонил SQL |
| byte_cap | 422 | Header/framing либо первая bounded row не помещается до полезного progress; run=`failed` |
| cancelled | 499 | Client disconnect или shutdown. При disconnect клиента уже нет, HTTP-ответа нет. При shutdown клиент получает 499 до начала ответа, после NDJSON header — HTTP 200 с error trailer |
| driver | 502 | Unsupported output descriptor до response start либо target driver/adaptation failure; run=`failed` |
| connection | 503 | Target connect, network или reset failure; run=`failed`, если он уже создан |
| queue_timeout | 503 | Истёк FIFO admission timeout до выдачи target lease; run=`failed` |
| service_unavailable | 503 | Assist, migrations или admission gate недоступны; execution fail-closed и target не вызывается |
| extension_unavailable | 503 | Extension disabled/not configured либо enabled upstream недоступен; details.reason различает состояния |
| timeout | 504 | Statement или overall deadline истёк; run=`failed` |
| deadline_reaper | 504 | Только сохранённый outcome `aborted` от reaper; status endpoint всё равно отвечает HTTP 200 |
| internal | 500 | Непредвиденная ошибка сервера до начала response: message общий, details = {"message_key": "server.internal"}, текст исключения, stack и значения в ответ и в лог не попадают; trace_id связывает ответ с access-записью |

## Общие схемы

В таблицах типов `T?` означает nullable, `T[]` — JSON array, `object<K,V>` —
JSON object с ключами `K`, а `json` — значение любого JSON type. Колонка
«Обяз.» относится к наличию поля, не к nullable. Response objects всегда
содержат перечисленные поля; request fields, не объявленные в схеме,
запрещены.

### Page и principal

`Page<T>` имеет два обязательных поля: `items: T[]` и
`next_cursor: string?`.

`Principal` и ACL-entry:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `role` | `admin|author|viewer`? | да | Ровно одно из `role` и `user_id` не null |
| `user_id` | id? | да | Ровно одно из `role` и `user_id` не null |

`ReportAclEntry` добавляет обязательные boolean `can_view`, `can_view_pii`,
`can_export`, `can_edit`, `can_publish`, `can_manage_acl`.
Те же strict правила применяются к `entries` и `expected_entries` PUT report ACL.
`ConnectionAclEntry` добавляет обязательный boolean `can_use`.

### Budget, sort и presentation

R1-A07: закрытая presentation schema ниже применяется при PUT draft,
seal и Git import. Неизвестные поля и произвольные ECharts options запрещены.

`Budget` — object, где допустимы только положительные integer keys
`row_cap`, `byte_cap`, `cell_cap`, `timeout_ms`, `overall_timeout_ms`.
Report-level object может только ужесточать profile default: `budget` — не
выше профиля view (preview берёт меньшее из своего профиля и `budget`),
`export_budget` — не выше профиля export. Connection
`default_budget` дополнительно допускает `lock_timeout`,
`idle_in_transaction_session_timeout`, `queue_timeout_ms`; его потолок —
профиль export, каждый kind берёт меньшее из своего профиля и значения
подключения, как определено в `EXEC_PIPELINE.md` §6.2. Неизвестный key
запрещён.
Concurrency хранится отдельно: `connection.max_concurrency` и global
`max_concurrent_runs`, не внутри `default_budget`.

`SortContractItem`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `column` | string | да | Точное уникальное имя output column |
| `direction` | `asc|desc` | да | Направление SQL ORDER BY |
| `nulls` | `first|last` | да | Явный NULLS FIRST/LAST |
| `tie_breaker` | boolean | да | При true колонка обязана иметь `is_key=true` |

`RunSortItem` содержит первые три поля без `tie_breaker`. Backend принимает
только `sortable=true` и всегда дописывает sealed tie-breakers.

`Visualization` — ровно `table` или `chart`. `table` допускает null config
либо config для переключения вида; `chart` требует ненулевой `ChartConfig`.

`ChartConfig` содержит ровно пять обязательных полей, без defaults/coercion:

| Поле | Тип | Контракт |
|---|---|---|
| `type` | `bar` или `line` | Только эти два вида |
| `x` | string, 1..128 | Точное имя scalar category column |
| `y` | string, 1..128 | Точное имя numeric column |
| `series` | string, 1..128, либо null | Группировка по category column; null — одна серия |
| `stacked` | boolean | true требует ненулевую series |

Каждая ссылка требует существующую колонку с `visible=true` и
`sensitivity=none`, независимо от `can_view_pii`. Numeric types: `smallint`,
`integer`, `bigint`, `numeric`, `real`, `double precision`. Category types:
numeric types плюс `text`, `varchar`, `uuid`, `boolean`, `date`, `timestamp`,
`timestamptz`. Arrays, `json/jsonb` и `bytea` не являются chart columns.

`ColumnFormat` — null (wire text) либо один из следующих закрытых objects:

| Object | Совместимый pg_type | Отображение |
|---|---|---|
| `{"kind":"plain"}` | Любой canonical output type | Wire text; legacy spelling сохранён |
| `{"kind":"text"}` | `text`, `varchar`, `uuid` | Plain text, без HTML |
| `{"kind":"number","decimals":n}` | Numeric types выше | Число с n десятичными знаками |
| `{"kind":"percent","decimals":n}` | Numeric types выше | Число ×100 с n знаками и % |
| `{"kind":"date"}` | `date` | ISO date |
| `{"kind":"datetime"}` | `timestamp`, `timestamptz` | ISO datetime с сохранением offset |
| `{"kind":"boolean"}` | `boolean` | Локализованное boolean text |

`n` — обязательный strict integer 0..6; boolean, string и дробное значение
не являются integer. У остальных kinds разрешён только `kind`. Formats
не меняют wire values или SQL sort; null/masked cells не форматируются.

Неверная presentation при PUT: HTTP 400 `invalid_request`, draft не меняется.
Seal повторяет проверку текущих metadata: HTTP 422 `sql_rejected`,
`details.message_key=seal.invalid_presentation`, revision не создаётся.
Git import использует ту же seal-проверку и атомарно отклоняет файл.
Безопасное отображение `ChartConfig` в локальные ECharts options —
`SCREENS.md` §5; API не принимает callbacks, HTML templates или options.

### Parameter, column и link

`ParameterSpec`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `name` | string | да | Tokenizer identifier, 1..128, без reserved prefix `__sqlplus_` |
| `pg_type` | enum | да | `text`, `smallint`, `integer`, `bigint`, `numeric`, `boolean`, `date`, `timestamptz` или `uuid` |
| `ui_type` | enum | да | Совместимый `text`, `number`, `boolean`, `date` или `datetime` |
| `required` | boolean | да | Явный null запрещён при true |
| `default_value` | json? | да | Wire form данного `pg_type`; null означает отсутствие default |
| `allowed_values` | json[]? | да | Не более 1000 values; null означает отсутствие ограничения |
| `sensitivity` | `none` | да | В v1 других значений нет |
| `position` | integer | да | Уникальное неотрицательное положение в UI |

`ColumnSpec`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `name` | string | да | Точный output alias, 1..128 |
| `pg_type` | string | да | Canonical PostgreSQL output type |
| `label` | string | да | Непустой label, до 256 characters |
| `format` | ColumnFormat? | да | Закрытый object выше либо null |
| `visible` | boolean | да | Входит ли колонка в result descriptor |
| `sortable` | boolean | да | Разрешена ли user sort |
| `is_key` | boolean | да | Допустима ли колонка как tie-breaker |
| `is_link_trigger` | boolean | да | Может ли колонка иметь immutable links |
| `sensitivity` | `none|pii|secret` | да | `pii`/`secret` запрещают `is_link_trigger=true` |
| `position` | integer | да | Уникальный output order |

`LinkSpec`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `link_id` | id | response | `draft_link.id` или `revision_link.id`; в PUT отсутствует |
| `trigger_column` | string | да | Source column с `visible=true`, `is_link_trigger=true` и `sensitivity=none` |
| `target_report_id` | id | да | Report, который автор видит, как GET report: `can_edit` либо published + `can_view` |
| `target_param_contract_hash` | sha256 | да | Published target hash на момент seal |
| `mapping` | `object<string,string>` | да | Target parameter name → существующая source column с `visible=true` и `sensitivity=none`; object непустой |
| `label` | string | да | Непустой label до 256 characters |
| `mode` | `navigate` | да | Единственный mode v1 |

`link_id` сервер выдаёт отдельно от write fields. Клиент никогда не задаёт
`target_report_id` или `mapping` на drill endpoint: он передаёт только
immutable `link_id` и source-row values.
`PUT draft` проверяет trigger и каждую source column из `mapping` в том же
draft, а seal повторяет проверку перед созданием revision. Отсутствующая,
невидимая либо `pii`/`secret` source column даёт `400 invalid_request` без
изменения draft или создания revision. В v1 links используют только visible
projection: скрытых transport columns нет. Скрыть используемую колонку можно
только вместе с удалением соответствующей связи в том же full replacement.

Новую цель link — id, которого нет среди links сохранённого draft, —
`PUT draft` принимает, только если автор видит этот report; неизвестный id
и невидимый report дают один `400 invalid_request`. Цель, уже сохранённая в
draft, остаётся и после потери права на неё: иначе отзыв ACL блокировал бы
любое сохранение. Seal отвечает невидимой цели тем же `409 conflict`, что
неизвестной, неопубликованной или с другим hash, до сравнения mapping с
параметрами цели (ревью 2026-10-24, находка 6).

### Report card, draft и revision

`CapabilitySet` содержит обязательные booleans `can_view`, `can_view_pii`,
`can_export`, `can_edit`, `can_publish`, `can_manage_acl` для текущего
principal.

`ReportCard`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `report_id` | id | да | `report.id` |
| `slug` | string | да | Stable external name |
| `title` | string | да | 1..256 characters |
| `description` | string | да | Может быть пустой |
| `folder` | string | да | До 512 characters |
| `owner_id` | id | да | `report.owner_id` |
| `status` | `published|draft|retired` | да | Current catalog state |
| `published_revision_id` | id? | да | Current immutable revision либо null |
| `schema_drift` | boolean | да | Вычисляется по последним runs текущей revision |
| `capabilities` | `CapabilitySet` | да | Эффективные report ACL текущего principal |
| `created_at` | timestamp | да | Время создания report |

`ReportView` содержит `report: ReportCard` и nullable
`revision: RevisionView?`.
`RevisionView` содержит обязательные `revision_id`, `revision_no`,
`visualization`, `chart_config`, `sort_contract: SortContractItem[]`,
`budget: Budget`, `export_budget: Budget`, `export_allowed`,
`param_contract_hash`, `schema_fingerprint`, `sealed_at`,
`parameters: ParameterSpec[]`, `columns: ColumnSpec[]`. Оно не содержит
`sql_text`, `bind_sql` или links, недоступные текущему principal. Разрешённые
row links приходят только из execution.

`ReportDraft` содержит:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `report_id`, `connection_id` | id | да | Stable report/connection IDs |
| `slug` | string | да | В v1 после создания не меняется |
| `version` | integer | да | Текущая optimistic version |
| `sql_text` | string | да | NFC + LF, без trim |
| `visualization` | Visualization | да | table либо chart; chart требует config |
| `chart_config` | ChartConfig? | да | Закрытый config выше либо null |
| `sort_contract` | `SortContractItem[]`? | да | До seal может быть null |
| `budget`, `export_budget` | `Budget` | да | Report-level caps |
| `export_allowed` | boolean | да | Дополнительный export gate |
| `base_revision_id` | id? | да | Revision, из которой создан draft, либо null |
| `updated_by` | id | да | Последний editor |
| `updated_at`, `last_preview_at` | timestamp? | да | `updated_at` не null; preview может быть null |
| `schema_fingerprint` | sha256? | да | Null до успешного preview |
| `parameters` | `ParameterSpec[]` | да | Полная ordered collection |
| `columns` | `ColumnSpec[]` | да | Полная ordered collection |
| `links` | `LinkSpec[]` | да | Полная ordered collection с response `link_id` |

`PutDraftRequest` — full replacement с обязательными полями `version`,
`sql_text`, `visualization`, `chart_config`, `sort_contract`, `budget`,
`export_budget`, `export_allowed`, `parameters`, `columns`, `links`.
Для каждого `links[]` поле `link_id` отсутствует. Изменение SQL,
parameters или column shape обнуляет preview fields; presentation-only edit
их сохраняет. Ответ — новый `ReportDraft` с `version + 1`.

`RevisionDetail` доступен только author/admin с `can_edit` и содержит все
поля `report_revision`, кроме `bind_sql`, плюс ordered
`parameters`, `columns`, `links`. Он включает `sql_text`, `sql_hash`,
`source_draft_version`, `sealed_by`, `note`. `bind_sql` остаётся внутренним,
чтобы endpoint не становился вторым источником generated SQL.

## Auth

Auth security invariant: password/hash и session token никогда не
возвращаются и не логируются; login ротирует session; password/role/activity
changes revoke старые sessions. Проверки endpoint выполняются в общем guard
order.

### Auth schemas

`UserSelf` содержит обязательные `user_id`, `login`, `display_name`, `role`.
`AuthSession` содержит `user: UserSelf`, `csrf_token`,
`session_expires_at`, `idle_expires_at`; все поля обязательны.

| Schema | Поля request |
|---|---|
| `LoginRequest` | `login: string`, `password: string` — оба обязательны |
| `PasswordChangeRequest` | `current_password: string`, `new_password: string` — оба обязательны |
| `PasswordResetRequest` | `token: string`, `new_password: string` — оба обязательны; token одноразовый |

Password policy (единая для change, reset и temporary password): новый
password — 15..1024 characters по Python `len`, без composition rules и без
normalization в v1 (NIST SP 800-63B-4 для single-factor). Нарушение даёт
`400 invalid_request` с `details.message_key=auth.password_policy`. Неверный
`current_password` в `PUT /api/v1/auth/password` даёт `400 invalid_request` с
`details.message_key=auth.current_password_invalid` и не меняет
`failed_attempts`, sessions или password hash: 401 заставил бы browser сбросить
session (SCREENS §2).

### Auth endpoints

| Endpoint | Назначение и guard | Request | Success response | Ошибки |
|---|---|---|---|---|
| `POST /api/v1/auth/login` | Public; проверяет credentials, failed attempts и lockout | `LoginRequest` | `200 AuthSession`; новая cookie и CSRF | `invalid_request`, `unauthenticated`, `service_unavailable` |
| `POST /api/v1/auth/logout` | session → CSRF; revoke только текущей session | Без body | `204`, body отсутствует, cookie очищена | `unauthenticated`, `csrf`, `service_unavailable` |
| `POST /api/v1/auth/logout-all` | session → CSRF; revoke всех sessions текущего user, включая текущую | Без body | `204`, body отсутствует, cookie очищена | `unauthenticated`, `csrf`, `service_unavailable` |
| `GET /api/v1/auth/me` | session | Без body/query | `200 UserSelf` | `unauthenticated`, `service_unavailable` |
| `GET /api/v1/auth/csrf` | session; ротирует только CSRF secret этой session и только без `Sec-Fetch-Site` либо с `same-origin` или `none` | Без body/query | `200 {csrf_token: string}` | `unauthenticated`, `csrf`, `service_unavailable` |
| `PUT /api/v1/auth/password` | session → CSRF; проверяет current password | `PasswordChangeRequest` | `200 AuthSession`; все старые sessions revoked, текущий browser получает новую cookie/CSRF | `invalid_request`, `unauthenticated`, `csrf`, `service_unavailable` |
| `POST /api/v1/auth/password/reset` | Public reset token, CSRF/session не применяются | `PasswordResetRequest` | `204`; token consumed, все sessions user revoked | `invalid_request`, `service_unavailable` |

После пяти неверных login attempts сервер ставит `locked_until` на 15 минут.
Login во время lockout password не проверяет и отвечает тем же
`401 unauthenticated`, что неизвестный login, неактивный user и неверный
password: тело совпадает с точностью до `trace_id`, Argon2id-работа та же
(S12-AUTH-01, `SECURITY.md` §5.1). Класса `423 locked` в контракте нет.
Reset token invalid/expired/used даёт
`400 invalid_request` с `details.message_key=auth.reset_token_invalid` без
различения причины (malformed, expired, forged, replayed, неактивный user).

## Catalog

Catalog invariant: viewer получает только reports с непустым
`published_revision_id` и эффективным `can_view=true`. Draft/retired rows не
попадают ни в list, ни в search, ни в command palette viewer. Author/admin
видит unpublished report только при `can_edit`; роль сама ACL не заменяет.

### Catalog requests

`GET /api/v1/reports` принимает query:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `folder` | string | нет | Точное normalized folder; отсутствие = все доступные folders |
| `status` | `published|draft|retired` | нет | Один status; недоступные строки всё равно отфильтровывает ACL |
| `search` | string | нет | 1..256; case-insensitive поиск по `slug`, `title`, `description` |
| `cursor` | string | нет | Opaque cursor предыдущей страницы |
| `limit` | integer | нет | 1..100, default 50 |

`CreateReportRequest`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `connection_id` | id | да | Active connection с эффективным `can_use=true` |
| `slug` | string | да | Case-insensitive unique; `new` в любом регистре зарезервирован для UI route `/authoring/new`, создание возвращает `400 invalid_request` |
| `title` | string | да | Непустой, до 256 characters |
| `description` | string | нет | Default `""` |
| `folder` | string | нет | Default `""`, до 512 characters |

Создание атомарно добавляет `report`, пустой `report_draft(version=1)` и
именной `report_acl` owner со всеми шестью permissions. `connection_id` и
`slug` после создания неизменяемы в v1; перенос создаётся как новый report.

### Catalog endpoints

| Endpoint | Назначение и guard | Request | Success response | Ошибки |
|---|---|---|---|---|
| `GET /api/v1/reports` | session → row ACL; list folders/search/status | Query выше | `200 Page<ReportCard>` | `invalid_request`, `unauthenticated`, `service_unavailable` |
| `POST /api/v1/reports` | session → CSRF → role author/admin → connection ACL | `CreateReportRequest` | `201 ReportDraft`, `Location: /api/v1/reports/{slug}/draft` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `GET /api/v1/reports/{slug}` | session → role any → report ACL; viewer требует published + can_view, editor может читать draft metadata по can_edit; неизвестный slug: viewer — `denied`, как закрытый report, author/admin — `not_found` | Path `slug`; без query/body | `200 ReportView`; current published revision либо null | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |

Для list и `GET report` status вычисляется одинаково: непустой
`published_revision_id` → `published`; иначе наличие retire event → `retired`,
отсутствие publication history → `draft`. Сохранение draft не меняет этот
catalog status. Для unpublished editor `revision=null`; response type —
`{report: ReportCard, revision: RevisionView?}`. SQL draft читается только
через authoring endpoint.

Для выбора подключения перед Ask, в create-report и «Сохранить как черновик»
существует отдельная безопасная проекция `ConnectionChoice`: обязательные
`connection_id: id` и `name: string`. `GET /api/v1/connections` принимает
optional `search`, `cursor`, `limit`, доступен только role author/admin и
возвращает `200 Page<ConnectionChoice>` только для active connections с
effective `connection_acl.can_use=true`; порядок —
`lower(name),connection_id`. Host, database, username, grants, budgets и secret
metadata не возвращаются. Viewer получает `403 denied`, а отсутствие доступных
строк — пустую страницу, не отказ.

## Run и drill

### Request schemas

`RunRequest`:

| Поле | Тип | Обяз. | Default / правило |
|---|---|---:|---|
| `parameters` | `object<string,json>` | да | Плоский object; exact names published contract |
| `sort` | `RunSortItem[]` | нет | Sealed user-visible prefix; default sealed sort |
| `offset` | integer | нет | 0; неотрицательный и строго меньше effective `row_cap` |
| `page_size` | integer | нет | 100; положительный, ограничен `row_cap-offset` |
| `timeout_ms` | integer | нет | Effective `timeout_ms`; положительный и может только уменьшить resolved `statement_timeout` |

`timeout_ms` является runtime override только для view-run. Значение выше
resolved budget отклоняется как `400 invalid_request`; принятое значение
входит в effective `run.budget`. Остальные budget keys в request запрещены.

`DrillRequest` использует path `slug` как source report и содержит:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `source_revision_id` | id | да | Должна оставаться current published revision source `slug` |
| `link_id` | id | да | `revision_link.id` внутри source revision |
| `values` | `object<string,json>` | да | Source-row wire values для колонок immutable mapping; target и mapping клиент не передаёт |
| `sort` | `RunSortItem[]` | нет | User sort уже target revision |
| `offset` | integer | нет | 0; строго меньше effective drill `row_cap` |
| `page_size` | integer | нет | 100, bounded by `row_cap-offset` |

Backend загружает link, target report и mapping из immutable revision,
проверяет source/target publication, target `can_view` и точное совпадение
`target_param_contract_hash`, затем применяет обычную parameter adaptation.
NULL trigger не создаёт link descriptor; произвольный `target` или `mapping`
в request отклоняется как unknown field.

`values` — object «имя source-колонки → wire value этой строки», в том виде,
в каком колонка названа в `Header.columns`, а значение пришло в `row.values`.
Ключом может быть только колонка source revision с `visible=true` и
`sensitivity=none`. Обязательны trigger-колонка link и каждая source-колонка
его mapping; остальные такие колонки строки допустимы и не используются.
Неизвестная, скрытая либо `pii`/`secret` колонка, отсутствие обязательной
колонки и NULL в trigger дают `400 invalid_request`, run не создаётся.
Значение sensitive-колонки клиент обратно не отправляет, даже когда видит его
raw. После mapping значения проходят adapter параметров target: нарушение
типа, `allowed_values` или `required` — `400 invalid_parameter`, где
`details.name` — имя параметра target. Mapped NULL остаётся NULL и не
заменяется `default_value`; параметр target вне mapping получает default по
общему правилу.

Отказы по ссылке неразличимы. `link_id` другой revision или другого отчёта,
несуществующий id, `source_revision_id` не текущей published revision,
target без публикации, с другим `param_contract_hash` либо без `can_view` у
principal дают один `403 denied` без причины: run не создаётся, target не
вызывается.

### NDJSON response

Порядок records фиксирован:

```text
{"type":"header","trace_id":"...","columns":[...],"page":{"offset":0,"size":100}}
{"type":"row","index":0,"values":[...],"links":[...],"truncated_cells":[]}
{"type":"trailer","completeness":"complete","stats":{"duration_ms":12,"row_count":1,"byte_count":240},"truncation_reasons":[],"error":null}
```

`Header.columns[]` имеет обязательные `name`, `label`, `pg_type`,
`wire_type`, `format`, `masked`. Порядок равен visible
`revision_column.position`. `page` содержит exact request `offset` и
effective `size`.
Для preview header дополнительно содержит `warnings: string[]`.
`preview.key_columns_not_unique` означает, что в ограниченной preview-выборке
найдены повторяющиеся наборы `is_key` колонок; это предупреждение не блокирует
результат. При отсутствии ключей или совпадений `warnings=[]`.

Каждая row без исключений содержит:

- `type="row"`, zero-based page `index` и positional `values`;
- `links[]` с exact shape `{revision_link_id: id, trigger_column: string, label: string,
  target_slug: string, params: object<string,json>}`; backend уже применил
  immutable mapping и disclosure checks; `trigger_column` — exact name из
  Header.columns, к этой ячейке frontend прикрепляет действие;
- `truncated_cells: integer[]`: обязательный sorted unique список zero-based
  column positions, `[]` при отсутствии cell truncation.

Descriptor выдаётся для link published revision, чей target опубликован с тем
же `param_contract_hash` и доступен principal по `can_view`: условия те же,
что у `POST drill`, поэтому показанная ссылка исполнима, а недоступная не
раскрывает ни label, ни slug цели. `revision_link_id` — значение для
`DrillRequest.link_id`; `params` — object «параметр target → wire value
source-колонки» по immutable mapping. Descriptors строки идут по возрастанию
`revision_link_id`. NULL либо обрезанный trigger и обрезанная mapping source
исключают только свой descriptor; NULL в mapping source, не являющейся
trigger, передаётся как `null`. Rows drill-результата несут links target
revision; preview всегда отдаёт `links=[]`.

Успешный trailer содержит `completeness: complete|complete_empty|truncated`,
`stats {duration_ms,row_count,byte_count}`, ordered unique
`truncation_reasons` из `page_size,row_cap,byte_cap,cell_cap` и `error=null`.
Backend сначала закрывает target transaction и фиксирует conditional terminal
update, затем отправляет trailer. Поэтому status endpoint сразу видит исход.

Для datasource `row_cap` — terminal reason с
`lastRow=offset+stats.row_count`. `page_size` и `byte_cap` без `row_cap`
nonterminal при положительном progress: следующий request использует
`offset+stats.row_count`. Единственный reason `cell_cap` terminal, потому что
source этого block уже исчерпан; вместе с другим reason он наследует его смысл.
`truncated` с нулевым progress запрещён как protocol failure.

Если ошибка возникает после header, HTTP остаётся 200, partial block не
принимается, а последняя record имеет:

```json
{
  "type": "trailer",
  "completeness": null,
  "stats": {"duration_ms": 91, "row_count": 17, "byte_count": 2401},
  "truncation_reasons": [],
  "error": {
    "error_class": "timeout",
    "message_key": "run.timeout",
    "retryable": true
  }
}
```

EOF без trailer — transport `connection` failure. Unsupported output
descriptor (domain над неподдержанным типом, array над domain, enum,
composite, range, extension/user type) всегда даёт
JSON `502 driver` с `details.message_key=run.unsupported_output_type` после
descriptor, но до NDJSON header. Ни одной NDJSON record при этом нет. Domain
над поддержанным типом получает canonical `pg_type` базового типа.

### RunStatus

`RunStatus` содержит обязательные поля:

| Поле | Тип | Контракт |
|---|---|---|
| `trace_id` | uuid | `run.trace_id` |
| `user_id` | id | Creator |
| `revision_id`, `draft_id`, `connection_id` | id? | Nullable точно по `run.kind` |
| `kind` | `view|preview|drill|export|ext` | Execution kind |
| `status` | `running|succeeded|failed|cancelled|aborted` | Current/terminal state |
| `completeness` | `complete|complete_empty|truncated`? | Только у succeeded |
| `started_at`, `deadline_at` | timestamp | Всегда заданы |
| `finished_at` | timestamp? | Null только у running |
| `row_count`, `byte_count` | integer | Только отправленные data rows/bytes по framing contract |
| `duration_ms` | integer? | Null у running, иначе неотрицательный |
| `error_class` | string? | Только failed/cancelled/aborted |
| `sql_hash` | sha256? | Null только у `kind=ext`; иначе hash фактически исполняемого canonical SQL |
| `schema_fingerprint_seen` | sha256? | Descriptor hash, если был получен |

Terminal combinations закрыты:

| Outcome | `status` | `completeness` | `error_class` |
|---|---|---|---|
| Непустой normal result | `succeeded` | `complete` или `truncated` | null |
| Пустой normal result | `succeeded` | `complete_empty` | null |
| Validation/target/preflight error | `failed` | null | Соответствующий class |
| Client disconnect или shutdown | `cancelled` | null | `cancelled` |
| Reaper после deadline+grace | `aborted` | null | `deadline_reaper` |

`GET run` отвечает 200 для любого сохранённого state, включая failed,
cancelled и aborted. Только creator этого run или role admin может его читать;
смена report ACL не лишает creator доступа к собственному audit outcome.

### Run endpoints

| Endpoint | Назначение и guard | Request | Success response | Ошибки до response start |
|---|---|---|---|---|
| `POST /api/v1/reports/{slug}/run` | session → CSRF → role any → `can_view` + current published revision | `RunRequest` | `200` NDJSON, run `kind=view` | `invalid_request`, `invalid_parameter`, `unauthenticated`, `csrf`, `denied`, `not_found`, `schema_drift`, `sql_rejected`, `byte_cap`, `driver`, `connection`, `queue_timeout`, `service_unavailable`, `timeout` |
| `POST /api/v1/reports/{slug}/drill` | session → CSRF → role any → source/target `can_view` + immutable published link | `DrillRequest` | `200` NDJSON target result, run `kind=drill` | Те же classes, что у run; broken/publication/hash link даёт `denied` |
| `GET /api/v1/runs/{trace_id}` | session → owner-or-admin check: чужой trace — `not_found`, как неизвестный | Path UUID; без query/body | `200 RunStatus` | `invalid_request` на query string, `unauthenticated`, `not_found`, `service_unavailable` |

View/drill/preview применяют одну disclosure policy: `secret` всегда `***`,
`pii` — `***` без `can_view_pii`; masking выполняется server-side до cell/byte
caps. Raw masked value не попадает в links, URL, logs или errors.

## Export

`ExportRequest` содержит обязательный `parameters: object<string,json>` и
необязательные `sort: RunSortItem[]`, `bom: boolean` (default false).
Offset/page size отсутствуют. Backend использует current published revision,
`export_budget`, `result_cap=row_cap` и cursor fetch size 500.

| Endpoint | Назначение и guard | Request | Success response | Ошибки до response start |
|---|---|---|---|---|
| `POST /api/v1/reports/{slug}/export` | session → CSRF → role any → `can_view` → `can_export` → `export_allowed=true` | `ExportRequest` | `200 text/csv`; header `X-SQLplus-Trace-Id` | `invalid_request`, `invalid_parameter`, `unauthenticated`, `csrf`, `denied`, `not_found`, `schema_drift`, `sql_rejected`, `byte_cap`, `driver`, `connection`, `queue_timeout`, `service_unavailable`, `timeout` |

CSV — UTF-8, optional BOM, одна header row, RFC 4180 quoting и CRLF records.
Header cells — labels видимых колонок published revision в порядке колонок.
Disclosure mask идёт до type text, formula guard, `cell_cap` и quoting.
Formula guard добавляет ASCII apostrophe к header/data field, начинающемуся
на `=`, `+`, `-`, `@`; он идёт после numeric conversion, поэтому отрицательное
число выходит как `'-7`. Тот же apostrophe встаёт перед `=`, `+`, `-`, `@`
внутри field сразу после `;`, TAB, CR или LF, в том числе через идущие подряд
`"`: `a;=1` выходит как `a;'=1`, `a;"=1` — как `"a;""'=1"`. Excel режет файл по
разделителю списка локали (`;` в ru-RU), а импорт текста — по TAB, и кавычки
внутри такой ячейки не учитывает. `numeric` не имеет exponent; `real` и
`double precision` — кратчайшая десятичная запись, которая читается обратно
в то же значение, exponent возможен (`1e+21`); timestamptz нормализуется в
UTC `Z`; arrays используют PostgreSQL text; `bytea` — `\x` и hex в нижнем
регистре; boolean — `true`/`false`.

Field берётся в кавычки, только если содержит `"`, `,`, CR или LF; кавычка
внутри удваивается. NULL — пустое поле, пустая строка — `""`. Record из
одного NULL-поля записывается как `""`: иначе он был бы пустой строкой файла.
Field длиннее `cell_cap` (apostrophe входит в длину) у `text`, `varchar`,
`json`, `jsonb` обрезается до prefix с маркером `…[truncated]` в пределах
`cell_cap`, у остальных типов заменяется маркером. Обрезанная data cell даёт
`truncated`; обрезанная header cell на completeness не влияет.
`Content-Disposition` не отправляется: имя файла выбирает клиент.

Preflight до HTTP response start сериализует bounded header и не более одной
bounded первой data row тем же кодом, что stream:

- header не помещается либо source непуст и `header + first row` превышает
  `byte_cap`: ни одного CSV byte, `application/json`, HTTP 422
  `byte_cap`, run=`failed`, `row_count=0`;
- source пуст и header помещается: header-only CSV,
  `succeeded/complete_empty`;
- первая row помещается: начинается CSV stream; любой последующий row/byte/
  cell cap оставляет валидный CSV и даёт `succeeded/truncated`.

CSV trailer запрещён. Mid-stream driver/connection error оставляет partial
file и failed run. UI всегда читает `GET /api/v1/runs/{trace_id}` и принимает
файл только после terminal `succeeded`; `completeness` заранее неизвестна.
Rows уходят в response частями: часть закрывается на границе fetch (до 500
rows) или по достижении 64 KiB. `byte_count` включает BOM и header; у failed
и cancelled run `row_count` и `byte_count` считают только отправленное.

## Authoring

Authoring invariant: role author/admin не заменяет resource rights.
`can_edit` не даёт `can_publish`; connection use требуется для draft save,
preview, seal, publish, retire и rollback. Preview использует ту же
disclosure policy, поэтому даже privileged author не получает PII без
`can_view_pii`. Immutable revision и её children не имеют write endpoints.

### Authoring request/response schemas

`PreviewRequest` содержит обязательные `version: integer` и
`parameters: object<string,json>`. Preview использует fixed effective
`page_size` profile (default 200), draft sort и `offset=0`; runtime overrides
не принимаются. Эвристика ключей проверяет `count(*) = count(DISTINCT ROW(...))`
на не более чем `page_size` строках с тем же sort contract. Для sensitive
`is_key` колонок предупреждение не вычисляется. Проверка ограничена 500 мс;
если она не успела или завершилась ошибкой, preview продолжается с `warnings=[]`.
Значения ключей не возвращаются отдельно от обычной projection.

`SealRequest` содержит обязательный `version` и необязательный
`note: string|null`. Header `Idempotency-Key` обязателен. Успех возвращает
`RevisionDetail` и status 201 как при первом seal, так и при replay.

`PublishRequest` содержит обязательный `revision_id` и необязательный
`note: string|null`. `RetireRequest` содержит обязательный current
`revision_id` и необязательный `note`. Оба требуют `Idempotency-Key`.
`PublicationResult` содержит `event_id`, `report_id`, `revision_id`,
`action: publish|retire`, `actor_id`, `at`, `published_revision_id: id?`;
все поля обязательны.

`RollbackRequest` содержит обязательные `version` и `revision_id`.
Успех — полный `ReportDraft` с увеличенной version,
`base_revision_id=revision_id`, пустыми preview fields; current publication
не меняется.

`PutReportAclRequest` содержит обязательное `entries: ReportAclEntry[]`
и optional `expected_entries: ReportAclEntry[]`. Это full replacement.
В каждом списке principal unique, ровно одно из role/user_id не null и все
шесть прав — strict boolean. Явный `expected_entries: null`, строка либо
невалидная запись дают `400 invalid_request`; отсутствие поля допустимо для
обратной совместимости прежних unconditional клиентов. UI всегда передаёт поле.
Оба списка вместе с остальным JSON body учитываются в общем лимите 1 MiB.

При наличии `expected_entries` сравнение с stored ACL игнорирует порядок:
совпадают набор principals (роль либо user id как integer) и шесть boolean
каждого principal. Display name и active flag пользователей не сравниваются;
ACL другого отчёта не участвует. User ids из expected list не ищутся в directory:
несуществующий id даёт несовпадение. Даже если `entries` уже равны stored ACL,
stale precondition даёт `409 conflict`, `message_key=acl.changed`, без записи.

Порядок проверок: guard 404/403 denied → body 400 → блокировка report
(исчезнувший report: 404) и повторный can_manage_acl 403 → отдельное чтение stored ACL и precondition
409 acl.changed → поиск user ids из `entries` (unknown id: 400) → replacement
→ проверка последнего effective `can_manage_acl` (409 conflict,
`message_key=resource.conflict`, rollback). GET и успешный PUT сохраняют response
`{report_id: id, entries: ReportAclEntry[]}` без новых полей.

`AclPrincipalChoice` содержит обязательные `user_id`, `login`,
`display_name`, `role`. Scoped-справочник возвращает только active users и не
содержит auth/session fields. Query `search`, `cursor`, `limit` следует общей
pagination; search ищет login/display_name, порядок —
`lower(login),user_id`.

`HistoryItem` содержит `revision: {revision_id, revision_no, sql_hash,
param_contract_hash, schema_fingerprint, sealed_by, sealed_at, note}` и
`publication_events: {event_id,action,actor_id,at,note}[]`.
History response — `Page<HistoryItem>`, order `revision_no DESC`.

`RevisionDiff` содержит обязательные `from_revision_id`, `to_revision_id`,
`sql_unified_diff: string` и `changes`. `changes` — object с обязательными
arrays `parameters`, `columns`, `links`, `settings`; каждый element имеет
`op: add|remove|replace`, JSON Pointer `path`, `before: json?`, `after: json?`.
По умолчанию `from_revision_id` — предыдущая `revision_no` того же отчёта;
если её нет, ответ 404. Обе ревизии должны принадлежать `slug`. Корни
JSON Pointer: `parameters`, `columns`, `links`, `settings`. Элементы
сопоставляются по имени параметра/колонки или тройке ссылки
`(trigger_column,target_report_id,label)`. Локальный для ревизии `link_id`
в изменения не входит. В `settings` сравниваются visualization, chart_config,
sort_contract, budget, export_budget и export_allowed. Отсутствующие значения
`before`/`after` для add/remove представлены `null`.

### Authoring endpoints

| Endpoint | Назначение и guard | Request | Success response | Ошибки |
|---|---|---|---|---|
| `GET /api/v1/reports/{slug}/draft` | session → role author/admin → `can_edit` | Path slug | `200 ReportDraft` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `PUT /api/v1/reports/{slug}/draft` | session → CSRF → role author/admin → `can_edit` → connection `can_use` | `PutDraftRequest` | `200 ReportDraft` с новой version | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `POST /api/v1/reports/{slug}/preview` | session → CSRF → role author/admin → `can_edit` → connection `can_use` | `PreviewRequest` | `200` NDJSON, run `kind=preview`; только succeeded terminal commit атомарно обновляет draft columns/fingerprint/last_preview_at и version+1 | Index classes; version race до header JSON 409, после header error trailer `draft_conflict`; unsupported descriptor — `driver` до header |
| `POST /api/v1/reports/{slug}/seal` | session → CSRF → role author/admin → `can_edit` → connection `can_use` | `SealRequest` + `Idempotency-Key` | `201 RevisionDetail` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `idempotency_conflict`, `sql_rejected`, `service_unavailable` |
| `POST /api/v1/reports/{slug}/publish` | session → CSRF → role author/admin → `can_publish` → connection `can_use` | `PublishRequest` + `Idempotency-Key` | `200 PublicationResult` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `idempotency_conflict`, `service_unavailable` |
| `POST /api/v1/reports/{slug}/retire` | session → CSRF → role author/admin → `can_publish` → connection `can_use` | `RetireRequest` + `Idempotency-Key` | `200 PublicationResult` | Те же classes, что publish |
| `GET /api/v1/reports/{slug}/acl` | session → role author/admin → `can_manage_acl` | Path slug | `200 {report_id,entries}` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `GET /api/v1/reports/{slug}/acl/principals` | session → role author/admin → `can_manage_acl`; справочник scoped к редактируемому report | Query `search`, `cursor`, `limit` | `200 Page<AclPrincipalChoice>` | `invalid_request`, `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `PUT /api/v1/reports/{slug}/acl` | session → CSRF → role author/admin → `can_manage_acl` | `PutReportAclRequest` | `200 {report_id,entries}` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `GET /api/v1/reports/{slug}/history` | session → role author/admin → `can_edit` | Query `cursor`, `limit` | `200 Page<HistoryItem>` | `invalid_request`, `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}` | session → role author/admin → `can_edit`; revision должна принадлежать slug | Path IDs | `200 RevisionDetail` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}/diff` | session → role author/admin → `can_edit` | Query `against_revision_id: id` optional; default previous revision | `200 RevisionDiff`, from=against, to=path revision | `invalid_request`, `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `POST /api/v1/reports/{slug}/rollback` | session → CSRF → role author/admin → `can_edit` → connection `can_use` | `RollbackRequest` | `200 ReportDraft` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |

Seal требует successful preview после последнего shape change, точное
соответствие placeholders/parameters, unique aliases, полный sort contract и
valid links. Publish проверяет входящие и исходящие immutable link hashes под
ordered report locks; несовместимость возвращает `409 conflict` со списком
source/target slugs в `details` и ничего не меняет. Список называет только
reports, которые видит publisher: невидимый блокирует publish так же, но его
slug и trigger column не названы, и список может быть пустым.

## Admin

Каждый `/api/v1/admin/*` endpoint использует guard session → CSRF для
изменяющего method → `role=admin`. Report/connection operations вне admin
namespace по-прежнему требуют их ACL. Admin responses не содержат
`password_hash`, plaintext/ciphertext secrets, nonce/tag, environment variable
name или extension `auth_ref`.

### Users

`AdminUser` содержит обязательные `user_id`, `login`, `display_name`, `role`,
`is_active`, `failed_attempts`, `locked_until`, `password_changed_at`,
`created_at`. `locked_until` nullable; остальные поля не null.

`GET /api/v1/admin/users` принимает optional `role`, `is_active`, `search`,
`cursor`, `limit`; search ищет login/display_name, порядок —
`lower(login), user_id`. Ответ — `Page<AdminUser>`.

`CreateUserRequest`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `login` | string | да | 1..128, case-insensitive unique |
| `display_name` | string | да | 1..256 |
| `role` | `admin|author|viewer` | да | Initial role |
| `temporary_password` | string | да | Write-only, никогда не возвращается |

`PatchUserRequest` допускает только optional `display_name`, `role`,
`is_active`; должен присутствовать хотя бы один field. Role change и
deactivation revoke все sessions user в той же transaction; deactivation
также поднимает `reset_epoch` user, поэтому выданные до неё reset links не
оживают. Reactivation не восстанавливает revoked sessions и старые links
(S12-AUTH-02).

`ResetLinkRequest` содержит optional `expires_in_seconds: integer` (default
900, range 60..86400). `ResetLink` содержит обязательные `reset_url` и
`expires_at`; bearer token появляется только в этом response, хранится как
signed value и запрещён в logs. Token связывает `user_id`, expiry, текущее
`password_changed_at`, текущий password hash (MAC покрывает lower-case hex
SHA-256 от hash; сам hash не покидает сервер) и текущий `reset_epoch`,
который поднимают deactivation и `sqlplus sessions revoke-all`; успешный
reset и смена пароля атомарно записывают новый `password_changed_at` и новый
Argon2id hash со свежей salt, поэтому повтор и все ранее выпущенные links
становятся невалидны — даже если обе записи прочитали одно значение часов —
без новой control-plane таблицы.
`reset_url` — configured public origin + `/login#reset_token=<URL-encoded token>`.
Browser потребляет fragment по SCREENS §3 и не отправляет его в GET/logs.

| Endpoint | Request | Success response | Ошибки |
|---|---|---|---|
| `GET /api/v1/admin/users` | Query filters выше | `200 Page<AdminUser>` | `invalid_request`, `unauthenticated`, `denied`, `service_unavailable` |
| `POST /api/v1/admin/users` | `CreateUserRequest` | `201 AdminUser` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `conflict`, `service_unavailable` |
| `PATCH /api/v1/admin/users/{user_id}` | `PatchUserRequest` | `200 AdminUser` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `POST /api/v1/admin/users/{user_id}/reset-link` | `ResetLinkRequest` или `{}` | `201 ResetLink` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `service_unavailable` |

Первый admin создаётся только CLI `sqlplus admin create`; HTTP bootstrap без
существующей admin session отсутствует. Глобальный emergency revoke — только
CLI `sqlplus sessions revoke-all`.

Операторский CLI (sync psycopg с `SQLPLUS_DATABASE_URL`; успех — exit 0,
любая ошибка — ненулевой exit и одна строка stderr; пароль, hash, token,
key и DSN не попадают ни в один output). Ошибка аргументов (неизвестная
option или subcommand, неверное целое, отсутствующий обязательный
аргумент) — exit 2 и одна строка stderr без значений из argv, в том числе
в subcommands; `--help` работает как обычно. Пароль, login и display name
подчиняются правилу текста HTTP strict JSON: без U+0000 и кодируемы в
UTF-8; нарушение — ненулевой exit с одной строкой, называющей аргумент, но
не значение:

- `sqlplus admin create --login L --display-name N [--password-stdin]` —
  создаёт активного `admin`. Пароль читается из stdin как bytes в strict
  UTF-8 (не более 4 × 1024 + 2 bytes; ровно один завершающий `\n` или
  `\r\n` отбрасывается; невалидный UTF-8 — ненулевой exit) либо вводится
  дважды в интерактивном prompt, никогда из argv; применяется единая
  password policy. Login — 1..128 characters, display name — 1..256, оба
  без окружающих пробелов (не мягче DDL). Существующий case-insensitive
  login, в том числе при гонке на unique index, — ненулевой exit, ничего
  не создаётся.
- `sqlplus admin reset-link --login L [--expires-in-seconds N]` — печатает
  ровно две строки: `reset_url` и `expires_at` (RFC 3339, равный expiry
  token). Lifetime — default 900, range 60..86400. `reset_url` =
  `SQLPLUS_PUBLIC_ORIGIN` + `/login#reset_token=<URL-encoded token>`;
  ссылка — ожидаемый output команды и больше нигде не логируется. Origin —
  `http` или `https`, host, optional port и ничего больше (без userinfo,
  path кроме пустого или `/`, query, fragment — даже пустых: символы `?` и
  `#` не допускаются); host — LDH DNS name (IDN
  только в punycode), dotted-quad IPv4 или IPv6 в скобках без zone id;
  default port схемы отбрасывается при нормализации. Переменная требуется
  только там, где выдаётся ссылка; отсутствующее или некорректное значение
  завершает команду ненулевым code, называя переменную, но не значение.
- `sqlplus sessions revoke-all` — в одной transaction блокирует все строки
  `app_user` (`FOR UPDATE ORDER BY id`), затем отзывает каждую session с
  `revoked_at IS NULL`, включая истёкшие, с `revoked_at =
  greatest(now, created_at)`, в той же transaction поднимает `reset_epoch`
  каждого user, гася все выданные reset links (S12-AUTH-02), и печатает
  только число отозванных sessions.

Недоступная `assist` DB (сбой подключения) — одна строка stderr о
недоступности базы без DSN, host и текста driver; любая другая ошибка
driver после подключения (deadlock, lock timeout, cancel) — общая строка
`<command> failed` с полным путём команды (например, `sqlplus: admin create
failed`, `sqlplus: secrets rotate failed`), тоже без текста driver. Ctrl+C
во время любой operator command, включая prompt пароля, — одна строка
`sqlplus: interrupted` и exit 130, без traceback.

### Connections и connection ACL

`ConnectionAdmin` содержит обязательные `connection_id`, `name`, `host`,
`port`, `dbname`, `username`, `sslmode`, `secret_provider`,
`secret_configured`, `default_budget`, `max_concurrency`, `is_active`,
`grant_audit`. `secret_configured` — boolean; `grant_audit` — object либо `{}`.
Ни одна часть `secret_payload`, включая `env_var`, не возвращается.

`ConnectionWrite` для create содержит:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `name`, `host`, `dbname`, `username` | string | да | Ограничения `DATA_MODEL.md` |
| `port` | integer | нет | Default 5432, range 1..65535 |
| `sslmode` | enum | нет | Default `prefer`; PostgreSQL values из модели; удалённому host — только `verify-full` (S12-TARGET-01) |
| `secret_provider` | `local_aead|env` | да | Выбирает exact shape `secret` |
| `secret` | object | да | `local_aead`: `{password: string}`; `env`: `{env_var: string}`, имя только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` до 128 символов (S12-TARGET-06); write-only |
| `default_budget` | object | нет | Default `{}`, только более строгие values |
| `max_concurrency` | integer | нет | Default 4, range 1..32 |
| `is_active` | boolean | нет | Default true |

`PatchConnectionRequest` допускает optional `name`, `host`, `port`, `dbname`,
`username`, `sslmode`, `default_budget`, `max_concurrency`, `is_active`.
Ротация credential задаётся только парой `secret_provider` + `secret`; одно
без другого — `invalid_request`. Должен присутствовать хотя бы один field.
Connectivity/secret change инвалидирует старый target pool после возврата
его leases и очищает stale `grant_audit`; audit запускается отдельным endpoint.

**S12-TARGET-06 — имя env и новый endpoint.** `env_var` — только
`SQLPLUS_TARGET_PASSWORD_` и дальше заглавные латинские буквы, цифры и `_`,
не длиннее 128 символов; хвостовой перевод строки не принимается. Create и
PATCH с другим именем — `400 invalid_request` с `request.invalid`, имя в
ответе не повторяется, ничего не записано. Строку, сохранённую раньше с
другим именем, API не открывает: test и grant audit — `503
service_unavailable` с `secrets.unavailable` до чтения переменной, run —
обычный `connection`; rename и deactivate такой строки проходят. PATCH, где `host` или `port` отличается от сохранённого, без
пары `secret_provider` + `secret` — `400 invalid_request` с
`details.message_key=connection.secret_required`, и ни одно поле тела не
записано; прежние значения — не смена. Проверка TLS (S12-TARGET-01) идёт
раньше. PATCH не обращается к target и не проверяет, что переменная задана.

**S12-TARGET-03 — снимок grant audit.** `GrantAudit` — снимок прав одной
конфигурации connect на `checked_at`, предупреждение, а не enforcement. Его
обновляют только create и `POST grant-audit`. PATCH, который меняет `host`,
`port`, `dbname`, `username` или `sslmode` либо пишет secret (даже тот же
пароль), отвечает с `grant_audit={}`; `name`, `max_concurrency`,
`is_active`, `default_budget` и запись прежнего значения снимок сохраняют.
SQLplus не обновляет снимок сам и не отказывает run по нему: после изменения
grants на target admin повторяет audit. Committed PATCH или deactivate
действует на следующий lease в каждом процессе API, а lease не выдаётся на
pooled target session старше часа, поэтому отзыв логина на target доходит до
runs не позже чем через час.

**S12-TARGET-01 — TLS удалённого target.** Host локален, только если в нём нет
запятой и он равен ровно `localhost`, является loopback IP literal или
каталогом Unix socket (начинается с `/` или `@`); любой другой host удалённый
и допускает только `sslmode=verify-full`. Create с удалённым host и другим
`sslmode`, включая default `prefer`, — `400 invalid_request` с
`details.message_key=connection.tls_required` до записи и target contact.
PATCH, который пишет `host` или `sslmode`, проверяет пару, которая получится в
строке, и при отказе (`400` с тем же key) строку не меняет; PATCH без этих
полей пару не проверяет, поэтому строку, сохранённую до среза, можно
переименовать или деактивировать (новый `port` — только вместе с secret,
S12-TARGET-06). Test и grant audit такой строки — `503 connection` с
`connection.tls_required` без открытия secret и без connect, run на ней —
обычный `connection`. Сертификат проверяется по `SQLPLUS_TARGET_SSLROOTCERT`
(`system` или PEM-файл CA, `api/README.md`), не по `PGSSLROOTCERT` или
`~/.postgresql`; client certificate, GSS encryption, GSS/SSPI login и TLS
ниже 1.2 не используются, и PG* переменные процесса этот profile не меняют.

**S12-TARGET-05 — вход в target.** Каждый connect требует, чтобы сервер
завершил обмен SCRAM-SHA-256 (`require_auth=scram-sha-256`). На запрос
cleartext- или md5-пароля пароль не уходит, а сервер, который пускает без
обмена (trust, peer), session не получает: test, audit и create — `503
connection` с `connection.failed`, run — обычный `connection`. Target role
нужен SCRAM-пароль и строка pg_hba `scram-sha-256`.

`ConnectionTest` содержит `ok=true`, `latency_ms`, `server_version`.
Failure возвращает envelope, а не `ok=false`. `GrantAudit` содержит:

- `checked_at`, `server_version`, `current_user`;
- booleans `superuser`, `createdb`, `can_temp`, `write_capability_warning`;
- sorted arrays `schemas`, `tables`, `functions`, где каждый object содержит
  canonical name и effective privileges.

`functions` перечисляет и функции extensions (`dblink`, `postgres_fdw`), и
wrappers над ними, если role может их выполнить; любой элемент даёт
`write_capability_warning=true`. Флага установленного extension нет:
extension, функции которого role выполнять не может, run ничего не даёт
(SEC-S2C-09).

`tables` на PostgreSQL 17 и новее перечисляет и `MAINTAIN`: VACUUM, ANALYZE,
CLUSTER, REFRESH MATERIALIZED VIEW, REINDEX и LOCK TABLE в любом режиме, в том
числе через роль `pg_maintain`. Как любая привилегия table, кроме `SELECT`,
она даёт `write_capability_warning=true`. PostgreSQL 16 такой привилегии не
знает, и audit её там не спрашивает (SEC-S2C-10).

**D12 — bounded target test/audit.** Один service-level deadline в 10 секунд
охватывает connect и все queries как `ConnectionTest`, так и `GrantAudit`;
`connect_timeout` получает оставшееся время, округлённое вверх (minimum 2).
Это module constant с явным test seam, не environment setting. `connection`
failure имеет `details.message_key=connection.failed`, deadline —
`connection.timeout`; после deadline нет settle window, поэтому libpq timeout
на границе тоже остаётся `connection.timeout`; ни один не раскрывает driver
text или target identity.

Внутренний pool lease имеет сигнатуру
`lease(connection_id, load_row, *, timeout_s)`: он перечитывает committed row
при каждой попытке и после invalidate/replacement, а не переиспользует stale
конфигурацию. Отказанный target port является `connection` на каждой supported
platform; `queue_timeout` означает только отсутствие issued lease до bound.

POST create выполняет тот же bounded connection test и grant audit до commit;
неуспех не сохраняет secret/config. Write privileges дают warning, не reject.

`PutConnectionAclRequest` содержит единственное обязательное
`entries: ConnectionAclEntry[]` и полностью заменяет ACL. Response —
`{connection_id: id, entries: ConnectionAclEntry[]}`.

| Endpoint | Request | Success response | Ошибки |
|---|---|---|---|
| `GET /api/v1/admin/connections` | Optional `is_active`, `search`, `cursor`, `limit`; order `lower(name),connection_id` | `200 Page<ConnectionAdmin>` | `invalid_request`, `unauthenticated`, `denied`, `service_unavailable` |
| `POST /api/v1/admin/connections` | `ConnectionWrite` | `201 ConnectionAdmin` с initial grant audit | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `conflict`, `connection`, `service_unavailable`, `timeout` |
| `GET /api/v1/admin/connections/{connection_id}` | Path id | `200 ConnectionAdmin` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `PATCH /api/v1/admin/connections/{connection_id}` | `PatchConnectionRequest` | `200 ConnectionAdmin` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `POST /api/v1/admin/connections/{connection_id}/test` | Без body | `200 ConnectionTest` | `unauthenticated`, `csrf`, `denied`, `not_found`, `connection`, `service_unavailable`, `timeout` |
| `POST /api/v1/admin/connections/{connection_id}/grant-audit` | Без body | `200 GrantAudit`; object также сохраняется в connection | `unauthenticated`, `csrf`, `denied`, `not_found`, `connection`, `service_unavailable`, `timeout` |
| `GET /api/v1/admin/connections/{connection_id}/acl` | Path id | `200 {connection_id,entries}` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `PUT /api/v1/admin/connections/{connection_id}/acl` | `PutConnectionAclRequest` | `200 {connection_id,entries}` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `service_unavailable` |

Connection delete в v1 отсутствует: deactivate сохраняет revision/run audit и
запрещает новые leases. Plaintext secret живёт только в request processing;
`local_aead` сохраняется как AES-256-GCM envelope, `env` — как provider
reference, и оба остаются write-only.

### Run journal

`GET /api/v1/admin/runs` принимает независимые optional filters:

| Query field | Тип |
|---|---|
| `user_id`, `report_id`, `connection_id` | id |
| `status` | `running|succeeded|failed|cancelled|aborted` |
| `error_class` | Любой class из run model |
| `completeness` | `complete|complete_empty|truncated` |
| `trace_id` | uuid; exact match |
| `started_from`, `started_to` | timestamp; полуинтервал `[from,to)` |
| `cursor`, `limit` | Общая pagination |

Порядок `started_at DESC, trace_id DESC`. Ответ `200 Page<AdminRun>`, где
`AdminRun` — `RunStatus` плюс nullable `user_login`, `report_id`,
`report_slug`, `connection_name`; `report_id` — значение для фильтра
`report_id`, найденное так же, как `report_slug`. Ошибки: `invalid_request`,
`unauthenticated`, `denied`, `service_unavailable`. Journal показывает в том числе
`schema_drift`, `timeout`, `cancelled` и `aborted/deadline_reaper`.

### Extensions CRUD

Реализован в S10: [проверки и границы](../s10-extensions-api.md).

Admin namespace — единственный HTTP owner таблицы `extension`.
`ExtensionAdmin` содержит обязательные `extension_id`, `kind`, `name`,
`base_url`, `enabled`, `auth_configured`; `auth_ref` и provider details
отсутствуют.

`CreateExtensionRequest` содержит `kind: nl`, `name`, `base_url` как
обязательные fields, optional `enabled` (default false) и optional write-only
`auth: object|null`. `base_url` обязан разбираться как absolute `http`/`https`
URL с непустым parsed hostname; URL-компоненты username и password должны оба
отсутствовать, включая пустой userinfo delimiter. Нарушение даёт `400
invalid_request` до записи row. Runtime делает URL-aware join: удаляет trailing
`/` только из parsed path, добавляет `/v1/ask`, сохраняет исходный query после
нового path и отбрасывает fragment; строковая конкатенация полного URL
запрещена. Non-null `auth` содержит ровно
`{"type":"bearer","token":"<non-empty string>"}`; единственный `type` v1 —
`bearer`, а весь object шифруется в `extension.auth_ref`.
`PatchExtensionRequest` допускает `name`, `base_url`, `enabled`, `auth`; хотя бы
одно поле обязательно, `auth=null` очищает secret. `kind` неизменяем.
PATCH, который переносит `base_url` row с сохранённым `auth_ref` на другой
origin — scheme, host или порт (по умолчанию 80 у `http` и 443 у `https`), —
без поля `auth` даёт `400 invalid_request` с
`details.message_key=extension.auth_required`, и ни одно поле тела не
записано: сохранённый token не уходит на новый origin. Другой path или query
того же origin token сохраняет; сохранённый URL, который не разбирается,
считается другим origin (ревью 2026-10-24, находка 8). Удалять
enabled extension нельзя: сначала PATCH `enabled=false`, иначе `409 conflict`.

| Endpoint | Request | Success response | Ошибки |
|---|---|---|---|
| `GET /api/v1/admin/extensions` | Optional `enabled`, `cursor`, `limit`; order `kind,lower(name),extension_id` | `200 Page<ExtensionAdmin>` | `invalid_request`, `unauthenticated`, `denied`, `service_unavailable` |
| `POST /api/v1/admin/extensions` | `CreateExtensionRequest` | `201 ExtensionAdmin` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `conflict`, `service_unavailable` |
| `GET /api/v1/admin/extensions/{extension_id}` | Path id | `200 ExtensionAdmin` | `unauthenticated`, `denied`, `not_found`, `service_unavailable` |
| `PATCH /api/v1/admin/extensions/{extension_id}` | `PatchExtensionRequest` | `200 ExtensionAdmin` | `invalid_request`, `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |
| `DELETE /api/v1/admin/extensions/{extension_id}` | Path id; body отсутствует | `204`, body отсутствует | `unauthenticated`, `csrf`, `denied`, `not_found`, `conflict`, `service_unavailable` |

### Retention purge

`PurgeRequest` содержит обязательный `entity: run|session`, optional
`batch_size: integer` (default 1000, range 1..10000) и optional
`dry_run: boolean` (default false). Backend читает `retention_policy.keep_days`
и один раз вычисляет stable cutoff; arbitrary cutoff клиент не задаёт.

`PurgeResult` содержит обязательные `entity`, `keep_days`, `cutoff`,
`matched`, `deleted`, `has_more`. При dry-run `deleted=0`. Только terminal
runs старше 180 дней и sessions старше 30 дней после effective expiry
eligible; revisions, publication events и Git exports не удаляются.

`matched` — число строк выбранного пакета (не больше `batch_size`),
`deleted` — фактически удалённые строки. Dry-run не блокирует строки;
real batch использует `FOR UPDATE SKIP LOCKED`. `has_more` сообщает,
остались ли eligible строки вне пакета, включая временно заблокированные.
Это снимок состояния, не резервирование результата dry-run. Следующий
пакет требует отдельного запроса. Отсутствие политики даёт 503 без удаления.

`POST /api/v1/admin/retention/purge` возвращает `200 PurgeResult`.
Guard: session → CSRF → admin. Ошибки: `invalid_request`,
`unauthenticated`, `csrf`, `denied`, `service_unavailable`.

Те же пакеты по расписанию выполняет `sqlplus maintenance purge`
(«Maintenance CLI»).

## Extensions runtime

Core v1 предоставляет guarded route, но реальная NL integration остаётся
независимым треком X1. Несконфигурированное/disabled расширение не ломает
остальной продукт.

Core guard реализован в S10: [проверки](../s10-extension-guard.md).
До X1 enabled row также получает `503 extension_unavailable`,
`reason=unreachable`, `message_key=extension.adapter_unavailable`:
адаптер отсутствует, сетевой probe и ext-run не выполняются. Success/proxy
контракт ниже относится к X1.

`EnabledExtension` содержит обязательные `extension_id`, `kind`, `name` и не
содержит `base_url`, `auth_ref` или `auth_configured`. `GET
/api/v1/extensions` принимает optional `kind`, `cursor`, `limit`, доступен
только role author/admin и возвращает `200 Page<EnabledExtension>` из строк с
`enabled=true`; порядок — `kind,lower(name),extension_id`. Сейчас допустим
только `kind=nl`. Этот endpoint — единственный browser-сигнал для показа
вкладки «Спросить»; admin CRUD не используется как discovery API.

`ExtAskRequest`:

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `extension_name` | string | да | Case-insensitive name внутри path `kind` |
| `question` | string | да | Непустой UTF-8 text, до 64 KiB |
| `connection_id` | id | да | Active connection с effective `connection_acl.can_use=true` |
| `report_slug` | string? | нет | Optional draft context; требует `can_edit` на report |
| `draft_version` | integer? | нет | Обязателен вместе с non-null `report_slug`; exact current version |

До создания ext-run API вычисляет `params_hash` как lowercase SHA-256 от
RFC 8785/JCS UTF-8 serialization validated `ExtAskRequest` после NFC. Object
содержит ровно три обязательных поля и только присутствующие optional fields;
wire types не меняются. Поэтому hash доступен до catalog projection;
последующий server-built `connection_context` и весь `UpstreamAskRequest` в
него не входят.

После всех guards API вызывает `POST {base_url}/v1/ask`. JSON
`UpstreamAskRequest` содержит ровно три обязательных поля:

| Поле | Тип | Контракт |
|---|---|---|
| `question` | string | Точное validated значение `ExtAskRequest.question` |
| `connection_context` | `ConnectionContext` | Server-built безопасная проекция выбранного target |
| `draft_context` | object\|null | Null, если `report_slug` отсутствует; иначе draft exact `draft_version`, загруженный только после `can_edit` |

Non-null `draft_context` содержит ровно `title`, `description`, `sql_text` и
`parameters: ParameterSpec[]`. При наличии draft его `connection_id` обязан
совпасть с request `connection_id`, иначе `400 invalid_request` до provider
call.

`ConnectionContext` содержит ровно `dialect: postgresql`,
`server_major: positive integer`, `schemas: SchemaContextSchema[]` и
`truncated: boolean`. `SchemaContextSchema` содержит `name` и ordered
`relations`; relation содержит `name`,
`kind: table|view|materialized_view|foreign_table` и ordered `columns`;
column содержит `name`, canonical `pg_type` и `nullable: boolean`. API строит
эту проекцию bounded read-only catalog query под выбранной target role после
connection ACL: не более 64 schemas, 512 relations и 8192 columns суммарно,
не более 512 KiB canonical JSON. Порядок — canonical schema/relation name и
column ordinal; достижение любого cap ставит `truncated=true`.

`kind`, `extension_name`, `report_slug`, `draft_version`, `connection_id`,
connection name/host/port/database/username/sslmode, grants/budgets,
`schema_fingerprint`, functions, captured report `columns`, `links`, parameter
runtime values, user/session/ACL fields, rows/cells и любые secrets upstream
не отправляются. Catalog projection читает только metadata объектов, видимых
target role, и никогда не читает user-table rows.

Полный case-insensitive набор outbound headers:

| Header | Когда | Значение |
|---|---|---|
| `Host` | всегда | Parsed hostname (IPv6 в `[]`) плюс `:port`, если port явно задан; userinfo отсутствует |
| `Content-Length` | всегда | Decimal length exact UTF-8 JSON body в bytes |
| `Content-Type` | всегда | `application/json; charset=utf-8` |
| `Accept` | всегда | `application/json` |
| `X-SQLplus-Trace-Id` | всегда | `trace_id` текущего API request |
| `Authorization` | только при non-null `auth_ref` | `Bearer <token>` из расшифрованного extension auth |

Proxy строит headers заново; транспорт может сформировать только `Host` и
`Content-Length`. Browser/session headers не копируются. В частности,
запрещены inbound `Authorization`, `Cookie`, `X-CSRF-Token`, `Origin`,
`Referer`, `User-Agent`, `Forwarded`, `X-Forwarded-*` и любой не перечисленный
header.

Outbound transport использует connect timeout 3000 ms и единый overall
deadline 30000 ms от начала DNS до validation response. Автоматические retry
запрещены: один browser request создаёт не более одного upstream POST. Client
не может менять эти budgets. Полная stage/error semantics определена в
`EXTENSIONS.md` §§6–7.

Успешный upstream HTTP 200 возвращает `UpstreamAskResponse` с допустимыми
top-level fields `answer` и optional nullable `suggested_draft`; unknown и
duplicate fields запрещены. `answer` содержит обязательные `sql_text: string`,
`explanation: string` и optional `warnings: string[]`; отсутствие warnings
нормализуется в `[]`. Отсутствующий `suggested_draft` нормализуется в null;
non-null object содержит обязательные `title`, `description`, `sql_text`,
`parameters: ParameterSpec[]`, причём его `sql_text` побайтово совпадает с
`answer.sql_text`.

До materialization API ограничивает transfer-decoded upstream body 1 MiB
(1 048 576 bytes); `Content-Encoding` допускается только absent/`identity`.
После JSON parse действуют caps: `answer.sql_text` — 1..262144 UTF-8 bytes,
`explanation` — до 65536 UTF-8 bytes, `warnings` — до 32 непустых строк по
4096 UTF-8 bytes; non-null suggested draft — title 1..256 characters после
trim, description до 65536 UTF-8 bytes и не более 100 `ParameterSpec`.
Превышение любого cap — invalid upstream response: `503 connection`,
`details.reason=invalid_response`, run=`failed/connection`.

Browser `ExtAnswer` всегда содержит обязательные `sql_text: string`,
`explanation: string` и `warnings: string[]`. `ExtAskResponse` содержит
обязательные `trace_id`, `kind`, `extension_name`, `answer: ExtAnswer`,
`suggested_draft`; последнее поле всегда присутствует и nullable. Response сам
ничего не сохраняет и никогда не исполняет suggested SQL; browser отображает
text escaped, а автор использует обычные create/PUT/preview endpoints.

`POST /api/ext/{kind}/v1/ask`: guard session → CSRF → role author/admin →
optional report `can_edit` → selected active connection `can_use` → enabled
extension. Success — `200
ExtAskResponse`. Ошибки: `invalid_request`, `unauthenticated`, `csrf`,
`denied`, `not_found`, `connection`, `extension_unavailable`,
`service_unavailable`.

Malformed path `kind` не совпадает с route и даёт `404 not_found`. Если
well-formed kind/name не настроен, `details.reason=not_configured`; disabled
даёт `disabled`; enabled, но DNS/connect/TLS не завершились до передачи
request, даёт `unreachable`. Все три lookup/connect случая — JSON `503
extension_unavailable` до создания `run`, поэтому они не нарушают закрытый
`run.error_class` domain. После connect API вычисляет `params_hash` из
validated `ExtAskRequest` и фиксирует `run(kind=ext)` до передачи HTTP request,
с selected `connection_id`, затем под отдельным 5000 ms budget строит bounded
catalog projection. Failure target metadata, последующий timeout/reset,
upstream status не 200 или invalid response даёт JSON `503 connection`, а run
— `failed/connection`; raw provider status/body не возвращается. Success даёт
`succeeded/complete`. `extension.auth_ref` никогда не передаётся browser и не
логируется.

## Health

| Endpoint | Проверка | Success response | Ошибка |
|---|---|---|---|
| `GET /health/live` | Process/event loop способен обслужить request; без DB/network probes | `200 {status:"ok"}` | HTTP response отсутствует только при мёртвом process |
| `GET /health/ready` | Assist pool выдаёт connection и current Alembic revision равна application head | `200 {status:"ready",checks:{assist:"ok",migrations:"ok"}}` | `503 service_unavailable` с теми же check keys и безопасным failure state |

Ready намеренно не проверяет target pools или extensions и не доказывает их
reuse. Оба endpoint публичны, не ставят session cookie и не раскрывают DSN,
SQL exception или migration credentials.

## Security operations CLI

Ротация local AEAD key не имеет HTTP endpoint и выполняется только при
остановленных API workers:

`sqlplus secrets rotate --new-key-version <version> --new-key-env <ENV_NAME>`

Текущий ключ читается из `SQLPLUS_SECRET_KEY`; `<ENV_NAME>` называет process
environment variable с новым 32-byte key, но само значение ключа никогда не
передаётся в argv. `SQLPLUS_SECRET_KEY` — ровно 32 bytes в canonical
unpadded base64url: 43 characters без `=` (генерация:
`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Некорректное
значение — неверная длина, `=` padding, символ вне base64url alphabet или
non-canonical последний character — прерывает старт `SettingsError` с одной
stderr-строкой, которая называет переменную и ожидаемую форму, но не значение.
Версия текущего ключа — optional `SQLPLUS_SECRET_KEY_VERSION`: canonical
positive decimal integer 1..2147483647 без знака, пробелов, leading zeros и
`_`; не заданная или пустая — 1; некорректная — тот же `SettingsError` с
именем переменной и формой, без значения.
`version` — положительный integer той же canonical формы, строго больше
активной версии и каждого сохранённого `key_version`; `<ENV_NAME>`
соответствует `^[A-Z_][A-Z0-9_]{0,127}$`, а его key отличается от текущего.
Нарушение — non-zero exit до чтения строк `FOR UPDATE`. CLI берёт exclusive
maintenance lock `pg_try_advisory_xact_lock(8318549216623551843)` без
ожидания (занят — non-zero exit `maintenance lock is held`) и в одной
assist DB transaction блокирует и перешифровывает свежими nonces все
`connection.secret_payload` с `secret_provider=local_aead` и все non-null
`extension.auth_ref`; envelope с версией, отличной от активной, — non-zero
exit и rollback. Env-provider references не меняются. Каждая запись
envelope через API сначала берёт `pg_advisory_xact_lock_shared` той же
константы в своей transaction и отказывает 503 `service_unavailable`
(`details.message_key=secrets.unavailable`), если сохранённый envelope имеет
версию, отличную от активной (stale keyring после rotate), или если
transaction идёт не на уровне изоляции READ COMMITTED: только там проверка
версии после lock видит rotate, закоммиченный до или во время ожидания.

Ошибка чтения/дешифрования/шифрования или database update откатывает всю
transaction; смешанных key versions после ошибки нет. После commit каждая
перешифрованная строка контрольно расшифровывается новым key; сбой — non-zero
exit, который об этом говорит. Success выводит только
старую/новую versions и counts обработанных connection/extension rows
(`rotated key_version 1 -> 2: connections=3 extensions=1`), но не
ключи, plaintext, ciphertext, nonce/tag, AAD или environment names. После commit
operator назначает новый key активным `SQLPLUS_SECRET_KEY` и
`SQLPLUS_SECRET_KEY_VERSION=<version>` до запуска API; API workers во время
rotate остановлены и стартуют только с новым key. Rotate пустых таблиц не
оставляет сохранённой версии, поэтому процесс, запущенный со старым key, не
отличим от актуального, пока не появится первый envelope; если envelopes
старой версии всё же записаны, восстановление — `secrets rotate` со старыми
key и версией как текущим keyring и новой, более высокой версией.
Backup assist DB без соответствующего key остаётся непригодным для
восстановления секретов.

## Maintenance CLI

Команды для таймера развёртывания (systemd timer или cron). Вывод и ошибки —
по правилам операторского CLI («Users»): недоступная `assist` — одна строка
`sqlplus: maintenance <command>: the assist database is unavailable`, другая
ошибка driver — `sqlplus: maintenance <command> failed`, неверный аргумент
(неканоническое число, не origin) — exit 2.

Из окружения команды читают только `SQLPLUS_DATABASE_URL` и
`SQLPLUS_READY_TIMEOUT_S` с проверками `sqlplus serve`: таймер запускает их
и тогда, когда api не стартует из-за `SQLPLUS_WEB_ROOT` или
`SQLPLUS_TARGET_SSLROOTCERT`. Нет DSN или неверный timeout — одна строка
с именем переменной, без значения (например
`SQLPLUS_DATABASE_URL is missing or empty`), и exit 1. Время окон и cutoff —
абсолютное, в UTC по часам `assist`: переход на летнее время не делает
сутки окна 23- или 25-часовыми.

- `sqlplus maintenance reap` — один проход reaper (`EXEC_PIPELINE.md` §11.3):
  cutoff — время `assist` минус `reaper_grace_ms`, каждый `running` run с
  `deadline_at` раньше cutoff получает `aborted/deadline_reaper` тем же
  conditional UPDATE. Печатает число прерванных runs. Живой процесс
  завершает свои runs сам; reaper нужен после падения worker и для run,
  чей cleanup пережил shutdown.
- `sqlplus maintenance purge [--batch-size N] [--max-batches M] [--dry-run]`
  — для `run`, затем `session` пакеты admin purge, каждый в своей
  transaction со своим cutoff. Цикл по entity кончается, когда eligible
  строк не осталось, когда пакет ничего не удалил (оставшиеся строки держит
  другой purge) или после M пакетов; остаток удалит следующий запуск. N и M —
  1..10000 каноническими цифрами, по умолчанию 1000 и 100. `--dry-run`
  считает первый пакет каждой entity и ничего не удаляет. Сразу после
  пакетов entity печатается её строка canonical JSON: `entity`,
  `keep_days`, `cutoff` (RFC 3339, последнего пакета), `batches`, `matched`,
  `deleted`, `has_more`. Нет политики entity — строки уже обработанных
  entity остаются в stdout, затем одна строка `sqlplus: maintenance purge:
  no retention policy for <entity>` и exit 1.
- `sqlplus maintenance metrics [--window-minutes N]` — счётчики runs для
  журнала таймера (`docs/OPS.md`). N — 1..1440 каноническими цифрами, по
  умолчанию 15. `to` — время `assist`, окно — `from <= finished_at < to`,
  `from = to − N минут`; все строки читает одна transaction REPEATABLE READ
  READ ONLY с `lock_timeout`, равным timeout готовности, и
  `statement_timeout` 30 с на каждый запрос. Не уложилась — stdout пуст,
  одна строка `sqlplus: maintenance metrics: the run journal read timed out`
  и exit 1. Строки canonical JSON: первая — `metric=window` с
  `window_minutes`, `from`, `to`, `finished`, `running`, `overdue`; затем
  `metric=finished` на каждую группу terminal runs окна (`from`, `to`,
  `connection_id`, `kind`, `status`, `error_class`, `count`); затем
  `metric=running` на каждую группу running runs (`at`, `connection_id`,
  `kind`, `count`, `overdue`). `overdue` — running с `deadline_at` раньше
  `to` минус `reaper_grace_ms`: их прервёт следующий `reap`. Группы
  упорядочены по числу `connection_id`, затем побайтно по `kind`, `status`,
  `error_class`; `null` идёт последним. `connection_id` — десятичная
  строка, `null` у run без подключения. Других полей нет: ни параметров, ни
  SQL, ни имён подключений, ни логинов.
- `sqlplus maintenance alerts [--api-url ORIGIN]` — алерты
  `ARCHITECTURE.md` §10 для таймера; exit status — сигнал для `OnFailure=`
  unit (`docs/OPS.md`). ORIGIN — `http`/`https` origin без userinfo, path,
  query и fragment, порт 1..65535 каноническими цифрами; по умолчанию
  `http://127.0.0.1:8000`, адрес `sqlplus serve` по умолчанию. Команда
  делает `GET <ORIGIN>/health/ready` без proxy и redirect с одним общим
  сроком на connect, TLS handshake, заголовки и тело — timeout готовности
  плюс 2 с; по сроку соединение закрывается. Затем сама проверяет `assist`:
  своё соединение с `connect_timeout` и `statement_timeout`, равными
  timeout готовности (он ограничивает и ожидание блокировок), revision, как
  `/health/ready`, и чтение журнала `run`. Три строки canonical JSON по
  порядку, у каждой `alert` и `state` (`ok`, `firing` или `unknown`):
  - `assist_unavailable` с `checks`: `api` — `ok` только у HTTP 200 с
    телом ready не больше 4096 bytes, полученного в срок, `not_ready` у
    другого ответа, `unavailable` без ответа в срок; `assist` и
    `migrations` — в состояниях `/health/ready`; `journal` — `ok`, если
    журнал прочитан, `unavailable`, если чтение `run` не удалось (timeout,
    блокировка), `unknown`, если не начиналось (`assist` или `migrations`
    не `ok`). `firing`, если хотя бы один check не `ok`; тело ответа api не
    печатается.
  - `queue_timeout` — `count` runs `failed/queue_timeout` с `finished_at`
    за 15 минут до времени `assist` (`from`, `to`); `firing` при
    `count > 0`.
  - `timeout_share` — `timeouts` (`error_class=timeout`) из `runs` terminal
    runs того же окна, `threshold_percent=10`; `firing` при
    `timeouts × 100 > runs × 10`. `aborted/deadline_reaper` — не timeout,
    пустое окно — `ok`.

  Если журнал не прочитан (`checks.journal` не `ok`), `queue_timeout` и
  `timeout_share` — `unknown` с `null` в `from`, `to` и счётчиках.
  Недоступная `assist` — не ошибка команды, а состояние в строках. Все
  `ok` — exit 0; иначе после строк одна stderr-строка
  `sqlplus: maintenance alerts: not ok: <алерты через ", ">` и exit 1.

## Git-format export/import

Git-format в v1 является только admin CLI, HTTP endpoints для него нет:

- `sqlplus revisions export --slug <slug> --revision-id <id> --output <path>`;
- `sqlplus revisions export-all --output-dir <dir>`;
- `sqlplus revisions import --input <path> --connection-id <id> --owner-id <id>`.

Canonical UTF-8 file содержит report metadata, одну immutable revision и
ordered parameters/columns/links с hash fields. Он не содержит ACL,
publication events, run data, `bind_sql`, connection secrets или extension
auth. Export записывает файл через temporary sibling и atomic replace; после
успешной записи CLI делает upsert `git_export(revision_id, exported_at, path)`
и тем самым хранит последний export path ревизии. Ошибка upsert завершает
команду ненулевым code, а повтор той же команды безопасно обновляет запись.

`export-all` выгружает каждую sealed revision тем же путём в
`<dir>/<slug>/<revision_id>.json` (каталог `<dir>` должен существовать) и
делает commit после upsert каждого файла. Slug — одно имя файла без точки
(`report_slug_shape_ck`; уникален без учёта регистра, `report_slug_ci_uq`),
CLI проверяет его ещё раз до записи. Revision, у которой `git_export.path`
уже равен этому пути и файл на месте, пропускается: ревизии immutable, а
metadata отчёта в v1 не меняется. Повтор после полной выгрузки ничего не
пишет. Stdout — одна canonical JSON строка `{"exported":N,"skipped":M}`;
отсутствующий каталог, slug не той формы или путь длиннее 1024 символов —
одна строка `sqlplus: revisions export-all: …` и exit 1, ошибка аргументов —
exit 2.

Import перепроверяет canonical SQL/hashes, создаёт unpublished report и sealed
revision на указанном connection, но не publish-ит и не создаёт `git_export`:
input path не является путём экспорта этой assist DB. Existing slug или
неразрешимый link target завершает CLI без partial database transaction. Это
позволяет на чистой assist DB получить тот же `sql_hash`; публикация
выполняется обычным HTTP endpoint после ACL setup.

## Сверка архитектурных возможностей

| Источник | HTTP/CLI owner |
|---|---|
| `ARCHITECTURE.md` §3 identity/session | Auth и admin users |
| §3 connection/ACL/secrets | Admin connections и connection ACL; secret write-only; `sqlplus secrets rotate` CLI |
| §3 reports/draft/revisions/publication/ACL | Catalog и authoring endpoints; Git CLI |
| §3 run/retention | Run status, admin journal, admin purge; maintenance CLI (reaper, purge по расписанию) |
| §4 governed execution | Run/preview/export schemas, NDJSON/CSV и error classes |
| §5 drill | Separate immutable-link drill endpoint |
| §6 authoring | Nested draft, preview, seal/publish, ACL/history/diff/rollback |
| §7 security | Guard order, session/CSRF, disclosure, secret invariants и atomic key rotation CLI |
| §8 frontend | Catalog/report/admin endpoints являются единственным data source SPA |
| §9 extensions | Admin-only registry и guarded versioned ask route |
| §10 operations | Live/ready, run outcomes, retention и export status |

S1c сохранил API names, IDs, states, hashes, permissions и budget keys, но
уточнил nullable SQL position, абсолютный `row_cap` и terminal semantics
`truncation_reasons`. View-клиент по-прежнему может только уменьшить
`timeout_ms`, не повысить resolved `statement_timeout`.
