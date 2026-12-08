"""Audit workbook: one row per listing fetched, so a person can check every decision."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Callable

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from deal_finder.analysis.loans import BANDS
from deal_finder.analysis.pipeline import funnel_counts
from deal_finder.report.render import search_link
from deal_finder.run_context import ListingRecord, RunContext

OUTCOME_ORDER = {"qualified": 0, "hack opportunity": 1, "rejected": 2, "skipped": 3}


def _n(x: Any) -> Any:
    if isinstance(x, float) and not math.isfinite(x):
        return None
    return x


def _loan(rec: ListingRecord, kind: str, band: str | None = None) -> dict[str, Any]:
    for loan in rec.loans:
        if loan["loan_kind"] == kind and (band is None or loan.get("band") == band):
            return loan
    return {}


Col = tuple[str, str, Callable[[RunContext, ListingRecord], Any]]


def columns(ctx: RunContext) -> list[Col]:
    L = lambda r: ctx.listings[r.id]  # noqa: E731
    band = ctx.inputs.credit_band or ctx.a.v("loans.dscr_default_band")
    conv = lambda r: _loan(r, "conventional")  # noqa: E731
    dscr = lambda r: _loan(r, "dscr", band)  # noqa: E731
    opex = lambda r: (conv(r) or dscr(r)).get("opex", {})  # noqa: E731
    cols: list[Col] = [
        ("Identity", "RentCast ID", lambda c, r: r.id),
        ("Identity", "MLS number", lambda c, r: L(r).mlsNumber),
        ("Identity", "Address", lambda c, r: L(r).formattedAddress),
        ("Identity", "Property type", lambda c, r: L(r).propertyType),
        ("Identity", "Beds", lambda c, r: L(r).bedrooms),
        ("Identity", "Baths", lambda c, r: L(r).bathrooms),
        ("Identity", "Sq ft", lambda c, r: L(r).squareFootage),
        ("Identity", "Year built", lambda c, r: L(r).yearBuilt),
        ("Identity", "Units", lambda c, r: r.units),
        ("Identity", "Address search link", lambda c, r: search_link(L(r).formattedAddress)),
        ("Listing", "List price", lambda c, r: L(r).price),
        ("Listing", "Days on market", lambda c, r: r.days_on_market),
        ("Listing", "Search window", lambda c, r: r.window_label),
        ("Listing", "Price drop", lambda c, r: "yes" if r.price_drops.get("dropped") else "no"),
        ("Listing", "Drop amount", lambda c, r: r.price_drops.get("max_drop_amount") or None),
        ("Listing", "Drop %", lambda c, r: r.price_drops.get("max_drop_pct") or None),
        ("Listing", "Relisted lower", lambda c, r: "yes" if r.price_drops.get("relisted_lower") else "no"),
        ("Outcome", "Outcome", lambda c, r: r.outcome),
        ("Outcome", "Stage reached", lambda c, r: r.stage),
        ("Outcome", "Reject rule code", lambda c, r: r.rule),
        ("Outcome", "Reason", lambda c, r: r.reason),
        ("Outcome", "RentCast calls spent", lambda c, r: r.calls_spent),
        ("Quick screens", "Zip median rent used", lambda c, r: r.screens.get("stand_in_rent")),
        ("Quick screens", "Rough rent-to-price", lambda c, r: r.screens.get("rent_to_price")),
        ("Quick screens", "GRM", lambda c, r: r.screens.get("grm")),
        ("Quick screens", "Zip median GRM", lambda c, r: r.screens.get("zip_grm")),
        ("Quick screens", "50%-rule cash flow", lambda c, r: r.screens.get("fifty_pct_cash_flow")),
        ("Quick screens", "Prefilter rank", lambda c, r: r.prefilter_rank),
        ("Value", "Value estimate", lambda c, r: r.value.get("value_estimate")),
        ("Value", "Range low", lambda c, r: r.value.get("range_low")),
        ("Value", "Range high", lambda c, r: r.value.get("range_high")),
        ("Value", "Sale comps", lambda c, r: r.value.get("sale_comps")),
        ("Value", "Discount to value", lambda c, r: r.value.get("discount")),
        ("Rent", "Rent estimate", lambda c, r: r.rent.get("rent_estimate")),
        ("Rent", "Rent range low", lambda c, r: r.rent.get("range_low")),
        ("Rent", "Rent range high", lambda c, r: r.rent.get("range_high")),
        ("Rent", "Comps within radius", lambda c, r: r.rent.get("comps_kept")),
        ("Rent", "Median of top comps", lambda c, r: r.rent.get("top_comps_median")),
        ("Rent", "Underwriting rent", lambda c, r: r.rent.get("underwriting_rent")),
        ("Rent", "Rent confidence pass", lambda c, r: (("yes" if r.rent.get("pass") else "no") if r.rent else None)),
        ("Expenses (monthly)", "Tax", lambda c, r: opex(r).get("tax")),
        ("Expenses (monthly)", "Tax rate source", lambda c, r: r.expense_sources.get("tax")),
        ("Expenses (monthly)", "Insurance", lambda c, r: opex(r).get("insurance")),
        ("Expenses (monthly)", "Vacancy", lambda c, r: opex(r).get("vacancy")),
        ("Expenses (monthly)", "Vacancy % and region", lambda c, r: r.expense_sources.get("vacancy")),
        ("Expenses (monthly)", "Management", lambda c, r: opex(r).get("management")),
        ("Expenses (monthly)", "Leasing fee", lambda c, r: opex(r).get("leasing_fee")),
        ("Expenses (monthly)", "Maintenance", lambda c, r: opex(r).get("maintenance")),
        ("Expenses (monthly)", "CapEx", lambda c, r: opex(r).get("capex")),
        ("Expenses (monthly)", "HOA", lambda c, r: opex(r).get("hoa")),
        ("Expenses (monthly)", "Total", lambda c, r: opex(r).get("total")),
    ]
    for name, get in (("Conventional loan", conv), ("DSCR loan", dscr)):
        if name == "DSCR loan":
            cols.append((name, "Credit band used", lambda c, r, g=get: g(r).get("band")))
            cols.append((name, "Points", lambda c, r, g=get: g(r).get("points")))
            cols.append((name, "Lender DSCR", lambda c, r, g=get: g(r).get("lender_dscr")))
        for label, key in (("Rate", "rate"), ("P&I", "p_and_i"), ("Cash flow /mo", "cash_flow_monthly"),
                           ("Cash-on-cash", "cash_on_cash"), ("Cap rate", "cap_rate"), ("DSCR", "dscr"),
                           ("Stressed cash flow /mo", "stressed_cash_flow_monthly"),
                           ("Repair payback months", "repair_payback_months")):
            cols.append((name, f"{label} ({'conv' if name.startswith('Conv') else 'DSCR'})",
                         lambda c, r, g=get, k=key: g(r).get(k)))
        cols.append((name, f"Passes all gates ({'conv' if name.startswith('Conv') else 'DSCR'})",
                     lambda c, r, g=get: (("yes" if g(r).get("passes") else "no") if g(r) else None)))
    if not ctx.inputs.credit_band:
        for b in BANDS:
            cols.append(("DSCR loan", f"Cash flow /mo at {b}", lambda c, r, b=b: _loan(r, "dscr", b).get("cash_flow_monthly")))
    cols += [
        ("Score", "Total score", lambda c, r: r.score.get("total")),
        ("Score", "Points per factor", lambda c, r: ", ".join(f"{k} {v}" for k, v in r.score.get("parts", {}).items()) or None),
        ("Deal Reviewer", "Decision", lambda c, r: r.reviewer.get("decision")),
        ("Deal Reviewer", "Reason", lambda c, r: r.reviewer.get("reason")),
        ("Deal Reviewer", "Risk notes", lambda c, r: "; ".join(r.reviewer.get("risk_notes", [])) or None),
        ("Rent Hacker", "Triggered", lambda c, r: "yes" if r.hacker else "no"),
        ("Rent Hacker", "Trigger", lambda c, r: "; ".join(r.hack_triggers + r.hacker.get("property_triggers", [])) or None),
        ("Rent Hacker", "Strategy", lambda c, r: r.hacker.get("strategy")),
        ("Rent Hacker", "Hacked rent", lambda c, r: r.hacker.get("hacked_rent")),
        ("Rent Hacker", "Parts", lambda c, r: ", ".join(f"{k} {v:.0f}" for k, v in (r.hacker.get("parts") or {}).items() if v) or None),
        ("Rent Hacker", "Uplift", lambda c, r: r.hacker.get("uplift")),
        ("Rent Hacker", "Decision", lambda c, r: r.hacker.get("decision")),
        ("Rent Hacker", "Reason", lambda c, r: r.hacker.get("reason") or r.hacker.get("explanation")),
        ("Human review", "Human verdict", lambda c, r: None),
        ("Human review", "Human notes", lambda c, r: None),
        ("Human review", "Suggested fix (rule, prompt or data)", lambda c, r: None),
    ]
    return cols


PCT_COLS = {"Drop %", "Rough rent-to-price", "Discount to value", "Cash-on-cash (conv)", "Cap rate (conv)",
            "Cash-on-cash (DSCR)", "Cap rate (DSCR)", "Uplift"}


def write_workbook(ctx: RunContext, path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Listings"
    cols = columns(ctx)
    bold = Font(bold=True)
    fill = PatternFill("solid", fgColor="E8EEF7")
    for j, (group, name, _) in enumerate(cols, start=1):
        ws.cell(row=1, column=j, value=group).font = bold
        cell = ws.cell(row=2, column=j, value=name)
        cell.font, cell.fill = bold, fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.column_dimensions[get_column_letter(j)].width = 14 if name not in ("Address", "Reason") else 36
    recs = sorted(ctx.records.values(), key=lambda r: (OUTCOME_ORDER.get(r.outcome, 9), -(r.score.get("total") or 0)))
    for i, rec in enumerate(recs, start=3):
        for j, (_, name, get) in enumerate(cols, start=1):
            cell = ws.cell(row=i, column=j, value=_n(get(ctx, rec)))
            if name in PCT_COLS:
                cell.number_format = "0.0%"
    last = get_column_letter(len(cols))
    ws.freeze_panes = "B3"
    ws.auto_filter.ref = f"A2:{last}{max(2, len(recs) + 2)}"
    verdict_col = get_column_letter(next(j for j, (_, n, _) in enumerate(cols, start=1) if n == "Human verdict"))
    dv = DataValidation(type="list", formula1='"agree,wrong reject,wrong pass,data problem"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{verdict_col}3:{verdict_col}{max(3, len(recs) + 2)}")

    _summary_sheet(wb, ctx)
    _rates_sheet(wb, ctx)
    _comps_sheet(wb, ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    _no_formulas(wb)
    wb.save(path)
    return path


def _no_formulas(wb: Workbook) -> None:
    """Store any text starting with '=' as literal text. Cells hold API and agent text, never our own formulas."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"


def _kv(ws, rows: list[tuple[Any, ...]]) -> None:
    for r in rows:
        ws.append([_n(x) if not isinstance(x, (dict, list)) else str(x) for x in r])
    ws.column_dimensions["A"].width = 34
    ws.column_dimensions["B"].width = 60


def _summary_sheet(wb: Workbook, ctx: RunContext) -> None:
    ws = wb.create_sheet("Run summary")
    f = funnel_counts(ctx)
    rows: list[tuple[Any, ...]] = [("Run ID", ctx.run_id), ("Run date", ctx.today.isoformat()),
                                   ("Model", ctx.__dict__.get("model_name", ""))]
    rows += [(f"Input: {k}", str(v)) for k, v in ctx.inputs.model_dump().items()]
    rows += [(f"Funnel: {k}", v) for k, v in f.items() if not isinstance(v, dict)]
    rows += [(f"Window: {k}", str(v)) for k, v in f.get("per_window", {}).items()]
    rows += [(f"Rejects by rule: {k}", v) for k, v in f.get("by_rule", {}).items()]
    rows += [(f"Calls: {k}", v) for k, v in ctx.__dict__.get("calls_by_endpoint", {}).items()]
    rows += [("RentCast calls left this month", ctx.__dict__.get("calls_left_month"))]
    _kv(ws, [("Setting", "Value")] + rows)


def _rates_sheet(wb: Workbook, ctx: RunContext) -> None:
    ws = wb.create_sheet("Rates and assumptions")
    ws.append(["Setting", "Value", "Kind", "Source", "Date", "Note"])
    r = ctx.rates
    if r:
        ws.append(["Conventional rate (%)", r.conventional_rate, "sourced", r.conventional_source, r.conventional_index_date, ""])
        ws.append(["Owner-occupant rate (%)", r.owner_occupant_rate, "sourced", r.conventional_index_series, r.conventional_index_date, "index without investor add-on"])
        ws.append(["5-yr Treasury today (%)", r.treasury_5y_today, "sourced", "FRED DGS5", r.treasury_5y_date, ""])
        ws.append(["5-yr Treasury at grid date (%)", r.treasury_5y_base, "sourced", "FRED DGS5", ctx.a.v("loans.dscr_base_date"), ""])
        for band, v in r.dscr_rates.items():
            ws.append([f"DSCR {band} rate (%)", v["rate"], "sourced", r.dscr_source, "", f"{v['points']} points"])
        for note in r.notes:
            ws.append(["Note", note, "", "", "", ""])
        if r.crosscheck:
            ws.append(["DSCR cross-check", str(r.crosscheck), "unverified", r.crosscheck.get("url"), "", ""])
    for region, obs in ctx.__dict__.get("vacancy", {}).items():
        if obs:
            ws.append([f"Vacancy {region} (%)", obs.value, "sourced", obs.url, obs.obs_date, obs.source])
    for row in ctx.a.flatten():
        ws.append([row["setting"], str(row["value"]), row["kind"], row["source"], row["date"], row["note"]])
    for col, w in zip("ABCDEF", (34, 14, 10, 60, 12, 40)):
        ws.column_dimensions[col].width = w


def _comps_sheet(wb: Workbook, ctx: RunContext) -> None:
    ws = wb.create_sheet("Comps")
    ws.append(["Listing ID", "Kind", "Comp address", "Distance mi", "Beds", "Baths", "Sq ft", "Rent or price",
               "Days old", "Correlation", "Kept", "Why"])
    for lid, rec in ctx.records.items():
        for c in rec.rent.get("comps", []):
            ws.append([lid, "rent", c.get("formattedAddress"), c.get("distance"), c.get("bedrooms"), c.get("bathrooms"),
                       c.get("squareFootage"), c.get("price"), c.get("daysOld"), c.get("correlation"),
                       "yes" if c.get("kept") else "no", c.get("why")])
        for c in ctx.value_estimates.get(lid, {}).get("comparables", []):
            ws.append([lid, "sale", c.get("formattedAddress"), c.get("distance"), c.get("bedrooms"), c.get("bathrooms"),
                       c.get("squareFootage"), c.get("price"), c.get("daysOld"), c.get("correlation"), "yes", "sale comp"])
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["C"].width = 40
