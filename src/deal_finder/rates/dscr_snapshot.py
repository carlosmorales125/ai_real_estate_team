"""Hacky DSCR cross-check: scrape a public DSCR rate page once per run.

The snapshot is stored as unverified. It only produces a warning; it never
changes a rate.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

from deal_finder.redact import safe_error

PCT_RANGE = re.compile(r"(\d{1,2}\.\d{1,3})\s*%?\s*(?:-|–|—|to)\s*(\d{1,2}\.\d{1,3})\s*%")


def parse_ranges(html: str) -> list[tuple[float, float]]:
    text = re.sub(r"<[^>]+>", " ", html)
    ranges = []
    for lo, hi in PCT_RANGE.findall(text):
        lo_f, hi_f = float(lo), float(hi)
        if 3.0 <= lo_f <= hi_f <= 15.0:  # plausible mortgage-rate range only
            ranges.append((lo_f, hi_f))
    return ranges


def crosscheck(
    url: str, band_rate: float, tolerance: float, transport: httpx.BaseTransport | None = None
) -> dict[str, Any]:
    result: dict[str, Any] = {"url": url, "status": "unverified snapshot", "warning": None}
    try:
        with httpx.Client(timeout=20.0, follow_redirects=True, transport=transport) as http:
            resp = http.get(url, headers={"User-Agent": "deal-finder/0.1"})
        resp.raise_for_status()
    except Exception as exc:
        result.update(status="unavailable", error=safe_error(exc))
        return result
    ranges = parse_ranges(resp.text)
    if not ranges:
        result.update(status="no rate ranges found on page")
        return result
    low = min(r[0] for r in ranges)
    high = max(r[1] for r in ranges)
    result.update(published_low=low, published_high=high, ranges_found=len(ranges))
    if band_rate < low - tolerance or band_rate > high + tolerance:
        result["warning"] = (
            f"DSCR band rate {band_rate:.3f}% is more than {tolerance} points outside the "
            f"published range {low:.2f}-{high:.2f}% on {url}"
        )
    return result
