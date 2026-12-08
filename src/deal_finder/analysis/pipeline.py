"""Plain-Python flow steps: rates, fetch, bucket, evaluate window by window.

Every number here comes from RentCast/FRED data and the functions in this
package. Nothing in this module calls an LLM.
"""

from __future__ import annotations

from typing import Any

from deal_finder.analysis import reference
from deal_finder.analysis.loans import BANDS, LoanTerms, RateSet, conventional_rate, loan_options, price_dscr_bands
from deal_finder.analysis.price_drops import price_drops
from deal_finder.analysis.rent import underwriting_rent
from deal_finder.analysis.scoring import apply_gates, near_market, score
from deal_finder.analysis.screens import quick_screens
from deal_finder.analysis.underwriting import ExpenseInputs, stress_test, underwrite
from deal_finder.analysis.windows import WINDOWS, window_for, window_label
from deal_finder.rates.dscr_snapshot import crosscheck
from deal_finder.rates.fred import FredClient, Observation
from deal_finder.redact import safe_error
from deal_finder.rentcast.client import CallCapReached, RentCastClient
from deal_finder.rentcast.models import Listing, MarketStats, PropertyRecord, RentEstimate, ValueEstimate
from deal_finder.run_context import ListingRecord, RunContext
from deal_finder.sources.base import ListingFilters, ListingSource

STANDARD_CHECKLIST = [
    "Schools: check ratings for the assigned schools",
    "Crime: check local crime maps",
    "Flood zone: look up the FEMA flood map",
    "HOA rental restrictions: confirm rentals are allowed and not capped",
    "Local landlord-tenant rules and rental registration",
    "Insurance: get a real landlord policy quote",
    "Roof, HVAC and water heater ages",
    "Professional inspection",
]


class RunAborted(RuntimeError):
    pass


# ---------------------------------------------------------------- rates ----
def resolve_rates(ctx: RunContext, fred: FredClient, dscr_transport=None) -> RateSet:
    a = ctx.a
    notes: list[str] = []
    index = fred.latest(a.v("loans.conventional_series"))
    series_used = a.v("loans.conventional_series")
    if index is None:
        notes.append(f"{series_used} unavailable; using {a.v('loans.conventional_fallback_series')}")
        index = fred.latest(a.v("loans.conventional_fallback_series"))
        series_used = a.v("loans.conventional_fallback_series")
    if a.v("loans.conventional_rate_override") is not None:
        conv = float(a.v("loans.conventional_rate_override"))
        conv_source = "your quote (conventional_rate_override in assumptions.yaml)"
    elif index is not None:
        conv = conventional_rate(index.value, a)
        conv_source = (
            f"{series_used} {index.value:.3f}% on {index.obs_date} ({_src(index)}) "
            f"+ {float(a.v('loans.investor_addon')):.1f} investor add-on"
        )
        if index.source == "stale-cache":
            notes.append(f"FRED fetch failed; used cached {series_used} from {index.fetched_at[:10]}")
    else:
        raise RunAborted("No mortgage rate: FRED failed, nothing cached under 7 days, and no override set.")

    t_today = fred.latest(a.v("loans.treasury_series"))
    t_base = fred.on_or_before(a.v("loans.treasury_series"), a.v("loans.dscr_base_date"))
    if t_today is None or t_base is None:
        notes.append("5-year Treasury unavailable; DSCR band rates used without the Treasury move")
    rates = RateSet(
        conventional_index=index.value if index else None,
        conventional_index_series=series_used if index else None,
        conventional_index_date=index.obs_date if index else None,
        conventional_rate=round(conv, 3),
        conventional_source=conv_source,
        owner_occupant_rate=round(index.value, 3) if index else None,
        treasury_5y_today=t_today.value if t_today else None,
        treasury_5y_base=t_base.value if t_base else None,
        treasury_5y_date=t_today.obs_date if t_today else None,
        dscr_source=(
            "DSCR Capital Partners indicative grid (Dec 3, 2026), upper end of band, "
            + (f"moved by DGS5 {t_base.value:.2f}% -> {t_today.value:.2f}% ({t_today.obs_date})"
               if t_today and t_base else "no Treasury move applied")
            + ("; overridden by dscr_rate_override" if a.v("loans.dscr_rate_override") is not None else "")
        ),
        notes=notes,
    )
    price_dscr_bands(rates, a, ctx.inputs.down_payment)
    band = ctx.inputs.credit_band or a.v("loans.dscr_default_band")
    if band in rates.dscr_rates:
        rates.crosscheck = crosscheck(
            a.v("loans.dscr_crosscheck_url"), rates.dscr_rates[band]["rate"],
            float(a.v("loans.dscr_crosscheck_tolerance")), transport=dscr_transport,
        )
        if rates.crosscheck.get("warning"):
            rates.notes.append(rates.crosscheck["warning"])
    rates.notes.extend(fred.errors)
    ctx.rates = rates
    return rates


def resolve_vacancy(ctx: RunContext, fred: FredClient, state: str | None) -> Observation | None:
    region = reference.region_for_state(state)
    if region is None:
        return None
    cache = ctx.__dict__.setdefault("vacancy", {})
    if region not in cache:
        cache[region] = fred.latest(ctx.a.v("vacancy_series")[region])
    return cache[region]


def _src(obs: Observation) -> str:
    return {"api": "fetched today", "cache": "cached today", "stale-cache": f"cached {obs.fetched_at[:10]}"}[obs.source]


# ------------------------------------------------------- fetch and bucket ----
def fetch_listings(ctx: RunContext, source: ListingSource, client: RentCastClient) -> None:
    i = ctx.inputs
    filters = ListingFilters(i.property_types, i.min_price, i.max_price, i.min_beds)
    listings = source.fetch_active(i.zip_code, filters)
    for listing in listings:
        ctx.listings[listing.id] = listing
        ctx.records[listing.id] = ListingRecord(id=listing.id)
    ctx.market = MarketStats.model_validate(client.market_stats(i.zip_code).data)
    ctx.note(f"fetched {len(listings)} listings and market stats for {i.zip_code}")


ALLOWED_TYPES = {"single-family": "Single Family", "condo": "Condo", "townhouse": "Townhouse", "multi-family": "Multi-Family"}


def bucket_and_flag(ctx: RunContext) -> dict[int, list[str]]:
    allowed = {ALLOWED_TYPES[t] for t in ctx.inputs.property_types}
    windows: dict[int, list[str]] = {n: [] for n, *_ in WINDOWS}
    for lid, listing in ctx.listings.items():
        rec = ctx.records[lid]
        rec.days_on_market = listing.days_old(ctx.today)
        rec.price_drops = price_drops(listing)
        w = window_for(rec.days_on_market)
        rec.window = w[0] if w else None
        rec.window_label = window_label(rec.window)
        if listing.propertyType not in allowed:
            rec.set_outcome("skipped", "fetched", "OUT_OF_SCOPE_TYPE", f"property type {listing.propertyType} not requested")
        elif w is None:
            rec.set_outcome("skipped", "fetched", "WINDOW", "listed 181 to 364 days ago or age unknown")
        elif not listing.price:
            rec.set_outcome("skipped", "fetched", "NO_PRICE", "listing has no price")
        else:
            windows[w[0]].append(lid)
    return windows


# ---------------------------------------------------------- evaluation ----
def expense_inputs(ctx: RunContext, fred: FredClient, listing: Listing) -> tuple[ExpenseInputs | None, str | None]:
    a = ctx.a
    tax_src, tax_table = reference.county_tax_rates()
    fips = reference.county_fips(listing.stateFips, listing.countyFips)
    if fips and fips in tax_table:
        tax_rate, tax_source = tax_table[fips], f"county {fips} ACS rate ({tax_src.split(',')[0]})"
    else:
        tax_rate = float(a.v("expenses.default_property_tax_rate"))
        tax_source = f"default {tax_rate:.1%} (county {fips or 'unknown'} not in data/county_tax_rates.csv)"
    ins_src, ins_table = reference.state_insurance()
    state = (listing.state or "").upper()
    if state in ins_table:
        ins, ins_source = ins_table[state], f"{state} state average (Insurify, Dec 1, 2026)"
    else:
        ins = float(a.v("expenses.default_state_insurance_annual"))
        ins_source = f"fallback state average (state {state or 'unknown'} not in data/state_insurance.csv)"
    vac = resolve_vacancy(ctx, fred, state)
    if vac is None:
        default = a.v("expenses.default_vacancy_rate")
        if default is None:
            return None, f"no rental vacancy rate for state {state or 'unknown'}"
        vacancy, vac_source = float(default), "assumptions.yaml default"
    else:
        vacancy = vac.value / 100
        vac_source = f"FRED {vac.series} {vac.value:.1f}% ({vac.obs_date}, {reference.region_for_state(state)})"
    return ExpenseInputs(tax_rate, tax_source, ins, ins_source, vacancy, vac_source, listing.hoa_fee, listing.yearBuilt), None


def evaluate_loans(
    ctx: RunContext, price: float, rent: float, exp: ExpenseInputs, extra_loans: list[LoanTerms] | None = None,
    include_standard: bool = True,
) -> dict[str, Any]:
    """Underwrite, stress and gate every loan scenario. Picks qualification and best loan."""
    a, i = ctx.a, ctx.inputs
    assert ctx.rates is not None
    conv, dscr_loans = loan_options(ctx.rates, a, i.credit_band, i.down_payment, i.loan_term)
    loans = ([conv] + dscr_loans if include_standard else []) + (extra_loans or [])
    results = []
    for loan in loans:
        m = underwrite(price, rent, exp, loan, a)
        st = stress_test(price, rent, exp, m, a)
        fails = apply_gates(m, a, st)
        results.append({"metrics": m, "stress": st, "fails": fails, "passes": not fails})
    qualifying_band = i.credit_band or a.v("loans.dscr_default_band")

    def counts(r: dict[str, Any]) -> bool:
        m = r["metrics"]
        if m["loan_kind"] == "dscr":
            return m["band"] == qualifying_band
        return True

    passing = [r for r in results if r["passes"] and counts(r)]
    return {
        "results": results,
        "passing": passing,
        "dscr_bands_passing": [r["metrics"]["band"] for r in results if r["metrics"]["loan_kind"] == "dscr" and r["passes"]],
    }


def checklist_for(listing: Listing, exp: ExpenseInputs | None, a) -> list[str]:
    items = list(STANDARD_CHECKLIST)
    if listing.hoa_fee > 0:
        items.append("HOA present: confirm the HOA allows rentals and get the rental cap")
    if listing.yearBuilt and listing.yearBuilt < int(a.v("expenses.pre_1980_year")):
        items.append("Built before 1980: check for galvanized or polybutylene plumbing and an outdated electrical panel")
    if (listing.state or "").upper() in reference.HOMESTEAD_STATES:
        items.append("Property tax: county rates reflect owner-occupied homestead exemptions; a rental likely pays more")
    if exp and "fallback" in exp.insurance_source:
        items.append("Insurance used a fallback state average; a real quote is required")
    if exp and exp.tax_source.startswith("default"):
        items.append("Property tax used the default rate; look up the actual tax bill")
    return items


def evaluate_listing(ctx: RunContext, client: RentCastClient, fred: FredClient, lid: str) -> None:
    listing, rec = ctx.listings[lid], ctx.records[lid]
    before = client.calls_this_run()
    try:
        _evaluate(ctx, client, fred, listing, rec)
    except CallCapReached:
        raise
    except Exception as exc:  # API failure: skip and name it, never estimate
        rec.set_outcome("skipped", rec.stage, "API_ERROR", safe_error(exc)[:300])
        ctx.note(f"skipped {lid}: {exc}")
    finally:
        rec.calls_spent += client.calls_this_run() - before


def _units(ctx: RunContext, client: RentCastClient, listing: Listing, rec: ListingRecord) -> int | None:
    if listing.propertyType != "Multi-Family":
        return 1
    fetched = client.property_record(listing)
    ctx.property_records[listing.id] = fetched.data
    rec.provenance["property_record"] = fetched.provenance()
    pr = PropertyRecord.model_validate(fetched.data or {})
    units = pr.features.unitCount if pr.features else None
    if not units or units > 4:
        return None
    return int(units)


def _evaluate(ctx: RunContext, client: RentCastClient, fred: FredClient, listing: Listing, rec: ListingRecord) -> None:
    a = ctx.a
    price = float(listing.price)
    rec.stage = "near-market"
    units = _units(ctx, client, listing, rec)
    if units is None:
        rec.set_outcome("skipped", "near-market", "UNIT_COUNT", "multi-family with no unit count or more than 4 units")
        return
    rec.units = units

    fetched_v = client.value_estimate(listing)
    ctx.value_estimates[listing.id] = fetched_v.data
    rec.provenance["value_estimate"] = fetched_v.provenance()
    nm = near_market(price, ValueEstimate.model_validate(fetched_v.data), a)
    rec.value = nm
    if not nm["pass"]:
        rec.set_outcome("rejected", "near-market", nm["rule"], nm["reason"])
        return

    rec.stage = "rent check"
    per_unit_beds = listing.bedrooms / units if listing.bedrooms and units > 1 else listing.bedrooms
    per_unit_sqft = listing.squareFootage / units if listing.squareFootage and units > 1 else listing.squareFootage
    per_unit_baths = listing.bathrooms / units if listing.bathrooms and units > 1 else listing.bathrooms
    fetched_r = client.rent_estimate(listing, bedrooms=per_unit_beds, bathrooms=per_unit_baths,
                                     square_footage=per_unit_sqft)
    ctx.rent_estimates[listing.id] = fetched_r.data
    rec.provenance["rent_estimate"] = fetched_r.provenance()
    rv = underwriting_rent(RentEstimate.model_validate(fetched_r.data), a,
                           subject_beds=per_unit_beds, subject_sqft=per_unit_sqft)
    rv["units"] = units
    rv["per_unit_rent"] = rv["underwriting_rent"]
    rv["underwriting_rent"] = rv["underwriting_rent"] * units
    if units > 1:
        rv["unit_assumption"] = f"per-unit estimate x {units} units, assumes similar units"
    rec.rent = rv
    if not rv["pass"]:
        rec.set_outcome("rejected", "rent check", "RENT_CONFIDENCE", rv["reason"])
        return

    rec.stage = "gates"
    exp, err = expense_inputs(ctx, fred, listing)
    rec.checklist = checklist_for(listing, exp, a)
    if exp is None:
        rec.set_outcome("skipped", "gates", "NO_VACANCY", err)
        return
    rec.expense_sources = {"tax": exp.tax_source, "tax_rate": exp.tax_rate, "insurance": exp.insurance_source,
                           "vacancy": exp.vacancy_source, "vacancy_rate": exp.vacancy}
    ev = evaluate_loans(ctx, price, rv["underwriting_rent"], exp)
    rec.loans = [_loan_row(r) for r in ev["results"]]
    rec.dscr_bands_passing = ev["dscr_bands_passing"]
    if not ev["passing"]:
        worst = _closest(ev["results"])
        first = worst["fails"][0]
        stage = "stress test" if all(f["code"].startswith("STRESS") for f in worst["fails"]) else "gates"
        rec.set_outcome("rejected", stage, first["code"],
                        f"{worst['metrics']['loan']}: " + "; ".join(f["text"] for f in worst["fails"]))
        return

    seller = {"price_drop": rec.price_drops.get("dropped") or rec.price_drops.get("relisted_lower"),
              "days_on_market": rec.days_on_market}
    scored = [(score(r["metrics"], r["stress"], seller, a, discount=nm["discount"]), r) for r in ev["passing"]]
    best_score, best = max(scored, key=lambda s: s[0]["total"])
    rec.score = best_score
    rec.best_loan = best["metrics"]["loan"]
    rec.passing_loans = [r["metrics"]["loan"] for r in ev["passing"]]
    rec.set_outcome("qualified", "gates", None, None)


def _loan_row(r: dict[str, Any]) -> dict[str, Any]:
    return {**r["metrics"], **r["stress"], "passes": r["passes"], "fails": r["fails"]}


def _closest(results: list[dict[str, Any]]) -> dict[str, Any]:
    """The loan that came closest to passing (fewest failed gates; conventional on ties)."""
    return min(results, key=lambda r: (len(r["fails"]), r["metrics"]["loan_kind"] != "conventional"))


def evaluate_windows(ctx: RunContext, client: RentCastClient, fred: FredClient, windows: dict[int, list[str]]) -> None:
    """Prefilter each window on zip stats, then spend AVM calls on the best candidates.

    Stops at max_deals qualified, the candidate cap, the call cap, or when windows run out.
    """
    a, i = ctx.a, ctx.inputs
    assert ctx.market is not None and ctx.rates is not None
    max_deals = int(a.v("run.max_deals"))
    cap = int(a.v("screens.max_candidates_per_run"))
    evaluated = 0
    stop_reason = "windows done"
    funnel: dict[str, Any] = {"per_window": {}}
    for number, label, *_ in WINDOWS:
        ids = windows.get(number, [])
        funnel["per_window"][label] = {"listings": len(ids), "passed_prefilter": 0, "evaluated": 0}
        passed = []
        for lid in ids:
            listing, rec = ctx.listings[lid], ctx.records[lid]
            rec.stage = "prefilter"
            units_guess = 1  # unit count is unknown until the paid property record call
            sc = quick_screens(float(listing.price), listing.bedrooms, ctx.market, a,
                               annual_rate=ctx.rates.conventional_rate / 100, down_payment=i.down_payment,
                               years=i.loan_term, units=units_guess)
            rec.screens = sc
            if sc["pass"]:
                passed.append(lid)
            else:
                rec.set_outcome("rejected", "prefilter", "PREFILTER", sc["reason"])
        passed.sort(key=lambda lid: ctx.records[lid].screens["fifty_pct_cash_flow"], reverse=True)
        funnel["per_window"][label]["passed_prefilter"] = len(passed)
        for rank, lid in enumerate(passed, start=1):
            ctx.records[lid].prefilter_rank = rank
        for lid in passed:
            rec = ctx.records[lid]
            if len(ctx.qualified()) >= max_deals:
                rec.set_outcome("skipped", "prefilter", "QUOTA_MET", f"{max_deals} deals already found")
                stop_reason = "deal quota met"
                continue
            if evaluated >= cap:
                rec.set_outcome("skipped", "prefilter", "CANDIDATE_CAP", f"candidate cap of {cap} reached")
                stop_reason = "candidate cap reached"
                continue
            try:
                evaluate_listing(ctx, client, fred, lid)
            except CallCapReached as exc:
                rec.set_outcome("skipped", rec.stage, "CALL_CAP", str(exc))
                stop_reason = "call cap reached"
                ctx.note(str(exc))
                evaluated = cap  # nothing more can be spent
                continue
            evaluated += 1
            funnel["per_window"][label]["evaluated"] += 1
    funnel["stop_reason"] = stop_reason
    ctx.funnel.update(funnel)


def funnel_counts(ctx: RunContext) -> dict[str, Any]:
    recs = list(ctx.records.values())
    by_rule: dict[str, int] = {}
    for r in recs:
        if r.rule:
            by_rule[r.rule] = by_rule.get(r.rule, 0) + 1
    return {
        "fetched": len(recs),
        "prefilter_rejected": sum(1 for r in recs if r.rule == "PREFILTER"),
        "evaluated": sum(1 for r in recs if r.value),
        "near_market_rejected": sum(1 for r in recs if r.rule in ("NEAR_MARKET", "VALUE_RANGE", "VALUE_COMPS")),
        "rent_rejected": sum(1 for r in recs if r.rule == "RENT_CONFIDENCE"),
        "gates_failed": sum(1 for r in recs if r.outcome == "rejected" and r.stage in ("gates", "stress test")),
        "reviewer_rejected": sum(1 for r in recs if r.stage == "Deal Reviewer" and r.outcome == "rejected"),
        "qualified": len(ctx.qualified()),
        "hack_deals": len(ctx.hack_deals()),
        "skipped": sum(1 for r in recs if r.outcome == "skipped"),
        "by_rule": by_rule,
        **{k: v for k, v in ctx.funnel.items()},
    }


__all__ = ["BANDS"]
