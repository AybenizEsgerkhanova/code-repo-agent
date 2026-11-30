"""Provider-neutral types shared by every LLM adapter.

The agent loop only ever sees these types, so swapping Claude for an open-source model
(requirement 9) does not touch the agent logic.

Conversation format (list of dicts), converted by each adapter to its provider's format:
    {"role": "user", "content": str}
    {"role": "assistant", "text": str, "tool_calls": [ToolCall, ...]}
    {"role": "tool", "tool_call_id": str, "name": str, "content": str, "is_error": bool}
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    name: str
    description: str
    input_schema: dict[str, Any]


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    parse_error: str | None = None  # set when the model produced arguments that are not valid JSON


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    stop_reason: str | None = None
    latency_s: float = 0.0
    model: str = ""
    retries: int = 0


class LLMError(RuntimeError):
    """Non-retryable LLM failure (bad request, auth, or retries exhausted)."""


class LLMClient(ABC):
    """A chat model that supports tool calling."""

    model: str

    @abstractmethod
    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec],
                 max_tokens: int) -> LLMResponse:
        """Send the conversation and return the model's next turn."""
