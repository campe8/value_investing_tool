"""Popola / aggiorna la base dati dal fornitore.

Esempi:
    python -m vit.sync --status              # riepilogo del DB
    python -m vit.sync usa_quality ftse_mib  # universi predefiniti
    python -m vit.sync KO AAPL ENI.MI        # singoli ticker
    python -m vit.sync --all --force         # tutto, riscaricando anche i dati non scaduti
    python -m vit.sync sp500 --prices-only   # solo lo storico prezzi
    python -m vit.sync ftse_mib --no-prices  # solo quotazioni e bilanci

Di default vengono aggiornati quotazione, bilanci e storico prezzi.
"""
from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import data_provider, db
from .universes import UNIVERSES


PRICE_LABELS = {"full": "storico completo", "incremental": "giorni nuovi", "unchanged": "già aggiornati"}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    ap = argparse.ArgumentParser(prog="python -m vit.sync", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="*", help="id di universi (%s) o ticker" % ", ".join(UNIVERSES))
    ap.add_argument("--all", action="store_true", help="tutti gli universi predefiniti")
    ap.add_argument("--force", action="store_true", help="riscarica anche i dati non ancora scaduti")
    prices = ap.add_mutually_exclusive_group()
    prices.add_argument("--no-prices", action="store_true", help="non aggiornare lo storico prezzi")
    prices.add_argument("--prices-only", action="store_true", help="aggiorna solo lo storico prezzi")
    ap.add_argument("--status", action="store_true", help="mostra il riepilogo del DB ed esci")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args(argv)

    try:
        if args.status:
            print(json.dumps(db.status(), indent=2, ensure_ascii=False))
            return 0

        tickers: list[str] = []
        for t in (list(UNIVERSES) if args.all else []) + args.targets:
            tickers += UNIVERSES[t]["tickers"] if t in UNIVERSES else [t.strip().upper()]
        tickers = list(dict.fromkeys(t for t in tickers if t))
        if not tickers:
            ap.error("specificare universi, ticker oppure --all")

        def work(t: str) -> str:
            if not args.prices_only:
                data_provider.get_company(t, use_cache=not args.force)
            if args.no_prices:
                return "ok"
            return f"ok (prezzi: {PRICE_LABELS[data_provider.update_prices(t, force=args.force)]})"

        errors = 0
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futures = {ex.submit(work, t): t for t in tickers}
            for i, f in enumerate(as_completed(futures), 1):
                t = futures[f]
                try:
                    print(f"[{i}/{len(tickers)}] {t}: {f.result()}")
                except data_provider.DataError as e:
                    errors += 1
                    print(f"[{i}/{len(tickers)}] {t}: ERRORE – {e}")
        print(f"\nCompletato: {len(tickers) - errors} ok, {errors} errori")
        return 1 if errors == len(tickers) else 0
    except db.DatabaseError as e:
        print(f"Base dati non disponibile: {e}", file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
