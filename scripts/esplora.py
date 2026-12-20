"""Mostra passo per passo l'analisi di un titolo (i risultati parziali di vit/analysis.py).

Uso (dalla cartella del progetto):
    .venv\\Scripts\\python scripts\\esplora.py KO                  analisi di oggi (dati Yahoo)
    .venv\\Scripts\\python scripts\\esplora.py KO 2016-01-01       come appariva a una data (bilanci SEC)
    .venv\\Scripts\\python scripts\\esplora.py KO 2016-01-01 3     ... con T1 = 3 anni (predefinito 5)

Per fermarsi a metà e guardare le variabili: aprire questo file in VS Code, mettere un punto di
interruzione (clic a sinistra del numero di riga) e premere F5.
"""
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # per trovare il pacchetto vit
sys.stdout.reconfigure(encoding="utf-8")

from vit import analysis, data_provider, history  # noqa: E402
from vit.analysis import Settings  # noqa: E402


def pct(v):
    return "–" if v is None else f"{v * 100:,.1f}%"


def num(v, d=2):
    return "–" if v is None else f"{v:,.{d}f}"


def main(ticker: str, as_of: str | None = None, t1: float = 5) -> None:
    s = Settings()  # parametri predefiniti; per provarne altri: Settings(target_return=0.12, ...)
    if as_of:
        h = history.load(ticker)
        if h is None:
            sys.exit(f"Nessun dato SEC per {ticker}")
        co = h.snapshot(date.fromisoformat(as_of), t1)
        print(f"{ticker} al {as_of}, bilanci degli ultimi {t1:g} anni (SEC)")
    else:
        co = data_provider.get_company(ticker)
        print(f"{ticker} oggi (Yahoo Finance)")
    if co is None:
        sys.exit("Dati non disponibili a quella data")

    print(f"\n1. Dati di partenza: prezzo {num(co.price)}, azioni {num(co.shares_outstanding, 0)}, "
          f"anni di bilancio {len(co.years)} ({', '.join(str(y.year) for y in co.years)})")
    print("   Anno   Ricavi (mln)   Utile netto (mln)   Free cash flow (mln)   Owner earnings (mln)")
    for y in co.years:
        m = lambda v: num(None if v is None else v / 1e6, 0)  # noqa: E731
        print(f"   {y.year}   {m(y.revenue):>12}   {m(y.net_income):>17}   {m(analysis._fcf(y)):>20}   "
              f"{m(analysis._owner_earnings(y)):>20}")

    growth, g = analysis.estimate_growth(co, s)
    print(f"\n2. Crescita: ricavi {pct(g['revenue_cagr'])}, utile per azione {pct(g['eps_cagr'])}, "
          f"owner earnings {pct(g['owner_earnings_cagr'])} → mediana {pct(g['historical_median'])}; "
          f"sostenibile {pct(g['sustainable_growth'])} → usata {pct(growth)} (tetto {pct(s.max_growth)})")

    r = analysis.analyze(co, s)
    m = r["metrics"]
    if not m:
        sys.exit(f"\n{r['verdict']}: {r['verdict_reason']}")
    base = m["owner_earnings_per_share"]
    print(f"\n3. Base dei flussi: {m['base_label']} = {num(base)} per azione")
    if base and base > 0:
        flows = analysis.project_cash_flows(base, growth, s)
        print("   Flussi per azione dei prossimi 10 anni: " + ", ".join(num(f) for f in flows))

    print(f"\n4. Valutazione: valore intrinseco {num(m['intrinsic_value'])} contro prezzo {num(co.price)} "
          f"→ margine di sicurezza {pct(m['margin_of_safety'])} (minimo {pct(s.min_margin_of_safety)})")
    print(f"   Rendimento atteso {pct(m['expected_return'])} (minimo {pct(s.target_return)}); "
          f"comprare sotto {num(m['buy_below_price'])}")

    print("\n5. Indicatori di qualità (punteggio continuo 0-100) e controlli di prezzo (✓ / ✗)")
    for cat in (*analysis.AREAS, "valutazione"):
        title = analysis.AREAS.get(cat, "Prezzo e valutazione")
        print(f"   {title.upper()}: punteggio {num(r['scores'][cat], 1)}")
        for ch in r["checks"]:
            if ch["category"] != cat:
                continue
            sc = ch.get("score")
            mark = "  ·" if sc is None else f"{sc * 100:3.0f}" if cat in analysis.AREAS else ("  ✓" if ch["passed"] else "  ✗")
            print(f"     {mark}  peso {ch['weight']:<3g} {ch['label']}  (valore: {ch['value']}; {ch['threshold']})")

    print(f"\n6. Giudizio: {r['verdict']} — {r['verdict_reason']}")
    print("   Minimi: " + ", ".join(f"{analysis.AREAS[a].lower()} ≥ {getattr(s, analysis.AREA_MIN[a]):g}"
                                  for a in analysis.AREAS))

if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    main(args[0].upper(), args[1] if len(args) > 1 else None, float(args[2]) if len(args) > 2 else 5)
