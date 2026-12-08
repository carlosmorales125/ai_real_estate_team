from datetime import date

from deal_finder.analysis.price_drops import price_drops
from deal_finder.analysis.windows import window_for
from deal_finder.rentcast.models import Listing


def _l(price, history, listed="2026-01-01"):
    return Listing.model_validate({"id": "x", "price": price, "listedDate": listed, "history": history})


def test_drop_in_same_period():
    h = {"2026-01-01": {"price": 200_000, "listedDate": "2026-01-01"},
         "2026-02-01": {"price": 190_000, "listedDate": "2026-01-01"}}
    r = price_drops(_l(190_000, h))
    assert r["dropped"] and r["drops"][0]["old_price"] == 200_000
    assert round(r["drops"][0]["pct"], 3) == -0.05


def test_recovered_price_is_not_a_drop():
    h = {"2026-01-01": {"price": 200_000, "listedDate": "2026-01-01"},
         "2026-02-01": {"price": 190_000, "listedDate": "2026-01-01"},
         "2026-03-01": {"price": 200_000, "listedDate": "2026-01-01"}}
    assert not price_drops(_l(200_000, h))["dropped"]


def test_relisted_lower():
    h = {"2025-05-01": {"price": 220_000, "listedDate": "2025-05-01"},
         "2026-01-01": {"price": 205_000, "listedDate": "2026-01-01"}}
    r = price_drops(_l(205_000, h))
    assert r["relisted_lower"] and not r["dropped"]
    assert r["drops"][0]["kind"] == "relisted lower"


def test_windows():
    assert window_for(0)[0] == 1 and window_for(1)[0] == 1
    assert window_for(2)[0] == 2 and window_for(30)[0] == 2
    assert window_for(180)[0] == 5
    assert window_for(181) is None and window_for(364) is None
    assert window_for(365)[0] == 6
    assert window_for(None) is None


def test_days_old_from_listed_date():
    l = Listing.model_validate({"id": "x", "listedDate": "2026-12-01T00:00:00.000Z"})
    assert l.days_old(date(2026, 12, 7)) == 6
