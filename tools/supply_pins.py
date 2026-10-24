"""Export every public PyPI lock entry for advisory lookup, without installation."""

import argparse
import re
import sys
import tomllib
from pathlib import Path


def requirements(lock: Path) -> str:
    with lock.open("rb") as stream:
        data = tomllib.load(stream)
    if type(data["version"]) is not int or data["version"] != 1:
        raise ValueError("unsupported lock")
    pins = set()
    for package in data["package"]:
        source = package["source"]
        if source == {"editable": "."}:
            continue
        if source != {"registry": "https://pypi.org/simple"}:
            raise ValueError("unsupported source")
        name, version = package["name"], package["version"]
        # Exclude requirement options, URLs, whitespace, markers and line injection.
        if not isinstance(name, str) or not re.fullmatch(
            r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?", name
        ):
            raise ValueError("invalid name")
        if not isinstance(version, str) or not re.fullmatch(
            r"[0-9][A-Za-z0-9.!+_-]*", version
        ):
            raise ValueError("invalid version")
        pins.add(f"{name}=={version}")
    if not pins:
        raise ValueError("empty inventory")
    return "\n".join(sorted(pins)) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lock", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        content = requirements(args.lock)
        args.output.write_text(content, encoding="utf-8", newline="\n")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
        print("supply-pins: FAIL invalid or unsupported lock/output", file=sys.stderr)
        return 1
    print(f"supply-pins: PASS packages={len(content.splitlines())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
