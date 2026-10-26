"""S2a2: Alembic revisions are static SQL, 0001 frozen (no PostgreSQL).

0001 was a static copy of every DATA_MODEL.md SQL block; later schema changes
are new revisions (0002 S12-AUTH-02, 0003 S12-TARGET-06), so 0001 is pinned
by digest and the document shows the head schema. api/tests/test_migrations.py
compares the PostgreSQL catalog at head with that DDL.
"""

from __future__ import annotations

import ast
import configparser
import hashlib
import importlib.util
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / "tools" / "ddl_check.py"
DATA_MODEL = ROOT / "docs" / "DATA_MODEL.md"
VERSIONS = ROOT / "api" / "src" / "sqlplus" / "alembic" / "versions"
MIGRATION = VERSIONS / "0001_assist_schema.py"
ALEMBIC_INI = ROOT / "api" / "alembic.ini"
ENV_PY = ROOT / "api" / "src" / "sqlplus" / "alembic" / "env.py"
# SHA-256 of the UTF-8 SQL that 0001 shipped with in S2a.
UPGRADE_0001_SHA256 = "b7982a8b333f8a8ccca992245c74a1f230c75cee1d294baa12f968ac4e9dcadd"
DOWNGRADE_0001_SHA256 = (
    "c1c7c78fde66afe79839db5e0f83b8392929f4c55417e83cf45b1145813c88a1"
)
REVISIONS = ["0001", "0002", "0003"]
_ADD_COLUMN_RE = re.compile(r"ADD COLUMN (\w+ [^,;]+)")
_ADD_CONSTRAINT_RE = re.compile(r"ADD CONSTRAINT (\w+)")
_CREATE_RE = re.compile(r"^CREATE (?:FUNCTION|TRIGGER) \w+\b", re.M)


def _load_ddl_check():
    spec = importlib.util.spec_from_file_location("ddl_check_s2a2_static", TOOL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _assign(tree: ast.AST, name: str):
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name) and target.id == name:
                return ast.literal_eval(node.value)
    raise AssertionError(f"missing assignment {name}")


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _data_model_ddl() -> str:
    ddl_blocks, _tests = _load_ddl_check().extract_sql_blocks(
        DATA_MODEL.read_text(encoding="utf-8")
    )
    return "\n\n".join(block.strip("\n") for block in ddl_blocks) + "\n"


def test_0001_is_frozen() -> None:
    tree = ast.parse(MIGRATION.read_text(encoding="utf-8"))
    assert _assign(tree, "revision") == "0001"
    assert _assign(tree, "down_revision") is None
    assert _sha256(_assign(tree, "UPGRADE_SQL")) == UPGRADE_0001_SHA256
    assert _sha256(_assign(tree, "DOWNGRADE_SQL")) == DOWNGRADE_0001_SHA256


def test_revisions_are_one_chain_of_static_sql() -> None:
    files = sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py"))
    assert [path.name[:4] for path in files] == REVISIONS
    previous = None
    for path in files:
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        assert _assign(tree, "revision") == path.name[:4]
        assert _assign(tree, "down_revision") == previous
        _assign(tree, "UPGRADE_SQL")
        _assign(tree, "DOWNGRADE_SQL")
        rest = source.split('"""', 2)[-1]
        assert "DATA_MODEL.md" not in rest
        assert "read_text" not in rest
        assert "op.execute" not in source
        previous = path.name[:4]


def test_later_revisions_add_what_data_model_shows() -> None:
    ddl = _data_model_ddl()
    for path in sorted(VERSIONS.glob("[0-9][0-9][0-9][0-9]_*.py"))[1:]:
        upgrade_sql = _assign(
            ast.parse(path.read_text(encoding="utf-8")), "UPGRADE_SQL"
        )
        columns = _ADD_COLUMN_RE.findall(upgrade_sql)
        constraints = _ADD_CONSTRAINT_RE.findall(upgrade_sql)
        created = _CREATE_RE.findall(upgrade_sql)
        assert columns or constraints or created, path.name
        for column in columns:
            assert f"    {column.strip()},\n" in ddl, column
        for constraint in constraints:
            assert f"    CONSTRAINT {constraint}\n" in ddl, constraint
        # test_migrations compares function bodies and trigger definitions on
        # PostgreSQL; here each created object is shown under its own name.
        for statement in created:
            assert re.search(rf"^{statement}\b", ddl, re.M), statement


def test_alembic_ini_has_no_sqlalchemy_url() -> None:
    text = ALEMBIC_INI.read_text(encoding="utf-8")
    assert "postgresql://" not in text
    assert "postgres://" not in text
    parser = configparser.ConfigParser()
    parser.read_string(text)
    assert parser.has_section("alembic")
    assert not parser.has_option("alembic", "sqlalchemy.url")
    env = ENV_PY.read_text(encoding="utf-8")
    assert "DATABASE_URL_VAR" in env
    assert "set_main_option" not in env
    assert "echo=False" in env
    assert "postgresql+psycopg://" in env
