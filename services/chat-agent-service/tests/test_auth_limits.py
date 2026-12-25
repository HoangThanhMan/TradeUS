"""
Who may use the assistant, and how often.

Every answer costs model quota, so an anonymous or endless caller must be stopped
before the agent starts.
"""

import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import mongomock
import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver

from app import clock as service_clock
from app import tools
from app.agent import Agent
from app.config import Settings, settings
from app.limits import Limits
from app.main import app
from app.trace_store import TraceStore
from tests.fakes import JWT_SECRET, FakeLLM, bearer

CONVERSATION = str(uuid.uuid4())


class Clock:
    """Time that only moves when a test says so."""

    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def client(monkeypatch, clock):
    monkeypatch.setattr(settings, "jwt_secret", JWT_SECRET)
    usual_limits = app.state.limits
    app.state.limits = Limits(per_user=5, overall=7, clock=clock)
    yield TestClient(app)
    app.state.limits = usual_limits
    del app.state.agent


@pytest.fixture
def llm():
    """A model that would answer; its requests show whether it was asked."""
    llm = FakeLLM(*[["Hello."]] * 20)
    memory = InMemorySaver()
    app.state.agent = Agent(llm, lambda: memory)
    return llm


def ask(client, headers=None, **body):
    return client.post("/chat", json={"message": "Hi", **body}, headers=headers)


class TestLogin:
    """The access tokens of user-service, checked like api-gateway does."""

    def test_a_signed_in_user_gets_an_answer(self, client, llm):
        response = ask(client, bearer())
        assert response.status_code == 200
        assert "Hello." in response.text

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Authorization": "Bearer"},
            {"Authorization": "Basic dXNlcjpwYXNz"},
            {"Authorization": "Bearer not.a.token"},
            bearer(secret="another-secret-of-at-least-32-bytes"),
            bearer(exp=time.time() - 1),
            bearer(exp=None),
            bearer(secret="", algorithm="none"),
            bearer(algorithm="HS512", secret=JWT_SECRET * 2),
            bearer(userId=None),
            bearer(userId={"$ne": ""}),
            bearer(email=None),  # a refresh token: same key, valid for days
        ],
        ids=[
            "nothing", "no token", "other scheme", "garbage", "wrong key", "expired",
            "no expiry", "unsigned", "other algorithm", "no user", "user is not text",
            "refresh token",
        ],
    )  # fmt: skip
    @pytest.mark.parametrize("path", ["/chat", "/chat/debug"])
    def test_everything_else_is_rejected(self, client, llm, headers, path):
        response = client.post(path, json={"message": "Hi"}, headers=headers)
        assert response.status_code == 401
        assert response.headers["WWW-Authenticate"] == "Bearer"
        assert llm.requests == []

    def test_a_conversation_belongs_to_its_user(self, client, llm):
        for user in ("alice", "bob", "alice"):
            ask(client, bearer(user), conversationId=CONVERSATION)
        assert [len(request.contents) for request in llm.requests] == [1, 1, 3]

    @pytest.mark.parametrize("secret", ["", "  ", "CHANGE_ME_jwt_secret_at_least_32_chars"])
    def test_the_service_does_not_start_without_a_secret(self, monkeypatch, secret):
        monkeypatch.setattr(settings, "jwt_secret", secret)
        with pytest.raises(RuntimeError, match="JWT_SECRET"), TestClient(app):
            pass

    def test_the_debug_route_does_not_exist_in_production(self, client, llm, monkeypatch):
        monkeypatch.setattr(settings, "environment", "production")
        response = client.post("/chat/debug", json={"message": "Hi"}, headers=bearer())
        assert response.status_code == 404


def test_a_limit_of_zero_is_refused_at_startup():
    with pytest.raises(ValueError, match="chat_rate_per_minute"):
        Settings(chat_rate_per_minute=0)


def test_an_empty_variable_means_not_set(monkeypatch):
    """docker compose passes ``${LLM_PRICE_INPUT_PER_M:-}`` as an empty string."""
    monkeypatch.setenv("LLM_PRICE_INPUT_PER_M", "")
    assert Settings().llm_price_input_per_m is None


class TestLimits:
    """5 questions a minute for a user, 7 answers of the model for everybody."""

    def test_the_sixth_question_has_to_wait(self, client, llm, clock):
        for _ in range(5):
            assert ask(client, bearer()).status_code == 200
            clock.now += 2

        response = ask(client, bearer())

        assert response.status_code == 429
        assert response.headers["Retry-After"] == "50"  # the first one was 10 s ago
        assert len(llm.requests) == 5
        assert ask(client, bearer("somebody-else")).status_code == 200

        clock.now += 50
        assert ask(client, bearer()).status_code == 200

    def test_a_busy_minute_is_answered_without_the_model(self, client, llm, monkeypatch):
        async def news(query, symbol=None, limit=5):
            article = {"title": "A Real Headline", "link": "https://x.com/1", "published_at": ""}
            return {"results": [article]}

        monkeypatch.setitem(tools.TOOL_REGISTRY, "search_news", news)
        for number in range(7):
            ask(client, bearer(f"user-{number}"))

        response = ask(client, bearer("user-8"))

        assert response.status_code == 200
        assert "A Real Headline" in response.text
        assert '{"notice": "Many people are asking' in response.text
        assert '"backend": "rules"' in response.text
        assert len(llm.requests) == 7

    def test_rejected_questions_do_not_use_up_the_model(self, client, llm, clock):
        for _ in range(10):
            ask(client, bearer())
        ask(client, bearer("somebody-else"))
        ask(client, bearer("a-third-one"))
        assert len(llm.requests) == 7

    def test_users_of_the_past_are_forgotten(self, clock):
        limits = Limits(per_user=5, overall=7, clock=clock)
        for number in range(1000):
            limits.admit(f"user-{number}")
            clock.now += 1
        assert len(limits._by_user) <= 60

    def test_requests_that_arrive_together_are_counted_one_by_one(self, clock):
        """FastAPI checks the limits in a pool of threads."""
        limits = Limits(per_user=5, overall=7, clock=clock)
        usual_interval = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)
        try:
            with ThreadPoolExecutor(8) as pool:
                waits = list(pool.map(lambda n: limits.admit(f"user-{n % 200}"), range(4000)))
        finally:
            sys.setswitchinterval(usual_interval)
        assert waits.count(0) == 200 * 5


class TestDailyLimit:
    """Each answer in these tests takes 120 tokens."""

    @pytest.fixture
    def store(self, monkeypatch):
        now = datetime(2026, 12, 25, 21, 30, tzinfo=timezone.utc)
        monkeypatch.setattr(service_clock, "utc_now", lambda: now)
        monkeypatch.setattr(settings, "chat_daily_tokens_per_user", 240)
        app.state.traces = TraceStore(mongomock.MongoClient().db.agent_traces)
        yield app.state.traces
        app.state.traces = None

    def test_a_user_who_spent_it_has_to_wait_until_midnight(self, client, store):
        llm = FakeLLM(*[["Hello."]] * 5)
        app.state.agent = Agent(llm, traces=store)
        for spent in (120, 240):
            assert ask(client, bearer()).status_code == 200
            wait_until(lambda spent=spent: store.tokens_today("user-1") == spent)

        response = ask(client, bearer())

        assert response.status_code == 429
        assert response.headers["Retry-After"] == str(2 * 3600 + 30 * 60)
        assert len(llm.requests) == 2
        assert ask(client, bearer("somebody-else")).status_code == 200


def wait_until(condition):
    """Records are written in the background."""
    deadline = time.monotonic() + 2
    while not condition():
        assert time.monotonic() < deadline, "nothing was recorded"
        time.sleep(0.01)
