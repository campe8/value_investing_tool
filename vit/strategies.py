"""Strategie di scelta dei titoli, parametrizzate.

Una strategia riceve le aziende come apparivano a una data (vedi `history.py`) e restituisce i
titoli candidati in ordine di preferenza. La costruzione del portafoglio applica poi i limiti,
uguali per tutte le strategie (`Limits`): numero massimo di titoli, peso massimo, titoli per
settore, capitalizzazione minima, settori esclusi. La parte non investita resta in liquidità.

Ogni parametro dichiara un intervallo di valori, usato dall'ottimizzazione, e un tipo
("pct" = percentuale, "num" = numero) per l'interfaccia.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields
from typing import Callable

from .analysis import Settings, analyze
from .models import CompanyData
from .portfolio import rank_key

# Settori di Yahoo Finance (per le esclusioni)
SECTORS = ["Basic Materials", "Communication Services", "Consumer Cyclical", "Consumer Defensive", "Energy",
           "Financial Services", "Healthcare", "Industrials", "Real Estate", "Technology", "Utilities"]


@dataclass(frozen=True)
class Param:
    name: str
    label: str
    default: float
    low: float
    high: float
    step: float
    kind: str = "num"  # "pct" (mostrato in %) oppure "num"
    help: str = ""


WEIGHTINGS = {"equal": "Uguali", "score": "Proporzionali al punteggio della strategia"}
REBALANCES = {"full": "Completo: tutti i titoli tornano al peso obiettivo",
              "let_run": "Lascia correre i titoli già in portafoglio"}


@dataclass
class Limits:
    """Limiti di costruzione del portafoglio, comuni a tutte le strategie."""
    max_positions: int = 10
    max_weight: float = 0.20         # peso massimo per titolo: se i titoli sono pochi, il resto è liquidità
    max_per_sector: int = 0          # titoli massimi per settore (0 = nessun limite)
    min_market_cap: float = 0.0      # capitalizzazione minima in miliardi di dollari
    exclude_sectors: list[str] = field(default_factory=list)
    weighting: str = "equal"         # "equal" = pesi uguali, "score" = proporzionali al punteggio della strategia
    rebalance: str = "full"          # "full" = tutti al peso obiettivo, "let_run" = i titoli già detenuti non si toccano

    @classmethod
    def from_dict(cls, d: dict | None) -> "Limits":
        names = {f.name for f in fields(cls)}
        out = cls(**{k: v for k, v in (d or {}).items() if k in names})
        out.max_positions = max(1, int(out.max_positions))
        out.max_per_sector = max(0, int(out.max_per_sector))
        out.max_weight = min(max(float(out.max_weight), 0.01), 1.0)
        out.min_market_cap = max(0.0, float(out.min_market_cap))
        if isinstance(out.exclude_sectors, str):
            out.exclude_sectors = [out.exclude_sectors]
        out.exclude_sectors = [s for s in out.exclude_sectors if s in SECTORS]
        if out.weighting not in WEIGHTINGS:
            out.weighting = "equal"
        if out.rebalance not in REBALANCES:
            out.rebalance = "full"
        return out

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Strategy:
    id: str
    name: str
    description: str
    params: list[Param]
    # candidati in ordine di preferenza, con il loro punteggio (più alto = migliore)
    rank: Callable[[list[CompanyData], dict], list[tuple[str, float]]]

    def resolve(self, overrides: dict | None = None) -> dict:
        p = {x.name: x.default for x in self.params}
        for k, v in upgrade_params(overrides or {}).items():
            if k not in p:
                raise ValueError(f"Parametro sconosciuto per {self.id}: {k} (ammessi: {', '.join(p)})")
            p[k] = float(v)
        return p

    def select(self, companies: list[CompanyData], params: dict, limits: Limits | None = None) -> dict[str, float]:
        """Pesi obiettivo {ticker: peso}: filtri dei limiti, classifica della strategia, pesi.
        (Il ribilanciamento "lascia correre" si applica poi nel backtest, rispetto al portafoglio esistente.)"""
        limits = limits or Limits()
        excluded = set(limits.exclude_sectors)
        min_cap = limits.min_market_cap * 1e9
        pool = [co for co in companies
                if (not excluded or co.sector not in excluded) and (not min_cap or (co.market_cap or 0) >= min_cap)]
        sector_of = {co.ticker: co.sector or "?" for co in pool}
        company_of = {co.ticker: (co.name or co.ticker).strip().lower() for co in pool}
        chosen, per_sector, companies_in = {}, {}, set()
        for t, score in self.rank(pool, params):
            sec = sector_of.get(t, "?")
            if limits.max_per_sector and per_sector.get(sec, 0) >= limits.max_per_sector:
                continue
            if company_of.get(t, t) in companies_in:
                continue  # altra classe di azioni della stessa società (es. FOX / FOXA, GOOG / GOOGL)
            companies_in.add(company_of.get(t, t))
            chosen[t] = score
            per_sector[sec] = per_sector.get(sec, 0) + 1
            if len(chosen) >= limits.max_positions:
                break
        if limits.weighting == "score":
            return score_weights(chosen, limits.max_weight)
        return equal_weights(list(chosen), limits.max_weight)


# Parametri eliminati nella revisione del 2026-12: le ipotesi di valutazione sono fisse nel codice e i
# vecchi minimi di qualità e solidità (punteggi a soglia) sono sostituiti dalle quattro aree di qualità.
OBSOLETE_PARAMS = {"discount_rate", "max_growth", "terminal_growth", "exit_multiple", "min_quality", "min_strength"}


def upgrade_params(params: dict) -> dict:
    """Toglie i parametri eliminati (strategie salvate prima della revisione): valgono i nuovi predefiniti."""
    return {k: v for k, v in params.items() if k not in OBSOLETE_PARAMS}


def equal_weights(tickers: list[str], max_weight: float) -> dict[str, float]:
    """Pesi uguali, ciascuno al massimo `max_weight`: se i titoli sono pochi, il resto è liquidità."""
    if not tickers:
        return {}
    w = min(1 / len(tickers), max_weight)
    return {t: w for t in tickers}


def score_weights(scores: dict[str, float], max_weight: float) -> dict[str, float]:
    """Pesi proporzionali al punteggio, ciascuno al massimo `max_weight`; l'eccesso dei titoli al tetto
    va agli altri. La quota investita è la stessa dei pesi uguali: min(1, n × max_weight)."""
    if not scores:
        return {}
    if any(v <= 0 for v in scores.values()):  # punteggi non utilizzabili: pesi uguali
        return equal_weights(list(scores), max_weight)
    budget = min(1.0, len(scores) * max_weight)
    weights, free = {}, dict(scores)
    while free:
        total = sum(free.values())
        tentative = {t: budget * v / total for t, v in free.items()}
        capped = [t for t, w in tentative.items() if w > max_weight + 1e-12]
        if not capped:
            weights.update(tentative)
            break
        for t in capped:
            weights[t] = max_weight
            budget -= max_weight
            del free[t]
    return weights


def let_run(target: dict[str, float], current: dict[str, float]) -> dict[str, float]:
    """Ribilanciamento "lascia correre": i titoli ancora scelti mantengono il peso raggiunto (nessuna
    operazione), quelli usciti vengono venduti, i nuovi entrano al peso obiettivo con la liquidità
    disponibile (ridotti in proporzione se non basta)."""
    kept = {t: w for t, w in current.items() if t in target}
    new = {t: w for t, w in target.items() if t not in kept}
    cash = max(0.0, 1 - sum(kept.values()))
    need = sum(new.values())
    scale = min(1.0, cash / need) if need else 1.0
    return kept | {t: w * scale for t, w in new.items()}


# --- Strategia 1: il giudizio del tool ---------------------------------------

_SETTINGS_FIELDS = {f.name for f in fields(Settings)}


def _rank_tool_verdict(companies: list[CompanyData], p: dict) -> list[tuple[str, float]]:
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
    return [(r["ticker"], rank_key(r)) for r in results]  # punteggio: rendimento atteso × qualità


TOOL_VERDICT = Strategy(
    id="giudizio_tool",
    name="Giudizio del tool (Graham · Buffett · Munger)",
    description="Compra i titoli con giudizio COMPRA della scheda \"Analizza titolo\": le quattro aree di qualità sopra "
                "il minimo, margine di sicurezza e rendimento atteso adeguati. Classifica per rendimento atteso × qualità.",
    params=[
        # Qualità dell'azienda: punteggi minimi (0-100) delle quattro aree (vedi vit/analysis.py, AREAS)
        Param("min_business", "Qualità del business minima", 60, 30, 80, 10, "num",
              "Redditività: ROE, ROIC, margine lordo, capex su cassa operativa, compensi in azioni."),
        Param("min_earnings", "Crescita e stabilità degli utili minima", 60, 30, 80, 10, "num",
              "Utili e free cash flow positivi, margini stabili, crescita di ricavi e utile per azione, azioni in calo."),
        Param("min_debt", "Livello di indebitamento minimo", 50, 30, 80, 10, "num",
              "100 = poco debito: anni per ripagarlo, copertura degli interessi, debito su patrimonio."),
        Param("min_balance", "Solidità patrimoniale minima", 50, 30, 80, 10, "num",
              "Current ratio, capitale circolante, patrimonio su attivo, peso di avviamento e intangibili."),
        # Prezzo
        Param("min_margin_of_safety", "Margine di sicurezza minimo", 0.25, 0.0, 0.40, 0.10, "pct",
              "Sconto del prezzo sul valore intrinseco stimato (Graham: 33%)."),
        Param("target_return", "Rendimento atteso minimo", 0.15, 0.08, 0.20, 0.02, "pct",
              "Rendimento annuo stimato comprando al prezzo di quel momento."),
    ],
    rank=_rank_tool_verdict,
)

STRATEGIES = {s.id: s for s in (TOOL_VERDICT,)}
