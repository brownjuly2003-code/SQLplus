"""S13 M-FIRST A/B (owner decision 2026-11-07): web/tests/mfirst_ab.py, no live API."""

from __future__ import annotations

import ast
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "web" / "tests" / "mfirst_ab.py"
FIXTURE = ROOT / "web" / "tests" / "api_fixture.py"


def _load():
    spec = importlib.util.spec_from_file_location("mfirst_ab", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_stdlib_only() -> None:
    tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
    names = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        node.module.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module
    }
    assert names <= set(sys.stdlib_module_names) | {"__future__"}, names


def test_p95_is_the_19th_of_20() -> None:
    ab = _load()
    values = [float(v) for v in range(20, 0, -1)]
    assert ab.p95(values) == 19.0


def test_verdict_limits() -> None:
    ab = _load()
    assert ab.verdict(20, 23) == (0.15, True)
    assert ab.verdict(20, 17)[1] is True
    assert ab.verdict(20, 24)[1] is False
    assert ab.verdict(20, 16)[1] is False
    # Within ±15 % of S6b, but above the Windows server threshold.
    assert ab.verdict(290, 301)[1] is False


def test_fixture_port_line_is_patchable() -> None:
    ab = _load()
    assert FIXTURE.read_text(encoding="utf-8").count(ab.PORT_LINE) == 1
