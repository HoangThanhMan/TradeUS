"""
One chat turn as a LangGraph state machine.

    START ─► model ◄──► tools
               ├─► finish ─► END          the answer is complete, or it was cut off
               └─► rules ─► finish        the model failed before its first word

``finish`` names the sources, checks the figures and remembers the turn, unless it
was cut off. Nodes write events for the user with ``get_stream_writer()``.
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

from app.config import settings
from app.guardrails import check_answer
from app.llm import LLMClient, LLMUnavailable, TextDelta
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


class ChatState(TypedDict, total=False):
    """What is stored per conversation."""

    messages: list[str]  # the current turn
    sources: list[Source]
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
    cut_off: bool = False


def new_turn(question: str) -> ChatState:
    """The input that starts a turn; what is remembered stays as it is."""
    return {"messages": [_dump(_text("user", question))], "sources": [], "rounds": 0}


def build_graph(
    llm: LLMClient | None, checkpointer: BaseCheckpointSaver | None = None
) -> CompiledStateGraph:
    """Compile the graph; without ``llm`` every question is answered by rules."""

    def first_node(state: ChatState, runtime: Runtime[Turn]) -> Literal["model", "rules"]:
        return "model" if llm and runtime.context.use_model else "rules"

    async def ask_model(
        state: ChatState, runtime: Runtime[Turn]
    ) -> Command[Literal["tools", "rules", "finish"]]:
        turn = runtime.context
        write = get_stream_writer()
        contents, _ = _shown(state)
        may_use_tools = state["rounds"] < settings.max_tool_rounds
        separator = "\n\n" if turn.answer else ""
        stream = llm.stream(
            contents,
            system=build_system_prompt(turn.symbol, turn.current_price),
            allow_tools=may_use_tools,
        )
        try:
            async with asyncio.timeout_at(turn.deadline), aclosing(stream) as events:
                async for event in events:
                    if isinstance(event, TextDelta):
                        text = separator + event.text
                        separator = ""
                        turn.answer += text
                        write({"text": text})
                    else:
                        final = event
            wants_tools = any(part.function_call for part in final.content.parts)
            if wants_tools and not may_use_tools:
                raise LLMUnavailable("asked for tools after the last round")
        except (LLMUnavailable, TimeoutError) as exc:
            turn.trace.error = (
                str(exc) or f"no answer within {settings.gemini_timeout_seconds:g} seconds"
            )
            if turn.answer:
                write({"notice": "The answer was cut off. Please ask again."})
                turn.cut_off = True
                return Command(goto="finish")
            return Command(goto="rules")

        turn.trace.usage += final.usage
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
        contents, known = _shown(state)
        sources = Sources(known)

        turn.trace.sources = sources.cited(turn.answer)
        if turn.trace.sources:
            write({"sources": turn.trace.sources})
        if turn.trace.backend != "rules":  # those only copy figures
            found = check_answer(
                turn.answer,
                _questions(contents),
                [*_tool_results(contents), {"arguments": {}, "result": turn.current_price}],
                sources.numbers,
            )
            turn.trace.unverified = [
                *found.unsupported_numbers,
                *(f"[{number}]" for number in found.invalid_citations),
            ]
            if notice := found.notice():
                write({"notice": notice})

        if turn.cut_off:
            return {"messages": [], "sources": []}
        past = PastTurn(messages=state["messages"], sources=state["sources"])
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
