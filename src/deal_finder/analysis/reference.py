"""Reference files in data/ (county tax rates, state insurance) and Census regions."""

from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

from deal_finder.config import DATA_DIR

CENSUS_REGIONS = {
    "Northeast": ["CT", "ME", "MA", "NH", "RI", "VT", "NJ", "NY", "PA"],
    "Midwest": ["IL", "IN", "MI", "OH", "WI", "IA", "KS", "MN", "MO", "NE", "ND", "SD"],
    "South": ["DE", "DC", "FL", "GA", "MD", "NC", "SC", "VA", "WV", "AL", "KY", "MS", "TN", "AR", "LA", "OK", "TX"],
    "West": ["AZ", "CO", "ID", "MT", "NV", "NM", "UT", "WY", "AK", "CA", "HI", "OR", "WA"],
}

# Georgia has homestead exemptions, so ACS owner-occupied rates understate a rental's tax.
HOMESTEAD_STATES = {"GA", "FL", "TX", "CA"}


def region_for_state(state: str | None) -> str | None:
    if not state:
        return None
    for region, states in CENSUS_REGIONS.items():
        if state.upper() in states:
            return region
    return None


def _read(path: Path) -> tuple[str, list[dict[str, str]]]:
    """Files keep their source and date on a first line starting with '#'."""
    if not path.exists():
        return "", []
    with open(path) as fh:
        lines = fh.read().splitlines()
    header = lines[0].lstrip("# ").strip() if lines and lines[0].startswith("#") else ""
    body = lines[1:] if header else lines
    return header, list(csv.DictReader(body))


@lru_cache(maxsize=4)
def county_tax_rates(path: Path = DATA_DIR / "county_tax_rates.csv") -> tuple[str, dict[str, float]]:
    source, rows = _read(path)
    return source, {r["county_fips"].zfill(5): float(r["effective_tax_rate"]) for r in rows if r.get("effective_tax_rate")}


@lru_cache(maxsize=4)
def state_insurance(path: Path = DATA_DIR / "state_insurance.csv") -> tuple[str, dict[str, float]]:
    source, rows = _read(path)
    return source, {r["state"].upper(): float(r["avg_annual_premium_300k"]) for r in rows if r.get("avg_annual_premium_300k")}


def county_fips(state_fips: str | None, county_fips_code: str | None) -> str | None:
    """RentCast may give a 3-digit county code plus state code, or the full 5 digits."""
    if not county_fips_code:
        return None
    code = str(county_fips_code)
    if len(code) == 5:
        return code
    if state_fips:
        return f"{str(state_fips).zfill(2)}{code.zfill(3)}"
    return None
