"""Per-run data store: listings, raw API responses, computed records, run folder.

Agents' tools read from this object by listing ID only, so an agent can never
feed in a number of its own.
"""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from deal_finder.analysis.loans import RateSet
from deal_finder.config import Assumptions
from deal_finder.rentcast.models import Listing, MarketStats

OUTCOMES = ("qualified", "hack opportunity", "rejected", "skipped")


class ListingRecord(BaseModel):
    """Everything known about one fetched listing, for the email, run file and audit workbook."""

    id: str
    outcome: str = "skipped"
    stage: str = "fetched"
    rule: str | None = None
    reason: str | None = None
    calls_spent: int = 0
    window: int | None = None
    window_label: str | None = None
    days_on_market: int | None = None
    units: int = 1
    price_drops: dict[str, Any] = Field(default_factory=dict)
    screens: dict[str, Any] = Field(default_factory=dict)
    prefilter_rank: int | None = None
    value: dict[str, Any] = Field(default_factory=dict)
    rent: dict[str, Any] = Field(default_factory=dict)
    expense_sources: dict[str, Any] = Field(default_factory=dict)
    loans: list[dict[str, Any]] = Field(default_factory=list)  # one per loan scenario
    best_loan: str | None = None
    passing_loans: list[str] = Field(default_factory=list)
    dscr_bands_passing: list[str] = Field(default_factory=list)
    score: dict[str, Any] = Field(default_factory=dict)
    reviewer: dict[str, Any] = Field(default_factory=dict)
    hacker: dict[str, Any] = Field(default_factory=dict)
    hack_triggers: list[str] = Field(default_factory=list)
    provenance: dict[str, Any] = Field(default_factory=dict)
    checklist: list[str] = Field(default_factory=list)

    def set_outcome(self, outcome: str, stage: str, rule: str | None = None, reason: str | None = None) -> None:
        assert outcome in OUTCOMES, outcome
        self.outcome, self.stage, self.rule, self.reason = outcome, stage, rule, reason


class RunInputs(BaseModel):
    zip_code: str
    emails: list[str]
    property_types: list[str] = ["single-family", "condo", "townhouse"]
    credit_band: str | None = None
    min_price: float | None = None
    max_price: float | None = None
    min_beds: float | None = None
    down_payment: float = 0.25
    loan_term: int = 30
    min_cash_flow: float = 200.0
    no_cache: bool = False
    allow_overage: bool = False
    dry_run: bool = False


class RunContext:
    def __init__(self, inputs: RunInputs, assumptions: Assumptions, runs_dir: Path, today: date | None = None):
        self.inputs = inputs
        self.a = assumptions
        self.today = today or date.today()
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_id = f"{inputs.zip_code}-{stamp}"
        self.run_dir = Path(runs_dir) / self.run_id
        (self.run_dir / "raw").mkdir(parents=True, exist_ok=True)
        self.listings: dict[str, Listing] = {}
        self.records: dict[str, ListingRecord] = {}
        self.rent_estimates: dict[str, dict[str, Any]] = {}
        self.value_estimates: dict[str, dict[str, Any]] = {}
        self.property_records: dict[str, dict[str, Any]] = {}
        self.market: MarketStats | None = None
        self.rates: RateSet | None = None
        self.log: list[str] = []
        self.funnel: dict[str, Any] = {}
        self._raw_counter = 0

    # ---- run folder ------------------------------------------------------
    def record_raw(self, name: str, payload: Any) -> None:
        self._raw_counter += 1
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name.strip("/"))
        path = self.run_dir / "raw" / f"{self._raw_counter:03d}_{safe}.json"
        path.write_text(json.dumps(payload, indent=2, default=str))

    def note(self, message: str) -> None:
        self.log.append(f"{datetime.now().isoformat(timespec='seconds')} {message}")

    def write_json(self, name: str, data: Any) -> Path:
        path = self.run_dir / name
        path.write_text(json.dumps(data, indent=2, default=str))
        return path

    # ---- views for tools -------------------------------------------------
    def record(self, listing_id: str) -> ListingRecord:
        if listing_id not in self.records:
            raise KeyError(f"Listing {listing_id} is not in this run's RentCast data")
        return self.records[listing_id]

    def qualified(self) -> list[ListingRecord]:
        recs = [r for r in self.records.values() if r.outcome == "qualified"]
        return sorted(recs, key=lambda r: r.score.get("total", 0), reverse=True)

    def hack_deals(self) -> list[ListingRecord]:
        """Listings the Rent Hacker turned into hack deals (a standard deal can also be one)."""
        recs = [r for r in self.records.values() if r.hacker.get("qualifies")]
        return sorted(recs, key=lambda r: r.hacker.get("score", {}).get("total", 0), reverse=True)
