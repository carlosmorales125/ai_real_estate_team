"""FRED client for mortgage rates, the 5-year Treasury and rental vacancy.

Fallback order when a fetch fails: the last cached value if under 7 days old
(`loans.rate_cache_max_age_days`), otherwise None and the caller decides.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable

import httpx

from deal_finder.redact import safe_error
from deal_finder.rentcast.cache import Cache, utcnow

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
SERVICE = "fred"


@dataclass
class Observation:
    series: str
    value: float
    obs_date: str
    source: str  # "api", "cache" (same day), "stale-cache" (fallback)
    fetched_at: str
    url: str

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


class FredClient:
    def __init__(
        self,
        api_key: str | None,
        cache: Cache,
        run_id: str,
        *,
        max_age_days: int = 7,
        use_cache: bool = True,
        transport: httpx.BaseTransport | None = None,
        recorder: Callable[[str, Any], None] | None = None,
    ):
        self.api_key = api_key
        self.cache = cache
        self.run_id = run_id
        self.max_age_days = max_age_days
        self.use_cache = use_cache
        self.recorder = recorder
        self.http = httpx.Client(timeout=20.0, transport=transport)
        self.errors: list[str] = []

    def _fetch(self, series: str, extra: dict[str, Any]) -> tuple[float, str]:
        if not self.api_key:
            raise RuntimeError("FRED_API_KEY is not set in .env")
        params = {
            "series_id": series,
            "api_key": self.api_key,
            "file_type": "json",
            "sort_order": "desc",
            "limit": 10,  # a few rows so missing values (".") can be skipped
            **extra,
        }
        resp = self.http.get(FRED_URL, params=params)
        resp.raise_for_status()
        data = resp.json()
        self.cache.record_call(SERVICE, series, self.run_id)
        if self.recorder:
            safe = {k: v for k, v in params.items() if k != "api_key"}
            self.recorder(f"fred_{series}", {"params": safe, "response": data})
        for obs in data.get("observations", []):
            if obs.get("value") not in (None, ".", ""):
                return float(obs["value"]), obs["date"]
        raise RuntimeError(f"FRED {series} returned no usable observation")

    def latest(self, series: str) -> Observation | None:
        today = date.today().isoformat()
        day_key = f"{series}|latest|{today}"
        url = f"https://fred.stlouisfed.org/series/{series}"
        if self.use_cache:
            hit = self.cache.get("rates", day_key)
            if hit:
                d, fetched = hit
                return Observation(series, d["value"], d["date"], "cache", fetched.isoformat(), url)
        try:
            value, obs_date = self._fetch(series, {})
        except Exception as exc:  # network, auth, parse: fall back to cache
            self.errors.append(f"{series}: {safe_error(exc)}")
            hit = self.cache.get("rates", f"{series}|latest", timedelta(days=self.max_age_days))
            if hit:
                d, fetched = hit
                return Observation(series, d["value"], d["date"], "stale-cache", fetched.isoformat(), url)
            return None
        fetched = self.cache.put("rates", day_key, {"value": value, "date": obs_date})
        self.cache.put("rates", f"{series}|latest", {"value": value, "date": obs_date})
        return Observation(series, value, obs_date, "api", fetched.isoformat(), url)

    def on_or_before(self, series: str, on: str) -> Observation | None:
        """Value on a fixed past date (or the last one before it). Cached forever."""
        key = f"{series}|on|{on}"
        url = f"https://fred.stlouisfed.org/series/{series}"
        hit = self.cache.get("rates", key)
        if hit:
            d, fetched = hit
            return Observation(series, d["value"], d["date"], "cache", fetched.isoformat(), url)
        try:
            value, obs_date = self._fetch(series, {"observation_end": on})
        except Exception as exc:
            self.errors.append(f"{series} on {on}: {safe_error(exc)}")
            return None
        fetched = self.cache.put("rates", key, {"value": value, "date": obs_date})
        return Observation(series, value, obs_date, "api", fetched.isoformat(), url)


def now_iso() -> str:
    return utcnow().isoformat()
