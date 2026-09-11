"""Confirming tests for S0b repair pass 2 (F-S0b-1 .. F-S0b-7)."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
VERIFY_ENV = ENV / "verify_env.py"
PG_INIT = ENV / "pg_init.sql"
PG_GRANTS = ENV / "pg_grants_northwind.sql"
INSTALL_WIN = ENV / "install_pg_windows.ps1"
README = ENV / "README.md"

DUMMY_SUPER = "FakeSuperPw_ABC"
DUMMY_ASSIST = "FakeAssistPw_DEF"
DUMMY_RO = "FakeRoPw_GHI"
DUMMY_PASSWORDS = (DUMMY_SUPER, DUMMY_ASSIST, DUMMY_RO)

WIN_PSQL = Path(r"C:\Program Files\PostgreSQL\16\bin\psql.exe")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _load_verify_env():
    spec = importlib.util.spec_from_file_location("verify_env_repair2", VERIFY_ENV)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _fn_source(src: str, name: str) -> str:
    tree = ast.parse(src)
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            segment = ast.get_source_segment(src, node)
            assert segment is not None
            return segment
    raise AssertionError("function %s not found" % name)


def _windows_how_to_block() -> str:
    text = _read(README)
    parts = text.split("### Windows", 1)
    assert len(parts) == 2, "README missing ### Windows section"
    return parts[1].split("### iMac", 1)[0]


def _extract_windows_python_init(block: str) -> str:
    here = re.search(r'python -c @"\r?\n(.*)\r?\n"@', block, re.S)
    if here:
        return here.group(1)
    idx = block.find('python -c "')
    assert idx != -1, "Windows how-to missing python -c snippet"
    start = block.find('"', idx)
    rest = block[start + 1 :]
    end = rest.rfind('"')
    assert end != -1
    return rest[:end]


def _install_function_body(text: str) -> str:
    parts = text.split("function Install-PostgreSQL16", 1)
    assert len(parts) == 2
    return parts[1].split("if ($HelpOnly)", 1)[0]


def _existing_service_branch(text: str) -> str:
    parts = text.split("if ($HelpOnly)", 1)
    assert len(parts) == 2
    tail = parts[1]
    call = tail.rfind("Install-PostgreSQL16")
    assert call != -1
    return tail[:call]


class _FakeCompleted(object):
    def __init__(self, returncode=1):
        self.returncode = returncode


class _ProbeFake(object):
    def __init__(self, mod, fail_grants=False, fail_cleanup=False):
        self.mod = mod
        self.fail_grants = fail_grants
        self.fail_cleanup = fail_cleanup
        self.cleanup_attempts = 0
        self.create_attempts = 0
        self.grant_attempts = 0
        self.calls = []

    def run_psql(
        self,
        psql,
        host,
        port,
        user,
        dbname,
        sql=None,
        sql_file=None,
        tuples_only=False,
    ):
        self.calls.append(
            {
                "user": user,
                "db": dbname,
                "sql": sql,
                "sql_file": sql_file,
                "tuples_only": tuples_only,
            }
        )
        if sql_file is not None:
            self.grant_attempts += 1
            if self.fail_grants:
                raise self.mod.PsqlError(1, "", "grants boom")
            return "", ""

        text = sql or ""
        drop_only = (
            "DROP TABLE IF EXISTS" in text
            and "_sqlplus_probe" in text
            and "CREATE TABLE" not in text
            and "CREATE FUNCTION" not in text
        )
        if drop_only:
            self.cleanup_attempts += 1
            if self.fail_cleanup:
                raise self.mod.PsqlError(1, "", "cleanup boom")
            return "", ""

        if "CREATE TABLE" in text and "_sqlplus_probe" in text:
            self.create_attempts += 1

        if "server_version_num" in text:
            return "160015", ""
        if "rolsuper" in text:
            return "f|f|f", ""
        if tuples_only:
            if re.search(r"SELECT\s+1\s*$", text.strip(), re.I):
                return "1", ""
            if "SELECT id FROM" in text:
                return "1", ""
            return "1", ""

        if user == "northwind_ro":
            upper = text.upper()
            if (
                "CREATE TEMP" in upper
                or "INSERT INTO" in upper
                or "CREATE TABLE" in upper
                or re.search(r"\w+\s*\(\s*\)", text)
            ):
                raise self.mod.PsqlError(
                    1, "", "ERROR:  42501: permission denied for test"
                )
        return "", ""


def _patch_verify(mod, monkeypatch, fake):
    monkeypatch.setattr(mod, "run_psql", fake.run_psql)
    monkeypatch.setattr(mod, "find_psql", lambda explicit=None: "psql")


# --- F-S0b-1 ---


def test_fs0b1_default_revoke_execute_is_global_not_in_schema() -> None:
    sql = _read(PG_GRANTS)
    folded = re.sub(r"\s+", " ", sql)
    assert not re.search(
        r"ALTER DEFAULT PRIVILEGES\s+IN\s+SCHEMA\s+\w+\s+REVOKE\s+EXECUTE\s+ON\s+FUNCTIONS\s+FROM\s+PUBLIC",
        folded,
        re.I,
    )
    assert re.search(
        r"ALTER DEFAULT PRIVILEGES\s+FOR\s+ROLE\s+\S+\s+REVOKE\s+EXECUTE\s+ON\s+FUNCTIONS\s+FROM\s+PUBLIC",
        folded,
        re.I,
    )


def test_fs0b1_verify_env_checks_function_created_after_grants() -> None:
    src = _read(VERIFY_ENV)
    assert "northwind_ro_execute_new_denied" in src
    assert "_sqlplus_probe_fn_new" in src
    create_src = _fn_source(src, "_create_post_grant_function")
    apply_src = _fn_source(src, "_apply_grants")
    assert "CREATE FUNCTION" in create_src.upper()
    assert "sql_file" in apply_src or "pg_grants_northwind.sql" in apply_src


# --- F-S0b-2 ---


def test_fs0b2_existing_service_branch_does_not_reset_passwords() -> None:
    text = _read(INSTALL_WIN)
    assert "function Ensure-SqlPlusPgPass" not in text
    assert "sqlplus-set-pw.sql" not in text
    assert "ALTER ROLE postgres PASSWORD" not in text
    branch = _existing_service_branch(text)
    assert "Restart-Service" not in branch
    assert "sqlplus-bootstrap" not in branch
    assert "Save-SqlPlusPgPass" not in branch
    assert "New-SqlPlusPassword" not in branch
    assert "Repair-PostgresqlConfBom" not in branch
    assert "will not reset the cluster password or edit pg_hba.conf" in branch
    assert re.search(r"restore the pgpass", branch, re.I)
    assert re.search(r"reinstall deliberately", branch, re.I)
    assert "Wait-PgServiceRunning" in branch


def test_fs0b2_fresh_install_writes_pgpass_before_installer() -> None:
    body = _install_function_body(_read(INSTALL_WIN))
    save_pos = body.find("Save-SqlPlusPgPass")
    start_pos = body.find("Start-Process")
    assert save_pos != -1, "Install-PostgreSQL16 must save pgpass"
    assert start_pos != -1, "Install-PostgreSQL16 must run the installer"
    assert save_pos < start_pos, (
        "pgpass must be written before Start-Process so a crash "
        "during install cannot lose the generated passwords"
    )
    gen_pos = body.find("New-SqlPlusPassword")
    assert gen_pos != -1 and gen_pos < save_pos


# --- F-S0b-3 ---


def test_fs0b3_readme_windows_uses_run_not_check_call() -> None:
    win = _windows_how_to_block()
    assert "subprocess.check_call" not in win
    assert "subprocess.check_output" not in win
    assert "subprocess.run" in win
    assert "SystemExit" in win


def _fail_spawn(api):
    def _fail(*args, **kwargs):
        raise AssertionError("unit test must not spawn a process via %s" % api)

    return _fail


def test_fs0b3_readme_windows_init_does_not_leak_passwords_on_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # F-S0b-15: README does `import subprocess`, which rebinds ns. Patch the
    # real module; a SimpleNamespace stub in ns is overwritten and ignored.
    win = _windows_how_to_block()
    code = _extract_windows_python_init(win)
    pgdir = tmp_path / "postgresql"
    pgdir.mkdir()
    (pgdir / "pgpass.conf").write_text(
        "localhost:5432:*:postgres:%s\n"
        "localhost:5432:assist:assist_app:%s\n"
        "localhost:5432:northwind:northwind_ro:%s\n"
        % (DUMMY_SUPER, DUMMY_ASSIST, DUMMY_RO),
        encoding="utf-8",
    )
    monkeypatch.setenv("APPDATA", str(tmp_path))

    fake_calls = []

    def fake_run(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        fake_calls.append({"argv": argv, "kwargs": kwargs})
        return _FakeCompleted(1)

    monkeypatch.setattr(subprocess, "run", fake_run)
    for name in ("Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, _fail_spawn("subprocess.%s" % name))
    monkeypatch.setattr(os, "system", _fail_spawn("os.system"))
    monkeypatch.setattr(os, "popen", _fail_spawn("os.popen"))

    ns = {"__name__": "sqlplus_readme_win_init"}
    try:
        exec(compile(code, "<readme-windows-init>", "exec"), ns, ns)
    except SystemExit as exc:
        assert exc.code not in (0, None)
        assert ns.get("subprocess") is subprocess
        assert fake_calls, "fake_run was not called"
        argv = fake_calls[0]["argv"]
        assert isinstance(argv, (list, tuple))
        exe = str(argv[0]).replace("\\", "/").lower()
        assert exe.endswith("psql.exe") or exe.endswith("/psql")
        captured = capsys.readouterr()
        dumped = "%s %s %s %s" % (
            exc,
            getattr(exc, "code", ""),
            captured.out,
            captured.err,
        )
        for secret in DUMMY_PASSWORDS:
            assert secret not in dumped
        return
    except subprocess.CalledProcessError:
        leaked = False
        # Do not interpolate the exception: it may contain the dummy passwords.
        raise AssertionError(
            "Windows README init used check_call; CalledProcessError leaks argv"
            " (dummy password present=%s)" % leaked
        )
    raise AssertionError("Windows README init snippet exited 0 after psql failure")


# --- F-S0b-4 / F-S0b-5 ---


def test_fs0b4_cleanup_runs_when_grants_fail_after_probe_create(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_verify_env()
    fake = _ProbeFake(mod, fail_grants=True)
    _patch_verify(mod, monkeypatch, fake)
    rc = mod.main([])
    assert fake.create_attempts >= 1
    assert fake.grant_attempts >= 1
    assert fake.cleanup_attempts >= 1
    assert rc != 0
    out = capsys.readouterr().out
    assert "FAIL northwind_ro_select_1" in out


def test_fs0b5_failed_cleanup_fails_the_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    mod = _load_verify_env()
    fake = _ProbeFake(mod, fail_cleanup=True)
    _patch_verify(mod, monkeypatch, fake)
    rc = mod.main([])
    out = capsys.readouterr().out
    assert rc != 0
    assert "FAIL probe_cleanup" in out
    assert fake.cleanup_attempts >= 1


def test_fs0b5_teardown_does_not_swallow_errors() -> None:
    src = _fn_source(_read(VERIFY_ENV), "_teardown_probe")
    assert "except" not in src


# --- F-S0b-6 ---


def test_fs0b6_pg_init_missing_vars_do_not_use_quit_with_code() -> None:
    sql = _read(PG_INIT)
    assert not re.search(r"\\quit\s+\S+", sql)
    assert r"\quit" not in sql
    assist_else = re.search(
        r"\\if\s+:\{\?assist_pw\}[\s\S]*?\\else([\s\S]*?)\\endif",
        sql,
    )
    ro_else = re.search(
        r"\\if\s+:\{\?ro_pw\}[\s\S]*?\\else([\s\S]*?)\\endif",
        sql,
    )
    assert assist_else, "assist_pw presence check missing"
    assert ro_else, "ro_pw presence check missing"
    for block in (assist_else.group(1), ro_else.group(1)):
        assert re.search(r"RAISE\s+EXCEPTION", block, re.I)


def _psql_can_connect() -> bool:
    if not WIN_PSQL.is_file():
        return False
    proc = subprocess.run(
        [
            str(WIN_PSQL),
            "-X",
            "--no-psqlrc",
            "-h",
            "localhost",
            "-p",
            "5432",
            "-U",
            "postgres",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-t",
            "-A",
            "-c",
            "SELECT 1",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "1"


def test_fs0b6_pg_init_missing_variable_exits_nonzero(tmp_path: Path) -> None:
    sql = _read(PG_INIT)
    idx = sql.find("SELECT format(")
    assert idx != -1
    prefix = sql[:idx]
    assert r"\if :{?assist_pw}" in prefix
    assert r"\if :{?ro_pw}" in prefix
    if not _psql_can_connect():
        pytest.skip("local psql/postgres 16 not accepting connections")
    check_file = tmp_path / "pg_init_vars.sql"
    check_file.write_text(prefix, encoding="utf-8", newline="\n")
    missing_assist = subprocess.run(
        [
            str(WIN_PSQL),
            "-X",
            "--no-psqlrc",
            "-h",
            "localhost",
            "-p",
            "5432",
            "-U",
            "postgres",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            "ro_pw=x",
            "-f",
            str(check_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    missing_ro = subprocess.run(
        [
            str(WIN_PSQL),
            "-X",
            "--no-psqlrc",
            "-h",
            "localhost",
            "-p",
            "5432",
            "-U",
            "postgres",
            "-d",
            "postgres",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            "assist_pw=x",
            "-f",
            str(check_file),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
        check=False,
    )
    assert missing_assist.returncode != 0
    assert missing_ro.returncode != 0
    assist_out = "%s\n%s" % (missing_assist.stdout, missing_assist.stderr)
    ro_out = "%s\n%s" % (missing_ro.stdout, missing_ro.stderr)
    assert "assist_pw" in assist_out
    assert "ro_pw" in ro_out
    assert 'extra argument "1" ignored' not in assist_out
    assert 'extra argument "1" ignored' not in ro_out


# --- F-S0b-7 ---


def test_fs0b7_readme_service_manual_start_uses_sc_exe() -> None:
    text = _read(README)
    assert "sc.exe config postgresql-x64-16 start= demand" in text
    assert "sc.exe config postgresql-x64-16 start= auto" in text
    assert re.search(r"^sc config ", text, re.M) is None
    start_stop = text.split("## Старт / стоп", 1)[1].split("## `pg_grants", 1)[0]
    assert "sc.exe" in start_stop
    assert "sc config postgresql-x64-16" not in start_stop


def test_readme_imac_run3_replaces_orchestrator_marker() -> None:
    text = _read(README)
    section = text.split("## Прогон verify_env.py — iMac", 1)[1]
    assert "iMac: повторный прогон после ремонта 2 — у оркестратора" not in section
    assert "SUMMARY: 13 passed, 0 failed" in section
    assert "PASS northwind_ro_execute_new_denied" in section
    assert "2026-09-11T08:24:11Z" in section
    assert "2026-09-11T08:24:15Z" in section
    assert "cluster already exists" in section
    assert "pgpass" in section.lower()
    assert "[sqlplus-pg] existing postgres listeners (must keep):" in section
    assert "postgres  33454 julia" in section
    assert "TCP 127.0.0.1:55432 (LISTEN)" in section
    assert "TCP 127.0.0.1:5433 (LISTEN)" in section
    assert "TCP [::1]:5433 (LISTEN)" in section
