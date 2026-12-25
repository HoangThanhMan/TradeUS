"""
One chat turn as a LangGraph state machine.

    START ─► model ◄──► tools
               ├─► model                  it stated figures without looking them up now
               ├─► finish ─► END          the answer is complete, or it was cut off
               └─► rules ─► finish        the model failed before its first word

Until data was read for a question, the model's text is held back and checked; data it
remembers from an earlier hour does not count. After that it is streamed, and
``finish`` checks it, names the sources and remembers the turn, unless it was cut off.
Nodes write events with ``get_stream_writer()``.
"""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from typing import Any, Literal, TypedDict

from google.genai import types
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from app import clock
from app.config import settings
from app.guardrails import Grounding, check_answer
from app.llm import Final, LLMClient, LLMUnavailable
from app.prompt import build_system_prompt
from app.rules import answer_by_rules
from app.sources import Source, Sources
from app.tools import run_tool
from app.traces import AgentTrace

# Earlier turns the model gets to see.
HISTORY_TURNS = 6


class PastTurn(TypedDict):
    """
    A completed turn.

    Messages are JSON strings: thought signatures are bytes, which the store
    could not keep inside a plain document.
    """

    messages: list[str]
    sources: list[Source]  # the articles its searches found
    hour: str  # when it was asked


class ChatState(TypedDict, total=False):
    """What is stored per conversation."""

    messages: list[str]  # the current turn
    sources: list[Source]
    hour: str
    rounds: int  # tool rounds of the current turn
    turns: list[PastTurn]  # oldest first


@dataclass
class Turn:
    """What only matters while one question is being answered."""

    question: str
    symbol: str
    current_price: float | None
    use_model: bool
    trace: AgentTrace
    deadline: float  # in event loop time
    answer: str = ""  # everything the user has been sent so far
    must_look_up: bool = False
    cut_off: bool = False


def new_turn(question: str) -> ChatState:
    """The input that starts a turn; what is remembered stays as it is."""
    return {
        "messages": [_dump(_text("user", question))],
        "sources": [],
        "hour": f"{clock.utc_now():%Y-%m-%d %H}",
        "rounds": 0,
    }


def build_graph(
    llm: LLMClient | None, checkpointer: BaseCheckpointSaver | None = None
) -> CompiledStateGraph:
    """Compile the graph; without ``llm`` every question is answered by rules."""

    def first_node(state: ChatState, runtime: Runtime[Turn]) -> Literal["model", "rules"]:
        return "model" if llm and runtime.context.use_model else "rules"

    async def ask_model(
        state: ChatState, runtime: Runtime[Turn]
    ) -> Command[Literal["model", "tools", "rules", "finish"]]:
        turn = runtime.context
        write = get_stream_writer()
        separator = "\n\n" if turn.answer else ""
        draft = ""
        used_before = turn.trace.usage

        def say(text: str) -> None:
            nonlocal separator
            turn.answer += separator + text
            write({"text": separator + text})
            separator = ""

        nothing_read = state["rounds"] == 0
        if state["rounds"] == settings.max_tool_rounds:
            tool_use = "off"
        else:
            tool_use = "required" if nothing_read and turn.must_look_up else "auto"
        stream = llm.stream(
            _shown(state)[0],
            system=build_system_prompt(turn.symbol, turn.current_price, clock.utc_now()),
            tool_use=tool_use,
        )
        try:
            async with asyncio.timeout_at(turn.deadline), aclosing(stream) as events:
                async for event in events:
                    # Not only at the end: the user may leave before it.
                    turn.trace.usage = used_before + event.usage
                    if isinstance(event, Final):
                        final = event
                    elif nothing_read:
                        draft += event.text
                    else:
                        say(event.text)
            wants_tools = any(part.function_call for part in final.content.parts)
            if wants_tools and tool_use == "off":
                raise LLMUnavailable("asked for tools after the last round")
            if not wants_tools and tool_use == "required":
                raise LLMUnavailable("looked nothing up although it had to")
        except (LLMUnavailable, TimeoutError) as exc:
            turn.trace.error = (
                str(exc) or f"no answer within {settings.gemini_timeout_seconds:g} seconds"
            )
            if turn.answer:
                write({"notice": "The answer was cut off. Please ask again."})
                turn.cut_off = True
                return Command(goto="finish")
            return Command(goto="rules")

        if problems := _compare(draft, state, turn, this_hour_only=True).problems:
            turn.trace.discarded += problems
            if not wants_tools:
                turn.must_look_up = True
                return Command(goto="model")
        elif draft:
            say(draft)
        return Command(
            update={"messages": [*state["messages"], _dump(final.content)]},
            goto="tools" if wants_tools else "finish",
        )

    async def run_tools(state: ChatState, runtime: Runtime[Turn]) -> ChatState:
        parts = _load(state["messages"][-1]).parts
        calls = [part.function_call for part in parts if part.function_call]
        results = await asyncio.gather(
            *(run_tool(call.name, call.args or {}, runtime.context.trace) for call in calls)
        )
        runtime.context.trace.rounds += 1
        sources = Sources(_shown(state)[1])
        responses = [
            types.Part(
                function_response=types.FunctionResponse(
                    id=call.id,
                    name=call.name,
                    response={
                        "result": sources.number(result) if call.name == "search_news" else result
                    },
                )
            )
            for call, result in zip(calls, results, strict=True)
        ]
        reply = types.Content(role="user", parts=responses)
        return {
            "messages": [*state["messages"], _dump(reply)],
            "sources": [*state["sources"], *sources.found],
            "rounds": state["rounds"] + 1,
        }

    async def use_rules(state: ChatState, runtime: Runtime[Turn]) -> ChatState:
        turn = runtime.context
        turn.trace.backend = "rules"
        sources = Sources(_shown(state)[1])
        turn.answer = await answer_by_rules(turn.question, turn.symbol, turn.trace, sources)
        get_stream_writer()({"text": turn.answer})
        return {
            "messages": [_dump(_text("user", turn.question)), _dump(_text("model", turn.answer))],
            "sources": sources.found,
        }

    async def finish(state: ChatState, runtime: Runtime[Turn]) -> ChatState:
        turn = runtime.context
        write = get_stream_writer()

        turn.trace.sources = Sources(_shown(state)[1]).cited(turn.answer)
        if turn.trace.sources:
            write({"sources": turn.trace.sources})
        if turn.trace.backend != "rules":  # those only copy figures
            found = _compare(turn.answer, state, turn)
            turn.trace.unverified = found.problems
            if notice := found.notice():
                write({"notice": notice})

        if turn.cut_off:
            return {"messages": [], "sources": []}
        past = PastTurn(
            messages=state["messages"], sources=state["sources"], hour=state["hour"]
        )
        turns = [*state.get("turns", []), past]
        return {"turns": turns[-HISTORY_TURNS:], "messages": [], "sources": []}

    graph = StateGraph(ChatState, context_schema=Turn)
    graph.add_node("model", ask_model)
    graph.add_node("tools", run_tools)
    graph.add_node("rules", use_rules)
    graph.add_node("finish", finish)
    graph.add_conditional_edges(START, first_node)
    graph.add_edge("tools", "model")
    graph.add_edge("rules", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer)


def _shown(state: ChatState) -> tuple[list[types.Content], list[Source]]:
    """What the model gets to see: the remembered turns and the current one."""
    turns = [*state.get("turns", []), state]
    contents = [_load(message) for turn in turns for message in turn["messages"]]
    return contents, [source for turn in turns for source in turn["sources"]]


def _compare(
    text: str, state: ChatState, turn: Turn, *, this_hour_only: bool = False
) -> Grounding:
    """
    Look for figures and sources in ``text`` that the model was never shown.

    ``this_hour_only`` leaves out what it was shown in an earlier hour: a candle has
    closed since then, so the prices are out of date.
    """
    contents, sources = _shown(state)
    questions = _questions(contents)
    if this_hour_only:
        turns = [past for past in state.get("turns", []) if past.get("hour") == state["hour"]]
        contents, sources = _shown({**state, "turns": turns})
    return check_answer(
        text,
        questions,
        [
            *_tool_results(contents),
            {"arguments": {}, "result": [turn.current_price, clock.utc_now()]},
        ],
        Sources(sources).numbers,
    )


def _questions(contents: list[types.Content]) -> str:
    parts = [part for content in contents if content.role == "user" for part in content.parts]
    return "\n".join(part.text for part in parts if part.text)


def _tool_results(contents: list[types.Content]) -> list[dict[str, Any]]:
    """Arguments and results of all tool calls, in the form ``check_answer`` takes."""
    parts = [part for content in contents for part in content.parts]
    return [
        *(
            {"arguments": part.function_call.args or {}, "result": None}
            for part in parts
            if part.function_call
        ),
        *(
            {"arguments": {}, "result": part.function_response.response}
            for part in parts
            if part.function_response
        ),
    ]


def _text(role: str, text: str) -> types.Content:
    return types.Content(role=role, parts=[types.Part(text=text)])


def _dump(content: types.Content) -> str:
    return content.model_dump_json(exclude_none=True)


def _load(message: str) -> types.Content:
    return types.Content.model_validate_json(message)
