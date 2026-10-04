# SQLplus v1 — индекс контрактов

Статус: S1c, evidence gate и целевой R1b PASS; R1-A07 закрыт schema gate S6b. Все 17
расхождений проб и их disposition записаны в [EVIDENCE.md](EVIDENCE.md);
ADR-C2=4, ADR-C5=5, Custom axis B=114, дан GO на S2a. Индекс предназначен для
реализации S2a–S10 и проверки трассируемости. Он не заменяет
документы-владельцы и не объявляет приёмку продукта пройденной.

## 1. Владельцы определений

| Область | Единственный владелец | Другие документы используют определение |
|---|---|---|
| Хранимые сущности, поля, CHECK/FK, revision/run state, canonical hashes | [DATA_MODEL.md](DATA_MODEL.md) | API — DTO-проекции; EXEC_PIPELINE — порядок исполнения |
| HTTP method/path/status, request/response DTO и router boundary | [API.md](API.md) | SCREENS и EXTENSIONS — потребители HTTP |
| SQL tokenizer/AST, bind/wire adaptation, runtime budgets, NDJSON/CSV | [EXEC_PIPELINE.md](EXEC_PIPELINE.md) | API — публичная форма, DATA_MODEL — audit storage |
| Guard/disclosure, session policy, секреты и отрицательные проверки | [SECURITY.md](SECURITY.md) | API применяет порядок guards; DATA_MODEL хранит права |
| Семь экранов, URL codec, состояния, message keys и navigation | [SCREENS.md](SCREENS.md) | API не определяет browser routes |
| Upstream NL DTO, transport/stage/error policy и размеры payload | [EXTENSIONS.md](EXTENSIONS.md) | API определяет browser proxy endpoint |
| Эталонные отчёты, процедуры, пороги и привязка приёмки к слайсам | [ACCEPTANCE.md](ACCEPTANCE.md) | plan.md ссылается на протоколы M-* |

ARCHITECTURE задаёт границы решения, plan.md — очередность и review gates.
При конфликте исправляется текст владельца и его потребители: индекс не
вводит скрытых исключений. Имена квалифицированы сущностью: `run.status` и
`ReportCard.status`, `extension.kind` и `run.kind` — разные домены.

## 2. Хранимые сущности и поля

Владелец каждой строки — DATA_MODEL, «Исполняемый PostgreSQL 16 DDL».
Здесь перечислены все поля таблиц; типы, nullable, defaults, FK и CHECK
читаются в указанном DDL, а не выводятся из HTTP-проекции. Поле `id` в HTTP
переименовывается в соответствующий `*_id` и передаётся decimal string.
`report_draft.report_id` — его PK; отдельного `report_draft.id` нет.

| Сущность | Все хранимые поля |
|---|---|
| `app_user` | `id`, `login`, `display_name`, `role`, `password_hash`, `password_changed_at`, `is_active`, `failed_attempts`, `locked_until`, `created_at` |
| `session` | `id`, `user_id`, `token_hash`, `csrf_hash`, `created_at`, `last_seen_at`, `expires_at`, `idle_expires_at`, `revoked_at`, `ip`, `user_agent` |
| `connection` | `id`, `name`, `host`, `port`, `dbname`, `username`, `sslmode`, `secret_provider`, `secret_payload`, `default_budget`, `max_concurrency`, `is_active`, `grant_audit` |
| `connection_acl` | `id`, `connection_id`, `role`, `user_id`, `can_use` |
| `report` | `id`, `connection_id`, `slug`, `title`, `description`, `folder`, `owner_id`, `published_revision_id`, `created_at` |
| `report_draft` | `report_id`, `version`, `sql_text`, `visualization`, `chart_config`, `sort_contract`, `budget`, `export_budget`, `export_allowed`, `base_revision_id`, `updated_by`, `updated_at`, `last_preview_at`, `schema_fingerprint` |
| `draft_parameter` | `id`, `draft_id`, `name`, `pg_type`, `ui_type`, `required`, `default_value`, `allowed_values`, `sensitivity`, `position` |
| `draft_column` | `id`, `draft_id`, `name`, `pg_type`, `label`, `format`, `visible`, `sortable`, `is_key`, `is_link_trigger`, `sensitivity`, `position` |
| `draft_link` | `id`, `draft_id`, `trigger_column`, `target_report_id`, `target_param_contract_hash`, `mapping`, `label`, `mode` |
| `report_revision` | `id`, `report_id`, `revision_no`, `seal_idempotency_key`, `source_draft_version`, `sql_text`, `sql_hash`, `bind_sql`, `visualization`, `chart_config`, `sort_contract`, `budget`, `export_budget`, `export_allowed`, `param_contract_hash`, `schema_fingerprint`, `sealed_by`, `sealed_at`, `note` |
| `revision_parameter` | `id`, `revision_id`, `name`, `pg_type`, `ui_type`, `required`, `default_value`, `allowed_values`, `sensitivity`, `position` |
| `revision_column` | `id`, `revision_id`, `name`, `pg_type`, `label`, `format`, `visible`, `sortable`, `is_key`, `is_link_trigger`, `sensitivity`, `position` |
| `revision_link` | `id`, `revision_id`, `trigger_column`, `target_report_id`, `target_param_contract_hash`, `mapping`, `label`, `mode` |
| `publication_event` | `id`, `report_id`, `revision_id`, `action`, `actor_id`, `at`, `idempotency_key`, `note` |
| `report_acl` | `id`, `report_id`, `role`, `user_id`, `can_view`, `can_view_pii`, `can_export`, `can_edit`, `can_publish`, `can_manage_acl` |
| `run` | `trace_id`, `user_id`, `revision_id`, `draft_id`, `connection_id`, `kind`, `params_hash`, `budget`, `status`, `completeness`, `started_at`, `deadline_at`, `finished_at`, `row_count`, `byte_count`, `duration_ms`, `error_class`, `sql_hash`, `schema_fingerprint_seen` |
| `extension` | `id`, `kind`, `name`, `base_url`, `auth_ref`, `enabled` |
| `git_export` | `revision_id`, `exported_at`, `path` |
| `retention_policy` | `entity`, `keep_days` |

### 2.1 Домены и составные значения

| Имя | Значения / состав | Владелец |
|---|---|---|
| `app_user.role`, ACL `role` | `admin`, `author`, `viewer`; ACL principal: ровно одно из role/user_id | DATA_MODEL, DDL |
| `connection.sslmode` | `disable`, `allow`, `prefer`, `require`, `verify-ca`, `verify-full` | DATA_MODEL, DDL |
| `connection.secret_provider` | `local_aead`, `env` | DATA_MODEL, DDL |
| AEAD envelope | `key_version`, `nonce`, `ciphertext`, `tag`; env reference: `env_var` | DATA_MODEL, «Секреты и ротация» |
| Parameter `pg_type` | `text`, `smallint`, `integer`, `bigint`, `numeric`, `boolean`, `date`, `timestamptz`, `uuid` | DATA_MODEL, DDL; wire adaptation — EXEC_PIPELINE §4 |
| Parameter `ui_type` | `text`, `number`, `boolean`, `date`, `datetime` | DATA_MODEL, DDL |
| Parameter `sensitivity` | Только `none` | DATA_MODEL, DDL |
| Column `sensitivity` | `none`, `pii`, `secret` | DATA_MODEL, DDL; disclosure — SECURITY §6 |
| Link `mode`, `mapping` | Только `navigate`; target parameter name → source column name | DATA_MODEL, DDL / Seal |
| Sort item | `column`, `direction=asc/desc`, `nulls=first/last`, `tie_breaker` | DATA_MODEL, «Канонизация и хэши seal» |
| `publication_event.action` | `publish`, `retire` | DATA_MODEL, DDL / Publish и retire |
| `run.kind` | `view`, `preview`, `drill`, `export`, `ext` | DATA_MODEL, DDL |
| `run.status` | `running`, `succeeded`, `failed`, `cancelled`, `aborted` | DATA_MODEL, Run state machine |
| `run.completeness` | `complete`, `complete_empty`, `truncated`; null кроме succeeded | DATA_MODEL, Run state machine |
| `run.error_class` | `invalid_parameter`, `denied`, `sql_rejected`, `timeout`, `byte_cap`, `queue_timeout`, `schema_drift`, `draft_conflict`, `connection`, `driver`, `cancelled`, `deadline_reaper`; null у running/succeeded | DATA_MODEL, run_error_class_ck |
| `extension.kind`, decrypted auth `type` | `nl`; `bearer` | DATA_MODEL, DDL; EXTENSIONS §8 |
| `retention_policy.entity` | `run`, `session` | DATA_MODEL, Retention |
| `ReportCard.status` | `published`, `draft`, `retired` | API, Report card / Catalog |
| `RevisionDiff.changes[].op` | `add`, `remove`, `replace`; `path` — JSON Pointer | API, Authoring |
| SQL hash | SHA-256 UTF-8 canonical `sql_text` (NFC, LF, без trim) | DATA_MODEL, Канонизация |
| Parameter contract hash | JCS/NFC `{parameters:[{name,pg_type,required}]}`, порядок UTF-8 name | DATA_MODEL, Канонизация |
| Schema fingerprint | JCS/NFC `{columns:[{name,pg_type}]}`, порядок position | DATA_MODEL, Канонизация |
| `params_hash` | Execution inputs по EXEC_PIPELINE; ext — validated ExtAskRequest по EXTENSIONS §7.1 | EXEC_PIPELINE §4; EXTENSIONS §7.1 для ext |

Seal создаёт immutable aggregate; publish меняет только pointer и append-only
events. Rollback создаёт новое состояние draft, не меняет публикацию.
Terminal run обновляется только из running условным UPDATE. Reaper —
`aborted/deadline_reaper`; отмена клиента — `cancelled/cancelled`.

## 3. HTTP-схемы и поля

Владелец всех DTO этого раздела — API, разделы с теми же названиями.
Nullable/required/defaults задаёт полная схема владельца. Запись «все поля»
или включение другой схемы означает её точный набор, а не свободный object.
Неизвестные и duplicate JSON keys запрещены.

| Схема | Поля / включённая схема |
|---|---|
| `ErrorEnvelope` | error_class, message, details, trace_id; details.message_key; invalid_parameter: details.name |
| `Page<T>` | items, next_cursor |
| `Principal` | role, user_id |
| `ReportAclEntry` | Principal + can_view, can_view_pii, can_export, can_edit, can_publish, can_manage_acl |
| `ConnectionAclEntry` | Principal + can_use |
| `CapabilitySet` | can_view, can_view_pii, can_export, can_edit, can_publish, can_manage_acl |
| `Budget` | row_cap, byte_cap, cell_cap, timeout_ms, overall_timeout_ms (каждый optional) |
| `SortContractItem` | column, direction, nulls, tie_breaker |
| `RunSortItem` | column, direction, nulls |
| `ParameterSpec` | name, pg_type, ui_type, required, default_value, allowed_values, sensitivity, position |
| `ColumnSpec` | name, pg_type, label, format, visible, sortable, is_key, is_link_trigger, sensitivity, position |
| `LinkSpec` | link_id (только response), trigger_column, target_report_id, target_param_contract_hash, mapping, label, mode |
| `ReportCard` | report_id, slug, title, description, folder, owner_id, status, published_revision_id, schema_drift, capabilities, created_at |
| `ReportView` | report: ReportCard, revision: RevisionView? |
| `RevisionView` | revision_id, revision_no, visualization, chart_config, sort_contract, budget, export_budget, export_allowed, param_contract_hash, schema_fingerprint, sealed_at, parameters, columns |
| `ReportDraft` | report_id, connection_id, slug, version, sql_text, visualization, chart_config, sort_contract, budget, export_budget, export_allowed, base_revision_id, updated_by, updated_at, last_preview_at, schema_fingerprint, parameters, columns, links |
| `PutDraftRequest` | version, sql_text, visualization, chart_config, sort_contract, budget, export_budget, export_allowed, parameters, columns, links (без link_id) |
| `RevisionDetail` | Все поля report_revision кроме bind_sql + parameters, columns, links |
| `UserSelf / AclPrincipalChoice` | user_id, login, display_name, role |
| `AuthSession` | user: UserSelf, csrf_token, session_expires_at, idle_expires_at |
| `LoginRequest` | login, password |
| `PasswordChangeRequest` | current_password, new_password |
| `PasswordResetRequest` | token, new_password |
| `CreateReportRequest` | connection_id, slug, title, description, folder |
| `ConnectionChoice` | connection_id, name |
| `RunRequest` | parameters, sort, offset, page_size, timeout_ms |
| `DrillRequest` | source_revision_id, link_id, values, sort, offset, page_size |
| `ExportRequest` | parameters, sort, bom |
| `PreviewRequest` | version, parameters |
| `SealRequest` | version, note; header Idempotency-Key |
| `PublishRequest / RetireRequest` | revision_id, note; header Idempotency-Key |
| `PublicationResult` | event_id, report_id, revision_id, action, actor_id, at, published_revision_id |
| `RollbackRequest` | version, revision_id |
| `PutReportAclRequest / PutConnectionAclRequest` | entries; response добавляет report_id / connection_id |
| `HistoryItem` | revision: {revision_id, revision_no, sql_hash, param_contract_hash, schema_fingerprint, sealed_by, sealed_at, note}; publication_events: {event_id, action, actor_id, at, note}[] |
| `RevisionDiff` | from_revision_id, to_revision_id, sql_unified_diff, changes: {parameters, columns, links, settings}; элемент: op, path, before, after |
| `RunStatus` | trace_id, user_id, revision_id, draft_id, connection_id, kind, status, completeness, started_at, deadline_at, finished_at, row_count, byte_count, duration_ms, error_class, sql_hash, schema_fingerprint_seen |
| `AdminRun` | RunStatus + user_login, report_slug, connection_name |
| `AdminUser` | user_id, login, display_name, role, is_active, failed_attempts, locked_until, password_changed_at, created_at |
| `CreateUserRequest` | login, display_name, role, temporary_password |
| `PatchUserRequest` | display_name, role, is_active |
| `ResetLinkRequest / ResetLink` | expires_in_seconds / reset_url, expires_at |
| `ConnectionAdmin` | connection_id, name, host, port, dbname, username, sslmode, secret_provider, secret_configured, default_budget, max_concurrency, is_active, grant_audit |
| `ConnectionWrite` | name, host, dbname, username, port, sslmode, secret_provider, secret: {password} или {env_var}, default_budget, max_concurrency, is_active |
| `PatchConnectionRequest` | name, host, port, dbname, username, sslmode, default_budget, max_concurrency, is_active; credential pair secret_provider + secret |
| `ConnectionTest` | ok, latency_ms, server_version |
| `GrantAudit` | checked_at, server_version, current_user, superuser, createdb, can_temp, write_capability_warning, schemas, tables, functions |
| `ExtensionAdmin` | extension_id, kind, name, base_url, enabled, auth_configured |
| `CreateExtensionRequest` | kind, name, base_url, enabled, auth: {type, token} или null |
| `PatchExtensionRequest` | name, base_url, enabled, auth |
| `EnabledExtension` | extension_id, kind, name |
| `PurgeRequest` | entity, dry_run, batch_size |
| `PurgeResult` | entity, keep_days, cutoff, matched, deleted, has_more |
| `ExtAskRequest` | extension_name, question, connection_id, report_slug, draft_version |
| `ExtAnswer` | sql_text, explanation, warnings |
| `ExtAskResponse` | trace_id, kind, extension_name, answer, suggested_draft |

Metadata query fields принадлежат соответствующим API endpoints: общие
`cursor`, `limit`; Catalog — `folder`, `status`, `search`; connection choice —
`search`; admin users — `role`, `is_active`, `search`; admin connections —
`is_active`, `search`; journal — `user_id`, `report_id`, `connection_id`,
`status`, `error_class`, `completeness`, `trace_id`, `started_from`, `started_to`;
registry — `enabled`, discovery — `kind`; diff — `against_revision_id`.

### 3.1 Streaming, upstream и browser state

| Объект | Поля / домен | Владелец |
|---|---|---|
| NDJSON Header | type=header, trace_id, columns, page: {offset,size}; column: name,label,pg_type,wire_type,format,masked | EXEC_PIPELINE §8 |
| NDJSON Row | type=row, index, values, links, truncated_cells | EXEC_PIPELINE §8 |
| Row link | revision_link_id, trigger_column, label, target_slug, params; trigger и mapping sources только visible=true / sensitivity=none | EXEC_PIPELINE §8; API LinkSpec |
| NDJSON Trailer | type=trailer, completeness, stats: {duration_ms,row_count,byte_count}, truncation_reasons, error | EXEC_PIPELINE §8 |
| Stream error | error_class, message_key, retryable | EXEC_PIPELINE §§8, 12 |
| Output wire_type | integer, integer-string, decimal-string, number, boolean, string, date, timestamp, timestamptz, uuid, base64, json-text, array&lt;wire_type(T)&gt; SQL NULL → JSON null | EXEC_PIPELINE §5.1 |
| truncation_reasons | page_size, row_cap, byte_cap, cell_cap; `row_cap` и cell-only terminal, `page_size`/`byte_cap` nonterminal, `cell_cap` с другой причиной наследует её смысл | EXEC_PIPELINE §§7–8 |
| UpstreamAskRequest | question, connection_context, draft_context | EXTENSIONS §4 |
| DraftContext / SuggestedDraft | title, description, sql_text, parameters: ParameterSpec[] | EXTENSIONS §§4–5 |
| ConnectionContext | dialect=postgresql, server_major, schemas, truncated | EXTENSIONS §4.3 |
| Schema / relation / column context | name,relations / name,kind,columns / name,pg_type,nullable | EXTENSIONS §4.3 |
| Relation kind | table, view, materialized_view, foreign_table | EXTENSIONS §4.3 |
| UpstreamAskResponse / UpstreamAnswer | answer,suggested_draft / sql_text,explanation,warnings | EXTENSIONS §5 |
| Extension failure reason | not_configured, disabled, unreachable; после audit также connection_context, timeout, upstream_status, invalid_response | EXTENSIONS §7 |
| Report URL / PathFrame | params,sort,offset,path / slug,params,sort,offset | SCREENS §1.1 |
| Theme / author tab | light,dark,system / design,columns,visualization,links,acl | SCREENS §§1–2 |
| UI states / message keys | loading,empty,error,denied,timeout,truncated,success; полный реестр ключей в §2.2 | SCREENS §2 |

CSV не имеет trailer: UI принимает файл по terminal RunStatus. Типы output и
wire_type, правила decimal/date/array/bytea — EXEC_PIPELINE §§5, 10, 13;
тип parameter не следует выводить из типа отображаемой колонки.

## 4. Ошибки

Владелец HTTP-классов и статусов — API, «Классы ошибок»; runtime retryable и
message_key — EXEC_PIPELINE §12. Это полный HTTP-реестр. Сохранённый
`run.error_class` — более узкий CHECK в DATA_MODEL: pre-run ошибки не
добавляются в него автоматически. 499 — внутренний исход; status endpoint
возвращает 200 даже для failed/cancelled/aborted. Ошибки после NDJSON header
передаются trailer при HTTP 200, после CSV start — только через RunStatus.

| error_class | HTTP до stream | Значение |
|---|---:|---|
| `invalid_request` | 400 | JSON, query, cursor или DTO нарушает HTTP-контракт; это не adaptation параметров отчёта |
| `invalid_parameter` | 400 | Report parameter отсутствует, неизвестен, имеет неверный type/range или нарушает allowed_values, либо runtime sort невалиден; `details.name` содержит parameter name, `"sort"` или null для всего parameters object |
| `unauthenticated` | 401 | Cookie отсутствует/невалидна, session истекла/revoked либо credentials неверны; login не раскрывает существование login |
| `csrf` | 403 | `X-CSRF-Token` отсутствует, не совпадает с session или истёк вместе с ней |
| `denied` | 403 | Role, ownership, report ACL, connection ACL, published state или immutable drill link не разрешает действие |
| `not_found` | 404 | Path identifier malformed на router boundary либо ресурс не существует после applicable guard-проверок; ответ не раскрывает чужой ресурс |
| `conflict` | 409 | Optimistic version, slug/name, current publication, link compatibility или иной resource-state precondition конфликтует |
| `schema_drift` | 409 | Descriptor published execution не совпал с sealed `schema_fingerprint`; run=`failed` |
| `draft_conflict` | 409 | Version race preview: до header JSON 409; после header HTTP 200 error trailer; run=`failed`, metadata не изменяются |
| `idempotency_conflict` | 409 | Тот же scoped `Idempotency-Key` повторён с другим semantic body |
| `sql_rejected` | 422 | Tokenizer, recursive AST, placeholder, alias или seal validation отклонил SQL |
| `byte_cap` | 422 | Header/framing либо первая bounded row не помещается до полезного progress; run=`failed` |
| `locked` | 423 | Login временно заблокирован после пяти неуспешных попыток; `locked_until` не раскрывается для неизвестного login |
| `cancelled` | 499 | Внутренний status для client disconnect или shutdown; если response не начат, HTTP-ответ обычно отсутствует |
| `driver` | 502 | Unsupported output descriptor до response start либо target driver/adaptation failure; run=`failed` |
| `connection` | 503 | Target connect, network или reset failure; run=`failed`, если он уже создан |
| `queue_timeout` | 503 | Истёк FIFO admission timeout до выдачи target lease; run=`failed` |
| `service_unavailable` | 503 | Assist, migrations или admission gate недоступны; execution fail-closed и target не вызывается |
| `extension_unavailable` | 503 | Extension disabled/not configured либо enabled upstream недоступен; details.reason различает состояния |
| `timeout` | 504 | Statement или overall deadline истёк; run=`failed` |
| `deadline_reaper` | 504 | Только сохранённый outcome `aborted` от reaper; status endpoint всё равно отвечает HTTP 200 |

## 5. Права и бюджеты

Владелец permission storage — DATA_MODEL; семантика — SECURITY SI-02,
SI-06, SI-08, SI-12, SI-18. API фиксирует guards каждого endpoint.

| Permission | Область |
|---|---|
| can_view | Published metadata/run; source и target при drill |
| can_view_pii | Раскрытие pii; secret всегда masked |
| can_export | Вместе с can_view и export_allowed разрешает CSV |
| can_edit | Draft/preview/seal/history/rollback и optional NL draft context; нужна author/admin role |
| can_publish | Publish/retire, независимо от can_edit |
| can_manage_acl | Scoped ACL read/replace/principals; защита последнего manager |
| can_use | Connection use для authoring/preview/NL; published viewer run не требует этого права |
| admin role | Admin endpoints и чтение run journal; не универсальный обход report/connection ACL |

Порядок session → CSRF → role → resource ACL → connection ACL; отсутствующие
этапы пропускаются. Эффективные права вычисляются по principal role/user.
`owner_id` хранит владельца, но не заменяет текущую ACL.

Владелец budget keys/defaults/resolution — EXEC_PIPELINE §6. Значения ниже
в порядке view / preview / drill / export; bytes и milliseconds точные.

| Ключ | Defaults | Кто задаёт |
|---|---|---|
| row_cap | 500 / 200 / 500 / 200000 | Connection, report; только уменьшение |
| byte_cap | 8388608 / 2097152 / 8388608 / 67108864 | Connection, report; только уменьшение |
| cell_cap | 65536 во всех profiles | Connection, report; только уменьшение |
| timeout_ms | 5000 / 5000 / 5000 / 60000 | Connection, report; runtime view может уменьшить |
| overall_timeout_ms | 20000 / 20000 / 20000 / 120000 | Connection, report; один deadline |
| lock_timeout | 1000 | Admin, connection defaults |
| idle_in_transaction_session_timeout | 15000 / 15000 / 15000 / 65000 | Admin, connection defaults |
| queue_timeout_ms | 10000 | Admin, connection defaults |
| page_size | 100 / 200 / 100 / отсутствует | Runtime view/drill; bounded row_cap; не report Budget key |
| max_concurrency | 4, admin range 1..32 | connection.max_concurrency |
| max_concurrent_runs | 4, admin range 1..16 | Global admin config |
| fetch_size | 500, уменьшается до оставшегося query_limit | Executor constant, не budget key |
| reaper_grace_ms | 5000 | EXEC_PIPELINE §11.3; сохранено evidence gate S1c |
| ext connect_timeout_ms / schema_context_timeout_ms / overall_timeout_ms | 3000 / 5000 / 30000 | EXTENSIONS §§6–7; fixed internal run budget |

Payload caps NL принадлежат EXTENSIONS §§3–5: question 64 KiB, schema context
64 schemas / 512 relations / 8192 columns / 512 KiB JSON, response 1 MiB;
SQL 262144 bytes, explanation/description 65536 bytes, warnings 32×4096 bytes,
parameters 100. URL decoded search — SCREENS §1.1, 64 KiB, path depth ≤5.
Auth policy — SECURITY §5: idle 30 min, absolute 12 h, lockout 5 attempts /
15 min. Reset-link TTL — API Admin Users: 900 s, range 60..86400.
Retention — DATA_MODEL: terminal run 180 days, expired session 30 days.

Приёмочные пороги отдельно от runtime defaults: ACCEPTANCE M-MEM-VIEW +150
MiB, M-MEM-EXPORT +100 MiB, M-CANCEL ≤5 s, M-POOL ≤10 s,
M-SHUTDOWN ≤35 s, M-INSTALL ≤30 min. M-FIRST: Windows client/server
p95 ≤1000/300 ms, iMac ≤2000/600 ms; масштаб ×1M — по §7.6.

## 6. Endpoint → модель → исполнение → security → экран → приёмка

Каждая строка соответствует одному method/path из API. Ссылки § относятся
к документу, названному в заголовке. Auth/session guard применяется ко всем
непубличным endpoints дополнительно к указанным SI. «Нет target SQL» не
означает отсутствие assist transaction. Приёмка UX/UI — ACCEPTANCE §§9–10;
для admin/ops также обязательны SEC-* процедуры и DoD соответствующего слайса.

| Endpoint (API) | Таблицы (DATA_MODEL) | Шаг (EXEC_PIPELINE) | SECURITY | SCREENS | ACCEPTANCE / слайс |
|---|---|---|---|---|---|
| `POST /api/v1/auth/login` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `POST /api/v1/auth/logout` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `POST /api/v1/auth/logout-all` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `GET /api/v1/auth/me` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `GET /api/v1/auth/csrf` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `PUT /api/v1/auth/password` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `POST /api/v1/auth/password/reset` | app_user, session | Нет target SQL | SI-09–SI-13; §7.1 | §§2–3 Login/shell | UX-8; S2b |
| `GET /api/v1/reports` | report, report_acl, report_revision, revision_parameter, revision_column, run | §10.2 schema_drift projection; нет target SQL | SI-02, SI-06; §§7.5–7.7 | §§2,4,5 Catalog/Report | UX-2/UI-4/UI-9; S4a/S5b/S6a |
| `GET /api/v1/connections` | connection, connection_acl | Нет target SQL | SI-02; SEC-S2C-01 | §§6,9 Author/Ask | UX-8; S4a/X1 |
| `POST /api/v1/reports` | report, report_acl, report_draft, draft_parameter, draft_column, draft_link, connection, connection_acl | DATA_MODEL Save draft; нет target SQL | SI-02, SI-08; §7.5 | §6 Author | UX-1/UX-8; S4a/S7a |
| `GET /api/v1/reports/{slug}` | report, report_acl, report_revision, revision_parameter, revision_column, run | §10.2 schema_drift projection; нет target SQL | SI-02, SI-06; §§7.5–7.7 | §§2,4,5 Catalog/Report | UX-2/UI-4/UI-9; S4a/S5b/S6a |
| `GET /api/v1/reports/{slug}/draft` | report, report_acl, report_draft, draft_parameter, draft_column, draft_link, connection, connection_acl | DATA_MODEL Save draft; нет target SQL | SI-02, SI-08; §7.5 | §6 Author | UX-1/UX-8; S4a/S7a |
| `PUT /api/v1/reports/{slug}/draft` | report, report_acl, report_draft, draft_parameter, draft_column, draft_link, connection, connection_acl | DATA_MODEL Save draft; нет target SQL | SI-02, SI-08; §7.5 | §6 Author | UX-1/UX-8; S4a/S7a |
| `POST /api/v1/reports/{slug}/preview` | report, report_acl, report_draft, draft_parameter, draft_column, draft_link, connection, connection_acl, run | §1.2 → §§2–12; descriptor/version update | SI-02, SI-06–SI-08, SI-18; §§7.5,7.8 | §6 Author | UX-1/UX-8; S4a/S7a |
| `POST /api/v1/reports/{slug}/seal` | report, report_acl, report_revision, report_draft, draft_*/revision_*, publication_event, connection, connection_acl | DATA_MODEL Seal/Publish; seal использует §§2–5 validation | SI-02, SI-08; §7.6 | §6 Author, §7 History | UX-1/UX-3/UX-8; S4b/S7a/S7b |
| `POST /api/v1/reports/{slug}/publish` | report, report_acl, report_revision, report_draft, draft_*/revision_*, publication_event, connection, connection_acl | DATA_MODEL Seal/Publish; seal использует §§2–5 validation | SI-02, SI-08; §7.6 | §6 Author, §7 History | UX-1/UX-3/UX-8; S4b/S7a/S7b |
| `POST /api/v1/reports/{slug}/retire` | report, report_acl, report_revision, report_draft, draft_*/revision_*, publication_event, connection, connection_acl | DATA_MODEL Seal/Publish; seal использует §§2–5 validation | SI-02, SI-08; §7.6 | §6 Author, §7 History | UX-1/UX-3/UX-8; S4b/S7a/S7b |
| `GET /api/v1/reports/{slug}/acl` | report, report_acl, app_user | Нет target SQL | SI-02; SEC-S4B-02 | §6 Author ACL | UX-8; S4b/S7b |
| `GET /api/v1/reports/{slug}/acl/principals` | report, report_acl, app_user | Нет target SQL | SI-02; SEC-S4B-02 | §6 Author ACL | UX-8; S4b/S7b |
| `PUT /api/v1/reports/{slug}/acl` | report, report_acl, app_user | Нет target SQL | SI-02; SEC-S4B-02 | §6 Author ACL | UX-8; S4b/S7b/ACL1 |
| `GET /api/v1/reports/{slug}/history` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, publication_event | Нет target SQL | SI-02, SI-17; §7.6 | §7 History | UX-1/UX-8; S4b/S7b |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, publication_event | Нет target SQL | SI-02, SI-17; §7.6 | §7 History | UX-1/UX-8; S4b/S7b |
| `GET /api/v1/reports/{slug}/revisions/{revision_id}/diff` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, publication_event | Нет target SQL | SI-02, SI-17; §7.6 | §7 History | UX-1/UX-8; S4b/S7b |
| `POST /api/v1/reports/{slug}/rollback` | report, report_acl, report_revision, report_draft, draft_*/revision_*, connection, connection_acl | DATA_MODEL Rollback; нет target SQL | SI-02; §7.6 | §7 History | UX-1/UX-8; S4b/S7b |
| `POST /api/v1/reports/{slug}/run` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, connection, run | §1.1 → §§2–12 | SI-02, SI-05–SI-08, SI-18; §§7.4,7.7 | §5 Report | UX-2/UX-5/UX-7/UX-8, UI-1/UI-7; S6a/S6b |
| `POST /api/v1/reports/{slug}/drill` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, connection, run | §1.3 → §§2–12 | SI-02, SI-08; §7.9 | §5 Report | UX-3/UX-4; S8 |
| `POST /api/v1/reports/{slug}/export` | report, report_acl, report_revision, revision_parameter, revision_column, revision_link, connection, run | §1.4 → §§2–13 | SI-05–SI-08; §7.10 | §5 Report | UX-6; M-MEM-EXPORT; S9 |
| `GET /api/v1/runs/{trace_id}` | run | §11 terminal state; §13 CSV outcome | SI-18; SEC-S10-02 | §5 Report, §8.3 Admin | UX-6/UX-7; S9/S10 |
| `GET /api/v1/admin/users` | app_user, session | Нет target SQL | SI-09–SI-16; §7.11 | §8.1 Admin | UX-8; S10 |
| `POST /api/v1/admin/users` | app_user, session | Нет target SQL | SI-09–SI-16; §7.11 | §8.1 Admin | UX-8; S10 |
| `PATCH /api/v1/admin/users/{user_id}` | app_user, session | Нет target SQL | SI-09–SI-16; §7.11 | §8.1 Admin | UX-8; S10 |
| `POST /api/v1/admin/users/{user_id}/reset-link` | app_user, session | Нет target SQL | SI-09–SI-16; §7.11 | §8.1 Admin | UX-8; S10 |
| `GET /api/v1/admin/connections` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `POST /api/v1/admin/connections` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `GET /api/v1/admin/connections/{connection_id}` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `PATCH /api/v1/admin/connections/{connection_id}` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `POST /api/v1/admin/connections/{connection_id}/test` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `POST /api/v1/admin/connections/{connection_id}/grant-audit` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `GET /api/v1/admin/connections/{connection_id}/acl` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `PUT /api/v1/admin/connections/{connection_id}/acl` | connection, connection_acl | Test/grant audit — отдельный bounded target probe (API Admin) | SI-02, SI-03, SI-14–SI-15; §7.2 | §8.2 Admin | UX-8; S2c/S10 |
| `GET /api/v1/admin/runs` | run, app_user, report, report_revision, connection | §11 audit | SI-17–SI-18; SEC-S10-02 | §8.3 Admin | UX-7/UX-8; S10 |
| `GET /api/v1/admin/extensions` | extension | Нет target SQL | SI-14, SI-20; §7.11 | §8.4 Admin | UX-8; S10 |
| `POST /api/v1/admin/extensions` | extension | Нет target SQL | SI-14, SI-20; §7.11 | §8.4 Admin | UX-8; S10 |
| `GET /api/v1/admin/extensions/{extension_id}` | extension | Нет target SQL | SI-14, SI-20; §7.11 | §8.4 Admin | UX-8; S10 |
| `PATCH /api/v1/admin/extensions/{extension_id}` | extension | Нет target SQL | SI-14, SI-20; §7.11 | §8.4 Admin | UX-8; S10 |
| `DELETE /api/v1/admin/extensions/{extension_id}` | extension | Нет target SQL | SI-14, SI-20; §7.11 | §8.4 Admin | UX-8; S10 |
| `POST /api/v1/admin/retention/purge` | run, session, retention_policy | Нет target SQL; DATA_MODEL Retention | SI-18; SEC-S10-03 | §8.3 Admin | UX-8; S10 |
| `GET /api/v1/extensions` | extension | Нет target SQL | SI-20; SEC-S10-05 | §§2,9 Ask discovery | UX-8; S10/X1 |
| `POST /api/ext/{kind}/v1/ask` | extension, connection, connection_acl, report, report_draft, draft_parameter, report_acl, run | EXTENSIONS §§4–7, отдельный ext path | SI-17–SI-20; §7.12 | §9 Ask | UX-8; X1 |
| `GET /health/live` | Нет для live; assist/migration head для ready | §9.2 shutdown/admission | SI-18; SI-20 isolation | §2 shell; ops probe | M-SHUTDOWN; S2a/S14a |
| `GET /health/ready` | Нет для live; assist/migration head для ready | §9.2 shutdown/admission | SI-18; SI-20 isolation | §2 shell; ops probe | M-SHUTDOWN; S2a/S14a |

`draft_*`/`revision_*` в матрице означают три child-таблицы parameter,
column, link из §2. Identity/session guard также читает app_user/session.
Git-format и security operations — CLI, не дополнительные HTTP endpoints:
API «Security operations CLI», «Git-format export/import» → DATA_MODEL
connection/extension/git_export/revision aggregates → SECURITY SI-14–SI-16,
SEC-S2C-06/08 → operator → ACCEPTANCE S11/S14a. UI-3/UI-5/UI-8 относятся к
общей оболочке всех семи экранов (SCREENS §11), отдельного API у них нет.

## 7. Журнал сверки, R1 и S1c

Typed parameter renderer — EXEC §§2/4 (canonical CAST); reset fragment и
форма — API ResetLink / SCREENS §3; ext t0/decrypt — EXTENSIONS §§6–8.
R1-A07: schema gate S6b — API Presentation и SCREENS §5:
Visualization table/chart, ChartConfig ровно type/x/y/series/stacked,
bar/line; ColumnFormat plain/text/number/percent/date/datetime/boolean.
Unknown keys запрещены; numeric/category, visible/sensitivity и format/type
проверяются при PUT, seal и Git import. Safe ECharts mapping — SCREENS §5.
Полный журнал 14 независимых findings и их disposition —
[REVIEW_astra_R1.md](reviews/REVIEW_astra_R1.md).

| ID | Несогласованность | Решение / доказательство |
|---|---|---|
| F-S0a-16 | S2c требовал HTTP preview до executor/authoring | Исправлено до этой сверки: ACCEPTANCE §9 UX-8/§12, SECURITY §7.0, plan.md S2c; HTTP контроль в S4a |
| R1-P02 | Отмена требовала исчезновения pooled backend/query text | Исправлено до этой сверки: ACCEPTANCE M-CANCEL и plan.md S3b — нет выполнения/транзакции, reuse того же пула |
| R1-P03 | Неуточнённое железо iMac | ACCEPTANCE §6.2 согласован с env/README; thresholds не изменены |
| R1-P04 | Направление link mapping и DTO/ACL ошибки drill | API Parameter/column/link и ACCEPTANCE UX-3: target parameter → source column; unknown fields 400, forbidden link 403 |
| R1-P05 | Draft run для privileged role и upstream request shape | ACCEPTANCE UX-2: /run draft 403 для всех; API/EXTENSIONS: upstream ровно question/connection_context/draft_context |
| R1-P06 | Descriptor до завершения preview создавал seal-ready metadata даже при failure | EXEC_PIPELINE §1.2 / API Authoring / DATA_MODEL Seal: metadata + version+1 только вместе с terminal succeeded CAS; проигрыш CAS откатывает metadata; UI перечитывает draft |
| R1-P07 | SEC-S3B-08 сохранял требование исчезновения backend | SECURITY SEC-S3B-08 теперь использует M-CANCEL и допускает idle backend с последним query text |
| R1-P08 | Row link не указывал ячейку, hidden mapping source отсутствовал в projection | API/EXEC_PIPELINE добавляют trigger_column в descriptor; PUT/seal требуют visible trigger и mapping sources; SCREENS группирует links по ячейке |
| R1-P09 | S7a предлагал освободить slug через retire | ACCEPTANCE §4.5 требует новые _ui slug; retire не удаляет report и не освобождает unique name |
| R1-P10 | GET unpublished report всегда обещал status=draft | API Catalog: published pointer → published; без pointer и с retire history → retired; без history → draft; list/detail одинаковы |

Независимое R1: Astra xhigh по указанию владельца от 2026-09-12.
Результат и disposition — docs/reviews/REVIEW_astra_R1.md: полный проход и
focused verification завершены, 13 findings исправлены, A07 отложен в plan S6b.
Открытых high нет.

S1c: пять spike README дали 17 расхождений, все отражены в
[EVIDENCE.md](EVIDENCE.md) и документах-владельцах. R1b выполнен как целевой
self-review по accuracy, coverage, evidence, plan consistency и format;
ADR-C2=4 и ADR-C5=5 проходят kill-criteria, поэтому GO на S2a остаётся в силе.
