"""Wire formats of the HTTP API: request bodies, responses and the SSE event payloads.

POST /ask streams these events (event name -> payload), always ending with `done`:

    step      StepData      the model is being called (once per agent step)
    search    SearchData    a search ran; which chunks the model received
    rejected  RejectedData  a draft answer failed citation verification
    answer    AnswerData    the final, verified result (also for not_found / unverified)
    error     ErrorData     a provider failure ended the run (the HTTP status is already 200)
    done      DoneData      the stream is over; close the EventSource
"""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator

from doc_qa_api.repository import DocumentSummary

# Ids are 4-byte integers in Postgres; larger values would fail in the driver, not match nothing.
MAX_ID = 2_147_483_647
DocumentId = Annotated[int, Field(ge=1, le=MAX_ID)]


class DocumentCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    # Not stripped: stored chunk offsets refer to exactly the text that was sent.
    text: str

    @field_validator("text")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("text must not be blank")
        return value


class DocumentOut(BaseModel):
    id: int
    title: str
    created_at: datetime
    chunks: int

    @classmethod
    def from_summary(cls, summary: DocumentSummary) -> DocumentOut:
        return cls(
            id=summary.id,
            title=summary.title,
            created_at=summary.created_at,
            chunks=summary.chunk_count,
        )


class DocumentDetail(DocumentOut):
    # Rebuilt from the chunks: citation offsets (start/end) index exactly this text.
    text: str


class AskRequest(BaseModel):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    document_id: DocumentId | None = None  # restrict the answer to one document


class StepData(BaseModel):
    step: int
    max_steps: int


class HitData(BaseModel):
    chunk_id: int
    document_id: int
    score: float  # cosine similarity, 1.0 = same direction


class SearchData(BaseModel):
    step: int
    query: str
    document_id: int | None
    hits: list[HitData]


class RejectedData(BaseModel):
    step: int
    problems: list[str]


class CitationData(BaseModel):
    document_id: int
    document_title: str
    chunk_id: int
    quote: str
    # Half-open character span of the quote in the document text as it was uploaded, so
    # text[start:end] == quote. A character is a Python str index, i.e. a Unicode code point:
    # an emoji counts as one, while JavaScript's UTF-16 string indexes count it as two.
    # If the quote cannot be located exactly (it only matched after Unicode normalisation) the
    # span is the whole chunk and `quote` is the model's wording.
    start: int
    end: int


class AnswerData(BaseModel):
    status: Literal["answered", "not_found", "unverified", "step_limit"]
    found: bool
    answer: str  # empty unless status is "answered" or "not_found"
    citations: list[CitationData]
    steps: int  # model calls made
    searches: int


class ErrorData(BaseModel):
    code: str
    message: str


class DoneData(BaseModel):
    pass
