import pytest

from deal_finder.analysis.loans import (
    RateSet, conventional_rate, dscr_rate, lender_dscr, loan_options, ltv_adjustment, price_dscr_bands,
)


def test_conventional_rate_adds_investor_addon(a):
    assert conventional_rate(7.265, a) == pytest.approx(8.265)


def test_conventional_override_wins(a):
    a2 = a.with_overrides({"loans.conventional_rate_override": 6.9})
    assert conventional_rate(7.265, a2) == 6.9


def test_dscr_rate_moves_with_treasury(a):
    rate, points = dscr_rate(4.10, 4.05, "660-679", a, ltv=0.75)
    assert rate == pytest.approx(8.675)
    assert points == 2.5


def test_ltv_rules(a):
    assert ltv_adjustment(0.70, "760+", a) == -0.125
    assert ltv_adjustment(0.80, "760+", a) == 0.25
    assert ltv_adjustment(0.80, "660-679", a) is None  # 80% needs 700+
    assert ltv_adjustment(0.85, "760+", a) is None


def test_lender_dscr():
    assert lender_dscr(2_000, 1_200, 200, 100, 0) == pytest.approx(2_000 / 1_500)


def _rates():
    return RateSet(7.265, "OBMMIC30YF", "2026-12-03", 8.265, "test", 7.265, 4.10, 4.05, "2026-12-04")


def test_blank_band_prices_all_four(a):
    r = _rates()
    price_dscr_bands(r, a, 0.25)
    conv, dscr = loan_options(r, a, None, 0.25, 30)
    assert conv.annual_rate == 8.265
    assert [l.band for l in dscr] == ["760+", "720-759", "680-719", "660-679"]


def test_band_given_prices_one(a):
    r = _rates()
    price_dscr_bands(r, a, 0.25)
    _, dscr = loan_options(r, a, "720-759", 0.25, 30)
    assert [l.band for l in dscr] == ["720-759"]


def test_20pct_down_drops_low_bands(a):
    r = _rates()
    price_dscr_bands(r, a, 0.20)
    assert set(r.dscr_rates) == {"760+", "720-759"}
    assert any("660-679" in n for n in r.notes)
