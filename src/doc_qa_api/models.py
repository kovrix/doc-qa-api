from datetime import datetime

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import DateTime, ForeignKey, Index, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from doc_qa_api.config import get_settings
from doc_qa_api.db import Base

# Changing the embedding model/dimension needs a new migration AND re-embedding every chunk:
# the column type below must equal DOC_QA_EMBEDDING_DIM (see EmbeddingDimensionError).
EMBEDDING_DIM = get_settings().embedding_dim


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    chunks: Mapped[list[Chunk]] = relationship(
        back_populates="document", cascade="all, delete-orphan", passive_deletes=True
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "index", name="uq_chunks_document_id_index"),
        Index("ix_chunks_document_id", "document_id"),
        # The operator class must match the distance used in queries
        # (Chunk.embedding.cosine_distance -> <=>), otherwise the index is not used.
        Index(
            "ix_chunks_embedding_hnsw",
            "embedding",
            postgresql_using="hnsw",
            postgresql_with={"m": 16, "ef_construction": 64},
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    index: Mapped[int]  # position of the chunk within the document
    text: Mapped[str] = mapped_column(Text)
    start: Mapped[int]  # character offsets in the original text, text[start:end]
    end: Mapped[int]
    embedding: Mapped[list[float]] = mapped_column(VECTOR(EMBEDDING_DIM))

    document: Mapped[Document] = relationship(back_populates="chunks")
