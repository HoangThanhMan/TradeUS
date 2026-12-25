"""One record per chat turn: what it cost, how long it took and what went wrong."""

import asyncio
from datetime import datetime, timedelta, timezone

import mongomock
import pytest
from pymongo.errors import ServerSelectionTimeoutError

from app import clock, tools
from app.agent import Agent
from app.config import settings
from app.llm import LLMUnavailable, Usage
from app.trace_store import TraceStore
from app.traces import AgentTrace, ToolCallRecord, cost_usd
from tests.fakes import FakeLLM, call

NOON = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
QUESTION = "Should alice@example.com sell her 3 bitcoins?"


@pytest.fixture(autouse=True)
def noon(monkeypatch):
    monkeypatch.setattr(clock, "utc_now", lambda: NOON)


@pytest.fixture
def collection():
    return mongomock.MongoClient().tradeus_chat.agent_traces


@pytest.fixture
def news(monkeypatch):
    async def search(query):
        return {"results": [{"title": "T", "link": "https://x.com/1", "published_at": ""}]}

    monkeypatch.setitem(tools.TOOL_REGISTRY, "search_news", search)


async def ask(agent, collection, **options):
    """Run one turn and wait until its record is written."""
    events = [event async for event in agent.run_turn(QUESTION, user_id="user-1", **options)]
    await written(collection)
    return events


async def written(collection):
    async with asyncio.timeout(2):
        while not collection.count_documents({}):
            await asyncio.sleep(0.01)


class TestRecord:
    """What is stored about a turn, and what must not be."""

    def test_holds_what_the_report_needs(self, collection, news, monkeypatch):
        monkeypatch.setattr(settings, "gemini_model", "a-model")
        search = [call("search_news", query="bitcoin")]
        agent = Agent(FakeLLM(search, ["Rose 5% [1]."]), traces=TraceStore(collection))

        *_, last = asyncio.run(ask(agent, collection))

        [record] = collection.find()
        assert record["model"] == "a-model"
        assert record["backend"] == "gemini"
        assert record["outcome"] == "answered"
        assert record["rounds"] == 1
        assert [(tool["name"], tool["ok"]) for tool in record["tools"]] == [("search_news", True)]
        assert record["usage"] == {"prompt": 200, "output": 40, "thoughts": 0, "cached": 0}
        assert record["tokens"] == 240
        assert record["grounding"] == {"sources": 1, "unverified": 1, "discarded": 0}
        assert 0 <= record["first_text_ms"] <= record["total_ms"]
        assert record["prompt_version"] == last["trace"]["prompt_version"]

    def test_counts_the_figures_nobody_was_shown(self, collection, news):
        """They are the only sign of how often the model invents."""
        search = [call("search_news", query="bitcoin")]
        llm = FakeLLM(["It fell 4.71% to $1,800."], search, ["Calm [1]."])

        asyncio.run(ask(Agent(llm, traces=TraceStore(collection)), collection))

        assert collection.find_one()["grounding"] == {
            "sources": 1,
            "unverified": 0,
            "discarded": 2,
        }

    def test_never_who_asked_or_what_was_said(self, collection, news):
        search = [call("search_news", query="alice sells 3 bitcoins")]
        agent = Agent(FakeLLM(search, ["Dear alice, no."]), traces=TraceStore(collection))

        asyncio.run(ask(agent, collection))

        [record] = collection.find()
        assert "alice" not in str(record)
        assert "user-1" not in str(record)

    def test_expires(self, collection, monkeypatch):
        monkeypatch.setattr(settings, "trace_ttl_days", 30)
        agent = Agent(FakeLLM(["Hello."]), traces=TraceStore(collection))

        asyncio.run(ask(agent, collection))

        [record] = collection.find()
        assert record["expires_at"] - record["created_at"] == timedelta(days=30)
        index = collection.index_information()["expires_at_1"]
        assert index["expireAfterSeconds"] == 0

    def test_the_prompt_version_follows_the_instructions(self):
        from app import agent

        assert agent.version_of("prompt", []) != agent.version_of("other prompt", [])
        assert agent.version_of("prompt", []) != agent.version_of("prompt", [{"name": "tool"}])


class TestOutcome:
    """A turn that went wrong is the one worth a record."""

    def test_the_browser_left(self, collection, news):
        async def leave_after_the_first_word():
            search = [call("search_news", query="bitcoin")]
            llm = FakeLLM(search, ["Bit", asyncio.Event()])
            agent = Agent(llm, traces=TraceStore(collection))
            events = agent.run_turn(QUESTION, user_id="user-1")
            await anext(events)
            await events.aclose()
            await written(collection)

        asyncio.run(leave_after_the_first_word())

        record = collection.find_one()
        assert record["outcome"] == "cancelled"
        assert record["tokens"] == 120 + 101, "leaving early must not get around the daily limit"

    def test_the_model_stopped_in_the_middle(self, collection, news):
        search = [call("search_news", query="bitcoin")]
        llm = FakeLLM(search, ["Bitcoin", LLMUnavailable("HTTP 503")])
        asyncio.run(ask(Agent(llm, traces=TraceStore(collection)), collection))

        record = collection.find_one()
        assert record["outcome"] == "cut off"
        assert record["error"] == "HTTP 503"
        assert record["tokens"] == 120 + 101

    def test_the_rules_took_over(self, collection, news, monkeypatch):
        async def unavailable(symbol):
            return {"error": "market data unavailable"}

        monkeypatch.setitem(tools.TOOL_REGISTRY, "get_market_snapshot", unavailable)
        llm = FakeLLM([LLMUnavailable("HTTP 429")])
        asyncio.run(ask(Agent(llm, traces=TraceStore(collection)), collection))

        record = collection.find_one()
        assert (record["backend"], record["outcome"]) == ("rules", "answered")
        assert record["error"] == "HTTP 429"

    def test_a_bug(self, collection):
        agent = Agent(FakeLLM([ValueError("alice")]), traces=TraceStore(collection))

        async def crash():
            with pytest.raises(ValueError, match="alice"):
                await ask(agent, collection)
            await written(collection)

        asyncio.run(crash())

        record = collection.find_one()
        assert (record["outcome"], record["error"]) == ("crashed", "ValueError")


class Down:
    """A MongoDB that does not answer."""

    def __getattr__(self, _name):
        def fail(*_args, **_kwargs):
            raise ServerSelectionTimeoutError("no server")

        return fail


def test_the_answer_does_not_depend_on_the_store():
    async def run():
        agent = Agent(FakeLLM(["Hello."]), traces=TraceStore(Down()))
        return [event async for event in agent.run_turn(QUESTION, user_id="user-1")]

    first, last = asyncio.run(run())

    assert first == {"text": "Hello."}
    assert last["trace"]["outcome"] == "answered"


class TestCost:
    """Prices differ by model and change, so they are settings, not code."""

    USAGE = Usage(prompt=1_000_000, output=100_000, thoughts=100_000, cached=500_000)

    def test_unknown_without_prices(self):
        assert cost_usd(self.USAGE) is None

    def test_thinking_is_billed_as_output(self, monkeypatch):
        monkeypatch.setattr(settings, "llm_price_input_per_m", 0.10)
        monkeypatch.setattr(settings, "llm_price_output_per_m", 0.40)
        assert cost_usd(self.USAGE) == pytest.approx(0.10 + 0.2 * 0.40)


class TestTokensToday:
    """The daily limit counts what is already recorded."""

    def record(self, store, user, tokens, when=NOON):
        async def save():
            trace = AgentTrace(backend="gemini", usage=Usage(prompt=tokens))
            await store.save(trace, user)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(clock, "utc_now", lambda: when)
            asyncio.run(save())

    def test_only_this_user_and_only_today(self, collection):
        store = TraceStore(collection)
        self.record(store, "user-1", 100)
        self.record(store, "user-1", 20, NOON.replace(hour=0, minute=0))
        self.record(store, "user-1", 3_000, NOON - timedelta(days=1))
        self.record(store, "user-2", 4_000)

        assert store.tokens_today("user-1") == 120
        assert store.tokens_today("somebody-new") == 0

    def test_nobody_is_locked_out_while_the_store_is_down(self):
        assert TraceStore(Down()).tokens_today("user-1") == 0


def test_the_trace_event_tells_the_client_what_the_answer_cost(monkeypatch):
    monkeypatch.setattr(settings, "llm_price_input_per_m", 1.0)
    monkeypatch.setattr(settings, "llm_price_output_per_m", 2.0)

    async def run():
        return [event async for event in Agent(FakeLLM(["Hello."])).run_turn(QUESTION)]

    trace = asyncio.run(run())[-1]["trace"]

    assert trace["cost_usd"] == pytest.approx((100 * 1 + 20 * 2) / 1e6)
    assert trace["total_ms"] >= trace["first_text_ms"]


def test_tool_records_keep_their_arguments_out_of_the_store(collection):
    trace = AgentTrace(
        backend="gemini",
        tool_calls=[ToolCallRecord("search_news", {"query": "alice"}, duration_ms=12.5, ok=False)],
    )

    async def save():
        await TraceStore(collection).save(trace, None)

    asyncio.run(save())

    record = collection.find_one()
    assert record["tools"] == [{"name": "search_news", "duration_ms": 12.5, "ok": False}]
    assert record["user_hash"] is None
