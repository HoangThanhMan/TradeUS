"""
Chat endpoints.

``POST /chat`` streams the answer as Server-Sent Events. ``POST /chat/debug``
returns the whole answer with its trace as JSON, for curl.
"""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent import Agent

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


class ChatRequest(BaseModel):
    """One message from the chat panel."""

    message: str = Field(..., min_length=1, max_length=4000)
    symbol: str = "BTCUSDT"
    currentPrice: float | None = None  # noqa: N815 - the web app's casing
    conversationId: UUID | None = Field(  # noqa: N815
        default=None, description="Continues that conversation; without it nothing is remembered"
    )

    def options(self) -> dict[str, Any]:
        """Everything ``Agent.run_turn`` takes besides the message."""
        return {
            "symbol": self.symbol,
            "current_price": self.currentPrice,
            "thread_id": str(self.conversationId) if self.conversationId else None,
        }


def get_agent(request: Request) -> Agent:
    """The agent created at startup."""
    return request.app.state.agent


AgentDependency = Annotated[Agent, Depends(get_agent)]


@router.post("/chat")
async def chat(body: ChatRequest, agent: AgentDependency) -> StreamingResponse:
    """Stream the answer: ``data: {event}`` lines, then ``data: [DONE]``."""
    return StreamingResponse(
        _event_stream(agent.run_turn(body.message, **body.options())),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nginx would hold the answer back
        },
    )


@router.post("/chat/debug")
async def chat_debug(body: ChatRequest, agent: AgentDependency) -> dict[str, Any]:
    """The same answer, returned whole with its trace."""
    text, trace = await agent.answer(body.message, **body.options())
    return {"answer": text, "trace": trace}


async def _event_stream(events: AsyncIterator[dict[str, Any]]) -> AsyncIterator[str]:
    """Frame events for the browser; the stream ends with ``[DONE]`` even on a bug."""
    try:
        async with aclosing(events):
            async for event in events:
                yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
    except Exception:
        logger.exception("Chat turn failed")
        yield 'data: {"notice": "The assistant could not complete that request."}\n\n'
    yield "data: [DONE]\n\n"
