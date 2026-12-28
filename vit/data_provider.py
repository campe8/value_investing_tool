"""Fonte Yahoo Finance (yfinance): download di quotazioni, bilanci, storico prezzi e cambi.

Usato SOLO dai processi batch (`vit/batch.py`): il backend non chiama mai Yahoo e legge tutto dal DB.
- `refresh_company()`: anagrafica e quotazione in `companies`, bilanci completi nelle tabelle di appoggio
  `yahoo_*` (poi standardizzati da `vit/bilanci.py`);
- `update_prices()`: storico prezzi (incrementale);
- `refresh_fx()`: tassi di cambio.
Ogni dato ha una scadenza (TTL): il batch riscarica solo ciò che è scaduto.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from . import db
from .db import column_name

log = logging.getLogger(__name__)

QUOTE_TTL = timedelta(days=1)          # prezzo, capitalizzazione, dividendo
FUNDAMENTALS_TTL = timedelta(days=7)   # bilanci annuali
PRICES_TTL = timedelta(days=1)         # storico prezzi
FX_TTL = timedelta(hours=20)
# Aggiornamento incrementale dello storico: si riscaricano gli ultimi giorni già salvati
# per verificare che Yahoo non abbia ricalcolato la serie (dividendi, split).
PRICES_OVERLAP_DAYS = 10
PRICES_TOLERANCE = 1e-4

# Valute quotate in sottounità (es. pence): (valuta reale, divisore)
SUBUNIT_CURRENCIES = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ILA": ("ILS", 100), "ZAc": ("ZAR", 100)}

# Metodi yfinance -> tabella di appoggio del DB
STATEMENT_SOURCES = {
    "yahoo_conto_economico": "get_income_stmt",
    "yahoo_stato_patrimoniale": "get_balance_sheet",
    "yahoo_cash_flow": "get_cashflow",
}
# Un anno è valido solo se il conto economico ha almeno una di queste voci
# (yfinance a volte aggiunge una colonna quasi vuota)
_YEAR_REQUIRED = [column_name(k) for k in ("TotalRevenue", "OperatingRevenue",
                                           "NetIncomeCommonStockholders", "NetIncome")]


class DataError(Exception):
    pass


def _clean(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(f) or math.isinf(f) else f


def _is_monetary(col: str) -> bool:
    """Le voci in valuta (non numero di azioni né aliquote) vanno riscalate con la valuta."""
    return "shares" not in col and col != "tax_rate_for_calcs"


def _is_stale(ts: Optional[datetime], ttl: timedelta) -> bool:
    return ts is None or datetime.now(timezone.utc) - ts > ttl


def _normalize_currency(cur: Optional[str]) -> tuple[str, float]:
    """(valuta principale, divisore) – es. GBp -> (GBP, 100)."""
    if cur in SUBUNIT_CURRENCIES:
        return SUBUNIT_CURRENCIES[cur]
    return (cur or "USD"), 1.0


# --- Download dal fornitore --------------------------------------------------

def _download_fx(src: str, dst: str) -> float:
    import yfinance as yf

    try:
        hist = yf.Ticker(f"{src}{dst}=X").history(period="5d")
    except Exception as e:
        raise DataError(f"Tasso di cambio {src}/{dst} non disponibile: {e}") from e
    if hist is None or hist.empty:
        raise DataError(f"Tasso di cambio {src}/{dst} non disponibile")
    return float(hist["Close"].dropna().iloc[-1])


def _download_prices(ticker: str, start: Optional[date] = None) -> list[dict]:
    """Storico giornaliero da `start` (None = tutta la storia), nella valuta principale."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    try:
        h = (t.history(start=start.isoformat(), auto_adjust=False, actions=True) if start
             else t.history(period="max", auto_adjust=False, actions=True))
        currency = (t.history_metadata or {}).get("currency")
    except Exception as e:
        raise DataError(f"Storico prezzi di {ticker} non disponibile: {e}") from e
    if h is None or h.empty:
        if start:
            return []
        raise DataError(f"Storico prezzi di {ticker} non disponibile")
    _, div = _normalize_currency(currency)
    rows = []
    for ts, r in h.iterrows():
        g = lambda col: _clean(r.get(col))
        money = lambda col: (v / div if (v := g(col)) is not None else None)
        vol, dividend, split = g("Volume"), g("Dividends"), g("Stock Splits")
        rows.append({
            "date": ts.date(), "open": money("Open"), "high": money("High"), "low": money("Low"),
            "close": money("Close"), "adj_close": money("Adj Close"),
            "volume": int(vol) if vol is not None else None,
            "dividend": dividend / div if dividend else None, "split": split or None,
        })
    return rows


def _parse_statement(df) -> dict[int, dict]:
    """DataFrame yfinance (voci x date) -> {anno: {colonna: valore, "period_end": data di fine esercizio}}."""
    out: dict[int, dict] = {}
    if df is None or getattr(df, "empty", True):
        return out
    for col in df.columns:
        year = int(getattr(col, "year", 0) or 0)
        if not year:
            continue
        row = out.setdefault(year, {"period_end": col.date() if hasattr(col, "date") else None})
        for key in df.index:
            name = column_name(str(key))
            if name and name not in row:
                val = _clean(df.at[key, col])
                if val is not None:
                    row[name] = val
    return out


def _download(ticker: str, with_statements: bool) -> tuple[dict, Optional[dict]]:
    """Scarica quotazione e (opzionalmente) bilanci completi, nella valuta di bilancio."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    try:
        info = t.info or {}
    except Exception as e:  # yfinance solleva eccezioni eterogenee
        raise DataError(f"Impossibile scaricare i dati di {ticker}: {e}") from e

    price = _clean(info.get("currentPrice") or info.get("regularMarketPrice") or info.get("previousClose"))
    if price is None:
        raise DataError(f"Ticker {ticker} non trovato o senza prezzo")

    currency, div = _normalize_currency(info.get("currency"))
    price /= div
    # Nota: Yahoo riporta il market cap già nella valuta principale (es. GBP, non pence)
    market_cap = _clean(info.get("marketCap"))

    # Azioni "implicite" = capitalizzazione / prezzo: gestisce correttamente ADR e
    # classi multiple (es. BRK-B), dove sharesOutstanding non è confrontabile col prezzo.
    shares = _clean(info.get("sharesOutstanding"))
    if market_cap and price:
        implied = market_cap / price
        # Protezione da incoerenze di unità (pence/sterline ecc.): se l'implicito differisce
        # di ~100x dal dato ufficiale, si usa il dato ufficiale.
        if not shares or 0.2 < implied / shares < 5:
            shares = implied
    if shares and price:
        market_cap = shares * price

    fin_currency, fin_div = _normalize_currency(info.get("financialCurrency") or info.get("currency"))
    quote = {
        "name": info.get("longName") or info.get("shortName") or ticker,
        "sector": info.get("sector"),
        "industry": info.get("industry"),
        "country": info.get("country"),
        "currency": currency,
        "financial_currency": fin_currency,
        "price": price,
        "market_cap": market_cap,
        "shares_outstanding": shares,
        "dividend_per_share": _clean(info.get("dividendRate")),
    }
    if not with_statements:
        return quote, None

    try:
        statements = {table: _parse_statement(getattr(t, method)(pretty=False))
                      for table, method in STATEMENT_SOURCES.items()}
    except Exception as e:
        raise DataError(f"Bilanci di {ticker} non disponibili: {e}") from e

    income = statements["yahoo_conto_economico"]
    valid = {y for y, v in income.items() if any(v.get(k) is not None for k in _YEAR_REQUIRED)}
    statements = {table: {y: v for y, v in years.items() if y in valid} for table, years in statements.items()}
    if fin_div != 1:
        statements = {table: {y: {k: (x / fin_div if k != "period_end" and _is_monetary(k) else x) for k, x in v.items()}
                              for y, v in years.items()} for table, years in statements.items()}
    return quote, statements


# --- API per i batch --------------------------------------------------------

def refresh_fx(pairs: set[tuple[str, str]], force: bool = False) -> int:
    """Aggiorna i tassi di cambio scaduti. Restituisce quanti ne ha scaricati."""
    n = 0
    for src, dst in pairs:
        pair = f"{src.upper()}{dst.upper()}"
        saved = db.get_fx(pair)
        if not force and saved and not _is_stale(saved[1], FX_TTL):
            continue
        db.save_fx(pair, _download_fx(src, dst))
        n += 1
    return n


def refresh_company(ticker: str, force: bool = False) -> str:
    """Quotazione (ogni giorno) e bilanci Yahoo (ogni settimana) se scaduti.
    Restituisce "bilanci", "quotazione" o "invariato"."""
    ticker = ticker.strip().upper()
    if not ticker:
        raise DataError("Ticker vuoto")
    row = db.get_company(ticker)
    need_fund = force or row is None or _is_stale(row["fundamentals_updated_at"], FUNDAMENTALS_TTL)
    need_quote = need_fund or _is_stale(row["quote_updated_at"], QUOTE_TTL)
    if not need_quote:
        return "invariato"
    quote, statements = _download(ticker, with_statements=need_fund)
    db.save_company(ticker, quote, statements)
    return "bilanci" if need_fund else "quotazione"


def _same(a: Optional[float], b: Optional[float]) -> bool:
    if a is None or b is None:
        return a is b
    return abs(a - b) <= PRICES_TOLERANCE * max(abs(a), abs(b), 1e-9)


def update_prices(ticker: str, force: bool = False) -> str:
    """Aggiorna lo storico prezzi nel DB. Ritorna "full", "incremental" o "unchanged".

    Incrementale: si scaricano solo i giorni dall'ultimo salvato (meno un margine). Se nel
    margine i prezzi differiscono, o sono arrivati dividendi/split, Yahoo ha ricalcolato
    la serie rettificata e lo storico viene riscaricato per intero.
    """
    ticker = ticker.strip().upper()
    row = db.get_company(ticker)
    if row is None:  # lo storico richiede l'anagrafica del titolo
        refresh_company(ticker)
        row = db.get_company(ticker)
    if not force and not _is_stale(row.get("prices_updated_at"), PRICES_TTL):
        return "unchanged"

    last = None if force else db.last_price_date(ticker)
    if last is not None:
        start = last - timedelta(days=PRICES_OVERLAP_DAYS)
        new = _download_prices(ticker, start)
        saved = {r["date"]: r for r in db.get_prices(ticker, start=start)}
        # L'ultimo giorno salvato può essere una seduta ancora in corso: non si confronta
        overlap_ok = all(_same(r["close"], saved[r["date"]]["close"])
                         and _same(r["adj_close"], saved[r["date"]]["adj_close"])
                         for r in new if r["date"] in saved and r["date"] < last)
        new_actions = any((r["dividend"] or r["split"])
                          and (r["date"] not in saved or not _same(r["dividend"], saved[r["date"]]["dividend"])
                               or not _same(r["split"], saved[r["date"]]["split"]))
                          for r in new)
        if overlap_ok and not new_actions:
            db.save_prices(ticker, new, full=False)
            return "incremental"
        log.info("Storico di %s ricalcolato da Yahoo: riscarico tutto", ticker)
    db.save_prices(ticker, _download_prices(ticker), full=True)
    return "full"
