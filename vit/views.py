"""Dati impaginati per le viste dell'interfaccia (bilancio per sezione)."""
from __future__ import annotations

import re

from . import db, statement_fields

SECTIONS = [
    ("conto_economico", "Conto economico", statement_fields.CONTO_ECONOMICO),
    ("stato_patrimoniale", "Stato patrimoniale", statement_fields.STATO_PATRIMONIALE),
    ("cash_flow", "Cash flow", statement_fields.CASH_FLOW),
]

# Voci principali, evidenziate nella tabella
KEY_ITEMS = {
    "total_revenue", "gross_profit", "operating_income", "ebitda", "ebit", "pretax_income", "net_income",
    "net_income_common_stockholders", "diluted_eps", "total_assets", "current_assets", "total_non_current_assets",
    "current_liabilities", "total_liabilities_net_minority_interest", "stockholders_equity", "total_debt",
    "net_debt", "working_capital", "operating_cash_flow", "investing_cash_flow", "financing_cash_flow",
    "capital_expenditure", "free_cash_flow", "end_cash_position",
}


# Chiavi Yahoo che la regola automatica spezzerebbe male
LABEL_OVERRIDES = {
    "OtherGandA": "Other G&A",
    "DilutedNIAvailtoComStockholders": "Diluted NI Available to Common Stockholders",
    "RestructuringAndMergernAcquisition": "Restructuring And Merger And Acquisition",
}


def label_for(key: str) -> str:
    """`NetPPEPurchaseAndSale` -> `Net PPE Purchase And Sale` (come su Yahoo Finance)."""
    if key in LABEL_OVERRIDES:
        return LABEL_OVERRIDES[key]
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", key)


def kind_for(col: str) -> str:
    """Tipo della voce: money (in milioni), per_share (valuta per azione), shares (milioni di azioni), pct."""
    tokens = col.split("_")
    if col == "tax_rate_for_calcs":
        return "pct"
    if "shares" in tokens or "share" in tokens:
        return "shares"
    if "eps" in tokens or col == "dividend_per_share":
        return "per_share"
    if tokens[0] in ("basic", "diluted") and col != "diluted_ni_availto_com_stockholders":
        return "per_share"  # componenti dell'utile per azione (Diluted Extraordinary, ...)
    return "money"


_CATALOGUE = {table: [(db.column_name(k), label_for(k)) for k in keys] for table, _, keys in SECTIONS}


def statements_view(ticker: str) -> dict:
    """Bilancio completo per sezione; solo le voci con almeno un valore, nell'ordine di Yahoo."""
    stored = db.get_statements(ticker)
    years = sorted({y for rows in stored.values() for y in rows})  # dal più vecchio (sx) al più recente (dx)
    sections = []
    for table, title, _ in SECTIONS:
        data = stored.get(table, {})
        present = {c for row in data.values() for c in row}
        known = [(c, lbl) for c, lbl in _CATALOGUE[table] if c in present]
        extra = sorted(present - {c for c, _ in known})  # voci non a catalogo (aggiunte da Yahoo)
        items = known + [(c, c.replace("_", " ").title()) for c in extra]
        sections.append({
            "id": table,
            "title": title,
            "rows": [{"key": c, "label": lbl, "kind": kind_for(c), "key_item": c in KEY_ITEMS,
                      "values": {str(y): data.get(y, {}).get(c) for y in years}} for c, lbl in items],
        })
    return {"years": years, "sections": sections}


def companies() -> list[dict]:
    with db._conn() as c:
        return c.execute("SELECT ticker, name, sector, currency, financial_currency FROM companies "
                         "ORDER BY ticker").fetchall()
