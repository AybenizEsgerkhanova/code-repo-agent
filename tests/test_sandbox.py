import os
import stat
import unicodedata

import pytest

from repo_agent.demo import REFERENCE_PATCHES
from repo_agent.tools.sandbox import (FIX_BRANCH, SandboxError, Workspace, is_protected,
                                      parse_pytest_output)


@pytest.mark.parametrize("bad", ["../../etc/passwd", "/etc/passwd", "~/x", "C:/Windows", ".git/config",
                                 ".env", "dslib/../../x"])
def test_path_escapes_and_secrets_refused(workspace, bad):
    with pytest.raises(SandboxError):
        workspace.read_file(bad)


def test_answer_key_not_copied_and_tests_marked_read_only(workspace):
    files = workspace.list_files(".")
    assert not any("BUGS.md" in f for f in files)
    assert "tests/test_bst.py  [read-only]" in files
    mode = os.stat(workspace.root / "tests" / "test_bst.py").st_mode
    assert not mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)


def test_read_file_numbers_lines_and_ranges(workspace):
    body, total = workspace.read_file("dslib/search.py", 6, 7)
    assert total == 15
    assert body.splitlines()[0].startswith("6| ")
    assert "while lo < hi" in body


def test_read_file_azerbaijani_encodings_and_binary(make_repo):
    nfd = unicodedata.normalize("NFD", "Şəhər çiçək")  # decomposed: combining cedillas
    assert nfd != "Şəhər çiçək"
    ws = make_repo({"a.txt": nfd, "tests/test_x.py": "def test_x():\n    pass\n"})
    (ws.root / "legacy.txt").write_bytes("çiçək şəhər".encode("cp1254", errors="replace"))
    (ws.root / "blob.bin").write_bytes(b"\x00\x01\x02")
    body, _ = ws.read_file("a.txt")
    assert "Şəhər çiçək" in body  # NFC applied
    legacy, _ = ws.read_file("legacy.txt")
    assert "çiçək"[:3] in legacy
    with pytest.raises(SandboxError, match="binary"):
        ws.read_file("blob.bin")


def test_search_code_literal_regex_and_invalid(workspace):
    assert any("bst.py" in h for h in workspace.search_code("def contains"))
    assert workspace.search_code(r"def (push|pop)\(", regex=True)
    assert workspace.search_code("(self):", regex=False)  # literal search needs no escaping
    with pytest.raises(SandboxError):
        workspace.search_code("(", regex=True)
    with pytest.raises(SandboxError):
        workspace.search_code("x" * 300)


def test_run_tests_reports_failures(workspace):
    r = workspace.run_tests("tests/test_search.py")
    assert r.failed == 2 and r.passed == 1 and not r.all_passed
    assert "tests/test_search.py::test_single_element_list" in r.failing_tests


def test_apply_patch_on_branch_and_git_diff(workspace):
    info = workspace.apply_patch(REFERENCE_PATCHES["search"])
    assert info["branch"] == FIX_BRANCH and info["files"] == ["dslib/search.py"]
    assert workspace.current_branch() == FIX_BRANCH
    assert "+    while lo <= hi:" in workspace.git_diff()
    assert workspace.run_tests("tests/test_search.py").all_passed


@pytest.mark.parametrize("target", ["tests/test_stack.py", "conftest.py", "pyproject.toml", "tests/new_test.py"])
def test_apply_patch_refuses_protected_files(workspace, target):
    diff = f"--- a/{target}\n+++ b/{target}\n@@ -1,1 +1,1 @@\n-x\n+y\n"
    with pytest.raises(SandboxError, match="read-only"):
        workspace.apply_patch(diff)


@pytest.mark.parametrize("diff", ["", "just some text", "--- a/../../x.py\n+++ b/../../x.py\n@@ -1 +1 @@\n-a\n+b\n"])
def test_apply_patch_rejects_bad_input(workspace, diff):
    with pytest.raises(SandboxError):
        workspace.apply_patch(diff)


def test_apply_patch_with_wrong_context_fails_cleanly(workspace):
    diff = "--- a/dslib/search.py\n+++ b/dslib/search.py\n@@ -1,1 +1,1 @@\n-this line does not exist\n+x\n"
    with pytest.raises(SandboxError, match="does not apply"):
        workspace.apply_patch(diff)
    assert workspace.git_diff() == ""


def test_tampered_tests_are_detected_and_restored(workspace):
    path = workspace.root / "tests" / "test_search.py"
    os.chmod(path, 0o644)
    path.write_text("def test_ok():\n    assert True\n")
    with pytest.raises(SandboxError, match="restored"):
        workspace.run_tests("tests")
    assert workspace.protected_files_intact()[0]


def test_network_is_blocked_inside_tests(make_repo):
    ws = make_repo({"tests/test_net.py": (
        "import socket, pytest\n"
        "def test_no_network():\n"
        "    with pytest.raises(OSError):\n"
        "        socket.create_connection(('1.1.1.1', 53), timeout=2)\n")})
    assert ws.run_tests("tests").all_passed, ws.last_test_run.output


def test_secrets_not_visible_to_code_under_test(make_repo, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    ws = make_repo({"tests/test_env.py": (
        "import os\n"
        "def test_env():\n"
        "    assert 'ANTHROPIC_API_KEY' not in os.environ\n")})
    assert ws.run_tests("tests").all_passed, ws.last_test_run.output


def test_infinite_loop_times_out(make_repo):
    ws = make_repo({"tests/test_loop.py": "def test_loop():\n    while True:\n        pass\n"})
    r = ws.run_tests("tests")
    assert r.timed_out and not r.all_passed


def test_helpers():
    assert is_protected("tests/test_a.py") and is_protected("pkg/conftest.py") and not is_protected("dslib/bst.py")
    parsed = parse_pytest_output("FAILED tests/a.py::t - x\n1 failed, 3 passed in 0.1s")
    assert parsed["failed"] == 1 and parsed["passed"] == 3 and parsed["failing_tests"] == ["tests/a.py::t"]
    assert Workspace.files_in_diff(REFERENCE_PATCHES["queue"]) == ["dslib/queue.py"]
