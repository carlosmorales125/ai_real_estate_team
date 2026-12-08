"""Pydantic models for the RentCast responses the MVP reads.

Models allow extra fields so the raw JSON round-trips unchanged into the run
folder; only the fields the math reads are typed.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class HistoryEvent(_Loose):
    event: str | None = None
    price: float | None = None
    listingType: str | None = None
    listedDate: str | None = None
    removedDate: str | None = None
    daysOnMarket: int | None = None


class Hoa(_Loose):
    fee: float | None = None


class Listing(_Loose):
    id: str
    formattedAddress: str | None = None
    addressLine1: str | None = None
    city: str | None = None
    state: str | None = None
    zipCode: str | None = None
    county: str | None = None
    countyFips: str | None = None
    stateFips: str | None = None
    propertyType: str | None = None
    bedrooms: float | None = None
    bathrooms: float | None = None
    squareFootage: float | None = None
    yearBuilt: int | None = None
    hoa: Hoa | None = None
    status: str | None = None
    price: float | None = None
    listingType: str | None = None
    listedDate: str | None = None
    removedDate: str | None = None
    daysOnMarket: int | None = None
    mlsName: str | None = None
    mlsNumber: str | None = None
    history: dict[str, HistoryEvent] = Field(default_factory=dict)

    @property
    def hoa_fee(self) -> float:
        return float(self.hoa.fee) if self.hoa and self.hoa.fee else 0.0

    def days_old(self, today: date) -> int | None:
        """Days on market: RentCast's `daysOnMarket`, else counted from `listedDate`."""
        if self.daysOnMarket is not None:
            return int(self.daysOnMarket)
        if self.listedDate:
            listed = datetime.fromisoformat(self.listedDate.replace("Z", "+00:00")).date()
            return (today - listed).days
        return None


class Comparable(_Loose):
    id: str | None = None
    formattedAddress: str | None = None
    propertyType: str | None = None
    bedrooms: float | None = None
    bathrooms: float | None = None
    squareFootage: float | None = None
    yearBuilt: int | None = None
    price: float | None = None
    listedDate: str | None = None
    daysOld: int | None = None
    distance: float | None = None
    correlation: float | None = None


class RentEstimate(_Loose):
    rent: float
    rentRangeLow: float | None = None
    rentRangeHigh: float | None = None
    comparables: list[Comparable] = Field(default_factory=list)


class ValueEstimate(_Loose):
    price: float
    priceRangeLow: float | None = None
    priceRangeHigh: float | None = None
    comparables: list[Comparable] = Field(default_factory=list)


class BedroomStats(_Loose):
    bedrooms: int
    medianRent: float | None = None
    medianPrice: float | None = None


class RentalData(_Loose):
    medianRent: float | None = None
    medianDaysOnMarket: float | None = None
    dataByBedrooms: list[BedroomStats] = Field(default_factory=list)
    history: dict[str, dict[str, Any]] = Field(default_factory=dict)


class SaleData(_Loose):
    medianPrice: float | None = None
    medianDaysOnMarket: float | None = None
    dataByBedrooms: list[BedroomStats] = Field(default_factory=list)


class MarketStats(_Loose):
    zipCode: str | None = None
    saleData: SaleData | None = None
    rentalData: RentalData | None = None

    def median_rent_for_beds(self, beds: float | None) -> float | None:
        if not self.rentalData:
            return None
        if beds is not None:
            for row in self.rentalData.dataByBedrooms:
                if row.bedrooms == int(beds) and row.medianRent:
                    return float(row.medianRent)
        return float(self.rentalData.medianRent) if self.rentalData.medianRent else None

    def rent_trend(self) -> dict[str, Any] | None:
        """Year-over-year change in zip median rent from `rentalData.history`."""
        if not self.rentalData or not self.rentalData.history:
            return None
        months = sorted(self.rentalData.history)
        latest = months[-1]
        y, m = (int(x) for x in latest.split("-")[:2])
        prior_key = f"{y - 1:04d}-{m:02d}"
        latest_rent = self.rentalData.history[latest].get("medianRent")
        prior = self.rentalData.history.get(prior_key, {}).get("medianRent")
        if not latest_rent or not prior:
            return {"latest_month": latest, "latest_median_rent": latest_rent, "yoy_change": None}
        return {
            "latest_month": latest,
            "latest_median_rent": float(latest_rent),
            "prior_month": prior_key,
            "yoy_change": float(latest_rent) / float(prior) - 1,
        }


class PropertyFeatures(_Loose):
    unitCount: int | None = None
    viewType: str | None = None


class PropertyRecord(_Loose):
    id: str | None = None
    zoning: str | None = None
    features: PropertyFeatures | None = None
