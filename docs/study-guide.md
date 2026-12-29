> **SYNTHETIC DEMONSTRATION DATA: invented, deterministic values for trying the app. Not market observations, not issuer data, not a forecast.** This guide was generated from the demo database (`fixed-income-lab demo`), so every market, fund and credit figure in it is invented; the formulas and methods are real. Run `fixed-income-lab study` against your own database for figures computed from real data.

# Bond study guide — concepts reproduced with the valuation engine

_Generated 2026-12-29T02:09:08+00:00 by `fixed-income-lab study` from the local research database. Every number below is computed by `fixed_income_lab.valuation.bonds`; regenerate to refresh it._

> **Every bond in this guide is hypothetical.** Treasury par yield benchmarks are used only as reference market yields for imaginary bonds. They are not observed securities, quotes or offers, and the scenarios are illustrations, not forecasts. Nothing here is a recommendation to buy or sell.

Reference yields used (latest stored observations, preferred source):

- 3M Treasury par yield 2.36% (US Treasury (official) series TSY_3M, observed 2026-12-24)
- 2Y Treasury par yield 2.74% (US Treasury (official) series TSY_2Y, observed 2026-12-24)
- 10Y Treasury par yield 3.24% (US Treasury (official) series TSY_10Y, observed 2026-12-24)
- 30Y Treasury par yield 3.29% (US Treasury (official) series TSY_30Y, observed 2026-12-24)
- 10Y real par yield 0.97% (US Treasury (official) series TSY_REAL_10Y, observed 2026-12-24)

Conventions: semiannual coupons; yields compounded semiannually (bond-equivalent); prices per $1,000 face; valued on a coupon date (no accrued interest) unless stated. See the module docstring of `valuation/bonds.py` for the full list of supported conventions.

**Learning path.** Each stage builds on the previous one; every number is reproducible with the code named.

| Stage | Sections | Concepts | Code to read | Try it |
|---|---|---|---|---|
| 1. Bond mathematics | 1–8 | price/yield, coupon vs current yield vs YTM, duration, DV01, convexity, real yields, reinvestment | `valuation/bonds.py` | `web` → Valuation |
| 2. Bills, ladders and cash | 9–16 | discount securities, ladders, maturity matching, liquidity, tax timing | `research/ladders.py`, `research/conventions.py`, `research/taxes.py` | `ladder --examples --apy 4` |
| 3. Bond funds | 17–27 | NAV vs price, SEC vs distribution yield, total return, constant duration, rate vs spread risk, municipal tax | `research/fund_performance.py`, `research/fund_tax.py` | `funds compare` |
| 4. Corporate credit | 28–43 | spreads and OAS, default and recovery, expected loss, credit cycles | `research/credit.py`, `research/credit_premium.py`, `research/credit_scenarios.py` | `credit premium` |

## 1. Price and yield move in opposite directions

A bond's price is the present value of its fixed cash flows. Take a hypothetical 10-year bond with a 3.24% coupon (equal to the 10Y par yield of 3.24%). At that yield it prices at par, $1,000.00. The cash flows are fixed, so a higher discount rate means a lower price:

| Market yield | Clean price | Change |
|---:|---:|---:|
| 2.24% | $1,089.15 | +$89.15 |
| 3.24% | $1,000.00 | $0.00 |
| 4.24% | $919.18 | −$80.82 |

```python
from decimal import Decimal as D
from fixed_income_lab.valuation import bonds
b = bonds.Bond(D('1000'), D('3.24'), D('10'), 2)
bonds.clean_price(b, D('4.24'))   # 919.1818
```

The changes are not symmetric: the price rises more for a 100 bp fall than it drops for a 100 bp rise. That asymmetry is convexity (section 6).

## 2. Coupon rate, current yield and yield to maturity

Hypothetical 10-year bond with a 4.00% coupon, valued at the 10Y reference yield of 3.24%:

| Measure | Value | What it is |
|---|---:|---|
| Coupon rate | 4.000% | Contractual: $40.00 a year on $1,000.00 face, fixed at issue |
| Clean price | $1,064.48 | Present value at the market yield |
| Current yield | 3.758% | Annual coupon ÷ price = $40.00 ÷ $1,064.48; ignores the pull to par |
| Yield to maturity | 3.240% | The single discount rate that equates all cash flows to the price (assumes held to maturity, coupons reinvested at the same rate) |

Round trip: solving for the yield from $1,064.48 with `bonds.yield_from_clean_price` gives 3.2400000000%. For a discount bond, coupon < current yield < YTM; for a premium bond the order reverses.

## 3. Premium, par and discount bonds

Three hypothetical 10-year bonds, all valued at the 3.24% reference yield:

| Coupon | Clean price | Status | Current yield |
|---:|---:|---|---:|
| 3.00% | $979.64 | discount | 3.062% |
| 3.24% | $1,000.00 | par | 3.240% |
| 6.00% | $1,234.15 | premium | 4.862% |

Pull to par: if the yield stays unchanged, a premium or discount bond's price converges to face as maturity approaches. The same 6% bond at the same yield:

| Years remaining | 10 | 5 | 2 | 0.5 |
|---|---:|---:|---:|---:|
| Clean price | $1,234.15 | $1,126.46 | $1,053.03 | $1,013.58 |

## 4. Duration

Macaulay duration is the present-value-weighted average time to the cash flows, in years. Modified duration = Macaulay ÷ (1 + y/2), and approximates the percentage price change for a 1% (100 bp) yield change. Hypothetical par bonds at each reference yield, plus a zero-coupon bond:

| Hypothetical bond | Yield | Macaulay (yrs) | Modified | Approx. % change for +100 bp |
|---|---:|---:|---:|---:|
| 2-year, 2.74% coupon | 2.74% | 1.960 | 1.933 | −1.93% |
| 10-year, 3.24% coupon | 3.24% | 8.621 | 8.484 | −8.48% |
| 30-year, 3.29% coupon | 3.29% | 19.288 | 18.976 | −18.98% |
| 10-year zero coupon | 3.24% | 10.000 | 9.841 | −9.84% |

A zero-coupon bond's Macaulay duration equals its maturity: all value arrives at the end. Coupons pull the weighted average earlier, so coupon bonds have shorter durations than their maturities.

## 5. DV01 (dollar value of a basis point)

DV01 is the price change for a 1 bp yield move, by full repricing at ±1 bp. For the hypothetical 10-year par bond at 3.24%: DV01 = $0.8484 per $1,000.00 face (analytic approximation modified duration × price × 0.0001 = $0.8484).

| Face amount | DV01 | Approx. change for +25 bp |
|---:|---:|---:|
| $1,000.00 | $0.85 | −$21.21 |
| $10,000.00 | $8.48 | −$212.09 |
| $100,000.00 | $84.84 | −$2,120.91 |

DV01 scales linearly with face amount, so a position's rate sensitivity can be summed in dollars.

## 6. Convexity

Duration is a straight-line approximation of a curved price/yield relationship. Convexity (83.20 years² for the 10-year par bond) measures the curvature. Full repricing versus the approximations, for instantaneous parallel shifts (hypothetical, not forecasts):

| Shift | Full repricing | Duration only | Duration + convexity |
|---:|---:|---:|---:|
| -200 bp | +$187.55 | +$169.67 | +$186.31 |
| -100 bp | +$89.15 | +$84.84 | +$89.00 |
| -50 bp | +$43.48 | +$42.42 | +$43.46 |
| +0 bp | $0.00 | $0.00 | $0.00 |
| +50 bp | −$41.40 | −$42.42 | −$41.38 |
| +100 bp | −$80.82 | −$84.84 | −$80.68 |
| +200 bp | −$154.14 | −$169.67 | −$153.03 |

Duration alone understates gains when yields fall and overstates losses when they rise. The error grows with the size of the move; adding the convexity term closes most of it.

## 7. Nominal and real yields

Nominal Treasuries pay fixed dollars. TIPS pay a real yield on inflation-adjusted principal. With the 10Y nominal par yield at 3.24% and the 10Y real par yield at 0.97%:

- Breakeven inflation proxy (simple difference) = 3.24% − 0.97% = **2.27%**.
- Fisher form on a semiannual basis: ((1 + 3.24%/2) ÷ (1 + 0.97%/2) − 1) × 2 = 2.259%.
- It is a proxy: it includes inflation risk and liquidity premiums, and it is not a forecast of inflation.

A hypothetical 10-year real bond with a 0.97% coupon priced at its real yield has a modified duration of 9.508 versus 8.484 for the nominal par bond. Lower yields mean longer duration. The engine prices real cash flows only; it does not model CPI indexation.

## 8. Reinvestment risk

Yield to maturity assumes every coupon is reinvested at the YTM. Buy the hypothetical 10-year par bond at $1,000.00 and hold to maturity. The contractual cash flows ($324.00 in coupons plus $1,000.00 principal) are fixed. The realized return depends on the reinvestment rate:

| Coupons reinvested at | Value at maturity | Realized annual return |
|---:|---:|---:|
| 1.24% | $1,343.81 | 2.977% |
| 3.24% | $1,379.06 | 3.240% |
| 5.24% | $1,418.86 | 3.529% |

Reinvestment risk and price risk offset each other. Falling rates lift a bond's price but lower the income from reinvested coupons; rising rates do the reverse. A zero-coupon bond held to maturity has no reinvestment risk. Cash and bill rollovers carry the most: every maturity is reinvested at whatever rate prevails then. The 3M reference yield today is 2.36%.

## 9. Treasury bills are discount securities

A bill pays no coupon. You pay less than face value and receive face value at maturity; the difference is the interest. Benchmark yields are quoted on a bond-equivalent (investment rate) basis. Treasury's auction results also quote the bank discount rate, which uses face value and a 360-day year. Modeled prices from the latest benchmarks (hypothetical bills, not auction results; cash APY reference: 3.60% from Demo Brokerage Cash Sweep (demo) [published_source]):

| Benchmark | Modeled bill | Days | Yield (BEY) | Price per 100 | Cost of $10,000 face | Interest | Bank discount rate | Effective annual |
|---|---|---:|---:|---:|---:|---:|---:|---:|
| 1M (TSY_1M, 2026-12-24) | 4-week bill | 28 | 2.31% | 99.8231 | $9,982.31 | $17.69 | 2.274% | 2.335% |
| 2M (TSY_2M, 2026-12-24) | 8-week bill | 56 | 2.34% | 99.6423 | $9,964.23 | $35.77 | 2.300% | 2.363% |
| 3M (TSY_3M, 2026-12-24) | 13-week bill | 91 | 2.36% | 99.4151 | $9,941.51 | $58.49 | 2.314% | 2.381% |
| 4M (TSY_4M, 2026-12-24) | 17-week bill | 119 | 2.38% | 99.2300 | $9,923.00 | $77.00 | 2.329% | 2.399% |
| 6M (TSY_6M, 2026-12-24) | 26-week bill | 182 | 2.43% | 98.8028 | $9,880.28 | $119.72 | 2.368% | 2.445% |
| 12M (TSY_1Y, 2026-12-24) | 52-week bill | 364 | 2.55% | 97.5047 | $9,750.47 | $249.53 | 2.468% | 2.566% |

The bank discount rate is always below the investment rate because it divides by face value, not price, and uses 360 days. The effective annual yield assumes repeated rollover at the same yield, which is never guaranteed. Formula: price = 100 / (1 + y × days/365) up to 182 days (with a half-year compounding step beyond), see `research/ladders.py`.

## 10. Treasury ladders

A ladder splits capital across maturities so that money comes due at regular intervals. A hypothetical $10,000.00 split equally across the six bill terms, bought on 2026-12-28:

| Bill | Cost | Modeled maturity | Modeled proceeds |
|---|---:|---|---:|
| 4-week bill at 2.31% | $1,666.66 | 2027-01-25 | $1,669.61 |
| 8-week bill at 2.34% | $1,666.66 | 2027-02-22 | $1,672.64 |
| 13-week bill at 2.36% | $1,666.66 | 2027-03-29 | $1,676.47 |
| 17-week bill at 2.38% | $1,666.66 | 2027-04-26 | $1,679.59 |
| 26-week bill at 2.43% | $1,666.66 | 2027-06-28 | $1,686.85 |
| 52-week bill at 2.55% | $1,666.70 | 2027-12-27 | $1,709.35 |

Weighted average maturity: 140 days. Rolling each rung into the same term produces 29 reinvestments in 12 months. Capital available without selling early, assuming rolling stops at a rung's last maturity before the date. These amounts are gross (pre-tax) and include the interest earned by rolled bills, so they exceed the sum of the first-maturity proceeds above (for example, by the second date the 4-week rung has matured three times):

| Date | 2027-01-28 | 2027-03-28 | 2027-06-28 | 2027-12-28 |
|---|---:|---:|---:|---:|
| Accessible | $1,669.61 | $3,348.18 | $8,421.91 | $10,236.99 |

## 11. Reinvestment risk in bill strategies

Short bills lock a yield only until they mature. Every roll is a new purchase at whatever yield then prevails. Hypothetical parallel shifts applied to every purchase after the initial allocation (after-tax income over 12 months; illustrations, not forecasts):

| Shift | Cash savings only | Single maturity: 3M bills | Equal-weight ladder (1M, 2M, 3M, 4M, 6M, 12M) |
|---:|---:|---:|---:|
| -200 bp | $113.60 | $65.40 | $88.64 |
| -100 bp | $184.60 | $123.03 | $135.96 |
| +0 bp | $255.60 | $180.96 | $183.53 |
| +100 bp | $326.60 | $239.17 | $231.36 |
| +200 bp | $397.60 | $297.67 | $279.44 |

Income earned at rates not fixed on day one: cash 100%, 3M rolling 75%, ladder 61%. Longer rungs fix more of the year's income in advance and leave less to future rates, in both directions. The cash APY is assumed to move with Treasury yields here.

## 12. Maturity matching

Match maturities to the dates money is needed, not only to the highest yield. Hypothetical requirement: $5,000 on 2027-05-28:

| Strategy | Accessible by the date | Shortfall | Still invested | Early sale needed? |
|---|---:|---:|---:|---|
| Cash savings only | $10,147.39 | $0.00 | $0.00 | no |
| Single maturity: 3M bills | $10,058.84 | $0.00 | $38.98 | no |
| Equal-weight ladder (1M, 2M, 3M, 4M, 6M, 12M) | $6,716.19 | $0.00 | $3,383.02 | no |
| Custom ladder | $5,051.56 | $0.00 | $5,061.20 | no |

A single 12-month bill bought today would leave nothing accessible before it matures. In the ladder, $1,669.61 is available after one month. Withdrawals are not simulated, and each requirement here is checked on its own.

## 13. Liquidity risk: holding to maturity versus selling early

A hypothetical 26-week bill bought at 2.43% costs 98.8028 per 100. Held to maturity it pays 100, whatever happens to rates. If it must be sold after 30 days:

| Case | Price per 100 after 30 days | Versus a sale at unchanged yield |
|---|---:|---:|
| Yields unchanged, sold with 152 days left | 98.9982 | — |
| Yields +100 bp, sold with 152 days left | 98.5917 | -0.4065 |
| Yields −100 bp, sold with 152 days left | 99.4080 | 0.4098 |

Short bills have small price sensitivity, but a sale also costs the bid/ask spread and is subject to market conditions. TreasuryDirect holdings cannot be sold directly; they must first be transferred to a brokerage. The ladder engine does not model early sales and flags any requirement that depends on one.

## 14. Cash versus short-duration debt

Bank interest is taxed at every level (29.000%); Treasury interest is exempt from state and local tax (24.000% under the illustrative_unconfirmed profile). Over 12 months on $10,000.00:

| | Pre-tax | After-tax income | After-tax annualized | Access |
|---|---:|---:|---:|---|
| Cash at 3.60% APY | $360.00 | $255.60 | 2.556% | same day to a few days |
| 13-week bills rolled at 2.36% | $238.10 | $180.96 | 1.810% | at each maturity, or by sale at market price |

Cash APY needed to match the 13-week bill after tax: 2.549% (= bill effective yield 2.381% × (1 − 24.000%) ÷ (1 − 29.000%)). Cash wins on access and simplicity; bills win on tax treatment at these rates. Bank rates are variable.

## 15. Tax timing and compounding conventions

Three ways to treat interest for the same strategy (Cash $2,500 + equal-weight ladder):

| Convention | Gross income | Estimated tax | After-tax income |
|---|---:|---:|---:|
| Gross compounding, tax estimated at the horizon | $271.12 | $69.57 | $201.55 |
| Reinvest after-tax proceeds (estimated tax set aside at each maturity) | $270.38 | $69.37 | $201.01 |
| Interest not reinvested (paid out, held at 0%) | $268.37 | $68.84 | $199.53 |

Gross compounding earns interest on money that will later go to taxes; setting the tax aside at each maturity gives up that compounding; withdrawing interest gives up all compounding. Your actual tax is paid through withholding and estimated payments on their own schedule, not at each bill maturity.

## 16. The opportunity cost of preserving capital

Keeping $2,500.00 immediately available (cash + ladder) instead of a fully invested ladder changes modeled after-tax income by +$18.02 over 12 months, while raising day-one access from $0.00 to $2,500.00. Cash-only versus the ladder: +$72.07. These are the prices of liquidity under these assumptions, not a verdict. The value of immediate access depends on what the money is for. Comparing against risk assets is outside this toolkit's scope.

# Part 3 — Fixed-income funds

Observed figures below are issuer disclosures stored in the research database (as of 2026-12-28 or the date shown). **Observed** and **hypothetical** examples are labelled separately. Funds are examples of concepts, not suggestions; nothing here is ranked or recommended.

## 17. Bond ETFs versus individual bonds

_Skipped: TLT yield, duration or history not observed. Record the values with `fixed-income-lab funds observe` or import them from CSV._


## 18. Money market funds versus bank deposits

No money market yield is observed: VMFXX, VUSXX, SPAXX, SWVXX have no accessible automated source, so record published 7-day yields with `fixed-income-lab funds observe`.

**Hypothetical conversion:** a 7-day SEC yield of 4.00% is annualized simple interest over the past week, net of fund expenses. Compounding it weekly (the 7-day base period, 365/7 times a year) gives 4.079% (annualized_estimate: (1 + 4.00%×7/365)^(365/7) − 1 = 4.0795%). A bank APY is already compounded. Treat the two as comparable only after this conversion, and remember that both are variable.

Structural differences: bank deposits are FDIC-insured up to the limits; money funds are not insured and can, rarely, fall below $1.00. Government money funds hold Treasuries, agencies and repo, while prime funds also hold corporate paper. A 7-day yield looks backward and changes daily. Fund dividends are taxed as ordinary income, and the state-exempt share depends on the fund's annual disclosure (rule: never assume it).

## 19. NAV versus market price

_Skipped: no NAV and market-price observations. Record the values with `fixed-income-lab funds observe` or import them from CSV._


## 20. SEC yield versus distribution yield

| Fund | 30-day SEC yield | TTM distribution yield | Distribution yield | Average YTM (gross) | As of |
|---|---:|---:|---:|---:|---|
| SGOV | 2.27% | — | — | — | 2026-12-24 |
| BIL | 2.15% | — | — | — | 2026-12-24 |
| TFLO | 2.26% | — | — | — | 2026-12-24 |
| SHY | 2.59% | — | — | — | 2026-12-24 |
| IEF | 3.02% | — | — | — | 2026-12-24 |
| TLT | 3.14% | — | — | — | 2026-12-24 |
| TIP | 0.79% | — | — | — | 2026-12-24 |
| AGG | 3.44% | — | — | — | 2026-12-24 |
| LQD | 4.10% | — | — | — | 2026-12-24 |
| HYG | 6.10% | — | — | — | 2026-12-24 |
| JNK | 6.39% | — | — | — | 2026-12-24 |
| NYF | 2.55% | — | — | — | 2026-12-24 |

**Observed.** The 30-day SEC yield is a standardized estimate of the net investment income the portfolio is earning now (after expenses), annualized. The trailing-12-month distribution yield shows what was actually paid over the past year, divided by today's price, and lags rate changes. Average YTM describes the holdings before fund expenses. None of the three is an expected total return. For TIP the SEC yield includes inflation accruals, so it is not comparable with nominal funds.

## 21. Expense ratios

| Fund | Expense ratio | Annual cost on a hypothetical $10,000 | As of |
|---|---:|---:|---|
| SGOV | 0.09% | $9.00 | 2026-12-24 |
| BIL | 0.1356% | $13.56 | 2026-12-24 |
| TFLO | 0.15% | $15.00 | 2026-12-24 |
| SHY | 0.15% | $15.00 | 2026-12-24 |
| IEF | 0.15% | $15.00 | 2026-12-24 |
| TLT | 0.15% | $15.00 | 2026-12-24 |
| TIP | 0.18% | $18.00 | 2026-12-24 |
| AGG | 0.03% | $3.00 | 2026-12-24 |
| LQD | 0.14% | $14.00 | 2026-12-24 |
| HYG | 0.49% | $49.00 | 2026-12-24 |
| JNK | 0.40% | $40.00 | 2026-12-24 |
| NYF | 0.09% | $9.00 | 2026-12-24 |

**Observed rates, hypothetical dollar amounts.** Expenses are deducted from fund assets every day and are already reflected in the SEC yield, the NAV and the issuer total-return series. Subtracting the expense ratio from those figures again would double-count it. Where gross and net ratios differ, the net ratio includes a fee waiver that can end.

## 22. Total return versus income

| Fund | TTM distribution yield | 1-year total return | 3-year total return (annualized) | Series |
|---|---:|---:|---:|---|
| SGOV | — | 2.70% | 2.53% | total return (observed), to 2026-12-24 |
| SHY | — | 3.98% | 3.23% | total return (observed), to 2026-12-24 |
| IEF | — | 8.10% | 4.87% | total return (observed), to 2026-12-24 |
| TLT | — | 14.24% | 6.57% | total return (observed), to 2026-12-24 |
| LQD | — | 10.36% | 6.36% | total return (observed), to 2026-12-24 |
| HYG | — | 9.05% | 7.41% | total return (observed), to 2026-12-24 |

**Observed.** Total return = price change + distributions (reinvested). Income alone overstates what a holder earned when prices fell, and understates it when they rose. The gap between the distribution yield and the total return column is the price change.

## 23. Constant-duration funds versus a bond that ages

_Skipped: IEF duration or YTM not observed. Record the values with `fixed-income-lab funds observe` or import them from CSV._


## 24. Credit quality

| Fund | Below investment grade or not rated | Largest rating bucket | OAS (issuer) | 30-day SEC yield | As of |
|---|---:|---|---:|---:|---|
| AGG | 0.00% | AAA Rated (72.0%) | — | 3.44% | 2026-12-24 |
| LQD | 0.00% | BBB Rated (51.0%) | — | 4.10% | 2026-12-24 |
| HYG | 99.00% | BB Rated (52.0%) | — | 6.10% | 2026-12-24 |
| JNK | 100.00% | BB Rated (48.0%) | — | 6.39% | 2026-12-24 |

**Observed.** Lower ratings pay more because investors demand compensation for expected default losses and for spread volatility. A higher SEC yield is not a higher expected return: defaults and downgrades come out of future total return. The OAS column is the issuer's own option-adjusted spread where published. Rating weights are issuer percentages of market value and can sum to slightly more or less than 100% because of cash and derivatives. The lab's own yield differences (daily report) are simple SEC-yield differences, not spreads.

## 25. Interest-rate risk versus credit-spread risk

| Fund | Duration (published) | Spread shock: 2020-01-31 to 2020-03-31 | Rate shock: 2021-12-31 to 2022-10-31 |
|---|---:|---:|---:|
| SHY | 1.85 y | 0.95% | 3.19% |
| IEF | 7.05 y | 1.63% | 5.31% |
| TLT | 15.8 y | 2.47% | 7.81% |
| LQD | 8.2 y | -1.38% | 4.54% |
| HYG | 3.2 y | -2.84% | 4.05% |

**Observed month-end total returns.** In early 2020 Treasury yields fell, so Treasury funds gained, while credit spreads widened, so the high-yield fund lost despite its short duration. In 2022 yields rose sharply, so the funds with the longest duration lost the most. A duration-only scenario (−duration × Δy) captures the second episode but not the first, which is why this lab never presents a duration scenario as the whole risk of a credit fund.

## 26. Municipal bond tax treatment

**Observed:** NYF 2.55% (30-day SEC yield, DEMO, as of 2026-12-24).

Municipal interest is generally exempt from federal income tax, and from state tax only in the issuing state (New York, for NYF) and only for that state's residents. Some interest can be subject to the alternative minimum tax; capital gains are taxable. A taxable-equivalent yield is `muni yield ÷ (1 − tax rate)`, and it depends entirely on the rate assumed.

Under this lab's tax profile (illustrative_unconfirmed) and **without** a configured exempt share, the after-tax yield is shown only as a range: 1.82% (if fully taxable) to 2.57% (if fully exempt). The lab does not pick a point because the exemption depends on the holder's state and the fund's annual disclosure.

## 27. Why a fund can lose money while paying distributions

_Skipped: TLT 2022 distributions or returns not observed. Record the values with `fixed-income-lab funds observe` or import them from CSV._


# Part 4 — Corporate credit

Observed credit figures are FRED series (ICE BofA indices: option-adjusted spreads and effective yields; Moody's seasoned corporate yields), each cited with its date. **Observed** and **hypothetical** examples are labelled separately. All examples are index-level; no issuer is analysed and nothing is recommended.

## 28. Corporate credit

A corporate bond is a loan to a company. Unlike a Treasury, its payments depend on the issuer staying able and willing to pay, so its yield is the Treasury yield for a similar maturity plus a **credit spread**. The bond carries two separate risks: interest-rate risk (Treasury yields move) and credit-spread risk (the compensation investors demand for this issuer's risk moves). Section 41 shows the two moving in opposite directions.

## 29. Capital structure and seniority

When a company fails, its remaining value is shared out by **seniority** (absolute priority): secured lenders first, then senior unsecured, then subordinated creditors, and equity holders last. Real bankruptcies deviate from strict priority through negotiation, but the order sets the expectation.

**Hypothetical:** claims of 40 (secured), 50 (senior unsecured) and 20 (subordinated); equity is last.

| Firm value at default | Secured loans | Senior unsecured bonds | Subordinated bonds | Equity |
|---:|---:|---:|---:|---:|
| 100 | 40 (100%) | 50 (100%) | 10 (50%) | 0 |
| 70 | 40 (100%) | 30 (60%) | 0 (0%) | 0 |
| 30 | 30 (75%) | 0 (0%) | 0 (0%) | 0 |

Each cell is the amount recovered and, in brackets, the recovery rate on that claim.

## 30. Secured versus unsecured debt

Secured debt has a claim on specific collateral (plant, receivables, inventory), so its recovery depends on the collateral's value as well as its rank. Unsecured bonds rely on the company's general assets after secured claims are paid. In the 70-value row above, secured lenders recover 100% and senior unsecured bondholders 60%. Most investment-grade corporate bonds, and so most of what LQD-type indices hold, are senior unsecured. Loans are more often secured, which is one reason their historical recoveries tend to be higher.

## 31. Investment grade versus speculative grade

Ratings agencies rank credit quality from AAA down. BBB- (Baa3) and above is **investment grade**; BB+ (Ba1) and below is **speculative grade**, also called high yield. The boundary matters because many investors may hold only investment-grade bonds (section 42).

_Observed ICE BofA / Moody's values are omitted from this committed copy because their licences forbid redistribution. Run `uv run fixed-income-lab study` locally to include them._

## 32. Credit spreads

A credit spread is the extra yield over a Treasury benchmark. It compensates for expected default losses, uncertainty about those losses, illiquidity, and the tendency of credit to lose value in recessions, when losses hurt most. Spreads are quoted in basis points (1% = 100 bps).

_Observed ICE BofA / Moody's values are omitted from this committed copy because their licences forbid redistribution. Run `uv run fixed-income-lab study` locally to include them._

## 33. Option-adjusted spreads

Many corporate bonds are callable: the issuer can repay early, typically when yields fall. A call option belongs to the issuer, so it lowers the bond's value to the holder and raises its yield. An **option-adjusted spread (OAS)** strips out the value of such options by modelling the bond's cash flows across rate paths, and measures the spread over the whole Treasury spot curve. A **nominal yield spread** simply subtracts one yield from another: Moody's Baa yield minus the 10-year Treasury yield compares 20+-year bonds with a 10-year note, with no option adjustment. The two measures are not interchangeable, and this lab never treats one as the other.

_Observed ICE BofA / Moody's values are omitted from this committed copy because their licences forbid redistribution. Run `uv run fixed-income-lab study` locally to include them._

## 34. Yield spreads versus expected returns

A spread is a promised yield advantage, not an expected return. The promise is kept only if the issuer pays; defaults and downgrades come out of the realised return.

**Hypothetical:** a 400 bps spread, a 4% annual default probability and a 40% recovery. Modeled expected loss = 4% × (1 − 40%) = 240 bps, leaving a residual of 160 bps. That residual is not expected profit: it is what remains to compensate for uncertainty, illiquidity and recession risk, and a recession year with defaults several times the average would wipe it out.

## 35. Default probability

A default probability is the chance that an issuer misses a payment over a period, usually a year. Historical default rates differ greatly by rating and swing with the economy: defaults cluster in recessions and are rare in expansions, so a long-run average can mislead for any single year. A probability can also be backed out of a spread, but only with a model of recovery and risk premiums. This lab does neither: it assigns no default probability to a rating and infers none from a spread. Every probability in the calculator is your assumption.

## 36. Recovery rates and loss given default

The **recovery rate** is the share of face value creditors get back after a default; **loss given default (LGD)** is 1 − recovery. Recoveries depend on seniority, security (sections 29–30), industry and the credit cycle, and tend to be lowest when defaults are highest.

| Recovery | LGD | Loss on a hypothetical $10,000 if default occurs |
|---:|---:|---:|
| 20% | 80% | $8,000 |
| 40% | 60% | $6,000 |
| 60% | 40% | $4,000 |

## 37. Expected credit loss

`expected loss = default probability × (1 − recovery)`; `residual spread = spread − expected loss`; `breakeven default probability = spread ÷ (1 − recovery)`.

**Hypothetical assumptions applied to a hypothetical 400 bps spread:** default probability 2%, recovery 40%. Expected loss 120 bps; residual 280 bps; breakeven default probability 6.67% a year. The breakeven is arithmetic, not an estimate of actual default risk.

| Default probability | Residual at 25% recovery | at 40% | at 60% |
|---:|---:|---:|---:|
| 1% | 325 | 340 | 360 |
| 3% | 175 | 220 | 280 |
| 6% | -50 | 40 | 160 |

## 38. Liquidity premiums

Corporate bonds trade far less than Treasuries: many issues trade rarely, dealers hold limited inventory and bid-ask costs are wider, especially in stress. Investors want paying for that, so part of every spread is a **liquidity premium** rather than default compensation. This is one reason residual spreads (section 37) are usually positive even under pessimistic default assumptions. It is also why bond funds can trade away from their NAV in a panic. The lab has no liquidity data and does not split spreads into components.

## 39. Credit cycles

Credit moves in cycles. Easy lending conditions and tight spreads give way to rising leverage, then defaults and a sharp widening, and finally repair. The lab's research windows (Credit → Historical cycles) are descriptive date ranges, not regime classifications.

_Observed ICE BofA / Moody's values are omitted from this committed copy because their licences forbid redistribution. Run `uv run fixed-income-lab study` locally to include them._

## 40. Spread widening and tightening

When spreads widen, existing bonds fall in price, by roughly spread duration × change in spread. Tightening does the reverse.

**Hypothetical:** a 7-year-duration IG fund with spreads +100 bps: -7.0%. A 3-year-duration HY fund with spreads +300 bps: -9.0%. First-order, price only; published fund duration is used as an approximation of spread duration.

## 41. Credit versus Treasury behaviour

Treasury yields and credit spreads often move in opposite directions in a downturn: investors buy Treasuries (yields fall) and sell credit (spreads widen). A long Treasury fund and a high-yield fund can therefore move in opposite directions over the same weeks. In an inflation shock both can lose together (rates up, spreads up).

**Observed month-end total returns, 2020-01-31 to 2020-03-31 (issuer data):** SHY +0.95%; HYG -2.84%; IEF +1.63%; LQD -1.38%. See section 25 for the 2022 rate shock.

**Hypothetical scenario** (government −100 bps, IG +100 bps, HY +300 bps): Treasury fund (duration 7) +7.0%; IG fund (duration 7) +0.0%; HY fund (duration 3) -6.0%.

## 42. Fallen angels and rising stars

A **fallen angel** is a bond downgraded from investment grade to high yield; a **rising star** goes the other way. Because many holders are allowed only investment-grade bonds, a downgrade across the boundary can force selling regardless of price, and the bond reprices from BBB-type spreads to BB-type spreads. Studies have found that fallen angels often fall most around the downgrade and sometimes recover afterwards. That is a historical tendency, not a rule.

**Hypothetical:** a bond with 6 years of spread duration repricing by 100 bps: about -6.0% in price, before any forced-selling discount.

## 43. An introduction to distressed debt

Debt is usually called **distressed** when it trades at a deep discount or at spreads above roughly 1,000 bps, a level at which the market prices a real chance of default. At such prices, yield and spread figures stop meaning much: the outcome depends on whether the issuer pays and, if not, on recovery.

**Hypothetical:** a bond bought at 40 (per 100 face) with an 8% coupon, over one year:

| Outcome | Holding-period return |
|---|---:|
| repaid at par with one coupon | +170.0% |
| default, recovery 20 | -50.0% |
| default, recovery 40 | +0.0% |
| default, recovery 60 | +50.0% |

Distressed investing depends on legal processes, restructuring negotiations and issuer-specific analysis, all of which this lab excludes. It is presented here only to explain why spread arithmetic breaks down.

---

Regenerate: `uv run fixed-income-lab study` computes this guide from your own database (writes `reports/study/`). The committed `docs/study-guide.md` is computed from the synthetic demo database so it contains no third-party data: `uv run fixed-income-lab demo --end 2026-12-24`, then `FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab study --omit-licensed --out docs/study-guide.md` (`--omit-licensed` also leaves out values labelled as ICE BofA or Moody's).
