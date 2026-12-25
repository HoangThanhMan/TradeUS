"""
The only place that calls Gemini.

A call either returns a validated result or raises. There is no substitute
score: a made-up number stored next to real ones cannot be told apart later.
"""

import asyncio
import logging
import time

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from app.config import settings
from app.models.schemas import SentimentLLMOutput

logger = logging.getLogger(__name__)

_sleep = asyncio.sleep  # replaced in tests

_client: genai.Client | None = None
_next_slot = 0.0


class SentimentUnavailable(RuntimeError):
    """No backend can score articles right now; trying the next one is pointless."""


class InvalidSentimentOutput(SentimentUnavailable):
    """Gemini answered, but not with a usable score for this article."""


def _get_client() -> genai.Client:
    """Create the client on first use, so the service starts without a key."""
    global _client
    if not settings.gemini_api_key:
        raise SentimentUnavailable("GEMINI_API_KEY is not set")
    if _client is None:
        _client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options=types.HttpOptions(
                timeout=int(settings.gemini_timeout_seconds * 1000)
            ),
        )
    return _client


async def _wait_for_slot() -> None:
    """Space out calls so a backlog stays under the per-minute quota."""
    global _next_slot
    now = time.monotonic()
    start = max(now, _next_slot)
    _next_slot = start + settings.gemini_min_interval_seconds
    await _sleep(start - now)


async def analyze_with_gemini(
    prompt: str,
) -> tuple[SentimentLLMOutput, dict[str, int]]:
    """
    Score one article. Returns the validated output and the tokens it used.

    Raises InvalidSentimentOutput when this article got no usable answer, and
    SentimentUnavailable when Gemini cannot be used at all.
    """
    client = _get_client()
    await _wait_for_slot()

    try:
        response = await client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
                response_schema=SentimentLLMOutput,
            ),
        )
    except errors.APIError as exc:
        # Code only: Google repeats the API key in some error bodies.
        raise SentimentUnavailable(f"Gemini returned HTTP {exc.code}") from None
    except Exception as exc:
        raise SentimentUnavailable(
            f"Gemini request failed: {type(exc).__name__}"
        ) from exc

    try:
        output = SentimentLLMOutput.model_validate_json(response.text or "")
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'output'}: {e['msg']}"
            for e in exc.errors()
        )
        raise InvalidSentimentOutput(f"Unusable Gemini output: {problems}") from exc

    usage = response.usage_metadata
    tokens = {
        "input_tokens": (usage and usage.prompt_token_count) or 0,
        "output_tokens": (usage and usage.candidates_token_count) or 0,
    }
    logger.info("Gemini scored an article: %s", tokens)
    return output, tokens
