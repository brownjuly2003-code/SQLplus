"""The web build beside the API (S14a): `SQLPLUS_WEB_ROOT` for `sqlplus serve`.

Paths under /api and /health stay the API's. Every other path is answered
from a snapshot of the build taken at start: a build file by its exact path,
a missing file under /assets/ with 404, any other path with index.html, whose
router answers an unknown route itself (a malformed slug with a dot too). A
request path never reaches the file system, so traversal, symlinks and device
names have nothing to resolve; a rebuilt bundle is served after a restart.
"""

from __future__ import annotations

from pathlib import Path

from starlette.types import ASGIApp, Receive, Scope, Send

from sqlplus.config import web_root_error

# The HTML shell profile of `preview.headers` in web/vite.config.ts, which
# web/tests/foundation.spec.ts checks in the browser; a test keeps them equal.
SHELL_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; font-src 'self'; "
    "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'self'; frame-ancestors 'none'; form-action 'self'"
)
HSTS = "max-age=31536000"
# Vite puts a content hash into every name under assets/.
IMMUTABLE = "public, max-age=31536000, immutable"
# Explicit types: the host's registry (Windows) must not choose them.
MEDIA_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".woff2": "font/woff2",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}
API_PREFIXES = ("/api", "/health")


def is_api_path(path: str) -> bool:
    return any(
        path == prefix or path.startswith(prefix + "/") for prefix in API_PREFIXES
    )


def snapshot(root: str) -> dict[str, tuple[bytes, str]]:
    """URL path -> (bytes, media type) of every servable file of the build."""
    try:
        base = Path(root).resolve(strict=True)
        files: dict[str, tuple[bytes, str]] = {}
        for path in sorted(base.rglob("*")):
            relative = path.relative_to(base)
            media_type = MEDIA_TYPES.get(path.suffix)
            if (
                media_type is None
                or any(part.startswith(".") for part in relative.parts)
                or not path.is_file()
            ):
                continue
            resolved = path.resolve(strict=True)
            # A link out of the build is not part of it.
            if not resolved.is_relative_to(base):
                continue
            files["/" + relative.as_posix()] = (resolved.read_bytes(), media_type)
    except OSError:
        raise web_root_error() from None
    if "/index.html" not in files:
        raise web_root_error()
    return files


class WebShell:
    def __init__(self, root: str, *, hsts: bool) -> None:
        self._files = snapshot(root)
        self._index = self._files["/index.html"]
        self._headers = [
            (b"content-security-policy", SHELL_CSP.encode()),
            (b"x-content-type-options", b"nosniff"),
            (b"referrer-policy", b"no-referrer"),
        ]
        if hsts:
            self._headers.append((b"strict-transport-security", HSTS.encode()))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope["path"]
        found = self._files.get(path)
        asset = path.startswith("/assets/")
        cache = IMMUTABLE if asset else "no-store"
        # A hashed asset that is gone must not turn into HTML.
        if found is None and not asset:
            found = self._index
        # Like an unknown API route, a method the shell has no use for is 404.
        if found is None or scope["method"] not in ("GET", "HEAD"):
            status, cache = 404, "no-store"
            body, media_type = b"Not Found", MEDIA_TYPES[".txt"]
        else:
            status = 200
            body, media_type = found
        headers = [
            (b"content-type", media_type.encode()),
            (b"content-length", str(len(body)).encode()),
            (b"cache-control", cache.encode()),
            *self._headers,
        ]
        await send(
            {"type": "http.response.start", "status": status, "headers": headers}
        )
        head = scope["method"] == "HEAD"
        await send({"type": "http.response.body", "body": b"" if head else body})


class ShellOrApi:
    """The ASGI app of `sqlplus serve` with a web root; lifespan stays the API's."""

    def __init__(self, api: ASGIApp, shell: WebShell) -> None:
        self._api = api
        self._shell = shell

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and not is_api_path(scope["path"]):
            await self._shell(scope, receive, send)
        else:
            await self._api(scope, receive, send)
