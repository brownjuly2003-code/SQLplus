"""Regression tests for S1a1 DDL-checker review findings."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ddl_check.py"


def _load_tool():
    spec = importlib.util.spec_from_file_location("ddl_check_s1a1_repairs", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_extract_blocks_accepts_commonmark_fences() -> None:
    mod = _load_tool()
    markdown = """# Contract

````sql title=primary
SELECT '``` is content inside a longer fence';
````

~~~sql-test negative invariant
-- expect: 55000
SELECT 1;
-- reject:
SELECT 2;
~~~
"""

    ddl, negative = mod.extract_sql_blocks(markdown)

    assert ddl == ["SELECT '``` is content inside a longer fence';\n"]
    assert negative == ["-- expect: 55000\nSELECT 1;\n-- reject:\nSELECT 2;\n"]


def _check_with_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    header: str,
    returncode: int,
    stderr: str,
):
    mod = _load_tool()
    document = tmp_path / "model.md"
    document.write_text(
        "```sql\nCREATE TABLE fixture (id integer PRIMARY KEY);\n```\n\n"
        "```sql-test\n"
        f"{header}"
        "INSERT INTO fixture (id) VALUES (1);\n"
        "-- reject:\n"
        "UPDATE fixture SET id = 2;\n"
        "```\n",
        encoding="utf-8",
        newline="\n",
    )
    calls: list[str] = []

    monkeypatch.setattr(mod, "find_psql", lambda explicit=None: "psql")
    monkeypatch.setattr(
        mod,
        "new_database_name",
        lambda: "ddl_check_deadbeef00000000",
    )

    def fake_run_psql(psql, host, port, user, dbname, sql, timeout=120):
        calls.append(sql)
        if "server_version_num" in sql:
            return "160015\n"
        if "UPDATE fixture SET id = 2" in sql:
            raise mod.PsqlError(returncode, "", stderr)
        return ""

    monkeypatch.setattr(mod, "run_psql", fake_run_psql)
    args = mod.parse_args([str(document)])
    reporter = mod.Reporter()
    return mod.check_document(args, reporter), calls


def test_transport_error_is_not_an_expected_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, calls = _check_with_error(
        tmp_path,
        monkeypatch,
        header="-- expect: 55000\n",
        returncode=2,
        stderr="connection to server lost",
    )

    assert result is False
    assert any(
        "INSERT INTO fixture" in sql and "UPDATE fixture" not in sql for sql in calls
    )


def test_unexpected_database_error_is_not_an_expected_rejection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _ = _check_with_error(
        tmp_path,
        monkeypatch,
        header="-- expect: wanted_constraint\n",
        returncode=3,
        stderr="ERROR: 23514: rejected\nCONSTRAINT NAME: other_constraint",
    )

    assert result is False


def test_expected_database_error_passes_after_fixture_control(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, calls = _check_with_error(
        tmp_path,
        monkeypatch,
        header="-- expect: wanted_constraint\n",
        returncode=3,
        stderr="ERROR: 23514: rejected\nCONSTRAINT NAME: wanted_constraint",
    )

    assert result is True
    fixture_calls = [
        sql
        for sql in calls
        if "INSERT INTO fixture" in sql and "UPDATE fixture" not in sql
    ]
    assert len(fixture_calls) == 1


def test_negative_test_requires_expectation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result, _ = _check_with_error(
        tmp_path,
        monkeypatch,
        header="",
        returncode=3,
        stderr="ERROR: 55000: rejected",
    )

    assert result is False
