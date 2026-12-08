"""Secrets stay out of reports; API and agent text can't inject HTML or spreadsheet formulas."""

import httpx
from openpyxl import load_workbook

from deal_finder.rates.fred import FredClient
from deal_finder.redact import safe_error
from deal_finder.rentcast.cache import Cache


def test_safe_error_drops_api_key_from_http_errors():
    req = httpx.Request("GET", "https://api.stlouisfed.org/fred/series/observations?series_id=X&api_key=SECRET123")
    exc = httpx.HTTPStatusError("bad", request=req, response=httpx.Response(400, request=req))
    assert "SECRET123" not in str(safe_error(exc)) and "HTTP 400" in safe_error(exc)
    assert "SECRET123" not in safe_error(ValueError("failed for ...&api_key=SECRET123&x=1"))


def test_fred_failure_note_has_no_key(tmp_path):
    transport = httpx.MockTransport(lambda r: httpx.Response(400, text="bad key"))
    fred = FredClient("SECRET123", Cache(tmp_path / "c.sqlite"), "run", transport=transport)
    assert fred.latest("MORTGAGE30US") is None
    assert fred.errors and all("SECRET123" not in e for e in fred.errors)


def test_html_email_escapes_agent_text(tmp_path):
    from test_flow import reviewer_llm, hacker_llm, run_flow, writer_llm
    _, ctx, _ = run_flow(tmp_path, [reviewer_llm(), hacker_llm(), writer_llm(summary="<script>alert(1)</script> Deals look solid.")])
    html = (ctx.run_dir / "email.html").read_text()
    assert "<script>" not in html and "&lt;script&gt;" in html


def test_workbook_stores_formula_text_as_text(tmp_path):
    from test_flow import reviewer_llm, hacker_llm, run_flow, writer_llm
    _, ctx, _ = run_flow(tmp_path, [reviewer_llm(), hacker_llm(), writer_llm()])
    rec = next(iter(ctx.records.values()))
    ctx.listings[rec.id].__dict__["formattedAddress"] = '=HYPERLINK("http://evil","x")'
    from deal_finder.report.audit_xlsx import write_workbook
    path = write_workbook(ctx, tmp_path / "wb.xlsx")
    cells = [c for ws in load_workbook(path).worksheets for row in ws.iter_rows() for c in row]
    assert not any(c.data_type == "f" for c in cells)
    assert any(c.value == '=HYPERLINK("http://evil","x")' for c in cells)
