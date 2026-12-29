# Methodology

How Fixed Income Lab ingests data, what each calculation does, and the conventions and limitations behind every
number. The README gives the overview; [architecture.md](architecture.md) explains the design and
[data-sources.md](data-sources.md) the sources and their terms.

Contents: module map · units · derived benchmarks · freshness · Cash Desk and tax model · bond valuation · capital
maturity and Treasury ladders · fund research · credit market research · study guide · daily report · exports · web
application.

**Observed, derived, hypothetical, modeled.** Every number in the app belongs to one of these kinds, and the labels
travel with it:

| Kind | Examples | Label in the app |
|---|---|---|
| Observed data | Treasury par yields, FRED series, issuer-published fund characteristics, manually recorded cash rates | source, series id, observation date, verification status |
| Derived statistics | spreads, breakevens, changes, percentiles, z-scores, drawdowns, volatility | the sample (dates and count) and the inputs |
| Hypothetical instruments | bonds in the valuation engine and study guide, the credit premium inputs | "hypothetical" |
| Modeled strategies | bill ladders, modeled constant-maturity Treasury returns | "modeled", `executable: false` |
| Scenario assumptions | parallel rate shifts, combined rate-and-spread presets | "scenario", "not a forecast" |
| Executable prices | none: no quote in the app is executable | CMT/par yields are labelled "benchmark, not executable" |

**Known sources of bias.** Short samples (ICE BofA history is ~3 years), month-end-only fund series (drawdowns and
volatility understate intra-month moves), survivorship in a hand-picked fund watchlist, issuer-published figures
that are themselves model outputs (SEC yields, effective durations), and constant-yield assumptions in ladder and
bill models.

## Module map

```
sources/treasury.py    official Treasury CSV (bulk history + per-year files), header-mapped by maturity
sources/fred.py        fetch + parse (CSV or API JSON)
market/ingest.py       backfill / incremental refresh (latest stored − 14 days), idempotent upserts
market/series.py       series registry (category, maturity, convention, benchmark id)
market/benchmarks.py   levels, changes, source selection, spreads, breakevens, Treasury-vs-FRED comparison
market/curves.py       single-date nominal/real curves, no interpolation
market/freshness.py    US business-day freshness (weekends, federal + NYSE holidays)
research/conventions.py yield conventions → comparable effective annual yield (exact / estimate / unsupported)
research/taxes.py      marginal-rate after-tax model
research/cash.py       append-only cash observations and balances, product roles, Cash Desk comparison
research/study.py      study guide generated from the valuation engine and latest benchmarks
research/funds.py      fund universe config, field registry, append-only fund observations, data quality
research/fund_performance.py  total/price-return series, trailing returns, volatility, drawdowns, alignment
research/fund_models.py       modeled direct-Treasury strategies from official par yields
research/fund_tax.py   fund tax treatment (estimated / range / not_modeled)
research/fund_research.py     fund desk, comparisons, scenarios, research observations
research/fund_study.py study guide sections 17–27 from stored fund observations
valuation/bonds.py     fixed-rate bullet bond pricing, yield solver, duration, DV01, convexity, scenarios
research/observations.py threshold-based descriptive research observations
reports/daily.py       Markdown + JSON daily report
exports/market_benchmarks.py  market benchmarks export v1 (Pydantic-validated, atomic write)
exports/capital_alternatives.py, exports/fund_research.py, exports/credit_research.py  separate v1 contracts
web/                   FastAPI + Jinja2 + Plotly (served locally, works offline)
storage/db.py          SQLite (data/fixed_income_lab.sqlite)
demo.py                synthetic demonstration database (separate file, marked, never mixed with real data)
```

Configuration lives in `config/settings.toml` (paths, freshness, thresholds, Cash Desk benchmarks, web port,
schedule, `[funds]`, `[credit]`), `config/tax_profile.toml` and `config/funds.toml` (the fund research universe).
Personal values go in the gitignored `config/settings.local.toml` (merged key by key) and
`config/tax_profile.local.toml` (used instead of `tax_profile.toml`).

### Units and arithmetic

All rates and amounts use `Decimal`; floats are refused. Yields are in percent. Yield changes and curve
spreads are in basis points. Breakeven proxies are in percent. Income is in USD (rounded half-up to cents).
Maturities are stored in months.

### Derived benchmarks

- 10Y − 2Y and 10Y − 3M spreads (bps), plus 5Y and 10Y nominal − real **breakeven inflation proxies**.
  These proxies include inflation-risk and liquidity premia and are not inflation forecasts.
- They are computed only on dates where both legs were observed. A missing leg makes the spread fall back to
  the latest aligned date; it is never mixed across dates.
- Changes are measured against the previous observation, the observation five back, and the latest
  observation on or before 30 calendar days earlier (that observation must fall within 7 days of the target).

### Freshness

| Item | Rule |
|---|---|
| Market series | `current` if no more than 2 US business days have fully elapsed after the latest observation (today excluded), otherwise `stale`. `missing` means nothing is stored; `unavailable` means the source does not publish the series. Weekends and holidays are never failures. FRED normally lags Treasury's same-day publication by about one business day. |
| Manual cash rates | `stale` after 14 calendar days. Stale rates are shown but never ranked. |
| Timestamps | Observation date, ingestion timestamp, last successful refresh and report generation time are kept separate everywhere. |

### Cash Desk and tax model

1. **Comparable annual yield** (effective annual basis). APY and effective yields are used as published and
   marked exact. A 7-day SEC yield is compounded weekly and marked as an estimate. A CMT bond-equivalent
   yield is converted assuming a roll at the same yield (6 months and under) or semiannual compounding
   (longer maturities), and marked as an estimate. A T-bill discount yield or a realized return is **not
   converted**: it is shown as not comparable and is not ranked.
2. **Effective tax rate** = federal × federal fraction + state × state fraction + local × local fraction +
   NIIT × NIIT fraction.
3. **After-tax yield** = comparable yield × (1 − effective rate). Also calculated: estimated annual
   after-tax income, the advantage in bps against the primary benchmark (3-month), the benchmark's
   tax-equivalent yield, and each product's break-even yield.

Every row shows its three formulas, for example for a 3-month benchmark at 4.39% under a profile with 35% federal
and 3.8% NIIT (the fixed test profile in `tests/conftest.py`):

```
normalize:  (1 + 4.39%/4)^4 − 1 = 4.4628%                                (annualized estimate)
tax rate:   fed 35.00%×1 + state 6.85%×0 + local 3.876%×0 + NIIT 3.8%×1 = 38.800%
after-tax:  4.4628% × (1 − 38.800%) = 2.7312%
```

**Why not 4.39% × 0.612 = 2.68668%?** The par yield is quoted on a bond-equivalent basis (simple, not
compounded), while a bank APY already includes compounding. To compare like with like, the desk first
converts the bill yield to an effective annual yield, assuming it is rolled four times a year at the same
yield, and then applies tax. That is valid normalization, not an error. The quoted-basis figure (2.6867%) is
shown alongside as a reference, labelled as not like-for-like. A regression test pins both numbers.

**Cash product roles and verification.** Each product has a role: `personal_holding` (your own cash),
`external_comparison` (default) or `acceptance_test`. Each rate observation has a verification status:
`published_source`, `user_confirmed`, `user_reported_unconfirmed` or `acceptance_test`. Unconfirmed,
acceptance-test, stale and non-comparable rates are shown with their calculations but are never ranked.
Balances are recorded manually per product (append-only, `cash_balances`). The hypothetical capital amount
used for what-if income is independent of recorded balances. With no balance recorded, no holding is assumed to
be funded. Each product can also carry your liquidity requirement.

Tax treatment works as follows:

- **Direct Treasury interest:** federal tax and NIIT only; exempt from state and local tax (`verified`,
  31 U.S.C. 3124).
- **Bank deposit interest:** taxable at every level (`verified`).
- **Money market funds:** state and local treatment defaults to **`unknown`**. It is computed as fully
  taxable (a conservative lower bound) and flagged. Fund-level exemption depends on holdings, the
  jurisdiction's rules and annual fund disclosures, so the Treasury exemption is never assumed. Enter a
  `partial` fraction from the fund's disclosure to refine it.
- **Basis labels:** each treatment is labelled `verified`, `user_assumption`, `simplified_estimate` or
  `unknown`.

`config/tax_profile.toml` ships as **`illustrative_unconfirmed`** with round hypothetical rates (24% federal, 5%
state, no local tax, NIIT off). They describe no real taxpayer. Copy the file to `config/tax_profile.local.toml`,
enter your own marginal rates and set `status = "user_confirmed"`.

Limitations: this is a marginal-rate comparison model, not a tax liability calculator. It ignores SALT-cap
interactions, AMT, phase-outs, NIIT threshold mechanics and fund qualification tests. It is not tax advice.

A product is **rankable** only if its rate is current and its yield convention is comparable. A higher
estimated yield does not establish suitability. Money market funds are labelled as not FDIC-insured, and the
app refuses an MMF entry marked FDIC or NCUA insured.

### Bond valuation

`valuation/bonds.py` values **conventional, noncallable, fixed-rate bullet bonds** with regular coupons
(frequency 1, 2, 4 or 12). Inputs are Decimal: face (USD), coupon (% per year), remaining maturity (years) and
either a market yield or a clean price.

- Yields compound at the coupon frequency (semiannual = bond-equivalent).
- A fractional first period is supported with the "street" period-fraction method: with x = maturity × f,
  n = ceil(x) payments remain and the first falls w = x − (n − 1) periods away. Accrued interest is linear in
  the elapsed fraction; clean = dirty − accrued.
- Outputs: cash-flow schedule with discount factors and present values, dirty and clean price, annual coupon
  income, current yield, yield to maturity, Macaulay and modified duration, DV01 by central-difference full
  repricing (±1 bp), and convexity.
- Yield from price: safeguarded Newton-Raphson with bisection fallback, price tolerance 1e-12 × face.
- Scenarios: instantaneous parallel shifts of −200, −100, −50, 0, +50, +100 and +200 bps, fully repriced,
  with duration-only and duration-plus-convexity estimates for comparison. These are what-if shifts, not
  forecasts. They change the mark-to-market price, not the contractual coupons and principal.
- Not supported: settlement and day-count calendars, ex-coupon periods, odd last coupons, callables,
  floaters, inflation indexation and credit risk. Not institutional-grade.

Hypothetical valuations are never exported.

### Capital maturity and Treasury ladders

`research/ladders.py` models what cash and Treasury bills could do for a hypothetical amount of capital over
a research horizon (default 12 months). It is a model built on Treasury par yield benchmarks, not security
pricing: **benchmarks are not executable bill quotes, and modeled maturity dates and proceeds are estimates.**

Conventions:

- **Terms → bills.** 1M → 4-week (28 days), 2M → 8-week (56), 3M → 13-week (91), 4M → 17-week (119),
  6M → 26-week (182), 12M → 52-week (364). Modeled maturity = purchase date + term days, with no Thursday,
  holiday or auction-calendar adjustment.
- **Price from yield.** The benchmark (bond-equivalent basis) is used as the bill's investment rate, and the
  price inverts Treasury's definition: `P = 100 / (1 + y·d/365)` for d ≤ 182, and
  `P = 100 / ((1 + y/2)(1 + y·(d/365 − ½)))` beyond. Face = cost × 100 / P (fractional; real bills come in
  $100 increments). The bank discount rate is shown for teaching. Simplification: Treasury uses a 366-day year when
  the year after issue contains 29 February; the model always uses 365 (about 1 bp of yield on a 52-week bill).
- **Cash.** APY compounded daily, `(1 + APY)^(days/365)`, credited monthly and whenever cash receives proceeds.
  Default APY: the latest APY of a product marked as your own holding (its verification status, such as
  `user_reported_unconfirmed`, is shown everywhere), else any recorded product, else `fallback_cash_apy`.
- **Rolling.** A maturing bill is reinvested on its maturity date in the same term at that date's yield.
  Non-rolling: proceeds move to cash. Bills still open at the horizon are valued by constant-yield accretion
  at their purchase yield (hold-to-maturity basis, not market value), which handles partial reinvestment periods.
- **Strategies.** Cash only; single maturity (default 3M); equal-weight ladder over the selected terms; custom
  amounts (any unallocated remainder stays in cash); and cash plus an equal-weight ladder. Equal splits are
  rounded down to cents, with the remainder in the last rung, so allocations always sum exactly to capital.
- **Scenarios.** −200 … +200 bp parallel shifts applied only to purchases on or after a configurable effective
  date. The initial allocation and every bill already bought keep their contractual proceeds. By default the
  cash APY moves by the same amount (100% pass-through assumption; configurable). Shifted yields are floored at 0.
- **Taxes and compounding.** Treasury interest is taxed at the direct-Treasury rate (federal + NIIT) and cash
  interest at the fully taxable rate. Three conventions are computed side by side:
  `gross_reinvested` (all interest compounds; tax estimated at the horizon), `after_tax_reinvested`
  (estimated tax on each maturity's interest is set aside at 0%; not your actual payment schedule) and
  `interest_distributed` (only principal is reinvested). Income = growth in total value = Treasury interest +
  cash interest; this identity is tested. Annualized = `(1 + income/capital)^(365/days) − 1`.
- **Metrics.** Initial allocation, purchase cost, modeled proceeds, gross/after-tax income and annualized
  return, weighted average maturity, the scheduled cash-flow events, capital accessible by date, the share of
  income earned at rates not fixed at the start (reinvestment exposure), and the mark-to-market change of the
  initial bills for an immediate +100 bp move (zero if held to maturity).
- **Availability and requirements.** Accessible by a date = cash on hand + proceeds of rolled bills, assuming
  rolling stops at their last maturity before the date. These totals are gross (pre-tax unless the
  `after_tax_reinvested` convention is chosen) and include interest earned by every roll, so they exceed the sum of
  the initial bills' first-maturity proceeds: with $6,000 in a 4-week and $6,000 in an 8-week bill, capital
  accessible in mid-March is 6,000 × g₂₈² + 6,000 × g₅₆, not 6,000 × g₂₈ + 6,000 × g₅₆ (regression-tested). Locked = bills that would have to be sold early. For
  each requirement and strategy the app shows accessible capital, scheduled maturities before the date, the
  shortfall, the cumulative need across requirements, capital still invested, and whether meeting it
  **depends on an early sale**. Early-sale prices are not modeled (never assumed at par): that risk is flagged as
  unquantified. Requirements after the horizon are not evaluated.
- **No ranking.** Strategies are compared, not ranked. A higher estimate does not establish suitability, and
  cross-asset allocation is out of scope.

**Capital buckets** (`buckets add`, or the form on the page) hold name, purpose, amount (hypothetical or
actual), earliest withdrawal date, expected requirement date, minimum immediate liquidity, whether early
liquidation is acceptable, and notes. Templates (operating liquidity, emergency reserves, tax reserve, travel, planned
purchase, investment opportunity reserve, home purchase) only fill in the name and purpose. Nothing is reserved automatically, and no bucket is assumed funded. A bucket with an amount
and a date becomes a requirement; minimum liquidity amounts are summed into the liquidity floor.

Defaults live in `[capital_maturity]` in `config/settings.toml`; capital is `[cash_desk] default_capital_usd`.

### Fixed-income fund research

**Universe.** `config/funds.toml` lists each fund's ticker, name, issuer, instrument type (`etf` or
`money_market_fund`), category, tax character, data adapter (`manual`) and optional verified
tax shares. It is a research watchlist, not a portfolio; incomplete data is allowed and shown. This distribution has
no automated fund-issuer source (issuer website terms restrict automated access; see [data-sources.md](data-sources.md)):
fund data are recorded by hand with `funds observe` or the fund page form, or imported from CSV files
(`funds import-prices`, `funds import-distributions`), each with its source and verification status.

**Reference data.** `fund_observations` stores one row per (ticker, field, as-of date, source, value) with the
yield convention, the issuer's published label, the source URL, verification status (`published_source`, `user_reported_unconfirmed`, `user_assumption`) and retrieval time. Tables are append-only (the
triggers reject UPDATE and DELETE). A repeated value is "unchanged"; a different value for the same key is stored
alongside the old one and logged in `fund_conflicts`. Breakdowns, distributions, prices and return indexes have their
own append-only tables. Every field except the identifiers may be missing, and missing is never zero. Duration is
only ever a published figure with its published type (effective, option-adjusted or modified); it is never inferred
from a fund's name or category.

**Yield conventions.** The 30-day SEC yield (ETFs) and 7-day SEC yield (money funds) are the standardized yields.
They are shown as published, with their convention. A 30-day SEC yield is converted to an effective annual yield
only as an `annualized_estimate`: (1 + y/2)² − 1, the SEC formula's semiannual basis. The expense ratio is not
subtracted again because SEC yields are already net. Trailing-12-month distribution yields, published distribution
yields and portfolio YTM (gross of expenses) are displayed but never converted (`unsupported`). None of them is an
expected total return. TIP's SEC yield includes inflation accruals.

**Performance.** Performance comes from stored series: an issuer-published total-return index when one has been
recorded (observed total return), or an imported price series. Imported prices may not be split-adjusted, so a
one-day move over 25% is treated as a discontinuity: analysis starts after the last one, which is reported, and no split factor is assumed.
Without distributions this is **price return only**, labelled as such and never combined with distributions from
another source. A total-return index is built from an unadjusted price series and per-share distributions only when
both exist (`TR_t = TR_{t−1} × (P_t + D_t) / P_{t−1}`, distributions reinvested at the ex-date). Trailing periods
use the last value on or before each date, with month-end-aware month shifts. 3Y and 5Y returns are annualized as
(1 + R)^(1/n) − 1, and custom ranges as (1 + R)^(365.25/days) − 1 (ranges of a year or more only). Volatility is
the sample standard deviation of periodic returns × √12 (monthly) or √252 (daily). Maximum drawdown reports its
peak, trough and recovery dates. No period starts before inception.

**Comparisons.** Series are aligned on their common window, at the coarsest frequency, on shared month-end dates,
and rebased to 10,000; statistics are computed on the aligned series. **Modeled direct-Treasury strategies** turn
official par yields into returns because a yield series is not a total-return index. `model_tbill_3m` accrues
simple actual/365 interest at the latest 3-month par yield. `model_cmt_2y`, `_10y` and `_20y` buy a par bond at
month-end, reprice it a month later at the new yield (valuation engine, dirty price) and roll. They use the Treasury
source only, never FRED fill-ins, are always labelled "modeled", and the page warns when observed, price-only and
modeled series are mixed. Cash and Treasury benchmark rows come from the Cash Desk with their own conventions.

**Rate scenarios.** Estimated price change ≈ −duration × Δy for −200, −100, −50, +50, +100 and +200 bp, using the
fund's published duration and naming its type. This is first order and assumes a parallel shift. Convexity is not
applied (issuer convexity scales are undocumented), and income is excluded. An ETF has no maturity date and no
principal-recovery date. Credit-spread risk is separate and not modeled. Money market funds are not run through
duration scenarios.

**Taxes.** Each fund has a tax character: `treasury_fund`, `government_mmf`, `prime_mmf`, `taxable_bond`,
`municipal` or `equity`.
- Treasury funds and government money funds get a point estimate only when a verified annual US-obligation share is
  configured (BIL: 97.26% for 2025, SPDR tax summary). Otherwise the after-tax yield is a **range**: fully
  state/local exempt to fully taxable.
- Corporate, aggregate and prime funds are estimated as fully taxable (`simplified_estimate`).
- Municipal funds need configured federal and in-state exempt shares, otherwise they also get a range.
- Capital-gain distributions are excluded.

The tax profile stays `illustrative_unconfirmed`.

**Observations** (daily report and Funds page; thresholds in `[funds]`):
- yield changes ≥ 25 bp and duration changes ≥ 0.5 years between observations;
- 3-year drawdowns ≥ 5%;
- Treasury-versus-corporate SEC-yield differences for configured pairs, flagged as **not** option-adjusted spreads;
- stale data, missing yields, missing tax disclosures and source conflicts.

They are descriptive, never ranked by yield, and never buy or sell signals.

### Credit market research

```bash
uv run fixed-income-lab credit backfill    # everything FRED serves (ICE: ~3 years; Moody's: from 1983/1986)
uv run fixed-income-lab credit refresh     # incremental: latest stored − 14 days (also part of `daily`)
uv run fixed-income-lab credit show        # latest, Δ1/5/21/63 obs, percentile, sample, freshness
uv run fixed-income-lab credit cycles [--period gfc]
uv run fixed-income-lab credit premium [--spread 371 --pd 2 --recovery 40 --amount 10000]
```

**Metrics are kept distinct.** Option-adjusted spread (OAS: spread over the Treasury spot curve after removing
embedded options), nominal yield spread (one yield minus another, such as Moody's Baa − 10Y), effective yield (the
index's yield, %), Treasury yield and total-return index are separate metrics and never substituted for one another.
**Units:** FRED publishes OAS and yield spreads in percent; the lab validates each value against plausibility bounds
in the source unit (an OAS of 99 "percent" is rejected as a probable unit error, and the whole batch is refused), then
stores canonical basis points = percent × 100 (exact Decimal) beside the source value. Yields stay in percent;
changes in yields are shown in bps. Ingestion follows the FRED pattern: idempotent upserts, revisions recorded in
`credit_revisions` before a value changes, blank rows stored as missing (never zero), and blank rows before a
series' first value not stored.

**Analytics** (`research/credit.py`), all on observed values only:

- Changes over 1, 5, 21 and 63 **observations** (not calendar days), each with its prior date and value.
- Sample statistics: first and last date, observation count, years, mean, median, minimum and maximum with dates,
  the latest value's percentile (share of the sample at or below it, 0–100), z-score (latest − mean) ÷ sample
  standard deviation, and the 63-observation rolling mean. A sample shorter than `short_sample_years` (10) is
  labelled "short sample, not a full credit cycle".
- As-of statistics use only observations dated on or before the as-of date; the expanding percentile and 252-
  observation rolling z-score series are built incrementally, so a point never sees later data.
- Differentials use only dates on which both series are observed: HY − IG OAS, BBB − AAA OAS, CCC − BB OAS (bps) and
  Moody's Baa − Aaa (percent difference × 100 = bps).

**Credit cycles** (`[[credit.periods]]`): early 2000s, 2007–09, 2011, 2015–16, 2018, 2020, 2022 and the available ICE
window are descriptive date ranges, editable in settings, with a custom window in the web app. For each series the
start, peak, trough and end values with dates, widening (peak − start), compression (peak − end) and net change are
read from stored observations in the window. A series whose history starts after the window starts, or ends before
it ends (7-day tolerance), is **withheld** with the reason. Treasury yield changes use the official par yields.
Fund results use the v0.4 performance series: observed total return (or labelled price return), annualized return,
volatility and maximum drawdown over the window, withheld before inception or data start. Yield changes are never
used as realized returns.

**Credit premium calculator** (`research/credit_premium.py`), all inputs being user assumptions:

    expected loss (bps) = default probability (%) × (100 − recovery (%))   e.g. 2 × 60 = 120 bps
    residual spread     = spread − expected loss                          e.g. 371 − 120 = 251 bps
    breakeven default probability = spread ÷ (1 − recovery)               e.g. 3.71% ÷ 0.60 = 6.18%

plus dollar amounts on a hypothetical principal and a residual-spread grid over default probabilities and recovery
rates. The residual is **not expected profit**: it may compensate for liquidity, default-rate uncertainty,
recession-correlated losses, mark-to-market risk, options and model error. No default probability is assigned to a
rating or inferred from a spread.

**Combined scenarios** (`research/credit_scenarios.py`): estimated price change (%) = −rate duration × Δgovernment
yield − spread duration × Δspread, with changes in decimal form (100 bps = 0.01). IG corporate funds take the IG spread
change and high-yield funds the HY change. No source used publishes spread duration, so the published effective or
option-adjusted duration is used as a **labelled approximation** of spread duration. Treasury funds take no spread
term. Aggregate and municipal funds show the rate effect only, with spread sensitivity "not estimated" and no total.
Money market and equity reference funds are excluded, and a fund without a published duration gets no estimate.
Presets (`[[credit.scenarios]]`): disinflation (−100/0/0), recessionary credit stress (−100/+100/+300), inflationary
tightening (+100/+25/+75), credit recovery (0/−25/−100). Defaults, convexity, curve shape and income are excluded.

**Credit versus Treasury** (`research/credit_compare.py`): IEF vs LQD, SHY vs HYG and SHY vs JNK over their common
period. Each comparison shows yield conventions, issuer OAS, duration, below-investment-grade share, total return,
volatility, drawdown, +100 bps rate and spread sensitivities, and tax treatment. It flags duration mismatches of 0.5
years or more, credit quality differences and price-return-only series. A published SEC-yield difference is labelled
as such and never called an OAS.

**Observations** (thresholds in `[credit]`): IG OAS 21-observation change ≥ 15 bps, HY ≥ 50, BBB − AAA ≥ 10, CCC − BB
≥ 75; percentile ≥ 90 or ≤ 10 within the stated sample; an effective-yield change differing from the 10Y Treasury
change by ≥ 20 bps over 21 observations; credit fund drawdowns ≥ 5%; and missing or stale series (3 business days).
Each carries supporting values, dates, methodology, comparison window, provenance and limitations. They are not buy or
sell signals.

### Study guide

[study-guide.md](study-guide.md) is generated by `fixed-income-lab study`. Every number in it is computed by the
valuation, ladder, fund or credit code from the stored data, so it doubles as a set of worked, reproducible examples.
It opens with a four-stage learning path:

1. **Bond mathematics** (sections 1–8): price and yield, coupon vs current yield vs YTM, premium and discount bonds,
   duration, DV01, convexity, nominal vs real yields, reinvestment risk.
2. **Bills, ladders and cash** (9–16): bills as discount securities, ladders, reinvestment risk, maturity matching,
   liquidity and early sales, cash vs short-duration debt, tax timing, the opportunity cost of liquidity.
3. **Bond funds** (17–27): ETFs vs bonds, money funds vs deposits, NAV vs market price, SEC vs distribution yield,
   expense ratios, total return vs income, constant duration, credit quality, rate vs spread risk, municipal tax, why
   a fund can lose money while paying distributions.
4. **Corporate credit** (28–43): capital structure and seniority, investment vs speculative grade, spreads and OAS,
   spreads vs expected returns, default probability, recovery and LGD, expected loss, liquidity premiums, credit
   cycles, fallen angels and rising stars, an introduction to distressed debt.

Bonds in the guide are hypothetical; Treasury benchmarks serve only as reference yields. **The committed copy is
computed from the synthetic demo database**, so it contains no third-party data and anyone can reproduce it:

```bash
uv run fixed-income-lab demo --end 2026-12-24
FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab study --omit-licensed --out docs/study-guide.md
```

Run plain `uv run fixed-income-lab study` against your own database for a version computed from real data (written to
the gitignored `reports/study/`).

### Daily report

`reports/daily/<as-of-date>.md` and `.json` contain the market summary, both curves against about one month
earlier, spreads and breakevens, the cash comparison, research observations, the hypothetical capital maturity
analysis (strategy comparison, availability by date, scenarios, tax conventions, configured buckets), the fund
research table and observations (v0.4), the credit market table and observations (v0.5; report schema 1.4) and
data quality. Reports are
keyed by the market as-of date, so regenerating replaces that date's files. Research observations use the
configurable thresholds in `settings.toml`: Treasury after-tax advantage ≥ 25 bps, curve spread change over
5 observations ≥ 25 bps, 10Y real yield change over about 1 month ≥ 25 bps. Each observation lists its
supporting observations, methodology, freshness, assumptions and limitations. They are descriptive, not
trading signals.

### Research exports

`exports/market_benchmarks.v1.json` is validated against `schemas/market_benchmarks.v1.schema.json` and
written atomically. See [market-benchmarks-export.md](market-benchmarks-export.md) for the contract.

`exports/capital_alternatives.v1.json` (v0.3) is a separate contract for the modeled capital alternatives,
validated against `schemas/capital_alternatives.v1.schema.json`. Every strategy is marked hypothetical and
never executable or acquisition-eligible. See [docs/capital-alternatives-export.md](capital-alternatives-export.md).

`exports/fund_research.v1.json` (v0.4) is the fund research contract, validated against
`schemas/fund_research.v1.schema.json`: research-only, never acquisition-eligible, unranked. See
[docs/fund-research-export.md](fund-research-export.md).

`exports/credit_research.v1.json` (v0.5) is the credit research contract, validated against
`schemas/credit_research.v1.schema.json`. Observed benchmarks and differentials, with their statistics and changes,
are kept separate from a `hypothetical` block holding the premium example and the scenarios. It is research-only,
`executable: false`, `acquisition_eligible: false`, and carries a licensing notice: a local file, not for
redistribution. See [docs/credit-research-export.md](credit-research-export.md). The three earlier contracts are
unchanged.

### Web application

`uv run fixed-income-lab web` serves the app at http://127.0.0.1:8780 (`[web] port`, or `FIL_WEB_PORT`).

- **Overview:** key benchmarks (with their source), spreads and breakevens with changes and freshness;
  nominal and real curves on actual maturity spacing, compared with about one month earlier or any chosen
  date; history charts; a sources and data-freshness section with Treasury-vs-FRED differences.
- **Cash Desk:** your personal holdings first, then Treasury benchmarks and external comparisons. Each row
  shows the quoted yield and convention, normalized yield, tax rate, after-tax yield, income on hypothetical
  capital and on any recorded balance, and expandable formulas, liquidity and assumptions. Forms record
  rates, balances and product settings. The full rate and balance histories are shown.
- **Capital Maturity:** strategy builder (capital, cash allocation, maturity allocations, horizon, rolling,
  tax and compounding convention, scenario effective date, optional yield and tax-rate what-if overrides),
  strategy comparison, accessible-capital and maturity-timeline charts, availability by date, the maturity
  schedule, reinvestment scenarios, capital requirement matching (typed in or from buckets; "load research
  examples" fills generic hypothetical examples) and bucket management.
- **Funds:** the research universe with category filter and search, standardized yield with convention and date,
  comparable annual yield, after-tax yield or range, duration, expense ratio, below-investment-grade share, 1y/3y
  returns, 3y drawdown and data quality; research observations. Each fund page shows characteristics with source
  and verification, observation history, the performance table, growth and drawdown charts, official returns
  when recorded, rate scenarios, credit breakdown, tax treatment, liquidity, risk factors, recent distributions
  and a manual observation form. The comparison workspace aligns funds and modeled Treasury strategies, then shows
  current characteristics against cash and Treasury alternatives, with after-tax income on hypothetical capital and
  scenario charts.
- **Credit:** OAS, effective yields, Moody's yields and differentials with latest values, changes, percentile,
  z-score, sample and freshness; ICE spread, Moody's long-history and as-of percentile charts; credit-versus-Treasury
  fund pairs; research observations. **Historical cycles** (`/credit/cycles`): research windows or a custom window,
  a spread and Treasury-yield overlay chart, start/peak/trough/end tables and observed fund returns and drawdowns.
  **Tools** (`/credit/tools`): the premium calculator with its sensitivity grid, and the combined scenario workspace
  (presets or custom).
- **Valuation:** the bond calculator, with reference-yield links from the latest official benchmarks, metrics,
  a scenario table and chart, the cash-flow schedule and the supported conventions.
- **Research:** latest and historical reports, sources, methodology and limitations.

