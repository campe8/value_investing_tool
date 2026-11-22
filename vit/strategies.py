"""Strategie di scelta dei titoli, parametrizzate.

Una strategia riceve le aziende come apparivano a una data (vedi `history.py`) e restituisce
i titoli da tenere in portafoglio con il loro peso; la parte non investita resta in liquidità.
Ogni parametro dichiara un intervallo di valori, usato dall'ottimizzazione.
"""
from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Callable

from .analysis import Settings, analyze
from .models import CompanyData
from .portfolio import rank_key


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    default: float
    low: float
    high: float
    step: float


@dataclass
class Strategy:
    id: str
    name: str
    description: str
    params: list[Param]
    select: Callable[[list[CompanyData], dict], dict[str, float]]  # -> {ticker: peso}

    def resolve(self, overrides: dict | None = None) -> dict:
        p = {x.name: x.default for x in self.params}
        for k, v in (overrides or {}).items():
            if k not in p:
                raise ValueError(f"Parametro sconosciuto per {self.id}: {k} (ammessi: {', '.join(p)})")
            p[k] = float(v)
        return p


def equal_weights(tickers: list[str], max_weight: float) -> dict[str, float]:
    """Pesi uguali, ciascuno al massimo `max_weight`: se i titoli sono pochi, il resto è liquidità."""
    if not tickers:
        return {}
    w = min(1 / len(tickers), max_weight)
    return {t: w for t in tickers}


# --- Strategia 1: il giudizio del tool ---------------------------------------

_SETTINGS_FIELDS = {f.name for f in fields(Settings)}


def _select_tool_verdict(companies: list[CompanyData], p: dict) -> dict[str, float]:
    s = Settings(**{k: v for k, v in p.items() if k in _SETTINGS_FIELDS})
    results = []
    for co in companies:
        try:
            r = analyze(co, s)
        except Exception:  # dati storici anomali: il titolo viene ignorato a quella data
            continue
        if r.get("verdict") == "COMPRA":
            results.append(r)
    results.sort(key=rank_key, reverse=True)
    chosen = [r["ticker"] for r in results[: int(p["max_positions"])]]
    return equal_weights(chosen, p["max_weight"])


TOOL_VERDICT = Strategy(
    id="giudizio_tool",
    name="Giudizio del tool (Graham · Buffett · Munger)",
    description="Compra i titoli con giudizio COMPRA (qualità, solidità, margine di sicurezza e rendimento "
                "atteso sopra soglia), ordinati per rendimento atteso × qualità.",
    params=[
        Param("target_return", "Rendimento atteso minimo", 0.15, 0.08, 0.20, 0.02),
        Param("min_margin_of_safety", "Margine di sicurezza minimo", 0.25, 0.0, 0.40, 0.10),
        Param("discount_rate", "Tasso di sconto", 0.10, 0.08, 0.12, 0.01),
        Param("max_growth", "Crescita massima ipotizzata", 0.15, 0.08, 0.20, 0.04),
        Param("min_quality", "Punteggio qualità minimo", 65, 50, 80, 5),
        Param("min_strength", "Punteggio solidità minimo", 60, 40, 80, 10),
        Param("max_positions", "Numero massimo di titoli", 10, 5, 20, 5),
        Param("max_weight", "Peso massimo per titolo", 0.20, 0.05, 0.20, 0.05),
    ],
    select=_select_tool_verdict,
)

STRATEGIES = {s.id: s for s in (TOOL_VERDICT,)}
