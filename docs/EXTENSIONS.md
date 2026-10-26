# SQLplus v1 — контракт внешних расширений

Статус: контракт S1a5 до реализации proxy/X1. Документ определяет registry,
discovery, guarded proxy и wire contract NL extension. Он не делает внешний
сервис частью ядра или release gate.

S10 реализует registry, discovery и core admission guard. Пока X1 transport
не подключён, enabled row получает `503 extension_unavailable/unreachable`
с `message_key=extension.adapter_unavailable`, без provider probe и ext-run.
Это не проверка доступности внешнего сервиса; стадии HTTP transport ниже — X1.
Проверки core: [s10-extension-guard.md](../s10-extension-guard.md).

Источники истины: `ARCHITECTURE.md` §9; `API.md` «Extensions runtime»;
`DATA_MODEL.md` (`extension`, `run`); `SECURITY.md` SI-14, SI-17, SI-20;
`SCREENS.md` «Экран 7 — Спросить». HTTP route, guards, status и
`error_class` задаёт `API.md`. Слова «должен», «только» и «запрещено»
нормативны.

## 1. Граница и ownership

SQLplus v1 знает только versioned HTTP seam:

```text
Browser ──POST /api/ext/nl/v1/ask──> SQLplus API
SQLplus API ──POST {base_url}/v1/ask──> NL service
```

- Core owns таблицу `extension`, admin CRUD, safe discovery, session/CSRF/role
  guards, outbound allowlist, audit и UI isolation.
- X1 owns реальный HTTP adapter, вкладку «Спросить» и save-to-draft flow. X1
  опционален; ни один release slice от него не зависит.
- `NL_SQL_new` остаётся отдельным сервисом с собственным repository, process,
  dependencies и deployment. SQLplus и `NL_SQL_new` не импортируют packages
  друг друга, не используют общий in-process executor/model и не читают базы
  друг друга. Единственная интеграция — этот HTTP contract.
- NL service не является SQLplus principal, не получает session/report ACL и
  не подключается к `assist` или target через SQLplus credentials.
- Version находится в upstream URL `/v1/ask`. Несовместимое изменение требует
  нового URL version; существующий `/v1/ask` не меняет смысл полей.

## 2. Registry row и browser discovery

`extension` — control-plane registry, не plugin loader.

| Поле | Семантика |
|---|---|
| `id` | Stable bigint; JSON wire form — decimal string `extension_id` |
| `kind` | В v1 строго `nl`; immutable после create |
| `name` | 1..256 после trim; уникально без учёта регистра внутри kind; client передаёт как `extension_name` |
| `base_url` | Admin-configured absolute `http`/`https` URL с непустым hostname и без userinfo; exact URL-aware join с `/v1/ask` определён в §4.1 |
| `auth_ref` | Nullable AES-256-GCM envelope bearer config; write-only, не browser metadata |
| `enabled` | Default false; единственный runtime/discovery switch |

Admin namespace — единственный HTTP owner row:
`GET|POST /api/v1/admin/extensions`,
`GET|PATCH|DELETE /api/v1/admin/extensions/{extension_id}`. Admin response
показывает `auth_configured`, но не `auth_ref`, token, envelope fields или
provider details. Enabled row сначала отключают; DELETE enabled row получает
409 `conflict`.

Create/Patch разбирает `base_url` по URL-компонентам: hostname обязан быть
непустым, а username/password — оба отсутствовать, включая пустой userinfo
delimiter. Нарушение возвращает `400 invalid_request` до записи row; provider
не вызывается, исходный URL не отражается в response/log. Bearer credential
задаётся только write-only `auth` и хранится через `auth_ref`.

Browser discovery выполняется только через:

```text
GET /api/v1/extensions?kind=nl&limit=100
```

Endpoint доступен `author`/`admin`, возвращает только enabled rows как
`{extension_id,kind,name}` и не раскрывает `base_url`/auth. Если rows нет,
shell скрывает navigation item, а frontend route `/ask` показывает application
404. Admin CRUD list запрещено использовать как discovery. Если enabled rows
несколько, `/ask` показывает selector; точное selected name уходит в proxy
request.

Отключение применяется к новому request сразу после registry transaction.
Уже начатый outbound request завершается по своему deadline; выключение не
отменяет чужой in-flight HTTP request и не меняет его terminal audit outcome.

## 3. Browser → SQLplus proxy

Browser вызывает только:

```text
POST /api/ext/{kind}/v1/ask
```

Guard order: active session → valid CSRF → role `author|admin` → optional
report `can_edit` → selected active connection `can_use` → enabled extension
lookup. При report context selected connection обязан совпасть с connection
draft. Viewer, чужой report либо connection без `can_use` получает 403
`denied`, и upstream не вызывается. Malformed `kind` не совпадает с route и
даёт 404 `not_found`; well-formed unknown kind/name проходит lookup и даёт 503
`extension_unavailable`, `details.reason=not_configured`.

### 3.1 `ExtAskRequest`

Unknown fields и duplicate keys запрещены. Cross-field rule: `report_slug` и
`draft_version` либо оба отсутствуют, либо оба присутствуют.

| Поле | Тип | Обяз. | Контракт |
|---|---|---:|---|
| `extension_name` | string | да | Case-insensitive match enabled row внутри path `kind` |
| `question` | string | да | Непустой UTF-8 text, ≤64 KiB |
| `connection_id` | id | да | Active connection с effective `can_use`; определяет target metadata и destination draft |
| `report_slug` | slug | нет | Context существующего draft; требует `can_edit` |
| `draft_version` | positive integer | нет | Exact current optimistic version указанного draft |

Без context:

```json
{
  "extension_name": "NL SQL",
  "question": "Покажи продажи по месяцам и категориям",
  "connection_id": "12"
}
```

С context:

```json
{
  "extension_name": "NL SQL",
  "question": "Добавь фильтр по региону",
  "connection_id": "12",
  "report_slug": "sales_by_month_category",
  "draft_version": 7
}
```

Browser request не является upstream request: SQLplus удаляет routing и
optimistic-lock fields и строит новое body/header set по §4.

## 4. SQLplus → NL service request

### 4.1 Method, URL и media type

Proxy делает ровно один HTTP request:

```text
POST {base_url}/v1/ask
Content-Type: application/json; charset=utf-8
Accept: application/json
```

`{base_url}` сначала разбирается как absolute `http`/`https` URL с непустым
hostname и отсутствующими username/password components; userinfo никогда не
становится credential или частью destination. Proxy удаляет trailing `/`
только из parsed path, добавляет path suffix `/v1/ask`, затем присоединяет
исходный query; fragment всегда отбрасывается. Строковая конкатенация полного
URL запрещена. Поэтому `https://nl.example`, `https://nl.example/root/` и
`https://nl.example/root?tenant=a#ignored` дают соответственно
`https://nl.example/v1/ask`, `https://nl.example/root/v1/ask` и
`https://nl.example/root/v1/ask?tenant=a`. Provider должен ответить на этот URL
напрямую; redirect не является частью `/v1/` contract и не может менять
destination bearer credential.

### 4.2 Exact `UpstreamAskRequest`

JSON object содержит ровно три обязательных ключа. JSON — UTF-8 без BOM;
duplicate/unknown keys отсутствуют.

| Поле | Тип | Контракт |
|---|---|---|
| `question` | string | Точное validated значение browser request; normalization/translation запрещены |
| `connection_context` | `ConnectionContext` | Server-built bounded metadata выбранной connection после `can_use` |
| `draft_context` | object или null | Null без report context; иначе exact server-loaded draft после `can_edit` и version check |

Non-null `draft_context` содержит ровно:

| Поле | Тип | Источник |
|---|---|---|
| `title` | string | Report metadata из `assist` |
| `description` | string | Report metadata из `assist` |
| `sql_text` | string | Current draft exact version, NFC + LF |
| `parameters` | `ParameterSpec[]` | Current ordered draft parameters по `API.md` |

```json
{
  "question": "Добавь фильтр по региону",
  "connection_context": {
    "dialect": "postgresql",
    "server_major": 16,
    "schemas": [
      {
        "name": "public",
        "relations": [
          {
            "name": "orders",
            "kind": "table",
            "columns": [
              {"name": "order_id", "pg_type": "integer", "nullable": false},
              {"name": "region", "pg_type": "text", "nullable": true}
            ]
          }
        ]
      }
    ],
    "truncated": false
  },
  "draft_context": {
    "title": "Продажи по месяцам и категориям",
    "description": "Агрегат продаж",
    "sql_text": "SELECT ... WHERE region = :region",
    "parameters": [
      {
        "name": "region",
        "pg_type": "text",
        "ui_type": "text",
        "required": false,
        "default_value": null,
        "allowed_values": null,
        "sensitivity": "none",
        "position": 0
      }
    ]
  }
}
```

### 4.3 Exact `ConnectionContext` и граница metadata

SQLplus строит context сам bounded read-only catalog query под выбранной target
role после effective `connection_acl.can_use=true`. Browser/provider не могут
подменить projection. Object содержит ровно:

| Поле | Тип | Контракт |
|---|---|---|
| `dialect` | `postgresql` | Единственное значение v1 |
| `server_major` | positive integer | Major version выбранного target |
| `schemas` | `SchemaContextSchema[]` | Canonical names и relations, видимые target role |
| `truncated` | boolean | Хотя бы один metadata cap достигнут |

`SchemaContextSchema` содержит ровно `name` и `relations`. Relation содержит
ровно `name`, `kind: table|view|materialized_view|foreign_table`, `columns`.
Column содержит ровно `name`, canonical `pg_type`, `nullable`. Schemas и
relations сортируются по canonical name, columns — по ordinal position. Caps:
64 schemas, 512 relations, 8192 columns суммарно и 512 KiB canonical JSON;
при достижении cap хвост детерминированно отбрасывается и `truncated=true`.

Context не содержит и catalog query не читает user-table rows. Запрещены
`connection_id`, connection name/host/port/database/username/sslmode,
budgets/grants, credentials, `schema_fingerprint`, functions, report-captured
`columns`, `links`, target rows/cells, parameter runtime values, user
ID/login/role, report ACL, session/CSRF data, cookies, raw URL query и secrets.
`draft_context.parameters` описывает только public draft input contract.

### 4.4 Exact outbound header allowlist

Header names сравниваются case-insensitive. Proxy строит set заново; transport
может вычислить только `Host` и `Content-Length` вместо caller.

| Header | Когда | Exact value |
|---|---|---|
| `Host` | всегда | Parsed hostname (IPv6 в `[]`) плюс `:port`, если port явно задан; userinfo отсутствует |
| `Content-Length` | всегда | Decimal byte length exact UTF-8 JSON body |
| `Content-Type` | всегда | `application/json; charset=utf-8` |
| `Accept` | всегда | `application/json` |
| `X-SQLplus-Trace-Id` | всегда | Current lowercase canonical UUID |
| `Authorization` | только при non-null `auth_ref` | `Bearer <decrypted token>` |

Inbound `Authorization`, `Cookie`, `X-CSRF-Token`, `Origin`, `Referer`,
`User-Agent`, `Forwarded`, `X-Forwarded-*` и любой не перечисленный header не
копируются. Proxy/service logs не содержат body, question, answer, suggested
SQL, auth header или raw provider error.

## 5. NL service → SQLplus response

Успех upstream — HTTP 200 и `Content-Type: application/json` (charset UTF-8
допустим). Body `UpstreamAskResponse` — object с двумя допустимыми keys.
Unknown fields и duplicate keys на любом уровне запрещены.

| Поле | Тип | Обяз. upstream | Нормализация SQLplus |
|---|---|---:|---|
| `answer` | `UpstreamAnswer` | да | Без изменения SQL/explanation |
| `suggested_draft` | `SuggestedDraft|null` | нет | Отсутствующее поле становится null |

`UpstreamAnswer`:

| Поле | Тип | Обяз. upstream | Нормализация SQLplus |
|---|---|---:|---|
| `sql_text` | string | да | Не выполняется и не валидируется как trusted SQL |
| `explanation` | string | да | Plain text, не HTML |
| `warnings` | string[] | нет | Отсутствующее поле становится `[]` |

Non-null `SuggestedDraft` содержит обязательные `title: string`,
`description: string`, `sql_text: string`, `parameters: ParameterSpec[]`.
`suggested_draft.sql_text` должен побайтово совпадать с
`answer.sql_text`; mismatch — invalid response. Parameter fields и enums должны
соответствовать `API.md`, но это ещё не SQL/placeholder/seal validation.

Недоверенный response ограничен до полной materialization:

| Объект | Hard cap |
|---|---:|
| Transfer-decoded body | 1 048 576 bytes; streaming counter aborts read при следующем byte |
| `answer.sql_text` | 1..262144 UTF-8 bytes |
| `answer.explanation` | 0..65536 UTF-8 bytes |
| `answer.warnings` | До 32 непустых strings, каждая ≤4096 UTF-8 bytes |
| `suggested_draft.title` | 1..256 characters после trim |
| `suggested_draft.description` | ≤65536 UTF-8 bytes |
| `suggested_draft.parameters` | До 100 items; каждый также проходит `ParameterSpec` limits |

`Content-Length` больше body cap отклоняется до чтения; при chunked response
bytes считаются во время read. `Content-Encoding` допускается только
отсутствующий либо `identity`, поэтому compression bomb не обходит cap.
Превышение любого cap, unsupported encoding или premature body abort —
`503 connection`, `details.reason=invalid_response`, run=`failed/connection`;
частичный body не попадает в browser/log.

```json
{
  "answer": {
    "sql_text": "SELECT date_trunc('month', order_date) AS month FROM orders",
    "explanation": "Группирует заказы по месяцу.",
    "warnings": ["Проверьте временную зону перед публикацией."]
  },
  "suggested_draft": {
    "title": "Заказы по месяцам",
    "description": "Черновик от NL service",
    "sql_text": "SELECT date_trunc('month', order_date) AS month FROM orders",
    "parameters": []
  }
}
```

После normalization browser получает `ExtAskResponse`:

```json
{
  "trace_id": "018f47e2-6d2c-7a70-8d6b-1dc93f124001",
  "kind": "nl",
  "extension_name": "NL SQL",
  "answer": {
    "sql_text": "SELECT date_trunc('month', order_date) AS month FROM orders",
    "explanation": "Группирует заказы по месяцу.",
    "warnings": []
  },
  "suggested_draft": null
}
```

Core добавляет `trace_id`, canonical `kind` и configured display name;
upstream не задаёт и не переопределяет их. Browser рендерит все strings как
escaped text. Response не содержит result `rows`/`columns` и сам ничего не
сохраняет.

## 6. Transport budgets и retry policy

Для каждого ask действуют три фиксированных X1 budget:

| Budget | Значение | Что включает |
|---|---:|---|
| Connect timeout | 3 000 ms | DNS, TCP connect и TLS handshake до configured upstream |
| Schema-context timeout | 5 000 ms | Target metadata lease и bounded read-only catalog projection после provider connect |
| Overall timeout | 30 000 ms | Весь один attempt: provider connect, catalog projection, request write, provider processing, body read и response validation |

Overall deadline начинается до DNS и не перезапускается после connect или
получения bytes. Отдельный idle/read timeout не продлевает deadline. Client не
может повысить/понизить эти значения в request. Автоматических retry нет: один
browser POST создаёт не более одного provider POST. Это исключает повтор
неизвестно завершившегося provider action; user может повторить вручную новым
request/trace.

Disconnect browser отменяет pending provider operation. Если audit run уже
создан, он заканчивается `cancelled/cancelled`; HTTP response обычно
отсутствует. Timeout/failure не оставляет background retry/task.

Application-owned shutdown сначала атомарно закрывает admission: новые asks
получают 503 без provider send. Уже active asks входят в общий 30-second drain
вместе с view/preview/drill/export; завершившиеся сохраняют свой outcome, а
оставшиеся после deadline отменяются как `cancelled/cancelled`. Только после
их cleanup и terminal updates launcher выставляет `server.should_exit`.

## 7. Error mapping и стадия audit

Proxy не делает unaudited provider call. Для точного различения disabled/down
он использует три стадии:

1. Проверяет guards/registry и устанавливает либо переиспользует transport
   connection под connect timeout, ещё не передавая HTTP headers/body.
   До DNS фиксирует `t0`; после connect, но до audit расшифровывает non-null
   `auth_ref`. Decrypt failure закрывает connection без run и provider send.
2. После успешного connect вычисляет `params_hash` из уже validated browser
   `ExtAskRequest` и фиксирует `run(kind=ext,status=running)` в `assist`;
   `connection_id` равен выбранному target. Если audit commit невозможен,
   connection закрывается и upstream request не отправляется.
3. Под budget 5 s получает bounded target catalog projection, освобождает
   metadata lease и только затем отправляет provider request. Ошибка context
   завершает уже созданный run и не передаёт provider headers/body.

| Случай | HTTP + `error_class` browser | Safe `details.reason` | Run |
|---|---|---|---|
| Malformed `{kind}` | 404 `not_found` | route default | Не создаётся |
| Invalid DTO/cross-field | 400 `invalid_request` | `request.invalid` | Не создаётся |
| Нет/expired session | 401 `unauthenticated` | safe auth key | Не создаётся; upstream не вызван |
| CSRF invalid | 403 `csrf` | safe CSRF key | Не создаётся; upstream не вызван |
| Viewer, нет report `can_edit` или connection `can_use` | 403 `denied` | `run.denied` | Не создаётся; upstream не вызван |
| Well-formed kind/name отсутствует | 503 `extension_unavailable` | `not_configured` | Не создаётся |
| Row disabled | 503 `extension_unavailable` | `disabled` | Не создаётся |
| DNS/connect/TLS не завершены за 3 s или connect отказан | 503 `extension_unavailable` | `unreachable` | Не создаётся |
| `assist`/key decrypt недоступны до send | 503 `service_unavailable` | safe internal key | Не создаётся; provider body не отправлен |
| Target catalog projection не получена за 5 s либо target metadata query failed | 503 `connection` | `connection_context` | `failed/connection`; provider body не отправлен |
| Reset/write/read failure после audit | 503 `connection` | `unreachable` | `failed/connection` |
| Overall 30 s истёк после audit | 503 `connection` | `timeout` | `failed/connection` |
| Upstream status не 200, включая 3xx/4xx/5xx | 503 `connection` | `upstream_status` | `failed/connection`; status/body upstream не раскрываются |
| Encoding/media type/body cap/JSON/schema/equality invalid | 503 `connection` | `invalid_response` | `failed/connection` |
| HTTP 200 + valid body | 200, error отсутствует | — | `succeeded/complete` |

`extension_unavailable` используется только до audit run и различает ровно
`not_configured|disabled|unreachable`. После audit provider failure входит в
закрытый model domain как `connection`; endpoint намеренно не обещает 504
`timeout` или raw upstream status.

### 7.1 `run(kind=ext)`

- `user_id` — caller; `connection_id` — selected ACL-checked target;
  `revision_id`, `draft_id`, `sql_hash`, `schema_fingerprint_seen` — null по
  model contract.
- `params_hash` — lowercase SHA-256 от RFC 8785/JCS UTF-8 serialization
  validated browser `ExtAskRequest` после NFC: ровно required fields и только
  присутствующие optional fields, с исходными wire types. Hash доступен до
  catalog projection; `connection_context`/`UpstreamAskRequest` в него не
  входят, raw question и draft context в journal/log отсутствуют.
- Internal `budget` фиксирует `connect_timeout_ms=3000`,
  `schema_context_timeout_ms=5000` и `overall_timeout_ms=30000`;
  INSERT явно задаёт `started_at=t0` (до DNS), `deadline_at=t0+30000 ms`,
  а не default timestamp после connect. Все последующие стадии используют
  остаток этого deadline, включая audit/context/response validation.
- Success: `status=succeeded`, `completeness=complete`, `row_count=0`,
  `byte_count` — exact UTF-8 bytes normalized `ExtAskResponse`,
  `error_class=null`.
- Provider failure после audit: `status=failed`, `completeness=null`,
  `row_count=0`, `byte_count=0`, `error_class=connection`. Disconnect:
  `cancelled/cancelled`.
- `GET /api/v1/runs/{trace_id}` читает outcome owner/admin; общий journal
  остаётся `GET /api/v1/admin/runs`. Отдельного NL audit endpoint нет.

## 8. Bearer auth через `auth_ref`

Admin create/patch принимает write-only:

```json
{"auth":{"type":"bearer","token":"non-empty secret"}}
```

SQLplus шифрует весь object в row-bound AES-256-GCM `auth_ref`. `auth=null`
при PATCH очищает credential; отсутствие `auth` не меняет его. Перенос
`base_url` на другой origin (scheme, host, порт) у row с сохранённым
`auth_ref` требует `auth` — новый token или `null`; без него PATCH —
`400 invalid_request` с `extension.auth_required`, row не изменена (ревью
2026-10-24, находка 8). Proxy расшифровывает token после guards/registry/connect, но до audit (§7, stage 1).
Plaintext живёт только в request-local buffer до построения bearer header и
provider send; любой выход, включая audit/context failure, очищает buffer.
Decrypt/key failure — `503 service_unavailable`, без run и provider send.

`auth_ref`, token, `auth_configured` и encryption metadata не входят в
discovery/proxy response, structured log, error, trace journal или outbound
body. Provider получает только bearer header своего extension; browser
`Authorization` никогда не проксируется.

## 9. X1: «Спросить → ответ → таблица → Сохранить как черновик»

Flow состоит из явных, отдельно подтверждаемых шагов:

1. `/ask` получает enabled registry list и доступные `ConnectionChoice` rows.
   Отсутствие extensions скрывает tab и даёт application 404; прямой disabled
   API call всё равно даёт 503 `extension_unavailable/disabled`.
2. Author до ask выбирает connection с `can_use`, вводит question и optional
   existing draft context; для existing draft connection фиксирована самим
   draft. `POST /api/ext/nl/v1/ask` отправляет bounded schema projection, но
   ничего не сохраняет и не исполняет.
3. UI показывает escaped explanation/warnings/SQL и review-table предложения:
   title, description и строки `ParameterSpec`. Эта «таблица» — metadata
   suggested draft, **не** результат запроса к target. `rows` в contract нет.
4. При `suggested_draft=null` Save disabled. При non-null author нажимает
   «Сохранить как черновик» и подтверждает destination.
5. Новый report: user подтверждает slug и уже выбранную до ask connection,
   затем client вызывает `POST /api/v1/reports` с suggested title/description
   и тем же `connection_id`, а после — `PUT /api/v1/reports/{slug}/draft` с
   returned version. Если PUT не прошёл, созданный пустой draft не удаляется
   автоматически: UI открывает его и предлагает исправить/retry.
6. Existing context: client заново сверяет `GET
   /api/v1/reports/{slug}/draft` и делает один optimistic `PUT` exact version.
   Suggested SQL/parameters заменяют соответствующие fields; title/description
   существующего report не меняются, потому что такого authoring endpoint v1
   нет. Сохраняются current budgets/export flag/visualization, а stale
   `columns`, `links`, `sort_contract` и `chart_config` очищаются до нового
   Preview. 409 `conflict` требует reload/ручного merge, без auto-retry.
7. После successful PUT browser открывает `/authoring/$slug`. Ни Save, ни route
   transition не вызывают Preview, Seal, Publish или target SQL.
8. Только отдельное действие Preview в Author editor запускает governed
   `POST /api/v1/reports/{slug}/preview`, захватывает columns и
   `schema_fingerprint`. Затем обычные validation/seal/publish/ACL guards
   действуют без исключений для NL origin.

Hostile SQL/markup, misleading metadata и warnings считаются untrusted text.
NL origin не ослабляет SQL validator, `BEGIN READ ONLY`, budgets,
`connection_acl`, disclosure policy или optimistic locking.

## 10. Disabled/down isolation

- Disabled/not-configured extension не влияет на login, catalog, report,
  authoring, admin CRUD, target pools или execution queue.
- Enabled-but-down оставляет `/ask` видимым, возвращает понятную 503 только для
  ask и не отключает остальные экраны.
- `/health/live` и `/health/ready` намеренно не делают extension probe. Down
  provider не меняет readiness SQLplus.
- Provider HTTP transport не разделяет target PostgreSQL pool/semaphore.
  Перед provider POST ext-run занимает только bounded target metadata lease с
  обычным per-connection admission; lease освобождается сразу после catalog
  projection и не исполняет user SQL/data query.
- Ответ/failure одного extension не отключает другие enabled rows. Client
  повторно получает discovery только после registry cache invalidation или
  normal query refresh, не через failure cascade.

## 11. Проверяемые contract cases

| Case | Наблюдаемое условие pass |
|---|---|
| Viewer вызывает ask | 403 `denied`; provider request count 0 |
| Author без `can_edit` задаёт context | 403 `denied`; draft body provider не получил |
| Outbound capture без/с auth и context | Body/header keys совпадают с §§4.2/4.4; все sentinels запрещённых fields отсутствуют |
| Provider возвращает markup/hostile SQL | Browser escaped; draft/run SQL/target не изменены до explicit save/preview |
| Disabled row | Tab отсутствует, `/ask` 404, direct proxy 503 `extension_unavailable/disabled` |
| Enabled provider не слушает port | Ask 503 по stage mapping; core route и readiness остаются healthy |
| Provider зависает | Один attempt прекращён не позже overall 30 s; background retry отсутствует |
| Provider возвращает 5xx/invalid JSON | Safe 503; UI показывает `extension.upstream_error`/`extension.invalid_response`, raw status/body не раскрыты; audit terminal, core healthy |
| Provider быстро отдаёт oversized/chunked/compressed body либо oversized field/array | Read останавливается на 1 MiB/field cap; safe 503 `connection/invalid_response`, partial body не materialized и не раскрыт |
| Base URL с path/trailing slash/query/fragment | `/v1/ask` добавлен к parsed path ровно один раз, query сохранён после path, fragment отсутствует |
| Create/Patch с `https://user@nl.example` или `https://user:secret@nl.example` | 400 `invalid_request` до записи; provider count 0; URL/userinfo не отражены в response/log |
| Target catalog projection failed после audit commit | Provider count 0; run=`failed/connection`, а `params_hash` равен hash canonical validated `ExtAskRequest` без `connection_context` |
| Save suggestion | Editor открывается с exact SQL; columns появляются только после отдельного Preview |
