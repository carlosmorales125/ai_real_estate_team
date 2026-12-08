"""Rent Hacker pricing: suite split and house hack. Python computes every number.

Hack deals skip the near-market reject but must pass every cash-flow gate and
the stress test on the hacked rent. Their score swaps the discount factor for
rent uplift.
"""

from __future__ import annotations

from typing import Any

from deal_finder.analysis.loans import LoanTerms
from deal_finder.analysis.pipeline import evaluate_loans, expense_inputs
from deal_finder.analysis.rent import underwriting_rent
from deal_finder.analysis.scoring import score
from deal_finder.rates.fred import FredClient
from deal_finder.rentcast.client import RentCastClient
from deal_finder.rentcast.models import Listing, PropertyRecord, RentEstimate
from deal_finder.run_context import RunContext

LEGALITY_CHECKLIST = [
    "County zoning: confirm a second unit (or renting by the room) is allowed",
    "HOA rental and occupancy rules",
    "Permits for the suite: separate entrance, egress windows, kitchen",
    "Short-term rental permit if renting short term",
    "Lender rules on owner occupancy (house hack loans require living there)",
]


def triggers(ctx: RunContext, listing: Listing) -> list[str]:
    """Free triggers from listing data (the property-record triggers cost a call)."""
    a = ctx.a
    out = []
    beds, baths = listing.bedrooms or 0, listing.bathrooms or 0
    if beds >= int(a.v("run.hack_trigger_beds")) and baths >= int(a.v("run.hack_trigger_baths")):
        out.append(f"{beds:g} beds and {baths:g} baths (suite or roommate layout)")
    return out


def _property_triggers(ctx: RunContext, client: RentCastClient, listing: Listing) -> tuple[list[str], dict[str, Any]]:
    fetched = client.property_record(listing)
    ctx.property_records[listing.id] = fetched.data
    pr = PropertyRecord.model_validate(fetched.data or {})
    found = []
    if pr.features and pr.features.unitCount and pr.features.unitCount > 1 and listing.propertyType != "Multi-Family":
        found.append(f"{pr.features.unitCount} units on a single-family record")
    if pr.features and pr.features.viewType:
        found.append(f"view: {pr.features.viewType}")
    if pr.zoning:
        found.append(f"zoning {pr.zoning} (check manually whether a second unit is allowed)")
    return found, fetched.provenance()


def _rent(ctx, client, listing, *, beds, baths, sqft, ptype) -> dict[str, Any]:
    fetched = client.rent_estimate(listing, bedrooms=beds, bathrooms=baths, square_footage=sqft, property_type=ptype)
    rv = underwriting_rent(RentEstimate.model_validate(fetched.data), ctx.a, subject_beds=beds, subject_sqft=sqft)
    rv["provenance"] = fetched.provenance()
    rv["request"] = {"bedrooms": beds, "bathrooms": baths, "squareFootage": sqft, "propertyType": ptype}
    return rv


def _whole_rent(ctx: RunContext, client: RentCastClient, listing: Listing) -> dict[str, Any]:
    rec = ctx.records[listing.id]
    if rec.rent.get("underwriting_rent"):
        return rec.rent
    return _rent(ctx, client, listing, beds=listing.bedrooms, baths=listing.bathrooms,
                 sqft=listing.squareFootage, ptype=listing.propertyType)


def _split_rents(ctx: RunContext, client: RentCastClient, listing: Listing) -> dict[str, Any]:
    a = ctx.a
    suite_beds = float(a.v("run.hack_suite_beds"))
    suite_baths = float(a.v("run.hack_suite_baths"))
    main = _rent(ctx, client, listing, beds=(listing.bedrooms or 0) - suite_beds,
                 baths=(listing.bathrooms or 0) - suite_baths, sqft=None, ptype=listing.propertyType)
    suite = _rent(ctx, client, listing, beds=suite_beds, baths=suite_baths, sqft=None, ptype="Apartment")
    return {"main": main, "suite": suite,
            "layout_assumption": f"suite rents separately as a {suite_beds:g}-bed, {suite_baths:g}-bath apartment; "
                                 f"main home has {(listing.bedrooms or 0) - suite_beds:g} beds"}


def price_strategy(ctx: RunContext, client: RentCastClient, fred: FredClient, listing_id: str, strategy: str) -> dict[str, Any]:
    """Compute a hack strategy for one listing. Returns a full record, or a drop reason."""
    listing = ctx.listings[listing_id]
    result: dict[str, Any] = {"listing_id": listing_id, "strategy": strategy, "legality_checklist": LEGALITY_CHECKLIST}
    if strategy not in ("suite_split", "house_hack"):
        return {**result, "qualifies": False, "decision": "dropped", "reason": f"unknown strategy {strategy}"}
    prop_triggers, prov = _property_triggers(ctx, client, listing)
    result["property_triggers"] = prop_triggers
    whole = _whole_rent(ctx, client, listing)
    split = _split_rents(ctx, client, listing)
    result.update(whole_rent=whole.get("underwriting_rent"), layout_assumption=split["layout_assumption"],
                  parts={"main": split["main"]["underwriting_rent"], "suite": split["suite"]["underwriting_rent"]},
                  rent_checks={"main": split["main"]["reason"] or "pass", "suite": split["suite"]["reason"] or "pass"})
    if not whole.get("underwriting_rent"):
        return {**result, "qualifies": False, "decision": "dropped", "reason": "no whole-house rent estimate"}
    if not (split["main"]["pass"] and split["suite"]["pass"]):
        return {**result, "qualifies": False, "decision": "dropped",
                "reason": "split rent cannot be supported by comps: "
                + "; ".join(r for r in (split["main"]["reason"], split["suite"]["reason"]) if r)}

    exp, err = expense_inputs(ctx, fred, listing)
    if exp is None:
        return {**result, "qualifies": False, "decision": "dropped", "reason": err}
    price = float(listing.price)
    i = ctx.inputs
    if strategy == "suite_split":
        hacked = split["main"]["underwriting_rent"] + split["suite"]["underwriting_rent"]
        ev = evaluate_loans(ctx, price, hacked, exp)
    else:  # house hack: owner lives in the suite and rents the main home at the owner-occupant rate
        hacked = split["main"]["underwriting_rent"]
        assert ctx.rates is not None
        if ctx.rates.owner_occupant_rate is None:
            return {**result, "qualifies": False, "decision": "dropped", "reason": "no owner-occupant rate"}
        owner = LoanTerms("owner-occupant", ctx.rates.owner_occupant_rate, 0.0, i.down_payment, i.loan_term)
        ev = evaluate_loans(ctx, price, hacked, exp, extra_loans=[owner], include_standard=False)
        result["occupancy_assumption"] = "owner lives in the suite and rents the main home"
    uplift = hacked / float(whole["underwriting_rent"]) - 1
    result.update(hacked_rent=hacked, uplift=uplift, loans=[{**r["metrics"], **r["stress"], "passes": r["passes"],
                                                            "fails": r["fails"]} for r in ev["results"]])
    if not ev["passing"]:
        closest = min(ev["results"], key=lambda r: len(r["fails"]))
        return {**result, "qualifies": False, "decision": "fails gates",
                "reason": f"{closest['metrics']['loan']}: " + "; ".join(f["text"] for f in closest["fails"])}
    rec = ctx.records[listing_id]
    seller = {"price_drop": rec.price_drops.get("dropped"), "days_on_market": rec.days_on_market}
    scored = [(score(r["metrics"], r["stress"], seller, ctx.a, uplift=uplift), r) for r in ev["passing"]]
    best_score, best = max(scored, key=lambda s: s[0]["total"])
    return {**result, "qualifies": True, "decision": "hack deal", "reason": None, "score": best_score,
            "best_loan": best["metrics"]["loan"], "passing_loans": [r["metrics"]["loan"] for r in ev["passing"]]}


def hack_candidates(ctx: RunContext, reviewer_flags: list[str]) -> list[str]:
    """Listings that already got AVM calls and are flagged: reviewer flags first, then free triggers."""
    limit = int(ctx.a.v("run.max_hack_listings"))
    out: list[str] = []
    evaluated = [lid for lid, r in ctx.records.items() if r.value]
    for lid in reviewer_flags:
        if lid in evaluated and lid not in out:
            out.append(lid)
    for lid in evaluated:
        trig = triggers(ctx, ctx.listings[lid])
        ctx.records[lid].hack_triggers = trig
        if trig and lid not in out:
            out.append(lid)
    return out[:limit]
