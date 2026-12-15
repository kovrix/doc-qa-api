"""Manual smoke test for complete_structured: REAL, paid API calls (2 requests on Haiku).

Run:  uv run python scratch/real_structured.py
Checks that chunk_id points at the right paragraph and that found=False for an absent fact.
"""

from doc_qa_api.config import get_settings
from doc_qa_api.llm import LLMError, complete_structured
from doc_qa_api.schemas import Answer

CHUNKS = {
    1: "The Dnipro is the fourth-longest river in Europe. It flows through Russia, Belarus "
    "and Ukraine before reaching the Black Sea.",
    2: "Kyiv's metro was opened in 1960 and today has three lines. The deepest station, "
    "Arsenalna, lies 105.5 metres below ground.",
    3: "The Carpathian Mountains stretch for about 1,500 kilometres. Their highest peak in "
    "Ukraine is Hoverla at 2,061 metres.",
}
SYSTEM = (
    "Answer using ONLY the numbered chunks below. Cite the chunk_id and a verbatim quote. "
    "If the chunks do not contain the answer, set found=false, citations=[] and say so.\n\n"
    + "\n\n".join(f"[{i}] {text}" for i, text in CHUNKS.items())
)


def ask(question: str) -> Answer:
    return complete_structured(question, Answer, system=SYSTEM)


def main() -> None:
    s = get_settings()
    print(f"model={s.llm_model} max_tokens={s.llm_max_tokens}\n")
    try:
        present = ask("How tall is Hoverla?")
        absent = ask("What year was the Kyiv Polytechnic Institute founded?")
    except LLMError as exc:
        print(f"{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc

    print("--- fact present (expect chunk 3) ---")
    print(present.model_dump_json(indent=2))
    print("\n--- fact absent (expect found=False) ---")
    print(absent.model_dump_json(indent=2))

    ok_present = present.found and {c.chunk_id for c in present.citations} == {3}
    ok_quotes = all(c.quote in CHUNKS.get(c.chunk_id, "") for c in present.citations)
    ok_absent = (not absent.found) and not absent.citations
    print(
        f"\nright chunk_id: {ok_present} | quotes verbatim: {ok_quotes} | found=False: {ok_absent}"
    )
    raise SystemExit(0 if ok_present and ok_quotes and ok_absent else 1)


if __name__ == "__main__":
    main()
