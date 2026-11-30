"""Per-task cost and step limits (requirement 7). All arithmetic happens here, in code."""

from __future__ import annotations

from dataclasses import dataclass

from ..config import Limits, cost_usd


@dataclass
class Budget:
    limits: Limits
    pricing_model: str
    pricing: dict | None = None
    steps: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    llm_latency_s: float = 0.0
    llm_retries: int = 0
    failed_patch_attempts: int = 0

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    @property
    def cost_usd(self) -> float:
        return cost_usd(self.pricing_model, self.input_tokens, self.output_tokens, self.pricing)

    def record_llm(self, input_tokens: int, output_tokens: int, latency_s: float, retries: int) -> None:
        self.steps += 1
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.llm_latency_s += latency_s
        self.llm_retries += retries

    def record_tool(self) -> None:
        self.tool_calls += 1

    def llm_limit_reason(self) -> str | None:
        """Checked before every model call."""
        if self.steps >= self.limits.max_steps:
            return f"step limit reached ({self.limits.max_steps} model calls)"
        if self.total_tokens >= self.limits.max_total_tokens:
            return f"token limit reached ({self.total_tokens} >= {self.limits.max_total_tokens})"
        if self.cost_usd >= self.limits.max_cost_usd:
            return f"cost limit reached (${self.cost_usd:.4f} >= ${self.limits.max_cost_usd:.2f})"
        return None

    def tool_limit_reason(self) -> str | None:
        """Checked before every tool call."""
        if self.tool_calls >= self.limits.max_tool_calls:
            return f"tool-call limit reached ({self.limits.max_tool_calls})"
        return None

    def attempts_exhausted(self) -> bool:
        return self.failed_patch_attempts >= self.limits.max_patch_attempts

    def snapshot(self) -> dict:
        return {"steps": self.steps, "tool_calls": self.tool_calls, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "total_tokens": self.total_tokens,
                "cost_usd": self.cost_usd, "llm_latency_s": round(self.llm_latency_s, 3),
                "llm_retries": self.llm_retries, "failed_patch_attempts": self.failed_patch_attempts}
