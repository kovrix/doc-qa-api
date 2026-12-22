"""Guards for the container files: no secrets in the build context, nothing the build needs left
out of it, and a start script that refuses unsafe settings before it touches the database.

They need no Docker: the image itself was checked by building and running it; these keep the
files from drifting afterwards.
"""

import fnmatch
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKERFILE = (ROOT / "Dockerfile").read_text()
START = (ROOT / "docker" / "start.sh").read_text()


def ignore_patterns() -> list[str]:
    lines = (ROOT / ".dockerignore").read_text().splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def is_ignored(path: str, patterns: list[str]) -> bool:
    """Whether .dockerignore leaves `path` out of the build context (the subset of its syntax
    this file uses: plain names, `*` and a leading `**/`; a match on a parent directory counts)."""
    parts = path.split("/")
    prefixes = ["/".join(parts[: i + 1]) for i in range(len(parts))]
    for pattern in patterns:
        assert not pattern.startswith("!"), "negated patterns are not understood by this check"
        pattern = pattern.rstrip("/")
        anywhere = pattern.removeprefix("**/")
        for prefix in prefixes:
            if fnmatch.fnmatchcase(prefix, pattern):
                return True
            if pattern.startswith("**/") and fnmatch.fnmatchcase(prefix.split("/")[-1], anywhere):
                return True
    return False


# --- .dockerignore -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        "web/.env",
        "web/.env.local",
        ".env.production",
        ".git/config",
        ".claude/settings.json",
        "scratch/demo_server.py",
        "scratch/.cache/embeddings.json",
        "tests/test_api.py",
        ".venv/bin/python",
        "src/doc_qa_api/__pycache__/api.cpython-314.pyc",
        "web/node_modules/react/index.js",
        "web/dist/index.html",
    ],
)
def test_secrets_and_local_state_stay_out_of_the_build_context(path: str) -> None:
    assert is_ignored(path, ignore_patterns()), f"{path} would be sent to the Docker daemon"


def copy_sources() -> list[str]:
    """Every local source the Dockerfile COPYs (not the ones taken from another stage)."""
    sources: list[str] = []
    for line in DOCKERFILE.splitlines():
        words = line.split()
        if words and words[0] == "COPY" and not any(w.startswith("--from") for w in words):
            sources += [w.rstrip("/") for w in words[1:-1] if not w.startswith("--")]
    return sources


def test_the_dockerfile_copies_something():
    assert len(copy_sources()) >= 6  # the check below is only worth anything if it sees them


@pytest.mark.parametrize("source", copy_sources())
def test_everything_the_dockerfile_copies_exists_and_is_in_the_context(source: str) -> None:
    assert (ROOT / source).exists(), f"COPY {source}: no such file"
    assert not is_ignored(source, ignore_patterns()), f"COPY {source}: ignored by .dockerignore"


def test_the_pyproject_readme_is_available_to_the_build() -> None:
    # uv builds the project and pyproject.toml asks for README.md: an ignored one breaks uv sync
    assert 'readme = "README.md"' in (ROOT / "pyproject.toml").read_text()
    assert "COPY README.md" in DOCKERFILE
    assert not is_ignored("README.md", ignore_patterns())


# --- Dockerfile ----------------------------------------------------------------------------------


def test_two_stages_node_builds_the_ui_and_python_serves_it() -> None:
    stages = re.findall(r"^FROM (\S+)(?: AS (\S+))?", DOCKERFILE, flags=re.MULTILINE)
    assert [image.split(":")[0] for image, _ in stages] == ["node", "python"]
    assert "COPY --from=web /web/dist ./web/dist" in DOCKERFILE
    assert "npm ci" in DOCKERFILE and "npm run build" in DOCKERFILE
    assert "uv sync --frozen --no-dev" in DOCKERFILE


def test_the_ui_is_built_for_its_own_origin() -> None:
    assert "VITE_API_URL" not in re.sub(r"#.*", "", DOCKERFILE)  # only mentioned in a comment


def test_the_image_is_production_by_default_and_runs_unprivileged() -> None:
    assert re.search(r"DOC_QA_ENVIRONMENT=production", DOCKERFILE)
    assert re.search(r"DOC_QA_FRONTEND_DIR=web/dist", DOCKERFILE)
    assert re.search(r"^USER app$", DOCKERFILE, flags=re.MULTILINE)


def test_the_default_port_is_the_one_render_uses() -> None:
    # Render's default PORT is 10000 and it looks for an EXPOSE; start.sh serves on $PORT anyway
    assert re.search(r"^\s+PORT=10000$", DOCKERFILE, flags=re.MULTILINE)
    assert re.search(r"^EXPOSE 10000$", DOCKERFILE, flags=re.MULTILINE)


def test_no_secret_is_written_into_the_dockerfile() -> None:
    code = re.sub(r"#.*", "", DOCKERFILE)
    assert not re.search(r"(API_KEY|ACCESS_CODE|DATABASE_URL|PASSWORD)", code)


# --- docker/start.sh -----------------------------------------------------------------------------


def test_the_start_script_is_valid_shell_and_stops_on_errors() -> None:
    assert (
        subprocess.run(["sh", "-n", str(ROOT / "docker" / "start.sh")], check=False).returncode == 0
    )
    assert re.search(r"^set -eu$", START, flags=re.MULTILINE)


def test_the_start_script_checks_then_migrates_then_serves() -> None:
    check = START.index("check_serving_config")
    migrate = START.index("alembic upgrade head")
    serve = START.index("exec uvicorn")
    assert check < migrate < serve  # unsafe settings must be refused before the database is touched


def test_the_start_script_serves_one_process_on_the_platform_port() -> None:
    code = re.sub(r"#.*", "", START)  # comments may say "no --workers"
    assert "--host 0.0.0.0" in code
    assert '--port "${PORT:-8000}"' in code
    assert "--workers" not in code  # the limit counters live in this process's memory


def run_start_script(**env: str) -> subprocess.CompletedProcess[str]:
    """The real script, with this test's Python first on PATH. Only the failing cases are run
    here: they stop at the settings check, before alembic or any database."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith("DOC_QA_")}
    environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment['PATH']}"
    return subprocess.run(
        ["sh", str(ROOT / "docker" / "start.sh")],
        env={**environment, **env},
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


@pytest.mark.parametrize("code", ["", "   ", "too-short"])
def test_the_start_script_refuses_production_without_a_strong_code(code: str) -> None:
    result = run_start_script(DOC_QA_ENVIRONMENT="production", DOC_QA_ACCESS_CODE=code)
    assert result.returncode == 1
    assert "DOC_QA_ACCESS_CODE" in result.stderr
    assert "alembic" not in result.stdout + result.stderr  # no migration was even attempted


def test_the_start_script_refuses_a_frontend_directory_that_was_not_built(tmp_path: Path) -> None:
    result = run_start_script(
        DOC_QA_ENVIRONMENT="production",
        DOC_QA_ACCESS_CODE="a-strong-code-for-this-test-only",
        DOC_QA_FRONTEND_DIR=str(tmp_path),
    )
    assert result.returncode == 1
    assert "npm run build" in result.stderr
