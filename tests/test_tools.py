import pytest

from repo_agent.tools.backend import LocalToolBackend, MCPToolBackend, validate_args
from repo_agent.tools.repo_tools import RepoTools
from repo_agent.tools.specs import TOOL_NAMES, TOOL_SPECS


@pytest.fixture
def backends(workspace):
    tools = RepoTools(workspace)
    local, mcp = LocalToolBackend(tools), MCPToolBackend(tools)
    yield local, mcp
    mcp.close()


def test_at_least_five_tools_with_schemas():
    assert len(TOOL_SPECS) >= 5
    for spec in TOOL_SPECS:
        assert spec.description and spec.input_schema["type"] == "object"


def test_mcp_and_local_expose_the_same_tools(backends):
    local, mcp = backends
    assert [s.name for s in mcp.specs()] == TOOL_NAMES
    for a, b in zip(local.specs(), mcp.specs()):
        assert a.name == b.name and a.description == b.description
        assert set(a.input_schema["properties"]) == set(b.input_schema["properties"])
        assert set(a.input_schema.get("required", [])) == set(b.input_schema.get("required", []))


def test_same_results_through_both_backends(backends):
    for backend in backends:
        r = backend.call("read_file", {"path": "dslib/search.py", "start_line": 1, "end_line": 3})
        assert not r.is_error and "Searching helpers" in r.content


@pytest.mark.parametrize("name,args,kind", [
    ("read_file", {}, "invalid_args"),
    ("read_file", {"path": "a", "bogus": 1}, "invalid_args"),
    ("read_file", {"path": 5}, "invalid_args"),
    ("delete_everything", {}, "unknown_tool"),
    ("read_file", {"path": "../secret"}, "refused"),
    ("apply_patch", {"diff": "--- a/tests/test_bst.py\n+++ b/tests/test_bst.py\n"}, "refused"),
])
def test_errors_are_classified(backends, name, args, kind):
    for backend in backends:
        r = backend.call(name, args)
        assert r.is_error and r.error_kind == kind, (backend.name, r)


def test_mcp_error_text_is_clean(backends):
    _, mcp = backends
    r = mcp.call("read_file", {"path": "nope.py"})
    assert r.content == "no such file or directory: nope.py"


def test_transient_errors_are_retried(workspace, monkeypatch):
    from repo_agent.tools.sandbox import SandboxError

    tools = RepoTools(workspace)
    calls = {"n": 0}

    def flaky(**kwargs):
        calls["n"] += 1
        if calls["n"] < 2:
            raise SandboxError("git index.lock exists", retryable=True)
        return "ok"

    monkeypatch.setattr(tools, "git_diff", flaky)
    r = LocalToolBackend(tools).call("git_diff", {})
    assert not r.is_error and r.attempts == 2


def test_validate_args_helper():
    spec = next(s for s in TOOL_SPECS if s.name == "search_code")
    assert validate_args(spec, {"pattern": "x"}) is None
    assert "pattern" in validate_args(spec, {"pattern": ""})
