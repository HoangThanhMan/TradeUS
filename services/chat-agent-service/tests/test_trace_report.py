"""The summary of recorded turns that ``scripts/trace_report.py`` prints."""

from datetime import datetime, timedelta, timezone

import mongomock

from scripts.trace_report import read_turns, render

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)


def turn(**changes):
    return {
        "created_at": NOW,
        "backend": "gemini",
        "outcome": "answered",
        "error": None,
        "tools": [{"name": "search_news", "duration_ms": 500.0, "ok": True}],
        "tokens": 2000,
        "cost_usd": 0.001,
        "grounding": {"sources": 1, "unverified": 0, "discarded": 0},
        "first_text_ms": 1000,
        "total_ms": 2000,
        **changes,
    }


def test_speed_counts_only_finished_answers_of_the_model():
    """Rules answer at once and a cancelled turn has no end."""
    text = render(
        [
            turn(),
            turn(first_text_ms=3000, total_ms=6000),
            turn(backend="rules", tokens=0, cost_usd=0.0, first_text_ms=10, total_ms=20),
            turn(outcome="cancelled", first_text_ms=None, total_ms=90_000),
        ],
        days=7,
    )

    assert "4 chat turns in the last 7 days" in text
    assert "| First text after, p50 / p95 | 2.0 s / 2.9 s |" in text
    assert "| Whole answer after, p50 / p95 | 4.0 s / 5.8 s |" in text
    assert "| Answered by the rules | 1 (25%) |" in text
    assert "| Cancelled by the user | 1 (25%) |" in text


def test_tokens_and_cost_include_what_unfinished_turns_used():
    text = render([turn(), turn(outcome="cut off", tokens=1000, cost_usd=0.0005)], days=1)

    assert "2 chat turns in the last day" in text
    assert "| Tokens per turn / in total | 1,500 / 3,000 |" in text
    assert "| Cost per turn / in total | $0.00075 / $0.0015 |" in text


def test_the_cost_is_unknown_without_prices():
    text = render([turn(cost_usd=None), turn()], days=7)

    assert "| Cost per turn / in total | unknown for 1 turn" in text


def test_failing_tools_and_errors_stand_out():
    failed = {"name": "search_news", "duration_ms": 9000.0, "ok": False}
    text = render(
        [turn(), turn(tools=[failed]), turn(backend="rules", error="HTTP 429")],
        days=7,
    )

    assert "| search_news | 3 | 1 (33%) | 500 ms |" in text
    assert "| HTTP 429 | 1 |" in text


def test_answers_and_drafts_that_are_not_in_the_data_are_counted():
    warned = turn(grounding={"sources": 0, "unverified": 2, "discarded": 0})
    replaced = turn(grounding={"sources": 0, "unverified": 0, "discarded": 3})
    text = render([turn(), warned, replaced, replaced], days=7)

    assert "| Shown with a figure or source that is not in the data | 1 (25%) |" in text
    assert "| Invented or outdated figures replaced by a lookup | 2 (50%) |" in text


def test_nothing_recorded():
    assert render([], days=7) == "No chat turns in the last 7 days."


def test_reads_only_the_chosen_period():
    collection = mongomock.MongoClient().db.agent_traces
    collection.insert_many([turn(), turn(created_at=NOW - timedelta(days=8))])

    assert len(read_turns(collection, since=NOW - timedelta(days=7))) == 1
