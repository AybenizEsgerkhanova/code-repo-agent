"""Adapter for OpenAI-compatible chat APIs: Groq (open-source models), OpenRouter, Ollama, vLLM."""

from __future__ import annotations

import json
import time

import openai

from .base import LLMClient, LLMError, LLMResponse, ToolCall, ToolSpec
from .retry import call_with_retry

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

_RETRYABLE = (openai.RateLimitError, openai.APIConnectionError, openai.InternalServerError)


def is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, _RETRYABLE)


def to_openai_messages(system: str, messages: list[dict]) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}]
    for msg in messages:
        role = msg["role"]
        if role == "user":
            out.append({"role": "user", "content": msg["content"]})
        elif role == "assistant":
            item: dict = {"role": "assistant", "content": msg.get("text") or None}
            calls = msg.get("tool_calls", [])
            if calls:
                item["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.name, "arguments": json.dumps(c.arguments, ensure_ascii=False)}}
                    for c in calls
                ]
            if item["content"] is None and not calls:
                item["content"] = "(no content)"
            out.append(item)
        elif role == "tool":
            content = msg["content"]
            if msg.get("is_error"):
                content = "ERROR: " + content
            out.append({"role": "tool", "tool_call_id": msg["tool_call_id"], "content": content})
        else:
            raise ValueError(f"unknown role {role!r}")
    return out


def parse_arguments(raw: str | None) -> tuple[dict, str | None]:
    """Parse tool-call arguments; a parse failure is recorded, not raised (counts as a bad call)."""
    if not raw:
        return {}, None
    try:
        value = json.loads(raw)
    except json.JSONDecodeError as exc:
        return {}, f"arguments are not valid JSON: {exc}"
    if not isinstance(value, dict):
        return {}, "arguments must be a JSON object"
    return value, None


class OpenAICompatClient(LLMClient):
    def __init__(self, model: str, api_key: str, base_url: str, max_retries: int = 4,
                 timeout_s: float = 120.0, client: "openai.OpenAI | None" = None, sleep=time.sleep):
        if not api_key and client is None:
            raise LLMError(f"No API key configured for {base_url}")
        self.model = model
        self._max_retries = max_retries
        self._sleep = sleep
        self._client = client or openai.OpenAI(api_key=api_key, base_url=base_url,
                                               max_retries=0, timeout=timeout_s)

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec],
                 max_tokens: int) -> LLMResponse:
        payload = {
            "model": self.model,
            "max_tokens": max_tokens,
            "messages": to_openai_messages(system, messages),
            "tools": [{"type": "function",
                       "function": {"name": t.name, "description": t.description,
                                    "parameters": t.input_schema}} for t in tools],
            "tool_choice": "auto",
        }
        start = time.perf_counter()
        try:
            resp, retries = call_with_retry(lambda: self._client.chat.completions.create(**payload),
                                            is_retryable, self._max_retries, sleep=self._sleep)
        except openai.APIError as exc:
            raise LLMError(f"OpenAI-compatible API error: {type(exc).__name__}: {exc}") from exc
        latency = time.perf_counter() - start

        if not resp.choices:
            raise LLMError("provider returned no choices")
        choice = resp.choices[0]
        message = choice.message
        calls = []
        for i, tc in enumerate(message.tool_calls or []):
            args, err = parse_arguments(tc.function.arguments)
            calls.append(ToolCall(id=tc.id or f"call_{i}", name=tc.function.name,
                                  arguments=args, parse_error=err))
        text = message.content or ""
        # Some reasoning models (e.g. Qwen3) wrap their thoughts in <think> tags.
        if "</think>" in text:
            text = text.split("</think>", 1)[1]
        usage = resp.usage
        return LLMResponse(
            text=text.strip(),
            tool_calls=calls,
            input_tokens=int(getattr(usage, "prompt_tokens", 0) or 0),
            output_tokens=int(getattr(usage, "completion_tokens", 0) or 0),
            stop_reason=choice.finish_reason,
            latency_s=latency,
            model=self.model,
            retries=retries,
        )
