from typing import cast

from sqlalchemy import Table

from doc_qa_api.config import get_settings
from doc_qa_api.models import EMBEDDING_DIM, Chunk


def test_embedding_column_matches_settings_dimension() -> None:
    column = cast(Table, Chunk.__table__).c.embedding
    assert column.type.dim == get_settings().embedding_dim == EMBEDDING_DIM  # type: ignore[attr-defined]


def test_hnsw_index_uses_cosine_ops() -> None:
    table = cast(Table, Chunk.__table__)
    index = next(i for i in table.indexes if i.name == "ix_chunks_embedding_hnsw")
    options = index.dialect_options["postgresql"]
    assert options["using"] == "hnsw"
    assert options["ops"] == {"embedding": "vector_cosine_ops"}
    assert options["with"] == {"m": 16, "ef_construction": 64}
