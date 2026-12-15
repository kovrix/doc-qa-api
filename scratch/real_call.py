"""Manual smoke test: makes REAL API calls (costs a fraction of a cent on Haiku).

Run:  uv run python scratch/real_call.py
Auth: `ant auth login` or ANTHROPIC_API_KEY.
Settings: DOC_QA_LLM_MODEL / DOC_QA_LLM_MAX_TOKENS.
"""

from doc_qa_api.config import get_settings
from doc_qa_api.llm import LLMError, LLMResult, complete, stream_text

# $ per 1M tokens (input, output) from the course notes.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-opus-5-5": (4.0, 20.0)}

PROMPT = "Explain in two sentences what chunking is in RAG."


def cost(model: str, r: LLMResult) -> str:
    if model not in PRICES:
        return "n/a"
    pin, pout = PRICES[model]
    return f"${(r.usage.input_tokens * pin + r.usage.output_tokens * pout) / 1e6:.6f}"


def main() -> None:
    s = get_settings()
    print(f"model={s.llm_model} max_tokens={s.llm_max_tokens}\n")
    try:
        r = complete(PROMPT)
        print("--- complete ---")
        print(r.text)
        print(f"usage={r.usage} stop_reason={r.stop_reason} cost={cost(s.llm_model, r)}")

        print("\n--- stream ---")
        done: list[LLMResult] = []
        for chunk in stream_text(PROMPT, on_done=done.append):
            print(chunk, end="", flush=True)
        print(f"\nusage={done[0].usage} stop_reason={done[0].stop_reason}")

        # Expectations: input is small (prompt ~15 tokens + overhead), output <= max_tokens,
        # both calls should report similar usage for the same prompt.
        assert 5 < r.usage.input_tokens < 100, f"unexpected input tokens: {r.usage.input_tokens}"
        assert 0 < r.usage.output_tokens <= s.llm_max_tokens, "output exceeds max_tokens?"
        assert r.stop_reason in {"end_turn", "max_tokens"}
        assert abs(done[0].usage.input_tokens - r.usage.input_tokens) <= 2, (
            "stream/non-stream input differ"
        )
        print("\nusage matches expectations")
    except LLMError as exc:
        print(f"{type(exc).__name__}: {exc}")
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
