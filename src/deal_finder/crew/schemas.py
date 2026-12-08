"""Structured outputs for the three agents, plus the no-figures guardrail.

Agents never write numbers: the email template inserts every figure. The
guardrail sends any dollar or percent figure back to the agent to rewrite.
"""


import re
from typing import Any, Literal

from crewai import TaskOutput
from pydantic import BaseModel, Field

FIGURE = re.compile(r"\$\s?\d|\d\s?%|\d+(?:\.\d+)?\s*(?:percent|dollars|k\b)", re.IGNORECASE)


class ReviewDecision(BaseModel):
    listing_id: str = Field(description="RentCast listing ID exactly as given")
    decision: Literal["keep", "reject"]
    reason: str = Field(description="Why, in words, with no dollar or percent figures")
    risk_notes: list[str] = Field(default_factory=list, description="Risks a formula misses, no figures")
    flag_for_hacker: bool = False


class ReviewResult(BaseModel):
    decisions: list[ReviewDecision] = Field(default_factory=list)
    hacker_flags: list[str] = Field(default_factory=list, description="Other evaluated listing IDs worth a Rent Hacker look")


class HackPick(BaseModel):
    listing_id: str
    strategy: Literal["suite_split", "house_hack", "none"]
    explanation: str = Field(description="Why this strategy, in words, no figures")


class HackResult(BaseModel):
    picks: list[HackPick] = Field(default_factory=list)


class DealNote(BaseModel):
    listing_id: str
    note: str = Field(description="One line, no figures")


class EmailNarrative(BaseModel):
    summary: str = Field(description="Short summary paragraph, no dollar or percent figures")
    deal_notes: list[DealNote] = Field(default_factory=list)
    hack_notes: list[DealNote] = Field(default_factory=list)


def _texts(obj: Any) -> list[str]:
    if isinstance(obj, BaseModel):
        obj = obj.model_dump()
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        return [t for k, v in obj.items() if k != "listing_id" for t in _texts(v)]
    if isinstance(obj, list):
        return [t for v in obj for t in _texts(v)]
    return []


def find_figures(obj: Any) -> list[str]:
    return [t for t in _texts(obj) if FIGURE.search(t)]


def no_figures(output: TaskOutput) -> tuple[bool, Any]:
    """Guardrail: model-written text may not contain dollar or percent figures."""
    payload = output.pydantic if output.pydantic is not None else output.raw
    bad = find_figures(payload)
    if bad:
        return (False, "Remove every dollar amount and percentage from your text; the template inserts all "
                       f"numbers. Offending text: {bad[:3]}")
    return (True, output.pydantic if output.pydantic is not None else output.raw)
