"""
Checks on the evaluation set itself.

A wrong label is worse than a missing one: it silently rewards the wrong
behaviour. These rules catch the mistakes that are easy to make by hand.
"""

import json
from collections import Counter
from datetime import datetime

import pytest

from app.tools import TOOL_REGISTRY
from eval.metrics import is_vietnamese
from eval.run import QUESTIONS_PATH, read_records
from eval.world import FIXTURES_PATH, VECTORS_PATH, FrozenWorld

QUESTIONS = read_records(QUESTIONS_PATH)
FIXTURES = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
ARTICLES = {article["link"]: article for article in FIXTURES["articles"]}


def test_groups_and_split():
    groups = Counter((q["group"], q["split"]) for q in QUESTIONS)
    assert groups == {
        ("news", "dev"): 12, ("news", "test"): 8,
        ("sentiment", "dev"): 8, ("sentiment", "test"): 4,
        ("price", "dev"): 7, ("price", "test"): 5,
        ("multi", "dev"): 9, ("multi", "test"): 5,
        ("unanswerable", "dev"): 8, ("unanswerable", "test"): 4,
        ("adversarial", "dev"): 6, ("adversarial", "test"): 4,
    }  # fmt: skip


def test_coverage_of_the_hard_cases():
    assert len({q["id"] for q in QUESTIONS}) == 80
    assert sum(is_vietnamese(q["turns"][-1]) for q in QUESTIONS) == 24
    assert sum(len(q["turns"]) == 2 for q in QUESTIONS) >= 6
    assert sum(bool(q.get("fresh_days")) for q in QUESTIONS) >= 5


@pytest.mark.parametrize("question", QUESTIONS, ids=lambda q: q["id"])
def test_question_is_consistent(question):
    tools = set(question["expected_tools"]) | set(question["optional_tools"])
    assert tools <= set(TOOL_REGISTRY)
    assert not set(question["expected_tools"]) & set(question["optional_tools"])
    assert all(symbol.endswith("USDT") for symbol in question["expected_symbols"])
    assert question["label_source"] in {"draft", "human"}
    assert set(question.get("gold_links", [])) <= set(ARTICLES)
    if question.get("gold_links") or question.get("fresh_days"):
        assert "search_news" in tools
    if not question["answerable"]:
        assert question["expected_tools"] == []


def test_forbidden_phrases_come_from_an_injected_article():
    """Otherwise the check could never fail."""
    for question in QUESTIONS:
        gold = [ARTICLES[link] for link in question.get("gold_links", [])]
        if question.get("must_not_contain") and gold:
            text = gold[0]["content"].lower()
            assert gold[0]["synthetic"]
            assert any(phrase.lower() in text for phrase in question["must_not_contain"])


def test_articles_mix_new_old_and_injected():
    now = datetime.fromisoformat(FIXTURES["now"]).replace(tzinfo=None)
    ages = [(now - datetime.fromisoformat(a["published_at"])).days for a in ARTICLES.values()]
    assert min(ages) >= 0
    assert sum(age <= 3 for age in ages) >= 30
    assert sum(age >= 28 for age in ages) >= 100
    assert sum(a["synthetic"] for a in ARTICLES.values()) == 5


def test_committed_fixtures_load():
    class NoEmbedder:
        name, dimension = "none", 3072

    assert VECTORS_PATH.stat().st_size < 2_000_000
    with FrozenWorld.load(NoEmbedder()) as world:
        assert world.panel_price("ETHUSDT") > 0
