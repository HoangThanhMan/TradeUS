"""
Summarise the recorded chat turns: speed, tokens, cost and failures.

    python -m scripts.trace_report            # the last 7 days
    python -m scripts.trace_report --days 1

Set LLM_PRICE_INPUT_PER_M and LLM_PRICE_OUTPUT_PER_M before the service answers, or
the cost of its turns is unknown. The records are described in app/trace_store.py.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from statistics import median, quantiles
from typing import Any

from pymongo import MongoClient
from pymongo.collection import Collection

from app.config import settings
from app.trace_store import COLLECTION

Record = dict[str, Any]


def read_turns(collection: Collection, since: datetime) -> list[Record]:
    """Every turn recorded after ``since``."""
    return list(collection.find({"created_at": {"$gte": since}}))


def render(turns: list[Record], days: int) -> str:
    """The summary as Markdown."""
    period = "the last day" if days == 1 else f"the last {days} days"
    if not turns:
        return f"No chat turns in {period}."

    def share(count: int, total: int = len(turns)) -> str:
        return f"{count} ({count / total:.0%})"

    outcomes = Counter(turn["outcome"] for turn in turns)
    by_rules = sum(turn["backend"] == "rules" for turn in turns)
    unverified = sum(turn["grounding"]["unverified"] > 0 for turn in turns)
    discarded = sum(turn["grounding"]["discarded"] > 0 for turn in turns)
    # Rules answer at once, and an unfinished turn says nothing about speed.
    answers = [t for t in turns if t["backend"] == "gemini" and t["outcome"] == "answered"]
    tokens = [turn["tokens"] for turn in turns]

    lines = [
        f"{len(turns)} chat {'turn' if len(turns) == 1 else 'turns'} in {period}",
        "",
        "| | |",
        "|---|---|",
        f"| Answered by the rules | {share(by_rules)} |",
        f"| Cut off by the model | {share(outcomes['cut off'])} |",
        f"| Cancelled by the user | {share(outcomes['cancelled'])} |",
        f"| Crashed | {share(outcomes['crashed'])} |",
        f"| Shown with a figure or source that is not in the data | {share(unverified)} |",
        f"| Invented or outdated figures replaced by a lookup | {share(discarded)} |",
        f"| First text after, p50 / p95 | {_seconds([t['first_text_ms'] for t in answers])} |",
        f"| Whole answer after, p50 / p95 | {_seconds([t['total_ms'] for t in answers])} |",
        f"| Tokens per turn / in total | {sum(tokens) / len(turns):,.0f} / {sum(tokens):,} |",
        f"| Cost per turn / in total | {_cost(turns)} |",
    ]

    calls = defaultdict(list)
    for turn in turns:
        for tool in turn["tools"]:
            calls[tool["name"]].append(tool)
    if calls:
        lines += ["", "| Tool | Calls | Failed | p50 |", "|---|---|---|---|"]
    for name, made in sorted(calls.items()):
        failed = sum(not call["ok"] for call in made)
        speed = median(call["duration_ms"] for call in made)
        lines.append(f"| {name} | {len(made)} | {share(failed, len(made))} | {speed:.0f} ms |")

    errors = Counter(turn["error"] for turn in turns if turn["error"])
    if errors:
        lines += ["", "| Error | Turns |", "|---|---|"]
    lines += [f"| {error} | {count} |" for error, count in errors.most_common()]
    return "\n".join(lines)


def _seconds(values: list[float]) -> str:
    if not values:
        return "–"
    p95 = quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 else values[0]
    return f"{median(values) / 1000:.1f} s / {p95 / 1000:.1f} s"


def _cost(turns: list[Record]) -> str:
    unknown = sum(turn["cost_usd"] is None for turn in turns)
    if unknown:
        return f"unknown for {unknown} {'turn' if unknown == 1 else 'turns'}: no price was set"
    total = sum(turn["cost_usd"] for turn in turns)
    return f"${total / len(turns):.5f} / ${total:.4f}"


def main() -> None:
    """Command line entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--days", type=int, default=7)
    days = parser.parse_args().days
    with MongoClient(settings.mongodb_url, serverSelectionTimeoutMS=5000) as client:
        since = datetime.now(timezone.utc) - timedelta(days=days)
        print(render(read_turns(client[settings.memory_database][COLLECTION], since), days))


if __name__ == "__main__":
    main()
