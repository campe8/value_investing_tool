"""Logica di aggiornamento dei dati: DB finto in memoria e fornitore finto (nessuna rete)."""
import copy
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from vit import data_provider as dp
from vit import db


class FakeDB:
    def __init__(self):
        self.companies, self.statements, self.fx = {}, {t: {} for t in db.STATEMENTS}, {}

    def get_company(self, t):
        return dict(self.companies[t]) if t in self.companies else None

    def get_statements(self, t):
        return {table: copy.deepcopy(rows.get(t, {})) for table, rows in self.statements.items()}

    def save_company(self, t, quote, statements=None):
        now = datetime.now(timezone.utc)
        row = self.companies.setdefault(t, {"ticker": t, "fundamentals_updated_at": None})
        row.update(quote, quote_updated_at=now)
        if statements is not None:
            row["fundamentals_updated_at"] = now
            for table, years in statements.items():
                self.statements[table].setdefault(t, {}).update(copy.deepcopy(years))

    def get_fx(self, pair):
        return self.fx.get(pair)

    def save_fx(self, pair, rate):
        self.fx[pair] = (rate, datetime.now(timezone.utc))

    def age(self, t, field, days):
        self.companies[t][field] -= timedelta(days=days)


QUOTE = {"name": "Test SpA", "sector": "Industrials", "industry": None, "country": "Italy", "currency": "EUR",
         "financial_currency": "EUR", "price": 10.0, "market_cap": 1000.0, "shares_outstanding": 100.0,
         "dividend_per_share": 0.5}


def statements(year, revenue):
    return {
        "conto_economico": {year: {"total_revenue": revenue, "net_income_common_stockholders": revenue / 10,
                                   "ebitda": revenue / 5}},
        "stato_patrimoniale": {year: {"total_assets": revenue * 2, "inventory": 7.0}},
        "cash_flow": {year: {"operating_cash_flow": 20.0, "capital_expenditure": -5.0}},
    }


@pytest.fixture
def env(monkeypatch):
    fake = FakeDB()
    for name in ("get_company", "get_statements", "save_company", "get_fx", "save_fx"):
        monkeypatch.setattr(db, name, getattr(fake, name))
    calls = []
    state = {"statements": statements(2023, 100.0), "fail": False, "quote": QUOTE}

    def download(ticker, with_statements):
        calls.append(with_statements)
        if state["fail"]:
            raise dp.DataError("rete assente")
        return dict(state["quote"]), (copy.deepcopy(state["statements"]) if with_statements else None)

    monkeypatch.setattr(dp, "_download", download)
    monkeypatch.setattr(dp, "_download_fx", lambda s, d: 2.0)
    return fake, calls, state


def test_analysis_fields_derived_from_full_statements(env):
    co = dp.get_company("test")
    y = co.years[0]
    assert co.ticker == "TEST" and co.price == 10.0
    assert (y.year, y.revenue, y.net_income, y.total_assets, y.operating_cf) == (2023, 100.0, 10.0, 200.0, 20.0)
    assert y.capex == 5.0  # uscita di cassa: segno girato


def test_first_call_downloads_everything_then_uses_db(env):
    _, calls, _ = env
    dp.get_company("TEST")
    dp.get_company("TEST")
    assert calls == [True]  # seconda chiamata: nessun download


def test_stale_quote_refreshes_only_quote(env):
    fake, calls, _ = env
    dp.get_company("TEST")
    fake.age("TEST", "quote_updated_at", 2)
    dp.get_company("TEST")
    assert calls == [True, False]


def test_stale_fundamentals_refresh_statements(env):
    fake, calls, _ = env
    dp.get_company("TEST")
    fake.age("TEST", "fundamentals_updated_at", 31)
    dp.get_company("TEST")
    assert calls == [True, True]


def test_force_refresh(env):
    _, calls, _ = env
    dp.get_company("TEST")
    dp.get_company("TEST", use_cache=False)
    assert calls == [True, True]


def test_history_accumulates(env):
    _, _, state = env
    dp.get_company("TEST")
    state["statements"] = statements(2024, 120.0)
    co = dp.get_company("TEST", use_cache=False)
    assert [(y.year, y.revenue) for y in co.years] == [(2023, 100.0), (2024, 120.0)]


def test_provider_down_uses_saved_data(env):
    fake, _, state = env
    dp.get_company("TEST")
    fake.age("TEST", "quote_updated_at", 5)
    state["fail"] = True
    assert dp.get_company("TEST").price == 10.0


def test_provider_down_without_data_raises(env):
    _, _, state = env
    state["fail"] = True
    with pytest.raises(dp.DataError):
        dp.get_company("NEW")


def test_financials_converted_at_read_time(env):
    fake, _, state = env
    state["quote"] = QUOTE | {"financial_currency": "USD"}
    co = dp.get_company("TEST")
    assert co.years[0].revenue == 200.0  # 100 USD * 2.0
    assert fake.statements["conto_economico"]["TEST"][2023]["total_revenue"] == 100.0  # salvato in valuta di bilancio


def test_fx_cached(env, monkeypatch):
    n = []
    monkeypatch.setattr(dp, "_download_fx", lambda s, d: n.append(1) or 1.1)
    assert dp.fx_rate("usd", "eur") == 1.1
    assert dp.fx_rate("USD", "EUR") == 1.1
    assert len(n) == 1


def test_parse_statement_keeps_all_items():
    df = pd.DataFrame({pd.Timestamp("2024-12-31"): [1.0, float("nan"), 3.0],
                       pd.Timestamp("2023-12-31"): [4.0, 5.0, None]},
                      index=["TotalRevenue", "EBITDA", "NetPPEPurchaseAndSale"])
    assert dp._parse_statement(df) == {2024: {"total_revenue": 1.0, "net_ppe_purchase_and_sale": 3.0},
                                       2023: {"total_revenue": 4.0, "ebitda": 5.0}}


def test_column_names():
    assert db.column_name("NetPPEPurchaseAndSale") == "net_ppe_purchase_and_sale"
    assert db.column_name("EBITDA") == "ebitda"
    assert db.column_name("DilutedNIAvailtoComStockholders") == "diluted_ni_availto_com_stockholders"
    assert all(len(c) <= 63 for cols in db.STATEMENTS.values() for c in cols)


def test_analysis_sources_exist_in_catalogue():
    for table, fields_map in dp.FIELD_SOURCES.items():
        for cols in fields_map.values():
            assert set(cols) <= set(db.STATEMENTS[table]), cols
