# Value Investing Tool

Assistente per scegliere azioni da tenere nel medio-lungo periodo secondo i principi di
**Benjamin Graham**, **Warren Buffett** e **Charlie Munger**.

## Cosa fa

- **Analizza titolo**: checklist di oltre 20 criteri (qualità del business, solidità
  finanziaria, prezzo), valore intrinseco (DCF sugli *owner earnings*), margine di sicurezza,
  **rendimento annuo atteso**, prezzo massimo d'acquisto e un giudizio:
  `COMPRA` / `OSSERVA` / `VALUE SPECULATIVO` / `EVITA`.
- **Screener**: analizza in blocco un universo di titoli (S&P 500 completo, USA qualità, FTSE MIB, Europa
  o una lista personalizzata).
- **Portafoglio**: dato il capitale, sceglie i titoli migliori e indica quante azioni comprare,
  con tetti per singolo titolo e per settore. Quando le opportunità sono poche, la parte restante resta in liquidità.
- **Parametri** modificabili: rendimento obiettivo (es. 20%), margine di sicurezza, tasso di sconto, ecc.

## Avvio

Serve PostgreSQL (testato con la versione 17). Una tantum, creare utente e database:

```powershell
& "C:\Program Files\PostgreSQLin\psql.exe" -U postgres -c "CREATE ROLE vit LOGIN PASSWORD 'scegli_una_password'" -c "CREATE DATABASE vit OWNER vit"
```

Poi copiare `.env.example` in `.env` e inserire la password. Le tabelle vengono create
automaticamente al primo avvio.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m vit.sync --all      # facoltativo: popola il DB in anticipo
.venv\Scripts\python -m uvicorn vit.main:app --reload
```

Aprire <http://127.0.0.1:8000>.

I ticker sono quelli di Yahoo Finance: `KO`, `AAPL`, `ENI.MI` (Milano), `NESN.SW` (Zurigo),
`ULVR.L` (Londra), `MC.PA` (Parigi), `SAP.DE` (Francoforte).

## Base dati

I dati scaricati da Yahoo Finance sono salvati in PostgreSQL (`vit/db.py`), così il tool
non deve interrogare il fornitore a ogni analisi:

| Dato | Si riscarica dopo |
|---|---|
| Prezzo, capitalizzazione, dividendo | 1 giorno |
| Bilanci annuali | 30 giorni |
| Tassi di cambio | 6 ore |

- I bilanci sono divisi in tre tabelle (`conto_economico`, `stato_patrimoniale`, `cash_flow`) e
  contengono **tutte le voci di Yahoo Finance** (103 + 149 + 123, elenco in `vit/statement_fields.py`),
  con i nomi Yahoo in snake_case (`TotalRevenue` → `total_revenue`) e i segni originali
  (le uscite di cassa sono negative). Se Yahoo introduce voci nuove, le colonne vengono aggiunte da sole.
- I bilanci restano nella valuta originale e vengono convertiti alla lettura con il cambio aggiornato.
- Gli anni già salvati non vengono cancellati: nel tempo lo storico supera i 4–5 anni forniti da Yahoo.
- Se Yahoo non risponde si usano gli ultimi dati salvati.
- L'opzione "aggiorna" dell'interfaccia (`refresh=true`) forza il riscaricamento completo.

```powershell
.venv\Scripts\python -m vit.sync --status             # riepilogo
.venv\Scripts\python -m vit.sync ftse_mib KO AAPL     # universi e/o ticker
.venv\Scripts\python -m vit.sync --all --force        # riscarica tutto
```

Lo stesso riepilogo è disponibile su `GET /api/db/status`.

## Test

```powershell
.venv\Scripts\python -m pytest
```

I test di integrazione su PostgreSQL partono solo se è impostata `TEST_DATABASE_URL`
(un database dedicato, che viene svuotato).

## Struttura

| File | Ruolo |
|---|---|
| `vit/data_provider.py` | Scarica e normalizza i bilanci (yfinance), decide cosa riscaricare, conversioni di valuta |
| `vit/db.py` | Base dati PostgreSQL: schema, lettura e salvataggio |
| `vit/statement_fields.py` | Catalogo delle voci di bilancio di Yahoo Finance |
| `vit/sync.py` | Comando per popolare/aggiornare il DB |
| `vit/analysis.py` | Metriche, checklist Graham/Buffett/Munger, DCF, rendimento atteso, punteggi, giudizio |
| `vit/portfolio.py` | Selezione e pesatura del portafoglio |
| `vit/universes.py` | Liste di titoli predefinite |
| `vit/sp500.py` | Aggiorna la lista dell'S&P 500 da Wikipedia (`python -m vit.sp500`), salvata in `vit/sp500_tickers.py` |
| `vit/main.py` | API REST (FastAPI) e servizio dell'interfaccia |
| `frontend/` | Interfaccia web (HTML/CSS/JS, nessuna build) |

Le API (`/api/analyze/{ticker}`, `/api/screen`, `/api/portfolio`) sono pensate per essere
riutilizzate dalla futura app mobile.

## Limiti noti

- Yahoo Finance gratuito fornisce circa 4–5 anni di bilanci; Graham e Buffett ne guardavano 10+.
  Il fornitore di dati è isolato in `data_provider.py` per poter passare a una fonte più completa.
- Il modello non può valutare management, vantaggio competitivo e cerchio di competenza:
  per questo ogni analisi include le domande qualitative da porsi.
- Un rendimento del 20% annuo è un risultato eccezionale, raggiunto da pochissimi investitori:
  il tool aiuta a cercarlo con disciplina, ma non lo garantisce.

## Possibili sviluppi

- Fonte dati con 10+ anni di storico (es. Financial Modeling Prep, EOD Historical Data)
- Universi più ampi (STOXX 600, Russell 1000)
- Monitoraggio del portafoglio reale e avvisi quando un titolo in lista d'attesa scende sotto il prezzo d'acquisto
- App mobile (es. React Native / Flutter) basata sulle stesse API

> Strumento didattico e di supporto alle decisioni. Non costituisce consulenza finanziaria.
