"""Bilanci storici dalla SEC (EDGAR, dati XBRL "company facts") per le società USA.

Rispetto a Yahoo Finance offre 15+ anni di bilanci e, per ogni valore, la data in cui è
stato depositato: indispensabile per i backtest (si usa solo ciò che era noto a una data).

Si salvano solo le voci della tassonomia US-GAAP usate dal tool (`TAGS`), dai documenti
annuali e trimestrali. La SEC chiede di identificarsi con nome ed email di contatto
(variabile `SEC_USER_AGENT` nel file .env) e di non superare 10 richieste al secondo.

    python -m vit.sec sp500            # scarica / aggiorna l'S&P 500
    python -m vit.sec KO AAPL --force  # riscarica anche i dati non scaduti
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import os
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta, timezone
from typing import Optional

from . import db
from .sec_fields import SEC_EXTRA, SEC_SECTIONS

TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik:010d}.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
SEC_TTL = timedelta(days=7)
FORMS = {"10-K", "10-K/A", "10-KT", "10-Q", "10-Q/A", "20-F", "20-F/A", "40-F", "40-F/A"}

# Voci US-GAAP salvate (alternative tra loro: ogni azienda ne usa alcune), divise per sezione
TAGS = {t for tags in SEC_SECTIONS.values() for t in tags} | set(SEC_EXTRA)


class SecError(Exception):
    pass


# --- HTTP con limite di richieste --------------------------------------------

_rate_lock = threading.Lock()
_last_request = 0.0
MIN_INTERVAL = 0.125  # 8 richieste al secondo (limite SEC: 10)


def _user_agent() -> str:
    db.database_url()  # carica .env
    ua = os.environ.get("SEC_USER_AGENT", "").strip()
    if "@" not in ua:
        raise SecError("SEC_USER_AGENT non impostata nel file .env (nome ed email di contatto, vedi .env.example)")
    return ua


def _get_json(url: str, retries: int = 3):
    import certifi

    global _last_request
    ctx = ssl.create_default_context(cafile=certifi.where())
    for attempt in range(retries):
        with _rate_lock:
            wait = _last_request + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            _last_request = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": _user_agent(), "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=60, context=ctx) as r:
                data = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    data = gzip.decompress(data)
            return json.loads(data)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code in (429, 503) and attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise SecError(f"SEC: errore HTTP {e.code} su {url}") from e
        except urllib.error.URLError as e:
            if attempt < retries - 1:
                time.sleep(2 * (attempt + 1))
                continue
            raise SecError(f"SEC non raggiungibile: {e.reason}") from e
    raise SecError(f"SEC: richiesta fallita {url}")


_cik_map: Optional[dict[str, int]] = None


def cik_for(ticker: str) -> Optional[int]:
    """CIK (codice SEC) del ticker; i ticker Yahoo usano '-' dove la SEC usa '-' o '.'."""
    global _cik_map
    if _cik_map is None:
        data = _get_json(TICKERS_URL) or {}
        _cik_map = {v["ticker"].upper(): int(v["cik_str"]) for v in data.values()}
    t = ticker.upper()
    return _cik_map.get(t) or _cik_map.get(t.replace("-", "."))


SEARCH_URL = "https://efts.sec.gov/LATEST/search-index?keysTyped={q}"


def cik_by_name(ticker: str, name: str) -> Optional[int]:
    """Ripiego quando il ticker non è nell'elenco SEC dei titoli attivi (per esempio società uscite dalla
    borsa o che hanno smesso di depositare): ricerca per nome su EDGAR, accettata solo se l'anagrafica
    SEC della società riporta proprio quel ticker."""
    import urllib.parse

    t = ticker.upper()
    words = [w for w in re.sub(r"[^A-Za-z0-9 ]", " ", name or "").split()
             if w.lower() not in ("inc", "corp", "corporation", "co", "company", "plc", "ltd", "the", "holdings")]
    if not words:
        return None
    hits = (_get_json(SEARCH_URL.format(q=urllib.parse.quote(" ".join(words[:3])))) or {}).get("hits", {}).get("hits", [])
    for h in hits[:5]:
        try:
            cik = int(h["_id"])
        except (KeyError, ValueError):
            continue
        info = submissions(cik) or {}
        if t in [x.upper() for x in info.get("tickers") or []]:
            return cik
    return None


# --- Download e salvataggio --------------------------------------------------

def parse_facts(data: dict) -> list[dict]:
    """JSON "company facts" -> righe di `fatti_sec` (solo voci in TAGS e documenti in FORMS)."""
    rows, seen = [], set()
    for taxonomy in ("us-gaap", "dei"):
        for tag, body in (data.get("facts", {}).get(taxonomy) or {}).items():
            if tag not in TAGS:
                continue
            for unit, facts in body.get("units", {}).items():
                for f in facts:
                    if f.get("form") not in FORMS or f.get("val") is None or not f.get("end") or not f.get("filed"):
                        continue
                    key = (tag, unit, f.get("start"), f["end"], f.get("accn"))
                    if key in seen:  # lo stesso valore può comparire più volte nello stesso documento
                        continue
                    seen.add(key)
                    rows.append({"tag": tag, "unit": unit, "start_date": f.get("start"), "end_date": f["end"],
                                 "value": float(f["val"]), "form": f.get("form"), "filed": f["filed"],
                                 "accn": f.get("accn"), "fy": f.get("fy"), "fp": f.get("fp")})
    return rows


def company_facts(cik: int) -> Optional[dict]:
    return _get_json(FACTS_URL.format(cik=cik))


def submissions(cik: int) -> Optional[dict]:
    """Anagrafica SEC (nome, codice e descrizione SIC del settore, ...)."""
    return _get_json(SUBMISSIONS_URL.format(cik=cik))


def update(ticker: str, force: bool = False, cik: Optional[int] = None, data: Optional[dict] = None) -> str:
    """Scarica i dati SEC del titolo. Ritorna "ok", "unchanged" o "not_sec" (società non USA).

    `cik` e `data` permettono di passare un codice SEC e dati già verificati (aziende uscite dall'indice)."""
    from . import data_provider

    ticker = ticker.strip().upper()
    row = db.get_company(ticker)
    if row is None:  # serve l'anagrafica (chiave esterna)
        data_provider.refresh_company(ticker)
        row = db.get_company(ticker)
    sec_at = row.get("sec_updated_at")
    if not force and sec_at and datetime.now(timezone.utc) - sec_at < SEC_TTL:
        return "unchanged"
    cik = cik or row.get("cik") or cik_for(ticker) or cik_by_name(ticker, row.get("name"))
    if cik is None:
        return "not_sec"
    data = data or company_facts(cik)
    if data is None:
        return "not_sec"
    db.save_sec_facts(ticker, cik, parse_facts(data))
    return "ok"


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # console Windows: accenti e simboli
    from .universes import UNIVERSES

    ap = argparse.ArgumentParser(prog="python -m vit.sec", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("targets", nargs="+", help="id di universi (%s) o ticker" % ", ".join(UNIVERSES))
    ap.add_argument("--force", action="store_true", help="riscarica anche i dati non scaduti")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)

    tickers: list[str] = []
    for t in args.targets:
        tickers += UNIVERSES[t]["tickers"] if t in UNIVERSES else [t.strip().upper()]
    tickers = list(dict.fromkeys(tickers))
    labels = {"ok": "ok", "unchanged": "già aggiornato", "not_sec": "non presente alla SEC (società non USA?)"}
    errors = 0
    try:
        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futures = {ex.submit(update, t, args.force): t for t in tickers}
            for i, f in enumerate(as_completed(futures), 1):
                t = futures[f]
                try:
                    print(f"[{i}/{len(tickers)}] {t}: {labels[f.result()]}")
                except Exception as e:  # un titolo problematico non blocca gli altri
                    errors += 1
                    print(f"[{i}/{len(tickers)}] {t}: ERRORE – {e}")
        print(f"\nCompletato: {len(tickers) - errors} ok, {errors} errori")
        return 1 if errors == len(tickers) else 0
    except (SecError, db.DatabaseError) as e:
        print(str(e), file=sys.stderr)
        return 2
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
