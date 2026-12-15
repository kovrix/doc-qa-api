from pydantic import BaseModel, Field


class Citation(BaseModel):
    chunk_id: int = Field(description="Number of the source chunk the quote comes from")
    quote: str = Field(description="Verbatim excerpt from that chunk supporting the answer")


class Answer(BaseModel):
    answer: str = Field(description="Answer based only on the provided chunks")
    citations: list[Citation] = Field(description="Supporting quotes; empty if found is false")
    found: bool = Field(description="False if the chunks do not contain the answer")
