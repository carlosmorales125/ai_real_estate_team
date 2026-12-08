import pytest

from conftest import FIXTURES
from deal_finder.analysis import pipeline
from deal_finder.analysis.hacks import hack_candidates, price_strategy
from deal_finder.main import build_flow, parser

HACK = "106-Fixture-Ln,-Atlanta,-GA-30318"


@pytest.fixture
def evaluated(tmp_path):
    args = parser().parse_args(["--zip", "30318", "--emails", "a@example.com", "--fixtures", str(FIXTURES),
                                "--runs-dir", str(tmp_path)])
    flow, ctx = build_flow(args, llm_factory=lambda: None, sender=lambda m: None)
    d = flow.d
    pipeline.resolve_rates(ctx, d.fred, d.dscr_transport)
    pipeline.fetch_listings(ctx, d.source, d.client)
    pipeline.evaluate_windows(ctx, d.client, d.fred, pipeline.bucket_and_flag(ctx))
    return ctx, d


def test_candidates_use_free_trigger_and_cap(evaluated):
    ctx, _ = evaluated
    assert hack_candidates(ctx, []) == [HACK]
    assert ctx.records[HACK].outcome == "rejected"  # fails whole


def test_suite_split_prices_from_estimates(evaluated):
    ctx, d = evaluated
    r = price_strategy(ctx, d.client, d.fred, HACK, "suite_split")
    assert r["qualifies"] and r["parts"] == {"main": pytest.approx(2_300), "suite": pytest.approx(1_300)}
    assert r["uplift"] == pytest.approx(3_600 / 2_600 - 1)
    assert "hack_uplift" in r["score"]["parts"] and "discount" not in r["score"]["parts"]
    assert any("zoning" in t for t in r["property_triggers"])


def test_house_hack_uses_owner_occupant_rate(evaluated):
    ctx, d = evaluated
    r = price_strategy(ctx, d.client, d.fred, HACK, "house_hack")
    assert {l["loan_kind"] for l in r["loans"]} == {"owner-occupant"}
    assert r["loans"][0]["rate"] == pytest.approx(7.265)
    assert r["hacked_rent"] == pytest.approx(2_300)


def test_unknown_listing_cannot_be_priced_by_tool(evaluated):
    from deal_finder.crew.tools import PriceSuiteSplitTool

    ctx, d = evaluated
    tool = PriceSuiteSplitTool(ctx, d.client, d.fred, [HACK])
    assert "not flagged" in tool._run("101-Fixture-Ln,-Atlanta,-GA-30318")
