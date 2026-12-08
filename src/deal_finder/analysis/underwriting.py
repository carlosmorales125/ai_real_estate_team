"""Underwrite one listing under one loan, and stress-test it."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from deal_finder.analysis import finance as f
from deal_finder.analysis.loans import LoanTerms, lender_dscr
from deal_finder.config import Assumptions


@dataclass
class ExpenseInputs:
    """Everything the expense budget needs besides rent and price."""

    tax_rate: float
    tax_source: str
    state_insurance_annual: float
    insurance_source: str
    vacancy: float
    vacancy_source: str
    hoa: float
    year_built: int | None

    def expenses(self, rent: float, price: float, a: Assumptions, vacancy: float | None = None) -> f.OperatingExpenses:
        return f.operating_expenses(
            rent, price, self.year_built, self.hoa, a,
            vacancy=self.vacancy if vacancy is None else vacancy,
            tax_rate=self.tax_rate,
            state_insurance_annual=self.state_insurance_annual,
        )


def underwrite(price: float, rent: float, exp: ExpenseInputs, loan: LoanTerms, a: Assumptions) -> dict[str, Any]:
    """All metrics for one loan. `rent` is the monthly underwriting rent."""
    opex = exp.expenses(rent, price, a)
    principal = price * (1 - loan.down_payment)
    pi = f.mortgage_payment(principal, loan.annual_rate / 100, loan.years)
    debt_annual = 12 * pi
    noi = f.noi(rent, opex.total)
    cash_flow_annual = noi - debt_annual
    invested = f.cash_invested(
        price, loan.down_payment, float(a.v("expenses.closing_cost_pct")), loan.points, float(a.v("expenses.rehab"))
    )
    metrics: dict[str, Any] = {
        "loan": loan.label,
        "loan_kind": loan.kind,
        "band": loan.band,
        "rate": loan.annual_rate,
        "points": loan.points,
        "down_payment": loan.down_payment,
        "years": loan.years,
        "price": price,
        "rent": rent,
        "loan_amount": principal,
        "p_and_i": pi,
        "debt_service_annual": debt_annual,
        "opex": opex.as_dict(),
        "opex_monthly": opex.total,
        "noi": noi,
        "cap_rate": f.cap_rate(noi, price),
        "cash_flow_annual": cash_flow_annual,
        "cash_flow_monthly": cash_flow_annual / 12,
        "cash_invested": invested,
        "cash_on_cash": f.cash_on_cash(cash_flow_annual, invested),
        "dscr": f.dscr(noi, debt_annual),
        "grm": f.grm(price, rent),
        "rent_to_price": f.rent_to_price(rent, price),
        "principal_paydown_y1": f.principal_paydown_year1(principal, loan.annual_rate / 100, loan.years),
    }
    if loan.kind == "dscr":
        metrics["lender_dscr"] = lender_dscr(rent, pi, opex.tax, opex.insurance, opex.hoa)
    return metrics


def stress_test(price: float, rent: float, exp: ExpenseInputs, metrics: dict[str, Any], a: Assumptions) -> dict[str, Any]:
    """Rent down 10%, vacancy doubled; plus a year-one roof as payback months."""
    stressed_rent = rent * (1 - float(a.v("stress.rent_drop")))
    stressed_vacancy = exp.vacancy * float(a.v("stress.vacancy_multiplier"))
    opex = exp.expenses(stressed_rent, price, a, vacancy=stressed_vacancy)
    stressed_cf = (f.noi(stressed_rent, opex.total) - metrics["debt_service_annual"]) / 12
    repair = float(a.v("stress.big_repair_cost"))
    monthly = metrics["cash_flow_monthly"]
    payback = repair / monthly if monthly > 0 else float("inf")
    return {
        "stressed_rent": stressed_rent,
        "stressed_vacancy": stressed_vacancy,
        "stressed_cash_flow_monthly": stressed_cf,
        "big_repair_cost": repair,
        "repair_payback_months": payback,
    }
