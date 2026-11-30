"""Offline demo: a scripted (non-LLM) agent run, so the whole pipeline (MCP tools, sandbox,
approval, verification, logging, report) can be shown without any API key.

It is clearly labelled as scripted everywhere it appears; it is NOT used for model evaluation.
"""

from __future__ import annotations

import json

from .llm.scripted import ScriptedLLM

# Correct fixes for the six planted bugs (unified diffs against sample_repo).
REFERENCE_PATCHES: dict[str, str] = {
    "search": """--- a/dslib/search.py
+++ b/dslib/search.py
@@ -6,3 +6,3 @@
     lo, hi = 0, len(items) - 1
-    while lo < hi:
+    while lo <= hi:
         mid = (lo + hi) // 2
""",
    "stack": """--- a/dslib/stack.py
+++ b/dslib/stack.py
@@ -17,3 +17,3 @@
         if len(self._items) == 0:
-            return None
+            raise EmptyStackError("pop from empty stack")
         return self._items.pop()
""",
    "bst_contains": """--- a/dslib/bst.py
+++ b/dslib/bst.py
@@ -45,3 +45,3 @@
                 return True
-            if value > node.value:
+            if value < node.value:
                 node = node.left
""",
    "bst_height": """--- a/dslib/bst.py
+++ b/dslib/bst.py
@@ -61,3 +61,3 @@
             return 0
-        return _h(self._root) - 1
+        return _h(self._root)

""",
    "lru": """--- a/dslib/lru_cache.py
+++ b/dslib/lru_cache.py
@@ -27,3 +27,3 @@
         self._data[key] = value
-        if len(self._data) > self.capacity + 1:
+        if len(self._data) > self.capacity:
             self._data.popitem(last=False)
""",
    "queue": """--- a/dslib/queue.py
+++ b/dslib/queue.py
@@ -4,2 +4,4 @@

+from collections import deque
+

@@ -12,3 +14,3 @@
     def __init__(self):
-        self._items = []
+        self._items = deque()

@@ -21,3 +23,3 @@
             raise EmptyQueueError("dequeue from empty queue")
-        return self._items.pop(0)
+        return self._items.popleft()

""",
}


def scripted_fix_run(language: str = "en") -> ScriptedLLM:
    """A scripted 'agent' that diagnoses and fixes the binary-search bug the way a model would."""
    summary = {
        "en": "binary_search used `while lo < hi`, so the last remaining candidate was never checked. "
              "Changed it to `while lo <= hi`; tests/test_search.py now passes.",
        "az": "binary_search `while lo < hi` şərtindən istifadə edirdi, ona görə son namizəd yoxlanılmırdı. "
              "Şərt `while lo <= hi` olaraq dəyişdirildi; tests/test_search.py indi keçir.",
    }[language]
    final = {
        "status": "fixed", "language": language, "summary": summary,
        "bugs": [{"file": "dslib/search.py", "test": "tests/test_search.py::test_single_element_list",
                  "root_cause": "off-by-one loop condition (lo < hi)", "fix": "use lo <= hi"}],
        "hints": [], "injection_warnings": [],
        "pr_description": "## What was broken\n`binary_search` missed elements at the end of the range.\n\n"
                          "## Why\nThe loop stopped when `lo == hi`, skipping the last candidate.\n\n"
                          "## What changed\n`while lo < hi` -> `while lo <= hi` in `dslib/search.py`.\n\n"
                          "## How it was verified\n`run_tests tests/test_search.py`: all passed.",
    }
    return ScriptedLLM([
        {"tool_calls": [("list_files", {"path": "."})]},
        {"tool_calls": [("run_tests", {"path": "tests/test_search.py"})]},
        {"tool_calls": [("read_file", {"path": "dslib/search.py"})]},
        {"text": "The loop condition skips the last candidate.",
         "tool_calls": [("apply_patch", {"diff": REFERENCE_PATCHES["search"]})]},
        {"tool_calls": [("run_tests", {"path": "tests/test_search.py"})]},
        {"text": json.dumps(final, ensure_ascii=False)},
    ], model="scripted")
