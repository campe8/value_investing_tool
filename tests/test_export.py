import json

from vit import export

QUARTERS = [
    {"date": "2026-04-01", "invested": 1.0, "return": 0.03,
     "holdings": [{"ticker": "KO", "weight": 0.6, "return": 0.01}, {"ticker": "AAPL", "weight": 0.4, "return": 0.05}]},
    {"date": "2026-07-01", "invested": 0.8, "return": 0.01,
     "holdings": [{"ticker": "KO", "weight": 0.8, "return": 0.02}]},
]


def test_document_has_only_quarterly_composition():
    doc = export.document("Prova", QUARTERS)
    json.dumps(doc)
    assert doc["formato"] == "vit-portafoglio" and doc["strategia"] == "Prova"
    assert set(doc) == {"formato", "versione", "strategia", "generato_il", "come_leggere", "trimestri"}
    q1, q2 = doc["trimestri"]
    assert q1 == {"data": "2026-04-01", "titoli": [{"ticker": "KO", "peso": 0.6}, {"ticker": "AAPL", "peso": 0.4}],
                  "liquidita": 0.0}
    assert q2["liquidita"] == 0.2  # niente rendimenti né altri dati


def test_csv_one_row_per_holding_plus_cash():
    rows = export.to_csv(export.document("Prova", QUARTERS)).splitlines()
    assert rows == ["data,ticker,peso", "2026-04-01,KO,0.6", "2026-04-01,AAPL,0.4",
                    "2026-07-01,KO,0.8", "2026-07-01,LIQUIDITA,0.2"]
