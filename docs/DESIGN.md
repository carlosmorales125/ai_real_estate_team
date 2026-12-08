# Rental Deal Finder MVP: Design (RentCast + CrewAI)

Dec 7, 2026 · @Carlos Morales

## Summary and scope

The MVP takes one zip code, a list of email addresses and an optional credit score band, pulls active for-sale listings from RentCast, estimates rent for each one, and sends one email to every recipient with up to 10 rental deals that clear hard financial thresholds. If nothing clears them, the email says so.

- **In scope:** rentals only, single-family, condo and townhouse by default, plus 2 to 4 unit multi-family when `--property-types` includes it, one zip per run, any number of recipients, run from the command line.
- **Deferred:** fix and flip (ARV, rehab budgets), scheduling, a web front end, multi-zip runs, a database of past results.
- **Design rule:** every number in the math comes from code, not from an LLM. Agents decide what to fetch and write the email; Python tools do the fetching and arithmetic. This is what keeps the no-fabrication rule enforceable.

### Inputs

Runs on Carlos's computer from the command line, for example `deal-finder --zip 30318 --emails you@example.com --min-beds 3 --max-price 350000`.

Second example, sending to several people: separate the addresses with commas and no spaces. Everyone receives the same single email.

```
deal-finder --zip 30318 --emails you@example.com,partner@example.com,agent@example.com
```

| Input | Required | Default | Effect |
| --- | --- | --- | --- |
| `--zip` | Yes | — | One 5-digit zip per run |
| `--emails` | Yes | — | One or more recipients, comma-separated |
| `--property-types` | No | `single-family,condo,townhouse` | Comma-separated; add `multi-family` for 2 to 4 unit buildings. Sent to RentCast as `propertyType` |
| `--credit-band` | No | Blank: DSCR loan must work at 660-679 | 760+, 720-759, 680-719, 660-679 |
| `--min-price`, `--max-price` | No | No limit | Sent to RentCast as the `price` range, so it also saves calls |
| `--min-beds` | No | No limit | Sent to RentCast as `bedrooms` |
| `--down-payment` | No | 25% | Both loans (DSCR lenders usually require at least 20 to 25%) |
| `--loan-term` | No | 30 years | Both loans |
| `--min-cash-flow` | No | $200 a month | Replaces the cash-flow gate |

Multi-family listings cost one extra RentCast call each, because the unit count lives only in the property record (`features.unitCount`). Rent is RentCast's per-unit estimate times the unit count, which assumes similar units and is printed beside the deal. A listing with no unit count, or more than 4 units, is skipped. The input values map to RentCast's pipe-separated `propertyType` filter, for example `Single Family|Multi-Family`.

The interest rate is never an input: it always comes from the live rate sources, unless a real quote is set in `assumptions.yaml`.

## Rental scoring

Each listing goes through the same eight checks an experienced rental investor would run, in order of cost: free screens first, paid API calls next, then hard gates, a stress test, and a manual checklist for what data cannot answer. A listing becomes a deal only if it passes every gate; the score then ranks the ones that pass. Every number lives in `assumptions.yaml` and is one of three kinds: **sourced** (from live data or a dated published source, cited), **criterion** (an investor preference Carlos sets, with a common benchmark), or **tune** (a data-quality or budget setting to calibrate on the first runs). All math is done by the Python functions listed under Build instructions.

| Check | When | Outcome |
| --- | --- | --- |
| 1. Quick screens | Before any per-listing API call | Decides which listings get AVM calls |
| 2. Near-market reject | After Value Estimate | Hard reject |
| 3. Verify rent | After Rent Estimate | Hard reject if rent cannot be trusted |
| 4. Expense budget | Underwriting | Feeds the metrics |
| 5. Key metrics | Underwriting | Hard gates |
| 6. Stress test | Underwriting | Hard gate |
| 7. Total return | Reported | Information only |
| 8. Location and condition | Email | Data we have is shown; the rest is a per-deal checklist |

### 1. Quick screens (free, prefilter only)

These use the zip's median rent for the listing's bedroom count (Market Statistics) as a stand-in rent, so they only decide where to spend API calls. Nothing from them appears in the email.

- **1% rule:** stand-in rent ÷ price must be at least 0.6% (tune). A filter, not a verdict: in expensive metros most good rentals miss 1%.
- **Gross rent multiplier:** price ÷ annual stand-in rent must be no more than 1.1 × the zip's median GRM (zip median sale price ÷ 12 × zip median rent) (tune).
- **50% rule:** rough cash flow = 50% of stand-in rent − mortgage payment. Listings that pass the first two screens are ranked by this, and the top 15 per run go on (tune: set by the free plan's call budget).

### 2. Near-market auto-reject

Discount = 1 − list price ÷ RentCast value estimate (`/avm/value`).

- **Reject if the discount is under 5%.** Priced within 5% of value means there is no deal on price. Why 5%: automated valuations of listed homes miss the final sale price by about 2% at the median (Zillow reports 1.8% for on-market homes, refreshed Dec 2, 2026), so a gap under about 2.5 times that is mostly estimate noise. RentCast does not publish its own accuracy figure, so this borrows Zillow's. The cash-flow gates and stress test remain the main defense against weak deals.
- **Reject if the value estimate is shaky:** range wider than 25% of the estimate (tune; RentCast publishes no confidence figure), or fewer than 5 sale comps.
- **Flag discounts over 30% (tune) for the Deal Reviewer.** Gaps that large usually mean a condition problem, a distressed or auction sale, or a data error, so the reviewer must explain one before it reaches the email.

### 3. Verify the rent

Overstated rent is where most bad deals start, so the listing's own rent claims are never used. Rent Estimate (`/avm/rent/long-term`) is called with `maxRadius=0.5`, `daysOld=365` and `compCount=15`, so comps are within half a mile and on the market in the last 12 months.

- **Underwriting rent = the lower of** RentCast's `rent` and the median rent of the 5 most similar comps (highest `correlation`).
- **Reject if** fewer than 5 comps come back within half a mile, or the rent range is wider than 30% of rent (tune). No second call at a wider radius in the MVP.
- Comps must match bedrooms within ±1 and square footage within ±25% (tune); comps outside that are dropped before the median.

### 4. Expense budget

| Expense | Value used | Source |
| --- | --- | --- |
| Property tax | County effective tax rate × purchase price. The listing's `countyFips` picks the county | [ACS 2020-2024 county file](https://data.mendeley.com/datasets/4y2xvg8w5z/1) (median tax ÷ median value, 3,144 counties, CC BY 4.0), saved in the repo. These rates reflect owner-occupied homes; where homestead exemptions apply (Georgia, for example) a rental pays more, so the email flags it |
| Insurance | State average premium × 1.25 × price ÷ $300,000. Georgia: $2,496 × 1.25 = $3,120 a year on a $300k home | State averages for $300,000 dwelling coverage from [Insurify, Dec 1, 2026](https://insurify.com/homeowners-insurance/knowledge/average-cost-of-homeowners-insurance/), saved in the repo. Landlord policies cost about 25% more ([Hippo](https://www.hippo.com/learn-center/landlord-insurance-cost)). The email still says to get a real quote |
| Vacancy | Rental vacancy rate for the listing's Census region, fetched each run | FRED `RRVRNEQ156N`, `RRVRMWQ156N`, `RRVRSOQ156N`, `RRVRWEQ156N`. Q3 2026: South 9.2%, US 7.6% ([FRED](https://fred.stlouisfed.org/series/RRVRSOQ156N)) |
| Property management | 10% of rent plus a $400 leasing fee per year | About 10% of rent, range 8 to 12%, placement $300 to $500 ([iPropertyManagement, Jul 2026](https://ipropertymanagement.com/research/property-management-fees)). One new lease a year is the conservative case |
| Repairs and maintenance | 8% of rent | **Criterion.** Middle of the 5 to 10% range in Carlos's investor checklist; no published benchmark found |
| CapEx reserve | $1,205 a year: roof $9,150 ÷ 20 years + HVAC $8,209 ÷ 15 years + water heater $2,000 ÷ 10 years | Roof $6,000 to $12,300 over 20+ years and water heater $1,000 to $3,000 over about 10 years ([Angi](https://angi.com/articles/average-lifespan-home-features-and-costs-renovate-them.htm)); HVAC $8,209 average, replace at 10 to 15 years ([This Old House, Sep 2026](https://www.thisoldhouse.com/heating-cooling/hvac-replacement-cost-calculator)). Homes built before 1980 also get the condition checklist |
| HOA | Listing `hoa.fee` | RentCast; $0 if none listed |
| Owner-paid utilities and lawn | $0 | **Criterion.** Unknown from listing data; set if you pay them |
| Closing costs | 1% of price (plus lender points on the DSCR loan) | National average purchase closing costs are about 1% of price ([LodeStar 2026 report via NMP](https://nationalmortgageprofessional.com/news/closing-costs-stay-near-1-nationally-state-level-taxes-drive-variability)); state transfer taxes cause most of the variation |
| Financing | Two loans at today's rates | See Mortgage rates and loan types |
| Rehab | $0 | Rentals assumed rent-ready in the MVP; still counted in cash invested |

### 5. Key metrics and hard gates

| Metric | Definition | Gate |
| --- | --- | --- |
| NOI | Annual rent − annual operating expenses (everything except the mortgage) | None |
| Cap rate | NOI ÷ price | At least 6% (**criterion**) |
| Annual cash flow | NOI − annual mortgage payments | At least $2,400 a year, $200 a month (**criterion**, set by Carlos; `--min-cash-flow`) |
| Cash-on-cash | Annual cash flow ÷ (down payment + closing costs + points + rehab) | At least 8% (**criterion**) |
| DSCR | NOI ÷ annual mortgage payments | At least 1.20, the common lender benchmark from Carlos's investor checklist (**criterion**) |
| GRM and rent-to-price | Price ÷ annual rent; monthly rent ÷ price | Reported and scored, no gate |

### 6. Stress test

The numbers are rerun with rent down 10% and vacancy doubled (16%).

- **Gate:** stressed cash flow must be $0 a month or better. A deal that only works under perfect conditions is rejected.
- **Big repair:** a roof replacement in year one, $9,150 (midpoint of Angi's $6,000 to $12,300), shown as payback months = $9,150 ÷ normal monthly cash flow. Reject if over 24 months (**criterion**).

### 7. Total return (reported, never a gate)

The email shows year-one loan principal paydown. Appreciation and depreciation (27.5-year schedule) are not modeled in the MVP. Thin or negative cash flow is never rescued by them, because that would be a bet on the market, which the gates are designed to exclude.

### 8. Location and condition

What the data has goes in the email: the zip's median days on market and rent trend (Market Statistics), and the home's year built. The rest cannot be checked from RentCast, so each deal carries a "before you offer" checklist: schools, crime, flood zone, HOA rental restrictions (many Georgia subdivisions cap or ban rentals), local landlord-tenant rules, an insurance quote, roof, HVAC and water heater ages, and an inspection. The Deal Reviewer adds property-specific items (for example, HOA present: confirm rentals are allowed; built before 1980: check for galvanized or polybutylene plumbing and an outdated electrical panel). These items never pass or fail a deal.

### Score, 0 to 100

Only deals that pass every gate are scored. Each factor earns points on a straight line from its floor (0 points) to its target (full points).

| Factor | Points | Floor → target |
| --- | --- | --- |
| Cash-on-cash return | 30 | 8% → 16% |
| Stressed monthly cash flow | 15 | $0 → $300 |
| DSCR | 15 | 1.20 → 1.60 |
| Discount to market value | 15 | 5% → 25% |
| Cap rate | 10 | 6% → 10% |
| Rent-to-price | 5 | 0.7% → 1.2% |
| Seller motivation | 10 | Price drop 5, stale 365+ days 3, on market 90+ days 2 |

The weights are a **criterion** that favors cash return and resilience. They only change the order in the email, never which listings qualify.

## Mortgage rates and loan types

Every run fetches today's rates before underwriting and tests each deal under two loans: a conventional investor mortgage and a DSCR loan. A deal qualifies if it passes every gate under at least one of them, and the email shows both side by side. Rates come from free public data; the DSCR rate is an estimate, because no free API publishes lender DSCR rates.

### Rate sources

| Loan | Rate used | Source |
| --- | --- | --- |
| Conventional investor, 30-year fixed | Optimal Blue conforming 30-year index + 1.0 point for an investment property | Index: [OBMMIC30YF on FRED](https://fred.stlouisfed.org/series/OBMMIC30YF), daily from actual rate locks, 7.265% on Dec 3, 2026. Add-on: investment loans run "1-2% more", "typically by a percentage point or more" ([Bankrate, Dec 7, 2026](https://www.bankrate.com/mortgages/investment-property-rates)); 1.0 is the low end |
| Fallback for conventional | Freddie Mac 30-year average + 1.0 | [MORTGAGE30US on FRED](https://fred.stlouisfed.org/series/MORTGAGE30US), weekly, 7.21% for the week of Dec 3, 2026 |
| DSCR, 30-year fixed, 75% LTV | Indicative rate for the credit band (table below), moved by the change in the 5-year Treasury (FRED `DGS5`) since Dec 3, 2026 | Band rates: upper end of [DSCR Capital Partners' indicative grid, Dec 3, 2026](https://dscrcapitalpartners.com/dscr-loan-rates/). Moving with the 5-year Treasury follows [CrowdfundedWealth's method](https://www.crowdfundedwealth.com/articles/dscr-loan-rates-2026) and [OfferMarket's index](https://www.offermarket.us/blog/dscr-loan-interest-rates) |
| DSCR cross-check (hacky) | Published DSCR tier ranges | [CrowdfundedWealth DSCR rates](https://www.crowdfundedwealth.com/articles/dscr-loan-rates-2026) fetched once per run and stored as an unverified snapshot; warns if the band rate differs by more than 0.75 points. Its Nov 2026 tiers run higher (700-720 FICO at 75% LTV: 8.22 to 8.97%), so a warning is likely and worth reading |
| Your real quote | Overrides everything above | `dscr_rate_override` and `conventional_rate_override` in `assumptions.yaml` |

**DSCR rate by credit band** (30-year fixed, 75% LTV, as of Dec 3, 2026; the upper end of each band's range is used, to stay conservative):

| Band | Rate | Lender points |
| --- | --- | --- |
| 760+ | 7.500% | 1.5 |
| 720-759 | 7.875% | 1.5 |
| 680-719 | 8.375% | 1.5 |
| 660-679 | 8.625% | 2.5 |

LTV changes from the same grid: 70% LTV is 0.125 lower; 80% LTV is 0.25 higher and needs a 700+ score. Points: retail DSCR loans charge 1.0 to 2.0 points, lower tiers 2 to 3 ([CrowdfundedWealth, Nov 2026](https://www.crowdfundedwealth.com/articles/dscr-loan-rates-2026)); the midpoint of each range is used.

FRED calls go to `https://api.stlouisfed.org/fred/series/observations` with `series_id`, `api_key`, `file_type=json`, `sort_order=desc` and `limit=1`. Add `FRED_API_KEY` to `.env`. If a fetch fails, the run uses the last cached rate if it is under 7 days old, otherwise the config default, and the email says which.

### How the two loans differ in underwriting

| Item | Conventional | DSCR loan |
| --- | --- | --- |
| Down payment | 25% by default (`--down-payment`) | Same; at 660-679 the most a lender allows is 75% LTV |
| Closing costs | 1% of price | 1% of price + lender points from the band table |
| Prepayment penalty | None | Usually 1 to 5 years (noted in the email, not modeled) |
| Lender's qualifying test | Your income (not modeled) | Lender DSCR = monthly rent ÷ (principal + interest + taxes + insurance + HOA) of at least 1.00. A 660 score still gets 75% LTV at a DSCR of 1.00 or more in [ACC Mortgage's DSCR matrix, Sep 1, 2026](https://accmortgage.com/wp-content/uploads/2026/09/DSCR-Matrix-ACCMortgage-2026.09.01.pdf) |
| Credit adjustment | None | Built into the band table |

Lender DSCR uses gross rent and is not the same as the NOI-based DSCR in the gates. The DSCR loan must pass both: the lender's test to get the loan, and the gates to be a deal.

### Credit score input

The tool is meant for individual investors and for agents pitching deals to clients, so credit is an optional input next to the zip: `--credit-band 760+` (choices `760+`, `720-759`, `680-719`, `660-679`). It asks for a band, not an exact score, because DSCR rate sheets price by band and a band is less sensitive to store. The floor is 660, the lowest score Carlos found a DSCR lender ([Capital Fund 1](https://capitalfund1.com/)) willing to accept.

- **Band given (individual investor):** the DSCR loan is underwritten at that band only.
- **Band left blank (agent or unknown buyer):** each deal shows DSCR-loan cash flow and cash-on-cash for all four bands in a small table, and lists the bands it works for. A deal qualifies on the DSCR loan if it passes at **660-679**, the lowest band, so it works for any buyer a DSCR lender would accept.
- Credit only changes the DSCR rate in the MVP; conventional pricing by credit is not modeled.

### In the email

The top shows the rates used with their source and date. Each deal shows cash flow, cash-on-cash and DSCR under both loans, which loans pass, and is scored on the better passing one.

## RentCast data

Four RentCast endpoints cover the whole MVP, and the binding limit is API calls, not data. RentCast bills one request per successful call no matter how many records it returns ([billing](https://developers.rentcast.io/reference/billing-and-pricing)), so the design pulls listings in bulk and spends per-property calls only on likely deals.

| Need | Endpoint | Calls per zip | Key parameters |
| --- | --- | --- | --- |
| Active listings | [Sale Listings](https://developers.rentcast.io/reference/sale-listings) `GET /v1/listings/sale` | 2 (more if over 500 results) | `zipCode`, `status=Active`, `propertyType=Single Family\|Condo\|Townhouse`, `daysOld`, `limit=500`, `offset` |
| Zip rent baseline for prefiltering | [Market Statistics](https://developers.rentcast.io/reference/market-statistics) `GET /v1/markets` | 1 | `zipCode`, `dataType=All`; uses `rentalData.dataByBedrooms[].medianRent` |
| Rent estimate and rental comps | [Rent Estimate](https://developers.rentcast.io/reference/rent-estimate-long-term) `GET /v1/avm/rent/long-term` | 1 per candidate | `address`, `propertyType`, `bedrooms`, `bathrooms`, `squareFootage`, `compCount=15`, `maxRadius`, `daysOld` |
| Market value and sale comps | [Value Estimate](https://developers.rentcast.io/reference/value-estimate) `GET /v1/avm/value` | 1 per candidate | Same as above |

Property tax records (`/v1/properties`) would cost a third call per candidate, so the MVP uses the 1.2% tax default and leaves real tax lookups as a later switch.

### Search windows

RentCast's `daysOld` filter takes ranges such as `1:180` and open ends such as `365:*` ([search queries](https://developers.rentcast.io/reference/search-queries)). Rather than one call per window, the tool makes two calls (`daysOld=1:180` and `daysOld=365:*`) and sorts listings into windows in code. Windows are processed newest first and do not overlap:

1. Listed in the last 24 hours (`daysOld` 1)
2. 2 to 30 days
3. 31 to 60 days
4. 61 to 90 days
5. 91 to 180 days
6. Stale: 365 days or more

Listings 181 to 364 days old fall outside the spec's windows and are skipped.

### Price-drop flag

Each listing carries a `history` object keyed by date, with the `price` of each sale-listing event ([listing schema](https://developers.rentcast.io/reference/property-listings-schema)). A listing is flagged when its current price is below the highest price recorded for the same listing period (same `listedDate`). The email shows each drop as date, old price, new price and percent. A relist at a lower price after a removal is flagged too, labeled "relisted lower".

### Prefilter before spending calls

Within each window, the quick screens (Rental scoring, check 1) run on zip median rent before any per-listing call. Only the top 15 candidates per run (tune: set by the call budget) get the two AVM calls. The prefilter only decides what to look at; nothing it computes appears in the email.

### Call budget

A full run costs about 3 + 2 × 15 = **33 calls per zip**.

| Plan | Price per month | Included calls | Zips per month at 33 calls |
| --- | --- | --- | --- |
| Developer | $0 | 50 | 1 |
| Foundation | $74 | 1,000 | about 30 |
| Growth | $199 | 5,000 | about 150 |

Prices from [RentCast API pricing](https://www.rentcast.io/api#api-pricing). The client caches every response to disk so development and test runs replay saved data instead of spending calls, and it stops with a clear message when a per-run cap (default 40) is reached.

**Free plan (current):** 50 calls a month covers the 4 fixture calls in build step 3 plus one live run of about 33, with about 13 to spare. The client also counts calls per calendar month in the cache folder and refuses to go past 50 (configurable) unless run with `--allow-overage`, since each extra call costs $0.20. The `--min-price`, `--max-price` and `--min-beds` inputs shrink the candidate list and so save calls.

### SQLite cache (saves calls on repeat runs)

The 30 per-candidate calls are RentCast's rent and value estimates, not the calculators; all math is local Python and free. Every RentCast and FRED response is stored in a SQLite database (`.cache/deal_finder.sqlite`, gitignored), and the client checks it before calling the API.

| Table | Key | Reused when | Otherwise |
| --- | --- | --- | --- |
| `listings` | RentCast listing ID | Never reused for the search itself: the 2 listing calls always run, so prices and new listings are current. Stored so history and price drops can be compared across runs | — |
| `rent_estimates` | Listing ID + beds, baths, sq ft, property type | Fetched within the last 30 days (tune) | Call `/avm/rent/long-term` |
| `value_estimates` | Listing ID + beds, baths, sq ft, property type | Fetched within the last 30 days and the list price has not changed (tune) | Call `/avm/value` |
| `property_records` | Listing ID | Fetched within the last 90 days (tune) | Call `/properties` (multi-family and Rent Hacker only) |
| `market_stats` | Zip | Fetched within the last 30 days (tune) | Call `/markets` |
| `rates` | FRED series + date | Same day | Call FRED |
| `api_calls` | Timestamp, endpoint | — | Counts calls per run and per month for the caps |

Each row stores the raw JSON response and its fetch time. The audit spreadsheet shows, for every number, whether it came from a fresh call or the cache and on what date, so cached data stays traceable to a real API response. A first run on a zip costs about 33 calls; a repeat run within 30 days costs 2 listing calls plus 2 calls per new or re-priced listing. `--no-cache` forces fresh calls.

### Listing link

RentCast listings have no listing URL field; the only URLs are agent, office and builder websites. The email shows the RentCast listing ID and MLS number, plus a search link built from the address (for example a Zillow address search). The link is labeled as a search link, not a source.

*Docs checked on 2026-12-07.*

## CrewAI design

The MVP is a CrewAI **Flow** that runs plain Python steps for data and math, with a three-agent crew for judgment and writing. Agents never compute or type a number; they read structured results and can only reject a deal or add a note. This keeps runs cheap and repeatable, and makes the no-fabrication rule checkable in code. Built against CrewAI 1.15.x (the current docs line); pin the version in the project.

Run flow: Fetch listings -> Bucket and flag -> Evaluate window -> (10 deals or windows done? no: next window, loop back to Evaluate window; yes: continue) -> Deal Reviewer (agent) -> Rent Hacker (agent, flagged listings only) -> Report Writer (agent) -> Verify numbers -> Send email. Agents are the three named steps; everything else is plain Python.

The loop spends API calls one window at a time and stops as soon as 10 deals qualify. A third agent, the Rent Hacker, runs between the Deal Reviewer and the Report Writer, only on flagged listings (see Rent Hacker agent).

### Flow steps

1. **Validate input** (code): one 5-digit zip and one or more valid emails, duplicates removed.
2. **Fetch listings** (code): two Sale Listings calls plus one Market Statistics call; save raw JSON to the run folder.
3. **Bucket and flag** (code): assign windows, flag price drops, drop property types out of scope.
4. **Evaluate window by window** (code): for each window, newest first, prefilter, then for each candidate call Rent Estimate and Value Estimate, run the near-market reject, underwrite, apply the gates and score. **Stop** as soon as 10 deals qualify, the candidate cap is hit, or the windows run out.
5. **Deal review** (agent): the Deal Reviewer reads each qualified deal with its comps and may reject it with a reason (for example, comps are all newer construction, or the rent comps are a different property type). It cannot add deals or change numbers.
6. **Write the email** (agent): the Report Writer turns the final deal list into an email, from structured data only.
7. **Verify** (code): every listing ID in the email must exist in this run's RentCast data, and every dollar and percent figure must match the computed values. Any mismatch fails the run instead of sending.
8. **Send** (code): send the email and save the run record.

### Agents

| Agent | Role | Tools | Can it change numbers? |
| --- | --- | --- | --- |
| Deal Reviewer | Skeptical acquisitions analyst: checks comps, flags risks a formula misses, explains discounts over 30%, flags listings for the Rent Hacker | `get_deal_record`, `get_comps` (read-only, from the run's saved data) | No. Reject with reason, or add a risk note |
| Rent Hacker | Runs only on flagged listings; proposes a suite split or house hack | `price_suite_split(listing_id)`, `price_house_hack(listing_id)` (Python, may spend RentCast calls within the cap) | No. Picks a strategy; Python computes every number |
| Report Writer | Writes the results email in plain language | `get_final_deals` (read-only) | No. Numbers are inserted by the template, not written by the model |

All three agents use one Claude model through CrewAI's LLM setting (default `anthropic/claude-sonnet-5-5`, configurable). A later "Acquisitions Lead" manager agent and a flip analyst can be added without changing the code steps.

### Integrity rules, enforced in code

- Every deal object carries the RentCast listing `id`, the raw listing JSON and the AVM responses it was scored from; no deal exists without them.
- Thresholds are read from config at start and recorded in the run file; there is no code path that relaxes them to fill the quota.
- Agents only receive read-only tools; the deal list after review can only shrink.
- If an API call fails, that listing is skipped and named in the run log, never estimated.
- Zero deals is a normal outcome and still sends an email.
- Each run saves `runs/<zip>-<timestamp>/` with inputs, raw API responses, computed deals and the sent email, so any number can be traced back.

## Results email

One HTML email per run, with a plain-text copy, sent to every recipient in one message (all addresses visible on the To line; BCC is a config switch). Deals are sorted by score. The model writes only the short summary paragraph and each deal's one-line note; a template fills in every number.

**Subject:** `Rental deals for 78704: 3 found (Dec 7, 2026)` or `Rental deals for 78704: none found (Dec 7, 2026)`

**Top of email:** zip, run date, how many listings were checked per window, how many were rejected as near market, how many failed the gates, and the assumptions used (down payment, rate, expense percentages).

**Each deal:**

| Field | Source |
| --- | --- |
| Address, beds, baths, square feet | Listing |
| List price and days on market | Listing |
| Search window | Computed from `daysOld` |
| Price drop history (date, old price, new price, percent) | Listing `history` |
| Estimated value and discount | Value Estimate |
| Estimated rent and rent range | Rent Estimate |
| Monthly cash flow, cash-on-cash, cap rate, DSCR, rent-to-price | Computed |
| Score (0 to 100) | Computed |
| Reviewer note and risks | Deal Reviewer agent |
| RentCast listing ID, MLS number, address search link | Listing |

The audit spreadsheet is attached (see Audit spreadsheet). Each deal also shows its stressed cash flow, big-repair payback months, year-one principal paydown, year built and expense breakdown, then its "before you offer" checklist (Rental scoring, check 8). The top of the email adds the zip's median days on market and rent trend.

**No deals:** the email says plainly that no listing in the zip met the criteria, then gives the same funnel counts so the reader can see why (for example, "41 listings checked, 33 priced within 5% of market value, 8 failed cash flow").

**Sending:** Gmail SMTP (smtp.gmail.com, port 587, STARTTLS) with a Google app password, which needs 2-step verification on the Google account. Credentials go in .env as GMAIL\_ADDRESS and GMAIL\_APP\_PASSWORD.

## Audit spreadsheet

Every email carries an Excel workbook, `audit-<zip>-<date>.xlsx`, with one row for every listing the run fetched, including ones dropped by the free prefilter. It exists so a person can check each decision, mark where the tool or an agent got it wrong, and use those notes to tune `assumptions.yaml` and the agent prompts. Python writes it from the run's saved data (`report/audit_xlsx.py`, using `openpyxl`); no agent writes a number in it.

### Sheet 1: Listings (one row per listing)

Header row frozen, filters on, sorted by outcome then score. Column groups:

| Group | Columns |
| --- | --- |
| Identity | RentCast ID, MLS number, address, property type, beds, baths, sq ft, year built, units, address search link |
| Listing | List price, days on market, search window, price drop (yes or no), drop amount, drop %, relisted lower |
| Outcome | Outcome (qualified, hack opportunity, rejected, skipped), stage reached (prefilter, near-market, rent check, gates, stress test, Deal Reviewer, Rent Hacker), reject rule code (for example `GATE_COC`), reject reason in words with value and threshold (for example "cash-on-cash 4.1% is under 8%"), RentCast calls spent |
| Quick screens | Zip median rent used, rough rent-to-price, GRM vs zip median, 50%-rule cash flow, prefilter rank |
| Value | Value estimate, range low, range high, sale comps count, discount to value % |
| Rent | Rent estimate, range low, range high, comps within 0.5 mile, median of top 5 comps, underwriting rent, rent confidence pass |
| Expenses (monthly) | Tax, tax source rate, insurance, vacancy % and region, management, leasing fee, maintenance, CapEx, HOA, total |
| Conventional loan | Rate, P&I, cash flow, cash-on-cash, cap rate, DSCR, stressed cash flow, repair payback months, passes all gates |
| DSCR loan | Credit band used, rate, points, P&I, lender DSCR, cash flow, cash-on-cash, DSCR, stressed cash flow, repair payback months, passes all gates; when the band is blank, cash flow at each of the four bands |
| Score | Total score, points per factor |
| Deal Reviewer | Decision (keep, reject, flag for hacker), reason, risk notes |
| Rent Hacker | Triggered (yes or no), trigger, strategy, hacked rent and its parts, uplift %, decision, reason |
| Human review (blank) | Human verdict (dropdown: agree, wrong reject, wrong pass, data problem), human notes, suggested fix (rule, prompt or data) |

### Other sheets

- **Run summary:** inputs, run time, model used, funnel counts per stage, calls spent per endpoint, calls left this month.
- **Rates and assumptions:** every rate and setting used in the run, with its kind (sourced, criterion or tune), source link and date.
- **Comps:** one row per comp per evaluated listing (listing ID, comp address, distance, beds, baths, sq ft, rent or price, days old, correlation, kept or dropped and why), so a person can check the comp judgment.

The Verify step also checks that the workbook's IDs and numbers match the run data before the email is sent. The same workbook is saved in the run folder.

## Suggested project layout

A single Python package, run from the command line as `deal-finder --zip 78704 --emails you@example.com,partner@example.com`. The math and data code is separate from the CrewAI code, so flips can be added as a second analysis module and a second reviewer later.

```
rental-deal-finder/
  pyproject.toml            # crewai pinned, httpx, pydantic, jinja2, openpyxl
  .env.example              # API keys and Gmail settings
  config/
    assumptions.yaml        # expenses, gates, score weights, caps, rate spreads, overrides
  src/deal_finder/
    main.py                 # CLI entry point and inputs
    flow.py                 # CrewAI Flow: the run steps
    sources/
      base.py               # ListingSource interface (IDX later)
      rentcast_listings.py  # RentCast implementation
    rentcast/
      client.py             # API calls, call caps
      cache.py              # SQLite cache with freshness rules
      models.py             # pydantic models for listings, AVMs, property records
    rates/
      fred.py               # OBMMIC30YF, MORTGAGE30US, DGS5
      dscr_snapshot.py      # hacky DSCR page cross-check
    analysis/
      windows.py            # bucket listings by daysOld
      price_drops.py        # read listing history
      screens.py            # 1% rule, GRM, 50% rule prefilter
      rent.py               # underwriting rent and confidence
      finance.py            # pure math functions
      loans.py              # conventional and DSCR scenarios, credit bands
      underwriting.py       # underwrite, stress test
      scoring.py            # near-market reject, gates, 0-100 score
      hacks.py              # suite split and house hack pricing
    crew/
      agents.yaml           # Deal Reviewer, Rent Hacker, Report Writer
      tasks.yaml
      crew.py
      tools.py              # tools that take only a listing ID
    report/
      templates/email.html.j2
      audit_xlsx.py         # audit workbook, one row per listing
      verify.py             # IDs and numbers in email and workbook match the data
      send.py               # Gmail SMTP
  runs/                     # one folder per run: inputs, raw API data, rates, deals, email
  tests/
    fixtures/               # saved RentCast and FRED responses
    test_finance.py         # includes the $300k worked example
    test_loans.py
    test_scoring.py
    test_price_drops.py
    test_hacks.py
```

Two reference files also go in `data/`: `county_tax_rates.csv` (from the ACS county file, keyed by county FIPS) and `state_insurance.csv` (Insurify state averages, Dec 1, 2026). Each file keeps its source URL and date in a header row, and the email prints that date.

`assumptions.yaml` holds every sourced value, criterion and tuning setting in this doc, with its source and date, so tuning is a config change.

## Rent Hacker agent

The Rent Hacker is a third agent that runs only on flagged listings and asks one question: does this property earn more if it is rented in a non-standard way? Example: a 4-bed, 2.5-bath home with a legal in-law suite, where the suite rents for $2,000 and the main house for $3,000 to $4,000, so the split beats renting the house whole. Its deals go in a separate "Hack opportunities" section of the email, never mixed with the standard deals.

### What triggers it

RentCast sale listings have no description, photos or amenities ([listing schema](https://developers.rentcast.io/reference/property-listings-schema)), so phrases like "in-law suite" or "water views" are invisible in the MVP. Triggers are therefore split by data source.

| Trigger | Data | Available |
| --- | --- | --- |
| 4+ bedrooms and 3+ bathrooms (suite or roommate layout) | Listing `bedrooms`, `bathrooms` | MVP |
| More than one unit on a single-family record | Property record `features.unitCount` | MVP (1 extra call) |
| Water or other view | Property record `features.viewType` | MVP (same call) |
| Zoning that may allow a second unit | Property record `zoning` (county code) | MVP, flagged for manual check |
| "In-law suite", "separate entrance", "second kitchen", "basement apartment", "ADU", "guest house", "turnkey Airbnb", "STR permit" in the remarks | Listing description | Later, with the IDX feed: the Deal Reviewer scans remarks and hands flagged listings to the Rent Hacker |
| Proven short-term rental income | Booking history or STR data provider | Later (needs a paid source such as an STR analytics API) |

### What it computes (Python, from RentCast data)

| Strategy | How the rent is sourced | MVP |
| --- | --- | --- |
| Suite split | Main home: Rent Estimate with bedrooms reduced by the suite's rooms. Suite: Rent Estimate as a 1-bed `Apartment` at the same address. Total = both | Yes, 2 extra calls |
| House hack | Owner lives in one part and rents the other; financed at the owner-occupant rate (FRED index without the investor add-on) with the down payment input | Yes, no extra calls |
| Rent by the room | No API for room rents; needs a source before it is modeled | Later |
| Short-term or mid-term rental | Needs nightly rate and occupancy data | Later |

Hack deals skip the near-market reject (decided Dec 7, 2026): their edge is the layout, so paying market price or more is acceptable. They must still pass every cash-flow gate and the stress test using the hacked rent. In the score, the discount factor's 15 points are replaced by the rent uplift (hacked rent ÷ whole-house rent − 1), scored from 20% → 80% (criterion). Every rent figure still comes from a RentCast estimate with comps, and the layout assumption (for example, "suite rents separately as a 1-bed") is printed beside it.

### Rules

- Runs at most on 2 listings per run (tune: call budget), costing about 3 calls each, to fit the free plan.
- Looks at candidates that already got AVM calls, including ones that failed as a standard rental, because a house that fails whole may work split.
- Hack deals do not count toward the 10 standard deals.
- Each one carries a legality checklist that must be cleared before an offer: county zoning for a second unit or rentals by room, HOA rental and occupancy rules, permits for the suite (separate entrance, egress, kitchen), short-term rental permits, and lender rules on owner occupancy.
- The agent can propose a strategy and explain it; it cannot invent a rent, a layout or a permit. A listing it cannot support with data is dropped, not guessed.

## Agent roster and growth path

The full roster is six roles. In the MVP, three of them are plain Python steps rather than agents, because their work is fetching and arithmetic. Each can become an agent that calls the same Python tools once there is judgment to add. Math never moves into an LLM: agents orchestrate, judge and write, and every number comes from code and RentCast data.

| Role | MVP (rentals) | Later |
| --- | --- | --- |
| Listing Scout | Python steps 2 and 3: fetch, bucket into windows, flag price drops | Agent that picks zips, filters and window order |
| Comps Analyst | Python: Rent Estimate and Value Estimate calls, comp quality checks | Agent that judges comp fit and can drop bad comps |
| Rental Underwriter | Python: underwriting, gates and score | Agent that explains the numbers and picks financing scenarios |
| Flip Underwriter | Not built | Agent plus Python tools for ARV, repairs and profit (below) |
| Deal Reviewer | **Agent.** Quality gate: checks each deal against the criteria and comps before anything is emailed; can only reject (with a reason) or add a risk note | Same role, covers flips too |
| Report Writer | **Agent.** Writes the email from structured data | Same role |

**Quick screens.** The 1% rule, gross rent multiplier and 50% rule are the free first filter (Rental scoring, check 1). The verdict comes from verified rent, cash-on-cash, DSCR and the stress test. Each rule can be swapped in `assumptions.yaml`.

**Flips (not in MVP).** Starting rule: the 70% rule, max offer = 70% × ARV − repairs. ARV comes from the RentCast Value Estimate and its sale comps; repairs need a per-square-foot estimate by condition (to be defined). A listing qualifies as a flip when list price ≤ max offer. Flips get their own quota of 10 per zip and their own section of the email.

**IDX feed (later).** Carlos may get an IDX feed from an agent. Listing fetches go through one `ListingSource` interface (`fetch_active(zip, filters)` returning the same pydantic listing model), with RentCast as the first implementation. An IDX source can then replace RentCast listings, which also gives real listing URLs and saves RentCast calls for the rent and value estimates.

**City search (later).** RentCast Sale Listings also accepts `city` and `state`. A city run widens the candidate pool but does not cut cost: each 500-listing page is a billed call, and the zip-based prefilter needs one Market Statistics call per zip (cache them for 30 days). Worth adding on a paid plan or with the IDX feed.

## Build instructions for Claude Code

This section is the handoff: a coding agent should be able to build the MVP from this doc alone. Where an open question below is unanswered, use the default in this doc and keep it in `assumptions.yaml`.

### Math lives in Python functions

Every calculation is a pure Python function: typed inputs, no network or file access, no LLM, same output every time. Agents never do arithmetic. The CrewAI tools that touch math take only a RentCast listing ID, load that listing's saved API data, and call these functions, so an agent cannot feed in a number of its own.

| Module | Function | Returns |
| --- | --- | --- |
| `analysis/finance.py` | `mortgage_payment(principal, annual_rate, years=30)` | Monthly payment: P × r ÷ (1 − (1 + r)^−n), r = rate ÷ 12, n = years × 12 |
| `analysis/finance.py` | `operating_expenses(rent, price, year_built, hoa, assumptions, vacancy=None)` | Monthly breakdown by line from the expense table, plus total |
| `analysis/finance.py` | `noi(rent, opex)` | 12 × (rent − opex) |
| `analysis/finance.py` | `cap_rate(noi, price)`, `dscr(noi, debt_service)` | Ratios |
| `analysis/finance.py` | `cash_invested(price, assumptions, rehab=0)`, `cash_on_cash(cash_flow, invested)` | Dollars, ratio |
| `analysis/finance.py` | `grm(price, rent)`, `rent_to_price(rent, price)`, `discount_to_value(price, value)` | Ratios |
| `analysis/finance.py` | `principal_paydown_year1(principal, annual_rate, years=30)` | Dollars |
| `analysis/screens.py` | `quick_screens(price, beds, zip_stats, assumptions)` | Pass or fail, plus 50%-rule cash flow for ranking |
| `analysis/rent.py` | `underwriting_rent(rent_estimate, assumptions)` | Rent used, comps kept, confidence pass or fail with reason |
| `analysis/underwriting.py` | `underwrite(listing, rent_estimate, value_estimate, assumptions)` | All metrics above in one record |
| `analysis/underwriting.py` | `stress_test(listing, metrics, assumptions)` | Stressed monthly cash flow, repair payback months |
| `analysis/scoring.py` | `apply_gates(metrics, assumptions)` | List of failed gates with values and thresholds (empty means pass) |
| `analysis/scoring.py` | `score(metrics, listing, assumptions)` | 0 to 100 plus points per factor |

Rate functions follow the same rule: `rates/fred.py` fetches and caches FRED series, `rates/dscr_snapshot.py` does the hacky page fetch, and `analysis/loans.py` holds `conventional_rate(index, assumptions)`, `dscr_rate(treasury_5y, credit_band, assumptions)`, `lender_dscr(rent, price, loan, assumptions)` and `loan_scenarios(...)`, which runs `underwrite` once per loan.

Every result keeps its inputs, so the email and the run file can show how each number was reached.

**Required test (worked example):** price $300,000, rent $2,400 a month, operating expenses fixed at $13,750 a year, 25% down at 7% for 30 years. Expected: NOI $15,050, cap rate 5.0%, mortgage $1,497 a month ($17,963 a year), cash flow about −$2,913 a year, DSCR 0.84, and `apply_gates` fails cap rate, cash flow, cash-on-cash and DSCR. A retail-priced home that looks fine at first glance loses money, and the gates must catch it.

### .env.example

The project needs three API keys and one Gmail login. Copy this file to `.env`, fill it in, and never commit `.env`.

```
# RentCast: listings, rent and value estimates, market stats
# Dashboard: https://app.rentcast.io (API section). Free plan = 50 calls/month
RENTCAST_API_KEY=

# FRED (St. Louis Fed): mortgage rates, 5-year Treasury, rental vacancy
# Free key: https://fred.stlouisfed.org/docs/api/api_key.html
FRED_API_KEY=

# Anthropic: the three CrewAI agents
# Key: https://console.anthropic.com
ANTHROPIC_API_KEY=
LLM_MODEL=anthropic/claude-sonnet-5-5

# Gmail SMTP for sending results
# App password needs 2-Step Verification: https://myaccount.google.com/apppasswords
GMAIL_ADDRESS=
GMAIL_APP_PASSWORD=
```

No key is needed for the DSCR cross-check page, the county tax file or the state insurance file. Call caps, rates overrides and all scoring settings live in `assumptions.yaml`, not `.env`.

### Build order

1. Scaffold the layout above with `uv`, pin `crewai` to the current 1.15.x release, and add `.env.example` with `RENTCAST_API_KEY`, `FRED_API_KEY`, `ANTHROPIC_API_KEY`, `GMAIL_ADDRESS` and `GMAIL_APP_PASSWORD`. Put `.env`, `.cache/` and `runs/` in `.gitignore`. Never commit keys.
2. Write `rentcast/client.py` with the `X-Api-Key` header, base URL `https://api.rentcast.io/v1`, the SQLite cache (see SQLite cache), per-run and per-month call counters with hard caps, and retries only on 429 and 5xx. Write `rates/fred.py` the same way.
3. Spend 4 real RentCast calls on one zip to record fixtures: Sale Listings, Market Statistics, Rent Estimate and Value Estimate. Confirm against the live responses: the default `limit` (docs say both 5 and 50, so always pass `limit=500`), the shape of `history`, and whether `daysOld` on sale listings counts from `listedDate`. Update this doc if anything differs. Record FRED fixtures too (free).
4. Write the analysis, rate and loan modules with unit tests from the fixtures, with no network access, including the required worked-example test.
5. Write the Flow with the agents stubbed, and make it produce a correct run folder and email from fixtures.
6. Add the Deal Reviewer and Report Writer, then `verify.py`, then Gmail sending.
7. Add the Rent Hacker and its two pricing tools.
8. Do one live run on a zip Carlos picks, and check the email against the run folder by hand.

### Done when

- `deal-finder --zip <zip> --emails <address,address>` sends one email to every recipient with 0 to 10 deals and never spends past the call cap.
- Every deal in the email traces to a RentCast listing ID and saved API responses in its run folder.
- Changing a threshold in `assumptions.yaml` changes results without code changes.
- A run with zero qualifying listings sends the "none found" email.
- Tests pass with no network access.
- Each deal shows results under both loans, with rates, sources and dates at the top of the email.
- A run without `--credit-band` shows DSCR results for all four bands and qualifies at 660-679.
- Hack opportunities appear in their own section, with the layout assumption and legality checklist.
- Every email has the audit workbook attached, with a row and a stated reason for every listing fetched.

## Decisions

Carlos answered the open questions on Dec 7, 2026.

| Question | Decision |
| --- | --- |
| RentCast plan | Free Developer plan (50 calls a month). This is a proof of concept; an IDX feed from an agent may replace RentCast listings later |
| Near-market cutoff | 5% below the value estimate, based on research (Rental scoring, check 2) |
| Listings 181 to 364 days old | Skipped |
| Interest rate | Always the live rate from FRED; no fixed default |
| Down payment and loan term | 25% and 30 years by default, both optional inputs |
| Minimum cash flow | $200 a month by default, an optional input |
| Optional inputs | Price range, minimum bedrooms, down payment, loan term, minimum cash flow, credit band, property types |
| Email | Gmail with an app password |
| Where it runs | Carlos's computer |
| Real DSCR quote | None; use the computed DSCR rate from public data |
| Property types | Single-family, condo and townhouse by default; 2 to 4 unit multi-family through the optional `--property-types` input |

## Sources

- [RentCast Sale Listings](https://developers.rentcast.io/reference/sale-listings)
- [RentCast listing schema](https://developers.rentcast.io/reference/property-listings-schema)
- [RentCast Rent Estimate](https://developers.rentcast.io/reference/rent-estimate-long-term)
- [RentCast Value Estimate](https://developers.rentcast.io/reference/value-estimate)
- [RentCast Market Statistics](https://developers.rentcast.io/reference/market-statistics)
- [RentCast search query syntax](https://developers.rentcast.io/reference/search-queries)
- [RentCast billing](https://developers.rentcast.io/reference/billing-and-pricing) and [API pricing](https://www.rentcast.io/api#api-pricing)
- [FRED rental vacancy rate, South region](https://fred.stlouisfed.org/series/RRVRSOQ156N) and [US](https://fred.stlouisfed.org/series/RRVRUSQ156N)
- [ACS 2020-2024 county property tax dataset](https://data.mendeley.com/datasets/4y2xvg8w5z/1)
- [Insurify state homeowners insurance averages](https://insurify.com/homeowners-insurance/knowledge/average-cost-of-homeowners-insurance/) and [Hippo on landlord insurance](https://www.hippo.com/learn-center/landlord-insurance-cost)
- [iPropertyManagement fees](https://ipropertymanagement.com/research/property-management-fees)
- [LodeStar closing costs via NMP](https://nationalmortgageprofessional.com/news/closing-costs-stay-near-1-nationally-state-level-taxes-drive-variability)
- [Angi lifespans and costs](https://angi.com/articles/average-lifespan-home-features-and-costs-renovate-them.htm) and [This Old House HVAC costs](https://www.thisoldhouse.com/heating-cooling/hvac-replacement-cost-calculator)
- [Bankrate investment property rates](https://www.bankrate.com/mortgages/investment-property-rates)
- [DSCR Capital Partners rate grid](https://dscrcapitalpartners.com/dscr-loan-rates/), [CrowdfundedWealth DSCR rates](https://www.crowdfundedwealth.com/articles/dscr-loan-rates-2026) and [ACC Mortgage DSCR matrix](https://accmortgage.com/wp-content/uploads/2026/09/DSCR-Matrix-ACCMortgage-2026.09.01.pdf)
- [Zillow Zestimate accuracy](https://www.zillow.com/zestimate)
