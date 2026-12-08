#!/usr/bin/env python
"""deal-finder CLI: one zip, one or more recipients, one email.

    deal-finder --zip 30318 --emails you@example.com,partner@example.com --min-beds 3 --max-price 350000
    deal-finder --zip 30318 --emails you@example.com --fixtures tests/fixtures/synthetic_30318 --dry-run
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

from deal_finder.config import DEFAULT_ASSUMPTIONS, PROJECT_ROOT, Assumptions
from deal_finder.run_context import RunContext, RunInputs

BANDS = ["760+", "720-759", "680-719", "660-679"]
TYPES = ["single-family", "condo", "townhouse", "multi-family"]


def _csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]


def _types(value: str) -> list[str]:
    items = _csv(value)
    bad = [t for t in items if t not in TYPES]
    if bad:
        raise argparse.ArgumentTypeError(f"unknown property types {bad}; choose from {TYPES}")
    return items


def _pct(value: str) -> float:
    v = float(value.rstrip("%"))
    return v / 100 if v > 1 else v


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="deal-finder", description="Find rental deals in one zip and email them.")
    p.add_argument("--zip", required=True, dest="zip_code", help="one 5-digit zip")
    p.add_argument("--emails", required=True, type=_csv, help="comma-separated recipients, no spaces")
    p.add_argument("--property-types", type=_types, default=["single-family", "condo", "townhouse"],
                   help="comma-separated: single-family,condo,townhouse,multi-family")
    p.add_argument("--credit-band", choices=BANDS, default=None)
    p.add_argument("--min-price", type=float)
    p.add_argument("--max-price", type=float)
    p.add_argument("--min-beds", type=float)
    p.add_argument("--down-payment", type=_pct, default=None, help="e.g. 25 or 0.25 (default from assumptions.yaml)")
    p.add_argument("--loan-term", type=int, default=None, help="years (default 30)")
    p.add_argument("--min-cash-flow", type=float, default=None, help="dollars a month (default 200)")
    p.add_argument("--no-cache", action="store_true", help="force fresh API calls")
    p.add_argument("--allow-overage", action="store_true", help="allow RentCast calls past the monthly cap")
    p.add_argument("--dry-run", action="store_true", help="build and verify the email but do not send it")
    p.add_argument("--fixtures", type=Path, help="replay saved responses from this folder (no keys, no billed calls)")
    p.add_argument("--assumptions", type=Path, default=DEFAULT_ASSUMPTIONS)
    p.add_argument("--runs-dir", type=Path, default=PROJECT_ROOT / "runs")
    p.add_argument("--verbose", action="store_true")
    return p


def build_flow(args: argparse.Namespace, llm_factory=None, sender=None):
    """Wire the clients, run folder and agents. Tests pass a stub llm_factory and sender."""
    from deal_finder.crew.crew import DEFAULT_MODEL, make_llm
    from deal_finder.fixtures import FixtureTransport
    from deal_finder.flow import DealFinderFlow, FlowDeps
    from deal_finder.rates.fred import FredClient
    from deal_finder.rentcast.cache import Cache
    from deal_finder.rentcast.client import RentCastClient
    from deal_finder.report.send import send
    from deal_finder.sources.rentcast_listings import RentCastListingSource

    base = Assumptions.load(args.assumptions)
    a = base.with_overrides({
        "loans.down_payment": args.down_payment,
        "loans.term_years": args.loan_term,
        "gates.min_cash_flow_monthly": args.min_cash_flow,
    })
    inputs = RunInputs(
        zip_code=args.zip_code, emails=args.emails, property_types=args.property_types,
        credit_band=args.credit_band, min_price=args.min_price, max_price=args.max_price, min_beds=args.min_beds,
        down_payment=float(a.v("loans.down_payment")), loan_term=int(a.v("loans.term_years")),
        min_cash_flow=float(a.v("gates.min_cash_flow_monthly")),
        no_cache=args.no_cache, allow_overage=args.allow_overage, dry_run=args.dry_run or bool(args.fixtures),
    )
    ctx = RunContext(inputs, a, args.runs_dir)
    if args.fixtures:
        transport = FixtureTransport(args.fixtures)
        cache = Cache(":memory:")  # replays never touch the real call counters
        rc_key = fred_key = "fixture"
        ctx.note(f"replaying fixtures from {args.fixtures}; email will not be sent")
    else:
        transport = None
        cache = Cache(PROJECT_ROOT / ".cache" / "deal_finder.sqlite")
        rc_key, fred_key = os.getenv("RENTCAST_API_KEY"), os.getenv("FRED_API_KEY")
    client = RentCastClient(rc_key, cache, a, ctx.run_id, use_cache=not args.no_cache,
                            allow_overage=args.allow_overage, transport=transport, recorder=ctx.record_raw)
    fred = FredClient(fred_key, cache, ctx.run_id, max_age_days=int(a.v("loans.rate_cache_max_age_days")),
                      use_cache=not args.no_cache, transport=transport, recorder=ctx.record_raw)
    ctx.__dict__["model_name"] = os.getenv("LLM_MODEL", DEFAULT_MODEL)
    deps = FlowDeps(ctx=ctx, client=client, fred=fred, source=RentCastListingSource(client),
                    llm_factory=llm_factory or make_llm, sender=sender or send, dscr_transport=transport,
                    verbose=args.verbose)
    return DealFinderFlow(deps, tracing=False), ctx


def cli(argv: list[str] | None = None) -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    args = parser().parse_args(argv)
    flow, ctx = build_flow(args)
    try:
        flow.kickoff()
    except Exception as exc:
        print(f"\nRun failed: {exc}\nRun folder: {ctx.run_dir}", file=sys.stderr)
        return 1
    s = flow.state
    print(f"\n{s.subject}\nStatus: {s.status}\nDeals: {s.deals}, hack opportunities: {s.hack_deals}\nRun folder: {s.run_dir}")
    return 0


def kickoff() -> None:
    """`crewai run` entry point: reads the same flags as deal-finder."""
    sys.exit(cli())


def plot() -> None:
    from deal_finder.flow import DealFinderFlow

    DealFinderFlow().plot("deal_finder_flow")


if __name__ == "__main__":
    sys.exit(cli())
