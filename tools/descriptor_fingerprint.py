"""Print the fixed target descriptor/fingerprint through libpq environment settings."""

from __future__ import annotations

import json

import psycopg
from sqlplus.execution.target import describe_query
from sqlplus.sqlcheck import validate_sql

TYPE_MATRIX_SQL = """
SELECT
    true::boolean AS boolean,
    decode('01', 'hex') AS bytea,
    1::bigint AS bigint,
    1::smallint AS smallint,
    1::integer AS integer,
    'text'::text AS text,
    '{"a":1}'::json AS json,
    1::real AS real,
    1::double precision AS double_precision,
    'v'::varchar(3) AS varchar,
    DATE '2026-01-01' AS date,
    TIMESTAMP '2026-01-01 01:02:03' AS timestamp,
    TIMESTAMPTZ '2026-01-01 01:02:03+00' AS timestamptz,
    1.25::numeric(10,2) AS numeric,
    '00000000-0000-0000-0000-000000000001'::uuid AS uuid,
    '{"a":1}'::jsonb AS jsonb,
    ARRAY[true::boolean] AS boolean_array,
    ARRAY[decode('01', 'hex')] AS bytea_array,
    ARRAY[1::bigint] AS bigint_array,
    ARRAY[1::smallint] AS smallint_array,
    ARRAY[1::integer] AS integer_array,
    ARRAY['text'::text] AS text_array,
    ARRAY['{"a":1}'::json] AS json_array,
    ARRAY[1::real] AS real_array,
    ARRAY[1::double precision] AS double_precision_array,
    ARRAY['v'::varchar] AS varchar_array,
    ARRAY[DATE '2026-01-01'] AS date_array,
    ARRAY[TIMESTAMP '2026-01-01 01:02:03'] AS timestamp_array,
    ARRAY[TIMESTAMPTZ '2026-01-01 01:02:03+00'] AS timestamptz_array,
    ARRAY[1.25::numeric] AS numeric_array,
    ARRAY['00000000-0000-0000-0000-000000000001'::uuid] AS uuid_array,
    ARRAY['{"a":1}'::jsonb] AS jsonb_array
""".strip()


def main() -> None:
    tokenized = validate_sql(TYPE_MATRIX_SQL, {})
    # No keyword DSN, password or connection text is accepted or emitted here:
    # libpq reads its normal PG* environment variables and password file.
    with psycopg.connect() as connection:
        descriptor = describe_query(connection, tokenized.bind_sql, {})
    print(
        json.dumps(
            {
                "columns": [
                    {"name": column.name, "pg_type": column.pg_type}
                    for column in descriptor.columns
                ],
                "fingerprint": descriptor.fingerprint,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
    )


if __name__ == "__main__":
    main()
