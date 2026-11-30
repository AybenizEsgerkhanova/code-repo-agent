"""Retry with exponential backoff and full jitter, honouring Retry-After when present."""

from __future__ import annotations

import logging
import random
import time
from typing import Callable, TypeVar

T = TypeVar("T")
log = logging.getLogger(__name__)


def backoff_delay(attempt: int, base: float = 1.0, cap: float = 30.0,
                  rng: random.Random | None = None) -> float:
    """Delay before retry number `attempt` (0-based): random in [0, min(cap, base*2^attempt)]."""
    rng = rng or random
    return rng.uniform(0, min(cap, base * (2 ** attempt)))


def retry_after_seconds(exc: BaseException) -> float | None:
    """Read a Retry-After header from an SDK exception, if the provider sent one."""
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    value = headers.get("retry-after")
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def call_with_retry(fn: Callable[[], T], is_retryable: Callable[[BaseException], bool],
                    max_retries: int, sleep: Callable[[float], None] = time.sleep,
                    base: float = 1.0, cap: float = 30.0) -> tuple[T, int]:
    """Call fn; on a retryable error wait and try again. Returns (result, retries_used)."""
    attempt = 0
    while True:
        try:
            return fn(), attempt
        except Exception as exc:  # noqa: BLE001 - classification is delegated to is_retryable
            if attempt >= max_retries or not is_retryable(exc):
                raise
            delay = retry_after_seconds(exc)
            if delay is None:
                delay = backoff_delay(attempt, base=base, cap=cap)
            delay = min(delay, cap)
            log.warning("LLM call failed (%s); retry %d/%d in %.1fs",
                        type(exc).__name__, attempt + 1, max_retries, delay)
            sleep(delay)
            attempt += 1
