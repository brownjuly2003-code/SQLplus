"""Target SQL wrappers, descriptor canonicalization and read-only transactions."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import AsyncIterator, Iterator, Mapping, Sequence
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass
from time import monotonic
from types import MappingProxyType
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.pq import TransactionStatus

from sqlplus.execution.budget import EffectiveBudget
from sqlplus.execution.sorting import RunSortItem
from sqlplus.jcs import sha256_hex

# PostgreSQL keeps these pg_catalog OIDs stable.  The paired array OID is
# deliberately literal too: no type name or typmod supplied by a target enters
# the descriptor contract.
BUILTIN_TYPES: Mapping[int, tuple[str, int]] = MappingProxyType(
    {
        16: ("boolean", 1000),
        17: ("bytea", 1001),
        20: ("bigint", 1016),
        21: ("smallint", 1005),
        23: ("integer", 1007),
        25: ("text", 1009),
        114: ("json", 199),
        700: ("real", 1021),
        701: ("double precision", 1022),
        1043: ("varchar", 1015),
        1082: ("date", 1182),
        1114: ("timestamp", 1115),
        1184: ("timestamptz", 1185),
        1700: ("numeric", 1231),
        2950: ("uuid", 2951),
        3802: ("jsonb", 3807),
    }
)
_ARRAY_TYPES = MappingProxyType(
    {array_oid: f"{type_name}[]" for type_name, array_oid in BUILTIN_TYPES.values()}
)
_FINGERPRINT_RE = re.compile(r"^[0-9a-f]{64}$")
_RESERVED_PREFIX = "__sqlplus_"
_VARIABLE_TEXT_TYPES = frozenset({"text", "varchar", "json", "jsonb"})


class TargetExecutionError(RuntimeError):
    """Safe target failure: never retain a driver message or target value."""

    def __init__(
        self,
        error_class: str,
        message_key: str,
        *,
        sqlstate: str | None = None,
        column_name: str | None = None,
        pg_type: str | None = None,
    ) -> None:
        super().__init__(message_key)
        self.error_class = error_class
        self.message_key = message_key
        self.sqlstate = sqlstate
        self.column_name = column_name
        self.pg_type = pg_type


@dataclass(frozen=True, slots=True)
class DescriptorColumn:
    """One raw descriptor entry; typmod is intentionally not canonicalized."""

    name: str
    oid: int
    typmod: int


@dataclass(frozen=True, slots=True)
class CanonicalColumn:
    name: str
    pg_type: str
    raw_name: str


@dataclass(frozen=True, slots=True)
class CanonicalDescriptor:
    columns: tuple[CanonicalColumn, ...]
    fingerprint: str


@dataclass(frozen=True, slots=True)
class SchemaComparison:
    """Typed pre-header schema comparison for the S3b3/S3b4 owner."""

    matches: bool
    error_class: str | None
    fingerprint: str


@dataclass(frozen=True, slots=True)
class OutputColumn:
    """Sealed revision projection metadata; not S3b1's sorting type."""

    name: str
    visible: bool
    sensitivity: str


@dataclass(frozen=True, slots=True)
class ResultColumn:
    """Visible header data retained after the server-side projection decision."""

    name: str
    pg_type: str
    masked: bool


@dataclass(frozen=True, slots=True)
class SQLWrapper:
    query: sql.Composable
    bindings: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class DataWrapper(SQLWrapper):
    columns: tuple[ResultColumn, ...]


def _safe_bindings(values: Mapping[str, object]) -> dict[str, object]:
    bindings: dict[str, object] = {}
    for name, value in values.items():
        if type(name) is not str or name.startswith(_RESERVED_PREFIX):
            raise ValueError("invalid wrapper bindings")
        bindings[name] = value
    return bindings


def build_descriptor_wrapper(
    bind_sql: str, bound_values: Mapping[str, object]
) -> SQLWrapper:
    """Build the zero-row descriptor query around S3a's validated bind SQL."""
    bindings = _safe_bindings(bound_values)
    bindings["__sqlplus_descriptor_limit"] = 0
    return SQLWrapper(
        sql.SQL(
            "SELECT q.* FROM ({}) AS q LIMIT %(__sqlplus_descriptor_limit)s"
        ).format(sql.SQL(bind_sql)),
        MappingProxyType(bindings),
    )


def _canonical_type(oid: int) -> str | None:
    scalar = BUILTIN_TYPES.get(oid)
    if scalar is not None:
        return scalar[0]
    return _ARRAY_TYPES.get(oid)


def canonical_descriptor(
    columns: Sequence[DescriptorColumn],
) -> CanonicalDescriptor:
    """Return the fixed-OID descriptor and its DATA_MODEL JCS fingerprint."""
    canonical: list[CanonicalColumn] = []
    for column in columns:
        pg_type = _canonical_type(column.oid)
        if pg_type is None:
            raise TargetExecutionError(
                "driver",
                "run.unsupported_output_type",
                column_name=_normalized_name(column.name),
            )
        canonical.append(
            CanonicalColumn(_normalized_name(column.name), pg_type, column.name)
        )
    material = {
        "columns": [
            {"name": column.name, "pg_type": column.pg_type} for column in canonical
        ]
    }
    return CanonicalDescriptor(tuple(canonical), sha256_hex(material))


def _normalized_name(name: object) -> str:
    if type(name) is not str:
        raise TargetExecutionError("driver", "run.driver_error")
    return unicodedata.normalize("NFC", name)


def compare_schema_fingerprint(
    descriptor: CanonicalDescriptor, expected_fingerprint: str
) -> SchemaComparison:
    """Return drift as typed data so later slices own run/HTTP updates."""
    matches = (
        type(expected_fingerprint) is str
        and _FINGERPRINT_RE.fullmatch(expected_fingerprint) is not None
        and descriptor.fingerprint == expected_fingerprint
    )
    return SchemaComparison(
        matches=matches,
        error_class=None if matches else "schema_drift",
        fingerprint=descriptor.fingerprint,
    )


def _description_column(column: object) -> DescriptorColumn:
    if isinstance(column, DescriptorColumn):
        return column
    name = getattr(column, "name", None)
    oid = getattr(column, "type_code", None)
    if name is None or oid is None:
        try:
            name, oid = column[0], column[1]  # type: ignore[index]
        except (IndexError, KeyError, TypeError):
            raise TargetExecutionError("driver", "run.driver_error") from None
    if type(name) is not str or type(oid) is not int:
        raise TargetExecutionError("driver", "run.driver_error")
    return DescriptorColumn(name, oid, -1)


def describe_query(
    connection: psycopg.Connection[object],
    bind_sql: str,
    bound_values: Mapping[str, object],
) -> CanonicalDescriptor:
    """Run the descriptor query only; failure is always safe and pre-header."""
    wrapper = build_descriptor_wrapper(bind_sql, bound_values)
    cursor = None
    failed = True
    try:
        cursor = connection.cursor()
        cursor.execute(wrapper.query, wrapper.bindings)
        description = cursor.description
        if description is None:
            raise TargetExecutionError("driver", "run.driver_error")
        descriptor = canonical_descriptor(
            tuple(_description_column(column) for column in description)
        )
        failed = False
        return descriptor
    except TargetExecutionError:
        raise
    except psycopg.Error as error:
        raise target_error(error, connection) from None
    finally:
        if cursor is not None:
            try:
                cursor.close()
            except psycopg.Error as error:
                if not failed:
                    raise target_error(error, connection) from None


async def describe_query_async(
    connection: psycopg.AsyncConnection[object],
    bind_sql: str,
    bound_values: Mapping[str, object],
) -> CanonicalDescriptor:
    wrapper = build_descriptor_wrapper(bind_sql, bound_values)
    cursor = None
    failed = True
    try:
        cursor = connection.cursor()
        await cursor.execute(wrapper.query, wrapper.bindings)
        if cursor.description is None:
            raise TargetExecutionError("driver", "run.driver_error")
        descriptor = canonical_descriptor(
            tuple(_description_column(column) for column in cursor.description)
        )
        failed = False
        return descriptor
    except TargetExecutionError:
        raise
    except psycopg.Error as error:
        raise target_error(error, connection) from None
    finally:
        if cursor is not None:
            try:
                await cursor.close()
            except psycopg.Error as error:
                if not failed:
                    raise target_error(error, connection) from None


def _projected_columns(
    descriptor: CanonicalDescriptor,
    output_columns: Sequence[OutputColumn],
    can_view_pii: bool,
    csv_text: bool = False,
) -> tuple[list[sql.Composable], tuple[ResultColumn, ...]]:
    metadata = {column.name: column for column in output_columns}
    descriptor_names = {column.name for column in descriptor.columns}
    if (
        len(metadata) != len(output_columns)
        or len(descriptor_names) != len(descriptor.columns)
        or set(metadata) != descriptor_names
    ):
        raise ValueError("invalid wrapper columns")
    projections: list[sql.Composable] = []
    result_columns: list[ResultColumn] = []
    for descriptor_column in descriptor.columns:
        column = metadata[descriptor_column.name]
        if type(column.visible) is not bool or column.sensitivity not in {
            "none",
            "pii",
            "secret",
        }:
            raise ValueError("invalid wrapper columns")
        if not column.visible:
            continue
        masked = column.sensitivity == "secret" or (
            column.sensitivity == "pii" and not can_view_pii
        )
        expression: sql.Composable = sql.SQL("q.{}").format(
            sql.Identifier(descriptor_column.raw_name)
        )
        if masked:
            expression = sql.SQL("CASE WHEN false THEN {} ELSE NULL END").format(
                expression
            )
        bounded = _bounded_projection(expression, descriptor_column.pg_type, csv_text)
        projections.append(
            sql.SQL("{} AS {}").format(bounded, sql.Identifier(descriptor_column.name))
        )
        result_columns.append(
            ResultColumn(descriptor_column.name, descriptor_column.pg_type, masked)
        )
    if not projections:
        raise ValueError("wrapper requires a visible column")
    return projections, tuple(result_columns)


def _bounded_projection(
    expression: sql.Composable, pg_type: str, csv_text: bool = False
) -> sql.Composable:
    """Bound a variable-width value on the server, in the text its body carries.

    NDJSON takes base64 for `bytea` and a JSON array; CSV takes the PostgreSQL
    hex form and the PostgreSQL array text (docs/EXEC_PIPELINE.md §13).
    """
    if pg_type in _VARIABLE_TEXT_TYPES:
        return sql.SQL("left(({})::text, %(__sqlplus_cell_chars)s)").format(expression)
    if pg_type == "bytea":
        if csv_text:
            # Spelled out instead of `::text`: independent of `bytea_output`.
            return sql.SQL(
                "left(E'\\\\x' || encode(({})::bytea, 'hex'), %(__sqlplus_cell_chars)s)"
            ).format(expression)
        return sql.SQL(
            "left(replace(encode(({})::bytea, 'base64'), E'\\n', ''), "
            "%(__sqlplus_cell_chars)s)"
        ).format(expression)
    if pg_type.endswith("[]"):
        if csv_text:
            return sql.SQL("left(({})::text, %(__sqlplus_cell_chars)s)").format(
                expression
            )
        if pg_type in {"json[]", "jsonb[]"}:
            return sql.SQL(
                "left(to_json(({})::text[])::text, %(__sqlplus_cell_chars)s)"
            ).format(expression)
        return sql.SQL("left(to_json({})::text, %(__sqlplus_cell_chars)s)").format(
            expression
        )
    return expression


def _order_by(
    sort: Sequence[RunSortItem], raw_names: Mapping[str, str]
) -> sql.Composable | None:
    if not sort:
        return None
    directions = {"asc": sql.SQL("ASC"), "desc": sql.SQL("DESC")}
    nulls = {"first": sql.SQL("FIRST"), "last": sql.SQL("LAST")}
    clauses: list[sql.Composable] = []
    for item in sort:
        direction = directions.get(item.direction)
        null = nulls.get(item.nulls)
        raw_name = raw_names.get(item.column)
        if direction is None or null is None or raw_name is None:
            raise ValueError("invalid normalized sort")
        clauses.append(
            sql.SQL("q.{} {} NULLS {}").format(
                sql.Identifier(raw_name), direction, null
            )
        )
    return sql.SQL(", ").join(clauses)


def build_data_wrapper(
    bind_sql: str,
    descriptor: CanonicalDescriptor,
    output_columns: Sequence[OutputColumn],
    normalized_sort: Sequence[RunSortItem],
    budget: EffectiveBudget,
    *,
    can_view_pii: bool = False,
    bound_values: Mapping[str, object] | None = None,
    csv_text: bool = False,
) -> DataWrapper:
    """Build the bounded, masked data query entirely from safe SQL fragments."""
    if not isinstance(budget, EffectiveBudget) or type(can_view_pii) is not bool:
        raise ValueError("invalid data wrapper")
    projections, result_columns = _projected_columns(
        descriptor, output_columns, can_view_pii, csv_text
    )
    order_by = _order_by(
        normalized_sort, {column.name: column.raw_name for column in descriptor.columns}
    )
    query = sql.SQL("SELECT {} FROM ({}) AS q").format(
        sql.SQL(", ").join(projections), sql.SQL(bind_sql)
    )
    if order_by is not None:
        query += sql.SQL(" ORDER BY {} ").format(order_by)
    query += sql.SQL(" LIMIT %(__sqlplus_limit)s OFFSET %(__sqlplus_offset)s")
    bindings = _safe_bindings({} if bound_values is None else bound_values)
    bindings.update(
        {
            "__sqlplus_limit": budget.query_limit,
            "__sqlplus_offset": budget.offset,
            "__sqlplus_cell_chars": budget.cell_cap + 1,
        }
    )
    return DataWrapper(query, MappingProxyType(bindings), result_columns)


def server_cursor_name(trace_id: UUID | str) -> str:
    """Use only the fixed prefix and UUID lowercase hexadecimal characters."""
    try:
        parsed = trace_id if isinstance(trace_id, UUID) else UUID(trace_id)
    except (AttributeError, TypeError, ValueError):
        raise ValueError("invalid trace id") from None
    return f"sqlplus_{parsed.hex}"


def open_data_cursor(
    connection: psycopg.Connection[object], trace_id: UUID | str, wrapper: DataWrapper
) -> psycopg.Cursor[object]:
    """Execute the wrapper through the S3b5-compatible named server cursor."""
    cursor = None
    try:
        cursor = connection.cursor(name=server_cursor_name(trace_id))
        cursor.execute(wrapper.query, wrapper.bindings)
    except psycopg.Error as error:
        if cursor is not None:
            with suppress(psycopg.Error):
                cursor.close()
        raise target_error(error, connection) from None
    return cursor


async def open_data_cursor_async(
    connection: psycopg.AsyncConnection[object],
    trace_id: UUID | str,
    wrapper: DataWrapper,
) -> psycopg.AsyncServerCursor[object]:
    cursor = None
    try:
        cursor = connection.cursor(name=server_cursor_name(trace_id))
        await cursor.execute(wrapper.query, wrapper.bindings)
    except psycopg.Error as error:
        if cursor is not None:
            with suppress(psycopg.Error):
                await cursor.close()
        raise target_error(error, connection) from None
    return cursor


_TIMEOUT_SETTING_SQL = sql.SQL("SELECT set_config(%s, %s::integer::text || 'ms', true)")
_SETTING_SQL = sql.SQL("SELECT set_config(%s, %s, true)")


async def lower_statement_timeout_async(
    connection: psycopg.AsyncConnection[object],
    budget: EffectiveBudget,
    deadline: float,
) -> None:
    remaining = int((deadline - monotonic()) * 1000)
    if remaining <= 0:
        raise TargetExecutionError("timeout", "run.timeout")
    try:
        await connection.execute(
            _TIMEOUT_SETTING_SQL,
            ("statement_timeout", min(budget.timeout_ms, remaining)),
        )
    except psycopg.Error as error:
        raise target_error(error, connection) from None


def _runtime_settings(
    budget: EffectiveBudget, statement_timeout_ms: int | None = None
) -> tuple[tuple[str, int], ...]:
    return (
        (
            "statement_timeout",
            budget.timeout_ms if statement_timeout_ms is None else statement_timeout_ms,
        ),
        ("lock_timeout", budget.lock_timeout),
        (
            "idle_in_transaction_session_timeout",
            budget.idle_in_transaction_session_timeout,
        ),
    )


@contextmanager
def target_transaction(
    connection: psycopg.Connection[object],
    budget: EffectiveBudget,
    trace_id: UUID | str,
) -> Iterator[str]:
    """Open one target transaction with only validated local runtime settings."""
    if not isinstance(budget, EffectiveBudget):
        raise TypeError("invalid target transaction")
    cursor_name = server_cursor_name(trace_id)
    if (
        connection.closed
        or connection.broken
        or connection.info.transaction_status == TransactionStatus.UNKNOWN
    ):
        raise TargetExecutionError("connection", "run.connection_unavailable")
    if (
        not connection.autocommit
        or connection.info.transaction_status != TransactionStatus.IDLE
    ):
        raise psycopg.ProgrammingError("target transaction requires idle autocommit")
    try:
        connection.execute("BEGIN READ ONLY")
        for name, value in _runtime_settings(budget):
            connection.execute(_TIMEOUT_SETTING_SQL, (name, value))
        connection.execute(_SETTING_SQL, ("timezone", "UTC"))
        connection.execute(_SETTING_SQL, ("standard_conforming_strings", "on"))
    except psycopg.Error as error:
        mapped = target_error(error, connection)
        with suppress(psycopg.Error):
            connection.rollback()
        raise mapped from None
    try:
        yield cursor_name
    except BaseException:
        with suppress(psycopg.Error):
            connection.rollback()
        raise
    else:
        try:
            connection.rollback()
        except psycopg.Error as error:
            raise target_error(error, connection) from None


@asynccontextmanager
async def target_transaction_async(
    connection: psycopg.AsyncConnection[object],
    budget: EffectiveBudget,
    trace_id: UUID | str,
    *,
    statement_timeout_ms: int | None = None,
) -> AsyncIterator[str]:
    if not isinstance(budget, EffectiveBudget):
        raise TypeError("invalid target transaction")
    cursor_name = server_cursor_name(trace_id)
    if (
        connection.closed
        or connection.broken
        or connection.info.transaction_status == TransactionStatus.UNKNOWN
    ):
        raise TargetExecutionError("connection", "run.connection_unavailable")
    if (
        not connection.autocommit
        or connection.info.transaction_status != TransactionStatus.IDLE
    ):
        raise psycopg.ProgrammingError("target transaction requires idle autocommit")
    try:
        await connection.execute("BEGIN READ ONLY")
        for name, value in _runtime_settings(budget, statement_timeout_ms):
            await connection.execute(_TIMEOUT_SETTING_SQL, (name, value))
        await connection.execute(_SETTING_SQL, ("timezone", "UTC"))
        await connection.execute(_SETTING_SQL, ("standard_conforming_strings", "on"))
    except psycopg.Error as error:
        mapped = target_error(error, connection)
        with suppress(psycopg.Error):
            await connection.rollback()
        raise mapped from None
    try:
        yield cursor_name
    except BaseException:
        with suppress(psycopg.Error):
            await connection.rollback()
        raise
    else:
        try:
            await connection.rollback()
        except psycopg.Error as error:
            raise target_error(error, connection) from None


def target_error(
    error: BaseException, connection: psycopg.Connection[object] | None = None
) -> TargetExecutionError:
    """Map only the safe SQLSTATE/classification boundary for this layer."""
    sqlstate = getattr(error, "sqlstate", None)
    if not isinstance(sqlstate, str):
        sqlstate = None
    lost_connection = connection is not None and (
        connection.closed
        or connection.broken
        or connection.info.transaction_status == TransactionStatus.UNKNOWN
    )
    if (
        lost_connection
        or (
            sqlstate is not None
            and (sqlstate.startswith("08") or sqlstate in {"57P01", "57P02", "57P03"})
        )
        or (
            sqlstate is None
            and isinstance(error, (psycopg.OperationalError, psycopg.InterfaceError))
        )
    ):
        return TargetExecutionError(
            "connection", "run.connection_unavailable", sqlstate=sqlstate
        )
    if sqlstate == "57014":
        return TargetExecutionError("timeout", "run.timeout", sqlstate=sqlstate)
    return TargetExecutionError("driver", "run.driver_error", sqlstate=sqlstate)
