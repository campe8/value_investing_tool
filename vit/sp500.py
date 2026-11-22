"""Componenti dell'S&P 500, presi dalla tabella di Wikipedia.

La lista è salvata in `vit/sp500_tickers.py`, così il tool non dipende da Wikipedia
a ogni avvio. Per aggiornarla (l'indice cambia alcune volte l'anno):

    python -m vit.sp500
"""
from __future__ import annotations

import io
import ssl
import sys
import urllib.request
from datetime import date
from pathlib import Path

URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
OUT = Path(__file__).resolve().parent / "sp500_tickers.py"


def fetch() -> list[str]:
    """Scarica la lista attuale dei ticker, in formato Yahoo (BRK.B -> BRK-B)."""
    import certifi
    import pandas as pd

    ctx = ssl.create_default_context(cafile=certifi.where())
    req = urllib.request.Request(URL, headers={"User-Agent": "value-investing-tool"})
    html = urllib.request.urlopen(req, timeout=30, context=ctx).read().decode("utf-8")
    table = pd.read_html(io.StringIO(html), attrs={"id": "constituents"})[0]
    tickers = sorted({str(s).strip().upper().replace(".", "-") for s in table["Symbol"] if str(s).strip()})
    if len(tickers) < 490:  # protezione da modifiche alla pagina
        raise RuntimeError(f"Trovati solo {len(tickers)} ticker: la pagina di Wikipedia è cambiata?")
    return tickers


def write(tickers: list[str]) -> None:
    lines = [f'"""Componenti dell\'S&P 500 – generato da `python -m vit.sp500` il {date.today()}."""', "",
             f'UPDATED = "{date.today()}"', "", "TICKERS = ["]
    for i in range(0, len(tickers), 12):
        lines.append("    " + " ".join(f'"{t}",' for t in tickers[i:i + 12]))
    lines += ["]", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    try:
        from .sp500_tickers import TICKERS as old
    except ImportError:
        old = []
    new = fetch()
    write(new)
    added, removed = sorted(set(new) - set(old)), sorted(set(old) - set(new))
    print(f"S&P 500: {len(new)} titoli salvati in {OUT.name}")
    if old:
        print(f"  entrati: {', '.join(added) or '-'}")
        print(f"  usciti:  {', '.join(removed) or '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
