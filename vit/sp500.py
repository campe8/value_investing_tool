"""Componenti dell'S&P 500: lista attuale e composizione storica (fonte: Wikipedia).

- lista attuale (con data di ingresso nell'indice): pagina "List of S&P 500 companies";
- modifiche storiche (ingressi e uscite): pagina "Historical components of the S&P 500".

La lista attuale è salvata anche in `vit/sp500_tickers.py`, così il tool non dipende da
Wikipedia a ogni avvio. La composizione storica serve ai backtest: a ogni data si usano solo
le aziende che erano nell'indice in quel momento (niente distorsione da sopravvivenza).

    python -m vit.sp500            # aggiorna lista attuale e storico delle modifiche
    python -m vit.sp500 --usciti   # scarica prezzi e bilanci SEC delle aziende uscite dall'indice
"""
from __future__ import annotations

import argparse
import io
import re
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

from . import db

URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
CHANGES_URL = "https://en.wikipedia.org/wiki/Historical_components_of_the_S%26P_500"
OUT = Path(__file__).resolve().parent / "sp500_tickers.py"
FAR_PAST = date(1900, 1, 1)


def _norm_ticker(s) -> Optional[str]:
    s = str(s).strip().upper() if s is not None else ""
    return None if not s or s == "NAN" else s.replace(".", "-")


def _get_html(url: str) -> str:
    import certifi

    ctx = ssl.create_default_context(cafile=certifi.where())
    req = urllib.request.Request(url, headers={"User-Agent": "value-investing-tool"})
    return urllib.request.urlopen(req, timeout=30, context=ctx).read().decode("utf-8")


def fetch_current() -> list[dict]:
    """Componenti attuali: ticker (formato Yahoo, BRK.B -> BRK-B), nome, data di ingresso."""
    import pandas as pd

    table = pd.read_html(io.StringIO(_get_html(URL)), attrs={"id": "constituents"})[0]
    rows = []
    for r in table.to_dict("records"):
        t = _norm_ticker(r.get("Symbol"))
        if not t:
            continue
        added = pd.to_datetime(r.get("Date added"), errors="coerce")
        rows.append({"ticker": t, "name": r.get("Security"), "date_added": None if pd.isna(added) else added.date()})
    if len(rows) < 490:  # protezione da modifiche alla pagina
        raise RuntimeError(f"Trovati solo {len(rows)} ticker: la pagina di Wikipedia è cambiata?")
    return sorted(rows, key=lambda r: r["ticker"])


def fetch_changes() -> list[dict]:
    """Storico delle modifiche (ingressi e uscite), dal più recente."""
    import pandas as pd

    table = pd.read_html(io.StringIO(_get_html(CHANGES_URL)), attrs={"id": "changes"})[0]
    table.columns = ["date", "added", "added_name", "removed", "removed_name", "reason", "refs"][:len(table.columns)]
    out = []
    for r in table.to_dict("records"):
        d = pd.to_datetime(r["date"], errors="coerce", format="mixed")
        if pd.isna(d):
            continue
        clean = lambda v: None if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()
        out.append({"date": d.date(), "added": _norm_ticker(clean(r["added"])), "added_name": clean(r["added_name"]),
                    "removed": _norm_ticker(clean(r["removed"])), "removed_name": clean(r["removed_name"]),
                    "reason": clean(r.get("reason"))})
    if len(out) < 300:
        raise RuntimeError(f"Trovate solo {len(out)} modifiche: la pagina di Wikipedia è cambiata?")
    return out


def write_tickers_file(tickers: list[str]) -> None:
    lines = [f'"""Componenti dell\'S&P 500 – generato da `python -m vit.sp500` il {date.today()}."""', "",
             f'UPDATED = "{date.today()}"', "", "TICKERS = ["]
    for i in range(0, len(tickers), 12):
        lines.append("    " + " ".join(f'"{t}",' for t in tickers[i:i + 12]))
    lines += ["]", ""]
    OUT.write_text("\n".join(lines), encoding="utf-8")


def save(current: list[dict], changes: list[dict]) -> None:
    with db._conn() as c:
        c.execute("DELETE FROM sp500_componenti")
        c.execute("DELETE FROM sp500_modifiche")
        with c.cursor() as cur:
            cur.executemany("INSERT INTO sp500_componenti (ticker, name, date_added) VALUES (%s, %s, %s)",
                            [(r["ticker"], r["name"], r["date_added"]) for r in current])
            cur.executemany("INSERT INTO sp500_modifiche (date, added, added_name, removed, removed_name, reason) "
                            "VALUES (%s, %s, %s, %s, %s, %s)",
                            [(r["date"], r["added"], r["added_name"], r["removed"], r["removed_name"], r["reason"])
                             for r in changes])
    membership.cache_clear()


# --- Composizione a una data -------------------------------------------------

@lru_cache(maxsize=1)
def membership() -> dict[str, list[tuple[date, date]]]:
    """Periodi di appartenenza all'indice: {ticker: [(dal, al escluso)]}.

    Aziende attuali: dalla data di ingresso indicata nella lista attuale (affidabile anche dopo
    cambi di ticker, es. FB -> META). Aziende uscite: dall'ingresso registrato nello storico
    (se manca, da sempre) all'uscita.
    """
    with db._conn() as c:
        current = c.execute("SELECT ticker, date_added FROM sp500_componenti").fetchall()
        changes = c.execute("SELECT date, added, removed FROM sp500_modifiche ORDER BY date").fetchall()
    if not current:
        raise RuntimeError("Composizione storica dell'S&P 500 assente: eseguire `python -m vit.sp500`")
    out: dict[str, list[tuple[date, date]]] = {}
    future = date(9999, 12, 31)
    for r in current:
        out[r["ticker"]] = [(r["date_added"] or FAR_PAST, future)]
    current_set = set(out)
    open_since: dict[str, date] = {}
    for ch in changes:  # dal più vecchio
        if ch["added"] and ch["added"] not in current_set:
            open_since.setdefault(ch["added"], ch["date"])
        if ch["removed"] and ch["removed"] not in current_set:
            start = open_since.pop(ch["removed"], FAR_PAST)
            out.setdefault(ch["removed"], []).append((start, ch["date"]))
    return out


def members_at(d: date) -> set[str]:
    return {t for t, spans in membership().items() if any(a <= d < b for a, b in spans)}


def removed_since(start: date) -> list[dict]:
    """Aziende uscite dall'indice dopo `start` e non più presenti oggi."""
    with db._conn() as c:
        current = {r["ticker"] for r in c.execute("SELECT ticker FROM sp500_componenti").fetchall()}
        rows = c.execute("SELECT date, removed, removed_name FROM sp500_modifiche "
                         "WHERE removed IS NOT NULL AND date >= %s ORDER BY date", (start,)).fetchall()
    latest = {}
    for r in rows:
        if r["removed"] not in current:
            latest[r["removed"]] = {"ticker": r["removed"], "name": r["removed_name"], "removed_on": r["date"]}
    return list(latest.values())


# --- Importazione delle aziende uscite ---------------------------------------

_STOP = {"inc", "corp", "corporation", "co", "company", "companies", "plc", "ltd", "limited", "group", "holdings",
         "holding", "the", "llc", "lp", "sa", "nv", "ag", "new", "de", "class", "a", "b", "trust", "international"}


def _name_tokens(name: str) -> set[str]:
    s = re.sub(r"[^a-z0-9 ]", " ", (name or "").lower().replace("&", " and "))
    return {w for w in s.split() if w not in _STOP and len(w) > 1}


# Cambi di nome verificati (stessa società SEC, nome diverso da quello dello storico Wikipedia)
KNOWN_RENAMES = {
    "AIV": "APARTMENT INVESTMENT AND MANAGEMENT",   # Aimco
    "ATI": "ATI INC",                              # Allegheny Technologies
    "CNX": "CNX RESOURCES",                        # Consol Energy
    "OI": "O-I GLASS",                             # Owens-Illinois
    "VFC": "V. F. CORPORATION",                    # VF Corporation
}


def names_match(a: str, b: str) -> bool:
    """Stessa azienda? Confronto tra nomi (Wikipedia vs SEC) a meno di forme societarie."""
    ta, tb = _name_tokens(a), _name_tokens(b)
    if not ta or not tb:
        return False
    return len(ta & tb) / min(len(ta), len(tb)) >= 0.5


def _record(ticker: str, name: str, removed_on: date, status: str, note: str = "") -> str:
    with db._conn() as c:
        c.execute("INSERT INTO sp500_usciti (ticker, name, removed_on, status, note, checked_at) "
                  "VALUES (%s, %s, %s, %s, %s, now()) ON CONFLICT (ticker) DO UPDATE SET name = EXCLUDED.name, "
                  "removed_on = EXCLUDED.removed_on, status = EXCLUDED.status, note = EXCLUDED.note, "
                  "checked_at = now()", (ticker, name, removed_on, status, note))
    return status


def import_removed(ticker: str, name: str, removed_on: date) -> str:
    """Scarica prezzi e bilanci SEC di un'azienda uscita dall'indice, se i dati sono coerenti:
    - ci devono essere prezzi Yahoo nell'anno prima dell'uscita (altrimenti il ticker è stato
      cancellato o riassegnato a un'altra società);
    - il nome della società SEC associata al ticker deve corrispondere a quello dello storico.
    """
    from . import data_provider, sec

    existing = db.get_company(ticker)
    if existing and not existing["historical_only"]:
        return _record(ticker, name, removed_on, "ticker_occupato", f"ticker già usato da {existing['name']}")
    cik = sec.cik_for(ticker)
    if cik is None:
        return _record(ticker, name, removed_on, "no_sec", "ticker non presente nell'elenco SEC attuale")
    facts = sec.company_facts(cik)
    sec_name = (facts or {}).get("entityName", "")
    renamed = ticker in KNOWN_RENAMES and KNOWN_RENAMES[ticker] in sec_name.upper()
    if not facts or not (names_match(name, sec_name) or renamed):
        return _record(ticker, name, removed_on, "nome_diverso", f"SEC: {sec_name or 'nessun dato'}")
    try:
        prices = data_provider._download_prices(ticker)
    except data_provider.DataError:
        prices = []
    before = [p for p in prices if removed_on - timedelta(days=365) <= p["date"] < removed_on]
    if len(before) < 150:
        return _record(ticker, name, removed_on, "no_prezzi", f"{len(before)} giorni di prezzi nell'anno prima dell'uscita")
    info = sec.submissions(cik) or {}
    with db._conn() as c:
        c.execute("INSERT INTO companies (ticker, name, industry, currency, financial_currency, cik, historical_only) "
                  "VALUES (%s, %s, %s, 'USD', 'USD', %s, true) ON CONFLICT (ticker) DO UPDATE SET name = EXCLUDED.name, "
                  "industry = EXCLUDED.industry, cik = EXCLUDED.cik",
                  (ticker, name, info.get("sicDescription"), cik))
    db.save_prices(ticker, prices, full=True)
    sec.update(ticker, force=True, cik=cik, data=facts)
    return _record(ticker, name, removed_on, "ok", f"SEC: {sec_name}")


# --- Riga di comando ---------------------------------------------------------

def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    ap = argparse.ArgumentParser(prog="python -m vit.sp500", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--usciti", action="store_true", help="scarica i dati delle aziende uscite dall'indice")
    ap.add_argument("--ticker", nargs="*", help="con --usciti: solo questi ticker")
    ap.add_argument("--dal", type=date.fromisoformat, default=date(2010, 1, 1),
                    help="considera le uscite da questa data (predefinito 2010-01-01)")
    args = ap.parse_args(argv)
    try:
        if not args.usciti:
            try:
                from .sp500_tickers import TICKERS as old
            except ImportError:
                old = []
            current, changes = fetch_current(), fetch_changes()
            tickers = [r["ticker"] for r in current]
            write_tickers_file(tickers)
            save(current, changes)
            added, removed = sorted(set(tickers) - set(old)), sorted(set(old) - set(tickers))
            print(f"S&P 500: {len(tickers)} titoli attuali, {len(changes)} modifiche storiche "
                  f"(dal {changes[-1]['date']})")
            if old:
                print(f"  entrati: {', '.join(added) or '-'}\n  usciti:  {', '.join(removed) or '-'}")
            for y in (2012, 2016, 2020, 2024):
                print(f"  componenti al 1/1/{y}: {len(members_at(date(y, 1, 1)))}")
            return 0

        todo = removed_since(args.dal)
        if args.ticker:
            wanted = {t.upper() for t in args.ticker}
            todo = [r for r in todo if r["ticker"] in wanted]
        print(f"Aziende uscite dal {args.dal}: {len(todo)}")
        counts: dict[str, int] = {}
        with ThreadPoolExecutor(max_workers=4) as ex:
            futures = {ex.submit(import_removed, r["ticker"], r["name"], r["removed_on"]): r for r in todo}
            for i, f in enumerate(as_completed(futures), 1):
                r = futures[f]
                try:
                    status = f.result()
                except Exception as e:  # un titolo problematico non blocca gli altri
                    status = _record(r["ticker"], r["name"], r["removed_on"], "errore", str(e)[:200])
                counts[status] = counts.get(status, 0) + 1
                print(f"[{i}/{len(todo)}] {r['ticker']} ({r['name']}, uscita {r['removed_on']}): {status}")
        print("\nEsito:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
        return 0
    except (db.DatabaseError, RuntimeError) as e:
        print(str(e), file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
