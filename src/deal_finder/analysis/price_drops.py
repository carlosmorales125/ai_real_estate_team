"""Read a listing's `history` for price drops and lower relists."""

from __future__ import annotations

from typing import Any

from deal_finder.rentcast.models import Listing


def price_drops(listing: Listing) -> dict[str, Any]:
    """Price drops in the current listing period, and relists at a lower price.

    Returns {"dropped": bool, "relisted_lower": bool, "drops": [...], "max_drop_amount", "max_drop_pct"}.
    Each drop is {date, old_price, new_price, pct, kind} where kind is "drop" or "relisted lower".
    """
    current = listing.price
    events = sorted(
        ((d, e) for d, e in listing.history.items() if e.price is not None),
        key=lambda item: item[0],
    )
    drops: list[dict[str, Any]] = []
    if current is None or not events:
        return {"dropped": False, "relisted_lower": False, "drops": [], "max_drop_amount": 0.0, "max_drop_pct": 0.0}

    period = listing.listedDate
    same_period = [(d, e) for d, e in events if e.listedDate == period] if period else events
    prev_price: float | None = None
    for d, e in same_period:
        if prev_price is not None and e.price is not None and e.price < prev_price:
            drops.append({"date": d, "old_price": prev_price, "new_price": e.price,
                          "pct": e.price / prev_price - 1, "kind": "drop"})
        prev_price = e.price
    if prev_price is not None and current < prev_price:
        # the latest change is not in history yet: compare against the last recorded price
        drops.append({"date": "current price", "old_price": prev_price, "new_price": current,
                      "pct": current / prev_price - 1, "kind": "drop"})

    period_high = max([e.price for _, e in same_period if e.price is not None] + [current])
    dropped = current < period_high
    if not dropped:
        drops = []  # price recovered to the period high: no drop to report

    relisted_lower = False
    if period:
        earlier = [e for d, e in events if e.listedDate and e.listedDate < period and e.price]
        if earlier:
            last_prior = earlier[-1]
            if last_prior.price and current < last_prior.price:
                relisted_lower = True
                drops.append({"date": period, "old_price": last_prior.price, "new_price": current,
                              "pct": current / last_prior.price - 1, "kind": "relisted lower"})

    max_amount = max((d["old_price"] - d["new_price"] for d in drops), default=0.0)
    max_pct = min((d["pct"] for d in drops), default=0.0)
    return {
        "dropped": dropped,
        "relisted_lower": relisted_lower,
        "drops": drops,
        "max_drop_amount": max_amount,
        "max_drop_pct": max_pct,
    }
