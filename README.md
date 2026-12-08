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
- **Bilancio**: le tre sezioni (conto economico, stato patrimoniale, cash flow): storico completo dalla SEC
  per le società USA, oppure tutte le voci di Yahoo Finance degli ultimi anni; valori in milioni.
- **Storico prezzi**: grafico e tabella dei prezzi dal primo giorno di quotazione, per periodo
  (1 mese – tutto) e con barre giornaliere, settimanali, mensili o annuali.
- **Strategie**: si definiscono strategie di scelta dei titoli (tipo, parametri, limiti del portafoglio,
  periodi T1 dei bilanci e T2 di test) e se ne esegue il backtest sul passato, con giudizio sul
  rendimento annuo, confronto con l'S&P 500, finestre di test e titoli trimestre per trimestre.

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
Indirizzi diretti: `#analisi/KO`, `#bilancio/KO`, `#prezzi/KO`.

I ticker sono quelli di Yahoo Finance: `KO`, `AAPL`, `ENI.MI` (Milano), `NESN.SW` (Zurigo),
`ULVR.L` (Londra), `MC.PA` (Parigi), `SAP.DE` (Francoforte).

## Base dati

I dati scaricati da Yahoo Finance sono salvati in PostgreSQL (`vit/db.py`), così il tool
non deve interrogare il fornitore a ogni analisi:

| Dato | Si riscarica dopo |
|---|---|
| Prezzo, capitalizzazione, dividendo | 1 giorno |
| Bilanci annuali | 30 giorni |
| Storico prezzi (solo i giorni nuovi) | 1 giorno |
| Tassi di cambio | 6 ore |

- I bilanci sono divisi in tre tabelle (`conto_economico`, `stato_patrimoniale`, `cash_flow`) e
  contengono **tutte le voci di Yahoo Finance** (103 + 149 + 123, elenco in `vit/statement_fields.py`),
  con i nomi Yahoo in snake_case (`TotalRevenue` → `total_revenue`) e i segni originali
  (le uscite di cassa sono negative). Se Yahoo introduce voci nuove, le colonne vengono aggiunte da sole.
- I bilanci restano nella valuta originale e vengono convertiti alla lettura con il cambio aggiornato.
- Gli anni già salvati non vengono cancellati: nel tempo lo storico supera i 4–5 anni forniti da Yahoo.
- Se Yahoo non risponde si usano gli ultimi dati salvati.
- **Storico prezzi** (`storico_prezzi`): tutta la storia giornaliera disponibile su Yahoo (es. KO dal 1962)
  con apertura, massimo, minimo, chiusura (rettificata per gli split), chiusura rettificata anche per i
  dividendi, volume, dividendi staccati e split. Si scaricano solo i giorni nuovi; se Yahoo ricalcola la
  serie (nuovo dividendo o split) lo storico del titolo viene riscaricato per intero.
  API: `GET /api/prices/{ticker}?start=2020-01-01&interval=1d|1wk|1mo|1y`.
- L'opzione "aggiorna" dell'interfaccia (`refresh=true`) forza il riscaricamento completo.

```powershell
.venv\Scripts\python -m vit.sync --status             # riepilogo
.venv\Scripts\python -m vit.sync ftse_mib KO AAPL     # universi e/o ticker
.venv\Scripts\python -m vit.sync --all --force        # riscarica tutto
.venv\Scripts\python -m vit.sync sp500 --prices-only   # solo storico prezzi (oppure --no-prices)
```

Lo stesso riepilogo è disponibile su `GET /api/db/status`.

## Backtest delle strategie

Le strategie (`vit/strategies.py`) sono regole di scelta dei titoli con parametri. Il backtest
(`vit/backtest.py`) le prova sul passato senza "sbirciare il futuro":

1. a ogni data x la strategia valuta le aziende con i bilanci degli anni [x − T1, x] **già depositati**
   alla SEC a quella data e con il prezzo di x (`vit/history.py`);
2. il portafoglio viene ribilanciato **ogni trimestre** e tenuto per T2 anni, dividendi inclusi;
3. si ripete per ogni trimestre come data di partenza e si confronta con l'S&P 500 (SPY) e con
   l'universo a pesi uguali.

Giudizio sul rendimento annuo: < 10% scarso, 10–15% buono, 15–20% ottimo, > 20% eccellente.

I bilanci storici (15+ anni, con data di deposito) vengono dalla SEC (EDGAR), solo per le società
USA. La SEC chiede di identificarsi: impostare `SEC_USER_AGENT` (nome ed email) nel file `.env`.

```powershell
.venv\Scripts\python -m vit.sp500                                      # composizione storica dell'S&P 500
.venv\Scripts\python -m vit.sp500 --usciti                             # dati delle aziende uscite dall'indice
.venv\Scripts\python -m vit.sec sp500                                  # scarica i bilanci SEC
.venv\Scripts\python -m vit.backtest --start 2012-01-01 --t1 5 --t2 3   # backtest
.venv\Scripts\python -m vit.backtest --param target_return=0.12 --param max_positions=15
```

**Distorsione da sopravvivenza.** L'universo predefinito (`sp500_storico`) usa a ogni trimestre solo
le aziende che erano nell'S&P 500 in quel momento, ricostruite dallo storico delle modifiche di
Wikipedia, comprese quelle poi uscite. Delle aziende uscite dal 2010 ne sono disponibili circa un terzo
(le altre, soprattutto acquisite o fallite, non hanno più prezzi su Yahoo): ogni backtest riporta la
copertura media. Testare sulla lista di oggi (`--universe sp500`) gonfiava i risultati di circa
4,5 punti l'anno. Il riferimento corretto è lo SPY, che è l'indice reale.

**Ottimizzazione dei parametri.** Quando si imposta una strategia, ogni parametro può essere **fisso** oppure
**da ottimizzare** (intervallo e passo); si scelgono anche il criterio (predefinito: rendimento annuo mediano
delle finestre T2) e la quota del periodo usata per l'addestramento (predefinita 70%). Con "Ottimizza ed
esegui backtest" il motore (`vit/optimize.py`) prova tutte le combinazioni se sono poche, altrimenti un
campione casuale affinato intorno alle migliori; ognuna è un backtest completo. Le combinazioni si ordinano
per criterio sul solo periodo di **addestramento**; poi si scorre la classifica e si sceglie la prima che
supera il **test di conformità** sul periodo di **verifica** (anni mai usati per scegliere):

- (a) la mediana delle finestre T2 in verifica non è più bassa di quella in addestramento di oltre N punti
  (predefinito 3);
- (b) almeno una quota minima delle finestre di verifica (predefinita 70%) ha rendimento annuo almeno
  "buono" (≥ 10%).

Se la verifica è più corta di T2 si usa il rendimento annuo del periodo. La combinazione scelta viene salvata
nella strategia e si esegue il backtest completo; la pagina la confronta con i parametri predefiniti del tool
e con l'S&P 500. Se nessuna combinazione supera il test, i parametri della strategia **non** cambiano e la
pagina lo segnala. I processi in parallelo sono limitati dalla memoria libera (circa 260 MB ciascuno).

**Velocità.** Fotografie delle aziende e rendimenti trimestrali sono salvati in `.cache/backtest/`
(si rigenerano quando cambiano i dati); `backtest.run_many` prova più combinazioni di parametri in
parallelo (circa 30 al minuto su 8 core).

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
| `vit/portfolio.py` | Ordinamento dei titoli per rendimento atteso × qualità |
| `vit/universes.py` | Liste di titoli predefinite |
| `vit/sec.py` | Bilanci storici dalla SEC (EDGAR) con data di deposito |
| `vit/history.py` | Azienda come appariva a una data passata (point-in-time) |
| `vit/strategies.py` | Strategie di scelta dei titoli, parametrizzate |
| `vit/backtest.py` | Backtest con ribilanciamento trimestrale e finestre di test |
| `vit/optimize.py` | Ottimizzazione dei parametri (addestramento / verifica) |
| `vit/sp500.py` | Lista attuale e composizione storica dell'S&P 500 (Wikipedia), aziende uscite dall'indice |
| `vit/main.py` | API REST (FastAPI) e servizio dell'interfaccia |
| `frontend/` | Interfaccia web (HTML/CSS/JS, nessuna build) |

Le API (`/api/analyze/{ticker}`, `/api/screen`, `/api/strategies`, ...) sono pensate per essere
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
