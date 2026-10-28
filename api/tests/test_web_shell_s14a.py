"""S14a: `sqlplus serve` answers non-API paths from the web build.

SQLPLUS_WEB_ROOT names the build; the shell has the header profile the
browser tests check under the Vite preview (SI-19, S12-WEB-01).
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

import pytest
from sqlplus.app import create_app
from sqlplus.config import SettingsError, load_settings
from sqlplus.web_shell import HSTS, IMMUTABLE, SHELL_CSP, ShellOrApi, WebShell

REPO = Path(__file__).resolve().parents[2]
API_CSP = (
    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
INDEX = b"<!doctype html><title>SQLplus</title>"
SCRIPT = b"console.log('build')\n"
OUTSIDE = b"outside-the-build"
WEB_ROOT_LINE = (
    "SQLPLUS_WEB_ROOT must be an absolute path to the web build directory "
    "with index.html\n"
)


def _build(tmp_path: Path) -> Path:
    web = tmp_path / "dist"
    (web / "assets").mkdir(parents=True)
    (web / "index.html").write_bytes(INDEX)
    (web / "assets" / "index-AbC123.js").write_bytes(SCRIPT)
    (web / "assets" / "index-AbC123.css").write_bytes(b"body{}")
    (web / "assets" / "font-Xy9.woff2").write_bytes(b"wOF2")
    (web / "assets" / ".hidden.js").write_bytes(OUTSIDE)
    (web / "notes.md").write_bytes(OUTSIDE)
    (web / ".env").write_bytes(OUTSIDE)
    (web / ".cache").mkdir()
    (web / ".cache" / "a.js").write_bytes(OUTSIDE)
    (tmp_path / "outside.js").write_bytes(OUTSIDE)
    return web


def _call(app, path: str, method: str = "GET") -> tuple[int, dict[str, str], bytes]:
    """One raw ASGI request: no client normalizes the path."""
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode("utf-8"),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"internal.test")],
        "client": ("127.0.0.1", 50000),
        "server": ("internal.test", 80),
    }
    messages: list[dict] = []

    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict) -> None:
        messages.append(message)

    asyncio.run(app(scope, receive, send))
    start = messages[0]
    headers: dict[str, str] = {}
    for name, value in start["headers"]:
        key = name.decode().lower()
        assert key not in headers, key
        headers[key] = value.decode()
    body = b"".join(message.get("body", b"") for message in messages[1:])
    return start["status"], headers, body


def _serve(web: Path, origin: str | None = None) -> ShellOrApi:
    settings = load_settings().model_copy(update={"public_origin": origin})
    hsts = (origin or "").startswith("https://")
    return ShellOrApi(create_app(settings), WebShell(str(web), hsts=hsts))


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/login",
        "/r/sales_by_month_category",
        "/authoring/sales/history",
        "/admin/users/",
        "/apiary",
        "/index.html",
        # Not build files: the client router shows its own not-found page,
        # for a malformed slug with a dot too.
        "/r/not.exists",
        "/favicon.ico",
        "/notes.md",
        "/.env",
        "/.cache/a.js",
        "/../outside.js",
        "/ASSETS/INDEX-ABC123.JS",
        "/index.html.",
    ],
)
def test_every_path_outside_assets_gets_the_shell_with_its_profile(
    tmp_path: Path, path: str
) -> None:
    status, headers, body = _call(_serve(_build(tmp_path)), path)
    assert (status, body) == (200, INDEX)
    assert headers == {
        "content-type": "text/html; charset=utf-8",
        "content-length": str(len(INDEX)),
        "cache-control": "no-store",
        "content-security-policy": SHELL_CSP,
        "x-content-type-options": "nosniff",
        "referrer-policy": "no-referrer",
    }


@pytest.mark.parametrize(
    "origin,hsts",
    [
        (None, None),
        ("http://reports.example.test", None),
        ("https://reports.example.test", HSTS),
    ],
)
def test_hsts_follows_the_configured_origin_like_the_api(
    tmp_path: Path, origin: str | None, hsts: str | None
) -> None:
    app = _serve(_build(tmp_path), origin)
    for path in (
        "/login",
        "/assets/index-AbC123.js",
        "/assets/missing.js",
        "/health/live",
    ):
        assert _call(app, path)[1].get("strict-transport-security") == hsts, path


@pytest.mark.parametrize(
    "path,media_type,body",
    [
        ("/assets/index-AbC123.js", "text/javascript; charset=utf-8", SCRIPT),
        ("/assets/index-AbC123.css", "text/css; charset=utf-8", b"body{}"),
        ("/assets/font-Xy9.woff2", "font/woff2", b"wOF2"),
    ],
)
def test_build_files_by_exact_path(
    tmp_path: Path, path: str, media_type: str, body: bytes
) -> None:
    status, headers, got = _call(_serve(_build(tmp_path)), path)
    assert (status, got) == (200, body)
    assert headers["content-type"] == media_type
    assert headers["cache-control"] == IMMUTABLE
    assert headers["content-security-policy"] == SHELL_CSP
    assert headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize(
    "path",
    [
        "/assets/",
        "/assets/missing.js",
        "/assets/.hidden.js",
        "/assets/../../outside.js",
        "/assets/..\\..\\outside.js",
        "/assets/index-AbC123.js.map",
        "/assets/index-abc123.js",
        "/assets/index-AbC123.js/",
    ],
)
def test_what_is_not_a_build_file_under_assets_is_404(
    tmp_path: Path, path: str
) -> None:
    status, headers, body = _call(_serve(_build(tmp_path)), path)
    assert (status, body) == (404, b"Not Found")
    assert headers["content-type"] == "text/plain; charset=utf-8"
    assert headers["cache-control"] == "no-store"
    assert headers["content-security-policy"] == SHELL_CSP
    assert headers["x-content-type-options"] == "nosniff"


def test_a_link_out_of_the_build_is_not_served(tmp_path: Path) -> None:
    web = _build(tmp_path)
    try:
        os.symlink(tmp_path / "outside.js", web / "assets" / "link.js")
    except OSError:
        pytest.skip("this account cannot create symlinks")
    assert _call(_serve(web), "/assets/link.js")[:3:2] == (404, b"Not Found")


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@pytest.mark.parametrize("path", ["/login", "/assets/index-AbC123.js"])
def test_only_get_and_head(tmp_path: Path, method: str, path: str) -> None:
    status, _, body = _call(_serve(_build(tmp_path)), path, method)
    assert (status, body) == (404, b"Not Found")


def test_head_has_the_headers_of_get_without_the_body(tmp_path: Path) -> None:
    app = _serve(_build(tmp_path))
    status, headers, body = _call(app, "/assets/index-AbC123.js", "HEAD")
    assert (status, body) == (200, b"")
    assert headers == _call(app, "/assets/index-AbC123.js")[1]
    assert headers["content-length"] == str(len(SCRIPT))


@pytest.mark.parametrize(
    "path,status",
    [
        ("/api/v1/nope", 404),
        ("/api", 404),
        ("/api/", 404),
        ("/health", 404),
        ("/health/live", 200),
    ],
)
def test_api_and_health_stay_the_api(tmp_path: Path, path: str, status: int) -> None:
    got, headers, body = _call(_serve(_build(tmp_path)), path)
    assert got == status
    assert headers["content-security-policy"] == API_CSP
    assert headers["content-type"] == "application/json; charset=utf-8"
    document = json.loads(body)
    if status == 404:
        assert document["error_class"] == "not_found"
    else:
        assert document == {"status": "ok"}


def test_files_are_read_once_at_start(tmp_path: Path) -> None:
    web = _build(tmp_path)
    app = _serve(web)
    shutil.rmtree(web)
    assert _call(app, "/assets/index-AbC123.js")[::2] == (200, SCRIPT)
    assert _call(app, "/login")[::2] == (200, INDEX)


def test_a_build_without_index_stops_the_start(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    web = _build(tmp_path)
    (web / "index.html").unlink()
    with pytest.raises(SettingsError):
        WebShell(str(web), hsts=False)
    assert capsys.readouterr().err == WEB_ROOT_LINE


def test_web_root_setting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("SQLPLUS_WEB_ROOT", raising=False)
    assert load_settings().web_root is None
    monkeypatch.setenv("SQLPLUS_WEB_ROOT", "")
    assert load_settings().web_root is None
    web = _build(tmp_path)
    monkeypatch.setenv("SQLPLUS_WEB_ROOT", str(web))
    assert load_settings().web_root == str(web)
    empty = tmp_path / "empty-sentinel"
    empty.mkdir()
    monkeypatch.chdir(tmp_path)
    for value in ("dist", str(tmp_path / "missing-sentinel"), str(empty)):
        monkeypatch.setenv("SQLPLUS_WEB_ROOT", value)
        with pytest.raises(SettingsError):
            load_settings()
        assert capsys.readouterr().err == WEB_ROOT_LINE


def test_shell_profile_is_the_one_the_browser_tests_check() -> None:
    config = (REPO / "web" / "vite.config.ts").read_text(encoding="utf-8")
    preview = config[config.index("preview:") :]
    pattern = r"'([A-Za-z-]+)':\s*(?:'([^']*)'|\"([^\"]*)\")"
    values = {name: a or b for name, a, b in re.findall(pattern, preview)}
    assert values == {
        "Content-Security-Policy": SHELL_CSP,
        "Strict-Transport-Security": HSTS,
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
    }


def test_the_real_build_is_served_whole() -> None:
    """No file of `npm run build` is dropped for a media type the shell lacks."""
    dist = REPO / "web" / "dist"
    if not (dist / "index.html").is_file():
        pytest.skip("web/dist is not built")
    files = sorted(
        "/" + path.relative_to(dist).as_posix()
        for path in dist.rglob("*")
        if path.is_file()
    )
    app = _serve(dist)
    # Bytes, not the status: outside assets/ a dropped file would get index.html.
    served = {path: _call(app, path)[::2] for path in files}
    assert [
        path
        for path, got in served.items()
        if got != (200, (dist / path[1:]).read_bytes())
    ] == []
    assert any(path.endswith(".js") for path in files)
