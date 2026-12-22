# Evaluation

Small and honest: the question set is written by the author, it is small, and it uses one model.
Treat the numbers as evidence for a design decision, not as a benchmark.

## The set

Three Wikipedia articles (retrieval-augmented generation and the Dnieper in English, the Kyiv
metro in Ukrainian; the first 30,000 characters of the last), 71 chunks of at most 1,000 characters.
22 questions in English and Ukrainian:

| Kind | Count | Counts as correct when |
|---|---|---|
| one fact in the documents | 15 | `answered`, and the citations include a chunk that holds the fact |
| not in the documents | 3 | `not_found` |
| two facts from two documents | 2 | `answered`, citing a chunk of each |
| greeting, no search needed | 2 | `not_found` with a friendly reply |

The "not in the documents" questions were checked to be absent from the text. Chunk labels for the
15 were made by finding a verbatim passage of the source in the chunks.

## Results

Model `claude-haiku-5-5`, embeddings `voyage-4-lite`, 5 chunks per search.

- **Fixed pipeline** (embed the question, search, one prompt with the chunks, verified citations),
  the 15 answerable and 3 absent questions: 15 of 15 answered with the right chunk in the prompt
  and cited; 3 of 3 absent questions `not_found`, none answered wrongly; no draft was rejected by
  the citation check. Cost $0.0071 for the 18 questions (44,134 input and 5,410 output tokens),
  about $0.0004 per question.
- **Agent against pipeline**, all 22 questions: the agent got **21 of 22** right, the pipeline
  **19 of 22**, at about **twice the cost** per question.

What this does not show: the citation check never rejected a draft in the pipeline run, so its
retry path has been exercised by tests with a scripted model (and mutation checks), not by the real
one. The
15 answerable questions are easy for retrieval (three documents, distinct topics); the gap between
the two systems rests on 2 questions out of 22.

## Reproduce

    uv run python scratch/fetch_docs.py                       # the three articles
    uv run python scratch/rag_eval.py --free-tier             # the pipeline, 18 questions
    uv run python scratch/agent_eval.py --free-tier           # pipeline against agent, 22 questions
    uv run python scratch/retrieval_eval.py --free-tier       # hit@1/3/5/8 and MRR of the search alone

They need the database, `VOYAGE_API_KEY` and Anthropic credentials, and cost cents. `--dry-run`
checks the mechanics with a scripted model for free. The articles are third-party text and are not
in the repository (`scratch/docs/` is git-ignored).
