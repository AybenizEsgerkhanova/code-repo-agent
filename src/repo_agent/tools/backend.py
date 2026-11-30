"""Tool backends: how the agent reaches the tools.

* MCPToolBackend (default): FastMCP in-memory client -> FastMCP server. Real MCP list_tools /
  call_tool round-trips. Runs its own asyncio loop in a daemon thread so it also works inside
  Jupyter/Colab, where an event loop is already running.
* LocalToolBackend: direct Python calls. Same tools, no protocol; useful for debugging.

Both validate arguments against the JSON schema *before* executing, so invalid or hallucinated
calls are detected identically for every model (needed for the evaluation metrics).
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from dataclasses import dataclass

import jsonschema

from ..llm.base import ToolSpec
from .repo_tools import RepoTools
from .sandbox import RETRYABLE_PREFIX, SandboxError
from .specs import TOOL_SPECS

log = logging.getLogger(__name__)

TOOL_RETRIES = 2  # extra attempts for transient tool failures


@dataclass
class ToolResult:
    content: str
    is_error: bool = False
    error_kind: str | None = None  # unknown_tool | invalid_args | refused | timeout | internal
    duration_s: float = 0.0
    attempts: int = 1


def validate_args(spec: ToolSpec, args: dict) -> str | None:
    """Return an error message if args do not satisfy the tool's JSON schema."""
    if not isinstance(args, dict):
        return "arguments must be a JSON object"
    try:
        jsonschema.validate(args, spec.input_schema)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "(root)"
        return f"invalid arguments for {spec.name} at {where}: {exc.message}"
    return None


class ToolBackend:
    name = "base"

    def specs(self) -> list[ToolSpec]:
        raise NotImplementedError

    def _call(self, name: str, args: dict) -> tuple[str, bool, bool]:
        """Execute; return (content, is_error, retryable)."""
        raise NotImplementedError

    def call(self, name: str, args: dict) -> ToolResult:
        start = time.perf_counter()
        specs = {s.name: s for s in self.specs()}
        if name not in specs:
            return ToolResult(f"Unknown tool {name!r}. Available tools: {', '.join(specs)}.",
                              True, "unknown_tool", time.perf_counter() - start)
        problem = validate_args(specs[name], args)
        if problem:
            return ToolResult(problem, True, "invalid_args", time.perf_counter() - start)
        attempt = 0
        while True:
            attempt += 1
            try:
                content, is_error, retryable = self._call(name, args)
            except Exception as exc:  # noqa: BLE001 - never let a tool crash the agent
                log.exception("tool %s crashed", name)
                content, is_error, retryable = f"internal tool error: {type(exc).__name__}: {exc}", True, False
            if is_error and retryable and attempt <= TOOL_RETRIES:
                time.sleep(0.5 * attempt)
                continue
            kind = None
            if is_error:
                kind = "timeout" if "TIMED OUT" in content else (
                    "internal" if content.startswith("internal tool error") else "refused")
            return ToolResult(content, is_error, kind, time.perf_counter() - start, attempt)

    def close(self) -> None:
        pass


class LocalToolBackend(ToolBackend):
    name = "local"

    def __init__(self, tools: RepoTools):
        self.tools = tools

    def specs(self) -> list[ToolSpec]:
        return TOOL_SPECS

    def _call(self, name: str, args: dict) -> tuple[str, bool, bool]:
        try:
            return self.tools.call(name, args), False, False
        except SandboxError as exc:
            return str(exc), True, exc.retryable


class MCPToolBackend(ToolBackend):
    name = "mcp"

    def __init__(self, tools: RepoTools, call_timeout_s: float = 180.0):
        from fastmcp import Client

        from .mcp_server import build_server  # imported lazily: keeps `python -m ...mcp_server` clean

        logging.getLogger("fastmcp").setLevel(logging.CRITICAL)  # errors are returned to the agent instead
        self._server = build_server(tools)
        self._timeout = call_timeout_s
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._loop.run_forever, daemon=True, name="mcp-client")
        self._thread.start()
        self._client = Client(self._server)
        self._run(self._client.__aenter__())
        listed = self._run(self._client.list_tools())
        self._specs = [
            ToolSpec(t.name, t.description or "",
                     getattr(t, "input_schema", None) or getattr(t, "inputSchema", None) or {"type": "object"})
            for t in listed
        ]

    def _run(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self._loop).result(timeout=self._timeout)

    def specs(self) -> list[ToolSpec]:
        return self._specs

    def _call(self, name: str, args: dict) -> tuple[str, bool, bool]:
        result = self._run(self._client.call_tool(name, args, raise_on_error=False))
        text = "\n".join(getattr(c, "text", "") for c in (result.content or []))
        is_error = bool(result.is_error)
        retryable = is_error and RETRYABLE_PREFIX in text
        if is_error:
            text = text.replace(RETRYABLE_PREFIX, "").replace(f"Error calling tool '{name}': ", "")
        return text, is_error, retryable

    def close(self) -> None:
        try:
            self._run(self._client.__aexit__(None, None, None))
        except Exception:  # noqa: BLE001
            pass
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._thread.join(timeout=5)


def make_backend(kind: str, tools: RepoTools) -> ToolBackend:
    if kind == "mcp":
        return MCPToolBackend(tools)
    if kind == "local":
        return LocalToolBackend(tools)
    raise ValueError(f"unknown tool backend {kind!r}")
