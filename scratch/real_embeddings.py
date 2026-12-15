"""Manual smoke test for embeddings: REAL, paid Voyage calls (a few hundred tokens).

Run:  VOYAGE_API_KEY=... uv run python scratch/real_embeddings.py
Checks that (1) each question is most similar to its relevant paragraph and (2) the vector size
matches the documentation (1024 by default for the voyage-4 / voyage-3.5 families).
"""

import math

from voyageai.client import Client

from doc_qa_api.config import get_settings
from doc_qa_api.embeddings import EmbeddingError, embed_texts

PARAGRAPHS = [
    "Дніпро — четверта за довжиною річка Європи. Він починається в Росії, протікає "
    "через Білорусь та Україну і впадає в Чорне море.",
    "Київський метрополітен відкрили 1960 року. Найглибша станція «Арсенальна» "
    "розташована на глибині 105,5 метра під землею.",
    "Борщ готують із буряка, капусти, картоплі та моркви. Його подають зі сметаною "
    "і часниковими пампушками.",
    "Протокол TCP гарантує доставку пакетів у правильному порядку, на відміну від UDP, "
    "який не перевіряє доставку, але працює швидше.",
    "Фотосинтез — процес, під час якого рослини перетворюють світло, воду та вуглекислий "
    "газ на глюкозу й кисень.",
]
# (question, index of the relevant paragraph)
QUESTIONS = [
    ("На якій глибині найглибша станція метро в Києві?", 1),
    ("З чого варять борщ?", 2),
    ("Чим TCP відрізняється від UDP?", 3),
]
DOCUMENTED_DEFAULT_DIM = 1024  # docs.voyageai.com/docs/embeddings, voyage-4 / voyage-3.5 families


def cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    return dot / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b)))


def main() -> None:
    s = get_settings()
    print(
        f"model={s.embedding_model} DOC_QA_EMBEDDING_DIM={s.embedding_dim} "
        f"batch={s.embedding_batch_size}\n"
    )
    try:
        docs = embed_texts(PARAGRAPHS, input_type="document")
        queries = embed_texts([q for q, _ in QUESTIONS], input_type="query")
        # Without output_dimension: the model's own default size, to compare with the docs.
        native = (
            Client()
            .embed(PARAGRAPHS[:1], model=s.embedding_model, input_type="document")
            .embeddings[0]
        )
    except EmbeddingError as exc:
        print(f"{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc

    all_ok = True
    for (question, expected), qvec in zip(QUESTIONS, queries.vectors, strict=True):
        scores = [cosine(qvec, dvec) for dvec in docs.vectors]
        best = max(range(len(scores)), key=scores.__getitem__)
        ranked = sorted(scores, reverse=True)
        margin = ranked[0] - ranked[1]
        ok = best == expected
        all_ok &= ok
        print(f"Q: {question}")
        for i, score in enumerate(scores):
            mark = " <- expected" if i == expected else ""
            top = "  *top*" if i == best else ""
            print(f"   [{i}] {score:.4f}  {PARAGRAPHS[i][:42]}...{mark}{top}")
        print(f"   {'OK' if ok else 'FAIL'}: top-1 is [{best}], margin over 2nd = {margin:.4f}\n")

    got = len(docs.vectors[0])
    native_dim = len(native)
    print(f"vector size with output_dimension={s.embedding_dim}: {got}")
    print(f"vector size without output_dimension (model default): {native_dim}")
    print(
        f"documented default: {DOCUMENTED_DEFAULT_DIM} -> "
        f"{'matches' if native_dim == DOCUMENTED_DEFAULT_DIM else 'DIFFERS from docs'}"
    )
    print(f"tokens billed: documents={docs.total_tokens}, queries={queries.total_tokens}")
    all_ok &= got == s.embedding_dim and native_dim == DOCUMENTED_DEFAULT_DIM
    print("\nall expectations met" if all_ok else "\nSOME EXPECTATIONS FAILED")
    raise SystemExit(0 if all_ok else 1)


if __name__ == "__main__":
    main()
