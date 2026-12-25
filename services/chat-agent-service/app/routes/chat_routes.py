"""
Chat endpoints.

``POST /chat`` streams the answer as Server-Sent Events. ``POST /chat/debug``
returns the whole answer with its trace as JSON, for curl.
"""

import json
import logging
import math
from collections.abc import AsyncIterator
from contextlib import aclosing
from datetime import timedelta
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import clock
from app.agent import Agent
from app.auth import current_user
from app.config import settings

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Chat"])


class ChatRequest(BaseModel):
    """One message from the chat panel."""

    message: str = Field(..., min_length=1, max_length=4000)
    symbol: str = Field("BTCUSDT", pattern=r"^[A-Za-z0-9/-]{1,20}$")  # goes into the prompt
    currentPrice: float | None = None  # noqa: N815 - the web app's casing
    conversationId: UUID | None = Field(  # noqa: N815
        default=None, description="Continues that conversation; without it nothing is remembered"
    )


def agent_options(
    body: ChatRequest, request: Request, user_id: Annotated[str, Depends(current_user)]
) -> dict[str, Any]:
    """Everything ``Agent.run_turn`` takes besides the message; 429 when it is too often."""
    limits, traces = request.app.state.limits, request.app.state.traces
    if wait := limits.admit(user_id):
        raise _too_many("Too many questions. Please wait a moment.", wait)
    if traces and traces.tokens_today(user_id) >= settings.chat_daily_tokens_per_user:
        now = clock.utc_now()
        midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        raise _too_many("Today's limit is reached.", (midnight - now).total_seconds())
    return {
        "symbol": body.symbol,
        "current_price": body.currentPrice,
        # The user comes from the token, so nobody can open a stranger's conversation.
        "thread_id": f"{user_id}:{body.conversationId}" if body.conversationId else None,
        "user_id": user_id,
        "use_model": limits.take_model(),
    }


def _too_many(detail: str, wait_seconds: float) -> HTTPException:
    return HTTPException(
        status.HTTP_429_TOO_MANY_REQUESTS,
        detail,
        headers={"Retry-After": str(math.ceil(wait_seconds))},
    )


def get_agent(request: Request) -> Agent:
    """The agent created at startup."""
    return request.app.state.agent


AgentDependency = Annotated[Agent, Depends(get_agent)]
Options = Annotated[dict[str, Any], Depends(agent_options)]


@router.post("/chat")
async def chat(body: ChatRequest, options: Options, agent: AgentDependency) -> StreamingResponse:
    """Stream the answer: ``data: {event}`` lines, then ``data: [DONE]``."""
    return StreamingResponse(
        _event_stream(agent.run_turn(body.message, **options)),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # nginx would hold the answer back
        },
    )


def not_in_production() -> None:
    """Hide a route from the deployed service."""
    if settings.environment == "production":
        raise HTTPException(status.HTTP_404_NOT_FOUND)


@router.post("/chat/debug", dependencies=[Depends(not_in_production)])
async def chat_debug(
    body: ChatRequest, options: Options, agent: AgentDependency
) -> dict[str, Any]:
    """The same answer, returned whole with its trace."""
    text, trace = await agent.answer(body.message, **options)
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
