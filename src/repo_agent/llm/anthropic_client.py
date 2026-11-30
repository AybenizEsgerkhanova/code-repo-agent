"""Claude adapter built on the official Anthropic Python SDK."""

from __future__ import annotations

import time

import anthropic

from .base import LLMClient, LLMError, LLMResponse, ToolCall, ToolSpec
from .retry import call_with_retry

_RETRYABLE = (
    anthropic.RateLimitError,
    anthropic.APIConnectionError,  # includes APITimeoutError
    anthropic.InternalServerError,  # includes OverloadedError (529)
)


def is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, _RETRYABLE)


def to_anthropic_messages(messages: list[dict]) -> list[dict]:
    """Convert the neutral conversation to Messages API format.

    Consecutive tool results are merged into one user turn, as the API requires every
    tool_result for an assistant turn to arrive together.
    """
    out: list[dict] = []
    for msg in messages:
        role = msg["role"]
        if role == "user":
            out.append({"role": "user", "content": msg["content"]})
        elif role == "assistant":
            blocks: list[dict] = []
            if msg.get("text"):
                blocks.append({"type": "text", "text": msg["text"]})
            for call in msg.get("tool_calls", []):
                blocks.append({"type": "tool_use", "id": call.id, "name": call.name,
                               "input": call.arguments})
            if not blocks:
                blocks.append({"type": "text", "text": "(no content)"})
            out.append({"role": "assistant", "content": blocks})
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": msg["tool_call_id"],
                     "content": msg["content"], "is_error": bool(msg.get("is_error"))}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
                out[-1]["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        else:
            raise ValueError(f"unknown role {role!r}")
    return out


class AnthropicClient(LLMClient):
    def __init__(self, model: str, api_key: str, max_retries: int = 4, timeout_s: float = 120.0,
                 client: "anthropic.Anthropic | None" = None, sleep=time.sleep):
        if not api_key and client is None:
            raise LLMError("ANTHROPIC_API_KEY is not set (put it in .env or Colab secrets)")
        self.model = model
        self._max_retries = max_retries
        self._sleep = sleep
        # SDK-level retries are disabled so our own backoff is the single retry policy.
        self._client = client or anthropic.Anthropic(api_key=api_key, max_retries=0, timeout=timeout_s)

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec],
                 max_tokens: int) -> LLMResponse:
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": to_anthropic_messages(messages),
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.input_schema}
                      for t in tools],
        }
        start = time.perf_counter()
        try:
            resp, retries = call_with_retry(lambda: self._client.messages.create(**payload),
                                            is_retryable, self._max_retries, sleep=self._sleep)
        except anthropic.APIError as exc:
            raise LLMError(f"Claude API error: {type(exc).__name__}: {exc}") from exc
        latency = time.perf_counter() - start

        text_parts, calls = [], []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                args = block.input if isinstance(block.input, dict) else {}
                calls.append(ToolCall(id=block.id, name=block.name, arguments=args))
        usage = resp.usage
        return LLMResponse(
            text="\n".join(text_parts).strip(),
            tool_calls=calls,
            input_tokens=int(getattr(usage, "input_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "output_tokens", 0) or 0),
            stop_reason=resp.stop_reason,
            latency_s=latency,
            model=self.model,
            retries=retries,
        )
