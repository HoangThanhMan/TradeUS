"""
Ask the agent the evaluation questions and save the raw answers.

    GEMINI_API_KEY=... python -m eval.run --name my_change --split dev

Answers go to ``eval/results/<name>.jsonl``. Running the same command again
continues where it stopped, which matters on the free tier: a full run needs
more calls than are left on a busy day. Scores are computed later by
``eval.report``, so changing a rule does not need new answers.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from google.genai import types
from langgraph.checkpoint.memory import InMemorySaver

from app.agent import Agent
from app.config import settings
from app.embeddings import build_embedder
from app.llm import Final, LLMClient, TextDelta, ToolUse
from app.main import build_llm
from eval.world import FrozenWorld

HERE = Path(__file__).parent
QUESTIONS_PATH = HERE / "questions.jsonl"
RESULTS_DIR = HERE / "results"

MAX_ATTEMPTS = 3
RETRY_WAIT_SECONDS = 60

Record = dict[str, Any]


class Pacer:
    """
    Keeps the run below the per-minute quota.

    It waits before a question, never during one, so waiting is not measured as
    latency. ``reserve`` is the number of calls one question may need.
    """

    def __init__(
        self,
        limit: int = 12,
        reserve: int = 4,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._allowed = limit - reserve
        self._clock = clock
        self._sleep = sleep
        self._calls: deque[float] = deque()

    def record(self) -> None:
        """Note one model call."""
        self._calls.append(self._clock())

    async def wait(self) -> None:
        """Return when a whole question fits into the current minute."""
        while True:
            now = self._clock()
            while self._calls and self._calls[0] <= now - 60:
                self._calls.popleft()
            if len(self._calls) <= self._allowed:
                return
            await self._sleep(self._calls[0] + 60 - now)


@dataclass
class Outcome:
    """How a run ended."""

    saved: int = 0
    failed: list[str] = field(default_factory=list)
    stopped: bool = False  # the daily quota is used up


async def run_questions(
    questions: list[dict[str, Any]],
    ask: Callable[[dict[str, Any]], Awaitable[Record]],
    path: Path,
    *,
    pacer: Pacer,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> Outcome:
    """Ask every question that has no saved answer yet."""
    outcome = Outcome()
    done = {record["id"] for record in read_records(path)}

    for question in questions:
        if question["id"] in done:
            continue

        for attempt in range(1, MAX_ATTEMPTS + 1):
            await pacer.wait()
            record = await ask(question)
            error = record["trace"]["error"]
            if not error:
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(record, ensure_ascii=False) + "\n")
                outcome.saved += 1
                print(f"{question['id']}  {record['latency_ms'] / 1000:.1f}s", flush=True)
                break

            # The rules answered, or the answer was cut off. Either way it says
            # nothing about the agent under test.
            if "PerDay" in error:
                outcome.stopped = True
                return outcome
            print(f"{question['id']}  attempt {attempt}: {error}", flush=True)
            if attempt < MAX_ATTEMPTS:
                await sleep(RETRY_WAIT_SECONDS)
        else:
            outcome.failed.append(question["id"])

    return outcome


def read_records(path: Path) -> list[dict[str, Any]]:
    """Rows of a JSON Lines file; empty when it does not exist."""
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------------------------------------------------------------------------
# The agent under test
# ---------------------------------------------------------------------------


class PacedLLM:
    """The real model, with its calls counted for the quota and the report."""

    def __init__(self, llm: LLMClient, pacer: Pacer) -> None:
        self._llm = llm
        self._pacer = pacer
        self.calls = 0

    def stream(
        self, contents: list[types.Content], *, system: str, tool_use: ToolUse
    ) -> AsyncIterator[TextDelta | Final]:
        """Same interface as the model it wraps."""
        self._pacer.record()
        self.calls += 1
        return self._llm.stream(contents, system=system, tool_use=tool_use)


async def ask_agent(
    agent: Agent, llm: PacedLLM, world: FrozenWorld, question: dict[str, Any]
) -> Record:
    """Ask every turn in one conversation and measure the last one."""
    panel_price = world.panel_price(question["symbol"])
    thread_id = uuid4().hex
    earlier_calls: list[dict[str, Any]] = []
    world.take_calls()

    for turn in question["turns"]:
        earlier_calls += world.take_calls()
        llm.calls = 0
        answer = ""
        first_text_ms = None
        started = time.perf_counter()
        async for event in agent.run_turn(
            turn,
            symbol=question["symbol"],
            current_price=panel_price,
            thread_id=thread_id,
        ):
            if "text" in event:
                first_text_ms = first_text_ms or _ms_since(started)
                answer += event["text"]
        latency_ms = _ms_since(started)
        trace = event["trace"]
        if trace["error"]:
            break  # the next turn would build on an answer the model did not give

    tokens = trace["usage"]
    return {
        "id": question["id"],
        "answer": answer,
        "trace": trace,
        "calls": world.take_calls(),
        "earlier_calls": earlier_calls,
        "latency_ms": latency_ms,
        "first_text_ms": first_text_ms,
        "usage": {
            "prompt": tokens["prompt"],
            "output": tokens["output"] + tokens["thoughts"],  # both are billed as output
            "llm_calls": llm.calls,
        },
        "model": settings.gemini_model,
        "now": world.now.isoformat(),
        "panel_price": panel_price,
        "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def _ms_since(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


async def run(name: str, split: str) -> Outcome:
    """Run one split against the frozen data."""
    model = build_llm()
    if model is None:
        raise SystemExit("GEMINI_API_KEY is not set, or AGENT_BACKEND is rules")

    questions = [q for q in read_records(QUESTIONS_PATH) if split in ("all", q["split"])]
    pacer = Pacer()
    llm = PacedLLM(model, pacer)
    agent = Agent(llm, InMemorySaver)

    with FrozenWorld.load(build_embedder("gemini")) as world:

        async def ask(question: dict[str, Any]) -> Record:
            return await ask_agent(agent, llm, world, question)

        return await run_questions(questions, ask, RESULTS_DIR / f"{name}.jsonl", pacer=pacer)


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--name", required=True, help="result file name, e.g. v1_graph")
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    args = parser.parse_args()

    outcome = asyncio.run(run(args.name, args.split))
    print(f"Saved {outcome.saved} answers.")
    if outcome.failed:
        print(f"No model answer for: {', '.join(outcome.failed)}. Run again to retry.")
    if outcome.stopped:
        print("The daily quota is used up. Run the same command tomorrow to continue.")
    sys.exit(2 if outcome.failed or outcome.stopped else 0)


if __name__ == "__main__":
    main()
