"""Confirming tests for S0c repair pass 2 (F-S0c-9)."""

from __future__ import annotations

import importlib.util
import inspect
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
FETCH = ENV / "northwind_fetch.py"
VERIFY_ENV = ENV / "verify_env.py"


def _load(path: Path, name: str):
    env_dir = str(ENV)
    if env_dir not in sys.path:
        sys.path.insert(0, env_dir)
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _load_fetch():
    return _load(FETCH, "northwind_fetch_s0c_repair2")


def _load_verify():
    return _load(VERIFY_ENV, "verify_env_s0c_repair2")


def _cmd_opt(cmd, flag):
    return cmd[cmd.index(flag) + 1]


# ---------------------------------------------------------------------------
# F-S0c-9 — libpq first-match, no host aliases, verify_env does not pick
# ---------------------------------------------------------------------------


def test_fs0c9_first_match_wildcard_before_exact(tmp_path: Path) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "*:*:*:northwind_ro:A\nlocalhost:5432:northwind:northwind_ro:B\n",
        encoding="utf-8",
        newline="\n",
    )
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "northwind_ro", "northwind", path=str(pgpass)
        )
        == "A"
    )


def test_fs0c9_first_match_exact_before_wildcard(tmp_path: Path) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5432:northwind:northwind_ro:B\n*:*:*:northwind_ro:A\n",
        encoding="utf-8",
        newline="\n",
    )
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "northwind_ro", "northwind", path=str(pgpass)
        )
        == "B"
    )


def test_fs0c9_no_host_aliasing(tmp_path: Path) -> None:
    """Only localhost lines must not match remote.example or 127.0.0.1."""
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5432:northwind:northwind_ro:A\n",
        encoding="utf-8",
        newline="\n",
    )
    path = str(pgpass)
    assert (
        fetch.read_pgpass_password(
            "remote.example", 5432, "northwind_ro", "northwind", path=path
        )
        is None
    )
    assert (
        fetch.read_pgpass_password(
            "127.0.0.1", 5432, "northwind_ro", "northwind", path=path
        )
        is None
    )
    # FALSE-REJECT CONTROL: the localhost line still matches localhost.
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "northwind_ro", "northwind", path=path
        )
        == "A"
    )


def test_fs0c9_upsert_remote_host_leaves_loopback_file_unchanged(
    tmp_path: Path,
) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    original = (
        "localhost:5432:northwind:northwind_ro:A\n"
        "127.0.0.1:5432:northwind:northwind_ro:B\n"
    )
    pgpass.write_bytes(original.encode("utf-8"))
    before = pgpass.read_bytes()
    fetch.upsert_northwind_ro_pgpass(
        "remote.example", 5432, "northwind_100k", path=str(pgpass)
    )
    assert pgpass.read_bytes() == before


def test_fs0c9_upsert_loopback_keeps_per_host_passwords(tmp_path: Path) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5432:northwind:northwind_ro:A\n"
        "127.0.0.1:5432:northwind:northwind_ro:B\n",
        encoding="utf-8",
        newline="\n",
    )
    fetch.upsert_northwind_ro_pgpass(
        "localhost", 5432, "northwind_100k", path=str(pgpass)
    )
    lines = pgpass.read_text(encoding="utf-8").splitlines()
    assert "localhost:5432:northwind:northwind_ro:A" in lines
    assert "127.0.0.1:5432:northwind:northwind_ro:B" in lines
    assert "localhost:5432:northwind_100k:northwind_ro:A" in lines
    assert "127.0.0.1:5432:northwind_100k:northwind_ro:B" in lines
    assert "localhost:5432:northwind_100k:northwind_ro:B" not in lines
    assert "127.0.0.1:5432:northwind_100k:northwind_ro:A" not in lines


def test_fs0c9_unescaped_exact_line_still_matches(tmp_path: Path) -> None:
    """FALSE-REJECT CONTROL: a valid unescaped exact line is still accepted."""
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5432:northwind:northwind_ro:secret-nw\n"
        "localhost:5432:*:postgres:secret-super\n",
        encoding="utf-8",
        newline="\n",
    )
    path = str(pgpass)
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "northwind_ro", "northwind", path=path
        )
        == "secret-nw"
    )
    assert (
        fetch.read_pgpass_password("localhost", 5432, "postgres", "postgres", path=path)
        == "secret-super"
    )


def test_fs0c9_verify_env_has_no_pgpass_reader() -> None:
    src = VERIFY_ENV.read_text(encoding="utf-8")
    assert "def _pgpass_password" not in src
    assert "def _split_pgpass_line" not in src
    assert "def _pgpass_drop_terminator" not in src
    assert "PGPASSWORD" not in src
    verify = _load_verify()
    assert not hasattr(verify, "_pgpass_password")
    assert not hasattr(verify, "_split_pgpass_line")
    assert not hasattr(verify, "_pgpass_drop_terminator")
    assert "password" not in inspect.signature(verify.run_psql).parameters
    assert "password" not in inspect.signature(verify._scalar).parameters
    assert "password" not in inspect.signature(verify._expect_denied).parameters
    assert "password" not in inspect.signature(verify._verify_one_northwind).parameters


def test_fs0c9_verify_northwind_does_not_pass_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify()
    monkeypatch.delenv("PGPASSWORD", raising=False)
    monkeypatch.setattr(verify, "find_psql", lambda explicit=None: "psql")
    calls = []

    class Result:
        def __init__(self, stdout="", stderr="", returncode=0):
            self.stdout = stdout
            self.stderr = stderr
            self.returncode = returncode

    def fake_run(cmd, **kwargs):
        calls.append({"cmd": list(cmd), "kwargs": dict(kwargs)})
        env = kwargs.get("env")
        if env is not None:
            assert "PGPASSWORD" not in env
        assert "password" not in kwargs
        sql = kwargs.get("input") or ""
        dbname = _cmd_opt(cmd, "-d")
        if "CREATE TEMP TABLE" in sql or "INSERT INTO public.categories" in sql:
            return Result(
                stdout="",
                stderr="ERROR:  permission denied for table categories\n"
                "SQLSTATE: 42501\n",
                returncode=1,
            )
        if "current_setting('server_version_num')" in sql:
            return Result(stdout="160015\n")
        if "SELECT EXISTS" in sql:
            return Result(stdout="t\n")
        if "COUNT(*) FROM orders" in sql:
            counts = verify.expected_nw_counts(dbname)
            return Result(
                stdout="%s|%s|%s|%s|%s\n"
                % (
                    counts["orders"],
                    counts["order_details"],
                    counts["customers"],
                    counts["products"],
                    counts["categories"],
                )
            )
        if "format_type" in sql:
            return Result(stdout="integer\n")
        if "string_agg" in sql:
            return Result(stdout=",".join(sorted(verify.NW_TABLES)) + "\n")
        if "has_any_column_privilege" in sql:
            return Result(stdout="")
        return Result(stdout="1\n")

    monkeypatch.setattr(subprocess, "run", fake_run)
    args = types.SimpleNamespace(
        host="localhost",
        port=5432,
        superuser="postgres",
        psql=None,
        northwind=True,
        major=16,
    )
    reporter = verify.Reporter()
    verify.verify_northwind(args, reporter)
    passed, failed = reporter.counts()
    assert failed == 0, reporter._rows
    assert passed == 37
    assert calls
    for call in calls:
        assert "password" not in call["kwargs"]
        env = call["kwargs"].get("env")
        if env is not None:
            assert "PGPASSWORD" not in env
            assert env.get("PGPASSWORD") is None
