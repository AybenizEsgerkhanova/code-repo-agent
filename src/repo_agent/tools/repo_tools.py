"""The six agent tools required by Project 1, implemented on top of the sandboxed Workspace.

Each method returns the text the model sees. Refusals raise SandboxError; the transport
layer (FastMCP or the local backend) turns them into tool errors.
"""

from __future__ import annotations

from .sandbox import SandboxError, Workspace

READ_ONLY_TOOLS = {"list_files", "read_file", "search_code", "git_diff"}
STATE_CHANGING_TOOLS = {"apply_patch"}  # requires human approval
EXECUTING_TOOLS = {"run_tests"}


class RepoTools:
    def __init__(self, workspace: Workspace):
        self.ws = workspace

    def list_files(self, path: str = ".") -> str:
        files = self.ws.list_files(path)
        if not files:
            return f"No files under {path!r}."
        return f"{len(files)} file(s) under {path!r}:\n" + "\n".join(files)

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> str:
        body, total = self.ws.read_file(path, start_line, end_line)
        shown_end = min(total, (end_line or total), start_line + 399)
        header = f"{path} (lines {start_line}-{shown_end} of {total})"
        if shown_end < total:
            header += " — call read_file again with start_line to see more"
        return header + "\n" + body

    def search_code(self, pattern: str, path: str = ".", regex: bool = False) -> str:
        hits = self.ws.search_code(pattern, path, regex)
        if not hits:
            return f"No matches for {pattern!r} under {path!r}."
        suffix = " (result limit reached)" if len(hits) >= 80 else ""
        return f"{len(hits)} match(es){suffix}:\n" + "\n".join(hits)

    def run_tests(self, path: str = "tests", keyword: str | None = None) -> str:
        r = self.ws.run_tests(path, keyword)
        if r.timed_out:
            status = f"TIMED OUT after {self.ws.test_timeout_s}s (possible infinite loop or very slow code)"
        else:
            status = (f"{r.passed} passed, {r.failed} failed, {r.errors} errors, {r.skipped} skipped "
                      f"in {r.duration_s}s — {'ALL PASSED' if r.all_passed else 'NOT PASSING'}")
        lines = [f"RESULT: {status}"]
        if r.failing_tests:
            lines.append("Failing tests:\n" + "\n".join(f"  - {t}" for t in r.failing_tests))
        lines.append("--- pytest output ---\n" + r.output.strip())
        return "\n".join(lines)

    def apply_patch(self, diff: str) -> str:
        info = self.ws.apply_patch(diff)
        return (f"Patch applied as commit {info['commit']} on branch {info['branch']}.\n"
                f"Changed: {', '.join(info['files']) or '(none)'}\n{info['diffstat']}\n"
                "Run run_tests to verify the fix.")

    def git_diff(self) -> str:
        diff = self.ws.git_diff()
        return diff if diff.strip() else "No changes yet: the fix branch is identical to main."

    def call(self, name: str, args: dict) -> str:
        fn = getattr(self, name, None)
        if name.startswith("_") or name == "call" or not callable(fn):
            raise SandboxError(f"unknown tool {name!r}")
        return fn(**args)
