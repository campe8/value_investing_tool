"""Fotografia di un'azienda a una data passata ("point-in-time"), per i backtest.

A una data x si usa solo ciò che era noto:
- bilanci annuali SEC depositati entro x (per ogni voce, l'ultima versione depositata entro x:
  eventuali correzioni successive non sono visibili);
- prezzo di chiusura dell'ultimo giorno di borsa entro x;
- dividendi staccati nei 12 mesi precedenti x.

I prezzi di Yahoo sono rettificati per gli split avvenuti dopo (fino a oggi), mentre i documenti
SEC riportano il numero di azioni valido quando sono stati depositati: il numero di azioni e i
valori per azione vengono quindi riportati alla stessa base dei prezzi, usando gli split
avvenuti dopo il deposito del documento.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Optional

from . import db
from .models import CompanyData, YearData

MONEY = "USD"
SHARES = "shares"
ANNUAL_DAYS = (350, 380)  # durata di un esercizio (anche 52/53 settimane)
# Voci di durata usate per riconoscere gli esercizi annuali
ANCHOR_TAGS = ("NetIncomeLoss", "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
               "NetCashProvidedByUsedInOperatingActivities", "ProfitLoss", "SalesRevenueNet")
SHARE_TAGS = {"WeightedAverageNumberOfDilutedSharesOutstanding", "WeightedAverageNumberOfSharesOutstandingBasic",
              "CommonStockSharesOutstanding", "EntityCommonStockSharesOutstanding"}


@dataclass
class _Versions:
    """Versioni di un valore (stessa voce e periodo) in ordine di deposito."""
    filed: list[date] = field(default_factory=list)
    values: list[float] = field(default_factory=list)

    def as_of(self, d: date) -> Optional[tuple[float, date]]:
        i = bisect_right(self.filed, d)
        return (self.values[i - 1], self.filed[i - 1]) if i else None


@dataclass
class TickerHistory:
    ticker: str
    name: str
    sector: Optional[str]
    industry: Optional[str]
    country: Optional[str]
    # (tag, data di fine) -> versioni; separati durate annuali e valori puntuali
    annual: dict[tuple[str, date], _Versions]
    instant: dict[tuple[str, date], _Versions]
    fy_ends: list[tuple[date, date]]  # (fine esercizio, primo deposito), ordinati per fine
    price_dates: list[date]
    closes: list[float]
    adj_closes: list[float]
    dividends: list[tuple[date, float]]
    splits: list[tuple[date, float]]
    share_ratio: float = 1.0  # conversione azioni SEC -> azioni della quotazione Yahoo (es. BRK-B)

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
    def _getter(self, end: date, as_of: date) -> Callable[[str], Optional[float]]:
        def g(tag: str) -> Optional[float]:
            v = (self.annual.get((tag, end)) or self.instant.get((tag, end)))
            hit = v.as_of(as_of) if v else None
            if hit is None:
                return None
            value, filed = hit
            if tag in SHARE_TAGS:
                value *= self.split_factor_after(filed) * self.share_ratio
            return value
        return g

    def years_as_of(self, as_of: date, window_years: float) -> list[YearData]:
        start = as_of - timedelta(days=round(365.25 * window_years))
        ends = [e for e, first_filed in self.fy_ends if first_filed <= as_of and e > start]
        years = []
        for end in ends:
            y = _year_data(self._getter(end, as_of), end)
            y.shares = _shares(y)
            if y.revenue is not None or y.net_income is not None:
                years.append(y)
        return years

    def snapshot(self, as_of: date, window_years: float = 5) -> Optional[CompanyData]:
        """CompanyData come appariva a `as_of`, con i bilanci degli ultimi `window_years` anni."""
        i = self.price_index(as_of)
        if i is None or as_of - self.price_dates[i] > timedelta(days=10):
            return None  # non quotata (o non ancora) a quella data
        price = self.closes[i]
        years = self.years_as_of(as_of, window_years)
        if not years:
            return None
        shares = _shares(years[-1])
        if not shares:
            return None
        # Controllo di coerenza: una capitalizzazione inferiore all'utile annuo o a un decimo del
        # patrimonio netto indica azioni riferite a un'altra classe o dati XBRL errati.
        cap, last = shares * price, years[-1]
        if (last.net_income and cap < abs(last.net_income)) or (last.equity and cap < 0.1 * last.equity):
            return None
        year_ago = as_of - timedelta(days=365)
        dps = sum(v for d, v in self.dividends if year_ago < d <= as_of) or None
        return CompanyData(ticker=self.ticker, name=self.name, currency=MONEY, price=price,
                           shares_outstanding=shares, market_cap=cap,
                           sector=self.sector, industry=self.industry, country=self.country,
                           dividend_per_share=dps, years=years)


def _shares(y: YearData) -> Optional[float]:
    """Azioni in circolazione a fine esercizio; se il dato è incoerente con la media diluita
    (alcuni documenti XBRL lo riportano in migliaia) si usa la media diluita."""
    if y.shares and y.diluted_shares and not 0.5 < y.shares / y.diluted_shares < 2:
        return y.diluted_shares
    return y.shares or y.diluted_shares


# --- Voci dell'analisi ricavate dai dati SEC ---------------------------------

def _first(g, *tags) -> Optional[float]:
    for t in tags:
        v = g(t)
        if v is not None:
            return v
    return None


def _sum_present(*vals) -> Optional[float]:
    xs = [v for v in vals if v is not None]
    return sum(xs) if xs else None


def _year_data(g: Callable[[str], Optional[float]], end: date) -> YearData:
    revenue = _first(g, "Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                     "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet", "SalesRevenueGoodsNet",
                     "RevenuesNetOfInterestExpense", "RegulatedAndUnregulatedOperatingRevenue")
    cost = _first(g, "CostOfRevenue", "CostOfGoodsAndServicesSold", "CostOfGoodsSold")
    gross = _first(g, "GrossProfit")
    if gross is None and revenue is not None and cost is not None:
        gross = revenue - cost
    operating = _first(g, "OperatingIncomeLoss")
    interest = _first(g, "InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt", "InterestAndDebtExpense")
    pretax = _first(g, "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                    "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquityMethodInvestments")
    ebit = pretax + interest if pretax is not None and interest is not None else operating

    equity = _first(g, "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
    liabilities = _first(g, "Liabilities")
    if liabilities is None:
        total = _first(g, "LiabilitiesAndStockholdersEquity")
        eq_all = _first(g, "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest")
        if eq_all is None and equity is not None:
            eq_all = equity + (g("MinorityInterest") or 0)
        if total is not None and eq_all is not None:
            liabilities = total - eq_all

    debt = g("DebtLongtermAndShorttermCombinedAmount")
    if debt is None:
        noncurrent = _first(g, "LongTermDebtNoncurrent", "LongTermDebtAndCapitalLeaseObligations")
        short = _sum_present(g("ShortTermBorrowings"), g("CommercialPaper"), g("OtherShortTermBorrowings"))
        if noncurrent is None and g("LongTermDebt") is not None:  # LongTermDebt include la quota corrente
            debt = g("LongTermDebt") + (short or 0)
        else:
            current = g("DebtCurrent")
            if current is None:
                current = _sum_present(_first(g, "LongTermDebtCurrent", "LongTermDebtAndCapitalLeaseObligationsCurrent"),
                                       short)
            debt = _sum_present(noncurrent, current)

    cash = g("CashCashEquivalentsAndShortTermInvestments")
    if cash is None:
        base = _first(g, "CashAndCashEquivalentsAtCarryingValue", "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
                      "Cash", "CashAndDueFromBanks")
        if base is not None:
            cash = base + (_first(g, "ShortTermInvestments", "MarketableSecuritiesCurrent",
                                  "AvailableForSaleSecuritiesDebtSecuritiesCurrent") or 0)

    goodwill = g("IntangibleAssetsNetIncludingGoodwill")
    if goodwill is None:
        goodwill = _sum_present(g("Goodwill"), _first(g, "IntangibleAssetsNetExcludingGoodwill", "FiniteLivedIntangibleAssetsNet"))

    opcf = _first(g, "NetCashProvidedByUsedInOperatingActivities", "NetCashProvidedByUsedInOperatingActivitiesContinuingOperations")
    capex = _first(g, "PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets",
                   "PaymentsForCapitalImprovements")
    capex = abs(capex) if capex is not None else None
    absv = lambda v: abs(v) if v is not None else None

    return YearData(
        year=(end - timedelta(days=7)).year,
        revenue=revenue, gross_profit=gross, operating_income=operating, ebit=ebit,
        net_income=_first(g, "NetIncomeLoss", "NetIncomeLossAvailableToCommonStockholdersBasic", "ProfitLoss"),
        interest_expense=interest, pretax_income=pretax, tax_provision=g("IncomeTaxExpenseBenefit"),
        diluted_shares=_first(g, "WeightedAverageNumberOfDilutedSharesOutstanding",
                              "WeightedAverageNumberOfSharesOutstandingBasic"),
        total_assets=g("Assets"), current_assets=g("AssetsCurrent"), current_liabilities=g("LiabilitiesCurrent"),
        total_liabilities=liabilities, total_debt=debt, cash=cash, equity=equity, goodwill_intangibles=goodwill,
        shares=g("CommonStockSharesOutstanding"),
        operating_cf=opcf, capex=capex, fcf=opcf - capex if opcf is not None and capex is not None else None,
        dividends_paid=absv(_first(g, "PaymentsOfDividends", "PaymentsOfDividendsCommonStock")),
        buybacks=absv(_first(g, "PaymentsForRepurchaseOfCommonStock", "PaymentsForRepurchaseOfEquity")),
        sbc=_first(g, "ShareBasedCompensation", "AllocatedShareBasedCompensationExpense"),
        d_and_a=_first(g, "DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
                       "DepreciationAndAmortization", "Depreciation"),
    )


# --- Caricamento dal DB ------------------------------------------------------

def load(ticker: str) -> Optional[TickerHistory]:
    """Storico completo del titolo (bilanci SEC + prezzi). None se mancano i dati SEC."""
    co = db.get_company(ticker)
    if co is None:
        return None
    facts = db.get_sec_facts(ticker)
    if not facts:
        return None
    annual: dict[tuple[str, date], _Versions] = {}
    instant: dict[tuple[str, date], _Versions] = {}
    fy_first: dict[date, date] = {}
    for f in facts:  # ordinati per tag, fine periodo, deposito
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

    prices = db.get_prices(ticker)
    h = TickerHistory(
        ticker=ticker, name=co["name"] or ticker, sector=co["sector"], industry=co["industry"], country=co["country"],
        annual=annual, instant=instant, fy_ends=sorted(fy_first.items()),
        price_dates=[p["date"] for p in prices], closes=[p["close"] for p in prices],
        adj_closes=[p["adj_close"] for p in prices],
        dividends=[(p["date"], p["dividend"]) for p in prices if p["dividend"]],
        splits=[(p["date"], p["split"]) for p in prices if p["split"]],
    )
    h.share_ratio = _share_ratio(h, co)
    return h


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
