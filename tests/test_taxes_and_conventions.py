"""Deterministic tax calculations (reference acceptance case) and yield-convention handling."""

from decimal import Decimal

import pytest

from fixed_income_lab.config import TaxProfile
from fixed_income_lab.research import conventions as cv
from fixed_income_lab.research import taxes as tx

D = Decimal
# Fixed reference inputs — not market observations or confirmed tax rates.
PROFILE = TaxProfile("illustrative_unconfirmed", "acceptance fixture", D("35.00"), D("7.00"), D("3.70"), D("3.80"))
CAPITAL = D("40000")


def test_reference_acceptance_case():
    save_rate = tx.effective_tax_rate(PROFILE, tx.fractions_for(tx.BANK_DEPOSIT, PROFILE))
    tsy_rate = tx.effective_tax_rate(PROFILE, tx.fractions_for(tx.DIRECT_TREASURY, PROFILE))
    assert save_rate == D("49.50") and tsy_rate == D("38.80")
    cmp = tx.compare_pair(D("4.05"), save_rate, D("4.00"), tsy_rate, CAPITAL)
    assert cmp.a_after_tax == D("2.04525")
    assert cmp.b_after_tax == D("2.44800")
    assert cmp.a_income == D("818.10")  # 40000 × 2.04525%
    assert cmp.b_income == D("979.20")  # 40000 × 2.448%
    assert cmp.income_difference == D("161.10")
    assert cmp.advantage_bps == D("40.275")


def test_tax_equivalent_and_break_even_yield():
    tsy_after = tx.after_tax_yield(D("4.00"), D("38.80"))
    tey = tx.yield_needed(tsy_after, tx.fully_taxable_rate(PROFILE))
    # a fully taxable savings account needs this yield to match the Treasury after tax
    assert tey.quantize(D("0.0001")) == D("4.8475")
    assert tx.after_tax_yield(tey, D("49.50")) == tsy_after
    assert tx.yield_needed(D("1"), D("100")) is None


def test_niit_not_applied_when_profile_says_so():
    p = TaxProfile("user_confirmed", "", D("35"), D("7"), D("3.7"), D("3.8"), niit_applies=False)
    assert tx.effective_tax_rate(p, tx.fractions_for(tx.DIRECT_TREASURY, p)) == D("35")


def test_unknown_treatment_is_flagged_and_conservative_partial_uses_fraction():
    unknown = tx.TaxTreatment("taxable", "unknown", "unknown")
    f = tx.fractions_for(unknown, PROFILE)
    assert f.unknown_levels == ("state", "local") and f.state == 1 and f.local == 1
    partial = tx.TaxTreatment("taxable", "partial", "partial", D("0.05"), D("0.05"), tx.USER_ASSUMPTION)
    rate = tx.effective_tax_rate(PROFILE, tx.fractions_for(partial, PROFILE))
    assert rate == D("35") + D("3.8") + (D("7") + D("3.7")) * D("0.05")
    with pytest.raises(ValueError):
        tx.TaxTreatment("taxable", "partial", "taxable")


def test_conventions_are_not_silently_equated():
    apy = cv.normalize(D("4.05"), cv.BANK_APY)
    assert apy.value == D("4.05") and apy.comparability == cv.EXACT
    disc = cv.normalize(D("4.20"), cv.TBILL_DISCOUNT)
    assert disc.value is None and disc.comparability == cv.UNSUPPORTED
    assert cv.normalize(D("5"), cv.REALIZED_HPR).value is None
    assert cv.normalize(D("4"), "made_up").comparability == cv.UNSUPPORTED
    sec = cv.normalize(D("4.00"), cv.SEC_7DAY)
    assert sec.comparability == cv.ESTIMATE and D("4.07") < sec.value < D("4.09")
    cmt3m = cv.normalize(D("4.00"), cv.CMT_PAR, 3)
    assert cmt3m.comparability == cv.ESTIMATE and cmt3m.value.quantize(D("0.0001")) == D("4.0604")
    cmt2y = cv.normalize(D("4.00"), cv.CMT_PAR, 24)
    assert cmt2y.value.quantize(D("0.0001")) == D("4.0400")
    assert cv.normalize(D("4"), cv.CMT_PAR).comparability == cv.UNSUPPORTED


def test_floats_rejected():
    from fixed_income_lab.decimals import D as dec
    with pytest.raises(TypeError):
        dec(4.05)
