"""Voci US-GAAP scaricate dalla SEC, divise per sezione del bilancio (nell'ordine dei prospetti).

Ogni azienda usa solo alcune di queste voci (ad esempio i ricavi possono essere `Revenues`
oppure `RevenueFromContractWithCustomerExcludingAssessedTax`). Le viste `sec_*` del DB
hanno una colonna per voce (nome in snake_case, come per le tabelle Yahoo).
"""

SEC_CONTO_ECONOMICO = [
    "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet",
    "SalesRevenueServicesNet", "RevenuesNetOfInterestExpense", "RegulatedAndUnregulatedOperatingRevenue",
    "InterestAndDividendIncomeOperating", "NoninterestIncome",
    "CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold", "CostOfServices",
    "GrossProfit", "OperatingIncomeLoss",
    "InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments",
    "IncomeTaxExpenseBenefit",
    "ProfitLoss", "NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic",
    "EarningsPerShareBasic", "EarningsPerShareDiluted",
    "WeightedAverageNumberOfSharesOutstandingBasic", "WeightedAverageNumberOfDilutedSharesOutstanding",
    "CommonStockDividendsPerShareDeclared", "CommonStockDividendsPerShareCashPaid",
    # aggiunte per il bilancio standardizzato (vit/sec_standard.py)
    "SellingGeneralAndAdministrativeExpense",
    "SellingAndMarketingExpense",
    "GeneralAndAdministrativeExpense",
    "ResearchAndDevelopmentExpense",
    "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost",
    "CostOfGoodsAndServiceExcludingDepreciationDepletionAndAmortization",
    "CostsAndExpenses",
    "OperatingExpenses",
    "InterestExpenseOperating",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign",
    "NetIncomeLossAttributableToNoncontrollingInterest",
]

SEC_STATO_PATRIMONIALE = [
    "CashAndCashEquivalentsAtCarryingValue", "Cash", "CashAndDueFromBanks",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents", "ShortTermInvestments",
    "MarketableSecuritiesCurrent", "AvailableForSaleSecuritiesDebtSecuritiesCurrent",
    "CashCashEquivalentsAndShortTermInvestments",
    "AssetsCurrent", "Goodwill", "IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet",
    "IntangibleAssetsNetIncludingGoodwill", "Assets",
    "CommercialPaper", "ShortTermBorrowings", "OtherShortTermBorrowings", "LongTermDebtCurrent",
    "LongTermDebtAndCapitalLeaseObligationsCurrent", "DebtCurrent", "LiabilitiesCurrent",
    "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations", "LongTermDebt",
    "DebtLongtermAndShorttermCombinedAmount", "Liabilities",
    "StockholdersEquity", "MinorityInterest", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
    "LiabilitiesAndStockholdersEquity", "CommonStockSharesOutstanding",
    # aggiunte per il bilancio standardizzato (vit/sec_standard.py)
    "AccountsReceivableNetCurrent",
    "ReceivablesNetCurrent",
    "AccountsNotesAndLoansReceivableNetCurrent",
    "InventoryNet",
    "InventoryFinishedGoodsNetOfReserves",
    "InventoryGross",
    "PropertyPlantAndEquipmentNet",
    "PropertyPlantAndEquipmentAndFinanceLeaseRightOfUseAssetAfterAccumulatedDepreciationAndAmortization",
    "PublicUtilitiesPropertyPlantAndEquipmentNet",
    "OperatingLeaseRightOfUseAsset",
    "IndefiniteLivedIntangibleAssetsExcludingGoodwill",
    "AccountsPayableCurrent",
    "AccountsPayableTradeCurrent",
    "AccountsPayableAndAccruedLiabilitiesCurrent",
    "LongTermNotesPayable",
    "SeniorLongTermNotes",
    "OtherLongTermDebtNoncurrent",
    "LongTermLineOfCredit",
    "ConvertibleNotesPayable",
    # Debito riportato con voci alternative: obbligazioni convertibili e debito dei REIT (bilancio non diviso
    # tra corrente e non corrente)
    "ConvertibleLongTermNotesPayable", "ConvertibleDebtNoncurrent", "ConvertibleNotesPayableCurrent",
    "ConvertibleDebtCurrent", "NotesPayable", "SeniorNotes", "UnsecuredDebt", "SecuredDebt", "LineOfCredit",
    "OtherNotesPayable",
    "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
    "DebtAndCapitalLeaseObligations",
    "DebtInstrumentCarryingAmount",
    "OperatingLeaseLiability",
    "OperatingLeaseLiabilityCurrent",
    "OperatingLeaseLiabilityNoncurrent",
    "FinanceLeaseLiability",
    "FinanceLeaseLiabilityCurrent",
    "FinanceLeaseLiabilityNoncurrent",
    "CapitalLeaseObligations",
    "CapitalLeaseObligationsCurrent",
    "CapitalLeaseObligationsNoncurrent",
    "LesseeOperatingLeaseLiabilityPaymentsDue",
    "OperatingLeasesFutureMinimumPaymentsDue",
    "RetainedEarningsAccumulatedDeficit",
]

SEC_CASH_FLOW = [
    "NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations",
    "DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet", "DepreciationAndAmortization",
    "Depreciation", "ShareBasedCompensation", "AllocatedShareBasedCompensationExpense",
    "PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets", "PaymentsForCapitalImprovements",
    "PaymentsOfDividends", "PaymentsOfDividendsCommonStock",
    "PaymentsForRepurchaseOfCommonStock", "PaymentsForRepurchaseOfEquity",
    # aggiunte per il bilancio standardizzato (vit/sec_standard.py)
    "DepreciationAmortizationAndOther",
    "PaymentsToAcquireBusinessesNetOfCashAcquired",
    "PaymentsToAcquireBusinessesGross",
    "NetCashProvidedByUsedInInvestingActivities",
    "NetCashProvidedByUsedInInvestingActivitiesContinuingOperations",
    "ProceedsFromIssuanceOfLongTermDebt",
    "ProceedsFromIssuanceOfDebt",
    "RepaymentsOfLongTermDebt",
    "RepaymentsOfDebt",
    "DividendsCommonStockCash",
    "NetCashProvidedByUsedInFinancingActivities",
    "NetCashProvidedByUsedInFinancingActivitiesContinuingOperations",
    "InterestPaidNet",
    "InterestPaid",
    "IncomeTaxesPaidNet",
    "IncomeTaxesPaid",
]

SEC_SECTIONS = {
    "sec_conto_economico": SEC_CONTO_ECONOMICO,
    "sec_stato_patrimoniale": SEC_STATO_PATRIMONIALE,
    "sec_cash_flow": SEC_CASH_FLOW,
}

# Voci salvate ma non mostrate nelle viste (dato di copertina, non riferito alla fine esercizio)
SEC_EXTRA = ["EntityCommonStockSharesOutstanding"]

# Etichette brevi per l'interfaccia (le altre voci usano il nome US-GAAP spezzato in parole)
SEC_LABELS = {
    "RevenueFromContractWithCustomerExcludingAssessedTax": "Revenue From Contracts With Customers",
    "RevenueFromContractWithCustomerIncludingAssessedTax": "Revenue From Contracts With Customers (incl. Taxes)",
    "RevenuesNetOfInterestExpense": "Revenues Net Of Interest Expense",
    "RegulatedAndUnregulatedOperatingRevenue": "Operating Revenue (Regulated And Unregulated)",
    "OperatingIncomeLoss": "Operating Income",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest":
        "Pretax Income",
    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments":
        "Pretax Income (Before Equity Method Investments)",
    "IncomeTaxExpenseBenefit": "Income Tax Expense",
    "ProfitLoss": "Net Income Including Noncontrolling Interests",
    "NetIncomeLoss": "Net Income",
    "NetIncomeLossAvailableToCommonStockholdersBasic": "Net Income Available To Common Stockholders",
    "EarningsPerShareBasic": "Basic EPS",
    "EarningsPerShareDiluted": "Diluted EPS",
    "WeightedAverageNumberOfSharesOutstandingBasic": "Basic Average Shares",
    "WeightedAverageNumberOfDilutedSharesOutstanding": "Diluted Average Shares",
    "CommonStockDividendsPerShareDeclared": "Dividends Per Share Declared",
    "CommonStockDividendsPerShareCashPaid": "Dividends Per Share Paid",
    "CashAndCashEquivalentsAtCarryingValue": "Cash And Cash Equivalents",
    "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents": "Cash, Equivalents And Restricted Cash",
    "AvailableForSaleSecuritiesDebtSecuritiesCurrent": "Available For Sale Debt Securities (Current)",
    "IntangibleAssetsNetExcludingGoodwill": "Intangible Assets (Excluding Goodwill)",
    "FiniteLivedIntangibleAssetsNet": "Finite-Lived Intangible Assets",
    "IntangibleAssetsNetIncludingGoodwill": "Goodwill And Intangible Assets",
    "LongTermDebtAndCapitalLeaseObligationsCurrent": "Current Long Term Debt And Lease Obligations",
    "LongTermDebtAndCapitalLeaseObligations": "Long Term Debt And Lease Obligations",
    "DebtLongtermAndShorttermCombinedAmount": "Total Debt",
    "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest": "Total Equity (incl. Minority Interest)",
    "LiabilitiesAndStockholdersEquity": "Total Liabilities And Equity",
    "NetCashProvidedByUsedInOperatingActivities": "Operating Cash Flow",
    "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations": "Operating Cash Flow (Continuing Operations)",
    "DepreciationAmortizationAndAccretionNet": "Depreciation, Amortization And Accretion",
    "PaymentsToAcquirePropertyPlantAndEquipment": "Capital Expenditure (PP&E)",
    "PaymentsToAcquireProductiveAssets": "Capital Expenditure (Productive Assets)",
    "PaymentsOfDividends": "Dividends Paid",
    "PaymentsOfDividendsCommonStock": "Common Stock Dividends Paid",
    "PaymentsForRepurchaseOfCommonStock": "Repurchase Of Common Stock",
    "PaymentsForRepurchaseOfEquity": "Repurchase Of Equity",
    "AllocatedShareBasedCompensationExpense": "Share Based Compensation Expense",
}

PER_SHARE_TAGS = {"EarningsPerShareBasic", "EarningsPerShareDiluted", "CommonStockDividendsPerShareDeclared",
                  "CommonStockDividendsPerShareCashPaid"}
SHARE_COUNT_TAGS = {"WeightedAverageNumberOfSharesOutstandingBasic", "WeightedAverageNumberOfDilutedSharesOutstanding",
                    "CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding"}
KEY_TAGS = {"Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "GrossProfit", "OperatingIncomeLoss",
            "NetIncomeLoss", "EarningsPerShareDiluted", "AssetsCurrent", "Assets", "LiabilitiesCurrent", "Liabilities",
            "LongTermDebt", "StockholdersEquity", "NetCashProvidedByUsedInOperatingActivities",
            "PaymentsToAcquirePropertyPlantAndEquipment"}
