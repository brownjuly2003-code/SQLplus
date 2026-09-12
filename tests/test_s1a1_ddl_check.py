"""Contract tests for the S1a1 Markdown DDL checker."""

from __future__ import annotations

import ast
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ddl_check.py"
DATA_MODEL = ROOT / "docs" / "DATA_MODEL.md"

EXPECTED_TABLES = {
    "app_user",
    "session",
    "connection",
    "connection_acl",
    "report",
    "report_draft",
    "draft_parameter",
    "draft_column",
    "draft_link",
    "report_revision",
    "revision_parameter",
    "revision_column",
    "revision_link",
    "publication_event",
    "report_acl",
    "run",
    "extension",
    "git_export",
    "retention_policy",
}

STDLIB_TOP = {
    "__future__",
    "argparse",
    "dataclasses",
    "os",
    "pathlib",
    "re",
    "secrets",
    "shutil",
    "subprocess",
    "sys",
    "typing",
}


def _load_tool():
    assert TOOL.is_file(), "missing tools/ddl_check.py"
    spec = importlib.util.spec_from_file_location("ddl_check_s1a1", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_deliverables_exist() -> None:
    assert TOOL.is_file()
    assert DATA_MODEL.is_file()


def test_checker_uses_only_stdlib() -> None:
    tree = ast.parse(TOOL.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".", 1)[0] in STDLIB_TOP
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            assert node.module.split(".", 1)[0] in STDLIB_TOP


def test_extract_blocks_accepts_valid_reference_and_skips_examples() -> None:
    mod = _load_tool()
    markdown = """# Contract

```sql
CREATE TABLE accepted (id integer PRIMARY KEY);
```

```sql-example
UPDATE accepted SET id = $1;
```

```text
CREATE TABLE ignored (id integer);
```

```sql-test
UPDATE immutable_row SET id = 2;
```
"""
    ddl, negative = mod.extract_sql_blocks(markdown)
    assert ddl == ["CREATE TABLE accepted (id integer PRIMARY KEY);\n"]
    assert negative == ["UPDATE immutable_row SET id = 2;\n"]


def test_extract_blocks_rejects_unclosed_executable_fence() -> None:
    mod = _load_tool()
    with pytest.raises(ValueError, match="unclosed"):
        mod.extract_sql_blocks("```sql\nSELECT 1;\n")


def test_cli_defaults() -> None:
    mod = _load_tool()
    args = mod.parse_args(["docs/DATA_MODEL.md"])
    assert args.document == Path("docs/DATA_MODEL.md")
    assert args.host == "localhost"
    assert args.port == 5432
    assert args.superuser == "postgres"
    assert args.psql is None


def test_temporary_database_names_are_safe_and_unique() -> None:
    mod = _load_tool()
    first = mod.new_database_name()
    second = mod.new_database_name()
    assert re.fullmatch(r"ddl_check_[0-9a-f]{16}", first)
    assert re.fullmatch(r"ddl_check_[0-9a-f]{16}", second)
    assert first != second


def test_run_psql_relies_on_pgpass(monkeypatch: pytest.MonkeyPatch) -> None:
    mod = _load_tool()
    calls = []

    def fake_run(command, **kwargs):
        calls.append((list(command), dict(kwargs)))
        return subprocess.CompletedProcess(command, 0, "ok\n", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    stdout = mod.run_psql(
        "psql",
        host="localhost",
        port=5432,
        user="postgres",
        dbname="postgres",
        sql="SELECT 1;",
    )
    assert stdout == "ok\n"
    command, kwargs = calls[0]
    assert command[:2] == ["psql", "-X"]
    assert "ON_ERROR_STOP=1" in command
    assert kwargs["input"].endswith("SELECT 1;\n")
    assert "password" not in kwargs
    assert kwargs.get("env") is None


def test_check_document_always_drops_database_after_ddl_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_tool()
    document = tmp_path / "model.md"
    document.write_text(
        "```sql\nCREATE TABLE broken (id integer);\n```\n",
        encoding="utf-8",
        newline="\n",
    )
    calls = []

    monkeypatch.setattr(mod, "find_psql", lambda explicit=None: "psql")
    monkeypatch.setattr(
        mod,
        "new_database_name",
        lambda: "ddl_check_deadbeef00000000",
    )

    def fake_run_psql(psql, host, port, user, dbname, sql, timeout=120):
        calls.append((dbname, sql))
        if "server_version_num" in sql:
            return "160015\n"
        if dbname == "ddl_check_deadbeef00000000":
            raise mod.PsqlError(1, "", "ERROR: broken DDL")
        return ""

    monkeypatch.setattr(mod, "run_psql", fake_run_psql)
    args = mod.parse_args([str(document)])
    reporter = mod.Reporter()
    assert mod.check_document(args, reporter) is False
    assert any("CREATE DATABASE" in sql for _, sql in calls)
    assert any("DROP DATABASE" in sql for _, sql in calls)


def test_data_model_names_every_architecture_table() -> None:
    text = DATA_MODEL.read_text(encoding="utf-8")
    created = set(
        re.findall(r"CREATE\s+TABLE\s+([a-z_][a-z0-9_]*)", text, re.IGNORECASE)
    )
    assert EXPECTED_TABLES <= {name.lower() for name in created}
    assert "erDiagram" in text
    assert "Инвариант" in text
    assert "Изменения относительно ARCHITECTURE §3" in text
    assert "Выводы проб S1b для модели" in text


def test_cli_help_runs() -> None:
    proc = subprocess.run(
        [sys.executable, str(TOOL), "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "--host" in proc.stdout
    assert "--port" in proc.stdout
    assert "--superuser" in proc.stdout
    assert "--psql" in proc.stdout
