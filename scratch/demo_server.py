"""Run the real API with a scripted fake model and fake embeddings, to try the web UI for free.

    uv run python scratch/demo_server.py --port 8001
    cd web && API_PROXY_TARGET=http://127.0.0.1:8001 npm run dev

No Anthropic or Voyage key is needed and nothing is billed. It uses the configured database, so
prefer a scratch one (DOC_QA_DATABASE_URL=...) if you do not want demo uploads next to real data.

The fake model decides by the text of the question:
  - a greeting                  -> answers without searching
  - plain question              -> searches once, then cites the best-matching sentence of the best
                                   chunks, in the language of the question;
                                   says "not found" when no chunk shares a word with the question
  - contains [slow]             -> waits ~2 s before every step (watch the progress line)
  - contains [error]            -> fails with a rate limit after the first search
  - contains [unverified]       -> keeps citing text that is not in the documents
  - contains [steplimit]        -> keeps searching and never answers
Embeddings are hashed bags of word stems: similar words give similar vectors, nothing semantic.
"""

import argparse
import hashlib
import math
import re
import time
from typing import Any, cast

import anthropic
import httpx2 as httpx
import uvicorn
from anthropic.types import Message, ToolUseBlock, Usage

from doc_qa_api.api import create_app, get_anthropic, get_document_embedder, get_query_embedder
from doc_qa_api.embeddings import EmbeddingResult
from doc_qa_api.models import EMBEDDING_DIM

GREETING = re.compile(r"^\W*(привіт|вітаю|добрий день|hello|hi|hey)\b", re.IGNORECASE)
CHUNK = re.compile(r'<chunk id="(\d+)">\n(.*?)\n</chunk>', re.DOTALL)
SENTENCE_END = re.compile(r"(?<=[.!?…])\s")
UKRAINIAN = re.compile(r"[а-яіїєґ]", re.IGNORECASE)


def stems(text: str) -> list[str]:
    """Crude stems: lower-cased words cut to five letters, so «Дніпро» and «Дніпра» agree."""
    return [w[:5] for w in re.findall(r"\w+", text.lower()) if len(w) > 3]


def embed(text: str) -> list[float]:
    vector = [0.0] * EMBEDDING_DIM
    for stem in stems(text):
        vector[int(hashlib.md5(stem.encode()).hexdigest()[:8], 16) % EMBEDDING_DIM] += 1.0
    norm = math.sqrt(sum(x * x for x in vector)) or 1.0
    return [x / norm for x in vector]


def embed_documents(texts: list[str]) -> EmbeddingResult:
    return EmbeddingResult(vectors=[embed(t) for t in texts], total_tokens=len(texts))


def message(*blocks: ToolUseBlock) -> Message:
    return Message.model_construct(
        id="msg_demo",
        type="message",
        role="assistant",
        model="demo",
        content=list(blocks),
        stop_reason="tool_use",
        stop_sequence=None,
        stop_details=None,
        usage=Usage.model_construct(input_tokens=100, output_tokens=20),
    )


def tool_call(name: str, **arguments: Any) -> Message:
    return message(ToolUseBlock(id=f"call_{name}", name=name, input=arguments, type="tool_use"))


def submit(answer: str, citations: list[tuple[int, str]]) -> Message:
    cited = [{"chunk_id": cid, "quote": quote} for cid, quote in citations]
    return tool_call("submit_answer", answer=answer, citations=cited, found=bool(cited))


def provided_chunks(history: list[dict[str, Any]]) -> list[tuple[int, str]]:
    """Every (id, text) the search tool has returned so far, in the order received."""
    found: list[tuple[int, str]] = []
    for turn in history:
        content: Any = turn["content"]
        if turn["role"] != "user" or not isinstance(content, list):
            continue
        for block in cast(list[Any], content):
            fields = cast(dict[str, Any], block) if isinstance(block, dict) else {}
            if fields.get("type") == "tool_result":
                result = str(fields.get("content", ""))
                found += [(int(cid), body) for cid, body in CHUNK.findall(result)]
    return found


def best_sentence(body: str, wanted: set[str]) -> tuple[int, str]:
    """(overlap, sentence) for the sentence sharing the most word stems with the question.

    A long sentence is cut at its last comma (or word boundary) before 200 characters, so the quote
    stays a verbatim substring of the chunk and still reads as a complete clause.
    """
    sentences = SENTENCE_END.split(body.strip())
    best = max(sentences, key=lambda sentence: len(wanted & set(stems(sentence))))
    if len(best) > 200:
        head = best[:200]
        comma = head.rfind(",")
        best = (head[:comma] if comma > 60 else head.rsplit(" ", 1)[0]).rstrip(" ,;")
    return len(wanted & set(stems(best))), best


class DemoModel:
    """Stands in for anthropic.Anthropic: `client.messages.create(...)` returns scripted replies."""

    def __init__(self) -> None:
        self.messages = self

    def create(self, **kwargs: Any) -> Message:
        history: list[dict[str, Any]] = kwargs["messages"]
        question = str(history[0]["content"])
        flags = question.lower()
        if "[slow]" in flags:
            time.sleep(2)

        searches = sum(
            1
            for turn in history
            if turn["role"] == "assistant"
            for block in turn["content"]
            if block.type == "tool_use" and block.name == "search_documents"
        )
        chunks = provided_chunks(history)

        ukrainian = UKRAINIAN.search(question) is not None
        if GREETING.match(question):
            return submit(
                "Вітаю! Запитайте про ваші документи."
                if ukrainian
                else "Hello! Ask me about your documents.",
                [],
            )
        if "[unverified]" in flags:
            return submit("Вигадана відповідь.", [(999_999, "Цього тексту немає в документах.")])
        if "[steplimit]" in flags:
            return tool_call("search_documents", query=f"ще раз {searches}")
        if searches == 0:
            return tool_call("search_documents", query=re.sub(r"\[\w+\]", "", question).strip())
        if "[error]" in flags:
            request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
            raise anthropic.RateLimitError(
                "demo: simulated rate limit",
                response=httpx.Response(429, request=request),
                body=None,
            )

        wanted = set(stems(question))
        relevant = [(cid, body) for cid, body in chunks if wanted & set(stems(body))][:4]
        if not relevant:
            return submit(
                "У наданих фрагментах цього немає."
                if ukrainian
                else "The provided chunks do not contain this.",
                [],
            )
        scored = [(*best_sentence(body, wanted), cid) for cid, body in relevant]
        scored.sort(key=lambda item: -item[0])  # the best match first: it becomes the headline
        citations = [(cid, sentence) for _score, sentence, cid in scored[:2]]
        prefix = "За документом:" if ukrainian else "According to the documents:"
        return submit(f"{prefix} {citations[0][1]}", citations)


def build_app() -> Any:
    app = create_app()
    model = DemoModel()
    app.dependency_overrides[get_anthropic] = lambda: model
    app.dependency_overrides[get_query_embedder] = lambda: embed
    app.dependency_overrides[get_document_embedder] = lambda: embed_documents
    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    uvicorn.run(build_app(), host="127.0.0.1", port=args.port, log_level="info")
