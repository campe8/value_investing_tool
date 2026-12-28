"""Esportazione della composizione del portafoglio di una strategia, trimestre per trimestre.

Solo i titoli in portafoglio e i loro pesi a ogni data di ribilanciamento (dall'ultimo backtest),
in due formati leggibili da altri programmi, AI e chat:
- JSON (`document`): identificato da `formato` = "vit-portafoglio" e `versione`;
- CSV (`to_csv`): una riga per titolo e trimestre, colonne data, ticker, peso.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime

FORMAT = "vit-portafoglio"
VERSION = 1
CASH = "LIQUIDITA"

READ_ME = (
    "Composizione del portafoglio della strategia a ogni data di ribilanciamento (primo giorno del trimestre). "
    "Ogni trimestre elenca i titoli (ticker di borsa USA) con il peso deciso a quella data, tenuto fino al "
    "ribilanciamento successivo. I pesi sono frazioni (0.125 = 12,5%) e, con la liquidità, sommano a 1."
)


def document(strategy_name: str, quarters: list[dict]) -> dict:
    """`quarters`: trimestri dell'ultimo backtest (campo `quarters` di `backtest_runs`)."""
    return {
        "formato": FORMAT, "versione": VERSION,
        "strategia": strategy_name,
        "generato_il": datetime.now().isoformat(timespec="seconds"),
        "come_leggere": READ_ME,
        "trimestri": [{
            "data": q["date"],
            "titoli": [{"ticker": h["ticker"], "peso": h["weight"]} for h in q.get("holdings", [])],
            "liquidita": round(max(0.0, 1 - (q.get("invested") or 0)), 4),
        } for q in quarters],
    }


def to_csv(doc: dict) -> str:
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(["data", "ticker", "peso"])
    for q in doc["trimestri"]:
        for t in q["titoli"]:
            w.writerow([q["data"], t["ticker"], t["peso"]])
        if q["liquidita"] > 0:
            w.writerow([q["data"], CASH, q["liquidita"]])
    return out.getvalue()
