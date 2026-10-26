"""CLI contract for the repository secret scan: tracked files, history, allowlist."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools/secret_scan.py"

# Every credential is assembled at run time: the literal never sits in this file,
# so the scan of this repository does not report its own tests.
GITHUB = "gh" + "p_" + "Q7" * 18
OPENAI = "sk-" + "proj-" + "Zx9" * 12
ANTHROPIC = "sk-" + "ant-" + "api03-" + "Mn4" * 12
AWS = "AK" + "IA" + "Q2W3E4R5T6Y7U8I9"
SLACK = "xo" + "xb-" + "1234567890-" + "Ab" * 8
GOOGLE = "AI" + "za" + "Sy" + "B1c" * 11
STRIPE = "sk" + "_live_" + "Pq8" * 9
NPM = "np" + "m_" + "Rt5" * 12
PYPI = "pyp" + "i-" + "AgEIcHlwaS5vcmc" + "Lk3" * 18
XAI = "xa" + "i-" + "Vb6" * 15
ZAI = "0123456789abcdef" * 2 + "." + "Hj7Kl8Mn9Pq0Rs1T"
JWT = (
    "ey"
    + "J"
    + "hbGciOiJIUzI1NiJ9"
    + ".ey"
    + "J"
    + "zdWIiOiIxMjM0In0"
    + ".Sf1KxwRJ_dQssw5c"
)
PEM = (
    "-----BEGIN "
    + "OPENSSH PRIVATE KEY-----\nb3BlbnNzaA==\n-----END OPENSSH PRIVATE KEY-----"
)
DSN_MATCH = "postgresql://" + "app:" + "Hunter2-sentinel" + "@"
DSN = DSN_MATCH + "db.example.test/app"
SECRET_KEY = "SQLPLUS_" + "SECRET_KEY=" + "s2a1-sentinel-keyC9zS55i4KZ26sAtHJWAOYmhvVI"
TARGET_PASSWORD = "SQLPLUS_" + "TARGET_PASSWORD_SALES" + ": " + "Hunter2-sentinel"
SECRETS = [GITHUB, OPENAI, ANTHROPIC, AWS, SLACK, GOOGLE, STRIPE, NPM, PYPI, XAI, ZAI]
SECRETS += [JWT, PEM, DSN, SECRET_KEY, TARGET_PASSWORD]


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # No user or system git config: a global excludes file would hide fixtures.
    config = tmp_path / "gitconfig"
    config.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "t")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "t@example.test")
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "core.autocrlf", "false")
    (root / "README.md").write_text("clean\n", encoding="utf-8", newline="\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "init")
    return root


def put(root, name, content):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8", newline="\n")
    return path


def commit(root, message="change"):
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)


def scan(root, *args):
    return subprocess.run(
        [sys.executable, str(TOOL), "--root", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def fingerprint(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def assert_no_values(result, *values):
    output = result.stdout + result.stderr
    assert "Traceback" not in output
    for value in values:
        assert value not in output


def test_clean_repository_passes(repo):
    put(repo, "app.py", "token = os.environ['TOKEN']\n")
    commit(repo)
    result = scan(repo, "--history")
    assert result.returncode == 0, result.stderr
    assert result.stdout.startswith("secret-scan: PASS files=2 blobs=")
    assert "allowlisted=0" in result.stdout


@pytest.mark.parametrize(
    ("value", "rule"),
    [
        (GITHUB, "github-token"),
        ("gh" + "o_" + "Lp" * 18, "github-token"),
        ("github" + "_pat_" + "11ABCDEFG0" + "x" * 72, "github-token"),
        (OPENAI, "openai-key"),
        ("sk-" + "Ab1" * 16, "openai-key"),
        (ANTHROPIC, "anthropic-key"),
        (AWS, "aws-access-key-id"),
        (SLACK, "slack-token"),
        (
            "https://" + "hooks.slack.com/services/" + "T0001/B0002/" + "Xy" * 12,
            "slack-token",
        ),
        (GOOGLE, "google-api-key"),
        (STRIPE, "stripe-live-key"),
        (NPM, "npm-token"),
        (PYPI, "pypi-token"),
        (XAI, "xai-key"),
        (ZAI, "zai-api-key"),
        (JWT, "jwt"),
        (PEM, "private-key"),
        ("-----BEGIN " + "PRIVATE KEY-----", "private-key"),
        ("-----BEGIN " + "RSA PRIVATE KEY-----", "private-key"),
        ("-----BEGIN " + "EC PRIVATE KEY-----", "private-key"),
        ("-----BEGIN " + "ENCRYPTED PRIVATE KEY-----", "private-key"),
        ("-----BEGIN " + "PGP PRIVATE KEY BLOCK-----", "private-key"),
        (DSN, "url-credentials"),
        (
            "https://" + "deploy:" + "s3cr3t" + "@git.example.test/x.git",
            "url-credentials",
        ),
        ("redis://" + ":pa55word" + "@cache:6379", "url-credentials"),
        (SECRET_KEY, "sqlplus-env-secret"),
        ("export " + SECRET_KEY, "sqlplus-env-secret"),
        (TARGET_PASSWORD, "sqlplus-env-secret"),
        (
            "SQLPLUS_" + "TARGET_PASSWORD_HR='" + "Correct-Horse-9" + "'",
            "sqlplus-env-secret",
        ),
    ],
)
def test_each_rule_reports_location_without_the_value(repo, value, rule):
    put(repo, "src/config.txt", "first line\nkey: " + value + "\n")
    result = scan(repo)
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == "secret-scan: FAIL findings=1"
    location, found_rule, digest = lines[1].split()
    assert (location, found_rule) == ("src/config.txt:2", rule)
    assert len(digest) == 64 and set(digest) <= set("0123456789abcdef")
    assert_no_values(result, value)


@pytest.mark.parametrize(
    "text",
    [
        "postgresql://" + "app:{password}" + "@db/app",
        "postgresql://" + "app:${PGPASSWORD}" + "@db/app",
        "postgresql://" + "app:$PGPASSWORD" + "@db/app",
        "postgresql://" + "app:<password>" + "@db/app",
        "postgresql://" + "app:%s" + "@db/app",
        "postgresql://" + "app:***" + "@db/app",
        "https://" + "user@nl.example",
        "mailto:" + "user@example.test",
        "gh" + "p_" + "Q7" * 17,
        "sk-" + "ant-" + "short",
        "sk-" + "learn" + "-rate",
        "AK" + "IA" + "short",
        "SQLPLUS_" + "SECRET_KEY_VERSION=" + "2" * 12,
        "SQLPLUS_" + "SECRET_KEY=" + "<base64url key>",
        "SQLPLUS_" + "SECRET_KEY=" + "${SQLPLUS_KEY}",
        'SECRET_KEY_VAR = "SQLPLUS_' + 'SECRET_KEY"',
        'monkeypatch.setenv("SQLPLUS_' + 'SECRET_KEY", SENTINEL_SECRET_KEY)',
        "SQLPLUS_" + "TARGET_PASSWORD_",
        "-----BEGIN " + "CERTIFICATE-----",
        "-----BEGIN " + "PUBLIC KEY-----",
        "integrity sha512-" + "Q" * 86 + "==",
        "0123456789abcdef" * 4,
    ],
)
def test_near_misses_and_placeholders_pass(repo, text):
    put(repo, "src/config.txt", text + "\n")
    result = scan(repo)
    assert result.returncode == 0, result.stderr
    assert "files=2" in result.stdout


@pytest.mark.parametrize(
    "name",
    [
        ".env",
        "api/.env.local",
        "deploy/server.key",
        "deploy/client.p12",
        "deploy/client.pfx",
        "deploy/store.jks",
        "deploy/app.keystore",
        "ops/vault.kdbx",
        "ops/putty.ppk",
        "home/.ssh/id_rsa",
        "home/id_ed25519",
        "home/id_ecdsa",
        "home/.pgpass",
        "home/.netrc",
        "home/_netrc",
        "home/.pypirc",
        "Deploy/SERVER.KEY",
    ],
)
def test_secret_files_are_reported_by_name_even_when_binary(repo, name):
    put(repo, name, b"\x00\x01binary")
    result = scan(repo)
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == "secret-scan: FAIL findings=1"
    location, rule, digest = lines[1].split()
    assert (location, rule) == (name, "secret-file")
    assert digest == hashlib.sha256(name.encode("utf-8")).hexdigest()


@pytest.mark.parametrize(
    "name",
    [
        ".env.example",
        "api/.env.sample",
        ".env.template",
        "certs/ca.pem",
        "id_rsa.pub",
        "docs/key.md",
    ],
)
def test_example_env_public_keys_and_documents_pass(repo, name):
    put(repo, name, "placeholder\n")
    result = scan(repo)
    assert result.returncode == 0, result.stderr


def test_binary_content_is_not_scanned(repo):
    put(repo, "blob.bin", b"\x00" + GITHUB.encode())
    result = scan(repo)
    assert result.returncode == 0, result.stderr


def test_untracked_files_count_and_ignored_files_do_not(repo):
    put(repo, ".gitignore", "local/\n")
    put(repo, "local/notes.txt", GITHUB + "\n")
    put(repo, "draft.txt", "x\n" + OPENAI + "\n")
    result = scan(repo)
    assert result.returncode == 1
    assert result.stderr.splitlines()[1].split()[:2] == ["draft.txt:2", "openai-key"]
    assert "local/notes.txt" not in result.stderr
    assert_no_values(result, GITHUB, OPENAI)


def test_deleted_tracked_file_is_skipped(repo):
    put(repo, "gone.txt", "clean\n")
    commit(repo)
    (repo / "gone.txt").unlink()
    result = scan(repo)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges")
def test_symlinks_are_not_followed_out_of_the_tree(repo, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text(GITHUB + "\n", encoding="utf-8")
    (repo / "link.txt").symlink_to(outside)
    (repo / "zero").symlink_to("/dev/zero")
    commit(repo)
    result = scan(repo, "--history")
    assert result.returncode == 0, result.stderr
    assert "files=1 " in result.stdout


def test_all_findings_are_listed_sorted(repo):
    put(repo, "b.txt", "\n".join(SECRETS) + "\n")
    put(repo, "a.txt", "one " + OPENAI + " two " + GITHUB + " " + GITHUB + "\n")
    result = scan(repo)
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == f"secret-scan: FAIL findings={len(SECRETS) + 2}"
    findings = [line.split()[:2] for line in lines[1:]]
    assert findings[:2] == [["a.txt:1", "github-token"], ["a.txt:1", "openai-key"]]
    numbers = [int(location.split(":")[1]) for location, _ in findings[2:]]
    assert numbers == sorted(numbers) and numbers[-1] > 9
    assert {rule for _, rule in findings[2:]} >= {"jwt", "private-key", "zai-api-key"}
    assert_no_values(result, *SECRETS)


def test_history_finds_a_removed_secret_and_the_tree_does_not(repo):
    put(repo, "old.txt", "a\nb\n" + DSN + "\n")
    commit(repo, "add")
    put(repo, "old.txt", "a\nb\n")
    commit(repo, "remove")
    assert scan(repo).returncode == 0
    result = scan(repo, "--history")
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == "secret-scan: FAIL findings=1"
    parts = lines[1].split()
    assert parts[:2] == ["old.txt:3", "url-credentials"]
    assert parts[2] == fingerprint(DSN_MATCH)
    assert parts[3] == "blob" and len(parts[4]) == 12
    assert_no_values(result, DSN)


def test_history_reports_tracked_secret_once(repo):
    put(repo, "cfg.txt", AWS + "\n")
    commit(repo)
    result = scan(repo, "--history")
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "secret-scan: FAIL findings=1",
        f"cfg.txt:1 aws-access-key-id {fingerprint(AWS)}",
    ]


def test_history_scans_other_branches_and_commit_messages(repo):
    git(repo, "checkout", "-q", "-b", "side")
    put(repo, "side.txt", XAI + "\n")
    commit(repo)
    git(repo, "checkout", "-q", "main")
    put(repo, "note.txt", "clean\n")
    commit(repo, "fix\n\nused " + STRIPE + " to test")
    result = scan(repo, "--history")
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[0] == "secret-scan: FAIL findings=2"
    rules = sorted(line.split()[1] for line in lines[1:])
    assert rules == ["stripe-live-key", "xai-key"]
    commit_line = next(line for line in lines[1:] if "stripe" in line)
    location = commit_line.split()[0]
    assert location.startswith("commit:") and location.endswith(":3")
    assert len(location.split(":")[1]) == 12
    assert_no_values(result, XAI, STRIPE)


def test_history_finds_a_secret_only_a_merge_resolution_added(repo):
    put(repo, "c.txt", "base\n")
    commit(repo)
    git(repo, "checkout", "-q", "-b", "side")
    put(repo, "c.txt", "side\n")
    commit(repo)
    git(repo, "checkout", "-q", "main")
    put(repo, "c.txt", "main\n")
    commit(repo)
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "side"], capture_output=True)
    put(repo, "c.txt", "resolved\n" + NPM + "\n")
    commit(repo, "merge")
    put(repo, "c.txt", "resolved\n")
    commit(repo)
    git(repo, "branch", "-D", "side")
    result = scan(repo, "--history")
    assert result.returncode == 1
    assert result.stderr.splitlines()[1].split()[:2] == ["c.txt:2", "npm-token"]


def test_history_skips_submodule_entries(repo):
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, check=True
    ).stdout.decode()
    entry = f"160000,{head.strip()[::-1]},vendor/lib"
    git(repo, "update-index", "--add", "--cacheinfo", entry)
    git(repo, "commit", "-q", "-m", "gitlink")
    result = scan(repo, "--history")
    assert result.returncode == 0, result.stderr


def test_history_secret_file_by_name(repo):
    put(repo, "deploy/server.key", b"\x00key")
    commit(repo)
    digest = hashlib.sha256(b"deploy/server.key").hexdigest()
    tracked = scan(repo, "--history")
    assert tracked.stderr.splitlines()[1:] == [
        f"deploy/server.key secret-file {digest}"
    ]
    (repo / "deploy/server.key").unlink()
    commit(repo)
    result = scan(repo, "--history")
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert lines[1:] == [f"deploy/server.key secret-file {digest} history"]


def allowlist(tmp_path, entries, **extra):
    path = tmp_path / "allow.json"
    path.write_text(
        json.dumps({"version": 1, "allow": entries, **extra}),
        encoding="utf-8",
        newline="\n",
    )
    return path


def test_allowlisted_fingerprint_passes_in_tree_and_history(repo, tmp_path):
    put(repo, "tests/conf.py", DSN + "\n")
    commit(repo)
    allow = allowlist(
        tmp_path,
        [{"rule": "url-credentials", "sha256": fingerprint(DSN_MATCH), "reason": "x"}],
    )
    for args in ([], ["--history"]):
        result = scan(repo, "--allowlist", str(allow), *args)
        assert result.returncode == 0, result.stderr
        assert "allowlisted=1" in result.stdout


def test_allowlist_matches_rule_and_value_not_only_value(repo, tmp_path):
    put(repo, "a.txt", DSN + "\n" + GITHUB + "\n")
    allow = allowlist(
        tmp_path,
        [{"rule": "github-token", "sha256": fingerprint(DSN_MATCH), "reason": "x"}],
    )
    result = scan(repo, "--allowlist", str(allow))
    assert result.returncode == 1
    assert result.stderr.splitlines()[0] == "secret-scan: FAIL findings=2"


def test_stale_allowlist_entry_fails_history_run_only(repo, tmp_path):
    allow = allowlist(
        tmp_path,
        [{"rule": "jwt", "sha256": fingerprint(JWT), "reason": "removed fixture"}],
    )
    assert scan(repo, "--allowlist", str(allow)).returncode == 0
    result = scan(repo, "--history", "--allowlist", str(allow))
    assert result.returncode == 1
    assert result.stderr.splitlines() == [
        "secret-scan: FAIL stale allowlist entries=1",
        f"jwt {fingerprint(JWT)}",
    ]


@pytest.mark.parametrize(
    "content",
    [
        "",
        "[]",
        "{",
        '{"version": 1}',
        '{"version": 2, "allow": []}',
        '{"version": true, "allow": []}',
        '{"version": 1.0, "allow": []}',
        '{"version": 1, "allow": [], "extra": 1}',
        '{"version": 1, "version": 1, "allow": []}',
        '{"version": 1, "allow": {}}',
        '{"version": 1, "allow": ["x"]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "' + "a" * 64 + '"}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "a" * 64
        + '", "reason": " "}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "A" * 64
        + '", "reason": "r"}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "a" * 63
        + '", "reason": "r"}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "a" * 65
        + '", "reason": "r"}]}',
        '{"version": 1, "allow": [{"rule": "private-sentinel", "sha256": "'
        + "a" * 64
        + '", "reason": "r"}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "a" * 64
        + '", "reason": "r", "path": "x"}]}',
        '{"version": 1, "allow": [{"rule": "jwt", "sha256": "'
        + "a" * 64
        + '", "reason": "r"}, {"rule": "jwt", "sha256": "'
        + "a" * 64
        + '", "reason": "again"}]}',
        "private-sentinel",
    ],
)
def test_invalid_allowlist_fails_without_echo(repo, tmp_path, content):
    path = tmp_path / "allow.json"
    path.write_text(content, encoding="utf-8")
    result = scan(repo, "--allowlist", str(path))
    assert result.returncode == 1
    assert result.stderr == "secret-scan: FAIL invalid repository or allowlist\n"
    assert result.stdout == ""


def test_missing_allowlist_and_non_repository_fail(repo, tmp_path):
    result = scan(repo, "--allowlist", str(tmp_path / "absent.json"))
    assert result.returncode == 1
    assert result.stderr == "secret-scan: FAIL invalid repository or allowlist\n"
    plain = tmp_path / "plain"
    plain.mkdir()
    (repo / "sub").mkdir()
    for root in (plain, repo / "sub"):
        for args in ([], ["--history"]):
            result = scan(root, *args)
            assert result.returncode == 1
            assert (
                result.stderr == "secret-scan: FAIL invalid repository or allowlist\n"
            )


def test_control_characters_in_paths_are_escaped(repo):
    # Windows forbids the character in a file name: the blob enters the index only.
    blob = subprocess.run(
        ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
        input=(AWS + "\n").encode(),
        capture_output=True,
        check=True,
    ).stdout.decode()
    entry = f"100644,{blob.strip()},we\u0007ird\nname.txt"
    git(
        repo,
        "-c",
        "core.protectNTFS=false",
        "update-index",
        "--add",
        "--cacheinfo",
        entry,
    )
    git(repo, "commit", "-q", "-m", "odd name")
    result = scan(repo, "--history")
    assert result.returncode == 1
    lines = result.stderr.splitlines()
    assert len(lines) == 2
    assert lines[1].split()[:2] == ["we\\x07ird\\x0aname.txt:1", "aws-access-key-id"]


def test_spaces_in_paths_keep_one_token(repo):
    put(repo, "my notes.txt", AWS + "\n")
    result = scan(repo)
    assert result.returncode == 1
    assert result.stderr.splitlines()[1].split()[:2] == [
        "my\\x20notes.txt:1",
        "aws-access-key-id",
    ]


def test_crlf_and_utf8_lines_are_counted(repo):
    put(repo, "w.txt", b"\xd0\x90\r\n\xff\xfe\r\n" + AWS.encode() + b"\r\n")
    result = scan(repo)
    assert result.returncode == 1
    assert result.stderr.splitlines()[1].split()[0] == "w.txt:3"
