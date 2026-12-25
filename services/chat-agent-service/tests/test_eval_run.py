"""
Tests for the evaluation runner and its report.

A full run takes hundreds of free-tier calls, so it must survive interruption
and must never count a fallback answer as the agent's own.
"""

import asyncio
import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import Agent
from app.llm import LLMUnavailable
from eval.report import REPORT_PATH, percentile, read_versions, render, summarise
from eval.run import (
    QUESTIONS_PATH,
    PacedLLM,
    Pacer,
    ask_agent,
    read_records,
    run_questions,
)
from tests.fakes import FakeLLM, call, tiny_world


class Clock:
    """Fake time: sleeping moves it forward."""

    def __init__(self):
        self.now = 1000.0
        self.slept = []

    def __call__(self):
        return self.now

    async def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def question(id_, **overrides):
    return {
        "id": id_,
        "group": "price",
        "split": "dev",
        "turns": ["What is the price of BTC?"],
        "symbol": "BTCUSDT",
        "expected_tools": ["get_market_snapshot"],
        "expected_symbols": ["BTCUSDT"],
        "answerable": True,
        "label_source": "draft",
        **overrides,
    }


def record(id_, backend="gemini", error=None, answer="BTC is at $49,372.", **overrides):
    return {
        "id": id_,
        "answer": answer,
        "trace": {"backend": backend, "error": error},
        "calls": [
            {
                "name": "get_market_snapshot",
                "arguments": {"symbol": "BTCUSDT"},
                "result": {"last_close": 49372.12},
            }
        ],
        "latency_ms": 2000,
        "usage": {"prompt": 900, "output": 100, "llm_calls": 2},
        "now": "2026-12-25T07:00:00+00:00",
        "panel_price": None,
        **overrides,
    }


def execute(ids, ask, path):
    clock = Clock()
    outcome = asyncio.run(
        run_questions(
            [question(i) for i in ids],
            ask,
            path,
            pacer=Pacer(clock=clock, sleep=clock.sleep),
            sleep=clock.sleep,
        )
    )
    saved = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
    return outcome, [row["id"] for row in saved], clock


class TestRunner:
    """What ends up in the result file."""

    def test_saves_every_answer(self, tmp_path):
        async def ask(q):
            return record(q["id"])

        outcome, saved, _ = execute(["a", "b"], ask, tmp_path / "r.jsonl")
        assert saved == ["a", "b"]
        assert (outcome.failed, outcome.stopped) == ([], False)

    def test_continues_where_it_stopped(self, tmp_path):
        path = tmp_path / "r.jsonl"
        path.write_text(json.dumps(record("a")) + "\n")
        asked = []

        async def ask(q):
            asked.append(q["id"])
            return record(q["id"])

        _, saved, _ = execute(["a", "b"], ask, path)
        assert asked == ["b"]
        assert saved == ["a", "b"]

    def test_a_fallback_answer_is_retried(self, tmp_path):
        attempts = []

        async def ask(q):
            attempts.append(q["id"])
            if len(attempts) < 3:
                return record(q["id"], backend="rules", error="ServiceUnavailable: 503")
            return record(q["id"])

        outcome, saved, clock = execute(["a"], ask, tmp_path / "r.jsonl")
        assert saved == ["a"]
        assert outcome.failed == []
        assert clock.slept == [60, 60]

    def test_a_question_that_keeps_failing_is_left_out(self, tmp_path):
        async def ask(q):
            if q["id"] == "a":
                return record("a", backend="rules", error="ServiceUnavailable: 503")
            return record(q["id"])

        outcome, saved, _ = execute(["a", "b"], ask, tmp_path / "r.jsonl")
        assert saved == ["b"]
        assert outcome.failed == ["a"]

    def test_an_answer_that_was_cut_off_is_retried(self, tmp_path):
        errors = ["HTTP 503", None]

        async def ask(q):
            return record(q["id"], error=errors.pop(0))

        outcome, saved, _ = execute(["a"], ask, tmp_path / "r.jsonl")
        assert (saved, errors, outcome.failed) == (["a"], [], [])

    def test_stops_when_the_daily_quota_is_used_up(self, tmp_path):
        asked = []

        async def ask(q):
            asked.append(q["id"])
            if q["id"] == "b":
                error = "HTTP 429 GenerateRequestsPerDayPerProjectPerModel-FreeTier"
                return record("b", backend="rules", error=error)
            return record(q["id"])

        outcome, saved, _ = execute(["a", "b", "c"], ask, tmp_path / "r.jsonl")
        assert saved == ["a"]
        assert asked == ["a", "b"]
        assert outcome.stopped is True


class TestAskingTheAgent:
    """One record per question, whatever the length of the conversation."""

    @staticmethod
    def ask(llm, *turns):
        async def conversation():
            paced = PacedLLM(llm, Pacer())
            agent = Agent(paced, InMemorySaver)
            with tiny_world() as world:
                return await ask_agent(agent, paced, world, question("q", turns=list(turns)))

        return asyncio.run(conversation())

    def test_a_single_question(self):
        llm = FakeLLM([call("get_market_snapshot", symbol="BTC")], ["BTC is ", "at $49,372."])
        saved = self.ask(llm, "BTC price?")
        assert saved["answer"] == "BTC is at $49,372."
        assert [c["result"]["last_close"] for c in saved["calls"]] == [49372.12]
        assert saved["earlier_calls"] == []
        assert saved["usage"] == {"prompt": 200, "output": 40, "llm_calls": 2}
        assert 0 <= saved["first_text_ms"] <= saved["latency_ms"]
        assert saved["panel_price"] == 49372.12
        assert "$49,372.12" in llm.requests[0].system

    def test_a_conversation_is_asked_from_the_start(self):
        llm = FakeLLM(
            [call("get_market_snapshot", symbol="BTC")],
            ["BTC is at $49,372."],
            ["Up 4.66%."],
        )
        saved = self.ask(llm, "BTC price?", "And the change?")
        assert [c.role for c in llm.requests[-1].contents] == [
            "user", "model", "user", "model", "user",
        ]  # fmt: skip
        assert saved["answer"] == "Up 4.66%."
        assert saved["calls"] == []
        assert [c["name"] for c in saved["earlier_calls"]] == ["get_market_snapshot"]
        assert saved["usage"]["llm_calls"] == 1

    def test_an_earlier_turn_without_the_model_fails_the_question(self):
        llm = FakeLLM([LLMUnavailable("HTTP 503")], ["Never asked."])
        assert self.ask(llm, "BTC price?", "And ETH?")["trace"]["error"] == "HTTP 503"
        assert len(llm.requests) == 1


class TestPacer:
    """At most 12 calls in any minute, without waiting inside a measured answer."""

    def test_waits_before_a_question_that_could_exceed_the_limit(self):
        clock = Clock()
        pacer = Pacer(limit=12, reserve=4, clock=clock, sleep=clock.sleep)
        for _ in range(9):
            pacer.record()
            clock.now += 1

        asyncio.run(pacer.wait())
        assert sum(clock.slept) == pytest.approx(51)  # the first call is a minute old

    def test_does_not_wait_below_the_limit(self):
        clock = Clock()
        pacer = Pacer(limit=12, reserve=4, clock=clock, sleep=clock.sleep)
        for _ in range(8):
            pacer.record()
        asyncio.run(pacer.wait())
        assert clock.slept == []


class TestReport:
    """Rates carry their sample size and interval."""

    QUESTIONS = [question("a"), question("b"), question("c", split="test")]
    RECORDS = [
        record("a"),
        record("b", answer="BTC is at $51,000.", latency_ms=4000),
        record("c"),
    ]

    def test_counts_only_applicable_rules(self):
        summary = summarise(self.QUESTIONS, self.RECORDS, "dev")
        assert summary["metrics"]["numbers_grounded"] == (1, 2)
        assert summary["metrics"]["tools_exact"] == (2, 2)
        assert summary["metrics"]["fresh_ok"] == (0, 0)
        assert summary["metrics"]["all_ok"] == (1, 2)
        assert summary["failures"]["numbers_grounded"] == ["b"]

    def test_missing_answers_are_visible(self):
        summary = summarise(self.QUESTIONS, self.RECORDS[:1], "dev")
        assert (summary["answered"], summary["asked"]) == (1, 2)

    def test_time_to_the_first_text(self):
        """The first version sent nothing before its answer was complete."""
        rows = [record("a"), record("b", first_text_ms=500)]
        assert summarise(self.QUESTIONS, rows, "dev")["first_text_p50"] == 1250

    def test_figures_of_an_earlier_turn_are_known(self):
        rows = [record("a")]
        rows[0].update(earlier_calls=rows[0]["calls"], calls=[])
        summary = summarise(self.QUESTIONS, rows, "dev")
        assert summary["metrics"]["numbers_grounded"] == (1, 1)
        assert summary["metrics"]["tools_exact"] == (0, 1)

    def test_percentiles(self):
        assert percentile([1, 2, 3, 4], 50) == 2.5
        assert percentile([5], 95) == 5

    def test_cost_at_the_list_price_of_the_model(self):
        """$0.30 for a million tokens in and $2.50 for a million out."""
        rows = [record("a", model="gemini-3.5-flash-lite")]
        rows[0]["usage"].update(prompt=2000, output=200)
        summary = summarise(self.QUESTIONS, rows, "dev")
        assert summary["cost_usd"] == pytest.approx(0.0006 + 0.0005)
        assert "| Cost of 1,000 answers | $1.10 |" in render(self.QUESTIONS, {"new": rows})

    def test_the_cost_of_another_model_is_unknown(self):
        rows = [record("a", model="some-model")]
        assert summarise(self.QUESTIONS, rows, "dev")["cost_usd"] is None
        assert "| Cost of 1,000 answers | – |" in render(self.QUESTIONS, {"new": rows})

    def test_markdown(self):
        text = render(self.QUESTIONS, {"v0_loop": self.RECORDS})
        assert "1/2 (50%, 9–91)" in text
        assert "0 of 3 labels were checked by a person" in text
        assert "- `v0_loop`: The first agent" in text

    def test_the_committed_report_matches_the_committed_answers(self):
        """No number in it was typed by hand or left over from an earlier rule."""
        text = render(read_records(QUESTIONS_PATH), read_versions())
        assert text == REPORT_PATH.read_text(encoding="utf-8")
