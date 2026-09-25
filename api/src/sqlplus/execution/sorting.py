"""Safe normalized sort metadata; SQL construction belongs to S3b2."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from sqlplus.execution.parameters import InvalidParameter


@dataclass(frozen=True, slots=True)
class RevisionColumn:
    name: str
    sortable: bool
    is_key: bool


@dataclass(frozen=True, slots=True)
class RunSortItem:
    column: str
    direction: str
    nulls: str


@dataclass(frozen=True, slots=True)
class SortContractItem:
    column: str
    direction: str
    nulls: str
    tie_breaker: bool


def normalize_sort(
    client_sort: Sequence[RunSortItem | Mapping[str, object]],
    columns: Sequence[RevisionColumn | Mapping[str, object]],
    contract: Sequence[SortContractItem | Mapping[str, object]],
) -> list[RunSortItem]:
    """Validate a client prefix and append the sealed tie-breaker suffix once."""
    normalized_contract = [_contract_item(item) for item in contract]
    if not client_sort:
        return [_as_run_item(item) for item in normalized_contract]
    if len(client_sort) > 16:
        raise _sort_error()
    columns_by_name = {
        column.name: column for column in (_column(item) for item in columns)
    }
    items = [_run_item(item) for item in client_sort]
    names = [item.column for item in items]
    if len(set(names)) != len(names):
        raise _sort_error()
    for item in items:
        column = columns_by_name.get(item.column)
        if column is None or not column.sortable:
            raise _sort_error()
        if item.direction not in {"asc", "desc"} or item.nulls not in {"first", "last"}:
            raise _sort_error()
    ties = [item for item in normalized_contract if item.tie_breaker]
    tie_names = {item.column for item in ties}
    prefix = [item for item in items if item.column not in tie_names]
    return prefix + [_as_run_item(item) for item in ties]


def _sort_error() -> InvalidParameter:
    return InvalidParameter("sort")


def _column(value: RevisionColumn | Mapping[str, object]) -> RevisionColumn:
    if isinstance(value, RevisionColumn):
        return value
    if not isinstance(value, Mapping):
        raise _sort_error()
    name, sortable, is_key = (
        value.get("name"),
        value.get("sortable"),
        value.get("is_key"),
    )
    if type(name) is not str or type(sortable) is not bool or type(is_key) is not bool:
        raise _sort_error()
    return RevisionColumn(name, sortable, is_key)


def _run_item(value: RunSortItem | Mapping[str, object]) -> RunSortItem:
    if isinstance(value, RunSortItem):
        return value
    if not isinstance(value, Mapping):
        raise _sort_error()
    column, direction, nulls = (
        value.get("column"),
        value.get("direction"),
        value.get("nulls"),
    )
    if type(column) is not str or type(direction) is not str or type(nulls) is not str:
        raise _sort_error()
    return RunSortItem(column, direction, nulls)


def _contract_item(value: SortContractItem | Mapping[str, object]) -> SortContractItem:
    if isinstance(value, SortContractItem):
        return value
    if not isinstance(value, Mapping):
        raise _sort_error()
    column = value.get("column")
    direction = value.get("direction")
    nulls = value.get("nulls")
    tie_breaker = value.get("tie_breaker")
    if (
        type(column) is not str
        or type(direction) is not str
        or type(nulls) is not str
        or type(tie_breaker) is not bool
    ):
        raise _sort_error()
    return SortContractItem(column, direction, nulls, tie_breaker)


def _as_run_item(value: SortContractItem) -> RunSortItem:
    return RunSortItem(value.column, value.direction, value.nulls)
