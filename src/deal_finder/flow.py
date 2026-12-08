"""The Rental Deal Finder Flow.

validate -> fetch -> bucket and flag -> evaluate windows -> (deals?) Deal Reviewer
-> Rent Hacker (flagged only) -> Report Writer -> verify -> send.

Agents are the three named steps; everything else is plain Python. Agents only
get tools that take a listing ID, and the deal list after review can only shrink.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Callable, Literal

from crewai import BaseLLM
from crewai.flow import Flow, listen, or_, router, start
from pydantic import BaseModel, PrivateAttr

from deal_finder.analysis import pipeline
from deal_finder.analysis.hacks import hack_candidates, price_strategy, triggers
from deal_finder.crew.crew import DealReviewCrew, RentHackerCrew, ReportWriterCrew
from deal_finder.crew.schemas import EmailNarrative, HackResult, ReviewResult
from deal_finder.rates.fred import FredClient
from deal_finder.rentcast.client import RentCastClient
from deal_finder.report import audit_xlsx, render, verify
from deal_finder.report.send import build_message
from deal_finder.run_context import RunContext
from deal_finder.sources.base import ListingSource

ZIP = re.compile(r"^\d{5}$")
EMAIL = re.compile(r"^[^@\s,]+@[^@\s,]+\.[^@\s,]+$")


@dataclass
class FlowDeps:
    ctx: RunContext
    client: RentCastClient
    fred: FredClient
    source: ListingSource
    llm_factory: Callable[[], BaseLLM]
    sender: Callable[[Any], None]
    dscr_transport: Any = None
    verbose: bool = False


class DealFinderState(BaseModel):
    run_id: str = ""
    zip_code: str = ""
    status: str = "started"
    deals: int = 0
    hack_deals: int = 0
    subject: str = ""
    run_dir: str = ""
    sent: bool = False


def _structured(result: Any, model: type[BaseModel]) -> Any:
    """Read a crew's structured output; fall back to parsing its raw JSON."""
    if getattr(result, "pydantic", None) is not None:
        return result.pydantic
    raw = getattr(result, "raw", "") or ""
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    if not match:
        raise ValueError(f"{model.__name__}: agent returned no structured output")
    return model.model_validate_json(match.group(0))


class DealFinderFlow(Flow[DealFinderState]):
    _d: FlowDeps | None = PrivateAttr(default=None)
    _narrative: EmailNarrative | None = PrivateAttr(default=None)

    def __init__(self, deps: FlowDeps | None = None, **kwargs: Any):
        super().__init__(**kwargs)
        self._d = deps

    @property
    def d(self) -> FlowDeps:
        if self._d is None:
            raise RuntimeError("DealFinderFlow needs FlowDeps; run it through deal_finder.main")
        return self._d

    # 1. Validate input -------------------------------------------------------
    @start()
    def validate_input(self) -> None:
        i = self.d.ctx.inputs
        if not ZIP.match(i.zip_code):
            raise ValueError(f"--zip must be one 5-digit zip, got {i.zip_code!r}")
        emails = list(dict.fromkeys(e.strip().lower() for e in i.emails if e.strip()))
        bad = [e for e in emails if not EMAIL.match(e)]
        if not emails or bad:
            raise ValueError(f"--emails needs one or more valid addresses; invalid: {bad}")
        i.emails = emails
        self.state.run_id, self.state.zip_code = self.d.ctx.run_id, i.zip_code
        self.state.run_dir = str(self.d.ctx.run_dir)
        self.d.ctx.write_json("inputs.json", i.model_dump())
        self.d.ctx.write_json("assumptions.json", self.d.ctx.a.as_dict())

    # 2. Rates and listings ---------------------------------------------------
    @listen(validate_input)
    def fetch_listings(self) -> None:
        ctx = self.d.ctx
        rates = pipeline.resolve_rates(ctx, self.d.fred, self.d.dscr_transport)
        ctx.write_json("rates.json", rates.as_dict())
        pipeline.fetch_listings(ctx, self.d.source, self.d.client)

    # 3. Bucket and flag ------------------------------------------------------
    @listen(fetch_listings)
    def bucket_and_flag(self) -> dict[int, list[str]]:
        return pipeline.bucket_and_flag(self.d.ctx)

    # 4. Evaluate window by window -------------------------------------------
    @listen(bucket_and_flag)
    def evaluate_windows(self, windows: dict[int, list[str]]) -> None:
        pipeline.evaluate_windows(self.d.ctx, self.d.client, self.d.fred, windows)
        for lid in self.d.ctx.records:
            self.d.ctx.records[lid].hack_triggers = triggers(self.d.ctx, self.d.ctx.listings[lid])

    @router(evaluate_windows)
    def route_after_evaluation(self) -> Literal["review_deals", "no_deals"]:
        return "review_deals" if self.d.ctx.qualified() else "no_deals"

    # 5. Deal Reviewer (agent) -----------------------------------------------
    @listen("review_deals")
    def deal_review(self) -> list[str]:
        ctx = self.d.ctx
        deals = ctx.qualified()
        big = [r.id for r in deals if r.value.get("big_discount_flag")]
        candidates = [lid for lid, r in ctx.records.items() if r.value and r.outcome != "qualified" and r.hack_triggers]
        crew = DealReviewCrew(ctx, llm=self.d.llm_factory(), verbose=self.d.verbose).crew()
        result = crew.kickoff(inputs={
            "zip_code": ctx.inputs.zip_code,
            "deal_ids": json.dumps([r.id for r in deals]),
            "big_discount_ids": json.dumps(big) if big else "none",
            "candidate_ids": json.dumps(candidates) if candidates else "none",
        })
        review: ReviewResult = _structured(result, ReviewResult)
        ctx.write_json("review.json", review.model_dump())
        return apply_review(ctx, review)

    # 6. Rent Hacker (agent, flagged listings only) ---------------------------
    @listen(or_(deal_review, "no_deals"))
    def rent_hacker(self, flags: list[str] | None = None) -> None:
        ctx = self.d.ctx
        flags = flags if isinstance(flags, list) else []  # via "no_deals" this is the router label
        ids = hack_candidates(ctx, flags)
        if not ids:
            return
        reasons = {lid: (["flagged by the Deal Reviewer"] if lid in flags else []) + ctx.records[lid].hack_triggers
                   for lid in ids}
        crew = RentHackerCrew(ctx, llm=self.d.llm_factory(), verbose=self.d.verbose,
                              client=self.d.client, fred=self.d.fred, allowed_ids=ids).crew()
        result = crew.kickoff(inputs={"zip_code": ctx.inputs.zip_code, "hack_ids": json.dumps(ids),
                                      "hack_reasons": json.dumps(reasons)})
        picks: HackResult = _structured(result, HackResult)
        ctx.write_json("hacker.json", picks.model_dump())
        apply_hacks(ctx, self.d.client, self.d.fred, ids, picks)

    # 7. Report Writer (agent) -------------------------------------------------
    @listen(rent_hacker)
    def write_report(self) -> None:
        ctx = self.d.ctx
        crew = ReportWriterCrew(ctx, llm=self.d.llm_factory(), verbose=self.d.verbose).crew()
        result = crew.kickoff(inputs={"zip_code": ctx.inputs.zip_code,
                                      "run_date": ctx.today.strftime("%b %-d, %Y")})
        self._narrative = _structured(result, EmailNarrative)
        ctx.write_json("narrative.json", self._narrative.model_dump())

    # 8. Verify (code) ----------------------------------------------------------
    @listen(write_report)
    def verify_outputs(self) -> None:
        ctx = self.d.ctx
        assert self._narrative is not None
        ctx.__dict__["calls_by_endpoint"] = ctx.__dict__.get("calls_by_endpoint") or \
            self.d.client.cache.calls_by_endpoint("rentcast", ctx.run_id)
        ctx.__dict__["calls_left_month"] = max(0, int(ctx.a.v("rentcast.monthly_call_cap")) - self.d.client.calls_this_month())
        html, text, tracker = render.render_email(ctx, self._narrative, ctx.today)
        workbook = audit_xlsx.write_workbook(ctx, ctx.run_dir / f"audit-{ctx.inputs.zip_code}-{ctx.today.isoformat()}.xlsx")
        (ctx.run_dir / "email.html").write_text(html)
        (ctx.run_dir / "email.txt").write_text(text)
        ctx.write_json("deals.json", {lid: r.model_dump() for lid, r in ctx.records.items()})
        ctx.write_json("funnel.json", pipeline.funnel_counts(ctx))
        try:
            verify.verify_all(ctx, self._narrative, html, text, tracker, workbook)
        finally:
            (ctx.run_dir / "run_log.txt").write_text("\n".join(ctx.log))
        self.state.subject = render.subject(ctx, ctx.today)
        self.state.deals, self.state.hack_deals = len(ctx.qualified()), len(ctx.hack_deals())
        self.state.status = "verified"
        ctx.__dict__["_rendered"] = (html, text, workbook)

    # 9. Send (code) -------------------------------------------------------------
    @listen(verify_outputs)
    def send_email(self) -> str:
        ctx = self.d.ctx
        html, text, workbook = ctx.__dict__["_rendered"]
        import os

        sender = os.getenv("GMAIL_ADDRESS", "deal-finder@localhost")
        msg = build_message(self.state.subject, html, text, ctx.inputs.emails, sender, workbook,
                            bcc=bool(ctx.a.v("run.email_bcc")))
        (ctx.run_dir / "email.eml").write_bytes(bytes(msg))
        if ctx.inputs.dry_run:
            self.state.status = "dry run: email saved, not sent"
        else:
            self.d.sender(msg)
            self.state.sent = True
            self.state.status = "sent"
        ctx.note(self.state.status)
        (ctx.run_dir / "run_log.txt").write_text("\n".join(ctx.log))
        return self.state.status


def apply_review(ctx: RunContext, review: ReviewResult) -> list[str]:
    """Apply the reviewer's decisions. The deal list can only shrink. Returns hacker flags."""
    qualified = {r.id for r in ctx.qualified()}
    decided: set[str] = set()
    flags: list[str] = []
    for dec in review.decisions:
        if dec.listing_id not in qualified:
            ctx.note(f"reviewer named {dec.listing_id!r}, which is not a qualified deal; ignored")
            continue
        rec = ctx.records[dec.listing_id]
        decided.add(dec.listing_id)
        rec.reviewer = dec.model_dump()
        if dec.flag_for_hacker:
            flags.append(dec.listing_id)
        if dec.decision == "reject":
            rec.set_outcome("rejected", "Deal Reviewer", "REVIEWER_REJECT", dec.reason)
        elif rec.value.get("big_discount_flag") and not dec.reason.strip():
            rec.set_outcome("rejected", "Deal Reviewer", "BIG_DISCOUNT_UNEXPLAINED",
                            "discount over the flag threshold with no reviewer explanation")
    for lid in qualified - decided:
        ctx.records[lid].set_outcome("rejected", "Deal Reviewer", "NOT_REVIEWED", "the Deal Reviewer returned no decision")
        ctx.note(f"{lid}: no reviewer decision; rejected")
    for lid in review.hacker_flags:
        if lid in ctx.records and ctx.records[lid].value and lid not in flags:
            flags.append(lid)
    return flags


def apply_hacks(ctx: RunContext, client: RentCastClient, fred: FredClient, ids: list[str], picks: HackResult) -> None:
    """Attach Python-computed hack results to the agent's picks."""
    results = ctx.__dict__.setdefault("hack_results", {})
    picked = {}
    for pick in picks.picks:
        if pick.listing_id in ids:
            picked[pick.listing_id] = pick
    for lid in ids:
        rec = ctx.records[lid]
        pick = picked.get(lid)
        if pick is None or pick.strategy == "none":
            rec.hacker = {"decision": "none", "explanation": pick.explanation if pick else "no pick returned",
                          "qualifies": False}
            continue
        key = (lid, pick.strategy)
        if key not in results:
            try:
                results[key] = price_strategy(ctx, client, fred, lid, pick.strategy)
            except Exception as exc:
                results[key] = {"strategy": pick.strategy, "qualifies": False, "decision": "dropped",
                                "reason": f"could not price: {exc}"}
        rec.hacker = {**results[key], "explanation": pick.explanation}
        if rec.hacker.get("qualifies") and rec.outcome != "qualified":
            rec.set_outcome("hack opportunity", "Rent Hacker", None, None)
