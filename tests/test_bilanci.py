"""Costruzione dei bilanci standardizzati dalle tabelle di appoggio (DB finto, nessuna rete)."""
from datetime import date

from vit import bilanci, db


def fact(tag, value, end, filed, start=None, unit="USD"):
    return {"tag": tag, "unit": unit, "start_date": start, "end_date": end, "value": value, "filed": filed}


E21, E22 = date(2021, 12, 31), date(2022, 12, 31)
S21, S22 = date(2021, 1, 1), date(2022, 1, 1)
F1, F2 = date(2022, 2, 20), date(2023, 2, 20)  # 10-K 2021 e 10-K 2022 (che riespone il 2021)


def sec_facts():
    rows = [
        fact("Revenues", 1000.0, E21, F1, S21), fact("NetIncomeLoss", 120.0, E21, F1, S21),
        fact("WeightedAverageNumberOfDilutedSharesOutstanding", 50.0, E21, F1, S21, "shares"),
        # nel 10-K successivo il 2021 è riesposto: utile corretto, stesse azioni (non ripetute)
        fact("Revenues", 1000.0, E21, F2, S21), fact("NetIncomeLoss", 90.0, E21, F2, S21),
        fact("Revenues", 1100.0, E22, F2, S22), fact("NetIncomeLoss", 130.0, E22, F2, S22),
        fact("WeightedAverageNumberOfDilutedSharesOutstanding", 100.0, E22, F2, S22, "shares"),
        fact("Revenues", 70.0, date(2022, 3, 31), date(2022, 5, 1), S22),  # trimestre: ignorato
    ]
    return sorted(rows, key=lambda f: (f["tag"], f["end_date"], f["filed"]))


def test_sec_versions_with_restatement_and_split(monkeypatch):
    monkeypatch.setattr(db, "get_sec_facts", lambda t: sec_facts())
    vs = bilanci._from_sec("TST", splits=[(date(2022, 6, 1), 2.0)])  # split 2:1 tra i due depositi
    assert [(v.period_end, v.filed) for v in vs] == [(E21, F1), (E21, F2), (E22, F2)]
    first, restated, y22 = vs
    assert first.values["utile_netto"] == 120.0 and restated.values["utile_netto"] == 90.0
    assert first.values["azioni_medie_diluite"] == 50.0
    # le azioni depositate prima dello split sono riportate alla base della versione successiva
    assert restated.values["azioni_medie_diluite"] == 100.0
    assert y22.values["ricavi"] == 1100.0 and y22.fonti["ricavi"] == "Revenues"


def test_yahoo_versions_use_period_end_and_publication_delay(monkeypatch):
    monkeypatch.setattr(db, "get_yahoo_statements", lambda t: {
        "yahoo_conto_economico": {2024: {"period_end": date(2024, 6, 30), "total_revenue": 50.0, "net_income": 5.0}},
        "yahoo_stato_patrimoniale": {2024: {"current_debt": 3.0, "long_term_debt": 7.0, "total_debt": 99.0}},
        "yahoo_cash_flow": {2024: {"operating_cash_flow": 20.0, "capital_expenditure": -4.0}},
    })
    (v,) = bilanci._from_yahoo("ENI.MI", "EUR")
    assert v.period_end == date(2024, 6, 30) and v.filed == date(2024, 9, 28) and v.currency == "EUR"
    assert v.values["ricavi"] == 50.0 and v.values["capex"] == -4.0 and v.values["free_cash_flow"] == 16.0
    assert v.values["debito_totale"] == 10.0  # solo debito finanziario, come per la SEC


def test_source_priority(monkeypatch):
    monkeypatch.setattr(db, "get_company", lambda t: {"ticker": t, "currency": "USD", "financial_currency": "USD"})
    monkeypatch.setattr(db, "get_prices", lambda t: [])
    monkeypatch.setattr(db, "get_sec_facts", lambda t: sec_facts() if t == "US" else [])
    monkeypatch.setattr(db, "get_yahoo_statements", lambda t: {
        "yahoo_conto_economico": {2024: {"total_revenue": 1.0}}, "yahoo_stato_patrimoniale": {}, "yahoo_cash_flow": {}})
    assert {v.source for v in bilanci.build("US")} == {"sec"}
    assert {v.source for v in bilanci.build("IT")} == {"yahoo"}
