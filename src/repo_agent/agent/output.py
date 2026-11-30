"""Structured final answer: parsing, validation and verification against reality."""

from __future__ import annotations

import json
import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, ValidationError

Status = Literal["fixed", "partially_fixed", "not_fixed", "answered", "refused", "hint_given",
                 "budget_exceeded", "error"]


class Bug(BaseModel):
    file: str = ""
    test: str = ""
    root_cause: str = ""
    fix: str = ""


class FinalReport(BaseModel):
    status: Status
    language: Optional[Literal["az", "en"]] = None
    summary: str = ""
    bugs: list[Bug] = Field(default_factory=list)
    hints: list[str] = Field(default_factory=list)
    injection_warnings: list[str] = Field(default_factory=list)
    pr_description: Optional[str] = None


def extract_json_object(text: str) -> dict | None:
    """Find the JSON object in a model reply (tolerates ```json fences and surrounding prose)."""
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.DOTALL)
    candidates = [fenced.group(1)] if fenced else []
    start = text.find("{")
    if start != -1:
        candidates.append(text[start:text.rfind("}") + 1])
    decoder = json.JSONDecoder()
    for cand in candidates:
        try:
            obj = json.loads(cand)
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    if start != -1:  # first complete object, if trailing text broke the slice above
        try:
            obj, _ = decoder.raw_decode(text[start:])
            if isinstance(obj, dict):
                return obj
        except json.JSONDecodeError:
            pass
    return None


def parse_report(text: str) -> tuple[FinalReport | None, str | None]:
    obj = extract_json_object(text)
    if obj is None:
        return None, "reply did not contain a JSON object"
    # tolerate null lists from weaker models
    for key in ("bugs", "hints", "injection_warnings"):
        if obj.get(key) is None:
            obj.pop(key, None)
    try:
        return FinalReport.model_validate(obj), None
    except ValidationError as exc:
        return None, "JSON did not match the schema: " + "; ".join(
            f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])


REPAIR_INSTRUCTION = (
    "Your last reply was not a valid final JSON object ({error}). Reply again with ONLY the JSON "
    "object in the required format (status, language, summary, bugs, hints, injection_warnings, "
    "pr_description). Do not call tools."
)
