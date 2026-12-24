# Value Investing Tool — Documento tecnico e funzionale

Copia locale del Claude Doc https://claude.ai/artifact/SbFxV8WJhgDkfUDTz2x6uH · aggiornata al 24/12/2026

## Scopo e panoramica

Il tool sceglie titoli dell'S&P 500 con criteri di Graham, Buffett e Munger e verifica le strategie con un backtest trimestrale sui bilanci SEC dal 2009. Questo documento descrive come funziona oggi, con i riferimenti al codice, ed è la base per la revisione delle strategie iniziata con il commit `57e27b1` ("AAA !!! Inizio revisione strategie").

**Come si aggiorna.** A ogni modifica di una strategia, di un parametro o del backtest si aggiornano la sezione interessata e il registro delle modifiche in fondo. I riferimenti al codice sono nella forma `file:riga` e vanno ricontrollati quando il file cambia.

Il tool ha cinque schede:

| Scheda | Cosa fa |
| --- | --- |
| Analizza titolo | Giudizio su un'azienda oggi: punteggi delle quattro aree di qualità, valutazione e verdetto (COMPRA, OSSERVA, VALUE SPECULATIVO, EVITA) |
| Bilancio | Conto economico, stato patrimoniale e cash flow, storico completo SEC, valori in milioni |
| Storico prezzi | Prezzi giornalieri da Yahoo Finance |
| Strategie | Creazione delle strategie, ottimizzazione dei parametri, backtest con grafico, Gantt dei titoli, registro trimestrale e selezione al trimestre |
| Focus | I 6 parametri della strategia per una o più aziende (fino a 4) a una data: confronto con l'indice, distribuzioni ed evoluzione nel tempo |

## Architettura

I dati delle fonti esterne vengono salvati in PostgreSQL; il motore legge solo dalla base dati, e l'interfaccia parla con il motore attraverso l'API FastAPI.

Dai dati SEC e Yahoo alla pagina, passando per PostgreSQL:

- **Fonti:** SEC EDGAR (bilanci depositati dal 2009) · Yahoo Finance (prezzi giornalieri, bilanci recenti) · Wikipedia (composizione storica S&P 500)
- **Importazione:** `vit/sec.py` (import EDGAR in fatti_sec) · `vit/data_provider.py` (prezzi incrementali e bilanci) · `vit/sp500.py` (membri dell'indice a ogni data)
- **Base dati:** PostgreSQL (`vit/db.py`): fatti_sec e viste sec_\*, storico_prezzi, companies, bilanci Yahoo, sp500_componenti / modifiche / usciti, strategie, ottimizzazioni, backtest_runs
- **Motore della strategia e del backtest:** `history.py` (fotografia a x) · `analysis.py` (punteggi, COMPRA) · `strategies.py` (scelta e pesi) · `backtest.py` (simulazione) · `optimize.py` (ricerca parametri) · `selection.py` (selezione al trimestre) · `focus.py` (pagina Focus)
- **API:** `vit/main.py`, FastAPI: endpoint /api/..., ottimizzazione in background
- **Interfaccia:** `frontend/`: Analizza, Bilancio, Storico prezzi, Strategie, Focus

Il backtest prepara una volta i dati di un periodo e di un T1 (fotografie e rendimenti trimestrali, in `.cache/backtest/`); l'ottimizzazione riusa lo stesso pacchetto per tutte le combinazioni. Il server si avvia con `.venv\Scripts\python -m uvicorn vit.main:app` e risponde su http://127.0.0.1:8000.

## Strategia "Giudizio del tool"

Oggi esiste una sola strategia: a ogni trimestre compra le aziende con giudizio **COMPRA**, ordinate per rendimento atteso × qualità. È definita in `vit/strategies.py:190-212`; il calcolo del giudizio è in `vit/analysis.py`.

A ogni data di ribilanciamento x, per ogni azienda membro dell'indice a quella data:

1. **Fotografia dell'azienda.** Bilanci SEC già depositati alla data x, relativi agli ultimi T1 anni, e prezzo alla data x (`vit/history.py`, `TickerHistory.snapshot`).
2. **Base dei flussi.** Media degli ultimi 3 anni degli owner earnings (free cash flow meno compensi in azioni), divisa per il numero di azioni; per banche e assicurazioni l'utile netto.
3. **Crescita stimata.** Mediana della crescita storica di ricavi, utile per azione e owner earnings, limitata dalla crescita sostenibile (ROE × quota di utili reinvestita) e poi dalla crescita massima (fissa al 15%).
4. **Flussi a 10 anni.** Per 5 anni crescono al tasso stimato, poi scendono in modo lineare fino alla crescita perpetua (fissa al 3%).
5. **Valutazione.**
   - Valore intrinseco: flussi e valore finale scontati al tasso di sconto (DCF, fisso al 10%); da qui il margine di sicurezza = (valore − prezzo) / valore.
   - Rendimento atteso: rendimento annuo comprando al prezzo di x, incassando i flussi e rivendendo dopo 10 anni al multiplo di uscita (fisso a 15).
6. **Punteggi da 0 a 100 per area.** Ogni indicatore riceve un punteggio continuo tra 0 e 1, lineare tra due estremi fissi (`linear_score`, `vit/analysis.py:212`). Il punteggio di un'area è la media pesata × 100 degli indicatori calcolabili (`area_scores`, `vit/analysis.py:406`). Gli indicatori sono in `vit/analysis.py:256-373`.

   | Area | Indicatori (peso, estremi 0 → 1) |
   | --- | --- |
   | Qualità del business | ROE medio (1,5; 8% → 30%), ROE minimo (0,5; 0 → 20%), ROIC (2; 6% → 25%), margine lordo (1; 20% → 60%), capex / cassa operativa (1; 70% → 15%), compensi in azioni (0,5; 30% → 5%). Con patrimonio negativo il peso del ROE passa al ROIC; per le finanziarie ROA (2; 0,5% → 1,5%) |
   | Crescita e stabilità degli utili | Anni con utile positivo (2), anni con free cash flow positivo (1,5), stabilità dei margini (1; deviazione 10 → 1 punti), crescita ricavi (1; 0 → 12%), crescita utile per azione (1,5; 0 → 15%), variazione azioni (1; +3% → −3%), storia dei dividendi (0,5) |
   | Livello di indebitamento | Anni per ripagare il debito (2; 8 → 1), copertura degli interessi (1,5; 3x → 15x), debito / patrimonio (1; 2,0 → 0,3); per le finanziarie patrimonio su attivo (6% → 12%) |
   | Solidità patrimoniale | Current ratio (0,8 → 2,0), capitale circolante / attivo (−5% → 20%), patrimonio / attivo (10% → 50%), avviamento e intangibili / attivo (60% → 10%) |

   La qualità complessiva è la media delle quattro aree; il punteggio totale è 0,65 × qualità + 0,35 × valutazione. Margine di sicurezza e rendimento atteso restano controlli sì / no.
7. **Giudizio COMPRA** (`vit/analysis.py:495-510`): tutte e quattro le aree ≥ al proprio minimo, margine di sicurezza ≥ minimo e rendimento atteso ≥ minimo, tutte insieme. Se le aree reggono ma il prezzo no: OSSERVA. Prezzo buono con indebitamento e solidità patrimoniale sopra il minimo ma business o utili sotto: VALUE SPECULATIVO. Il motivo elenca le aree sotto il minimo.
8. **Classifica.** I titoli COMPRA si ordinano per rendimento atteso × qualità / 100 (`vit/portfolio.py:13-16`, `rank_key`) e passano alla costruzione del portafoglio.

Un'azienda con dati anomali a una data viene ignorata a quella data.

## Parametri della strategia

I 6 parametri sono le soglie del giudizio COMPRA: quattro minimi di qualità, uno per area, e due soglie di prezzo. Sono dichiarati in `vit/strategies.py:196-209` (con gli intervalli proposti per l'ottimizzazione) e i valori predefiniti in `vit/analysis.py:23-34` (`Settings`). Sono gli stessi parametri mostrati nella pagina Focus.

| Parametro | Nome nel codice | Predefinito | Intervallo proposto | Se lo alzi |
| --- | --- | --- | --- | --- |
| Qualità del business minima | `min_business` | 60 | 30 – 80, passo 10 | Solo aziende più redditizie: meno titoli |
| Crescita e stabilità degli utili minima | `min_earnings` | 60 | 30 – 80, passo 10 | Solo utili più regolari e in crescita: meno titoli |
| Livello di indebitamento minimo | `min_debt` | 50 | 30 – 80, passo 10 | Solo aziende meno indebitate: meno titoli |
| Solidità patrimoniale minima | `min_balance` | 50 | 30 – 80, passo 10 | Solo bilanci più solidi: meno titoli |
| Margine di sicurezza minimo | `min_margin_of_safety` | 25% | 0% – 40%, passo 10 | Più sconto sul valore intrinseco: meno titoli |
| Rendimento atteso minimo | `target_return` | 15% | 8% – 20%, passo 2 | Servono prezzi più bassi: meno titoli |

Le ipotesi della valutazione sono fisse nel codice: tasso di sconto 10%, crescita massima 15%, crescita perpetua 3%, multiplo di uscita 15. I vecchi parametri (`discount_rate`, `max_growth`, `terminal_growth`, `exit_multiple`, `min_quality`, `min_strength`) vengono tolti dalle strategie salvate (`OBSOLETE_PARAMS`, `vit/strategies.py:120`; migrazione allo schema 7 in `vit/db.py`). Oltre ai 6 parametri contano i periodi T1 e T2 (sezione Backtest) e i limiti del portafoglio (sezione Portafoglio).

## Portafoglio

Dai titoli in classifica si prendono i primi fino al numero massimo, con pesi uguali o proporzionali al punteggio e mai oltre il peso massimo; la parte non investita resta in liquidità a rendimento zero. Il codice è in `vit/strategies.py` (`Limits`, `Strategy.select`, `equal_weights`, `score_weights`, `let_run`).

| Impostazione | Predefinito | Nel modulo | Effetto |
| --- | --- | --- | --- |
| Numero massimo di titoli | 10 | sì | Si prendono i primi N della classifica |
| Peso massimo per titolo | 20% | sì | Con meno di 5 titoli una parte resta in liquidità |
| Pesi dei titoli | uguali | sì | Proporzionali: peso in base a rendimento atteso × qualità, l'eccesso dei titoli al tetto va agli altri |
| Ribilanciamento | completo | sì | Lascia correre: i titoli ancora scelti mantengono il peso raggiunto, si vendono solo quelli usciti, i nuovi entrano con la liquidità |
| Titoli massimi per settore | nessun limite | no | Fissato al predefinito |
| Capitalizzazione minima | nessuna | no | Fissato al predefinito |
| Settori esclusi | nessuno | no | Fissato al predefinito |
| Costo per operazione | 0,1% | no | Applicato al controvalore scambiato a ogni ribilanciamento |

Delle classi di azioni della stessa società (GOOG e GOOGL, FOX e FOXA) se ne tiene una sola. Un titolo si vende solo quando, a un ribilanciamento, non è più tra quelli scelti: non ci sono regole di vendita proprie.

## Backtest

Il backtest ribilancia il portafoglio il primo giorno di ogni trimestre e misura il risultato sui prezzi rettificati per dividendi e frazionamenti, contro l'S&P 500 (SPY). Il codice è in `vit/backtest.py` (`Config`, `simulate`, `metrics`).

**Periodi.**

- **Data x:** ogni inizio trimestre tra "Backtest dal" e "Backtest fino al" (predefiniti 1/1/2012 e oggi).
- **T1** (predefinito 5 anni): anni di bilanci usati a ogni data x; entrano nelle medie, nella crescita e nei controlli.
- **T2** (predefinito 3 anni): durata delle finestre di misura da x a x + T2. Non cambia la scelta dei titoli, solo le metriche.

**Niente informazioni dal futuro.** A ogni data x si usano solo i bilanci già depositati (data di deposito SEC), con le azioni rettificate per i frazionamenti successivi. L'universo è la composizione dell'S&P 500 a quella data, comprese le aziende poi uscite dall'indice (`vit/sp500.py`, `members_at`): senza questa correzione i risultati erano gonfiati di circa 4,5 punti l'anno.

**Trimestre per trimestre** (`simulate`): pesi obiettivo dalla strategia, eventuale "lascia correre", rendimento lordo dei titoli più liquidità a zero, meno costo × controvalore scambiato. Un titolo che smette di quotare resta all'ultimo prezzo fino al ribilanciamento.

**Metriche e giudizio.** Il rendimento annuo e ogni finestra T2 ricevono un giudizio:

| Giudizio | Rendimento annuo |
| --- | --- |
| scarso | sotto il 10% |
| buono | 10% – 15% |
| ottimo | 15% – 20% |
| eccellente | oltre il 20% |

Nella pagina restano rendimento annuo, S&P 500 (SPY), titoli in media, il grafico del valore di 100 investiti, il Gantt dei titoli e il registro trimestrale con pesi e operazioni. Il motore calcola anche mediana delle finestre, quota di finestre che battono l'S&P 500, perdita massima, volatilità e copertura dell'indice, non più mostrate.

## Ottimizzazione e test di conformità

Quando si crea la strategia, ogni parametro può essere fisso o da ottimizzare: il tool prova le combinazioni sul periodo di addestramento e salva la prima della classifica che supera il test di conformità sul periodo di verifica. Il codice è in `vit/optimize.py` (`conformity`, `select_conforming`, `optimize`) e in `vit/main.py` (`POST /api/strategies/{id}/run`).

1. **Divisione del periodo.** La prima parte (predefinita 70%) è l'addestramento; il resto è la verifica, mai usata per ordinare le combinazioni. Resta sempre almeno un trimestre di verifica.
2. **Combinazioni.** Tutte, se sono al massimo le combinazioni massime (predefinite 200); altrimenti un campione casuale, poi un affinamento intorno alle migliori. Ognuna è un backtest completo, in parallelo su un numero di processi limitato dalla memoria libera (circa 260 MB ciascuno).
3. **Classifica** per il criterio scelto, calcolato solo sull'addestramento:
   - mediana delle finestre T2 (predefinito);
   - rendimento annuo;
   - quota di finestre che battono l'S&P 500;
   - rendimento annuo / perdita massima (Calmar).
4. **Test di conformità** su ogni combinazione, nel periodo di verifica:
   - (a) la mediana delle finestre in verifica non è più bassa di quella in addestramento di oltre N punti (predefinito 3);
   - (b) almeno una quota delle finestre di verifica (predefinita 70%) ha rendimento annuo almeno "buono" (≥ 10%).
   - Se la verifica è più corta di T2 si usa il rendimento annuo dell'intero periodo di verifica.
5. **Scelta.** Si scorre la classifica e si prende la prima combinazione che supera (a) e (b): i suoi parametri vengono salvati nella strategia e si esegue il backtest completo. Se nessuna supera il test, i parametri non cambiano e la pagina lo segnala.

La pagina mostra i parametri scelti accanto ai predefiniti del tool, l'esito del test, il confronto addestramento / verifica, le 10 migliori combinazioni con la colonna Test e la sensibilità a ogni parametro. Da ognuna delle 10 si può creare una nuova strategia a parametri fissi.

**Esportazione.** Dall'intestazione di ogni strategia, "Scarica JSON" o "Scarica Markdown" (`GET /api/strategies/{id}/export?format=json|md`, `vit/export.py`) produce un file autodescrittivo, formato `vit-strategia` versione 1, leggibile da altri programmi, AI e chat. Contiene universo, calendario, i 6 parametri con gli intervalli di ottimizzazione, la regola di selezione completa (indicatori con peso ed estremi, letti dal codice dell'analisi), portafoglio, esito dell'ottimizzazione e ultimo backtest con i rendimenti trimestrali.

L'ottimizzazione gira in un thread del server e salva l'avanzamento ogni 10 combinazioni. Ogni 60 secondi scrive anche un segnale di vita (`heartbeat`, `vit/optimize.py:425-438`). All'avvio, un server segna come interrotte solo le ottimizzazioni senza segnale di vita da più di 5 minuti (`mark_interrupted_optimizations`, `vit/db.py:580`), così un secondo server non interrompe un calcolo ancora vivo.

## Selezione al trimestre e pagina Focus

Due viste spiegano perché un titolo entra o no in una strategia: la selezione al trimestre per una strategia, la pagina Focus per una o più aziende.

**Selezione al trimestre** (scheda Strategie, `vit/selection.py`, `GET /api/strategies/{sid}/selection`). Per una data mostra:

- l'imbuto delle condizioni: dati sufficienti, poi le quattro aree, il margine di sicurezza e il rendimento atteso, con quante aziende restano a ogni passo (`CONDITIONS`, `vit/selection.py:25`);
- la classifica dei titoli che passano tutto, con i titoli scelti e il loro peso;
- il dettaglio di un'azienda: punteggio di ogni area e di ogni indicatore.

Un backtest salvato con i vecchi parametri non è confrontabile: la pagina lo segnala e non mostra i suoi titoli scelti.

**Pagina Focus** (scheda Focus, `vit/focus.py`, `GET /api/focus`, `/api/focus/date`, `/api/focus/company/{ticker}`). Mostra i 6 parametri della strategia per un massimo di 4 aziende a una data, con T1 di 3, 5, 7 o 10 anni:

- tabella dei parametri con percentile nell'indice, mediana dell'indice e verdetto rispetto alle soglie; le soglie possono essere le predefinite, quelle di una strategia o scritte a mano;
- dettaglio dei singoli indicatori per area;
- distribuzione di ogni parametro in tutto l'indice, con la soglia e le aziende scelte;
- evoluzione nel tempo di ogni parametro e indicatore, con banda 25–75% e mediana dell'indice; un clic sul grafico sposta la data.

La tabella di tutte le aziende a tutte le date si calcola una volta per dataset (circa 77 secondi) e si salva in `.cache/focus/`; si ricalcola da sola quando cambia `vit/analysis.py`.

## Elementi fissi e registro

**Fissi nel codice, non regolabili dall'interfaccia:**

- ipotesi della valutazione: tasso di sconto 10%, crescita massima 15%, crescita perpetua 3%, multiplo di uscita 15 (`vit/analysis.py:23-28`);
- orizzonte di 10 anni e passaggio alla crescita perpetua dopo 5 anni;
- base di 3 anni per owner earnings e utili;
- estremi e pesi dei singoli indicatori di qualità (`vit/analysis.py:256-373`); i parametri spostano solo il minimo di ogni area;
- criterio della classifica: rendimento atteso × qualità (`vit/portfolio.py:13-16`);
- regole di vendita: si vende solo quando il titolo esce dalla selezione;
- liquidità a rendimento zero e costo per operazione dello 0,1%.

**Registro delle modifiche** (dal più recente):

| Data | Commit | Modifica |
| --- | --- | --- |
| 24/12/2026 | `227e495` | Esportazione della strategia in JSON e Markdown (regole, parametri, ottimizzazione, ultimo backtest); copia locale della documentazione in docs/ |
| 24/12/2026 | `0c0f2bf` | Pagina Focus: parametri per azienda, confronto fra aziende ed evoluzione nel tempo; segnale di vita delle ottimizzazioni |
| 20/12/2026 | `7c7b9d2` | Qualità in quattro aree con punteggio continuo; parametri ridotti a 6 (tolte le ipotesi di valutazione); vista della selezione al trimestre |
| 13/12/2026 | `6398a56` | Grafica compatta "Terminale", elenco strategie verticale, script esplora.py |
| 8/12/2026 | `57e27b1` | Test di conformità nell'ottimizzazione; tolti dall'interfaccia limiti per settore e capitalizzazione, settori esclusi, costo e metriche secondarie del backtest. Inizio revisione strategie |
| prima | `455cec9` | Ottimizzazione integrata nella creazione della strategia |
| prima | `dddd3bf` | Ottimizzazione dei parametri con periodo di verifica |
| prima | `4299798` | Scheda Strategie, composizione storica dell'S&P 500, dettaglio del portafoglio |
| prima | `24ec0a5` | Bilanci storici SEC e backtest delle strategie |

## To do list — prossimi passi

Si spunta una voce quando la modifica è nel codice e nel registro delle modifiche.

- [x] Rivedere quali elementi fissi rendere parametri e quali parametri togliere
- [ ] Altre famiglie di strategie
- [ ] Registro (log) del processo di ottimizzazione, rimandato
- [ ] Rivedere estremi e pesi degli indicatori guardando le distribuzioni nella pagina Focus
- [ ] Rendere i parametri della valutazione (tasso di sconto, crescita) di nuovo regolabili solo se servono, oppure togliere il punteggio di valutazione dal totale
- [ ] Motori di analisi successivi: livello di crescita (growth) accanto a quello value
- [x] Dare la possibilità di scaricare una data strategia in un file codificato in modo da "farla leggere" comprensibilmente ad altri motori, AI, chat, etc
