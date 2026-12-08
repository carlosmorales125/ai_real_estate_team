"""RentCast implementation of ListingSource: two calls, daysOld 1:180 and 365:*."""

from __future__ import annotations

from deal_finder.rentcast.client import RentCastClient
from deal_finder.rentcast.models import Listing
from deal_finder.sources.base import ListingFilters

DAYS_OLD_RANGES = ("1:180", "365:*")


class RentCastListingSource:
    def __init__(self, client: RentCastClient):
        self.client = client

    def fetch_active(self, zip_code: str, filters: ListingFilters) -> list[Listing]:
        seen: dict[str, Listing] = {}
        for days_old in DAYS_OLD_RANGES:
            fetched = self.client.sale_listings(
                zip_code,
                filters.property_types,
                days_old,
                min_price=filters.min_price,
                max_price=filters.max_price,
                min_beds=filters.min_beds,
            )
            for row in fetched.data:
                listing = Listing.model_validate(row)
                seen.setdefault(listing.id, listing)
        return list(seen.values())
