"""Render the results email. The template inserts every number via tracked filters.

Each filter records the exact string it produced. verify.py then requires every
dollar and percent figure in the email to be one of those strings, so any
figure an agent typed into its text fails the run.
"""

from __future__ import annotations

import math
import re
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

from jinja2 import Environment, FileSystemLoader, select_autoescape

from deal_finder.analysis.pipeline import funnel_counts
from deal_finder.crew.schemas import EmailNarrative
from deal_finder.run_context import ListingRecord, RunContext

FIGURE_TOKEN = re.compile(r"[-+]?\$\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?%")

TEMPLATES = Path(__file__).parent / "templates"


class FigureTracker:
    def __init__(self) -> None:
        self.allowed: set[str] = set()

    def _keep(self, s: str) -> str:
        self.allowed.add(s)
        return s

    def money(self, x: Any, signed: bool = False) -> str:
        if x is None or (isinstance(x, float) and not math.isfinite(x)):
            return "n/a"
        v = round(float(x))
        s = f"${abs(v):,}"
        if v < 0:
            s = "-" + s
        elif signed and v > 0:
            s = "+" + s
        return self._keep(s)

    def pct(self, x: Any, digits: int = 1) -> str:
        if x is None or (isinstance(x, float) and not math.isfinite(x)):
            return "n/a"
        return self._keep(f"{float(x) * 100:.{digits}f}%")

    def rate(self, x: Any) -> str:
        """A rate already in percent units (7.265 -> '7.265%')."""
        if x is None:
            return "n/a"
        return self._keep(f"{float(x):.3f}%")

    def src(self, text: Any) -> str:
        """Code-generated text (sources, notes): its figures are trusted and registered."""
        text = "" if text is None else str(text)
        for fig in FIGURE_TOKEN.findall(text):
            self.allowed.add(fig)
        return text

    def num(self, x: Any, digits: int = 2) -> str:
        if x is None or (isinstance(x, float) and not math.isfinite(x)):
            return "n/a"
        return f"{float(x):,.{digits}f}"


def search_link(address: str | None) -> str | None:
    if not address:
        return None
    return f"https://www.zillow.com/homes/{quote_plus(address)}_rb/"


def _loan(rec: ListingRecord, kind: str, band: str | None = None) -> dict[str, Any] | None:
    for loan in rec.loans:
        if loan["loan_kind"] == kind and (band is None or loan.get("band") == band):
            return loan
    return None


def deal_view(ctx: RunContext, rec: ListingRecord, notes: dict[str, str]) -> dict[str, Any]:
    listing = ctx.listings[rec.id]
    band = ctx.inputs.credit_band or ctx.a.v("loans.dscr_default_band")
    best = next((loan for loan in rec.loans if loan["loan"] == rec.best_loan), None)
    return {
        "rec": rec,
        "listing": listing,
        "search_link": search_link(listing.formattedAddress),
        "conventional": _loan(rec, "conventional"),
        "dscr": _loan(rec, "dscr", band),
        "dscr_band": band,
        "all_bands": [loan for loan in rec.loans if loan["loan_kind"] == "dscr"] if not ctx.inputs.credit_band else [],
        "best": best,
        "note": notes.get(rec.id, ""),
    }


def hack_view(ctx: RunContext, rec: ListingRecord, notes: dict[str, str]) -> dict[str, Any]:
    listing = ctx.listings[rec.id]
    h = rec.hacker
    best = next((loan for loan in h.get("loans", []) if loan["loan"] == h.get("best_loan")), None)
    return {"rec": rec, "listing": listing, "h": h, "best": best, "search_link": search_link(listing.formattedAddress),
            "note": notes.get(rec.id, "")}


def build_context(ctx: RunContext, narrative: EmailNarrative, run_date: date) -> dict[str, Any]:
    deal_notes = {n.listing_id: n.note for n in narrative.deal_notes}
    hack_notes = {n.listing_id: n.note for n in narrative.hack_notes}
    deals = [deal_view(ctx, r, deal_notes) for r in ctx.qualified()]
    hacks = [hack_view(ctx, r, hack_notes) for r in ctx.hack_deals()]
    market = ctx.market
    return {
        "zip": ctx.inputs.zip_code,
        "run_date": run_date.strftime("%b %-d, %Y"),
        "inputs": ctx.inputs,
        "a": ctx.a,
        "rates": ctx.rates,
        "funnel": funnel_counts(ctx),
        "deals": deals,
        "hacks": hacks,
        "summary": narrative.summary,
        "market_dom": market.saleData.medianDaysOnMarket if market and market.saleData else None,
        "rent_trend": market.rent_trend() if market else None,
        "tax_source": ctx.__dict__.get("tax_file_source", ""),
    }


def subject(ctx: RunContext, run_date: date) -> str:
    n = len(ctx.qualified())
    found = f"{n} found" if n else "none found"
    return f"Rental deals for {ctx.inputs.zip_code}: {found} ({run_date.strftime('%b %-d, %Y')})"


def render_email(ctx: RunContext, narrative: EmailNarrative, run_date: date) -> tuple[str, str, FigureTracker]:
    tracker = FigureTracker()
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "html.j2"]),
                      trim_blocks=True, lstrip_blocks=True)
    env.filters.update(money=tracker.money, pct=tracker.pct, rate=tracker.rate, num=tracker.num, src=tracker.src)
    data = build_context(ctx, narrative, run_date)
    html = env.get_template("email.html.j2").render(**data)
    text = env.get_template("email.txt.j2").render(**data)
    return html, text, tracker
