"""CLI contract for platform-independent, registry-only audit requirements."""

import subprocess
import sys
from pathlib import Path

import pytest

TOOL = Path(__file__).resolve().parents[1] / "tools/supply_pins.py"


def invoke(tmp_path, content):
    lock = tmp_path / "uv.lock"
    lock.write_text(content, encoding="utf-8")
    output = tmp_path / "pins.txt"
    output.write_text("preserve-on-failure", encoding="utf-8")
    result = subprocess.run(
        [sys.executable, str(TOOL), "--lock", str(lock), "--output", str(output)],
        capture_output=True,
        text=True,
        check=False,
    )
    return result, output


def package(
    name="example", version="1.0", source='registry = "https://pypi.org/simple"'
):
    return f'[[package]]\nname = "{name}"\nversion = "{version}"\nsource = {{ {source} }}\n'


def test_all_platforms_and_versions_are_pinned(tmp_path):
    content = "version = 1\n" + package("z-lib", "2.0")
    content += "resolution-markers = [\"sys_platform == 'darwin'\"]\n"
    content += package("a-lib", "1.0") + package("a-lib", "1.1")
    content += package("app", "0.1", 'editable = "."')
    result, output = invoke(tmp_path, content)
    assert result.returncode == 0, result.stderr
    assert output.read_bytes() == b"a-lib==1.0\na-lib==1.1\nz-lib==2.0\n"


@pytest.mark.parametrize(
    "content",
    [
        "version = true\n" + package(),
        "version = 1.0\n" + package(),
        "version = 2\n" + package(),
        "version = 1\n" + package(source='git = "https://private-sentinel/repo"'),
        "version = 1\n"
        + package(source='registry = "https://private-sentinel/simple"'),
        "version = 1\n" + package(source='editable = "../other"'),
        "version = 1\n" + package(source='editable = "."'),
        "version = 1\n" + package(name="--index-url"),
        "version = 1\n" + package(version="1.0 ; private-sentinel"),
        "version = 1\n" + package(version="1.0\\n--index-url private-sentinel"),
        "version = 1\n" + package(version=""),
        "private-sentinel",
    ],
)
def test_invalid_lock_fails_without_writing_or_echoing(tmp_path, content):
    result, output = invoke(tmp_path, content)
    assert result.returncode == 1
    assert "supply-pins: FAIL" in result.stderr
    assert "private-sentinel" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert output.read_text(encoding="utf-8") == "preserve-on-failure"
