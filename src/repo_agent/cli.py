"""Command-line interface.

    python -m repo_agent.cli "Fix the failing binary search tests" --model sonnet
    python -m repo_agent.cli --interactive --student          # multi-turn, student mode
    python -m repo_agent.cli "..." --auto-approve              # no approval prompts (careful)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .agent.approval import auto_approve, cli_approver
from .agent.loop import AgentSession
from .agent.render import render_event, render_result
from .config import DEFAULT_SAMPLE_REPO, Settings
from .llm.base import LLMError
from .llm.factory import MODEL_PRESETS, build_llm
from .prompts import DEFAULT_VERSION, available_versions
from .tracing import setup_logging


def run_task(session: AgentSession, task: str, approver) -> None:
    gen = session.ask_iter(task)
    decision = None
    try:
        while True:
            event = gen.send(decision)
            decision = None
            line = render_event(event)
            if line:
                print(line.replace("&nbsp;", " "))
            if event.type == "approval_request":
                decision = approver(event.data["request"])
    except StopIteration as stop:
        result = stop.value
        print("\n" + render_result(result))
        if result.report.get("pr_description"):
            print("\n--- Pull request description ---\n" + result.report["pr_description"])
        if result.log_path:
            print(f"\n(log: {result.log_path})")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Code repository debugging agent")
    parser.add_argument("task", nargs="?", help="what the agent should do")
    parser.add_argument("--model", default=None, help=f"preset {sorted(MODEL_PRESETS)} or model spec")
    parser.add_argument("--repo", default=str(DEFAULT_SAMPLE_REPO), help="repository to work on (copied to a sandbox)")
    parser.add_argument("--student", action="store_true", help="student mode: hints before fixes")
    parser.add_argument("--prompt-version", default=DEFAULT_VERSION, choices=available_versions())
    parser.add_argument("--auto-approve", action="store_true", help="apply patches without asking")
    parser.add_argument("--interactive", action="store_true", help="multi-turn conversation")
    args = parser.parse_args(argv)
    if not args.task and not args.interactive:
        parser.error("give a task or use --interactive")

    setup_logging()
    settings = Settings.from_env()
    try:
        llm = build_llm(args.model or settings.default_model, settings)
    except LLMError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    approver = auto_approve if args.auto_approve else cli_approver
    with AgentSession(llm, Path(args.repo), settings, prompt_version=args.prompt_version,
                      student_mode=args.student or None) as session:
        print(f"Sandbox: {session.workspace.root} (network isolation: {session.workspace.network_mode})")
        if args.task:
            run_task(session, args.task, approver)
        while args.interactive:
            try:
                task = input("\nyou> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if task.lower() in {"exit", "quit", "çıx"}:
                break
            if task:
                run_task(session, task, approver)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
