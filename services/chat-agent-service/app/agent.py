"""
The market agent: answers one message at a time as a stream of events.

| Event | Meaning |
|---|---|
| ``{"text": "..."}`` | The next piece of the answer |
| ``{"sources": [{n, title, link, published_at}]}`` | The articles cited as [n] |
| ``{"notice": "..."}`` | Something the user should know about the answer |
| ``{"trace": {...}}`` | Always last: backend, tool calls, tokens, error |
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from pymongo.errors import PyMongoError

from app.config import settings
from app.graph import Turn, build_graph, new_turn
from app.llm import LLMClient
from app.prompt import SYSTEM_PROMPT
from app.tools import TOOL_DECLARATIONS, normalise_symbol
from app.trace_store import TraceStore
from app.traces import AgentTrace

logger = logging.getLogger(__name__)

NO_MEMORY = "I cannot remember this conversation right now."
BUSY = "Many people are asking right now. Ask again in a minute for a full answer."


def version_of(prompt: str, tools: list[dict[str, Any]]) -> str:
    """Changes with every edit of the instructions, so records can be told apart."""
    return hashlib.sha256((prompt + json.dumps(tools)).encode()).hexdigest()[:8]


PROMPT_VERSION = version_of(SYSTEM_PROMPT, TOOL_DECLARATIONS)


class Agent:
    """Runs the graph, with conversation memory when the store is reachable."""

    def __init__(
        self,
        llm: LLMClient | None,
        connect_memory: Callable[[], BaseCheckpointSaver] | None = None,
        traces: TraceStore | None = None,
    ) -> None:
        """
        ``connect_memory`` is called on the first message, and again on later ones
        until it succeeds, so the service starts and answers without its store.
        """
        self._llm = llm
        self._connect_memory = connect_memory
        self._traces = traces
        self._forgetful = build_graph(llm)
        self._remembering: CompiledStateGraph | None = None

    async def run_turn(
        self,
        message: str,
        *,
        symbol: str = "BTCUSDT",
        current_price: float | None = None,
        thread_id: str | None = None,
        user_id: str | None = None,
        use_model: bool = True,
    ) -> AsyncIterator[dict[str, Any]]:
        """Answer one message of the conversation ``thread_id``."""
        started = time.perf_counter()
        asks_model = bool(self._llm and use_model)
        trace = AgentTrace(
            backend="gemini" if self._llm else "rules",
            model=settings.gemini_model if asks_model else None,
            prompt_version=PROMPT_VERSION if asks_model else None,
        )
        turn = Turn(
            question=message,
            symbol=normalise_symbol(symbol),
            current_price=current_price,
            use_model=use_model,
            trace=trace,
            deadline=asyncio.get_running_loop().time() + settings.gemini_timeout_seconds,
        )
        try:
            async with aclosing(self._answer(turn, thread_id)) as events:
                async for event in events:
                    if "text" in event and trace.first_text_ms is None:
                        trace.first_text_ms = _ms_since(started)
                    yield event
            trace.outcome = "cut off" if turn.cut_off else "answered"
        except Exception as exc:
            trace.outcome = "crashed"
            trace.error = type(exc).__name__
            raise
        finally:  # also when the browser has left
            trace.total_ms = _ms_since(started)
            if self._traces:
                self._traces.save(trace, user_id)
        yield {"trace": trace.as_dict()}

    async def _answer(self, turn: Turn, thread_id: str | None) -> AsyncIterator[dict[str, Any]]:
        """Everything but the trace; without memory when the store is down."""
        if self._llm and not turn.use_model:
            yield {"notice": BUSY}
        try:
            async with aclosing(self._events(turn, thread_id)) as events:
                async for event in events:
                    yield event
        except PyMongoError as exc:
            logger.warning("Conversation store failed: %s", type(exc).__name__)
            yield {"notice": NO_MEMORY}
            if not turn.answer:
                async with aclosing(self._events(turn, None)) as events:
                    async for event in events:
                        yield event

    async def answer(self, message: str, **options: Any) -> tuple[str, dict[str, Any]]:
        """The whole answer and its trace, for callers that do not stream."""
        text = ""
        async for event in self.run_turn(message, **options):
            text += event.get("text", "")
        return text, event["trace"]

    async def _events(self, turn: Turn, thread_id: str | None) -> AsyncIterator[dict[str, Any]]:
        """
        Run the graph in a task of its own and pass its events on.

        When a browser disconnects, Starlette cancels the request again and again
        until it ends. LangGraph's cleanup does not survive that and would leave the
        model call running, so the graph must only be cancelled once.
        """
        events: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

        async def run_graph() -> None:
            try:
                async for event in await self._stream(turn, thread_id):
                    events.put_nowait(event)
            finally:
                events.put_nowait(None)

        task = asyncio.create_task(run_graph())
        try:
            while (event := await events.get()) is not None:
                yield event
            await task  # raises what the graph raised
        finally:
            task.cancel()
            await asyncio.wait({task})

    async def _stream(self, turn: Turn, thread_id: str | None) -> AsyncIterator[dict[str, Any]]:
        question = new_turn(turn.question)
        if not (thread_id and self._connect_memory):
            return self._forgetful.astream(question, context=turn, stream_mode="custom")
        graph = await self._graph_with_memory()
        return graph.astream(
            question,
            {"configurable": {"thread_id": thread_id}},
            context=turn,
            stream_mode="custom",
            durability="exit",  # one write per turn
        )

    async def _graph_with_memory(self) -> CompiledStateGraph:
        if self._remembering is None:
            # The MongoDB store connects in its constructor.
            saver = await asyncio.to_thread(self._connect_memory)
            self._remembering = build_graph(self._llm, saver)
        return self._remembering


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
