"""Draft preview descriptor checks and atomic terminal metadata capture."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

from sqlplus.db import assist_connection
from sqlplus.execution import (
    OutputColumn,
    StreamError,
    TerminalOutcome,
    finish_run_async,
)
from sqlplus.execution.budget import EffectiveBudget
from sqlplus.execution.sorting import RunSortItem
from sqlplus.execution.target import CanonicalDescriptor, build_data_wrapper


class PreviewAliasRejected(StreamError):
    def __init__(self, column_name: str, message_key: str) -> None:
        super().__init__("sql_rejected", message_key)
        self.column_name = column_name


class _TerminalLost(Exception):
    pass


class PreviewCapture:
    def __init__(
        self,
        draft: Mapping[str, Any],
        *,
        expected_version: int,
        user_id: int,
        assist_pool: object,
    ) -> None:
        self.draft_id = int(draft["report_id"])
        self.expected_version = expected_version
        self.user_id = user_id
        self.assist_pool = assist_pool
        self.old_columns = {item["name"]: item for item in draft["columns"]}
        self.old_links = draft["links"]
        self.sort_contract = draft["sort_contract"] or []
        self.descriptor: CanonicalDescriptor | None = None

    async def before_header(
        self,
        descriptor: CanonicalDescriptor,
        target: psycopg.AsyncConnection[object],
        bind_sql: str,
        bound_values: Mapping[str, object],
        normalized_sort: Sequence[RunSortItem],
        budget: EffectiveBudget,
    ) -> tuple[Sequence[OutputColumn], Mapping[str, tuple[str, object]], list[str]]:
        async with assist_connection(self.assist_pool) as conn:
            row = await (
                await conn.execute(
                    "SELECT version FROM report_draft WHERE report_id = %s",
                    (self.draft_id,),
                )
            ).fetchone()
        if row is None or row[0] != self.expected_version:
            raise StreamError("draft_conflict")
        names: set[str] = set()
        for column in descriptor.columns:
            if column.name in names:
                raise PreviewAliasRejected(column.name, "duplicate_output_alias")
            if column.name == "?column?" or not 1 <= len(column.name.strip()) <= 128:
                raise PreviewAliasRejected(column.name, "output_alias_required")
            names.add(column.name)
        if any(item["column"] not in names for item in self.sort_contract):
            raise StreamError("sql_rejected", "invalid_sort_contract")
        for link in self.old_links:
            trigger_name = link["trigger_column"]
            trigger = self.old_columns.get(trigger_name)
            if (
                trigger_name not in names
                or trigger is None
                or not trigger["visible"]
                or not trigger["is_link_trigger"]
                or trigger["sensitivity"] != "none"
                or any(
                    source not in names
                    or source not in self.old_columns
                    or not self.old_columns[source]["visible"]
                    or self.old_columns[source]["sensitivity"] != "none"
                    for source in link["mapping"].values()
                )
            ):
                raise StreamError("sql_rejected", "invalid_link_source")
        self.descriptor = descriptor
        columns = []
        labels = {}
        for column in descriptor.columns:
            old = self.old_columns.get(column.name)
            columns.append(
                OutputColumn(
                    column.name,
                    True if old is None else old["visible"],
                    "none" if old is None else old["sensitivity"],
                )
            )
            labels[column.name] = (
                column.name if old is None else old["label"],
                None if old is None else old["format"],
            )
        warnings = await self._key_warnings(
            target, descriptor, bind_sql, bound_values, normalized_sort, budget
        )
        return columns, labels, warnings

    async def _key_warnings(
        self,
        target: psycopg.AsyncConnection[object],
        descriptor: CanonicalDescriptor,
        bind_sql: str,
        bound_values: Mapping[str, object],
        normalized_sort: Sequence[RunSortItem],
        budget: EffectiveBudget,
    ) -> list[str]:
        keys = [
            column.name
            for column in descriptor.columns
            if (old := self.old_columns.get(column.name)) is not None and old["is_key"]
        ]
        if not keys or any(
            self.old_columns[key]["sensitivity"] != "none" for key in keys
        ):
            return []
        wrapper = build_data_wrapper(
            bind_sql,
            descriptor,
            [
                OutputColumn(column.name, column.name in keys, "none")
                for column in descriptor.columns
            ],
            normalized_sort,
            budget,
            bound_values=bound_values,
        )
        key_exprs = sql.SQL(", ").join(
            sql.SQL("sample.{}").format(sql.Identifier(key)) for key in keys
        )
        query = sql.SQL(
            "SELECT count(*) = count(DISTINCT ROW({})) FROM ({}) AS sample"
        ).format(key_exprs, wrapper.query)
        bindings = dict(wrapper.bindings)
        bindings["__sqlplus_limit"] = budget.result_cap
        try:
            async with target.transaction():
                await target.execute(
                    "SELECT set_config('statement_timeout', '500', true)"
                )
                row = await (await target.execute(query, bindings)).fetchone()
        except psycopg.Error:
            return []
        if row is not None and row[0] is False:
            return ["preview.key_columns_not_unique"]
        return []

    async def finish_success(
        self,
        connection: psycopg.AsyncConnection[object],
        trace_id: UUID,
        outcome: TerminalOutcome,
    ) -> tuple[tuple[UUID, str, str | None] | None, StreamError | None]:
        descriptor = self.descriptor
        if descriptor is None:
            raise RuntimeError("preview descriptor missing")
        outcome = replace(outcome, schema_fingerprint_seen=descriptor.fingerprint)
        try:
            async with connection.transaction():
                locked = await (
                    await connection.execute(
                        "SELECT version FROM report_draft WHERE report_id = %s FOR UPDATE",
                        (self.draft_id,),
                    )
                ).fetchone()
                if locked is None or locked[0] != self.expected_version:
                    error = StreamError("draft_conflict")
                    result = await finish_run_async(
                        connection,
                        trace_id,
                        TerminalOutcome(
                            "failed",
                            None,
                            "draft_conflict",
                            row_count=outcome.row_count,
                            byte_count=outcome.byte_count,
                            duration_ms=outcome.duration_ms,
                            schema_fingerprint_seen=descriptor.fingerprint,
                        ),
                        commit=False,
                    )
                    return result, error
                await self._capture_columns(connection, descriptor)
                await connection.execute(
                    "UPDATE report_draft SET version = version + 1, "
                    "last_preview_at = clock_timestamp(), "
                    "schema_fingerprint = %s, updated_by = %s, "
                    "updated_at = clock_timestamp() WHERE report_id = %s",
                    (descriptor.fingerprint, self.user_id, self.draft_id),
                )
                result = await finish_run_async(
                    connection, trace_id, outcome, commit=False
                )
                if result is None:
                    raise _TerminalLost
        except _TerminalLost:
            return None, None
        return result, None

    async def _capture_columns(
        self,
        connection: psycopg.AsyncConnection[object],
        descriptor: CanonicalDescriptor,
    ) -> None:
        await connection.execute(
            "DELETE FROM draft_link WHERE draft_id = %s", (self.draft_id,)
        )
        await connection.execute(
            "DELETE FROM draft_column WHERE draft_id = %s", (self.draft_id,)
        )
        for position, column in enumerate(descriptor.columns):
            old = self.old_columns.get(column.name)
            metadata = {
                "name": column.name,
                "pg_type": column.pg_type,
                "label": column.name if old is None else old["label"],
                "format": None if old is None else old["format"],
                "visible": True if old is None else old["visible"],
                "sortable": False if old is None else old["sortable"],
                "is_key": False if old is None else old["is_key"],
                "is_link_trigger": False if old is None else old["is_link_trigger"],
                "sensitivity": "none" if old is None else old["sensitivity"],
            }
            await connection.execute(
                "INSERT INTO draft_column (draft_id, name, pg_type, label, "
                "format, visible, sortable, is_key, is_link_trigger, "
                "sensitivity, position) VALUES (%s, %s, %s, %s, %s, %s, "
                "%s, %s, %s, %s, %s)",
                (
                    self.draft_id,
                    column.name,
                    column.pg_type,
                    metadata["label"],
                    None if metadata["format"] is None else Jsonb(metadata["format"]),
                    metadata["visible"],
                    metadata["sortable"],
                    metadata["is_key"],
                    metadata["is_link_trigger"],
                    metadata["sensitivity"],
                    position,
                ),
            )
        for link in self.old_links:
            await connection.execute(
                "INSERT INTO draft_link (id, draft_id, trigger_column, "
                "target_report_id, target_param_contract_hash, mapping, label, mode) "
                "OVERRIDING SYSTEM VALUE VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    int(link["link_id"]),
                    self.draft_id,
                    link["trigger_column"],
                    int(link["target_report_id"]),
                    link["target_param_contract_hash"],
                    Jsonb(link["mapping"]),
                    link["label"],
                    link["mode"],
                ),
            )
