"""Download the sample Wikipedia articles used by the scratch experiments into scratch/docs/.

Run:  uv run python scratch/fetch_docs.py
The texts are third-party and git-ignored. Wikipedia articles change over time, so the files you
download today may differ from the ones the labels in retrieval_set.json were written against:
retrieval_eval.py re-checks every gold substring and tells you which one no longer matches.
"""

import json
import urllib.parse
import urllib.request
from pathlib import Path

ARTICLES = [
    ("en", "Retrieval-augmented generation", "rag_en"),
    ("en", "Dnieper", "dnieper_en"),
    ("uk", "Київський метрополітен", "kyiv_metro_uk"),
]
OUT = Path(__file__).parent / "docs"


def fetch(lang: str, title: str) -> str:
    query = urllib.parse.urlencode(
        {
            "action": "query",
            "prop": "extracts",
            "explaintext": 1,
            "format": "json",
            "redirects": 1,
            "titles": title,
        }
    )
    request = urllib.request.Request(
        f"https://{lang}.wikipedia.org/w/api.php?{query}",
        headers={"User-Agent": "doc-qa-api-learning/0.1"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (fixed https URL)
        data = json.load(response)
    page = next(iter(data["query"]["pages"].values()))
    return str(page.get("extract", ""))


def main() -> None:
    OUT.mkdir(exist_ok=True)
    for lang, title, stem in ARTICLES:
        text = fetch(lang, title)
        (OUT / f"{stem}.txt").write_text(text, encoding="utf-8")
        print(f"{stem}.txt  {len(text):>7} chars  ({lang}.wikipedia.org: {title})")


if __name__ == "__main__":
    main()
