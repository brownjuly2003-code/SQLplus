"""Gate helper for web/ checks and focused tests.

Prepends the repository-local Node 24 (.tools/node-v24.*) to PATH when present,
so the Windows system Node 22 is never used; on other machines the PATH Node is
used as is.

    python tools/web_gate.py static            typecheck, format:check, api:check
    python tools/web_gate.py build             npm run build
    python tools/web_gate.py e2e [files...]    build, then Playwright: all specs or given *.spec.ts
    python tools/web_gate.py pytest [files...] focused API pytest on test_*.py only
"""

from __future__ import annotations

import fnmatch
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
PYTEST_PATTERNS = ("test_*.py", "*_test.py")


def node_env() -> dict[str, str]:
    env = dict(os.environ)
    local = sorted((ROOT / ".tools").glob("node-v24.*"))
    if local:
        env["PATH"] = str(local[-1]) + os.pathsep + env.get("PATH", "")
    return env


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> int:
    print("$ " + " ".join(cmd), flush=True)
    exe = shutil.which(cmd[0], path=(env or os.environ).get("PATH"))
    if exe is None:
        print("web_gate: %s not found on PATH" % cmd[0], flush=True)
        return 127
    return subprocess.call([exe, *cmd[1:]], cwd=cwd, env=env)


def npm(*scripts: str) -> int:
    env = node_env()
    for script in scripts:
        code = run(["npm", "run", script], WEB, env)
        if code:
            return code
    return 0


def web_relative(paths: list[str]) -> list[str]:
    out = []
    for raw in paths:
        path = raw.replace("\\", "/")
        if path.startswith("web/"):
            path = path[len("web/") :]
        if path.endswith(".spec.ts") and (WEB / path).is_file():
            out.append(path)
    return out


def e2e(paths: list[str]) -> int:
    paths = [path for path in paths if not path.startswith("--runner=")]
    specs = web_relative(paths)
    if paths and not specs:
        print("web_gate: no *.spec.ts among %s; nothing to run" % " ".join(paths))
        return 0
    code = run(["uv", "sync", "--directory", "api", "--frozen", "--inexact"], ROOT)
    if code:
        return code
    # Playwright serves web/dist through vite preview: rebuild first, or the
    # specs silently run against whatever bundle was built last.
    code = npm("build")
    if code:
        return code
    return run(["npx", "playwright", "test", *specs], WEB, node_env())


def focused_pytest(paths: list[str]) -> int:
    tests = [
        p
        for p in paths
        if any(fnmatch.fnmatch(Path(p).name, pat) for pat in PYTEST_PATTERNS)
    ]
    if not tests:
        print("web_gate: no test_*.py among %s; nothing to run" % " ".join(paths))
        return 0
    cmd = ["uv", "run", "--project", "api", "--frozen", "python", "-m", "pytest"]
    return run([*cmd, "-q", *tests], ROOT)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    command, rest = argv[0], argv[1:]
    if command == "static":
        code = run(["uv", "sync", "--directory", "api", "--frozen", "--inexact"], ROOT)
        if code:
            return code
        return npm("typecheck", "format:check", "api:check")
    if command == "build":
        return npm("build")
    if command == "e2e":
        return e2e(rest)
    if command == "pytest":
        return focused_pytest(rest)
    print("web_gate: unknown command %r" % command)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
