"""Bucket listings into non-overlapping search windows by days on market."""

from __future__ import annotations

from datetime import date

from deal_finder.rentcast.models import Listing

# (number, label, min_days, max_days or None), processed newest first
WINDOWS: list[tuple[int, str, int, int | None]] = [
    (1, "Listed in the last 24 hours", 0, 1),
    (2, "2 to 30 days", 2, 30),
    (3, "31 to 60 days", 31, 60),
    (4, "61 to 90 days", 61, 90),
    (5, "91 to 180 days", 91, 180),
    (6, "Stale: 365 days or more", 365, None),
]


def window_for(days_old: int | None) -> tuple[int, str] | None:
    """Window for a listing age; None means skipped (181-364 days or unknown)."""
    if days_old is None:
        return None
    for number, label, lo, hi in WINDOWS:
        if days_old >= lo and (hi is None or days_old <= hi):
            return number, label
    return None


def bucket(listings: list[Listing], today: date) -> dict[int, list[Listing]]:
    out: dict[int, list[Listing]] = {n: [] for n, *_ in WINDOWS}
    for listing in listings:
        w = window_for(listing.days_old(today))
        if w:
            out[w[0]].append(listing)
    return out


def window_label(number: int | None) -> str:
    for n, label, *_ in WINDOWS:
        if n == number:
            return label
    return "Skipped (181 to 364 days or unknown age)"
