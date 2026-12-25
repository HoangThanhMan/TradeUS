"""
The only place that calls the chat model.

``LLMClient.stream`` yields text as the model writes it and ends with one
``Final``: the whole message, ready to go back into the history, and the tokens
it used. Every failure is an ``LLMUnavailable`` whose text is safe to log.
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
from google import genai
from google.genai import errors, types

# Asked again only while no text has been sent; a quota error (429) is final.
RETRY = types.HttpRetryOptions(
    attempts=3, initial_delay=1.0, http_status_codes=[500, 502, 503, 504]
)


# Whether the model may, must or must not call a tool.
ToolUse = Literal["auto", "required", "off"]
_MODES = {
    "auto": types.FunctionCallingConfigMode.AUTO,
    "required": types.FunctionCallingConfigMode.ANY,
    "off": types.FunctionCallingConfigMode.NONE,
}


class LLMUnavailable(RuntimeError):
    """The model gave no usable answer."""


@dataclass(frozen=True)
class Usage:
    """Tokens of one or more model calls."""

    prompt: int = 0
    output: int = 0
    thoughts: int = 0
    cached: int = 0

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            self.prompt + other.prompt,
            self.output + other.output,
            self.thoughts + other.thoughts,
            self.cached + other.cached,
        )


@dataclass(frozen=True)
class TextDelta:
    """A piece of the answer, as soon as it exists."""

    text: str
    usage: Usage = Usage()  # of this call so far


@dataclass(frozen=True)
class Final:
    """The complete message, sent once at the end of a stream."""

    content: types.Content
    usage: Usage


class LLMClient(Protocol):
    """What the agent needs from a model."""

    def stream(
        self, contents: list[types.Content], *, system: str, tool_use: ToolUse
    ) -> AsyncIterator[TextDelta | Final]:
        """Answer ``contents``; raises LLMUnavailable."""
        ...


class GeminiClient:
    """Gemini through the google-genai SDK."""

    def __init__(
        self,
        api_key: str,
        model: str,
        tools: list[dict[str, Any]],
        *,
        timeout_seconds: float = 45.0,
        httpx_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_seconds * 1000),
                retry_options=RETRY,
                httpx_async_client=httpx_client,
            ),
        )
        self._model = model
        self._tools = types.Tool(
            function_declarations=[
                types.FunctionDeclaration(
                    name=tool["name"],
                    description=tool["description"],
                    parameters_json_schema=tool["parameters"],
                )
                for tool in tools
            ]
        )

    async def stream(
        self, contents: list[types.Content], *, system: str, tool_use: ToolUse
    ) -> AsyncIterator[TextDelta | Final]:
        """Answer ``contents``; raises LLMUnavailable."""
        config = types.GenerateContentConfig(
            system_instruction=system,
            tools=[self._tools],
            tool_config=types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode=_MODES[tool_use])
            ),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        parts: list[types.Part] = []
        usage = Usage()
        finish_reason = None

        try:
            pieces = await self._client.aio.models.generate_content_stream(
                model=self._model, contents=contents, config=config
            )
            async for piece in pieces:
                usage = _usage(piece.usage_metadata) or usage
                candidate = piece.candidates[0] if piece.candidates else None
                finish_reason = (candidate and candidate.finish_reason) or finish_reason
                content = candidate and candidate.content
                for part in (content and content.parts) or []:
                    _append(parts, part)
                    if part.text and not part.thought:
                        yield TextDelta(part.text, usage)
        except errors.APIError as exc:
            raise LLMUnavailable(_reason(exc)) from None
        except httpx.HTTPError as exc:
            raise LLMUnavailable(type(exc).__name__) from None

        if not any(part.function_call or part.text for part in parts):
            reason = finish_reason.name if finish_reason else "no candidates"
            raise LLMUnavailable(f"empty answer: {reason}")
        yield Final(types.Content(role="model", parts=parts), usage)


def _append(parts: list[types.Part], part: types.Part) -> None:
    """Join plain text; a part with a thought signature must stay as it came."""
    if parts and _is_plain_text(parts[-1]) and _is_plain_text(part):
        parts[-1] = types.Part(text=parts[-1].text + part.text)
    else:
        parts.append(part)


def _is_plain_text(part: types.Part) -> bool:
    return bool(part.text) and not part.thought and not part.thought_signature


def _usage(metadata: types.GenerateContentResponseUsageMetadata | None) -> Usage | None:
    if metadata is None:
        return None
    return Usage(
        prompt=metadata.prompt_token_count or 0,
        output=metadata.candidates_token_count or 0,
        thoughts=metadata.thoughts_token_count or 0,
        cached=metadata.cached_content_token_count or 0,
    )


def _reason(exc: errors.APIError) -> str:
    """Status and quota names only: Google repeats the API key in some messages."""
    quotas = re.findall(r'"quotaId": "([\w-]+)"', json.dumps(exc.details))
    return " ".join([f"HTTP {exc.code}", *dict.fromkeys(quotas)])
