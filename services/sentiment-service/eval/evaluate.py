"""
Compare sentiment backends on the same labelled articles.

    python -m eval.evaluate run gemini-3.1-flash-lite    # repeat per system
    python -m eval.evaluate report

``run`` sends every article through ``SentimentService._analyze_sentiment()``,
the code that scores live news, and saves the raw predictions to
``eval/predictions/<system>.jsonl``. Running it again continues after an outage
or a used-up quota. ``report`` only reads those files.

Labels that no person has checked need ``--allow-draft``, and the report says so.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import random
import time
from collections import Counter
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

HERE = Path(__file__).parent
LABELS_PATH = HERE / "labeled_set.jsonl"
PREDICTIONS_DIR = HERE / "predictions"
LONG_PROMPT_PATH = HERE / "long_prompt.txt"
REPORT_PATH = HERE / "report.md"

BUCKETS = ["bullish", "neutral", "bearish"]

# Same thresholds the labelling instructions use.
BULLISH_THRESHOLD = 0.2
BEARISH_THRESHOLD = -0.2

# System name -> (settings to change, backend the service must report)
SYSTEMS: dict[str, tuple[dict[str, Any], str]] = {
    "keywords": ({"use_mock_llm": True}, "mock"),
    "local-base": (
        {"sentiment_backend": "local", "local_model_variant": "base"},
        "local:base",
    ),
    "local-student": (
        {"sentiment_backend": "local", "local_model_variant": "student"},
        "local:student",
    ),
    "gemini-3.1-flash-lite": ({"gemini_model": "gemini-3.1-flash-lite"}, "gemini"),
    "gemini-3.5-flash-lite": ({"gemini_model": "gemini-3.5-flash-lite"}, "gemini"),
    "gemini-3.1-flash-lite-long-prompt": (
        {"gemini_model": "gemini-3.1-flash-lite"},
        "gemini",
    ),
}
LONG_PROMPT_SYSTEMS = {"gemini-3.1-flash-lite-long-prompt"}


# ---------------------------------------------------------------------------
# Labels
# ---------------------------------------------------------------------------


def load_labels(path: Path, allow_draft: bool) -> list[dict[str, Any]]:
    """Labelled articles; stops when a label was not checked by a person."""
    rows = [row for row in read_jsonl(path) if row.get("label_sentiment_bucket")]
    if not rows:
        raise SystemExit(f"{path} has no labelled rows. See eval/LABELING.md.")
    drafts = sum(row["label_source"] != "human" for row in rows)
    if drafts and not allow_draft:
        raise SystemExit(
            f"{drafts} of {len(rows)} labels are drafts no person has checked. "
            "Check them (eval/LABELING.md), or pass --allow-draft."
        )
    return rows


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    """Rows of a JSON Lines file; empty when it does not exist."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def bucket_score(score: float) -> str:
    """Bucket a -1..1 score the way the articles were labelled."""
    if score > BULLISH_THRESHOLD:
        return "bullish"
    if score < BEARISH_THRESHOLD:
        return "bearish"
    return "neutral"


# ---------------------------------------------------------------------------
# Running one system
# ---------------------------------------------------------------------------


@contextmanager
def configured(system: str) -> Iterator[dict[str, int]]:
    """Point the live service at one system; yields the tokens of the last call."""
    from app.config import settings
    from app.services import sentiment_service

    overrides, _ = SYSTEMS[system]
    # Paced in run_system instead, or the wait would be measured as latency.
    overrides = {"gemini_min_interval_seconds": 0.0, **overrides}
    saved = {name: getattr(settings, name) for name in overrides}
    prompt = sentiment_service.SENTIMENT_ANALYSIS_PROMPT
    analyze = sentiment_service.analyze_with_gemini
    tokens: dict[str, int] = {}

    async def counted(text: str) -> Any:
        output, used = await analyze(text)
        tokens.update(used)
        return output, used

    try:
        for name, value in overrides.items():
            setattr(settings, name, value)
        if system in LONG_PROMPT_SYSTEMS:
            sentiment_service.SENTIMENT_ANALYSIS_PROMPT = LONG_PROMPT_PATH.read_text(
                encoding="utf-8"
            )
        sentiment_service.analyze_with_gemini = counted
        yield tokens
    finally:
        for name, value in saved.items():
            setattr(settings, name, value)
        sentiment_service.SENTIMENT_ANALYSIS_PROMPT = prompt
        sentiment_service.analyze_with_gemini = analyze


async def run_system(system: str, rows: list[dict[str, Any]], path: Path) -> bool:
    """Score the articles that have no prediction yet; False when it had to stop."""
    from app.config import settings
    from app.models.schemas import NewsInput
    from app.services.gemini_client import InvalidSentimentOutput, SentimentUnavailable
    from app.services.sentiment_service import SentimentService

    interval = settings.gemini_min_interval_seconds
    expected_backend = SYSTEMS[system][1]
    service = SentimentService.__new__(SentimentService)  # no database needed
    done = {row["link"] for row in read_jsonl(path)}
    random.seed(20260218)  # the keyword scores contain random noise

    with configured(system) as tokens:
        for row in rows:
            if row["link"] in done:
                continue
            news = NewsInput(
                title=row["title"][:500],
                content=row["content"],
                link=row["link"],
                published_date=datetime.fromisoformat(row["published_at"]),
                symbol_hint=row.get("symbol_hint"),
            )
            tokens.clear()
            started = time.perf_counter()
            try:
                result = await service._analyze_sentiment(news)
            except InvalidSentimentOutput as exc:
                print(f"No usable answer for {row['title'][:60]!r}: {exc}")
                continue
            except SentimentUnavailable as exc:
                print(f"Stopped: {exc}. Run the same command again to continue.")
                return False
            elapsed = time.perf_counter() - started

            if result.backend != expected_backend:
                raise SystemExit(f"Expected {expected_backend}, got {result.backend}")
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as file:
                record = {
                    "link": row["link"],
                    "score": float(result.sentiment),
                    "emotion": result.emotion.value,
                    "symbol": result.symbol,
                    "reason": result.reason,
                    "backend": result.backend,
                    "latency_ms": round(elapsed * 1000, 1),
                    **tokens,
                }
                file.write(json.dumps(record, ensure_ascii=False) + "\n")
            if result.backend == "gemini":
                await asyncio.sleep(max(0.0, interval - elapsed))
    return True


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


def summarise(rows: list[dict[str, Any]], predictions: list[dict[str, Any]]) -> dict[str, Any]:
    """Quality, speed and size of one system on the articles it scored."""
    pairs = _pairs(rows, predictions)
    confusion = {actual: dict.fromkeys(BUCKETS, 0) for actual in BUCKETS}
    for label, prediction in pairs:
        confusion[label][bucket_score(prediction["score"])] += 1

    hits = sum(confusion[bucket][bucket] for bucket in BUCKETS)
    latencies = [prediction["latency_ms"] for _, prediction in pairs]
    tokens = [p for _, p in pairs if "input_tokens" in p]
    return {
        "n": len(pairs),
        "hits": hits,
        "accuracy": hits / len(pairs),
        "interval": wilson(hits, len(pairs)),
        "macro_f1": mean(_f1(confusion, bucket) for bucket in BUCKETS),
        "neutral_recall": confusion["neutral"]["neutral"]
        / max(1, sum(confusion["neutral"].values())),
        "confusion": confusion,
        "latency_p50_ms": percentile(latencies, 50),
        "latency_p95_ms": percentile(latencies, 95),
        "input_tokens": mean(p["input_tokens"] for p in tokens) if tokens else None,
        "output_tokens": mean(p["output_tokens"] for p in tokens) if tokens else None,
    }


def paired(
    rows: list[dict[str, Any]], first: list[dict[str, Any]], second: list[dict[str, Any]]
) -> dict[str, int]:
    """Who was right on the articles both systems scored."""
    counts = {"both": 0, "only_first": 0, "only_second": 0, "neither": 0}
    names = {(True, True): "both", (True, False): "only_first", (False, True): "only_second"}
    by_link = {p["link"]: p for p in second}
    for label, prediction in _pairs(rows, first):
        other = by_link.get(prediction["link"])
        if other:
            right = tuple(bucket_score(p["score"]) == label for p in (prediction, other))
            counts[names.get(right, "neither")] += 1
    return counts


def _pairs(
    rows: list[dict[str, Any]], predictions: list[dict[str, Any]]
) -> list[tuple[str, dict[str, Any]]]:
    by_link = {p["link"]: p for p in predictions}
    return [
        (row["label_sentiment_bucket"], by_link[row["link"]])
        for row in rows
        if row["link"] in by_link
    ]


def _f1(confusion: dict[str, dict[str, int]], bucket: str) -> float:
    right = confusion[bucket][bucket]
    predicted = sum(row[bucket] for row in confusion.values())
    actual = sum(confusion[bucket].values())
    return 2 * right / (predicted + actual) if right else 0.0


def wilson(passed: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% confidence interval of a rate."""
    rate = passed / total
    denominator = 1 + z**2 / total
    centre = rate + z**2 / (2 * total)
    margin = z * math.sqrt(rate * (1 - rate) / total + z**2 / (4 * total**2))
    return (centre - margin) / denominator, (centre + margin) / denominator


def percentile(values: list[float], percent: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(len(ordered) * percent / 100) - 1)]


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------


def read_runs() -> dict[str, list[dict[str, Any]]]:
    """The saved predictions of every system that was run."""
    runs = {name: read_jsonl(PREDICTIONS_DIR / f"{name}.jsonl") for name in SYSTEMS}
    return {name: predictions for name, predictions in runs.items() if predictions}


def render(rows: list[dict[str, Any]], runs: dict[str, list[dict[str, Any]]]) -> str:
    """The Markdown comparison of every system that has predictions."""
    summaries = {name: summarise(rows, predictions) for name, predictions in runs.items()}
    human = sum(row["label_source"] == "human" for row in rows)
    labels = Counter(row["label_sentiment_bucket"] for row in rows)
    largest = max(labels.values())
    measure = "Accuracy" if human == len(rows) else "Agreement with the labels"

    lines = [
        "# Sentiment backends compared",
        "",
        f"{len(rows)} crypto news articles, each scored by every system through the code that "
        "scores live news. A score above 0.2 counts as bullish and below -0.2 as bearish.",
        "",
        f"**{human} of {len(rows)} labels were checked by a person.** The rest are drafts "
        "written by a language model, so for those rows the table shows agreement between "
        "models, not accuracy. See `LABELING.md`.",
        "",
        f"| System | Articles | {measure} (95% interval) | Macro-F1 | Neutral recall "
        "| Latency p50 / p95 | Tokens in / out |",
        "|---|---|---|---|---|---|---|",
    ]
    for name, s in summaries.items():
        low, high = s["interval"]
        tokens = f"{s['input_tokens']:.0f} / {s['output_tokens']:.0f}" if s["input_tokens"] else "–"
        lines.append(
            f"| {name} | {s['n']} | {s['accuracy']:.1%} ({low:.0%}–{high:.0%}) "
            f"| {s['macro_f1']:.2f} | {s['neutral_recall']:.0%} "
            f"| {s['latency_p50_ms']:.0f} / {s['latency_p95_ms']:.0f} ms | {tokens} |"
        )
    lines += [
        "",
        f"Always answering \"{labels.most_common(1)[0][0]}\" would score "
        f"{largest / len(rows):.1%}. Latency was measured one article at a time and includes "
        "repeated calls while Gemini was overloaded.",
        "",
        "## Who is right on the same articles",
        "",
        "| First | Second | Both | Only first | Only second | Neither |",
        "|---|---|---|---|---|---|",
    ]
    for first, second in COMPARISONS:
        if first in runs and second in runs:
            counts = paired(rows, runs[first], runs[second])
            lines.append(
                f"| {first} | {second} | " + " | ".join(str(n) for n in counts.values()) + " |"
            )

    lines += ["", "## Confusion matrices", "", "Rows are labels, columns are predictions."]
    for name, s in summaries.items():
        lines += ["", f"**{name}**", "", "| | " + " | ".join(BUCKETS) + " |", "|---|---|---|---|"]
        lines += [
            f"| {actual} | " + " | ".join(str(s["confusion"][actual][p]) for p in BUCKETS) + " |"
            for actual in BUCKETS
        ]
    return "\n".join(lines) + "\n"


COMPARISONS = [
    ("gemini-3.1-flash-lite", "gemini-3.1-flash-lite-long-prompt"),
    ("gemini-3.1-flash-lite", "gemini-3.5-flash-lite"),
    ("gemini-3.1-flash-lite", "local-base"),
    ("local-base", "local-student"),
    ("local-base", "keywords"),
]


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--allow-draft", action="store_true", help="accept unchecked labels")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run", help="score the articles").add_argument("system", choices=SYSTEMS)
    commands.add_parser("report", help="write eval/report.md")
    args = parser.parse_args()

    rows = load_labels(LABELS_PATH, args.allow_draft)
    if args.command == "run":
        path = PREDICTIONS_DIR / f"{args.system}.jsonl"
        finished = asyncio.run(run_system(args.system, rows, path))
        print(f"{args.system}: {len(read_jsonl(path))} of {len(rows)} articles scored")
        raise SystemExit(0 if finished else 2)

    text = render(rows, read_runs())
    REPORT_PATH.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
