"""End-to-end Flow test on synthetic fixtures with stub LLMs: no keys, no network."""

import json
import re
from email import message_from_bytes

import pytest
from openpyxl import load_workbook
from stub_llm import StubLLM, prompt_text, tool_call

from conftest import FIXTURES
from deal_finder.main import build_flow, parser

GOOD = "101-Fixture-Ln,-Atlanta,-GA-30318"
BIG = "105-Fixture-Ln,-Atlanta,-GA-30318"
HACK = "106-Fixture-Ln,-Atlanta,-GA-30318"
STALE = "109-Fixture-Ln,-Atlanta,-GA-30318"


def _ids_after(label: str, text: str) -> list[str]:
    m = re.search(re.escape(label) + r"\s*(\[[^\]]*\])", text)
    return json.loads(m.group(1)) if m else []


def final(obj) -> str:
    return "Thought: I have what I need.\nFinal Answer: " + json.dumps(obj)


def reviewer_llm(reject=(), figure_first=False):
    state = {"n": 0}

    def respond(messages, response_model):
        text = prompt_text({"messages": messages})
        ids = _ids_after("Qualified deal listing IDs:", text)
        state["n"] += 1
        if state["n"] == 1:
            return tool_call("get_deal_record", {"listing_id": ids[0]})
        reason = "Comps are the same property type and nearby."
        if figure_first and state["n"] == 2:
            reason = "Rent of $2,400 is well supported."  # guardrail must bounce this
        return final({"decisions": [
            {"listing_id": i, "decision": "reject" if i in reject else "keep", "reason": reason,
             "risk_notes": ["Confirm the roof age."], "flag_for_hacker": False} for i in ids]})

    return StubLLM(responder=respond)


def hacker_llm():
    def respond(messages, response_model):
        text = prompt_text({"messages": messages})
        ids = _ids_after("flagged for a non-standard rental strategy:", text)
        if "price_suite_split" not in text.split("Observation")[-1] and "Observation" not in text:
            return tool_call("price_suite_split", {"listing_id": ids[0]})
        return final({"picks": [{"listing_id": i, "strategy": "suite_split",
                                 "explanation": "The suite layout supports two separate leases."} for i in ids]})

    return StubLLM(responder=respond)


def writer_llm(note_ids=(), summary="Two rentals cleared every gate this week; one large home works better split."):
    def respond(messages, response_model):
        text = prompt_text({"messages": messages})
        if "Observation" not in text:
            return tool_call("get_final_deals", {})
        return final({"summary": summary,
                      "deal_notes": [{"listing_id": i, "note": "Check the roof first."} for i in note_ids],
                      "hack_notes": []})

    return StubLLM(responder=respond)


def run_flow(tmp_path, llms, extra=()):
    args = parser().parse_args(["--zip", "30318", "--emails", "a@example.com,b@example.com,a@example.com",
                                "--fixtures", str(FIXTURES), "--runs-dir", str(tmp_path), *extra])
    queue = list(llms)
    sent = []
    flow, ctx = build_flow(args, llm_factory=lambda: queue.pop(0), sender=sent.append)
    flow.kickoff()
    return flow, ctx, sent


def test_full_flow_on_fixtures(tmp_path):
    flow, ctx, sent = run_flow(tmp_path, [reviewer_llm(), hacker_llm(), writer_llm(note_ids=[GOOD])])
    out = {lid: (r.outcome, r.rule) for lid, r in ctx.records.items()}

    assert out[GOOD][0] == "qualified"
    assert out[STALE][0] == "qualified"
    assert out["102-Fixture-Ln,-Atlanta,-GA-30318"] == ("rejected", "NEAR_MARKET")
    assert out["103-Fixture-Ln,-Atlanta,-GA-30318"] == ("rejected", "RENT_CONFIDENCE")
    assert out["107-Fixture-Ln,-Atlanta,-GA-30318"] == ("rejected", "PREFILTER")
    assert out["108-Fixture-Ln,-Atlanta,-GA-30318"] == ("skipped", "WINDOW")
    assert ctx.records["104-Fixture-Ln,-Atlanta,-GA-30318"].stage in ("gates", "stress test")

    # Rent Hacker: the 4-bed/3-bath fails whole but qualifies split
    assert out[HACK][0] == "hack opportunity"
    assert ctx.records[HACK].hacker["strategy"] == "suite_split"
    assert ctx.records[HACK].hacker["hacked_rent"] == pytest.approx(3_600)

    # every deal traces to a RentCast ID with saved API responses
    for rec in ctx.qualified():
        assert rec.provenance["value_estimate"]["source"] == "api"
        assert rec.id in ctx.value_estimates and rec.id in ctx.rent_estimates
    assert any((ctx.run_dir / "raw").iterdir())

    # both loans and all four DSCR bands (no --credit-band)
    good = ctx.records[GOOD]
    assert {l["loan_kind"] for l in good.loans} == {"conventional", "dscr"}
    assert sorted(l["band"] for l in good.loans if l["loan_kind"] == "dscr") == ["660-679", "680-719", "720-759", "760+"]

    # dry run (fixtures) never sends; email + workbook saved and verified
    assert sent == [] and flow.state.status.startswith("dry run")
    assert flow.state.subject.startswith("Rental deals for 30318: ")
    html = (ctx.run_dir / "email.html").read_text()
    assert "Hack opportunities" in html and f"RentCast ID: [{GOOD}]" in html
    msg = message_from_bytes((ctx.run_dir / "email.eml").read_bytes())
    assert msg["To"] == "a@example.com, b@example.com"  # duplicate removed
    wb = load_workbook(next(ctx.run_dir.glob("audit-30318-*.xlsx")))
    assert set(wb.sheetnames) == {"Listings", "Run summary", "Rates and assumptions", "Comps"}
    assert wb["Listings"].max_row - 2 == len(ctx.records)


def test_reviewer_can_only_shrink_and_guardrail_bounces_figures(tmp_path):
    _, ctx, _ = run_flow(tmp_path, [reviewer_llm(reject=[STALE], figure_first=True), hacker_llm(), writer_llm()])
    assert ctx.records[STALE].outcome == "rejected"
    assert ctx.records[STALE].rule == "REVIEWER_REJECT"
    assert "$" not in ctx.records[GOOD].reviewer["reason"]


def test_figure_in_agent_text_fails_the_run(tmp_path):
    bad_writer = StubLLM(responder=lambda m, r: final({"summary": "Cash flow of $512 a month.",
                                                       "deal_notes": [], "hack_notes": []})
                         if "Observation" in prompt_text({"messages": m}) else tool_call("get_final_deals", {}))
    with pytest.raises(Exception, match="guardrail validation") as err:
        run_flow(tmp_path, [reviewer_llm(), hacker_llm(), bad_writer])
    assert "$512" in str(err.value)
    assert not list(tmp_path.glob("*/email.eml"))  # nothing built to send


def test_zero_deals_still_builds_none_found_email(tmp_path):
    _, ctx, _ = run_flow(tmp_path, [hacker_llm(), writer_llm(summary="No listing met the criteria.")],
                         extra=["--min-cash-flow", "5000"])
    assert ctx.qualified() == []
    assert "none found" in (ctx.run_dir / "email.eml").read_text()
    assert "No deals found" in (ctx.run_dir / "email.html").read_text()


def test_threshold_change_changes_results_without_code(tmp_path):
    _, ctx, _ = run_flow(tmp_path, [reviewer_llm(), hacker_llm(), writer_llm()], extra=["--credit-band", "760+"])
    good = ctx.records[GOOD]
    assert [l["band"] for l in good.loans if l["loan_kind"] == "dscr"] == ["760+"]


def test_verify_rejects_unknown_figure_and_id(tmp_path):
    from deal_finder.crew.schemas import EmailNarrative
    from deal_finder.report.render import render_email
    from deal_finder.report.verify import verify_email, verify_narrative

    _, ctx, _ = run_flow(tmp_path, [reviewer_llm(), hacker_llm(), writer_llm()])
    narrative = EmailNarrative(summary="ok", deal_notes=[{"listing_id": "made-up-id", "note": "x"}])
    assert any("unknown listing ID" in p for p in verify_narrative(ctx, narrative))
    html, text, tracker = render_email(ctx, EmailNarrative(summary="fine"), ctx.today)
    assert verify_email(ctx, html, text, tracker) == []
    problems = verify_email(ctx, html, text + "\nBonus: $9,999 and RentCast ID: [fake-id]", tracker)
    assert any("$9,999" in p for p in problems) and any("fake-id" in p for p in problems)
