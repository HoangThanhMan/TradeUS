"""
Score the saved rankings and write the comparison to ``eval/retrieval_report.md``.

    python -m eval.retrieval_report

``eval.run_retrieval`` makes the rankings. This step needs neither Qdrant nor an API
key, so a corrected label in ``retrieval_queries.jsonl`` needs no new search.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from statistics import mean, median
from typing import Any

import numpy as np

from app.tools import NEWEST_MARGIN, newest_first
from eval.report import percentile
from eval.run import RESULTS_DIR, read_records

HERE = Path(__file__).parent
CORPUS_PATH = HERE / "retrieval_corpus.jsonl"
QUERIES_PATH = HERE / "retrieval_queries.jsonl"
VECTORS_PATH = HERE / "retrieval_vectors.npz"
RANKINGS_PATH = RESULTS_DIR / "retrieval.json"
REPORT_PATH = HERE / "retrieval_report.md"

# From the simplest to the most complex; the rule compares them in this order.
VARIANTS = {
    "dense": "Gemini embeddings, as the service searches today",
    "bm25": "Keywords (BM25), no embedding call",
    "hybrid": "Both, merged by reciprocal rank fusion",
    "hybrid+rerank": "Both, then a cross-encoder orders the first 30",
}
MIN_GAIN = 0.05
MAX_EXTRA_MS = 300

# The versions of the agent that could still filter by coin.
WITH_COIN_FILTER = ("v0_loop", "v1_graph")

Ranking = list[tuple[str, float]]  # article id and score, best first


# ---------------------------------------------------------------------------
# Scores
# ---------------------------------------------------------------------------


def recall_at_5(found: list[str], relevant: set[str]) -> float:
    """Share of the relevant articles in the first five; five hits are a full score."""
    return len(relevant & set(found[:5])) / min(len(relevant), 5)


def reciprocal_rank(found: list[str], relevant: set[str]) -> float:
    """1 / position of the first relevant article, 0 when it is not in the first ten."""
    return next((1 / n for n, item in enumerate(found[:10], 1) if item in relevant), 0.0)


def above(ranking: Ranking, limit: float) -> list[str]:
    """The articles a search with this score limit returns."""
    return [item for item, score in ranking if score >= limit]


def pick_threshold(rankings: dict[str, Ranking], relevant: dict[str, set[str]]) -> float:
    """The highest score limit that costs at most two points of Recall@5."""

    def recall(limit: float) -> float:
        return mean(recall_at_5(above(rankings[q], limit), relevant[q]) for q in rankings)

    limits = {score for ranking in rankings.values() for _, score in ranking[:5]}
    return max(limit for limit in limits if recall(limit) >= recall(-math.inf) - 0.02)


def choose_variant(rows: dict[str, dict[str, float]]) -> str:
    """Apply the rule; ``rows`` go from the simplest variant to the most complex."""
    best, *others = rows
    for name in others:
        gain = round(rows[name]["recall"] - rows[best]["recall"], 4)
        if gain >= MIN_GAIN and rows[name]["p95_ms"] - rows[best]["p95_ms"] <= MAX_EXTRA_MS:
            best = name
    return best


def interval(values: list[float]) -> str:
    """95% bootstrap interval of a mean: what other queries of this kind could give."""
    rng = random.Random(0)
    means = [mean(rng.choices(values, k=len(values))) for _ in range(2_000)]
    return f"{percentile(means, 2.5):.2f}–{percentile(means, 97.5):.2f}"


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------


@dataclass
class Experiment:
    """The saved rankings together with the labels that judge them."""

    queries: list[dict[str, Any]]
    articles: dict[str, dict[str, Any]]
    rankings: dict[str, dict[str, Ranking]]
    search_ms: dict[str, list[float]]
    embed_ms: list[float]
    coin_filter: tuple[int, int]  # searches of the agent with the filter, and all

    def __post_init__(self) -> None:
        self.relevant = {query["id"]: set(query["relevant"]) for query in self.queries}

    def asked(self, split: str, answerable: bool = True) -> list[str]:
        """Queries of a split that have, or do not have, a relevant article."""
        return [
            query["id"]
            for query in self.queries
            if query["split"] == split and bool(query["relevant"]) == answerable
        ]

    def found(self, query: str, variant: str) -> list[str]:
        """What a variant returned, best first."""
        return [item for item, _ in self.rankings[query][variant]]

    def recalls(self, variant: str, queries: list[str]) -> list[float]:
        """Recall@5 of every query."""
        return [recall_at_5(self.found(q, variant), self.relevant[q]) for q in queries]

    def newest(self, query: str, of_the_best: int | None = None) -> list[str]:
        """Latest first: as the service does it, or among a fixed number of matches."""
        hits = [
            {"id": item, "score": score, "published_at": self.articles[item]["published_at"]}
            for item, score in self.rankings[query]["dense, deep"][:of_the_best]
        ]
        if of_the_best is None:
            ordered = newest_first(hits)
        else:
            ordered = sorted(hits, key=lambda hit: hit["published_at"], reverse=True)
        return [hit["id"] for hit in ordered]

    def newest_recall(self, split: str, of_the_best: int | None = None) -> float:
        """Mean Recall@5 of a split when the latest articles come first."""
        return mean(
            recall_at_5(self.newest(q, of_the_best), self.relevant[q]) for q in self.asked(split)
        )

    def median_age(self, found: list[str]) -> int:
        """Age of the first five in days, counted from the latest article of all."""
        dates = {k: datetime.fromisoformat(a["published_at"]) for k, a in self.articles.items()}
        today = max(dates.values())
        return int(median((today - dates[item]).days for item in found[:5]))


def read_rows(path: Path) -> list[dict[str, Any]]:
    """The rows of a JSON lines file."""
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def read_experiment() -> Experiment:
    """Everything the report needs, from the committed files."""
    saved = json.loads(RANKINGS_PATH.read_text(encoding="utf-8"))
    searches = [
        call["arguments"]
        for version in WITH_COIN_FILTER
        for record in read_records(RESULTS_DIR / f"{version}.jsonl")
        for call in record["calls"]
        if call["name"] == "search_news"
    ]
    return Experiment(
        queries=read_rows(QUERIES_PATH),
        articles={article["id"]: article for article in read_rows(CORPUS_PATH)},
        rankings=saved["rankings"],
        search_ms=saved["search_ms"],
        embed_ms=np.load(VECTORS_PATH)["query_ms"].tolist(),
        coin_filter=(sum(bool(search.get("symbol")) for search in searches), len(searches)),
    )


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def render(e: Experiment) -> str:
    """The whole report."""
    sections = [
        introduction(e),
        variant_table(e, "test"),
        variant_table(e, "dev"),
        choice(e),
        score_limit(e),
        coin_filter(e),
        latest_news(e),
        misses(e),
        limits(e),
    ]
    return "\n\n".join(sections) + "\n"


def introduction(e: Experiment) -> str:
    labelled = [query for query in e.queries if query["split"] != "broad"]
    drafts = sum(query["label_source"] != "human" for query in labelled)
    by_agent = sum(query["origin"] == "agent" for query in labelled)
    return "\n".join([
        "# Retrieval evaluation",
        "",
        f"{len(labelled)} search queries over {len(e.articles)} frozen articles; {by_agent} of "
        "the queries were written by the agent itself during its evaluation runs. "
        "`python -m eval.retrieval_report` writes this file.",
        "",
        f"**{drafts} of {len(labelled)} label sets were drafted by a language model and not "
        "checked by a person.** An article is relevant when it reports on the thing the query "
        "asks about; another event of the same kind is not. The articles were judged without "
        "showing which variant had found them.",
        "",
        *(f"- **{name}**: {text}" for name, text in VARIANTS.items()),
    ])


def variant_table(e: Experiment, split: str) -> str:
    asked = e.asked(split)
    rows = []
    for name in VARIANTS:
        recalls = e.recalls(name, asked)
        rank = mean(reciprocal_rank(e.found(q, name), e.relevant[q]) for q in asked)
        times = e.search_ms[name]
        rows.append(
            f"| {name} | {mean(recalls):.2f} | {interval(recalls)} | {rank:.2f} "
            f"| {percentile(times, 50):.0f} / {percentile(times, 95):.0f} ms |"
        )
    return "\n".join([
        f"## {split.capitalize()} queries ({len(asked)} with an answer)",
        "",
        "| Variant | Recall@5 | 95% interval | MRR@10 | Search p50 / p95 |",
        "|---|---|---|---|---|",
        *rows,
    ])


def choice(e: Experiment) -> str:
    chosen = choose_variant({
        name: {
            "recall": mean(e.recalls(name, e.asked("test"))),
            "p95_ms": percentile(e.search_ms[name], 95),
        }
        for name in VARIANTS
    })
    return "\n".join([
        "Every variant but `bm25` also has to embed the query, which takes "
        f"{percentile(e.embed_ms, 50):.0f} / {percentile(e.embed_ms, 95):.0f} ms (p50 / p95) "
        "over the network.",
        "",
        "## Choice",
        "",
        "The rule was written down before the first run: start with `dense`, and take a more "
        "complex variant only if it raises Recall@5 on the test queries by at least "
        f"{MIN_GAIN} and adds at most {MAX_EXTRA_MS} ms to p95. It selects **`{chosen}`**.",
    ])


def score_limit(e: Experiment) -> str:
    dense = {query: rankings["dense"] for query, rankings in e.rankings.items()}
    best = pick_threshold({query: dense[query] for query in e.asked("dev")}, e.relevant)
    limit = math.floor(best * 100) / 100
    rows = []
    for split in ("dev", "test"):
        asked, unanswerable = e.asked(split), e.asked(split, answerable=False)
        kept = {query: above(dense[query], limit) for query in asked + unanswerable}
        without = mean(e.recalls("dense", asked))
        with_limit = mean(recall_at_5(kept[query], e.relevant[query]) for query in asked)
        rows.append(
            f"| {split} | {without:.2f} | {with_limit:.2f} "
            f"| {sum(not kept[query] for query in unanswerable)} of {len(unanswerable)} |"
        )
    return "\n".join([
        "## Score limit",
        "",
        "The search always returns something, even when no article fits. On the dev queries, "
        f"a cosine similarity of **{limit:.2f}** is the highest limit that costs at most two "
        "points of Recall@5.",
        "",
        "| Queries | Recall@5 | with the limit | Returned nothing when nothing fits |",
        "|---|---|---|---|",
        *rows,
        "",
        "The service does not use it. The test queries lose more recall than the dev queries "
        "did, and an article that was cut off is lost, while the model can skip a headline that "
        "does not fit.",
    ])


def coin_filter(e: Experiment) -> str:
    asked = [query["id"] for query in e.queries if query["symbol"] and query["relevant"]]
    used, searches = e.coin_filter
    return "\n".join([
        "## Filter by coin",
        "",
        "The search tool used to have a filter by coin, and the agent set it in "
        f"{used} of {searches} searches. On {len(asked)} of those queries, `dense` finds "
        f"{mean(e.recalls('dense', asked)):.2f} of the relevant articles without the filter and "
        f"{mean(e.recalls('dense+symbol', asked)):.2f} with it, because an article is filed "
        "under the feed it came from and not under the coin it is about. The tool no longer "
        "has the filter.",
    ])


def latest_news(e: Experiment) -> str:
    def row(name: str, dev: float, test: float) -> str:
        return f"| {name} | {dev:.2f} | {test:.2f} |"

    dense = [mean(e.recalls("dense", e.asked(split))) for split in ("dev", "test")]
    fixed = [e.newest_recall(split, of_the_best=30) for split in ("dev", "test")]
    close = [e.newest_recall(split) for split in ("dev", "test")]
    broad = [query for query in e.queries if query["split"] == "broad"]
    return "\n".join([
        "## Latest news",
        "",
        "For the latest news, relevant articles have to come in order of their date. Sorting a "
        "fixed number of the best matches loses the relevant ones when the query is specific. "
        f"The service sorts only the articles whose score is within {NEWEST_MARGIN} of the "
        "best one.",
        "",
        "| Recall@5 | dev | test |",
        "|---|---|---|",
        row("By similarity", *dense),
        row("The 30 best matches, latest first", *fixed),
        row(f"Within {NEWEST_MARGIN} of the best, latest first", *close),
        "",
        "Queries like \"Bitcoin news\" have no fixed set of relevant articles. What counts "
        "there is the age of the five articles shown (median, in days):",
        "",
        "| Query | By similarity | Latest first |",
        "|---|---|---|",
        *(
            f"| `{query['query']}` | {e.median_age(e.found(query['id'], 'dense'))} "
            f"| {e.median_age(e.newest(query['id']))} |"
            for query in broad
        ),
    ])


def misses(e: Experiment) -> str:
    lines = []
    for query in e.queries:
        if query["relevant"] and e.recalls("dense", [query["id"]])[0] < 1:
            recalls = (f"{name} {e.recalls(name, [query['id']])[0]:.2f}" for name in VARIANTS)
            lines.append(f"- `{query['query']}` ({query['split']}): {', '.join(recalls)}")
    return "\n".join(["## Queries where `dense` misses an article", "", *lines])


def limits(e: Experiment) -> str:
    asked = len(e.asked("test"))
    return "\n".join([
        "## Limits",
        "",
        f"- With {asked} test queries, one query moves Recall@5 by up to {1 / asked:.2f}, so "
        "small differences mean nothing.",
        "- Only articles that a variant ranked in its first five were read in full. The others "
        "were judged by their headline.",
        "- Most queries were written by someone who had seen the headlines, which makes them "
        "easier than real ones.",
        f"- The margin of {NEWEST_MARGIN} for the latest news was chosen while looking at both "
        "splits, so the test column of that table does not confirm it independently.",
    ])


if __name__ == "__main__":
    REPORT_PATH.write_text(render(read_experiment()), encoding="utf-8")
    print(f"Wrote {REPORT_PATH}")
