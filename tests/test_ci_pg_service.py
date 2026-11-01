"""S14b2: tools/ci/pg_service.py, the PostgreSQL service of ci.yml."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "ci" / "pg_service.py"
PASSWORD = "pw-under-test-0123456789"


@pytest.fixture()
def service():
    spec = importlib.util.spec_from_file_location("pg_service_s14b2", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_hba_is_scram_for_every_role_database_and_address(service) -> None:
    rules = [line.split() for line in service.HBA_LINES]
    assert {rule[0] for rule in rules} == {"local", "host"}
    for rule in rules:
        assert rule[1:3] == ["all", "all"], rule
        assert rule[-1] == "scram-sha-256", rule
    host = next(rule for rule in rules if rule[0] == "host")
    # The client reaches the container through docker's bridge, not loopback.
    assert host == ["host", "all", "all", "all", "scram-sha-256"]


def test_hba_lines_pass_copy_text_format_unchanged(service) -> None:
    for line in service.HBA_LINES:
        assert not set(line) & {"\\", "\t", "\r", "\n"}, line


def test_secure_script_sets_the_password_from_the_environment(service) -> None:
    lines = service.secure_script().splitlines()
    assert lines[:4] == [
        "SET log_min_error_statement = panic;",
        "\\getenv pw SQLPLUS_CI_PG_PASSWORD",
        "ALTER ROLE postgres PASSWORD :'pw';",
        "\\unset pw",
    ]
    assert (
        "COPY (VALUES ('local all all scram-sha-256'), "
        "('host all all all scram-sha-256')) TO :'hba_file';"
    ) in lines
    script = "\n".join(lines)
    assert "WHERE error IS NULL AND auth_method = 'scram-sha-256') <> 2" in script
    assert "WHERE error IS NOT NULL OR auth_method <> 'scram-sha-256') THEN" in script
    assert script.index("RAISE EXCEPTION") < script.index("pg_reload_conf")
    assert lines[-1] == "SELECT pg_reload_conf();"
    assert "trust" not in script


def _recorder(calls: list, returncodes: list[int]):
    def run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, returncodes.pop(0))

    return run


def test_the_password_reaches_psql_only_in_its_environment(
    service, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list = []
    monkeypatch.setattr(service.subprocess, "run", _recorder(calls, [0]))
    monkeypatch.setenv("PGPASSWORD", "inherited")
    service.secure("psql", 5432, PASSWORD)
    [(command, kwargs)] = calls
    assert not any(PASSWORD in part for part in command)
    assert PASSWORD not in kwargs["input"]
    assert kwargs["env"]["SQLPLUS_CI_PG_PASSWORD"] == PASSWORD
    assert "PGPASSWORD" not in kwargs["env"]
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert command[:10] == [
        "psql",
        "-X",
        "-q",
        "-w",
        "-h",
        "localhost",
        "-p",
        "5432",
        "-U",
        "postgres",
    ]
    assert "ON_ERROR_STOP=1" in command and "VERBOSITY=terse" in command


def test_a_failed_switch_names_only_the_exit_code(
    service, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service.subprocess, "run", _recorder([], [3]))
    with pytest.raises(service.ServiceError, match=r"failed with exit 3$"):
        service.secure("psql", 5432, PASSWORD)


def test_require_scram_waits_for_the_reload(
    service, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list = []
    # Round one: the old rules still let a bare connection in.
    monkeypatch.setattr(service.subprocess, "run", _recorder(calls, [0, 0, 2, 0]))
    monkeypatch.setattr(service.time, "sleep", lambda seconds: None)
    service.require_scram("psql", 5432, timeout_s=60)
    assert len(calls) == 4
    bare = [kwargs["env"].get("PGPASSFILE") for _, kwargs in calls[::2]]
    assert all(bare) and bare[0] == bare[1]
    assert not Path(bare[0]).exists(), "the empty pgpass file is removed"
    assert all("PGPASSFILE" not in kwargs["env"] for _, kwargs in calls[1::2])


@pytest.mark.parametrize(
    ("returncodes", "message"),
    [
        ([0, 0], "without a password exit 0, with pgpass exit 0"),
        ([2, 2], "without a password exit 2, with pgpass exit 2"),
    ],
)
def test_require_scram_fails_when_trust_stays_or_the_password_fails(
    service, monkeypatch: pytest.MonkeyPatch, returncodes: list[int], message: str
) -> None:
    monkeypatch.setattr(service.subprocess, "run", _recorder([], returncodes))
    with pytest.raises(service.ServiceError, match=message):
        service.require_scram("psql", 5432, timeout_s=0)


def _stub_steps(service, monkeypatch: pytest.MonkeyPatch, pgpass: Path) -> list:
    order: list = []
    monkeypatch.setattr(service.nw, "pgpass_path", lambda: str(pgpass))
    monkeypatch.setattr(service.pg_matrix, "tool", lambda d, name: d + "/" + name)
    monkeypatch.setattr(
        service, "secure", lambda psql, port, pw: order.append(("secure", psql, pw))
    )
    monkeypatch.setattr(
        service, "require_scram", lambda psql, port: order.append(("require_scram",))
    )
    monkeypatch.setattr(
        service.pg_matrix,
        "init_roles",
        lambda psql, port, path: order.append(("init_roles", path)),
    )
    monkeypatch.setattr(
        service.pg_matrix, "northwind", lambda psql, port: order.append(("northwind",))
    )
    monkeypatch.setattr(
        service.pg_matrix,
        "verify",
        lambda psql, port, major: order.append(("verify", major)),
    )
    return order


def test_main_switches_to_scram_before_the_roles_and_never_prints_a_password(
    service,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pgpass = tmp_path / "pgpass"
    order = _stub_steps(service, monkeypatch, pgpass)
    monkeypatch.setattr(service, "client_major", lambda path: 16)
    assert service.main([]) == 0
    lines = pgpass.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 6, "three accounts on localhost and 127.0.0.1"
    superuser = service.pg_matrix.exact_password(
        str(pgpass), "localhost", 5432, "postgres", "*"
    )
    assert order == [
        ("secure", "/usr/lib/postgresql/16/bin/psql", superuser),
        ("require_scram",),
        ("init_roles", str(pgpass)),
        ("northwind",),
        ("verify", 16),
    ]
    out = capsys.readouterr()
    for line in lines:
        assert line.rsplit(":", 1)[1] not in out.out + out.err


@pytest.mark.parametrize(
    ("majors", "message"),
    [
        ({"psql": 16, "pg_dump": 15}, "pg_dump is PostgreSQL 15, not 16"),
        # Newer is refused too: BINDIR stands for the server's own binaries
        # (api/tests/test_secrets_recovery_s12.py).
        ({"psql": 17, "pg_dump": 16}, "psql is PostgreSQL 17, not 16"),
    ],
)
def test_a_client_of_another_major_stops_before_the_service(
    service,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    majors: dict[str, int],
    message: str,
) -> None:
    pgpass = tmp_path / "pgpass"
    order = _stub_steps(service, monkeypatch, pgpass)
    monkeypatch.setattr(
        service, "client_major", lambda path: majors[path.rsplit("/", 1)[1]]
    )
    assert service.main([]) == 1
    assert order == [] and not pgpass.exists()
    assert message in capsys.readouterr().err
