"""Configuration management.

All settings come from environment variables (optionally loaded from a `.env` file).
Secrets are never logged: `Settings.redacted()` is the only representation meant for output.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SAMPLE_REPO = PROJECT_ROOT / "sample_repo"
PRICING_FILE = Path(__file__).resolve().parent / "pricing.json"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ValueError(f"Environment variable {name} must be a number, got {raw!r}") from exc


@dataclass(frozen=True)
class Limits:
    """Per-task safety limits (requirement 7)."""

    max_steps: int = 30              # LLM calls per task (prevents infinite loops)
    max_tool_calls: int = 45         # tool invocations per task
    max_total_tokens: int = 400_000  # input + output tokens per task
    max_cost_usd: float = 1.00       # computed in code from pricing.json
    max_patch_attempts: int = 3      # failed patch->test cycles before giving up
    test_timeout_s: int = 60         # wall-clock limit for one pytest run
    context_token_budget: int = 60_000  # short-term memory budget for the message history


@dataclass(frozen=True)
class Settings:
    anthropic_api_key: str | None = None
    groq_api_key: str | None = None
    openai_compat_api_key: str | None = None
    openai_compat_base_url: str | None = None
    default_model: str = "claude-sonnet-5-5"
    max_output_tokens: int = 4096
    llm_max_retries: int = 4
    llm_timeout_s: float = 120.0
    tool_backend: str = "mcp"  # "mcp" (FastMCP in-memory client) or "local"
    log_dir: Path = PROJECT_ROOT / "logs"
    memory_file: Path = PROJECT_ROOT / "logs" / "long_term_memory.json"
    limits: Limits = field(default_factory=Limits)

    @classmethod
    def from_env(cls, env_file: str | os.PathLike | None = None) -> "Settings":
        load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)
        limits = Limits(
            max_steps=_env_int("AGENT_MAX_STEPS", Limits.max_steps),
            max_tool_calls=_env_int("AGENT_MAX_TOOL_CALLS", Limits.max_tool_calls),
            max_total_tokens=_env_int("AGENT_MAX_TOTAL_TOKENS", Limits.max_total_tokens),
            max_cost_usd=_env_float("AGENT_MAX_COST_USD", Limits.max_cost_usd),
            max_patch_attempts=_env_int("AGENT_MAX_PATCH_ATTEMPTS", Limits.max_patch_attempts),
            test_timeout_s=_env_int("AGENT_TEST_TIMEOUT_S", Limits.test_timeout_s),
            context_token_budget=_env_int("AGENT_CONTEXT_TOKEN_BUDGET", Limits.context_token_budget),
        )
        log_dir = Path(os.getenv("AGENT_LOG_DIR", str(PROJECT_ROOT / "logs")))
        backend = os.getenv("AGENT_TOOL_BACKEND", "mcp").strip().lower()
        if backend not in {"mcp", "local"}:
            raise ValueError("AGENT_TOOL_BACKEND must be 'mcp' or 'local'")
        return cls(
            anthropic_api_key=os.getenv("ANTHROPIC_API_KEY") or None,
            groq_api_key=os.getenv("GROQ_API_KEY") or None,
            openai_compat_api_key=os.getenv("OPENAI_COMPAT_API_KEY") or None,
            openai_compat_base_url=os.getenv("OPENAI_COMPAT_BASE_URL") or None,
            default_model=os.getenv("AGENT_DEFAULT_MODEL", "claude-sonnet-5-5"),
            max_output_tokens=_env_int("AGENT_MAX_OUTPUT_TOKENS", 4096),
            llm_max_retries=_env_int("LLM_MAX_RETRIES", 4),
            llm_timeout_s=_env_float("LLM_TIMEOUT_S", 120.0),
            tool_backend=backend,
            log_dir=log_dir,
            memory_file=Path(os.getenv("AGENT_MEMORY_FILE", str(log_dir / "long_term_memory.json"))),
            limits=limits,
        )

    def redacted(self) -> dict:
        """Settings as a dict with every secret masked — safe to print or log."""
        data = asdict(self)
        for key in ("anthropic_api_key", "groq_api_key", "openai_compat_api_key"):
            data[key] = "set" if data[key] else "missing"
        data["log_dir"] = str(self.log_dir)
        data["memory_file"] = str(self.memory_file)
        return data


def load_pricing() -> dict[str, dict[str, float]]:
    """USD per million tokens, keyed by model id. Edit pricing.json when prices change."""
    with open(PRICING_FILE, encoding="utf-8") as fh:
        data = json.load(fh)
    return {k: v for k, v in data.items() if not k.startswith("_")}


def cost_usd(model: str, input_tokens: int, output_tokens: int,
             pricing: dict[str, dict[str, float]] | None = None) -> float:
    """Exact cost arithmetic is done in code, never by the model (requirement 7)."""
    pricing = pricing if pricing is not None else load_pricing()
    price = pricing.get(model)
    if price is None:
        return 0.0
    return round(
        input_tokens / 1_000_000 * price["input"] + output_tokens / 1_000_000 * price["output"], 6
    )
