"""Near-market reject, hard gates and the 0-100 score."""

from __future__ import annotations

from typing import Any

from deal_finder.analysis.finance import discount_to_value
from deal_finder.config import Assumptions
from deal_finder.rentcast.models import ValueEstimate


def near_market(price: float, value: ValueEstimate, a: Assumptions) -> dict[str, Any]:
    """Check 2. Reject thin discounts and shaky value estimates; flag very large discounts."""
    discount = discount_to_value(price, value.price)
    width = None
    if value.priceRangeLow is not None and value.priceRangeHigh is not None:
        width = (value.priceRangeHigh - value.priceRangeLow) / value.price
    comps = len(value.comparables)
    rejects: list[tuple[str, str]] = []
    min_disc = float(a.v("near_market.min_discount"))
    if discount < min_disc:
        rejects.append(("NEAR_MARKET", f"discount to value {discount:.1%} is under {min_disc:.0%}"))
    max_width = float(a.v("near_market.max_value_range_pct"))
    if width is not None and width > max_width:
        rejects.append(("VALUE_RANGE", f"value range {width:.0%} of estimate is wider than {max_width:.0%}"))
    min_comps = int(a.v("near_market.min_sale_comps"))
    if comps < min_comps:
        rejects.append(("VALUE_COMPS", f"{comps} sale comps, need {min_comps}"))
    flag = discount > float(a.v("near_market.flag_discount_over"))
    return {
        "pass": not rejects,
        "rule": rejects[0][0] if rejects else None,
        "reason": "; ".join(r for _, r in rejects),
        "value_estimate": value.price,
        "range_low": value.priceRangeLow,
        "range_high": value.priceRangeHigh,
        "range_width_pct": width,
        "sale_comps": comps,
        "discount": discount,
        "big_discount_flag": flag,
    }


def apply_gates(metrics: dict[str, Any], a: Assumptions, stress: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Failed gates with value and threshold. Empty list means every gate passed."""
    fails: list[dict[str, Any]] = []

    def show(fmt: str, x: float) -> str:
        if fmt.startswith("$"):
            return ("-" if x < 0 else "") + "${:,.0f}".format(abs(x))
        return fmt.format(x)

    def gate(code: str, name: str, value: float, threshold: float, ok: bool, fmt: str) -> None:
        if not ok:
            word = "over" if code == "STRESS_REPAIR_PAYBACK" else "under"
            fails.append({"code": code, "metric": name, "value": value, "threshold": threshold,
                          "text": f"{name} {show(fmt, value)} is {word} {show(fmt, threshold)}"})

    min_cap = float(a.v("gates.min_cap_rate"))
    gate("GATE_CAP", "cap rate", metrics["cap_rate"], min_cap, metrics["cap_rate"] >= min_cap, "{:.1%}")
    min_cf = float(a.v("gates.min_cash_flow_monthly"))
    gate("GATE_CASH_FLOW", "monthly cash flow", metrics["cash_flow_monthly"], min_cf,
         metrics["cash_flow_monthly"] >= min_cf, "${:,.0f}")
    min_coc = float(a.v("gates.min_cash_on_cash"))
    gate("GATE_COC", "cash-on-cash", metrics["cash_on_cash"], min_coc, metrics["cash_on_cash"] >= min_coc, "{:.1%}")
    min_dscr = float(a.v("gates.min_dscr"))
    gate("GATE_DSCR", "DSCR", metrics["dscr"], min_dscr, metrics["dscr"] >= min_dscr, "{:.2f}")
    if "lender_dscr" in metrics:
        min_l = float(a.v("gates.min_lender_dscr"))
        gate("GATE_LENDER_DSCR", "lender DSCR", metrics["lender_dscr"], min_l, metrics["lender_dscr"] >= min_l, "{:.2f}")
    if stress is not None:
        min_s = float(a.v("gates.min_stressed_cash_flow_monthly"))
        gate("STRESS_CASH_FLOW", "stressed monthly cash flow", stress["stressed_cash_flow_monthly"], min_s,
             stress["stressed_cash_flow_monthly"] >= min_s, "${:,.0f}")
        max_p = float(a.v("gates.max_repair_payback_months"))
        gate("STRESS_REPAIR_PAYBACK", "big-repair payback months", stress["repair_payback_months"], max_p,
             stress["repair_payback_months"] <= max_p, "{:.1f}")
    return fails


def _linear(value: float, floor: float, target: float, points: float) -> float:
    if value <= floor:
        return 0.0
    if value >= target:
        return float(points)
    return points * (value - floor) / (target - floor)


def score(
    metrics: dict[str, Any],
    stress: dict[str, Any],
    seller: dict[str, Any],
    a: Assumptions,
    *,
    discount: float | None = None,
    uplift: float | None = None,
) -> dict[str, Any]:
    """0-100. Hack deals pass `uplift` instead of `discount`."""
    s = a.raw("score")
    parts = {
        "cash_on_cash": _linear(metrics["cash_on_cash"], **_spec(s["cash_on_cash"])),
        "stressed_cash_flow": _linear(stress["stressed_cash_flow_monthly"], **_spec(s["stressed_cash_flow"])),
        "dscr": _linear(metrics["dscr"], **_spec(s["dscr"])),
        "cap_rate": _linear(metrics["cap_rate"], **_spec(s["cap_rate"])),
        "rent_to_price": _linear(metrics["rent_to_price"], **_spec(s["rent_to_price"])),
    }
    if uplift is not None:
        parts["hack_uplift"] = _linear(uplift, **_spec(s["hack_uplift"]))
    else:
        parts["discount"] = _linear(discount or 0.0, **_spec(s["discount"]))
    m = s["seller_motivation"]
    parts["seller_motivation"] = (
        (m["price_drop"] if seller.get("price_drop") else 0)
        + (m["stale"] if (seller.get("days_on_market") or 0) >= 365 else 0)
        + (m["on_market_90"] if (seller.get("days_on_market") or 0) >= 90 else 0)
    )
    parts = {k: round(v, 2) for k, v in parts.items()}
    return {"total": round(sum(parts.values()), 1), "parts": parts}


def _spec(entry: dict[str, Any]) -> dict[str, float]:
    return {"floor": float(entry["floor"]), "target": float(entry["target"]), "points": float(entry["points"])}
