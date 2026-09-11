"""Parse and validate the machine-readable endpoint index in docs/API.md."""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ALLOWED_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE"}
CODE_RE = re.compile(r"^[0-9]{3}$")
ERROR_ITEM_RE = re.compile(r"^(?P<status>[0-9]{3})\s+(?P<name>[a-z][a-z0-9_]*)$")
ERROR_NAME_RE = re.compile(r"^[a-z][a-z0-9_]*$")
HEADING_RE = re.compile(r"^(?P<level>#{1,6})[ \t]+(?P<title>.*?)[ \t]*$")
PATH_RE = re.compile(
    r"^(?:/|/(?:[A-Za-z0-9._~-]+|\{[A-Za-z_][A-Za-z0-9_]*\})"
    r"(?:/(?:[A-Za-z0-9._~-]+|\{[A-Za-z_][A-Za-z0-9_]*\}))*/?)$"
)
SEPARATOR_RE = re.compile(r"^:?-{3,}:?$")
ENDPOINT_HEADERS = ["METHOD", "PATH", "Доступ", "Успех", "Ошибки"]


@dataclass(frozen=True)
class ErrorUse:
    """One HTTP status and error class referenced by an endpoint."""

    status: str
    error_class: str


@dataclass(frozen=True)
class Endpoint:
    """One row from the endpoint index."""

    method: str
    path: str
    access: str
    success: str
    errors: tuple[ErrorUse, ...]
    line: int


@dataclass(frozen=True)
class ErrorClass:
    """One row from the error-class table."""

    error_class: str
    status: str
    meaning: str
    line: int


@dataclass(frozen=True)
class MarkdownTable:
    """A Markdown table and its source locations."""

    headers: tuple[str, ...]
    rows: tuple[tuple[int, tuple[str, ...]], ...]
    line: int


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Parse and validate the endpoint index in an API contract."
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="validate the contract and print a short summary",
    )
    mode.add_argument(
        "--json",
        action="store_true",
        help="print the validated endpoint index as JSON",
    )
    parser.add_argument("document", type=Path)
    return parser.parse_args(argv)


def strip_code_span(value: str) -> str:
    value = value.strip()
    match = re.fullmatch(r"(`+)(.*?)\1", value)
    return match.group(2).strip() if match is not None else value


def split_markdown_row(line: str) -> tuple[str, ...] | None:
    """Split a Markdown row on unescaped pipes."""
    source = line.strip()
    if "|" not in source:
        return None

    cells: list[str] = []
    current: list[str] = []
    escaped = False
    ended_with_delimiter = False
    for char in source:
        if escaped:
            if char != "|":
                current.append("\\")
            current.append(char)
            escaped = False
            ended_with_delimiter = False
        elif char == "\\":
            escaped = True
            ended_with_delimiter = False
        elif char == "|":
            cells.append("".join(current).strip())
            current = []
            ended_with_delimiter = True
        else:
            current.append(char)
            ended_with_delimiter = False
    if escaped:
        current.append("\\")
    cells.append("".join(current).strip())

    if source.startswith("|"):
        cells.pop(0)
    if ended_with_delimiter:
        cells.pop()
    return tuple(cells) if len(cells) > 1 else None


def is_separator(cells: tuple[str, ...] | None) -> bool:
    return cells is not None and all(
        SEPARATOR_RE.fullmatch(cell.replace(" ", "")) is not None for cell in cells
    )


def find_section(
    lines: list[str], title: str, problems: list[str]
) -> tuple[int, int] | None:
    matches: list[int] = []
    for index, line in enumerate(lines):
        heading = HEADING_RE.fullmatch(line)
        if (
            heading is not None
            and len(heading.group("level")) == 2
            and heading.group("title") == title
        ):
            matches.append(index)
    if len(matches) != 1:
        problems.append(
            f"section '## {title}' must occur exactly once; found {len(matches)}"
        )
        return None

    start = matches[0] + 1
    end = len(lines)
    for index in range(start, len(lines)):
        heading = HEADING_RE.fullmatch(lines[index])
        if heading is not None and len(heading.group("level")) <= 2:
            end = index
            break
    return start, end


def find_tables(
    lines: list[str], start: int, end: int, problems: list[str]
) -> list[MarkdownTable]:
    tables: list[MarkdownTable] = []
    index = start
    while index + 1 < end:
        headers = split_markdown_row(lines[index])
        separator = split_markdown_row(lines[index + 1])
        if headers is None or not is_separator(separator):
            index += 1
            continue
        if len(headers) != len(separator or ()):
            problems.append(
                f"line {index + 2}: table separator has a different column count"
            )

        rows: list[tuple[int, tuple[str, ...]]] = []
        row_index = index + 2
        while row_index < end:
            cells = split_markdown_row(lines[row_index])
            if cells is None:
                break
            rows.append((row_index + 1, cells))
            row_index += 1
        tables.append(
            MarkdownTable(
                headers=tuple(strip_code_span(cell) for cell in headers),
                rows=tuple(rows),
                line=index + 1,
            )
        )
        index = row_index
    return tables


def one_table(
    lines: list[str], title: str, problems: list[str]
) -> MarkdownTable | None:
    section = find_section(lines, title, problems)
    if section is None:
        return None
    tables = find_tables(lines, *section, problems)
    if len(tables) != 1:
        problems.append(
            f"section '## {title}' must contain exactly one table; found {len(tables)}"
        )
        return None
    return tables[0]


def parse_error_uses(
    value: str, line: int, problems: list[str]
) -> tuple[ErrorUse, ...]:
    value = value.strip()
    if value in {"", "-", "—"}:
        return ()

    parsed: list[ErrorUse] = []
    for item in value.split(","):
        normalized = strip_code_span(item.strip())
        match = ERROR_ITEM_RE.fullmatch(normalized)
        if match is None:
            problems.append(
                f"line {line}: invalid error item {item.strip()!r}; "
                "expected '<3-digit-code> <error_class>'"
            )
            continue
        parsed.append(ErrorUse(match.group("status"), match.group("name")))
    return tuple(parsed)


def parse_endpoint_table(
    table: MarkdownTable | None, problems: list[str]
) -> list[Endpoint]:
    if table is None:
        return []
    if list(table.headers) != ENDPOINT_HEADERS:
        problems.append(
            f"line {table.line}: endpoint headers must be exactly "
            + " | ".join(ENDPOINT_HEADERS)
        )

    endpoints: list[Endpoint] = []
    for line, cells in table.rows:
        if len(cells) != len(ENDPOINT_HEADERS):
            problems.append(
                f"line {line}: endpoint row has {len(cells)} columns; expected 5"
            )
            continue
        method, path, access, success, errors = (
            strip_code_span(cell) for cell in cells
        )
        endpoints.append(
            Endpoint(
                method=method,
                path=path,
                access=access,
                success=success,
                errors=parse_error_uses(errors, line, problems),
                line=line,
            )
        )
    if not endpoints:
        problems.append("endpoint index has no data rows")
    return endpoints


def parse_error_table(
    table: MarkdownTable | None, problems: list[str]
) -> list[ErrorClass]:
    if table is None:
        return []
    if (
        len(table.headers) != 3
        or table.headers[0].lower() != "error_class"
        or "http" not in table.headers[1].lower()
    ):
        problems.append(
            f"line {table.line}: error table must have three columns beginning "
            "with 'error_class | HTTP'"
        )

    error_classes: list[ErrorClass] = []
    for line, cells in table.rows:
        if len(cells) != 3:
            problems.append(
                f"line {line}: error-class row has {len(cells)} columns; expected 3"
            )
            continue
        name, status, meaning = (strip_code_span(cell) for cell in cells)
        error_classes.append(ErrorClass(name, status, meaning, line))
    if not error_classes:
        problems.append("error-class table has no data rows")
    return error_classes


def validate(
    endpoints: list[Endpoint], error_classes: list[ErrorClass], problems: list[str]
) -> None:
    classes_by_name: dict[str, ErrorClass] = {}
    for item in error_classes:
        if ERROR_NAME_RE.fullmatch(item.error_class) is None:
            problems.append(
                f"line {item.line}: invalid error_class {item.error_class!r}"
            )
        if not CODE_RE.fullmatch(item.status):
            problems.append(
                f"line {item.line}: HTTP status {item.status!r} is not three digits"
            )
        if not item.meaning:
            problems.append(f"line {item.line}: error-class meaning is empty")
        previous = classes_by_name.get(item.error_class)
        if previous is not None:
            problems.append(
                f"line {item.line}: duplicate error_class {item.error_class!r}; "
                f"first declared on line {previous.line}"
            )
        else:
            classes_by_name[item.error_class] = item

    seen_endpoints: dict[tuple[str, str], int] = {}
    for endpoint in endpoints:
        if endpoint.method not in ALLOWED_METHODS:
            problems.append(
                f"line {endpoint.line}: unsupported method {endpoint.method!r}"
            )
        if PATH_RE.fullmatch(endpoint.path) is None:
            problems.append(
                f"line {endpoint.line}: invalid path template {endpoint.path!r}"
            )
        if not endpoint.access:
            problems.append(f"line {endpoint.line}: access cell is empty")
        if not CODE_RE.fullmatch(endpoint.success):
            problems.append(
                f"line {endpoint.line}: success code {endpoint.success!r} "
                "is not three digits"
            )

        key = (endpoint.method, endpoint.path)
        previous_line = seen_endpoints.get(key)
        if previous_line is not None:
            problems.append(
                f"line {endpoint.line}: duplicate endpoint "
                f"{endpoint.method} {endpoint.path}; first declared on line "
                f"{previous_line}"
            )
        else:
            seen_endpoints[key] = endpoint.line

        seen_errors: set[tuple[str, str]] = set()
        for error in endpoint.errors:
            if not CODE_RE.fullmatch(error.status):
                problems.append(
                    f"line {endpoint.line}: error code {error.status!r} "
                    "is not three digits"
                )
            pair = (error.status, error.error_class)
            if pair in seen_errors:
                problems.append(
                    f"line {endpoint.line}: duplicate error item "
                    f"{error.status} {error.error_class}"
                )
            seen_errors.add(pair)

            declaration = classes_by_name.get(error.error_class)
            if declaration is None:
                problems.append(
                    f"line {endpoint.line}: error_class "
                    f"{error.error_class!r} is not declared"
                )
            elif declaration.status != error.status:
                problems.append(
                    f"line {endpoint.line}: {error.error_class!r} uses HTTP "
                    f"{error.status}, but line {declaration.line} declares "
                    f"HTTP {declaration.status}"
                )


def parse_contract(
    markdown: str,
) -> tuple[list[Endpoint], list[ErrorClass], list[str]]:
    lines = markdown.splitlines()
    problems: list[str] = []
    endpoint_table = one_table(lines, "Индекс эндпоинтов", problems)
    error_table = one_table(lines, "Классы ошибок", problems)
    endpoints = parse_endpoint_table(endpoint_table, problems)
    error_classes = parse_error_table(error_table, problems)
    validate(endpoints, error_classes, problems)
    return endpoints, error_classes, problems


def as_json(endpoints: list[Endpoint], error_classes: list[ErrorClass]) -> str:
    payload = {
        "endpoints": [
            {
                "method": endpoint.method,
                "path": endpoint.path,
                "access": endpoint.access,
                "success": int(endpoint.success),
                "errors": [
                    {
                        "status": int(error.status),
                        "error_class": error.error_class,
                    }
                    for error in endpoint.errors
                ],
            }
            for endpoint in endpoints
        ],
        "error_classes": [
            {
                "error_class": item.error_class,
                "status": int(item.status),
                "meaning": item.meaning,
            }
            for item in error_classes
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        markdown = args.document.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        print(f"ERROR: cannot read {args.document}: {exc}", file=sys.stderr)
        return 2

    endpoints, error_classes, problems = parse_contract(markdown)
    if problems:
        for problem in problems:
            print(f"ERROR: {problem}", file=sys.stderr)
        print(f"FAILED: {len(problems)} problem(s)", file=sys.stderr)
        return 1

    if args.json:
        sys.stdout.write(as_json(endpoints, error_classes))
    else:
        print(f"OK: {len(endpoints)} endpoints, {len(error_classes)} error classes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
