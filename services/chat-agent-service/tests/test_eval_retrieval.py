"""The arithmetic behind ``eval/retrieval_report.md``."""

import pytest

from eval.retrieval_report import (
    REPORT_PATH,
    Experiment,
    choose_variant,
    pick_threshold,
    read_experiment,
    recall_at_5,
    reciprocal_rank,
    render,
)


class TestRecall:
    """How many of the relevant articles the agent gets to see."""

    def test_counts_only_the_first_five(self):
        assert recall_at_5(["a", "x", "b", "y", "z", "c"], {"a", "b", "c"}) == pytest.approx(2 / 3)

    def test_five_hits_are_a_full_score(self):
        """Seven relevant articles cannot fit into five places."""
        relevant = set("abcdefg")
        assert recall_at_5(list("abcde"), relevant) == 1


class TestReciprocalRank:
    def test_first_relevant_article(self):
        assert reciprocal_rank(["x", "a", "b"], {"a", "b"}) == 0.5

    def test_nothing_within_ten(self):
        assert reciprocal_rank(["x"] * 10 + ["a"], {"a"}) == 0


class TestThreshold:
    """Below it, an article is not worth showing."""

    def test_highest_one_that_costs_at_most_two_points_of_recall(self):
        ranked = {
            "q1": [("a", 0.80), ("x", 0.60)],
            "q2": [("b", 0.70), ("y", 0.50)],
        }
        relevant = {"q1": {"a"}, "q2": {"b"}}
        assert pick_threshold(ranked, relevant) == 0.70


class TestChoice:
    """The rule was written down before the first run."""

    def row(self, recall, p95=10.0):
        return {"recall": recall, "p95_ms": p95}

    def test_a_small_gain_is_not_worth_more_machinery(self):
        assert choose_variant({"dense": self.row(0.80), "hybrid": self.row(0.84)}) == "dense"

    def test_a_clear_gain_is(self):
        assert choose_variant({"dense": self.row(0.80), "hybrid": self.row(0.85)}) == "hybrid"

    def test_unless_it_is_slow(self):
        rows = {"dense": self.row(0.80), "rerank": self.row(0.95, p95=400)}
        assert choose_variant(rows) == "dense"

    def test_each_step_is_compared_with_the_best_so_far(self):
        rows = {"dense": self.row(0.70), "hybrid": self.row(0.80), "rerank": self.row(0.82)}
        assert choose_variant(rows) == "hybrid"


class TestExperiment:
    """Which queries count for which number."""

    @pytest.fixture
    def experiment(self):
        def query(name, split, *relevant):
            return {"id": name, "query": name, "split": split, "relevant": list(relevant)}

        return Experiment(
            queries=[
                query("q1", "test", "old", "new"),
                query("q2", "test"),
                query("q3", "dev", "old"),
            ],
            articles={
                "old": {"id": "old", "published_at": "2026-12-01T00:00:00"},
                "new": {"id": "new", "published_at": "2026-12-20T00:00:00"},
                "off topic": {"id": "off topic", "published_at": "2026-12-25T00:00:00"},
            },
            rankings={
                "q1": {
                    "dense": [("old", 0.80)],
                    "dense, deep": [("old", 0.80), ("new", 0.78), ("off topic", 0.60)],
                },
                "q2": {"dense": [("old", 0.55)]},
                "q3": {"dense": [("old", 0.80)]},
            },
            search_ms={"dense": [1.0]},
            embed_ms=[400.0],
            coin_filter=(3, 4),
        )

    def test_queries_without_an_answer_do_not_count_for_recall(self, experiment):
        assert experiment.asked("test") == ["q1"]
        assert experiment.asked("test", answerable=False) == ["q2"]
        assert experiment.recalls("dense", ["q1", "q3"]) == [0.5, 1.0]

    def test_newest_first_as_the_service_does_it(self, experiment):
        """The latest article is far less similar than the best one, so it stays out."""
        assert experiment.newest("q1") == ["new", "old"]

    def test_newest_of_a_fixed_number(self, experiment):
        assert experiment.newest("q1", of_the_best=3) == ["off topic", "new", "old"]

    def test_age_counts_from_the_day_of_the_latest_article(self, experiment):
        assert experiment.median_age(["old", "new"]) == 14


def test_the_committed_report_matches_the_committed_results():
    """No number in it was typed by hand or left over from an earlier run."""
    assert render(read_experiment()) == REPORT_PATH.read_text(encoding="utf-8")
