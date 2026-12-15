"""Free experiment: when does Postgres use the HNSW index? (random vectors, no Voyage)

Run (DB must be up):  uv run python scratch/explain_scale.py
Everything happens in a TEMP table inside a rolled-back transaction (real tables untouched).
Random vectors have no structure, so ignore the recall numbers; the point is the planner's choice.
"""

import asyncio
import re

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection

from doc_qa_api.db import make_engine

DIM = 1024
SIZES = [100, 2_000, 10_000]


def short(line: str) -> str:
    return re.sub(r"'\[[^\]]{40,}\]'", "'[...]'", line)


async def plan(conn: AsyncConnection, sql: str, q: str) -> list[str]:
    rows = await conn.execute(text("explain (analyze, buffers) " + sql), {"q": q})
    return [short(r[0]) for r in rows]


def headline(lines: list[str]) -> str:
    node = next(ln for ln in lines if "Scan" in ln).strip().lstrip("-> ").split("  (")[0]
    cost = re.search(r"cost=([\d.]+)\.\.([\d.]+)", next(ln for ln in lines if "Scan" in ln))
    timing = next(ln for ln in lines if ln.startswith("Execution Time")).split(": ")[1]
    return f"{node:<70} cost={cost.group(2) if cost else '?':>9}  exec={timing}"


async def main() -> None:
    engine = make_engine()
    async with engine.connect() as conn:
        outer = await conn.begin()
        await conn.execute(
            text(
                f"create temp table demo (id serial primary key, document_id int not null,"
                f" embedding vector({DIM}) not null)"
            )
        )
        await conn.execute(text("create index demo_doc on demo (document_id)"))
        q = (
            await conn.execute(
                text(
                    "select (select array_agg(random()) "
                    f"from generate_series(1,{DIM}))::vector::text"
                )
            )
        ).scalar_one()
        ef = (await conn.execute(text("show hnsw.ef_search"))).scalar_one()
        it = (await conn.execute(text("show hnsw.iterative_scan"))).scalar_one()
        print(f"hnsw.ef_search={ef}  hnsw.iterative_scan={it}\n")

        have = 0
        for n in SIZES:
            await conn.execute(text("drop index if exists demo_hnsw"))
            await conn.execute(
                text(
                    "insert into demo (document_id, embedding) select g % 10, "
                    f"(select array_agg(random()) from generate_series(1,{DIM})"
                    " where g is not null)::vector "
                    "from generate_series(cast(:a as int), cast(:b as int)) g"
                ),
                {"a": have + 1, "b": n},
            )
            have = n
            await conn.execute(
                text(
                    "create index demo_hnsw on demo using hnsw (embedding vector_cosine_ops) "
                    "with (m=16, ef_construction=64)"
                )
            )
            await conn.execute(text("analyze demo"))
            pages = (
                await conn.execute(text("select relpages from pg_class where relname='demo'"))
            ).scalar_one()
            print(f"=== {n} rows ({pages} heap pages) ===")
            plain = "select id from demo order by embedding <=> cast(:q as vector) limit 5"
            filt = (
                "select id from demo where document_id = 3 "
                "order by embedding <=> cast(:q as vector) limit 5"
            )
            for label, sql in (("plain top-5      ", plain), ("filtered doc_id=3", filt)):
                await conn.execute(text("reset enable_seqscan"))
                print(f"  {label} default        : {headline(await plan(conn, sql, q))}")
                await conn.execute(text("set local enable_seqscan = off"))
                print(f"  {label} seqscan=off    : {headline(await plan(conn, sql, q))}")
            await conn.execute(text("reset enable_seqscan"))
            print()
        await outer.rollback()
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
