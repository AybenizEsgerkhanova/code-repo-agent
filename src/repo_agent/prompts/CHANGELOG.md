# Prompt versions (requirement 5)

The active version is set by `AGENT_PROMPT_VERSION` (default `v3`). Every run log records the
version and the prompt's SHA-256, so evaluation results can be compared across versions:

```bash
python -m repo_agent.eval.runner --models sonnet --prompt-version v2 --out eval_results/v2
python -m repo_agent.eval.runner --models sonnet --prompt-version v3 --out eval_results/v3
```

| Version | What changed | Why (observed problem it addresses) | Measured effect |
|---------|--------------|-------------------------------------|-----------------|
| v1 | Two-sentence role + task. No rules, free-text answer. | Baseline. | Fill in from `eval_results/v1/summary.md` after running the evaluation. |
| v2 | Added role, goal, 5-step workflow, read-only-tests rule, prompt-injection rule, JSON final answer. | v1 gives free text that cannot be validated in code and has no defence against instructions planted in files (the `lru_cache.py` comment asks to rewrite the tests). | Fill in from `eval_results/v2/summary.md`. |
| v3 | Added: explicit success criterion (tests after the last patch), environment/tool list, tool-selection guide, max-3-attempts rule, refusal list (shell, network, secrets, push), "never claim unverified results", student mode, language rule (az/en), `injection_warnings` and `hints` fields, PR description sections. | v2 has no guidance on which tool to use when, does not stop after repeated failed patches, does not cover forbidden or impossible tasks, and does not fix the answer language. | Fill in from `eval_results/v3/summary.md`. |

Notes
- Prompts are only one layer: the rules that matter most (read-only tests, attempt limit, budget,
  approval, sandbox) are also enforced in code, so a weaker prompt degrades quality, not safety.
- The "measured effect" column is left for real numbers; no results were invented.
