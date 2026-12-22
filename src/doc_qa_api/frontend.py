"""Serving the built web UI from the API process: one service, one origin.

Same origin means no CORS, and the client IP the limits see is the real one. The files are served
by FastAPI's `app.frontend("/", directory=...)`, which registers them as low-priority routes: the
API paths (/documents, /ask, /health) always win over a file of the same name.

What this module adds around it:
- the access middleware blocks everything that is not public, and the page that asks for the code
  has to load without one. So the public paths are exactly the files found in the build directory
  at startup (the bundle holds no secret: the code is typed by a person and never built in);
- `app.frontend` sets no Cache-Control, so a small middleware adds it;
- a configured but unbuilt directory stops the app from starting, with a message that says how to
  build it.
"""

from pathlib import Path

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from doc_qa_api.config import Settings
from doc_qa_api.security import ConfigurationError

# Vite names the files under assets/ after a hash of their content, so they never change
IMMUTABLE = "public, max-age=31536000, immutable"
# index.html and the favicon keep their names: the browser must check them every time
REVALIDATE = "no-cache"
ASSETS_PREFIX = "/assets/"


def resolve_frontend_dir(settings: Settings) -> Path | None:
    """The build directory, or None to serve the API only. A configured but unbuilt directory
    is an error: a service that quietly serves a blank page is worse than one that won't start."""
    if settings.frontend_dir is None:
        return None
    directory = settings.frontend_dir.resolve()
    if not (directory / "index.html").is_file():
        raise ConfigurationError(
            f"DOC_QA_FRONTEND_DIR={settings.frontend_dir} has no index.html: build the web UI "
            "first (cd web && npm ci && npm run build)."
        )
    return directory


def public_paths(directory: Path) -> frozenset[str]:
    """URL paths of every file in the build, plus "/" (index.html). Directories, hidden files and
    symlinks are left out (app.frontend does not follow symlinks either)."""
    paths = {"/"}
    for file in directory.rglob("*"):
        relative = file.relative_to(directory)
        hidden = any(part.startswith(".") for part in relative.parts)
        if file.is_file() and not file.is_symlink() and not hidden:
            paths.add("/" + relative.as_posix())
    return frozenset(paths)


class FrontendCacheMiddleware:
    """Adds Cache-Control to the UI's files: `immutable` under /assets/ (hashed names), `no-cache`
    for the rest (index.html, favicon). Only for successful and not-modified responses."""

    def __init__(self, app: ASGIApp, paths: frozenset[str]) -> None:
        self.app = app
        self._paths = paths

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] not in self._paths:
            await self.app(scope, receive, send)
            return
        value = IMMUTABLE if scope["path"].startswith(ASSETS_PREFIX) else REVALIDATE

        async def send_with_cache_header(message: Message) -> None:
            if message["type"] == "http.response.start" and message["status"] in (200, 304):
                headers = MutableHeaders(scope=message)
                if "cache-control" not in headers:
                    headers["Cache-Control"] = value
            await send(message)

        await self.app(scope, receive, send_with_cache_header)
