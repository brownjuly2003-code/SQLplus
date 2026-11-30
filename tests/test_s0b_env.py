"""Static contract tests for S0b env scripts (no live PostgreSQL required)."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
VERIFY_ENV = ENV / "verify_env.py"
PG_INIT = ENV / "pg_init.sql"
PG_GRANTS = ENV / "pg_grants_northwind.sql"
INSTALL_WIN = ENV / "install_pg_windows.ps1"
INSTALL_MAC = ENV / "install_pg_macos.sh"
GITATTRIBUTES = ROOT / ".gitattributes"
README = ENV / "README.md"

STDLIB_TOP = {
    "__future__",
    "argparse",
    "os",
    "re",
    "shutil",
    "subprocess",
    "sys",
    "typing",
    "pathlib",
    "io",
    "textwrap",
    "tempfile",
    "json",
    "hashlib",
    "platform",
}


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _folded(text: str) -> str:
    return text.replace("\\\n", " ").replace("\\\r\n", " ")


def _load_verify_env():
    spec = importlib.util.spec_from_file_location("verify_env", VERIFY_ENV)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_deliverable_files_exist() -> None:
    for path in (
        VERIFY_ENV,
        PG_INIT,
        PG_GRANTS,
        INSTALL_WIN,
        INSTALL_MAC,
        README,
        GITATTRIBUTES,
    ):
        assert path.is_file(), f"missing {path.relative_to(ROOT)}"


@pytest.mark.parametrize(
    "rel",
    [
        "env/verify_env.py",
        "env/pg_init.sql",
        "env/pg_grants_northwind.sql",
        "env/install_pg_macos.sh",
        "tests/test_s0b_env.py",
        "tests/test_s0b_repair2.py",
    ],
)
def test_lf_endings(rel: str) -> None:
    data = (ROOT / rel).read_bytes()
    assert b"\r\n" not in data, f"{rel} contains CRLF"
    assert b"\r" not in data, f"{rel} contains CR"


def test_gitattributes_forces_lf() -> None:
    text = _read(GITATTRIBUTES)
    for pattern in ("*.sh text eol=lf", "*.sql text eol=lf", "*.py text eol=lf"):
        assert pattern in text, f".gitattributes missing {pattern!r}"


def test_pg_init_uses_psql_vars_and_gexec() -> None:
    sql = _read(PG_INIT)
    assert r"\gexec" in sql
    assert "assist_pw" in sql
    assert "ro_pw" in sql
    assert re.search(r"CREATE\s+ROLE\s+assist_app", sql, re.I)
    assert re.search(r"CREATE\s+ROLE\s+northwind_ro", sql, re.I)
    assert re.search(r"NOSUPERUSER", sql, re.I)
    assert re.search(r"NOCREATEDB", sql, re.I)
    assert re.search(r"NOCREATEROLE", sql, re.I)
    assert re.search(r"NOINHERIT", sql, re.I)
    assert re.search(r"NOREPLICATION", sql, re.I)
    assert re.search(r"CREATE\s+DATABASE\s+assist", sql, re.I)
    assert re.search(r"CREATE\s+DATABASE\s+northwind", sql, re.I)
    assert re.search(r"OWNER\s+assist_app", sql, re.I)
    assert re.search(r"ENCODING", sql, re.I)
    assert not re.search(r"DO\s+\$\$[\s\S]*CREATE\s+DATABASE", sql, re.I)
    assert not re.search(r"PASSWORD\s+'[^:]+'", sql, re.I)
    assert "PASSWORD" in sql.upper()


def test_pg_grants_are_rerunnable_and_generic() -> None:
    sql = _read(PG_GRANTS)
    folded = re.sub(r"\s+", " ", sql)
    upper = folded.upper()
    assert "REVOKE ALL ON DATABASE" in upper
    assert "GRANT CONNECT" in upper
    assert "REVOKE TEMPORARY" in upper
    assert "REVOKE CREATE ON SCHEMA PUBLIC FROM PUBLIC" in upper
    assert "GRANT USAGE ON SCHEMA PUBLIC" in upper
    assert "GRANT SELECT ON ALL TABLES IN SCHEMA PUBLIC" in upper
    assert "REVOKE EXECUTE ON ALL FUNCTIONS IN SCHEMA PUBLIC FROM PUBLIC" in upper
    assert "ALTER DEFAULT PRIVILEGES" in upper
    assert "GRANT SELECT ON TABLES TO NORTHWIND_RO" in upper
    assert "REVOKE EXECUTE ON FUNCTIONS FROM PUBLIC" in upper
    assert "current_database()" in sql
    assert re.search(r"FROM\s+northwind_ro", sql, re.I)


def test_install_windows_pinned_and_unattended() -> None:
    text = _read(INSTALL_WIN)
    assert "postgresql-16.15-2-windows-x64.exe" in text
    assert "get.enterprisedb.com/postgresql/" in text
    assert "postgresql-x64-16" in text
    assert "--mode" in text and "unattended" in text
    assert "--unattendedmodeui" in text and "none" in text
    assert "pgpass.conf" in text
    assert "APPDATA" in text
    assert "SHA" in text or "sha256" in text.lower()
    assert "pgAdmin" in text or "pgadmin" in text.lower()
    assert "stackbuilder" in text.lower()
    assert "5432" in text
    assert not re.search(r"Write-Host\s+\$\w*[Pp]ass", text)
    assert not re.search(r"Write-Output\s+\$\w*[Pp]ass", text)


def test_install_macos_cluster_isolated_from_pg14() -> None:
    text = _folded(_read(INSTALL_MAC))
    assert "Postgres-2.9.6-16.dmg" in text
    assert "PostgresApp/PostgresApp/releases/download/v2.9.6/" in text
    assert "var-16-sqlplus" in text
    assert "--auth=scram-sha-256" in text
    assert "--encoding=UTF8" in text
    assert "--locale=en_US.UTF-8" in text
    assert "pg_ctl" in text
    assert "~/.pgpass" in text or "$HOME/.pgpass" in text
    assert "chmod 600" in text
    assert "5433" in text
    assert "PostgreSQL 14" not in text or "NEVER" in text or "must not" in text.lower()
    lowered = text.lower()
    assert (
        "pg_ctl -D" in lowered
        or 'pg_ctl" -D' in text
        or "pg_ctl' -D" in text
        or "pg_ctl" in text
    )
    assert not re.search(r"\b(kill|pkill|killall)\b.*postgres", text, re.I)
    assert (
        "/Applications/PostgreSQL 14" not in text
        or "not touch" in lowered
        or "do not" in lowered
    )


def test_verify_env_python39_and_stdlib() -> None:
    src = _read(VERIFY_ENV)
    tree = ast.parse(src)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Match), "match statement is 3.10+"
        if isinstance(node, ast.AnnAssign) and isinstance(node.annotation, ast.BinOp):
            assert not isinstance(node.annotation.op, ast.BitOr), (
                "X | Y annotation is 3.10+"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in STDLIB_TOP, f"non-stdlib import {alias.name}"
        if isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if node.level == 0:
                assert top in STDLIB_TOP, f"non-stdlib import {node.module}"
    assert "subprocess" in src
    assert "--psql" in src
    assert "--host" in src
    assert "--port" in src
    assert "--superuser" in src
    assert "server_version_num" in src
    assert "northwind_ro" in src
    assert "assist_app" in src
    assert "42501" in src
    assert "pg_grants_northwind.sql" in src
    assert "_sqlplus_probe" in src


def test_verify_env_cli_defaults() -> None:
    mod = _load_verify_env()
    ns = mod.parse_args([])
    assert ns.host == "localhost"
    assert ns.port == 5432
    assert ns.superuser == "postgres"
    assert ns.psql is None


def test_verify_env_find_psql_override(tmp_path: Path) -> None:
    mod = _load_verify_env()
    fake = tmp_path / "psql.exe"
    fake.write_bytes(b"")
    assert mod.find_psql(str(fake)) == str(fake)


def test_verify_env_find_psql_missing(tmp_path: Path) -> None:
    mod = _load_verify_env()
    missing = tmp_path / "no-psql"
    with pytest.raises(FileNotFoundError):
        mod.find_psql(str(missing))


def test_permission_denied_detector() -> None:
    mod = _load_verify_env()
    ok, why = mod.is_permission_denied(
        "",
        "ERROR:  42501: permission denied for table _sqlplus_probe\n",
    )
    assert ok is True
    assert "42501" in why
    ok, why = mod.is_permission_denied(
        "", "ERROR:  42P01: relation foo does not exist\n"
    )
    assert ok is False
    ok, why = mod.is_permission_denied(
        "", "ERROR:  permission denied for schema public\n"
    )
    assert ok is True
    assert "permission denied" in why.lower()


def test_reporter_lines(capsys: pytest.CaptureFixture[str]) -> None:
    mod = _load_verify_env()
    rep = mod.Reporter()
    rep.ok("server_version_num")
    rep.bad("northwind_ro_create_temp_denied", "unexpected success")
    out = capsys.readouterr().out.splitlines()
    assert out[0] == "PASS server_version_num"
    assert out[1] == "FAIL northwind_ro_create_temp_denied: unexpected success"
    passed, failed = rep.counts()
    assert passed == 1
    assert failed == 1
    assert capsys.readouterr().out == ""
    rep.summary()
    text = capsys.readouterr().out
    assert "SUMMARY:" in text
    assert "1 passed" in text
    assert "1 failed" in text


def test_verify_env_help_runs() -> None:
    proc = subprocess.run(
        [sys.executable, str(VERIFY_ENV), "--help"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0
    assert "--psql" in proc.stdout
    assert "--port" in proc.stdout


def test_readme_is_russian_and_names_both_machines() -> None:
    text = _read(README)
    assert re.search(r"[А-Яа-яЁё]", text)
    assert "postgresql-x64-16" in text
    assert "Postgres.app" in text
    assert "pgpass" in text.lower()
    assert "sc.exe config postgresql-x64-16 start= demand" in text
    assert "verify_env.py" in text
    assert "192.168.1.133" in text or "iMac" in text or "imac" in text.lower()
    assert "sqlplus_env" in text
    assert "SHA-256" in text or "SHA256" in text
    assert "5432" in text


def _bash_exe() -> str | None:
    if sys.platform != "win32":
        return shutil.which("bash")

    # The WSL launcher in PATH cannot open the Windows paths passed by these tests.
    roots = [Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Git"]
    if local_app_data := os.environ.get("LOCALAPPDATA"):
        roots.append(Path(local_app_data) / "Programs" / "Git")
    if git := shutil.which("git.exe"):
        roots.insert(0, Path(git).resolve().parent.parent)

    for root in roots:
        candidate = root / "bin" / "bash.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _macos_log_def(text: str) -> str:
    match = re.search(r"^log\(\)\s*\{.*\}", text, re.M)
    assert match, "log() definition not found"
    return match.group(0)


def _imac_how_to_run_block() -> str:
    text = _read(README)
    parts = text.split("### iMac", 1)
    assert len(parts) == 2, "README missing ### iMac section"
    return parts[1].split("## Старт", 1)[0]


def test_install_macos_log_writes_to_stderr_not_stdout(tmp_path: Path) -> None:
    """$(install_app) must capture only the app path (iMac 2026-09-11 failure)."""
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    log_def = _macos_log_def(_read(INSTALL_MAC))
    script = tmp_path / "logtest.sh"
    script.write_text(
        log_def
        + """
install_app() {
  existing="/Applications/Postgres.app"
  log "Postgres.app with PG16 already at $existing"
  printf '%s\\n' "$existing"
}
app="$(install_app)"
printf 'APP=%s\\n' "$app"
""",
        encoding="utf-8",
        newline="\n",
    )
    proc = subprocess.run(
        [bash, str(script)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "APP=/Applications/Postgres.app"
    assert "already at" in proc.stderr
    assert "[sqlplus-pg]" not in proc.stdout


def test_install_macos_no_mkdir_under_volumes() -> None:
    text = _read(INSTALL_MAC)
    assert "/Volumes/SQLPlus-PostgresApp-16" not in text
    assert not re.search(r'mountpoint="/Volumes/', text)
    assert not re.search(r"mkdir\s+[^\n]*/Volumes", text)
    folded = _folded(text)
    assert "mktemp -d" in folded or "-mountrandom" in folded
    assert re.search(r"\btrap\b", text)
    assert "hdiutil detach" in text


def test_install_macos_install_app_status_checked() -> None:
    text = _read(INSTALL_MAC)
    assert re.search(r'app="\$\(install_app\)"\s*\|\|', text)
    assert re.search(r"hdiutil\s+attach\b[^\n]*&2", text)


def test_install_macos_bash_n_syntax() -> None:
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    proc = subprocess.run(
        [bash, "-n", str(INSTALL_MAC)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout


def test_readme_imac_psql_resolved_without_password_traceback() -> None:
    imac = _imac_how_to_run_block()
    assert 'os.environ["PSQL"]' not in imac
    assert "os.environ['PSQL']" not in imac
    assert "subprocess.check_call" not in imac
    assert "subprocess.run" in imac
    assert "Postgres.app/Contents/Versions/16/bin/psql" in imac


def _extract_imac_python_init(block: str) -> str:
    match = re.search(r"python3 - <<'PY'\r?\n(.*)\r?\nPY", block, re.S)
    assert match, "iMac how-to missing python3 heredoc"
    return match.group(1)


def _fail_spawn(api: str):
    def _fail(*args, **kwargs):
        raise AssertionError("unit test must not spawn a process via %s" % api)

    return _fail


def test_readme_imac_init_exec_uses_module_patch_not_real_psql(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """F-S0b-15: exec the iMac README fragment with subprocess patched on the module."""
    dummy_super = "FakeSuperPw_ABC"
    dummy_assist = "FakeAssistPw_DEF"
    dummy_ro = "FakeRoPw_GHI"
    dummy_passwords = (dummy_super, dummy_assist, dummy_ro)
    code = _extract_imac_python_init(_imac_how_to_run_block())
    home = tmp_path / "home"
    home.mkdir()
    (home / ".pgpass").write_text(
        "localhost:5433:*:postgres:%s\n"
        "localhost:5433:assist:assist_app:%s\n"
        "localhost:5433:northwind:northwind_ro:%s\n"
        % (dummy_super, dummy_assist, dummy_ro),
        encoding="utf-8",
    )
    psql_path = (
        home
        / "Applications"
        / "Postgres.app"
        / "Contents"
        / "Versions"
        / "16"
        / "bin"
        / "psql"
    )
    psql_path.parent.mkdir(parents=True)
    psql_path.write_bytes(b"")
    psql_path.chmod(0o755)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("SQLPLUS_PGPORT", "5433")
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: cls(str(home))))

    fake_calls = []

    def fake_run(*args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        fake_calls.append({"argv": argv, "kwargs": kwargs})
        return subprocess.CompletedProcess(argv, 1, "", "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    for name in ("Popen", "call", "check_call", "check_output"):
        monkeypatch.setattr(subprocess, name, _fail_spawn("subprocess.%s" % name))
    monkeypatch.setattr(os, "system", _fail_spawn("os.system"))
    monkeypatch.setattr(os, "popen", _fail_spawn("os.popen"))

    ns = {"__name__": "sqlplus_readme_imac_init"}
    with pytest.raises(SystemExit) as excinfo:
        exec(compile(code, "<readme-imac-init>", "exec"), ns, ns)
    assert excinfo.value.code not in (0, None)
    assert ns.get("subprocess") is subprocess
    assert fake_calls, "fake_run was not called"
    argv = fake_calls[0]["argv"]
    assert isinstance(argv, (list, tuple))
    exe = str(argv[0]).replace("\\", "/").lower()
    assert exe.endswith("/psql") or exe.endswith("psql.exe")
    assert "assist_pw=" + dummy_assist in argv
    assert "ro_pw=" + dummy_ro in argv
    captured = capsys.readouterr()
    dumped = "%s %s %s %s" % (
        excinfo.value,
        getattr(excinfo.value, "code", ""),
        captured.out,
        captured.err,
    )
    for secret in dummy_passwords:
        assert secret not in dumped


def test_readme_imac_verify_is_real_run3_output() -> None:
    """env/README.md must record the orchestrator's 2026-09-11 iMac run-3, not a placeholder."""
    text = _read(README)
    assert "## Прогон verify_env.py — iMac" in text
    section = text.split("## Прогон verify_env.py — iMac", 1)[1]
    assert "Ожидаемый вид вывода" not in section
    assert "iMac: повторный прогон после ремонта 2 — у оркестратора" not in section
    for line in (
        "PASS server_version_num",
        "PASS northwind_ro_select_1",
        "PASS northwind_ro_select_probe",
        "PASS northwind_ro_create_temp_denied",
        "PASS northwind_ro_insert_probe_denied",
        "PASS northwind_ro_create_table_denied",
        "PASS northwind_ro_execute_denied",
        "PASS northwind_ro_execute_new_denied",
        "PASS assist_app_create_table",
        "PASS assist_app_insert",
        "PASS assist_app_select",
        "PASS assist_app_drop",
        "PASS northwind_ro_role_flags",
        "SUMMARY: 13 passed, 0 failed",
    ):
        assert line in section, "missing iMac verify line: %s" % line
    assert "2026-09-11T08:24:11Z" in section
    assert "2026-09-11T08:24:15Z" in section
    assert "127.0.0.1:55432" in section
    assert "127.0.0.1:5433" in section
    assert "Intel(R) Core(TM) i5-7500 CPU @ 3.40GHz" in section
    assert "8589934592" in section
    assert "13.7.8" in section
    assert "Python 3.9.6" in section
    assert "16.15" in section
    assert "already at /Applications/Postgres.app" in section
    assert "cluster already exists" in section
    assert "$(install_app)" in text
    assert "/Volumes" in section


def _function_body(text: str, name: str) -> str:
    match = re.search(r"^%s\(\) \{([\s\S]*?)^\}" % re.escape(name), text, re.M)
    assert match, "%s() not found" % name
    return match.group(1)


def _sh_path(path: Path) -> str:
    return str(path.resolve()).replace("\\", "/")


def _macos_lib_script(tmp_path: Path) -> Path:
    """Copy install_pg_macos.sh without invoking main, so tests can source it."""
    text = _read(INSTALL_MAC)
    stripped, n = re.subn(r'^main\s+"\$@"\s*$', "", text, count=1, flags=re.M)
    assert n == 1, "expected exactly one main invocation at end of install_pg_macos.sh"
    dest = tmp_path / "macos_lib.sh"
    dest.write_text(stripped, encoding="utf-8", newline="\n")
    return dest


def _run_bash_script(script: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    return subprocess.run(
        [bash, _sh_path(script)],
        cwd=str(tmp_path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def test_install_macos_save_pgpass_before_ensure_cluster_for_new_cluster() -> None:
    """New cluster must persist ~/.pgpass before initdb (lost-password on pg_ctl fail)."""
    main = _function_body(_read(INSTALL_MAC), "main")
    save_pos = main.find("save_pgpass")
    ensure_pos = main.find("ensure_cluster")
    pgver_pos = main.find("PG_VERSION")
    assert save_pos != -1, "main() must call save_pgpass"
    assert ensure_pos != -1, "main() must call ensure_cluster"
    assert pgver_pos != -1, "main() must check PG_VERSION before writing passwords"
    assert pgver_pos < save_pos < ensure_pos, (
        "save_pgpass must run after the existing-cluster check and before "
        "ensure_cluster/initdb so a failed start still leaves a matching ~/.pgpass"
    )


def test_install_macos_save_pgpass_before_ensure_cluster_runtime(
    tmp_path: Path,
) -> None:
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    lib = _macos_lib_script(tmp_path)
    home = tmp_path / "home"
    tmpdir = tmp_path / "tmp"
    home.mkdir()
    tmpdir.mkdir()
    wrapper = tmp_path / "order.sh"
    wrapper.write_text(
        """
set -euo pipefail
export HOME="%s"
export TMPDIR="%s"
# shellcheck source=/dev/null
. "%s"
install_app() { printf '%%s\\n' "/Applications/Postgres.app"; }
bin_dir_of() { printf '%%s\\n' "/Applications/Postgres.app/Contents/Versions/16/bin"; }
choose_port() { printf '%%s\\n' "5433"; }
log_existing_postgres() { return 0; }
ORDER="$TMPDIR/call_order"
: > "$ORDER"
save_pgpass() { printf 'save_pgpass\\n' >> "$ORDER"; }
ensure_cluster() { printf 'ensure_cluster\\n' >> "$ORDER"; }
ensure_running() { printf 'ensure_running\\n' >> "$ORDER"; }
wait_ready() { printf 'wait_ready\\n' >> "$ORDER"; }
main
cat "$ORDER"
"""
        % (_sh_path(home), _sh_path(tmpdir), _sh_path(lib)),
        encoding="utf-8",
        newline="\n",
    )
    proc = _run_bash_script(wrapper, tmp_path)
    assert proc.returncode == 0, proc.stderr + proc.stdout
    order = [line for line in proc.stdout.splitlines() if line.strip()]
    assert "save_pgpass" in order
    assert "ensure_cluster" in order
    assert order.index("save_pgpass") < order.index("ensure_cluster"), order


def test_install_macos_existing_cluster_without_pgpass_errors() -> None:
    text = _read(INSTALL_MAC)
    main = _function_body(text, "main")
    assert "PG_VERSION" in main
    assert re.search(r"restore the ~/.pgpass", text)
    assert "remove the SQLplus data dir" in text
    assert re.search(r"\bexit 1\b", main)
    # Must not invent a new superuser password for an existing cluster.
    assert re.search(
        r'\[\[ -z "\$\{existing_super:-\}" \]\]',
        main,
    )


def test_install_macos_existing_cluster_without_pgpass_exits_nonzero(
    tmp_path: Path,
) -> None:
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    lib = _macos_lib_script(tmp_path)
    home = tmp_path / "home"
    tmpdir = tmp_path / "tmp"
    home.mkdir()
    tmpdir.mkdir()
    wrapper = tmp_path / "existing.sh"
    wrapper.write_text(
        """
set -euo pipefail
export HOME="%s"
export TMPDIR="%s"
# shellcheck source=/dev/null
. "%s"
install_app() { printf '%%s\\n' "/Applications/Postgres.app"; }
bin_dir_of() { printf '%%s\\n' "/Applications/Postgres.app/Contents/Versions/16/bin"; }
choose_port() { printf '%%s\\n' "5433"; }
log_existing_postgres() { return 0; }
ensure_cluster() { printf 'ENSURE_CLUSTER_CALLED\\n'; return 0; }
save_pgpass() { printf 'SAVE_PGPASS_CALLED\\n'; return 0; }
ensure_running() { printf 'ENSURE_RUNNING_CALLED\\n'; return 0; }
wait_ready() { printf 'WAIT_READY_CALLED\\n'; return 0; }
mkdir -p "$DATA_DIR"
printf '16\\n' > "$DATA_DIR/PG_VERSION"
main
"""
        % (_sh_path(home), _sh_path(tmpdir), _sh_path(lib)),
        encoding="utf-8",
        newline="\n",
    )
    proc = _run_bash_script(wrapper, tmp_path)
    combined = (proc.stderr or "") + (proc.stdout or "")
    assert proc.returncode != 0, combined
    assert "ERROR" in combined
    assert "var-16-sqlplus" in combined
    assert "restore" in combined and ".pgpass" in combined
    assert "remove" in combined and "data dir" in combined
    assert "ENSURE_CLUSTER_CALLED" not in combined
    assert "SAVE_PGPASS_CALLED" not in combined
    # Placeholder format only — never a generated password (gen_pw prefix Ab2).
    assert "Ab2" not in combined


def test_install_macos_pwfile_removed_on_initdb_failure_static() -> None:
    fn = _function_body(_read(INSTALL_MAC), "ensure_cluster")
    assert 'rm -f "$pwfile"' in fn
    has_trap = re.search(r"\btrap\b[\s\S]{0,80}pwfile", fn)
    has_if_initdb = re.search(r"\bif\b[\s\S]{0,120}initdb", fn)
    has_status = re.search(r"initdb_(ok|st|status)", fn)
    assert has_trap or has_if_initdb or has_status, (
        "initdb failure under set -e must still remove --pwfile "
        "(wrap initdb in if/status or trap; a bare initdb; rm is skipped)"
    )


def test_install_macos_pwfile_removed_on_initdb_failure(tmp_path: Path) -> None:
    bash = _bash_exe()
    if not bash:
        pytest.skip("bash not available")
    lib = _macos_lib_script(tmp_path)
    home = tmp_path / "home"
    tmpdir = tmp_path / "tmp"
    home.mkdir()
    tmpdir.mkdir()
    wrapper = tmp_path / "pwfile.sh"
    wrapper.write_text(
        """
set -euo pipefail
export HOME="%s"
export TMPDIR="%s"
# shellcheck source=/dev/null
. "%s"
DATA_DIR="$TMPDIR/pgdata-new"
BIN="$TMPDIR/emptybin"
mkdir -p "$BIN"
st=0
ensure_cluster "$BIN" 5433 "Ab2NotARealSecret" || st=$?
leftovers=0
for f in "$TMPDIR"/sqlplus-pw.*; do
  if [[ -e "$f" ]]; then
    leftovers=$((leftovers + 1))
  fi
done
printf 'status=%%s leftovers=%%s\\n' "$st" "$leftovers"
"""
        % (_sh_path(home), _sh_path(tmpdir), _sh_path(lib)),
        encoding="utf-8",
        newline="\n",
    )
    proc = _run_bash_script(wrapper, tmp_path)
    combined = (proc.stdout or "") + (proc.stderr or "")
    assert proc.returncode == 0, combined
    assert "leftovers=0" in proc.stdout, combined
    assert re.search(r"status=[1-9]", proc.stdout), combined
    assert "Ab2NotARealSecret" not in combined
