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

# Voci del debito a lungo "usuali": se ce n'è almeno una, il debito si ricava da queste e non dalle voci dei REIT
_LONG_DEBT_TAGS = ("LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations", "LongTermNotesPayable",
                   "SeniorLongTermNotes", "OtherLongTermDebtNoncurrent", "LongTermLineOfCredit", "ConvertibleNotesPayable",
                   "ConvertibleLongTermNotesPayable", "ConvertibleDebtNoncurrent")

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
      "LongTermDebtAndCapitalLeaseObligationsCurrent",
      Sum("ConvertibleNotesPayableCurrent", "ConvertibleDebtCurrent")),
    F("passivo_corrente", "Passivo corrente", "LiabilitiesCurrent", key_item=True),
    F("debito_lungo", "Debito finanziario a lungo", "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations",
      Diff("LongTermDebt", "LongTermDebtCurrent"),
      Sum("LongTermNotesPayable", "SeniorLongTermNotes", "OtherLongTermDebtNoncurrent", "LongTermLineOfCredit",
          "ConvertibleNotesPayable", "ConvertibleLongTermNotesPayable", "ConvertibleDebtNoncurrent")),
    F("debito_totale", "Debito finanziario totale", "DebtLongtermAndShorttermCombinedAmount",
      # LongTermDebt comprende già la quota corrente: si aggiunge solo il debito a breve vero e proprio
      IfMissing(("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"),
                All("LongTermDebt", Sum("ShortTermBorrowings", "CommercialPaper", "OtherShortTermBorrowings"))),
      IfMissing(("LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations"), "LongTermDebt"),
      # Bilanci senza le voci di debito a lungo usuali (REIT, costruttori): il debito è riportato come totale
      # (NotesPayable) oppure per tipo (obbligazioni, debito garantito e non, linee di credito)
      IfMissing(_LONG_DEBT_TAGS, "NotesPayable"),
      IfMissing(_LONG_DEBT_TAGS, Sum("SeniorNotes", "UnsecuredDebt", "SecuredDebt", "LineOfCredit", "OtherNotesPayable")),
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
    F("utile_netto_cf", "Utile netto (consolidato)", "ProfitLoss", "@utile_netto",
      note="Punto di partenza del cash flow: utile netto comprese le quote di terzi."),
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

BASE_FIELDS = CONTO_ECONOMICO + STATO_PATRIMONIALE + CASH_FLOW  # campi dalla fonte, nell'ordine di calcolo

# Pagamenti riportati con segni diversi dalle aziende: prima si rendono positivi (le regole sopra li usano così)...
POSITIVE = {"capex", "acquisizioni", "dividendi_pagati", "riacquisti_azioni", "rimborso_debito", "interessi_pagati",
            "imposte_pagate"}
# ...poi costi e uscite si salvano negativi, così in ogni prospetto le voci si sommano in verticale
NEGATIVE = {"costo_venduto", "spese_generali", "ricerca_sviluppo", "interessi_passivi", "imposte", "capex",
            "acquisizioni", "rimborso_debito", "dividendi_pagati", "riacquisti_azioni"}


# --- Righe calcolate --------------------------------------------------------------------------
# I campi standard non coprono tutte le voci di un bilancio: in ogni gruppo una riga "Altre ..." raccoglie
# la differenza tra il totale e le voci sopra, così la somma in verticale torna. Si calcolano nel batch,
# dopo i segni, e si salvano come gli altri campi.

@dataclass(frozen=True)
class Rest:
    """Totale `of` meno i termini; "a|b" = a, se manca b; i termini "!" sono necessari, gli altri valgono 0
    se mancano. Sotto lo 0,0001% del totale la differenza è considerata nulla (campo vuoto)."""
    of: str
    terms: tuple

    def __init__(self, of, *terms):
        object.__setattr__(self, "of", of)
        object.__setattr__(self, "terms", terms)


@dataclass(frozen=True)
class Calc:
    """Somma dei termini ("-campo" = sottratto), tutti necessari."""
    terms: tuple

    def __init__(self, *terms):
        object.__setattr__(self, "terms", terms)


DERIVED = [
    F("altre_voci_lordo", "Altre voci del margine lordo", Rest("utile_lordo", "ricavi", "costo_venduto")),
    F("altri_costi_operativi", "Altri costi operativi", Rest("reddito_operativo", "!utile_lordo|ricavi", "spese_generali",
                                                              "ricerca_sviluppo"),
      note="Ammortamenti, svalutazioni e altri costi operativi (senza utile lordo: tutti i costi operativi)."),
    F("altri_proventi_oneri", "Altri proventi e oneri", Rest("utile_ante_imposte", "!reddito_operativo", "interessi_passivi"),
      note="Interessi attivi, proventi da partecipazioni e altre voci non operative."),
    F("altre_voci_utile", "Attività cessate, quote di terzi e altre voci", Rest("utile_netto", "!utile_ante_imposte",
                                                                                  "imposte")),
    F("altre_attivita_correnti", "Altre attività correnti", Rest("attivo_corrente", "cassa_e_investimenti",
                                                                  "crediti_commerciali", "rimanenze")),
    F("attivo_non_corrente", "Attivo non corrente", Calc("totale_attivo", "-attivo_corrente")),
    F("altre_attivita_non_correnti", "Altre attività non correnti",
      Rest("attivo_non_corrente", "immobilizzazioni_materiali", "diritti_uso_leasing", "avviamento_e_intangibili"),
      note="Partecipazioni, investimenti a lungo termine, imposte anticipate e altre attività."),
    F("altre_passivita_correnti", "Altre passività correnti", Rest("passivo_corrente", "debiti_fornitori", "debito_breve")),
    F("passivo_non_corrente", "Passività non correnti", Calc("totale_passivo", "-passivo_corrente")),
    F("altre_passivita_non_correnti", "Altre passività non correnti", Rest("passivo_non_corrente", "debito_lungo"),
      note="Leasing, imposte differite, fondi pensione e altre passività."),
    F("capitale_riserve", "Capitale, riserve e azioni proprie", Rest("patrimonio_netto", "utili_trattenuti")),
    F("patrimonio_totale", "Patrimonio netto totale", Calc("patrimonio_netto", "interessi_terzi")),
    F("altre_voci_passivo", "Patrimonio di terzi rimborsabile e altre voci",
      Rest("totale_attivo", "!totale_passivo", "!patrimonio_netto", "interessi_terzi"),
      note="Voci tra passività e patrimonio netto (es. quote di terzi rimborsabili) non comprese nei totali sopra."),
    F("passivo_e_patrimonio", "Totale passività e patrimonio netto", Calc("totale_attivo"), note="Uguale al totale attivo."),
    F("altre_rettifiche", "Altre rettifiche e variazione del capitale circolante",
      Rest("flusso_operativo", "!utile_netto_cf", "ammortamenti", "compensi_in_azioni"),
      note="Variazione di crediti, rimanenze e debiti, imposte differite e altre voci non monetarie."),
    F("altri_investimenti", "Altri investimenti e disinvestimenti", Rest("flusso_investimenti", "capex", "acquisizioni"),
      note="Acquisti e vendite di titoli, cessioni di attività e altre voci."),
    F("altre_voci_finanziamento", "Altre voci di finanziamento",
      Rest("flusso_finanziamenti", "emissione_debito", "rimborso_debito", "dividendi_pagati", "riacquisti_azioni"),
      note="Debito a breve, emissione di azioni, ritenute sui compensi in azioni e altre voci."),
    F("variazione_cassa", "Variazione della cassa (somma dei tre flussi)",
      Calc("flusso_operativo", "flusso_investimenti", "flusso_finanziamenti"), note="Senza l'effetto dei cambi."),
]

FIELDS = BASE_FIELDS + DERIVED
BY_KEY = {f.key: f for f in FIELDS}


# --- Prospetti: ordine delle colonne nel DB e delle righe nella pagina Bilancio --------------------
# Ruoli: gruppo / sottogruppo (titoli), voce (si somma), di_cui (già compresa nella voce sopra), altre
# (riga calcolata "Altre ..."), subtotale, totale, aggiuntiva (informazione che non si somma).
PROSPETTI = {
    "conto_economico": ("Conto economico", [
        ("gruppo", "Ricavi e margine lordo"),
        ("voce", "ricavi"), ("voce", "costo_venduto"), ("altre", "altre_voci_lordo"), ("subtotale", "utile_lordo"),
        ("gruppo", "Costi operativi"),
        ("voce", "spese_generali"), ("voce", "ricerca_sviluppo"), ("altre", "altri_costi_operativi"),
        ("totale", "reddito_operativo"),
        ("gruppo", "Dal reddito operativo all'utile netto"),
        ("voce", "interessi_passivi"), ("altre", "altri_proventi_oneri"), ("subtotale", "utile_ante_imposte"),
        ("voce", "imposte"), ("altre", "altre_voci_utile"), ("totale", "utile_netto"),
        ("gruppo", "Informazioni aggiuntive"),
        ("aggiuntiva", "costi_operativi_totali"), ("aggiuntiva", "utile_per_azione_base"),
        ("aggiuntiva", "utile_per_azione_diluito"), ("aggiuntiva", "dividendo_per_azione"),
        ("aggiuntiva", "azioni_medie_base"), ("aggiuntiva", "azioni_medie_diluite"),
    ]),
    "stato_patrimoniale": ("Stato patrimoniale", [
        ("gruppo", "Attivo"),
        ("sottogruppo", "Attivo corrente"),
        ("voce", "cassa_e_investimenti"), ("di_cui", "cassa"), ("di_cui", "investimenti_breve"),
        ("voce", "crediti_commerciali"), ("voce", "rimanenze"), ("altre", "altre_attivita_correnti"),
        ("subtotale", "attivo_corrente"),
        ("sottogruppo", "Attivo non corrente"),
        ("voce", "immobilizzazioni_materiali"), ("voce", "diritti_uso_leasing"), ("voce", "avviamento_e_intangibili"),
        ("di_cui", "avviamento"), ("di_cui", "altri_intangibili"), ("altre", "altre_attivita_non_correnti"),
        ("subtotale", "attivo_non_corrente"),
        ("totale", "totale_attivo"),
        ("gruppo", "Passività"),
        ("sottogruppo", "Passività correnti"),
        ("voce", "debiti_fornitori"), ("voce", "debito_breve"), ("altre", "altre_passivita_correnti"),
        ("subtotale", "passivo_corrente"),
        ("sottogruppo", "Passività non correnti"),
        ("voce", "debito_lungo"), ("altre", "altre_passivita_non_correnti"), ("subtotale", "passivo_non_corrente"),
        ("totale", "totale_passivo"),
        ("gruppo", "Patrimonio netto"),
        ("voce", "utili_trattenuti"), ("altre", "capitale_riserve"), ("subtotale", "patrimonio_netto"),
        ("voce", "interessi_terzi"), ("subtotale", "patrimonio_totale"), ("altre", "altre_voci_passivo"),
        ("totale", "passivo_e_patrimonio"),
        ("gruppo", "Informazioni aggiuntive"),
        ("aggiuntiva", "debito_totale"), ("aggiuntiva", "leasing_operativi"), ("aggiuntiva", "leasing_finanziari"),
        ("aggiuntiva", "impegni_leasing_operativi"), ("aggiuntiva", "azioni_in_circolazione"),
    ]),
    "cash_flow": ("Cash flow", [
        ("gruppo", "Attività operative"),
        ("voce", "utile_netto_cf"), ("voce", "ammortamenti"), ("voce", "compensi_in_azioni"),
        ("altre", "altre_rettifiche"), ("totale", "flusso_operativo"),
        ("gruppo", "Attività di investimento"),
        ("voce", "capex"), ("voce", "acquisizioni"), ("altre", "altri_investimenti"), ("totale", "flusso_investimenti"),
        ("gruppo", "Attività di finanziamento"),
        ("voce", "emissione_debito"), ("voce", "rimborso_debito"), ("voce", "dividendi_pagati"),
        ("voce", "riacquisti_azioni"), ("altre", "altre_voci_finanziamento"), ("totale", "flusso_finanziamenti"),
        ("totale", "variazione_cassa"),
        ("gruppo", "Informazioni aggiuntive"),
        ("aggiuntiva", "free_cash_flow"), ("aggiuntiva", "interessi_pagati"), ("aggiuntiva", "imposte_pagate"),
    ]),
}
HEADERS = ("gruppo", "sottogruppo")
# Sezione -> (titolo, campi nell'ordine del prospetto) = colonne delle tabelle standard
SECTIONS = {sid: (title, [BY_KEY[k] for role, k in rows if role not in HEADERS])
            for sid, (title, rows) in PROSPETTI.items()}


def catalogue() -> list[dict]:
    """Righe della tabella `voci_bilancio`: l'impaginazione dei prospetti, letta così com'è dalla pagina Bilancio."""
    out = []
    for sid, (_title, rows) in PROSPETTI.items():
        for n, (role, x) in enumerate(rows, 1):
            if role in HEADERS:
                out.append({"sezione": sid, "ordine": n, "ruolo": role, "campo": None, "etichetta": x, "tipo": None,
                            "nota": None, "principale": False})
                continue
            f = BY_KEY[x]
            note = f.note
            if x in NEGATIVE:
                note = (note + " " if note else "") + "Negativo: è un costo o un'uscita."
            if isinstance(f.rules[0], (Rest, Calc)):
                note = (note + " " if note else "") + "Riga calcolata dalle altre del prospetto."
            out.append({"sezione": sid, "ordine": n, "ruolo": role, "campo": x, "etichetta": f.label, "tipo": f.kind,
                        "nota": note or None, "principale": f.key_item or role in ("subtotale", "totale")})
    return out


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

    for f in BASE_FIELDS:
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
    if isinstance(rule, Rest):
        return f"calcolato: {BY_KEY[rule.of].label} − voci sopra"
    if isinstance(rule, Calc):
        return "calcolato: " + " ".join(("− " if t.startswith("-") else "+ ") + BY_KEY[t.lstrip("-")].label
                                        for t in rule.terms).lstrip("+ ")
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
    for f in BASE_FIELDS:
        v, r = _first(f.rules if rules is None else rules.get(f.key, ()))
        if v is not None and f.key in POSITIVE:
            v = abs(v)
        values[f.key] = v
        if v is not None:
            sources[f.key] = describe(r)
    for k in NEGATIVE:
        if values.get(k) is not None:
            values[k] = -values[k] + 0.0  # + 0.0: niente "-0"

    def term(t: str) -> Optional[float]:
        sign = -1 if t.lstrip("!").startswith("-") else 1
        for k in t.lstrip("!-").split("|"):
            if values.get(k) is not None:
                return sign * values[k]
        return None

    for f in DERIVED:
        r = f.rules[0]
        if isinstance(r, Rest):
            total, parts = values.get(r.of), [term(t) for t in r.terms]
            v = None
            if total is not None and not any(p is None and t.startswith("!") for p, t in zip(parts, r.terms)):
                v = total - sum(p for p in parts if p is not None)
                if abs(v) <= 1e-6 * max(abs(total), 1.0):
                    v = None  # niente da aggiungere
        else:
            parts = [term(t) for t in r.terms]
            v = None if any(p is None for p in parts) else sum(parts) + 0.0
        values[f.key] = v
        if v is not None:
            sources[f.key] = describe(r)
    return {k: v for k, v in values.items() if v is not None}, sources
