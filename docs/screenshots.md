# Screenshot gallery

Every screenshot was taken from the **synthetic demo database** (`fixed-income-lab demo --end 2026-12-24`) with the
generic committed configuration (hypothetical $10,000 capital, hypothetical tax profile). All market, fund, credit and
cash values are invented. Fund tickers and index names appear only as labels for invented series.

To reproduce:

```bash
uv run fixed-income-lab demo --end 2026-12-24
FIL_DB_PATH=data/demo/fixed_income_lab.sqlite uv run fixed-income-lab web
```

## Treasury overview
Curves, spreads, breakeven proxies, source comparison and freshness.
![Overview](images/overview.png)

## Cash Desk
Each product's quoted yield and convention, the normalization to an effective annual yield, the tax rate and the
after-tax yield, with every formula shown.
![Cash Desk](images/cash.png)

## Capital maturity and Treasury bill ladders
Hypothetical strategies compared side by side: cash, single maturity, equal-weight and custom ladders.
![Capital maturity](images/ladders.png)

## Fund research watchlist
Published yields with their conventions, after-tax ranges where a tax disclosure is missing, and data quality.
![Funds](images/funds.png)

## Fund detail
Characteristics with source and verification, observed total return, drawdowns.
![Fund detail](images/fund-detail.png)

## Fund comparison
Aligned periods across funds and modeled constant-maturity Treasury strategies.
![Fund comparison](images/funds-compare.png)

## Credit market
Option-adjusted spreads and effective yields with changes and statistics that state their sample.
![Credit](images/credit.png)

## Credit cycles
Spread, Treasury and fund behaviour over a historical window; series that do not cover the window are withheld.
![Credit cycles](images/credit-cycles.png)

## Credit premium calculator and scenarios
Hypothetical expected loss with user-supplied inputs, and combined rate-and-spread scenarios.
![Credit tools](images/credit-tools.png)

## Bond valuation
Price, yield, duration, DV01, convexity, cash flows and rate scenarios for a hypothetical bond.
![Valuation](images/valuation.png)
