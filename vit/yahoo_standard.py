"""Regole per portare i bilanci Yahoo Finance negli stessi campi standard dei bilanci SEC
(`vit/sec_standard.py`). Le voci sono le colonne delle tabelle di appoggio `yahoo_*` (nomi Yahoo in
snake_case, segni originali). I segni si uniformano in `sec_standard.standardize`, uguale per tutte le fonti:
costi e uscite di cassa vengono salvati negativi.

Per i campi senza una voce Yahoo equivalente (es. leasing operativi) la regola manca e il campo resta vuoto.
"""
from __future__ import annotations

from .sec_standard import Diff, Sum

RULES: dict[str, tuple] = {
    # Conto economico
    "ricavi": ("total_revenue", "operating_revenue"),
    "costo_venduto": ("cost_of_revenue", "reconciled_cost_of_revenue"),
    "utile_lordo": ("gross_profit", Diff("@ricavi", "@costo_venduto")),
    "spese_generali": ("selling_general_and_administration",),
    "ricerca_sviluppo": ("research_and_development",),
    "costi_operativi_totali": ("total_expenses",),
    "interessi_passivi": ("interest_expense", "interest_expense_non_operating"),
    "utile_ante_imposte": ("pretax_income",),
    "reddito_operativo": ("operating_income", "total_operating_income_as_reported", "ebit"),
    "imposte": ("tax_provision",),
    "utile_netto": ("net_income_common_stockholders", "net_income"),
    "utile_per_azione_base": ("basic_eps",),
    "utile_per_azione_diluito": ("diluted_eps",),
    "azioni_medie_base": ("basic_average_shares",),
    "azioni_medie_diluite": ("diluted_average_shares", "basic_average_shares"),
    # Stato patrimoniale
    "cassa": ("cash_and_cash_equivalents",),
    "investimenti_breve": ("other_short_term_investments",),
    "cassa_e_investimenti": ("cash_cash_equivalents_and_short_term_investments", Sum("@cassa", "@investimenti_breve")),
    "crediti_commerciali": ("accounts_receivable", "receivables"),
    "rimanenze": ("inventory",),
    "attivo_corrente": ("current_assets",),
    "immobilizzazioni_materiali": ("net_ppe",),
    "avviamento": ("goodwill",),
    "altri_intangibili": ("other_intangible_assets",),
    "avviamento_e_intangibili": ("goodwill_and_other_intangible_assets", Sum("@avviamento", "@altri_intangibili")),
    "totale_attivo": ("total_assets",),
    "debiti_fornitori": ("accounts_payable",),
    "debito_breve": ("current_debt",),
    "passivo_corrente": ("current_liabilities",),
    "debito_lungo": ("long_term_debt",),
    # Come per la SEC, solo debito finanziario: TotalDebt di Yahoo include spesso i leasing
    "debito_totale": (Sum("@debito_breve", "@debito_lungo"), "total_debt"),
    "totale_passivo": ("total_liabilities_net_minority_interest",),
    "patrimonio_netto": ("stockholders_equity", "common_stock_equity"),
    "interessi_terzi": ("minority_interest",),
    "utili_trattenuti": ("retained_earnings",),
    "azioni_in_circolazione": ("ordinary_shares_number", "share_issued"),
    # Cash flow
    "utile_netto_cf": ("net_income_from_continuing_operations", "@utile_netto"),
    "flusso_operativo": ("operating_cash_flow", "cash_flow_from_continuing_operating_activities"),
    "ammortamenti": ("depreciation_and_amortization", "depreciation_amortization_depletion"),
    "compensi_in_azioni": ("stock_based_compensation",),
    "capex": ("capital_expenditure", "purchase_of_ppe"),
    "acquisizioni": ("purchase_of_business",),
    "flusso_investimenti": ("investing_cash_flow", "cash_flow_from_continuing_investing_activities"),
    "emissione_debito": ("issuance_of_debt", "long_term_debt_issuance"),
    "rimborso_debito": ("repayment_of_debt", "long_term_debt_payments"),
    "dividendi_pagati": ("cash_dividends_paid", "common_stock_dividend_paid"),
    "riacquisti_azioni": ("repurchase_of_capital_stock", "common_stock_payments"),
    "flusso_finanziamenti": ("financing_cash_flow", "cash_flow_from_continuing_financing_activities"),
    "interessi_pagati": ("interest_paid_supplemental_data",),
    "imposte_pagate": ("income_tax_paid_supplemental_data",),
    "free_cash_flow": (Diff("@flusso_operativo", "@capex"),),
}


def columns_used() -> set[str]:
    out: set[str] = set()

    def walk(r):
        if isinstance(r, str):
            if not r.startswith("@"):
                out.add(r)
        elif isinstance(r, Sum):
            for p in r.parts:
                walk(p)
        elif isinstance(r, Diff):
            walk(r.a)
            walk(r.b)

    for rules in RULES.values():
        for r in rules:
            walk(r)
    return out
