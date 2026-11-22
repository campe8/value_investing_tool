"""Backtest delle strategie sui dati storici (bilanci SEC + storico prezzi).

Schema (per ogni data di partenza x):
  1. la strategia valuta le aziende con i bilanci degli anni [x - T1, x] noti a x e il prezzo di x;
  2. il portafoglio viene tenuto da x a x + T2, ribilanciandolo ogni trimestre: a ogni
     trimestre la strategia rivaluta le aziende con i dati noti in quel momento;
  3. il risultato è il rendimento annuo composto su [x, x + T2], dividendi inclusi.
Ripetendo per ogni trimestre come data di partenza si ottiene una distribuzione di risultati,
confrontata con l'S&P 500 (SPY) e con l'intero universo a pesi uguali.

Giudizio sul rendimento annuo: < 10% scarso, 10-15% buono, 15-20% ottimo, > 20% eccellente.

    python -m vit.backtest --universe sp500 --start 2012-01-01 --t1 5 --t2 3
    python -m vit.backtest --param target_return=0.12 --param max_positions=15
"""
from __future__ import annotations

import argparse
import math
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import date
from typing import Optional

from . import db, history
from .strategies import STRATEGIES, Strategy

RATINGS = [(0.20, "eccellente"), (0.15, "ottimo"), (0.10, "buono"), (float("-inf"), "scarso")]


def rating(annual_return: Optional[float]) -> Optional[str]:
    if annual_return is None:
        return None
    return next(label for threshold, label in RATINGS if annual_return >= threshold)


@dataclass
class Config:
    start: date = date(2012, 1, 1)
    end: date = field(default_factory=date.today)
    t1_years: float = 5          # anni di bilanci considerati a ogni valutazione
    t2_years: float = 3          # durata di ogni finestra di test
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


# --- Dati --------------------------------------------------------------------

class Universe:
    """Storici dei titoli caricati una volta e fotografie per data, riutilizzate tra le prove."""

    def __init__(self, tickers: list[str], cfg: Config, name: Optional[str] = None):
        self.name, self.cfg = name, cfg
        with ThreadPoolExecutor(max_workers=8) as ex:
            loaded = list(ex.map(history.load, tickers))
        self.histories = {h.ticker: h for h in loaded if h is not None}
        self.missing = sorted(set(tickers) - set(self.histories))
        self.bench = self._load_benchmark(cfg.benchmark)
        self.dates = quarter_dates(cfg.start, cfg.end)
        self._snapshots: dict[date, list] = {}

    @staticmethod
    def _load_benchmark(ticker: str):
        from . import data_provider

        if db.last_price_date(ticker) is None:
            data_provider.update_prices(ticker)
        prices = db.get_prices(ticker)
        return ([p["date"] for p in prices], [p["adj_close"] for p in prices])

    def snapshots(self, d: date) -> list:
        if d not in self._snapshots:
            snaps = []
            for h in self.histories.values():
                try:
                    co = h.snapshot(d, self.cfg.t1_years)
                except Exception:  # dati anomali di un titolo: escluso a quella data
                    co = None
                if co is not None:
                    snaps.append(co)
            self._snapshots[d] = snaps
        return self._snapshots[d]

    def total_return(self, ticker: str, d0: date, d1: date) -> Optional[float]:
        h = self.histories[ticker]
        a, b = h.adj_close(d0), h.adj_close(d1)
        return b / a - 1 if a and b else None

    def bench_return(self, d0: date, d1: date) -> Optional[float]:
        from bisect import bisect_right

        dates, adj = self.bench
        i, j = bisect_right(dates, d0), bisect_right(dates, d1)
        return adj[j - 1] / adj[i - 1] - 1 if i and j else None


# --- Simulazione -------------------------------------------------------------

def simulate(strategy: Strategy, params: dict, u: Universe) -> dict:
    cfg = u.cfg
    quarters, prev_weights = [], {}
    cash_q = (1 + cfg.cash_return) ** 0.25 - 1
    for d0, d1 in zip(u.dates, u.dates[1:]):
        snaps = u.snapshots(d0)
        weights = strategy.select(snaps, params) if snaps else {}
        rets = {t: u.total_return(t, d0, d1) for t in weights}
        rets = {t: (r if r is not None else 0.0) for t, r in rets.items()}
        invested = sum(weights.values())
        turnover = sum(abs(weights.get(t, 0) - prev_weights.get(t, 0)) for t in set(weights) | set(prev_weights))
        gross = sum(w * rets[t] for t, w in weights.items()) + (1 - invested) * cash_q
        net = gross - turnover * cfg.cost
        # pesi a fine trimestre (dopo l'andamento dei prezzi), per il calcolo dei costi al prossimo ribilanciamento
        prev_weights = {t: w * (1 + rets[t]) / (1 + gross) for t, w in weights.items()} if gross > -1 else {}
        universe_rets = [r for co in snaps if (r := u.total_return(co.ticker, d0, d1)) is not None]
        quarters.append({
            "date": d0.isoformat(), "return": net, "benchmark": u.bench_return(d0, d1),
            "equal_weight": statistics.fmean(universe_rets) if universe_rets else None,
            "invested": invested, "turnover": turnover, "evaluated": len(snaps),
            "holdings": [{"ticker": t, "weight": round(w, 4), "return": round(rets[t], 4)}
                         for t, w in sorted(weights.items(), key=lambda x: -x[1])],
        })
    return {"quarters": quarters, "metrics": _metrics(quarters, cfg)}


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


def _metrics(quarters: list[dict], cfg: Config) -> dict:
    rets = [q["return"] for q in quarters]
    bench = [q["benchmark"] for q in quarters]
    ew = [q["equal_weight"] for q in quarters]
    n = round(cfg.t2_years * 4)
    windows = []
    for k in range(0, len(quarters) - n + 1):
        r, b = _annualized(rets[k:k + n]), _annualized(bench[k:k + n])
        windows.append({"start": quarters[k]["date"], "return": r, "benchmark": b, "rating": rating(r),
                        "beats_benchmark": None if r is None or b is None else r > b})
    wr = [w["return"] for w in windows if w["return"] is not None]
    beats = [w["beats_benchmark"] for w in windows if w["beats_benchmark"] is not None]
    full = _annualized(rets)
    median = statistics.median(wr) if wr else None
    return {
        "annual_return": full, "rating": rating(full),
        "benchmark_annual_return": _annualized(bench), "equal_weight_annual_return": _annualized(ew),
        "volatility": statistics.pstdev(rets) * 2 if len(rets) > 1 else None,
        "max_drawdown": _max_drawdown(rets) if rets else None,
        "avg_invested": statistics.fmean(q["invested"] for q in quarters) if quarters else None,
        "avg_positions": statistics.fmean(len(q["holdings"]) for q in quarters) if quarters else None,
        "windows": {
            "count": len(windows), "years": cfg.t2_years,
            "median": median, "median_rating": rating(median),
            "mean": statistics.fmean(wr) if wr else None, "min": min(wr, default=None), "max": max(wr, default=None),
            "beat_benchmark_pct": sum(beats) / len(beats) if beats else None,
            "ratings": {label: sum(1 for w in windows if w["rating"] == label) for _, label in RATINGS},
            "detail": windows,
        },
    }


def run(strategy_id: str, overrides: dict, u: Universe, save: bool = True) -> dict:
    strategy = STRATEGIES[strategy_id]
    params = strategy.resolve(overrides)
    result = simulate(strategy, params, u)
    cfg = asdict(u.cfg) | {"start": u.cfg.start.isoformat(), "end": u.cfg.end.isoformat(),
                           "tickers": len(u.histories), "missing": u.missing}
    if save:
        result["id"] = db.save_backtest(strategy_id, params, u.name, cfg, result["metrics"], result["quarters"])
    result["params"], result["config"] = params, cfg
    return result


# --- Riga di comando ---------------------------------------------------------

def _pct(v: Optional[float], d: int = 1) -> str:
    return "  n/d" if v is None else f"{v * 100:+.{d}f}%"


def report(res: dict) -> str:
    m, w = res["metrics"], res["metrics"]["windows"]
    lines = [
        f"Periodo {res['config']['start']} → {res['config']['end']}, {res['config']['tickers']} titoli con dati SEC, "
        f"T1 = {res['config']['t1_years']} anni, T2 = {res['config']['t2_years']} anni, ribilanciamento trimestrale",
        f"Parametri: {', '.join(f'{k}={v:g}' for k, v in res['params'].items())}",
        "",
        f"Rendimento annuo sull'intero periodo: {_pct(m['annual_return'])}  → {m['rating']}",
        f"  S&P 500 (SPY):                      {_pct(m['benchmark_annual_return'])}",
        f"  universo a pesi uguali:             {_pct(m['equal_weight_annual_return'])}",
        f"Volatilità annua {_pct(m['volatility'])}, perdita massima {_pct(m['max_drawdown'])}, "
        f"investito in media {_pct(m['avg_invested'], 0)}, titoli in media {m['avg_positions']:.1f}",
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
    ap.add_argument("--universe", default="sp500", choices=list(UNIVERSES))
    ap.add_argument("--start", type=date.fromisoformat, default=Config.start)
    ap.add_argument("--end", type=date.fromisoformat, default=date.today())
    ap.add_argument("--t1", type=float, default=Config.t1_years, help="anni di bilanci per la valutazione")
    ap.add_argument("--t2", type=float, default=Config.t2_years, help="anni di ogni finestra di test")
    ap.add_argument("--cost", type=float, default=Config.cost, help="costo per operazione (0.001 = 0,1%%)")
    ap.add_argument("--param", action="append", default=[], metavar="NOME=VALORE")
    ap.add_argument("--no-save", action="store_true")
    args = ap.parse_args(argv)

    overrides = dict(p.split("=", 1) for p in args.param)
    cfg = Config(start=args.start, end=args.end, t1_years=args.t1, t2_years=args.t2, cost=args.cost)
    try:
        t0 = time.time()
        u = Universe(UNIVERSES[args.universe]["tickers"], cfg, args.universe)
        print(f"Caricati {len(u.histories)} titoli ({len(u.missing)} senza dati SEC) in {time.time() - t0:.0f}s")
        t0 = time.time()
        res = run(args.strategy, overrides, u, save=not args.no_save)
        print(f"Simulazione: {time.time() - t0:.0f}s\n")
        print(report(res))
        return 0
    except (db.DatabaseError, ValueError) as e:
        print(str(e), file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
