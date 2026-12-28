"""Bilancio standardizzato dai dati SEC: gli stessi campi per tutte le aziende e tutti gli anni.

Ogni azienda usa solo alcune delle voci US-GAAP alternative (i ricavi possono essere `Revenues`
oppure `RevenueFromContractWithCustomerExcludingAssessedTax`, il debito può essere riportato in
un'unica voce o diviso tra breve e lungo termine, ...). Qui ogni campo standard ha un elenco di
regole in ordine di preferenza: vale la prima che dà un valore. Una regola è:

- una voce US-GAAP (`"Revenues"`);
- `Sum(...)`: somma delle parti presenti (almeno una), es. leasing a breve + a lungo;
- `All(...)`: somma che richiede tutte le parti;
- `Diff(a, b)`: a − b, entrambi presenti;
- `IfMissing(voci, regola)`: la regola, solo se nessuna delle voci indicate è presente;
- `"@campo"`: un campo standard già calcolato (i campi si calcolano nell'ordine di `FIELDS`).

`standardize(g)` restituisce i valori e, per ogni campo, la regola usata (mostrata nella pagina
Bilanci), così si vede sempre da quale voce viene un numero.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional, Union


@dataclass(frozen=True)
class Sum:
    parts: tuple

    def __init__(self, *parts):
        object.__setattr__(self, "parts", parts)


@dataclass(frozen=True)
class All:
    parts: tuple

    def __init__(self, *parts):
        object.__setattr__(self, "parts", parts)


@dataclass(frozen=True)
class Diff:
    a: object
    b: object


@dataclass(frozen=True)
class IfMissing:
    """`rule`, ma solo se nessuna delle voci `missing` è presente."""
    missing: tuple
    rule: object


Rule = Union[str, Sum, All, Diff, IfMissing]


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    rules: tuple
    kind: str = "money"      # money | per_share | shares
    key_item: bool = False   # voce principale (evidenziata)
    note: str = ""


def F(key, label, *rules, kind="money", key_item=False, note=""):
    return Field(key, label, rules, kind, key_item, note)


# --- Campi standard, nell'ordine dei prospetti ------------------------------------------------

CONTO_ECONOMICO = [
    # Banche: interessi attivi + altri proventi prima delle voci "RevenueFromContractWithCustomer...", che per loro
    # contengono solo le commissioni (il principio ASC 606 esclude gli interessi)
    F("ricavi", "Ricavi", "Revenues", All("InterestAndDividendIncomeOperating", "NoninterestIncome"),
      "RevenueFromContractWithCustomerExcludingAssessedTax", "RevenueFromContractWithCustomerIncludingAssessedTax",
      "SalesRevenueNet", "SalesRevenueGoodsNet", "RevenuesNetOfInterestExpense", "RegulatedAndUnregulatedOperatingRevenue",
      "SalesRevenueServicesNet", key_item=True),
    F("costo_venduto", "Costo del venduto", "CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold",
      "CostOfServices", "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization"),
    F("utile_lordo", "Utile lordo", "GrossProfit", Diff("@ricavi", "@costo_venduto"), key_item=True),
    F("spese_generali", "Spese commerciali, generali e amministrative", "SellingGeneralAndAdministrativeExpense",
      All("SellingAndMarketingExpense", "GeneralAndAdministrativeExpense")),
    F("ricerca_sviluppo", "Ricerca e sviluppo", "ResearchAndDevelopmentExpense",
      "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"),
    F("costi_operativi_totali", "Costi operativi totali", "CostsAndExpenses", "OperatingExpenses"),
    F("interessi_passivi", "Interessi passivi", "InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt",
      "InterestAndDebtExpense", "InterestExpenseOperating", "InterestPaidNet", "InterestPaid",
      note="In mancanza della voce di conto economico si usano gli interessi pagati (cash flow)."),
    F("utile_ante_imposte", "Utile prima delle imposte",
      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
      All("IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic",
          "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign"), key_item=True),
    F("reddito_operativo", "Reddito operativo", "OperatingIncomeLoss", Diff("@ricavi", "CostsAndExpenses"),
      All("@utile_ante_imposte", "@interessi_passivi"), key_item=True,
      note="Se manca: ricavi − costi totali, oppure utile prima delle imposte + interessi passivi."),
    F("imposte", "Imposte sul reddito", "IncomeTaxExpenseBenefit"),
    F("utile_netto", "Utile netto", "NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic",
      Diff("ProfitLoss", "NetIncomeLossAttributableToNoncontrollingInterest"), "ProfitLoss", key_item=True),
    F("utile_per_azione_base", "Utile per azione base", "EarningsPerShareBasic", kind="per_share"),
    F("utile_per_azione_diluito", "Utile per azione diluito", "EarningsPerShareDiluted", kind="per_share", key_item=True),
    F("azioni_medie_base", "Azioni medie (base)", "WeightedAverageNumberOfSharesOutstandingBasic", kind="shares"),
    F("azioni_medie_diluite", "Azioni medie (diluite)", "WeightedAverageNumberOfDilutedSharesOutstanding",
      "WeightedAverageNumberOfSharesOutstandingBasic", kind="shares"),
    F("dividendo_per_azione", "Dividendo per azione", "CommonStockDividendsPerShareDeclared",
      "CommonStockDividendsPerShareCashPaid", kind="per_share"),
]

STATO_PATRIMONIALE = [
    F("cassa", "Cassa e equivalenti", "CashAndCashEquivalentsAtCarryingValue",
      "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "Cash", "CashAndDueFromBanks"),
    F("investimenti_breve", "Investimenti a breve", "ShortTermInvestments", "MarketableSecuritiesCurrent",
      "AvailableForSaleSecuritiesDebtSecuritiesCurrent"),
    F("cassa_e_investimenti", "Cassa e investimenti a breve", "CashCashEquivalentsAndShortTermInvestments",
      Sum("@cassa", "@investimenti_breve"), key_item=True),
    F("crediti_commerciali", "Crediti commerciali", "AccountsReceivableNetCurrent", "ReceivablesNetCurrent",
      "AccountsNotesAndLoansReceivableNetCurrent"),
    F("rimanenze", "Rimanenze", "InventoryNet", "InventoryFinishedGoodsNetOfReserves", "InventoryGross"),
    F("attivo_corrente", "Attivo corrente", "AssetsCurrent", key_item=True),
    F("immobilizzazioni_materiali", "Immobilizzazioni materiali", "PropertyPlantAndEquipmentNet",
      "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization",
      "PublicUtilitiesPropertyPlantAndEquipmentNet"),
    F("diritti_uso_leasing", "Diritti d'uso (leasing operativi)", "OperatingLeaseRightOfUseAsset"),
    F("avviamento", "Avviamento", "Goodwill"),
    F("altri_intangibili", "Altri intangibili", "IntangibleAssetsNetExcludingGoodwill",
      Sum("FiniteLivedIntangibleAssetsNet", "IndefiniteLivedIntangibleAssetsExcludingGoodwill")),
    F("avviamento_e_intangibili", "Avviamento e intangibili", "IntangibleAssetsNetIncludingGoodwill",
      Sum("@avviamento", "@altri_intangibili")),
    F("totale_attivo", "Totale attivo", "Assets", key_item=True),
    F("debiti_fornitori", "Debiti verso fornitori", "AccountsPayableCurrent", "AccountsPayableTradeCurrent",
      "AccountsPayableAndAccruedLiabilitiesCurrent"),
    F("debito_breve", "Debito finanziario a breve", "DebtCurrent",
      Sum("LongTermDebtCurrent", "ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings"),
      "LongTermDebtAndCapitalLeaseObligationsCurrent"),
    F("passivo_corrente", "Passivo corrente", "LiabilitiesCurrent", key_item=True),
    F("debito_lungo", "Debito finanziario a lungo", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
      Diff("LongTermDebt", "LongTermDebtCurrent"),
      Sum("LongTermNotesPayable", "SeniorLongTermNotes", "OtherLongTermDebtNoncurrent", "LongTermLineOfCredit",
          "ConvertibleNotesPayable")),
    F("debito_totale", "Debito finanziario totale", "DebtLongtermAndShorttermCombinedAmount",
      # LongTermDebt comprende già la quota corrente: si aggiunge solo il debito a breve vero e proprio
      IfMissing(("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"),
                All("LongTermDebt", Sum("ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings"))),
      IfMissing(("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"), "LongTermDebt"),
      Sum("@debito_lungo", "@debito_breve"),
      "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities", "DebtAndCapitalLeaseObligations",
      "DebtInstrumentCarryingAmount", key_item=True,
      note="Senza leasing operativi. Vuoto = nessuna voce di debito riportata."),
    F("leasing_operativi", "Passività per leasing operativi", "OperatingLeaseLiability",
      Sum("OperatingLeaseLiabilityCurrent", "OperatingLeaseLiabilityNoncurrent"),
      note="In bilancio dal 2019 (principio ASC 842)."),
    F("leasing_finanziari", "Passività per leasing finanziari", "FinanceLeaseLiability",
      Sum("FinanceLeaseLiabilityCurrent", "FinanceLeaseLiabilityNoncurrent"), "CapitalLeaseObligations",
      Sum("CapitalLeaseObligationsCurrent", "CapitalLeaseObligationsNoncurrent")),
    F("impegni_leasing_operativi", "Impegni futuri per leasing operativi (non scontati)",
      "LesseeOperatingLeaseLiabilityPaymentsDue", "OperatingLeasesFutureMinimumPaymentsDue",
      note="Pagamenti futuri dichiarati in nota; prima del 2019 è l'unico dato sui leasing operativi."),
    F("totale_passivo", "Totale passività", "Liabilities",
      Diff("LiabilitiesAndStockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest"),
      Diff("LiabilitiesAndStockholdersEquity", Sum("StockholdersEquity", "MinorityInterest")), key_item=True),
    F("patrimonio_netto", "Patrimonio netto", "StockholdersEquity",
      "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", key_item=True),
    F("interessi_terzi", "Patrimonio di terzi", "MinorityInterest"),
    F("utili_trattenuti", "Utili non distribuiti", "RetainedEarningsAccumulatedDeficit"),
    F("azioni_in_circolazione", "Azioni in circolazione", "CommonStockSharesOutstanding", kind="shares"),
]

CASH_FLOW = [
    F("flusso_operativo", "Flusso di cassa operativo", "NetCashProvidedByUsedInOperatingActivities",
      "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations", key_item=True),
    F("ammortamenti", "Ammortamenti", "DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
      "DepreciationAndAmortization", "DepreciationAmortizationAndOther", "Depreciation"),
    F("compensi_in_azioni", "Compensi in azioni", "ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"),
    F("capex", "Investimenti in immobilizzazioni (capex)", "PaymentsToAcquirePropertyPlantAndEquipment",
      "PaymentsToAcquireProductiveAssets", "PaymentsForCapitalImprovements", key_item=True),
    # non PaymentsToAcquireOtherPropertyPlantAndEquipment: spesso è solo una parte (EOG: 0,4 miliardi su ~5)
    F("acquisizioni", "Acquisizioni di aziende", "PaymentsToAcquireBusinessesNetOfCashAcquired",
      "PaymentsToAcquireBusinessesGross"),
    F("flusso_investimenti", "Flusso di cassa da investimenti", "NetCashProvidedByUsedInInvestingActivities",
      "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations"),
    F("emissione_debito", "Nuovo debito", "ProceedsFromIssuanceOfLongTermDebt", "ProceedsFromIssuanceOfDebt"),
    F("rimborso_debito", "Rimborsi di debito", "RepaymentsOfLongTermDebt", "RepaymentsOfDebt"),
    F("dividendi_pagati", "Dividendi pagati", "PaymentsOfDividends", "PaymentsOfDividendsCommonStock",
      "DividendsCommonStockCash"),
    F("riacquisti_azioni", "Riacquisti di azioni", "PaymentsForRepurchaseOfCommonStock", "PaymentsForRepurchaseOfEquity"),
    F("flusso_finanziamenti", "Flusso di cassa da finanziamenti", "NetCashProvidedByUsedInFinancingActivities",
      "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations"),
    F("interessi_pagati", "Interessi pagati", "InterestPaidNet", "InterestPaid"),
    F("imposte_pagate", "Imposte pagate", "IncomeTaxesPaidNet", "IncomeTaxesPaid"),
    F("free_cash_flow", "Free cash flow", Diff("@flusso_operativo", "@capex"), key_item=True,
      note="Flusso di cassa operativo − capex."),
]

SECTIONS = {"conto_economico": ("Conto economico", CONTO_ECONOMICO),
            "stato_patrimoniale": ("Stato patrimoniale", STATO_PATRIMONIALE),
            "cash_flow": ("Cash flow", CASH_FLOW)}

FIELDS = [f for _, fields in SECTIONS.values() for f in fields]
BY_KEY = {f.key: f for f in FIELDS}

# Pagamenti riportati con segni diversi dalle aziende: si usano sempre positivi
POSITIVE = {"capex", "acquisizioni", "dividendi_pagati", "riacquisti_azioni", "rimborso_debito", "interessi_pagati",
            "imposte_pagate"}

def tags_used() -> set[str]:
    """Tutte le voci US-GAAP citate dalle regole (da scaricare dalla SEC)."""
    out: set[str] = set()

    def walk(r):
        if isinstance(r, str):
            if not r.startswith("@"):
                out.add(r)
        elif isinstance(r, (Sum, All)):
            for p in r.parts:
                walk(p)
        elif isinstance(r, Diff):
            walk(r.a)
            walk(r.b)
        elif isinstance(r, IfMissing):
            out.update(r.missing)
            walk(r.rule)

    for f in FIELDS:
        for r in f.rules:
            walk(r)
    return out


def describe(rule: Rule) -> str:
    """Testo della regola, per la pagina Bilanci."""
    if isinstance(rule, str):
        return BY_KEY[rule[1:]].label if rule.startswith("@") and rule[1:] in BY_KEY else rule.lstrip("@")
    if isinstance(rule, Sum):
        return " + ".join(describe(p) for p in rule.parts) + " (parti presenti)"
    if isinstance(rule, All):
        return " + ".join(describe(p) for p in rule.parts)
    if isinstance(rule, IfMissing):
        return describe(rule.rule)
    return f"{describe(rule.a)} − {describe(rule.b)}"


def standardize(g: Callable[[str], Optional[float]],
                rules: Optional[dict[str, tuple]] = None) -> tuple[dict[str, float], dict[str, str]]:
    """Campi standard di un esercizio. `g(voce)` = valore della voce della fonte (None se assente).
    `rules`: regole per campo di un'altra fonte (es. Yahoo, `vit/yahoo_standard.py`); predefinite quelle SEC.
    Restituisce (valori, regola usata per ogni valore)."""
    values: dict[str, Optional[float]] = {}

    def ev(r) -> Optional[float]:
        if isinstance(r, str):
            return values.get(r[1:]) if r.startswith("@") else g(r)
        if isinstance(r, (Sum, All)):
            xs = [ev(p) for p in r.parts]
            if isinstance(r, All) and any(x is None for x in xs):
                return None
            xs = [x for x in xs if x is not None]
            return sum(xs) if xs else None
        if isinstance(r, IfMissing):
            return None if any(g(t) is not None for t in r.missing) else ev(r.rule)
        a, b = ev(r.a), ev(r.b)
        return a - b if a is not None and b is not None else None

    def _first(rules) -> tuple[Optional[float], Optional[Rule]]:
        for r in rules:
            v = ev(r)
            if v is not None:
                return v, r
        return None, None

    sources: dict[str, str] = {}
    for f in FIELDS:
        v, r = _first(f.rules if rules is None else rules.get(f.key, ()))
        if v is not None and f.key in POSITIVE:
            v = abs(v)
        values[f.key] = v
        if v is not None:
            sources[f.key] = describe(r)
    return {k: v for k, v in values.items() if v is not None}, sources
