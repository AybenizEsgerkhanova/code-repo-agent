import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from repo_agent.agent.memory import LongTermMemory  # noqa: E402
from repo_agent.config import Limits, Settings  # noqa: E402
from repo_agent.tools.sandbox import Workspace  # noqa: E402

SAMPLE_REPO = ROOT / "sample_repo"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for var in ("ANTHROPIC_API_KEY", "GROQ_API_KEY", "OPENAI_COMPAT_API_KEY", "OPENAI_COMPAT_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    base = Settings(log_dir=tmp_path / "logs", memory_file=tmp_path / "mem.json", tool_backend="local")
    return replace(base, limits=Limits(test_timeout_s=60))


@pytest.fixture
def memory(tmp_path):
    return LongTermMemory(tmp_path / "mem.json")


@pytest.fixture
def workspace():
    ws = Workspace.create(SAMPLE_REPO)
    yield ws
    ws.cleanup()


@pytest.fixture
def make_repo(tmp_path):
    """Create a throw-away repository from a {relative path: content} dict."""
    created = []

    def _make(files: dict[str, str]) -> Workspace:
        src = tmp_path / f"repo{len(created)}"
        for rel, content in files.items():
            p = src / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
        ws = Workspace.create(src, test_timeout_s=8)
        created.append(ws)
        return ws

    yield _make
    for ws in created:
        ws.cleanup()
