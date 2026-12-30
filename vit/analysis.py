"""Motore di analisi value investing.

Combina tre scuole di pensiero:
- Benjamin Graham: stabilità degli utili, solidità patrimoniale, prezzo basso
  rispetto a utili e patrimonio (P/E, P/B, Graham Number, net-net).
- Warren Buffett: business eccellenti (alto ROE/ROIC, margini elevati e stabili,
  poco capitale richiesto, debito ripagabile in pochi anni) comprati con margine
  di sicurezza rispetto al valore intrinseco (owner earnings scontati).
- Charlie Munger: qualità prima del prezzo ("un'azienda meravigliosa a un prezzo
  equo"), diffidenza verso diluizione e stock option, concentrazione.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import asdict, dataclass
from typing import Callable, Optional

from .models import CompanyData, YearData


@dataclass
class Settings:
    discount_rate: float = 0.10  # rendimento minimo richiesto per scontare i flussi
    target_return: float = 0.15  # rendimento annuo atteso minimo per "COMPRA"
    min_margin_of_safety: float = 0.25  # sconto minimo sul valore intrinseco
    max_growth: float = 0.15  # tetto alla crescita stimata (prudenza)
    terminal_growth: float = 0.03
    exit_multiple: float = 15.0  # multiplo owner earnings a cui si ipotizza di rivendere
    horizon_years: int = 10
    # Punteggi minimi (0-100) delle quattro aree di qualità
    min_business: float = 60.0   # qualità del business (redditività)
    min_earnings: float = 60.0   # crescita e stabilità degli utili
    min_debt: float = 50.0       # livello di indebitamento (100 = poco debito)
    min_balance: float = 50.0    # solidità patrimoniale


# Aree di qualità: ognuna ha un punteggio 0-100 e un minimo nella strategia
AREAS = {
    "business": "Qualità del business",
    "earnings": "Crescita e stabilità degli utili",
    "debt": "Livello di indebitamento",
    "balance": "Solidità patrimoniale",
}
AREA_MIN = {"business": "min_business", "earnings": "min_earnings", "debt": "min_debt", "balance": "min_balance"}


# --------------------------------------------------------------------------- utilità

def _div(a: Optional[float], b: Optional[float]) -> Optional[float]:
    if a is None or b is None or b == 0:
        return None
    return a / b


def _vals(years: list[YearData], fn: Callable[[YearData], Optional[float]]) -> list[float]:
    out = []
    for y in years:
        try:
            v = fn(y)
        except (TypeError, ZeroDivisionError):
            v = None
        if v is not None and not math.isnan(v):
            out.append(v)
    return out


def _mean(xs: list[float]) -> Optional[float]:
    return sum(xs) / len(xs) if xs else None


def cagr(first: Optional[float], last: Optional[float], periods: int) -> Optional[float]:
    if first is None or last is None or periods <= 0 or first <= 0 or last <= 0:
        return None
    return (last / first) ** (1 / periods) - 1


def _series_cagr(years: list[YearData], fn) -> Optional[float]:
    pts = [(y.year, fn(y)) for y in years]
    pts = [(yr, v) for yr, v in pts if v is not None]
    if len(pts) < 3:
        return None
    return cagr(pts[0][1], pts[-1][1], pts[-1][0] - pts[0][0])


def _eps(y: YearData) -> Optional[float]:
    return _div(y.net_income, y.diluted_shares or y.shares)


def _fcf(y: YearData) -> Optional[float]:
    if y.fcf is not None:
        return y.fcf
    if y.operating_cf is not None and y.capex is not None:
        return y.operating_cf - y.capex
    return None


def _owner_earnings(y: YearData) -> Optional[float]:
    """FCF meno compensi in azioni: Buffett e Munger considerano le stock option un costo reale."""
    f = _fcf(y)
    if f is None:
        return None
    return f - (y.sbc or 0)


def _tax_rate(y: YearData) -> float:
    r = _div(y.tax_provision, y.pretax_income)
    if r is None or r < 0 or r > 0.5:
        return 0.21
    return r


def _roic(y: YearData) -> Optional[float]:
    ebit = y.ebit if y.ebit is not None else y.operating_income
    if ebit is None or y.equity is None:
        return None
    invested = (y.total_debt or 0) + y.equity - (y.cash or 0)
    if invested <= 0:
        return None
    return ebit * (1 - _tax_rate(y)) / invested


# ----------------------------------------------------------------- valutazione

def project_cash_flows(base: float, growth: float, s: Settings) -> list[float]:
    """Flussi annui: crescita `growth` per metà orizzonte, poi convergenza lineare a quella terminale."""
    flows, cf = [], base
    half = s.horizon_years // 2
    for t in range(1, s.horizon_years + 1):
        if t <= half:
            g = growth
        else:
            frac = (t - half) / (s.horizon_years - half)
            g = growth + (s.terminal_growth - growth) * frac
        cf *= 1 + g
        flows.append(cf)
    return flows


def dcf_value(base: float, growth: float, s: Settings) -> float:
    flows = project_cash_flows(base, growth, s)
    r, tg = s.discount_rate, s.terminal_growth
    pv = sum(cf / (1 + r) ** t for t, cf in enumerate(flows, 1))
    terminal = flows[-1] * (1 + tg) / (r - tg)
    return pv + terminal / (1 + r) ** len(flows)


def _present_value(flows: list[float], exit_value: float, rate: float) -> float:
    pv, disc = 0.0, 1.0
    k = 1 / (1 + rate)
    for cf in flows:
        disc *= k
        pv += cf * disc
    return pv + exit_value * disc


def price_for_return(base: float, growth: float, rate: float, s: Settings) -> float:
    """Prezzo massimo da pagare oggi per ottenere il rendimento `rate` (uscita al multiplo ipotizzato)."""
    flows = project_cash_flows(base, growth, s)
    return _present_value(flows, flows[-1] * s.exit_multiple, rate)


def expected_return(price: float, base: float, growth: float, s: Settings) -> Optional[float]:
    """Rendimento annuo atteso (IRR): compro a `price`, incasso gli owner earnings, rivendo al multiplo di uscita."""
    if price <= 0 or base <= 0:
        return None
    flows = project_cash_flows(base, growth, s)  # non dipendono dal tasso: calcolati una volta
    exit_value = flows[-1] * s.exit_multiple
    lo, hi = -0.9, 2.0
    while hi - lo > 1e-9:
        mid = (lo + hi) / 2
        if _present_value(flows, exit_value, mid) > price:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def estimate_growth(co: CompanyData, s: Settings) -> tuple[float, dict]:
    ys = co.years
    rev_g = _series_cagr(ys, lambda y: y.revenue)
    eps_g = _series_cagr(ys, _eps)
    oe_g = _series_cagr(ys, _owner_earnings) if not co.is_financial else None
    candidates = [g for g in (rev_g, eps_g, oe_g) if g is not None]
    hist = statistics.median(candidates) if candidates else 0.0

    # Crescita sostenibile = ROE x quota di utili reinvestita
    roes = _vals(ys[-3:], lambda y: _div(y.net_income, y.equity) if (y.equity or 0) > 0 else None)
    payout = _mean(_vals(ys[-3:], lambda y: _div((y.dividends_paid or 0) + (y.buybacks or 0), y.net_income)))
    sustainable = None
    if roes and payout is not None:
        sustainable = _mean(roes) * max(0.0, 1 - min(payout, 1.0))

    g = hist
    # La crescita sostenibile limita quella storica solo se l'azienda non distribuisce quasi tutto
    # (chi riacquista azioni cresce per azione anche senza reinvestire).
    if sustainable is not None and sustainable > 0.03:
        g = min(g, sustainable)
    g = max(0.0, min(g, s.max_growth))
    return g, {"revenue_cagr": rev_g, "eps_cagr": eps_g, "owner_earnings_cagr": oe_g,
               "sustainable_growth": sustainable, "historical_median": hist if candidates else None}


# ----------------------------------------------------------------- checklist

def _check(cid, category, source, label, value, passed, weight, explanation, fmt="pct", threshold=""):
    return {"id": cid, "category": category, "source": source, "label": label, "value": value,
            "passed": passed, "score": None if passed is None else float(passed), "weight": weight,
            "explanation": explanation, "format": fmt, "threshold": threshold}


def linear_score(value: Optional[float], zero: float, one: float) -> Optional[float]:
    """0 al livello "insufficiente" (`zero`), 1 al livello "ottimo" (`one`), lineare in mezzo e limitato
    a [0, 1]. Funziona in entrambi i versi: per gli indicatori "meno è meglio" `one` è minore di `zero`."""
    if value is None:
        return None
    return min(1.0, max(0.0, (value - zero) / (one - zero)))


_FMT_LIMIT = {"pct": lambda v: f"{v * 100:g}%", "x": lambda v: f"{v:g}x", "num": lambda v: f"{v:g}",
              "years_num": lambda v: f"{v:g} anni", "pts": lambda v: f"{v * 100:g} punti"}


def _scored(cid, area, source, label, value, weight, zero, one, explanation, fmt="pct", score=None, note=""):
    """Indicatore di un'area di qualità con punteggio continuo da 0 a 1 (vedi `linear_score`)."""
    if zero is None:  # punteggio già calcolato (quote di anni)
        threshold = note
    else:
        if score is None:
            score = linear_score(value, zero, one)
        f = _FMT_LIMIT.get(fmt, _FMT_LIMIT["num"])
        lo, hi = ("≤", "≥") if one > zero else ("≥", "≤")
        threshold = f"0 se {lo} {f(zero)} · 1 se {hi} {f(one)}"
    return {"id": cid, "category": area, "source": source, "label": label, "value": value, "score": score,
            "passed": None if score is None else score >= 0.5, "weight": weight, "explanation": explanation,
            "format": fmt, "threshold": threshold, "scale": None if zero is None else [zero, one]}


def _share(xs: list[float], cond) -> Optional[float]:
    """Quota di anni in cui vale la condizione."""
    return sum(1 for x in xs if cond(x)) / len(xs) if xs else None


def _all(xs: list[float], cond) -> Optional[bool]:
    return all(cond(x) for x in xs) if xs else None


def build_checks(co: CompanyData, m: dict, s: Settings) -> list[dict]:
    ys = co.years
    fin = co.is_financial
    c = []

    last = ys[-1] if ys else YearData(year=0)
    neg_equity = any((y.equity or 0) <= 0 for y in ys if y.equity is not None)

    # ---- 1. QUALITÀ DEL BUSINESS: redditività del capitale (Buffett / Munger)
    roes = _vals(ys, lambda y: _div(y.net_income, y.equity) if (y.equity or 0) > 0 else None)
    use_roe = bool(roes) and not neg_equity
    if use_roe:
        c.append(_scored("roe", "business", "Buffett", "ROE medio", _mean(roes), 1.5, 0.08, 0.30,
                         "Un rendimento sul capitale proprio alto è il segno di un vantaggio competitivo (moat). "
                         "Attenzione: debito e riacquisti di azioni lo gonfiano, per questo conta anche il ROIC."))
        c.append(_scored("roe_min", "business", "Buffett", "ROE minimo (costanza)", min(roes), 0.5, 0.0, 0.20,
                         "Il ROE dell'anno peggiore: un business eccellente resta redditizio anche negli anni difficili."))
    if not fin:
        roics = _vals(ys, _roic)
        c.append(_scored("roic", "business", "Buffett/Munger", "ROIC medio", _mean(roics) if roics else None,
                         2 if use_roe else 4, 0.06, 0.25,
                         "Rendimento sul capitale investito (proprio e di debito): quanto valore crea ogni dollaro nel business."
                         + ("" if use_roe else " Patrimonio netto negativo (spesso per riacquisti): il ROE non è significativo, "
                            "il suo peso passa al ROIC.")))
        gms = _vals(ys, lambda y: _div(y.gross_profit, y.revenue))
        c.append(_scored("gross_margin", "business", "Buffett", "Margine lordo medio", _mean(gms) if gms else None, 1, 0.20, 0.60,
                         "Margini lordi elevati indicano potere di prezzo: il cliente paga per il marchio o il prodotto."))
        capex = _vals(ys, lambda y: _div(y.capex, y.operating_cf) if (y.operating_cf or 0) > 0 and y.capex is not None else None)
        c.append(_scored("capex_ocf", "business", "Buffett", "Capex / flusso di cassa operativo", _mean(capex) if capex else None,
                         1, 0.70, 0.15,
                         "Quota della cassa generata che va reinvestita per mantenere e far crescere il business: "
                         "meno serve, più resta agli azionisti."))
        sbc = _vals(ys, lambda y: _div(y.sbc, _fcf(y)) if (_fcf(y) or 0) > 0 and y.sbc is not None else None)
        c.append(_scored("sbc", "business", "Munger", "Compensi in azioni / free cash flow", _mean(sbc) if sbc else None,
                         0.5, 0.30, 0.05,
                         "Munger considerava le stock option un costo nascosto che trasferisce valore dagli azionisti al management."))
    else:
        roas = _vals(ys, lambda y: _div(y.net_income, y.total_assets))
        c.append(_scored("roa", "business", "Buffett", "ROA medio (banche e assicurazioni)", _mean(roas) if roas else None,
                         2, 0.005, 0.015, "Per le istituzioni finanziarie un ROA di almeno l'1% indica redditività senza leva eccessiva."))

    # ---- 2. CRESCITA E STABILITÀ DEGLI UTILI (Graham / Buffett)
    nis = _vals(ys, lambda y: y.net_income)
    sh_ni = _share(nis, lambda x: x > 0)
    c.append(_scored("earnings_stability", "earnings", "Graham", "Anni con utile netto positivo", sh_ni, 2, None, None,
                     "Graham richiedeva utili positivi ogni anno. Punteggio = quota di anni al quadrato: anche un solo anno "
                     "in perdita pesa (4 anni su 5 → 0,64).", fmt="share", score=None if sh_ni is None else sh_ni ** 2,
                     note="quota di anni al quadrato"))
    if not fin:
        fcfs = _vals(ys, _fcf)
        sh_fcf = _share(fcfs, lambda x: x > 0)
        c.append(_scored("fcf_positive", "earnings", "Buffett", "Anni con free cash flow positivo", sh_fcf, 1.5, None, None,
                         "Gli utili contano poco se non diventano cassa. Punteggio = quota di anni al quadrato.",
                         fmt="share", score=None if sh_fcf is None else sh_fcf ** 2, note="quota di anni al quadrato"))
    oms = _vals(ys, lambda y: _div(y.operating_income, y.revenue))
    stdev = statistics.pstdev(oms) if len(oms) >= 3 else None
    c.append(_scored("margin_stability", "earnings", "Buffett", "Stabilità del margine operativo (deviazione standard)",
                     stdev, 1, 0.10, 0.01,
                     "Margini prevedibili rendono prevedibili gli utili futuri, condizione per stimarne il valore.", fmt="pts"))
    rev_g = m["growth_detail"]["revenue_cagr"]
    c.append(_scored("revenue_growth", "earnings", "Buffett", "Crescita annua dei ricavi", rev_g, 1, 0.0, 0.12,
                     "Un'azienda con un vantaggio competitivo tende ad aumentare le vendite nel tempo."))
    eps_g = m["growth_detail"]["eps_cagr"]
    c.append(_scored("eps_growth", "earnings", "Graham/Buffett", "Crescita annua dell'utile per azione", eps_g, 1.5, 0.0, 0.15,
                     "La crescita dell'utile per azione è ciò che, nel lungo periodo, fa salire il valore dell'azione."))
    sh = [y.diluted_shares or y.shares for y in ys if (y.diluted_shares or y.shares)]
    sh_change = cagr(sh[0], sh[-1], len(sh) - 1) if len(sh) >= 2 else None
    c.append(_scored("no_dilution", "earnings", "Munger", "Variazione annua del numero di azioni", sh_change, 1, 0.03, -0.03,
                     "Riacquisti a prezzi sensati aumentano la quota di ogni azionista; le emissioni la diluiscono."))
    divs = [y.dividends_paid for y in ys]
    sh_div = _share(divs, lambda d: (d or 0) > 0)
    c.append(_scored("dividend_record", "earnings", "Graham", "Anni con dividendo pagato", sh_div, 0.5, None, None,
                     "Graham richiedeva una storia ininterrotta di dividendi (Buffett non lo considera essenziale). "
                     "Punteggio = quota di anni.", fmt="share", score=sh_div, note="quota di anni"))

    # ---- 3. LIVELLO DI INDEBITAMENTO (Graham / Buffett)
    if not fin:
        # Debito lordo (la cassa non si toglie: può servire all'attività, essere all'estero o andare in riacquisti,
        # mentre il debito va comunque rimborsato o rifinanziato) diviso per il free cash flow medio degli ultimi
        # 3 anni (flusso di cassa operativo − capex). Senza voci di debito a bilancio il debito vale 0.
        debt = last.total_debt or 0
        avg_fcf = _mean(_vals(ys[-3:], _fcf))
        if debt <= 0:
            yrs, sc = 0.0, None
        elif avg_fcf and avg_fcf > 0:
            yrs, sc = debt / avg_fcf, None
        else:
            yrs, sc = None, 0.0  # debito e flussi di cassa negativi: punteggio nullo
        c.append(_scored("debt_payback", "debt", "Buffett", "Anni di free cash flow per ripagare il debito", yrs, 2, 8, 1,
                         "Buffett preferisce aziende che potrebbero estinguere i debiti con pochi anni di flussi di cassa "
                         "(la regola dei 3-4 anni di utili è di M. Buffett e D. Clark). Debito finanziario totale, senza "
                         "togliere la cassa, diviso per il free cash flow medio degli ultimi 3 anni (flusso operativo − capex).",
                         fmt="years_num", score=sc))
        ebit = last.ebit if last.ebit is not None else last.operating_income
        cov = None
        if ebit is not None:
            cov = 999.0 if not last.interest_expense else ebit / abs(last.interest_expense)
        c.append(_scored("interest_coverage", "debt", "Graham", "Copertura degli interessi (EBIT / interessi)", cov, 1.5, 3, 15,
                         "Gli interessi devono essere una frazione piccola del reddito operativo.", fmt="x"))
        de, sc = None, None
        if last.total_debt is not None and last.equity is not None:
            if last.equity > 0:
                de = last.total_debt / last.equity
            else:
                sc = 0.0  # patrimonio netto negativo
        c.append(_scored("debt_equity", "debt", "Graham/Buffett", "Debito / patrimonio netto", de, 1, 2.0, 0.3,
                         "Poco debito significa attraversare le crisi senza dover emettere azioni a prezzi stracciati. "
                         "Con patrimonio netto negativo il punteggio è 0.", fmt="x", score=sc))
    else:
        eq_assets = _div(last.equity, last.total_assets)
        c.append(_scored("capital_ratio", "debt", "Graham", "Patrimonio / attivo (banche e assicurazioni)", eq_assets, 1, 0.06, 0.12,
                         "Un cuscinetto di capitale adeguato protegge da perdite sui crediti o sugli investimenti."))

    # ---- 4. SOLIDITÀ PATRIMONIALE (Graham)
    assets = last.total_assets if (last.total_assets or 0) > 0 else None
    if not fin:
        cr = _div(last.current_assets, last.current_liabilities)
        c.append(_scored("current_ratio", "balance", "Graham", "Current ratio (attività / passività correnti)", cr, 1, 0.8, 2.0,
                         "Attività correnti superiori alle passività a breve: l'azienda paga i debiti senza affanni. "
                         "(Graham chiedeva 2.)", fmt="x"))
        nwc = None
        if assets and last.current_assets is not None and last.current_liabilities is not None:
            nwc = (last.current_assets - last.current_liabilities) / assets
        c.append(_scored("nwc", "balance", "Graham", "Capitale circolante netto / attivo", nwc, 1, -0.05, 0.20,
                         "Capitale circolante positivo: le risorse a breve coprono gli impegni a breve con margine."))
        c.append(_scored("equity_assets", "balance", "Graham", "Patrimonio netto / attivo",
                         _div(last.equity, assets) if assets else None, 1, 0.10, 0.50,
                         "Quota dell'attivo finanziata dagli azionisti e non da creditori. Negativo = punteggio 0."))
    c.append(_scored("intangibles", "balance", "Graham", "Avviamento e intangibili / attivo",
                     (last.goodwill_intangibles or 0) / assets if assets else None, 1, 0.60, 0.10,
                     "Avviamento e intangibili nascono spesso da acquisizioni pagate care e non si possono vendere in una crisi."))

    # ---- VALUTAZIONE (prezzo vs valore)
    mos = m["margin_of_safety"]
    c.append(_check("margin_of_safety", "valutazione", "Graham/Buffett",
                    f"Margine di sicurezza ≥ {s.min_margin_of_safety:.0%} sul valore intrinseco", mos,
                    None if mos is None else mos >= s.min_margin_of_safety, 3,
                    "Comprare con ampio sconto sul valore stimato protegge dagli errori di stima e dalla sfortuna.",
                    threshold=f"≥ {s.min_margin_of_safety:.0%}"))
    er = m["expected_return"]
    c.append(_check("expected_return", "valutazione", "Buffett", f"Rendimento annuo atteso ≥ {s.target_return:.0%}", er,
                    None if er is None else er >= s.target_return, 3,
                    f"Stima del rendimento annuo comprando oggi, incassando gli owner earnings e rivendendo dopo {s.horizon_years} anni a {s.exit_multiple:.0f}x.",
                    threshold=f"≥ {s.target_return:.0%}"))
    pe = m["pe_normalized"]
    c.append(_check("pe", "valutazione", "Graham", "P/E (utile medio 3 anni) ≤ 15", pe, None if pe is None else 0 < pe <= 15, 1,
                    "Graham non pagava più di 15 volte gli utili medi recenti.", fmt="x", threshold="≤ 15"))
    pb = m["pb"]
    prod = pe * pb if (pe and pb and pe > 0 and pb > 0) else None
    c.append(_check("graham_product", "valutazione", "Graham", "P/E × P/B ≤ 22,5", prod, None if prod is None else prod <= 22.5, 1,
                    "Regola di Graham: consente un P/E più alto se il prezzo è vicino al patrimonio netto, e viceversa.",
                    fmt="x", threshold="≤ 22,5"))
    gn = m["graham_number"]
    c.append(_check("graham_number", "valutazione", "Graham", "Prezzo ≤ Graham Number", gn, None if gn is None else co.price <= gn, 1,
                    "Graham Number = √(22,5 × EPS × valore contabile per azione): prezzo massimo per un investitore difensivo.",
                    fmt="money", threshold=f"prezzo {co.price:,.2f}" if co.price else ""))
    ncav = m["ncav_per_share"]
    c.append(_check("net_net", "valutazione", "Graham", "Net-net: prezzo ≤ 2/3 del capitale circolante netto", ncav,
                    None if ncav is None or fin else co.price <= ncav * 2 / 3, 0,
                    "Il criterio più estremo di Graham (raro oggi). Informativo: non pesa sul punteggio.", fmt="money"))
    return c


def area_scores(checks: list[dict]) -> dict:
    """Punteggi 0-100: media pesata dei punteggi degli indicatori di ogni area (quelli non calcolabili
    vengono saltati e il loro peso va agli altri). "qualita" = media delle quattro aree, usata nella
    classifica delle strategie; "valutazione" = quota pesata dei controlli di prezzo superati."""
    out = {}
    for cat in (*AREAS, "valutazione"):
        items = [ch for ch in checks if ch["category"] == cat and ch.get("score") is not None and ch["weight"] > 0]
        tot = sum(ch["weight"] for ch in items)
        out[cat] = round(100 * sum(ch["weight"] * ch["score"] for ch in items) / tot, 1) if tot else None
    areas = [out[a] for a in AREAS if out[a] is not None]
    out["qualita"] = round(sum(areas) / len(areas), 1) if areas else None
    out["totale"] = round(0.65 * (out["qualita"] or 0) + 0.35 * (out["valutazione"] or 0), 1)
    return out


# ----------------------------------------------------------------- analisi completa

QUALITATIVE_QUESTIONS = [
    ("Munger", "Capisco davvero come guadagna questa azienda? È nel mio cerchio di competenza?"),
    ("Buffett", "Ha un vantaggio competitivo duraturo (marchio, costi bassi, effetto rete, costi di cambiamento, licenze)?"),
    ("Buffett", "Sarà ancora rilevante e redditizia tra 10-20 anni? Rischia di essere resa obsoleta dalla tecnologia?"),
    ("Buffett", "Il management è onesto, capace e alloca bene il capitale (riacquisti sotto valore, acquisizioni sensate)?"),
    ("Munger", "Gli incentivi del management sono allineati con gli azionisti?"),
    ("Munger", "Inversione: cosa potrebbe distruggere questo business? Quanto è probabile?"),
    ("Graham", "Se la Borsa chiudesse per 5 anni, sarei tranquillo a possederla?"),
]


def analyze(co: CompanyData, s: Optional[Settings] = None) -> dict:
    s = s or Settings()
    ys = co.years
    out: dict = {
        "ticker": co.ticker, "name": co.name, "currency": co.currency, "price": co.price,
        "sector": co.sector, "industry": co.industry, "country": co.country, "market_cap": co.market_cap,
        "is_financial": co.is_financial, "years_available": len(ys), "settings": asdict(s),
        "qualitative_questions": [{"source": a, "question": q} for a, q in QUALITATIVE_QUESTIONS],
    }
    if len(ys) < 3 or not co.price or not co.shares_outstanding:
        out.update(verdict="DATI INSUFFICIENTI", verdict_reason="Servono almeno 3 anni di bilanci, prezzo e numero di azioni.",
                   scores={**{a: None for a in AREAS}, "qualita": None, "valutazione": None, "totale": None},
                   metrics={}, checks=[], history=_history(ys), notes=[])
        return out

    shares = co.shares_outstanding
    recent = ys[-3:]
    # Base dei flussi: owner earnings (FCF - SBC) per le aziende industriali, utile netto per le finanziarie
    if co.is_financial:
        base_total = _mean(_vals(recent, lambda y: y.net_income))
        base_label = "Utile netto medio 3 anni"
    else:
        base_total = _mean(_vals(recent, _owner_earnings))
        base_label = "Owner earnings medi 3 anni (FCF − compensi in azioni)"
    base_ps = _div(base_total, shares)
    growth, gdetail = estimate_growth(co, s)

    intrinsic = er = buy_below = mos = None
    if base_ps and base_ps > 0:
        intrinsic = dcf_value(base_ps, growth, s)
        er = expected_return(co.price, base_ps, growth, s)
        buy_below = min(intrinsic * (1 - s.min_margin_of_safety), price_for_return(base_ps, growth, s.target_return, s))
        mos = (intrinsic - co.price) / intrinsic

    eps_avg = _div(_mean(_vals(recent, lambda y: y.net_income)), shares)
    last = ys[-1]
    bvps = _div(last.equity, shares)
    graham_number = math.sqrt(22.5 * eps_avg * bvps) if (eps_avg and bvps and eps_avg > 0 and bvps > 0) else None
    ncav = None
    if last.current_assets is not None and last.total_liabilities is not None:
        ncav = (last.current_assets - last.total_liabilities) / shares

    metrics = {
        "base_label": base_label,
        "owner_earnings_avg": base_total,
        "owner_earnings_per_share": base_ps,
        "owner_earnings_yield": _div(base_ps, co.price),
        "growth_used": growth,
        "growth_detail": gdetail,
        "intrinsic_value": intrinsic,
        "margin_of_safety": mos,
        "expected_return": er,
        "buy_below_price": buy_below,
        "pe_normalized": _div(co.price, eps_avg),
        "pb": _div(co.price, bvps),
        "graham_number": graham_number,
        "ncav_per_share": ncav,
        "dividend_yield": _div(co.dividend_per_share, co.price),
    }
    checks = build_checks(co, metrics, s)

    scores = area_scores(checks)
    weak = [AREAS[a].lower() for a in AREAS if (scores[a] or 0) < getattr(s, AREA_MIN[a])]
    quality_ok = not weak
    strong = (scores["debt"] or 0) >= s.min_debt and (scores["balance"] or 0) >= s.min_balance
    value_ok = mos is not None and er is not None and mos >= s.min_margin_of_safety and er >= s.target_return
    if base_ps is None or base_ps <= 0:
        verdict, reason = "EVITA", "Flussi di cassa per l'azionista negativi o assenti: impossibile stimare un valore intrinseco prudente."
    elif quality_ok and value_ok:
        verdict, reason = "COMPRA", "Azienda di qualità, finanziariamente solida, a un prezzo con margine di sicurezza adeguato."
    elif quality_ok:
        verdict, reason = "OSSERVA", "Ottima azienda ma il prezzo attuale non offre abbastanza margine: attendere un prezzo migliore."
    elif value_ok and strong:
        verdict, reason = "VALUE SPECULATIVO", "Prezzo molto basso ma qualità del business sotto soglia (stile 'cicca di sigaro' di Graham): rischio più alto."
    else:
        verdict, reason = "EVITA", "Non soddisfa insieme i criteri di qualità e di prezzo."
    if weak and verdict in ("EVITA", "VALUE SPECULATIVO") and base_ps and base_ps > 0:
        reason += f" Sotto il minimo: {', '.join(weak)}."

    notes = []
    if len(ys) < 7:
        notes.append(f"Storico disponibile: {len(ys)} anni. Graham e Buffett guardavano 10 anni: verifica la storia completa nei bilanci.")
    if co.is_financial:
        notes.append("Settore finanziario: valutazione basata sugli utili; alcuni indicatori industriali non sono applicabili.")
    if growth >= s.max_growth:
        notes.append(f"La crescita storica è stata limitata al {s.max_growth:.0%} per prudenza.")

    out.update(verdict=verdict, verdict_reason=reason, scores=scores, metrics=metrics, checks=checks,
               history=_history(ys), notes=notes)
    return out


def _history(ys: list[YearData]) -> list[dict]:
    return [{
        "year": y.year,
        "revenue": y.revenue,
        "net_income": y.net_income,
        "eps": _eps(y),
        "fcf": _fcf(y),
        "owner_earnings": _owner_earnings(y),
        "gross_margin": _div(y.gross_profit, y.revenue),
        "operating_margin": _div(y.operating_income, y.revenue),
        "roe": _div(y.net_income, y.equity) if (y.equity or 0) > 0 else None,
        "roic": _roic(y),
        "debt": y.total_debt,
        "shares": y.diluted_shares or y.shares,
    } for y in ys]
