"""Run logging (requirement 9): one JSONL file per task with every step, tool call, duration and
token count. Secrets never reach the log: values that look like API keys are masked."""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

_SECRET_RX = re.compile(r"(sk-ant-[A-Za-z0-9_\-]{8,}|gsk_[A-Za-z0-9]{8,}|sk-[A-Za-z0-9]{16,})")


def mask_secrets(text: str) -> str:
    return _SECRET_RX.sub("[REDACTED]", text)


class Tracer:
    def __init__(self, log_dir: str | Path | None, run_name: str = "run"):
        self.run_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}_{uuid.uuid4().hex[:6]}"
        self.path: Path | None = None
        self._t0 = time.perf_counter()
        if log_dir is not None:
            safe = re.sub(r"[^A-Za-z0-9_.-]+", "-", run_name)[:60]
            self.path = Path(log_dir) / f"{self.run_id}_{safe}.jsonl"
            self.path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event: str, **data) -> None:
        if self.path is None:
            return
        record = {"ts": datetime.now(timezone.utc).isoformat(), "t": round(time.perf_counter() - self._t0, 3),
                  "run_id": self.run_id, "event": event, **data}
        line = mask_secrets(json.dumps(record, ensure_ascii=False, default=str))
        with open(self.path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("httpx", "httpcore", "fastmcp", "mcp"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
