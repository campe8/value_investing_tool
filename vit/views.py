"""Dati impaginati per le viste dell'interfaccia (bilancio per sezione)."""
from __future__ import annotations

import re
from datetime import timedelta

from . import bilanci, db, sec_fields, sec_standard, statement_fields

SECTIONS = [  # voci Yahoo originali (tabelle di appoggio)
    ("yahoo_conto_economico", "Conto economico", statement_fields.CONTO_ECONOMICO),
    ("yahoo_stato_patrimoniale", "Stato patrimoniale", statement_fields.STATO_PATRIMONIALE),
    ("yahoo_cash_flow", "Cash flow", statement_fields.CASH_FLOW),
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


_SEC_TITLES = {"sec_conto_economico": "Conto economico", "sec_stato_patrimoniale": "Stato patrimoniale",
               "sec_cash_flow": "Cash flow"}


def _sec_kind(tag: str) -> str:
    if tag in sec_fields.PER_SHARE_TAGS:
        return "per_share"
    return "shares" if tag in sec_fields.SHARE_COUNT_TAGS else "money"


def _build(stored: dict, catalogue: dict[str, list[tuple[str, str, str, bool]]], titles: dict[str, str]) -> dict:
    """Sezioni con le sole voci valorizzate, anni dal più vecchio (sx) al più recente (dx)."""
    years = sorted({y for rows in stored.values() for y in rows})
    sections = []
    for table, title in titles.items():
        data = stored.get(table, {})
        present = {c for row in data.values() for c in row}
        known = [item for item in catalogue[table] if item[0] in present]
        extra = sorted(present - {item[0] for item in known})  # voci fuori catalogo (aggiunte dal fornitore)
        items = known + [(c, c.replace("_", " ").title(), kind_for(c), False) for c in extra]
        sections.append({
            "id": table, "title": title,
            "rows": [{"key": c, "label": lbl, "kind": kind, "key_item": key,
                      "values": {str(y): data.get(y, {}).get(c) for y in years}} for c, lbl, kind, key in items],
        })
    return {"years": years, "sections": sections}


_YAHOO_CATALOGUE = {t: [(c, lbl, kind_for(c), c in KEY_ITEMS) for c, lbl in items] for t, items in _CATALOGUE.items()}
_SEC_CATALOGUE = {view: [(db.column_name(t), sec_fields.SEC_LABELS.get(t) or label_for(t), _sec_kind(t), t in sec_fields.KEY_TAGS)
                       for t in tags]
                  for view, tags in sec_fields.SEC_SECTIONS.items()}


def _standard_view(ticker: str) -> dict:
    """Bilancio standardizzato (le tabelle usate dai motori): ultima versione di ogni esercizio, con la
    voce o regola della fonte da cui viene ogni valore."""
    vs = bilanci.latest(ticker)
    years = [(v.period_end - timedelta(days=7)).year for v in vs]
    by_year = dict(zip(years, vs))
    sections = []
    for sid, (title, fields) in sec_standard.SECTIONS.items():
        rows = []
        for f in fields:
            values = {str(y): v.values.get(f.key) for y, v in by_year.items()}
            if all(x is None for x in values.values()):
                continue
            rows.append({"key": f.key, "label": f.label, "kind": f.kind, "key_item": f.key_item, "note": f.note,
                         "values": values,
                         "sources": {str(y): (f"{bilanci.SOURCE_LABELS.get(v.source, v.source)}: {v.fonti[f.key]}"
                                              if f.key in v.fonti else None) for y, v in by_year.items()}})
        sections.append({"id": sid, "title": title, "rows": rows})
    origin = sorted({bilanci.SOURCE_LABELS.get(v.source, v.source) for v in vs})
    return {"years": sorted(by_year), "sections": sections, "origin": origin,
            "currency": vs[-1].currency if vs else None}


def statements_view(ticker: str, source: str = "standard") -> dict:
    """Bilancio per sezione. `source`: "standard" (campi standard), "sec_voci" (voci US-GAAP originali) o
    "yahoo" (voci Yahoo originali, ultimi 4-5 anni)."""
    if source == "standard":
        return _standard_view(ticker)
    if source == "sec_voci":
        return _build(db.get_sec_statements(ticker), _SEC_CATALOGUE, _SEC_TITLES)
    return _build(db.get_yahoo_statements(ticker, with_period_end=False), _YAHOO_CATALOGUE,
                  {t: title for t, title, _ in SECTIONS})


def companies() -> list[dict]:
    with db._conn() as c:
        return c.execute("SELECT ticker, name, sector, currency, financial_currency FROM companies "
                         "WHERE NOT historical_only ORDER BY ticker").fetchall()
