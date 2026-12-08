"""CrewAI tools. Each takes only a RentCast listing ID and reads this run's saved data.

The Deal Reviewer and Report Writer tools are read-only. The Rent Hacker tools
may spend RentCast calls within the run cap; Python computes every number.
"""

from __future__ import annotations

import json
from typing import Any, Type

from crewai.tools import BaseTool
from pydantic import BaseModel, Field, PrivateAttr

from deal_finder.run_context import RunContext


class ListingIdInput(BaseModel):
    listing_id: str = Field(..., description="RentCast listing ID, exactly as given in the task")


class NoInput(BaseModel):
    pass


def _r(x: Any, nd: int = 4) -> Any:
    if isinstance(x, float):
        return round(x, nd)
    if isinstance(x, dict):
        return {k: _r(v, nd) for k, v in x.items()}
    if isinstance(x, list):
        return [_r(v, nd) for v in x]
    return x


def deal_summary(ctx: RunContext, listing_id: str) -> dict[str, Any]:
    listing, rec = ctx.listings[listing_id], ctx.records[listing_id]
    return _r({
        "listing_id": listing_id,
        "address": listing.formattedAddress,
        "property_type": listing.propertyType,
        "beds": listing.bedrooms, "baths": listing.bathrooms, "sqft": listing.squareFootage,
        "year_built": listing.yearBuilt, "hoa_fee": listing.hoa_fee, "units": rec.units,
        "list_price": listing.price, "days_on_market": rec.days_on_market, "window": rec.window_label,
        "price_drops": rec.price_drops,
        "outcome": rec.outcome, "stage": rec.stage, "reject_reason": rec.reason,
        "value_check": {k: v for k, v in rec.value.items()},
        "rent_check": {k: v for k, v in rec.rent.items() if k != "comps"},
        "expense_sources": rec.expense_sources,
        "best_loan": rec.best_loan, "passing_loans": rec.passing_loans,
        "loans": [{k: v for k, v in loan.items() if k not in ("opex",)} for loan in rec.loans],
        "score": rec.score,
        "hack_triggers": rec.hack_triggers,
    })


class _CtxTool(BaseTool):
    _ctx: RunContext = PrivateAttr()

    def __init__(self, ctx: RunContext, **kwargs: Any):
        super().__init__(**kwargs)
        self._ctx = ctx

    def _guard(self, listing_id: str) -> str | None:
        if listing_id not in self._ctx.records:
            return f"Unknown listing ID {listing_id!r}: it is not in this run's RentCast data."
        return None


class GetDealRecordTool(_CtxTool):
    name: str = "get_deal_record"
    description: str = (
        "Read-only. Returns the computed record for one listing: listing facts, value and rent checks, "
        "every loan scenario's metrics and failed gates, score and price drops."
    )
    args_schema: Type[BaseModel] = ListingIdInput

    def _run(self, listing_id: str) -> str:
        return self._guard(listing_id) or json.dumps(deal_summary(self._ctx, listing_id), default=str)


class GetCompsTool(_CtxTool):
    name: str = "get_comps"
    description: str = (
        "Read-only. Returns the rent comps (kept and dropped, with reasons) and the sale comps "
        "RentCast used for one listing."
    )
    args_schema: Type[BaseModel] = ListingIdInput

    def _run(self, listing_id: str) -> str:
        if err := self._guard(listing_id):
            return err
        rec = self._ctx.records[listing_id]
        value_raw = self._ctx.value_estimates.get(listing_id, {})
        keep = ("formattedAddress", "propertyType", "bedrooms", "bathrooms", "squareFootage", "yearBuilt",
                "price", "distance", "daysOld", "correlation")
        sale = [{k: c.get(k) for k in keep} for c in value_raw.get("comparables", [])]
        return json.dumps(_r({"subject": {"property_type": self._ctx.listings[listing_id].propertyType,
                                          "year_built": self._ctx.listings[listing_id].yearBuilt},
                              "rent_comps": rec.rent.get("comps", []), "sale_comps": sale}), default=str)


class _HackTool(_CtxTool):
    _client: Any = PrivateAttr()
    _fred: Any = PrivateAttr()
    _allowed: set[str] = PrivateAttr(default_factory=set)
    strategy: str = ""

    def __init__(self, ctx: RunContext, client: Any, fred: Any, allowed_ids: list[str], **kwargs: Any):
        super().__init__(ctx, **kwargs)
        self._client, self._fred, self._allowed = client, fred, set(allowed_ids)

    def _run(self, listing_id: str) -> str:
        from deal_finder.analysis.hacks import price_strategy

        if listing_id not in self._allowed:
            return f"Listing {listing_id!r} was not flagged for the Rent Hacker in this run."
        results = self._ctx.__dict__.setdefault("hack_results", {})
        key = (listing_id, self.strategy)
        if key not in results:
            try:
                results[key] = price_strategy(self._ctx, self._client, self._fred, listing_id, self.strategy)
            except Exception as exc:  # call cap or API failure: report, never estimate
                results[key] = {"listing_id": listing_id, "strategy": self.strategy, "qualifies": False,
                                "decision": "dropped", "reason": f"could not price: {exc}"}
        res = results[key]
        brief = {k: res.get(k) for k in ("listing_id", "strategy", "qualifies", "decision", "reason", "layout_assumption",
                                         "occupancy_assumption", "whole_rent", "parts", "hacked_rent", "uplift",
                                         "best_loan", "score", "property_triggers", "rent_checks")}
        return json.dumps(_r(brief), default=str)


class PriceSuiteSplitTool(_HackTool):
    name: str = "price_suite_split"
    description: str = (
        "Prices renting the main home and a 1-bed suite separately, from RentCast rent estimates with comps, "
        "and runs every gate and the stress test. May spend RentCast calls. Input: listing ID."
    )
    args_schema: Type[BaseModel] = ListingIdInput
    strategy: str = "suite_split"


class PriceHouseHackTool(_HackTool):
    name: str = "price_house_hack"
    description: str = (
        "Prices a house hack: the owner lives in the suite and rents the main home, financed at the "
        "owner-occupant rate. Runs every gate and the stress test. Input: listing ID."
    )
    args_schema: Type[BaseModel] = ListingIdInput
    strategy: str = "house_hack"


class GetFinalDealsTool(_CtxTool):
    name: str = "get_final_deals"
    description: str = (
        "Read-only. Returns the final deal list after review (standard deals and hack opportunities) with "
        "addresses, which loans pass, reviewer notes and hacker explanations, plus the run's funnel."
    )
    args_schema: Type[BaseModel] = NoInput

    def _run(self, **_: Any) -> str:
        from deal_finder.analysis.pipeline import funnel_counts

        ctx = self._ctx
        deals = [{"listing_id": r.id, "address": ctx.listings[r.id].formattedAddress,
                  "beds": ctx.listings[r.id].bedrooms, "baths": ctx.listings[r.id].bathrooms,
                  "window": r.window_label, "passing_loans": r.passing_loans, "best_loan": r.best_loan,
                  "price_drop": r.price_drops.get("dropped"), "reviewer": r.reviewer} for r in ctx.qualified()]
        hacks = [{"listing_id": r.id, "address": ctx.listings[r.id].formattedAddress,
                  "strategy": r.hacker.get("strategy"), "layout_assumption": r.hacker.get("layout_assumption"),
                  "explanation": r.hacker.get("explanation")} for r in ctx.hack_deals()]
        return json.dumps({"zip": ctx.inputs.zip_code, "deals": deals, "hack_opportunities": hacks,
                           "funnel": funnel_counts(ctx)}, default=str)
