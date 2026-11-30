"""Build an LLMClient from a model spec string.

Spec formats:
    claude-sonnet-5-5            -> Anthropic (official SDK)
    groq:qwen/qwen3.6-27b        -> Groq OpenAI-compatible endpoint (open-source models)
    compat:<model>               -> any OpenAI-compatible URL in OPENAI_COMPAT_BASE_URL (Ollama, vLLM, OpenRouter)
"""

from __future__ import annotations

from ..config import Settings
from .anthropic_client import AnthropicClient
from .base import LLMClient, LLMError
from .openai_compat import GROQ_BASE_URL, OpenAICompatClient

# The three "brains" compared in the evaluation (requirement 9).
MODEL_PRESETS: dict[str, str] = {
    "sonnet": "claude-sonnet-5-5",        # commercial, main model
    "haiku": "claude-haiku-5-5",          # commercial, small/cheap
    "qwen": "groq:qwen/qwen3.6-27b",      # open-weight (Apache-2.0), served by Groq
    "gpt-oss": "groq:openai/gpt-oss-120b",  # optional 4th: open-weight alternative
}


def resolve(spec: str) -> str:
    return MODEL_PRESETS.get(spec, spec)


def pricing_key(spec: str) -> str:
    """Model id as it appears in pricing.json (provider prefix stripped)."""
    spec = resolve(spec)
    return spec.split(":", 1)[1] if ":" in spec else spec


def build_llm(spec: str, settings: Settings) -> LLMClient:
    spec = resolve(spec)
    common = {"max_retries": settings.llm_max_retries, "timeout_s": settings.llm_timeout_s}
    if spec.startswith("claude-"):
        return AnthropicClient(spec, settings.anthropic_api_key or "", **common)
    if spec.startswith("groq:"):
        if not settings.groq_api_key:
            raise LLMError("GROQ_API_KEY is not set (put it in .env or Colab secrets)")
        return OpenAICompatClient(spec[5:], settings.groq_api_key, GROQ_BASE_URL, **common)
    if spec.startswith("compat:"):
        if not settings.openai_compat_base_url:
            raise LLMError("OPENAI_COMPAT_BASE_URL is not set")
        # Local servers such as Ollama accept any non-empty key.
        return OpenAICompatClient(spec[7:], settings.openai_compat_api_key or "not-needed",
                                  settings.openai_compat_base_url, **common)
    raise LLMError(f"Unknown model spec {spec!r}. Use one of {sorted(MODEL_PRESETS)} or a "
                   f"'claude-*', 'groq:<model>' or 'compat:<model>' id.")
