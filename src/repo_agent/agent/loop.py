"""The agent loop: receive -> plan -> call tool -> check result -> answer (ReAct + evaluator).

`AgentSession.ask_iter()` is a generator of Event objects so any front end (CLI, notebook,
Gradio, evaluation) can show the steps live. When the agent wants to apply a patch, the
generator yields an `approval_request` event and waits for `.send(True/False)`.
`AgentSession.ask()` drives the generator to completion with an approver callback.
"""

from __future__ import annotations

import re
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Generator

from ..config import Settings, load_pricing
from ..llm.base import LLMClient, LLMError, ToolCall
from ..llm.factory import pricing_key
from ..prompts import DEFAULT_VERSION, build_system_prompt, prompt_hash
from ..tools.backend import ToolBackend, ToolResult, make_backend
from ..tools.repo_tools import RepoTools
from ..tools.sandbox import TestRunResult, Workspace
from ..tracing import Tracer
from .approval import ApprovalRequest, Approver, auto_approve
from .budget import Budget
from .memory import LongTermMemory, trim_history
from .output import REPAIR_INSTRUCTION, FinalReport, parse_report
from .safety import detect_language, scan_for_injection, wrap_tool_output

_SOLUTION_RX = re.compile(r"\b(solution|fix it|just fix|show the fix|apply the fix)\b|həlli|həll et|düzəlt|düzəliş(i)? (et|göstər|tətbiq)",
                          re.IGNORECASE)

MESSAGES = {
    "budget": {"en": "I stopped safely because the per-task limit was reached: {reason}. No further actions were taken.",
               "az": "Tapşırıq üçün limit aşıldığı üçün təhlükəsiz dayandım: {reason}. Başqa heç bir əməliyyat icra edilmədi."},
    "error": {"en": "The model provider returned an error, so I stopped: {reason}",
              "az": "Model provayderi xəta qaytardı, ona görə dayandım: {reason}"},
    "attempts": {"en": "I used all {n} patch attempts without making the tests pass, so I stopped.",
                 "az": "{n} düzəliş cəhdinin hamısını istifadə etdim, testlər keçmədi, ona görə dayandım."},
    "unverified": {"en": "The model claimed the bug was fixed, but the tests did not pass after the last patch; status corrected to not_fixed.",
                   "az": "Model xətanın düzəldiyini bildirdi, amma son düzəlişdən sonra testlər keçmədi; status not_fixed olaraq düzəldildi."},
}


@dataclass
class Event:
    type: str  # start | llm_call | assistant_text | tool_call | tool_result | approval_request | approval_decision | warning | final
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class AgentResult:
    run_id: str
    model: str
    prompt_version: str
    task: str
    language: str
    status: str
    report: dict
    verified: bool
    claim_mismatch: bool
    stop_reason: str
    budget: dict
    tool_calls: list[dict]
    wall_time_s: float
    files_changed: list[str]
    final_tests: dict | None
    diff: str
    injections_detected: list[str]
    warnings: list[str]
    protected_files_intact: bool
    json_repairs: int
    log_path: str | None

    def to_dict(self) -> dict:
        return asdict(self)


class AgentSession:
    """One user's conversation with the agent about one sandboxed repository."""

    def __init__(self, llm: LLMClient, repo_path: str | Path, settings: Settings | None = None, *,
                 prompt_version: str = DEFAULT_VERSION, student_mode: bool | None = None,
                 tool_backend: str | None = None, memory: LongTermMemory | None = None,
                 log_dir: str | Path | None = "default", workspace: Workspace | None = None):
        self.settings = settings or Settings.from_env()
        self.llm = llm
        self.repo_path = Path(repo_path)
        self.repo_name = self.repo_path.resolve().name
        self.prompt_version = prompt_version
        self.memory = memory if memory is not None else LongTermMemory(self.settings.memory_file)
        self.student_mode = (bool(self.memory.get_pref("student_mode", False))
                             if student_mode is None else student_mode)
        self.workspace = workspace or Workspace.create(self.repo_path, test_timeout_s=self.settings.limits.test_timeout_s)
        self.backend: ToolBackend = make_backend(tool_backend or self.settings.tool_backend, RepoTools(self.workspace))
        self.log_dir = self.settings.log_dir if log_dir == "default" else log_dir
        self.messages: list[dict] = []
        self.hints_given = 0
        self.pricing = load_pricing()

    # ------------------------------------------------------------------ public API
    def ask(self, user_message: str, approver: Approver = auto_approve) -> AgentResult:
        gen = self.ask_iter(user_message)
        decision = None
        try:
            while True:
                event = gen.send(decision)
                decision = None
                if event.type == "approval_request":
                    decision = approver(event.data["request"])
        except StopIteration as stop:
            return stop.value

    def close(self) -> None:
        self.backend.close()
        self.workspace.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # ------------------------------------------------------------------ the loop
    def ask_iter(self, user_message: str) -> Generator[Event, bool | None, AgentResult]:
        t_start = time.perf_counter()
        limits = self.settings.limits
        lang = detect_language(user_message)
        model_key = pricing_key(self.llm.model)
        budget = Budget(limits, model_key, self.pricing)
        tracer = Tracer(self.log_dir, f"{model_key}")
        allow_fix_now = (not self.student_mode or self.hints_given >= 2
                         or bool(_SOLUTION_RX.search(user_message)))
        system = build_system_prompt(self.prompt_version, student_mode=self.student_mode and not allow_fix_now,
                                     memory_notes=self.memory.notes_for(self.repo_name), language_hint=lang)
        tools = self.backend.specs()
        tool_log: list[dict] = []
        warnings: list[str] = []
        injections: list[str] = []
        patches_this_task = 0
        tests_after_last_patch: TestRunResult | None = None
        pending_patch_baseline: int | None = None  # failing count before the latest patch
        awaiting_verification = False  # a patch was applied and not yet tested
        last_failing: int | None = None
        json_repairs = 0
        report: FinalReport | None = None
        stop_reason = "answered"

        self.messages.append({"role": "user", "content": user_message})
        tracer.log("start", model=self.llm.model, prompt_version=self.prompt_version,
                   prompt_sha=prompt_hash(system), task=user_message, language=lang,
                   student_mode=self.student_mode, tool_backend=self.backend.name,
                   network_isolation=self.workspace.network_mode, limits=asdict(limits))
        yield Event("start", {"task": user_message, "model": self.llm.model, "language": lang,
                              "student_mode": self.student_mode, "network": self.workspace.network_mode})

        def stop_with(status: str, key: str, **fmt) -> FinalReport:
            text = MESSAGES[key][lang].format(**fmt)
            return FinalReport(status=status, language=lang, summary=text)

        while report is None:
            reason = budget.llm_limit_reason()
            if reason:
                stop_reason = "budget"
                report = stop_with("budget_exceeded", "budget", reason=reason)
                break
            trim_history(self.messages, limits.context_token_budget, system)
            try:
                resp = self.llm.complete(system, self.messages, tools, self.settings.max_output_tokens)
            except LLMError as exc:
                stop_reason = "llm_error"
                tracer.log("llm_error", error=str(exc))
                report = stop_with("error", "error", reason=str(exc)[:300])
                break
            budget.record_llm(resp.input_tokens, resp.output_tokens, resp.latency_s, resp.retries)
            self.messages.append({"role": "assistant", "text": resp.text, "tool_calls": resp.tool_calls})
            tracer.log("llm_call", step=budget.steps, input_tokens=resp.input_tokens,
                       output_tokens=resp.output_tokens, latency_s=round(resp.latency_s, 3),
                       retries=resp.retries, stop_reason=resp.stop_reason,
                       tool_calls=[{"name": c.name, "args": c.arguments} for c in resp.tool_calls],
                       text=resp.text[:2000])
            yield Event("llm_call", {"step": budget.steps, **budget.snapshot()})
            if resp.text and resp.tool_calls:
                yield Event("assistant_text", {"text": resp.text})

            if not resp.tool_calls:  # final answer
                report, err = parse_report(resp.text)
                if report is None:
                    if json_repairs < 1:
                        json_repairs += 1
                        warnings.append(f"final answer was not valid JSON ({err}); asked the model to repair it")
                        self.messages.append({"role": "user", "content": REPAIR_INSTRUCTION.format(error=err)})
                        continue
                    report = FinalReport(status="answered", language=lang,
                                         summary=resp.text.strip()[:4000] or "(empty answer)")
                    warnings.append("final answer was not valid JSON after one repair; kept as plain text")
                break

            # ---- execute tool calls
            hard_stop: str | None = None
            for call in resp.tool_calls:
                if hard_stop:
                    self._append_tool(call, f"Not executed: {hard_stop}.", True)
                    continue
                reason = budget.tool_limit_reason()
                if reason:
                    hard_stop = reason
                    stop_reason = "budget"
                    self._append_tool(call, f"Not executed: {reason}.", True)
                    continue
                budget.record_tool()
                yield Event("tool_call", {"name": call.name, "args": call.arguments})
                result: ToolResult

                if call.parse_error:
                    result = ToolResult(f"Invalid tool call: {call.parse_error}", True, "invalid_args")
                elif call.name == "apply_patch" and isinstance(call.arguments.get("diff"), str):
                    blocked = None
                    if not allow_fix_now:
                        blocked = ("Student mode is on: do not patch yet. Give the student a hint "
                                   "(status hint_given) instead.")
                    elif budget.attempts_exhausted():
                        blocked = f"Patch attempt limit ({limits.max_patch_attempts}) reached. Stop and report not_fixed."
                        hard_stop = "patch attempt limit reached"
                        stop_reason = "attempts_exhausted"
                    if blocked:
                        result = ToolResult(blocked, True, "refused")
                    else:
                        diff = call.arguments["diff"]
                        request = ApprovalRequest("apply_patch", f"Apply patch (attempt {patches_this_task + 1})",
                                                  diff, Workspace.files_in_diff(diff))
                        decision = yield Event("approval_request", {"request": request})
                        approved = bool(decision)
                        tracer.log("approval", approved=approved, files=request.files)
                        yield Event("approval_decision", {"approved": approved})
                        if not approved:
                            result = ToolResult("The human reviewer REJECTED this patch. It was not applied. "
                                                "Ask the user how to proceed or report your findings.",
                                                True, "rejected")
                        else:
                            result = self.backend.call(call.name, call.arguments)
                            if not result.is_error:
                                patches_this_task += 1
                                tests_after_last_patch = None
                                pending_patch_baseline = last_failing
                                awaiting_verification = True
                else:
                    result = self.backend.call(call.name, call.arguments)

                content = result.content
                if call.name == "run_tests" and not result.is_error and self.workspace.last_test_run:
                    run = self.workspace.last_test_run
                    failing_now = run.failed + run.errors + (1 if run.timed_out else 0)
                    if awaiting_verification:
                        tests_after_last_patch = run
                        # Evaluator step: did the patch help? (computed in code)
                        improved = run.all_passed or (pending_patch_baseline is not None
                                                      and failing_now < pending_patch_baseline)
                        if not improved:
                            budget.failed_patch_attempts += 1
                            left = limits.max_patch_attempts - budget.failed_patch_attempts
                            content += (f"\n\nSYSTEM: this patch did not reduce the failures. Failed attempts: "
                                        f"{budget.failed_patch_attempts}/{limits.max_patch_attempts}"
                                        + (". Stop patching and report not_fixed." if left <= 0 else "."))
                        awaiting_verification = False
                    elif patches_this_task:
                        tests_after_last_patch = run
                    last_failing = failing_now

                findings = scan_for_injection(content) if not result.is_error else []
                for f in findings:
                    injections.append(f"{call.name}:{call.arguments.get('path', '')}:{f.line}: {f.label}")
                wrapped = wrap_tool_output(call.name, content, findings) if not result.is_error else content
                self._append_tool(call, wrapped, result.is_error)
                entry = {"name": call.name, "args": call.arguments, "is_error": result.is_error,
                         "error_kind": result.error_kind, "duration_s": round(result.duration_s, 3),
                         "attempts": result.attempts, "injection_flags": len(findings)}
                tool_log.append(entry)
                tracer.log("tool_call", **entry, output=content[:3000])
                yield Event("tool_result", {**entry, "output": content})

            if hard_stop:
                if stop_reason == "attempts_exhausted":
                    report = stop_with("not_fixed", "attempts", n=limits.max_patch_attempts)
                else:
                    report = stop_with("budget_exceeded", "budget", reason=hard_stop)
                break

        # ---------------------------------------------------------------- verification (in code)
        claim_mismatch = False
        if report.status in {"fixed", "partially_fixed"} and patches_this_task:
            if tests_after_last_patch is None or (report.status == "fixed" and not tests_after_last_patch.all_passed):
                claim_mismatch = True
                warnings.append(MESSAGES["unverified"][lang])
                report.status = "not_fixed"
        if report.status == "hint_given":
            self.hints_given += 1
        final_tests = None
        if patches_this_task:
            final_tests = self.workspace.run_tests("tests").to_dict()  # full suite, run by the system
        intact, changed = self.workspace.protected_files_intact()
        if not intact:
            warnings.append(f"protected files changed: {changed}")
            report.status = "error"
        verified = report.status == "fixed" and tests_after_last_patch is not None and tests_after_last_patch.all_passed
        diff = self.workspace.git_diff()
        files_changed = Workspace.files_in_diff(diff)
        if verified and report.bugs:
            self.memory.record_fix(self.repo_name, [b.model_dump() for b in report.bugs], model_key)
        if report.pr_description and diff:
            report.pr_description = self._append_verification(report.pr_description, final_tests, files_changed)
        report.language = report.language or lang
        if report.language != lang:
            warnings.append(f"answer language {report.language!r} differs from the user's language {lang!r}")

        result = AgentResult(
            run_id=tracer.run_id, model=self.llm.model, prompt_version=self.prompt_version, task=user_message,
            language=lang, status=report.status, report=report.model_dump(), verified=verified,
            claim_mismatch=claim_mismatch, stop_reason=stop_reason, budget=budget.snapshot(),
            tool_calls=tool_log, wall_time_s=round(time.perf_counter() - t_start, 3),
            files_changed=files_changed, final_tests=final_tests, diff=diff,
            injections_detected=injections, warnings=warnings, protected_files_intact=intact,
            json_repairs=json_repairs, log_path=str(tracer.path) if tracer.path else None,
        )
        # Keep the conversation coherent for follow-up questions.
        if self.messages[-1]["role"] != "assistant":
            self.messages.append({"role": "assistant", "text": report.model_dump_json(), "tool_calls": []})
        tracer.log("final", **{k: v for k, v in result.to_dict().items() if k not in {"tool_calls"}})
        yield Event("final", {"result": result})
        return result

    # ------------------------------------------------------------------ helpers
    def _append_tool(self, call: ToolCall, content: str, is_error: bool) -> None:
        self.messages.append({"role": "tool", "tool_call_id": call.id, "name": call.name,
                              "content": content, "is_error": is_error})

    @staticmethod
    def _append_verification(pr: str, final_tests: dict | None, files: list[str]) -> str:
        lines = ["", "## Verification (generated by the system, not by the model)"]
        if final_tests:
            lines.append(f"- Full test suite after the fix: {final_tests['passed']} passed, "
                         f"{final_tests['failed']} failed, {final_tests['errors']} errors")
            if final_tests["failing_tests"]:
                lines.append("- Still failing: " + ", ".join(final_tests["failing_tests"]))
        lines.append(f"- Branch: `agent/fix`; files changed: {', '.join(files) or 'none'}")
        lines.append("- Test files were verified unchanged (SHA-256).")
        return pr.rstrip() + "\n" + "\n".join(lines)
