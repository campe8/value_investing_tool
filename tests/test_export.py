import json
from datetime import date, datetime

from vit import export
from vit.analysis import AREAS


def _strategy(**kw):
    st = {"id": 7, "name": "Prova export", "type": "giudizio_tool",
          "params": {"min_business": 40.0, "min_margin_of_safety": 0.3},
          "limits": {"max_positions": 8, "weighting": "score"}, "t1_years": 5.0, "t2_years": 3.0,
          "start_date": date(2012, 1, 1), "end_date": None, "cost": 0.001, "notes": None,
          "created_at": datetime(2026, 12, 1, 10, 0), "updated_at": datetime(2026, 12, 2, 10, 0),
          "search": {"ranges": {"min_business": {"min": 30.0, "max": 80.0, "step": 10.0}},
                     "objective": "window_median", "train_fraction": 0.7, "max_evals": 200,
                     "max_gap": 0.03, "min_good_share": 0.7}}
    return st | kw


def _run():
    q = {"date": "2026-07-01", "return": 0.02, "benchmark": 0.01,
         "holdings": [{"ticker": "KO", "weight": 0.5}, {"ticker": "AAPL", "weight": 0.5}]}
    return {"created_at": datetime(2026, 12, 3, 9, 30), "config": {"start": "2012-01-01", "end": "2026-12-24"},
            "metrics": {"annual_return": 0.14, "rating": "buono", "windows": {"years": 3, "count": 10, "median": 0.12}},
            "quarters": [q]}


def test_indicator_rules_cover_every_area_with_scales():
    rules = export.indicator_rules()
    assert set(rules) == set(AREAS)
    by_id = {r["id"]: r for a in rules.values() for r in a}
    assert by_id["roe"]["valore_punteggio_0"] == 0.08 and by_id["roe"]["valore_punteggio_1"] == 0.30
    assert by_id["capex_ocf"]["verso"] == "più basso è meglio"
    assert by_id["roa"]["si_applica_a"].startswith("finanziarie")
    assert by_id["gross_margin"]["si_applica_a"] == "non finanziarie"
    assert "punteggio" in by_id["earnings_stability"]  # punteggio a quote di anni, senza estremi


def test_document_is_self_describing_json():
    doc = export.document(_strategy(), _run())
    json.dumps(doc, ensure_ascii=False)  # serializzabile così com'è
    assert doc["formato"] == "vit-strategia" and doc["versione"] == 1
    params = {p["nome"]: p for p in doc["parametri"]}
    assert params["min_business"]["valore"] == 40.0 and params["min_business"]["predefinito"] == 60
    assert params["min_business"]["ottimizzato_tra"] == {"min": 30.0, "max": 80.0, "passo": 10.0}
    assert params["min_debt"]["valore"] == 50  # non impostato: predefinito
    rules = [c["regola"] for c in doc["regola_di_selezione"]["condizioni_tutte_necessarie"]]
    assert any("≥ 40" in r for r in rules) and any("30%" in r for r in rules)
    assert doc["regola_di_selezione"]["valutazione"]["ipotesi_fisse"]["tasso_di_sconto"] == 0.10
    assert doc["ultimo_backtest"]["ultimo_portafoglio"]["titoli"][0] == {"ticker": "KO", "peso": 0.5}
    assert doc["ottimizzazione"]["impostazioni"]["criterio"] == "window_median"


def test_markdown_contains_rules_and_results():
    md = export.to_markdown(export.document(_strategy(), _run()))
    assert md.startswith("# Strategia: Prova export")
    assert "### Qualità del business (minimo 40)" in md
    assert "0 se ≤ 8% · 1 se ≥ 30%" in md
    assert "Rendimento annuo: 14.0% (buono)" in md
    assert "KO 50.0%" in md


def test_document_without_backtest_or_search():
    doc = export.document(_strategy(search=None))
    assert doc["ottimizzazione"] is None and doc["ultimo_backtest"] is None
    assert "## Ultimo backtest" not in export.to_markdown(doc)
