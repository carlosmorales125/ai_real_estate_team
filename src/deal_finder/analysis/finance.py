"""Pure financial math. No network, no files, no LLM: same inputs, same output."""

from __future__ import annotations

from dataclasses import asdict, dataclass

from deal_finder.config import Assumptions


def mortgage_payment(principal: float, annual_rate: float, years: int = 30) -> float:
    """Monthly P&I: P x r / (1 - (1 + r)^-n), r = annual_rate / 12, n = years x 12.

    `annual_rate` is a decimal (0.07 for 7%).
    """
    n = years * 12
    if principal <= 0:
        return 0.0
    r = annual_rate / 12
    if r == 0:
        return principal / n
    return principal * r / (1 - (1 + r) ** -n)


@dataclass
class OperatingExpenses:
    """Monthly operating expenses by line (everything except the mortgage)."""

    tax: float
    tax_rate: float
    insurance: float
    vacancy: float
    vacancy_rate: float
    management: float
    leasing_fee: float
    maintenance: float
    capex: float
    hoa: float
    utilities: float

    @property
    def total(self) -> float:
        return (
            self.tax + self.insurance + self.vacancy + self.management + self.leasing_fee
            + self.maintenance + self.capex + self.hoa + self.utilities
        )

    def as_dict(self) -> dict[str, float]:
        d = asdict(self)
        d["total"] = self.total
        return d


def operating_expenses(
    rent: float,
    price: float,
    year_built: int | None,
    hoa: float,
    assumptions: Assumptions,
    *,
    vacancy: float,
    tax_rate: float,
    state_insurance_annual: float,
) -> OperatingExpenses:
    """Monthly breakdown from the expense table. `year_built` only matters for the checklist."""
    del year_built  # condition is handled by the checklist, not the budget
    a = assumptions
    ref_price = float(a.v("expenses.insurance_reference_price"))
    insurance_annual = state_insurance_annual * float(a.v("expenses.landlord_insurance_multiplier")) * price / ref_price
    return OperatingExpenses(
        tax=tax_rate * price / 12,
        tax_rate=tax_rate,
        insurance=insurance_annual / 12,
        vacancy=vacancy * rent,
        vacancy_rate=vacancy,
        management=float(a.v("expenses.management_pct")) * rent,
        leasing_fee=float(a.v("expenses.leasing_fee_annual")) / 12,
        maintenance=float(a.v("expenses.maintenance_pct")) * rent,
        capex=float(a.v("expenses.capex_annual")) / 12,
        hoa=hoa,
        utilities=float(a.v("expenses.owner_utilities_monthly")),
    )


def noi(rent: float, opex: float) -> float:
    """Annual NOI from monthly rent and monthly operating expenses."""
    return 12 * (rent - opex)


def cap_rate(noi_annual: float, price: float) -> float:
    return noi_annual / price


def dscr(noi_annual: float, debt_service_annual: float) -> float:
    if debt_service_annual <= 0:
        return float("inf")
    return noi_annual / debt_service_annual


def cash_invested(price: float, down_payment_pct: float, closing_pct: float, points_pct: float = 0.0, rehab: float = 0.0) -> float:
    """Down payment + closing costs + lender points (on the loan amount) + rehab."""
    loan = price * (1 - down_payment_pct)
    return price * down_payment_pct + price * closing_pct + loan * points_pct / 100 + rehab


def cash_on_cash(cash_flow_annual: float, invested: float) -> float:
    return cash_flow_annual / invested if invested > 0 else float("inf")


def grm(price: float, monthly_rent: float) -> float:
    return price / (12 * monthly_rent)


def rent_to_price(monthly_rent: float, price: float) -> float:
    return monthly_rent / price


def discount_to_value(price: float, value: float) -> float:
    return 1 - price / value


def principal_paydown_year1(principal: float, annual_rate: float, years: int = 30) -> float:
    payment = mortgage_payment(principal, annual_rate, years)
    r = annual_rate / 12
    balance = principal
    for _ in range(12):
        interest = balance * r
        balance -= payment - interest
    return principal - balance
