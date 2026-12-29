"""Study guide sections 28–43: corporate credit (v0.5).

Observed numbers come from stored FRED credit series (ICE BofA, Moody's) and stored fund disclosures, each cited with
its date. Hypothetical numbers are computed here or by the credit premium and scenario models, from stated
assumptions, and are labelled. With ``omit_licensed`` (used for the committed ``docs/study-guide.md``), ICE BofA and
Moody's observed values are left out because their licences forbid redistribution; the text says so in their place.
Index-level only: no issuer is analysed.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fixed_income_lab.research import credit as cr
from fixed_income_lab.research import credit_premium as cp
from fixed_income_lab.research import credit_scenarios as csn

HUNDRED = Decimal(100)
OMITTED = ("_Observed ICE BofA / Moody's values are omitted from this committed copy because their licences forbid "
           "redistribution. Run `uv run fixed-income-lab study` locally to include them._")


def waterfall(firm_value: Decimal, claims: list[tuple[str, Decimal]]) -> list[tuple[str, Decimal, Decimal]]:
    """Absolute-priority distribution of a value across claims in seniority order: (name, paid, recovery %)."""
    left, out = firm_value, []
    for name, claim in claims:
        paid = min(left, claim)
        left -= paid
        out.append((name, paid, paid / claim * HUNDRED if claim else Decimal(0)))
    return out


def distressed_outcomes(price: Decimal, coupon_pct: Decimal, recoveries: tuple[Decimal, ...]
                        ) -> list[tuple[str, Decimal]]:
    """One-year holding-period return from a purchase price (per 100 face) under hypothetical outcomes."""
    out = [("repaid at par with one coupon", (HUNDRED + coupon_pct - price) / price * HUNDRED)]
    out += [(f"default, recovery {r}", (r - price) / price * HUNDRED) for r in recoveries]
    return out


def _bp(v: Decimal) -> str:
    return f"{v:,.0f} bps"


def _latest(desk: cr.CreditDesk, key: str) -> tuple[date, Decimal] | None:
    s = desk.state(key)
    return s.latest if s else None


def credit_sections(desk: cr.CreditDesk, settings, fund_views: dict | None = None,  # noqa: C901 - linear document
                    omit_licensed: bool = False) -> list[str]:
    L: list[str] = []
    a = L.append
    c = settings.credit
    a("# Part 4 — Corporate credit")
    a("")
    a("Observed credit figures are FRED series (ICE BofA indices: option-adjusted spreads and effective yields; "
      "Moody's seasoned corporate yields), each cited with its date. **Observed** and **hypothetical** examples are "
      "labelled separately. All examples are index-level; no issuer is analysed and nothing is recommended.")
    a("")

    a("## 28. Corporate credit")
    a("")
    a("A corporate bond is a loan to a company. Unlike a Treasury, its payments depend on the issuer staying able "
      "and willing to pay, so its yield is the Treasury yield for a similar maturity plus a **credit spread**. The "
      "bond carries two separate risks: interest-rate risk (Treasury yields move) and credit-spread risk (the "
      "compensation investors demand for this issuer's risk moves). Section 41 shows the two moving in opposite "
      "directions.")
    a("")

    a("## 29. Capital structure and seniority")
    a("")
    claims = [("Secured loans", Decimal(40)), ("Senior unsecured bonds", Decimal(50)),
              ("Subordinated bonds", Decimal(20))]
    a("When a company fails, its remaining value is shared out by **seniority** (absolute priority): secured "
      "lenders first, then senior unsecured, then subordinated creditors, and equity holders last. Real bankruptcies "
      "deviate from strict priority through negotiation, but the order sets the expectation.")
    a("")
    a("**Hypothetical:** claims of 40 (secured), 50 (senior unsecured) and 20 (subordinated); equity is last.")
    a("")
    a("| Firm value at default | " + " | ".join(n for n, _ in claims) + " | Equity |")
    a("|---:|" + "---:|" * (len(claims) + 1))
    for fv in (Decimal(100), Decimal(70), Decimal(30)):
        w = waterfall(fv, claims)
        equity = max(fv - sum(cl for _, cl in claims), Decimal(0))
        a(f"| {fv} | " + " | ".join(f"{p:.0f} ({r:.0f}%)" for _, p, r in w) + f" | {equity:.0f} |")
    a("")
    a("Each cell is the amount recovered and, in brackets, the recovery rate on that claim.")
    a("")

    a("## 30. Secured versus unsecured debt")
    a("")
    a("Secured debt has a claim on specific collateral (plant, receivables, inventory), so its recovery depends on "
      "the collateral's value as well as its rank. Unsecured bonds rely on the company's general assets after "
      "secured claims are paid. In the 70-value row above, secured lenders recover 100% and senior unsecured "
      "bondholders 60%. Most investment-grade corporate bonds, and so most of what LQD-type indices hold, are senior "
      "unsecured. Loans are more often secured, which is one reason their historical recoveries tend to be higher.")
    a("")

    a("## 31. Investment grade versus speculative grade")
    a("")
    a("Ratings agencies rank credit quality from AAA down. BBB- (Baa3) and above is **investment grade**; BB+ "
      "(Ba1) and below is **speculative grade**, also called high yield. The boundary matters because many investors "
      "may hold only investment-grade bonds (section 42).")
    a("")
    rungs = [("BAMLC0A1CAAA", "AAA"), ("BAMLC0A2CAA", "AA"), ("BAMLC0A3CA", "A"), ("BAMLC0A4CBBB", "BBB"),
             ("BAMLH0A1HYBB", "BB"), ("BAMLH0A2HYB", "B"), ("BAMLH0A3HYC", "CCC & lower")]
    if omit_licensed:
        a(OMITTED)
    else:
        rows = [(lab, _latest(desk, k)) for k, lab in rungs]
        have = [(lab, p) for lab, p in rows if p]
        if have:
            a("**Observed (ICE BofA option-adjusted spreads):**")
            a("")
            a("| Rating | OAS | Date |")
            a("|---|---:|---|")
            for lab, p in rows:
                a(f"| {lab} | {_bp(p[1]) if p else 'not stored'} | {p[0] if p else '—'} |")
            a("")
            a("Spreads rise slowly through investment grade and steeply below it. A rating is not a default "
              "probability: the lab does not assign one to any rating.")
        else:
            a("_No rating spreads stored._")
    a("")

    a("## 32. Credit spreads")
    a("")
    a("A credit spread is the extra yield over a Treasury benchmark. It compensates for expected default losses, "
      "uncertainty about those losses, illiquidity, and the tendency of credit to lose value in recessions, when "
      "losses hurt most. Spreads are quoted in basis points (1% = 100 bps).")
    a("")
    if omit_licensed:
        a(OMITTED)
    else:
        ig, hy = _latest(desk, "BAMLC0A0CM"), _latest(desk, "BAMLH0A0HYM2")
        st = desk.state("BAMLH0A0HYM2").stats
        if ig and hy:
            a(f"**Observed:** investment-grade OAS {_bp(ig[1])} and high-yield OAS {_bp(hy[1])} on {hy[0]} "
              f"(ICE BofA via FRED)." + (f" HY's percentile within the stored sample is {st.percentile:.0f} "
                                         f"({st.sample_label})." if st else ""))
        else:
            a("_IG or HY OAS not stored._")
    a("")

    a("## 33. Option-adjusted spreads")
    a("")
    a("Many corporate bonds are callable: the issuer can repay early, typically when yields fall. A call option "
      "belongs to the issuer, so it lowers the bond's value to the holder and raises its yield. An **option-adjusted "
      "spread (OAS)** strips out the value of such options by modelling the bond's cash flows across rate paths, and "
      "measures the spread over the whole Treasury spot curve. A **nominal yield spread** simply subtracts one yield "
      "from another: Moody's Baa yield minus the 10-year Treasury yield compares 20+-year bonds with a 10-year note, "
      "with no option adjustment. The two measures are not interchangeable, and this lab never treats one as the "
      "other.")
    a("")
    if omit_licensed:
        a(OMITTED)
    else:
        bbb, baa = _latest(desk, "BAMLC0A4CBBB"), _latest(desk, "BAA10Y")
        if bbb and baa:
            a(f"**Observed:** ICE BBB OAS {_bp(bbb[1])} ({bbb[0]}) versus Moody's Baa − 10Y nominal spread "
              f"{_bp(baa[1])} ({baa[0]}). Different maturities, methods and index rules produce different numbers "
              "for nominally similar credit quality.")
        else:
            a("_BBB OAS or Baa − 10Y not stored._")
    a("")

    a("## 34. Yield spreads versus expected returns")
    a("")
    p = cp.premium(cp.PremiumInputs(Decimal(400), Decimal(4), Decimal(40), Decimal(10000)))
    a("A spread is a promised yield advantage, not an expected return. The promise is kept only if the issuer "
      "pays; defaults and downgrades come out of the realised return.")
    a("")
    a(f"**Hypothetical:** a 400 bps spread, a 4% annual default probability and a 40% recovery. Modeled expected "
      f"loss = 4% × (1 − 40%) = {p.expected_loss_bps:.0f} bps, leaving a residual of {p.residual_bps:.0f} bps. That "
      "residual is not expected profit: it is what remains to compensate for uncertainty, illiquidity and recession "
      "risk, and a recession year with defaults several times the average would wipe it out.")
    a("")

    a("## 35. Default probability")
    a("")
    a("A default probability is the chance that an issuer misses a payment over a period, usually a year. Historical "
      "default rates differ greatly by rating and swing with the economy: defaults cluster in recessions and are rare "
      "in expansions, so a long-run average can mislead for any single year. A probability can also be backed out of "
      "a spread, but only with a model of recovery and risk premiums. This lab does neither: it assigns no default "
      "probability to a rating and infers none from a spread. Every probability in the calculator is your "
      "assumption.")
    a("")

    a("## 36. Recovery rates and loss given default")
    a("")
    a("The **recovery rate** is the share of face value creditors get back after a default; **loss given default "
      "(LGD)** is 1 − recovery. Recoveries depend on seniority, security (sections 29–30), industry and the credit "
      "cycle, and tend to be lowest when defaults are highest.")
    a("")
    a("| Recovery | LGD | Loss on a hypothetical $10,000 if default occurs |")
    a("|---:|---:|---:|")
    for r in (Decimal(20), Decimal(40), Decimal(60)):
        a(f"| {r}% | {HUNDRED - r}% | ${Decimal(10000) * (HUNDRED - r) / HUNDRED:,.0f} |")
    a("")

    a("## 37. Expected credit loss")
    a("")
    pd, rec = c.premium_default_probability_pct, c.premium_recovery_pct
    hy = _latest(desk, "BAMLH0A0HYM2")
    spread = Decimal(400) if (omit_licensed or hy is None) else hy[1]
    label = ("a hypothetical 400 bps spread" if (omit_licensed or hy is None)
             else f"the observed ICE BofA HY OAS of {_bp(hy[1])} ({hy[0]})")
    r = cp.premium(cp.PremiumInputs(spread, pd, rec, Decimal(10000)))
    a("`expected loss = default probability × (1 − recovery)`; `residual spread = spread − expected loss`; "
      "`breakeven default probability = spread ÷ (1 − recovery)`.")
    a("")
    a(f"**Hypothetical assumptions applied to {label}:** default probability {pd}%, recovery {rec}%. Expected loss "
      f"{r.expected_loss_bps:.0f} bps; residual {r.residual_bps:.0f} bps; breakeven default probability "
      f"{r.breakeven_pd_pct:.2f}% a year. The breakeven is arithmetic, not an estimate of actual default risk.")
    a("")
    grid = cp.sensitivity(r.inputs, (Decimal(1), Decimal(3), Decimal(6)), (Decimal(25), Decimal(40), Decimal(60)))
    a("| Default probability | Residual at 25% recovery | at 40% | at 60% |")
    a("|---:|---:|---:|---:|")
    for pdv, row in grid:
        a(f"| {pdv}% | " + " | ".join(f"{x:.0f}" for x in row) + " |")
    a("")

    a("## 38. Liquidity premiums")
    a("")
    a("Corporate bonds trade far less than Treasuries: many issues trade rarely, dealers hold limited inventory and "
      "bid-ask costs are wider, especially in stress. Investors want paying for that, so part of every spread is a "
      "**liquidity premium** rather than default compensation. This is one reason residual spreads (section 37) are "
      "usually positive even under pessimistic default assumptions. It is also why bond funds can trade away from "
      "their NAV in a panic. The lab has no liquidity data and does not split spreads into components.")
    a("")

    a("## 39. Credit cycles")
    a("")
    a("Credit moves in cycles. Easy lending conditions and tight spreads give way to rising leverage, then defaults "
      "and a sharp widening, and finally repair. The lab's research windows (Credit → Historical cycles) are "
      "descriptive date ranges, not regime classifications.")
    a("")
    if omit_licensed:
        a(OMITTED)
    else:
        a("**Observed (Moody's Baa − 10-year Treasury, nominal, not option-adjusted):**")
        a("")
        a("| Window | Start | Peak (date) | End | Widening |")
        a("|---|---:|---:|---:|---:|")
        for per in cr.parse_periods(list(c.periods)):
            ep, why = cr.episode("BAA10Y", "", "bps", desk.state("BAA10Y").points, per)
            if ep:
                a(f"| {per.name} | {_bp(ep.start)} | {_bp(ep.peak)} ({ep.peak_date}) | {_bp(ep.end)} | "
                  f"{ep.widening:+.0f} bps |")
            else:
                a(f"| {per.name} | withheld: {why} | | | |")
        a("")
        a("ICE BofA spreads exist on FRED only from late 2023, so earlier episodes use Moody's nominal spreads. Each "
          "row is a distinct episode with its own causes; none is a template for the next.")
    a("")

    a("## 40. Spread widening and tightening")
    a("")
    sc = csn.Scenario("x", "x", Decimal(0), Decimal(100), Decimal(300))
    ig = csn.fund_effect("IG fund", "ig_corporate", Decimal(7), "Hypothetical duration", sc)
    hyf = csn.fund_effect("HY fund", "high_yield", Decimal(3), "Hypothetical duration", sc)
    a("When spreads widen, existing bonds fall in price, by roughly spread duration × change in spread. Tightening "
      "does the reverse.")
    a("")
    a(f"**Hypothetical:** a 7-year-duration IG fund with spreads +100 bps: {ig.spread_effect_pct:.1f}%. A "
      f"3-year-duration HY fund with spreads +300 bps: {hyf.spread_effect_pct:.1f}%. First-order, price only; "
      "published fund duration is used as an approximation of spread duration.")
    a("")
    if not omit_licensed:
        hys = desk.state("BAMLH0A0HYM2")
        ch = hys.changes.get(63) if hys else None
        if ch:
            a(f"**Observed:** HY OAS moved {ch.change:+.0f} bps over the last 63 observations ({ch.prior_date} to "
              f"{hys.latest[0]}).")
            a("")

    a("## 41. Credit versus Treasury behaviour")
    a("")
    a("Treasury yields and credit spreads often move in opposite directions in a downturn: investors buy Treasuries "
      "(yields fall) and sell credit (spreads widen). A long Treasury fund and a high-yield fund can therefore move in "
      "opposite directions over the same weeks. In an inflation shock both can lose together (rates up, spreads up).")
    a("")
    pairs = (("SHY", "HYG"), ("IEF", "LQD"))
    rows = []
    from fixed_income_lab.research import fund_performance as fp

    for t in sum(pairs, ()):
        v = (fund_views or {}).get(t)
        st = fp.range_stats(v.series, date(2020, 1, 31), date(2020, 3, 31)) if v and v.series else None
        if st:
            rows.append((t, st))
    if rows:
        a("**Observed month-end total returns, 2020-01-31 to 2020-03-31 (issuer data):** " + "; ".join(
            f"{t} {st.total_pct:+.2f}%" for t, st in rows) + ". See section 25 for the 2022 rate shock.")
    else:
        a("_Fund history for the 2020 window not stored._")
    a("")
    rec = csn.Scenario("r", "Recessionary credit stress", Decimal(-100), Decimal(100), Decimal(300))
    effs = [csn.fund_effect(n, cat, d, "Hypothetical duration", rec) for n, cat, d in
            (("Treasury fund (duration 7)", "intermediate_treasury", Decimal(7)),
             ("IG fund (duration 7)", "ig_corporate", Decimal(7)), ("HY fund (duration 3)", "high_yield", Decimal(3)))]
    a("**Hypothetical scenario** (government −100 bps, IG +100 bps, HY +300 bps): " + "; ".join(
        f"{e.ticker} {e.total_pct:+.1f}%" for e in effs) + ".")
    a("")

    a("## 42. Fallen angels and rising stars")
    a("")
    a("A **fallen angel** is a bond downgraded from investment grade to high yield; a **rising star** goes the other "
      "way. Because many holders are allowed only investment-grade bonds, a downgrade across the boundary can force "
      "selling regardless of price, and the bond reprices from BBB-type spreads to BB-type spreads. Studies have "
      "found that fallen angels often fall most around the downgrade and sometimes recover afterwards. That is a "
      "historical tendency, not a rule.")
    a("")
    gap = None
    if not omit_licensed:
        bbb, bb = _latest(desk, "BAMLC0A4CBBB"), _latest(desk, "BAMLH0A1HYBB")
        if bbb and bb:
            gap = bb[1] - bbb[1]
            a(f"**Observed:** BB OAS minus BBB OAS = {_bp(gap)} on {bb[0]} (ICE BofA).")
            a("")
    move = gap if gap is not None else Decimal(100)
    eff = csn.price_change(Decimal(6), move)
    a(f"**Hypothetical:** a bond with 6 years of spread duration repricing by {_bp(move)}"
      f"{' (the observed gap)' if gap is not None else ''}: about {eff:.1f}% in price, before any forced-selling "
      "discount.")
    a("")

    a("## 43. An introduction to distressed debt")
    a("")
    a("Debt is usually called **distressed** when it trades at a deep discount or at spreads above roughly 1,000 "
      "bps, a level at which the market prices a real chance of default. At such prices, yield and spread figures "
      "stop meaning much: the outcome depends on whether the issuer pays and, if not, on recovery.")
    a("")
    outs = distressed_outcomes(Decimal(40), Decimal(8), (Decimal(20), Decimal(40), Decimal(60)))
    a("**Hypothetical:** a bond bought at 40 (per 100 face) with an 8% coupon, over one year:")
    a("")
    a("| Outcome | Holding-period return |")
    a("|---|---:|")
    for name, ret in outs:
        a(f"| {name} | {ret:+.1f}% |")
    a("")
    if not omit_licensed and _latest(desk, "BAMLH0A3HYC"):
        ccc = _latest(desk, "BAMLH0A3HYC")
        a(f"**Observed:** the ICE BofA CCC & lower index OAS was {_bp(ccc[1])} on {ccc[0]}; parts of that index "
          "trade in distressed territory.")
        a("")
    a("Distressed investing depends on legal processes, restructuring negotiations and issuer-specific analysis, "
      "all of which this lab excludes. It is presented here only to explain why spread arithmetic breaks down.")
    a("")
    return L
