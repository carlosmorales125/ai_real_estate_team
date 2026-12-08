# Rental Deal Finder (RentCast + CrewAI)

Takes one zip, a list of recipients and an optional credit band, pulls active
for-sale listings from RentCast, verifies rent, underwrites every candidate under
a conventional and a DSCR loan, and emails up to 10 deals that clear hard gates,
plus a separate "hack opportunities" section. Design: [`docs/DESIGN.md`](docs/DESIGN.md).

**Design rule:** every number comes from Python and API data. The three agents
(Deal Reviewer, Rent Hacker, Report Writer) only judge and write words; a
guardrail bounces any dollar/percent figure they type, and `verify.py` fails the
run if any figure in the email doesn't match a computed value.

## Setup

```bash
uv sync
cp .env.example .env    # fill in RENTCAST_API_KEY, FRED_API_KEY, OPENROUTER_API_KEY, GMAIL_*
```

## Run

```bash
# live (spends RentCast calls; ~33 per new zip, capped at 40/run and 50/month)
uv run deal-finder --zip 30318 --emails you@example.com,partner@example.com --min-beds 3 --max-price 350000

# build and verify the email without sending it
uv run deal-finder --zip 30318 --emails you@example.com --dry-run

# replay saved responses: no RentCast/FRED keys, no billed calls, never sends (agents still need OPENROUTER_API_KEY)
uv run deal-finder --zip 30318 --emails you@example.com --fixtures tests/fixtures/synthetic_30318
```

Options: `--property-types single-family,condo,townhouse,multi-family`, `--credit-band 760+|720-759|680-719|660-679`,
`--min-price`, `--max-price`, `--min-beds`, `--down-payment 25`, `--loan-term 30`, `--min-cash-flow 200`,
`--no-cache`, `--allow-overage`, `--verbose`.

Each run writes `runs/<zip>-<timestamp>/`: inputs, raw API responses, rates, every
listing record, agent outputs, `email.html/.txt/.eml` and `audit-<zip>-<date>.xlsx`.

## Tests

```bash
uv run pytest        # offline: stub LLMs, fixture transport, sockets blocked
```

## Layout

| Path | What |
| --- | --- |
| `config/assumptions.yaml` | Every threshold, expense, rate spread and cap (sourced / criterion / tune) |
| `src/deal_finder/flow.py` | CrewAI Flow: validate → fetch → bucket → evaluate windows → review → hack → write → verify → send |
| `src/deal_finder/crew/` | 3 agents (`config/agents.yaml`), one task file per step crew, read-only tools taking only a listing ID |
| `src/deal_finder/analysis/` | Pure math: finance, loans, screens, rent, underwriting, scoring, hacks; `pipeline.py` runs the code steps |
| `src/deal_finder/rentcast/` | API client (caps, retries), SQLite cache, models |
| `src/deal_finder/rates/` | FRED client, DSCR page cross-check |
| `src/deal_finder/report/` | Email templates, audit workbook, verify, Gmail send |
| `data/` | County tax rates and state insurance reference files |
| `tests/fixtures/synthetic_30318` | **Synthetic** fixtures (made-up listings) until real ones are recorded |
