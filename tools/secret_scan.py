"""Scan the repository for credentials (Python 3.11+; standard library only).

Tracked and untracked, non-ignored files of the work tree are scanned by default;
`--history` adds every blob, path and commit message reachable from any ref.
A finding names its location, rule and SHA-256 of the match, never the match.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import threading
from pathlib import Path

# Each rule is a recognizable credential format; every match contains one of its
# `hints`, so the common file skips the expression. Generic assignments such as
# `password = "..."` are not detected (`docs/SECURITY.md` §9).
RULES = {
    "private-key": (
        (b"PRIVATE KEY",),
        rb"-----BEGIN (?:(?:RSA|DSA|EC|OPENSSH|ENCRYPTED|PGP) )?PRIVATE KEY(?: BLOCK)?-----",
    ),
    "aws-access-key-id": (
        (b"AKIA", b"ASIA", b"ABIA", b"ACCA"),
        rb"\b(?:AKIA|ASIA|ABIA|ACCA)[0-9A-Z]{16}\b",
    ),
    "github-token": (
        (b"gh", b"github_pat_"),
        rb"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})",
    ),
    "openai-key": (
        (b"sk-",),
        rb"\bsk-(?!ant-)(?:(?:proj|svcacct|admin)-)?[A-Za-z0-9_-]{32,}",
    ),
    "anthropic-key": ((b"sk-ant-",), rb"\bsk-ant-[A-Za-z0-9_-]{32,}"),
    "slack-token": (
        (b"xox", b"hooks.slack.com"),
        rb"\bxox[abposr]-[A-Za-z0-9-]{10,}"
        rb"|https://hooks\.slack\.com/services/[A-Za-z0-9_/]{20,}",
    ),
    "google-api-key": ((b"AIza",), rb"\bAIza[0-9A-Za-z_-]{35}(?![0-9A-Za-z_-])"),
    "stripe-live-key": ((b"_live_",), rb"\b[rs]k_live_[0-9A-Za-z]{24,}"),
    "npm-token": ((b"npm_",), rb"\bnpm_[A-Za-z0-9]{36}(?![A-Za-z0-9])"),
    "pypi-token": ((b"pypi-",), rb"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}"),
    "xai-key": ((b"xai-",), rb"\bxai-[A-Za-z0-9]{40,}"),
    "zai-api-key": ((b".",), rb"\b[0-9a-f]{32}\.[A-Za-z0-9]{16}\b"),
    "jwt": (
        (b"eyJ",),
        rb"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
    ),
    # A password that is only a template placeholder is not a credential.
    "url-credentials": (
        (b"://",),
        rb"\b[A-Za-z][A-Za-z0-9+.-]{1,20}://[^\s/:@\"'<>]{0,64}:"
        rb"(?!(?:\{[^}@]*\}|\$\{[^}@]*\}|\$[A-Za-z_][A-Za-z0-9_]*|%s|\*+)@)"
        rb"[^\s/@\"'<>]{1,128}@",
    ),
    "sqlplus-env-secret": (
        (b"SQLPLUS_",),
        rb"\bSQLPLUS_(?:SECRET_KEY|TARGET_PASSWORD_[A-Z0-9_]+)\s*[:=]\s*[\"']?"
        rb"[^\s\"'$<{]{8,}",
    ),
}
COMPILED = {
    name: (hints, re.compile(pattern)) for name, (hints, pattern) in RULES.items()
}
SECRET_FILE = "secret-file"
RULE_NAMES = frozenset(RULES) | {SECRET_FILE}
SECRET_SUFFIXES = (".key", ".p12", ".pfx", ".jks", ".keystore", ".kdbx", ".ppk")
SECRET_NAMES = {
    "id_rsa",
    "id_dsa",
    "id_ecdsa",
    "id_ed25519",
    ".pgpass",
    ".netrc",
    "_netrc",
    ".pypirc",
}
ENV_EXAMPLES = {".env.example", ".env.sample", ".env.template"}
SHA256 = re.compile(r"[0-9a-f]{64}")


class Invalid(Exception):
    """Repository or allowlist cannot be read; the message never names inputs."""


def git(root: Path, *args: str, stdin: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        input=stdin,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise Invalid
    return result.stdout


def show(path: str) -> str:
    # Whitespace and control characters would split or forge an output line.
    return "".join(
        ch
        if ch.isprintable() and not ch.isspace()
        else f"\\x{ord(ch):02x}"
        if ord(ch) < 256
        else f"\\u{ord(ch):04x}"
        for ch in path
    )


def secret_file(path: str) -> bool:
    name = path.rsplit("/", 1)[-1].lower()
    if name == ".env" or (name.startswith(".env.") and name not in ENV_EXAMPLES):
        return True
    return name in SECRET_NAMES or name.endswith(SECRET_SUFFIXES)


def digest(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def matches(data: bytes):
    """Yield (line, rule, sha256) for every credential in a text blob."""
    if b"\0" in data[:8000]:
        return
    for rule, (hints, expression) in COMPILED.items():
        if not any(hint in data for hint in hints):
            continue
        for found in expression.finditer(data):
            line = data.count(b"\n", 0, found.start()) + 1
            yield line, rule, digest(found.group())


def read_allowlist(path: Path) -> dict[tuple[str, str], str]:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise Invalid
            result[key] = value
        return result

    try:
        data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    except (OSError, ValueError) as error:
        raise Invalid from error
    if not isinstance(data, dict) or set(data) != {"version", "allow"}:
        raise Invalid
    if type(data["version"]) is not int or data["version"] != 1:
        raise Invalid
    if not isinstance(data["allow"], list):
        raise Invalid
    allowed = {}
    for entry in data["allow"]:
        if not isinstance(entry, dict) or set(entry) != {"rule", "sha256", "reason"}:
            raise Invalid
        rule, sha, reason = entry["rule"], entry["sha256"], entry["reason"]
        if rule not in RULE_NAMES or not isinstance(sha, str):
            raise Invalid
        if not SHA256.fullmatch(sha) or not isinstance(reason, str):
            raise Invalid
        if not reason.strip() or (rule, sha) in allowed:
            raise Invalid
        allowed[(rule, sha)] = reason
    return allowed


def paths(raw: bytes) -> list[str]:
    return [
        item.decode("utf-8", "surrogateescape") for item in raw.split(b"\0") if item
    ]


def scan_tree(root: Path, findings: dict) -> int:
    count = 0
    listed = git(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    for path in sorted(set(paths(listed))):
        file = root / path
        # A link is not followed out of the tree; `--history` scans its target text.
        if file.is_symlink() or not file.is_file():
            continue
        count += 1
        if secret_file(path):
            key = (
                0,
                path,
                0,
                SECRET_FILE,
                digest(path.encode("utf-8", "surrogateescape")),
            )
            findings[key] = ""
        for line, rule, sha in matches(file.read_bytes()):
            findings[(0, path, line, rule, sha)] = ""
    return count


def history_changes(root: Path) -> tuple[dict[str, str], set[str]]:
    """Every blob of any ref, merges included, with the first path it had."""
    raw = git(
        root,
        "log",
        "--all",
        "-m",
        "--no-renames",
        "--raw",
        "-z",
        "--no-abbrev",
        "--format=",
    )
    blobs: dict[str, str] = {}
    names: set[str] = set()
    tokens = raw.split(b"\0")
    index = 0
    while index < len(tokens):
        meta = tokens[index].lstrip(b"\n").split()
        index += 1
        if not meta or not meta[0].startswith(b":"):
            continue
        if len(meta) != 5 or index >= len(tokens):
            raise Invalid
        path = tokens[index].decode("utf-8", "surrogateescape")
        index += 1
        names.add(path)
        # Deletions carry the zero id, submodules a commit: neither is a blob here.
        if meta[1] in (b"100644", b"100755", b"120000"):
            blobs.setdefault(meta[3].decode(), path)
    return blobs, names


def objects(root: Path, shas: list[str]):
    """Stream (sha, content) through one `git cat-file --batch` process."""
    process = subprocess.Popen(
        ["git", "-C", str(root), "cat-file", "--batch"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    def feed():
        try:
            process.stdin.write("".join(sha + "\n" for sha in shas).encode())
            process.stdin.close()
        except OSError:
            pass  # git exited early; the reader reports the repository as invalid

    writer = threading.Thread(target=feed, daemon=True)
    writer.start()
    try:
        for sha in shas:
            header = process.stdout.readline().split()
            if len(header) != 3 or header[0].decode() != sha:
                raise Invalid
            size = int(header[2])
            content = process.stdout.read(size)
            process.stdout.read(1)
            yield sha, content
    finally:
        process.stdout.close()
        writer.join()
        if process.wait() != 0:
            raise Invalid


def scan_history(root: Path, findings: dict) -> tuple[int, int]:
    # A finding the work tree already reported keeps its tree location only.
    blobs, names = history_changes(root)
    for path in names:
        if secret_file(path):
            sha = digest(path.encode("utf-8", "surrogateescape"))
            findings.setdefault((0, path, 0, SECRET_FILE, sha), "history")
    for sha, content in objects(root, sorted(blobs)):
        for line, rule, value in matches(content):
            findings.setdefault((0, blobs[sha], line, rule, value), "blob " + sha[:12])
    commits = sorted(set(git(root, "rev-list", "--all").decode().split()))
    for sha, content in objects(root, commits):
        _, _, message = content.partition(b"\n\n")
        for line, rule, value in matches(message):
            findings[(1, "commit:" + sha[:12], line, rule, value)] = ""
    return len(blobs), len(commits)


def location(kind: int, path: str, line: int) -> str:
    if kind == 1:
        return f"{path}:{line}"
    return show(path) if line == 0 else f"{show(path)}:{line}"


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, default=Path(__file__).resolve().parents[1]
    )
    parser.add_argument("--history", action="store_true", help="Also scan every ref")
    parser.add_argument(
        "--allowlist", type=Path, help="Reviewed rule and SHA-256 pairs"
    )
    args = parser.parse_args()
    findings: dict[tuple, str] = {}
    try:
        allowed = read_allowlist(args.allowlist) if args.allowlist else {}
        if git(args.root, "rev-parse", "--show-prefix").strip():
            raise Invalid
        files = scan_tree(args.root, findings)
        blobs, commits = scan_history(args.root, findings) if args.history else (0, 0)
    except (Invalid, OSError, ValueError, IndexError):
        print("secret-scan: FAIL invalid repository or allowlist", file=sys.stderr)
        return 1
    used = {(rule, sha) for (_, _, _, rule, sha) in findings if (rule, sha) in allowed}
    open_findings = sorted(key for key in findings if (key[3], key[4]) not in allowed)
    if open_findings:
        print(f"secret-scan: FAIL findings={len(open_findings)}", file=sys.stderr)
        for key in open_findings:
            kind, path, line, rule, sha = key
            suffix = f" {findings[key]}" if findings[key] else ""
            print(f"{location(kind, path, line)} {rule} {sha}{suffix}", file=sys.stderr)
        return 1
    stale = sorted(set(allowed) - used) if args.history else []
    if stale:
        print(
            f"secret-scan: FAIL stale allowlist entries={len(stale)}", file=sys.stderr
        )
        for rule, sha in stale:
            print(f"{rule} {sha}", file=sys.stderr)
        return 1
    scope = f" blobs={blobs} commits={commits}" if args.history else ""
    allowlisted = len(findings) - len(open_findings)
    print(f"secret-scan: PASS files={files}{scope} allowlisted={allowlisted}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
