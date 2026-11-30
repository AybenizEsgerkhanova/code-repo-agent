"""Deterministic fake LLM. Used by the unit tests and the offline demo — it calls no API.

Each step is either a dict {"text": str, "tool_calls": [(name, args), ...]} or a callable
that receives the conversation so far and returns such a dict.
"""

from __future__ import annotations

import itertools
from typing import Callable, Union

from .base import LLMClient, LLMResponse, ToolCall, ToolSpec

Step = Union[dict, Callable[[list[dict]], dict]]


class ScriptedLLM(LLMClient):
    def __init__(self, steps: list[Step], model: str = "scripted",
                 tokens_per_call: tuple[int, int] = (500, 100)):
        self.model = model
        self._steps = list(steps)
        self._ids = itertools.count(1)
        self._tokens = tokens_per_call
        self.calls: list[dict] = []  # what the agent sent, for assertions in tests

    def complete(self, system: str, messages: list[dict], tools: list[ToolSpec],
                 max_tokens: int) -> LLMResponse:
        self.calls.append({"system": system, "messages": list(messages),
                           "tools": [t.name for t in tools]})
        if not self._steps:
            spec = {"text": '{"status": "not_fixed", "summary": "script exhausted"}'}
        else:
            step = self._steps.pop(0)
            spec = step(messages) if callable(step) else step
        calls = [ToolCall(id=f"call_{next(self._ids)}", name=name, arguments=dict(args))
                 for name, args in spec.get("tool_calls", [])]
        return LLMResponse(text=spec.get("text", ""), tool_calls=calls,
                           input_tokens=self._tokens[0], output_tokens=self._tokens[1],
                           stop_reason="tool_use" if calls else "end_turn", model=self.model)
