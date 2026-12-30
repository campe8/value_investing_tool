"""Fotografia di un'azienda a una data ("point-in-time"), per backtest, Focus e analisi.

Tutto viene dal DB (nessuna chiamata ai fornitori). A una data x si usa solo ciò che era noto:
- bilanci standardizzati (`vit/bilanci.py`) pubblicati entro x: per ogni esercizio l'ultima versione
  pubblicata entro x (le correzioni successive non sono visibili);
- prezzo di chiusura dell'ultimo giorno di borsa entro x;
- dividendi staccati nei 12 mesi precedenti x.

I prezzi sono rettificati per gli split avvenuti dopo (fino a oggi), mentre i bilanci riportano il numero
di azioni valido alla pubblicazione: numero di azioni e valori per azione vengono riportati alla stessa
base dei prezzi usando gli split avvenuti dopo la pubblicazione. Se la valuta di bilancio è diversa da
quella di quotazione, i valori vengono convertiti con il cambio salvato nel DB.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Optional

from . import bilanci, db
from .models import CompanyData, YearData

NON_MONETARY = {"azioni_medie_base", "azioni_medie_diluite", "azioni_in_circolazione"}


class DataMissing(Exception):
    """L'azienda (o una parte dei suoi dati) non è nel DB: arriverà con un batch."""


@dataclass
class TickerHistory:
    ticker: str
    name: str
    sector: Optional[str]
    industry: Optional[str]
    country: Optional[str]
    currency: str                     # valuta di quotazione
    # fine esercizio -> versioni [(pubblicazione, campi standard)] in ordine di pubblicazione
    versions: dict[date, list[tuple[date, dict[str, float]]]]
    fy_ends: list[tuple[date, date]]  # (fine esercizio, prima pubblicazione), ordinati per fine
    price_dates: list[date]
    closes: list[float]
    adj_closes: list[float]
    dividends: list[tuple[date, float]]
    splits: list[tuple[date, float]]
    fx: float = 1.0           # valuta di bilancio -> valuta di quotazione
    share_ratio: float = 1.0  # azioni di bilancio -> azioni del titolo quotato (es. BRK-B)
    sources: set[str] = field(default_factory=set)

    # --- prezzi --------------------------------------------------------------
    def price_index(self, d: date) -> Optional[int]:
        i = bisect_right(self.price_dates, d)
        return i - 1 if i else None

    def close(self, d: date) -> Optional[float]:
        i = self.price_index(d)
        return self.closes[i] if i is not None else None

    def adj_close(self, d: date) -> Optional[float]:
        i = self.price_index(d)
        return self.adj_closes[i] if i is not None else None

    def split_factor_after(self, d: date) -> float:
        f = 1.0
        for sd, ratio in self.splits:
            if sd > d:
                f *= ratio
        return f

    # --- bilanci -------------------------------------------------------------
    def version_as_of(self, end: date, as_of: date) -> Optional[tuple[date, dict[str, float]]]:
        vs = self.versions.get(end) or []
        i = bisect_right([f for f, _ in vs], as_of)
        return vs[i - 1] if i else None

    def years_as_of(self, as_of: date, window_years: float) -> list[YearData]:
        start = as_of - timedelta(days=round(365.25 * window_years))
        years = []
        for end, first in self.fy_ends:
            if first > as_of or end <= start:
                continue
            hit = self.version_as_of(end, as_of)
            if hit is None:
                continue
            filed, values = hit
            k = self.split_factor_after(filed) * self.share_ratio
            v = {key: (x * k if key in NON_MONETARY else x * self.fx) for key, x in values.items()}
            y = _year_data(v, end)
            y.shares = _shares(y)
            if y.revenue is not None or y.net_income is not None:
                years.append(y)
        return years

    def snapshot(self, as_of: date, window_years: float = 5, max_price_age: int = 10) -> Optional[CompanyData]:
        """CompanyData come appariva a `as_of`, con i bilanci degli ultimi `window_years` anni."""
        i = self.price_index(as_of)
        if i is None or as_of - self.price_dates[i] > timedelta(days=max_price_age):
            return None  # non quotata (o non ancora) a quella data
        price = self.closes[i]
        years = self.years_as_of(as_of, window_years)
        if not years:
            return None
        shares = _shares(years[-1])
        if not shares:
            return None
        # Controllo di coerenza: una capitalizzazione inferiore all'utile annuo o a un decimo del
        # patrimonio netto indica azioni riferite a un'altra classe o dati errati.
        cap, last = shares * price, years[-1]
        if (last.net_income and cap < abs(last.net_income)) or (last.equity and cap < 0.1 * last.equity):
            return None
        year_ago = as_of - timedelta(days=365)
        dps = sum(v for d, v in self.dividends if year_ago < d <= as_of) or None
        return CompanyData(ticker=self.ticker, name=self.name, currency=self.currency, price=price,
                           shares_outstanding=shares, market_cap=cap,
                           sector=self.sector, industry=self.industry, country=self.country,
                           dividend_per_share=dps, years=years)

    def latest(self, window_years: float = 5) -> CompanyData:
        """Fotografia all'ultimo prezzo disponibile nel DB (pagina Analizza, screener)."""
        if not self.price_dates:
            raise DataMissing(f"{self.ticker}: storico prezzi non presente nel DB")
        co = self.snapshot(self.price_dates[-1], window_years, max_price_age=0)
        if co is None:
            raise DataMissing(f"{self.ticker}: bilanci insufficienti nel DB per l'analisi")
        return co


def _shares(y: YearData) -> Optional[float]:
    """Azioni in circolazione a fine esercizio; se il dato è incoerente con la media diluita
    (alcuni documenti XBRL lo riportano in migliaia) si usa la media diluita."""
    if y.shares and y.diluted_shares and not 0.5 < y.shares / y.diluted_shares < 2:
        return y.diluted_shares
    return y.shares or y.diluted_shares


# --- Voci dell'analisi ricavate dai dati SEC ---------------------------------

def _year_data(v: dict[str, float], end: date) -> YearData:
    """Voci dell'analisi dai campi standard (`vit/sec_standard.py`). Nel DB costi e uscite sono negativi
    (`sec_standard.NEGATIVE`); l'analisi li usa come importi positivi."""
    def cost(k):
        x = v.get(k)
        return None if x is None else -x

    pretax, interest = v.get("utile_ante_imposte"), cost("interessi_passivi")
    ebit = pretax + interest if pretax is not None and interest is not None else v.get("reddito_operativo")
    opcf, capex = v.get("flusso_operativo"), cost("capex")
    return YearData(
        year=(end - timedelta(days=7)).year,
        revenue=v.get("ricavi"), gross_profit=v.get("utile_lordo"), operating_income=v.get("reddito_operativo"),
        ebit=ebit, net_income=v.get("utile_netto"), interest_expense=interest, pretax_income=pretax,
        tax_provision=cost("imposte"), diluted_shares=v.get("azioni_medie_diluite"),
        total_assets=v.get("totale_attivo"), current_assets=v.get("attivo_corrente"),
        current_liabilities=v.get("passivo_corrente"), total_liabilities=v.get("totale_passivo"),
        total_debt=v.get("debito_totale"), cash=v.get("cassa_e_investimenti"), equity=v.get("patrimonio_netto"),
        goodwill_intangibles=v.get("avviamento_e_intangibili"), shares=v.get("azioni_in_circolazione"),
        operating_cf=opcf, capex=capex, fcf=opcf - capex if opcf is not None and capex is not None else None,
        dividends_paid=cost("dividendi_pagati"), buybacks=cost("riacquisti_azioni"), sbc=v.get("compensi_in_azioni"),
        d_and_a=v.get("ammortamenti"), operating_leases=v.get("leasing_operativi"),
    )


# --- Caricamento dal DB ------------------------------------------------------

def load(ticker: str) -> Optional[TickerHistory]:
    """Storico completo del titolo dal DB (bilanci standardizzati + prezzi). None se mancano i bilanci."""
    co = db.get_company(ticker)
    if co is None:
        return None
    rows = bilanci.versions(ticker)
    if not rows:
        return None
    versions: dict[date, list[tuple[date, dict[str, float]]]] = {}
    for r in rows:
        versions.setdefault(r.period_end, []).append((r.filed, r.values))
    prices = db.get_prices(ticker)
    quote_cur = co["currency"] or rows[-1].currency
    h = TickerHistory(
        ticker=ticker, name=co["name"] or ticker, sector=co["sector"], industry=co["industry"], country=co["country"],
        currency=quote_cur, versions=versions, fy_ends=[(e, vs[0][0]) for e, vs in sorted(versions.items())],
        price_dates=[p["date"] for p in prices], closes=[p["close"] for p in prices],
        adj_closes=[p["adj_close"] for p in prices],
        dividends=[(p["date"], p["dividend"]) for p in prices if p["dividend"]],
        splits=[(p["date"], p["split"]) for p in prices if p["split"]],
        sources={r.source for r in rows},
    )
    h.fx = _fx(rows[-1].currency, quote_cur)
    h.share_ratio = _share_ratio(h, co)
    return h


def _fx(src: str, dst: str) -> float:
    """Cambio dal DB (aggiornato dai batch). Senza cambio salvato i valori non sono confrontabili."""
    if not src or not dst or src.upper() == dst.upper():
        return 1.0
    saved = db.get_fx(f"{src.upper()}{dst.upper()}")
    if saved is None:
        raise DataMissing(f"Cambio {src}/{dst} non presente nel DB")
    return saved[0]


def company(ticker: str, window_years: float = 5) -> CompanyData:
    """Fotografia attuale dell'azienda, solo dal DB. DataMissing se l'azienda o i suoi dati non ci sono."""
    t = ticker.strip().upper()
    h = load(t)
    if h is None:
        raise DataMissing(f"{t}: non è nel database")
    return h.latest(window_years)


def _share_ratio(h: TickerHistory, co: dict) -> float:
    """Le azioni SEC possono riferirsi a un'altra classe rispetto al titolo quotato (es. Berkshire
    riporta azioni equivalenti di classe A, il ticker BRK-B quota la classe B): si confronta
    l'ultimo dato SEC con il numero di azioni implicito nella capitalizzazione di Yahoo."""
    yahoo = co.get("shares_outstanding")
    if not yahoo or not h.fy_ends:
        return 1.0
    years = h.years_as_of(date.today(), 2)
    sec = _shares(years[-1]) if years else None
    if not sec:
        return 1.0
    ratio = yahoo / sec
    return 1.0 if 0.5 < ratio < 2 else ratio
