"""Human-in-the-loop approval for state-changing actions (requirement 7).

apply_patch is the only state-changing tool. The agent loop pauses and yields an
ApprovalRequest; whoever drives the loop (CLI, notebook, Gradio UI, evaluation runner) decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable


@dataclass
class ApprovalRequest:
    tool: str
    summary: str
    diff: str
    files: list[str]


Approver = Callable[[ApprovalRequest], bool]


def auto_approve(_: ApprovalRequest) -> bool:
    """For automated evaluation only: approve every request (the sandbox still enforces all rules)."""
    return True


def deny_all(_: ApprovalRequest) -> bool:
    return False


def cli_approver(request: ApprovalRequest) -> bool:
    print("\n" + "=" * 70)
    print(f"APPROVAL NEEDED: {request.summary}")
    print("Files:", ", ".join(request.files) or "(unknown)")
    print("-" * 70)
    print(request.diff.rstrip())
    print("=" * 70)
    answer = input("Apply this patch? [y/N] ").strip().lower()
    return answer in {"y", "yes", "h", "hə", "he", "bəli"}
