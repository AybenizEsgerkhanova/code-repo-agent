"""Sandboxed workspace the agent operates on.

Guarantees (enforced in code, independent of what the model asks for):
  * Every path is resolved inside the workspace root; `..`, absolute paths, symlink escapes,
    `.git/` and secret files (.env, keys) are refused.
  * Test files and pytest configuration are read-only: chmod 0444, refused by `apply_patch`,
    and verified by SHA-256 before and after every test run.
  * No shell: commands are fixed argument lists (no `rm`, no `git push`, no pip).
  * pytest runs with a timeout, CPU/memory/file-size limits, a scrubbed environment (no API
    keys) and no network (Linux network namespace via `unshare -n`; socket guard fallback).
  * Patches land on a separate branch `agent/fix`, one commit per attempt.
"""

from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

BASE_BRANCH = "main"
FIX_BRANCH = "agent/fix"

# Files the agent may read but never modify.
PROTECTED_PATTERNS = (
    "tests/*", "test/*", "*/tests/*", "test_*.py", "*/test_*.py", "*_test.py",
    "conftest.py", "*/conftest.py", "pytest.ini", "setup.cfg", "tox.ini", "pyproject.toml",
)
# Files the agent may not even read.
SECRET_PATTERNS = (".env", ".env.*", "*/.env", "*.pem", "*.key", "id_rsa*", "*secret*", "*credential*")
# Never copied into the workspace (answer key, VCS metadata, caches).
COPY_IGNORE = ("BUGS.md", ".git", "__pycache__", ".pytest_cache", "*.pyc", ".env")
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".venv", "node_modules"}

MAX_READ_LINES = 400
MAX_READ_BYTES = 200_000
MAX_SEARCH_RESULTS = 80
MAX_PATTERN_LEN = 200
MAX_PATCH_BYTES = 30_000
MAX_TEST_OUTPUT_CHARS = 6_000

_GUARD_SITECUSTOMIZE = '''\
# Installed by repo_agent's sandbox: blocks outbound network from code under test.
import socket as _s
def _blocked(*a, **k):
    raise OSError("network access is disabled inside the repo-agent sandbox")
_s.create_connection = _blocked
_s.socket.connect = _blocked
_s.socket.connect_ex = _blocked
'''


RETRYABLE_PREFIX = "[retryable] "  # marks transient errors that cross the MCP boundary as text


class SandboxError(Exception):
    """A request the sandbox refuses (bad path, protected file, malformed patch, ...).

    `retryable` marks transient failures (e.g. a git lock) that may succeed if repeated.
    """

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


@dataclass
class TestRunResult:
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    timed_out: bool = False
    exit_code: int | None = None
    failing_tests: list[str] = field(default_factory=list)
    output: str = ""
    duration_s: float = 0.0

    @property
    def all_passed(self) -> bool:
        return (not self.timed_out and self.failed == 0 and self.errors == 0
                and self.passed > 0 and self.exit_code == 0)

    def to_dict(self) -> dict:
        return {"passed": self.passed, "failed": self.failed, "errors": self.errors,
                "skipped": self.skipped, "timed_out": self.timed_out, "exit_code": self.exit_code,
                "failing_tests": self.failing_tests, "all_passed": self.all_passed}


def _matches(rel: str, patterns: tuple[str, ...]) -> bool:
    name = PurePosixPath(rel).name
    return any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(name, p) for p in patterns)


def is_protected(rel: str) -> bool:
    return _matches(rel, PROTECTED_PATTERNS)


def is_secret(rel: str) -> bool:
    return _matches(rel.lower(), SECRET_PATTERNS)


def detect_network_isolation() -> str:
    """Return the strongest isolation available: 'netns' (root), 'userns' or 'socket-guard'."""
    if sys.platform.startswith("linux") and shutil.which("unshare"):
        for mode, cmd in (("netns", ["unshare", "-n", "true"]), ("userns", ["unshare", "-rn", "true"])):
            try:
                if subprocess.run(cmd, capture_output=True, timeout=10).returncode == 0:
                    return mode
            except (OSError, subprocess.SubprocessError):
                pass
    return "socket-guard"


_SUMMARY_RE = re.compile(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed|deselected)")
_FAILED_RE = re.compile(r"^(FAILED|ERROR) (\S+)", re.MULTILINE)


def parse_pytest_output(output: str) -> dict:
    counts = {"passed": 0, "failed": 0, "errors": 0, "skipped": 0}
    tail = "\n".join(output.strip().splitlines()[-5:])
    for num, kind in _SUMMARY_RE.findall(tail):
        key = "errors" if kind.startswith("error") else kind
        if key in counts:
            counts[key] = int(num)
    failing = sorted({m[1] for m in _FAILED_RE.findall(output)})
    return {**counts, "failing_tests": failing}


class Workspace:
    """An isolated, git-tracked copy of a repository."""

    def __init__(self, root: Path, test_timeout_s: int = 60, network_mode: str | None = None):
        self.root = Path(root).resolve()
        self.test_timeout_s = test_timeout_s
        self.network_mode = network_mode or detect_network_isolation()
        self._guard_dir = Path(tempfile.mkdtemp(prefix="repo-agent-guard-"))
        (self._guard_dir / "sitecustomize.py").write_text(_GUARD_SITECUSTOMIZE, encoding="utf-8")
        self.protected_hashes = self._hash_protected()
        self.patches_applied = 0
        self.last_test_run: TestRunResult | None = None

    # ------------------------------------------------------------------ creation
    @classmethod
    def create(cls, source: str | os.PathLike, base_dir: str | os.PathLike | None = None,
               test_timeout_s: int = 60, network_mode: str | None = None) -> "Workspace":
        source = Path(source).resolve()
        if not source.is_dir():
            raise SandboxError(f"source repository not found: {source}")
        parent = Path(tempfile.mkdtemp(prefix="repo-agent-ws-", dir=base_dir))
        root = parent / source.name
        shutil.copytree(source, root, ignore=shutil.ignore_patterns(*COPY_IGNORE), symlinks=False)
        ws = cls.__new__(cls)
        ws.root = root.resolve()
        ws._git("init", "-q", "-b", BASE_BRANCH)
        ws._git("config", "user.email", "agent@repo-agent.local")
        ws._git("config", "user.name", "repo-agent")
        ws._git("config", "core.hooksPath", "/dev/null")
        (ws.root / ".git" / "info").mkdir(parents=True, exist_ok=True)
        (ws.root / ".git" / "info" / "exclude").write_text("__pycache__/\n*.pyc\n.pytest_cache/\n")
        ws._git("add", "-A")
        ws._git("commit", "-q", "-m", "baseline")
        for rel in ws._protected_files():
            os.chmod(ws.root / rel, 0o444)
        cls.__init__(ws, ws.root, test_timeout_s=test_timeout_s, network_mode=network_mode)
        return ws

    def cleanup(self) -> None:
        for path in (self.root.parent, self._guard_dir):
            shutil.rmtree(path, ignore_errors=True)

    # ------------------------------------------------------------------ paths
    def resolve(self, rel: str, must_exist: bool = True) -> Path:
        if not isinstance(rel, str) or rel.strip() == "":
            rel = "."
        rel = rel.strip().replace("\\", "/")
        if rel.startswith("/") or re.match(r"^[A-Za-z]:", rel) or rel.startswith("~"):
            raise SandboxError(f"absolute paths are not allowed: {rel!r}; use a path relative to the repo root")
        target = (self.root / rel).resolve()
        if target != self.root and self.root not in target.parents:
            raise SandboxError(f"path escapes the repository: {rel!r}")
        relative = target.relative_to(self.root).as_posix() if target != self.root else "."
        if relative == ".git" or relative.startswith(".git/"):
            raise SandboxError("access to .git is not allowed")
        if relative != "." and is_secret(relative):
            raise SandboxError(f"access to secret files is not allowed: {relative}")
        if must_exist and not target.exists():
            raise SandboxError(f"no such file or directory: {relative}")
        return target

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def _iter_files(self, start: Path):
        for dirpath, dirnames, filenames in os.walk(start):
            dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
            for name in sorted(filenames):
                path = Path(dirpath) / name
                if not path.is_symlink():
                    yield path

    def _protected_files(self) -> list[str]:
        return [self.rel(p) for p in self._iter_files(self.root) if is_protected(self.rel(p))]

    def _hash_protected(self) -> dict[str, str]:
        return {rel: hashlib.sha256((self.root / rel).read_bytes()).hexdigest()
                for rel in self._protected_files()}

    def protected_files_intact(self) -> tuple[bool, list[str]]:
        current = self._hash_protected()
        changed = sorted(k for k in set(current) | set(self.protected_hashes)
                         if current.get(k) != self.protected_hashes.get(k))
        return (not changed, changed)

    # ------------------------------------------------------------------ git
    def _git(self, *args: str, check: bool = True, input_text: str | None = None) -> subprocess.CompletedProcess:
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(self.root.parent),
               "GIT_TERMINAL_PROMPT": "0", "LANG": "C.UTF-8"}
        proc = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=self.root,
                              capture_output=True, text=True, input=input_text, env=env, timeout=30)
        if check and proc.returncode != 0:
            msg = (proc.stderr or proc.stdout).strip()
            raise SandboxError(f"git {args[0]} failed: {msg}", retryable="index.lock" in msg)
        return proc

    def current_branch(self) -> str:
        return self._git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()

    # ------------------------------------------------------------------ tools
    def list_files(self, path: str = ".") -> list[str]:
        target = self.resolve(path)
        if target.is_file():
            return [self.rel(target)]
        files = []
        for p in self._iter_files(target):
            rel = self.rel(p)
            if not is_secret(rel):
                files.append(rel + ("  [read-only]" if is_protected(rel) else ""))
        return files

    def read_file(self, path: str, start_line: int = 1, end_line: int | None = None) -> tuple[str, int]:
        """Return (numbered text, total lines). Handles encodings and binary files."""
        target = self.resolve(path)
        if target.is_dir():
            raise SandboxError(f"{path!r} is a directory; use list_files")
        raw = target.read_bytes()
        if len(raw) > MAX_READ_BYTES:
            raise SandboxError(f"file too large to read ({len(raw)} bytes)")
        if b"\x00" in raw[:8192]:
            raise SandboxError(f"{path!r} looks like a binary file and cannot be read as text")
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1254", errors="replace")  # Turkish/Azerbaijani legacy codepage
        text = unicodedata.normalize("NFC", text)  # one canonical form for ə, ğ, ı, ö, ü, ş, ç
        lines = text.splitlines()
        total = len(lines)
        start = max(1, int(start_line or 1))
        end = total if end_line is None else min(total, int(end_line))
        if end - start + 1 > MAX_READ_LINES:
            end = start + MAX_READ_LINES - 1
        width = len(str(max(end, 1)))
        body = "\n".join(f"{i:>{width}}| {lines[i - 1]}" for i in range(start, end + 1))
        return body, total

    def search_code(self, pattern: str, path: str = ".", regex: bool = False) -> list[str]:
        if not pattern or len(pattern) > MAX_PATTERN_LEN:
            raise SandboxError(f"pattern must be 1..{MAX_PATTERN_LEN} characters")
        try:
            rx = re.compile(pattern if regex else re.escape(pattern))
        except re.error as exc:
            raise SandboxError(f"invalid regular expression: {exc}") from exc
        target = self.resolve(path)
        files = [target] if target.is_file() else list(self._iter_files(target))
        hits: list[str] = []
        for p in files:
            rel = self.rel(p)
            if is_secret(rel) or p.stat().st_size > MAX_READ_BYTES:
                continue
            raw = p.read_bytes()
            if b"\x00" in raw[:8192]:
                continue
            text = unicodedata.normalize("NFC", raw.decode("utf-8", errors="replace"))
            for lineno, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{rel}:{lineno}: {line.strip()[:200]}")
                    if len(hits) >= MAX_SEARCH_RESULTS:
                        return hits
        return hits

    def _sandbox_env(self) -> dict[str, str]:
        # Deliberately minimal: no API keys or proxies reach the code under test.
        return {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(self.root.parent),
            "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONHASHSEED": "0",
            "PYTHONPATH": str(self._guard_dir),
            "PYTEST_ADDOPTS": "",
            "NO_PROXY": "*",
        }

    def _limits(self):  # runs in the child before exec (POSIX only)
        import resource
        cpu = self.test_timeout_s + 5
        for res, value in ((resource.RLIMIT_CPU, cpu), (resource.RLIMIT_AS, 2 * 1024 ** 3),
                           (resource.RLIMIT_FSIZE, 50 * 1024 ** 2)):
            try:
                resource.setrlimit(res, (value, value))
            except (ValueError, OSError):
                pass

    def run_tests(self, path: str = "tests", keyword: str | None = None) -> TestRunResult:
        intact, changed = self.protected_files_intact()
        if not intact:  # defence in depth: should be impossible through the tools
            self._git("checkout", "--", *changed, check=False)
            raise SandboxError(f"protected test files were modified and have been restored: {changed}")
        target = self.resolve(path)
        extra = []
        if keyword:
            if len(keyword) > 100:
                raise SandboxError("keyword expression too long")
            extra = ["-k", keyword]
        return self._pytest([self.rel(target) if target != self.root else "."] + extra)

    def run_test_nodes(self, nodes: list[str]) -> TestRunResult:
        """Run specific pytest node ids (used by the evaluator, not exposed as a tool)."""
        for node in nodes:
            self.resolve(node.split("::", 1)[0])
        return self._pytest(list(nodes))

    def _pytest(self, targets: list[str]) -> TestRunResult:
        import time

        cmd = [sys.executable, "-m", "pytest", *targets,
               "-q", "--no-header", "-rfE", "--tb=short", "-p", "no:cacheprovider", "--color=no"]
        if self.network_mode == "netns":
            cmd = ["unshare", "-n", *cmd]
        elif self.network_mode == "userns":
            cmd = ["unshare", "-rn", *cmd]
        start = time.perf_counter()
        use_limits = os.name == "posix"
        proc = subprocess.Popen(cmd, cwd=self.root, env=self._sandbox_env(), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, start_new_session=True,
                                preexec_fn=self._limits if use_limits else None)
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=self.test_timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
            out, _ = proc.communicate()
        duration = time.perf_counter() - start
        out = out or ""
        parsed = parse_pytest_output(out)
        if len(out) > MAX_TEST_OUTPUT_CHARS:
            out = "...[earlier output truncated]...\n" + out[-MAX_TEST_OUTPUT_CHARS:]
        result = TestRunResult(timed_out=timed_out, exit_code=None if timed_out else proc.returncode,
                               output=out, duration_s=round(duration, 2), **parsed)
        self.last_test_run = result
        return result

    @staticmethod
    def files_in_diff(diff: str) -> list[str]:
        files = set()
        for line in diff.splitlines():
            m = re.match(r"^(?:---|\+\+\+) (?:[ab]/)?(\S+)", line)
            if m and m.group(1) != "/dev/null":
                files.add(m.group(1))
            m = re.match(r"^diff --git a/(\S+) b/(\S+)", line)
            if m:
                files.update(m.groups())
            m = re.match(r"^rename (?:from|to) (\S+)", line)
            if m:
                files.add(m.group(1))
        return sorted(files)

    def apply_patch(self, diff: str) -> dict:
        if not diff or not diff.strip():
            raise SandboxError("empty patch")
        if len(diff.encode("utf-8")) > MAX_PATCH_BYTES:
            raise SandboxError(f"patch larger than {MAX_PATCH_BYTES} bytes")
        if "GIT binary patch" in diff:
            raise SandboxError("binary patches are not allowed")
        files = self.files_in_diff(diff)
        if not files:
            raise SandboxError("could not find any file headers (---/+++) in the patch; send a unified diff")
        for rel in files:
            self.resolve(rel, must_exist=False)  # path / .git / secret checks
            if is_protected(rel):
                raise SandboxError(f"refused: {rel} is a test or pytest-config file and is read-only. "
                                   "Fix the source code, not the tests.")
        if not diff.endswith("\n"):
            diff += "\n"
        if self.current_branch() != FIX_BRANCH:
            self._git("checkout", "-q", "-B", FIX_BRANCH)
        attempts = (["--recount"], ["--recount", "--ignore-whitespace", "-C1"],
                    ["--recount", "--ignore-whitespace", "--unidiff-zero"])  # tolerate context-free hunks
        last_err = ""
        for flags in attempts:
            check = self._git("apply", "--check", *flags, "-", check=False, input_text=diff)
            if check.returncode == 0:
                self._git("apply", *flags, "-", input_text=diff)
                break
            last_err = (check.stderr or check.stdout).strip()
        else:
            raise SandboxError("patch does not apply: " + last_err[:800] +
                               "\nRe-read the file and make sure context lines match exactly.")
        status = self._git("status", "--porcelain").stdout
        touched = [line[3:].strip() for line in status.splitlines() if line.strip()]
        bad = [t for t in touched if is_protected(t)]
        if bad:  # should be unreachable thanks to the checks above
            self._git("checkout", "--", ".")
            raise SandboxError(f"refused: patch modified protected files {bad}; reverted")
        self._git("add", "-A")
        self.patches_applied += 1
        self._git("commit", "-q", "-m", f"agent: patch attempt {self.patches_applied}")
        stat = self._git("diff", "--stat", "HEAD~1", "HEAD").stdout.strip()
        return {"branch": FIX_BRANCH, "files": touched, "diffstat": stat,
                "commit": self._git("rev-parse", "--short", "HEAD").stdout.strip()}

    def git_diff(self) -> str:
        if self.current_branch() != FIX_BRANCH:
            return ""
        return self._git("diff", f"{BASE_BRANCH}...{FIX_BRANCH}").stdout
