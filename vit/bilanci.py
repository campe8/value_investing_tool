"""Bilanci standardizzati: le tre tabelle `conto_economico`, `stato_patrimoniale`, `cash_flow`.

Sono l'unica fonte di bilanci per il backend (analisi, screener, strategie, backtest, Focus, pagina
Bilancio). Hanno gli stessi campi (`vit/sec_standard.py`) per tutte le aziende, qualunque sia la fonte,
e vengono scritte solo dai processi batch (`vit/batch.py`), a partire dai dati grezzi dei fornitori
salvati nelle tabelle di appoggio:

- SEC EDGAR: `fatti_sec` (voci US-GAAP con data di deposito);
- Yahoo Finance: `yahoo_conto_economico`, `yahoo_stato_patrimoniale`, `yahoo_cash_flow`.

Una riga = un esercizio (`period_end`) come era noto a una data (`filed`, data di pubblicazione). Se un
bilancio viene poi corretto o riesposto si aggiunge una versione con una data successiva: i backtest
usano a ogni data solo le versioni già pubblicate. Per ogni azienda si usa una sola fonte, la prima
disponibile in ordine di priorità (`SOURCES`). Una nuova fonte = una nuova funzione `_from_<fonte>` che
produce versioni con gli stessi campi.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Optional

from . import db, sec_standard, yahoo_standard

SECTIONS = {table: [f.key for f in fields] for table, (_title, fields) in sec_standard.SECTIONS.items()}
TABLES = list(SECTIONS)
SOURCES = ("sec", "yahoo")  # priorità: la prima fonte con dati vince
SOURCE_LABELS = {"sec": "SEC EDGAR", "yahoo": "Yahoo Finance"}
YAHOO_DELAY = timedelta(days=90)  # Yahoo non dà la data di pubblicazione: si ipotizza fine esercizio + 90 giorni

SCHEMA = "\n".join(f"""
CREATE TABLE IF NOT EXISTS {table} (
    ticker      TEXT NOT NULL REFERENCES companies(ticker) ON DELETE CASCADE,
    period_end  DATE NOT NULL,     -- fine dell'esercizio
    filed       DATE NOT NULL,     -- data in cui questa versione era pubblica
    fiscal_year INTEGER NOT NULL,
    source      TEXT NOT NULL,     -- sec | yahoo
    currency    TEXT NOT NULL,     -- valuta di bilancio
    {", ".join(f"{k} DOUBLE PRECISION" for k in keys)},
    fonti       JSONB,             -- voce o regola usata per ogni campo
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, period_end, filed)
);""" for table, keys in SECTIONS.items()) + """
-- Impaginazione dei prospetti (titoli dei gruppi, voci, ordine): la pagina Bilancio la mostra così com'è
CREATE TABLE IF NOT EXISTS voci_bilancio (
    sezione    TEXT NOT NULL,      -- conto_economico | stato_patrimoniale | cash_flow
    ordine     INTEGER NOT NULL,
    ruolo      TEXT NOT NULL,      -- gruppo | sottogruppo | voce | di_cui | altre | subtotale | totale | aggiuntiva
    campo      TEXT,               -- colonna della tabella della sezione (vuota per i titoli)
    etichetta  TEXT NOT NULL,
    tipo       TEXT,               -- money | shares | per_share
    nota       TEXT,
    principale BOOLEAN NOT NULL DEFAULT false,
    PRIMARY KEY (sezione, ordine)
);"""


# --- Fonte SEC --------------------------------------------------------------------------------

MONEY, SHARES = "USD", "shares"
ANNUAL_DAYS = (350, 380)  # durata di un esercizio (anche 52/53 settimane)
# Voci di durata usate per riconoscere gli esercizi annuali
ANCHOR_TAGS = ("NetIncomeLoss", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
               "NetCashProvidedByUsedInOperatingActivities", "ProfitLoss", "SalesRevenueNet")
SHARE_TAGS = {"WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic",
              "CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding"}
SHARE_FIELDS = {"azioni_medie_base", "azioni_medie_diluite", "azioni_in_circolazione"}
PER_SHARE_FIELDS = {"utile_per_azione_base", "utile_per_azione_diluito", "dividendo_per_azione"}


@dataclass
class _Versions:
    """Versioni di un valore (stessa voce e periodo) in ordine di deposito."""
    filed: list[date] = field(default_factory=list)
    values: list[float] = field(default_factory=list)

    def as_of(self, d: date) -> Optional[tuple[float, date]]:
        i = bisect_right(self.filed, d)
        return (self.values[i - 1], self.filed[i - 1]) if i else None


@dataclass
class Version:
    period_end: date
    filed: date
    source: str
    currency: str
    values: dict[str, float]
    fonti: dict[str, str]


def _sec_facts(facts: list[dict]):
    """Fatti SEC -> (valori annuali, valori puntuali, prima pubblicazione di ogni esercizio)."""
    annual: dict[tuple[str, date], _Versions] = {}
    instant: dict[tuple[str, date], _Versions] = {}
    fy_first: dict[date, date] = {}
    for f in facts:  # ordinati per voce, fine periodo, deposito
        unit, tag = f["unit"], f["tag"]
        if unit not in (MONEY, SHARES, f"{MONEY}/{SHARES}"):
            continue  # valute diverse dal dollaro: non gestite
        if f["start_date"] is None:
            target = instant
        else:
            days = (f["end_date"] - f["start_date"]).days
            if not ANNUAL_DAYS[0] <= days <= ANNUAL_DAYS[1]:
                continue  # trimestri e periodi parziali
            target = annual
            if tag in ANCHOR_TAGS:
                e = f["end_date"]
                fy_first[e] = min(fy_first.get(e, f["filed"]), f["filed"])
        v = target.setdefault((tag, f["end_date"]), _Versions())
        if v.filed and v.filed[-1] == f["filed"]:
            v.values[-1] = f["value"]  # stesso giorno: vale l'ultimo
        else:
            v.filed.append(f["filed"])
            v.values.append(f["value"])
    return annual, instant, fy_first


def _from_sec(ticker: str, splits: list[tuple[date, float]]) -> list[Version]:
    """Una versione per ogni data in cui i dati di un esercizio sono cambiati (bilancio originale,
    riesposizioni negli anni successivi, correzioni). Il numero di azioni di un valore depositato prima
    di uno split viene riportato alla base della data della versione."""
    facts = db.get_sec_facts(ticker)
    if not facts:
        return []
    annual, instant, fy_first = _sec_facts(facts)
    by_end: dict[date, set[date]] = {}
    for store in (annual, instant):
        for (_tag, end), v in store.items():
            if end in fy_first:
                by_end.setdefault(end, set()).update(d for d in v.filed if d >= fy_first[end])

    def split_between(a: date, b: date) -> float:
        f = 1.0
        for d, ratio in splits:
            if a < d <= b:
                f *= ratio
        return f

    out: list[Version] = []
    for end, first in sorted(fy_first.items()):
        previous = None
        for filed in sorted(by_end.get(end, {first})):
            def g(tag: str, end=end, filed=filed) -> Optional[float]:
                v = annual.get((tag, end)) or instant.get((tag, end))
                hit = v.as_of(filed) if v else None
                if hit is None:
                    return None
                value, value_filed = hit
                return value * split_between(value_filed, filed) if tag in SHARE_TAGS else value

            values, fonti = sec_standard.standardize(g)
            if values.get("ricavi") is None and values.get("utile_netto") is None:
                continue
            if values == previous:
                continue  # niente di nuovo in questo deposito
            previous = values
            out.append(Version(end, filed, "sec", MONEY, values, fonti))
    return out


# --- Fonte Yahoo Finance ----------------------------------------------------------------------

def _from_yahoo(ticker: str, currency: Optional[str]) -> list[Version]:
    raw = db.get_yahoo_statements(ticker)  # {tabella: {anno: {voce: valore}}}, con period_end
    years = sorted({y for rows in raw.values() for y in rows})
    out = []
    for y in years:
        row: dict = {}
        for rows in raw.values():
            row.update(rows.get(y, {}))
        end = row.pop("period_end", None) or date(y, 12, 31)
        values, fonti = sec_standard.standardize(lambda c, r=row: r.get(c), yahoo_standard.RULES)
        if values.get("ricavi") is None and values.get("utile_netto") is None:
            continue
        out.append(Version(end, end + YAHOO_DELAY, "yahoo", currency or "USD", values, fonti))
    return out


# --- Scrittura (solo batch) e lettura ---------------------------------------------------------

def build(ticker: str) -> list[Version]:
    """Versioni standardizzate dell'azienda dalla prima fonte con dati (letture solo dal DB)."""
    co = db.get_company(ticker)
    if co is None:
        return []
    for src in SOURCES:
        if src == "sec":
            prices = db.get_prices(ticker)
            versions = _from_sec(ticker, [(p["date"], p["split"]) for p in prices if p["split"]])
        else:
            versions = _from_yahoo(ticker, co.get("financial_currency") or co.get("currency"))
        if versions:
            return versions
    return []


def rebuild(ticker: str) -> tuple[Optional[str], int]:
    """Ricalcola le tre tabelle standard dell'azienda. Restituisce (fonte usata, numero di versioni)."""
    versions = build(ticker)
    db.save_standard(ticker, [
        {"period_end": v.period_end, "filed": v.filed, "fiscal_year": (v.period_end - timedelta(days=7)).year,
         "source": v.source, "currency": v.currency, "values": v.values, "fonti": v.fonti} for v in versions])
    return (versions[0].source if versions else None), len(versions)


def save_catalogue() -> None:
    """Riscrive `voci_bilancio` dal catalogo dei campi (batch e migrazione dello schema)."""
    db.save_catalogue(sec_standard.catalogue())


def versions(ticker: str) -> list[Version]:
    """Tutte le versioni dalle tabelle standard, ordinate per fine esercizio e pubblicazione."""
    return [Version(r["period_end"], r["filed"], r["source"], r["currency"], r["values"], r["fonti"])
            for r in db.get_standard(ticker)]


def latest(ticker: str) -> list[Version]:
    """Ultima versione di ogni esercizio (il bilancio come è noto oggi)."""
    last: dict[date, Version] = {}
    for v in versions(ticker):
        last[v.period_end] = v
    return [last[e] for e in sorted(last)]
