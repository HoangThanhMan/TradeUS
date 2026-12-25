"""
One chat turn as a LangGraph state machine.

    START ─► model ◄──► tools
               ├─► remember ─► END        the answer is complete
               ├─► rules ─► remember      the model failed before its first word
               └─► END                    it failed later: nothing is remembered

Nodes write events for the user with ``get_stream_writer()`` while they run.
"""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from dataclasses import dataclass
from typing import Literal, TypedDict

from google.genai import types
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command

from app.config import settings
from app.llm import LLMClient, LLMUnavailable, TextDelta
from app.prompt import build_system_prompt
from app.rules import answer_by_rules
from app.tools import run_tool
from app.traces import AgentTrace

# Earlier turns the model gets to see.
HISTORY_TURNS = 6


class ChatState(TypedDict, total=False):
    """
    What is stored per conversation.

    Messages are JSON strings: thought signatures are bytes, which the store
    could not keep inside a plain document.
    """

    messages: list[str]  # the current turn
    rounds: int  # tool rounds of the current turn
    turns: list[list[str]]  # completed turns, oldest first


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


def user_message(text: str) -> str:
    """A question in the form the state keeps."""
    return _dump(types.Content(role="user", parts=[types.Part(text=text)]))


def build_graph(
    llm: LLMClient | None, checkpointer: BaseCheckpointSaver | None = None
) -> CompiledStateGraph:
    """Compile the graph; without ``llm`` every question is answered by rules."""

    def first_node(state: ChatState, runtime: Runtime[Turn]) -> Literal["model", "rules"]:
        return "model" if llm and runtime.context.use_model else "rules"

    async def ask_model(
        state: ChatState, runtime: Runtime[Turn]
    ) -> Command[Literal["tools", "rules", "remember", "__end__"]]:
        turn = runtime.context
        write = get_stream_writer()
        earlier = [message for past in state.get("turns", []) for message in past]
        contents = [_load(message) for message in [*earlier, *state["messages"]]]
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
                return Command(goto=END)
            return Command(goto="rules")

        turn.trace.usage += final.usage
        return Command(
            update={"messages": [*state["messages"], _dump(final.content)]},
            goto="tools" if wants_tools else "remember",
        )

    async def run_tools(state: ChatState, runtime: Runtime[Turn]) -> ChatState:
        parts = _load(state["messages"][-1]).parts
        calls = [part.function_call for part in parts if part.function_call]
        results = await asyncio.gather(
            *(run_tool(call.name, call.args or {}, runtime.context.trace) for call in calls)
        )
        runtime.context.trace.rounds += 1
        responses = [
            types.Part(
                function_response=types.FunctionResponse(
                    id=call.id, name=call.name, response={"result": result}
                )
            )
            for call, result in zip(calls, results, strict=True)
        ]
        reply = types.Content(role="user", parts=responses)
        return {
            "messages": [*state["messages"], _dump(reply)],
            "rounds": state["rounds"] + 1,
        }

    async def use_rules(state: ChatState, runtime: Runtime[Turn]) -> ChatState:
        turn = runtime.context
        turn.trace.backend = "rules"
        turn.answer = await answer_by_rules(turn.question, turn.symbol, turn.trace)
        get_stream_writer()({"text": turn.answer})
        reply = types.Content(role="model", parts=[types.Part(text=turn.answer)])
        return {"messages": [user_message(turn.question), _dump(reply)]}

    async def remember(state: ChatState) -> ChatState:
        turns = [*state.get("turns", []), state["messages"]]
        return {"turns": turns[-HISTORY_TURNS:], "messages": []}

    graph = StateGraph(ChatState, context_schema=Turn)
    graph.add_node("model", ask_model)
    graph.add_node("tools", run_tools)
    graph.add_node("rules", use_rules)
    graph.add_node("remember", remember)
    graph.add_conditional_edges(START, first_node)
    graph.add_edge("tools", "model")
    graph.add_edge("rules", "remember")
    graph.add_edge("remember", END)
    return graph.compile(checkpointer=checkpointer)


def _dump(content: types.Content) -> str:
    return content.model_dump_json(exclude_none=True)


def _load(message: str) -> types.Content:
    return types.Content.model_validate_json(message)
