"""Check a database before you deploy against it (Neon, or any Postgres). Prints no secrets.

    # check the database; DOC_QA_DATABASE_URL (or .env) says which. The app turns the string a
    # provider shows (postgresql://...?sslmode=require&channel_binding=require) into the asyncpg
    # form itself, so it can be pasted as it is.
    uv run python scratch/check_database.py

    # optional: see (and copy) what that conversion produces, with the input hidden
    uv run python scratch/check_database.py --convert --copy        # --copy: macOS clipboard

It only reads: it never creates the extension or any table (the migration does that). Checks:
connection and how long it takes (the first one after Neon suspended its compute is slower), TLS,
the PostgreSQL version, whether pgvector is available and whether the role may create it, and
whether the migrations have been applied. Exit code 0 means nothing is wrong, 1 means a problem.
"""

import argparse
import asyncio
import getpass
import shutil
import subprocess
import sys
import time

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncEngine

from doc_qa_api.config import get_settings
from doc_qa_api.db import make_engine
from doc_qa_api.dburl import masked, to_asyncpg_url

LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "host.docker.internal", "db"}


class Report:
    def __init__(self) -> None:
        self.problems = 0

    def ok(self, message: str) -> None:
        print(f"  ok    {message}")

    def warn(self, message: str) -> None:
        print(f"  WARN  {message}")

    def fail(self, message: str) -> None:
        self.problems += 1
        print(f"  FAIL  {message}")


# --- --convert -----------------------------------------------------------------------------------


def convert(copy: bool) -> int:
    """Read a provider's URL with the input hidden and print the asyncpg form of it."""
    raw = getpass.getpass("Paste the connection string (input is hidden): ")
    try:
        converted = to_asyncpg_url(raw)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    before, after = make_url(raw.strip()), make_url(converted)
    print("\nChanges:")
    if before.drivername != after.drivername:
        print(f"  driver  {before.drivername} -> {after.drivername}")
    for key in sorted(set(before.query) | set(after.query)):
        if before.query.get(key) != after.query.get(key):
            print(f"  query   {key}: {before.query.get(key)} -> {after.query.get(key)}")
    host = after.host or ""
    if "-pooler" in host:
        print(
            "\nWARNING: this is the POOLED host (-pooler). Use the direct connection: in Neon's "
            "Connect dialog turn 'Connection pooling' off, copy again, and convert that string."
        )
    print(f"\nResult (password hidden): {masked(converted)}")

    pbcopy = shutil.which("pbcopy")
    if copy and pbcopy:
        subprocess.run([pbcopy], input=converted.encode(), check=True)
        print("The full URL is on the clipboard. Nothing else was printed.")
    else:
        print(f"\nFull URL:\n{converted}")
        if copy:
            print("(--copy needs pbcopy, which this system does not have)", file=sys.stderr)
    return 0


# --- the check -----------------------------------------------------------------------------------


async def scalar(engine: AsyncEngine, sql: str) -> object:
    async with engine.connect() as conn:
        return (await conn.execute(text(sql))).scalar()


async def check() -> int:
    report = Report()
    settings = get_settings()
    if settings.database_url is None:
        print("error: DOC_QA_DATABASE_URL is not set (environment or .env).", file=sys.stderr)
        return 1
    secret = settings.database_url.get_secret_value()
    url = make_url(secret)
    host = url.host or ""
    local = host in LOCAL_HOSTS

    print(f"Database: {url.database} on {host}:{url.port or 5432} as {url.username}")
    if "-pooler" in host:
        report.fail("pooled host (-pooler): use the direct connection (Connection pooling: off)")
    elif not local:
        report.ok("direct host (no -pooler)")

    engine = make_engine(settings)
    try:
        try:
            started = time.perf_counter()
            version = await scalar(engine, "select version()")
            first = time.perf_counter() - started
            started = time.perf_counter()
            await scalar(engine, "select 1")
            again = time.perf_counter() - started
        except Exception as exc:  # report, never print the URL or the password
            message = str(exc).replace(url.password or "\0", "***").splitlines()[0]
            report.fail(f"cannot connect: {type(exc).__name__}: {message[:150]}")
            return 1
        report.ok(f"connected: {str(version).split(',')[0]}")
        print(f"        first connection {first * 1000:.0f} ms, next {again * 1000:.0f} ms")
        if first > 2 and not local:
            report.warn("slow first connection: the compute was probably suspended (scale to zero)")

        tls = await scalar(engine, "select ssl from pg_stat_ssl where pid = pg_backend_pid()")
        if tls:
            report.ok("TLS is on")
        elif local:
            report.warn("no TLS (fine on a local database, not on Neon)")
        else:
            report.fail("no TLS: set ssl=require in the URL")

        available = await scalar(
            engine,
            "select coalesce(default_version, '') "
            "from pg_available_extensions where name = 'vector'",
        )
        installed = await scalar(
            engine, "select extversion from pg_extension where extname = 'vector'"
        )
        if not available:
            report.fail("pgvector is not available on this server")
        elif installed:
            report.ok(f"pgvector {installed} is installed")
        else:
            can_create = await scalar(
                engine, "select has_database_privilege(current_user, current_database(), 'CREATE')"
            )
            if can_create:
                report.ok(f"pgvector {available} is available; the migration will create it")
            else:
                report.fail("pgvector is available, but this role may not create extensions")

        has_tables = await scalar(
            engine,
            "select to_regclass('public.documents') is not null "
            "and to_regclass('public.chunks') is not null",
        )
        if not has_tables:
            report.warn(
                "tables are not there yet: they appear when the migration runs (start.sh does it)"
            )
        else:
            revision = await scalar(engine, "select version_num from alembic_version")
            documents = await scalar(engine, "select count(*) from documents")
            chunks = await scalar(engine, "select count(*) from chunks")
            report.ok(
                f"migrations applied (revision {revision}); {documents} documents, {chunks} chunks"
            )
    finally:
        await engine.dispose()

    print("\nNothing wrong." if report.problems == 0 else f"\n{report.problems} problem(s).")
    return 0 if report.problems == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument(
        "--convert", action="store_true", help="convert a provider URL instead of checking"
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="with --convert: put the result on the clipboard (macOS)",
    )
    args = parser.parse_args()
    return convert(args.copy) if args.convert else asyncio.run(check())


if __name__ == "__main__":
    sys.exit(main())
