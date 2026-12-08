"""Generate SYNTHETIC RentCast/FRED fixtures for offline tests and dry runs.

These are made-up listings ("Fixture Ln" addresses) shaped like the documented
RentCast responses. They exist so the flow can be built and tested before any
billed call. Build step 3 replaces them with 4 real recorded calls; re-check
field names (history, daysOnMarket, countyFips) against those recordings.

Run: uv run python tests/fixtures/make_synthetic.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from deal_finder.fixtures import slug  # noqa: E402

OUT = Path(__file__).parent / "synthetic_30318"
ZIP = "30318"


def listing(n, street, price, beds, baths, sqft, dom, ptype="Single Family", hoa=None, year=1995, history=None,
            listed="2026-11-01"):
    addr = f"{n} {street}, Atlanta, GA {ZIP}"
    return {
        "id": f"{n}-{street.replace(' ', '-')},-Atlanta,-GA-{ZIP}",
        "formattedAddress": addr, "addressLine1": f"{n} {street}", "city": "Atlanta", "state": "GA",
        "zipCode": ZIP, "county": "Fulton", "stateFips": "13", "countyFips": "121",
        "propertyType": ptype, "bedrooms": beds, "bathrooms": baths, "squareFootage": sqft, "yearBuilt": year,
        "hoa": {"fee": hoa} if hoa else None, "status": "Active", "price": price, "listingType": "Standard",
        "listedDate": f"{listed}T00:00:00.000Z", "daysOnMarket": dom, "mlsName": "SyntheticMLS",
        "mlsNumber": f"SYN{n}", "history": history or {listed: {"event": "Sale Listing", "price": price,
                                                                  "listingType": "Standard",
                                                                  "listedDate": f"{listed}T00:00:00.000Z",
                                                                  "daysOnMarket": dom}},
    }


def comps(base_price, beds, sqft, n, ptype="Single Family", spread=0.04, radius=0.3):
    out = []
    for i in range(n):
        f = 1 + spread * ((i % 5) - 2) / 2
        out.append({"id": f"comp-{base_price}-{i}", "formattedAddress": f"{200 + i} Comp St, Atlanta, GA {ZIP}",
                    "propertyType": ptype, "bedrooms": beds, "bathrooms": 2, "squareFootage": sqft,
                    "yearBuilt": 1990, "price": round(base_price * f), "daysOld": 30 + i, "distance": radius,
                    "correlation": round(0.98 - i * 0.01, 3)})
    return out


def rent(r, beds, sqft, n=8, ptype="Single Family", width=0.2):
    return {"rent": r, "rentRangeLow": round(r * (1 - width / 2)), "rentRangeHigh": round(r * (1 + width / 2)),
            "comparables": comps(r, beds, sqft, n, ptype)}


def value(v, beds, sqft, n=6, width=0.2):
    return {"price": v, "priceRangeLow": round(v * (1 - width / 2)), "priceRangeHigh": round(v * (1 + width / 2)),
            "comparables": comps(v, beds, sqft, n)}


def main() -> None:
    for sub in ("value", "rent", "properties", "fred"):
        (OUT / sub).mkdir(parents=True, exist_ok=True)

    recent, stale = [], []
    L = {}
    # Good deal, window 2
    L["good"] = listing(101, "Fixture Ln", 150000, 3, 2, 1400, 12)
    # Near-market reject
    L["near"] = listing(102, "Fixture Ln", 260000, 3, 2, 1500, 20)
    # Rent check reject: too few comps
    L["thin"] = listing(103, "Fixture Ln", 160000, 3, 2, 1400, 40)
    # Fails gates
    L["weak"] = listing(104, "Fixture Ln", 205000, 3, 2, 1450, 70)
    # Big discount (over 30%): reviewer must explain
    L["big"] = listing(105, "Fixture Ln", 120000, 3, 1, 1300, 100, year=1962)
    # 4 bed / 3 bath: fails standard, hack candidate
    L["hack"] = listing(106, "Fixture Ln", 250000, 4, 3, 2400, 25)
    # Prefilter reject
    L["pricey"] = listing(107, "Fixture Ln", 450000, 3, 2, 1600, 5)
    # 200 days: outside the windows, skipped
    L["gap"] = listing(108, "Fixture Ln", 170000, 3, 2, 1400, 200)
    # Stale with price drops: qualifies, seller motivation
    L["stale"] = listing(109, "Fixture Ln", 140000, 3, 2, 1350, 400, listed="2025-10-25", history={
        "2025-10-25": {"event": "Sale Listing", "price": 165000, "listedDate": "2025-10-25T00:00:00.000Z"},
        "2026-02-01": {"event": "Sale Listing", "price": 150000, "listedDate": "2025-10-25T00:00:00.000Z"},
        "2026-06-01": {"event": "Sale Listing", "price": 140000, "listedDate": "2025-10-25T00:00:00.000Z"},
    })
    # New today, condo with HOA
    L["condo"] = listing(110, "Fixture Ln", 150000, 2, 2, 1100, 0, ptype="Condo", hoa=325, year=1975)

    for key, row in L.items():
        (stale if row["daysOnMarket"] >= 365 else recent).append(row)
    (OUT / "listings_1-180.json").write_text(json.dumps(recent, indent=1))
    (OUT / "listings_365-.json").write_text(json.dumps(stale, indent=1))

    def put(kind, row, data, suffix=""):
        (OUT / kind / f"{slug(row['formattedAddress'])}{suffix}.json").write_text(json.dumps(data, indent=1))

    put("value", L["good"], value(190000, 3, 1400))
    put("rent", L["good"], rent(2400, 3, 1400))
    put("value", L["near"], value(265000, 3, 1500))
    put("value", L["thin"], value(200000, 3, 1400))
    put("rent", L["thin"], rent(2300, 3, 1400, n=3))
    put("value", L["weak"], value(230000, 3, 1450))
    put("rent", L["weak"], rent(1900, 3, 1450))
    put("value", L["big"], value(200000, 3, 1300))
    put("rent", L["big"], rent(2200, 3, 1300))
    put("value", L["hack"], value(270000, 4, 2400))
    put("rent", L["hack"], rent(2600, 4, 2400))
    put("rent", L["hack"], rent(2300, 3, 1800), "__3__single-family")
    put("rent", L["hack"], rent(1300, 1, 650, ptype="Apartment"), "__1__apartment")
    put("properties", L["hack"], [{"id": "prop-106", "zoning": "R-4", "features": {"unitCount": 1}}])
    put("value", L["stale"], value(175000, 3, 1350))
    put("rent", L["stale"], rent(2300, 3, 1350))
    put("value", L["condo"], value(170000, 2, 1100))
    put("rent", L["condo"], rent(1700, 2, 1100, ptype="Condo"))

    (OUT / "markets.json").write_text(json.dumps({
        "zipCode": ZIP,
        "saleData": {"medianPrice": 280000, "medianDaysOnMarket": 45},
        "rentalData": {"medianRent": 1800, "medianDaysOnMarket": 30, "dataByBedrooms": [
            {"bedrooms": 1, "medianRent": 1250}, {"bedrooms": 2, "medianRent": 1500},
            {"bedrooms": 3, "medianRent": 1900}, {"bedrooms": 4, "medianRent": 2300}],
            "history": {"2025-11": {"medianRent": 1750}, "2026-11": {"medianRent": 1800}}},
    }, indent=1))

    def fred(series, value_, date):
        return {"observations": [{"date": date, "value": str(value_)}]}

    # OBMMIC30YF / MORTGAGE30US / South vacancy values are the ones quoted in DESIGN.md;
    # the DGS5 values are synthetic placeholders.
    for series, v, d in (("OBMMIC30YF", 7.265, "2026-12-03"), ("MORTGAGE30US", 7.21, "2026-12-03"),
                         ("DGS5", 4.10, "2026-12-04"), ("RRVRSOQ156N", 9.2, "2026-07-01"),
                         ("RRVRNEQ156N", 6.0, "2026-07-01"), ("RRVRMWQ156N", 7.0, "2026-07-01"),
                         ("RRVRWEQ156N", 6.5, "2026-07-01")):
        (OUT / "fred" / f"{series}.json").write_text(json.dumps(fred(series, v, d)))
    (OUT / "fred" / "DGS5__on.json").write_text(json.dumps(fred("DGS5", 4.05, "2026-12-03")))
    (OUT / "dscr_page.html").write_text(
        "<html><body><table><tr><td>700-720 FICO, 75% LTV</td><td>8.22% - 8.97%</td></tr>"
        "<tr><td>740+ FICO, 75% LTV</td><td>7.40% - 7.95%</td></tr></table></body></html>")
    (OUT / "README.md").write_text("SYNTHETIC fixtures generated by make_synthetic.py. Not real listings.\n")
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
