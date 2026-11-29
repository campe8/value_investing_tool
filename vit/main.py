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

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import data_provider, db, views
from .analysis import Settings, analyze
from .universes import UNIVERSES



@asynccontextmanager
async def lifespan(_app: FastAPI):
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
    refresh: bool = False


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
        return self.model_dump() | {"params": params, "limits": Limits.from_dict(self.limits).to_dict()}


def _analyze_ticker(ticker: str, s: Settings, refresh: bool = False) -> dict:
    try:
        co = data_provider.get_company(ticker, use_cache=not refresh)
        return analyze(co, s) | {"data_updated": data_provider.data_dates(co.ticker)}
    except data_provider.DataError as e:
        return {"ticker": ticker.upper(), "error": str(e)}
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
        return list(ex.map(lambda t: _analyze_ticker(t, s, req.refresh), _resolve_tickers(req)))


@app.get("/api/companies")
def companies():
    """Aziende presenti nel DB (per i selettori dell'interfaccia)."""
    return views.companies()


@app.get("/api/statements/{ticker}")
def statements(ticker: str, source: Optional[Literal["sec", "yahoo"]] = None, refresh: bool = False):
    """Bilancio (conto economico, stato patrimoniale, cash flow).

    `source`: "sec" = storico completo dalla SEC (società USA, in USD), "yahoo" = tutte le voci
    di Yahoo Finance degli ultimi anni, nella valuta di bilancio. Predefinito: SEC se disponibile.
    """
    try:
        co = data_provider.get_company(ticker, use_cache=not refresh)
    except data_provider.DataError as e:
        raise HTTPException(404, str(e))
    row = db.get_company(co.ticker)
    has_sec = row.get("sec_updated_at") is not None
    if source == "sec" and not has_sec:
        raise HTTPException(404, f"Nessun bilancio SEC per {co.ticker} (disponibile solo per le società USA)")
    source = source or ("sec" if has_sec else "yahoo")
    iso = lambda d: d.isoformat(timespec="seconds") if d else None
    if source == "sec":
        currency, updated = "USD", iso(row["sec_updated_at"])
    else:
        currency, updated = row["financial_currency"] or row["currency"], data_provider.data_dates(co.ticker)["fundamentals"]
    return {"ticker": co.ticker, "name": co.name, "currency": currency, "quote_currency": row["currency"],
            "source": source, "sources": ["sec", "yahoo"] if has_sec else ["yahoo"], "updated": updated,
            **views.statements_view(co.ticker, source)}


@app.get("/api/prices/{ticker}")
def prices(ticker: str, start: Optional[date] = None, end: Optional[date] = None,
           interval: Literal["1d", "1wk", "1mo", "1y"] = "1d", refresh: bool = False):
    """Storico prezzi (OHLC, chiusura rettificata, volume, dividendi, split)."""
    try:
        rows = data_provider.get_prices(ticker, start, end, interval, refresh)
    except data_provider.DataError as e:
        raise HTTPException(404, str(e))
    co = db.get_company(ticker.strip().upper()) or {}
    return {"ticker": ticker.strip().upper(), "name": co.get("name"), "currency": co.get("currency"), "interval": interval,
            "updated": co["prices_updated_at"].isoformat(timespec="seconds") if co.get("prices_updated_at") else None,
            "prices": rows}


@app.get("/api/db/status")
def db_status():
    return db.status()


@app.get("/api/universes")
def universes():
    return [{"id": k, "name": v["name"], "count": len(v["tickers"])} for k, v in UNIVERSES.items()]


@app.get("/api/analyze/{ticker}")
def analyze_one(ticker: str, discount_rate: float = 0.10, target_return: float = 0.15,
                min_margin_of_safety: float = 0.25, max_growth: float = 0.15,
                terminal_growth: float = 0.03, exit_multiple: float = 15.0, refresh: bool = False):
    s = SettingsIn(discount_rate=discount_rate, target_return=target_return, min_margin_of_safety=min_margin_of_safety,
                   max_growth=max_growth, terminal_growth=terminal_growth, exit_multiple=exit_multiple).to_settings()
    r = _analyze_ticker(ticker, s, refresh)
    if "error" in r:
        raise HTTPException(404, r["error"])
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


@app.get("/api/strategies/{sid}/backtest")
def strategies_last_backtest(sid: int):
    _strategy_or_404(sid)
    run = db.latest_backtest(sid)
    if run is None:
        raise HTTPException(404, "Nessun backtest eseguito per questa strategia")
    return _with_names(run | {"limits": (run["config"] or {}).get("limits")})


def _with_names(result: dict) -> dict:
    """Aggiunge i nomi delle aziende detenute nel backtest (anche quelle uscite dall'indice)."""
    held = sorted({h["ticker"] for q in result.get("quarters", []) for h in q.get("holdings", [])})
    with db._conn() as c:
        rows = c.execute("SELECT ticker, name FROM companies WHERE ticker = ANY(%s)", (held,)).fetchall()
    return result | {"names": {r["ticker"]: r["name"] for r in rows}}


FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
app.mount("/", StaticFiles(directory=FRONTEND, html=True), name="frontend")
