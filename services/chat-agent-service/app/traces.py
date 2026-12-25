"""What happened during one turn: for the logs, the client and the stored record."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

from app.config import settings
from app.llm import Usage
from app.sources import Source


@dataclass
class ToolCallRecord:
    """One executed tool call."""

    name: str
    arguments: dict[str, Any]
    duration_ms: float
    ok: bool


@dataclass
class AgentTrace:
    """Which backend answered, what it called and what that used."""

    backend: str
    model: str | None = None  # the model that was asked, even if the rules answered
    prompt_version: str | None = None
    rounds: int = 0
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    sources: list[Source] = field(default_factory=list)  # the articles it cites
    unverified: list[str] = field(default_factory=list)  # figures and sources not in the data
    discarded: list[str] = field(default_factory=list)  # the same, in a draft nobody was shown
    # A turn counts as cancelled until it ends in another way.
    outcome: Literal["cancelled", "answered", "cut off", "crashed"] = "cancelled"
    error: str | None = None
    first_text_ms: int | None = None
    total_ms: int | None = None

    def as_dict(self) -> dict[str, Any]:
        """The form sent to clients."""
        return {
            "backend": self.backend,
            "model": self.model,
            "prompt_version": self.prompt_version,
            "rounds": self.rounds,
            "tools": [asdict(record) for record in self.tool_calls],
            "usage": asdict(self.usage),
            "cost_usd": cost_usd(self.usage),
            "sources": self.sources,
            "unverified": self.unverified,
            "discarded": self.discarded,
            "outcome": self.outcome,
            "error": self.error,
            "first_text_ms": self.first_text_ms,
            "total_ms": self.total_ms,
        }


def cost_usd(usage: Usage) -> float | None:
    """
    What the tokens cost at the configured prices; None while they are not set.

    Google bills thinking as output. Cached tokens are cheaper than this says.
    """
    per_input, per_output = settings.llm_price_input_per_m, settings.llm_price_output_per_m
    if per_input is None or per_output is None:
        return None
    dollars = usage.prompt * per_input + (usage.output + usage.thoughts) * per_output
    return round(dollars / 1_000_000, 8)
