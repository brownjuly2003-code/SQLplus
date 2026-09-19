"""Assist schema: static copy of docs/DATA_MODEL.md executable SQL.

Revision ID: 0001
Revises:
Create Date: 2026-09-18

This revision is immutable. It does not read DATA_MODEL.md at runtime.
"""

from __future__ import annotations

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _exec_sql(sql: str) -> None:
    """Run multi-statement DDL on the psycopg connection (simple query)."""
    bind = op.get_bind()
    dbapi = bind.connection.dbapi_connection
    inner = getattr(dbapi, "driver_connection", None)
    if inner is not None and hasattr(inner, "execute"):
        inner.execute(sql)
        return
    if dbapi is None or not hasattr(dbapi, "execute"):
        raise RuntimeError("psycopg connection is not available for DDL")
    dbapi.execute(sql)


UPGRADE_SQL = r"""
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
        CHECK (locked_until IS NULL OR locked_until >= created_at)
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
"""

DOWNGRADE_SQL = r"""
DROP TRIGGER IF EXISTS run_state_transition_trg ON run;
DROP TRIGGER IF EXISTS publication_event_append_only_trg ON publication_event;
DROP TRIGGER IF EXISTS revision_link_immutable_trg ON revision_link;
DROP TRIGGER IF EXISTS revision_column_immutable_trg ON revision_column;
DROP TRIGGER IF EXISTS revision_parameter_immutable_trg ON revision_parameter;
DROP TRIGGER IF EXISTS report_revision_immutable_trg ON report_revision;

ALTER TABLE IF EXISTS report_draft DROP CONSTRAINT IF EXISTS report_draft_base_revision_fk;
ALTER TABLE IF EXISTS report DROP CONSTRAINT IF EXISTS report_published_revision_fk;

DROP TABLE IF EXISTS git_export;
DROP TABLE IF EXISTS run;
DROP TABLE IF EXISTS report_acl;
DROP TABLE IF EXISTS publication_event;
DROP TABLE IF EXISTS revision_link;
DROP TABLE IF EXISTS revision_column;
DROP TABLE IF EXISTS revision_parameter;
DROP TABLE IF EXISTS draft_link;
DROP TABLE IF EXISTS draft_column;
DROP TABLE IF EXISTS draft_parameter;
DROP TABLE IF EXISTS report_draft;
DROP TABLE IF EXISTS report_revision;
DROP TABLE IF EXISTS report;
DROP TABLE IF EXISTS connection_acl;
DROP TABLE IF EXISTS session;
DROP TABLE IF EXISTS connection;
DROP TABLE IF EXISTS extension;
DROP TABLE IF EXISTS retention_policy;
DROP TABLE IF EXISTS app_user;

DROP FUNCTION IF EXISTS enforce_run_state_transition();
DROP FUNCTION IF EXISTS forbid_immutable_change();
"""


def upgrade() -> None:
    _exec_sql(UPGRADE_SQL)


def downgrade() -> None:
    _exec_sql(DOWNGRADE_SQL)
