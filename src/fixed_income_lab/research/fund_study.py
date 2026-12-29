"""Study guide sections 17–27: fixed-income funds, reproduced from stored fund observations.

Observed numbers come from issuer disclosures stored in the research database (each is cited with its as-of date).
Hypothetical numbers come from the valuation engine and are labelled as such. A section whose observed inputs are
missing says so and is skipped; nothing is substituted.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from decimal import Decimal

from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import fund_performance as fp
from fixed_income_lab.research import funds as fd
from fixed_income_lab.research.fund_research import FundDesk, FundView
from fixed_income_lab.valuation import bonds

HUNDRED = Decimal(100)
FACE = Decimal(1000)


def _p(v: Decimal | None, places: int = 2, signed: bool = False) -> str:
    if v is None:
        return "—"
    q = v.quantize(Decimal(1).scaleb(-places))
    return f"{'+' if signed and q > 0 else ''}{q:f}%"


def _o(v: FundView, key: str) -> fd.Obs | None:
    return v.obs.get(key)


def _cite(o: fd.Obs) -> str:
    return f"{o.value}{'%' if o.spec.unit == '%' else ''} ({o.label or o.spec.label}, {o.source}, as of {o.as_of})"


def _views(desk: FundDesk, tickers: tuple[str, ...]) -> list[FundView]:
    return [desk.views[t] for t in tickers if t in desk.views]


def _skip(what: str) -> list[str]:
    return [f"_Skipped: {what}. Record the values with `fixed-income-lab funds observe` or import them from CSV._", ""]


def _range(v: FundView, start: date, end: date) -> fp.RangeStats | None:
    return fp.range_stats(v.series, start, end) if v.series is not None else None


def fund_sections(desk: FundDesk, conn: sqlite3.Connection) -> list[str]:  # noqa: C901 - linear document
    L: list[str] = []
    a = L.append
    a("# Part 3 — Fixed-income funds")
    a("")
    a(f"Observed figures below are issuer disclosures stored in the research database (as of {desk.as_of} or the "
      "date shown). **Observed** and **hypothetical** examples are labelled separately. Funds are examples of "
      "concepts, not suggestions; nothing here is ranked or recommended.")
    a("")

    # 17 ---------------------------------------------------------------------------------------------------------
    a("## 17. Bond ETFs versus individual bonds")
    a("")
    tlt = desk.views.get("TLT")
    if tlt and tlt.duration and _o(tlt, "ytm_pct") and tlt.drawdown:
        y = Decimal(_o(tlt, "ytm_pct").value)
        bond = bonds.Bond(FACE, y, Decimal(20), 2)
        base, up = bonds.value(bond, ytm=y), bonds.value(bond, ytm=y + 1)
        dd = tlt.drawdown
        a(f"**Hypothetical:** a 20-year bond with a coupon equal to TLT's published average yield to maturity "
          f"({_cite(_o(tlt, 'ytm_pct'))}) is priced at {base.clean_price:.2f} per $1,000. If its yield rises 100 bp "
          f"its price falls to {up.clean_price:.2f} ({_p((up.clean_price / base.clean_price - 1) * HUNDRED)}). "
          "If it is held to maturity and does not default, it still repays $1,000 on a known date.")
        a("")
        a(f"**Observed:** TLT has an effective duration of {tlt.duration.value} years (as of {tlt.duration.as_of}). "
          f"Its largest decline in the issuer total-return series was {_p(dd.depth_pct)} from {dd.peak_date} to "
          f"{dd.trough_date}; recovered: {dd.recovery_date or 'not yet'} (latest {_p(dd.current_pct)} from the "
          "peak). The fund keeps buying long bonds to hold its maturity band, so it never reaches a maturity date: "
          "there is no date on which the price is pulled back to par. Recovery depends on future yields and income, "
          "not on time alone.")
    else:
        L += _skip("TLT yield, duration or history not observed")
    a("")

    # 18 ---------------------------------------------------------------------------------------------------------
    a("## 18. Money market funds versus bank deposits")
    a("")
    mmfs = [v for v in desk.views.values() if v.fund.is_money_market]
    observed = [v for v in mmfs if v.yield_obs is not None]
    if observed:
        a("**Observed (recorded) money market yields:**")
        a("")
        for v in observed:
            n = v.yield_normalized
            a(f"- {v.ticker}: {_cite(v.yield_obs)} [{v.yield_obs.verification}]"
              + (f" → {_p(n.value, 3)} effective annual ({n.comparability})" if n and n.usable else ""))
    else:
        a(f"No money market yield is observed: {', '.join(v.ticker for v in mmfs) or 'none configured'} have no "
          "accessible automated source, so record published 7-day yields with `fixed-income-lab funds observe`.")
    ex = cv.normalize(Decimal("4.00"), cv.SEC_7DAY)
    a("")
    a(f"**Hypothetical conversion:** a 7-day SEC yield of 4.00% is annualized simple interest over the past week, "
      "net of fund expenses. Compounding it weekly (the 7-day base period, 365/7 times a year) gives "
      f"{_p(ex.value, 3)} ({ex.comparability}: {ex.formula}). A "
      "bank APY is already compounded. Treat the two as comparable only after this conversion, and remember that "
      "both are variable.")
    a("")
    a("Structural differences: bank deposits are FDIC-insured up to the limits; money funds are not insured and can, "
      "rarely, fall below $1.00. Government money funds hold Treasuries, agencies and repo, while prime funds also "
      "hold corporate paper. A 7-day yield looks backward and changes daily. Fund dividends are taxed as ordinary "
      "income, and the state-exempt share depends on the fund's annual disclosure (rule: never assume it).")
    a("")

    # 19 ---------------------------------------------------------------------------------------------------------
    a("## 19. NAV versus market price")
    a("")
    rows = [v for v in desk.views.values() if _o(v, "nav") and (_o(v, "market_price") or _o(v, "premium_discount_pct"))]
    if rows:
        a("| Fund | NAV (as of) | Market close (as of) | Premium / discount | Median bid/ask spread |")
        a("|---|---:|---:|---:|---:|")
        for v in rows:
            nav, px, pd, ba = (_o(v, k) for k in ("nav", "market_price", "premium_discount_pct",
                                                  "median_bid_ask_spread_pct"))
            a(f"| {v.ticker} | {nav.value} ({nav.as_of}) | {f'{px.value} ({px.as_of})' if px else '—'} | "
              f"{f'{_p(Decimal(pd.value), 3, True)} ({pd.as_of})' if pd else '—'} | {f'{ba.value}%' if ba else '—'} |")
        a("")
        a("**Observed.** NAV is the value of the holdings per share, struck once a day; the market price is what "
          "the shares traded at. Authorized participants create and redeem shares, which keeps the two close for "
          "liquid funds. In stressed bond markets an ETF can trade at a visible discount because its quoted price "
          "updates faster than the bond prices in its NAV. Returns in this lab use NAV-based issuer series.")
    else:
        L += _skip("no NAV and market-price observations")
    a("")

    # 20 ---------------------------------------------------------------------------------------------------------
    a("## 20. SEC yield versus distribution yield")
    a("")
    keys = ("sec_yield_30d_pct", "ttm_distribution_yield_pct", "distribution_yield_pct", "ytm_pct")
    rows = [v for v in desk.views.values() if v.fund.is_fixed_income and _o(v, "sec_yield_30d_pct")]
    if rows:
        a("| Fund | 30-day SEC yield | TTM distribution yield | Distribution yield | Average YTM (gross) | As of |")
        a("|---|---:|---:|---:|---:|---|")
        for v in rows:
            vals = [_o(v, k) for k in keys]
            a(f"| {v.ticker} | " + " | ".join(f"{o.value}%" if o else "—" for o in vals) +
              f" | {vals[0].as_of} |")
        a("")
        a("**Observed.** The 30-day SEC yield is a standardized estimate of the net investment income the "
          "portfolio is earning now (after expenses), annualized. The trailing-12-month distribution yield shows what "
          "was actually paid over the past year, divided by today's price, and lags rate changes. Average YTM "
          "describes the holdings before fund expenses. None of the three is an expected total return. For TIP the SEC "
          "yield includes inflation accruals, so it is not comparable with nominal funds.")
    else:
        L += _skip("no SEC yields observed")
    a("")

    # 21 ---------------------------------------------------------------------------------------------------------
    a("## 21. Expense ratios")
    a("")
    rows = [v for v in desk.views.values() if v.expense]
    if rows:
        a("| Fund | Expense ratio | Annual cost on a hypothetical $10,000 | As of |")
        a("|---|---:|---:|---|")
        for v in rows:
            er = Decimal(v.expense.value)
            a(f"| {v.ticker} | {er}% | ${(Decimal(10000) * er / HUNDRED).quantize(Decimal('0.01')):,} | "
              f"{v.expense.as_of} |")
        a("")
        a("**Observed rates, hypothetical dollar amounts.** Expenses are deducted from fund assets every day and are "
          "already reflected in the SEC yield, the NAV and the issuer total-return series. Subtracting the expense "
          "ratio from those figures again would double-count it. Where gross and net ratios differ, the net ratio "
          "includes a fee waiver that can end.")
    else:
        L += _skip("no expense ratios observed")
    a("")

    # 22 ---------------------------------------------------------------------------------------------------------
    a("## 22. Total return versus income")
    a("")
    rows = [v for v in _views(desk, ("SGOV", "SHY", "IEF", "TLT", "LQD", "HYG")) if v.series and v.trailing]
    if rows:
        a("| Fund | TTM distribution yield | 1-year total return | 3-year total return (annualized) | Series |")
        a("|---|---:|---:|---:|---|")
        for v in rows:
            t = {r.key: r for r in v.trailing}
            ttm = _o(v, "ttm_distribution_yield_pct")
            a(f"| {v.ticker} | {f'{ttm.value}%' if ttm else '—'} | {_p(t['1y'].total_pct) if '1y' in t else '—'} | "
              f"{_p(t['3y'].annualized_pct) if '3y' in t else '—'} | {v.series.kind_label}, to {v.series.last} |")
        a("")
        a("**Observed.** Total return = price change + distributions (reinvested). Income alone overstates what a "
          "holder earned when prices fell, and understates it when they rose. The gap between the distribution yield "
          "and the total return column is the price change.")
    else:
        L += _skip("no total-return series observed")
    a("")

    # 23 ---------------------------------------------------------------------------------------------------------
    a("## 23. Constant-duration funds versus a bond that ages")
    a("")
    ief = desk.views.get("IEF")
    if ief and ief.duration and _o(ief, "ytm_pct"):
        y = Decimal(_o(ief, "ytm_pct").value)
        a(f"**Hypothetical:** a 10-year bond with a coupon equal to IEF's average YTM ({y}%), valued at that yield:")
        a("")
        a("| Years held | Years remaining | Modified duration |")
        a("|---:|---:|---:|")
        for held in (0, 3, 5, 7, 9):
            val = bonds.value(bonds.Bond(FACE, y, Decimal(10 - held), 2), ytm=y)
            a(f"| {held} | {10 - held} | {val.modified_duration:.2f} |")
        hist = fd.observation_history(conn, "IEF", ief.duration.field)
        a("")
        a(f"**Observed:** IEF's {ief.duration.spec.label.lower()} is {ief.duration.value} years "
          f"(as of {ief.duration.as_of}; {len(hist)} stored observation{'s' if len(hist) != 1 else ''} so far). "
          "The fund sells bonds that fall out of its 7–10-year band and buys new ones, so its duration stays in a "
          "range instead of falling toward zero. The interest-rate risk does not shrink over time the way a "
          "held bond's does.")
    else:
        L += _skip("IEF duration or YTM not observed")
    a("")

    # 24 ---------------------------------------------------------------------------------------------------------
    a("## 24. Credit quality")
    a("")
    rows = [v for v in _views(desk, ("AGG", "LQD", "HYG", "JNK")) if v.credit]
    if rows:
        a("| Fund | Below investment grade or not rated | Largest rating bucket | OAS (issuer) | 30-day SEC yield | "
          "As of |")
        a("|---|---:|---|---:|---:|---|")
        for v in rows:
            top = max(v.credit, key=lambda r: r[1])
            oas, sec = _o(v, "oas_bps"), _o(v, "sec_yield_30d_pct")
            a(f"| {v.ticker} | {_p(v.below_ig_pct)} | {top[0]} ({top[1]}%) | {f'{oas.value} bp' if oas else '—'} | "
              f"{f'{sec.value}%' if sec else '—'} | {v.credit_as_of} |")
        a("")
        a("**Observed.** Lower ratings pay more because investors demand compensation for expected default losses and "
          "for spread volatility. A higher SEC yield is not a higher expected return: defaults and downgrades come "
          "out of future total return. The OAS column is the issuer's own option-adjusted spread where published. "
          "Rating weights are issuer percentages of market value and can sum to slightly more or less than 100% "
          "because of cash and derivatives. "
          "The lab's own yield differences (daily report) are simple SEC-yield differences, not spreads.")
    else:
        L += _skip("no credit breakdowns observed")
    a("")

    # 25 ---------------------------------------------------------------------------------------------------------
    a("## 25. Interest-rate risk versus credit-spread risk")
    a("")
    rows = [v for v in _views(desk, ("SHY", "IEF", "TLT", "LQD", "HYG")) if v.series]
    windows = (("Spread shock: 2020-01-31 to 2020-03-31", date(2020, 1, 31), date(2020, 3, 31)),
               ("Rate shock: 2021-12-31 to 2022-10-31", date(2021, 12, 31), date(2022, 10, 31)))
    if rows:
        a("| Fund | Duration (published) | " + " | ".join(w[0] for w in windows) + " |")
        a("|---|---:|" + "---:|" * len(windows))
        for v in rows:
            cells = []
            for _, s, e in windows:
                st = _range(v, s, e)
                cells.append(_p(st.total_pct) if st else "—")
            a(f"| {v.ticker} | {f'{v.duration.value} y' if v.duration else '—'} | " + " | ".join(cells) + " |")
        a("")
        a("**Observed month-end total returns.** In early 2020 Treasury yields fell, so Treasury funds gained, while "
          "credit spreads widened, so the high-yield fund lost despite its short duration. In 2022 yields rose "
          "sharply, so the funds with the longest duration lost the most. A duration-only scenario "
          "(−duration × Δy) captures the second episode but not the first, which is why this lab never presents a "
          "duration scenario as the whole risk of a credit fund.")
    else:
        L += _skip("no return series observed")
    a("")

    # 26 ---------------------------------------------------------------------------------------------------------
    a("## 26. Municipal bond tax treatment")
    a("")
    nyf = desk.views.get("NYF")
    if nyf and nyf.yield_obs:
        teq = _o(nyf, "issuer_tax_equivalent_sec_yield_pct")
        a(f"**Observed:** NYF {_cite(nyf.yield_obs)}" + (f"; issuer tax-equivalent SEC yield {_cite(teq)}, computed "
                                                          "with the issuer's own tax assumptions" if teq else "") + ".")
        a("")
        a("Municipal interest is generally exempt from federal income tax, and from state tax only in the issuing "
          "state (New York, for NYF) and only for that state's residents. Some interest can be subject to the "
          "alternative minimum tax; capital gains are taxable. A taxable-equivalent yield is "
          "`muni yield ÷ (1 − tax rate)`, and it depends entirely on the rate assumed.")
        if nyf.after_tax_low is not None:
            a("")
            a(f"Under this lab's tax profile ({desk.profile.status}) and **without** a configured exempt share, the "
              f"after-tax yield is shown only as a range: {_p(nyf.after_tax_low)} (if fully taxable) to "
              f"{_p(nyf.after_tax_high)} (if fully exempt). The lab does not pick a point because the exemption "
              "depends on the holder's state and the fund's annual disclosure.")
    else:
        L += _skip("no municipal fund yield observed")
    a("")

    # 27 ---------------------------------------------------------------------------------------------------------
    a("## 27. Why a fund can lose money while paying distributions")
    a("")
    if tlt and tlt.series:
        yr = date(2022, 1, 1)
        paid = [d for d in fd.distributions(conn, "TLT") if d.ex_date.year == yr.year]
        st = _range(tlt, date(2021, 12, 31), date(2022, 12, 31))
        if paid and st:
            a(f"**Observed:** TLT paid {len(paid)} distributions in 2022, totalling "
              f"${sum((d.total for d in paid), Decimal(0)):.4f} per share (stored distribution history). Over the "
              f"same calendar year its total return, with those distributions reinvested, was {_p(st.total_pct)} "
              "(stored total-return series).")
            a("")
            a("Distributions come from the coupon income of the holdings. The price of the holdings is a separate "
              "component: when yields rise, every bond in a long-duration fund is repriced lower at once, and for "
              "TLT in 2022 that repricing was many times the income. Distributions are a payout of part of the "
              "fund's value, not an addition to it: on the ex-date the NAV falls by the amount paid. A steady "
              "distribution therefore says nothing about whether the holder's capital grew.")
        else:
            L += _skip("TLT 2022 distributions or returns not observed")
    else:
        L += _skip("TLT history not observed")
    a("")
    return L
