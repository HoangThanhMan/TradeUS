"""What happened during one turn, for the logs and the last event of the stream."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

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
    rounds: int = 0
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    sources: list[Source] = field(default_factory=list)  # the articles it cites
    unverified: list[str] = field(default_factory=list)  # figures and sources not in the data
    discarded: list[str] = field(default_factory=list)  # the same, in a draft nobody was shown
    error: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """The form sent to clients."""
        return {
            "backend": self.backend,
            "rounds": self.rounds,
            "tools": [asdict(record) for record in self.tool_calls],
            "usage": asdict(self.usage),
            "sources": self.sources,
            "unverified": self.unverified,
            "discarded": self.discarded,
            "error": self.error,
        }
