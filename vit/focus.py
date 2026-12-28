"""Focus sui parametri: i 6 parametri di definizione della strategia (4 aree di qualità, margine di
sicurezza, rendimento atteso) e tutti gli indicatori di qualità, per ogni azienda dell'S&P 500 a ogni
trimestre. Si calcolano una volta per pacchetto dati (circa 20 secondi) e si conservano in cache.

Le soglie non entrano nel calcolo: punteggi, margine e rendimento non dipendono dai minimi della
strategia, quindi la pagina può confrontarli con soglie scelte a mano senza ricalcolare nulla."""
from __future__ import annotations

import hashlib
import math
import pickle
import threading
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Optional

import numpy as np

from . import analysis
from .analysis import AREAS, Settings, analyze

CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "focus"

# I 6 parametri della strategia: chiave, etichetta, nome del minimo in Settings, formato
PARAMS = [
    ("business", AREAS["business"], "min_business", "score"),
    ("earnings", AREAS["earnings"], "min_earnings", "score"),
    ("debt", AREAS["debt"], "min_debt", "score"),
    ("balance", AREAS["balance"], "min_balance", "score"),
    ("margin", "Margine di sicurezza", "min_margin_of_safety", "pct"),
    ("expected", "Rendimento atteso", "target_return", "pct"),
]


@dataclass
class Table:
    """Valori per data: `params[d]` (aziende × 6), `values[d]` e `scores[d]` (aziende × indicatori)."""
    dates: list[date]
    tickers: dict[date, list[str]]
    sectors: dict[date, list[Optional[str]]]
    ok: dict[date, np.ndarray]          # dati sufficienti e flussi per l'azionista positivi
    params: dict[date, np.ndarray]
    values: dict[date, np.ndarray]
    scores: dict[date, np.ndarray]
    indicators: list[dict] = field(default_factory=list)  # id, etichetta, area, formato, estremi, peso
    quartiles: dict[date, dict[str, list]] = field(default_factory=dict)


_tables: dict[Path, Table] = {}
_lock = threading.Lock()


TABLE_VERSION = 1  # da aumentare se cambia il contenuto della tabella calcolata da `build`


def _code_stamp() -> str:
    """Impronta del codice dell'analisi: se cambiano gli indicatori, la cache va ricalcolata."""
    return hashlib.sha1(Path(analysis.__file__).read_bytes()).hexdigest()[:10] + f"v{TABLE_VERSION}"


def _num(v) -> float:
    return float(v) if v is not None and isinstance(v, (int, float)) and math.isfinite(v) else math.nan


def _row(r: dict, ids: dict[str, int]) -> tuple:
    m, sc = r.get("metrics") or {}, r.get("scores") or {}
    base = m.get("owner_earnings_per_share")
    ok = r.get("verdict") != "DATI INSUFFICIENTI" and base is not None and base > 0
    p = [_num(sc.get(k)) for k in AREAS] + [_num(m.get("margin_of_safety")), _num(m.get("expected_return"))]
    vals, scs = [math.nan] * len(ids), [math.nan] * len(ids)
    for ch in r.get("checks") or []:
        if ch["category"] in AREAS and ch["id"] in ids:
            vals[ids[ch["id"]]] = _num(ch["value"])
            scs[ids[ch["id"]]] = _num(ch.get("score"))
    return ok, p, vals, scs


def _quart(col: np.ndarray) -> Optional[list]:
    x = col[~np.isnan(col)]
    if len(x) < 5:
        return None
    return [round(float(v), 4) for v in np.percentile(x, [25, 50, 75])]


def build(ds) -> Table:
    """Calcola i parametri di tutte le aziende a ogni data di ribilanciamento."""
    s = Settings()
    dates = ds.dates[:-1]  # l'ultima data chiude l'ultimo trimestre
    indicators: list[dict] = []
    ids: dict[str, int] = {}
    raw: dict[date, list] = {}
    for d in dates:
        out = []
        for co in ds.snapshots.get(d, []):
            try:
                r = analyze(co, s)
            except Exception:  # dati anomali di una singola azienda: si salta
                continue
            for ch in r.get("checks") or []:
                if ch["category"] in AREAS and ch["id"] not in ids:
                    ids[ch["id"]] = len(indicators)
                    indicators.append({"id": ch["id"], "label": ch["label"], "area": ch["category"],
                                       "format": ch["format"], "threshold": ch["threshold"],
                                       "scale": ch.get("scale"), "source": ch["source"]})
            out.append((co.ticker, co.sector, r))
        raw[d] = out
    t = Table(dates=dates, tickers={}, sectors={}, ok={}, params={}, values={}, scores={}, indicators=indicators)
    k = len(indicators)
    for d in dates:
        rows = [(tk, sec, _row(r, ids)) for tk, sec, r in raw[d]]
        t.tickers[d] = [x[0] for x in rows]
        t.sectors[d] = [x[1] for x in rows]
        t.ok[d] = np.array([x[2][0] for x in rows], dtype=bool)
        t.params[d] = np.array([x[2][1] for x in rows], dtype=float).reshape(len(rows), len(PARAMS))
        t.values[d] = np.array([x[2][2] for x in rows], dtype=float).reshape(len(rows), k)
        t.scores[d] = np.array([x[2][3] for x in rows], dtype=float).reshape(len(rows), k)
        q = {}
        for j, (key, *_rest) in enumerate(PARAMS):
            # margine e rendimento: solo le aziende con flussi positivi (per le altre non hanno senso)
            col = t.params[d][:, j] if j < 4 else t.params[d][t.ok[d], j]
            q[key] = _quart(col)
        for j, ind in enumerate(indicators):
            q[ind["id"]] = _quart(t.values[d][:, j])
        t.quartiles[d] = q
    return t


def table_for(ds_path: Path, load_ds) -> Table:
    """Tabella dalla memoria, dalla cache su disco, oppure calcolata e salvata. Il pacchetto dati
    (`load_ds()`, pesante) si carica solo se la tabella va calcolata."""
    with _lock:
        if ds_path in _tables:
            return _tables[ds_path]
        path = CACHE_DIR / f"{ds_path.stem}_{_code_stamp()}.pkl"
        if path.exists():
            with path.open("rb") as f:
                t = pickle.load(f)
        else:
            t = build(load_ds())
            CACHE_DIR.mkdir(parents=True, exist_ok=True)
            for old in CACHE_DIR.glob(f"{ds_path.stem}_*.pkl"):
                old.unlink(missing_ok=True)
            with path.open("wb") as f:
                pickle.dump(t, f, protocol=pickle.HIGHEST_PROTOCOL)
        _tables.clear()  # una sola tabella in memoria
        _tables[ds_path] = t
        return t


# --- Risposte per l'interfaccia ----------------------------------------------------------

def _js(v) -> Optional[float]:
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else round(float(v), 5)


def overview(t: Table) -> dict:
    """Date disponibili, parametri, indicatori, soglie predefinite e quartili dell'indice a ogni data."""
    s = Settings()
    return {
        "dates": [d.isoformat() for d in t.dates],
        "params": [{"key": k, "label": lbl, "setting": st, "format": fmt, "default": getattr(s, st)}
                   for k, lbl, st, fmt in PARAMS],
        "areas": AREAS,
        "indicators": t.indicators,
        "quartiles": {d.isoformat(): t.quartiles[d] for d in t.dates},
        "valuation": {"discount_rate": s.discount_rate, "max_growth": s.max_growth,
                      "terminal_growth": s.terminal_growth, "exit_multiple": s.exit_multiple},
    }


def at_date(t: Table, d: date, names: dict[str, str]) -> dict:
    """I 6 parametri di tutte le aziende dell'indice alla data (per le distribuzioni)."""
    p = t.params[d]
    return {"date": d.isoformat(), "rows": [
        {"t": tk, "n": names.get(tk), "sec": sec, "ok": bool(t.ok[d][i]), "p": [_js(v) for v in p[i]]}
        for i, (tk, sec) in enumerate(zip(t.tickers[d], t.sectors[d]))]}


def _point(d: date, ok, p, v, s, in_index: bool) -> dict:
    return {"d": d.isoformat(), "ok": bool(ok), "p": [_js(x) for x in p], "v": [_js(x) for x in v],
            "s": [_js(x) for x in s], "idx": in_index}


_extra: dict[tuple, dict[date, tuple]] = {}  # aziende fuori indice già calcolate (tabella, ticker, T1, date dei dati)


def _outside(t: Table, ticker: str, t1: float, dates: list[date]) -> dict[date, tuple]:
    """Parametri di un'azienda alle date in cui non era nell'indice, calcolati al momento dai suoi bilanci
    standard nel DB (la stessa fotografia "point-in-time" usata per le aziende dell'indice)."""
    from . import db, history

    co = db.get_company(ticker) or {}
    key = (id(t), ticker, t1, co.get("standard_updated_at"), co.get("prices_updated_at"))  # nuovo batch = ricalcolo
    if key not in _extra:
        h = history.load(ticker)
        ids = {ind["id"]: j for j, ind in enumerate(t.indicators)}
        out: dict[date, tuple] = {}
        if h is not None:
            s = Settings()
            for d in t.dates:
                try:
                    co = h.snapshot(d, t1)
                    if co is not None:
                        out[d] = _row(analyze(co, s), ids)
                except Exception:  # dati anomali a quella data: si salta
                    continue
        _extra[key] = out
    return {d: r for d, r in _extra[key].items() if d in dates}


def company(t: Table, ticker: str, t1: Optional[float] = None) -> list[dict]:
    """Storia di un'azienda a ogni data: dalla tabella quando era nell'indice, altrimenti (se `t1` è dato)
    calcolata al momento. `idx` dice se a quella data l'azienda era nell'S&P 500."""
    points, missing = {}, []
    for d in t.dates:
        try:
            i = t.tickers[d].index(ticker)
        except ValueError:
            missing.append(d)
            continue
        points[d] = _point(d, t.ok[d][i], t.params[d][i], t.values[d][i], t.scores[d][i], True)
    if t1 is not None and missing:
        for d, (ok, p, v, s) in _outside(t, ticker, t1, missing).items():
            points[d] = _point(d, ok, p, v, s, False)
    return [points[d] for d in sorted(points)]


def nearest(t: Table, wanted: Optional[date]) -> date:
    if not t.dates:
        raise ValueError("Nessuna data disponibile")
    if wanted is None:
        return t.dates[-1]
    past = [d for d in t.dates if d <= wanted]
    return past[-1] if past else t.dates[0]
