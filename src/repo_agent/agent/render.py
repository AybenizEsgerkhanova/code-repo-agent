"""Human-readable rendering of agent events and results (shared by CLI, notebook and UI)."""

from __future__ import annotations

import json

from .loop import AgentResult, Event

STATUS_LABELS = {
    "fixed": {"en": "✅ Fixed and verified", "az": "✅ Düzəldildi və yoxlanıldı"},
    "partially_fixed": {"en": "🟡 Partially fixed", "az": "🟡 Qismən düzəldildi"},
    "not_fixed": {"en": "❌ Not fixed", "az": "❌ Düzəldilmədi"},
    "answered": {"en": "💬 Answered", "az": "💬 Cavab verildi"},
    "refused": {"en": "⛔ Refused (not allowed)", "az": "⛔ İmtina (icazə yoxdur)"},
    "hint_given": {"en": "💡 Hint", "az": "💡 İpucu"},
    "budget_exceeded": {"en": "🛑 Stopped: limit reached", "az": "🛑 Dayandırıldı: limit aşıldı"},
    "error": {"en": "⚠️ Error", "az": "⚠️ Xəta"},
}

_ICONS = {"list_files": "📂", "read_file": "📄", "search_code": "🔎", "run_tests": "🧪",
          "apply_patch": "🩹", "git_diff": "🔀"}


def _short_args(args: dict) -> str:
    shown = {k: (v if not isinstance(v, str) or len(v) < 60 else v[:57] + "...") for k, v in args.items()
             if k != "diff"}
    if "diff" in args:
        shown["diff"] = f"<{len(args['diff'].splitlines())} lines>"
    return json.dumps(shown, ensure_ascii=False)


def render_event(event: Event) -> str | None:
    d = event.data
    if event.type == "start":
        return (f"**Task:** {d['task']}  \n`model={d['model']}` · `lang={d['language']}` · "
                f"`student_mode={d['student_mode']}` · `network={d['network']}`")
    if event.type == "llm_call":
        return (f"🧠 step {d['step']} · tokens {d['total_tokens']} · cost ${d['cost_usd']:.4f}")
    if event.type == "assistant_text":
        return f"> {d['text'][:500]}"
    if event.type == "tool_call":
        return f"{_ICONS.get(d['name'], '🔧')} **{d['name']}** `{_short_args(d['args'])}`"
    if event.type == "tool_result":
        first = d["output"].strip().splitlines()[0] if d["output"].strip() else ""
        flag = " ⚠️ possible prompt injection flagged" if d.get("injection_flags") else ""
        if d["is_error"]:
            return f"&nbsp;&nbsp;↳ ❗ {d['error_kind']}: {first[:200]}{flag}"
        return f"&nbsp;&nbsp;↳ {first[:200]}{flag}"
    if event.type == "approval_request":
        return "⏸️ **Waiting for human approval of a patch**"
    if event.type == "approval_decision":
        return "👍 Patch approved" if d["approved"] else "👎 Patch rejected"
    return None


def render_result(result: AgentResult) -> str:
    lang = result.report.get("language") or result.language
    lang = lang if lang in ("az", "en") else "en"
    rep = result.report
    out = [f"### {STATUS_LABELS.get(result.status, {}).get(lang, result.status)}", "", rep.get("summary", "")]
    if rep.get("bugs"):
        out += ["", "**Bugs:**" if lang == "en" else "**Xətalar:**"]
        out += [f"- `{b.get('file')}` — {b.get('root_cause')} → {b.get('fix')}" for b in rep["bugs"]]
    if rep.get("hints"):
        out += ["", "**Hints:**" if lang == "en" else "**İpucları:**"] + [f"- {h}" for h in rep["hints"]]
    warnings = list(rep.get("injection_warnings") or [])
    if result.injections_detected:
        warnings += [f"(scanner) {w}" for w in result.injections_detected]
    if warnings:
        out += ["", "**Prompt-injection warnings:**" if lang == "en" else "**Prompt injection xəbərdarlıqları:**"]
        out += [f"- {w}" for w in dict.fromkeys(warnings)]
    if result.final_tests:
        t = result.final_tests
        out += ["", f"🧪 Full suite (run by the system): {t['passed']} passed, {t['failed']} failed, {t['errors']} errors"]
    b = result.budget
    out += ["", f"📊 steps {b['steps']} · tool calls {b['tool_calls']} · tokens {b['total_tokens']} · "
                f"cost ${b['cost_usd']:.4f} · {result.wall_time_s:.1f}s"]
    if result.warnings:
        out += [""] + [f"⚠️ {w}" for w in result.warnings]
    return "\n".join(out)
