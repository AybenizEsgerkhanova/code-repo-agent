"""FastMCP server exposing the repository tools.

In-process: the agent connects to it through FastMCP's in-memory client transport (see backend.py),
so every tool call goes through the real MCP protocol (list_tools / call_tool).

Standalone (e.g. for Claude Desktop or MCP Inspector), over stdio:
    python -m repo_agent.tools.mcp_server --repo sample_repo
The standalone server works on a fresh sandboxed copy of --repo, never on the original.
"""

from __future__ import annotations

import argparse
import functools
import logging
from typing import Annotated, Optional

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field

from .repo_tools import RepoTools
from .sandbox import RETRYABLE_PREFIX, SandboxError, Workspace
from .specs import TOOL_SPECS

_DESCRIPTIONS = {t.name: t.description for t in TOOL_SPECS}


def _guard(fn):
    """Convert sandbox refusals into clean MCP tool errors (signature preserved for the schema)."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except SandboxError as exc:
            raise ToolError((RETRYABLE_PREFIX if exc.retryable else "") + str(exc)) from exc
    return wrapper


def build_server(tools: RepoTools, name: str = "repo-agent-tools") -> FastMCP:
    mcp = FastMCP(name, instructions="Tools for inspecting, testing and patching one sandboxed Python repository.")

    @_guard
    def list_files(path: Annotated[str, Field(description="Directory relative to the repo root, e.g. '.' or 'dslib'.")] = ".") -> str:
        return tools.list_files(path)

    @_guard
    def read_file(path: Annotated[str, Field(description="File path relative to the repo root.")],
                  start_line: Annotated[int, Field(ge=1, description="First line to return (1-based).")] = 1,
                  end_line: Annotated[Optional[int], Field(ge=1, description="Last line to return (inclusive); omit for end of file.")] = None) -> str:
        return tools.read_file(path, start_line, end_line)

    @_guard
    def search_code(pattern: Annotated[str, Field(min_length=1, max_length=200, description="Text or regex to find, e.g. 'def contains'.")],
                    path: Annotated[str, Field(description="Directory or file to search, relative to the repo root.")] = ".",
                    regex: Annotated[bool, Field(description="Interpret pattern as a regular expression.")] = False) -> str:
        return tools.search_code(pattern, path, regex)

    @_guard
    def run_tests(path: Annotated[str, Field(description="Test file or directory, e.g. 'tests' or 'tests/test_bst.py'.")] = "tests",
                  keyword: Annotated[Optional[str], Field(max_length=100, description="Optional pytest -k expression to select tests.")] = None) -> str:
        return tools.run_tests(path, keyword)

    @_guard
    def apply_patch(diff: Annotated[str, Field(min_length=1, description="Unified diff (---/+++ headers and @@ hunks).")]) -> str:
        return tools.apply_patch(diff)

    @_guard
    def git_diff() -> str:
        return tools.git_diff()

    annotations = {
        "list_files": {"readOnlyHint": True}, "read_file": {"readOnlyHint": True},
        "search_code": {"readOnlyHint": True}, "git_diff": {"readOnlyHint": True},
        "run_tests": {"readOnlyHint": True, "openWorldHint": False},
        "apply_patch": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": False},
    }
    for fn in (list_files, read_file, search_code, run_tests, apply_patch, git_diff):
        name = fn.__name__
        mcp.tool(fn, name=name, description=_DESCRIPTIONS[name], annotations=annotations[name])
    return mcp


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the repo-agent tools as an MCP server (stdio).")
    parser.add_argument("--repo", required=True, help="Repository to copy into a sandbox workspace")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    ws = Workspace.create(args.repo)
    try:
        build_server(RepoTools(ws)).run()
    finally:
        ws.cleanup()


if __name__ == "__main__":
    main()
