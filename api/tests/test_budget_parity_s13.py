"""S13: the budget defaults of the code are the tables of the documents.

plan.md S13 DoD: a regression of the budgets is caught by a test. The S13
measurements (docs/PERF.md) hold for these numbers: a default changes, in
either direction, only together with EXEC_PIPELINE.md §6.1 and ACCEPTANCE.md
§7.7.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from pgutil import DATA_MODEL, REPO_ROOT

from sqlplus.execution.budget import (
    MAX_CONNECTION_CONCURRENCY,
    MAX_USER_CONCURRENT_RUNS,
    PROFILE_DEFAULTS,
    resolve_budget,
)

EXEC_PIPELINE = REPO_ROOT / "docs" / "EXEC_PIPELINE.md"
ACCEPTANCE = REPO_ROOT / "docs" / "ACCEPTANCE.md"
PROFILES = ("view", "preview", "drill", "export")
ADMISSION = ("max_concurrency", "max_concurrent_runs")


def _section(path: Path, heading: str) -> str:
    """From the heading that starts with `heading` to the next heading."""
    text = path.read_text(encoding="utf-8")
    start = text.index("\n" + heading) + 1
    return text[start : text.find("\n#", start)]


def _rows(section: str) -> dict[str, list[str]]:
    """Table rows whose first cell names a key: the key and the other cells."""
    rows = {}
    for line in section.splitlines():
        match = re.fullmatch(r"\| `([a-z_]+)`[^|]*\|(.*)\|", line)
        if match:
            rows[match[1]] = [cell.strip() for cell in match[2].split("|")]
    return rows


def _number(cell: str) -> int:
    """`200 000`, `1000 мс`, `64 × 1024`, `8 × 1024²` of ACCEPTANCE §7.7."""
    factor, _, unit = re.sub(r"\s", "", cell).removesuffix("мс").partition("×")
    return int(factor) * {"": 1, "1024": 1024, "1024²": 1024 * 1024}[unit]


def test_profile_defaults_are_the_table_of_exec_pipeline() -> None:
    table: dict[str, dict[str, int]] = {profile: {} for profile in PROFILES}
    for key, cells in _rows(_section(EXEC_PIPELINE, "### 6.1 ")).items():
        if key in ADMISSION:
            continue
        for profile, cell in zip(PROFILES, cells, strict=True):
            # Export has no page_size: "— (client page отсутствует)".
            if cell.isdigit():
                table[profile][key] = int(cell)
    assert table == PROFILE_DEFAULTS


def test_admission_defaults_and_ceilings_are_the_ones_of_exec_pipeline() -> None:
    rows = _rows(_section(EXEC_PIPELINE, "### 6.1 "))
    defaults = inspect.signature(resolve_budget).parameters
    assert rows["max_concurrency"] == [
        str(defaults["connection_max_concurrency"].default)
    ] * len(PROFILES)
    assert rows["max_concurrent_runs"] == [
        str(defaults["max_concurrent_runs"].default)
    ] * len(PROFILES)
    # A connection without its own value gets the column default of the DDL.
    model = " ".join(DATA_MODEL.read_text(encoding="utf-8").split())
    default = rows["max_concurrency"][0]
    assert f"max_concurrency integer NOT NULL DEFAULT {default}," in model
    ceilings = " ".join(_section(EXEC_PIPELINE, "### 6.2 ").split())
    assert (
        f"`connection.max_concurrency` от 1 до {MAX_CONNECTION_CONCURRENCY};"
        in ceilings
    )
    assert (
        f"`max_concurrent_runs` допускает admin config "
        f"1..{MAX_USER_CONCURRENT_RUNS}, default {rows['max_concurrent_runs'][0]}."
        in ceilings
    )


def test_profile_defaults_keep_the_numbers_of_acceptance() -> None:
    """§7.7 columns are view/drill, preview and export; the code keeps each."""
    rows = _rows(_section(ACCEPTANCE, "### 7.7 "))
    checked = []
    for key, cells in rows.items():
        if key in ADMISSION:
            continue
        view, preview, export = (_number(cell) for cell in cells[:3])
        assert (
            PROFILE_DEFAULTS["view"][key],
            PROFILE_DEFAULTS["drill"][key],
            PROFILE_DEFAULTS["preview"][key],
            PROFILE_DEFAULTS["export"][key],
        ) == (view, view, preview, export), key
        checked.append(key)
    assert checked == [
        "row_cap",
        "byte_cap",
        "cell_cap",
        "timeout_ms",
        "lock_timeout",
        "queue_timeout_ms",
    ]
