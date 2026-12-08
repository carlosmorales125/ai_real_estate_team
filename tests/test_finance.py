import pytest

from deal_finder.analysis import finance as f
from deal_finder.analysis.scoring import apply_gates


def worked_example_metrics():
    price, rent, opex_annual = 300_000, 2_400, 13_750
    principal = price * 0.75
    pi = f.mortgage_payment(principal, 0.07, 30)
    noi = f.noi(rent, opex_annual / 12)
    debt = 12 * pi
    cf = noi - debt
    invested = f.cash_invested(price, 0.25, 0.01)
    return {
        "pi": pi, "noi": noi, "debt_service_annual": debt,
        "cap_rate": f.cap_rate(noi, price), "cash_flow_annual": cf, "cash_flow_monthly": cf / 12,
        "cash_on_cash": f.cash_on_cash(cf, invested), "dscr": f.dscr(noi, debt),
    }


def test_worked_example_300k(a):
    """DESIGN.md required test: a retail-priced home that looks fine loses money."""
    m = worked_example_metrics()
    assert m["noi"] == pytest.approx(15_050)
    assert round(m["cap_rate"], 3) == 0.050  # doc: "cap rate 5.0%"
    assert m["pi"] == pytest.approx(1_497, abs=1)
    assert m["debt_service_annual"] == pytest.approx(17_963, abs=2)
    assert m["cash_flow_annual"] == pytest.approx(-2_913, abs=2)
    assert m["dscr"] == pytest.approx(0.84, abs=0.005)
    failed = {g["code"] for g in apply_gates(m, a)}
    assert {"GATE_CAP", "GATE_CASH_FLOW", "GATE_COC", "GATE_DSCR"} <= failed


def test_mortgage_zero_rate():
    assert f.mortgage_payment(360_000, 0.0, 30) == pytest.approx(1_000)


def test_operating_expenses_lines(a):
    opex = f.operating_expenses(2_000, 300_000, 1990, 50, a, vacancy=0.092, tax_rate=0.012,
                                state_insurance_annual=2_496)
    assert opex.tax == pytest.approx(300)
    assert opex.insurance == pytest.approx(3_120 / 12)  # Georgia example: 2,496 x 1.25
    assert opex.vacancy == pytest.approx(184)
    assert opex.management == pytest.approx(200)
    assert opex.leasing_fee == pytest.approx(400 / 12)
    assert opex.maintenance == pytest.approx(160)
    assert opex.capex == pytest.approx(1_205 / 12)
    assert opex.total == pytest.approx(300 + 260 + 184 + 200 + 400 / 12 + 160 + 1_205 / 12 + 50)


def test_ratios_and_paydown():
    assert f.grm(300_000, 2_500) == pytest.approx(10)
    assert f.rent_to_price(3_000, 300_000) == pytest.approx(0.01)
    assert f.discount_to_value(190_000, 200_000) == pytest.approx(0.05)
    paydown = f.principal_paydown_year1(225_000, 0.07, 30)
    assert 2_200 < paydown < 2_400
    assert f.cash_invested(200_000, 0.25, 0.01, points_pct=2.5) == pytest.approx(50_000 + 2_000 + 3_750)
