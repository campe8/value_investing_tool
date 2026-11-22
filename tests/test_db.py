"""Test di integrazione su PostgreSQL reale.

Eseguiti solo se è impostata TEST_DATABASE_URL (un DB dedicato: le tabelle vengono svuotate!), es.
    $env:TEST_DATABASE_URL = "postgresql://vit:password@localhost:5432/vit_test"
"""
import os

import pytest

from vit import db

TEST_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not TEST_URL, reason="TEST_DATABASE_URL non impostata")


@pytest.fixture(autouse=True)
def test_db(monkeypatch):
    db.close()
    monkeypatch.setenv("DATABASE_URL", TEST_URL)
    with db._conn() as c:
        c.execute("TRUNCATE companies, conto_economico, stato_patrimoniale, cash_flow, storico_prezzi, fatti_sec, fx_rates")
    yield
    db.close()


QUOTE = {"name": "Test", "currency": "EUR", "financial_currency": "USD", "price": 10.0}


def test_all_yahoo_columns_created():
    with db._conn() as c:
        for table, cols in db.STATEMENTS.items():
            assert set(cols) <= db._existing_columns(c, table)
    assert len(db.STATEMENTS["stato_patrimoniale"]) > 100


def test_company_roundtrip_and_year_replacement():
    db.save_company("TST", QUOTE, {"conto_economico": {2022: {"total_revenue": 1.0},
                                                       2023: {"total_revenue": 2.0, "ebitda": 9.0}}})
    row = db.get_company("TST")
    assert row["price"] == 10.0 and row["fundamentals_updated_at"] is not None

    # Nuovo download: il 2023 viene sostituito per intero (ebitda sparisce), il 2022 resta, arriva il 2024
    db.save_company("TST", QUOTE | {"price": 11.0}, {"conto_economico": {2023: {"total_revenue": 3.0},
                                                                         2024: {"total_revenue": 4.0}}})
    assert db.get_company("TST")["price"] == 11.0
    assert db.get_statements("TST")["conto_economico"] == {2022: {"total_revenue": 1.0}, 2023: {"total_revenue": 3.0},
                                                           2024: {"total_revenue": 4.0}}


def test_three_sections():
    db.save_company("TST", QUOTE, {"conto_economico": {2023: {"total_revenue": 1.0}},
                                   "stato_patrimoniale": {2023: {"inventory": 2.0, "net_ppe": 5.0}},
                                   "cash_flow": {2023: {"free_cash_flow": 3.0}}})
    st = db.get_statements("TST")
    assert st == {"conto_economico": {2023: {"total_revenue": 1.0}},
                  "stato_patrimoniale": {2023: {"inventory": 2.0, "net_ppe": 5.0}},
                  "cash_flow": {2023: {"free_cash_flow": 3.0}}}


def test_unknown_item_adds_column():
    db.save_company("TST", QUOTE, {"cash_flow": {2023: {"voce_nuova_di_yahoo": 42.0}}})
    assert db.get_statements("TST")["cash_flow"][2023] == {"voce_nuova_di_yahoo": 42.0}
    with db._conn() as c:
        c.execute("ALTER TABLE cash_flow DROP COLUMN voce_nuova_di_yahoo")
    db._columns["cash_flow"].discard("voce_nuova_di_yahoo")


def test_quote_only_keeps_fundamentals_date():
    db.save_company("TST", QUOTE, {"conto_economico": {2023: {"total_revenue": 1.0}}})
    f0 = db.get_company("TST")["fundamentals_updated_at"]
    db.save_company("TST", QUOTE | {"price": 12.0})
    assert db.get_company("TST")["fundamentals_updated_at"] == f0


def test_delete_cascades():
    db.save_company("TST", QUOTE, {"conto_economico": {2023: {"total_revenue": 1.0}}})
    db.delete_company("TST")
    assert db.get_company("TST") is None
    assert db.get_statements("TST") == {t: {} for t in db.STATEMENTS}


def test_fx_and_status():
    db.save_fx("USDEUR", 0.9)
    db.save_fx("USDEUR", 0.95)
    assert db.get_fx("USDEUR")[0] == 0.95
    st = db.status()
    assert st["fx_rates"] == 1 and st["companies"] == 0
    assert st["statements"]["conto_economico"]["columns"] == len(db.STATEMENTS["conto_economico"])


def test_migration_from_v0_resets_fundamentals():
    db.save_company("OLD", QUOTE, {"conto_economico": {2023: {"total_revenue": 1.0}}})
    with db._conn() as c:
        c.execute("UPDATE schema_info SET version = 0")
        db._init_schema(c)
        assert c.execute("SELECT version FROM schema_info").fetchone()["version"] == db.SCHEMA_VERSION
    assert db.get_company("OLD")["fundamentals_updated_at"] is None  # verrà riscaricato
    assert db.get_statements("OLD")["conto_economico"] == {}


def test_prices_storage_and_intervals():
    from datetime import date

    db.save_company("TST", QUOTE)
    rows = [{"date": date(2024, 1, d), "open": float(d), "high": d + 1.0, "low": d - 1.0, "close": d + 0.5,
             "adj_close": d + 0.4, "volume": 1000, "dividend": 0.2 if d == 3 else None,
             "split": 2.0 if d == 8 else None} for d in (2, 3, 4, 5, 8, 9)]
    db.save_prices("TST", rows, full=True)
    assert db.last_price_date("TST") == date(2024, 1, 9)
    assert db.get_company("TST")["prices_updated_at"] is not None
    assert len(db.get_prices("TST", start=date(2024, 1, 4))) == 4

    weeks = db.get_prices("TST", interval="1wk")
    assert [w["date"] for w in weeks] == [date(2024, 1, 5), date(2024, 1, 9)]
    w1 = weeks[0]
    assert (w1["open"], w1["high"], w1["low"], w1["close"], w1["volume"]) == (2.0, 6.0, 1.0, 5.5, 4000)
    assert w1["dividend"] == pytest.approx(0.2) and w1["split"] is None
    assert weeks[1]["split"] == pytest.approx(2.0)

    # Incrementale: sostituisce dal primo giorno ricevuto in poi
    db.save_prices("TST", [dict(rows[-1], close=99.0), dict(rows[-1], date=date(2024, 1, 10))], full=False)
    p = db.get_prices("TST")
    assert len(p) == 7 and p[-2]["close"] == 99.0

    db.delete_company("TST")
    assert db.get_prices("TST") == []
