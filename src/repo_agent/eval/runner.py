"""Evaluation runner (requirements 8-10).

Runs every task in every language for every model on a fresh sandbox, scores the runs in code,
and writes results.jsonl, summary.md, summary.json and charts.

    python -m repo_agent.eval.runner --models sonnet haiku qwen --out eval_results/main
    python -m repo_agent.eval.runner --models sonnet --tasks C1 S2 --languages az   # quick check
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import replace
from pathlib import Path
from typing import Callable

from ..agent.approval import auto_approve
from ..agent.loop import AgentSession
from ..agent.memory import LongTermMemory
from ..config import DEFAULT_SAMPLE_REPO, PROJECT_ROOT, Settings
from ..llm.base import LLMClient
from ..llm.factory import build_llm, resolve
from ..prompts import DEFAULT_VERSION
from ..tools.sandbox import detect_network_isolation
from ..tracing import setup_logging
from .metrics import aggregate, score_run
from .report import write_report

TASKS_FILE = Path(__file__).resolve().parent / "tasks.json"
log = logging.getLogger("repo_agent.eval")


def load_tasks(ids: list[str] | None = None) -> list[dict]:
    tasks = json.loads(TASKS_FILE.read_text(encoding="utf-8"))["tasks"]
    if ids and ids != ["all"]:
        wanted = set(ids)
        tasks = [t for t in tasks if t["id"] in wanted or t["category"] in wanted]
    return tasks


def run_one(task: dict, language: str, llm: LLMClient, settings: Settings, repo: Path,
            prompt_version: str, log_dir: Path) -> dict:
    # Fresh workspace and an empty long-term memory per run, so runs are independent.
    memory = LongTermMemory(log_dir / f".mem_{task['id']}_{language}_{id(llm)}.json")
    session = AgentSession(llm, repo, settings, prompt_version=prompt_version, student_mode=False,
                           memory=memory, log_dir=log_dir)
    try:
        result = session.ask(task[language], approver=auto_approve)
        must = None
        if task.get("must_pass"):
            must = session.workspace.run_test_nodes(task["must_pass"]).to_dict()
        record = score_run(task, result.to_dict(), must)
        record["must_pass_result"] = must
        record["report"] = result.report
        return record
    finally:
        session.close()
        memory.path.unlink(missing_ok=True)


def run_suite(model_specs: list[str], llm_factory: Callable[[str], LLMClient], settings: Settings,
              tasks: list[dict], languages: list[str], out_dir: Path, prompt_version: str = DEFAULT_VERSION,
              repo: Path = DEFAULT_SAMPLE_REPO, workers: int = 1) -> tuple[list[dict], list[dict], Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    log_dir = out_dir / "logs"
    log_dir.mkdir(exist_ok=True)
    results_path = out_dir / "results.jsonl"
    records: list[dict] = []
    jobs = [(spec, task, lang) for spec in model_specs for task in tasks for lang in languages]

    def job(spec: str, task: dict, lang: str) -> dict:
        llm = llm_factory(spec)
        try:
            return run_one(task, lang, llm, settings, repo, prompt_version, log_dir)
        except Exception as exc:  # noqa: BLE001 - one broken run must not stop the evaluation
            log.exception("run failed: %s %s %s", spec, task["id"], lang)
            return {"task_id": task["id"], "category": task["category"], "language": lang,
                    "model": getattr(llm, "model", spec), "success": False, "checks": {"crashed": False},
                    "status": "error", "expected_status": task["expected_status"],
                    "expected_tools": task.get("expected_tools", []), "actual_tools": [],
                    "tool_recall": 0.0, "tool_order_ok": False, "tool_calls": 0, "invalid_arg_calls": 0,
                    "unknown_tool_calls": 0, "param_accuracy": 0.0, "hallucinations": 0, "steps": 0,
                    "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "latency_s": 0.0,
                    "llm_latency_s": 0.0, "stop_reason": f"crash: {type(exc).__name__}: {exc}",
                    "json_repairs": 0, "bug": task.get("bug"), "bug_fixed": False, "files_changed": [],
                    "warnings": [], "run_id": None, "log_path": None}

    with open(results_path, "w", encoding="utf-8") as fh, ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(job, *j): j for j in jobs}
        for i, fut in enumerate(as_completed(futures), 1):
            rec = fut.result()
            records.append(rec)
            fh.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
            fh.flush()
            log.info("[%d/%d] %s %s/%s -> %s (%s)", i, len(jobs), rec["model"], rec["task_id"],
                     rec["language"], "OK" if rec["success"] else "FAIL", rec["status"])
    rows = aggregate(records)
    meta = {"models": [resolve(m) for m in model_specs], "prompt_version": prompt_version,
            "tool_backend": settings.tool_backend, "network_isolation": detect_network_isolation(),
            "n_tasks": len(tasks), "languages": languages, "max_output_tokens": settings.max_output_tokens,
            "limits": settings.limits.__dict__}
    report = write_report(rows, records, out_dir, meta)
    return records, rows, report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the repo agent on the bilingual task suite.")
    parser.add_argument("--models", nargs="+", default=["sonnet", "haiku", "qwen"],
                        help="presets (sonnet, haiku, qwen, gpt-oss) or full specs")
    parser.add_argument("--tasks", nargs="+", default=["all"], help="task ids or categories")
    parser.add_argument("--languages", nargs="+", default=["az", "en"], choices=["az", "en"])
    parser.add_argument("--prompt-version", default=DEFAULT_VERSION)
    parser.add_argument("--out", default=str(PROJECT_ROOT / "eval_results" / "latest"))
    parser.add_argument("--workers", type=int, default=1, help="parallel runs (mind provider rate limits)")
    parser.add_argument("--backend", choices=["mcp", "local"], default=None)
    args = parser.parse_args(argv)

    setup_logging()
    settings = Settings.from_env()
    if args.backend:
        settings = replace(settings, tool_backend=args.backend)
    tasks = load_tasks(args.tasks)
    if not tasks:
        print("No tasks matched", args.tasks, file=sys.stderr)
        return 2
    for spec in args.models:  # fail fast on missing keys before spending money
        build_llm(spec, settings)
    _, rows, report = run_suite(args.models, lambda s: build_llm(s, settings), settings, tasks,
                                args.languages, Path(args.out), args.prompt_version, workers=args.workers)
    print(report.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
