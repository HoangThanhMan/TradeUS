"""
Ask the agent the evaluation questions and save the raw answers.

    GEMINI_API_KEY=... python -m eval.run --name v0_loop --split dev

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
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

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
            if record["trace"]["backend"] != "rules":
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open("a", encoding="utf-8") as file:
                    file.write(json.dumps(record, ensure_ascii=False) + "\n")
                outcome.saved += 1
                print(f"{question['id']}  {record['latency_ms'] / 1000:.1f}s", flush=True)
                break

            # The keyword fallback answered. That is not the agent under test.
            error = record["trace"]["error"] or ""
            if "PerDay" in error:
                outcome.stopped = True
                return outcome
            # Only the error type: Google repeats the API key in some messages.
            print(f"{question['id']}  attempt {attempt}: {error.split(':')[0]}", flush=True)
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


def _measure_model_calls(pacer: Pacer) -> dict[str, int]:
    """Count calls and tokens at the SDK, so the agent itself stays unchanged."""
    import google.generativeai as genai

    usage = {"prompt": 0, "output": 0, "llm_calls": 0}
    original = genai.GenerativeModel.generate_content_async

    async def measured(self: Any, *args: Any, **kwargs: Any) -> Any:
        pacer.record()
        usage["llm_calls"] += 1
        response = await original(self, *args, **kwargs)
        tokens = response.usage_metadata
        usage["prompt"] += tokens.prompt_token_count
        # The difference also contains thinking tokens, which are billed as output.
        usage["output"] += tokens.total_token_count - tokens.prompt_token_count
        return response

    genai.GenerativeModel.generate_content_async = measured
    return usage


async def run(name: str, split: str) -> Outcome:
    """Run one split against the frozen data."""
    from app.agent import answer
    from app.config import settings
    from app.embeddings import build_embedder
    from eval.world import FrozenWorld

    if not settings.gemini_api_key:
        raise SystemExit("GEMINI_API_KEY is not set")

    questions = [q for q in read_records(QUESTIONS_PATH) if split in ("all", q["split"])]
    pacer = Pacer()
    usage = _measure_model_calls(pacer)

    with FrozenWorld.load(build_embedder("gemini")) as world:

        async def ask(question: dict[str, Any]) -> Record:
            usage.update(prompt=0, output=0, llm_calls=0)
            world.take_calls()
            panel_price = world.panel_price(question["symbol"])
            started = time.perf_counter()
            # This agent has no memory: earlier turns cannot change the answer.
            text, trace = await answer(question["turns"][-1], question["symbol"], panel_price)
            return {
                "id": question["id"],
                "answer": text,
                "trace": trace.as_dict(),
                "calls": world.take_calls(),
                "latency_ms": round((time.perf_counter() - started) * 1000),
                "usage": dict(usage),
                "model": settings.gemini_model,
                "now": world.now.isoformat(),
                "panel_price": panel_price,
                "asked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }

        return await run_questions(questions, ask, RESULTS_DIR / f"{name}.jsonl", pacer=pacer)


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--name", required=True, help="result file name, e.g. v0_loop")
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
