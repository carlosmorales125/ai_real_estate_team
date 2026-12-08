"""Check 3: verify the rent. The listing's own rent claims are never used."""

from __future__ import annotations

from statistics import median
from typing import Any

from deal_finder.config import Assumptions
from deal_finder.rentcast.models import RentEstimate


def underwriting_rent(
    rent_estimate: RentEstimate,
    assumptions: Assumptions,
    *,
    subject_beds: float | None,
    subject_sqft: float | None,
) -> dict[str, Any]:
    """Lower of RentCast's rent and the median of the top comps by correlation.

    Comps outside beds +/-1 or sqft +/-25% are dropped first. Fails if too few
    comps remain within the radius or the rent range is too wide.
    """
    a = assumptions
    max_radius = float(a.v("rent.max_radius_miles"))
    beds_tol = float(a.v("rent.comp_beds_tolerance"))
    sqft_tol = float(a.v("rent.comp_sqft_tolerance"))
    kept, dropped = [], []
    for comp in rent_estimate.comparables:
        why = None
        if comp.distance is not None and comp.distance > max_radius:
            why = f"distance {comp.distance:.2f} mi over {max_radius}"
        elif subject_beds is not None and comp.bedrooms is not None and abs(comp.bedrooms - subject_beds) > beds_tol:
            why = f"beds {comp.bedrooms:g} vs {subject_beds:g}"
        elif subject_sqft and comp.squareFootage and abs(comp.squareFootage / subject_sqft - 1) > sqft_tol:
            why = f"sq ft {comp.squareFootage:,.0f} vs {subject_sqft:,.0f}"
        elif comp.price is None:
            why = "no rent"
        (dropped if why else kept).append({"comp": comp, "why": why})

    rent = float(rent_estimate.rent)
    top_n = int(a.v("rent.top_comps_for_median"))
    top = sorted(kept, key=lambda c: c["comp"].correlation or 0, reverse=True)[:top_n]
    top_median = median(float(c["comp"].price) for c in top) if top else None
    used = min(rent, top_median) if top_median is not None else rent

    reasons = []
    min_comps = int(a.v("rent.min_comps"))
    if len(kept) < min_comps:
        reasons.append(f"{len(kept)} matching rent comps within {max_radius} mi, need {min_comps}")
    width = None
    if rent_estimate.rentRangeLow is not None and rent_estimate.rentRangeHigh is not None and rent > 0:
        width = (rent_estimate.rentRangeHigh - rent_estimate.rentRangeLow) / rent
        limit = float(a.v("rent.max_rent_range_pct"))
        if width > limit:
            reasons.append(f"rent range {width:.0%} of rent is wider than {limit:.0%}")
    top_ids = {id(c["comp"]) for c in top}
    return {
        "pass": not reasons,
        "reason": "; ".join(reasons),
        "rent_estimate": rent,
        "range_low": rent_estimate.rentRangeLow,
        "range_high": rent_estimate.rentRangeHigh,
        "range_width_pct": width,
        "comps_kept": len(kept),
        "top_comps_median": top_median,
        "underwriting_rent": used,
        "comps": [
            {**c["comp"].model_dump(include={"id", "formattedAddress", "distance", "bedrooms", "bathrooms",
                                             "squareFootage", "price", "daysOld", "correlation", "propertyType",
                                             "yearBuilt"}),
             "kept": c["why"] is None, "why": c["why"] or ("top comp" if id(c["comp"]) in top_ids else "kept")}
            for c in kept + dropped
        ],
    }
