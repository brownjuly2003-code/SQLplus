"""Monotonic execution-budget resolution before a target lease exists."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

PROFILE_DEFAULTS: dict[str, dict[str, int]] = {
    "view": {
        "row_cap": 500,
        "page_size": 100,
        "byte_cap": 8 * 1024 * 1024,
        "cell_cap": 64 * 1024,
        "timeout_ms": 5_000,
        "lock_timeout": 1_000,
        "idle_in_transaction_session_timeout": 15_000,
        "queue_timeout_ms": 10_000,
        "overall_timeout_ms": 20_000,
    },
    "preview": {
        "row_cap": 200,
        "page_size": 200,
        "byte_cap": 2 * 1024 * 1024,
        "cell_cap": 64 * 1024,
        "timeout_ms": 5_000,
        "lock_timeout": 1_000,
        "idle_in_transaction_session_timeout": 15_000,
        "queue_timeout_ms": 10_000,
        "overall_timeout_ms": 20_000,
    },
    "drill": {
        "row_cap": 500,
        "page_size": 100,
        "byte_cap": 8 * 1024 * 1024,
        "cell_cap": 64 * 1024,
        "timeout_ms": 5_000,
        "lock_timeout": 1_000,
        "idle_in_transaction_session_timeout": 15_000,
        "queue_timeout_ms": 10_000,
        "overall_timeout_ms": 20_000,
    },
    "export": {
        "row_cap": 200_000,
        "byte_cap": 64 * 1024 * 1024,
        "cell_cap": 64 * 1024,
        "timeout_ms": 60_000,
        "lock_timeout": 1_000,
        "idle_in_transaction_session_timeout": 65_000,
        "queue_timeout_ms": 10_000,
        "overall_timeout_ms": 120_000,
    },
}
MAX_CONNECTION_CONCURRENCY = 32
MAX_USER_CONCURRENT_RUNS = 16
_CONNECTION_KEYS = frozenset(next(iter(PROFILE_DEFAULTS.values()))) - {"page_size"}
_REVISION_KEYS = frozenset(
    {"row_cap", "byte_cap", "cell_cap", "timeout_ms", "overall_timeout_ms"}
)
# EXEC_PIPELINE.md §6.2: a connection budget applies to every profile, so its
# ceiling is the largest profile value of each key (the export one). A report
# `budget` (view, drill, preview) is capped by the view profile, its
# `export_budget` by the export one.
CONNECTION_BUDGET_CEILINGS: dict[str, int] = {
    key: max(profile[key] for profile in PROFILE_DEFAULTS.values())
    for key in sorted(_CONNECTION_KEYS)
}


class InvalidRequest(ValueError):
    """A budget/pagination request that API.md maps to HTTP 400."""

    error_class = "invalid_request"

    def __init__(self) -> None:
        super().__init__("invalid request")
        self.details: dict[str, str] = {"message_key": "request.invalid"}


@dataclass(frozen=True, slots=True)
class EffectiveBudget:
    """Resolved target limits and derived pagination values stored in `run.budget`."""

    kind: str
    row_cap: int
    byte_cap: int
    cell_cap: int
    timeout_ms: int
    lock_timeout: int
    idle_in_transaction_session_timeout: int
    queue_timeout_ms: int
    overall_timeout_ms: int
    connection_max_concurrency: int
    max_concurrent_runs: int
    offset: int
    remaining_row_cap: int
    result_cap: int
    query_limit: int
    page_size: int | None

    def as_dict(self) -> dict[str, int | str]:
        value: dict[str, int | str] = {
            "kind": self.kind,
            "row_cap": self.row_cap,
            "byte_cap": self.byte_cap,
            "cell_cap": self.cell_cap,
            "timeout_ms": self.timeout_ms,
            "lock_timeout": self.lock_timeout,
            "idle_in_transaction_session_timeout": self.idle_in_transaction_session_timeout,
            "queue_timeout_ms": self.queue_timeout_ms,
            "overall_timeout_ms": self.overall_timeout_ms,
            "connection_max_concurrency": self.connection_max_concurrency,
            "max_concurrent_runs": self.max_concurrent_runs,
            "offset": self.offset,
            "remaining_row_cap": self.remaining_row_cap,
            "result_cap": self.result_cap,
            "query_limit": self.query_limit,
        }
        if self.page_size is not None:
            value["page_size"] = self.page_size
        return value


def resolve_budget(
    kind: str,
    *,
    connection_budget: Mapping[str, object] | None = None,
    revision_budget: Mapping[str, object] | None = None,
    runtime: Mapping[str, object] | None = None,
    offset: object = 0,
    connection_max_concurrency: object = 4,
    max_concurrent_runs: object = 4,
) -> EffectiveBudget:
    """Resolve one profile without allowing a layer to relax a prior layer."""
    if kind not in PROFILE_DEFAULTS:
        raise InvalidRequest()
    values = dict(PROFILE_DEFAULTS[kind])
    _apply_stricter(values, connection_budget, CONNECTION_BUDGET_CEILINGS)
    revision_profile = PROFILE_DEFAULTS["export" if kind == "export" else "view"]
    _apply_stricter(
        values,
        revision_budget,
        {key: revision_profile[key] for key in _REVISION_KEYS},
    )
    effective_offset = _positive_offset(offset, values["row_cap"])
    if kind in {"preview", "export"} and effective_offset != 0:
        raise InvalidRequest()
    page_size = _apply_runtime(kind, values, runtime, effective_offset)
    remaining = values["row_cap"] - effective_offset
    result_cap = values["row_cap"] if kind == "export" else min(page_size, remaining)
    return EffectiveBudget(
        kind=kind,
        row_cap=values["row_cap"],
        byte_cap=values["byte_cap"],
        cell_cap=values["cell_cap"],
        timeout_ms=values["timeout_ms"],
        lock_timeout=values["lock_timeout"],
        idle_in_transaction_session_timeout=values[
            "idle_in_transaction_session_timeout"
        ],
        queue_timeout_ms=values["queue_timeout_ms"],
        overall_timeout_ms=values["overall_timeout_ms"],
        connection_max_concurrency=_positive_integer(
            connection_max_concurrency, maximum=MAX_CONNECTION_CONCURRENCY
        ),
        max_concurrent_runs=_positive_integer(
            max_concurrent_runs, maximum=MAX_USER_CONCURRENT_RUNS
        ),
        offset=effective_offset,
        remaining_row_cap=remaining,
        result_cap=result_cap,
        query_limit=result_cap + 1,
        page_size=None if kind == "export" else page_size,
    )


def _apply_stricter(
    values: dict[str, int],
    source: Mapping[str, object] | None,
    ceilings: Mapping[str, int],
) -> None:
    """Tighten `values` by a layer that is valid against its own ceilings.

    A value above the profile of this kind leaves the profile value: a
    connection cap of 1000 rows limits an export, and a draft `row_cap` of
    300 gives a preview its 200 (AUTHORING §11, ADMIN §3.7).
    """
    if source is None:
        return
    if not isinstance(source, Mapping):
        raise InvalidRequest()
    for key, candidate in source.items():
        if key not in ceilings:
            raise InvalidRequest()
        integer = _positive_integer(candidate, maximum=ceilings[key])
        values[key] = min(values[key], integer)


def _apply_runtime(
    kind: str, values: dict[str, int], runtime: Mapping[str, object] | None, offset: int
) -> int:
    if runtime is None:
        runtime = {}
    if not isinstance(runtime, Mapping):
        raise InvalidRequest()
    allowed = {"page_size"} if kind in {"view", "drill"} else set()
    if kind == "view":
        allowed.add("timeout_ms")
    if set(runtime) - allowed:
        raise InvalidRequest()
    if "timeout_ms" in runtime:
        timeout = _positive_integer(runtime["timeout_ms"])
        if timeout > values["timeout_ms"]:
            raise InvalidRequest()
        values["timeout_ms"] = timeout
    if kind not in {"view", "drill"}:
        return min(values.get("page_size", 0), values["row_cap"])
    requested = (
        values["page_size"]
        if "page_size" not in runtime
        else _positive_integer(runtime["page_size"])
    )
    return min(requested, values["row_cap"] - offset)


def _positive_offset(value: object, row_cap: int) -> int:
    if type(value) is not int or not 0 <= value <= 2_147_483_647 or value >= row_cap:
        raise InvalidRequest()
    return value


def _positive_integer(value: object, *, maximum: int | None = None) -> int:
    if (
        type(value) is not int
        or value <= 0
        or (maximum is not None and value > maximum)
    ):
        raise InvalidRequest()
    return value
