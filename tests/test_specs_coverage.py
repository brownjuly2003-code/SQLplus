"""Coverage and structure tests for durable capability specs."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ACCEPTANCE = ROOT / "docs" / "ACCEPTANCE.md"
SECURITY = ROOT / "docs" / "SECURITY.md"
SPECS_DIR = ROOT / "docs" / "specs"
SPECS_INDEX = ROOT / "docs" / "SPECS_INDEX.md"

UX_HEADING_RE = re.compile(r"^### (UX-\d+)\b", re.M)
UI_HEADING_RE = re.compile(r"^### (UI-\d+)\b", re.M)
METRIC_RE = re.compile(r"\b(M-[A-Z][A-Z0-9-]*)\b")
SEC_RE = re.compile(r"\b(SEC-[A-Z0-9]+-\d+)\b")
SI_TABLE_RE = re.compile(r"^\| (SI-\d+) \|", re.M)
ID_TOKEN_RE = re.compile(
    r"\b(?:UX-\d+|UI-\d+|M-[A-Z][A-Z0-9-]*|SEC-[A-Z0-9]+-\d+|SI-\d+)\b"
)
REQ_RE = re.compile(r"^##\s+Requirement:\s*(.+?)\s*$", re.M)
SCENARIO_RE = re.compile(r"^###\s+Scenario:\s*(.+?)\s*$", re.M)
HEADING_RE = re.compile(r"^#{2,3} ", re.M)
GIVEN_RE = re.compile(r"\b(GIVEN|Given|ДАНО)\b")
WHEN_RE = re.compile(r"\b(WHEN|When|КОГДА)\b")
THEN_RE = re.compile(r"\b(THEN|Then|ТОГДА)\b")
SPEC_FILE_RE = re.compile(r"docs/specs/[a-z0-9-]+\.md")

VALID_SPEC = (
    "# Capability: demo\n\n"
    "## Requirement: r\n"
    "SHALL.\n\n"
    "### Scenario: s\n"
    "- **GIVEN** a\n"
    "- **WHEN** b\n"
    "- **THEN** HTTP 200 and error_class absent\n"
)


def _section_between(text: str, start: str, end: str) -> str:
    heading = re.compile(rf"^{re.escape(start)}.*$", re.M)
    match = heading.search(text)
    if match is None:
        return ""
    rest = text[match.start() :]
    stop = re.compile(rf"^{re.escape(end)}.*$", re.M)
    found = stop.search(rest, 1)
    return rest if found is None else rest[: found.start()]


def extract_universe(acceptance: str, security: str) -> dict[str, frozenset[str]]:
    metrics_src = _section_between(acceptance, "## 7.", "## 9.")
    si_src = _section_between(security, "## 4.", "## 5.")
    return {
        "UX": frozenset(UX_HEADING_RE.findall(acceptance)),
        "UI": frozenset(UI_HEADING_RE.findall(acceptance)),
        "M": frozenset(METRIC_RE.findall(metrics_src)),
        "SEC": frozenset(SEC_RE.findall(security)),
        "SI": frozenset(SI_TABLE_RE.findall(si_src)),
    }


def universe_ids(groups: dict[str, frozenset[str]]) -> frozenset[str]:
    ids: set[str] = set()
    for group in groups.values():
        ids.update(group)
    return frozenset(ids)


def scenario_blocks(text: str) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    for match in SCENARIO_RE.finditer(text):
        nxt = HEADING_RE.search(text, match.end())
        end = nxt.start() if nxt is not None else len(text)
        blocks.append((match.group(1), text[match.start() : end]))
    return blocks


def ids_in(text: str) -> set[str]:
    return set(ID_TOKEN_RE.findall(text))


def spec_paths() -> list[Path]:
    return sorted(path for path in SPECS_DIR.glob("*.md") if path.is_file())


def rel_spec(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def structural_problems(rel: str, text: str) -> list[str]:
    problems: list[str] = []
    if not text.startswith("# Capability:"):
        problems.append(f"{rel}: does not start with `# Capability:`")
    marks = [(match.start(), match.group(1)) for match in REQ_RE.finditer(text)]
    if not marks:
        problems.append(f"{rel}: no `## Requirement:` heading")
        return problems
    seen: dict[str, int] = {}
    for index, (pos, title) in enumerate(marks):
        end = marks[index + 1][0] if index + 1 < len(marks) else len(text)
        body = text[pos:end]
        key = title.strip().lower()
        line_no = text[:pos].count("\n") + 1
        if key in seen:
            problems.append(
                f"{rel}:{line_no}: duplicate requirement title {title!r} "
                f"(also line {seen[key]})"
            )
        seen[key] = line_no
        scenarios = [
            (match.start(), match.group(1)) for match in SCENARIO_RE.finditer(body)
        ]
        if not scenarios:
            problems.append(
                f"{rel}:{line_no}: requirement {title!r} has no `### Scenario:`"
            )
            continue
        for s_index, (spos, stitle) in enumerate(scenarios):
            send = (
                scenarios[s_index + 1][0] if s_index + 1 < len(scenarios) else len(body)
            )
            sbody = body[spos:send]
            missing = [
                name
                for name, ok in (
                    ("GIVEN", GIVEN_RE.search(sbody)),
                    ("WHEN", WHEN_RE.search(sbody)),
                    ("THEN", THEN_RE.search(sbody)),
                )
                if not ok
            ]
            if missing:
                problems.append(
                    f"{rel}:{line_no}: scenario {stitle!r} of {title!r} "
                    f"misses {'/'.join(missing)}"
                )
    return problems


def split_markdown_row(line: str) -> tuple[str, ...]:
    stripped = line.strip()
    if not stripped.startswith("|"):
        raise ValueError(f"not a table row: {line!r}")
    return tuple(part.strip() for part in stripped.strip("|").split("|"))


def parse_named_table(text: str, header: tuple[str, ...]) -> list[tuple[str, ...]]:
    rows: list[tuple[str, ...]] = []
    lines = text.splitlines()
    seen_header = False
    expected = len(header)
    for line in lines:
        if not line.startswith("|"):
            if seen_header:
                break
            continue
        cells = split_markdown_row(line)
        if not seen_header:
            if cells[:expected] == header:
                seen_header = True
            continue
        if all(set(cell) <= {"-", ":"} for cell in cells):
            continue
        rows.append(cells[:expected])
    return rows


def coverage_gaps(universe: frozenset[str], spec_texts: dict[str, str]) -> list[str]:
    covered: set[str] = set()
    for text in spec_texts.values():
        for _title, block in scenario_blocks(text):
            covered.update(ids_in(block) & universe)
    return sorted(universe - covered)


def phantom_ids(universe: frozenset[str], texts: dict[str, str]) -> list[str]:
    found: list[str] = []
    for rel, text in sorted(texts.items()):
        extras = sorted(ids_in(text) - universe)
        for token in extras:
            found.append(f"{rel}: phantom {token}")
    return found


def listed_spec_files(index_text: str) -> set[str]:
    return set(SPEC_FILE_RE.findall(index_text))


def coverage_table_problems(index_text: str, spec_texts: dict[str, str]) -> list[str]:
    rows = parse_named_table(index_text, ("ID", "Файл", "Сценарий"))
    titles: dict[str, set[str]] = {
        rel: {title for title, _block in scenario_blocks(text)}
        for rel, text in spec_texts.items()
    }
    problems: list[str] = []
    for ident, path, title in rows:
        if path not in spec_texts:
            problems.append(f"coverage {ident}: missing file {path}")
            continue
        if title not in titles[path]:
            problems.append(f"coverage {ident}: missing scenario {title!r} in {path}")
    return problems


def spec_index_parity_problems(index_text: str, on_disk: set[str]) -> list[str]:
    listed = listed_spec_files(index_text)
    problems: list[str] = []
    for path in sorted(listed - on_disk):
        problems.append(f"index lists missing file {path}")
    for path in sorted(on_disk - listed):
        problems.append(f"on-disk file not listed {path}")
    return problems


@pytest.fixture(scope="module")
def real_universe() -> dict[str, frozenset[str]]:
    return extract_universe(
        ACCEPTANCE.read_text(encoding="utf-8"),
        SECURITY.read_text(encoding="utf-8"),
    )


@pytest.fixture(scope="module")
def real_specs() -> dict[str, str]:
    return {rel_spec(path): path.read_text(encoding="utf-8") for path in spec_paths()}


def test_universe_counts_from_contracts(
    real_universe: dict[str, frozenset[str]],
) -> None:
    assert len(real_universe["UX"]) == 8
    assert len(real_universe["UI"]) == 9
    assert len(real_universe["M"]) == 7
    assert len(real_universe["SEC"]) == 72
    assert len(real_universe["SI"]) == 21
    assert real_universe["UX"] == {f"UX-{n}" for n in range(1, 9)}
    assert real_universe["UI"] == {f"UI-{n}" for n in range(1, 10)}
    assert real_universe["SI"] == {f"SI-{n:02d}" for n in range(1, 22)}
    assert "M-CANCEL" in real_universe["M"]
    assert "M-INSTALL" in real_universe["M"]


def test_real_specs_cover_every_universe_id(
    real_universe: dict[str, frozenset[str]], real_specs: dict[str, str]
) -> None:
    ids = universe_ids(real_universe)
    gaps = coverage_gaps(ids, real_specs)
    assert gaps == [], f"unmapped universe IDs: {gaps}"


def test_no_phantom_ids_in_specs_or_index(
    real_universe: dict[str, frozenset[str]], real_specs: dict[str, str]
) -> None:
    ids = universe_ids(real_universe)
    texts = dict(real_specs)
    texts["docs/SPECS_INDEX.md"] = SPECS_INDEX.read_text(encoding="utf-8")
    assert phantom_ids(ids, texts) == []


def test_real_specs_match_specs_check_structure(real_specs: dict[str, str]) -> None:
    problems: list[str] = []
    for rel, text in real_specs.items():
        problems.extend(structural_problems(rel, text))
    assert problems == []


def test_specs_index_lists_every_spec_file_and_vice_versa(
    real_specs: dict[str, str],
) -> None:
    index_text = SPECS_INDEX.read_text(encoding="utf-8")
    assert spec_index_parity_problems(index_text, set(real_specs)) == []


def test_coverage_table_rows_name_existing_file_and_scenario(
    real_universe: dict[str, frozenset[str]], real_specs: dict[str, str]
) -> None:
    index_text = SPECS_INDEX.read_text(encoding="utf-8")
    rows = parse_named_table(index_text, ("ID", "Файл", "Сценарий"))
    ids = universe_ids(real_universe)
    assert {row[0] for row in rows} == set(ids)
    assert coverage_table_problems(index_text, real_specs) == []

    cap_rows = parse_named_table(
        index_text, ("Capability", "Файл", "Слайсы (`spec_refs`)")
    )
    cap_files = {row[1] for row in cap_rows}
    assert cap_files == set(real_specs)


def test_valid_reference_spec_is_accepted() -> None:
    assert structural_problems("docs/specs/demo.md", VALID_SPEC) == []
    universe = frozenset({"UX-1"})
    covered = {
        "docs/specs/demo.md": VALID_SPEC.replace(
            "### Scenario: s", "### Scenario: UX-1 — ok"
        )
    }
    assert coverage_gaps(universe, covered) == []
    assert phantom_ids(universe, covered) == []


def test_missing_universe_id_is_reported() -> None:
    universe = frozenset({"UX-1", "UX-2"})
    specs = {"docs/specs/demo.md": VALID_SPEC.replace("Scenario: s", "Scenario: UX-1")}
    assert coverage_gaps(universe, specs) == ["UX-2"]


def test_phantom_id_is_reported() -> None:
    universe = frozenset({"UX-1"})
    specs = {
        "docs/specs/demo.md": VALID_SPEC.replace(
            "### Scenario: s", "### Scenario: UX-1 and UX-99"
        )
    }
    assert phantom_ids(universe, specs) == ["docs/specs/demo.md: phantom UX-99"]


def test_scenario_without_then_is_reported() -> None:
    text = (
        "# Capability: demo\n\n"
        "## Requirement: r\n"
        "SHALL.\n\n"
        "### Scenario: s\n"
        "- **GIVEN** a\n"
        "- **WHEN** b\n"
    )
    problems = structural_problems("docs/specs/demo.md", text)
    assert any("misses THEN" in item for item in problems)


def test_coverage_table_missing_file_or_scenario_is_reported() -> None:
    specs = {"docs/specs/demo.md": VALID_SPEC}
    missing_file = (
        "| ID | Файл | Сценарий |\n|---|---|---|\n| UX-1 | docs/specs/ghost.md | s |\n"
    )
    missing_scenario = (
        "| ID | Файл | Сценарий |\n"
        "|---|---|---|\n"
        "| UX-1 | docs/specs/demo.md | no such scenario |\n"
    )
    file_problems = coverage_table_problems(missing_file, specs)
    scenario_problems = coverage_table_problems(missing_scenario, specs)
    assert any("missing file docs/specs/ghost.md" in item for item in file_problems)
    assert any(
        "missing scenario 'no such scenario'" in item for item in scenario_problems
    )


def test_specs_index_ghost_or_omitted_file_is_reported() -> None:
    on_disk = {"docs/specs/demo.md"}
    ghost_index = "listed docs/specs/ghost.md\n"
    omitted_index = "no spec files listed\n"
    assert listed_spec_files(ghost_index) != on_disk
    assert listed_spec_files(omitted_index) != on_disk
    ghost_problems = spec_index_parity_problems(ghost_index, on_disk)
    omitted_problems = spec_index_parity_problems(omitted_index, on_disk)
    assert any(
        "index lists missing file docs/specs/ghost.md" in item
        for item in ghost_problems
    )
    assert any(
        "on-disk file not listed docs/specs/demo.md" in item
        for item in omitted_problems
    )


def test_universe_regex_does_not_silently_match_nothing() -> None:
    empty = extract_universe("# no headings\n", "# empty\n")
    assert len(empty["UX"]) == 0
    assert len(empty["UI"]) == 0
    assert len(empty["M"]) == 0
    assert len(empty["SEC"]) == 0
    assert len(empty["SI"]) == 0
    with pytest.raises(AssertionError):
        assert len(empty["UX"]) == 8
