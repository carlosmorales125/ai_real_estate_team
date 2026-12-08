"""Verify the email and workbook against the run data before anything is sent.

Any mismatch raises VerificationError and the run fails instead of sending.
"""

from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook

from deal_finder.crew.schemas import EmailNarrative, find_figures
from deal_finder.report.render import FIGURE_TOKEN, FigureTracker
from deal_finder.run_context import RunContext

ID_IN_EMAIL = re.compile(r"RentCast ID: \[([^\]]+)\]")


class VerificationError(RuntimeError):
    pass


def verify_narrative(ctx: RunContext, narrative: EmailNarrative) -> list[str]:
    problems = []
    final_ids = {r.id for r in ctx.qualified()} | {r.id for r in ctx.hack_deals()}
    for note in narrative.deal_notes + narrative.hack_notes:
        if note.listing_id not in ctx.listings:
            problems.append(f"note for unknown listing ID {note.listing_id!r}")
        elif note.listing_id not in final_ids:
            problems.append(f"note for listing {note.listing_id!r} that is not in the final deal list")
    for text in find_figures(narrative):
        problems.append(f"agent text contains a figure: {text[:120]!r}")
    for rec in ctx.records.values():
        for text in find_figures({"r": rec.reviewer.get("reason", ""), "n": rec.reviewer.get("risk_notes", []),
                                  "h": rec.hacker.get("explanation", "")}):
            problems.append(f"agent note on {rec.id} contains a figure: {text[:120]!r}")
    return problems


def verify_email(ctx: RunContext, html: str, text: str, tracker: FigureTracker) -> list[str]:
    problems = []
    visible_html = re.sub(r"<[^>]+>", " ", html)  # tag attributes (CSS widths) are not figures
    for name, body in (("html", visible_html), ("text", text)):
        for fig in FIGURE_TOKEN.findall(body):
            if fig not in tracker.allowed:
                problems.append(f"{name} email figure {fig!r} does not match any computed value")
    shown_ids = set(ID_IN_EMAIL.findall(text)) | set(ID_IN_EMAIL.findall(html))
    for lid in shown_ids:
        if lid not in ctx.listings:
            problems.append(f"email shows listing ID {lid!r} that is not in this run's RentCast data")
    expected = {r.id for r in ctx.qualified()} | {r.id for r in ctx.hack_deals()}
    for lid in expected:
        if lid not in shown_ids:
            problems.append(f"deal {lid!r} is missing from the email")
    return problems


def verify_workbook(ctx: RunContext, path: Path) -> list[str]:
    problems = []
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb["Listings"]
    rows = list(ws.iter_rows(values_only=True))
    header = list(rows[1]) if len(rows) > 1 else []
    try:
        id_col = header.index("RentCast ID")
        price_col = header.index("List price")
        score_col = header.index("Total score")
        outcome_col = header.index("Outcome")
    except ValueError as exc:
        return [f"workbook header missing a column: {exc}"]
    seen = {}
    for row in rows[2:]:
        if row[id_col] is None:
            continue
        seen[str(row[id_col])] = row
    if set(seen) != set(ctx.records):
        missing = set(ctx.records) - set(seen)
        extra = set(seen) - set(ctx.records)
        problems.append(f"workbook IDs differ from run data (missing {sorted(missing)[:5]}, extra {sorted(extra)[:5]})")
    for lid, rec in ctx.records.items():
        row = seen.get(lid)
        if row is None:
            continue
        listing = ctx.listings[lid]
        if listing.price is not None and abs(float(row[price_col] or 0) - float(listing.price)) > 0.5:
            problems.append(f"workbook list price for {lid} does not match RentCast")
        if row[outcome_col] != rec.outcome:
            problems.append(f"workbook outcome for {lid} does not match the run")
        if rec.score and abs(float(row[score_col] or 0) - float(rec.score["total"])) > 0.05:
            problems.append(f"workbook score for {lid} does not match the run")
    return problems


def verify_all(ctx: RunContext, narrative: EmailNarrative, html: str, text: str, tracker: FigureTracker,
               workbook: Path) -> None:
    problems = verify_narrative(ctx, narrative) + verify_email(ctx, html, text, tracker) + verify_workbook(ctx, workbook)
    if problems:
        raise VerificationError("Verification failed; email not sent:\n- " + "\n- ".join(problems))
