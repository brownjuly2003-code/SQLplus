"""Confirming tests for S0b repair pass 3 (F-S0b-15)."""

from __future__ import annotations

import os
import re
import subprocess
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "env" / "README.md"

DUMMY_SUPER = "FakeSuperPw_ABC"
DUMMY_ASSIST = "FakeAssistPw_DEF"
DUMMY_RO = "FakeRoPw_GHI"
DUMMY_PASSWORDS = (DUMMY_SUPER, DUMMY_ASSIST, DUMMY_RO)

_PROCESS_APIS = ("Popen", "call", "check_call", "check_output")


class _FakeRun(object):
    def __init__(self, returncode=1):
        self.returncode = returncode
        self.calls = []

    def __call__(self, *args, **kwargs):
        argv = args[0] if args else kwargs.get("args")
        env = kwargs.get("env")
        if env is None and len(args) >= 2:
            env = args[1]
        self.calls.append({"argv": argv, "env": env, "kwargs": kwargs})
        return types.SimpleNamespace(
            returncode=self.returncode,
            stdout="",
            stderr="",
        )


def _fail_process_api(name):
    def _fail(*args, **kwargs):
        raise AssertionError(
            "unit test must not spawn a process via subprocess.%s" % name
        )

    return _fail


def _fail_os_api(name):
    def _fail(*args, **kwargs):
        raise AssertionError("unit test must not spawn a process via os.%s" % name)

    return _fail


def _install_no_spawn(monkeypatch, fake_run):
    """Patch the real subprocess/os process APIs. README does `import subprocess`."""
    monkeypatch.setattr(subprocess, "run", fake_run)
    for name in _PROCESS_APIS:
        monkeypatch.setattr(subprocess, name, _fail_process_api(name))
    monkeypatch.setattr(os, "system", _fail_os_api("system"))
    monkeypatch.setattr(os, "popen", _fail_os_api("popen"))


def _assert_no_dummy_passwords(*chunks):
    blob = " ".join("" if part is None else str(part) for part in chunks)
    for secret in DUMMY_PASSWORDS:
        assert secret not in blob


def _assert_psql_argv(argv):
    assert argv, "fake_run was not called with psql argv"
    assert isinstance(argv, (list, tuple))
    exe = str(argv[0]).replace("\\", "/").lower()
    assert (
        exe.endswith("/psql") or exe.endswith("psql.exe") or exe.endswith("/psql.exe")
    )


def _windows_how_to_block():
    text = README.read_text(encoding="utf-8")
    parts = text.split("### Windows", 1)
    assert len(parts) == 2, "README missing ### Windows section"
    return parts[1].split("### iMac", 1)[0]


def _imac_how_to_block():
    text = README.read_text(encoding="utf-8")
    parts = text.split("### iMac", 1)
    assert len(parts) == 2, "README missing ### iMac section"
    return parts[1].split("## Старт", 1)[0]


def _extract_windows_python_init(block):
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


def _extract_imac_python_init(block):
    match = re.search(r"python3 - <<'PY'\r?\n(.*)\r?\nPY", block, re.S)
    assert match, "iMac how-to missing python3 heredoc"
    return match.group(1)


def _write_win_pgpass(tmp_path):
    pgdir = tmp_path / "postgresql"
    pgdir.mkdir()
    (pgdir / "pgpass.conf").write_text(
        "localhost:5432:*:postgres:%s\n"
        "localhost:5432:assist:assist_app:%s\n"
        "localhost:5432:northwind:northwind_ro:%s\n"
        % (DUMMY_SUPER, DUMMY_ASSIST, DUMMY_RO),
        encoding="utf-8",
    )


def _write_imac_pgpass(home, port="5433"):
    (home / ".pgpass").write_text(
        "localhost:%s:*:postgres:%s\n"
        "localhost:%s:assist:assist_app:%s\n"
        "localhost:%s:northwind:northwind_ro:%s\n"
        % (port, DUMMY_SUPER, port, DUMMY_ASSIST, port, DUMMY_RO),
        encoding="utf-8",
    )


def test_fs0b15_ns_stub_is_overwritten_by_import_subprocess(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """README `import subprocess` rebinds ns; only a module-level patch intercepts."""
    recorder = _FakeRun()
    stub_calls = []

    def stub_run(*args, **kwargs):
        stub_calls.append(1)
        return types.SimpleNamespace(returncode=1)

    _install_no_spawn(monkeypatch, recorder)
    ns = {
        "__name__": "sqlplus_fs0b15_rebind",
        "subprocess": types.SimpleNamespace(run=stub_run),
    }
    exec(
        compile(
            "import subprocess\nsubprocess.run(['psql', '-c', 'SELECT 1'])\n",
            "<fs0b15-rebind>",
            "exec",
        ),
        ns,
        ns,
    )
    assert ns["subprocess"] is subprocess
    assert stub_calls == []
    assert recorder.calls, "fake_run on the real subprocess module was not called"
    assert recorder.calls[0]["argv"] == ["psql", "-c", "SELECT 1"]


def test_fs0b15_real_process_apis_fail_the_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorder = _FakeRun()
    _install_no_spawn(monkeypatch, recorder)
    with pytest.raises(AssertionError, match="subprocess.Popen"):
        subprocess.Popen(["psql"])
    with pytest.raises(AssertionError, match="subprocess.check_call"):
        subprocess.check_call(["psql"])
    with pytest.raises(AssertionError, match="subprocess.check_output"):
        subprocess.check_output(["psql"])
    with pytest.raises(AssertionError, match="subprocess.call"):
        subprocess.call(["psql"])
    with pytest.raises(AssertionError, match="os.system"):
        os.system("psql")
    assert recorder.calls == []


def test_fs0b15_windows_readme_init_uses_module_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _extract_windows_python_init(_windows_how_to_block())
    assert "import subprocess" in code
    _write_win_pgpass(tmp_path)
    monkeypatch.setenv("APPDATA", str(tmp_path))
    recorder = _FakeRun(returncode=7)
    _install_no_spawn(monkeypatch, recorder)
    ns = {"__name__": "sqlplus_readme_win_init"}
    with pytest.raises(SystemExit) as excinfo:
        exec(compile(code, "<readme-windows-init>", "exec"), ns, ns)
    assert excinfo.value.code not in (0, None)
    assert ns["subprocess"] is subprocess
    assert recorder.calls, "fake_run was not called; snippet used a real process API"
    argv = recorder.calls[0]["argv"]
    _assert_psql_argv(argv)
    assert "assist_pw=" + DUMMY_ASSIST in argv
    assert "ro_pw=" + DUMMY_RO in argv
    captured = capsys.readouterr()
    _assert_no_dummy_passwords(
        captured.out,
        captured.err,
        excinfo.value,
        getattr(excinfo.value, "code", ""),
    )


def test_fs0b15_imac_readme_init_uses_module_patch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = _extract_imac_python_init(_imac_how_to_block())
    assert "import subprocess" in code
    home = tmp_path / "home"
    home.mkdir()
    _write_imac_pgpass(home)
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
    recorder = _FakeRun(returncode=7)
    _install_no_spawn(monkeypatch, recorder)
    ns = {"__name__": "sqlplus_readme_imac_init"}
    with pytest.raises(SystemExit) as excinfo:
        exec(compile(code, "<readme-imac-init>", "exec"), ns, ns)
    assert excinfo.value.code not in (0, None)
    assert ns["subprocess"] is subprocess
    assert recorder.calls, "fake_run was not called; snippet used a real process API"
    argv = recorder.calls[0]["argv"]
    _assert_psql_argv(argv)
    assert str(psql_path) == argv[0] or Path(argv[0]) == psql_path
    assert "assist_pw=" + DUMMY_ASSIST in argv
    assert "ro_pw=" + DUMMY_RO in argv
    captured = capsys.readouterr()
    _assert_no_dummy_passwords(
        captured.out,
        captured.err,
        excinfo.value,
        getattr(excinfo.value, "code", ""),
    )
