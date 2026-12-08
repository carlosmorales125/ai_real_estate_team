"""Conventional and DSCR loan pricing and scenarios. Rates are percents (7.265 = 7.265%)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from deal_finder.config import Assumptions

BANDS = ["760+", "720-759", "680-719", "660-679"]


@dataclass
class RateSet:
    """Rates resolved for this run, with sources and dates for the email."""

    conventional_index: float | None
    conventional_index_series: str | None
    conventional_index_date: str | None
    conventional_rate: float
    conventional_source: str
    owner_occupant_rate: float | None
    treasury_5y_today: float | None
    treasury_5y_base: float | None
    treasury_5y_date: str | None
    dscr_rates: dict[str, dict[str, float]] = field(default_factory=dict)  # band -> {rate, points}
    dscr_source: str = ""
    notes: list[str] = field(default_factory=list)
    crosscheck: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class LoanTerms:
    kind: str  # "conventional", "dscr" or "owner-occupant"
    annual_rate: float  # percent
    points: float  # percent of loan amount
    down_payment: float  # decimal
    years: int
    band: str | None = None

    @property
    def label(self) -> str:
        if self.kind == "dscr":
            return f"DSCR ({self.band})"
        return {"conventional": "Conventional", "owner-occupant": "Owner-occupant"}.get(self.kind, self.kind)


def conventional_rate(index: float, assumptions: Assumptions) -> float:
    """Investor conventional rate = conforming index + investor add-on, unless overridden."""
    override = assumptions.v("loans.conventional_rate_override")
    if override is not None:
        return float(override)
    return index + float(assumptions.v("loans.investor_addon"))


def ltv_adjustment(ltv: float, band: str, assumptions: Assumptions) -> float | None:
    """Rate change for LTV from the band grid; None if the band can't borrow at this LTV."""
    adjust = {float(k): float(v) for k, v in assumptions.v("loans.dscr_ltv_adjust").items()}
    ltv = round(ltv, 4)
    if ltv > 0.80:
        return None
    if ltv > 0.75:
        return adjust[0.80] if band in assumptions.v("loans.dscr_80_ltv_bands") else None
    if ltv > 0.70:
        return adjust[0.75]
    return adjust[0.70]


def dscr_rate(
    treasury_5y: float | None,
    treasury_5y_base: float | None,
    credit_band: str,
    assumptions: Assumptions,
    ltv: float = 0.75,
) -> tuple[float, float] | None:
    """(rate, points) for a band, moved by the 5-year Treasury change since the grid date."""
    grid = assumptions.v("loans.dscr_band_rates")[credit_band]
    override = assumptions.v("loans.dscr_rate_override")
    if override is not None:
        return float(override), float(grid["points"])
    adj = ltv_adjustment(ltv, credit_band, assumptions)
    if adj is None:
        return None
    move = (treasury_5y - treasury_5y_base) if treasury_5y is not None and treasury_5y_base is not None else 0.0
    return float(grid["rate"]) + move + adj, float(grid["points"])


def lender_dscr(rent: float, p_and_i: float, tax: float, insurance: float, hoa: float) -> float:
    """Lender's test: monthly gross rent / (P&I + taxes + insurance + HOA)."""
    piti = p_and_i + tax + insurance + hoa
    return rent / piti if piti > 0 else float("inf")


def loan_options(
    rates: RateSet, assumptions: Assumptions, credit_band: str | None, down_payment: float, years: int
) -> tuple[LoanTerms, list[LoanTerms]]:
    """Conventional terms plus the DSCR terms to evaluate (one band, or all four)."""
    conv = LoanTerms("conventional", rates.conventional_rate, 0.0, down_payment, years)
    bands = [credit_band] if credit_band else BANDS
    dscr: list[LoanTerms] = []
    for band in bands:
        priced = rates.dscr_rates.get(band)
        if priced is None:
            continue
        dscr.append(LoanTerms("dscr", priced["rate"], priced["points"], down_payment, years, band))
    return conv, dscr


def price_dscr_bands(rates: RateSet, assumptions: Assumptions, down_payment: float) -> None:
    """Fill `rates.dscr_rates` for every band at this down payment."""
    ltv = 1 - down_payment
    for band in BANDS:
        priced = dscr_rate(rates.treasury_5y_today, rates.treasury_5y_base, band, assumptions, ltv)
        if priced is None:
            rates.notes.append(f"DSCR {band}: no lender offers {ltv:.0%} LTV at this band; DSCR loan not available")
            continue
        rates.dscr_rates[band] = {"rate": round(priced[0], 3), "points": priced[1]}
