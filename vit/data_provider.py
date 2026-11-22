"""Recupero dati da Yahoo Finance (yfinance), salvati nella base dati PostgreSQL.

Il resto dell'applicazione usa solo `get_company()` e `fx_rate()`. Il flusso è:
1. si legge il titolo dal DB (`vit/db.py`);
2. se la quotazione o i bilanci sono scaduti si riscarica solo ciò che serve;
3. se Yahoo non risponde si usano gli ultimi dati salvati.

Nel DB i bilanci sono completi (tutte le voci Yahoo, segni originali); qui vengono
ricavate le sole voci usate dall'analisi (`YearData`).

Per passare in futuro a un fornitore a pagamento basta reimplementare `_download()`
e `_download_fx()`.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db
from .db import column_name
from .models import CompanyData, YearData

log = logging.getLogger(__name__)

QUOTE_TTL = timedelta(days=1)          # prezzo, capitalizzazione, dividendo
FUNDAMENTALS_TTL = timedelta(days=30)  # bilanci annuali
FX_TTL = timedelta(hours=6)

# Valute quotate in sottounità (es. pence): (valuta reale, divisore)
SUBUNIT_CURRENCIES = {"GBp": ("GBP", 100), "GBX": ("GBP", 100), "ILA": ("ILS", 100), "ZAc": ("ZAR", 100)}

# Metodi yfinance -> tabella del DB
STATEMENT_SOURCES = {
    "conto_economico": "get_income_stmt",
    "stato_patrimoniale": "get_balance_sheet",
    "cash_flow": "get_cashflow",
}

# Voci usate dall'analisi: campo YearData -> (tabella, voci Yahoo in ordine di preferenza)
_FIELD_SOURCES = {
    "conto_economico": {
        "revenue": ["TotalRevenue", "OperatingRevenue"],
        "gross_profit": ["GrossProfit"],
        "operating_income": ["OperatingIncome", "TotalOperatingIncomeAsReported", "EBIT"],
        "ebit": ["EBIT", "OperatingIncome"],
        "net_income": ["NetIncomeCommonStockholders", "NetIncome"],
        "interest_expense": ["InterestExpense", "InterestExpenseNonOperating"],
        "pretax_income": ["PretaxIncome"],
        "tax_provision": ["TaxProvision"],
        "diluted_shares": ["DilutedAverageShares", "BasicAverageShares"],
    },
    "stato_patrimoniale": {
        "total_assets": ["TotalAssets"],
        "current_assets": ["CurrentAssets"],
        "current_liabilities": ["CurrentLiabilities"],
        "total_liabilities": ["TotalLiabilitiesNetMinorityInterest"],
        "total_debt": ["TotalDebt"],
        "cash": ["CashCashEquivalentsAndShortTermInvestments", "CashAndCashEquivalents"],
        "equity": ["StockholdersEquity", "CommonStockEquity"],
        "goodwill_intangibles": ["GoodwillAndOtherIntangibleAssets", "Goodwill"],
        "shares": ["OrdinarySharesNumber", "ShareIssued"],
    },
    "cash_flow": {
        "operating_cf": ["OperatingCashFlow", "CashFlowFromContinuingOperatingActivities"],
        "capex": ["CapitalExpenditure", "PurchaseOfPPE"],
        "fcf": ["FreeCashFlow"],
        "dividends_paid": ["CashDividendsPaid", "CommonStockDividendPaid"],
        "buybacks": ["RepurchaseOfCapitalStock", "CommonStockPayments"],
        "sbc": ["StockBasedCompensation"],
        "d_and_a": ["DepreciationAndAmortization", "DepreciationAmortizationDepletion"],
    },
}
FIELD_SOURCES = {table: {f: [column_name(k) for k in keys] for f, keys in m.items()}
                 for table, m in _FIELD_SOURCES.items()}

# Campi YearData che vanno girati di segno (uscite di cassa riportate come negative)
OUTFLOW_FIELDS = {"capex", "dividends_paid", "buybacks"}
NON_MONETARY_FIELDS = {"year", "diluted_shares", "shares"}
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


def _parse_statement(df) -> dict[int, dict[str, float]]:
    """DataFrame yfinance (voci x date) -> {anno: {colonna: valore}}."""
    out: dict[int, dict[str, float]] = {}
    if df is None or getattr(df, "empty", True):
        return out
    for col in df.columns:
        year = int(getattr(col, "year", 0) or 0)
        if not year:
            continue
        row = out.setdefault(year, {})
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

    income = statements["conto_economico"]
    valid = {y for y, v in income.items() if any(v.get(k) is not None for k in _YEAR_REQUIRED)}
    statements = {table: {y: v for y, v in years.items() if y in valid} for table, years in statements.items()}
    if fin_div != 1:
        statements = {table: {y: {k: (x / fin_div if _is_monetary(k) else x) for k, x in v.items()}
                              for y, v in years.items()} for table, years in statements.items()}
    return quote, statements


# --- API pubblica ------------------------------------------------------------

def fx_rate(src: str, dst: str) -> float:
    """Tasso per convertire 1 unità di `src` in `dst`."""
    if not src or not dst or src.upper() == dst.upper():
        return 1.0
    src, dst = src.upper(), dst.upper()
    pair = f"{src}{dst}"
    saved = db.get_fx(pair)
    if saved and not _is_stale(saved[1], FX_TTL):
        return saved[0]
    try:
        rate = _download_fx(src, dst)
    except DataError:
        if saved:
            log.warning("Cambio %s non aggiornato, uso quello salvato del %s", pair, saved[1])
            return saved[0]
        raise
    db.save_fx(pair, rate)
    return rate


def get_company(ticker: str, use_cache: bool = True) -> CompanyData:
    """Dati del titolo dal DB, riscaricando dal fornitore solo ciò che è scaduto.

    `use_cache=False` forza il riscaricamento completo (quotazione + bilanci).
    """
    ticker = ticker.strip().upper()
    if not ticker:
        raise DataError("Ticker vuoto")

    row = db.get_company(ticker)
    need_fund = not use_cache or row is None or _is_stale(row["fundamentals_updated_at"], FUNDAMENTALS_TTL)
    need_quote = need_fund or _is_stale(row["quote_updated_at"], QUOTE_TTL)

    if need_quote:
        try:
            quote, statements = _download(ticker, with_statements=need_fund)
        except DataError:
            if row is None:
                raise
            log.warning("Dati di %s non aggiornati: uso quelli salvati", ticker)
        else:
            db.save_company(ticker, quote, statements)
            row = db.get_company(ticker)

    return _build_company(row, db.get_statements(ticker))


def data_dates(ticker: str) -> dict:
    """Date di aggiornamento dei dati salvati (per mostrarle nell'interfaccia)."""
    row = db.get_company(ticker.strip().upper()) or {}
    iso = lambda d: d.isoformat(timespec="seconds") if d else None
    return {"quote": iso(row.get("quote_updated_at")), "fundamentals": iso(row.get("fundamentals_updated_at"))}


def year_data(statements: dict[str, dict[int, dict[str, float]]], year: int) -> YearData:
    """Voci usate dall'analisi, ricavate dai bilanci completi di un anno."""
    values: dict = {"year": year}
    for table, fields_map in FIELD_SOURCES.items():
        row = statements.get(table, {}).get(year, {})
        for fname, cols in fields_map.items():
            val = next((row[c] for c in cols if row.get(c) is not None), None)
            if val is not None and fname in OUTFLOW_FIELDS:
                val = abs(val)
            values[fname] = val
    return YearData(**values)


def _build_company(row: dict, statements: dict[str, dict[int, dict[str, float]]]) -> CompanyData:
    years_set = sorted({y for years in statements.values() for y in years})
    years = [year_data(statements, y) for y in years_set]
    currency = row["currency"]
    fin_currency = row["financial_currency"] or currency
    if fin_currency.upper() != currency.upper():
        rate = fx_rate(fin_currency, currency)
        years = [_scale(y, rate) for y in years]
    return CompanyData(
        ticker=row["ticker"],
        name=row["name"] or row["ticker"],
        currency=currency,
        price=row["price"],
        shares_outstanding=row["shares_outstanding"],
        market_cap=row["market_cap"],
        sector=row["sector"],
        industry=row["industry"],
        country=row["country"],
        dividend_per_share=row["dividend_per_share"],
        years=years,
    )


def _scale(y: YearData, factor: float) -> YearData:
    d = y.__dict__.copy()
    for k, v in d.items():
        if k not in NON_MONETARY_FIELDS and v is not None:
            d[k] = v * factor
    return YearData(**d)
