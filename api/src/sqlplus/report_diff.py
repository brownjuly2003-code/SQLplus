"""Deterministic authoring diff between two immutable report revisions."""

from __future__ import annotations

from difflib import unified_diff
from typing import Any


_SETTINGS = (
    "visualization",
    "chart_config",
    "sort_contract",
    "budget",
    "export_budget",
    "export_allowed",
)


def _path(parent: str, part: str | int) -> str:
    token = str(part).replace("~", "~0").replace("/", "~1")
    return f"{parent}/{token}"


def _change(op: str, path: str, before: Any, after: Any) -> dict[str, Any]:
    return {"op": op, "path": path, "before": before, "after": after}


def _compare(before: Any, after: Any, path: str, changes: list[dict[str, Any]]) -> None:
    if before == after:
        return
    if isinstance(before, dict) and isinstance(after, dict):
        for key in sorted(before.keys() | after.keys()):
            child_path = _path(path, key)
            if key not in before:
                changes.append(_change("add", child_path, None, after[key]))
            elif key not in after:
                changes.append(_change("remove", child_path, before[key], None))
            else:
                _compare(before[key], after[key], child_path, changes)
        return
    changes.append(_change("replace", path, before, after))


def _child_key(kind: str, item: dict[str, Any]) -> str | tuple[str, str, str]:
    if kind == "links":
        return (
            item["trigger_column"],
            item["target_report_id"],
            item["label"],
        )
    return item["name"]


def _child_payload(kind: str, item: dict[str, Any]) -> dict[str, Any]:
    if kind == "links":
        return {key: value for key, value in item.items() if key != "link_id"}
    return item


def _children(
    kind: str, before: list[dict[str, Any]], after: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    old = {_child_key(kind, item): item for item in before}
    new = {_child_key(kind, item): item for item in after}
    for index in range(len(before) - 1, -1, -1):
        item = before[index]
        if _child_key(kind, item) not in new:
            changes.append(
                _change(
                    "remove", _path(f"/{kind}", index), _child_payload(kind, item), None
                )
            )
    for index, item in enumerate(after):
        key = _child_key(kind, item)
        path = _path(f"/{kind}", index)
        if key not in old:
            changes.append(_change("add", path, None, _child_payload(kind, item)))
        else:
            _compare(
                _child_payload(kind, old[key]),
                _child_payload(kind, item),
                path,
                changes,
            )
    return changes


def revision_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    sql_lines = list(
        unified_diff(
            before["sql_text"].split("\n"),
            after["sql_text"].split("\n"),
            fromfile=f"revision/{before['revision_id']}",
            tofile=f"revision/{after['revision_id']}",
            lineterm="",
        )
    )
    settings: list[dict[str, Any]] = []
    for key in _SETTINGS:
        _compare(before[key], after[key], _path("/settings", key), settings)
    return {
        "from_revision_id": before["revision_id"],
        "to_revision_id": after["revision_id"],
        "sql_unified_diff": "\n".join(sql_lines) + ("\n" if sql_lines else ""),
        "changes": {
            kind: _children(kind, before[kind], after[kind])
            for kind in ("parameters", "columns", "links")
        }
        | {"settings": settings},
    }
