"""
The Gemini client, tested with the real SDK against a fake transport.

A wrong field name or a lost thought signature only shows up in the JSON that
goes over the wire, so nothing of the SDK is replaced here.
"""

import asyncio
import json

import httpx
import pytest
from google.genai import types

from app.llm import Final, GeminiClient, LLMUnavailable, TextDelta, Usage

TOOLS = [
    {
        "name": "get_market_snapshot",
        "description": "Market data",
        "parameters": {
            "type": "object",
            "properties": {"symbol": {"type": "string"}},
            "required": ["symbol"],
        },
    }
]
QUESTION = [types.Content(role="user", parts=[types.Part(text="How is BTC?")])]


def chunk(*parts, usage=None, finish=None):
    """One streamed piece of a Gemini reply."""
    candidate = {"content": {"role": "model", "parts": list(parts)}}
    if finish:
        candidate["finishReason"] = finish
    body = {"candidates": [candidate]}
    if usage:
        body["usageMetadata"] = usage
    return body


def reply(*chunks):
    """A streamed HTTP response."""
    text = "".join(f"data: {json.dumps(body)}\n\n" for body in chunks)
    return httpx.Response(200, text=text, headers={"content-type": "text/event-stream"})


def failure(status, **error):
    """An HTTP error the way Google words it."""
    return httpx.Response(status, json={"error": {"code": status, **error}})


@pytest.fixture
def gemini(monkeypatch):
    """A client whose responses come from a queue, and the requests it sent."""

    class Gemini:
        def __init__(self):
            self.responses = []
            self.requests = []
            self.client = GeminiClient(
                "test-key",
                "gemini-test",
                TOOLS,
                httpx_client=httpx.AsyncClient(transport=httpx.MockTransport(self.handle)),
            )

        def handle(self, request):
            self.requests.append(json.loads(request.content))
            response = self.responses.pop(0)
            if isinstance(response, Exception):
                raise response
            return response

        def ask(self, tool_use="auto"):
            async def collect():
                stream = self.client.stream(
                    QUESTION, system="Be brief.", tool_use=tool_use
                )
                async for event in stream:
                    events.append(event)

            events = []
            try:
                asyncio.run(collect())
            except LLMUnavailable as exc:
                return events, exc
            return events, None

    real_sleep = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda _seconds: real_sleep(0))
    return Gemini()


class TestStream:
    """Text goes out piece by piece; the whole message comes last."""

    def test_pieces_are_passed_on_and_joined_at_the_end(self, gemini):
        gemini.responses = [reply(chunk({"text": "Bitcoin "}), chunk({"text": "is up."}))]

        events, _ = gemini.ask()

        assert events[:2] == [TextDelta("Bitcoin "), TextDelta("is up.")]
        assert [part.text for part in events[2].content.parts] == ["Bitcoin is up."]

    def test_every_piece_knows_the_tokens_so_far(self, gemini):
        """The user may leave before the end, and the tokens are spent anyway."""
        gemini.responses = [
            reply(
                chunk({"text": "Up "}, usage={"promptTokenCount": 50, "candidatesTokenCount": 1}),
                chunk({"text": "5%."}, usage={"promptTokenCount": 50, "candidatesTokenCount": 4}),
            )
        ]

        events, _ = gemini.ask()

        assert [event.usage for event in events] == [
            Usage(prompt=50, output=1),
            Usage(prompt=50, output=4),
            Usage(prompt=50, output=4),
        ]

    def test_a_signature_keeps_its_own_part(self, gemini):
        """Gemini rejects a history whose signatures were merged away."""
        gemini.responses = [
            reply(
                chunk({"text": "Up."}),
                chunk({"text": "", "thoughtSignature": "c2lnbmF0dXJl"}, finish="STOP"),
            )
        ]

        events, _ = gemini.ask()

        parts = events[-1].content.parts
        assert [part.thought_signature for part in parts] == [None, b"signature"]
        assert [e.text for e in events if isinstance(e, TextDelta)] == ["Up."]

    def test_tool_calls_arrive_in_the_final_message(self, gemini):
        part = {
            "functionCall": {"id": "7", "name": "get_market_snapshot", "args": {"symbol": "ETH"}},
            "thoughtSignature": "c2lnbmF0dXJl",
        }
        gemini.responses = [reply(chunk(part))]

        events, _ = gemini.ask()

        assert len(events) == 1
        received = events[0].content.parts[0]
        assert received.function_call.args == {"symbol": "ETH"}
        assert received.thought_signature == b"signature"

    def test_tokens_come_from_the_last_piece(self, gemini):
        counts = {
            "promptTokenCount": 900,
            "candidatesTokenCount": 40,
            "thoughtsTokenCount": 12,
            "cachedContentTokenCount": 300,
        }
        gemini.responses = [
            reply(
                chunk({"text": "a"}, usage={"promptTokenCount": 900}),
                chunk({"text": "b"}, usage=counts),
            )
        ]

        events, _ = gemini.ask()

        assert isinstance(events[-1], Final)
        assert events[-1].usage == Usage(prompt=900, output=40, thoughts=12, cached=300)

    def test_usage_adds_up_over_a_turn(self):
        assert Usage(1, 2, 3, 4) + Usage(10, 20, 30, 40) == Usage(11, 22, 33, 44)


class TestRequest:
    """What Gemini is told about the tools."""

    @pytest.mark.parametrize(
        ("tool_use", "mode"), [("auto", "AUTO"), ("required", "ANY"), ("off", "NONE")]
    )
    def test_tools_are_declared_and_can_be_required_or_withheld(self, gemini, tool_use, mode):
        gemini.responses = [reply(chunk({"text": "ok"}))]

        gemini.ask(tool_use=tool_use)

        request = gemini.requests[0]
        declared = request["tools"][0]["functionDeclarations"][0]
        assert declared["name"] == "get_market_snapshot"
        assert declared["parameters_json_schema"] == TOOLS[0]["parameters"]
        assert request["toolConfig"]["functionCallingConfig"]["mode"] == mode
        assert request["systemInstruction"]["parts"][0]["text"] == "Be brief."


class TestFailures:
    """Every way the model can fail ends in one exception that is safe to log."""

    @pytest.mark.parametrize("first", [failure(503), httpx.ConnectError("reset")])
    def test_a_busy_model_is_asked_again(self, gemini, first):
        gemini.responses = [first, reply(chunk({"text": "ok"}))]

        events, error = gemini.ask()

        assert error is None
        assert events[0] == TextDelta("ok")

    def test_an_exhausted_quota_is_named_and_not_retried(self, gemini):
        """Google repeats the API key in some error texts."""
        quota = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        gemini.responses = [
            failure(
                429,
                message="key AIzaSECRET is over its quota",
                details=[{"violations": [{"quotaId": quota}]}],
            )
        ]

        events, error = gemini.ask()

        assert events == []
        assert str(error) == f"HTTP 429 {quota}"
        assert len(gemini.requests) == 1

    def test_an_answer_without_content_is_a_failure(self, gemini):
        gemini.responses = [reply({"candidates": [{"finishReason": "SAFETY"}]})]

        events, error = gemini.ask()

        assert events == []
        assert "SAFETY" in str(error)

    def test_text_already_streamed_stays_streamed(self, gemini):
        gemini.responses = [
            reply(chunk({"text": "Bitcoin "}), {"error": {"code": 503, "message": "gone"}})
        ]

        events, error = gemini.ask()

        assert events == [TextDelta("Bitcoin ")]
        assert str(error) == "HTTP 503"
