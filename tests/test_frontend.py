"""Serving the built web UI from the API: what is public, what is cached, and what is not served."""

from pathlib import Path
from typing import Any

import pytest
from starlette.types import Message, Receive, Scope, Send

from doc_qa_api.api import create_app
from doc_qa_api.frontend import IMMUTABLE, REVALIDATE, FrontendCacheMiddleware, public_paths
from doc_qa_api.security import ConfigurationError
from tests.test_api import api_client, make_settings
from tests.test_security import AUTH, secured

SECRET = "the contents of a file outside the build"
JS = "/assets/app-3f9a1c.js"


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    """A tiny build next to a secret file that must never be reachable through it."""
    (tmp_path / "secret.txt").write_text(SECRET)
    build = tmp_path / "dist"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html><title>Запитай документ</title>")
    (build / "favicon.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    (build / "assets" / "app-3f9a1c.js").write_text("console.log('ui')")
    (build / "assets" / "app-3f9a1c.css").write_text("body{margin:0}")
    (build / ".DS_Store").write_text("hidden junk")
    (build / "health").write_text("a file that shares its name with an API route")
    return build


# --- the files themselves: public, so the code screen can load ----------------------------------


@pytest.mark.parametrize("path", ["/", "/index.html"])
async def test_the_page_loads_without_the_code(dist: Path, path: str) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.get(path)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Запитай документ" in response.text
    assert response.headers["cache-control"] == REVALIDATE  # a new deploy must show up at once


async def test_hashed_assets_are_cached_for_good(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        script = await http.get(JS)
        style = await http.get("/assets/app-3f9a1c.css")

    assert script.status_code == 200 and "console.log" in script.text
    assert "javascript" in script.headers["content-type"]
    assert script.headers["cache-control"] == style.headers["cache-control"] == IMMUTABLE


async def test_the_favicon_is_revalidated_not_cached_forever(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.get("/favicon.svg")
    assert response.status_code == 200
    assert response.headers["cache-control"] == REVALIDATE


async def test_a_conditional_request_gets_304_and_keeps_the_cache_header(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        first = await http.get("/")
        again = await http.get("/", headers={"If-None-Match": first.headers["etag"]})

    assert again.status_code == 304
    assert again.headers["cache-control"] == REVALIDATE


# --- everything else is still behind the code ---------------------------------------------------


async def test_the_api_stays_protected_next_to_the_page(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        for method, path in [("GET", "/documents"), ("POST", "/ask"), ("DELETE", "/documents/1")]:
            assert (await http.request(method, path)).status_code == 401


@pytest.mark.parametrize(
    "path",
    [
        "/assets/other.js",  # a guess at a file that is not in the build
        "/assets",  # the directory
        "/assets/",
        "/.DS_Store",  # hidden files are not public
        "/assets/%2e%2e/%2e%2e/secret.txt",  # climbing out of the build directory
        "/%2e%2e/secret.txt",
    ],
)
async def test_nothing_but_the_built_files_is_public(dist: Path, path: str) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        stranger = await http.get(path)
        holder = await http.get(path, headers=AUTH)

    assert stranger.status_code == 401
    assert SECRET not in stranger.text and SECRET not in holder.text  # not even for the code holder


async def test_an_api_route_wins_over_a_file_with_the_same_name(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.get("/health")

    assert response.json() == {"status": "ok"}  # not the file called "health"


async def test_the_page_cannot_be_posted_to(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.post("/", json={})
    assert response.status_code == 405


async def test_production_still_serves_no_api_docs_next_to_the_page(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        assert (await http.get("/openapi.json", headers=AUTH)).status_code == 404


async def test_development_without_a_code_serves_the_page_and_the_api_docs(dist: Path) -> None:
    async with api_client(settings=make_settings(frontend_dir=dist)) as http:
        assert (await http.get("/")).status_code == 200
        assert (await http.get("/docs")).status_code == 200
        assert (await http.get("/no-such-file")).status_code == 404


# --- configuration -------------------------------------------------------------------------------


async def test_without_a_frontend_dir_the_app_serves_the_api_only() -> None:
    async with api_client(settings=secured()) as http:
        assert (await http.get("/")).status_code == 401  # nothing public there
        assert (await http.get("/", headers=AUTH)).status_code == 404


def test_a_configured_but_unbuilt_directory_refuses_to_start(tmp_path: Path) -> None:
    for directory in (tmp_path / "missing", tmp_path):  # does not exist / exists, no index.html
        with pytest.raises(ConfigurationError, match="npm run build"):
            create_app(secured(frontend_dir=directory))


def test_public_paths_are_the_files_of_the_build_only(dist: Path) -> None:
    assert public_paths(dist) == {
        "/",
        "/index.html",
        "/favicon.svg",
        "/health",
        JS,
        "/assets/app-3f9a1c.css",
    }  # no directories, no hidden files


# --- app.frontend() details ----------------------------------------------------------------------


async def test_an_unknown_path_is_a_404_even_for_a_browser_not_the_index_page(dist: Path) -> None:
    # app.frontend's default fallback would answer a browser's request with index.html and a 200,
    # which would hide a mistyped URL. This UI has no client-side routes, so there is no fallback.
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.get(
            "/no-such-page", headers={**AUTH, "Accept": "text/html,application/xhtml+xml"}
        )
    assert response.status_code == 404
    assert "Запитай документ" not in response.text


async def test_head_returns_the_headers_of_the_page(dist: Path) -> None:
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        response = await http.head("/")
    assert response.status_code == 200
    assert response.headers["cache-control"] == REVALIDATE
    assert response.content == b""


async def test_a_symlink_in_the_build_is_neither_public_nor_served(
    dist: Path, tmp_path: Path
) -> None:
    (dist / "leak.txt").symlink_to(tmp_path / "secret.txt")  # points outside the build
    assert "/leak.txt" not in public_paths(dist)
    async with api_client(settings=secured(frontend_dir=dist)) as http:
        stranger = await http.get("/leak.txt")
        holder = await http.get("/leak.txt", headers=AUTH)
    assert stranger.status_code == 401
    assert holder.status_code == 404 and SECRET not in holder.text


def test_an_unbuilt_directory_still_refuses_to_start_under_fastapi_env_development(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # app.frontend's own check_dir="auto" is lenient when FASTAPI_ENV=development (what
    # `fastapi dev` sets); our check must not depend on it
    monkeypatch.setenv("FASTAPI_ENV", "development")
    with pytest.raises(ConfigurationError, match="npm run build"):
        create_app(secured(frontend_dir=tmp_path))


# --- FrontendCacheMiddleware on its own ----------------------------------------------------------


async def run_asgi(app: Any, path: str, scope_type: str = "http") -> list[Message]:
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    await app({"type": scope_type, "path": path, "method": "GET", "headers": []}, receive, send)
    return sent


def responder(status: int, headers: list[tuple[bytes, bytes]]) -> Any:
    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": b"x"})

    return app


async def test_the_middleware_keeps_a_cache_control_the_app_already_set() -> None:
    inner = responder(200, [(b"cache-control", b"private")])
    middleware = FrontendCacheMiddleware(inner, frozenset({"/"}))
    start = (await run_asgi(middleware, "/"))[0]
    assert dict(start["headers"])[b"cache-control"] == b"private"


@pytest.mark.parametrize("status", [404, 405, 500])
async def test_the_middleware_adds_nothing_to_error_responses(status: int) -> None:
    middleware = FrontendCacheMiddleware(responder(status, []), frozenset({"/"}))
    start = (await run_asgi(middleware, "/"))[0]
    assert b"cache-control" not in dict(start["headers"])


async def test_the_middleware_leaves_other_paths_and_other_scopes_alone() -> None:
    middleware = FrontendCacheMiddleware(responder(200, []), frozenset({"/"}))
    other = (await run_asgi(middleware, "/documents"))[0]
    assert b"cache-control" not in dict(other["headers"])

    async def lifespan(scope: Scope, receive: Receive, send: Send) -> None:
        await send({"type": "lifespan.startup.complete"})

    passed = await run_asgi(FrontendCacheMiddleware(lifespan, frozenset({"/"})), "/", "lifespan")
    assert passed == [{"type": "lifespan.startup.complete"}]
