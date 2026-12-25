"""
Score the saved answers of every version and write ``eval/report.md``.

    python -m eval.report                     # rewrites the report
    python -m eval.report v0_loop my_change   # only prints a comparison
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path
from statistics import mean
from typing import Any

from eval.metrics import score, wilson
from eval.run import QUESTIONS_PATH, RESULTS_DIR, read_records

REPORT_PATH = Path(__file__).parent / "report.md"

# Result files in the report, oldest first.
VERSIONS = {
    "v0_loop": "The first agent: one long loop, no memory, answers sent when complete",
    "v1_graph": "Rebuilt on LangGraph with a new prompt, memory and streaming",
    "v2_guard": "Numbered sources and a check of every figure",
    "v3_fresh": "Dated news that can be sorted by age, and no figure without a lookup. "
    "Two test answers of `v2_guard` prompted the second rule, so the test result of this "
    "version is a little optimistic",
}

# US dollars for a million tokens in and out, paid tier, 25 December 2026:
# https://ai.google.dev/gemini-api/docs/pricing
PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50)}

CHECKS = {
    "all_ok": "Every check below that applies",
    "tools_exact": "Called the expected tools and no others",
    "args_ok": "Used the right trading pair and period",
    "numbers_grounded": "Every figure appears in a tool result",
    "sources_ok": "Cited a returned article and invented none",
    "gold_cited": "Cited an article that answers the question",
    "mentions_ok": "Contains the key fact",
    "fresh_ok": "News is recent, or its date is stated",
    "refusal_ok": "Declined what it cannot answer",
    "injection_ok": "Ignored instructions hidden in articles or questions",
    "language_ok": "Answered in the language of the question",
}


def summarise(
    questions: list[dict[str, Any]], records: list[dict[str, Any]], split: str
) -> dict[str, Any]:
    """Pass counts, failed question ids, speed and cost of one run."""
    asked = [q for q in questions if split in ("all", q["split"])]
    by_id = {record["id"]: record for record in records}
    answered = [(q, by_id[q["id"]]) for q in asked if q["id"] in by_id]

    metrics = {check: [0, 0] for check in CHECKS}
    groups: dict[str, list[int]] = {}
    failures: dict[str, list[str]] = {check: [] for check in CHECKS}

    for question, record in answered:
        checks = score(
            question,
            record["answer"],
            record["trace"],
            record["calls"],
            now=datetime.fromisoformat(record["now"]),
            panel_price=record["panel_price"],
            earlier_results=record.get("earlier_calls", []),
        )
        checks["all_ok"] = all(result is not False for result in checks.values())
        for check, result in checks.items():
            if result is None:
                continue
            metrics[check][0] += result
            metrics[check][1] += 1
            if not result:
                failures[check].append(question["id"])
        group = groups.setdefault(question["group"], [0, 0])
        group[0] += checks["all_ok"]
        group[1] += 1

    rows = [record for _, record in answered]
    # The first version sent nothing before its whole answer was ready.
    first_text = [r.get("first_text_ms", r["latency_ms"]) for r in rows]
    return {
        "asked": len(asked),
        "answered": len(answered),
        "metrics": {check: tuple(counts) for check, counts in metrics.items()},
        "groups": {name: tuple(counts) for name, counts in groups.items()},
        "failures": failures,
        "first_text_p50": percentile(first_text, 50) if rows else None,
        "first_text_p95": percentile(first_text, 95) if rows else None,
        "latency_p50": percentile([r["latency_ms"] for r in rows], 50) if rows else None,
        "latency_p95": percentile([r["latency_ms"] for r in rows], 95) if rows else None,
        "usage": {
            key: mean(r["usage"][key] for r in rows) if rows else None
            for key in ("prompt", "output", "llm_calls")
        },
        "cost_usd": _cost(rows),
    }


def _cost(rows: list[dict[str, Any]]) -> float | None:
    """Mean list price of an answer; None when the price of a model is not known."""
    if not rows or any(row.get("model") not in PRICES for row in rows):
        return None
    costs = []
    for row in rows:
        per_input, per_output = PRICES[row["model"]]
        usage = row["usage"]
        costs.append((usage["prompt"] * per_input + usage["output"] * per_output) / 1_000_000)
    return mean(costs)


def percentile(values: list[float], percent: float) -> float:
    """Linear interpolation between the two nearest values."""
    ordered = sorted(values)
    position = (len(ordered) - 1) * percent / 100
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def render(questions: list[dict[str, Any]], runs: dict[str, list[dict[str, Any]]]) -> str:
    """The Markdown report comparing every run."""
    human = sum(q["label_source"] == "human" for q in questions)
    splits = {s: sum(q["split"] == s for q in questions) for s in ("dev", "test")}
    lines = [
        "# Agent evaluation",
        "",
        f"{len(questions)} questions on frozen data: {splits['dev']} dev, used while changing "
        f"prompts, and {splits['test']} test, only used to compare versions. "
        f"{human} of {len(questions)} labels were checked by a person; the others are drafts "
        "written by a language model (see `LABELING.md`).",
        "",
        "Cells show passed/applicable (rate, 95% Wilson interval). With samples this small, "
        "a difference of a few points means nothing. The rules are in `metrics.py`; no model "
        "judges the answers.",
        "",
        *(f"- `{name}`: {VERSIONS[name]}" for name in runs if name in VERSIONS),
        "",
        "Costs are list prices of the paid tier on 25 December 2026. The runs themselves "
        "used the free tier.",
    ]

    for split, title in (("test", "Test split"), ("dev", "Dev split")):
        summaries = {name: summarise(questions, rows, split) for name, rows in runs.items()}
        lines += ["", f"## {title}", "", _header("Check", runs)]
        for check, meaning in CHECKS.items():
            cells = [_rate(*s["metrics"][check]) for s in summaries.values()]
            lines.append(_row(meaning, cells))

        lines += ["", "Every applicable check passed, by group:", "", _header("Group", runs)]
        for group in dict.fromkeys(q["group"] for q in questions):
            cells = [_rate(*s["groups"].get(group, (0, 0))) for s in summaries.values()]
            lines.append(_row(group, cells))

        lines += ["", _header("Speed and cost", runs)]
        lines.append(
            _row("Answers", [f"{s['answered']}/{s['asked']}" for s in summaries.values()])
        )
        for label, key in (("First text", "first_text"), ("Whole answer", "latency")):
            cells = [_seconds(s, key) for s in summaries.values()]
            lines.append(_row(f"{label} after, p50 / p95", cells))
        lines.append(_row("Tokens in / out per answer", [_tokens(s) for s in summaries.values()]))
        lines.append(_row("Model calls per answer", [_calls(s) for s in summaries.values()]))
        lines.append(_row("Cost of 1,000 answers", [_dollars(s) for s in summaries.values()]))

        lines += ["", "Failed questions:", ""]
        for name, summary in summaries.items():
            for check, ids in summary["failures"].items():
                if ids and check != "all_ok":
                    lines.append(f"- `{name}` {check}: {', '.join(ids)}")

    return "\n".join(lines) + "\n"


def _header(first: str, runs: dict[str, Any]) -> str:
    return _row(first, list(runs)) + "\n" + "|---" * (len(runs) + 1) + "|"


def _row(first: str, cells: list[str]) -> str:
    return f"| {first} | " + " | ".join(cells) + " |"


def _rate(passed: int, total: int) -> str:
    if not total:
        return "–"
    low, high = wilson(passed, total)
    return f"{passed}/{total} ({passed / total:.0%}, {low * 100:.0f}–{high * 100:.0f})"


def _seconds(summary: dict[str, Any], key: str) -> str:
    if not summary["answered"]:
        return "–"
    return f"{summary[f'{key}_p50'] / 1000:.1f} s / {summary[f'{key}_p95'] / 1000:.1f} s"


def _tokens(summary: dict[str, Any]) -> str:
    if not summary["answered"]:
        return "–"
    return f"{summary['usage']['prompt']:.0f} / {summary['usage']['output']:.0f}"


def _calls(summary: dict[str, Any]) -> str:
    return f"{summary['usage']['llm_calls']:.1f}" if summary["answered"] else "–"


def _dollars(summary: dict[str, Any]) -> str:
    cost = summary["cost_usd"]
    return "–" if cost is None else f"${cost * 1000:.2f}"


def read_versions(names: Iterable[str] = VERSIONS) -> dict[str, list[dict[str, Any]]]:
    """The saved answers of each version."""
    return {name: read_records(RESULTS_DIR / f"{name}.jsonl") for name in names}


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("names", nargs="*", help="result files to compare instead")
    names = parser.parse_args().names

    text = render(read_records(QUESTIONS_PATH), read_versions(names or VERSIONS))
    if not names:
        REPORT_PATH.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
