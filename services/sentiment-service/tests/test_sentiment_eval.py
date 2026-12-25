"""Tests for the comparison of sentiment backends in ``eval/evaluate.py``."""

import asyncio
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.config import settings  # noqa: E402
from app.models.schemas import SentimentLLMOutput  # noqa: E402
from app.services import sentiment_service  # noqa: E402
from app.services.gemini_client import SentimentUnavailable  # noqa: E402
from eval import build_labeled_set, evaluate  # noqa: E402


def article(name, bucket="bullish", source="human"):
    return {
        "link": f"https://example.com/{name}",
        "title": f"Title {name}",
        "content": "Bitcoin moved a little today.",
        "published_at": "2026-12-24T10:00:00",
        "symbol_hint": "BTC-USD",
        "label_sentiment_bucket": bucket,
        "label_emotion": "Optimism",
        "label_source": source,
    }


def prediction(name, score, **overrides):
    return {
        "link": f"https://example.com/{name}",
        "score": score,
        "emotion": "Optimism",
        "backend": "gemini",
        "latency_ms": 1000,
        "input_tokens": 380,
        "output_tokens": 80,
        **overrides,
    }


class TestLabels:
    """Draft labels must never pass for human judgement by accident."""

    def write(self, tmp_path, rows):
        path = tmp_path / "set.jsonl"
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return path

    def test_draft_labels_are_refused(self, tmp_path):
        path = self.write(tmp_path, [article("a"), article("b", source="llm_draft")])
        with pytest.raises(SystemExit, match="1 of 2 labels"):
            evaluate.load_labels(path, allow_draft=False)

    def test_draft_labels_can_be_allowed(self, tmp_path):
        path = self.write(tmp_path, [article("a", source="llm_draft")])
        assert len(evaluate.load_labels(path, allow_draft=True)) == 1

    def test_human_labels_need_no_flag(self, tmp_path):
        path = self.write(tmp_path, [article("a")])
        assert len(evaluate.load_labels(path, allow_draft=False)) == 1


class TestRun:
    """A run goes through the live service and survives interruption."""

    @pytest.fixture
    def scores(self, monkeypatch):
        """Replace the model call with a queue of answers or errors."""
        queue = []

        async def analyze(prompt):
            step = queue.pop(0)
            if isinstance(step, Exception):
                raise step
            output = SentimentLLMOutput(
                symbol="BTCUSDT", sentiment=step, emotion="Optimism", reason="It moved a little."
            )
            analyze.prompts.append(prompt)
            return output, {"input_tokens": 380, "output_tokens": 80}

        analyze.prompts = []
        monkeypatch.setattr(sentiment_service, "analyze_with_gemini", analyze)
        monkeypatch.setattr(settings, "gemini_min_interval_seconds", 0.0)
        monkeypatch.setattr(settings, "sentiment_backend", "gemini")
        monkeypatch.setattr(settings, "use_mock_llm", False)
        queue_and_prompts = type("Scores", (), {"queue": queue, "prompts": analyze.prompts})
        return queue_and_prompts

    def run(self, system, rows, path):
        return asyncio.run(evaluate.run_system(system, rows, path))

    def test_saves_score_tokens_and_backend(self, scores, tmp_path):
        scores.queue.extend([0.5])
        path = tmp_path / "p.jsonl"
        assert self.run("gemini-3.1-flash-lite", [article("a")], path) is True
        saved = json.loads(path.read_text())
        assert saved["link"] == "https://example.com/a"
        assert saved["score"] == 0.5
        assert (saved["input_tokens"], saved["output_tokens"]) == (380, 80)
        assert saved["backend"] == "gemini"

    def test_an_outage_keeps_what_is_done_and_a_rerun_continues(self, scores, tmp_path):
        path = tmp_path / "p.jsonl"
        rows = [article("a"), article("b")]
        scores.queue.extend([0.5, SentimentUnavailable("HTTP 429")])
        assert self.run("gemini-3.1-flash-lite", rows, path) is False
        scores.queue.append(-0.4)
        assert self.run("gemini-3.1-flash-lite", rows, path) is True
        links = [json.loads(line)["link"] for line in path.read_text().splitlines()]
        assert links == [row["link"] for row in rows]

    def test_the_long_prompt_is_only_used_for_its_own_system(self, scores, tmp_path):
        scores.queue.extend([0.1, 0.1])
        self.run("gemini-3.1-flash-lite-long-prompt", [article("a")], tmp_path / "1.jsonl")
        self.run("gemini-3.1-flash-lite", [article("a")], tmp_path / "2.jsonl")
        long, short = scores.prompts
        assert "ANALYSIS FRAMEWORK" in long
        assert "ANALYSIS FRAMEWORK" not in short
        assert "Title a" in long
        assert "BTCUSDT" in long

    def test_settings_are_restored(self, scores, tmp_path):
        before = settings.gemini_model
        scores.queue.append(0.1)
        self.run("gemini-3.5-flash-lite", [article("a")], tmp_path / "p.jsonl")
        assert settings.gemini_model == before

    def test_a_wrong_backend_is_an_error(self, scores, tmp_path):
        """The service falls back to Gemini when the local model fails to load."""
        scores.queue.append(0.1)
        with pytest.raises(SystemExit, match="local:base"):
            self.run("local-base", [article("a")], tmp_path / "p.jsonl")


class TestSummary:
    """The numbers of the report, on a hand-computed example."""

    ROWS = [
        article("a", "bullish"),
        article("b", "bullish"),
        article("c", "neutral"),
        article("d", "bearish"),
    ]
    PREDICTIONS = [
        prediction("a", 0.5),
        prediction("b", 0.1, latency_ms=3000),
        prediction("c", 0.0),
        prediction("d", -0.9),
    ]

    def test_metrics(self):
        result = evaluate.summarise(self.ROWS, self.PREDICTIONS)
        assert result["n"] == 4
        assert result["accuracy"] == 0.75
        assert result["neutral_recall"] == 1.0
        # F1: bullish 2/3, neutral 2/3, bearish 1
        assert result["macro_f1"] == pytest.approx(7 / 9)
        assert result["confusion"]["bullish"] == {"bullish": 1, "neutral": 1, "bearish": 0}
        assert result["latency_p50_ms"] == 1000
        assert result["input_tokens"] == 380

    def test_paired_counts(self):
        other = [
            prediction("a", 0.5),
            prediction("b", 0.5),
            prediction("c", 0.9),
            prediction("d", 0.0),
        ]
        assert evaluate.paired(self.ROWS, self.PREDICTIONS, other) == {
            "both": 1,
            "only_first": 2,
            "only_second": 1,
            "neither": 0,
        }

    def test_report_names_the_state_of_the_labels(self):
        rows = [*self.ROWS[:3], article("d", "bearish", source="llm_draft")]
        text = evaluate.render(rows, {"keywords": self.PREDICTIONS})
        assert "3 of 4 labels" in text
        assert "Accuracy" not in text  # agreement with a draft is not accuracy
        assert "75.0%" in text
        assert "| keywords | 4 |" in text


class TestWorksheet:
    """Adding articles to label must not lose the labels already there."""

    def stored(self, name):
        """An article as ``load_articles`` returns it."""
        return {
            "id": name,
            "source": "yahoo",
            "title": f"Title {name}",
            "content": "Bitcoin moved a little today.",
            "link": f"https://example.com/{name}",
            "published_at": "2026-12-24T10:00:00",
            "symbol_hint": "BTC-USD",
        }

    def test_new_articles_are_added_below_the_labelled_ones(self, tmp_path):
        """The labelled article "old" has left the database since."""
        path = tmp_path / "set.jsonl"
        path.write_text(json.dumps(article("old")) + "\n" + json.dumps(article("a")) + "\n")

        added = build_labeled_set.add_articles([self.stored(n) for n in "abc"], 5, path)

        rows = [json.loads(line) for line in path.read_text().splitlines()]
        assert added == 2
        assert rows[:2] == [article("old"), article("a")]
        assert {row["title"] for row in rows[2:]} == {"Title b", "Title c"}
        assert all(row["label_sentiment_bucket"] is None for row in rows[2:])


def test_the_committed_report_matches_the_committed_predictions():
    """No number in it was typed by hand or left over from an earlier run."""
    rows = evaluate.load_labels(evaluate.LABELS_PATH, allow_draft=True)

    assert evaluate.render(rows, evaluate.read_runs()) == evaluate.REPORT_PATH.read_text(
        encoding="utf-8"
    )
