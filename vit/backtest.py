"""Backtest delle strategie sui dati storici (bilanci SEC + storico prezzi).

Schema (per ogni data di partenza x):
  1. la strategia valuta le aziende con i bilanci degli anni [x - T1, x] noti a x e il prezzo di x;
  2. il portafoglio viene tenuto da x a x + T2, ribilanciandolo ogni trimestre: a ogni
     trimestre la strategia rivaluta le aziende con i dati noti in quel momento;
  3. il risultato è il rendimento annuo composto su [x, x + T2], dividendi inclusi.
Ripetendo per ogni trimestre come data di partenza si ottiene una distribuzione di risultati,
confrontata con l'S&P 500 (SPY) e con l'universo a pesi uguali.

Universo "sp500_storico" (predefinito): a ogni trimestre solo le aziende che erano nell'S&P 500
in quel momento, comprese quelle poi uscite (se i loro dati sono disponibili). Evita la
distorsione da sopravvivenza dell'universo "sp500" (lista di oggi).

Velocità: fotografie delle aziende e rendimenti trimestrali non dipendono dai parametri della
strategia; vengono calcolati una volta e salvati in `.cache/backtest/` (si rigenerano da soli
quando cambiano i dati nel DB). Più combinazioni di parametri girano in parallelo.

Giudizio sul rendimento annuo: < 10% scarso, 10-15% buono, 15-20% ottimo, > 20% eccellente.

    python -m vit.backtest --start 2012-01-01 --t1 5 --t2 3
    python -m vit.backtest --param target_return=0.12 --param max_positions=15
    python -m vit.backtest --universe sp500        # lista di oggi (con distorsione)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pickle
import statistics
import sys
import time
from bisect import bisect_right
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable, Optional

from . import db, history
from .models import CompanyData
from .strategies import STRATEGIES, Limits, Strategy, let_run

RATINGS = [(0.20, "eccellente"), (0.15, "ottimo"), (0.10, "buono"), (float("-inf"), "scarso")]
CACHE_DIR = Path(__file__).resolve().parent.parent / ".cache" / "backtest"
HISTORICAL_SP500 = "sp500_storico"


def rating(annual_return: Optional[float]) -> Optional[str]:
    if annual_return is None:
        return None
    return next(label for threshold, label in RATINGS if annual_return >= threshold)


@dataclass
class Config:
    start: date = date(2012, 1, 1)
    end: date = field(default_factory=date.today)
    t1_years: float = 5          # anni di bilanci considerati a ogni valutazione
    t2_years: float = 3          # durata di ogni finestra di test (solo per le metriche)
    cost: float = 0.001          # costo per unità di controvalore scambiato (0,1%)
    cash_return: float = 0.0     # rendimento annuo della liquidità
    benchmark: str = "SPY"


def quarter_dates(start: date, end: date) -> list[date]:
    """Primo giorno di ogni trimestre tra start e end."""
    out = []
    y, m = start.year, ((start.month - 1) // 3) * 3 + 1
    d = date(y, m, 1)
    if d < start:
        m += 3
    while True:
        if m > 12:
            y, m = y + 1, m - 12
        d = date(y, m, 1)
        if d > end:
            return out
        out.append(d)
        m += 3


# --- Pacchetto dati (indipendente dai parametri della strategia) -------------

@dataclass
class Dataset:
    """Tutto ciò che serve a simulare una strategia, già calcolato per ogni trimestre."""
    name: str
    start: date
    end: date
    t1_years: float
    benchmark: str
    dates: list[date]
    snapshots: dict[date, list[CompanyData]]        # aziende valutabili a inizio trimestre
    returns: dict[date, dict[str, float]]           # rendimento totale nel trimestre, per titolo
    bench: dict[date, Optional[float]]              # rendimento del riferimento nel trimestre
    members: dict[date, int]                        # componenti dell'indice a quella data (copertura)
    tickers: int = 0
    missing: list[str] = field(default_factory=list)

    def quarter_returns(self, d: date) -> dict[str, float]:
        return self.returns.get(d, {})


def _code_stamp() -> str:
    """Impronta del codice che costruisce le fotografie dai bilanci standard: se cambia, i pacchetti dati
    vanno ricalcolati (un cambio delle regole dei campi standard arriva invece come dato, con il batch)."""
    return hashlib.sha1((Path(__file__).parent / "history.py").read_bytes()).hexdigest()[:10]


def _data_stamp() -> str:
    """Impronta dei dati nel DB: cambia quando si scaricano prezzi, bilanci o composizione dell'indice."""
    with db._conn() as c:
        # Al giorno: aprire il grafico di un titolo aggiorna i suoi prezzi, ma non deve far ricalcolare tutto
        # Solo le aziende passate dall'S&P 500: analizzarne un'altra (Focus, Bilancio) non invalida le cache
        r = c.execute("SELECT COUNT(*) n, MAX(prices_updated_at)::date p, MAX(standard_updated_at) s "
                      "FROM companies WHERE ticker IN (SELECT ticker FROM sp500_componenti "
                      "UNION SELECT added FROM sp500_modifiche UNION SELECT removed FROM sp500_modifiche)").fetchone()
        m = c.execute("SELECT COUNT(*) n FROM sp500_modifiche").fetchone()
    return f"{r['n']}|{r['p']}|{r['s']}|{m['n']}"


def _universe_spec(universe: str, dates: list[date]) -> tuple[list[str], Callable[[date], Optional[set[str]]]]:
    """Ticker da caricare e funzione "componenti a una data" (None = tutti)."""
    from .universes import UNIVERSES

    if universe == HISTORICAL_SP500:
        from . import sp500

        per_date = {d: sp500.members_at(d) for d in dates}
        tickers = sorted(set().union(*per_date.values())) if per_date else []
        return tickers, per_date.get
    if universe not in UNIVERSES:
        raise ValueError(f"Universo sconosciuto: {universe}")
    return list(UNIVERSES[universe]["tickers"]), lambda d: None


def build_dataset(universe: str, cfg: Config, progress: Callable[[str], None] = lambda s: None) -> Dataset:
    dates = quarter_dates(cfg.start, cfg.end)
    tickers, members_at = _universe_spec(universe, dates)
    progress(f"Caricamento di {len(tickers)} titoli dal DB…")
    with ThreadPoolExecutor(max_workers=8) as ex:
        loaded = [h for h in ex.map(history.load, tickers) if h is not None]
    hist = {h.ticker: h for h in loaded}

    bp = db.get_prices(cfg.benchmark)
    if not bp:
        raise ValueError(f"Prezzi del riferimento {cfg.benchmark} non presenti nel DB: lanciare il batch "
                         "(python -m vit.batch)")
    b_dates, b_adj = [p["date"] for p in bp], [p["adj_close"] for p in bp]

    def bench_ret(d0, d1):
        i, j = bisect_right(b_dates, d0), bisect_right(b_dates, d1)
        return b_adj[j - 1] / b_adj[i - 1] - 1 if i and j else None

    progress("Fotografie delle aziende e rendimenti trimestrali…")
    snapshots, returns, bench, members = {}, {}, {}, {}
    for d0, d1 in zip(dates, dates[1:]):
        allowed = members_at(d0)
        members[d0] = len(allowed) if allowed is not None else len(tickers)
        snaps, rets = [], {}
        for t, h in hist.items():
            if allowed is not None and t not in allowed:
                continue
            try:
                co = h.snapshot(d0, cfg.t1_years)
            except Exception:  # dati anomali di un titolo: escluso a quella data
                co = None
            if co is None:
                continue
            a, b = h.adj_close(d0), h.adj_close(d1)  # se il titolo smette di quotare: ultimo prezzo, poi liquidità
            if not a or not b:
                continue
            snaps.append(co)
            rets[t] = b / a - 1
        snapshots[d0], returns[d0], bench[d0] = snaps, rets, bench_ret(d0, d1)
    return Dataset(name=universe, start=cfg.start, end=cfg.end, t1_years=cfg.t1_years, benchmark=cfg.benchmark,
                   dates=dates, snapshots=snapshots, returns=returns, bench=bench, members=members,
                   tickers=len(hist), missing=sorted(set(tickers) - set(hist)))


def _hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj).encode()).hexdigest()[:10]


def dataset_path(universe: str, cfg: Config) -> Path:
    """File di cache: dipende dai dati nel DB (impronta) e da universo, trimestri, T1, riferimento."""
    dates = quarter_dates(cfg.start, cfg.end)
    key = [universe, dates[0].isoformat() if dates else "", dates[-1].isoformat() if dates else "",
           cfg.t1_years, cfg.benchmark, 3, _code_stamp()]
    return CACHE_DIR / f"{universe}_{_hash(_data_stamp())}_{_hash(key)}.pkl"


def load_dataset(universe: str, cfg: Config, progress: Callable[[str], None] = lambda s: None) -> tuple[Dataset, Path]:
    """Pacchetto dati dalla cache su disco, oppure calcolato e salvato."""
    path = dataset_path(universe, cfg)
    if path in _memory:
        return _memory[path], path
    if path.exists():
        progress(f"Dati dalla cache ({path.name})")
        with path.open("rb") as f:
            ds = pickle.load(f)
        _remember(path, ds)
        return ds, path
    ds = build_dataset(universe, cfg, progress)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = path.name.split("_")[-2]
    for old in CACHE_DIR.glob(f"{universe}_*.pkl"):  # cache costruite con dati ormai superati
        if old.name.split("_")[-2] != stamp:
            old.unlink(missing_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as f:
        pickle.dump(ds, f, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)
    _remember(path, ds)
    return ds, path


_memory: dict[Path, Dataset] = {}  # pacchetti già caricati in questo processo (es. il server web)


def _remember(path: Path, ds: Dataset) -> None:
    if len(_memory) >= 1:  # un solo pacchetto in memoria (circa 160 MB ciascuno)
        _memory.pop(next(iter(_memory)))
    _memory[path] = ds


# --- Simulazione -------------------------------------------------------------

def simulate(strategy: Strategy, params: dict, ds, cfg: Config, limits: Optional[Limits] = None) -> dict:
    quarters, prev_weights = [], {}
    cash_q = (1 + cfg.cash_return) ** 0.25 - 1
    for d0 in ds.dates[:-1]:
        snaps = ds.snapshots.get(d0, [])
        qret = ds.quarter_returns(d0)
        weights = strategy.select(snaps, params, limits) if snaps else {}
        if limits and limits.rebalance == "let_run":
            weights = let_run(weights, prev_weights)
        rets = {t: qret.get(t, 0.0) for t in weights}
        invested = sum(weights.values())
        turnover = sum(abs(weights.get(t, 0) - prev_weights.get(t, 0)) for t in set(weights) | set(prev_weights))
        gross = sum(w * rets[t] for t, w in weights.items()) + (1 - invested) * cash_q
        net = gross - turnover * cfg.cost
        # pesi a fine trimestre (dopo l'andamento dei prezzi), per i costi del prossimo ribilanciamento
        prev_weights = {t: w * (1 + rets[t]) / (1 + gross) for t, w in weights.items()} if gross > -1 else {}
        quarters.append({
            "date": d0.isoformat(), "return": net, "benchmark": ds.bench.get(d0),
            "equal_weight": statistics.fmean(qret.values()) if qret else None,
            "invested": invested, "turnover": turnover, "evaluated": len(snaps), "members": ds.members.get(d0),
            "holdings": [{"ticker": t, "weight": round(w, 4), "return": round(rets[t], 4)}
                         for t, w in sorted(weights.items(), key=lambda x: -x[1])],
        })
    return {"quarters": quarters, "metrics": metrics(quarters, cfg.t2_years)}


def _annualized(rets: list[Optional[float]]) -> Optional[float]:
    if not rets or any(r is None for r in rets):
        return None
    growth = math.prod(1 + r for r in rets)
    return growth ** (4 / len(rets)) - 1 if growth > 0 else -1.0


def _max_drawdown(rets: list[float]) -> float:
    peak = value = 1.0
    worst = 0.0
    for r in rets:
        value *= 1 + r
        peak = max(peak, value)
        worst = min(worst, value / peak - 1)
    return worst


def metrics(quarters: list[dict], t2_years: float) -> dict:
    rets = [q["return"] for q in quarters]
    bench = [q["benchmark"] for q in quarters]
    ew = [q["equal_weight"] for q in quarters]
    n = round(t2_years * 4)
    windows = []
    for k in range(0, len(quarters) - n + 1):
        r, b = _annualized(rets[k:k + n]), _annualized(bench[k:k + n])
        windows.append({"start": quarters[k]["date"], "return": r, "benchmark": b, "rating": rating(r),
                        "beats_benchmark": None if r is None or b is None else r > b})
    wr = [w["return"] for w in windows if w["return"] is not None]
    beats = [w["beats_benchmark"] for w in windows if w["beats_benchmark"] is not None]
    full = _annualized(rets)
    median = statistics.median(wr) if wr else None
    cover = [q["evaluated"] / q["members"] for q in quarters if q.get("members")]
    return {
        "annual_return": full, "rating": rating(full),
        "benchmark_annual_return": _annualized(bench), "equal_weight_annual_return": _annualized(ew),
        "volatility": statistics.pstdev(rets) * 2 if len(rets) > 1 else None,
        "max_drawdown": _max_drawdown(rets) if rets else None,
        "avg_invested": statistics.fmean(q["invested"] for q in quarters) if quarters else None,
        "avg_positions": statistics.fmean(len(q["holdings"]) for q in quarters) if quarters else None,
        "coverage": statistics.fmean(cover) if cover else None,
        "windows": {
            "count": len(windows), "years": t2_years,
            "median": median, "median_rating": rating(median),
            "mean": statistics.fmean(wr) if wr else None, "min": min(wr, default=None), "max": max(wr, default=None),
            "beat_benchmark_pct": sum(beats) / len(beats) if beats else None,
            "ratings": {label: sum(1 for w in windows if w["rating"] == label) for _, label in RATINGS},
            "detail": windows,
        },
    }


# --- Esecuzione (anche in parallelo) -----------------------------------------

def _config_dict(ds: Dataset, cfg: Config) -> dict:
    return asdict(cfg) | {"start": cfg.start.isoformat(), "end": cfg.end.isoformat(), "universe": ds.name,
                          "tickers": ds.tickers, "missing": len(ds.missing)}


def run(strategy_id: str, overrides: dict, ds: Dataset, cfg: Config, limits: Optional[Limits] = None,
        save: bool = True, strategy_ref: Optional[int] = None, extra_config: Optional[dict] = None) -> dict:
    """Esegue il backtest. `strategy_ref` collega il risultato a una strategia salvata (tabella `strategie`)."""
    strategy = STRATEGIES[strategy_id]
    params = strategy.resolve(overrides)
    limits = limits or Limits()
    result = simulate(strategy, params, ds, cfg, limits)
    result["params"], result["limits"] = params, limits.to_dict()
    result["config"] = _config_dict(ds, cfg) | {"limits": limits.to_dict()} | (extra_config or {})
    if save:
        result["id"] = db.save_backtest(strategy_id, params, ds.name, result["config"], result["metrics"],
                                        result["quarters"], strategy_ref)
    return result


_worker_ds: Optional[Dataset] = None


def _worker_init(path: str) -> None:
    global _worker_ds
    with open(path, "rb") as f:
        _worker_ds = pickle.load(f)


def _worker_run(args: tuple) -> dict:
    strategy_id, overrides, cfg, limits = args
    return run(strategy_id, overrides, _worker_ds, cfg, limits, save=False)


def run_many(strategy_id: str, overrides_list: list[dict], ds_path: Path, cfg: Config, limits: Optional[Limits] = None,
             workers: Optional[int] = None, on_result: Callable[[int, dict], None] = lambda i, r: None) -> list[dict]:
    """Più combinazioni di parametri in parallelo (un processo per core, dati caricati una volta per processo)."""
    workers = max(1, min(workers or (os.cpu_count() or 2) - 1, len(overrides_list)))
    results: list[Optional[dict]] = [None] * len(overrides_list)
    with ProcessPoolExecutor(max_workers=workers, initializer=_worker_init, initargs=(str(ds_path),)) as ex:
        futures = {ex.submit(_worker_run, (strategy_id, o, cfg, limits)): i for i, o in enumerate(overrides_list)}
        from concurrent.futures import as_completed

        for f in as_completed(futures):
            i = futures[f]
            results[i] = f.result()
            on_result(i, results[i])
    return results  # type: ignore[return-value]


# --- Riga di comando ---------------------------------------------------------

def _pct(v: Optional[float], d: int = 1) -> str:
    return "  n/d" if v is None else f"{v * 100:+.{d}f}%"


def report(res: dict) -> str:
    m, w, c = res["metrics"], res["metrics"]["windows"], res["config"]
    lines = [
        f"Universo {c['universe']}: {c['tickers']} titoli con dati, periodo {c['start']} → {c['end']}, "
        f"T1 = {c['t1_years']:g} anni, T2 = {c['t2_years']:g} anni, ribilanciamento trimestrale",
        f"Parametri: {', '.join(f'{k}={v:g}' for k, v in res['params'].items())}",
        f"Limiti: {', '.join(f'{k}={v}' for k, v in res['limits'].items())}",
        "",
        f"Rendimento annuo sull'intero periodo: {_pct(m['annual_return'])}  → {m['rating']}",
        f"  S&P 500 (SPY):                      {_pct(m['benchmark_annual_return'])}",
        f"  universo a pesi uguali:             {_pct(m['equal_weight_annual_return'])}",
        f"Volatilità annua {_pct(m['volatility'])}, perdita massima {_pct(m['max_drawdown'])}, "
        f"investito in media {_pct(m['avg_invested'], 0)}, titoli in media {m['avg_positions']:.1f}",
        f"Copertura media: {_pct(m['coverage'], 0).strip('+')} dei componenti dell'indice valutabili a ogni trimestre",
        "",
        f"Finestre di {w['years']:g} anni ({w['count']}): mediana {_pct(w['median'])} → {w['median_rating']}, "
        f"media {_pct(w['mean'])}, peggiore {_pct(w['min'])}, migliore {_pct(w['max'])}",
        f"  battono l'S&P 500 nel {_pct(w['beat_benchmark_pct'], 0).strip('+')} dei casi; giudizi: "
        + ", ".join(f"{k} {v}" for k, v in w["ratings"].items()),
    ]
    if "id" in res:
        lines.append(f"\nSalvato come backtest n. {res['id']}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    from .universes import UNIVERSES

    ap = argparse.ArgumentParser(prog="python -m vit.backtest", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--strategy", default="giudizio_tool", choices=list(STRATEGIES))
    ap.add_argument("--universe", default=HISTORICAL_SP500, choices=[HISTORICAL_SP500, *UNIVERSES])
    ap.add_argument("--start", type=date.fromisoformat, default=Config.start)
    ap.add_argument("--end", type=date.fromisoformat, default=date.today())
    ap.add_argument("--t1", type=float, default=Config.t1_years, help="anni di bilanci per la valutazione")
    ap.add_argument("--t2", type=float, default=Config.t2_years, help="anni di ogni finestra di test")
    ap.add_argument("--cost", type=float, default=Config.cost, help="costo per operazione (0.001 = 0,1%%)")
    ap.add_argument("--param", action="append", default=[], metavar="NOME=VALORE")
    ap.add_argument("--limit", action="append", default=[], metavar="NOME=VALORE",
                    help="limiti del portafoglio: max_positions, max_weight, max_per_sector, min_market_cap (mld USD)")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)

    overrides = dict(p.split("=", 1) for p in args.param)
    cfg = Config(start=args.start, end=args.end, t1_years=args.t1, t2_years=args.t2, cost=args.cost)
    try:
        t0 = time.time()
        ds, _ = load_dataset(args.universe, cfg, progress=print)
        print(f"Dati pronti in {time.time() - t0:.0f}s")
        t0 = time.time()
        def _value(v: str):
            try:
                return float(v)
            except ValueError:
                return v.split(",") if "," in v else v  # es. weighting=score, exclude_sectors=Energy,Utilities

        limits = Limits.from_dict({k: _value(v) for k, v in (p.split("=", 1) for p in args.limit)})
        res = run(args.strategy, overrides, ds, cfg, limits, save=not args.no_save)
        print(f"Simulazione: {time.time() - t0:.1f}s\n")
        print(report(res))
        return 0
    except (db.DatabaseError, ValueError, RuntimeError) as e:
        print(str(e), file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
