"""S13 matrix: env/pg_matrix.py and verify_env.py --major (no live PostgreSQL)."""

from __future__ import annotations

import ast
import importlib.util
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
PG_MATRIX = ENV / "pg_matrix.py"
VERIFY_ENV = ENV / "verify_env.py"

ALLOWED_IMPORTS = {
    "__future__",
    "argparse",
    "os",
    "re",
    "secrets",
    "socket",
    "subprocess",
    "sys",
    "tempfile",
    # Siblings in env/, stdlib only themselves (tests/test_s0c_northwind.py).
    "build_northwind",
    "northwind_fetch",
}


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def matrix():
    return _load(PG_MATRIX, "pg_matrix_s13")


def test_pg_matrix_is_python39_stdlib_and_lf() -> None:
    data = PG_MATRIX.read_bytes()
    assert b"\r" not in data
    tree = ast.parse(data.decode("utf-8"))
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Match), "match statement is 3.10+"
        if isinstance(node, ast.AnnAssign) and isinstance(node.annotation, ast.BinOp):
            assert not isinstance(node.annotation.op, ast.BitOr)
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name.split(".")[0] in ALLOWED_IMPORTS, alias.name
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            assert node.module.split(".")[0] in ALLOWED_IMPORTS, node.module


def test_only_17_and_18_on_ports_of_no_other_server(matrix) -> None:
    base = ["--bin", "b", "--data", "d"]
    args = matrix.parse_args(base + ["--major", "17", "--port", "5434"])
    assert (args.major, args.port) == (17, 5434)
    expected = "English_United States.1252" if os.name == "nt" else "en_US.UTF-8"
    assert args.locale == expected
    with pytest.raises(SystemExit):
        matrix.parse_args(base + ["--major", "16", "--port", "5434"])
    for port in ("5432", "5433", "55432", "55434"):
        with pytest.raises(SystemExit):
            matrix.parse_args(base + ["--major", "18", "--port", port])


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_fresh_cluster_gets_each_account_on_both_hosts_once(
    matrix, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pgpass = tmp_path / "pgpass.conf"
    kept = ["localhost:5432:*:postgres:dev16", "*:*:*:postgres:wildcard"]
    pgpass.write_text("\n".join(kept) + "\n", encoding="utf-8", newline="\n")

    assert matrix.ensure_pgpass(str(pgpass), 5434, fresh=True) == 6
    assert matrix.ensure_pgpass(str(pgpass), 5434, fresh=True) == 0

    lines = _lines(pgpass)
    assert lines[:2] == kept
    passwords = {}
    for line in lines[2:]:
        host, port, dbname, user, password = line.split(":")
        assert host in ("localhost", "127.0.0.1") and port == "5434"
        assert (user, dbname) in matrix.ACCOUNTS
        assert len(password) >= 32
        passwords.setdefault(user, set()).add(password)
    assert {user: len(values) for user, values in passwords.items()} == {
        "postgres": 1,
        "assist_app": 1,
        "northwind_ro": 1,
    }
    printed = capsys.readouterr()
    for values in passwords.values():
        for password in values:
            assert password not in printed.out + printed.err


def test_other_host_line_takes_the_existing_password(matrix, tmp_path: Path) -> None:
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5435:*:postgres:su\n"
        "127.0.0.1:5435:*:postgres:su\n"
        "localhost:5435:assist:assist_app:kept\n",
        encoding="utf-8",
        newline="\n",
    )
    assert matrix.ensure_pgpass(str(pgpass), 5435, fresh=False) == 3
    assert "127.0.0.1:5435:assist:assist_app:kept" in _lines(pgpass)
    assert (
        matrix.exact_password(str(pgpass), "127.0.0.1", 5435, "assist_app", "assist")
        == "kept"
    )


def test_existing_cluster_without_superuser_line_stops(matrix, tmp_path: Path) -> None:
    pgpass = tmp_path / "pgpass.conf"
    # A wildcard line is not a line of this cluster.
    text = "*:*:*:postgres:wildcard\n"
    pgpass.write_text(text, encoding="utf-8", newline="\n")
    with pytest.raises(matrix.MatrixError, match="no postgres line for port 5434"):
        matrix.ensure_pgpass(str(pgpass), 5434, fresh=False)
    assert pgpass.read_text(encoding="utf-8") == text


def test_verify_env_checks_the_given_major() -> None:
    verify_env = _load(VERIFY_ENV, "verify_env_s13")
    assert verify_env.parse_args([]).major == 16
    assert verify_env.parse_args(["--major", "18"]).major == 18
    with pytest.raises(SystemExit):
        verify_env.parse_args(["--major", "15"])
    source = VERIFY_ENV.read_text(encoding="utf-8")
    assert source.count('re.fullmatch(r"%d\\d{4}" % args.major, version)') == 2


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_new_pgpass_is_private(matrix, tmp_path: Path) -> None:
    pgpass = tmp_path / "pgpass"
    matrix.ensure_pgpass(str(pgpass), 5434, fresh=True)
    assert pgpass.stat().st_mode & 0o777 == 0o600
