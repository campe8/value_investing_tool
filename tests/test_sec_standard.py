import pytest

from vit import sec, sec_standard
from vit.sec_standard import standardize


def std(**tags):
    return standardize(lambda t: tags.get(t))


def test_every_rule_tag_is_downloaded():
    assert sec_standard.tags_used() <= sec.TAGS


def test_first_available_alternative_and_its_source():
    v, src = std(RevenueFromContractWithCustomerExcludingAssessedTax=100.0, CostOfGoodsAndServicesSold=60.0)
    assert v["ricavi"] == 100 and src["ricavi"] == "RevenueFromContractWithCustomerExcludingAssessedTax"
    assert v["utile_lordo"] == 40 and src["utile_lordo"] == "Ricavi − Costo del venduto"


def test_debt_current_portion_not_counted_twice():
    # la quota corrente compare sia come LongTermDebtAndCapitalLeaseObligationsCurrent sia come ShortTermBorrowings
    v, _ = std(ShortTermBorrowings=50.0, LongTermDebtAndCapitalLeaseObligationsCurrent=50.0,
               LongTermDebtNoncurrent=325.0, LongTermDebt=375.0)
    assert v["debito_totale"] == 375


def test_long_term_debt_already_includes_current_portion():
    v, _ = std(LongTermDebt=300.0, LongTermDebtCurrent=20.0, CommercialPaper=10.0)
    assert v["debito_totale"] == 310  # LongTermDebt + carta commerciale, senza ripetere la quota corrente


def test_debt_missing_when_no_tag_reported():
    v, _ = std(Assets=100.0, CashAndCashEquivalentsAtCarryingValue=10.0)
    assert "debito_totale" not in v


def test_leases_payments_and_free_cash_flow():
    v, _ = std(OperatingLeaseLiabilityCurrent=10.0, OperatingLeaseLiabilityNoncurrent=90.0,
               NetCashProvidedByUsedInOperatingActivities=500.0, PaymentsToAcquirePropertyPlantAndEquipment=-120.0,
               PaymentsOfDividends=-30.0)
    assert v["leasing_operativi"] == 100
    assert v["capex"] == -120 and v["dividendi_pagati"] == -30  # uscite sempre negative
    assert v["free_cash_flow"] == 380


def test_operating_income_and_interest_fallbacks():
    v, src = std(Revenues=1000.0, CostsAndExpenses=800.0)
    assert v["reddito_operativo"] == 200 and src["reddito_operativo"] == "Ricavi − CostsAndExpenses"
    v, src = std(IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest=150.0,
                 InterestPaidNet=20.0)
    assert v["interessi_passivi"] == -20
    assert v["reddito_operativo"] == pytest.approx(170)


def test_cash_and_short_term_investments():
    v, _ = std(CashAndCashEquivalentsAtCarryingValue=30.0, ShortTermInvestments=20.0)
    assert v["cassa_e_investimenti"] == 50
    v, _ = std(CashAndCashEquivalentsAtCarryingValue=30.0)
    assert v["cassa_e_investimenti"] == 30


def test_debt_from_convertibles_and_reit_items():
    # Obbligazioni convertibili come unica voce di debito
    v, _ = sec_standard.standardize({"ConvertibleLongTermNotesPayable": 4105.0, "ConvertibleNotesPayableCurrent": 0.0}.get)
    assert v["debito_totale"] == 4105.0
    # REIT: debito per tipo, nessuna voce di debito a lungo usuale
    v, _ = sec_standard.standardize({"SeniorNotes": 16194.0, "UnsecuredDebt": 440.0, "SecuredDebt": 869.0,
                                     "LineOfCredit": 899.0}.get)
    assert v["debito_totale"] == 18402.0
    # Totale già riportato in NotesPayable: le parti non si sommano di nuovo
    v, _ = sec_standard.standardize({"NotesPayable": 5405.0, "UnsecuredDebt": 5045.0, "SecuredDebt": 360.0}.get)
    assert v["debito_totale"] == 5405.0
    # Con le voci usuali le voci dei REIT non contano
    v, _ = sec_standard.standardize({"LongTermDebt": 1000.0, "SecuredDebt": 300.0}.get)
    assert v["debito_totale"] == 1000.0
