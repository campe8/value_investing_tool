"""Processo batch: l'unico punto che scarica dati dai fornitori e popola il DB.

Il backend non chiama mai i fornitori: legge solo dal DB ciò che questo processo ha scritto. Pensato per
girare ogni notte (attività pianificata di Windows, `scripts/batch_notturno.cmd`), si può lanciare a mano.

Passi:
1. composizione dell'S&P 500 (Wikipedia) e dati delle aziende uscite dall'indice non ancora importate;
2. per ogni azienda seguita (S&P 500 attuale, universi predefiniti, aziende aggiunte dall'utente,
   indice di riferimento dei backtest):
   - Yahoo Finance: quotazione (ogni giorno), bilanci nelle tabelle di appoggio `yahoo_*` (ogni settimana),
     storico prezzi (giorni nuovi);
   - SEC EDGAR (società quotate negli USA): voci di bilancio in `fatti_sec` (ogni settimana);
   - bilanci standardizzati (`vit/bilanci.py`) ricalcolati se è cambiato qualcosa;
3. tassi di cambio tra valuta di bilancio e di quotazione.

Ogni esecuzione è registrata nella tabella `batch_esecuzioni`.

    python -m vit.batch                     # tutto (ciò che è scaduto)
    python -m vit.batch --ticker KO ENI.MI  # solo queste aziende (vengono anche aggiunte alle seguite)
    python -m vit.batch --forza             # riscarica anche ciò che non è scaduto
    python -m vit.batch --solo-ricalcolo    # nessun download: ricalcola i bilanci standard di tutte le
                                            # aziende dalle tabelle di appoggio (dopo un cambio di regole)
"""
from __future__ import annotations

import argparse
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date

from . import bilanci, data_provider, db, sec, sp500
from .universes import UNIVERSES

BENCHMARKS = ["SPY"]


def _log(msg: str) -> None:
    print(f"{time.strftime('%H:%M:%S')} {msg}", flush=True)


def tickers() -> list[str]:
    """Aziende da aggiornare: seguite dall'utente, S&P 500 attuale, universi predefiniti, riferimenti."""
    with db._conn() as c:
        followed = [r["ticker"] for r in c.execute("SELECT ticker FROM aziende_seguite").fetchall()]
        members = [r["ticker"] for r in c.execute("SELECT ticker FROM sp500_componenti").fetchall()]
    universe = [t for u in UNIVERSES.values() for t in u["tickers"]]
    return list(dict.fromkeys(t.strip().upper() for t in followed + members + universe + BENCHMARKS if t.strip()))


def update_sp500(log=_log) -> None:
    current, changes = sp500.fetch_current(), sp500.fetch_changes()
    sp500.write_tickers_file([r["ticker"] for r in current])
    sp500.save(current, changes)
    with db._conn() as c:
        done = {r["ticker"] for r in c.execute("SELECT ticker FROM sp500_usciti").fetchall()}
    todo = [r for r in sp500.removed_since(date(2010, 1, 1)) if r["ticker"] not in done]
    log(f"S&P 500: {len(current)} componenti, {len(changes)} modifiche; uscite da importare: {len(todo)}")
    for r in todo:
        try:
            status = sp500.import_removed(r["ticker"], r["name"], r["removed_on"])
            if status == "ok":
                bilanci.rebuild(r["ticker"])
        except Exception as e:  # un'azienda problematica non blocca le altre
            status = f"errore: {e}"
        log(f"  uscita {r['ticker']} ({r['removed_on']}): {status}")


def update_ticker(t: str, force: bool = False) -> dict:
    """Aggiorna un'azienda da tutte le fonti e, se è cambiato qualcosa, ricalcola i bilanci standard."""
    out: dict = {}
    changed = False
    try:
        out["yahoo"] = data_provider.refresh_company(t, force=force)
        changed |= out["yahoo"] == "bilanci"
    except data_provider.DataError as e:
        out["yahoo"] = f"errore: {e}"
    if db.get_company(t) is None:
        return out | {"esito": "non trovata"}
    try:
        out["prezzi"] = data_provider.update_prices(t, force=force)
        changed |= out["prezzi"] == "full"  # storico ricalcolato (split): cambia la base delle azioni
    except data_provider.DataError as e:
        out["prezzi"] = f"errore: {e}"
    if "." not in t:  # i ticker con suffisso di borsa (ENI.MI, NESN.SW) non sono società USA
        try:
            out["sec"] = sec.update(t, force=force)
            changed |= out["sec"] == "ok"
        except Exception as e:
            out["sec"] = f"errore: {e}"
    if changed or force or not db.get_standard_exists(t):
        src, n = bilanci.rebuild(t)
        out["bilanci"] = f"{src or 'nessuna fonte'} ({n} versioni)"
    return out | {"esito": "ok"}


def update_fx(force: bool = False) -> int:
    with db._conn() as c:
        rows = c.execute("SELECT DISTINCT financial_currency f, currency q FROM companies "
                         "WHERE financial_currency IS NOT NULL AND currency IS NOT NULL "
                         "AND financial_currency <> currency").fetchall()
    return data_provider.refresh_fx({(r["f"], r["q"]) for r in rows}, force=force)


def rebuild_all(log=_log) -> Counter:
    with db._conn() as c:
        ts = [r["ticker"] for r in c.execute("SELECT ticker FROM companies ORDER BY ticker").fetchall()]
    counts: Counter = Counter()
    with ThreadPoolExecutor(max_workers=6) as ex:
        for i, (src, _n) in enumerate(ex.map(bilanci.rebuild, ts), 1):
            counts[src or "nessuna fonte"] += 1
            if i % 100 == 0:
                log(f"ricalcolo {i}/{len(ts)}")
    return counts


def run(only: list[str] | None = None, force: bool = False, rebuild_only: bool = False, workers: int = 4,
        log=_log) -> dict:
    bid = db.batch_start()
    summary: dict = {"avvio": time.strftime("%Y-%m-%d %H:%M:%S")}
    try:
        bilanci.save_catalogue()  # impaginazione dei prospetti (voci_bilancio), dal catalogo dei campi
        if rebuild_only:
            summary["ricalcolo"] = dict(rebuild_all(log))
        else:
            if only:
                for t in only:
                    db.add_followed(t)
            else:
                try:
                    update_sp500(log)
                except Exception as e:
                    log(f"S&P 500 non aggiornato: {e}")
                    summary["sp500"] = f"errore: {e}"
            todo = only or tickers()
            log(f"Aziende da aggiornare: {len(todo)}")
            counts: Counter = Counter()
            errors: dict[str, str] = {}
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futures = {ex.submit(update_ticker, t, force): t for t in todo}
                for i, f in enumerate(as_completed(futures), 1):
                    t = futures[f]
                    try:
                        r = f.result()
                    except Exception as e:
                        r = {"esito": f"errore: {e}"}
                    counts[r["esito"]] += 1
                    bad = [f"{k} {v}" for k, v in r.items() if isinstance(v, str) and v.startswith("errore")]
                    if bad or r["esito"] != "ok":
                        errors[t] = "; ".join(bad) or r["esito"]
                    log(f"[{i}/{len(todo)}] {t}: " + ", ".join(f"{k} {v}" for k, v in r.items() if k != "esito"))
            summary |= {"aziende": len(todo), "esiti": dict(counts), "problemi": errors}
            try:
                summary["cambi"] = update_fx(force)
            except data_provider.DataError as e:
                summary["cambi"] = f"errore: {e}"
        db.batch_finish(bid, "completato", summary)
    except Exception as e:
        db.batch_finish(bid, "errore", summary | {"errore": str(e)})
        raise
    return summary


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    ap = argparse.ArgumentParser(prog="python -m vit.batch", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--ticker", nargs="+", help="solo queste aziende (aggiunte anche all'elenco delle seguite)")
    ap.add_argument("--forza", action="store_true", help="riscarica anche i dati non scaduti")
    ap.add_argument("--solo-ricalcolo", action="store_true",
                    help="nessun download: ricalcola i bilanci standard dalle tabelle di appoggio")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    try:
        t0 = time.time()
        s = run([t.strip().upper() for t in args.ticker] if args.ticker else None, args.forza,
                args.solo_ricalcolo, args.workers)
        problems = s.get("problemi") or {}
        _log(f"Completato in {(time.time() - t0) / 60:.1f} minuti. Esiti: {s.get('esiti') or s.get('ricalcolo')}; "
             f"aziende con problemi: {len(problems)}")
        return 0
    except db.DatabaseError as e:
        print(f"Base dati non disponibile: {e}", file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
