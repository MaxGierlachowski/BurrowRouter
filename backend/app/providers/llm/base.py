"""LLM provider interface: one streamed model turn with tool use."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class LlmTurn:
    content: list[Any]  # assistant content blocks, appended to the history unchanged
    tool_calls: list[ToolCall]
    text: str
    stop_reason: str
    input_tokens: int = 0
    output_tokens: int = 0
    extra: dict[str, Any] = field(default_factory=dict)


class LlmError(Exception):
    pass


class LlmProvider(Protocol):
    name: str

    async def turn(
        self,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        on_text: Callable[[str], Awaitable[None]],
    ) -> LlmTurn: ...
