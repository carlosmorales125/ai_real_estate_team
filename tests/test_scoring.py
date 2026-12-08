import pytest

from deal_finder.analysis.rent import underwriting_rent
from deal_finder.analysis.scoring import apply_gates, near_market, score
from deal_finder.rentcast.models import RentEstimate, ValueEstimate


def _comps(prices, beds=3, sqft=1400, dist=0.3):
    return [{"price": p, "bedrooms": beds, "squareFootage": sqft, "distance": dist, "correlation": 0.9 - i / 100}
            for i, p in enumerate(prices)]


def test_near_market_rejects_thin_discount(a):
    v = ValueEstimate.model_validate({"price": 200_000, "priceRangeLow": 190_000, "priceRangeHigh": 210_000,
                                      "comparables": _comps([1] * 6)})
    r = near_market(195_000, v, a)
    assert not r["pass"] and r["rule"] == "NEAR_MARKET"


def test_near_market_rejects_wide_range_and_few_comps(a):
    v = ValueEstimate.model_validate({"price": 200_000, "priceRangeLow": 150_000, "priceRangeHigh": 260_000,
                                      "comparables": _comps([1] * 3)})
    r = near_market(150_000, v, a)
    assert not r["pass"] and "VALUE_RANGE" == r["rule"] and "sale comps" in r["reason"]


def test_big_discount_flagged(a):
    v = ValueEstimate.model_validate({"price": 200_000, "priceRangeLow": 190_000, "priceRangeHigh": 210_000,
                                      "comparables": _comps([1] * 6)})
    r = near_market(120_000, v, a)
    assert r["pass"] and r["big_discount_flag"]


def test_underwriting_rent_takes_lower_and_drops_bad_comps(a):
    est = RentEstimate.model_validate({
        "rent": 2_400, "rentRangeLow": 2_200, "rentRangeHigh": 2_600,
        "comparables": _comps([2_300, 2_250, 2_350, 2_200, 2_280, 2_500])
        + _comps([9_999], beds=6) + _comps([9_999], sqft=3_000) + _comps([9_999], dist=0.9),
    })
    r = underwriting_rent(est, a, subject_beds=3, subject_sqft=1_400)
    assert r["pass"]
    assert r["comps_kept"] == 6
    assert r["top_comps_median"] == pytest.approx(2_280)
    assert r["underwriting_rent"] == pytest.approx(2_280)


def test_underwriting_rent_rejects_few_comps_and_wide_range(a):
    est = RentEstimate.model_validate({"rent": 2_000, "rentRangeLow": 1_500, "rentRangeHigh": 2_500,
                                       "comparables": _comps([2_000] * 3)})
    r = underwriting_rent(est, a, subject_beds=3, subject_sqft=1_400)
    assert not r["pass"] and "need 5" in r["reason"] and "wider" in r["reason"]


def _metrics(**kw):
    m = {"cap_rate": 0.08, "cash_flow_monthly": 400, "cash_on_cash": 0.12, "dscr": 1.4, "rent_to_price": 0.01}
    m.update(kw)
    return m


def test_gates_pass_and_stress(a):
    stress = {"stressed_cash_flow_monthly": 50, "repair_payback_months": 20}
    assert apply_gates(_metrics(), a, stress) == []
    fails = apply_gates(_metrics(), a, {"stressed_cash_flow_monthly": -1, "repair_payback_months": 30})
    assert {f["code"] for f in fails} == {"STRESS_CASH_FLOW", "STRESS_REPAIR_PAYBACK"}


def test_lender_dscr_gate(a):
    fails = apply_gates(_metrics(lender_dscr=0.95), a)
    assert [f["code"] for f in fails] == ["GATE_LENDER_DSCR"]


def test_min_cash_flow_override(a):
    a2 = a.with_overrides({"gates.min_cash_flow_monthly": 500})
    assert [f["code"] for f in apply_gates(_metrics(), a2)] == ["GATE_CASH_FLOW"]


def test_score_bounds_and_seller(a):
    best = score(_metrics(cash_on_cash=0.2, dscr=2.0, cap_rate=0.12, rent_to_price=0.02),
                 {"stressed_cash_flow_monthly": 500}, {"price_drop": True, "days_on_market": 400}, a, discount=0.3)
    assert best["total"] == 100
    floor = score(_metrics(cash_on_cash=0.08, dscr=1.2, cap_rate=0.06, rent_to_price=0.007),
                  {"stressed_cash_flow_monthly": 0}, {}, a, discount=0.05)
    assert floor["total"] == 0
    mid = score(_metrics(cash_on_cash=0.12, dscr=1.2, cap_rate=0.06, rent_to_price=0.007),
                {"stressed_cash_flow_monthly": 0}, {"days_on_market": 100}, a, discount=0.05)
    assert mid["parts"]["cash_on_cash"] == 15 and mid["parts"]["seller_motivation"] == 2


def test_hack_score_uses_uplift(a):
    s = score(_metrics(), {"stressed_cash_flow_monthly": 0}, {}, a, uplift=0.5)
    assert "hack_uplift" in s["parts"] and "discount" not in s["parts"]
    assert s["parts"]["hack_uplift"] == pytest.approx(7.5)


def test_negative_money_reads_naturally(a):
    fails = apply_gates(_metrics(cash_flow_monthly=-290), a)
    assert "monthly cash flow -$290 is under $200" in [f["text"] for f in fails]
