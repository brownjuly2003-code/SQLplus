# SQLplus v1 — модель данных control plane

Статус: контракт S1a1 для PostgreSQL 16. Это источник истины схемы на Alembic
head; сам файл миграцией не является. Ревизия `0001` — неизменяемый снимок
S2a, `0002` добавляет `app_user.reset_epoch` (S12-AUTH-02), `0003` — триггер
`connection_env_var_trg` (S12-TARGET-06); совпадение head с этим DDL
проверяет `api/tests/test_migrations.py`. Исполняемые блоки идут в порядке
зависимостей и проверяются командой:

    python tools/ddl_check.py docs/DATA_MODEL.md

Все идентификаторы SQL — английские, пояснения — русские. Схема по умолчанию
public в отдельной базе assist. Временные зоны хранятся как timestamptz.
Контентные SHA-256 hashes хранятся как lowercase hex из 64 символов;
`session.token_hash` и `session.csrf_hash` — как 32-byte SHA-256 `bytea`, а
`app_user.password_hash` — как Argon2id encoded text. Сырые session/CSRF-токены,
passwords и секреты в базу не попадают.

## Локаль базы assist

База создаётся командой `CREATE DATABASE assist OWNER assist_app ENCODING 'UTF8'
LOCALE_PROVIDER icu ICU_LOCALE 'und' LOCALE 'C' TEMPLATE template0`.
`env/pg_init.sql` и общий helper API/browser tests задают эту локаль явно,
независимо от локали кластера и libc либо ICU у template0. PostgreSQL 16
использует ICU `und` для Unicode case folding и порядка строк: `lower(login)`,
`lower(connection.name)` и `(kind, lower(extension.name))` обеспечивают
case-insensitive уникальность также для кириллицы; каталог упорядочен по
`lower(folder), lower(title), id`. Для northwind* сохраняется libc `C`.
Локаль существующей базы нельзя поменять на месте; пересоздание пустой базы
и перенос данных через dump/restore описаны в `env/README.md`, раздел
«ICU locale for assist». После обновления ICU предупреждение PostgreSQL о
collation version требует перестроить зависимые индексы через REINDEX,
затем обновить записанную версию collation.

## ER-обзор

```mermaid
erDiagram
    app_user ||--o{ session : owns
    app_user ||--o{ connection_acl : principal
    app_user ||--o{ report_acl : principal
    app_user ||--o{ report : owns
    app_user ||--o{ report_revision : seals
    app_user ||--o{ run : starts
    connection ||--o{ connection_acl : grants
    connection ||--o{ report : serves
    connection ||--o{ run : executes
    report ||--|| report_draft : has
    report ||--o{ report_revision : contains
    report ||--o{ report_acl : grants
    report_draft ||--o{ draft_parameter : contains
    report_draft ||--o{ draft_column : contains
    report_draft ||--o{ draft_link : contains
    report_revision ||--o{ revision_parameter : contains
    report_revision ||--o{ revision_column : contains
    report_revision ||--o{ revision_link : contains
    report_revision ||--o{ publication_event : records
    report_revision ||--o{ git_export : exports
    report_revision ||--o{ run : executes
```

Связь report.published_revision_id указывает только на ревизию того же report.
Связь report_draft.base_revision_id устроена так же. Эти циклы добавляются
отложенными составными FK после создания report_revision.

## Индекс таблиц

| Таблица | Назначение |
|---|---|
| app_user | Учётная запись, роль, lockout и состояние пароля |
| session | Хэш сессионного и CSRF-токена, idle/absolute expiry, отзыв |
| connection | Целевое подключение, бюджеты, grant audit, write-only secret |
| connection_acl | Право principal использовать подключение для preview/authoring |
| report | Стабильная запись каталога и указатель published-ревизии |
| report_draft | Единственный изменяемый workspace отчёта |
| draft_parameter | Изменяемые параметры draft |
| draft_column | Изменяемые метаданные колонок и key-columns draft |
| draft_link | Изменяемые drill-связи draft |
| report_revision | Запечатанный immutable-снимок draft |
| revision_parameter | Immutable-параметры ревизии |
| revision_column | Immutable-колонки и key-columns ревизии |
| revision_link | Immutable-версионированные drill-связи |
| publication_event | Append-only журнал publish/retire |
| report_acl | Независимые права view/PII/export/edit/publish/manage ACL |
| run | Аудит выполнения и его конечное состояние |
| extension | Реестр внешних расширений; в v1 только kind=nl |
| git_export | Последний путь экспорта каждой ревизии |
| retention_policy | Срок хранения run/session |

## Исполняемый PostgreSQL 16 DDL

### Identity, подключения и draft-workspace

```sql
CREATE TABLE app_user (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    login text NOT NULL,
    display_name text NOT NULL,
    role text NOT NULL,
    password_hash text NOT NULL,
    password_changed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    is_active boolean NOT NULL DEFAULT true,
    failed_attempts integer NOT NULL DEFAULT 0,
    locked_until timestamptz,
    reset_epoch integer NOT NULL DEFAULT 0,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT app_user_login_shape_ck
        CHECK (
            login = btrim(login)
            AND char_length(login) BETWEEN 1 AND 128
        ),
    CONSTRAINT app_user_display_name_ck
        CHECK (char_length(btrim(display_name)) BETWEEN 1 AND 256),
    CONSTRAINT app_user_role_ck
        CHECK (role IN ('admin', 'author', 'viewer')),
    CONSTRAINT app_user_password_hash_ck
        CHECK (password_hash LIKE '$argon2id$%'),
    CONSTRAINT app_user_failed_attempts_ck
        CHECK (failed_attempts >= 0),
    CONSTRAINT app_user_locked_until_ck
        CHECK (locked_until IS NULL OR locked_until >= created_at),
    CONSTRAINT app_user_reset_epoch_ck
        CHECK (reset_epoch >= 0)
);

CREATE UNIQUE INDEX app_user_login_ci_uq
    ON app_user (lower(login));

CREATE TABLE session (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    token_hash bytea NOT NULL,
    csrf_hash bytea NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    idle_expires_at timestamptz NOT NULL,
    revoked_at timestamptz,
    ip inet,
    user_agent text,
    CONSTRAINT session_token_hash_uq UNIQUE (token_hash),
    CONSTRAINT session_token_hash_length_ck
        CHECK (octet_length(token_hash) = 32),
    CONSTRAINT session_csrf_hash_length_ck
        CHECK (octet_length(csrf_hash) = 32),
    CONSTRAINT session_time_order_ck
        CHECK (
            last_seen_at >= created_at
            AND expires_at > created_at
            AND idle_expires_at > created_at
            AND (revoked_at IS NULL OR revoked_at >= created_at)
        )
);

CREATE TABLE connection (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    host text NOT NULL,
    port integer NOT NULL DEFAULT 5432,
    dbname text NOT NULL,
    username text NOT NULL,
    sslmode text NOT NULL DEFAULT 'prefer',
    secret_provider text NOT NULL,
    secret_payload jsonb NOT NULL,
    default_budget jsonb NOT NULL DEFAULT '{}'::jsonb,
    max_concurrency integer NOT NULL DEFAULT 4,
    is_active boolean NOT NULL DEFAULT true,
    grant_audit jsonb NOT NULL DEFAULT '{}'::jsonb,
    CONSTRAINT connection_name_ck
        CHECK (char_length(btrim(name)) BETWEEN 1 AND 256),
    CONSTRAINT connection_host_ck
        CHECK (char_length(btrim(host)) BETWEEN 1 AND 255),
    CONSTRAINT connection_port_ck
        CHECK (port BETWEEN 1 AND 65535),
    CONSTRAINT connection_dbname_ck
        CHECK (char_length(dbname) BETWEEN 1 AND 128),
    CONSTRAINT connection_username_ck
        CHECK (char_length(username) BETWEEN 1 AND 128),
    CONSTRAINT connection_sslmode_ck
        CHECK (
            sslmode IN (
                'disable',
                'allow',
                'prefer',
                'require',
                'verify-ca',
                'verify-full'
            )
        ),
    CONSTRAINT connection_secret_provider_ck
        CHECK (secret_provider IN ('local_aead', 'env')),
    CONSTRAINT connection_secret_payload_ck
        CHECK ((
            (
                secret_provider = 'local_aead'
                AND jsonb_typeof(secret_payload) = 'object'
                AND secret_payload ?& ARRAY[
                    'key_version',
                    'nonce',
                    'ciphertext',
                    'tag'
                ]
                AND (
                    secret_payload - ARRAY[
                        'key_version',
                        'nonce',
                        'ciphertext',
                        'tag'
                    ]
                ) = '{}'::jsonb
                AND jsonb_typeof(secret_payload -> 'key_version') = 'number'
                AND (secret_payload ->> 'key_version') ~ '^[1-9][0-9]*$'
                AND jsonb_typeof(secret_payload -> 'nonce') = 'string'
                AND jsonb_typeof(secret_payload -> 'ciphertext') = 'string'
                AND jsonb_typeof(secret_payload -> 'tag') = 'string'
            )
            OR (
                secret_provider = 'env'
                AND jsonb_typeof(secret_payload) = 'object'
                AND (secret_payload - 'env_var') = '{}'::jsonb
                AND jsonb_typeof(secret_payload -> 'env_var') = 'string'
                AND (secret_payload ->> 'env_var')
                    ~ '^[A-Z_][A-Z0-9_]{0,127}$'
            )
        ) IS TRUE),
    CONSTRAINT connection_default_budget_ck
        CHECK (jsonb_typeof(default_budget) = 'object'),
    CONSTRAINT connection_max_concurrency_ck
        CHECK (max_concurrency > 0),
    CONSTRAINT connection_grant_audit_ck
        CHECK (jsonb_typeof(grant_audit) = 'object')
);

CREATE UNIQUE INDEX connection_name_ci_uq
    ON connection (lower(name));

CREATE FUNCTION enforce_connection_env_var()
RETURNS trigger
LANGUAGE plpgsql
AS $env_var$
BEGIN
    IF NEW.secret_provider = 'env'
        AND (NEW.secret_payload ->> 'env_var')
            !~ '^SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]{1,104}$' THEN
        RAISE EXCEPTION
            'connection env secret must name a SQLPLUS_TARGET_PASSWORD_ variable'
            USING ERRCODE = '23514',
                CONSTRAINT = 'connection_env_var_trg';
    END IF;
    RETURN NEW;
END;
$env_var$;

CREATE TRIGGER connection_env_var_trg
BEFORE INSERT OR UPDATE OF secret_provider, secret_payload ON connection
FOR EACH ROW EXECUTE FUNCTION enforce_connection_env_var();

CREATE TABLE connection_acl (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    connection_id bigint NOT NULL
        REFERENCES connection (id) ON DELETE CASCADE,
    role text,
    user_id bigint
        REFERENCES app_user (id) ON DELETE CASCADE,
    can_use boolean NOT NULL DEFAULT false,
    CONSTRAINT connection_acl_role_ck
        CHECK (role IS NULL OR role IN ('admin', 'author', 'viewer')),
    CONSTRAINT connection_acl_principal_ck
        CHECK ((role IS NULL) <> (user_id IS NULL))
);

CREATE TABLE report (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    connection_id bigint NOT NULL
        REFERENCES connection (id) ON DELETE RESTRICT,
    slug text NOT NULL,
    title text NOT NULL,
    description text NOT NULL DEFAULT '',
    folder text NOT NULL DEFAULT '',
    owner_id bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    published_revision_id bigint,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CONSTRAINT report_slug_shape_ck
        CHECK (
            slug = btrim(slug)
            AND slug ~ '^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$'
        ),
    CONSTRAINT report_title_ck
        CHECK (char_length(btrim(title)) BETWEEN 1 AND 256),
    CONSTRAINT report_folder_ck
        CHECK (char_length(folder) <= 512)
);

CREATE UNIQUE INDEX report_slug_ci_uq
    ON report (lower(slug));

-- Для login и slug варианты, отличающиеся только регистром, обозначают один
-- пользовательский идентификатор: иначе вход и ссылки становятся неоднозначными.
-- Functional unique indexes по lower(...) сохраняют исходное написание в
-- колонке и не требуют расширения citext.

CREATE TABLE report_draft (
    report_id bigint PRIMARY KEY
        REFERENCES report (id) ON DELETE CASCADE,
    version integer NOT NULL DEFAULT 1,
    sql_text text NOT NULL DEFAULT '',
    visualization text NOT NULL DEFAULT 'table',
    chart_config jsonb,
    sort_contract jsonb,
    budget jsonb NOT NULL DEFAULT '{}'::jsonb,
    export_budget jsonb NOT NULL DEFAULT '{}'::jsonb,
    export_allowed boolean NOT NULL DEFAULT false,
    base_revision_id bigint,
    updated_by bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    last_preview_at timestamptz,
    schema_fingerprint text,
    CONSTRAINT report_draft_version_ck
        CHECK (version > 0),
    CONSTRAINT report_draft_visualization_ck
        CHECK (char_length(btrim(visualization)) BETWEEN 1 AND 64),
    CONSTRAINT report_draft_chart_config_ck
        CHECK (
            chart_config IS NULL
            OR jsonb_typeof(chart_config) = 'object'
        ),
    CONSTRAINT report_draft_sort_contract_ck
        CHECK (
            sort_contract IS NULL
            OR jsonb_typeof(sort_contract) = 'array'
        ),
    CONSTRAINT report_draft_budget_ck
        CHECK (jsonb_typeof(budget) = 'object'),
    CONSTRAINT report_draft_export_budget_ck
        CHECK (jsonb_typeof(export_budget) = 'object'),
    CONSTRAINT report_draft_schema_fingerprint_ck
        CHECK (
            schema_fingerprint IS NULL
            OR schema_fingerprint ~ '^[0-9a-f]{64}$'
        ),
    CONSTRAINT report_draft_preview_fingerprint_ck
        CHECK (
            schema_fingerprint IS NULL
            OR last_preview_at IS NOT NULL
        )
);

CREATE TABLE draft_parameter (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draft_id bigint NOT NULL
        REFERENCES report_draft (report_id) ON DELETE CASCADE,
    name text NOT NULL,
    pg_type text NOT NULL,
    ui_type text NOT NULL,
    required boolean NOT NULL DEFAULT false,
    default_value jsonb,
    allowed_values jsonb,
    sensitivity text NOT NULL DEFAULT 'none',
    position integer NOT NULL,
    CONSTRAINT draft_parameter_name_ck
        CHECK (name ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$'),
    CONSTRAINT draft_parameter_pg_type_ck
        CHECK (char_length(btrim(pg_type)) BETWEEN 1 AND 256),
    CONSTRAINT draft_parameter_ui_type_ck
        CHECK (char_length(btrim(ui_type)) BETWEEN 1 AND 64),
    CONSTRAINT draft_parameter_allowed_values_ck
        CHECK (
            allowed_values IS NULL
            OR jsonb_typeof(allowed_values) = 'array'
        ),
    CONSTRAINT draft_parameter_sensitivity_ck
        CHECK (sensitivity = 'none'),
    CONSTRAINT draft_parameter_position_ck
        CHECK (position >= 0),
    CONSTRAINT draft_parameter_name_uq
        UNIQUE (draft_id, name),
    CONSTRAINT draft_parameter_position_uq
        UNIQUE (draft_id, position)
);

CREATE TABLE draft_column (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draft_id bigint NOT NULL
        REFERENCES report_draft (report_id) ON DELETE CASCADE,
    name text NOT NULL,
    pg_type text NOT NULL,
    label text NOT NULL,
    format jsonb,
    visible boolean NOT NULL DEFAULT true,
    sortable boolean NOT NULL DEFAULT false,
    is_key boolean NOT NULL DEFAULT false,
    is_link_trigger boolean NOT NULL DEFAULT false,
    sensitivity text NOT NULL DEFAULT 'none',
    position integer NOT NULL,
    CONSTRAINT draft_column_name_ck
        CHECK (char_length(btrim(name)) BETWEEN 1 AND 128),
    CONSTRAINT draft_column_pg_type_ck
        CHECK (char_length(btrim(pg_type)) BETWEEN 1 AND 256),
    CONSTRAINT draft_column_label_ck
        CHECK (char_length(btrim(label)) BETWEEN 1 AND 256),
    CONSTRAINT draft_column_format_ck
        CHECK (format IS NULL OR jsonb_typeof(format) = 'object'),
    CONSTRAINT draft_column_sensitivity_ck
        CHECK (sensitivity IN ('none', 'pii', 'secret')),
    CONSTRAINT draft_column_link_sensitivity_ck
        CHECK (NOT is_link_trigger OR sensitivity = 'none'),
    CONSTRAINT draft_column_position_ck
        CHECK (position >= 0),
    CONSTRAINT draft_column_name_uq
        UNIQUE (draft_id, name),
    CONSTRAINT draft_column_position_uq
        UNIQUE (draft_id, position)
);

CREATE TABLE draft_link (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draft_id bigint NOT NULL
        REFERENCES report_draft (report_id) ON DELETE CASCADE,
    trigger_column text NOT NULL,
    target_report_id bigint NOT NULL
        REFERENCES report (id) ON DELETE RESTRICT,
    target_param_contract_hash text NOT NULL,
    mapping jsonb NOT NULL,
    label text NOT NULL,
    mode text NOT NULL DEFAULT 'navigate',
    CONSTRAINT draft_link_trigger_column_fk
        FOREIGN KEY (draft_id, trigger_column)
        REFERENCES draft_column (draft_id, name)
        ON DELETE RESTRICT,
    CONSTRAINT draft_link_target_hash_ck
        CHECK (target_param_contract_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT draft_link_mapping_ck
        CHECK (
            jsonb_typeof(mapping) = 'object'
            AND mapping <> '{}'::jsonb
        ),
    CONSTRAINT draft_link_label_ck
        CHECK (char_length(btrim(label)) BETWEEN 1 AND 256),
    CONSTRAINT draft_link_mode_ck
        CHECK (mode = 'navigate'),
    CONSTRAINT draft_link_uq
        UNIQUE (draft_id, trigger_column, target_report_id, label)
);
```

### Immutable revision aggregate, публикация и ACL отчёта

```sql
CREATE TABLE report_revision (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL
        REFERENCES report (id) ON DELETE RESTRICT,
    revision_no integer NOT NULL,
    seal_idempotency_key text NOT NULL,
    source_draft_version integer NOT NULL,
    sql_text text NOT NULL,
    sql_hash text NOT NULL,
    bind_sql text NOT NULL,
    visualization text NOT NULL,
    chart_config jsonb,
    sort_contract jsonb NOT NULL,
    budget jsonb NOT NULL,
    export_budget jsonb NOT NULL,
    export_allowed boolean NOT NULL,
    param_contract_hash text NOT NULL,
    schema_fingerprint text NOT NULL,
    sealed_by bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    sealed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    note text,
    CONSTRAINT report_revision_revision_no_ck
        CHECK (revision_no > 0),
    CONSTRAINT report_revision_seal_key_ck
        CHECK (char_length(seal_idempotency_key) BETWEEN 1 AND 256),
    CONSTRAINT report_revision_source_draft_version_ck
        CHECK (source_draft_version > 0),
    CONSTRAINT report_revision_sql_hash_ck
        CHECK (sql_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT report_revision_visualization_ck
        CHECK (char_length(btrim(visualization)) BETWEEN 1 AND 64),
    CONSTRAINT report_revision_chart_config_ck
        CHECK (
            chart_config IS NULL
            OR jsonb_typeof(chart_config) = 'object'
        ),
    CONSTRAINT report_revision_sort_contract_ck
        CHECK (
            jsonb_typeof(sort_contract) = 'array'
            AND jsonb_array_length(sort_contract) > 0
        ),
    CONSTRAINT report_revision_budget_ck
        CHECK (jsonb_typeof(budget) = 'object'),
    CONSTRAINT report_revision_export_budget_ck
        CHECK (jsonb_typeof(export_budget) = 'object'),
    CONSTRAINT report_revision_param_hash_ck
        CHECK (param_contract_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT report_revision_schema_hash_ck
        CHECK (schema_fingerprint ~ '^[0-9a-f]{64}$'),
    CONSTRAINT report_revision_report_no_uq
        UNIQUE (report_id, revision_no),
    CONSTRAINT report_revision_seal_key_uq
        UNIQUE (report_id, seal_idempotency_key),
    CONSTRAINT report_revision_id_report_uq
        UNIQUE (id, report_id)
);

ALTER TABLE report
    ADD CONSTRAINT report_published_revision_fk
    FOREIGN KEY (published_revision_id, id)
    REFERENCES report_revision (id, report_id)
    ON DELETE RESTRICT
    DEFERRABLE INITIALLY DEFERRED;

ALTER TABLE report_draft
    ADD CONSTRAINT report_draft_base_revision_fk
    FOREIGN KEY (base_revision_id, report_id)
    REFERENCES report_revision (id, report_id)
    ON DELETE RESTRICT
    DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE revision_parameter (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    revision_id bigint NOT NULL
        REFERENCES report_revision (id) ON DELETE RESTRICT,
    name text NOT NULL,
    pg_type text NOT NULL,
    ui_type text NOT NULL,
    required boolean NOT NULL,
    default_value jsonb,
    allowed_values jsonb,
    sensitivity text NOT NULL DEFAULT 'none',
    position integer NOT NULL,
    CONSTRAINT revision_parameter_name_ck
        CHECK (name ~ '^[A-Za-z_][A-Za-z0-9_]{0,127}$'),
    CONSTRAINT revision_parameter_pg_type_ck
        CHECK (char_length(btrim(pg_type)) BETWEEN 1 AND 256),
    CONSTRAINT revision_parameter_ui_type_ck
        CHECK (char_length(btrim(ui_type)) BETWEEN 1 AND 64),
    CONSTRAINT revision_parameter_allowed_values_ck
        CHECK (
            allowed_values IS NULL
            OR jsonb_typeof(allowed_values) = 'array'
        ),
    CONSTRAINT revision_parameter_sensitivity_ck
        CHECK (sensitivity = 'none'),
    CONSTRAINT revision_parameter_position_ck
        CHECK (position >= 0),
    CONSTRAINT revision_parameter_name_uq
        UNIQUE (revision_id, name),
    CONSTRAINT revision_parameter_position_uq
        UNIQUE (revision_id, position)
);

CREATE TABLE revision_column (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    revision_id bigint NOT NULL
        REFERENCES report_revision (id) ON DELETE RESTRICT,
    name text NOT NULL,
    pg_type text NOT NULL,
    label text NOT NULL,
    format jsonb,
    visible boolean NOT NULL,
    sortable boolean NOT NULL,
    is_key boolean NOT NULL,
    is_link_trigger boolean NOT NULL,
    sensitivity text NOT NULL,
    position integer NOT NULL,
    CONSTRAINT revision_column_name_ck
        CHECK (char_length(btrim(name)) BETWEEN 1 AND 128),
    CONSTRAINT revision_column_pg_type_ck
        CHECK (char_length(btrim(pg_type)) BETWEEN 1 AND 256),
    CONSTRAINT revision_column_label_ck
        CHECK (char_length(btrim(label)) BETWEEN 1 AND 256),
    CONSTRAINT revision_column_format_ck
        CHECK (format IS NULL OR jsonb_typeof(format) = 'object'),
    CONSTRAINT revision_column_sensitivity_ck
        CHECK (sensitivity IN ('none', 'pii', 'secret')),
    CONSTRAINT revision_column_link_sensitivity_ck
        CHECK (NOT is_link_trigger OR sensitivity = 'none'),
    CONSTRAINT revision_column_position_ck
        CHECK (position >= 0),
    CONSTRAINT revision_column_name_uq
        UNIQUE (revision_id, name),
    CONSTRAINT revision_column_position_uq
        UNIQUE (revision_id, position)
);

CREATE TABLE revision_link (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    revision_id bigint NOT NULL
        REFERENCES report_revision (id) ON DELETE RESTRICT,
    trigger_column text NOT NULL,
    target_report_id bigint NOT NULL
        REFERENCES report (id) ON DELETE RESTRICT,
    target_param_contract_hash text NOT NULL,
    mapping jsonb NOT NULL,
    label text NOT NULL,
    mode text NOT NULL DEFAULT 'navigate',
    CONSTRAINT revision_link_trigger_column_fk
        FOREIGN KEY (revision_id, trigger_column)
        REFERENCES revision_column (revision_id, name)
        ON DELETE RESTRICT,
    CONSTRAINT revision_link_target_hash_ck
        CHECK (target_param_contract_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT revision_link_mapping_ck
        CHECK (
            jsonb_typeof(mapping) = 'object'
            AND mapping <> '{}'::jsonb
        ),
    CONSTRAINT revision_link_label_ck
        CHECK (char_length(btrim(label)) BETWEEN 1 AND 256),
    CONSTRAINT revision_link_mode_ck
        CHECK (mode = 'navigate'),
    CONSTRAINT revision_link_uq
        UNIQUE (revision_id, trigger_column, target_report_id, label)
);

CREATE TABLE publication_event (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL,
    revision_id bigint NOT NULL,
    action text NOT NULL,
    actor_id bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    at timestamptz NOT NULL DEFAULT clock_timestamp(),
    idempotency_key text NOT NULL,
    note text,
    CONSTRAINT publication_event_revision_report_fk
        FOREIGN KEY (revision_id, report_id)
        REFERENCES report_revision (id, report_id)
        ON DELETE RESTRICT,
    CONSTRAINT publication_event_action_ck
        CHECK (action IN ('publish', 'retire')),
    CONSTRAINT publication_event_idempotency_key_ck
        CHECK (char_length(idempotency_key) BETWEEN 1 AND 256),
    CONSTRAINT publication_event_idempotency_uq
        UNIQUE (report_id, action, idempotency_key)
);

CREATE TABLE report_acl (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL
        REFERENCES report (id) ON DELETE CASCADE,
    role text,
    user_id bigint
        REFERENCES app_user (id) ON DELETE CASCADE,
    can_view boolean NOT NULL DEFAULT false,
    can_view_pii boolean NOT NULL DEFAULT false,
    can_export boolean NOT NULL DEFAULT false,
    can_edit boolean NOT NULL DEFAULT false,
    can_publish boolean NOT NULL DEFAULT false,
    can_manage_acl boolean NOT NULL DEFAULT false,
    CONSTRAINT report_acl_role_ck
        CHECK (role IS NULL OR role IN ('admin', 'author', 'viewer')),
    CONSTRAINT report_acl_principal_ck
        CHECK ((role IS NULL) <> (user_id IS NULL))
);
```

### Run, extensions, Git export и retention

```sql
CREATE TABLE run (
    trace_id uuid PRIMARY KEY,
    user_id bigint NOT NULL
        REFERENCES app_user (id) ON DELETE RESTRICT,
    revision_id bigint
        REFERENCES report_revision (id) ON DELETE RESTRICT,
    draft_id bigint
        REFERENCES report_draft (report_id) ON DELETE RESTRICT,
    connection_id bigint
        REFERENCES connection (id) ON DELETE RESTRICT,
    kind text NOT NULL,
    params_hash text NOT NULL,
    budget jsonb NOT NULL,
    status text NOT NULL DEFAULT 'running',
    completeness text,
    started_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    deadline_at timestamptz NOT NULL,
    finished_at timestamptz,
    row_count bigint NOT NULL DEFAULT 0,
    byte_count bigint NOT NULL DEFAULT 0,
    duration_ms bigint,
    error_class text,
    sql_hash text,
    schema_fingerprint_seen text,
    CONSTRAINT run_kind_ck
        CHECK (kind IN ('view', 'preview', 'drill', 'export', 'ext')),
    CONSTRAINT run_target_ck
        CHECK (
            (
                kind = 'preview'
                AND draft_id IS NOT NULL
                AND revision_id IS NULL
                AND connection_id IS NOT NULL
            )
            OR (
                kind IN ('view', 'drill', 'export')
                AND revision_id IS NOT NULL
                AND draft_id IS NULL
                AND connection_id IS NOT NULL
            )
            OR (
                kind = 'ext'
                AND revision_id IS NULL
                AND draft_id IS NULL
            )
        ),
    CONSTRAINT run_params_hash_ck
        CHECK (params_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT run_budget_ck
        CHECK (jsonb_typeof(budget) = 'object'),
    CONSTRAINT run_status_ck
        CHECK (
            status IN (
                'running',
                'succeeded',
                'failed',
                'cancelled',
                'aborted'
            )
        ),
    CONSTRAINT run_completeness_domain_ck
        CHECK (
            completeness IS NULL
            OR completeness IN ('complete', 'complete_empty', 'truncated')
        ),
    CONSTRAINT run_completeness_state_ck
        CHECK (
            (
                status = 'succeeded'
                AND completeness IS NOT NULL
            )
            OR (
                status <> 'succeeded'
                AND completeness IS NULL
            )
        ),
    CONSTRAINT run_time_order_ck
        CHECK (
            deadline_at > started_at
            AND (
                (status = 'running' AND finished_at IS NULL)
                OR (status <> 'running' AND finished_at IS NOT NULL)
            )
            AND (finished_at IS NULL OR finished_at >= started_at)
        ),
    CONSTRAINT run_counts_ck
        CHECK (
            row_count >= 0
            AND byte_count >= 0
            AND (duration_ms IS NULL OR duration_ms >= 0)
        ),
    CONSTRAINT run_error_class_ck
        CHECK (
            error_class IS NULL
            OR error_class IN (
                'invalid_parameter',
                'denied',
                'sql_rejected',
                'timeout',
                'byte_cap',
                'queue_timeout',
                'schema_drift',
                'draft_conflict',
                'connection',
                'driver',
                'cancelled',
                'deadline_reaper'
            )
        ),
    CONSTRAINT run_error_state_ck
        CHECK (
            (
                status IN ('running', 'succeeded')
                AND error_class IS NULL
            )
            OR (
                status IN ('failed', 'cancelled', 'aborted')
                AND error_class IS NOT NULL
            )
        ),
    CONSTRAINT run_sql_hash_ck
        CHECK (
            (kind = 'ext' AND sql_hash IS NULL)
            OR (kind <> 'ext' AND sql_hash ~ '^[0-9a-f]{64}$')
        ),
    CONSTRAINT run_schema_fingerprint_ck
        CHECK (
            schema_fingerprint_seen IS NULL
            OR schema_fingerprint_seen ~ '^[0-9a-f]{64}$'
        )
);

CREATE TABLE extension (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind text NOT NULL,
    name text NOT NULL,
    base_url text NOT NULL,
    auth_ref jsonb,
    enabled boolean NOT NULL DEFAULT false,
    CONSTRAINT extension_kind_ck
        CHECK (kind = 'nl'),
    CONSTRAINT extension_name_ck
        CHECK (char_length(btrim(name)) BETWEEN 1 AND 256),
    CONSTRAINT extension_base_url_ck
        CHECK (base_url ~ '^https?://[^[:space:]]+$'),
    CONSTRAINT extension_auth_ref_ck
        CHECK ((
            auth_ref IS NULL
            OR (
                jsonb_typeof(auth_ref) = 'object'
                AND auth_ref ?& ARRAY[
                    'key_version',
                    'nonce',
                    'ciphertext',
                    'tag'
                ]
                AND (
                    auth_ref - ARRAY[
                        'key_version',
                        'nonce',
                        'ciphertext',
                        'tag'
                    ]
                ) = '{}'::jsonb
                AND jsonb_typeof(auth_ref -> 'key_version') = 'number'
                AND (auth_ref ->> 'key_version') ~ '^[1-9][0-9]*$'
                AND jsonb_typeof(auth_ref -> 'nonce') = 'string'
                AND jsonb_typeof(auth_ref -> 'ciphertext') = 'string'
                AND jsonb_typeof(auth_ref -> 'tag') = 'string'
            )
        ) IS TRUE)
);

CREATE UNIQUE INDEX extension_kind_name_ci_uq
    ON extension (kind, lower(name));

CREATE TABLE git_export (
    revision_id bigint PRIMARY KEY
        REFERENCES report_revision (id) ON DELETE RESTRICT,
    exported_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    path text NOT NULL,
    CONSTRAINT git_export_path_ck
        CHECK (
            char_length(path) BETWEEN 1 AND 1024
            AND path !~ '(^|[\\/])\.\.([\\/]|$)'
        )
);

CREATE TABLE retention_policy (
    entity text PRIMARY KEY,
    keep_days integer NOT NULL,
    CONSTRAINT retention_policy_entity_ck
        CHECK (entity IN ('run', 'session')),
    CONSTRAINT retention_policy_keep_days_ck
        CHECK (keep_days > 0)
);

INSERT INTO retention_policy (entity, keep_days)
VALUES
    ('run', 180),
    ('session', 30);
```

### Индексы реальных путей чтения и обслуживания

Уникальные ограничения token_hash, revision numbers и idempotency одновременно
создают B-tree индексы. Остальные индексы соответствуют запросам каталога,
ACL, drill compatibility, журнала S10, reaper и purge.

```sql
CREATE UNIQUE INDEX connection_acl_role_uq
    ON connection_acl (connection_id, role)
    WHERE role IS NOT NULL;

CREATE UNIQUE INDEX connection_acl_user_uq
    ON connection_acl (connection_id, user_id)
    WHERE user_id IS NOT NULL;

CREATE INDEX connection_acl_user_use_idx
    ON connection_acl (user_id, connection_id)
    WHERE user_id IS NOT NULL AND can_use;

CREATE INDEX connection_acl_role_use_idx
    ON connection_acl (role, connection_id)
    WHERE role IS NOT NULL AND can_use;

CREATE INDEX session_user_active_idx
    ON session (user_id, expires_at, idle_expires_at)
    WHERE revoked_at IS NULL;

CREATE INDEX session_retention_idx
    ON session ((LEAST(expires_at, idle_expires_at)));

CREATE INDEX report_catalog_published_folder_idx
    ON report (folder, lower(title), id)
    WHERE published_revision_id IS NOT NULL;

CREATE INDEX report_catalog_draft_folder_idx
    ON report (folder, lower(title), id)
    WHERE published_revision_id IS NULL;

CREATE INDEX report_catalog_search_idx
    ON report USING gin (
        to_tsvector(
            'simple'::regconfig,
            title || ' ' || description
        )
    );

CREATE UNIQUE INDEX report_acl_role_uq
    ON report_acl (report_id, role)
    WHERE role IS NOT NULL;

CREATE UNIQUE INDEX report_acl_user_uq
    ON report_acl (report_id, user_id)
    WHERE user_id IS NOT NULL;

CREATE INDEX report_acl_user_catalog_idx
    ON report_acl (user_id, report_id)
    WHERE user_id IS NOT NULL AND can_view;

CREATE INDEX report_acl_role_catalog_idx
    ON report_acl (role, report_id)
    WHERE role IS NOT NULL AND can_view;

CREATE INDEX report_revision_report_sealed_idx
    ON report_revision (report_id, sealed_at DESC);

CREATE INDEX revision_link_target_contract_idx
    ON revision_link (
        target_report_id,
        target_param_contract_hash,
        revision_id
    );

CREATE INDEX publication_event_report_at_idx
    ON publication_event (report_id, at DESC);

CREATE INDEX run_started_idx
    ON run (started_at DESC);

CREATE INDEX run_user_started_idx
    ON run (user_id, started_at DESC);

CREATE INDEX run_revision_started_idx
    ON run (revision_id, started_at DESC)
    WHERE revision_id IS NOT NULL;

CREATE INDEX run_connection_started_idx
    ON run (connection_id, started_at DESC)
    WHERE connection_id IS NOT NULL;

CREATE INDEX run_status_started_idx
    ON run (status, started_at DESC);

CREATE INDEX run_error_started_idx
    ON run (error_class, started_at DESC)
    WHERE error_class IS NOT NULL;

CREATE INDEX run_completeness_started_idx
    ON run (completeness, started_at DESC)
    WHERE completeness IS NOT NULL;

CREATE INDEX run_reaper_idx
    ON run (deadline_at)
    WHERE status = 'running';

CREATE INDEX run_retention_idx
    ON run (finished_at)
    WHERE status <> 'running';
```

### Immutability и переходы run

```sql
CREATE FUNCTION forbid_immutable_change()
RETURNS trigger
LANGUAGE plpgsql
AS $immutable$
BEGIN
    RAISE EXCEPTION
        'immutable relation % rejects %',
        TG_TABLE_NAME,
        TG_OP
        USING ERRCODE = '55000';
END;
$immutable$;

CREATE TRIGGER report_revision_immutable_trg
BEFORE UPDATE OR DELETE ON report_revision
FOR EACH ROW EXECUTE FUNCTION forbid_immutable_change();

CREATE TRIGGER revision_parameter_immutable_trg
BEFORE UPDATE OR DELETE ON revision_parameter
FOR EACH ROW EXECUTE FUNCTION forbid_immutable_change();

CREATE TRIGGER revision_column_immutable_trg
BEFORE UPDATE OR DELETE ON revision_column
FOR EACH ROW EXECUTE FUNCTION forbid_immutable_change();

CREATE TRIGGER revision_link_immutable_trg
BEFORE UPDATE OR DELETE ON revision_link
FOR EACH ROW EXECUTE FUNCTION forbid_immutable_change();

CREATE TRIGGER publication_event_append_only_trg
BEFORE UPDATE OR DELETE ON publication_event
FOR EACH ROW EXECUTE FUNCTION forbid_immutable_change();

CREATE FUNCTION enforce_run_state_transition()
RETURNS trigger
LANGUAGE plpgsql
AS $run_state$
BEGIN
    IF OLD.status <> 'running' THEN
        RAISE EXCEPTION
            'terminal run % cannot be modified after status %',
            OLD.trace_id,
            OLD.status
            USING ERRCODE = '55000';
    END IF;
    RETURN NEW;
END;
$run_state$;

CREATE TRIGGER run_state_transition_trg
BEFORE UPDATE ON run
FOR EACH ROW EXECUTE FUNCTION enforce_run_state_transition();
```

## Канонизация и хэши seal

При каждом сохранении draft приложение приводит входной sql_text к Unicode
NFC и LF, не обрезая пробелы, и сохраняет именно эту строку. Seal проверяет,
что сохранённая строка уже канонична, получает bind_sql токенизатором из неё
же и считает sql_hash как lowercase SHA-256 от её UTF-8 байтов. Поэтому hash
однозначно проверяется повторным чтением sql_text, а revision не может хранить
raw SQL, не соответствующий hash.

Для двух JSON-контрактов действует один алгоритм:

1. Строки приводятся к Unicode NFC; lone surrogates, NaN и Infinity запрещены.
2. Параметры сортируются по байтам UTF-8 уникального, нормализованного по NFC
   `name`; `position` и порядок строк draft в param contract не входят.
   Колонки schema contract сортируются по уникальному `position`, потому что
   порядок результата семантически значим.
3. Корень param contract — объект с ключом parameters. Каждый элемент имеет
   ровно ключи name, pg_type, required.
4. Корень schema contract — объект с ключом columns. Каждый элемент имеет
   ровно ключи name, pg_type.
5. После NFC объект сериализуется строго по RFC 8785 (JCS): ключи каждого
   объекта сортируются по JCS, пробелы и BOM отсутствуют, результат кодируется
   UTF-8. Unicode и `/` не экранируются (`ensure_ascii=false`); экранируются
   только кавычка, обратная косая черта и управляющие символы, как требует
   JCS. Чисел в этих двух формах нет.
6. param_contract_hash и schema_fingerprint — lowercase SHA-256 hex от
   полученных байтов.

Общий контрольный schema hash-vector после NFC:

- каноничный UTF-8 текст: `{"columns":[{"name":"café","pg_type":"text"}]}`;
- байты hex: `7b22636f6c756d6e73223a5b7b226e616d65223a22636166c3a9222c2270675f74797065223a2274657874227d5d7d`;
- SHA-256: `54918b6cace34c26268c7fdc784c5a9e17a99ad341d62c68a40910b1dcdbee98`.

allowed_values, default_value, ui_type и presentation metadata намеренно не
входят в param_contract_hash: drill передаёт значение по имени и PostgreSQL
типу, а required определяет допустимость отсутствия. Изменение любого из этих
трёх полей блокирует несовместимую публикацию цели; перестановка параметров в
UI hash не меняет.

sort_contract — JSON-массив в порядке ORDER BY. Элемент содержит column,
direction (asc/desc), nulls (first/last) и tie_breaker (boolean). Каждая
column существует в draft_column, sortable=true для пользовательской
сортировки, а каждый tie_breaker указывает на draft_column.is_key=true.
Последовательность tie-breaker должна давать полный порядок. Проверка
уникальности key-columns на preview-выборке остаётся предупреждением согласно
ARCHITECTURE §4.3, а не ложной DB-гарантией.

## Транзакционные алгоритмы

Все проверки прав происходят до DML, но не заменяют DB constraints. При
операциях над несколькими report блокировки берутся по возрастанию report.id.
Ни один endpoint не выдаёт клиенту прямое право записи в эти таблицы.

### Сохранение draft с optimistic lock

1. После can_edit и connection_acl.can_use привести входной sql_text к NFC и
   LF без trim; ниже $3 всегда означает эту каноничную строку. Начать
   транзакцию.
2. Первым оператором зарезервировать ожидаемую версию. Ноль возвращённых строк
   означает HTTP 409; никакие дети ещё не изменены.
3. В той же транзакции заменить нужные draft_parameter, draft_column и
   draft_link. Изменение SQL/параметров/колонок обнуляет last_preview_at и
   schema_fingerprint; presentation-only изменение этого не делает.
4. Проверить ссылки и JSON-формы. Trigger и каждое значение `draft_link.mapping`
   обязаны называть существующую `draft_column` того же draft с
   `visible=true` и `sensitivity=none`; trigger также требует `is_link_trigger=true`;
   иначе вернуть 400 `invalid_request`, не меняя draft. Затем commit.

```sql-example
BEGIN;

UPDATE report_draft
SET
    version = version + 1,
    sql_text = $3,
    visualization = $4,
    chart_config = $5,
    sort_contract = $6,
    budget = $7,
    export_budget = $8,
    export_allowed = $9,
    updated_by = $10,
    updated_at = clock_timestamp(),
    last_preview_at = NULL,
    schema_fingerprint = NULL
WHERE report_id = $1
  AND version = $2
RETURNING version;

-- API прекращает транзакцию и возвращает 409, если RETURNING дал 0 строк.
COMMIT;
```

### Seal

Признак успешного preview — `last_preview_at` и `schema_fingerprint`,
записанные вместе с captured columns и terminal `run.status=succeeded` одной
assist-транзакцией по EXEC_PIPELINE §1.2. Захват увеличивает draft version;
seal получает эту новую version после GET draft. Descriptor сам по себе,
failed/cancelled run и проигранный terminal CAS не создают этот признак.

1. Начать транзакцию и заблокировать report FOR UPDATE.
2. До проверки текущего draft по (report_id, seal_idempotency_key) найти
   прежний результат. Если он есть, сравнить source_draft_version только с
   ожидаемой version запроса. При совпадении вернуть тот же report_revision.id
   независимо от текущей version draft; другая version запроса — 409
   idempotency conflict.
3. Только при отсутствии ключа заблокировать report_draft FOR UPDATE и
   потребовать совпадения его version с ожидаемой version запроса; 0 строк —
   409 optimistic lock conflict.
4. Требовать успешный preview после последнего SQL/schema-изменения,
   непустые уникальные aliases, sensitivity параметров none, валидные links и
   полный sort contract с tie-breaker из is_key. Повторно проверить, что каждая
   source column из `draft_link.mapping` и trigger существуют в том же draft,
   имеют `visible=true` и `sensitivity=none`, а trigger — `is_link_trigger=true`;
   иначе вернуть 400 `invalid_request` до INSERT revision.
5. Убедиться, что d.sql_text уже равен своей NFC+LF-нормализации. Из этой
   строки получить bind_sql и ordered_names токенизатором, потребовать точное
   case-sensitive равенство множества ordered_names и имён draft_parameter,
   затем рекурсивно проверить AST и вычислить sql_hash. Placeholder без
   metadata и metadata без placeholder дают разные sql_rejected message keys;
   seal INSERT не выполняется. Из каноничных параметров и колонок вычислить
   остальные два хэша по предыдущему разделу. В SQL ниже $3 — sql_hash от
   d.sql_text, $4 — bind_sql, полученный из того же d.sql_text.
6. Вставить report_revision с revision_no = max + 1. Уникальные ограничения
   превращают ошибку реализации гонки в отказ, а не в две ревизии.
7. Скопировать все три набора детей INSERT ... SELECT, включая is_key и
   target_param_contract_hash. После сверки количества строк commit.
8. Любой сбой откатывает весь aggregate. Последующие UPDATE/DELETE родителя
   или детей отклоняются trigger-ами; новые дети доступны только внутренней
   операции seal и не имеют отдельного API.

```sql-example
BEGIN;

SELECT id
FROM report
WHERE id = $1
FOR UPDATE;

SELECT
    r.id,
    r.source_draft_version,
    r.source_draft_version = $8 AS same_seal_request
FROM report_revision AS r
WHERE r.report_id = $1
  AND r.seal_idempotency_key = $2;

-- Найденная строка с same_seal_request=true — replay прежнего outcome.
-- Replay не зависит от текущей version draft. false означает 409;
-- при найденной строке следующие запросы не выполняются.

-- Выполняется только если idempotency lookup не вернул строку.
SELECT report_id, version, last_preview_at, schema_fingerprint
FROM report_draft
WHERE report_id = $1
  AND version = $8
FOR UPDATE;

-- 0 строк означает 409 optimistic lock conflict; новый seal не выполняется.

INSERT INTO report_revision (
    report_id,
    revision_no,
    seal_idempotency_key,
    source_draft_version,
    sql_text,
    sql_hash,
    bind_sql,
    visualization,
    chart_config,
    sort_contract,
    budget,
    export_budget,
    export_allowed,
    param_contract_hash,
    schema_fingerprint,
    sealed_by,
    note
)
SELECT
    d.report_id,
    COALESCE(
        (
            SELECT max(r.revision_no)
            FROM report_revision AS r
            WHERE r.report_id = d.report_id
        ),
        0
    ) + 1,
    $2,
    d.version,
    d.sql_text,
    $3,
    $4,
    d.visualization,
    d.chart_config,
    d.sort_contract,
    d.budget,
    d.export_budget,
    d.export_allowed,
    $5,
    d.schema_fingerprint,
    $6,
    $7
FROM report_draft AS d
WHERE d.report_id = $1
  AND d.version = $8
RETURNING id;

-- Полученный id передаётся как $9 трём INSERT ... SELECT.
INSERT INTO revision_parameter (
    revision_id,
    name,
    pg_type,
    ui_type,
    required,
    default_value,
    allowed_values,
    sensitivity,
    position
)
SELECT
    $9,
    name,
    pg_type,
    ui_type,
    required,
    default_value,
    allowed_values,
    sensitivity,
    position
FROM draft_parameter
WHERE draft_id = $1
ORDER BY position;

COMMIT;
```

revision_column и revision_link копируются тем же INSERT ... SELECT без
пересборки JSON. Фактическая реализация S4b обязана сравнить число исходных и
вставленных строк каждого набора.

### Publish и retire

Scope идемпотентности — (report_id, action, idempotency_key). Один publish
может записать retire прежней ревизии и publish новой с одним ключом: action
разделяет эти две записи. Повтор того же action/key возвращает сохранённый
revision_id и не создаёт событие.

Publish:

0. Начать транзакцию; проверить активного actor, эффективный
   report_acl.can_publish для report и connection_acl.can_use для его
   connection. Ноль строк означает 403 до любого DML.
1. Проверить, что новая immutable-ревизия принадлежит report; её сохранённый
   param_contract_hash является единственным источником нового контракта.
2. Собрать единый набор id: публикуемый report, target reports всех исходящих
   revision_link новой ревизии и все опубликованные source reports, чьи
   текущие revision_link ведут в публикуемый report. Заблокировать весь набор
   `FOR UPDATE` по возрастанию report.id. После lock повторно собрать набор;
   если он изменился, сделать rollback и повторить транзакцию, не добирая
   новые locks с нарушением порядка. Поэтому конкурентный publish либо попал
   в общий lock-набор, либо проверит уже зафиксированный контракт после него.
3. Найти publication_event с action=publish и тем же ключом. При наличии
   вернуть его outcome. Ключ с другим revision_id — 409 idempotency conflict.
4. Для каждого исходящего revision_link новой source-ревизии потребовать
   опубликованную target-ревизию и точное совпадение её param_contract_hash с
   сохранённым target_param_contract_hash. Иначе вернуть 409 со списком target
   report/trigger; ничего не менять.
5. Для каждого опубликованного source, ведущего в этот report, потребовать
   совпадение сохранённого target_param_contract_hash с param_contract_hash
   новой target-ревизии. Иначе вернуть 409 со списком source report/trigger.
6. Для прежнего published_revision_id добавить retire-event, обновить указатель
   report и добавить publish-event. Commit.

```sql-example
BEGIN;

SELECT r.id
FROM report AS r
JOIN app_user AS actor
  ON actor.id = $3
 AND actor.is_active
WHERE r.id = $1
  AND EXISTS (
      SELECT 1
      FROM report_acl AS acl
      WHERE acl.report_id = r.id
        AND acl.can_publish
        AND (acl.user_id = actor.id OR acl.role = actor.role)
  )
  AND EXISTS (
      SELECT 1
      FROM connection_acl AS acl
      WHERE acl.connection_id = r.connection_id
        AND acl.can_use
        AND (acl.user_id = actor.id OR acl.role = actor.role)
  );

-- Ноль строк означает 403; следующие операторы не выполняются.
SELECT id, param_contract_hash
FROM report_revision
WHERE id = $4
  AND report_id = $1;

-- Ноль строк означает 409: revision не принадлежит report.
WITH involved_report AS MATERIALIZED (
    SELECT $1::bigint AS id
    UNION
    SELECT link.target_report_id
    FROM revision_link AS link
    WHERE link.revision_id = $4
    UNION
    SELECT source.id
    FROM report AS source
    JOIN revision_link AS link
      ON link.revision_id = source.published_revision_id
    WHERE link.target_report_id = $1
)
SELECT r.id, r.published_revision_id
FROM involved_report AS involved
JOIN report AS r
  ON r.id = involved.id
ORDER BY r.id
FOR UPDATE OF r;

-- Приложение повторяет тот же involved_report SELECT после lock и сравнивает
-- точный упорядоченный список id. Отличие означает ROLLBACK и bounded retry.

SELECT revision_id
FROM publication_event
WHERE report_id = $1
  AND action = 'publish'
  AND idempotency_key = $2;

SELECT
    target.id AS target_report_id,
    target.slug AS target_slug,
    link.trigger_column,
    link.target_param_contract_hash AS sealed_target_hash,
    target_revision.param_contract_hash AS published_target_hash
FROM revision_link AS link
JOIN report AS target
  ON target.id = link.target_report_id
LEFT JOIN report_revision AS target_revision
  ON target_revision.id = target.published_revision_id
 AND target_revision.report_id = target.id
WHERE link.revision_id = $4
  AND target_revision.param_contract_hash
      IS DISTINCT FROM link.target_param_contract_hash
ORDER BY target.id, link.trigger_column;

SELECT
    source.id AS source_report_id,
    source.slug AS source_slug,
    link.trigger_column
FROM report AS source
JOIN report_revision AS source_revision
  ON source_revision.id = source.published_revision_id
JOIN revision_link AS link
  ON link.revision_id = source_revision.id
JOIN report_revision AS candidate
  ON candidate.id = $4
 AND candidate.report_id = $1
WHERE link.target_report_id = $1
  AND link.target_param_contract_hash
      IS DISTINCT FROM candidate.param_contract_hash
ORDER BY source.id, link.trigger_column;

INSERT INTO publication_event (
    report_id,
    revision_id,
    action,
    actor_id,
    idempotency_key,
    note
)
SELECT
    id,
    published_revision_id,
    'retire',
    $3,
    $2,
    'replaced by publish'
FROM report
WHERE id = $1
  AND published_revision_id IS NOT NULL;

UPDATE report
SET published_revision_id = $4
WHERE id = $1;

INSERT INTO publication_event (
    report_id,
    revision_id,
    action,
    actor_id,
    idempotency_key,
    note
)
VALUES ($1, $4, 'publish', $3, $2, $5);

COMMIT;
```

Retire использует тот же lock/replay-порядок, требует текущую published
ревизию, добавляет action=retire, затем ставит published_revision_id=NULL.
Retire уже пустого report с новым ключом — 409; повтор прежнего ключа возвращает
прежний event.
Опубликованный source со ссылкой на снятый target остаётся опубликованным;
drill по такой ссылке отклоняется проверкой current published target.

### Rollback как новый draft

Rollback не меняет старую ревизию. Транзакция блокирует report и draft,
выполняет optimistic UPDATE с base_revision_id равным выбранной старой
ревизии и увеличивает version. Затем она удаляет draft_link до draft_column,
полностью заменяет параметры и колонки из revision_* и только после колонок
вставляет links. До commit приложение попарно сверяет количества исходных и
вставленных детей; любое несовпадение означает rollback всей транзакции.
published_revision_id остаётся прежним до нового seal/publish.

```sql-example
BEGIN;

SELECT id
FROM report
WHERE id = $1
FOR UPDATE;

UPDATE report_draft AS d
SET
    version = d.version + 1,
    sql_text = r.sql_text,
    visualization = r.visualization,
    chart_config = r.chart_config,
    sort_contract = r.sort_contract,
    budget = r.budget,
    export_budget = r.export_budget,
    export_allowed = r.export_allowed,
    base_revision_id = r.id,
    updated_by = $3,
    updated_at = clock_timestamp(),
    last_preview_at = NULL,
    schema_fingerprint = NULL
FROM report_revision AS r
WHERE d.report_id = $1
  AND d.version = $2
  AND r.id = $4
  AND r.report_id = d.report_id
RETURNING d.version;

-- Ноль строк означает 409; следующие операторы не выполняются.
DELETE FROM draft_link
WHERE draft_id = $1;

DELETE FROM draft_parameter
WHERE draft_id = $1;

DELETE FROM draft_column
WHERE draft_id = $1;

INSERT INTO draft_parameter (
    draft_id,
    name,
    pg_type,
    ui_type,
    required,
    default_value,
    allowed_values,
    sensitivity,
    position
)
SELECT
    $1,
    name,
    pg_type,
    ui_type,
    required,
    default_value,
    allowed_values,
    sensitivity,
    position
FROM revision_parameter
WHERE revision_id = $4
ORDER BY position;

INSERT INTO draft_column (
    draft_id,
    name,
    pg_type,
    label,
    format,
    visible,
    sortable,
    is_key,
    is_link_trigger,
    sensitivity,
    position
)
SELECT
    $1,
    name,
    pg_type,
    label,
    format,
    visible,
    sortable,
    is_key,
    is_link_trigger,
    sensitivity,
    position
FROM revision_column
WHERE revision_id = $4
ORDER BY position;

INSERT INTO draft_link (
    draft_id,
    trigger_column,
    target_report_id,
    target_param_contract_hash,
    mapping,
    label,
    mode
)
SELECT
    $1,
    trigger_column,
    target_report_id,
    target_param_contract_hash,
    mapping,
    label,
    mode
FROM revision_link
WHERE revision_id = $4
ORDER BY id;

SELECT
    (SELECT count(*) FROM revision_parameter WHERE revision_id = $4)
        AS revision_parameter_count,
    (SELECT count(*) FROM draft_parameter WHERE draft_id = $1)
        AS draft_parameter_count,
    (SELECT count(*) FROM revision_column WHERE revision_id = $4)
        AS revision_column_count,
    (SELECT count(*) FROM draft_column WHERE draft_id = $1)
        AS draft_column_count,
    (SELECT count(*) FROM revision_link WHERE revision_id = $4)
        AS revision_link_count,
    (SELECT count(*) FROM draft_link WHERE draft_id = $1)
        AS draft_link_count;

-- Приложение отправляет ROLLBACK, если хотя бы одна пара count различается.
-- COMMIT отправляется только после совпадения всех трёх пар.
COMMIT;
```

## Run state machine

| Было | Стало | Кто |
|---|---|---|
| отсутствует | running | executor до подключения к target |
| running | succeeded | нормальное завершение; completeness обязателен |
| running | failed | ошибка; error_class обязателен |
| running | cancelled | HTTP disconnect/shutdown; error_class=cancelled |
| running | aborted | reaper после deadline+grace |
| любое terminal | любое | запрещено |

Очередь входит в общий deadline; отдельного queued status в v1 нет. Обычное
завершение и cancellation выполняют один условный UPDATE. Ноль строк означает,
что terminal outcome уже выиграл и перезаписывать его нельзя.

```sql-example
UPDATE run
SET
    status = $2,
    completeness = $3,
    finished_at = clock_timestamp(),
    row_count = $4,
    byte_count = $5,
    duration_ms = $6,
    error_class = $7,
    schema_fingerprint_seen = $8
WHERE trace_id = $1
  AND status = 'running'
RETURNING trace_id, status, completeness;
```

Reaper использует тот же compare-and-set. Приложение один раз фиксирует время
операции, вычитает grace из EXEC_PIPELINE и передаёт полученный стабильный
`timestamptz` cutoff как $1; параметр не конкатенируется в SQL. Прямое
сравнение deadline_at с cutoff образует range Index Cond по run_reaper_idx.

```sql-example
UPDATE run
SET
    status = 'aborted',
    completeness = NULL,
    finished_at = statement_timestamp(),
    duration_ms = (
        extract(epoch FROM statement_timestamp() - started_at) * 1000
    )::bigint,
    error_class = 'deadline_reaper'
WHERE status = 'running'
  AND deadline_at < $1::timestamptz
RETURNING trace_id;
```

Fail-closed порядок строгий: backend сначала получает assist connection,
проверяет guard и вставляет run=running; только после успешного commit берёт
target connection. Если assist недоступен или INSERT не зафиксирован, target
не вызывается, клиент получает 503, а не неаудируемый результат.

## Секреты и ротация

Выбран AES-256-GCM: он стандартен, имеет аппаратное ускорение на обеих
целевых машинах и даёт authenticated encryption. XChaCha20-Poly1305 не нужен
при гарантированном криптографически случайном 96-bit nonce и усложнил бы
выбор библиотеки S2c.

Envelope local_aead и extension.auth_ref содержит ровно:

| Поле | Формат |
|---|---|
| key_version | Положительное целое, версия 256-bit master key |
| nonce | 12 случайных байт, unpadded base64url; уникален для key_version |
| ciphertext | unpadded base64url шифротекста UTF-8 JSON |
| tag | 16 байт GCM tag, unpadded base64url |

AAD — UTF-8 строка sqlplus:v1:<table>:<row_id>:<column>. Для новой connection
или extension приложение в транзакции заранее получает следующее identity
значение, формирует AAD, шифрует и вставляет строку с OVERRIDING SYSTEM VALUE.
Пропуски sequence допустимы. Plaintext connection — JSON с password и только
провайдер-специфичными полями; extension — JSON auth-конфигурации. Provider
env вместо ciphertext хранит ровно имя переменной в объекте env_var. С
S12-TARGET-06 это только `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+`, не длиннее 128
символов: другое имя отвергают API и триггер connection_env_var_trg при
записи secret_provider или secret_payload. Строку, сохранённую раньше с другим
именем, триггер не трогает, пока её secret не переписывают; API её переменную
не читает (`SecretsUnavailable`).

AES-256-GCM key не равен master key: K_env = HKDF-SHA256(master, info
"sqlplus:v1:secret-envelope"), 32 bytes (решение D10). Master —
SQLPLUS_SECRET_KEY, его версия — SQLPLUS_SECRET_KEY_VERSION (по умолчанию 1);
key_version envelope равен этой версии. Reset-token key выводится из того же
master с другим info, поэтому смена master инвалидирует и выданные reset links.
MAC ссылки связывает и `app_user.reset_epoch`: деактивация пользователя и
`sqlplus sessions revoke-all` увеличивают его, поэтому ссылка, выданная до
них, не оживает после реактивации (S12-AUTH-02).

secret_payload и auth_ref write-only на уровне API DTO, structured logging и
экспорта; ни masked ciphertext, ни env_var не возвращаются. Доступ DBA к
assist не считается API-доступом, а backup без keyring не расшифровывается.

Ротация:

1. Загрузить старую и новую версии ключа; начать транзакцию.
2. SELECT local_aead connection и непустые extension.auth_ref FOR UPDATE в
   порядке table/id.
3. Проверить старый tag/AAD, расшифровать, создать новый nonce, зашифровать
   новой версией и UPDATE весь envelope.
4. Commit, выполнить контрольное расшифрование выбранных строк новым ключом.
5. Только после успешного backup новой keyring-версии вывести старый ключ из
   эксплуатации. При любом сбое rollback оставляет все строки на старой
   версии.

## Retention

run хранится 180 дней согласно ARCHITECTURE §10. session хранится 30 дней после
effective expiry — наиболее раннего из expires_at и idle_expires_at. revoke
немедленно запрещает аутентификацию, но не приближает retention cutoff. Политика
удаляет только terminal run и истёкшие session, пакетами с SKIP LOCKED.
Revisions, publication_event и git_export retention-процедура не удаляет.
Пакеты выполняют admin purge по запросу и `sqlplus maintenance purge` по
таймеру развёртывания (`API.md` «Maintenance CLI»).

Перед каждой purge-транзакцией приложение читает keep_days нужной entity,
один раз вычисляет стабильный `timestamptz` cutoff и передаёт его как $2; $1 —
размер пакета. Поэтому predicates ниже совпадают с range-частью
run_retention_idx и session_retention_idx, а VOLATILE clock_timestamp() в них
не участвует.

```sql-example
WITH doomed AS (
    SELECT r.trace_id
    FROM run AS r
    WHERE r.status <> 'running'
      AND r.finished_at < $2::timestamptz
    ORDER BY r.finished_at
    LIMIT $1
    FOR UPDATE OF r SKIP LOCKED
)
DELETE FROM run AS r
USING doomed
WHERE r.trace_id = doomed.trace_id;
```

```sql-example
WITH doomed AS (
    SELECT s.id
    FROM session AS s
    WHERE LEAST(s.expires_at, s.idle_expires_at) < $2::timestamptz
    ORDER BY LEAST(s.expires_at, s.idle_expires_at)
    LIMIT $1
    FOR UPDATE OF s SKIP LOCKED
)
DELETE FROM session AS s
USING doomed
WHERE s.id = doomed.id;
```

Проверка плана для reaper и обоих purge сначала задаёт
`enable_seqscan = off`, подставляет literal `timestamptz` cutoff и выполняет
`EXPLAIN (COSTS OFF)` над SELECT-частью каждого запроса. Принимаются только
планы с run_reaper_idx / run_retention_idx / session_retention_idx и range
`Index Cond` по deadline_at, finished_at либо индексному LEAST-выражению;
наличие одного status Filter без range Index Cond считается ошибкой.

## Матрица инвариантов

| Инвариант | Где enforced | Негативная проверка |
|---|---|---|
| app_user.role только admin/author/viewer; login уникален без учёта регистра | CHECK + unique lower(login) | S2b: неизвестная роль и дубликат регистра отклонены |
| Пять ошибок блокируют на 15 минут; password/role change отзывает sessions | application transaction; поля failed_attempts/locked_until/revoked_at | S2b: шестая попытка не проверяет password и даёт тот же 401 (S12-AUTH-01; до S12 — 423), смена пароля инвалидирует другие session |
| Reset link, выданная до деактивации или `sessions revoke-all`, не оживает; reset_epoch не отрицателен | reset_epoch в MAC + CHECK; application transaction | sql-test ниже; S12-AUTH-02: реактивация не возвращает ссылку, revoke-all гасит все |
| В базе только 32-byte token_hash/csrf_hash, idle и absolute expiry согласованы | CHECK/UNIQUE; application guard | S2b: fixation, чужой CSRF, expired/revoked cookie |
| connection secret имеет ровно AEAD envelope либо env_var и write-only | CHECK + API/logging policy | S2c: malformed envelope; grep ответов и логов |
| connection grants и max_concurrency хранятся на самой зоне данных | CHECK + application grant audit/semaphore | S2c: northwind_ro audit; S13: очередь |
| connection_acl principal — ровно role или user_id; can_use нужен preview и publish | CHECK + partial UNIQUE + application guard | sql-test ниже; S2c: preview без can_use → 403; S4b: publish без can_use → 403 |
| report.slug глобально уникален без учёта регистра | unique lower(slug) | S4a: дубликат регистра получает conflict |
| Viewer видит только report с published_revision_id и can_view | application catalog/run guard + same-report FK | S4b/S5b: draft скрыт |
| can_edit, can_publish, can_export, can_view_pii независимы | отдельные NOT NULL booleans; application guard | S4b/S9 по матрице ACCEPTANCE §5 |
| report_acl principal — ровно role или user_id | CHECK + partial UNIQUE | sql-test ниже |
| На report ровно один mutable report_draft | report_draft PK=report_id | S4a: второй workspace невозможен |
| Draft save не теряет параллельную запись | UPDATE WHERE version=$n | S4a: два PUT дают 200/409 |
| Parameter sensitivity в v1 только none | CHECK в draft/revision | sql-test ниже |
| PII/secret колонка не бывает link trigger или source в link mapping | CHECK для trigger + application draft/seal validation | S4a/S8: чувствительный trigger и mapping source отклонены |
| Seal требует preview, aliases, total sort и валидные mapping | DB shapes/UNIQUE + application seal validation | S4a/S4b/S7a/S8: no preview, duplicate alias, sensitive mapping, no tie-breaker |
| sql_hash, param_contract_hash, schema_fingerprint воспроизводимы | CHECK формата + канонизация application | S4b: повторный расчёт и export/import |
| report_revision и все revision_* не UPDATE/DELETE | trigger на каждой таблице | sql-test ниже; S2a migration test |
| Seal идемпотентен на report/key | UNIQUE + replay algorithm | S4b: повтор key возвращает тот же revision |
| published/base revision принадлежат тому же report | составные FK | S4b: чужая revision отклонена |
| publication_event append-only и action/key идемпотентен | trigger + CHECK + UNIQUE | sql-test ниже; S4b replay |
| Publish не создаёт stale drill: исходящие links совпадают с текущими target contracts, а входящие — с новым target contract | stored revision_link hash + единый ascending lock-набор + две compatibility-проверки | S8: 409 со списком source/target links |
| run kind ссылается на правильный revision/draft | run_target CHECK + FK | S3b: неверные комбинации отклонены |
| completeness не NULL только у succeeded и обязателен ему | CHECK | sql-test ниже |
| Только running переходит в один terminal outcome | conditional UPDATE + transition trigger | sql-test ниже; S3b race |
| assist недоступен — target не вызывается | application fail-closed order | S3b: 503 без target connection |
| run journal фильтруется по S10 и reaper не делает scan | индексы user/revision/connection/status/error/completeness/deadline | S10 EXPLAIN fixture; S3b reaper |
| extension kind в v1 только nl; auth_ref write-only AEAD | CHECK + API/logging policy | S10/X1 negative response test |
| Purge не трогает running и immutable history | terminal predicate + policy + indexes | S14a: старые run/session удалены, revision/events сохранены |

## Отрицательные self-tests

Первая строка каждого блока задаёт `-- expect: <SQLSTATE-or-constraint>`, а
`-- reject:` отделяет единственный проверяемый оператор от fixture. Checker
сначала выполняет только fixture в отдельной транзакции и требует успеха.
Затем он повторяет fixture с проверяемым оператором и принимает только
psql exit 3. Checker читает только последний verbose `ERROR` record из stderr:
его поле `ERROR:` должно содержать точно ожидаемый SQLSTATE либо связанное поле
`CONSTRAINT NAME:` — точно ожидаемое имя constraint. Stdout, предыдущие
diagnostic records и совпадение в произвольном тексте сообщения игнорируются.
Соединение закрывается на ON_ERROR_STOP, поэтому обе fixture откатываются.

### Нельзя обновить report_revision

```sql-test
-- expect: 55000
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('immut_revision', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'immut_revision',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'immut_revision', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'immut_revision'
  AND u.login = 'immut_revision';

INSERT INTO report_revision (
    report_id,
    revision_no,
    seal_idempotency_key,
    source_draft_version,
    sql_text,
    sql_hash,
    bind_sql,
    visualization,
    sort_contract,
    budget,
    export_budget,
    export_allowed,
    param_contract_hash,
    schema_fingerprint,
    sealed_by
)
SELECT
    r.id,
    1,
    'seal-1',
    1,
    'SELECT 1 AS id',
    repeat('a', 64),
    'SELECT 1 AS id',
    'table',
    '[{"column":"id","direction":"asc","nulls":"last","tie_breaker":true}]',
    '{}'::jsonb,
    '{}'::jsonb,
    false,
    repeat('b', 64),
    repeat('c', 64),
    u.id
FROM report AS r
JOIN app_user AS u ON u.id = r.owner_id
WHERE r.slug = 'immut_revision';

-- reject:
UPDATE report_revision
SET note = 'forbidden'
WHERE seal_idempotency_key = 'seal-1';
```

### Нельзя удалить revision_parameter

```sql-test
-- expect: 55000
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('immut_parameter', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'immut_parameter',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'immut_parameter', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'immut_parameter'
  AND u.login = 'immut_parameter';

INSERT INTO report_revision (
    report_id,
    revision_no,
    seal_idempotency_key,
    source_draft_version,
    sql_text,
    sql_hash,
    bind_sql,
    visualization,
    sort_contract,
    budget,
    export_budget,
    export_allowed,
    param_contract_hash,
    schema_fingerprint,
    sealed_by
)
SELECT
    r.id,
    1,
    'seal-1',
    1,
    'SELECT 1 AS id',
    repeat('a', 64),
    'SELECT 1 AS id',
    'table',
    '[{"column":"id","direction":"asc","nulls":"last","tie_breaker":true}]',
    '{}'::jsonb,
    '{}'::jsonb,
    false,
    repeat('b', 64),
    repeat('c', 64),
    u.id
FROM report AS r
JOIN app_user AS u ON u.id = r.owner_id
WHERE r.slug = 'immut_parameter';

INSERT INTO revision_parameter (
    revision_id,
    name,
    pg_type,
    ui_type,
    required,
    sensitivity,
    position
)
SELECT id, 'month', 'date', 'date', true, 'none', 0
FROM report_revision
WHERE seal_idempotency_key = 'seal-1';

-- reject:
DELETE FROM revision_parameter
WHERE name = 'month';
```

### publication_event только append

```sql-test
-- expect: 55000
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('immut_event', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'immut_event',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'immut_event', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'immut_event'
  AND u.login = 'immut_event';

INSERT INTO report_revision (
    report_id,
    revision_no,
    seal_idempotency_key,
    source_draft_version,
    sql_text,
    sql_hash,
    bind_sql,
    visualization,
    sort_contract,
    budget,
    export_budget,
    export_allowed,
    param_contract_hash,
    schema_fingerprint,
    sealed_by
)
SELECT
    r.id,
    1,
    'seal-1',
    1,
    'SELECT 1 AS id',
    repeat('a', 64),
    'SELECT 1 AS id',
    'table',
    '[{"column":"id","direction":"asc","nulls":"last","tie_breaker":true}]',
    '{}'::jsonb,
    '{}'::jsonb,
    false,
    repeat('b', 64),
    repeat('c', 64),
    u.id
FROM report AS r
JOIN app_user AS u ON u.id = r.owner_id
WHERE r.slug = 'immut_event';

INSERT INTO publication_event (
    report_id,
    revision_id,
    action,
    actor_id,
    idempotency_key
)
SELECT r.report_id, r.id, 'publish', r.sealed_by, 'publish-1'
FROM report_revision AS r
WHERE r.seal_idempotency_key = 'seal-1';

-- reject:
UPDATE publication_event
SET note = 'forbidden'
WHERE idempotency_key = 'publish-1';
```

### report_acl principal не может быть одновременно role и user

```sql-test
-- expect: report_acl_principal_ck
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('acl_report', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'acl_report',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'acl_report', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'acl_report'
  AND u.login = 'acl_report';

-- reject:
INSERT INTO report_acl (report_id, role, user_id, can_view)
SELECT r.id, 'viewer', u.id, true
FROM report AS r
CROSS JOIN app_user AS u
WHERE r.slug = 'acl_report'
  AND u.login = 'acl_report';
```

### connection_acl principal не может быть одновременно role и user

```sql-test
-- expect: connection_acl_principal_ck
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('acl_connection', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'acl_connection',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

-- reject:
INSERT INTO connection_acl (connection_id, role, user_id, can_use)
SELECT c.id, 'author', u.id, true
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'acl_connection'
  AND u.login = 'acl_connection';
```

### Parameter sensitivity в v1 не бывает pii

```sql-test
-- expect: draft_parameter_sensitivity_ck
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('parameter_sensitivity', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'parameter_sensitivity',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'parameter_sensitivity', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'parameter_sensitivity'
  AND u.login = 'parameter_sensitivity';

INSERT INTO report_draft (report_id, updated_by)
SELECT r.id, r.owner_id
FROM report AS r
WHERE r.slug = 'parameter_sensitivity';

-- reject:
INSERT INTO draft_parameter (
    draft_id,
    name,
    pg_type,
    ui_type,
    required,
    sensitivity,
    position
)
SELECT id, 'unsafe', 'text', 'text', false, 'pii', 0
FROM report
WHERE slug = 'parameter_sensitivity';
```

### completeness запрещён у failed

```sql-test
-- expect: run_completeness_state_ck
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('run_shape', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO connection (
    name,
    host,
    dbname,
    username,
    secret_provider,
    secret_payload
)
VALUES (
    'run_shape',
    'localhost',
    'northwind',
    'northwind_ro',
    'env',
    '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}'::jsonb
);

INSERT INTO report (connection_id, slug, title, owner_id)
SELECT c.id, 'run_shape', 'Fixture', u.id
FROM connection AS c
CROSS JOIN app_user AS u
WHERE c.name = 'run_shape'
  AND u.login = 'run_shape';

INSERT INTO report_revision (
    report_id,
    revision_no,
    seal_idempotency_key,
    source_draft_version,
    sql_text,
    sql_hash,
    bind_sql,
    visualization,
    sort_contract,
    budget,
    export_budget,
    export_allowed,
    param_contract_hash,
    schema_fingerprint,
    sealed_by
)
SELECT
    r.id,
    1,
    'seal-1',
    1,
    'SELECT 1 AS id',
    repeat('a', 64),
    'SELECT 1 AS id',
    'table',
    '[{"column":"id","direction":"asc","nulls":"last","tie_breaker":true}]',
    '{}'::jsonb,
    '{}'::jsonb,
    false,
    repeat('b', 64),
    repeat('c', 64),
    u.id
FROM report AS r
JOIN app_user AS u ON u.id = r.owner_id
WHERE r.slug = 'run_shape';

-- reject:
INSERT INTO run (
    trace_id,
    user_id,
    revision_id,
    connection_id,
    kind,
    params_hash,
    budget,
    status,
    completeness,
    started_at,
    deadline_at,
    finished_at,
    error_class,
    sql_hash
)
SELECT
    '00000000-0000-0000-0000-000000000001',
    u.id,
    rr.id,
    r.connection_id,
    'view',
    repeat('d', 64),
    '{}'::jsonb,
    'failed',
    'complete',
    statement_timestamp() - interval '1 second',
    statement_timestamp() + interval '1 minute',
    statement_timestamp(),
    'driver',
    rr.sql_hash
FROM report_revision AS rr
JOIN report AS r ON r.id = rr.report_id
JOIN app_user AS u ON u.id = rr.sealed_by
WHERE r.slug = 'run_shape';
```

### Terminal run нельзя перезаписать

```sql-test
-- expect: 55000
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('run_terminal', 'Fixture', 'author', '$argon2id$fixture');

INSERT INTO run (
    trace_id,
    user_id,
    kind,
    params_hash,
    budget,
    status,
    completeness,
    started_at,
    deadline_at,
    finished_at,
    row_count,
    byte_count,
    error_class,
    sql_hash
)
SELECT
    '00000000-0000-0000-0000-000000000002',
    id,
    'ext',
    repeat('e', 64),
    '{}'::jsonb,
    'succeeded',
    'complete',
    statement_timestamp() - interval '1 second',
    statement_timestamp() + interval '1 minute',
    statement_timestamp(),
    1,
    2,
    NULL,
    NULL
FROM app_user
WHERE login = 'run_terminal';

-- reject:
UPDATE run
SET row_count = 999
WHERE trace_id = '00000000-0000-0000-0000-000000000002';
```

## Изменения относительно ARCHITECTURE §3

1. В draft_column и revision_column добавлен is_key. Без сохранённого набора
   key-columns невозможно проверить обязательный tie-breaker §4.3 или
   воспроизвести sealed sort contract; одного sortable недостаточно.
2. В report_revision добавлены seal_idempotency_key с UNIQUE в scope report и
   source_draft_version. ARCHITECTURE §6 требует idempotency на seal: durable
   key возвращает outcome после потерянного HTTP-ответа, а сохранённая version
   отличает replay того же запроса от повторного ключа с другой ожидаемой
   version (409), независимо от последующих изменений draft.
3. У ACL и link-таблиц есть технические identity id. Они не меняют предметный
   ключ: partial UNIQUE по principal и составные UNIQUE по link остаются
   бизнес-ограничениями; id нужен стабильным audit/API ссылкам.
4. run.draft_id ссылается на report_draft.report_id, потому что draft-workspace
   по §3.2 имеет именно этот единственный ключ. Для kind=ext оба target FK
   NULL; extension-вызов не обязан исполнять SQL. connection_id у ext допустим
   как NULL либо зона будущего сохранения draft.
5. Для reaper добавлен error_class=deadline_reaper. Status=aborted отличает
   владельца terminal transition, а класс нужен фильтру журнала S10.
6. retention_policy материализует оба значения из §10: run=180 дней и
   session=30 дней после effective expiry LEAST(expires_at, idle_expires_at).
   revoked_at завершает доступ, но намеренно не сокращает срок хранения.
7. Для optimistic race preview добавлен error_class=draft_conflict. Run уже
   создан до target descriptor, а terminal failed обязан иметь класс; этот
   outcome отличает HTTP 409 до streaming header от schema_drift цели.
8. В app_user добавлен reset_epoch (ревизия 0002, S12-AUTH-02). Reset MAC
   связывает пароль и его время смены, но не деактивацию: без поколения
   ссылка, выданная до деактивации, снова работала бы после реактивации, а
   `sessions revoke-all` не гасил бы ссылки, выпущенные через
   скомпрометированную admin session.
9. На connection добавлен триггер connection_env_var_trg (ревизия 0003,
   S12-TARGET-06): запись secret_provider или secret_payload с provider env
   принимает только имя `SQLPLUS_TARGET_PASSWORD_[A-Z0-9_]+` не длиннее 128
   символов. Триггер, а не
   CHECK: CHECK, даже NOT VALID, проверяет каждую новую версию строки, и
   строку со старым именем нельзя было бы переименовать или деактивировать
   без нового secret.

Новых таблиц относительно списка §3 нет. Остальные дополнительные id,
ограничения и индексы — физическая реализация перечисленных сущностей, а не
новая capability.

## Выводы проб S1b для модели

1. Корпус tokenizer/pglast подтвердил canonical allowlist типов и typed bind на
   Windows и iMac. Отдельный descriptor query сохраняет исходный `pg_type`, а
   bounded data projection его не меняет. Алгоритмы `schema_fingerprint` и
   `param_contract_hash` и их хранимые поля остаются без изменений; descriptor
   integration повторяется в S3a/S3b.
2. AG Grid spike подтвердил ordered browser sort state, reset и round-trip, но
   не SQL ordering. `is_key` и ordered `sort_contract` остаются обязательными;
   добавление key tie-breaker и false-reject control REF-3 проверяются в S3b,
   production URL codec — в S6a.
3. S1b3 не выявила причины менять `reaper_grace_ms=5000`: наблюдаемая отмена
   уложилась в `M-CANCEL`, а shutdown — в `M-SHUTDOWN`. Дополнительные timestamp
   поля не нужны; `started_at`, `deadline_at`, `finished_at` и единый
   compare-and-set terminal transition остаются контрактом S3b.
4. Streaming spike считал `row_count` и `byte_count` инкрементально в процессе
   и не потребовал промежуточной мутации `run`. Победитель записывает counters
   одним conditional terminal UPDATE; точные counts и гонка с reaper остаются
   обязательными integration tests S3b.

### R1: malformed connection secret env `{}`

```sql-test
-- expect: connection_secret_payload_ck
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('secret_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
UPDATE connection SET secret_provider = 'env', secret_payload = '{}'::jsonb WHERE name = 'secret_control';
```

### R1: malformed connection secret env `{"env_var":null}`

```sql-test
-- expect: connection_secret_payload_ck
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('secret_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
UPDATE connection SET secret_provider = 'env', secret_payload = '{"env_var":null}'::jsonb WHERE name = 'secret_control';
```

### R1: malformed connection secret local_aead `{"key_version":null,"nonce":"n","ciphertext":"c","tag":"t"}`

```sql-test
-- expect: connection_secret_payload_ck
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('secret_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
UPDATE connection SET secret_provider = 'local_aead', secret_payload = '{"key_version":null,"nonce":"n","ciphertext":"c","tag":"t"}'::jsonb WHERE name = 'secret_control';
```

### R1: malformed connection secret local_aead `{"key_version":"1","nonce":"n","ciphertext":"c","tag":"t"}`

```sql-test
-- expect: connection_secret_payload_ck
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('secret_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
UPDATE connection SET secret_provider = 'local_aead', secret_payload = '{"key_version":"1","nonce":"n","ciphertext":"c","tag":"t"}'::jsonb WHERE name = 'secret_control';
```

### R1: malformed extension key_version `null`

```sql-test
-- expect: extension_auth_ref_ck
INSERT INTO extension (kind, name, base_url, auth_ref)
VALUES ('nl', 'secret_control', 'https://example.invalid', '{"key_version":1,"nonce":"n","ciphertext":"c","tag":"t"}');
-- reject:
UPDATE extension SET auth_ref = '{"key_version":null,"nonce":"n","ciphertext":"c","tag":"t"}'::jsonb WHERE name = 'secret_control';
```

### R1: malformed extension key_version `"1"`

```sql-test
-- expect: extension_auth_ref_ck
INSERT INTO extension (kind, name, base_url, auth_ref)
VALUES ('nl', 'secret_control', 'https://example.invalid', '{"key_version":1,"nonce":"n","ciphertext":"c","tag":"t"}');
-- reject:
UPDATE extension SET auth_ref = '{"key_version":"1","nonce":"n","ciphertext":"c","tag":"t"}'::jsonb WHERE name = 'secret_control';
```

### S12-AUTH-02: reset_epoch не бывает отрицательным

```sql-test
-- expect: app_user_reset_epoch_ck
INSERT INTO app_user (login, display_name, role, password_hash)
VALUES ('reset_epoch_floor', 'Fixture', 'viewer', '$argon2id$fixture');
-- reject:
UPDATE app_user SET reset_epoch = -1 WHERE login = 'reset_epoch_floor';
```

### S12-TARGET-06: env secret не называет чужую переменную

```sql-test
-- expect: connection_env_var_trg
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('env_var_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('env_var_other', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_SECRET_KEY"}');
```

### S12-TARGET-06: имя из одного префикса не принимается

```sql-test
-- expect: connection_env_var_trg
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('env_var_control', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"SQLPLUS_TARGET_PASSWORD_DDL_CHECK"}');
-- reject:
UPDATE connection SET secret_payload = '{"env_var":"SQLPLUS_TARGET_PASSWORD_"}'::jsonb WHERE name = 'env_var_control';
```

### S12-TARGET-06: имя длиннее 128 символов не принимается

```sql-test
-- expect: connection_env_var_trg
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('env_var_longest', 'localhost', 'northwind', 'northwind_ro', 'env', jsonb_build_object('env_var', 'SQLPLUS_TARGET_PASSWORD_' || repeat('A', 104)));
-- reject:
UPDATE connection SET secret_payload = jsonb_build_object('env_var', 'SQLPLUS_TARGET_PASSWORD_' || repeat('A', 105)) WHERE name = 'env_var_longest';
```

### S12-TARGET-06: строку со старым именем можно переименовать, но не переписать её secret

```sql-test
-- expect: connection_env_var_trg
ALTER TABLE connection DISABLE TRIGGER connection_env_var_trg;
INSERT INTO connection (name, host, dbname, username, secret_provider, secret_payload)
VALUES ('env_var_legacy', 'localhost', 'northwind', 'northwind_ro', 'env', '{"env_var":"S2C1_TARGET_PASSWORD"}');
ALTER TABLE connection ENABLE TRIGGER connection_env_var_trg;
UPDATE connection SET name = 'env_var_legacy_renamed', is_active = false WHERE name = 'env_var_legacy';
-- reject:
UPDATE connection SET secret_payload = secret_payload WHERE name = 'env_var_legacy_renamed';
```
