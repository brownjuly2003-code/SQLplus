"""Confirming tests for S0c repair pass 1 (F-S0c-1 .. F-S0c-4)."""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ENV = ROOT / "env"
FETCH = ENV / "northwind_fetch.py"
AMPLIFY = ENV / "northwind_amplify.sql"
VERIFY_ENV = ENV / "verify_env.py"
README = ENV / "README.md"

REJECTED_DBNAMES = (
    "Assist",
    "ASSIST",
    "aSSist",
    "assist",
    "postgres",
    "Template1",
    "northwind-1m",
    "1abc",
    "a" * 64,
)

VALID_DBNAMES = (
    "northwind",
    "northwind_100k",
    "northwind_1m",
    "a" * 63,
)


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
    return _load(FETCH, "northwind_fetch_s0c_repair1")


def _load_verify():
    return _load(VERIFY_ENV, "verify_env_s0c_repair1")


def _capture_psql(mod, monkeypatch):
    calls = []

    def fake(*args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})
        return "", ""

    monkeypatch.setattr(mod, "run_psql", fake)
    return calls


# ---------------------------------------------------------------------------
# F-S0c-1 — reserved names, case, quoting
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", VALID_DBNAMES)
def test_fs0c1_valid_reference_names_still_accepted(name: str) -> None:
    """FALSE-REJECT CONTROL: previously valid lowercase names stay accepted."""
    fetch = _load_fetch()
    assert fetch.validate_dbname(name) == name


@pytest.mark.parametrize("name", REJECTED_DBNAMES)
def test_fs0c1_rejected_names_never_call_psql(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    with pytest.raises(fetch.FetchError):
        fetch.validate_dbname(name)
    with pytest.raises(fetch.FetchError):
        fetch.recreate_database("psql", "localhost", 5432, "postgres", name)
    assert calls == []


def test_fs0c1_assist_error_names_the_rule() -> None:
    fetch = _load_fetch()
    with pytest.raises(fetch.FetchError) as excinfo:
        fetch.validate_dbname("Assist")
    msg = str(excinfo.value)
    assert "Assist" in msg
    assert "a-z" in msg
    assert "NAMEDATALEN" in msg
    assert "folded" in msg.lower() or "fold" in msg.lower()

    with pytest.raises(fetch.FetchError) as excinfo:
        fetch.validate_dbname("assist")
    reserved_msg = str(excinfo.value)
    assert "assist" in reserved_msg
    assert "reserved" in reserved_msg.lower()


def test_fs0c1_does_not_lowercase_silently() -> None:
    fetch = _load_fetch()
    with pytest.raises(fetch.FetchError):
        fetch.validate_dbname("Assist")
    with pytest.raises(fetch.FetchError):
        fetch.validate_dbname("ASSIST")
    # Accepted names are returned unchanged, not folded.
    assert fetch.validate_dbname("northwind_1m") == "northwind_1m"


def test_fs0c1_recreate_quotes_ident_and_literal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    fetch.recreate_database("psql", "localhost", 5432, "postgres", "northwind_1m")
    assert len(calls) == 1
    sql = calls[0]["kwargs"].get("sql")
    if sql is None and len(calls[0]["args"]) >= 6:
        sql = calls[0]["args"][5]
    assert sql is not None
    assert 'DROP DATABASE IF EXISTS "northwind_1m"' in sql
    assert 'CREATE DATABASE "northwind_1m"' in sql
    assert "datname = 'northwind_1m'" in sql
    # Connection target stays the postgres maintenance db; -d argument
    # for CREATE is not the user-supplied name.
    dbname_arg = (
        calls[0]["kwargs"].get("dbname")
        if "dbname" in calls[0]["kwargs"]
        else calls[0]["args"][4]
    )
    assert dbname_arg == "postgres"


def test_fs0c1_main_assist_returns_1_without_psql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    monkeypatch.setattr(
        fetch,
        "ensure_dump",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("ensure_dump must not run for Assist")
        ),
    )
    monkeypatch.setattr(
        fetch,
        "find_psql",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("find_psql must not run for Assist")
        ),
    )
    rc = fetch.main(["--load", "--db", "Assist"])
    assert rc == 1
    assert calls == []


def test_fs0c1_main_assist_uppercase_no_psql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    monkeypatch.setattr(fetch, "ensure_dump", lambda *a, **k: "dummy.sql")
    monkeypatch.setattr(fetch, "find_psql", lambda *a, **k: "psql")
    rc = fetch.main(["--load", "--db", "ASSIST"])
    assert rc == 1
    assert calls == []


@pytest.mark.parametrize("name", ("assist\n", "northwind\n"))
def test_fs0c1_trailing_newline_refused_never_calls_psql(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    r"""`$` in re.match also matches before a trailing newline; `\Z` does not."""
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    with pytest.raises(fetch.FetchError) as excinfo:
        fetch.validate_dbname(name)
    assert "must match" in str(excinfo.value)
    with pytest.raises(fetch.FetchError):
        fetch.recreate_database("psql", "localhost", 5432, "postgres", name)
    assert calls == []


def test_fs0c1_main_trailing_newline_returns_1_without_psql(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetch = _load_fetch()
    calls = _capture_psql(fetch, monkeypatch)
    monkeypatch.setattr(
        fetch,
        "ensure_dump",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("ensure_dump must not run for names with a newline")
        ),
    )
    monkeypatch.setattr(
        fetch,
        "find_psql",
        lambda *a, **k: (_ for _ in ()).throw(
            AssertionError("find_psql must not run for names with a newline")
        ),
    )
    for name in ("assist\n", "northwind\n"):
        rc = fetch.main(["--load", "--db", name])
        assert rc == 1
    assert calls == []


# ---------------------------------------------------------------------------
# F-S0c-2 — catalog write-privilege check
# ---------------------------------------------------------------------------


def test_fs0c2_write_privileges_empty_is_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify()
    captured = []

    def fake(psql, host, port, user, dbname, sql=None, **kwargs):
        captured.append(sql)
        return "", ""

    monkeypatch.setattr(verify, "run_psql", fake)
    hits = verify._write_privileges(
        "psql", "localhost", 5432, "postgres", "northwind", "northwind_ro"
    )
    assert hits == []
    assert captured and captured[0] is not None
    sql = captured[0]
    assert "'northwind_ro'" in sql
    assert "has_any_column_privilege" in sql
    assert "has_table_privilege" in sql
    assert "has_sequence_privilege" in sql
    assert "has_schema_privilege" in sql
    assert "has_database_privilege" in sql

    reporter = verify.Reporter()
    reporter.ok("northwind_ro_insert_denied")
    verify._check_ro_no_write_privileges(
        "psql",
        "localhost",
        5432,
        "postgres",
        "northwind",
        "northwind_ro",
        reporter,
    )
    passed, failed = reporter.counts()
    assert passed == 2
    assert failed == 0
    names = [name for _ok, name, _reason in reporter._rows]
    assert names[-1] == "northwind_ro_no_write_privileges"


def test_fs0c2_orders_insert_fails_only_that_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verify = _load_verify()

    def fake(psql, host, port, user, dbname, sql=None, **kwargs):
        return "public.orders:INSERT\n", ""

    monkeypatch.setattr(verify, "run_psql", fake)
    hits = verify._write_privileges(
        "psql", "localhost", 5432, "postgres", "northwind", "northwind_ro"
    )
    assert hits == ["public.orders:INSERT"]

    reporter = verify.Reporter()
    reporter.ok("northwind_ro_insert_denied")
    reporter.ok("northwind_ro_create_temp_denied")
    verify._check_ro_no_write_privileges(
        "psql",
        "localhost",
        5432,
        "postgres",
        "northwind",
        "northwind_ro",
        reporter,
    )
    rows = reporter._rows
    assert rows[0][:2] == (True, "northwind_ro_insert_denied")
    assert rows[1][:2] == (True, "northwind_ro_create_temp_denied")
    assert rows[2][0] is False
    assert rows[2][1] == "northwind_ro_no_write_privileges"
    assert "public.orders:INSERT" in (rows[2][2] or "")
    passed, failed = reporter.counts()
    assert passed == 2
    assert failed == 1


def test_fs0c2_suffix_count_is_twelve() -> None:
    verify = _load_verify()
    assert "ro_no_write_privileges" in verify.NW_CHECK_SUFFIXES
    assert "ro_insert_denied" in verify.NW_CHECK_SUFFIXES
    assert len(verify.NW_CHECK_SUFFIXES) == 12
    assert len(verify.NW_DATABASES) * len(verify.NW_CHECK_SUFFIXES) + 1 == 37


# ---------------------------------------------------------------------------
# F-S0c-3 — amplify is one transaction
# ---------------------------------------------------------------------------


def test_fs0c3_amplify_sql_one_transaction() -> None:
    sql = AMPLIFY.read_text(encoding="utf-8")
    begins = list(re.finditer(r"(?im)^\s*BEGIN\s*;", sql))
    commits = list(re.finditer(r"(?im)^\s*COMMIT\s*;", sql))
    assert len(begins) == 1, "expected exactly one transaction BEGIN;"
    assert len(commits) == 1, "expected exactly one transaction COMMIT;"
    begin_at = begins[0].start()
    commit_at = commits[0].start()
    drop_at = sql.upper().find("DROP CONSTRAINT")
    assert drop_at != -1
    month_at = sql.find("$sqlplus_month_coverage$")
    assert month_at != -1
    assert begin_at < drop_at, "BEGIN; must precede DROP CONSTRAINT"
    assert month_at < commit_at, "COMMIT; must follow the last check"
    after_commit = sql[commit_at:]
    assert re.search(r"(?i)SELECT\s+'orders'", after_commit)
    assert "COUNT(*)" in after_commit.upper()


# ---------------------------------------------------------------------------
# F-S0c-4 — pgpass libpq escapes
# ---------------------------------------------------------------------------


ESCAPED_PW_LINE = "localhost:5432:*:postgres:abc\\:def\\\\ghi\n"
IPV6_HOST_LINE = "\\:\\:1:5432:*:postgres:secret\n"


def test_fs0c4_both_parsers_decode_colon_and_backslash(tmp_path: Path) -> None:
    """FALSE-REJECT CONTROL lives alongside: unescaped lines still match."""
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(ESCAPED_PW_LINE, encoding="utf-8", newline="\n")
    path = str(pgpass)
    assert (
        fetch.read_pgpass_password("localhost", 5432, "postgres", "postgres", path=path)
        == "abc:def\\ghi"
    )


def test_fs0c4_escaped_host_matches_decoded_value(tmp_path: Path) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    pgpass.write_text(IPV6_HOST_LINE, encoding="utf-8", newline="\n")
    path = str(pgpass)
    assert (
        fetch.read_pgpass_password("::1", 5432, "postgres", "postgres", path=path)
        == "secret"
    )


def test_fs0c4_unescaped_pgpass_still_accepted(tmp_path: Path) -> None:
    """FALSE-REJECT CONTROL: valid unescaped pgpass lines keep working."""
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


def test_fs0c4_upsert_roundtrip_keeps_escaped_form(tmp_path: Path) -> None:
    fetch = _load_fetch()
    pgpass = tmp_path / "pgpass.conf"
    original = (
        "localhost:5432:northwind:northwind_ro:abc\\:def\\\\ghi\n"
        "# keep this comment\n"
        "localhost:5432:otherdb:other_user:keepme\n"
    )
    pgpass.write_text(original, encoding="utf-8", newline="\n")
    fetch.upsert_northwind_ro_pgpass(
        "localhost", 5432, "northwind_100k", path=str(pgpass)
    )
    text = pgpass.read_text(encoding="utf-8")
    assert "localhost:5432:northwind:northwind_ro:abc\\:def\\\\ghi" in text
    assert "localhost:5432:northwind_100k:northwind_ro:abc\\:def\\\\ghi" in text
    assert "# keep this comment" in text
    assert "localhost:5432:otherdb:other_user:keepme" in text
    # Source northwind line stays byte-for-byte (splitlines round trip).
    lines = text.splitlines()
    assert "localhost:5432:northwind:northwind_ro:abc\\:def\\\\ghi" in lines
    assert "# keep this comment" in lines
    assert "localhost:5432:otherdb:other_user:keepme" in lines


def _both_splitters():
    fetch = _load_fetch()
    return (("northwind_fetch.split_pgpass_line", fetch.split_pgpass_line),)


def test_fs0c4_docstrings_name_libpq_rules() -> None:
    fetch = _load_fetch()
    doc = fetch.split_pgpass_line.__doc__
    assert doc is not None
    lowered = doc.lower()
    assert "first unescaped" in lowered
    assert "ignores the rest of the line" in lowered
    assert "kept literally" in lowered
    assert "line terminator" in lowered
    assert "no .strip()" in doc or "no str.strip" in lowered


def test_fs0c4_password_ends_at_first_unescaped_colon() -> None:
    line = "localhost:5432:*:postgres:abc:def extra"
    for label, split in _both_splitters():
        parts = split(line)
        assert len(parts) == 5, label
        assert parts[4] == "abc", label
        assert split("localhost:5432:*:postgres:abc\\:def:tail")[4] == "abc:def"


def test_fs0c4_trailing_backslash_kept_literally() -> None:
    line = "localhost:5432:*:postgres:abc\\"
    for label, split in _both_splitters():
        parts = split(line)
        assert parts[4] == "abc\\", label
        assert split(line + "\n")[4] == "abc\\", label


def test_fs0c4_only_line_terminator_removed_spaces_tabs_kept() -> None:
    line = "localhost:5432:*:postgres:ab c\tdef "
    for label, split in _both_splitters():
        assert split(line)[4] == "ab c\tdef ", label
        assert split(line + "\n")[4] == "ab c\tdef ", label
        assert split(line + "\r\n")[4] == "ab c\tdef ", label
        assert split(" localhost:5432:*:postgres:x")[0] == " localhost", label


def test_fs0c4_file_readers_skip_blank_and_hash_keep_whitespace(
    tmp_path: Path,
) -> None:
    fetch = _load_fetch()

    extra_colon = tmp_path / "pgpass-colon.conf"
    extra_colon.write_bytes(
        b"# localhost:5432:*:postgres:fromcomment\n"
        b"\n"
        b"localhost:5432:*:postgres:abc:ignored\n"
    )
    cpath = str(extra_colon)
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "postgres", "postgres", path=cpath
        )
        == "abc"
    )

    spaced = tmp_path / "pgpass-spaces.conf"
    spaced.write_bytes(b"localhost:5432:*:postgres: trail \n")
    spath = str(spaced)
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "postgres", "postgres", path=spath
        )
        == " trail "
    )

    only_trail = tmp_path / "pgpass-trail.conf"
    only_trail.write_bytes(b"localhost:5432:*:postgres:end\\\n")
    tpath = str(only_trail)
    assert (
        fetch.read_pgpass_password(
            "localhost", 5432, "postgres", "postgres", path=tpath
        )
        == "end\\"
    )


def _readme_windows_full() -> str:
    text = README.read_text(encoding="utf-8")
    section = text.split("## Northwind", 1)[1]
    win = section.split("### Прогон build + verify — Windows", 1)[1]
    return win.split("### Прогон build + verify — iMac", 1)[0]


def test_fs0c2_readme_records_write_priv_negative_control() -> None:
    win = _readme_windows_full()
    assert "nw_negctl_" in win
    assert "after grants: PASS (no write privileges)" in win
    assert "after GRANT INSERT ON t1: FAIL public.t1:INSERT" in win
    assert "after GRANT UPDATE (id) ON t2: FAIL public.t2:UPDATE" in win
    assert "northwind after negctl: PASS (grants did not leak)" in win
    assert "dropped nw_negctl_" in win


def test_fs0c3_readme_records_amplify_rerun() -> None:
    win = _readme_windows_full()
    assert "counts before: orders=39010 order_details=101285" in win
    assert "amplify exit: 3" in win
    assert "duplicate key" in win
    assert "pk_orders" in win
    assert "counts after: orders=39010 order_details=101285" in win
    assert "fk order_details -> orders: 1" in win
    assert "fk_order_details_orders" in win
