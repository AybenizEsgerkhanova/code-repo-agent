"""Short-term and long-term memory (requirement 6).

Short-term: the conversation history. Before each model call it is trimmed to a token budget by
replacing the oldest tool outputs with a placeholder. Messages are never removed, so every
tool call keeps its matching tool result (both providers require that pairing).

Long-term: a small JSON file with user preferences (student mode, language) and a history of
verified fixes. Only facts verified in code are written (a fix is recorded only when the tests
passed), so the memory cannot be poisoned by the model or by file contents.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

TRIMMED = "[older tool output removed to stay within the context limit; call the tool again if you need it]"
CHARS_PER_TOKEN = 3.5
KEEP_RECENT = 6
MAX_FIX_HISTORY = 20


def estimate_tokens(messages: list[dict], system: str = "") -> int:
    chars = len(system)
    for m in messages:
        chars += len(m.get("content") or "") + len(m.get("text") or "")
        for c in m.get("tool_calls", []) or []:
            chars += len(json.dumps(c.arguments, ensure_ascii=False)) + len(c.name)
    return int(chars / CHARS_PER_TOKEN)


def trim_history(messages: list[dict], budget_tokens: int, system: str = "") -> int:
    """Trim in place; return the number of tool outputs that were replaced."""
    trimmed = 0
    if estimate_tokens(messages, system) <= budget_tokens:
        return 0
    cutoff = max(0, len(messages) - KEEP_RECENT)
    for m in messages[:cutoff]:
        if m["role"] == "tool" and m["content"] != TRIMMED:
            m["content"] = TRIMMED
            trimmed += 1
            if estimate_tokens(messages, system) <= budget_tokens:
                break
    return trimmed


class LongTermMemory:
    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self.data = {"preferences": {}, "fix_history": []}
        if self.path.is_file():
            try:
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data["preferences"] = dict(loaded.get("preferences") or {})
                    self.data["fix_history"] = list(loaded.get("fix_history") or [])
            except (json.JSONDecodeError, OSError):
                pass  # a corrupt memory file must not break the agent

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".mem-", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)  # atomic

    def get_pref(self, key: str, default=None):
        return self.data["preferences"].get(key, default)

    def set_pref(self, key: str, value) -> None:
        self.data["preferences"][key] = value
        self.save()

    def record_fix(self, repo: str, bugs: list[dict], model: str) -> None:
        for bug in bugs:
            self.data["fix_history"].append({
                "date": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                "repo": repo, "model": model,
                "file": str(bug.get("file", ""))[:200],
                "root_cause": str(bug.get("root_cause", ""))[:300],
                "fix": str(bug.get("fix", ""))[:300],
            })
        self.data["fix_history"] = self.data["fix_history"][-MAX_FIX_HISTORY:]
        self.save()

    def notes_for(self, repo: str) -> str | None:
        fixes = [f for f in self.data["fix_history"] if f.get("repo") == repo][-5:]
        if not fixes:
            return None
        return "\n".join(f"- {f['date']}: fixed {f['file']}: {f['root_cause']}" for f in fixes)
