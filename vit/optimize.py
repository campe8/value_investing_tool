"""Ottimizzazione dei parametri di una strategia.

L'utente fissa limiti e vincoli e indica, per ogni parametro, un valore fisso oppure un intervallo
da esplorare. Il motore prova le combinazioni (tutte, se sono poche; altrimenti un campione casuale
affinato intorno alle migliori), ognuna con un backtest completo, e le confronta con un criterio.

Per non scegliere parametri che funzionano solo sul passato per caso, il periodo è diviso in due:
- addestramento (la prima parte): il criterio si calcola solo qui e decide la combinazione migliore;
- verifica (la parte finale): mai usata per scegliere; mostra come la combinazione si comporta
  su anni che l'ottimizzazione non ha visto.
Il backtest è una simulazione continua sull'intero periodo; addestramento e verifica ne sono
due tratti (le decisioni di ogni trimestre usano comunque solo i dati noti in quel momento).

Le ottimizzazioni girano in background nel server (`start`) e sono salvate nella tabella
`ottimizzazioni`.
"""
from __future__ import annotations

import itertools
import math
import os
import pickle
import random
import threading
import time
import traceback
from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional

from . import backtest, db
from .strategies import STRATEGIES, Limits

OBJECTIVES = {
    "window_median": "Rendimento annuo mediano delle finestre T2",
    "annual_return": "Rendimento annuo sull'intero periodo",
    "beat_pct": "Quota di finestre che battono l'S&P 500",
    "calmar": "Rendimento annuo / perdita massima (rischio)",
}
MAX_VALUES_PER_PARAM = 30
GOOD_RETURN = 0.10      # soglia del giudizio "buono" (rendimento annuo)
WORKER_MB = 260         # memoria di un processo di calcolo (pacchetto dati + simulazione)
COMBOS_PER_MIN_PER_WORKER = 5  # combinazioni al minuto per processo (stima)
RESERVED_MB = 700       # margine lasciato al sistema e agli altri programmi


def available_memory_mb() -> Optional[float]:
    """Memoria fisica libera in MB (None se non misurabile)."""
    try:
        if os.name == "nt":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MemoryStatus()
            st.dwLength = ctypes.sizeof(st)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return st.ullAvailPhys / 2**20
            return None
        return os.sysconf("SC_AVPHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2**20
    except (OSError, ValueError, AttributeError):
        return None


def default_workers() -> int:
    """Processi in parallelo: limitati dai core e dalla memoria libera (almeno 1)."""
    by_cpu = max(1, (os.cpu_count() or 2) - 1)
    free = available_memory_mb()
    if free is None:
        return min(by_cpu, 4)
    return max(1, min(by_cpu, int((free - RESERVED_MB) // WORKER_MB)))
MAX_EVALS = 2000


# --- Spazio di ricerca --------------------------------------------------------

def param_values(lo: float, hi: float, step: float) -> list[float]:
    """Valori da lo a hi (inclusi) a passi di step, arrotondati per evitare 0,30000000004."""
    if step <= 0 or hi < lo:
        raise ValueError("Intervallo non valido: serve minimo ≤ massimo e passo > 0")
    n = int(math.floor((hi - lo) / step + 1e-9)) + 1
    if n > MAX_VALUES_PER_PARAM:
        raise ValueError(f"Troppi valori ({n}) per un parametro: al massimo {MAX_VALUES_PER_PARAM}, aumentare il passo")
    return [round(lo + i * step, 10) for i in range(n)]


def grid_size(values: dict[str, list[float]]) -> int:
    return math.prod(len(v) for v in values.values()) if values else 1


def initial_combos(values: dict[str, list[float]], max_evals: int, rng: random.Random) -> list[dict]:
    """Tutte le combinazioni se sono al massimo `max_evals`, altrimenti un campione casuale."""
    names = list(values)
    total = grid_size(values)
    if total <= max_evals:
        return [dict(zip(names, combo)) for combo in itertools.product(*(values[n] for n in names))]
    seen, out = set(), []
    while len(out) < max_evals:
        idx = tuple(rng.randrange(len(values[n])) for n in names)
        if idx not in seen:
            seen.add(idx)
            out.append({n: values[n][i] for n, i in zip(names, idx)})
    return out


def neighbours(combo: dict, values: dict[str, list[float]]) -> list[dict]:
    """Combinazioni che differiscono di un passo in un solo parametro."""
    out = []
    for n, vals in values.items():
        i = vals.index(combo[n])
        for j in (i - 1, i + 1):
            if 0 <= j < len(vals):
                out.append(combo | {n: vals[j]})
    return out


def _key(combo: dict) -> tuple:
    return tuple(sorted(combo.items()))


# --- Valutazione --------------------------------------------------------------

def split_date(start: date, end: date, train_fraction: float) -> date:
    """Data di separazione addestramento / verifica, arrotondata al trimestre."""
    dates = backtest.quarter_dates(start, end)
    # l'ultima data chiude l'ultimo trimestre: la verifica deve avere almeno un trimestre
    k = min(max(1, round((len(dates) - 1) * train_fraction)), max(1, len(dates) - 2))
    return dates[k]


def summary(quarters: list[dict], t2_years: float) -> dict:
    """Indicatori essenziali di un tratto di backtest."""
    if not quarters:
        return {"quarters": 0}
    m = backtest.metrics(quarters, t2_years)
    w = m["windows"]
    wr = [x["return"] for x in w["detail"] if x["return"] is not None]
    return {
        "quarters": len(quarters), "start": quarters[0]["date"],
        "annual_return": m["annual_return"], "rating": m["rating"],
        "benchmark_annual_return": m["benchmark_annual_return"],
        "window_median": w["median"], "window_rating": w["median_rating"], "windows": w["count"],
        "beat_pct": w["beat_benchmark_pct"], "max_drawdown": m["max_drawdown"],
        "avg_positions": m["avg_positions"], "avg_invested": m["avg_invested"],
        # quota di finestre T2 con giudizio almeno "buono" (per il test di conformità)
        "good_share": sum(1 for x in wr if x >= GOOD_RETURN) / len(wr) if wr else None,
    }


def conformity(r: dict, max_gap: float, min_good_share: float) -> dict:
    """Test di conformità sul periodo di verifica (finestre mai usate per scegliere):
    (a) rendimento mediano delle finestre di verifica non inferiore di oltre `max_gap` a quello
        dell'addestramento;
    (b) almeno `min_good_share` delle finestre di verifica con giudizio almeno "buono" (≥ 10%).
    Se la verifica è più corta di T2 (nessuna finestra) si usa il rendimento annuo del periodo."""
    tr, te = r.get("train") or {}, r.get("test") or {}
    if not te.get("quarters"):
        return {"passed": False, "reason": "periodo di verifica vuoto"}
    windows = te.get("windows") or 0
    train_v = tr.get("window_median") if tr.get("window_median") is not None else tr.get("annual_return")
    test_v = te.get("window_median") if windows else te.get("annual_return")
    gap = None if train_v is None or test_v is None else train_v - test_v
    gap_ok = gap is not None and gap <= max_gap + 1e-12
    share = te.get("good_share") if windows else (1.0 if (te.get("annual_return") or -1) >= GOOD_RETURN else 0.0)
    share_ok = share is not None and share >= min_good_share - 1e-12
    return {"passed": gap_ok and share_ok, "train_value": train_v, "test_value": test_v, "gap": gap, "gap_ok": gap_ok,
            "good_share": share, "share_ok": share_ok, "windows": windows}


def select_conforming(ranked: list[dict]) -> Optional[int]:
    """Posizione in classifica (per criterio in addestramento) della prima combinazione che supera
    il test di conformità; None se nessuna lo supera."""
    return next((i for i, r in enumerate(ranked) if r["conformity"]["passed"]), None)


def objective_value(s: dict, objective: str) -> Optional[float]:
    if not s or not s.get("quarters"):
        return None
    if objective == "window_median":
        return s["window_median"] if s["window_median"] is not None else s["annual_return"]
    if objective == "annual_return":
        return s["annual_return"]
    if objective == "beat_pct":
        return s["beat_pct"]
    if objective == "calmar":
        r, dd = s["annual_return"], s["max_drawdown"]
        return None if r is None or dd is None else r / max(abs(dd), 0.05)
    raise ValueError(f"Criterio sconosciuto: {objective}")


_ds: Optional[backtest.Dataset] = None


def _init(path: str) -> None:
    global _ds
    with open(path, "rb") as f:
        _ds = pickle.load(f)


def _evaluate(args: tuple) -> dict:
    """Un backtest completo, riassunto per addestramento, verifica e intero periodo (eseguito nei processi)."""
    strategy_id, params, cfg, limits, split = args
    res = backtest.simulate(STRATEGIES[strategy_id], params, _ds, cfg, limits)
    q = res["quarters"]
    s_iso = split.isoformat()
    return {
        "params": params,
        "train": summary([x for x in q if x["date"] < s_iso], cfg.t2_years),
        "test": summary([x for x in q if x["date"] >= s_iso], cfg.t2_years),
        "full": summary(q, cfg.t2_years),
    }


# --- Esecuzione ---------------------------------------------------------------

@dataclass
class Spec:
    strategy_id: str
    base_params: dict                         # valori dei parametri fissi (e di partenza)
    ranges: dict[str, dict]                   # {param: {"min", "max", "step"}}
    limits: Limits
    cfg: backtest.Config
    objective: str = "window_median"
    train_fraction: float = 0.7
    max_evals: int = 200
    max_gap: float = 0.03            # test (a): scarto massimo addestramento -> verifica (3 punti)
    min_good_share: float = 0.70     # test (b): quota minima di finestre di verifica almeno "buono"
    seed: int = 7
    values: dict[str, list[float]] = field(default_factory=dict)

    def __post_init__(self):
        strategy = STRATEGIES[self.strategy_id]
        known = {p.name for p in strategy.params}
        unknown = set(self.ranges) - known
        if unknown:
            raise ValueError(f"Parametri sconosciuti: {', '.join(sorted(unknown))}")
        if self.objective not in OBJECTIVES:
            raise ValueError(f"Criterio sconosciuto: {self.objective}")
        if not 0.3 <= self.train_fraction <= 0.9:
            raise ValueError("La quota di addestramento deve essere tra il 30% e il 90%")
        self.max_evals = max(1, min(int(self.max_evals), MAX_EVALS))
        if not 0 <= self.max_gap <= 0.5 or not 0 <= self.min_good_share <= 1:
            raise ValueError("Test di conformità: scarto tra 0 e 50 punti, quota tra 0% e 100%")
        self.values = {n: param_values(float(r["min"]), float(r["max"]), float(r["step"])) for n, r in self.ranges.items()}


def optimize(spec: Spec, ds_path, workers: Optional[int] = None,
             progress: Callable[[int, int], None] = lambda done, total: None,
             cancelled: Callable[[], bool] = lambda: False) -> dict:
    """Esegue la ricerca e restituisce il risultato (combinazione migliore, classifica, sensibilità)."""
    rng = random.Random(spec.seed)
    strategy = STRATEGIES[spec.strategy_id]
    base = strategy.resolve(spec.base_params)
    # Termine di paragone: parametri predefiniti del tool per quelli ottimizzati, gli altri come impostati
    defaults = {p.name: p.default for p in strategy.params}
    reference = base | {n: defaults[n] for n in spec.values}
    split = split_date(spec.cfg.start, spec.cfg.end, spec.train_fraction)
    total_grid = grid_size(spec.values)
    combos = initial_combos(spec.values, spec.max_evals, rng)
    exhaustive = len(combos) == total_grid
    refine_budget = 0 if exhaustive else max(10, spec.max_evals // 4)
    planned = len(combos) + refine_budget
    results: dict[tuple, dict] = {}
    workers = max(1, min(workers or default_workers(), len(combos)))

    def score(r):
        v = objective_value(r["train"], spec.objective)
        return v if v is not None else float("-inf")

    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(str(ds_path),)) as ex:
        def run_batch(batch: list[dict]) -> bool:
            futures = [ex.submit(_evaluate, (spec.strategy_id, base | c, spec.cfg, spec.limits, split)) for c in batch]
            for f in as_completed(futures):
                if cancelled():
                    for other in futures:
                        other.cancel()
                    return False
                r = f.result()
                r["combo"] = {n: r["params"][n] for n in spec.values}
                results[_key(r["combo"])] = r
                progress(len(results), planned)
            return True

        # Termine di paragone: i parametri attuali della strategia, sugli stessi periodi
        baseline = _evaluate_local(spec, reference, split, ds_path) if cancelled() is False else None
        ok = run_batch(combos)
        # Affinamento: vicini delle migliori combinazioni non ancora provati
        while ok and refine_budget > 0:
            best = sorted(results.values(), key=score, reverse=True)[:3]
            todo, seen = [], set()
            for r in best:
                for nb in neighbours(r["combo"], spec.values):
                    k = _key(nb)
                    if k not in results and k not in seen:
                        seen.add(k)
                        todo.append(nb)
            todo = todo[:refine_budget]
            if not todo:
                break
            refine_budget -= len(todo)
            ok = run_batch(todo)
        if not ok:
            raise InterruptedError("Ottimizzazione annullata")

    ranked = sorted(results.values(), key=score, reverse=True)
    for r in ranked:
        r["objective"] = objective_value(r["train"], spec.objective)
        r["objective_test"] = objective_value(r["test"], spec.objective)
        r["conformity"] = conformity(r, spec.max_gap, spec.min_good_share)
        del r["params"]
    selected_rank = select_conforming(ranked)
    robust = selected_rank is not None
    best = ranked[selected_rank] if robust else ranked[0]
    # Stabilità: media del criterio sui vicini provati della combinazione migliore
    nb_scores = [results[_key(nb)]["objective"] for nb in neighbours(best["combo"], spec.values)
                 if _key(nb) in results and results[_key(nb)]["objective"] is not None]
    sensitivity = {}
    for n, vals in spec.values.items():
        rows = []
        for v in vals:
            objs = [r["objective"] for r in ranked if r["combo"][n] == v and r["objective"] is not None]
            rows.append({"value": v, "best": max(objs) if objs else None,
                         "mean": sum(objs) / len(objs) if objs else None, "count": len(objs)})
        sensitivity[n] = rows
    top = ranked[:10]
    if robust and selected_rank >= 10:
        top = ranked[:9] + [best]  # la combinazione scelta compare sempre nella tabella
    return {
        "best": best, "best_params": base | best["combo"] if robust else base,
        "robust": robust, "selected_rank": selected_rank,
        "conformity_rules": {"max_gap": spec.max_gap, "min_good_share": spec.min_good_share, "good_return": GOOD_RETURN},
        "passed_count": sum(1 for r in ranked if r["conformity"]["passed"]),
        "top": top, "top_ranks": [ranked.index(r) for r in top], "evaluated": len(ranked), "grid_size": total_grid, "exhaustive": exhaustive,
        "split_date": split.isoformat(), "objective": spec.objective,
        "stability": {"neighbours": len(nb_scores), "mean": sum(nb_scores) / len(nb_scores) if nb_scores else None},
        "sensitivity": sensitivity,
        "baseline": reference,
        "baseline_result": baseline,
    }


def _evaluate_local(spec: Spec, params: dict, split: date, ds_path) -> dict:
    """Valuta una combinazione nel processo corrente (usato per i parametri attuali)."""
    global _ds
    cached = backtest._memory.get(ds_path)  # copia già caricata dal server: nessun doppione in memoria
    if cached is not None:
        _ds = cached
    elif _ds is None or getattr(_ds, "_path", None) != str(ds_path):
        _init(str(ds_path))
        _ds._path = str(ds_path)
    r = _evaluate((spec.strategy_id, params, spec.cfg, spec.limits, split))
    r["combo"] = {n: params[n] for n in spec.values}
    r["objective"] = objective_value(r["train"], spec.objective)
    r["objective_test"] = objective_value(r["test"], spec.objective)
    r["conformity"] = conformity(r, spec.max_gap, spec.min_good_share)
    del r["params"]
    return r


# --- Lavori in background (server) -------------------------------------------

_jobs_lock = threading.Lock()
_running: dict[int, dict] = {}  # id -> {"cancel": bool, "done": int, "total": int}


def is_running() -> bool:
    with _jobs_lock:
        return bool(_running)


def live_progress(job_id: int) -> Optional[dict]:
    with _jobs_lock:
        j = _running.get(job_id)
        return {"done": j["done"], "total": j["total"]} if j else None


def cancel(job_id: int) -> bool:
    with _jobs_lock:
        if job_id in _running:
            _running[job_id]["cancel"] = True
            return True
    return False


def start(job_id: int, spec: Spec, dataset_lock: threading.Lock,
          on_complete: Optional[Callable[[dict], dict]] = None) -> None:
    """Avvia l'ottimizzazione in un thread del server; stato e risultato finiscono nel DB.
    `on_complete(result)` (es. backtest finale con i parametri migliori) aggiunge dati al risultato."""
    with _jobs_lock:
        if _running:
            raise RuntimeError("È già in corso un'altra ottimizzazione")
        _running[job_id] = {"cancel": False, "done": 0, "total": 0}

    def progress(done, total):
        with _jobs_lock:
            _running[job_id].update(done=done, total=total)
        if done % 10 == 0 or done == total:
            db.update_optimization(job_id, progress={"done": done, "total": total})

    def work():
        try:
            db.update_optimization(job_id, status="preparazione")
            with dataset_lock:
                _, path = backtest.load_dataset(backtest.HISTORICAL_SP500, spec.cfg)
            db.update_optimization(job_id, status="in corso")
            result = optimize(spec, path, progress=progress, cancelled=lambda: _running[job_id]["cancel"])
            if on_complete:
                db.update_optimization(job_id, status="backtest finale", result=result)
                result |= on_complete(result)
            db.update_optimization(job_id, status="completata", result=result, finished=True)
        except InterruptedError:
            db.update_optimization(job_id, status="annullata", finished=True)
        except Exception as e:  # l'errore viene mostrato nell'interfaccia
            traceback.print_exc()
            db.update_optimization(job_id, status="errore", error=str(e)[:500], finished=True)
        finally:
            with _jobs_lock:
                _running.pop(job_id, None)

    def heartbeat():
        # segno di vita ogni minuto, anche nelle fasi senza avanzamento (preparazione dei dati, backtest finale)
        while True:
            time.sleep(60)
            with _jobs_lock:
                if job_id not in _running:
                    return
            try:
                db.update_optimization(job_id)
            except Exception:  # DB momentaneamente non raggiungibile: si riprova al giro dopo
                pass

    threading.Thread(target=work, name=f"ottimizzazione-{job_id}", daemon=True).start()
    threading.Thread(target=heartbeat, name=f"ottimizzazione-{job_id}-vita", daemon=True).start()
