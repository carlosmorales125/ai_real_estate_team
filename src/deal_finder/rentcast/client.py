"""RentCast API client: X-Api-Key auth, SQLite cache, per-run and per-month call caps.

RentCast bills one request per successful call, so the caps count successful
calls. Retries happen only on 429 and 5xx.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any, Callable

import httpx

from deal_finder.config import Assumptions
from deal_finder.rentcast.cache import Cache, utcnow
from deal_finder.rentcast.models import Listing

BASE_URL = "https://api.rentcast.io/v1"
SERVICE = "rentcast"

PROPERTY_TYPE_MAP = {
    "single-family": "Single Family",
    "condo": "Condo",
    "townhouse": "Townhouse",
    "multi-family": "Multi-Family",
}


class CallCapReached(RuntimeError):
    """Raised before a call that would exceed the per-run or per-month cap."""


class RentCastError(RuntimeError):
    pass


@dataclass
class Fetched:
    """A response plus where it came from, so every number stays traceable."""

    data: Any
    source: str  # "api" or "cache"
    fetched_at: str
    endpoint: str
    params: dict[str, Any] = field(default_factory=dict)

    def provenance(self) -> dict[str, Any]:
        return {"source": self.source, "fetched_at": self.fetched_at, "endpoint": self.endpoint}


class RentCastClient:
    def __init__(
        self,
        api_key: str | None,
        cache: Cache,
        assumptions: Assumptions,
        run_id: str,
        *,
        use_cache: bool = True,
        allow_overage: bool = False,
        transport: httpx.BaseTransport | None = None,
        recorder: Callable[[str, Any], None] | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.api_key = api_key
        self.cache = cache
        self.a = assumptions
        self.run_id = run_id
        self.use_cache = use_cache
        self.allow_overage = allow_overage
        self.recorder = recorder
        self.sleep = sleep
        self.http = httpx.Client(base_url=BASE_URL, timeout=30.0, transport=transport)

    # ---- caps ------------------------------------------------------------
    def calls_this_run(self) -> int:
        return self.cache.calls_for_run(SERVICE, self.run_id)

    def calls_this_month(self) -> int:
        return self.cache.calls_this_month(SERVICE)

    def calls_left_this_run(self) -> int:
        return max(0, int(self.a.v("rentcast.per_run_call_cap")) - self.calls_this_run())

    def _check_caps(self, endpoint: str) -> None:
        run_cap = int(self.a.v("rentcast.per_run_call_cap"))
        if self.calls_this_run() >= run_cap:
            raise CallCapReached(f"Per-run RentCast cap of {run_cap} calls reached before {endpoint}.")
        month_cap = int(self.a.v("rentcast.monthly_call_cap"))
        if not self.allow_overage and self.calls_this_month() >= month_cap:
            raise CallCapReached(
                f"Monthly RentCast cap of {month_cap} calls reached before {endpoint}. "
                "Re-run with --allow-overage to spend past it (each extra call costs money)."
            )

    # ---- transport -------------------------------------------------------
    def _get(self, endpoint: str, params: dict[str, Any]) -> Any:
        if not self.api_key:
            raise RentCastError("RENTCAST_API_KEY is not set in .env")
        self._check_caps(endpoint)
        attempts = 0
        while True:
            attempts += 1
            resp = self.http.get(endpoint, params=params, headers={"X-Api-Key": self.api_key, "Accept": "application/json"})
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempts < 4:
                    self.sleep(2 ** attempts)
                    continue
            if resp.status_code >= 400:
                raise RentCastError(f"RentCast {endpoint} returned {resp.status_code}: {resp.text[:300]}")
            self.cache.record_call(SERVICE, endpoint, self.run_id)
            data = resp.json()
            if self.recorder:
                self.recorder(endpoint, {"params": params, "response": data})
            return data

    def _cached_or_fetch(
        self, table: str, key: str, endpoint: str, params: dict[str, Any], max_age_days: int, list_price: float | None = None
    ) -> Fetched:
        if self.use_cache:
            hit = self.cache.get(table, key, timedelta(days=max_age_days), list_price=list_price)
            if hit is not None:
                data, fetched = hit
                if self.recorder:
                    self.recorder(endpoint, {"params": params, "response": data, "cached_at": fetched.isoformat()})
                return Fetched(data, "cache", fetched.isoformat(), endpoint, params)
        data = self._get(endpoint, params)
        fetched = self.cache.put(table, key, data, params, list_price=list_price)
        return Fetched(data, "api", fetched.isoformat(), endpoint, params)

    # ---- endpoints -------------------------------------------------------
    def sale_listings(
        self,
        zip_code: str,
        property_types: list[str],
        days_old: str,
        min_price: float | None = None,
        max_price: float | None = None,
        min_beds: float | None = None,
    ) -> Fetched:
        """Active sale listings. Always calls the API so prices are current."""
        limit = int(self.a.v("rentcast.listing_limit"))
        params: dict[str, Any] = {
            "zipCode": zip_code,
            "status": "Active",
            "propertyType": "|".join(PROPERTY_TYPE_MAP[t] for t in property_types),
            "daysOld": days_old,
            "limit": limit,
        }
        if min_price is not None or max_price is not None:
            params["price"] = f"{int(min_price) if min_price is not None else '*'}:{int(max_price) if max_price is not None else '*'}"
        if min_beds is not None:
            params["bedrooms"] = f"{int(min_beds)}:*"
        rows: list[dict] = []
        offset = 0
        while True:
            page = self._get("/listings/sale", {**params, "offset": offset})
            rows.extend(page)
            if len(page) < limit:
                break
            offset += limit
        for row in rows:
            self.cache.put("listings", str(row.get("id")), row, list_price=row.get("price"))
        return Fetched(rows, "api", utcnow().isoformat(), "/listings/sale", params)

    def market_stats(self, zip_code: str) -> Fetched:
        params = {"zipCode": zip_code, "dataType": "All"}
        return self._cached_or_fetch(
            "market_stats", zip_code, "/markets", params, int(self.a.v("rentcast.market_cache_days"))
        )

    @staticmethod
    def _avm_key(listing: Listing, beds: float | None, baths: float | None, sqft: float | None, ptype: str | None) -> str:
        return f"{listing.id}|{beds}|{baths}|{sqft}|{ptype}"

    def _avm_params(self, listing: Listing, beds, baths, sqft, ptype) -> dict[str, Any]:
        params: dict[str, Any] = {
            "address": listing.formattedAddress,
            "propertyType": ptype,
            "compCount": int(self.a.v("rent.comp_count")),
            "maxRadius": float(self.a.v("rent.max_radius_miles")),
            "daysOld": int(self.a.v("rent.days_old")),
        }
        if beds is not None:
            params["bedrooms"] = beds
        if baths is not None:
            params["bathrooms"] = baths
        if sqft is not None:
            params["squareFootage"] = sqft
        return params

    def rent_estimate(
        self,
        listing: Listing,
        *,
        bedrooms: float | None = None,
        bathrooms: float | None = None,
        square_footage: float | None = None,
        property_type: str | None = None,
    ) -> Fetched:
        beds = bedrooms if bedrooms is not None else listing.bedrooms
        baths = bathrooms if bathrooms is not None else listing.bathrooms
        sqft = square_footage if square_footage is not None else listing.squareFootage
        ptype = property_type or listing.propertyType
        return self._cached_or_fetch(
            "rent_estimates",
            self._avm_key(listing, beds, baths, sqft, ptype),
            "/avm/rent/long-term",
            self._avm_params(listing, beds, baths, sqft, ptype),
            int(self.a.v("rentcast.rent_cache_days")),
        )

    def value_estimate(self, listing: Listing) -> Fetched:
        key = self._avm_key(listing, listing.bedrooms, listing.bathrooms, listing.squareFootage, listing.propertyType)
        params = self._avm_params(listing, listing.bedrooms, listing.bathrooms, listing.squareFootage, listing.propertyType)
        return self._cached_or_fetch(
            "value_estimates", key, "/avm/value", params, int(self.a.v("rentcast.value_cache_days")), list_price=listing.price
        )

    def property_record(self, listing: Listing) -> Fetched:
        params = {"address": listing.formattedAddress}
        fetched = self._cached_or_fetch(
            "property_records", listing.id, "/properties", params, int(self.a.v("rentcast.property_cache_days"))
        )
        if isinstance(fetched.data, list):
            fetched.data = fetched.data[0] if fetched.data else {}
        return fetched
