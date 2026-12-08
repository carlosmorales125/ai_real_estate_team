"""Offline replay of saved RentCast, FRED and DSCR-page responses.

`deal-finder --fixtures DIR` serves every HTTP request from DIR, so the whole
flow runs with no API keys and no billed calls. Layout:

    listings_1-180.json, listings_365-.json, markets.json
    value/<slug>.json, rent/<slug>.json or rent/<slug>__<beds>__<type>.json, properties/<slug>.json
    fred/<SERIES>.json, fred/<SERIES>__on.json (value on a past date), dscr_page.html
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import httpx


def slug(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def _num(x: str | None) -> str:
    if x is None:
        return ""
    f = float(x)
    return str(int(f)) if f.is_integer() else str(f)


class FixtureTransport(httpx.BaseTransport):
    def __init__(self, root: Path | str):
        self.root = Path(root)

    def _file(self, rel: str) -> Path | None:
        path = self.root / rel
        return path if path.exists() else None

    def _resolve(self, request: httpx.Request) -> Path | None:
        p = request.url.params
        path = request.url.path
        if request.url.host == "api.stlouisfed.org":
            series = p.get("series_id")
            if p.get("observation_end"):
                return self._file(f"fred/{series}__on.json") or self._file(f"fred/{series}.json")
            return self._file(f"fred/{series}.json")
        if request.url.host != "api.rentcast.io":
            return self._file("dscr_page.html")
        if path.endswith("/listings/sale"):
            if int(p.get("offset", 0)) > 0:
                return None
            return self._file(f"listings_{p.get('daysOld', '').replace(':', '-').replace('*', '')}.json")
        if path.endswith("/markets"):
            return self._file("markets.json")
        s = slug(p.get("address"))
        if path.endswith("/avm/value"):
            return self._file(f"value/{s}.json")
        if path.endswith("/avm/rent/long-term"):
            specific = f"rent/{s}__{_num(p.get('bedrooms'))}__{slug(p.get('propertyType'))}.json"
            return self._file(specific) or self._file(f"rent/{s}.json")
        if path.endswith("/properties"):
            return self._file(f"properties/{s}.json")
        return None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        f = self._resolve(request)
        if f is None:
            return httpx.Response(404, json={"error": f"no fixture for {request.url}"}, request=request)
        if f.suffix == ".html":
            return httpx.Response(200, text=f.read_text(), request=request)
        return httpx.Response(200, json=json.loads(f.read_text()), request=request)
