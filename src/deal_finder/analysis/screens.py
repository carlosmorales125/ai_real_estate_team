"""Check 1: free quick screens on zip median rent. Prefilter only, never in the email."""

from __future__ import annotations

from typing import Any

from deal_finder.analysis.finance import mortgage_payment
from deal_finder.config import Assumptions
from deal_finder.rentcast.models import MarketStats


def zip_median_grm(stats: MarketStats) -> float | None:
    """Zip median sale price / (12 x zip median rent)."""
    sale = stats.saleData.medianPrice if stats.saleData else None
    rent = stats.rentalData.medianRent if stats.rentalData else None
    if not sale or not rent:
        return None
    return float(sale) / (12 * float(rent))


def quick_screens(
    price: float,
    beds: float | None,
    zip_stats: MarketStats,
    assumptions: Assumptions,
    *,
    annual_rate: float,
    down_payment: float,
    years: int,
    units: int = 1,
) -> dict[str, Any]:
    a = assumptions
    stand_in = zip_stats.median_rent_for_beds(beds if units == 1 else (beds or 0) / units)
    if not stand_in or not price:
        return {"pass": False, "reason": "no zip median rent for this bedroom count", "stand_in_rent": stand_in}
    stand_in *= units
    rtp = stand_in / price
    grm = price / (12 * stand_in)
    zip_grm = zip_median_grm(zip_stats)
    payment = mortgage_payment(price * (1 - down_payment), annual_rate, years)
    fifty = float(a.v("screens.fifty_pct_rule_share")) * stand_in - payment
    reasons = []
    if rtp < float(a.v("screens.min_rent_to_price")):
        reasons.append(f"rent-to-price {rtp:.2%} under {float(a.v('screens.min_rent_to_price')):.2%}")
    grm_limit = float(a.v("screens.max_grm_vs_zip")) * zip_grm if zip_grm else None
    if grm_limit is not None and grm > grm_limit:
        reasons.append(f"GRM {grm:.1f} over {grm_limit:.1f}")
    return {
        "pass": not reasons,
        "reason": "; ".join(reasons),
        "stand_in_rent": stand_in,
        "rent_to_price": rtp,
        "grm": grm,
        "zip_grm": zip_grm,
        "fifty_pct_cash_flow": fifty,
    }
