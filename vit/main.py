"""API web (FastAPI) + interfaccia statica.

Avvio:  .venv\\Scripts\\python -m uvicorn vit.main:app --reload
Poi aprire http://127.0.0.1:8000
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import threading
from pathlib import Path
from dataclasses import asdict
from datetime import date
from typing import Literal, Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import db, history, views
from .analysis import Settings, analyze
from .universes import UNIVERSES



@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        db.mark_interrupted_optimizations()
    except db.DatabaseError:
        pass  # DB non raggiungibile: l'errore comparirà alla prima richiesta
    yield
    db.close()


MAX_TICKERS = 600

app = FastAPI(title="Value Investing Tool", version="0.2.0", lifespan=lifespan)


@app.middleware("http")
async def _no_stale_frontend(request: Request, call_next):
    """Il browser deve ricontrollare HTML/JS/CSS a ogni caricamento, così vede subito le modifiche."""
    response = await call_next(request)
    if not request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(db.DatabaseError)
def _db_error(_req: Request, e: db.DatabaseError):
    return JSONResponse(status_code=503, content={"detail": f"Base dati non disponibile: {e}"})


class SettingsIn(BaseModel):
    discount_rate: float = Field(0.10, ge=0.04, le=0.25)
    target_return: float = Field(0.15, ge=0.0, le=0.5)
    min_margin_of_safety: float = Field(0.25, ge=0.0, le=0.9)
    max_growth: float = Field(0.15, ge=0.0, le=0.4)
    terminal_growth: float = Field(0.03, ge=0.0, le=0.05)
    exit_multiple: float = Field(15.0, ge=5, le=40)

    def to_settings(self) -> Settings:
        if self.terminal_growth >= self.discount_rate - 0.01:
            raise HTTPException(422, "La crescita perpetua deve essere almeno 1 punto sotto il tasso di sconto")
        return Settings(**self.model_dump())


class ScreenIn(BaseModel):
    universe: Optional[str] = None
    tickers: list[str] = []
    settings: SettingsIn = SettingsIn()


class RangeIn(BaseModel):
    min: float
    max: float
    step: float = Field(..., gt=0)


class SearchIn(BaseModel):
    """Parametri da ottimizzare (gli altri restano ai valori di `params`) e opzioni della ricerca."""
    ranges: dict[str, RangeIn] = {}
    objective: str = "window_median"
    train_fraction: float = Field(0.7, ge=0.3, le=0.9)
    max_evals: int = Field(200, ge=1, le=2000)
    max_gap: float = Field(0.03, ge=0, le=0.5, description="test (a): scarto massimo della mediana in verifica")
    min_good_share: float = Field(0.70, ge=0, le=1, description="test (b): quota minima di finestre almeno 'buono'")


class StrategyIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    type: str = "giudizio_tool"
    params: dict[str, float] = {}
    limits: dict = {}
    t1_years: float = Field(5, ge=1, le=10, description="anni di bilanci analizzati: [x - T1, x]")
    t2_years: float = Field(3, ge=0.5, le=10, description="anni di test sui prezzi: [x, x + T2]")
    start_date: date = date(2012, 1, 1)
    end_date: Optional[date] = None
    cost: float = Field(0.001, ge=0, le=0.02)
    notes: Optional[str] = Field(None, max_length=2000)
    search: Optional[SearchIn] = None

    def validated(self) -> dict:
        from .strategies import STRATEGIES, Limits

        if self.type not in STRATEGIES:
            raise HTTPException(422, f"Tipo di strategia sconosciuto: {self.type}")
        try:
            params = STRATEGIES[self.type].resolve(self.params)
        except ValueError as e:
            raise HTTPException(422, str(e))
        end = self.end_date or date.today()
        if self.start_date < date(2009, 1, 1):
            raise HTTPException(422, "I bilanci SEC partono dal 2009: scegliere un inizio dal 2009 in poi")
        if (end - self.start_date).days < 365.25 * (self.t2_years + 0.25):
            raise HTTPException(422, "Il periodo del backtest deve essere più lungo della finestra di test T2")
        out = self.model_dump() | {"params": params, "limits": Limits.from_dict(self.limits).to_dict()}
        if not (self.search and self.search.ranges):
            out["search"] = None
        else:
            _optimize_spec(out)  # controlla intervalli e opzioni (errore 422 se non validi)
        return out


ANALYZE_YEARS = 5  # anni di bilancio per "Analizza titolo" e screener (come il T1 predefinito)


def _missing(ticker: str, message: str) -> HTTPException:
    """Dati assenti nel DB: l'interfaccia offre di aggiungere l'azienda all'elenco del batch."""
    return HTTPException(404, {"message": message, "ticker": ticker, "missing": True})


def _data_dates(ticker: str) -> dict:
    row = db.get_company(ticker) or {}
    iso = lambda d: d.isoformat(timespec="seconds") if d else None
    return {"quote": iso(row.get("quote_updated_at")), "fundamentals": iso(row.get("standard_updated_at"))}


def _analyze_ticker(ticker: str, s: Settings) -> dict:
    try:
        co = history.company(ticker, ANALYZE_YEARS)
        return analyze(co, s) | {"data_updated": _data_dates(co.ticker)}
    except history.DataMissing as e:
        return {"ticker": ticker.strip().upper(), "error": str(e), "missing": True}
    except db.DatabaseError:
        raise  # problema generale, non del singolo titolo
    except Exception as e:  # un titolo problematico non deve bloccare lo screening
        return {"ticker": ticker.upper(), "error": f"Errore inatteso: {e}"}


def _resolve_tickers(req: ScreenIn) -> list[str]:
    tickers = [t.strip().upper() for t in req.tickers if t.strip()]
    if req.universe:
        if req.universe not in UNIVERSES:
            raise HTTPException(404, f"Universo '{req.universe}' sconosciuto")
        tickers += UNIVERSES[req.universe]["tickers"]
    tickers = list(dict.fromkeys(tickers))
    if not tickers:
        raise HTTPException(400, "Specificare un universo o una lista di ticker")
    if len(tickers) > MAX_TICKERS:
        raise HTTPException(400, f"Massimo {MAX_TICKERS} titoli per volta")
    return tickers


def _screen(req: ScreenIn) -> list[dict]:
    s = req.settings.to_settings()
    with ThreadPoolExecutor(max_workers=6) as ex:
        return list(ex.map(lambda t: _analyze_ticker(t, s), _resolve_tickers(req)))


@app.get("/api/companies")
def companies():
    """Aziende presenti nel DB (per i selettori dell'interfaccia)."""
    return views.companies()


@app.get("/api/statements/{ticker}")
def statements(ticker: str, source: Optional[Literal["standard", "sec", "sec_voci", "yahoo"]] = None):
    """Bilancio (conto economico, stato patrimoniale, cash flow), solo dal DB.

    `source`: "standard" = campi standard (le tabelle usate da tutti i motori, qualunque sia la fonte),
    "sec_voci" = voci US-GAAP originali, "yahoo" = voci Yahoo originali (aree di appoggio dei batch).
    """
    t = ticker.strip().upper()
    row = db.get_company(t)
    if row is None:
        raise _missing(t, f"{t} non è nel database: aggiungila all'elenco delle aziende seguite, i dati "
                          "arriveranno con il prossimo aggiornamento notturno.")
    has_sec = row.get("sec_updated_at") is not None
    has_yahoo = row.get("fundamentals_updated_at") is not None
    available = ["standard"] + (["sec_voci"] if has_sec else []) + (["yahoo"] if has_yahoo else [])
    source = "standard" if source in (None, "sec") or source not in available else source
    iso = lambda d: d.isoformat(timespec="seconds") if d else None
    view = views.statements_view(t, source)
    if source == "standard":
        currency, updated = view.pop("currency", None) or row["financial_currency"] or row["currency"], iso(row["standard_updated_at"])
    elif source == "sec_voci":
        currency, updated = "USD", iso(row["sec_updated_at"])
    else:
        currency, updated = row["financial_currency"] or row["currency"], iso(row["fundamentals_updated_at"])
    return {"ticker": t, "name": row["name"] or t, "currency": currency, "quote_currency": row["currency"],
            "source": source, "sources": available, "updated": updated, **view}


@app.get("/api/prices/{ticker}")
def prices(ticker: str, start: Optional[date] = None, end: Optional[date] = None,
           interval: Literal["1d", "1wk", "1mo", "1y"] = "1d"):
    """Storico prezzi (OHLC, chiusura rettificata, volume, dividendi, split), solo dal DB."""
    t = ticker.strip().upper()
    co = db.get_company(t)
    rows = db.get_prices(t, start, end, interval) if co else []
    if not rows and (co is None or db.last_price_date(t) is None):
        raise _missing(t, f"Storico prezzi di {t} non presente nel database: aggiungila all'elenco delle aziende "
                          "seguite, i dati arriveranno con il prossimo aggiornamento notturno.")
    return {"ticker": t, "name": co.get("name"), "currency": co.get("currency"), "interval": interval,
            "updated": co["prices_updated_at"].isoformat(timespec="seconds") if co.get("prices_updated_at") else None,
            "prices": rows}


class FollowIn(BaseModel):
    ticker: str = Field(..., min_length=1, max_length=20)


@app.get("/api/seguite")
def followed():
    """Aziende aggiunte dall'utente all'elenco dei batch, con lo stato dei dati."""
    return db.followed()


@app.post("/api/seguite")
def follow(req: FollowIn):
    """Aggiunge un'azienda all'elenco dei batch (nessun download ora: i dati arrivano col batch notturno)."""
    t = req.ticker.strip().upper()
    db.add_followed(t)
    return {"ticker": t, "message": f"{t} aggiunta: i dati arriveranno con il prossimo aggiornamento notturno "
                                    "(o lanciando a mano `python -m vit.batch`)."}


@app.get("/api/db/status")
def db_status():
    last = db.last_batch()
    return db.status() | {"last_batch": last}


@app.get("/api/universes")
def universes():
    return [{"id": k, "name": v["name"], "count": len(v["tickers"])} for k, v in UNIVERSES.items()]


@app.get("/api/analyze/{ticker}")
def analyze_one(ticker: str, discount_rate: float = 0.10, target_return: float = 0.15,
                min_margin_of_safety: float = 0.25, max_growth: float = 0.15,
                terminal_growth: float = 0.03, exit_multiple: float = 15.0):
    s = SettingsIn(discount_rate=discount_rate, target_return=target_return, min_margin_of_safety=min_margin_of_safety,
                   max_growth=max_growth, terminal_growth=terminal_growth, exit_multiple=exit_multiple).to_settings()
    r = _analyze_ticker(ticker, s)
    if "error" in r:
        raise _missing(r["ticker"], r["error"] + (": aggiungila all'elenco delle aziende seguite, i dati arriveranno "
                                                  "con il prossimo aggiornamento notturno." if "non è nel database" in r["error"] else ""))
    return r


@app.post("/api/screen")
def screen(req: ScreenIn):
    results = _screen(req)
    ok = [r for r in results if "error" not in r]
    errors = [r for r in results if "error" in r]
    order = {"COMPRA": 0, "OSSERVA": 1, "VALUE SPECULATIVO": 2, "EVITA": 3, "DATI INSUFFICIENTI": 4}
    ok.sort(key=lambda r: (order.get(r["verdict"], 9), -((r["scores"] or {}).get("totale") or 0)))
    slim = [{k: r[k] for k in ("ticker", "name", "currency", "price", "sector", "verdict", "scores")}
            | {"metrics": {k: r["metrics"].get(k) for k in ("intrinsic_value", "margin_of_safety", "expected_return",
                                                              "buy_below_price", "pe_normalized", "growth_used")}}
            for r in ok]
    return {"results": slim, "errors": errors}


# --- Strategie e backtest ----------------------------------------------------

@app.get("/api/strategy-types")
def strategy_types():
    """Tipi di strategia disponibili, con parametri, limiti e valori predefiniti (per il modulo "Nuova strategia")."""
    from .strategies import REBALANCES, SECTORS, STRATEGIES, WEIGHTINGS, Limits

    return {
        "weightings": WEIGHTINGS, "rebalances": REBALANCES,
        "types": [{"id": s.id, "name": s.name, "description": s.description, "params": [asdict(p) for p in s.params]}
                  for s in STRATEGIES.values()],
        "limits": Limits().to_dict(), "sectors": SECTORS,
        "defaults": {"t1_years": 5, "t2_years": 3, "start_date": "2012-01-01", "cost": 0.001},
    }


def _strategy_or_404(sid: int) -> dict:
    row = db.get_strategy(sid)
    if row is None:
        raise HTTPException(404, f"Strategia {sid} non trovata")
    return row


@app.get("/api/strategies")
def strategies_list():
    return db.list_strategies()


@app.post("/api/strategies")
def strategies_create(req: StrategyIn):
    return db.get_strategy(db.save_strategy(req.validated()))


@app.put("/api/strategies/{sid}")
def strategies_update(sid: int, req: StrategyIn):
    _strategy_or_404(sid)
    return db.get_strategy(db.save_strategy(req.validated(), sid))


@app.delete("/api/strategies/{sid}")
def strategies_delete(sid: int):
    if not db.delete_strategy(sid):
        raise HTTPException(404, f"Strategia {sid} non trovata")
    return {"deleted": sid}


_dataset_lock = threading.Lock()  # un solo calcolo del pacchetto dati alla volta


@app.post("/api/strategies/{sid}/backtest")
def strategies_backtest(sid: int):
    """Esegue il backtest della strategia (la prima volta per un nuovo periodo/T1 serve circa un minuto)."""
    from . import backtest
    from .strategies import Limits

    st = _strategy_or_404(sid)
    cfg = backtest.Config(start=st["start_date"], end=st["end_date"] or date.today(), t1_years=st["t1_years"],
                          t2_years=st["t2_years"], cost=st["cost"])
    try:
        with _dataset_lock:
            ds, _ = backtest.load_dataset(backtest.HISTORICAL_SP500, cfg)
        return _with_names(backtest.run(st["type"], st["params"], ds, cfg, Limits.from_dict(st["limits"]),
                                        strategy_ref=sid))
    except (ValueError, RuntimeError) as e:
        raise HTTPException(422, str(e))


# --- Esecuzione di una strategia: backtest diretto oppure ottimizzazione + backtest ----------

def _config_for(st: dict):
    from . import backtest

    return backtest.Config(start=st["start_date"], end=st["end_date"] or date.today(), t1_years=st["t1_years"],
                           t2_years=st["t2_years"], cost=st["cost"])


def _optimize_spec(st: dict):
    """Spec dell'ottimizzazione a partire da una strategia (salvata o appena compilata) con `search`."""
    from . import optimize
    from .strategies import Limits

    search = st.get("search") or {}
    try:
        return optimize.Spec(strategy_id=st["type"], base_params=st["params"], ranges=search.get("ranges") or {},
                             limits=Limits.from_dict(st["limits"]), cfg=_config_for(st),
                             objective=search.get("objective", "window_median"),
                             train_fraction=search.get("train_fraction", 0.7), max_evals=search.get("max_evals", 200),
                             max_gap=search.get("max_gap", 0.03), min_good_share=search.get("min_good_share", 0.70))
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.post("/api/optimize/preview")
def optimize_preview(req: StrategyIn):
    """Per il modulo della strategia: combinazioni, tempo stimato, date di addestramento e verifica."""
    from . import optimize

    st = req.validated()
    spec = _optimize_spec(st)
    total = optimize.grid_size(spec.values) if spec.values else 0
    planned = total if total <= spec.max_evals else spec.max_evals + max(10, spec.max_evals // 4)
    workers = optimize.default_workers()
    minutes = planned / (workers * optimize.COMBOS_PER_MIN_PER_WORKER) + 0.5 if planned else 0  # + avvio
    return {"grid_size": total, "planned": planned, "exhaustive": total <= spec.max_evals,
            "workers": workers, "free_memory_mb": optimize.available_memory_mb(), "minutes": minutes,
            "split_date": optimize.split_date(spec.cfg.start, spec.cfg.end, spec.train_fraction).isoformat(),
            "start": spec.cfg.start.isoformat(), "end": spec.cfg.end.isoformat(),
            "values": spec.values, "objectives": optimize.OBJECTIVES}


@app.post("/api/strategies/{sid}/run")
def strategies_run(sid: int):
    """Esegue la strategia salvata.

    Se ha parametri da ottimizzare avvia l'ottimizzazione in background (avanzamento con
    GET /api/optimizations/{id}); a fine ricerca la strategia riceve i parametri migliori e parte
    il backtest completo. Altrimenti esegue subito il backtest con i parametri fissati.
    """
    from . import optimize

    st = _strategy_or_404(sid)
    if not (st.get("search") or {}).get("ranges"):
        return {"backtest": strategies_backtest(sid)}
    spec = _optimize_spec(st)
    if optimize.is_running():
        raise HTTPException(409, "È già in corso un'altra ottimizzazione: attendere che finisca o annullarla")
    oid = db.create_optimization(sid, st["search"] | {"base_params": st["params"], "limits": st["limits"],
                                                      "t1_years": st["t1_years"], "t2_years": st["t2_years"],
                                                      "start_date": st["start_date"].isoformat(),
                                                      "end_date": spec.cfg.end.isoformat(), "values": spec.values})

    def finalize(result: dict) -> dict:
        """Parametri migliori nella strategia e backtest completo con quei parametri.
        Se nessuna combinazione supera il test di conformità la strategia resta invariata."""
        from . import backtest
        from .strategies import Limits

        if not result.get("robust"):
            return {"backtest_id": None, "params_updated": False}

        current = db.get_strategy(sid)
        data = {k: current[k] for k in db.STRATEGY_FIELDS} | {"params": result["best_params"]}
        db.save_strategy(data, sid)
        cfg = _config_for(current)
        with _dataset_lock:
            ds, _ = backtest.load_dataset(backtest.HISTORICAL_SP500, cfg)
        run = backtest.run(current["type"], result["best_params"], ds, cfg, Limits.from_dict(current["limits"]),
                           strategy_ref=sid, extra_config={"optimization_id": oid, "split_date": result["split_date"]})
        return {"backtest_id": run["id"], "params_updated": True}

    try:
        optimize.start(oid, spec, _dataset_lock, on_complete=finalize)
    except RuntimeError as e:
        db.update_optimization(oid, status="errore", error=str(e), finished=True)
        raise HTTPException(409, str(e))
    return {"optimization": _optimization_out(db.get_optimization(oid))}


def _optimization_out(row: dict) -> dict:
    from . import optimize

    live = optimize.live_progress(row["id"])
    return row | ({"progress": live} if live else {})


@app.get("/api/strategies/{sid}/optimizations")
def optimizations_list(sid: int):
    _strategy_or_404(sid)
    return db.list_optimizations(sid)


@app.get("/api/optimizations/{oid}")
def optimization_get(oid: int):
    row = db.get_optimization(oid)
    if row is None:
        raise HTTPException(404, f"Ottimizzazione {oid} non trovata")
    return _optimization_out(row)


@app.post("/api/optimizations/{oid}/cancel")
def optimization_cancel(oid: int):
    from . import optimize

    if not optimize.cancel(oid):
        raise HTTPException(409, "L'ottimizzazione non è in corso")
    return {"cancelling": oid}


class ApplyIn(BaseModel):
    rank: int = Field(0, ge=0, le=9, description="0 = la migliore, 1 = la seconda, ...")
    name: Optional[str] = Field(None, max_length=80)


@app.post("/api/optimizations/{oid}/apply")
def optimization_apply(oid: int, req: ApplyIn):
    """Crea una nuova strategia (con parametri fissi) da una delle 10 migliori combinazioni."""
    row = db.get_optimization(oid)
    if row is None or row["status"] != "completata":
        raise HTTPException(409, "Ottimizzazione non completata")
    st = _strategy_or_404(row["strategy_ref"])
    top = row["result"]["top"]
    if req.rank >= len(top):
        raise HTTPException(422, "Combinazione non presente")
    params = st["params"] | row["spec"]["base_params"] | top[req.rank]["combo"]
    data = {k: st[k] for k in db.STRATEGY_FIELDS} | {"params": params, "search": None}
    data["name"] = (req.name or f"{st['name']} – combinazione {req.rank + 1}")[:80]
    data["notes"] = f"Parametri fissi dalla combinazione n. {req.rank + 1} dell'ottimizzazione n. {oid}."
    return db.get_strategy(db.save_strategy(data))


@app.get("/api/strategies/{sid}/backtest")
def strategies_last_backtest(sid: int):
    """Ultimo backtest della strategia; se nasce da un'ottimizzazione, ne include il risultato."""
    _strategy_or_404(sid)
    run = db.latest_backtest(sid)
    if run is None:
        raise HTTPException(404, "Nessun backtest eseguito per questa strategia")
    out = run | {"limits": (run["config"] or {}).get("limits")}
    oid = (run["config"] or {}).get("optimization_id")
    if oid:
        o = db.get_optimization(oid)
        if o and o["status"] == "completata":
            out["optimization"] = {"id": oid, "spec": o["spec"], "result": o["result"]}
    return _with_names(out)


@app.get("/api/strategies/{sid}/export")
def strategies_export(sid: int, fmt: Literal["json", "csv"] = Query("json", alias="format")):
    """Scarica la composizione del portafoglio trimestre per trimestre (titoli e pesi dell'ultimo backtest)."""
    import json
    import re

    from . import export

    st = _strategy_or_404(sid)
    run = db.latest_backtest(sid)
    if run is None:
        raise HTTPException(404, "Nessun backtest eseguito per questa strategia")
    doc = export.document(st["name"], run["quarters"] or [])
    slug = re.sub(r"[^a-z0-9]+", "_", (st["name"] or "strategia").lower()).strip("_") or "strategia"
    if fmt == "csv":
        body, mime = export.to_csv(doc), "text/csv; charset=utf-8"
    else:
        body, mime = json.dumps(doc, ensure_ascii=False, indent=2, default=str), "application/json; charset=utf-8"
    return Response(body, media_type=mime,
                    headers={"Content-Disposition": f'attachment; filename="portafoglio_{sid}_{slug}.{fmt}"'})


def _selection_context(sid: int, when: Optional[str]):
    """Strategia, pacchetto dati e data di ribilanciamento per la vista "Selezione al trimestre"."""
    from . import backtest, selection

    st = _strategy_or_404(sid)
    try:
        wanted = date.fromisoformat(when) if when else None
    except ValueError:
        raise HTTPException(422, "Data non valida (formato AAAA-MM-GG)")
    with _dataset_lock:
        ds, _ = backtest.load_dataset(backtest.HISTORICAL_SP500, _config_for(st))
    try:
        d = selection.nearest_date(ds.dates, wanted)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return st, ds, d


@app.get("/api/strategies/{sid}/selection")
def strategy_selection(sid: int, date_: Optional[str] = Query(None, alias="date")):
    """Perché la strategia sceglie certi titoli a una data: imbuto delle condizioni e classifica completa.
    La prima volta per un periodo o un T1 nuovi serve circa un minuto per preparare i dati."""
    from . import selection, sp500

    st, ds, d = _selection_context(sid, date_)
    run = db.latest_backtest(sid)
    held, backtest_info = None, None
    if run is not None:
        from .strategies import OBSOLETE_PARAMS
        # Un backtest con i parametri eliminati è stato calcolato con il vecchio punteggio: non è confrontabile
        same = not (OBSOLETE_PARAMS & set(run["params"])) and (
            run["params"] == st["params"] or all(run["params"].get(k) == v for k, v in st["params"].items()))
        q = next((q for q in run["quarters"] if q["date"] == d.isoformat()), None)
        if q is not None and same:
            held = {h["ticker"]: h["weight"] for h in q["holdings"]}
        backtest_info = {"id": run["id"], "created_at": run["created_at"], "same_params": same}
    members = sp500.members_at(d)
    with db._conn() as c:
        names = {r["ticker"]: r["name"] for r in c.execute(
            "SELECT ticker, name FROM companies WHERE ticker = ANY(%s)", (sorted(members),)).fetchall()}
    try:
        out = selection.explain(st, ds, d, held, members, names)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return out | {"backtest": backtest_info, "weights_from_backtest": held is not None}


@app.get("/api/strategies/{sid}/selection/{ticker}")
def strategy_selection_company(sid: int, ticker: str, date_: Optional[str] = Query(None, alias="date")):
    """Analisi completa di un titolo com'era alla data, con i parametri della strategia."""
    from . import selection

    st, ds, d = _selection_context(sid, date_)
    try:
        return selection.company_detail(st, ds, d, ticker.upper())
    except LookupError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))


# --- Focus sui parametri ------------------------------------------------------------------

FOCUS_T1 = (3, 5, 7, 10)


def _focus_table(t1: float):
    """Tabella dei parametri di tutte le aziende a ogni trimestre dal 2012 (vedi vit/focus.py).
    La prima volta per un T1 serve circa mezzo minuto (un paio di minuti se va preparato il pacchetto dati)."""
    from . import backtest, focus

    if t1 not in FOCUS_T1:
        raise HTTPException(422, f"Anni di bilancio ammessi: {', '.join(map(str, FOCUS_T1))}")
    cfg = backtest.Config(t1_years=t1)

    def load():
        with _dataset_lock:
            return backtest.load_dataset(backtest.HISTORICAL_SP500, cfg)[0]

    return focus.table_for(backtest.dataset_path(backtest.HISTORICAL_SP500, cfg), load)


@app.get("/api/focus")
def focus_overview(t1: float = 5):
    """Date, parametri, indicatori e quartili dell'indice a ogni data."""
    from . import focus

    return focus.overview(_focus_table(t1)) | {"t1": t1, "t1_options": FOCUS_T1}


@app.get("/api/focus/date")
def focus_date(date_: Optional[str] = Query(None, alias="date"), t1: float = 5):
    """I 6 parametri di tutte le aziende dell'indice alla data."""
    from . import focus

    t = _focus_table(t1)
    try:
        d = focus.nearest(t, date.fromisoformat(date_) if date_ else None)
    except ValueError as e:
        raise HTTPException(422, str(e))
    with db._conn() as c:
        names = {r["ticker"]: r["name"] for r in c.execute(
            "SELECT ticker, name FROM companies WHERE ticker = ANY(%s)", (t.tickers[d],)).fetchall()}
    return focus.at_date(t, d, names)


@app.get("/api/focus/company/{ticker}")
def focus_company(ticker: str, t1: float = 5):
    """Parametri e indicatori di un'azienda a ogni trimestre dal 2012, anche fuori dall'S&P 500 (solo dal DB:
    per le aziende fuori indice si calcolano al momento dai loro bilanci standard)."""
    from . import focus

    ticker = ticker.strip().upper()
    table = _focus_table(t1)
    try:
        hist = focus.company(table, ticker, t1)
    except history.DataMissing as e:
        raise _missing(ticker, str(e))
    if not hist:
        if db.get_company(ticker) is None or not db.get_standard_exists(ticker):
            raise _missing(ticker, f"{ticker} non è nel database: aggiungila all'elenco delle aziende seguite, i dati "
                                   "arriveranno con il prossimo aggiornamento notturno.")
        if len(db.get_prices(ticker)) < 250:
            raise _missing(ticker, f"{ticker}: storico prezzi insufficiente nel database")
        raise HTTPException(404, f"{ticker}: bilanci insufficienti per calcolare i parametri dal 2012")
    with db._conn() as c:
        row = c.execute("SELECT name, sector FROM companies WHERE ticker = %s", (ticker,)).fetchone()
    return {"ticker": ticker, "name": row["name"] if row else None, "sector": row["sector"] if row else None,
            "history": hist}


def _with_names(result: dict) -> dict:
    """Aggiunge i nomi delle aziende detenute nel backtest (anche quelle uscite dall'indice)."""
    held = sorted({h["ticker"] for q in result.get("quarters", []) for h in q.get("holdings", [])})
    with db._conn() as c:
        rows = c.execute("SELECT ticker, name FROM companies WHERE ticker = ANY(%s)", (held,)).fetchall()
    return result | {"names": {r["ticker"]: r["name"] for r in rows}}


FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
