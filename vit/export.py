"""Esportazione di una strategia in un file autodescrittivo, leggibile da altri programmi, AI e chat.

Due formati dallo stesso contenuto:
- JSON (`document`): struttura stabile, identificata da `formato` = "vit-strategia" e `versione`;
- Markdown (`to_markdown`): lo stesso contenuto in testo, da incollare in una chat.

Le regole (indicatori, pesi, estremi) non sono ricopiate a mano: si leggono dal codice dell'analisi
(`vit.analysis.build_checks`) applicato a due aziende fittizie, così il file resta allineato al codice.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Optional

from . import analysis
from .analysis import AREA_MIN, AREAS, Settings
from .models import CompanyData, YearData

FORMAT = "vit-strategia"
VERSION = 1

READ_ME = (
    "Questo file descrive per intero una strategia di investimento del Value Investing Tool: universo, "
    "regola di selezione con tutte le formule, parametri, costruzione del portafoglio, ottimizzazione e "
    "risultati dell'ultimo backtest. Basta questo file per capire e riprodurre la strategia. "
    "Percentuali e rendimenti sono frazioni decimali (0.15 = 15%). I punteggi delle aree vanno da 0 a 100. "
    "Le date sono ISO 8601 (AAAA-MM-GG). I nomi tecnici (campo `id` o `nome`) sono quelli usati nel codice."
)

_LIMIT_INFO = {
    "max_positions": ("Numero massimo di titoli", "Si prendono i primi N titoli della classifica."),
    "max_weight": ("Peso massimo per titolo", "Frazione massima del portafoglio in un solo titolo; il resto non "
                   "investito resta in liquidità a rendimento zero."),
    "weighting": ("Pesi dei titoli", "equal = pesi uguali; score = proporzionali al punteggio di classifica, "
                  "l'eccesso dei titoli al tetto va agli altri."),
    "rebalance": ("Ribilanciamento", "full = a ogni trimestre tutti i titoli tornano al peso obiettivo; let_run = "
                  "i titoli ancora scelti mantengono il peso raggiunto, si vendono solo quelli usciti."),
    "max_per_sector": ("Titoli massimi per settore", "0 = nessun limite."),
    "min_market_cap": ("Capitalizzazione minima (miliardi di dollari)", "0 = nessuna."),
    "exclude_sectors": ("Settori esclusi", "Elenco vuoto = nessuno."),
}

_OBJECTIVES = {
    "window_median": "mediana dei rendimenti annui delle finestre T2",
    "annual_return": "rendimento annuo dell'intero periodo",
    "beat_pct": "quota di finestre T2 che battono l'S&P 500",
    "calmar": "rendimento annuo / perdita massima (Calmar)",
}


# ------------------------------------------------------------------ regole lette dal codice

def _probe(financial: bool) -> list[dict]:
    """Controlli prodotti dall'analisi per un'azienda fittizia (non finanziaria o finanziaria)."""
    co = CompanyData(ticker="X", name="X", currency="USD", price=None, shares_outstanding=None,
                     sector="Financial Services" if financial else "Industrials",
                     years=[YearData(year=2020, net_income=1.0, equity=1.0, total_assets=2.0)])
    m = {"growth_detail": {"revenue_cagr": None, "eps_cagr": None}, "owner_earnings_avg": None,
         "margin_of_safety": None, "expected_return": None, "pe_normalized": None, "pb": None,
         "graham_number": None, "ncav_per_share": None}
    return analysis.build_checks(co, m, Settings())


def indicator_rules() -> dict[str, list[dict]]:
    """Indicatori di ogni area con peso, estremi e a quali aziende si applicano."""
    plain = {c["id"]: c for c in _probe(False) if c["category"] in AREAS}
    fin = {c["id"]: c for c in _probe(True) if c["category"] in AREAS}
    out: dict[str, list[dict]] = {a: [] for a in AREAS}
    for cid in list(plain) + [k for k in fin if k not in plain]:
        c = plain.get(cid) or fin[cid]
        applies = "tutte" if cid in plain and cid in fin else ("non finanziarie" if cid in plain else
                                                                "finanziarie (banche e assicurazioni)")
        rule = {"id": cid, "nome": c["label"], "fonte": c["source"], "peso": c["weight"], "si_applica_a": applies,
                "spiegazione": c["explanation"]}
        if c.get("scale"):
            zero, one = c["scale"]
            rule |= {"valore_punteggio_0": zero, "valore_punteggio_1": one,
                     "verso": "più alto è meglio" if one > zero else "più basso è meglio",
                     "unita": c["format"], "soglie_leggibili": c["threshold"]}
        else:
            rule |= {"punteggio": c["threshold"]}
        if cid == "roic":
            rule["nota"] = "4 se il patrimonio netto è negativo e il ROE non si usa"
        out[c["category"]].append(rule)
    return out


# ------------------------------------------------------------------ documento

def _iso(v):
    return v.isoformat() if isinstance(v, (date, datetime)) else v


def _when(v) -> Optional[str]:
    """Data e ora leggibili, al minuto."""
    return v.strftime("%Y-%m-%d %H:%M") if isinstance(v, datetime) else _iso(v)


def _strategy_def(st: dict):
    from .strategies import STRATEGIES

    return STRATEGIES.get(st["type"])


def _params(st: dict) -> list[dict]:
    sdef = _strategy_def(st)
    if sdef is None:
        return [{"nome": k, "valore": v} for k, v in (st.get("params") or {}).items()]
    values = sdef.resolve(st.get("params"))
    ranges = ((st.get("search") or {}).get("ranges")) or {}
    out = []
    for p in sdef.params:
        item = {"nome": p.name, "etichetta": p.label, "valore": values[p.name], "predefinito": p.default,
                "unita": "frazione (0.25 = 25%)" if p.kind == "pct" else "punti 0-100",
                "intervallo_ammesso": [p.low, p.high], "passo": p.step, "descrizione": p.help}
        if p.name in ranges:
            r = ranges[p.name]
            item["ottimizzato_tra"] = {"min": r.get("min"), "max": r.get("max"), "passo": r.get("step")}
        out.append(item)
    return out


def _selection_rule(st: dict) -> dict:
    s = Settings()
    values = {p["nome"]: p["valore"] for p in _params(st)}
    rules = indicator_rules()
    areas = [{"id": a, "nome": name, "parametro_minimo": AREA_MIN[a], "minimo": values.get(AREA_MIN[a]),
              "indicatori": rules[a]} for a, name in AREAS.items()]
    conditions = [
        {"id": "dati", "regola": "Dati di bilancio sufficienti e owner earnings medi per azione positivi; "
                                 "altrimenti il giudizio è EVITA."},
        *[{"id": a["id"], "regola": f"Punteggio dell'area \"{a['nome']}\" ≥ {a['minimo']:g}"} for a in areas
          if a["minimo"] is not None],
        {"id": "margine", "regola": f"Margine di sicurezza ≥ {values.get('min_margin_of_safety', 0):.0%}"},
        {"id": "rendimento_atteso", "regola": f"Rendimento atteso ≥ {values.get('target_return', 0):.0%}"},
    ]
    return {
        "sintesi": "A ogni ribilanciamento si analizza ogni azienda membro dell'indice a quella data. Si comprano "
                   "le aziende con giudizio COMPRA, cioè che rispettano tutte le condizioni, ordinate per "
                   "rendimento atteso × qualità / 100.",
        "condizioni_tutte_necessarie": conditions,
        "dati_usati": "Solo bilanci SEC già depositati alla data di ribilanciamento, degli ultimi T1 anni, e il "
                      "prezzo a quella data. Nessuna informazione dal futuro.",
        "punteggio_indicatore": "Ogni indicatore ha un punteggio tra 0 e 1, lineare tra il valore che dà 0 e quello "
                                "che dà 1 e limitato a [0, 1]: punteggio = clamp((valore − v0) / (v1 − v0), 0, 1). "
                                "Gli indicatori a quote di anni usano la regola scritta in `punteggio`.",
        "punteggio_area": "Punteggio area = 100 × media pesata dei punteggi degli indicatori calcolabili "
                          "(quelli senza dati sono saltati e il loro peso va agli altri).",
        "qualita": "Qualità = media dei punteggi delle quattro aree (serve alla classifica).",
        "aree_di_qualita": areas,
        "valutazione": {
            "owner_earnings": "Free cash flow meno compensi in azioni, media degli ultimi 3 anni, per azione; per "
                              "banche e assicurazioni l'utile netto.",
            "crescita_stimata": "Mediana della crescita storica di ricavi, utile per azione e owner earnings, "
                                "limitata dalla crescita sostenibile (ROE × quota di utili reinvestita) e dal "
                                "tetto di crescita massima.",
            "flussi": f"{s.horizon_years} anni: per metà orizzonte al tasso stimato, poi in calo lineare fino alla "
                      "crescita perpetua.",
            "valore_intrinseco": "Flussi e valore finale scontati al tasso di sconto (DCF).",
            "margine_di_sicurezza": "(valore intrinseco − prezzo) / valore intrinseco.",
            "rendimento_atteso": f"Rendimento annuo (tasso interno) comprando al prezzo di oggi, incassando gli "
                                 f"owner earnings e rivendendo dopo {s.horizon_years} anni al multiplo di uscita.",
            "ipotesi_fisse": {"tasso_di_sconto": s.discount_rate, "crescita_massima": s.max_growth,
                              "crescita_perpetua": s.terminal_growth, "multiplo_di_uscita": s.exit_multiple,
                              "orizzonte_anni": s.horizon_years},
        },
        "classifica": "rendimento atteso × qualità / 100, dal più alto.",
        "altri_giudizi": "OSSERVA = aree sopra il minimo ma prezzo non adeguato; VALUE SPECULATIVO = prezzo "
                         "adeguato, indebitamento e solidità patrimoniale sopra il minimo ma business o utili "
                         "sotto; EVITA = tutti gli altri casi. Solo COMPRA entra in portafoglio.",
        "codice": "vit/analysis.py (build_checks, area_scores, analyze), vit/strategies.py, vit/portfolio.py",
    }


def _portfolio(st: dict) -> dict:
    from .strategies import Limits

    limits = Limits.from_dict(st.get("limits")).to_dict()
    return {
        "limiti": [{"nome": k, "etichetta": _LIMIT_INFO.get(k, (k, ""))[0], "valore": v,
                    "descrizione": _LIMIT_INFO.get(k, ("", ""))[1]} for k, v in limits.items()],
        "classi_di_azioni": "Delle classi della stessa società (es. GOOG e GOOGL) se ne tiene una sola.",
        "vendita": "Un titolo si vende solo quando a un ribilanciamento non è più tra quelli scelti.",
        "costo_per_operazione": st.get("cost"),
        "costo_descrizione": "Frazione del controvalore scambiato a ogni ribilanciamento.",
        "liquidita": "La parte non investita rende zero.",
    }


def _summary(r: Optional[dict]) -> Optional[dict]:
    if not r:
        return None
    keys = ("start", "quarters", "annual_return", "rating", "benchmark_annual_return", "window_median",
            "window_rating", "good_share", "beat_pct", "max_drawdown", "avg_positions")
    return {k: r.get(k) for k in keys if k in r}


def _optimization(st: dict, opt: Optional[dict]) -> Optional[dict]:
    search = st.get("search")
    if not search and not opt:
        return None
    out = {}
    if search:
        out["impostazioni"] = {
            "criterio": search.get("objective"),
            "criterio_descrizione": _OBJECTIVES.get(search.get("objective"), ""),
            "quota_addestramento": search.get("train_fraction"),
            "combinazioni_massime": search.get("max_evals"),
            "test_conformita": {
                "a_scarto_massimo_mediana": search.get("max_gap"),
                "b_quota_minima_finestre_buone": search.get("min_good_share"),
                "descrizione": "(a) la mediana delle finestre nel periodo di verifica non è più bassa di quella "
                               "in addestramento di oltre lo scarto massimo; (b) almeno la quota minima delle "
                               "finestre di verifica ha rendimento annuo ≥ 10%.",
            },
        }
    if opt and opt.get("result"):
        r = opt["result"]
        best = r.get("best") or {}
        out["esito"] = {
            "eseguita_il": _when(opt.get("finished_at")),
            "combinazioni_provate": r.get("evaluated"), "combinazioni_totali": r.get("grid_size"),
            "data_di_divisione": r.get("split_date"),
            "combinazioni_che_superano_il_test": r.get("passed_count"),
            "posizione_in_classifica_della_scelta": None if r.get("selected_rank") is None else r["selected_rank"] + 1,
            "parametri_scelti": r.get("best_params"), "parametri_aggiornati": r.get("params_updated"),
            "risultato_scelta": {k: _summary(best.get(k)) for k in ("train", "test", "full") if best.get(k)},
            "risultato_parametri_predefiniti": _summary((r.get("baseline_result") or {}).get("full")),
        }
    return out


def _backtest(run: Optional[dict]) -> Optional[dict]:
    if not run:
        return None
    m, cfg = run.get("metrics") or {}, run.get("config") or {}
    w = m.get("windows") or {}
    quarters = run.get("quarters") or []
    last = quarters[-1] if quarters else None
    return {
        "eseguito_il": _when(run.get("created_at")),
        "periodo": {"dal": cfg.get("start"), "al": cfg.get("end"), "trimestri": len(quarters)},
        "benchmark": cfg.get("benchmark", "SPY"),
        "rendimento_annuo": m.get("annual_return"), "giudizio": m.get("rating"),
        "rendimento_annuo_sp500": m.get("benchmark_annual_return"),
        "rendimento_annuo_sp500_pesi_uguali": m.get("equal_weight_annual_return"),
        "perdita_massima": m.get("max_drawdown"), "volatilita_annua": m.get("volatility"),
        "titoli_in_media": m.get("avg_positions"), "quota_investita_media": m.get("avg_invested"),
        "finestre": {"anni": w.get("years"), "numero": w.get("count"), "mediana": w.get("median"),
                     "giudizio_mediana": w.get("median_rating"), "minimo": w.get("min"), "massimo": w.get("max"),
                     "quota_che_batte_sp500": w.get("beat_benchmark_pct"), "per_giudizio": w.get("ratings")},
        "scala_giudizi": "scarso < 10% ≤ buono < 15% ≤ ottimo < 20% ≤ eccellente (rendimento annuo)",
        "rendimenti_trimestrali": [{"data": q["date"], "portafoglio": q.get("return"), "sp500": q.get("benchmark")}
                                   for q in quarters],
        "ultimo_portafoglio": None if not last else {
            "data": last["date"],
            "titoli": [{"ticker": h["ticker"], "peso": h["weight"]} for h in last.get("holdings", [])],
        },
    }


def document(st: dict, run: Optional[dict] = None, opt: Optional[dict] = None) -> dict:
    """Documento completo della strategia salvata `st` (riga della tabella `strategie`), con l'ultimo
    backtest `run` e l'ottimizzazione `opt` che l'ha prodotto, se ci sono."""
    sdef = _strategy_def(st)
    return {
        "formato": FORMAT, "versione": VERSION,
        "generato_il": datetime.now().isoformat(timespec="seconds"), "generato_da": "Value Investing Tool",
        "come_leggere": READ_ME,
        "strategia": {"id": st.get("id"), "nome": st.get("name"), "tipo": st.get("type"),
                      "tipo_nome": sdef.name if sdef else None, "descrizione": sdef.description if sdef else None,
                      "note": st.get("notes"), "creata_il": _iso(st.get("created_at")),
                      "aggiornata_il": _iso(st.get("updated_at"))},
        "universo": {"indice": "S&P 500",
                     "composizione": "Membri dell'indice a ogni data di ribilanciamento, comprese le aziende poi "
                                     "uscite (correzione per il survivorship bias).",
                     "fonti": "Bilanci SEC EDGAR (dal 2009), prezzi rettificati per dividendi e frazionamenti "
                              "da Yahoo Finance."},
        "calendario": {"ribilanciamento": "trimestrale, il primo giorno di gennaio, aprile, luglio e ottobre",
                       "dal": _iso(st.get("start_date")), "al": _iso(st.get("end_date")) or "oggi",
                       "t1_anni_di_bilanci": st.get("t1_years"), "t2_anni_finestre_di_misura": st.get("t2_years")},
        "parametri": _params(st),
        "regola_di_selezione": _selection_rule(st),
        "portafoglio": _portfolio(st),
        "ottimizzazione": _optimization(st, opt),
        "ultimo_backtest": _backtest(run),
    }


# ------------------------------------------------------------------ Markdown

def _pct(v) -> str:
    return "—" if v is None else f"{v * 100:.1f}%"


def _num(v) -> str:
    if v is None:
        return "—"
    return f"{v:g}" if isinstance(v, (int, float)) else str(v)


def _val(v, unit: str) -> str:
    return _pct(v) if unit and unit.startswith("frazione") else _num(v)


def to_markdown(doc: dict) -> str:
    s, cal, sel = doc["strategia"], doc["calendario"], doc["regola_di_selezione"]
    L = [f"# Strategia: {s['nome']}", "",
         f"Formato `{doc['formato']}` versione {doc['versione']} · generato il {doc['generato_il']} da {doc['generato_da']}.",
         "", f"> {doc['come_leggere']}", ""]
    if s.get("descrizione"):
        L += [f"**Tipo:** {s['tipo_nome']} (`{s['tipo']}`). {s['descrizione']}", ""]
    if s.get("note"):
        L += [f"**Note:** {s['note']}", ""]

    L += ["## Universo e calendario", "",
          f"- Universo: {doc['universo']['indice']}. {doc['universo']['composizione']}",
          f"- Fonti: {doc['universo']['fonti']}",
          f"- Ribilanciamento {cal['ribilanciamento']}, dal {cal['dal']} fino a {cal['al']}.",
          f"- T1 = {_num(cal['t1_anni_di_bilanci'])} anni di bilanci a ogni data; "
          f"T2 = {_num(cal['t2_anni_finestre_di_misura'])} anni per le finestre di misura.", ""]

    L += ["## Parametri", "", "| Parametro | Nome | Valore | Predefinito | Ottimizzato tra |", "| --- | --- | --- | --- | --- |"]
    for p in doc["parametri"]:
        u = p.get("unita", "")
        rng = p.get("ottimizzato_tra")
        rng_s = f"{_val(rng['min'], u)} – {_val(rng['max'], u)}, passo {_val(rng['passo'], u)}" if rng else "fisso"
        L.append(f"| {p.get('etichetta', p['nome'])} | `{p['nome']}` | {_val(p['valore'], u)} | "
                 f"{_val(p.get('predefinito'), u)} | {rng_s} |")
    L.append("")

    L += ["## Regola di selezione", "", sel["sintesi"], "", "Condizioni, tutte necessarie:", ""]
    L += [f"{i}. {c['regola']}" for i, c in enumerate(sel["condizioni_tutte_necessarie"], 1)]
    L += ["", sel["dati_usati"], "", f"- {sel['punteggio_indicatore']}", f"- {sel['punteggio_area']}",
          f"- {sel['qualita']}", f"- Classifica: {sel['classifica']}", f"- {sel['altri_giudizi']}", ""]

    for a in sel["aree_di_qualita"]:
        L += [f"### {a['nome']} (minimo {_num(a['minimo'])})", "",
              "| Indicatore | Peso | Punteggio 0 → 1 | Si applica a |", "| --- | --- | --- | --- |"]
        for i in a["indicatori"]:
            scale = i.get("soglie_leggibili") or i.get("punteggio", "")
            nota = f" ({i['nota']})" if i.get("nota") else ""
            L.append(f"| {i['nome']} (`{i['id']}`) | {_num(i['peso'])}{nota} | {scale} | {i['si_applica_a']} |")
        L.append("")

    v = sel["valutazione"]
    h = v["ipotesi_fisse"]
    L += ["### Valutazione", "",
          f"- Owner earnings: {v['owner_earnings']}", f"- Crescita stimata: {v['crescita_stimata']}",
          f"- Flussi: {v['flussi']}", f"- Valore intrinseco: {v['valore_intrinseco']}",
          f"- Margine di sicurezza: {v['margine_di_sicurezza']}", f"- Rendimento atteso: {v['rendimento_atteso']}",
          f"- Ipotesi fisse: tasso di sconto {_pct(h['tasso_di_sconto'])}, crescita massima {_pct(h['crescita_massima'])}, "
          f"crescita perpetua {_pct(h['crescita_perpetua'])}, multiplo di uscita {_num(h['multiplo_di_uscita'])}, "
          f"orizzonte {h['orizzonte_anni']} anni.", ""]

    pf = doc["portafoglio"]
    L += ["## Portafoglio", "", "| Impostazione | Valore | Significato |", "| --- | --- | --- |"]
    for x in pf["limiti"]:
        val = _pct(x["valore"]) if x["nome"] == "max_weight" else (", ".join(x["valore"]) or "nessuno") \
            if isinstance(x["valore"], list) else _num(x["valore"])
        L.append(f"| {x['etichetta']} | {val} | {x['descrizione']} |")
    L += ["", f"- Costo per operazione: {_pct(pf['costo_per_operazione'])} del controvalore scambiato.",
          f"- {pf['liquidita']}", f"- {pf['vendita']}", f"- {pf['classi_di_azioni']}", ""]

    o = doc.get("ottimizzazione")
    if o:
        L += ["## Ottimizzazione", ""]
        if o.get("impostazioni"):
            imp = o["impostazioni"]
            t = imp["test_conformita"]
            L += [f"- Criterio: {imp['criterio_descrizione']} (`{imp['criterio']}`).",
                  f"- Addestramento sulla prima quota {_pct(imp['quota_addestramento'])} del periodo, verifica sul resto.",
                  f"- Combinazioni massime: {_num(imp['combinazioni_massime'])}.",
                  f"- Test di conformità: {t['descrizione']} Scarto massimo {_num(round(t['a_scarto_massimo_mediana'] * 100, 2))} punti, "
                  f"quota minima {_pct(t['b_quota_minima_finestre_buone'])}.", ""]
        if o.get("esito"):
            e = o["esito"]
            L += [f"Eseguita il {e['eseguita_il']}: {e['combinazioni_provate']} combinazioni su {e['combinazioni_totali']}, "
                  f"{e['combinazioni_che_superano_il_test']} superano il test; scelta la n. "
                  f"{e['posizione_in_classifica_della_scelta']} della classifica. Verifica dal {e['data_di_divisione']}.", "",
                  "| Periodo | Rendimento annuo | Mediana finestre | S&P 500 | Perdita massima |", "| --- | --- | --- | --- | --- |"]
            rows = [(k, e["risultato_scelta"].get(k)) for k in ("train", "test", "full")]
            rows.append(("intero periodo, parametri predefiniti del tool", e.get("risultato_parametri_predefiniti")))
            names = {"train": "addestramento", "test": "verifica", "full": "intero periodo"}
            for k, r in rows:
                if r:
                    L.append(f"| {names.get(k, k)} | {_pct(r.get('annual_return'))} | {_pct(r.get('window_median'))} | "
                             f"{_pct(r.get('benchmark_annual_return'))} | {_pct(r.get('max_drawdown'))} |")
            L.append("")

    b = doc.get("ultimo_backtest")
    if b:
        w = b["finestre"]
        L += ["## Ultimo backtest", "",
              f"Dal {b['periodo']['dal']} al {b['periodo']['al']} ({b['periodo']['trimestri']} trimestri), eseguito il {b['eseguito_il']}.", "",
              f"- Rendimento annuo: {_pct(b['rendimento_annuo'])} ({b['giudizio']}); S&P 500: {_pct(b['rendimento_annuo_sp500'])}; "
              f"S&P 500 a pesi uguali: {_pct(b['rendimento_annuo_sp500_pesi_uguali'])}.",
              f"- Perdita massima: {_pct(b['perdita_massima'])}; volatilità annua: {_pct(b['volatilita_annua'])}; "
              f"titoli in media: {_num(round(b['titoli_in_media'], 1)) if b['titoli_in_media'] is not None else '—'}.",
              f"- Finestre di {_num(w['anni'])} anni: {w['numero']}, mediana {_pct(w['mediana'])} ({w['giudizio_mediana']}), "
              f"da {_pct(w['minimo'])} a {_pct(w['massimo'])}, battono l'S&P 500 nel {_pct(w['quota_che_batte_sp500'])} dei casi.",
              f"- Scala: {b['scala_giudizi']}.", ""]
        if b.get("ultimo_portafoglio"):
            u = b["ultimo_portafoglio"]
            L += [f"Portafoglio al {u['data']}: " + ", ".join(f"{t['ticker']} {_pct(t['peso'])}" for t in u["titoli"]) + ".", ""]
        L += ["### Rendimenti trimestrali", "", "| Trimestre dal | Portafoglio | S&P 500 |", "| --- | --- | --- |"]
        L += [f"| {q['data']} | {_pct(q['portafoglio'])} | {_pct(q['sp500'])} |" for q in b["rendimenti_trimestrali"]]
        L.append("")
    return "\n".join(L)
