"""Claude via the Anthropic Messages API (streaming, manual tool loop)."""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import anthropic

from app.config import Settings
from app.providers.llm.base import LlmError, LlmTurn, ToolCall

log = logging.getLogger(__name__)

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicLlm:
    name = "anthropic"

    def __init__(self, settings: Settings):
        self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, timeout=55, max_retries=1)
        self.model = settings.anthropic_model
        self.effort = settings.anthropic_effort
        self.use_fallback = settings.anthropic_refusal_fallback

    async def turn(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: Callable[[str], Awaitable[None]],
    ) -> LlmTurn:
        params: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 4000,
            "system": system,
            "messages": messages,
            # tool inputs are validated by the tool runner (pydantic) before anything runs
            "tools": [{**t, "eager_input_streaming": True} for t in tools],
            "output_config": {"effort": self.effort},
        }
        for attempt in range(3):
            try:
                final = await self._stream(params, on_text)
                break
            except ValueError:  # unparseable streamed tool input: re-issue the turn
                if attempt == 2:
                    raise LlmError("Antwort des Modells war unvollständig.")
            except anthropic.BadRequestError as exc:
                if self.use_fallback and "fallback" in str(exc).lower():
                    log.warning("server-side fallbacks rejected, continuing without them")
                    self.use_fallback = False
                    continue
                raise LlmError(f"Anfrage abgelehnt ({exc.status_code})")
            except anthropic.RateLimitError:
                raise LlmError("Rate Limit erreicht")
            except anthropic.APIStatusError as exc:
                raise LlmError(f"API-Fehler {exc.status_code}")
            except anthropic.APIConnectionError:
                raise LlmError("keine Verbindung zur Anthropic API")

        text = "".join(b.text for b in final.content if b.type == "text")
        calls = [
            ToolCall(id=b.id, name=b.name, input=b.input if isinstance(b.input, dict) else {})
            for b in final.content
            if b.type == "tool_use"
        ]
        if final.stop_reason == "refusal":
            text, calls = text or "Dazu kann ich leider nichts sagen.", []
        if final.stop_reason == "max_tokens" and calls:
            calls = []  # truncated tool input: never run it
        return LlmTurn(
            content=list(final.content),
            tool_calls=calls,
            text=text,
            stop_reason=final.stop_reason or "",
            input_tokens=final.usage.input_tokens,
            output_tokens=final.usage.output_tokens,
        )

    async def _stream(self, params: dict[str, Any], on_text: Callable[[str], Awaitable[None]]) -> Any:
        stream: Any
        if self.use_fallback:
            stream = self.client.beta.messages.stream(**params, betas=[FALLBACK_BETA], fallbacks="default")
        else:
            stream = self.client.messages.stream(**params)
        async with stream as s:
            async for event in s:
                if event.type == "text":
                    await on_text(event.text)
            return await s.get_final_message()
