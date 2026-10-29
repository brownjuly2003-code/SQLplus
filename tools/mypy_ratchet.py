"""Ratchet for the mypy errors of api/src (S14b2).

The baseline counts errors per (file, error code) without line numbers, so
code that only moves does not change it. The check fails when a pair is new
or has more errors than the baseline. It passes when counts drop and names
the pairs whose counts can shrink. `--update` rewrites the baseline only
downward: with a new or increased pair it changes nothing.

mypy runs in the api environment of the lock plus one pinned mypy
(`uv run --frozen --with mypy==X`), so the lock stays as it is. The version
is the one the baseline records. `--platform linux` gives the CI result on
Windows too.

Exit codes: 0 pass, 1 a pair above the baseline, 2 mypy or the baseline
cannot be read.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASELINE = ROOT / "tools" / "mypy_baseline.json"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+$")
CODE_RE = re.compile(r"^[a-z][a-z0-9-]*$")
# mypy runs in api/ and reports paths from there; the baseline keeps them
# from the repository root.
PREFIX = "api/"
MYPY_ARGS = (
    "--output",
    "json",
    "--platform",
    "linux",
    "--python-version",
    "3.13",
    "src",
)
UPDATE_HINT = "python tools/mypy_ratchet.py --update"

Pair = tuple[str, str]


class RatchetError(Exception):
    """mypy output or the baseline cannot be trusted (exit 2)."""


def mypy_command(version: str) -> list[str]:
    return [
        "uv",
        "run",
        "--directory",
        str(ROOT / "api"),
        "--frozen",
        "--with",
        f"mypy=={version}",
        "mypy",
        *MYPY_ARGS,
    ]


def run_mypy(version: str) -> tuple[int, str]:
    proc = subprocess.run(
        mypy_command(version),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    # 0: no errors, 1: errors found; anything else is a crash or bad usage.
    if proc.returncode not in (0, 1):
        tail = " | ".join(proc.stderr.strip().splitlines()[-5:])
        raise RatchetError(f"mypy exited {proc.returncode}: {tail}")
    return proc.returncode, proc.stdout


def parse_errors(output: str) -> list[tuple[Pair, str]]:
    """(path, code) and a printable line for every error of mypy's JSON lines."""
    errors: list[tuple[Pair, str]] = []
    for number, line in enumerate(output.splitlines(), 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            raise RatchetError(f"mypy output line {number} is not JSON") from None
        if (
            not isinstance(item, dict)
            or not isinstance(item.get("file"), str)
            or not isinstance(item.get("severity"), str)
        ):
            raise RatchetError(f"mypy output line {number} is not an error record")
        if item["severity"] != "error":
            continue
        path = PREFIX + item["file"].replace("\\", "/")
        code = item.get("code") or "none"
        if not isinstance(code, str):
            raise RatchetError(f"mypy output line {number} has a bad error code")
        text = f"{path}:{item.get('line')}: {item.get('message')} [{code}]"
        errors.append(((path, code), text))
    return errors


def load_baseline(path: Path) -> tuple[str, Counter[Pair]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RatchetError(f"cannot read the baseline {path.name}: {exc}") from None
    if not isinstance(data, dict) or set(data) != {"mypy", "errors"}:
        raise RatchetError("the baseline must have exactly the keys mypy and errors")
    version = data["mypy"]
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise RatchetError("the baseline mypy version must be an exact X.Y.Z")
    errors = data["errors"]
    if not isinstance(errors, dict):
        raise RatchetError("the baseline errors must be an object")
    counts: Counter[Pair] = Counter()
    for file, codes in errors.items():
        if not file.startswith(PREFIX) or not isinstance(codes, dict) or not codes:
            raise RatchetError(f"bad baseline entry for {file!r}")
        for code, count in codes.items():
            if not CODE_RE.fullmatch(code) or type(count) is not int or count < 1:
                raise RatchetError(f"bad baseline count for {file!r} [{code}]")
            counts[(file, code)] = count
    return version, counts


def dump_baseline(version: str, counts: Counter[Pair]) -> str:
    errors: dict[str, dict[str, int]] = {}
    for (file, code), count in sorted(counts.items()):
        if count > 0:
            errors.setdefault(file, {})[code] = count
    data = {"mypy": version, "errors": errors}
    return json.dumps(data, indent=2, sort_keys=True) + "\n"


def compare(
    baseline: Counter[Pair], current: Counter[Pair]
) -> tuple[list[tuple[Pair, int, int]], list[tuple[Pair, int, int]]]:
    """Pairs above the baseline and pairs below it: (pair, baseline, now)."""
    grown = [
        (pair, baseline[pair], count)
        for pair, count in sorted(current.items())
        if count > baseline[pair]
    ]
    shrunk = [
        (pair, count, current[pair])
        for pair, count in sorted(baseline.items())
        if current[pair] < count
    ]
    return grown, shrunk


def _pair(pair: Pair) -> str:
    return f"{pair[0]} [{pair[1]}]"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fail on new or increased mypy errors per (file, error code)."
    )
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument(
        "--mypy-output",
        type=Path,
        help="read mypy --output json lines from this file instead of running mypy",
    )
    parser.add_argument(
        "--update",
        action="store_true",
        help="lower the baseline to the current counts; never raises a count",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        version, baseline = load_baseline(args.baseline)
        if args.mypy_output is not None:
            errors = parse_errors(args.mypy_output.read_text(encoding="utf-8"))
        else:
            returncode, output = run_mypy(version)
            errors = parse_errors(output)
            if (returncode == 1) != bool(errors):
                raise RatchetError(
                    f"mypy exited {returncode} with {len(errors)} errors in its output"
                )
    except (RatchetError, OSError) as exc:
        print(f"ERROR mypy ratchet: {exc}", file=sys.stderr)
        return 2
    current: Counter[Pair] = Counter(pair for pair, _ in errors)
    grown, shrunk = compare(baseline, current)
    total, before = sum(current.values()), sum(baseline.values())
    if grown:
        print(
            f"FAIL mypy ratchet (mypy=={version}): {len(grown)} pair(s) above the baseline"
        )
        for pair, was, now in grown:
            print(f"  {_pair(pair)}: {now} (baseline {was})")
        print("errors of those pairs:")
        wanted = {pair for pair, _, _ in grown}
        for pair, text in errors:
            if pair in wanted:
                print(f"  {text}")
        if args.update:
            print("the baseline is not changed: --update never raises a count")
        return 1
    if args.update:
        if shrunk:
            with open(args.baseline, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(dump_baseline(version, current))
            print(f"baseline updated: {before} -> {total} errors")
            for pair, was, now in shrunk:
                print(f"  {_pair(pair)}: {was} -> {now}")
        else:
            print(f"baseline unchanged: {total} errors")
        return 0
    print(
        f"PASS mypy ratchet (mypy=={version}): {total} errors in "
        f"{len(+current)} pairs, baseline {before}"
    )
    if shrunk:
        print(f"the baseline can shrink ({UPDATE_HINT}):")
        for pair, was, now in shrunk:
            print(f"  {_pair(pair)}: {now} (baseline {was})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
