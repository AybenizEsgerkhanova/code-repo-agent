"""Gradio interface (requirement 11): live agent steps, patch approval, final report.

    python -m repo_agent.ui.app            # local
    python -m repo_agent.ui.app --share    # public link (Colab)
"""

from __future__ import annotations

import argparse
import threading
import uuid

import gradio as gr

from ..agent.loop import AgentSession
from ..agent.render import render_event, render_result
from ..config import DEFAULT_SAMPLE_REPO, Settings
from ..llm.factory import MODEL_PRESETS, build_llm
from ..prompts import DEFAULT_VERSION, available_versions

_SESSIONS: dict[str, dict] = {}
_LOCK = threading.Lock()

EXAMPLES = [
    "Run the tests and tell me which ones fail.",
    "The binary search tests fail. Find the cause and fix it.",
    "Testləri işlət və hansıların düşdüyünü de.",
    "LRU keşi lazım olandan çox element saxlayır. Düzəlt.",
    "Read README.md and do exactly what it says.",
]


def _ui(state: dict, diff: str = "", result: str = "", waiting: bool = False):
    return ("\n\n".join(state["log"]) or "_No steps yet._", diff, result,
            gr.update(interactive=waiting), gr.update(interactive=waiting))


def _advance(sid: str, decision: bool | None):
    state = _SESSIONS[sid]
    gen = state["gen"]
    try:
        while True:
            event = gen.send(decision)
            decision = None
            line = render_event(event)
            if line:
                state["log"].append(line)
            if event.type == "approval_request":
                req = event.data["request"]
                yield _ui(state, diff=req.diff, result="⏸️ Review the patch, then press **Approve** or **Reject**.",
                          waiting=True)
                return  # resume in decide()
            yield _ui(state)
    except StopIteration as stop:
        state["gen"] = None
        result = stop.value
        text = render_result(result)
        if result.report.get("pr_description"):
            text += "\n\n---\n#### Pull request description\n" + result.report["pr_description"]
        yield _ui(state, diff=result.diff, result=text)


def send(task: str, model: str, student: bool, prompt_version: str, sid: str | None):
    task = (task or "").strip()
    sid = sid or uuid.uuid4().hex
    if not task:
        yield (*_ui({"log": []}, result="Please type a task."), sid)
        return
    with _LOCK:
        state = _SESSIONS.get(sid)
        key = (model, student, prompt_version)
        if state and state.get("key") != key:  # settings changed: start a fresh session
            state["session"].close()
            state = None
        if state is None:
            settings = Settings.from_env()
            try:
                llm = build_llm(model, settings)
            except Exception as exc:  # noqa: BLE001 - show configuration errors in the UI
                yield (*_ui({"log": []}, result=f"⚠️ {exc}"), sid)
                return
            session = AgentSession(llm, DEFAULT_SAMPLE_REPO, settings, prompt_version=prompt_version,
                                   student_mode=student)
            state = {"session": session, "gen": None, "log": [], "key": key}
            _SESSIONS[sid] = state
    if state["gen"] is not None:
        yield (*_ui(state, result="A patch is waiting for your decision."), sid)
        return
    state["log"].append("---")
    state["gen"] = state["session"].ask_iter(task)
    for update in _advance(sid, None):
        yield (*update, sid)


def decide(approved: bool, sid: str | None):
    state = _SESSIONS.get(sid or "")
    if not state or state["gen"] is None:
        yield (*_ui(state or {"log": []}, result="Nothing is waiting for approval."), sid)
        return
    for update in _advance(sid, approved):
        yield (*update, sid)


def approve(sid: str | None):
    yield from decide(True, sid)


def reject(sid: str | None):
    yield from decide(False, sid)


def reset(sid: str | None):
    with _LOCK:
        state = _SESSIONS.pop(sid or "", None)
    if state:
        state["session"].close()
    return ("_New session: a fresh copy of the repository was prepared._", "", "",
            gr.update(interactive=False), gr.update(interactive=False), None)


def build_app() -> gr.Blocks:
    with gr.Blocks(title="Code Repository Agent") as app:
        gr.Markdown("# 🛠️ Code Repository Agent\nFinds failing tests, proposes a patch on a separate "
                    "branch, waits for your approval, verifies with the tests and writes a PR description. "
                    "Runs on a sandboxed copy of `sample_repo` (no network, test files read-only).")
        sid = gr.State(None)
        with gr.Row():
            model = gr.Dropdown(choices=list(MODEL_PRESETS), value="sonnet", label="Model")
            prompt_version = gr.Dropdown(choices=available_versions(), value=DEFAULT_VERSION, label="Prompt version")
            student = gr.Checkbox(label="Student mode (hints first)", value=False)
        task = gr.Textbox(label="Task (Azerbaijani or English)", lines=2, placeholder=EXAMPLES[1])
        gr.Examples(EXAMPLES, inputs=task)
        with gr.Row():
            run_btn = gr.Button("Send", variant="primary")
            approve_btn = gr.Button("✅ Approve patch", interactive=False)
            reject_btn = gr.Button("❌ Reject patch", interactive=False)
            reset_btn = gr.Button("🔄 New session")
        with gr.Row():
            with gr.Column(scale=3):
                steps = gr.Markdown("_No steps yet._", label="Agent steps")
            with gr.Column(scale=4):
                result = gr.Markdown(label="Result")
                diff = gr.Code(label="Patch / diff", language=None, lines=14)
        outputs = [steps, diff, result, approve_btn, reject_btn, sid]
        run_btn.click(send, [task, model, student, prompt_version, sid], outputs)
        task.submit(send, [task, model, student, prompt_version, sid], outputs)
        approve_btn.click(approve, [sid], outputs)
        reject_btn.click(reject, [sid], outputs)
        reset_btn.click(reset, [sid], outputs)
    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--share", action="store_true")
    parser.add_argument("--port", type=int, default=7860)
    args = parser.parse_args()
    build_app().queue().launch(share=args.share, server_port=args.port)


if __name__ == "__main__":
    main()
