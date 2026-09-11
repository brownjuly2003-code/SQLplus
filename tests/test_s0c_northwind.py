"""Static contract tests for S0c Northwind fetch/amplify/verify (no live PostgreSQL)."""

from __future__ import annotations

import ast
import hashlib
import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
FETCH = ENV / "northwind_fetch.py"
BUILD = ENV / "build_northwind.py"
AMPLIFY = ENV / "northwind_amplify.sql"
LICENSE = ENV / "NORTHWIND_LICENSE.md"
VERIFY_ENV = ENV / "verify_env.py"
README = ENV / "README.md"
GITIGNORE = ROOT / ".gitignore"

PINNED_COMMIT = "cd0ef28d66369fbe177778e604e4be0f153c9e5c"
PINNED_SHA256 = "0ee30c01ba282f7194f38bf7f99cd6be0470b7ee5f67d0f7ca41fb058d735e0c"
PINNED_SIZE = 349810

EXPECTED_BUILD_COUNTS = {
    "northwind": {
        "orders": 830,
        "order_details": 2155,
        "customers": 91,
        "products": 77,
        "categories": 8,
    },
    "northwind_100k": {
        "orders": 830 * 47,
        "order_details": 2155 * 47,
        "customers": 91,
        "products": 77,
        "categories": 8,
    },
    "northwind_1m": {
        "orders": 830 * 465,
        "order_details": 2155 * 465,
        "customers": 91,
        "products": 77,
        "categories": 8,
    },
}

BUILD_LINE_RE = re.compile(
    r"^(northwind(?:_100k|_1m)?) elapsed_s=\d+(?:\.\d+)? "
    r"orders=(\d+) order_details=(\d+) customers=(\d+) products=(\d+) "
    r"categories=(\d+)$",
    re.M,
)
ISO_DATE_RE = re.compile(r"20\d{2}-\d{2}-\d{2}")
UTC_Z_RE = re.compile(r"20\d{2}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

STDLIB_TOP = {
    "__future__",
    "argparse",
    "hashlib",
    "os",
    "re",
    "shutil",
    "subprocess",
    "sys",
    "tempfile",
    "time",
    "urllib",
    "ssl",
    "typing",
    "pathlib",
    "json",
    "io",
    "textwrap",
    "errno",
}

S0B_CHECK_NAMES = (
    "server_version_num",
    "northwind_ro_select_1",
    "northwind_ro_select_probe",
    "northwind_ro_create_temp_denied",
    "northwind_ro_insert_probe_denied",
    "northwind_ro_create_table_denied",
    "northwind_ro_execute_denied",
    "northwind_ro_execute_new_denied",
    "assist_app_create_table",
    "assist_app_insert",
    "assist_app_select",
    "assist_app_drop",
    "northwind_ro_role_flags",
)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _readme_northwind_section() -> str:
    text = _read(README)
    assert re.search(r"(?m)^## Northwind\b", text)
    return text.split("## Northwind", 1)[1]


def _readme_windows_run() -> str:
    section = _readme_northwind_section()
    assert "### Прогон build + verify — Windows" in section
    win = section.split("### Прогон build + verify — Windows", 1)[1]
    win = win.split("### Прогон build + verify — iMac", 1)[0]
    # Live negative-control subsections are Windows evidence, but they
    # contain intentional FAIL lines and must not be scored as verify output.
    if "#### Отрицательный контроль" in win:
        win = win.split("#### Отрицательный контроль", 1)[0]
    return win


def _readme_imac_run() -> str:
    section = _readme_northwind_section()
    assert "### Прогон build + verify — iMac" in section
    return section.split("### Прогон build + verify — iMac", 1)[1]


def _parse_build_counts(block: str):
    found = {}
    for match in BUILD_LINE_RE.finditer(block):
        dbname = match.group(1)
        assert dbname not in found, "duplicate build line for %s" % dbname
        found[dbname] = {
            "orders": int(match.group(2)),
            "order_details": int(match.group(3)),
            "customers": int(match.group(4)),
            "products": int(match.group(5)),
            "categories": int(match.group(6)),
        }
    return found


def _assert_build_lines(block: str):
    found = _parse_build_counts(block)
    assert set(found) == set(EXPECTED_BUILD_COUNTS), "build lines %s" % sorted(found)
    for dbname, expected in EXPECTED_BUILD_COUNTS.items():
        pattern = re.compile(
            r"(?m)^%s elapsed_s=\d+(?:\.\d+)? orders=%d order_details=%d "
            r"customers=91 products=77 categories=8$"
            % (re.escape(dbname), expected["orders"], expected["order_details"])
        )
        matches = pattern.findall(block)
        assert len(matches) == 1, "expected one build line for %s, got %r" % (
            dbname,
            matches,
        )
        assert found[dbname] == expected
    return found


def _assert_evidence_markers(block: str, *, port: int, require_utc_z: bool) -> None:
    assert "iMac: pending orchestrator run" not in block
    assert "Вывод будет дописан" not in block
    assert "Ожидаемый вид вывода" not in block
    assert "FAIL " not in block
    assert not re.search(r"(?m)^FAIL\b", block)
    assert "SUMMARY: 37 passed, 0 failed" in block
    assert re.search(r"(?:--port %d|localhost:%d)\b" % (port, port), block)
    if require_utc_z:
        assert UTC_Z_RE.search(block), "missing UTC timestamp (...Z)"
    else:
        assert ISO_DATE_RE.search(block), "missing ISO date"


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
    return _load(FETCH, "northwind_fetch_s0c")


def _load_verify():
    return _load(VERIFY_ENV, "verify_env_s0c")


def _assert_python39(src: str, extra_ok=()):
    tree = ast.parse(src)
    allowed = STDLIB_TOP | set(extra_ok)
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Match), "match statement is 3.10+"
        if isinstance(node, ast.AnnAssign) and isinstance(node.annotation, ast.BinOp):
            assert not isinstance(node.annotation.op, ast.BitOr), (
                "X | Y annotation is 3.10+"
            )
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in allowed, "non-stdlib import %s" % alias.name
        if isinstance(node, ast.ImportFrom) and node.module:
            top = node.module.split(".", 1)[0]
            if node.level == 0:
                assert top in allowed, "non-stdlib import %s" % node.module


def test_deliverable_files_exist() -> None:
    for path in (FETCH, BUILD, AMPLIFY, LICENSE, VERIFY_ENV, README, GITIGNORE):
        assert path.is_file(), "missing %s" % path.relative_to(ROOT)


@pytest.mark.parametrize(
    "rel",
    [
        "env/northwind_fetch.py",
        "env/build_northwind.py",
        "env/northwind_amplify.sql",
        "env/verify_env.py",
        "env/NORTHWIND_LICENSE.md",
        "tests/test_s0c_northwind.py",
    ],
)
def test_lf_endings(rel: str) -> None:
    data = (ROOT / rel).read_bytes()
    assert b"\r\n" not in data, "%s contains CRLF" % rel
    assert b"\r" not in data, "%s contains CR"


def test_gitignore_ignores_env_data() -> None:
    text = _read(GITIGNORE)
    assert re.search(r"(?m)^env/data/$", text), ".gitignore must ignore env/data/"
    assert "env/northwind_fetch.py" not in text


def test_fetch_python39_and_stdlib() -> None:
    _assert_python39(_read(FETCH))


def test_build_python39_and_stdlib() -> None:
    _assert_python39(_read(BUILD), extra_ok=("northwind_fetch",))


def test_verify_env_still_python39_and_s0b_stdlib() -> None:
    """FALSE-REJECT CONTROL: S0b verify_env.py stays 3.9 / stdlib-only."""
    src = _read(VERIFY_ENV)
    tree = ast.parse(src)
    s0b_stdlib = {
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
    for node in ast.walk(tree):
        assert not isinstance(node, ast.Match)
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".", 1)[0]
                assert top in s0b_stdlib, "verify_env new import %s" % alias.name
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            top = node.module.split(".", 1)[0]
            assert top in s0b_stdlib, "verify_env new import %s" % node.module
    for name in S0B_CHECK_NAMES:
        assert name in src, "S0b check %s disappeared" % name


def test_pinned_source_constants() -> None:
    fetch = _load_fetch()
    assert fetch.PINNED_COMMIT == PINNED_COMMIT
    assert fetch.PINNED_SHA256 == PINNED_SHA256
    assert fetch.PINNED_SIZE == PINNED_SIZE
    assert PINNED_COMMIT in fetch.PINNED_URL
    assert fetch.PINNED_URL.startswith(
        "https://raw.githubusercontent.com/pthom/northwind_psql/"
    )
    assert fetch.PINNED_URL.endswith("/northwind.sql")
    assert fetch.ORDER_ID_STRIDE == 100000
    assert fetch.DATE_SHIFT_DAYS == 21
    assert fetch.DATE_CAP == "2026-06-30"
    assert fetch.BASE_COUNTS["orders"] == 830
    assert fetch.BASE_COUNTS["order_details"] == 2155
    assert fetch.BASE_COUNTS["customers"] == 91
    assert fetch.BASE_COUNTS["products"] == 77
    assert fetch.BASE_COUNTS["categories"] == 8
    assert fetch.FACTORS["northwind"] == 1
    assert fetch.FACTORS["northwind_100k"] == 47
    assert fetch.FACTORS["northwind_1m"] == 465
    assert fetch.expected_counts("northwind_100k")["order_details"] == 101285
    assert fetch.expected_counts("northwind_1m")["order_details"] == 1002075
    assert fetch.expected_counts("northwind_100k")["orders"] == 830 * 47
    assert fetch.expected_counts("northwind_1m")["orders"] == 830 * 465
    assert fetch.expected_counts("northwind")["customers"] == 91


def test_verify_env_counts_match_fetch() -> None:
    fetch = _load_fetch()
    verify = _load_verify()
    for dbname in ("northwind", "northwind_100k", "northwind_1m"):
        assert verify.expected_nw_counts(dbname) == fetch.expected_counts(dbname)


def test_sha256_file_and_verify_dump_mismatch(tmp_path: Path) -> None:
    fetch = _load_fetch()
    junk = tmp_path / "northwind.sql"
    junk.write_bytes(b"not-the-pinned-dump")
    digest = fetch.sha256_file(str(junk))
    assert digest != PINNED_SHA256
    assert digest == hashlib.sha256(b"not-the-pinned-dump").hexdigest()
    with pytest.raises(fetch.FetchError) as excinfo:
        fetch.verify_dump(str(junk))
    msg = str(excinfo.value)
    assert "SHA-256" in msg
    assert PINNED_SHA256 in msg


def test_ensure_dump_skips_when_hash_matches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = _load_fetch()
    payload = b"hello-northwind-skip"
    digest = hashlib.sha256(payload).hexdigest()
    monkeypatch.setattr(fetch, "PINNED_SHA256", digest)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    dest = data_dir / "northwind.sql"
    dest.write_bytes(payload)

    def _no_download(_dest):
        raise AssertionError("download_dump must not run when the hash matches")

    monkeypatch.setattr(fetch, "download_dump", _no_download)
    got = fetch.ensure_dump(str(data_dir))
    assert got == str(dest)
    assert dest.read_bytes() == payload


def test_ensure_dump_redownloads_on_mismatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = _load_fetch()
    good = b"good-pinned-bytes"
    digest = hashlib.sha256(good).hexdigest()
    monkeypatch.setattr(fetch, "PINNED_SHA256", digest)
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    dest = data_dir / "northwind.sql"
    dest.write_bytes(b"truncated-or-wrong")

    def _dl(path):
        with open(path, "wb") as fh:
            fh.write(good)

    monkeypatch.setattr(fetch, "download_dump", _dl)
    got = fetch.ensure_dump(str(data_dir))
    assert got == str(dest)
    assert dest.read_bytes() == good


def test_ensure_dump_refuses_when_download_hash_wrong(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = _load_fetch()
    data_dir = tmp_path / "data"
    data_dir.mkdir()

    def _dl(path):
        with open(path, "wb") as fh:
            fh.write(b"attacker-content")

    monkeypatch.setattr(fetch, "download_dump", _dl)
    with pytest.raises(fetch.FetchError) as excinfo:
        fetch.ensure_dump(str(data_dir))
    assert "SHA-256" in str(excinfo.value)
    leftover = data_dir / "northwind.sql"
    assert not leftover.exists()


def test_filter_dump_drops_default_with_oids() -> None:
    fetch = _load_fetch()
    text = (
        "SET statement_timeout = 0;\n"
        "SET default_with_oids = false;\n"
        "INSERT INTO orders VALUES (1);\n"
    )
    filtered = fetch.filter_dump_for_pg16(text)
    assert "default_with_oids" not in filtered
    assert "INSERT INTO orders VALUES (1);" in filtered
    assert "SET statement_timeout = 0;" in filtered


def test_validate_dbname_rejects_reserved() -> None:
    fetch = _load_fetch()
    fetch.validate_dbname("northwind_1m")
    fetch.validate_dbname("northwind")
    for name in ("postgres", "template0", "template1", "assist", "bad-name", "nw;drop"):
        with pytest.raises(fetch.FetchError):
            fetch.validate_dbname(name)


def test_fetch_cli_load_requires_db() -> None:
    fetch = _load_fetch()
    ns = fetch.parse_args([])
    assert ns.load is False
    assert ns.db is None
    assert ns.host == "localhost"
    assert ns.port == 5432
    with pytest.raises(SystemExit):
        fetch.parse_args(["--load"])
    loaded = fetch.parse_args(["--load", "--db", "northwind_100k", "--port", "5433"])
    assert loaded.load is True
    assert loaded.db == "northwind_100k"
    assert loaded.port == 5433


def test_widen_sql_uses_integer_and_restores_fk() -> None:
    fetch = _load_fetch()
    sql = fetch.WIDEN_SQL
    assert re.search(r"ALTER COLUMN\s+order_id\s+TYPE\s+integer", sql, re.I)
    assert "fk_order_details_orders" in sql or "confrelid" in sql
    assert re.search(r"DROP CONSTRAINT", sql, re.I)
    assert "smallint" not in sql.lower() or "int2" in sql.lower()


def test_amplify_sql_is_deterministic_and_parameterised() -> None:
    sql = _read(AMPLIFY)
    assert "-v factor=" in sql or "factor" in sql
    assert r"\if :{?factor}" in sql or ":{?factor}" in sql
    assert "100000" in sql
    assert re.search(r"k\s*\*\s*21", sql)
    assert "2026-06-30" in sql
    assert "generate_series" in sql.lower()
    assert "order_id < 100000" in sql.replace(" ", "") or "order_id < 100000" in sql
    assert not re.search(r"\brandom\s*\(", sql, re.I)
    assert not re.search(r"\bnow\s*\(", sql, re.I)
    assert not re.search(r"clock_timestamp\s*\(", sql, re.I)
    assert not re.search(r"(?i)INSERT INTO\s+customers\b", sql)
    assert not re.search(r"(?i)INSERT INTO\s+products\b", sql)
    assert not re.search(r"(?i)INSERT INTO\s+employees\b", sql)
    assert not re.search(r"(?i)INSERT INTO\s+shippers\b", sql)
    assert re.search(r"(?i)INSERT INTO\s+orders\b", sql)
    assert re.search(r"(?i)INSERT INTO\s+order_details\b", sql)
    assert "COUNT(*)" in sql.upper().replace(" ", "") or "COUNT(*)" in sql.upper()
    # psql does not interpolate :factor inside dollar-quoted DO bodies.
    for body in re.findall(r"DO \$[^$\s]+\$([\s\S]*?)\$[^$\s]+\$;", sql):
        assert ":factor" not in body
    assert "DROP CONSTRAINT" in sql.upper()
    assert "fk_order_details_orders" in sql


def test_license_origin_mspl_and_modifications() -> None:
    text = _read(LICENSE)
    assert "Microsoft Public License" in text
    assert "Ms-PL" in text
    assert "pthom/northwind_psql" in text
    assert PINNED_COMMIT in text
    assert PINNED_SHA256 in text
    assert "northwinddatabase.codeplex.com" in text
    assert "integer" in text.lower()
    assert "100000" in text
    assert "21" in text
    assert "northwind_100k" in text
    assert "northwind_1m" in text
    lowered = text.lower()
    assert "не входят в репозиторий" in lowered or "not distributed" in lowered
    assert "env/data" in text
    assert "default_with_oids" in text
    assert "order_id" in text


def test_s0b_cli_defaults_unchanged() -> None:
    """FALSE-REJECT CONTROL: invocation without --northwind stays the S0b CLI."""
    verify = _load_verify()
    ns = verify.parse_args([])
    assert ns.host == "localhost"
    assert ns.port == 5432
    assert ns.superuser == "postgres"
    assert ns.psql is None
    assert ns.northwind is False
    flagged = verify.parse_args(["--northwind", "--port", "5433"])
    assert flagged.northwind is True
    assert flagged.port == 5433


def test_verify_env_help_lists_northwind_and_s0b_flags() -> None:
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
    assert "--superuser" in proc.stdout
    assert "--northwind" in proc.stdout


def test_fetch_and_build_help_run() -> None:
    for path in (FETCH, BUILD):
        proc = subprocess.run(
            [sys.executable, str(path), "--help"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        assert proc.returncode == 0, path.name + " " + (proc.stderr or proc.stdout)
        assert "--port" in proc.stdout
        assert "--host" in proc.stdout


def test_readme_northwind_section() -> None:
    text = _read(README)
    assert re.search(r"(?m)^## Northwind\b", text)
    section = text.split("## Northwind", 1)[1]
    assert PINNED_COMMIT in section
    assert PINNED_SHA256 in section
    assert "349 810" in section or "349810" in section
    assert "build_northwind.py" in section
    assert "verify_env.py --northwind" in section or "verify_env.py --port" in section
    assert "--northwind" in section
    assert "python3" in section
    assert "--port 5433" in section
    assert "sqlplus_env" in section
    assert "northwind_fetch.py" in section
    assert "northwind_amplify.sql" in section
    assert "pg_grants_northwind.sql" in section
    assert "iMac: pending orchestrator run" not in section
    assert "Ожидаемый вид вывода" not in section
    # Do not treat the pre-existing PG14 port as the target.
    command_lines = [
        line
        for line in section.splitlines()
        if "python3" in line or "build_northwind" in line
    ]
    joined = "\n".join(command_lines)
    assert "55432" not in joined
    assert "5433" in joined


def test_readme_imac_northwind_output_is_real() -> None:
    imac = _readme_imac_run()
    _assert_evidence_markers(imac, port=5433, require_utc_z=True)
    _assert_build_lines(imac)


def test_readme_windows_northwind_output_is_real() -> None:
    win = _readme_windows_run()
    _assert_evidence_markers(win, port=5432, require_utc_z=False)
    _assert_build_lines(win)


def test_readme_windows_and_imac_counts_match() -> None:
    win = _parse_build_counts(_readme_windows_run())
    imac = _parse_build_counts(_readme_imac_run())
    assert win == imac
    assert win == EXPECTED_BUILD_COUNTS


def test_verify_northwind_check_names_are_stable() -> None:
    src = _read(VERIFY_ENV)
    for metric in (
        "orders",
        "order_details",
        "customers",
        "products",
        "categories",
        "orders_order_id_integer",
        "order_details_order_id_integer",
        "ro_select_all_tables",
        "ro_create_temp_denied",
        "ro_insert_denied",
        "ro_no_write_privileges",
    ):
        assert metric in src
    assert "northwind_100k" in src
    assert "northwind_1m" in src


def test_pgpass_password_prefers_exact_then_wildcard(tmp_path: Path) -> None:
    """FALSE-REJECT CONTROL: exact and wildcard pgpass lines still match."""
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(
        "localhost:5432:northwind:northwind_ro:secret-nw\n"
        "localhost:5432:*:postgres:secret-super\n",
        encoding="utf-8",
        newline="\n",
    )
    path = str(pgpass)
    got = fetch.read_pgpass_password(
        "localhost",
        5432,
        "northwind_ro",
        "northwind",
        path=path,
    )
    assert got == "secret-nw"
    super_pw = fetch.read_pgpass_password(
        "localhost",
        5432,
        "postgres",
        "postgres",
        path=path,
    )
    assert super_pw == "secret-super"
    missing = fetch.read_pgpass_password(
        "localhost",
        5433,
        "northwind_ro",
        "northwind",
        path=path,
    )
    assert missing is None
