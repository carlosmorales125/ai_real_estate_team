"""ListingSource interface, so an IDX feed can replace RentCast listings later."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from deal_finder.rentcast.models import Listing


@dataclass
class ListingFilters:
    property_types: list[str]
    min_price: float | None = None
    max_price: float | None = None
    min_beds: float | None = None


class ListingSource(Protocol):
    def fetch_active(self, zip_code: str, filters: ListingFilters) -> list[Listing]: ...
