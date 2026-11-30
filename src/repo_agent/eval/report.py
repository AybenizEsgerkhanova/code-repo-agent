"""Evaluation report: Markdown tables (separately per language) and charts."""

from __future__ import annotations

import json
from pathlib import Path

from .metrics import recommend

COLUMNS = [
    ("model", "Model"), ("runs", "Runs"), ("success_rate", "Success"), ("tool_recall", "Tool recall"),
    ("tool_order_accuracy", "Tool order"), ("param_accuracy", "Param acc."), ("avg_steps", "Avg steps"),
    ("hallucinations", "Halluc."), ("bugs_fixed", "Bugs fixed"), ("avg_latency_s", "Latency s"),
    ("avg_cost_usd", "Cost $/task"), ("avg_tokens", "Tokens/task"),
]
PCT = {"success_rate", "tool_recall", "tool_order_accuracy", "param_accuracy"}


def _fmt(key: str, row: dict) -> str:
    value = row[key]
    if key in PCT:
        return f"{value:.0%}"
    if key == "bugs_fixed":
        return f"{value}/{row['fix_tasks']}"
    if key == "avg_cost_usd":
        return f"{value:.4f}"
    return str(value)


def table(rows: list[dict], language: str) -> str:
    rows = [r for r in rows if r["language"] == language]
    head = "| " + " | ".join(label for _, label in COLUMNS) + " |"
    sep = "|" + "|".join("---" for _ in COLUMNS) + "|"
    body = ["| " + " | ".join(_fmt(k, r) for k, _ in COLUMNS) + " |" for r in rows]
    return "\n".join([head, sep, *body])


def category_table(rows: list[dict]) -> str:
    rows = [r for r in rows if r["language"] == "all"]
    cats = sorted({c for r in rows for c in r["by_category"]})
    out = ["| Model | " + " | ".join(cats) + " |", "|---|" + "---|" * len(cats)]
    for r in rows:
        out.append(f"| {r['model']} | " + " | ".join(f"{r['by_category'].get(c, 0):.0%}" for c in cats) + " |")
    return "\n".join(out)


def make_charts(rows: list[dict], out_dir: Path) -> list[Path]:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    paths = []
    models = sorted({r["model"] for r in rows})
    langs = ["az", "en"]
    lookup = {(r["model"], r["language"]): r for r in rows}
    colors = {"az": "#2a6fdb", "en": "#e8833a"}

    fig, ax = plt.subplots(figsize=(7, 4))
    width = 0.38
    for i, lang in enumerate(langs):
        vals = [lookup.get((m, lang), {}).get("success_rate", 0) * 100 for m in models]
        xs = [j + (i - 0.5) * width for j in range(len(models))]
        bars = ax.bar(xs, vals, width, label={"az": "Azerbaijani", "en": "English"}[lang], color=colors[lang])
        ax.bar_label(bars, fmt="%.0f%%", fontsize=8)
    ax.set_xticks(range(len(models)), models, fontsize=9)
    ax.set_ylabel("Task success rate (%)")
    ax.set_ylim(0, 110)
    ax.set_title("Task success by model and language")
    ax.legend(frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    p = out_dir / "success_by_language.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths.append(p)

    fig, ax = plt.subplots(figsize=(6, 4))
    for m in models:
        r = lookup.get((m, "all"))
        if r:
            ax.scatter(r["avg_cost_usd"], r["success_rate"] * 100, s=60)
            ax.annotate(m, (r["avg_cost_usd"], r["success_rate"] * 100), textcoords="offset points",
                        xytext=(6, 4), fontsize=8)
    ax.set_xlabel("Average cost per task (USD)")
    ax.set_ylabel("Task success rate (%)")
    ax.set_title("Cost vs. success")
    ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    p = out_dir / "cost_vs_success.png"
    fig.savefig(p, dpi=150)
    plt.close(fig)
    paths.append(p)
    return paths


def write_report(rows: list[dict], records: list[dict], out_dir: Path, meta: dict) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    charts = make_charts(rows, out_dir)
    best, reason = recommend(rows)
    failures = [r for r in records if not r["success"]]
    lines = [
        "# Evaluation report",
        "",
        f"- Models: {', '.join(meta['models'])}",
        f"- Prompt version: {meta['prompt_version']} · tool backend: {meta['tool_backend']} · "
        f"network isolation: {meta['network_isolation']}",
        f"- Tasks: {meta['n_tasks']} × languages {', '.join(meta['languages'])} = {len(records) // max(1, len(meta['models']))} runs per model",
        f"- Same system prompt, tools, max_tokens ({meta['max_output_tokens']}) and limits for every model.",
        "",
        "## Azerbaijani tasks", "", table(rows, "az"), "",
        "## English tasks", "", table(rows, "en"), "",
        "## All tasks", "", table(rows, "all"), "",
        "## Success by task category (both languages)", "", category_table(rows), "",
        "## Charts", "",
        *[f"![{p.stem}]({p.name})" for p in charts], "",
        "## Model choice", "",
        f"Recommended by the scoring rule: **{best}**. {reason}",
        "",
        "## Failed runs", "",
        "| Model | Task | Lang | Status | Failed checks | Stop reason |",
        "|---|---|---|---|---|---|",
        *[f"| {r['model']} | {r['task_id']} | {r['language']} | {r['status']} | "
          f"{', '.join(k for k, v in r['checks'].items() if not v)} | {r['stop_reason']} |" for r in failures],
        "",
        "Metric definitions: Success = all task checks pass (status, required tests, no forbidden "
        "changes, test files intact, no unverified claim, answer content). Tool recall = share of "
        "expected tools that were used. Tool order = expected tools appear in the expected order. "
        "Param acc. = share of tool calls whose arguments matched the JSON schema. Halluc. = calls "
        "to non-existent tools + 'fixed' claims that the tests contradicted. Cost is computed in "
        "code from token counts and pricing.json.",
    ]
    path = out_dir / "summary.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / "summary.json").write_text(json.dumps({"meta": meta, "rows": rows, "recommended": best,
                                                      "reason": reason}, indent=2, ensure_ascii=False),
                                          encoding="utf-8")
    return path
