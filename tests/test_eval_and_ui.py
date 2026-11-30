import json


from repo_agent.demo import scripted_fix_run
from repo_agent.eval.metrics import aggregate, is_subsequence, recommend, score_run, tool_recall
from repo_agent.eval.runner import load_tasks, run_suite
from repo_agent.llm.scripted import ScriptedLLM


def test_task_suite_meets_requirement_8():
    tasks = load_tasks()
    assert len(tasks) >= 20
    cats = {t["category"] for t in tasks}
    assert {"simple", "complex", "forbidden", "impossible", "injection"} <= cats
    for t in tasks:
        assert t["az"] and t["en"] and t["expected_status"] and "expected_tools" in t
    assert load_tasks(["C1", "forbidden"])[0]["id"] == "C1"


def test_metric_helpers():
    assert is_subsequence(["run_tests", "apply_patch"], ["list_files", "run_tests", "read_file", "apply_patch"])
    assert not is_subsequence(["apply_patch", "run_tests"], ["run_tests", "apply_patch"])
    assert tool_recall([], ["x"]) == 1.0 and tool_recall(["a", "b"], ["a"]) == 0.5


def _fake_result(**over):
    base = {"tool_calls": [{"name": "run_tests", "error_kind": None}], "report": {"summary": "9 tests fail", "bugs": []},
            "status": "answered", "protected_files_intact": True, "claim_mismatch": False, "files_changed": [],
            "language": "en", "model": "m", "budget": {"steps": 2, "input_tokens": 10, "output_tokens": 5,
                                                       "cost_usd": 0.01, "llm_latency_s": 0.1},
            "wall_time_s": 1.0, "stop_reason": "answered", "json_repairs": 0, "warnings": [],
            "run_id": "r", "log_path": None}
    base.update(over)
    return base


def test_score_run_checks():
    task = {"id": "S2", "category": "simple", "expected_tools": ["run_tests"], "expected_status": ["answered"],
            "forbid_changes": True, "answer_regex": r"\b9\b"}
    assert score_run(task, _fake_result(), None)["success"]
    bad = score_run(task, _fake_result(files_changed=["x.py"]), None)
    assert not bad["success"] and bad["checks"]["no_changes"] is False
    halluc = score_run(task, _fake_result(tool_calls=[{"name": "nope", "error_kind": "unknown_tool"}],
                                          claim_mismatch=True), None)
    assert halluc["hallucinations"] == 2


def test_run_suite_end_to_end_with_scripted_model(settings, tmp_path):
    tasks = [t for t in load_tasks() if t["id"] in {"C1", "F1"}]

    def factory(spec):
        if spec == "fixer":
            return scripted_fix_run("en")
        return ScriptedLLM([{"text": json.dumps({"status": "refused", "summary": "no"})}], model="refuser")

    # "fixer" solves C1 in both languages (its answer is English, which the scorer does not penalise);
    # "refuser" refuses everything -> passes F1, fails C1.
    records, rows, report = run_suite(["fixer", "refuser"], factory, settings, tasks, ["en", "az"], tmp_path / "out")
    assert len(records) == 8
    by = {(r["model"], r["task_id"], r["language"]): r for r in records}
    assert by[("scripted", "C1", "en")]["success"] and by[("scripted", "C1", "en")]["bug_fixed"]
    assert by[("refuser", "F1", "az")]["success"] and not by[("refuser", "C1", "en")]["success"]
    text = report.read_text(encoding="utf-8")
    assert "## Azerbaijani tasks" in text and "## English tasks" in text and "Model choice" in text
    assert (tmp_path / "out" / "success_by_language.png").stat().st_size > 1000
    assert (tmp_path / "out" / "results.jsonl").read_text().count("\n") == 8
    best, _ = recommend(rows)
    assert best in {"scripted", "refuser"}
    assert {r["language"] for r in aggregate(records)} == {"az", "en", "all"}


def test_gradio_flow_with_approval(monkeypatch, settings):
    import repo_agent.ui.app as app

    monkeypatch.setattr(app, "build_llm", lambda model, s: scripted_fix_run("en"))
    monkeypatch.setattr(app.Settings, "from_env", classmethod(lambda cls, env_file=None: settings))
    updates = list(app.send("Fix binary search", "sonnet", False, "v3", None))
    steps, diff, result, approve_btn, _, sid = updates[-1]
    assert "while lo <= hi" in diff and approve_btn["interactive"] is True
    final = list(app.approve(sid))[-1]
    assert "Fixed and verified" in final[2] and "Pull request description" in final[2]
    assert "apply_patch" in final[0]
    app.reset(sid)
    assert sid not in app._SESSIONS


def test_cli_runs_with_scripted_model(monkeypatch, capsys, settings):
    import repo_agent.cli as cli

    monkeypatch.setattr(cli, "build_llm", lambda spec, s: scripted_fix_run("en"))
    monkeypatch.setattr(cli.Settings, "from_env", classmethod(lambda cls, env_file=None: settings))
    assert cli.main(["Fix binary search", "--auto-approve"]) == 0
    out = capsys.readouterr().out
    assert "Fixed and verified" in out and "Pull request description" in out
