# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Rental Deal Finder: one zip → RentCast listings → rent verification → underwriting under a conventional and a DSCR loan → one email with up to 10 deals plus "hack opportunities". Full spec in `docs/DESIGN.md`; CrewAI API notes in `AGENTS.md` (pinned `crewai[anthropic]==1.15.50`, see its "Common Pitfalls" section).

## Commands

```bash
uv sync                                   # install (incl. dev group: pytest)
uv run pytest                             # full suite, offline
uv run pytest tests/test_loans.py         # one file
uv run pytest tests/test_flow.py -k name  # one test

# Offline end-to-end replay: no RentCast/FRED keys, no billed calls, never sends (agents still need OPENROUTER_API_KEY)
uv run deal-finder --zip 30318 --emails you@example.com --fixtures tests/fixtures/synthetic_30318

# Live, build + verify but don't send
uv run deal-finder --zip 30318 --emails you@example.com --dry-run

uv run plot                               # render flow diagram (deal_finder_flow.html)
python tests/fixtures/make_synthetic.py   # regenerate synthetic fixtures
```

No linter/formatter configured. `crewai run` maps to `deal_finder.main:kickoff` (same flags as `deal-finder`).

**Live runs cost money/quota.** RentCast free plan = 50 calls/month; a new zip costs ~33. Client enforces per-run cap (40) and monthly cap (counted in `.cache/deal_finder.sqlite`) unless `--allow-overage`. Prefer `--fixtures` or cached data when developing.

## Core design rule

Every number comes from Python + API data; LLM agents only judge and write words. Enforced in three places — keep all three intact when changing anything agent-facing:
1. Agent tools (`crew/tools.py`) take only a listing ID and read from `RunContext`; agents can never pass in a number.
2. `crew/schemas.py:no_figures` guardrail on every task bounces any dollar/percent figure in agent output.
3. `report/verify.py` fails the run (before send) if any ID or figure in the email/workbook doesn't match computed values.

Also: the Deal Reviewer can only shrink the deal list (`flow.py:apply_review`); Rent Hacker only picks a strategy, Python prices it (`apply_hacks` → `analysis/hacks.py:price_strategy`).

## Architecture

- `main.py:build_flow` wires everything (clients, cache, `RunContext`, LLM factory, sender) into `FlowDeps` and passes it to `DealFinderFlow`. Tests call `build_flow` with a stub `llm_factory` and `sender`. `--fixtures` swaps in `FixtureTransport` + in-memory cache and forces dry-run.
- `flow.py`: CrewAI Flow. validate → fetch rates/listings → bucket & flag → evaluate search windows → router (`review_deals` | `no_deals`) → Deal Reviewer → Rent Hacker (flagged only) → Report Writer → verify → send. Code steps delegate to `analysis/pipeline.py`.
- `run_context.py:RunContext`: per-run store (inputs, assumptions, listings, `ListingRecord`s with outcome/stage/rule, log) and run folder writer. Every run writes `runs/<zip>-<timestamp>/` (inputs, `raw/` API responses, rates, deals, agent JSON, email html/txt/eml, audit xlsx, run_log) — inspect these to debug.
- `crew/crew.py`: three `@CrewBase` one-task crews sharing `config/agents.yaml` but each with its **own** tasks YAML (CrewBase resolves every task in its tasks_config). LLM from `LLM_MODEL` env (default `openrouter/openrouter/free`), fresh per crew.
- `analysis/`: pure math (finance, loans, screens, rent, underwriting, scoring, hacks, windows, price_drops); `reference.py` loads `data/*.csv` (county tax, state insurance).
- `rentcast/` client with caps, retries, SQLite cache (`.cache/`); `rates/` FRED client + DSCR page cross-check; `report/` Jinja email, audit workbook, verify, Gmail SMTP send.
- `config/assumptions.yaml`: every threshold/expense/rate spread/cap, each tagged `sourced` / `criterion` / `tune`. Access via `Assumptions.v("dotted.path")`; CLI flags override via `with_overrides`. Change numbers here, not in code.

## Testing

`tests/conftest.py` blocks all sockets and disables CrewAI tracing/telemetry. `tests/stub_llm.py` is a stub `BaseLLM` that scripts text, tool calls and structured output; `test_flow.py` runs the full flow on `tests/fixtures/synthetic_30318` (synthetic, made-up listings) and asserts on prompts the agents received. New tests must not need network or real keys.
