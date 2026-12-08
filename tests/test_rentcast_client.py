import httpx
import pytest

from deal_finder.rentcast.cache import Cache
from deal_finder.rentcast.client import CallCapReached, RentCastClient
from deal_finder.rentcast.models import Listing

LISTING = Listing.model_validate({"id": "L1", "formattedAddress": "1 A St, Atlanta, GA 30318", "price": 100_000,
                                  "bedrooms": 3, "bathrooms": 2, "squareFootage": 1400, "propertyType": "Single Family"})


def client(a, handler, run_id="r1", cache=None, **kw):
    return RentCastClient("key", cache or Cache(":memory:"), a, run_id, transport=httpx.MockTransport(handler),
                          sleep=lambda s: None, **kw)


def test_sends_key_and_caches_rent(a):
    seen = []

    def handler(req):
        seen.append(req)
        assert req.headers["X-Api-Key"] == "key"
        assert req.url.params["maxRadius"] == "0.5" and req.url.params["compCount"] == "15"
        return httpx.Response(200, json={"rent": 2000, "comparables": []})

    c = client(a, handler)
    assert c.rent_estimate(LISTING).source == "api"
    assert c.rent_estimate(LISTING).source == "cache"
    assert len(seen) == 1 and c.calls_this_run() == 1


def test_value_cache_misses_when_price_changes(a):
    calls = []
    c = client(a, lambda req: calls.append(1) or httpx.Response(200, json={"price": 120_000}))
    c.value_estimate(LISTING)
    c.value_estimate(LISTING)
    c.value_estimate(LISTING.model_copy(update={"price": 95_000}))
    assert len(calls) == 2


def test_per_run_cap(a):
    a2 = a.with_overrides({"rentcast.per_run_call_cap": 2})
    c = client(a2, lambda req: httpx.Response(200, json={"rent": 1}), use_cache=False)
    c.rent_estimate(LISTING)
    c.rent_estimate(LISTING)
    with pytest.raises(CallCapReached, match="Per-run"):
        c.rent_estimate(LISTING)


def test_monthly_cap_and_overage(a):
    cache = Cache(":memory:")
    a2 = a.with_overrides({"rentcast.monthly_call_cap": 1})
    ok = lambda req: httpx.Response(200, json={"rent": 1})  # noqa: E731
    client(a2, ok, "r1", cache, use_cache=False).rent_estimate(LISTING)
    with pytest.raises(CallCapReached, match="Monthly"):
        client(a2, ok, "r2", cache, use_cache=False).rent_estimate(LISTING)
    client(a2, ok, "r3", cache, use_cache=False, allow_overage=True).rent_estimate(LISTING)


def test_retries_only_429_and_5xx(a):
    codes = iter([429, 503, 200])
    c = client(a, lambda req: httpx.Response(next(codes), json={"rent": 1}))
    assert c.rent_estimate(LISTING).data == {"rent": 1}
    c2 = client(a, lambda req: httpx.Response(401, json={}))
    with pytest.raises(Exception, match="401"):
        c2.rent_estimate(LISTING)
    assert c2.calls_this_run() == 0  # failed calls are not billed or counted


def test_listings_paginate_and_property_types(a):
    pages = []

    def handler(req):
        pages.append(dict(req.url.params))
        n = 500 if req.url.params["offset"] == "0" else 3
        return httpx.Response(200, json=[{"id": f"{req.url.params['offset']}-{i}"} for i in range(n)])

    c = client(a, handler)
    out = c.sale_listings("30318", ["single-family", "multi-family"], "1:180", max_price=350_000, min_beds=3)
    assert len(out.data) == 503
    assert pages[0]["propertyType"] == "Single Family|Multi-Family"
    assert pages[0]["price"] == "*:350000" and pages[0]["bedrooms"] == "3:*" and pages[0]["limit"] == "500"
