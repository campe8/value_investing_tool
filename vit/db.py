"""Base dati PostgreSQL con i dati scaricati dal fornitore.

Il backend legge solo da qui: tutte le tabelle sono scritte dai processi batch (`vit/batch.py`).

Tabelle lette dall'applicazione:
- `companies`          anagrafica + quotazione (prezzo, capitalizzazione, azioni, dividendo)
- `conto_economico`    \
- `stato_patrimoniale`  > bilanci standardizzati, stessi campi per tutte le aziende e fonti (`vit/bilanci.py`)
- `cash_flow`          /
- `storico_prezzi`     prezzi giornalieri (OHLC, chiusura rettificata, volume, dividendi, split)
- `fx_rates`           tassi di cambio
- `aziende_seguite`    aziende aggiunte dall'utente all'elenco del batch
- `batch_esecuzioni`   registro dei batch

Aree di appoggio (dati grezzi dei fornitori, usate dai batch per costruire i bilanci standard):
- `fatti_sec`                 voci US-GAAP depositate alla SEC, con data di deposito
- `yahoo_conto_economico`     \
- `yahoo_stato_patrimoniale`   > tutte le voci di Yahoo Finance, una riga per (ticker, anno), nella valuta
- `yahoo_cash_flow`           /  di bilancio, nomi Yahoo in snake_case e segni originali

- `schema_info`        versione dello schema (per le migrazioni)

Connessione: variabile d'ambiente `DATABASE_URL` (anche da file `.env`), es.
    postgresql://vit:password@localhost:5432/vit
"""
from __future__ import annotations

import os
import re
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Optional

from . import statement_fields

SCHEMA_VERSION = 9
MAX_IDENTIFIER = 63  # limite di PostgreSQL per i nomi di colonna


def column_name(key: str) -> str:
    """Chiave Yahoo -> nome di colonna: `NetPPEPurchaseAndSale` -> `net_ppe_purchase_and_sale`."""
    name = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", key).lower()
    name = re.sub(r"[^a-z0-9_]", "_", name).strip("_")
    return name[:MAX_IDENTIFIER].rstrip("_")


# Tabelle di appoggio dei bilanci Yahoo: tabella -> colonne (dal catalogo Yahoo)
STATEMENTS: dict[str, list[str]] = {
    "yahoo_conto_economico": [column_name(k) for k in statement_fields.CONTO_ECONOMICO],
    "yahoo_stato_patrimoniale": [column_name(k) for k in statement_fields.STATO_PATRIMONIALE],
    "yahoo_cash_flow": [column_name(k) for k in statement_fields.CASH_FLOW],
}
for _t, _cols in STATEMENTS.items():
    assert len(_cols) == len(set(_cols)), f"nomi di colonna duplicati in {_t}"

QUOTE_FIELDS = ["name", "sector", "industry", "country", "currency", "financial_currency",
                "price", "market_cap", "shares_outstanding", "dividend_per_share"]
_META_COLUMNS = {"ticker", "year", "updated_at", "period_end"}

BASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS schema_info (
    id      INTEGER PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS companies (
    ticker                  TEXT PRIMARY KEY,
    name                    TEXT,
    sector                  TEXT,
    industry                TEXT,
    country                 TEXT,
    currency                TEXT,
    financial_currency      TEXT,
    price                   DOUBLE PRECISION,
    market_cap              DOUBLE PRECISION,
    shares_outstanding      DOUBLE PRECISION,
    dividend_per_share      DOUBLE PRECISION,
    quote_updated_at        TIMESTAMPTZ,
    fundamentals_updated_at TIMESTAMPTZ
);
CREATE TABLE IF NOT EXISTS fx_rates (
    pair       TEXT PRIMARY KEY,
    rate       DOUBLE PRECISION NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
ALTER TABLE companies ADD COLUMN IF NOT EXISTS prices_updated_at TIMESTAMPTZ;
CREATE TABLE IF NOT EXISTS storico_prezzi (
    ticker    TEXT NOT NULL REFERENCES companies(ticker) ON DELETE CASCADE,
    date      DATE NOT NULL,
    open      DOUBLE PRECISION,
    high      DOUBLE PRECISION,
    low       DOUBLE PRECISION,
    close     DOUBLE PRECISION,   -- rettificato per gli split (come su Yahoo)
    adj_close DOUBLE PRECISION,   -- rettificato per split e dividendi
    volume    BIGINT,
    dividend  DOUBLE PRECISION,   -- dividendo staccato quel giorno (NULL se nessuno)
    split     DOUBLE PRECISION,   -- rapporto di split quel giorno, es. 2 = 2:1 (NULL se nessuno)
    PRIMARY KEY (ticker, date)
);
ALTER TABLE companies ADD COLUMN IF NOT EXISTS cik INTEGER;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS sec_updated_at TIMESTAMPTZ;
ALTER TABLE companies ADD COLUMN IF NOT EXISTS standard_updated_at TIMESTAMPTZ;  -- ultimo ricalcolo dei bilanci standard
-- Dati di bilancio depositati alla SEC (EDGAR, XBRL): un valore per voce, periodo e documento.
-- La data di deposito (`filed`) permette di sapere cosa era noto a una certa data.
CREATE TABLE IF NOT EXISTS fatti_sec (
    ticker     TEXT NOT NULL REFERENCES companies(ticker) ON DELETE CASCADE,
    tag        TEXT NOT NULL,      -- voce della tassonomia (es. us-gaap:Revenues -> Revenues)
    unit       TEXT NOT NULL,      -- USD, shares, USD/shares, ...
    start_date DATE,               -- inizio periodo (NULL per i valori di stato patrimoniale)
    end_date   DATE NOT NULL,      -- fine periodo o data di riferimento
    value      DOUBLE PRECISION NOT NULL,
    form       TEXT,               -- 10-K, 10-Q, 10-K/A, ...
    filed      DATE NOT NULL,      -- data di deposito del documento
    accn       TEXT,               -- numero del documento SEC
    fy         INTEGER,
    fp         TEXT
);
CREATE INDEX IF NOT EXISTS fatti_sec_ticker_tag ON fatti_sec (ticker, tag);
-- Aziende aggiunte dall'utente all'elenco dei batch (oltre a S&P 500 e universi predefiniti)
CREATE TABLE IF NOT EXISTS aziende_seguite (
    ticker   TEXT PRIMARY KEY,
    added_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Registro dei processi batch
CREATE TABLE IF NOT EXISTS batch_esecuzioni (
    id          SERIAL PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at TIMESTAMPTZ,
    status      TEXT NOT NULL,     -- in corso | completato | errore
    summary     JSONB
);
-- Strategie definite dall'utente (scheda "Strategie")
CREATE TABLE IF NOT EXISTS strategie (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    type        TEXT NOT NULL,          -- tipo di strategia (vit/strategies.py)
    params      JSONB NOT NULL,         -- parametri del tipo di strategia
    limits      JSONB NOT NULL,         -- limiti del portafoglio
    t1_years    REAL NOT NULL,          -- anni di bilanci analizzati: [x - T1, x]
    t2_years    REAL NOT NULL,          -- anni di test sui prezzi: [x, x + T2]
    start_date  DATE NOT NULL,          -- periodo del backtest
    end_date    DATE,                   -- NULL = fino a oggi
    cost        REAL NOT NULL DEFAULT 0.001,
    notes       TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
-- Ottimizzazioni dei parametri di una strategia (vit/optimize.py)
CREATE TABLE IF NOT EXISTS ottimizzazioni (
    id           SERIAL PRIMARY KEY,
    strategy_ref INTEGER NOT NULL REFERENCES strategie(id) ON DELETE CASCADE,
    status       TEXT NOT NULL,      -- in attesa / preparazione / in corso / completata / annullata / errore / interrotta
    spec         JSONB NOT NULL,     -- parametri fissi, intervalli, criterio, quota di addestramento, ...
    progress     JSONB,
    result       JSONB,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ
);
-- Ultimo segno di vita di un'ottimizzazione in corso (aggiornato ogni minuto dal server che la esegue)
ALTER TABLE ottimizzazioni ADD COLUMN IF NOT EXISTS heartbeat TIMESTAMPTZ;
-- Parametri da ottimizzare e opzioni della ricerca (NULL = parametri tutti fissi)
ALTER TABLE strategie ADD COLUMN IF NOT EXISTS search JSONB;
-- Aziende presenti solo per i backtest (es. uscite dall'S&P 500): non compaiono nell'interfaccia
ALTER TABLE companies ADD COLUMN IF NOT EXISTS historical_only BOOLEAN NOT NULL DEFAULT false;
-- Composizione storica dell'S&P 500 (fonte: Wikipedia)
CREATE TABLE IF NOT EXISTS sp500_componenti (
    ticker     TEXT PRIMARY KEY,
    name       TEXT,
    date_added DATE
);
CREATE TABLE IF NOT EXISTS sp500_modifiche (
    id             SERIAL PRIMARY KEY,
    date           DATE NOT NULL,
    added          TEXT,
    added_name     TEXT,
    removed        TEXT,
    removed_name   TEXT,
    reason         TEXT
);
-- Esito dell'importazione delle aziende uscite dall'indice
CREATE TABLE IF NOT EXISTS sp500_usciti (
    ticker     TEXT PRIMARY KEY,
    name       TEXT,
    removed_on DATE,
    status     TEXT NOT NULL,   -- ok / no_prezzi / no_sec / nome_diverso / ticker_occupato
    note       TEXT,
    checked_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS backtest_runs (
    id          SERIAL PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    strategy    TEXT NOT NULL,
    params      JSONB NOT NULL,
    universe    TEXT,
    config      JSONB NOT NULL,    -- periodo, T1, T2, costi, riferimento
    metrics     JSONB NOT NULL,    -- rendimento annuo, giudizio, confronto, ...
    quarters    JSONB NOT NULL     -- dettaglio per trimestre (titoli scelti, rendimenti)
);
ALTER TABLE backtest_runs ADD COLUMN IF NOT EXISTS strategy_ref INTEGER REFERENCES strategie(id) ON DELETE CASCADE;
"""

PRICE_COLUMNS = ["date", "open", "high", "low", "close", "adj_close", "volume", "dividend", "split"]
PRICE_INTERVALS = {"1d": None, "1wk": "week", "1mo": "month", "1y": "year"}

STATEMENT_TABLE = """
CREATE TABLE IF NOT EXISTS {table} (
    ticker     TEXT NOT NULL REFERENCES companies(ticker) ON DELETE CASCADE,
    year       INTEGER NOT NULL,
    period_end DATE,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ticker, year)
)
"""

ROOT = Path(__file__).resolve().parent.parent
_pool = None
_pool_lock = threading.Lock()
_ddl_lock = threading.Lock()
_columns: dict[str, set[str]] = {}  # colonne esistenti per tabella di bilancio


class DatabaseError(Exception):
    pass


def database_url() -> str:
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env")
    except ImportError:
        pass
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise DatabaseError("DATABASE_URL non impostata: creare il file .env (vedi .env.example)")
    return url


def _get_pool():
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                from psycopg.rows import dict_row
                from psycopg_pool import ConnectionPool

                pool = ConnectionPool(database_url(), min_size=1, max_size=10, open=False,
                                      kwargs={"row_factory": dict_row, "autocommit": False})
                try:
                    pool.open(wait=True, timeout=10)
                except Exception as e:
                    pool.close()
                    raise DatabaseError(f"Connessione a PostgreSQL non riuscita: {e}") from e
                with pool.connection() as c:
                    _init_schema(c)
                _pool = pool
    return _pool


def _init_schema(c) -> None:
    from .bilanci import SCHEMA as STANDARD_SCHEMA

    c.execute(BASE_SCHEMA)
    row = c.execute("SELECT version FROM schema_info").fetchone()
    version = row["version"] if row else 0
    if version < 2:
        # v0 -> v2: le vecchie tabelle con le sole voci essenziali vengono sostituite da quelle
        # complete; azzerando la data dei bilanci, vengono riscaricati al primo utilizzo.
        old = [t for t in ("conto_economico", "stato_patrimoniale", "cash_flow") if "year" in _existing_columns(c, t)]
        c.execute(f"DROP TABLE IF EXISTS {', '.join(['financials', *old, *STATEMENTS])}")
        c.execute("UPDATE companies SET fundamentals_updated_at = NULL")
    if version < 8:
        # v8: le tabelle con le voci Yahoo diventano aree di appoggio (`yahoo_*`); i nomi
        # conto_economico / stato_patrimoniale / cash_flow passano ai bilanci standardizzati.
        for t in ("conto_economico", "stato_patrimoniale", "cash_flow"):
            if "year" in _existing_columns(c, t):
                c.execute(f"ALTER TABLE {t} RENAME TO yahoo_{t}")
                c.execute(f"ALTER TABLE yahoo_{t} RENAME CONSTRAINT {t}_pkey TO yahoo_{t}_pkey")
    for table, cols in STATEMENTS.items():
        c.execute(STATEMENT_TABLE.format(table=table))
        c.execute(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS period_end DATE")
        _columns[table] = _existing_columns(c, table)
        _add_columns(c, table, cols)
    if version < 9:
        # v9: le tabelle standard contengono il prospetto completo (righe calcolate, costi e uscite negativi,
        # colonne nell'ordine di lettura): si ricreano e si ricalcolano con `python -m vit.batch --solo-ricalcolo`.
        if version >= 8:
            c.execute("DROP TABLE IF EXISTS conto_economico, stato_patrimoniale, cash_flow")
        c.execute("UPDATE companies SET standard_updated_at = NULL")
    c.execute(STANDARD_SCHEMA)
    if version < 9:
        from .sec_standard import catalogue
        _write_catalogue(c, catalogue())
    c.execute(sec_views_sql())
    if version < 7:
        # v7: revisione dei parametri delle strategie. Le ipotesi di valutazione diventano fisse e i
        # minimi di qualità e solidità sono sostituiti dalle quattro aree: si tolgono dalle strategie
        # salvate (valgono i nuovi predefiniti) e dagli intervalli da ottimizzare.
        old = "- 'discount_rate' - 'max_growth' - 'terminal_growth' - 'exit_multiple' - 'min_quality' - 'min_strength'"
        c.execute(f"UPDATE strategie SET params = params {old}")
        c.execute(f"UPDATE strategie SET search = jsonb_set(search, '{{ranges}}', (search->'ranges') {old}) "
                  "WHERE search IS NOT NULL AND search ? 'ranges'")
        c.execute("UPDATE strategie SET search = NULL WHERE search IS NOT NULL AND (search->'ranges') = '{}'::jsonb")
    c.execute("INSERT INTO schema_info (id, version) VALUES (1, %s) "
              "ON CONFLICT (id) DO UPDATE SET version = EXCLUDED.version", (SCHEMA_VERSION,))


SEC_ANNUAL_VIEW = """
-- Ultima versione depositata di ogni valore annuale: voci di durata di un esercizio (350-380 giorni)
-- e valori di stato patrimoniale alla data di fine di un esercizio.
CREATE VIEW sec_annuali AS
SELECT DISTINCT ON (f.ticker, f.tag, f.end_date) f.ticker, f.tag, f.end_date, f.value, f.filed, f.form
FROM fatti_sec f
WHERE f.unit IN ('USD', 'shares', 'USD/shares')
  AND (
    (f.start_date IS NOT NULL AND f.end_date - f.start_date BETWEEN 350 AND 380)
    OR (f.start_date IS NULL AND EXISTS (
        SELECT 1 FROM fatti_sec a
        WHERE a.ticker = f.ticker AND a.end_date = f.end_date AND a.start_date IS NOT NULL
          AND a.end_date - a.start_date BETWEEN 350 AND 380))
  )
ORDER BY f.ticker, f.tag, f.end_date, f.filed DESC
"""


def sec_views_sql() -> str:
    """Viste sec_conto_economico / sec_stato_patrimoniale / sec_cash_flow: un esercizio per riga,
    una colonna per voce. Ricreate a ogni avvio, così seguono l'elenco delle voci in `sec_fields`."""
    from .sec_fields import SEC_SECTIONS

    parts = ["CREATE INDEX IF NOT EXISTS fatti_sec_ticker_end ON fatti_sec (ticker, end_date)",
             f"DROP VIEW IF EXISTS {', '.join(SEC_SECTIONS)}, sec_annuali", SEC_ANNUAL_VIEW]
    for view, tags in SEC_SECTIONS.items():
        cols = ",\n  ".join(f"MAX(value) FILTER (WHERE tag = '{t}') AS {column_name(t)}" for t in tags)
        tag_list = ", ".join(f"'{t}'" for t in tags)
        parts.append(f"""CREATE VIEW {view} AS
SELECT ticker, EXTRACT(YEAR FROM end_date - 7)::INTEGER AS year, end_date, MAX(filed) AS filed,
  {cols}
FROM sec_annuali WHERE tag IN ({tag_list})
GROUP BY ticker, end_date""")
    return ";\n".join(parts)


def get_sec_statements(ticker: str) -> dict[str, dict[int, dict[str, float]]]:
    """Bilanci SEC dalle viste: {vista: {anno: {voce: valore}}} (solo voci valorizzate)."""
    from .sec_fields import SEC_SECTIONS

    out: dict[str, dict[int, dict[str, float]]] = {}
    with _conn() as c:
        for view in SEC_SECTIONS:
            rows = c.execute(f"SELECT * FROM {view} WHERE ticker = %s ORDER BY end_date", (ticker,)).fetchall()
            out[view] = {r["year"]: {k: v for k, v in r.items()
                                     if k not in ("ticker", "year", "end_date", "filed") and v is not None}
                         for r in rows}
    return out


def _existing_columns(c, table: str) -> set[str]:
    rows = c.execute("SELECT column_name FROM information_schema.columns "
                     "WHERE table_schema = current_schema() AND table_name = %s", (table,)).fetchall()
    return {r["column_name"] for r in rows}


def _add_columns(c, table: str, cols) -> None:
    """Aggiunge le colonne mancanti (voci di bilancio nuove)."""
    from psycopg import sql

    missing = [col for col in dict.fromkeys(cols) if col not in _columns[table]]
    if not missing:
        return
    c.execute(sql.SQL("ALTER TABLE {} ").format(sql.Identifier(table)) + sql.SQL(", ").join(
        sql.SQL("ADD COLUMN IF NOT EXISTS {} DOUBLE PRECISION").format(sql.Identifier(col)) for col in missing))
    _columns[table].update(missing)


def close() -> None:
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


def _conn():
    return _get_pool().connection()  # context manager: commit/rollback automatico


# --- Aziende -----------------------------------------------------------------

def get_company(ticker: str) -> Optional[dict]:
    with _conn() as c:
        return c.execute("SELECT * FROM companies WHERE ticker = %s", (ticker,)).fetchone()


def get_yahoo_statements(ticker: str, with_period_end: bool = True) -> dict[str, dict[int, dict]]:
    """Bilanci Yahoo dell'area di appoggio: {tabella: {anno: {voce: valore}}} (solo voci valorizzate;
    con `with_period_end` anche la data di fine esercizio, chiave `period_end`)."""
    from psycopg import sql

    out: dict[str, dict[int, dict]] = {}
    with _conn() as c:
        for table in STATEMENTS:
            rows = c.execute(sql.SQL("SELECT * FROM {} WHERE ticker = %s ORDER BY year").format(
                sql.Identifier(table)), (ticker,)).fetchall()
            out[table] = {r["year"]: {k: v for k, v in r.items() if k not in _META_COLUMNS and v is not None}
                          | ({"period_end": r["period_end"]} if with_period_end and r["period_end"] else {})
                          for r in rows}
    return out


# --- Bilanci standardizzati (vit/bilanci.py) ----------------------------------

def save_standard(ticker: str, versions: list[dict]) -> None:
    """Sostituisce le versioni standardizzate dell'azienda nelle tre tabelle."""
    from psycopg.types.json import Jsonb

    from .bilanci import SECTIONS

    with _conn() as c:
        for table, keys in SECTIONS.items():
            c.execute(f"DELETE FROM {table} WHERE ticker = %s", (ticker,))
            cols = ["ticker", "period_end", "filed", "fiscal_year", "source", "currency", *keys, "fonti"]
            with c.cursor() as cur, cur.copy(f"COPY {table} ({', '.join(cols)}) FROM STDIN") as cp:
                for v in versions:
                    fonti = {k: v["fonti"][k] for k in keys if k in v["fonti"]}
                    cp.write_row([ticker, v["period_end"], v["filed"], v["fiscal_year"], v["source"], v["currency"],
                                  *(v["values"].get(k) for k in keys), Jsonb(fonti)])
        c.execute("UPDATE companies SET standard_updated_at = now() WHERE ticker = %s", (ticker,))


def _write_catalogue(c, rows: list[dict]) -> None:
    c.execute("DELETE FROM voci_bilancio")
    cols = ["sezione", "ordine", "ruolo", "campo", "etichetta", "tipo", "nota", "principale"]
    with c.cursor() as cur, cur.copy(f"COPY voci_bilancio ({', '.join(cols)}) FROM STDIN") as cp:
        for r in rows:
            cp.write_row([r[k] for k in cols])


def save_catalogue(rows: list[dict]) -> None:
    with _conn() as c:
        _write_catalogue(c, rows)


def get_catalogue() -> list[dict]:
    """Righe dei prospetti (`voci_bilancio`) in ordine."""
    with _conn() as c:
        return c.execute("SELECT * FROM voci_bilancio ORDER BY "
                         "array_position(ARRAY['conto_economico','stato_patrimoniale','cash_flow'], sezione), ordine"
                         ).fetchall()


def get_standard_latest(ticker: str) -> dict[str, list[dict]]:
    """Per ogni tabella standard, l'ultima versione di ogni esercizio (il bilancio come è noto oggi), righe
    così come sono nel DB."""
    from .bilanci import SECTIONS

    out = {}
    with _conn() as c:
        for t in SECTIONS:
            out[t] = c.execute(f"SELECT DISTINCT ON (period_end) * FROM {t} WHERE ticker = %s "
                               "ORDER BY period_end, filed DESC", (ticker,)).fetchall()
    return out


def get_standard(ticker: str) -> list[dict]:
    """Versioni standardizzate: una per (fine esercizio, pubblicazione), con i campi delle tre tabelle."""
    from .bilanci import SECTIONS

    tables = list(SECTIONS)
    sel = ", ".join(f"{t[0]}{i}.{k}" for i, t in enumerate(tables) for k in SECTIONS[t])
    joins = " ".join(f"LEFT JOIN {t} {t[0]}{i} USING (ticker, period_end, filed)" for i, t in enumerate(tables[1:], 1))
    fonti = " || ".join(f"COALESCE({t[0]}{i}.fonti, '{{}}'::jsonb)" for i, t in enumerate(tables))
    q = (f"SELECT c0.period_end, c0.filed, c0.source, c0.currency, {fonti} AS fonti, {sel} "
         f"FROM {tables[0]} c0 {joins} WHERE c0.ticker = %s ORDER BY c0.period_end, c0.filed")
    with _conn() as c:
        rows = c.execute(q, (ticker,)).fetchall()
    keys = [k for t in tables for k in SECTIONS[t]]
    return [{"period_end": r["period_end"], "filed": r["filed"], "source": r["source"], "currency": r["currency"],
             "fonti": r["fonti"] or {}, "values": {k: r[k] for k in keys if r[k] is not None}} for r in rows]


def get_standard_exists(ticker: str) -> bool:
    with _conn() as c:
        return c.execute("SELECT 1 FROM conto_economico WHERE ticker = %s LIMIT 1", (ticker,)).fetchone() is not None


def tickers_with_standard() -> list[str]:
    with _conn() as c:
        return [r["ticker"] for r in c.execute("SELECT DISTINCT ticker FROM conto_economico ORDER BY 1").fetchall()]


# --- Aziende seguite e registro dei batch ---------------------------------------

def add_followed(ticker: str) -> None:
    with _conn() as c:
        c.execute("INSERT INTO aziende_seguite (ticker) VALUES (%s) ON CONFLICT DO NOTHING", (ticker,))


def followed() -> list[dict]:
    with _conn() as c:
        return c.execute("SELECT s.ticker, s.added_at, c.name, c.standard_updated_at FROM aziende_seguite s "
                         "LEFT JOIN companies c USING (ticker) ORDER BY s.added_at DESC").fetchall()


def batch_start() -> int:
    with _conn() as c:
        return c.execute("INSERT INTO batch_esecuzioni (status) VALUES ('in corso') RETURNING id").fetchone()["id"]


def batch_finish(bid: int, status: str, summary: dict) -> None:
    from psycopg.types.json import Jsonb

    with _conn() as c:
        c.execute("UPDATE batch_esecuzioni SET status = %s, summary = %s, finished_at = now() WHERE id = %s",
                  (status, Jsonb(summary), bid))


def last_batch() -> Optional[dict]:
    with _conn() as c:
        return c.execute("SELECT * FROM batch_esecuzioni ORDER BY id DESC LIMIT 1").fetchone()


def save_company(ticker: str, quote: dict,
                 statements: Optional[dict[str, dict[int, dict[str, float]]]] = None) -> None:
    """Salva la quotazione e, se passati, i bilanci.

    `statements` = {tabella: {anno: {voce: valore}}}. Ogni anno ricevuto sostituisce
    interamente quello salvato; gli anni non ricevuti restano nel DB.
    """
    from psycopg import sql

    cols = ["ticker", *QUOTE_FIELDS]
    vals = [ticker, *(quote.get(k) for k in QUOTE_FIELDS)]
    ts_cols = ["quote_updated_at"] + (["fundamentals_updated_at"] if statements is not None else [])
    insert_cols = ", ".join(cols + ts_cols)
    placeholders = ", ".join(["%s"] * len(cols) + ["now()"] * len(ts_cols))
    updates = ", ".join(f"{k} = EXCLUDED.{k}" for k in cols[1:] + ts_cols)
    with _conn() as c:
        c.execute(f"INSERT INTO companies ({insert_cols}) VALUES ({placeholders}) "
                  f"ON CONFLICT (ticker) DO UPDATE SET {updates}", vals)
        for table, years in (statements or {}).items():
            if table not in STATEMENTS:
                raise ValueError(f"Tabella di bilancio sconosciuta: {table}")
            years = {y: v for y, v in years.items() if v}
            if not years:
                continue
            new_cols = {col for v in years.values() for col in v} - {"period_end"}
            if new_cols - _columns[table]:
                with _ddl_lock:
                    _add_columns(c, table, sorted(new_cols))
            tid = sql.Identifier(table)
            c.execute(sql.SQL("DELETE FROM {} WHERE ticker = %s AND year = ANY(%s)").format(tid),
                      (ticker, list(years)))
            for year, values in sorted(years.items()):
                names = ["ticker", "year", *values]  # `period_end` (data) va nella sua colonna
                c.execute(sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    tid, sql.SQL(", ").join(map(sql.Identifier, names)),
                    sql.SQL(", ").join(sql.Placeholder() * len(names))), [ticker, year, *values.values()])


def delete_company(ticker: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM companies WHERE ticker = %s", (ticker,))


# --- Storico prezzi ----------------------------------------------------------

def last_price_date(ticker: str) -> Optional[date]:
    with _conn() as c:
        return c.execute("SELECT MAX(date) d FROM storico_prezzi WHERE ticker = %s", (ticker,)).fetchone()["d"]


def get_prices(ticker: str, start: Optional[date] = None, end: Optional[date] = None,
               interval: str = "1d") -> list[dict]:
    """Serie storica in ordine cronologico. `interval`: 1d, 1wk, 1mo, 1y (barre aggregate).

    Nelle barre aggregate `date` è l'ultimo giorno di borsa del periodo.
    """
    if interval not in PRICE_INTERVALS:
        raise ValueError(f"Intervallo non valido: {interval} (ammessi: {', '.join(PRICE_INTERVALS)})")
    where = "ticker = %(t)s AND (%(s)s::date IS NULL OR date >= %(s)s) AND (%(e)s::date IS NULL OR date <= %(e)s)"
    params = {"t": ticker, "s": start, "e": end}
    unit = PRICE_INTERVALS[interval]
    if unit is None:
        q = f"SELECT {', '.join(PRICE_COLUMNS)} FROM storico_prezzi WHERE {where} ORDER BY date"
    else:
        q = f"""
            SELECT MAX(date) AS date,
                   (ARRAY_AGG(open ORDER BY date))[1] AS open,
                   MAX(high) AS high, MIN(low) AS low,
                   (ARRAY_AGG(close ORDER BY date DESC))[1] AS close,
                   (ARRAY_AGG(adj_close ORDER BY date DESC))[1] AS adj_close,
                   SUM(volume)::BIGINT AS volume,
                   SUM(dividend) AS dividend,
                   EXP(SUM(LN(split))) AS split
            FROM storico_prezzi WHERE {where}
            GROUP BY date_trunc('{unit}', date) ORDER BY 1"""
    with _conn() as c:
        return c.execute(q, params).fetchall()


def save_prices(ticker: str, rows: list[dict], full: bool) -> None:
    """Salva lo storico. `full=True` sostituisce tutta la serie del titolo, altrimenti
    sostituisce solo i giorni dal primo di `rows` in poi. Aggiorna `prices_updated_at`."""
    with _conn() as c:
        if full:
            c.execute("DELETE FROM storico_prezzi WHERE ticker = %s", (ticker,))
        elif rows:
            c.execute("DELETE FROM storico_prezzi WHERE ticker = %s AND date >= %s",
                      (ticker, min(r["date"] for r in rows)))
        if rows:
            with c.cursor() as cur, cur.copy(
                    f"COPY storico_prezzi (ticker, {', '.join(PRICE_COLUMNS)}) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row([ticker, *(r.get(k) for k in PRICE_COLUMNS)])
        c.execute("UPDATE companies SET prices_updated_at = now() WHERE ticker = %s", (ticker,))


# --- Bilanci SEC (EDGAR) -----------------------------------------------------

SEC_COLUMNS = ["tag", "unit", "start_date", "end_date", "value", "form", "filed", "accn", "fy", "fp"]


def save_sec_facts(ticker: str, cik: int, rows: list[dict]) -> None:
    """Sostituisce tutti i dati SEC del titolo (EDGAR fornisce ogni volta lo storico completo)."""
    with _conn() as c:
        c.execute("UPDATE companies SET cik = %s, sec_updated_at = now() WHERE ticker = %s", (cik, ticker))
        c.execute("DELETE FROM fatti_sec WHERE ticker = %s", (ticker,))
        if rows:
            with c.cursor() as cur, cur.copy(f"COPY fatti_sec (ticker, {', '.join(SEC_COLUMNS)}) FROM STDIN") as cp:
                for r in rows:
                    cp.write_row([ticker, *(r.get(k) for k in SEC_COLUMNS)])


def get_sec_facts(ticker: str, tags: Optional[list[str]] = None) -> list[dict]:
    q = f"SELECT {', '.join(SEC_COLUMNS)} FROM fatti_sec WHERE ticker = %s"
    params: list = [ticker]
    if tags:
        q += " AND tag = ANY(%s)"
        params.append(tags)
    with _conn() as c:
        return c.execute(q + " ORDER BY tag, end_date, filed", params).fetchall()


# --- Backtest ----------------------------------------------------------------

def save_backtest(strategy: str, params: dict, universe: Optional[str], config: dict, metrics: dict,
                  quarters: list, strategy_ref: Optional[int] = None) -> int:
    from psycopg.types.json import Jsonb

    with _conn() as c:
        return c.execute("INSERT INTO backtest_runs (strategy, params, universe, config, metrics, quarters, "
                         "strategy_ref) VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
                         (strategy, Jsonb(params), universe, Jsonb(config), Jsonb(metrics), Jsonb(quarters),
                          strategy_ref)).fetchone()["id"]


# --- Strategie salvate -------------------------------------------------------

STRATEGY_FIELDS = ["name", "type", "params", "limits", "t1_years", "t2_years", "start_date", "end_date", "cost",
                   "notes", "search"]


def list_strategies() -> list[dict]:
    """Strategie con il riepilogo dell'ultimo backtest."""
    with _conn() as c:
        return c.execute("""
            SELECT s.*, r.id AS last_run_id, r.created_at AS last_run_at,
                   (r.metrics->>'annual_return')::float AS last_annual_return, r.metrics->>'rating' AS last_rating,
                   (r.metrics->>'benchmark_annual_return')::float AS last_benchmark,
                   (r.metrics->'windows'->>'median')::float AS last_window_median
            FROM strategie s
            LEFT JOIN LATERAL (SELECT * FROM backtest_runs b WHERE b.strategy_ref = s.id
                               ORDER BY b.id DESC LIMIT 1) r ON true
            ORDER BY s.updated_at DESC""").fetchall()


def get_strategy(sid: int) -> Optional[dict]:
    with _conn() as c:
        return c.execute("SELECT * FROM strategie WHERE id = %s", (sid,)).fetchone()


def save_strategy(data: dict, sid: Optional[int] = None) -> int:
    """Crea (sid None) o aggiorna una strategia. KeyError se `sid` non esiste."""
    from psycopg.types.json import Jsonb

    vals = [Jsonb(data[k]) if k in ("params", "limits") or (k == "search" and data.get(k)) else data.get(k)
            for k in STRATEGY_FIELDS]
    with _conn() as c:
        if sid is None:
            return c.execute(f"INSERT INTO strategie ({', '.join(STRATEGY_FIELDS)}) VALUES "
                             f"({', '.join(['%s'] * len(STRATEGY_FIELDS))}) RETURNING id", vals).fetchone()["id"]
        sets = ", ".join(f"{k} = %s" for k in STRATEGY_FIELDS)
        row = c.execute(f"UPDATE strategie SET {sets}, updated_at = now() WHERE id = %s RETURNING id",
                        [*vals, sid]).fetchone()
        if row is None:
            raise KeyError(sid)
        return sid


def delete_strategy(sid: int) -> bool:
    with _conn() as c:
        return c.execute("DELETE FROM strategie WHERE id = %s RETURNING id", (sid,)).fetchone() is not None


# --- Ottimizzazioni ----------------------------------------------------------

def create_optimization(strategy_ref: int, spec: dict) -> int:
    from psycopg.types.json import Jsonb

    with _conn() as c:
        return c.execute("INSERT INTO ottimizzazioni (strategy_ref, status, spec) VALUES (%s, 'in attesa', %s) "
                         "RETURNING id", (strategy_ref, Jsonb(spec))).fetchone()["id"]


def update_optimization(oid: int, status: Optional[str] = None, progress: Optional[dict] = None,
                        result: Optional[dict] = None, error: Optional[str] = None, finished: bool = False) -> None:
    from psycopg.types.json import Jsonb

    sets, vals = [], []
    for col, val in (("status", status), ("progress", progress), ("result", result), ("error", error)):
        if val is not None:
            sets.append(f"{col} = %s")
            vals.append(Jsonb(val) if col in ("progress", "result") else val)
    if finished:
        sets.append("finished_at = now()")
    sets.append("heartbeat = now()")  # senza altri campi: solo il segno di vita
    with _conn() as c:
        c.execute(f"UPDATE ottimizzazioni SET {', '.join(sets)} WHERE id = %s", [*vals, oid])


def mark_interrupted_optimizations() -> None:
    """All'avvio del server: le ottimizzazioni rimaste "in corso" senza segni di vita da 5 minuti si sono
    interrotte con il server precedente. Quelle con un segno di vita recente appartengono a un altro server
    ancora attivo sullo stesso database e non vanno toccate."""
    with _conn() as c:
        c.execute("UPDATE ottimizzazioni SET status = 'interrotta', finished_at = now() "
                  "WHERE status IN ('in attesa', 'preparazione', 'in corso', 'backtest finale') "
                  "AND COALESCE(heartbeat, created_at) < now() - interval '5 minutes'")


def get_optimization(oid: int) -> Optional[dict]:
    with _conn() as c:
        return c.execute("SELECT * FROM ottimizzazioni WHERE id = %s", (oid,)).fetchone()


def list_optimizations(strategy_ref: int) -> list[dict]:
    """Ottimizzazioni di una strategia (senza il risultato completo), dalla più recente."""
    with _conn() as c:
        return c.execute("""SELECT id, status, spec, progress, error, created_at, finished_at,
                                   result->'best'->'train'->'window_median' AS best_train_median,
                                   result->'best'->'test'->'window_median' AS best_test_median,
                                   (result->>'robust')::boolean AS robust
                            FROM ottimizzazioni WHERE strategy_ref = %s ORDER BY id DESC""", (strategy_ref,)).fetchall()


def latest_backtest(sid: int) -> Optional[dict]:
    with _conn() as c:
        return c.execute("SELECT * FROM backtest_runs WHERE strategy_ref = %s ORDER BY id DESC LIMIT 1",
                         (sid,)).fetchone()


# --- Cambi -------------------------------------------------------------------

def get_fx(pair: str) -> Optional[tuple[float, datetime]]:
    """(tasso, data di aggiornamento) oppure None."""
    with _conn() as c:
        row = c.execute("SELECT rate, updated_at FROM fx_rates WHERE pair = %s", (pair,)).fetchone()
    return (row["rate"], row["updated_at"]) if row else None


def save_fx(pair: str, rate: float) -> None:
    with _conn() as c:
        c.execute("INSERT INTO fx_rates (pair, rate, updated_at) VALUES (%s, %s, now()) "
                  "ON CONFLICT (pair) DO UPDATE SET rate = EXCLUDED.rate, updated_at = now()", (pair, rate))


# --- Riepilogo ---------------------------------------------------------------

def status() -> dict:
    with _conn() as c:
        co = c.execute("SELECT COUNT(*) n, MIN(quote_updated_at) q_old, MAX(quote_updated_at) q_new, "
                       "MIN(fundamentals_updated_at) f_old, MAX(fundamentals_updated_at) f_new "
                       "FROM companies").fetchone()
        fin = c.execute("SELECT COUNT(*) n, MIN(fiscal_year) y0, MAX(fiscal_year) y1 FROM "
                        "(SELECT DISTINCT ticker, fiscal_year FROM conto_economico) y").fetchone()
        tables = {t: {"rows": c.execute(f"SELECT COUNT(*) n FROM {t}").fetchone()["n"],
                      "columns": len(_columns[t] - _META_COLUMNS)} for t in STATEMENTS}
        fx = c.execute("SELECT COUNT(*) n FROM fx_rates").fetchone()
        px = c.execute("SELECT COUNT(*) n, COUNT(DISTINCT ticker) t, MIN(date) d0, MAX(date) d1 "
                       "FROM storico_prezzi").fetchone()
    iso = lambda d: d.isoformat(timespec="seconds") if d else None
    return {
        "companies": co["n"],
        "financial_years": fin["n"],
        "years_range": [fin["y0"], fin["y1"]] if fin["n"] else None,
        "statements": tables,
        "prices": {"rows": px["n"], "tickers": px["t"],
                   "range": [px["d0"].isoformat(), px["d1"].isoformat()] if px["n"] else None},
        "fx_rates": fx["n"],
        "quotes_updated": [iso(co["q_old"]), iso(co["q_new"])],
        "fundamentals_updated": [iso(co["f_old"]), iso(co["f_new"])],
    }
