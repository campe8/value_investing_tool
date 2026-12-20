"""Selezione al trimestre: perché una strategia sceglie certi titoli a una data.

Rifà, per una sola data del backtest, quello che fa la simulazione: analizza ogni azienda dell'indice
con i dati di allora (`Dataset.snapshots`) e i parametri della strategia, e restituisce
- l'imbuto: quanti titoli superano ogni condizione, nell'ordine in cui il giudizio le applica;
- la classifica: una riga per azienda, con i valori confrontati alle soglie e l'esito;
- su richiesta, l'analisi completa di un titolo a quella data.

I pesi effettivi vengono dal backtest salvato (con "lascia correre" dipendono dai trimestri precedenti);
i pesi obiettivo sono ricalcolati qui.
"""
from __future__ import annotations

from dataclasses import fields
from datetime import date
from typing import Optional

from .analysis import AREA_MIN, AREAS, Settings, analyze
from .portfolio import rank_key
from .strategies import STRATEGIES, Limits

_SETTINGS = {f.name for f in fields(Settings)}

# Condizioni del giudizio COMPRA, nell'ordine dell'imbuto
CONDITIONS = [
    ("data", "Dati sufficienti e flussi per l'azionista positivi"),
    ("business", "Qualità del business ≥ minimo"),
    ("earnings", "Crescita e stabilità degli utili ≥ minimo"),
    ("debt", "Livello di indebitamento ≥ minimo"),
    ("balance", "Solidità patrimoniale ≥ minimo"),
    ("margin", "Margine di sicurezza ≥ minimo"),
    ("expected", "Rendimento atteso ≥ minimo"),
]
CONDITION_SHORT = {"data": "dati", "business": "qualità del business", "earnings": "utili", "debt": "indebitamento",
                   "balance": "solidità patrimoniale", "margin": "margine di sicurezza", "expected": "rendimento atteso"}


def settings_for(strategy_type: str, params: dict) -> tuple[dict, Settings]:
    strategy = STRATEGIES.get(strategy_type)
    if strategy is None or strategy_type != "giudizio_tool":
        raise ValueError("Il dettaglio della selezione è disponibile solo per la strategia 'Giudizio del tool'")
    p = strategy.resolve(params)
    return p, Settings(**{k: v for k, v in p.items() if k in _SETTINGS})


def nearest_date(dates: list[date], wanted: Optional[date]) -> date:
    """Data di ribilanciamento (inizio trimestre) uguale o precedente a quella chiesta; l'ultima se None."""
    usable = dates[:-1]  # l'ultima data chiude solo il trimestre precedente
    if not usable:
        raise ValueError("Periodo del backtest troppo corto")
    if wanted is None:
        return usable[-1]
    before = [d for d in usable if d <= wanted]
    return before[-1] if before else usable[0]


def _row(co, r: dict, s: Settings) -> dict:
    m, sc = r.get("metrics") or {}, r.get("scores") or {}
    mos, er = m.get("margin_of_safety"), m.get("expected_return")
    base = m.get("owner_earnings_per_share")
    ok = {"data": r.get("verdict") != "DATI INSUFFICIENTI" and base is not None and base > 0}
    for a in AREAS:
        ok[a] = (sc.get(a) or 0) >= getattr(s, AREA_MIN[a])
    ok["margin"] = mos is not None and mos >= s.min_margin_of_safety
    ok["expected"] = er is not None and er >= s.target_return
    return {
        "ticker": co.ticker, "name": co.name, "sector": co.sector, "price": co.price,
        **{a: sc.get(a) for a in AREAS}, "quality": sc.get("qualita"),
        "margin": mos, "expected": er, "verdict": r.get("verdict"),
        "ok": ok, "fails": [k for k, _ in CONDITIONS if not ok[k]],
        "score": rank_key(r) if r.get("verdict") == "COMPRA" else None,
    }


def explain(strategy_row: dict, ds, d: date, held: Optional[dict[str, float]] = None,
            members: Optional[set[str]] = None, names: Optional[dict[str, str]] = None) -> dict:
    """Classifica e imbuto alla data `d` (una data di ribilanciamento del pacchetto dati `ds`)."""
    params, s = settings_for(strategy_row["type"], strategy_row["params"])
    limits = Limits.from_dict(strategy_row.get("limits"))
    strategy = STRATEGIES[strategy_row["type"]]
    snaps = ds.snapshots.get(d, [])

    rows = []
    for co in snaps:
        try:
            r = analyze(co, s)
        except Exception as e:  # dati anomali: il backtest ignora il titolo a quella data
            rows.append({"ticker": co.ticker, "name": co.name, "sector": co.sector, "price": co.price,
                         "verdict": "ERRORE", "ok": {k: False for k, _ in CONDITIONS}, "fails": ["data"],
                         "error": str(e), "score": None})
            continue
        rows.append(_row(co, r, s))

    target = strategy.select(snaps, params, limits)  # pesi obiettivo, come nel backtest
    buy = sorted((x for x in rows if x["verdict"] == "COMPRA"), key=lambda x: -x["score"])
    for i, x in enumerate(buy, 1):
        x["rank"] = i
    chosen_names = {(x["name"] or x["ticker"]).strip().lower() for x in rows if x["ticker"] in target}
    for x in rows:
        x["target_weight"] = target.get(x["ticker"])
        x["weight"] = (held or {}).get(x["ticker"]) if held is not None else x["target_weight"]
        if x["ticker"] in target or (x["weight"] or 0) > 0:
            x["status"], x["reason"] = "scelto", ""
        elif x["verdict"] == "COMPRA":
            same = (x["name"] or x["ticker"]).strip().lower() in chosen_names
            x["status"] = "compra"
            x["reason"] = ("altra classe di azioni della stessa società" if same
                           else f"oltre il limite di {limits.max_positions} titoli")
        else:
            x["status"] = "escluso"
            x["reason"] = ", ".join(CONDITION_SHORT[k] for k in x["fails"])
        x["near_miss"] = x["status"] == "escluso" and len(x["fails"]) == 1 and x["fails"][0] != "data"

    # Componenti dell'indice senza dati utilizzabili a quella data
    present = {x["ticker"] for x in rows}
    missing = sorted((members or set()) - present)
    for t in missing:
        rows.append({"ticker": t, "name": (names or {}).get(t), "sector": None, "price": None, "verdict": None,
                     "ok": {k: False for k, _ in CONDITIONS}, "fails": ["data"], "score": None,
                     "status": "senza dati", "reason": "bilanci o prezzi non disponibili a quella data",
                     "target_weight": None, "weight": None, "near_miss": False})

    funnel = [{"key": "members", "label": "Componenti dell'indice alla data",
               "count": ds.members.get(d, len(present) + len(missing))},
              {"key": "snapshot", "label": "Con bilanci e prezzi disponibili", "count": len(snaps)}]
    alive = [x for x in rows if x["status"] != "senza dati"]
    for key, label in CONDITIONS:
        alive = [x for x in alive if x["ok"][key]]
        funnel.append({"key": key, "label": label, "count": len(alive)})
    funnel.append({"key": "chosen", "label": f"Scelti (al massimo {limits.max_positions} titoli)",
                   "count": sum(1 for x in rows if x["status"] == "scelto")})

    order = {"scelto": 0, "compra": 1, "escluso": 2, "senza dati": 3}
    rows.sort(key=lambda x: (order[x["status"]], -(x["score"] or 0), len(x["fails"]), -(x.get("quality") or 0)))
    return {
        "date": d.isoformat(), "dates": [x.isoformat() for x in ds.dates[:-1]],
        "params": params, "limits": limits.to_dict(),
        "thresholds": {**{a: getattr(s, AREA_MIN[a]) for a in AREAS},
                       "margin": s.min_margin_of_safety, "expected": s.target_return},
        "areas": AREAS,
        "funnel": funnel, "rows": rows,
    }


def company_detail(strategy_row: dict, ds, d: date, ticker: str) -> dict:
    """Analisi completa di un titolo alla data `d`, con i parametri della strategia."""
    _, s = settings_for(strategy_row["type"], strategy_row["params"])
    co = next((c for c in ds.snapshots.get(d, []) if c.ticker == ticker), None)
    if co is None:
        raise LookupError(f"{ticker}: nessun dato utilizzabile al {d.isoformat()}")
    return analyze(co, s) | {"as_of": d.isoformat()}
