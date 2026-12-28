"""Download Yahoo usato dai batch: DB finto in memoria e fornitore finto (nessuna rete)."""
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
        "yahoo_conto_economico": {year: {"total_revenue": revenue, "net_income_common_stockholders": revenue / 10,
                                   "ebitda": revenue / 5}},
        "yahoo_stato_patrimoniale": {year: {"total_assets": revenue * 2, "inventory": 7.0}},
        "yahoo_cash_flow": {year: {"operating_cash_flow": 20.0, "capital_expenditure": -5.0}},
    }


@pytest.fixture
def env(monkeypatch):
    fake = FakeDB()
    for name in ("get_company", "save_company", "get_fx", "save_fx"):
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


def test_first_run_downloads_everything_then_nothing(env):
    _, calls, _ = env
    assert dp.refresh_company("test") == "bilanci"
    assert dp.refresh_company("TEST") == "invariato"
    assert calls == [True]


def test_stale_quote_refreshes_only_quote(env):
    fake, calls, _ = env
    dp.refresh_company("TEST")
    fake.age("TEST", "quote_updated_at", 2)
    assert dp.refresh_company("TEST") == "quotazione"
    assert calls == [True, False]


def test_stale_fundamentals_refresh_statements(env):
    fake, calls, _ = env
    dp.refresh_company("TEST")
    fake.age("TEST", "fundamentals_updated_at", 8)
    dp.refresh_company("TEST")
    assert calls == [True, True]


def test_force_and_history_accumulates(env):
    fake, calls, state = env
    dp.refresh_company("TEST")
    state["statements"] = statements(2024, 120.0)
    dp.refresh_company("TEST", force=True)
    assert calls == [True, True]
    assert sorted(fake.statements["yahoo_conto_economico"]["TEST"]) == [2023, 2024]


def test_provider_down_raises_and_keeps_data(env):
    fake, _, state = env
    dp.refresh_company("TEST")
    fake.age("TEST", "quote_updated_at", 5)
    state["fail"] = True
    with pytest.raises(dp.DataError):
        dp.refresh_company("TEST")
    assert fake.companies["TEST"]["price"] == 10.0


def test_fx_refreshed_only_when_stale(env, monkeypatch):
    n = []
    monkeypatch.setattr(dp, "_download_fx", lambda s, d: n.append(1) or 1.1)
    assert dp.refresh_fx({("usd", "eur")}) == 1
    assert dp.refresh_fx({("USD", "EUR")}) == 0
    assert db.get_fx("USDEUR")[0] == 1.1 and len(n) == 1


def test_parse_statement_keeps_all_items():
    df = pd.DataFrame({pd.Timestamp("2024-12-31"): [1.0, float("nan"), 3.0],
                       pd.Timestamp("2023-12-31"): [4.0, 5.0, None]},
                      index=["TotalRevenue", "EBITDA", "NetPPEPurchaseAndSale"])
    out = dp._parse_statement(df)
    assert out[2024] == {"period_end": pd.Timestamp("2024-12-31").date(), "total_revenue": 1.0,
                         "net_ppe_purchase_and_sale": 3.0}
    assert out[2023] == {"period_end": pd.Timestamp("2023-12-31").date(), "total_revenue": 4.0, "ebitda": 5.0}


def test_column_names():
    assert db.column_name("NetPPEPurchaseAndSale") == "net_ppe_purchase_and_sale"
    assert db.column_name("EBITDA") == "ebitda"
    assert db.column_name("DilutedNIAvailtoComStockholders") == "diluted_ni_availto_com_stockholders"
    assert all(len(c) <= 63 for cols in db.STATEMENTS.values() for c in cols)


def test_yahoo_rules_use_existing_columns():
    from vit import sec_standard, yahoo_standard

    assert yahoo_standard.columns_used() <= set().union(*db.STATEMENTS.values())
    assert set(yahoo_standard.RULES) <= set(sec_standard.BY_KEY)
