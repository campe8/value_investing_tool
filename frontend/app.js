"use strict";

// ---------------------------------------------------------------- parametri
// "Analizza titolo" e "Screener" usano i parametri predefiniti del tool; quelli personalizzati
// si definiscono nelle strategie (scheda "Strategie").
const DEFAULTS = {
  target_return: 0.15, min_margin_of_safety: 0.25, discount_rate: 0.10,
  max_growth: 0.15, terminal_growth: 0.03, exit_multiple: 15,
};
const settings = { ...DEFAULTS };

// ---------------------------------------------------------------- formattazione
const nf = (d = 2) => new Intl.NumberFormat("it-IT", { minimumFractionDigits: d, maximumFractionDigits: d, useGrouping: "always" });
const fmtNum = (v, d = 2) => (v == null || !isFinite(v) ? "–" : nf(d).format(v));
const fmtPct = (v, d = 1) => (v == null || !isFinite(v) ? "–" : nf(d).format(v * 100) + "%");
const fmtMoney = (v, cur, d = 2) => (v == null || !isFinite(v) ? "–" : `${nf(d).format(v)} ${cur || ""}`.trim());
function fmtBig(v) {
  if (v == null || !isFinite(v)) return "–";
  const a = Math.abs(v);
  if (a >= 1e12) return nf(2).format(v / 1e12) + " T";
  if (a >= 1e9) return nf(2).format(v / 1e9) + " Mld";
  if (a >= 1e6) return nf(1).format(v / 1e6) + " Mln";
  return nf(0).format(v);
}
const cls = (v) => (v == null ? "" : v >= 0 ? "pos" : "neg");
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const verdictClass = (v) => "v-" + String(v).replace(/\s+/g, "-");
const badge = (v, big) => `<span class="badge ${big ? "big " : ""}${verdictClass(v)}">${esc(v)}</span>`;

function fmtCheckValue(c, cur) {
  const v = c.value;
  switch (c.format) {
    case "pct": return fmtPct(v);
    case "x": return v != null && v >= 999 ? "nessun debito" : fmtNum(v, 1) + (v != null ? "x" : "");
    case "years": return v == null ? "–" : `${v} anni`;
    case "years_num": return v == null ? "–" : v === 0 ? "cassa netta" : `${fmtNum(v, 1)} anni`;
    case "money": return fmtMoney(v, cur);
    case "share": return v == null ? "–" : `${fmtPct(v, 0)} degli anni`;
    case "pts": return v == null ? "–" : `${fmtNum(v * 100, 1)} punti`;
    default: return fmtNum(v);
  }
}

// ---------------------------------------------------------------- API
async function api(path, body, method) {
  const opts = body ? { method: method || "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }
    : method ? { method } : {};
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const d = data.detail;
    const err = new Error(d ? (typeof d === "string" ? d : d.message || JSON.stringify(d)) : `Errore ${res.status}`);
    if (d && d.missing) { err.missing = true; err.ticker = d.ticker; }  // azienda non nel DB: si può aggiungere
    throw err;
  }
  return data;
}

// Errore con, se l'azienda non è nel DB, il pulsante per aggiungerla all'elenco del batch notturno
function errorHtml(e, tag = "div") {
  const add = e.missing && e.ticker
    ? ` <button type="button" class="link-btn" data-follow="${esc(e.ticker)}">Aggiungi ${esc(e.ticker)} alle aziende seguite</button>` : "";
  return `<${tag} class="error">${esc(e.message)}${add}</${tag}>`;
}
document.addEventListener("click", async (ev) => {
  const b = ev.target.closest("[data-follow]");
  if (!b) return;
  b.disabled = true;
  try {
    const r = await api("/api/seguite", { ticker: b.dataset.follow });
    b.outerHTML = `<span class="hint">${esc(r.message)}</span>`;
  } catch (e) { b.outerHTML = `<span class="neg">${esc(e.message)}</span>`; }
});
const settingsQuery = () => new URLSearchParams(Object.entries(settings).map(([k, v]) => [k, String(v)])).toString();

// ---------------------------------------------------------------- tabs
function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  try { localStorage.setItem("vit-tab", name); } catch { /* ignora */ }
  if (name === "focus") openFocus();
}
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));

// ---------------------------------------------------------------- analisi singola
const analyzeForm = document.getElementById("analyze-form");
const analyzeOut = document.getElementById("analyze-result");

async function runAnalyze(ticker) {
  ticker = ticker.trim().toUpperCase();
  if (!ticker) return;
  document.getElementById("ticker-input").value = ticker;
  showTab("analyze");
  analyzeOut.innerHTML = `<div class="loading">Analisi di ${esc(ticker)} in corso…</div>`;
  try {
    const r = await api(`/api/analyze/${encodeURIComponent(ticker)}?${settingsQuery()}`);
    analyzeOut.innerHTML = renderAnalysis(r);
    bindQuestions(r.ticker);
    bindGoto(analyzeOut, r.ticker);
    setCompany(r.ticker);
  } catch (e) {
    analyzeOut.innerHTML = errorHtml(e);
  }
}
analyzeForm.addEventListener("submit", (e) => { e.preventDefault(); runAnalyze(document.getElementById("ticker-input").value); });

function scoreBar(label, v) {
  const color = v == null ? "var(--muted)" : v >= 70 ? "var(--good)" : v >= 50 ? "var(--warn)" : "var(--bad)";
  return `<div class="score"><div class="row"><span>${label}</span><strong>${v == null ? "–" : nf(0).format(v)}/100</strong></div>
    <div class="bar"><span style="width:${v ?? 0}%;background:${color}"></span></div></div>`;
}

const AREA_LABELS = {
  business: "Qualità del business", earnings: "Crescita e stabilità degli utili",
  debt: "Livello di indebitamento", balance: "Solidità patrimoniale",
};
const AREA_SHORT = { business: "Business", earnings: "Utili", debt: "Debito", balance: "Patrimonio" };
const AREA_MIN = { business: "min_business", earnings: "min_earnings", debt: "min_debt", balance: "min_balance" };

function renderChecks(checks, cat, cur) {
  const items = checks.filter((c) => c.category === cat);
  if (!items.length) return "";
  return items.map((c) => {
    const continuous = cat in AREA_LABELS;
    const sc = c.score;
    const icon = continuous
      ? `<span class="icon sc ${sc == null ? "na" : sc >= 0.67 ? "ok" : sc >= 0.34 ? "mid" : "ko"}" title="punteggio ${sc == null ? "non calcolabile" : fmtNum(sc, 2)}">${sc == null ? "–" : fmtNum(sc * 100, 0)}</span>`
      : c.passed === true ? `<span class="icon ok">✓</span>` : c.passed === false ? `<span class="icon ko">✗</span>` : `<span class="icon na">–</span>`;
    return `<div class="check${continuous ? " scored" : ""}">${icon}
      <div><span class="lbl">${esc(c.label)}</span><span class="src">${esc(c.source)}</span><span class="w">peso ${fmtNum(c.weight, 1)}</span>
        ${continuous && sc != null ? `<div class="sc-bar"><span style="width:${Math.round(sc * 100)}%"></span></div>` : ""}
        <div class="exp">${esc(c.explanation)}</div></div>
      <div class="v">${fmtCheckValue(c, cur)}${c.threshold ? `<small>${continuous ? "" : "soglia "}${esc(c.threshold)}</small>` : ""}${c.weight === 0 ? "<small>informativo</small>" : ""}</div>
    </div>`;
  }).join("");
}

function renderAnalysis(r) {
  const m = r.metrics || {};
  const cur = r.currency;
  const s = r.scores || {};
  let html = `<div class="card">
    <div class="company-head">
      <div>
        <h2>${esc(r.name)} <span class="hint">(${esc(r.ticker)})</span></h2>
        <div class="sub">${esc([r.sector, r.industry, r.country].filter(Boolean).join(" · "))} · Capitalizzazione ${fmtBig(r.market_cap)} ${esc(cur)}</div>
      </div>
      <div style="text-align:right">
        <div class="price">${fmtMoney(r.price, cur)}</div>
        ${badge(r.verdict, true)}
        <div class="head-links"><button type="button" class="link-btn" data-goto="statements">Bilancio →</button>
          <button type="button" class="link-btn" data-goto="prices">Storico prezzi →</button></div>
      </div>
    </div>
    <div class="verdict-box">${esc(r.verdict_reason)}</div>`;
  if (r.verdict !== "DATI INSUFFICIENTI") {
    html += `<div class="kpis">
      <div class="kpi"><div class="lbl">Valore intrinseco stimato</div><div class="val">${fmtMoney(m.intrinsic_value, cur)}</div></div>
      <div class="kpi"><div class="lbl">Margine di sicurezza</div><div class="val ${cls(m.margin_of_safety)}">${fmtPct(m.margin_of_safety)}</div></div>
      <div class="kpi"><div class="lbl">Rendimento annuo atteso</div><div class="val ${m.expected_return != null && m.expected_return >= settings.target_return ? "pos" : "neg"}">${fmtPct(m.expected_return)}</div></div>
      <div class="kpi"><div class="lbl">Prezzo d'acquisto massimo</div><div class="val">${fmtMoney(m.buy_below_price, cur)}</div></div>
      <div class="kpi"><div class="lbl">Crescita ipotizzata</div><div class="val">${fmtPct(m.growth_used)}</div></div>
      <div class="kpi"><div class="lbl">Rendimento owner earnings</div><div class="val">${fmtPct(m.owner_earnings_yield)}</div></div>
      <div class="kpi"><div class="lbl">P/E normalizzato</div><div class="val">${fmtNum(m.pe_normalized, 1)}</div></div>
      <div class="kpi"><div class="lbl">Graham Number</div><div class="val">${fmtMoney(m.graham_number, cur)}</div></div>
    </div>`;
  }
  html += `</div>`;
  if (r.verdict === "DATI INSUFFICIENTI") return html;

  html += `<div class="card"><h2>Punteggi</h2><div class="scores">
    ${Object.entries(AREA_LABELS).map(([k, label]) => scoreBar(label, s[k])).join("")}
    ${scoreBar("Qualità (media delle 4 aree)", s.qualita)}${scoreBar("Convenienza del prezzo", s.valutazione)}</div>
    <p class="hint">Ogni indicatore vale da 0 a 100 in modo continuo tra un livello insufficiente e uno ottimo;
      il punteggio di un'area è la media pesata dei suoi indicatori.</p></div>`;

  html += `<div class="grid-areas">
    ${Object.entries(AREA_LABELS).map(([k, label]) => `<div class="card"><h2>${label} · ${fmtNum(s[k], 0)}</h2>${renderChecks(r.checks, k, cur)}</div>`).join("")}
  </div>
  <div class="card"><h2>Prezzo e valutazione</h2>${renderChecks(r.checks, "valutazione", cur)}</div>`;

  const gd = m.growth_detail || {};
  html += `<div class="card"><h2>Come è stata stimata la crescita</h2>
    <div class="summary-row">
      <span class="pill">Ricavi: ${fmtPct(gd.revenue_cagr)}/anno</span>
      <span class="pill">Utile per azione: ${fmtPct(gd.eps_cagr)}/anno</span>
      <span class="pill">Owner earnings: ${fmtPct(gd.owner_earnings_cagr)}/anno</span>
      <span class="pill">Crescita sostenibile (ROE × reinvestimento): ${fmtPct(gd.sustainable_growth)}</span>
      <span class="pill"><strong>Usata: ${fmtPct(m.growth_used)}</strong></span>
    </div>
    <p class="hint">Base dei flussi: ${esc(m.base_label)} = ${fmtMoney(m.owner_earnings_per_share, cur)} per azione.
      La crescita si mantiene per 5 anni e poi rallenta fino al ${fmtPct(settings.terminal_growth)} perpetuo, con flussi scontati al ${fmtPct(settings.discount_rate)}.</p>
  </div>`;

  html += `<div class="card"><h2>Storico finanziario</h2><div class="table-wrap"><table>
    <thead><tr><th>Anno</th><th class="num">Ricavi</th><th class="num">Utile netto</th><th class="num">EPS</th>
      <th class="num">Free cash flow</th><th class="num">Margine lordo</th><th class="num">Margine operativo</th>
      <th class="num">ROE</th><th class="num">ROIC</th><th class="num">Debito</th><th class="num">Azioni</th></tr></thead><tbody>
    ${r.history.map((h) => `<tr><td>${h.year}</td><td class="num">${fmtBig(h.revenue)}</td><td class="num">${fmtBig(h.net_income)}</td>
      <td class="num">${fmtNum(h.eps)}</td><td class="num">${fmtBig(h.fcf)}</td><td class="num">${fmtPct(h.gross_margin)}</td>
      <td class="num">${fmtPct(h.operating_margin)}</td><td class="num">${fmtPct(h.roe)}</td><td class="num">${fmtPct(h.roic)}</td>
      <td class="num">${fmtBig(h.debt)}</td><td class="num">${fmtBig(h.shares)}</td></tr>`).join("")}
    </tbody></table></div><p class="hint">Valori in ${esc(cur)}.</p></div>`;

  html += `<div class="grid-2">
    <div class="card"><h2>Domande che i numeri non possono rispondere</h2>
      <p class="hint">Rispondi onestamente prima di investire. Le spunte vengono salvate nel browser.</p>
      <ul class="questions" style="list-style:none;padding:0">
      ${r.qualitative_questions.map((q, i) => `<li><label><input type="checkbox" data-q="${i}">
        <span>${esc(q.question)} <span class="hint">(${esc(q.source)})</span></span></label></li>`).join("")}
      </ul></div>
    <div class="card"><h2>Note</h2><ul class="notes">${(r.notes || []).map((n) => `<li>${esc(n)}</li>`).join("") || "<li>Nessuna nota.</li>"}
      <li>Non è consulenza finanziaria: verifica sempre i dati nei bilanci ufficiali.</li></ul></div>
  </div>`;
  return html;
}

function bindQuestions(ticker) {
  const key = "vit-q-" + ticker;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem(key) || "{}"); } catch { /* ignora */ }
  analyzeOut.querySelectorAll("input[data-q]").forEach((cb) => {
    cb.checked = !!saved[cb.dataset.q];
    cb.addEventListener("change", () => {
      saved[cb.dataset.q] = cb.checked;
      try { localStorage.setItem(key, JSON.stringify(saved)); } catch { /* ignora */ }
    });
  });
}

// ---------------------------------------------------------------- universi
async function loadUniverses() {
  try {
    const list = await api("/api/universes");
    const opts = list.map((u) => `<option value="${esc(u.id)}">${esc(u.name)} (${u.count})</option>`).join("");
    document.getElementById("screen-universe").innerHTML = `<option value="">— nessuno (solo ticker aggiuntivi) —</option>` + opts;
    document.getElementById("screen-universe").value = list[0]?.id || "";
  } catch (e) { console.error(e); }
}
const parseTickers = (s) => s.split(/[\s,;]+/).map((t) => t.trim()).filter(Boolean);

// ---------------------------------------------------------------- screener
document.getElementById("screen-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = document.getElementById("screen-result");
  const btn = e.submitter; btn.disabled = true;
  out.innerHTML = `<div class="loading">Screening in corso… l'operazione può richiedere qualche minuto.</div>`;
  try {
    const data = await api("/api/screen", {
      universe: document.getElementById("screen-universe").value || null,
      tickers: parseTickers(document.getElementById("screen-tickers").value),
      settings,
    });
    out.innerHTML = renderScreen(data);
    out.querySelectorAll("tr[data-ticker]").forEach((tr) => tr.addEventListener("click", () => runAnalyze(tr.dataset.ticker)));
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally { btn.disabled = false; }
});

function renderScreen(data) {
  const counts = {};
  data.results.forEach((r) => (counts[r.verdict] = (counts[r.verdict] || 0) + 1));
  let html = `<div class="summary-row">${Object.entries(counts).map(([v, n]) => `${badge(v)} <span class="hint">${n}</span>`).join(" ")}</div>`;
  html += `<div class="card"><div class="table-wrap"><table><thead><tr>
    <th>Titolo</th><th>Giudizio</th><th class="num">Prezzo</th><th class="num">Valore intrinseco</th>
    <th class="num">Margine sicurezza</th><th class="num">Rend. atteso</th><th class="num">Prezzo max acquisto</th>
    ${Object.values(AREA_SHORT).map((l) => `<th class="num">${l}</th>`).join("")}<th class="num">Qualità</th><th class="num">Totale</th></tr></thead><tbody>
    ${data.results.map((r) => `<tr class="clickable" data-ticker="${esc(r.ticker)}">
      <td><strong>${esc(r.ticker)}</strong><br><span class="hint">${esc(r.name)}</span></td>
      <td>${badge(r.verdict)}</td>
      <td class="num">${fmtMoney(r.price, r.currency)}</td>
      <td class="num">${fmtMoney(r.metrics.intrinsic_value, r.currency)}</td>
      <td class="num ${cls(r.metrics.margin_of_safety)}">${fmtPct(r.metrics.margin_of_safety)}</td>
      <td class="num">${fmtPct(r.metrics.expected_return)}</td>
      <td class="num">${fmtMoney(r.metrics.buy_below_price, r.currency)}</td>
      ${Object.keys(AREA_SHORT).map((k) => `<td class="num">${fmtNum(r.scores[k], 0)}</td>`).join("")}
      <td class="num">${fmtNum(r.scores.qualita, 0)}</td>
      <td class="num"><strong>${fmtNum(r.scores.totale, 0)}</strong></td></tr>`).join("")}
    </tbody></table></div><p class="hint">Clicca su una riga per l'analisi completa.</p></div>`;
  if (data.errors.length) {
    html += `<div class="card"><h2>Titoli non analizzati (${data.errors.length})</h2><ul>
      ${data.errors.map((e) => `<li><strong>${esc(e.ticker)}</strong>: <span class="hint">${esc(e.error)}</span>${e.missing
        ? ` <button type="button" class="link-btn" data-follow="${esc(e.ticker)}">Aggiungi alle aziende seguite</button>` : ""}</li>`).join("")}</ul></div>`;
  }
  return html;
}

// ---------------------------------------------------------------- selettore azienda (condiviso)
let companies = [];
async function loadCompanies() {
  try {
    companies = await api("/api/companies");
    const dl = document.getElementById("companies-list");
    dl.replaceChildren(...companies.map((c) => {
      const o = document.createElement("option");
      o.value = c.ticker; o.label = c.name || c.ticker;
      return o;
    }));
  } catch (e) { console.error(e); }
}
// Accetta un ticker o il nome dell'azienda (anche parziale, se univoco)
function resolveTicker(text) {
  const t = text.trim();
  if (!t) return "";
  const up = t.toUpperCase();
  if (companies.some((c) => c.ticker === up)) return up;
  const hits = companies.filter((c) => (c.name || "").toLowerCase().includes(t.toLowerCase()));
  return hits.length === 1 ? hits[0].ticker : up;
}
function setCompany(ticker) {
  document.querySelectorAll(".company-input").forEach((i) => (i.value = ticker));
  try { localStorage.setItem("vit-company", ticker); } catch { /* ignora */ }
}

// ---------------------------------------------------------------- bilancio
const STATEMENT_TABS = ["conto_economico", "stato_patrimoniale", "cash_flow"];
let stData = null;
let stSection = "conto_economico";
// Fonte: "standard" (campi standard, predefinita), "sec_voci" o "yahoo" (voci originali dei fornitori)
let stSource = "standard";
try { stSource = localStorage.getItem("vit-st-source") || stSource; } catch { /* ignora */ }
try { stSection = localStorage.getItem("vit-st-section") || stSection; } catch { /* ignora */ }
let stOnlyKey = false;
let stQuery = "";

async function runStatements(text) {
  const ticker = resolveTicker(text);
  if (!ticker) return;
  setCompany(ticker);
  showTab("statements");
  const out = document.getElementById("st-result");
  out.innerHTML = `<div class="loading">Caricamento del bilancio di ${esc(ticker)}…</div>`;
  try {
    stData = await api(`/api/statements/${encodeURIComponent(ticker)}${stSource === "standard" ? "" : `?source=${stSource}`}`);
    renderStatements();
  } catch (e) {
    stData = null;
    out.innerHTML = errorHtml(e);
  }
}
document.getElementById("st-form").addEventListener("submit", (e) => {
  e.preventDefault(); runStatements(document.getElementById("st-ticker").value);
});

function fmtItem(v, kind) {
  if (v == null || !isFinite(v)) return "–";
  switch (kind) {
    case "money": return nf(1).format(v / 1e6);
    case "shares": return nf(1).format(v / 1e6);
    case "per_share": return nf(2).format(v);
    case "pct": return fmtPct(v);
    default: return fmtNum(v);
  }
}
function unitFor(kind, cur) {
  return { shares: "mln di azioni", per_share: `${cur} per azione`, pct: "%" }[kind] || "";
}

function renderStatements() {
  const d = stData;
  const out = document.getElementById("st-result");
  if (!d) return;
  const sectionKey = (id) => id.replace(/^(sec|yahoo)_/, "");  // stessa sotto-scheda per tutte le fonti
  const sec = d.sections.find((s) => sectionKey(s.id) === stSection) || d.sections[0];
  const isSec = d.source === "sec_voci";
  const isStd = d.source === "standard";
  const q = stQuery.trim().toLowerCase();
  // Le intestazioni di gruppo (solo nei campi standard) restano se sotto hanno almeno una voce visibile
  const filled = (r) => d.years.some((y) => r.values[y] != null);
  const shown = sec.rows.filter((r) => r.header || (filled(r) && (!stOnlyKey || r.key_item) && (!q || r.label.toLowerCase().includes(q))));
  const rows = shown.filter((r, i) => {
    if (!r.header) return true;
    const nxt = shown.slice(i + 1).find((x) => !x.header || x.level <= r.level);
    return nxt && !nxt.header && !(r.level === 2 && (nxt.role === "totale" || nxt.role === "aggiuntiva"));
  });
  const fieldCount = (s) => s.rows.filter((r) => !r.header && filled(r)).length;
  const updated = d.updated ? new Date(d.updated).toLocaleDateString("it-IT") : "–";
  const conv = d.currency !== d.quote_currency
    ? ` Il titolo è quotato in ${esc(d.quote_currency)}: il bilancio è mostrato nella valuta in cui è pubblicato.` : "";

  out.innerHTML = `<div class="card">
    <div class="company-head">
      <div><h2>${esc(d.name)} <span class="hint">(${esc(d.ticker)})</span></h2>
        <div class="sub">Valori in <strong>milioni di ${esc(d.currency)}</strong>, salvo dove indicato · dati aggiornati il ${updated}</div></div>
      <div class="head-links"><button type="button" class="link-btn" data-goto="prices">Storico prezzi →</button>
        <button type="button" class="link-btn" data-goto="analyze">Analisi →</button></div>
    </div>
    ${d.sources.length > 1 ? `<div class="source-row"><span class="hint">Fonte</span>
      <div class="seg" role="group" aria-label="Fonte dei dati">
        <button type="button" data-source="standard" class="${isStd ? "on" : ""}">Campi standard</button>
        ${d.sources.includes("sec_voci") ? `<button type="button" data-source="sec_voci" class="${isSec ? "on" : ""}">SEC · voci originali</button>` : ""}
        ${d.sources.includes("yahoo") ? `<button type="button" data-source="yahoo" class="${d.source === "yahoo" ? "on" : ""}">Yahoo Finance · voci originali</button>` : ""}
      </div></div>` : ""}
    <nav class="subtabs" role="tablist">
      ${d.sections.map((s) => `<button type="button" role="tab" class="subtab${s.id === sec.id ? " active" : ""}" data-section="${s.id}"
        aria-selected="${s.id === sec.id}">${esc(s.title)} <span class="count">${fieldCount(s)}</span></button>`).join("")}
    </nav>
    <div class="table-tools">
      <input id="st-search" type="search" placeholder="Cerca voce (es. revenue, debt, capex)" value="${esc(stQuery)}">
      <label class="chk"><input type="checkbox" id="st-keyonly" ${stOnlyKey ? "checked" : ""}> solo voci principali</label>
    </div>
    ${d.years.length ? `<div class="table-wrap statement-wrap"><table class="statement">
      <thead><tr><th>Voce</th>${d.years.map((y) => `<th class="num">${y}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => {
        if (r.header) return `<tr class="grp grp${r.level}"><td>${esc(r.header)}</td><td colspan="${d.years.length}"></td></tr>`;
        const unit = unitFor(r.kind, d.currency);
        const cls = r.role ? `r-${r.role}` : r.key_item ? "key" : "";
        return `<tr class="${cls}"><td title="${esc(r.note || r.key)}">${r.role === "di_cui" ? `<span class="dicui">di cui</span> ` : ""}${esc(r.label)}${unit ? ` <span class="unit">${esc(unit)}</span>` : ""}</td>
          ${d.years.map((y) => { const v = r.values[y]; const src = r.sources?.[y];
            return `<td class="num${v != null && v < 0 ? " negv" : ""}"${src ? ` title="${esc(src)}"` : ""}>${fmtItem(v, r.kind)}</td>`; }).join("")}</tr>`;
      }).join("") || `<tr><td colspan="${d.years.length + 1}" class="hint">Nessuna voce corrisponde alla ricerca.</td></tr>`}</tbody>
    </table></div>` : `<p class="hint">Nessun bilancio disponibile per questo titolo.</p>`}
    <p class="hint">${isStd
      ? `Campi standard, uguali per tutte le aziende, tutti gli anni e tutte le fonti (fonte di questa azienda:
        ${esc((d.origin || []).join(", ") || "–")}): ogni campo usa la prima voce disponibile tra le alternative (passa il
        mouse su un valore per vedere quale). Sono i soli dati di bilancio usati da analisi, screener, strategie, backtest
        e pagina Focus, aggiornati dal batch notturno. La tabella è quella del DB (tabelle conto_economico,
        stato_patrimoniale, cash_flow, ordine delle righe da voci_bilancio): in ogni gruppo le voci sommate in verticale
        danno il totale, costi e uscite sono negativi, le righe in corsivo ("Altre …") sono calcolate dal batch per le
        voci non coperte dai campi standard, le righe "di cui" sono già comprese nella voce sopra. Azioni e valori per
        azione come dichiarati all'epoca, non rettificati per gli split successivi.${conv}`
      : isSec
      ? `Bilanci annuali depositati alla SEC (formato XBRL, dal 2009 circa; i primi documenti riportano anche gli anni precedenti),
        nell'ultima versione depositata. Voci US-GAAP: un'azienda usa solo alcune delle voci alternative (es. ricavi).
        I pagamenti (capex, dividendi, riacquisti di azioni) sono positivi. Numero di azioni e valori per azione sono quelli
        dichiarati all'epoca, non rettificati per gli split successivi.`
      : `Voci e segni come su Yahoo Finance: le uscite di cassa (capex, dividendi, riacquisti di azioni) sono negative.${conv}`}
      Le voci vuote per tutti gli anni non sono mostrate.</p>
  </div>`;

  out.querySelectorAll(".subtab").forEach((b) => b.addEventListener("click", () => {
    stSection = sectionKey(b.dataset.section);
    try { localStorage.setItem("vit-st-section", stSection); } catch { /* ignora */ }
    renderStatements();
  }));
  const search = out.querySelector("#st-search");
  search.addEventListener("input", () => {
    stQuery = search.value;
    const pos = search.selectionStart;
    renderStatements();
    const s2 = document.getElementById("st-search"); s2.focus(); s2.setSelectionRange(pos, pos);
  });
  // Anni crescenti da sinistra a destra: si parte mostrando i più recenti
  const wrap = out.querySelector(".statement-wrap");
  if (wrap && !stQuery) wrap.scrollLeft = wrap.scrollWidth;
  out.querySelectorAll("[data-source]").forEach((b) => b.addEventListener("click", () => {
    if (b.dataset.source === d.source) return;
    stSource = b.dataset.source;
    try { localStorage.setItem("vit-st-source", stSource); } catch { /* ignora */ }
    runStatements(d.ticker);
  }));
  out.querySelector("#st-keyonly").addEventListener("change", (e) => { stOnlyKey = e.target.checked; renderStatements(); });
  bindGoto(out, d.ticker);
}

function bindGoto(root, ticker) {
  root.querySelectorAll("[data-goto]").forEach((b) => b.addEventListener("click", () => {
    const to = b.dataset.goto;
    if (to === "prices") runPrices(ticker);
    else if (to === "statements") runStatements(ticker);
    else runAnalyze(ticker);
  }));
}

// ---------------------------------------------------------------- storico prezzi
const pxState = { ticker: null, range: "1y", data: null };
try { pxState.range = localStorage.getItem("vit-px-range") || "1y"; } catch { /* ignora */ }
const RANGE_MONTHS = { "1m": 1, "6m": 6, "1y": 12, "5y": 60, "10y": 120, max: null };
const AUTO_INTERVAL = { "1m": "1d", "6m": "1d", "1y": "1d", "5y": "1wk", "10y": "1wk", max: "1mo" };
const INTERVAL_LABEL = { "1d": "giornaliere", "1wk": "settimanali", "1mo": "mensili", "1y": "annuali" };

function rangeStart(range) {
  const m = RANGE_MONTHS[range];
  if (m == null) return null;
  const d = new Date(); d.setMonth(d.getMonth() - m);
  return d.toISOString().slice(0, 10);
}

async function runPrices(text) {
  const ticker = resolveTicker(text);
  if (!ticker) return;
  setCompany(ticker);
  showTab("prices");
  pxState.ticker = ticker;
  document.getElementById("px-filters").hidden = false;
  document.querySelectorAll("#px-filters [data-range]").forEach((b) => b.classList.toggle("on", b.dataset.range === pxState.range));
  await loadPrices();
}

async function loadPrices() {
  const out = document.getElementById("px-result");
  const chosen = document.getElementById("px-interval").value;
  const interval = chosen === "auto" ? AUTO_INTERVAL[pxState.range] : chosen;
  const params = new URLSearchParams({ interval });
  const start = rangeStart(pxState.range);
  if (start) params.set("start", start);
  if (pxState.data) out.classList.add("refreshing");
  else out.innerHTML = `<div class="loading">Caricamento dello storico di ${esc(pxState.ticker)}…</div>`;
  try {
    pxState.data = await api(`/api/prices/${encodeURIComponent(pxState.ticker)}?${params}`);
    renderPrices();
  } catch (e) {
    pxState.data = null;
    out.innerHTML = errorHtml(e);
  } finally { out.classList.remove("refreshing"); }
}

document.getElementById("px-form").addEventListener("submit", (e) => {
  e.preventDefault(); runPrices(document.getElementById("px-ticker").value);
});
document.querySelectorAll("#px-filters [data-range]").forEach((b) => b.addEventListener("click", () => {
  pxState.range = b.dataset.range;
  try { localStorage.setItem("vit-px-range", pxState.range); } catch { /* ignora */ }
  document.querySelectorAll("#px-filters [data-range]").forEach((x) => x.classList.toggle("on", x === b));
  loadPrices();
}));
document.getElementById("px-interval").addEventListener("change", loadPrices);
document.getElementById("px-series").addEventListener("change", () => renderPrices());
document.getElementById("px-log").addEventListener("change", () => renderPrices());

let pxTableLimit = 250;
function renderPrices() {
  const d = pxState.data;
  const out = document.getElementById("px-result");
  if (!d) return;
  const cur = d.currency || "";
  const series = document.getElementById("px-series").value;
  const pts = d.prices.filter((p) => p[series] != null);
  const name = companies.find((c) => c.ticker === d.ticker)?.name || d.ticker;
  if (!pts.length) {
    out.innerHTML = `<div class="card"><h2>${esc(name)}</h2><p class="hint">Nessun prezzo nel periodo scelto.</p></div>`;
    return;
  }
  const first = pts[0][series], last = pts[pts.length - 1][series];
  const hi = Math.max(...d.prices.map((p) => p.high ?? -Infinity));
  const lo = Math.min(...d.prices.map((p) => p.low ?? Infinity));
  const divs = d.prices.reduce((s, p) => s + (p.dividend || 0), 0);
  const fmtDate = (s) => new Date(s + "T00:00:00").toLocaleDateString("it-IT");
  const seriesLabel = series === "close" ? "Chiusura" : "Chiusura rettificata";

  out.innerHTML = `<div class="card">
    <div class="company-head">
      <div><h2>${esc(name)} <span class="hint">(${esc(d.ticker)})</span></h2>
        <div class="sub">Prezzi in ${esc(cur)} per azione · barre ${INTERVAL_LABEL[d.interval]} · dal ${fmtDate(pts[0].date)} al ${fmtDate(pts[pts.length - 1].date)}</div></div>
      <div class="head-links"><button type="button" class="link-btn" data-goto="statements">Bilancio →</button>
        <button type="button" class="link-btn" data-goto="analyze">Analisi →</button></div>
    </div>
    <div class="kpis">
      <div class="kpi"><div class="lbl">Ultimo prezzo</div><div class="val">${fmtMoney(last, cur)}</div></div>
      <div class="kpi"><div class="lbl">Variazione nel periodo</div><div class="val ${cls(last - first)}">${last >= first ? "+" : ""}${fmtPct(last / first - 1)}</div></div>
      <div class="kpi"><div class="lbl">Massimo</div><div class="val">${fmtMoney(hi, cur)}</div></div>
      <div class="kpi"><div class="lbl">Minimo</div><div class="val">${fmtMoney(lo, cur)}</div></div>
      <div class="kpi"><div class="lbl">Dividendi nel periodo</div><div class="val">${fmtMoney(divs, cur)}</div></div>
    </div>
  </div>
  <div class="card">
    <h2>${seriesLabel} <span class="hint">(${esc(cur)})</span></h2>
    <div class="chart" id="px-chart" tabindex="0" aria-label="Grafico ${esc(seriesLabel)} di ${esc(d.ticker)}; usa le frecce per scorrere i valori"></div>
  </div>
  <div class="card">
    <h2>Dati</h2>
    <div class="table-wrap"><table class="prices-table"><thead><tr><th>Data</th><th class="num">Apertura</th><th class="num">Massimo</th>
      <th class="num">Minimo</th><th class="num">Chiusura</th><th class="num">Chiusura rett.</th><th class="num">Volume</th>
      <th class="num">Dividendo</th><th class="num">Split</th></tr></thead>
      <tbody id="px-rows"></tbody></table></div>
    <div id="px-more"></div>
    <p class="hint">Chiusura: rettificata solo per gli split (come su Yahoo Finance). Chiusura rettificata: anche per i dividendi, utile per misurare il rendimento totale.</p>
  </div>`;
  bindGoto(out, d.ticker);
  pxTableLimit = 250;
  renderPriceRows();
  drawLineChart(document.getElementById("px-chart"), [{ label: seriesLabel, pts: pts.map((p) => ({ date: p.date, v: p[series] })) }],
    { log: document.getElementById("px-log").checked, fmtV: (v) => fmtMoney(v, cur), fmtDate });
}

function renderPriceRows() {
  const d = pxState.data;
  const rows = d.prices.slice().reverse();
  const shown = rows.slice(0, pxTableLimit);
  document.getElementById("px-rows").innerHTML = shown.map((p) => `<tr>
    <td>${new Date(p.date + "T00:00:00").toLocaleDateString("it-IT")}</td>
    <td class="num">${fmtNum(p.open)}</td><td class="num">${fmtNum(p.high)}</td><td class="num">${fmtNum(p.low)}</td>
    <td class="num"><strong>${fmtNum(p.close)}</strong></td><td class="num">${fmtNum(p.adj_close)}</td>
    <td class="num">${p.volume == null ? "–" : nf(0).format(p.volume)}</td>
    <td class="num">${p.dividend ? fmtNum(p.dividend, 4) : ""}</td>
    <td class="num">${p.split ? (p.split >= 1 ? `${fmtNum(p.split, 2)}:1` : `1:${fmtNum(1 / p.split, 2)}`) : ""}</td></tr>`).join("");
  const more = document.getElementById("px-more");
  more.innerHTML = rows.length > pxTableLimit
    ? `<button type="button" id="px-more-btn">Mostra altre righe (${nf(0).format(pxTableLimit)} di ${nf(0).format(rows.length)})</button>` : "";
  document.getElementById("px-more-btn")?.addEventListener("click", () => { pxTableLimit += 500; renderPriceRows(); });
}

// Grafico a linea in SVG con crosshair e tooltip
function niceTicks(lo, hi, n = 5) {
  const span = hi - lo || Math.abs(hi) || 1;
  const step0 = span / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0);
  const ticks = [];
  for (let t = Math.ceil(lo / step) * step; t <= hi + step * 1e-9; t += step) ticks.push(+t.toFixed(10));
  return ticks;
}
function logTicks(lo, hi) {
  const ticks = [];
  for (let e = Math.floor(Math.log10(lo)); e <= Math.ceil(Math.log10(hi)); e++)
    for (const m of [1, 2, 5]) { const t = m * 10 ** e; if (t >= lo && t <= hi) ticks.push(t); }
  return ticks.length >= 2 ? ticks : niceTicks(lo, hi);
}

function drawLineChart(el, series, opt) {
  const NS = "http://www.w3.org/2000/svg";
  const W = Math.max(el.clientWidth, 280), H = opt.height || 300;
  const m = { t: 12, r: 16, b: 28, l: 60 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const base = series[0].pts;
  const xs = base.map((p) => new Date(p.date + "T00:00:00").getTime());
  const vs = series.flatMap((s) => s.pts.map((p) => p.v)).filter((v) => v != null && isFinite(v));
  const useLog = opt.log && Math.min(...vs) > 0;
  const f = useLog ? Math.log10 : (v) => v;
  let lo = Math.min(...vs), hi = Math.max(...vs);
  if (!useLog) { const pad = (hi - lo) * 0.05 || hi * 0.05 || 1; lo = Math.max(0, lo - pad); hi += pad; }
  const ticks = useLog ? logTicks(lo, hi) : niceTicks(lo, hi);
  if (!useLog) { lo = Math.min(lo, ticks[0]); hi = Math.max(hi, ticks[ticks.length - 1]); }
  const x0 = xs[0], x1 = xs[xs.length - 1] === x0 ? x0 + 1 : xs[xs.length - 1];
  const X = (t) => m.l + ((t - x0) / (x1 - x0)) * iw;
  const Y = (v) => m.t + ih - ((f(v) - f(lo)) / (f(hi) - f(lo) || 1)) * ih;
  const mk = (tag, attrs, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    parent?.appendChild(e); return e;
  };
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "img" });

  // griglia e asse y
  for (const t of ticks) {
    const y = Y(t);
    mk("line", { x1: m.l, x2: W - m.r, y1: y, y2: y, class: "grid" }, svg);
    mk("text", { x: m.l - 8, y: y + 4, "text-anchor": "end", class: "axis" }, svg).textContent =
      nf(t < 10 ? 2 : 0).format(t);
  }
  // asse x: etichette distribuite
  const spanDays = (x1 - x0) / 864e5;
  const nx = Math.max(2, Math.floor(iw / 90));
  for (let i = 0; i <= nx; i++) {
    const t = x0 + ((x1 - x0) * i) / nx, d = new Date(t);
    const lbl = spanDays > 3 * 365 ? String(d.getFullYear())
      : d.toLocaleDateString("it-IT", spanDays > 120 ? { month: "short", year: "2-digit" } : { day: "numeric", month: "short" });
    mk("text", { x: X(t), y: H - 8, "text-anchor": i === 0 ? "start" : i === nx ? "end" : "middle", class: "axis" }, svg).textContent = lbl;
  }
  mk("line", { x1: m.l, x2: W - m.r, y1: m.t + ih, y2: m.t + ih, class: "baseline" }, svg);

  // linee verticali (es. inizio del periodo di verifica)
  for (const mk_ of opt.markers || []) {
    const x = X(new Date(mk_.date + "T00:00:00").getTime());
    if (x < m.l || x > W - m.r) continue;
    mk("line", { x1: x, x2: x, y1: m.t, y2: m.t + ih, class: "marker" }, svg);
    mk("text", { x: x + 4, y: m.t + 10, class: "marker-label" }, svg).textContent = mk_.label;
  }

  // periodi evidenziati (es. detenzione in portafoglio)
  for (const b of opt.bands || []) {
    const xa = Math.max(X(new Date(b.from + "T00:00:00").getTime()), m.l);
    const xb = Math.min(X(new Date(b.to + "T00:00:00").getTime()), W - m.r);
    if (xb > xa) mk("rect", { x: xa, y: m.t, width: xb - xa, height: ih, class: "band" }, svg);
  }

  // linee (la prima serie disegnata per ultima, sopra le altre)
  for (const s of series.slice().reverse()) {
    const d = s.pts.map((p, i) => (p.v == null ? "" : `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(p.v).toFixed(1)}`)).join("");
    mk("path", { d, class: `series-line ${s.cls || ""}` }, svg);
  }

  // hover
  const cross = mk("line", { y1: m.t, y2: m.t + ih, class: "crosshair", visibility: "hidden" }, svg);
  const dots = series.map((s) => mk("circle", { r: 4.5, class: `hover-dot ${s.cls || ""}`, visibility: "hidden" }, svg));
  const hit = mk("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, svg);
  el.replaceChildren(svg);
  const tip = document.createElement("div");
  tip.className = "chart-tip"; tip.hidden = true;
  el.appendChild(tip);

  let idx = xs.length - 1;
  const show = (i) => {
    idx = Math.max(0, Math.min(xs.length - 1, i));
    const x = X(xs[idx]);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    tip.replaceChildren();
    series.forEach((s, k) => {
      const v = s.pts[idx]?.v;
      dots[k].setAttribute("visibility", v == null ? "hidden" : "visible");
      if (v != null) { dots[k].setAttribute("cx", x); dots[k].setAttribute("cy", Y(v)); }
      const row = document.createElement("div");
      row.className = "tip-row";
      const key = document.createElement("i"); key.className = `key ${s.cls || ""}`;
      const val = document.createElement("strong"); val.textContent = v == null ? "–" : opt.fmtV(v);
      const lbl = document.createElement("span"); lbl.textContent = s.label;
      row.append(key, val, lbl);
      tip.appendChild(row);
    });
    const dl = document.createElement("span"); dl.className = "tip-date"; dl.textContent = opt.fmtDate(base[idx].date);
    tip.appendChild(dl);
    tip.hidden = false;
    const scale = el.clientWidth / W;
    const left = x * scale, tw = tip.offsetWidth;
    const yTop = Math.min(...series.map((s) => (s.pts[idx]?.v == null ? H : Y(s.pts[idx].v))));
    tip.style.left = `${Math.min(Math.max(left - tw / 2, 0), el.clientWidth - tw)}px`;
    tip.style.top = `${Math.max(yTop * scale - tip.offsetHeight - 12, 0)}px`;
  };
  const hide = () => {
    cross.setAttribute("visibility", "hidden"); dots.forEach((d) => d.setAttribute("visibility", "hidden")); tip.hidden = true;
  };
  const nearest = (px) => {
    const t = x0 + ((px - m.l) / iw) * (x1 - x0);
    let a = 0, b = xs.length - 1;
    while (b - a > 1) { const c = (a + b) >> 1; if (xs[c] < t) a = c; else b = c; }
    return t - xs[a] < xs[b] - t ? a : b;
  };
  hit.addEventListener("pointermove", (ev) => {
    const r = svg.getBoundingClientRect();
    show(nearest(((ev.clientX - r.left) / r.width) * W));
  });
  hit.addEventListener("pointerleave", hide);
  el.onkeydown = (ev) => {
    if (ev.key === "ArrowLeft" || ev.key === "ArrowRight") {
      ev.preventDefault(); show(idx + (ev.key === "ArrowRight" ? 1 : -1) * (ev.shiftKey ? 20 : 1));
    }
  };
  el.onfocus = () => show(idx);
  el.onblur = hide;
}
let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => {
    if (pxState.data && document.getElementById("tab-prices").classList.contains("active")) renderPrices();
    if (document.getElementById("tab-strategies").classList.contains("active")) {
      drawStrategyChart();
      if (strat.result) {
        const sel = document.querySelector(".gantt-label.selected")?.dataset.ticker;
        renderHoldingsGantt(strat.result);
        if (sel) document.querySelectorAll(".gantt-bar, .gantt-label").forEach((e) => e.classList.toggle("selected", e.dataset.ticker === sel));
      }
      drawHoldingChart();
    }
  }, 200);
});

// ---------------------------------------------------------------- strategie
const ratingBadge = (r) => (r ? `<span class="badge r-${esc(r)}">${esc(r)}</span>` : "");
const strat = { types: null, list: [], editing: null, result: null, chartData: null, running: null, selecting: null };

async function loadStrategyTypes() {
  if (!strat.types) strat.types = await api("/api/strategy-types");
  return strat.types;
}

async function openStrategies(selectId = null) {
  const listEl = document.getElementById("strat-list");
  try {
    await loadStrategyTypes();
    strat.list = await api("/api/strategies");
    renderStrategyList();
    const wanted = strat.list.find((x) => x.id === selectId);
    if (wanted && strat.pendingSelection != null) {
      const d = strat.pendingSelection;
      strat.pendingSelection = null;
      strat.selecting = wanted.id;
      openEditor(wanted);
      openSelection(wanted.id, d);
    } else if (wanted) openEditor(wanted);
    else if (!strat.list.length && !strat.editing) openEditor(null);
  } catch (e) {
    listEl.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

function typeOf(id) { return strat.types.types.find((t) => t.id === id) || strat.types.types[0]; }
const fmtYears = (v) => `${fmtNum(v, v % 1 ? 1 : 0)} ${v === 1 ? "anno" : "anni"}`;
const fmtDateIt = (s) => (s ? new Date(s + "T00:00:00").toLocaleDateString("it-IT") : "oggi");

function renderStrategyList() {
  const el = document.getElementById("strat-list");
  if (!strat.list.length) {
    el.innerHTML = `<p class="empty">Nessuna strategia salvata. Crea la prima con <strong>+ Nuova</strong>.</p>`;
    return;
  }
  // Una riga per strategia: nome e rendimento annuo; sotto, in piccolo, periodi e S&P 500
  el.innerHTML = `<ul class="strat-rows">${strat.list.map((s) => `<li>
    <button type="button" class="strat-row${strat.editing?.id === s.id ? " active" : ""}" data-sid="${s.id}"
      title="${esc(`${s.name}\n${typeOf(s.type).name}\nT1 ${fmtYears(s.t1_years)} · T2 ${fmtYears(s.t2_years)} · dal ${fmtDateIt(s.start_date)}`)}">
      <span class="sr-name">${esc(s.name)}</span>
      <span class="sr-ret">${s.last_run_id ? `${fmtPct(s.last_annual_return)} ${ratingBadge(s.last_rating)}` : '<span class="hint">–</span>'}</span>
      <span class="sr-meta">T1 ${fmtYears(s.t1_years)} · T2 ${fmtYears(s.t2_years)}${s.search ? " · ottimizzata" : ""}${s.last_run_id ? ` · S&amp;P ${fmtPct(s.last_benchmark)}` : " · non eseguita"}</span>
    </button></li>`).join("")}</ul>`;
  el.querySelectorAll("[data-sid]").forEach((b) => b.addEventListener("click", () => {
    openEditor(strat.list.find((s) => s.id === Number(b.dataset.sid)));
  }));
}

document.getElementById("strat-new").addEventListener("click", () => openEditor(null));

// Modulo di una strategia (nuova se s è null)
function openEditor(s) {
  const T = strat.types;
  const type = typeOf(s?.type || T.types[0].id);
  const lim = { ...T.limits, ...(s?.limits || {}) };
  if (strat.selecting !== s?.id) strat.selecting = null;
  strat.editing = s;
  renderStrategyList();
  const pval = (p) => (s?.params?.[p.name] ?? p.default);
  const shown = (p, v) => (p.kind === "pct" ? +(v * 100).toFixed(2) : v);
  const field = (name, label, value, attrs, help, unit) => `<label>${esc(label)}
      <span class="with-unit"><input name="${name}" type="number" value="${value}" ${attrs} required>${unit ? `<em>${esc(unit)}</em>` : ""}</span>
      ${help ? `<small>${esc(help)}</small>` : ""}</label>`;

  const ed = document.getElementById("strat-editor");
  // Riquadro richiudibile: chiuso se la strategia ha già un risultato, così il risultato si vede subito
  const open = !s?.id || !s.last_run_id;
  const summary = s?.id ? `T1 ${fmtYears(s.t1_years)} · T2 ${fmtYears(s.t2_years)} · max ${lim.max_positions} titoli ·
    pesi ${lim.weighting === "score" ? "proporzionali" : "uguali"}${s.search ? " · ottimizzata" : ""}` : "";
  ed.innerHTML = `<details class="card editor-box" ${open ? "open" : ""}>
    <summary><span><h2 style="display:inline">${s?.id ? esc(s.name) : "Nuova strategia"}</h2><span class="sum-params">${summary}</span></span>
      <span>${s?.id ? `${s.last_run_id ? `<span class="export-links" title="Composizione del portafoglio trimestre per trimestre (titoli e pesi dell'ultimo backtest)">Scarica portafoglio
          <a class="link-btn" href="/api/strategies/${s.id}/export?format=json" download>JSON</a>
          <a class="link-btn" href="/api/strategies/${s.id}/export?format=csv" download>CSV</a></span>` : ""}
        <button type="button" class="link-btn danger" id="strat-delete">Elimina</button> ` : ""}<span class="toggle">Impostazioni</span></span></summary>
    <form id="strat-form" class="editor-body">
    <div class="form-grid">
      <label class="wide">Nome<input name="name" maxlength="80" required value="${esc(s?.name || "")}" placeholder="es. Qualità e valore, 15 titoli"></label>
      <label class="wide">Tipo di strategia
        <select name="type">${T.types.map((t) => `<option value="${t.id}" ${t.id === type.id ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select>
        <small>${esc(type.description)}</small></label>
    </div>

    <h3>Periodi</h3>
    <div class="form-grid">
      ${field("t1_years", "Bilanci analizzati (T1)", s?.t1_years ?? T.defaults.t1_years, 'min="1" max="10" step="1"',
        "A ogni data x si valutano i bilanci del periodo [x − T1, x] già depositati.", "anni")}
      ${field("t2_years", "Test sui prezzi (T2)", s?.t2_years ?? T.defaults.t2_years, 'min="0.5" max="10" step="0.5"',
        "Il risultato si misura sui prezzi da x a x + T2 (ribilanciamento trimestrale).", "anni")}
      <label>Backtest dal<input name="start_date" type="date" min="2009-01-01" value="${s?.start_date || T.defaults.start_date}" required>
        <small>Prima data x. I bilanci SEC partono dal 2009.</small></label>
      <label>Backtest fino al<input name="end_date" type="date" value="${s?.end_date || ""}">
        <small>Vuoto = fino a oggi.</small></label>
    </div>

    <h3>Parametri della strategia</h3>
    <p class="hint">Per ogni parametro scegli un valore <strong>fisso</strong> oppure un intervallo <strong>da ottimizzare</strong>:
      il tool prova le combinazioni e salva nella strategia quella migliore.</p>
    ${paramRows(type, s)}
    ${searchOptions(s)}

    <h3>Limiti del portafoglio</h3>
    <div class="form-grid">
      ${field("l_max_positions", "Numero massimo di titoli", lim.max_positions, 'min="1" max="50" step="1"', "")}
      ${field("l_max_weight", "Peso massimo per titolo", +(lim.max_weight * 100).toFixed(2), 'min="1" max="100" step="1"',
        "Se i titoli scelti sono pochi, la parte restante resta in liquidità.", "%")}
      <label class="wide">Pesi dei titoli
        <select name="l_weighting">${Object.entries(T.weightings).map(([k, v]) =>
          `<option value="${k}" ${lim.weighting === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
        <small>Proporzionali: più peso ai titoli con punteggio più alto (per il giudizio del tool: rendimento atteso × qualità),
          sempre entro il peso massimo.</small></label>
      <label class="wide">Ribilanciamento trimestrale
        <select name="l_rebalance">${Object.entries(T.rebalances).map(([k, v]) =>
          `<option value="${k}" ${lim.rebalance === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
        <small>Lascia correre: i titoli ancora scelti mantengono il peso raggiunto (anche oltre il massimo); si vendono
          solo quelli usciti e i nuovi entrano con la liquidità disponibile.</small></label>
    </div>
    <label class="notes-field">Note<textarea name="notes" rows="2" maxlength="2000">${esc(s?.notes || "")}</textarea></label>

    <div class="actions">
      <button type="submit" class="primary" data-run="1" id="strat-run">Salva ed esegui backtest</button>
      <button type="submit" data-run="0">Salva</button>
      <span id="strat-msg" class="hint"></span>
    </div>
  </form></details>`;

  const form = ed.querySelector("#strat-form");
  form.elements.type.addEventListener("change", () => openEditor({ ...(collectStrategy(form)), id: s?.id }));
  form.addEventListener("submit", (e) => { e.preventDefault(); saveStrategy(form, s?.id, e.submitter?.dataset.run === "1"); });
  ed.querySelector("#strat-delete")?.addEventListener("click", (e) => { e.preventDefault(); deleteStrategy(s); });
  bindParamModes(form);
  if (s?.search && s.id && strat.running !== s.id) resumeOptimization(s.id);
  if (s?.id && (s.last_run_id || s.search)) loadLastBacktest(s.id);
  // Strategia nuova (o mai eseguita): niente risultati di altre strategie sotto il modulo
  else if (!s?.id || strat.running !== s.id) {
    strat.result = null;
    document.getElementById("strat-result").innerHTML = "";
  }
  if (!s?.id) ed.scrollIntoView({ block: "nearest" });
}

function collectStrategy(form) {
  const type = typeOf(form.elements.type.value);
  const num = (n) => Number(form.elements[n].value);
  const params = {};
  for (const p of type.params) params[p.name] = p.kind === "pct" ? num(`p_${p.name}`) / 100 : num(`p_${p.name}`);
  const T = strat.types;
  return {
    name: form.elements.name.value.trim(), type: type.id, params,
    limits: {
      // Limiti per settore e capitalizzazione e settori esclusi non sono più nel modulo: valori del tool (nessun limite)
      max_positions: num("l_max_positions"), max_weight: num("l_max_weight") / 100,
      max_per_sector: T.limits.max_per_sector, min_market_cap: T.limits.min_market_cap, exclude_sectors: [],
      weighting: form.elements.l_weighting.value, rebalance: form.elements.l_rebalance.value,
    },
    t1_years: num("t1_years"), t2_years: num("t2_years"),
    start_date: form.elements.start_date.value, end_date: form.elements.end_date.value || null,
    cost: T.defaults.cost, notes: form.elements.notes.value.trim() || null,
    search: collectSearch(form, type),
  };
}

async function saveStrategy(form, sid, run) {
  const msg = document.getElementById("strat-msg");
  const buttons = form.querySelectorAll("button");
  buttons.forEach((b) => (b.disabled = true));
  msg.textContent = "Salvataggio…";
  try {
    const body = collectStrategy(form);
    const saved = await api(sid ? `/api/strategies/${sid}` : "/api/strategies", body, sid ? "PUT" : "POST");
    strat.editing = saved;
    strat.list = await api("/api/strategies");
    renderStrategyList();
    msg.textContent = "Salvata ✓";
    if (run) {
      openEditor(strat.list.find((x) => x.id === saved.id) || saved);
      await runStrategy(saved.id);
      if (!saved.search) openEditor(strat.list.find((x) => x.id === saved.id) || saved);
      strat.list = await api("/api/strategies");
      renderStrategyList();
    } else {
      openEditor(strat.list.find((x) => x.id === saved.id) || saved);
    }
  } catch (e) {
    msg.textContent = "";
    document.getElementById("strat-result").innerHTML = `<div class="error">${esc(e.message)}</div>`;
  } finally {
    buttons.forEach((b) => (b.disabled = false));
  }
}

async function deleteStrategy(s) {
  if (!confirm(`Eliminare la strategia "${s.name}" e i suoi backtest?`)) return;
  try {
    await api(`/api/strategies/${s.id}`, null, "DELETE");
    strat.editing = null;
    document.getElementById("strat-editor").innerHTML = `<p class="empty-main">Scegli una strategia dall'elenco o creane una nuova.</p>`;
    document.getElementById("strat-result").innerHTML = "";
    await openStrategies();
  } catch (e) {
    document.getElementById("strat-result").innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

async function loadLastBacktest(sid) {
  const out = document.getElementById("strat-result");
  if (strat.running === sid || strat.selecting === sid) return;
  const [r, opts] = await Promise.all([
    api(`/api/strategies/${sid}/backtest`).catch(() => null),
    api(`/api/strategies/${sid}/optimizations`).catch(() => []),
  ]);
  if (strat.running === sid || strat.selecting === sid || strat.editing?.id !== sid) return;
  // Ultima ottimizzazione completata senza combinazioni conformi, più recente dell'ultimo backtest
  const last = opts.find((x) => x.status === "completata");
  let failed = null;
  if (last && last.robust === false && (!r || new Date(last.finished_at) > new Date(r.created_at))) {
    failed = await api(`/api/optimizations/${last.id}`).catch(() => null);
    if (strat.running === sid || strat.editing?.id !== sid) return;
  }
  if (r) renderBacktest(r); else out.innerHTML = "";
  if (failed?.result) {
    out.insertAdjacentHTML("afterbegin", conformityFailure(failed, !!r));
    bindOptimizationDetails(out, failed);
  }
}

// Riquadro quando nessuna combinazione provata supera il test di conformità
function conformityFailure(o, hasPrevious) {
  const r = o.result, rules = r.conformity_rules || {};
  const c = r.best?.conformity || {};
  return `<div class="card opt-fail">
    <h2>Nessuna combinazione supera il test di conformità</h2>
    <p>Su ${nf(0).format(r.evaluated)} combinazioni provate, nessuna ha in verifica un risultato vicino a quello in addestramento
      (scarto massimo ${fmtNum((rules.max_gap ?? 0.03) * 100, 1)} punti) e almeno il ${fmtPct(rules.min_good_share ?? 0.7, 0)}
      delle finestre di verifica con rendimento almeno "buono" (≥ ${fmtPct(rules.good_return ?? 0.1, 0)}).
      <strong>I parametri della strategia non sono stati modificati.</strong></p>
    <p class="hint">La migliore in addestramento: ${conformityText(c)}.
      ${hasPrevious ? "Sotto resta il backtest precedente." : ""} Puoi allargare gli intervalli, cambiare criterio oppure rendere il test meno severo.</p>
  </div>${optimizationDetails(o)}`;
}

function conformityText(c) {
  if (!c || c.passed === undefined) return "–";
  if (c.reason) return esc(c.reason);
  const mark = (ok) => (ok ? '<span class="pos">✓</span>' : '<span class="neg">✗</span>');
  return `${mark(c.gap_ok)} addestramento ${fmtPct(c.train_value)} → verifica ${fmtPct(c.test_value)}
    (scarto ${c.gap == null ? "–" : fmtNum(c.gap * 100, 1)} punti) · ${mark(c.share_ok)} finestre di verifica almeno "buono": ${fmtPct(c.good_share, 0)}`;
}

// Riaprendo una strategia con un'ottimizzazione ancora in corso, se ne segue l'avanzamento
async function resumeOptimization(sid) {
  const list = await api(`/api/strategies/${sid}/optimizations`).catch(() => []);
  if (list.length && OPT_RUNNING.includes(list[0].status) && strat.editing?.id === sid) followOptimization(list[0].id, sid);
}

function renderBacktest(r) {
  strat.result = r;
  const out = document.getElementById("strat-result");
  const o = r.optimization;
  const m = r.metrics, c = r.config;
  const t2 = fmtYears(c.t2_years);
  const kpi = (lbl, val, sub = "") => `<div class="kpi"><div class="lbl">${lbl}</div><div class="val">${val}</div>${sub ? `<div class="sub">${sub}</div>` : ""}</div>`;

  out.innerHTML = `${o ? optimizationSummary(o) : ""}<div class="card">
    <div class="company-head"><div><h2>Risultato del backtest${o ? " con i parametri scelti" : ""}</h2>
      <div class="sub">${fmtDateIt(c.start)} → ${fmtDateIt(c.end)} · T1 ${fmtYears(c.t1_years)} · T2 ${t2} ·
        ribilanciamento ${(r.limits || c.limits || {}).rebalance === "let_run" ? "trimestrale (lascia correre)" : "trimestrale completo"} ·
        pesi ${(r.limits || c.limits || {}).weighting === "score" ? "proporzionali al punteggio" : "uguali"} · eseguito il ${new Date(r.created_at || Date.now()).toLocaleString("it-IT")}</div></div>
      <div style="text-align:right">${ratingBadge(m.rating ? m.rating : "")}</div></div>
    <div class="kpis">
      ${kpi("Rendimento annuo", `<span class="${cls(m.annual_return)}">${fmtPct(m.annual_return)}</span>`, ratingBadge(m.rating))}
      ${kpi("S&amp;P 500 (SPY)", fmtPct(m.benchmark_annual_return), `differenza ${fmtSigned(m.annual_return - m.benchmark_annual_return)}`)}
      ${kpi("Titoli in media", fmtNum(m.avg_positions, 1), `investito ${fmtPct(m.avg_invested, 0)}`)}
    </div>
  </div>
  <div class="card">
    <h2>Valore di 100 investiti</h2>
    <div class="legend"><span><i class="key s-main"></i>Strategia</span><span><i class="key s-bench"></i>S&amp;P 500 (SPY)</span>
      ${c.split_date ? `<span><i class="key split-key"></i>inizio della verifica (${fmtDateIt(c.split_date)})</span>` : ""}</div>
    <div class="chart" id="strat-chart" tabindex="0" aria-label="Valore del portafoglio della strategia e dell'S&P 500; usa le frecce per scorrere i trimestri"></div>
  </div>
  <div class="card">
    <h2>Titoli in portafoglio</h2>
    <p class="hint">Ogni barra è un periodo di detenzione; il colore indica il rendimento del periodo e il numero a destra
      il rendimento complessivo del titolo. Clicca su una barra o su un titolo per vederne il prezzo.</p>
    <div class="legend gantt-legend">
      <span><i class="swatch g-neg2"></i>oltre −25%</span><span><i class="swatch g-neg1"></i>da −25% a 0</span>
      <span><i class="swatch g-pos1"></i>da 0 a +25%</span><span><i class="swatch g-pos2"></i>oltre +25%</span></div>
    <div id="gantt" class="gantt"></div>
    <div id="holding-detail"></div>
    <p class="hint">${fmtNum(c.tickers, 0)} aziende con dati (componenti dell'S&amp;P 500 nel periodo, comprese ${"le uscite dall'indice disponibili"}).
      I titoli del passato possono oggi avere un altro nome o non essere più quotati.</p>
  </div>
  <div class="card">
    <h2>Dettaglio trimestre per trimestre</h2>
    <p class="hint">Composizione del portafoglio e operazioni di ribilanciamento all'inizio di ogni trimestre.</p>
    <div id="ledger"></div>
  </div>${o ? optimizationDetails(o) : ""}`;
  if (o) bindOptimizationDetails(out, o);
  drawStrategyChart();
  renderHoldingsGantt(r);
  renderLedger(null);
  if (strat.pendingHolding) { showHolding(strat.pendingHolding); strat.pendingHolding = null; }
}

function fmtSigned(v, d = 1) {
  if (v == null || !isFinite(v)) return "–";
  return (v > 0 ? "+" : "") + fmtPct(v, d);
}

function drawStrategyChart() {
  const r = strat.result, el = document.getElementById("strat-chart");
  if (!r || !el) return;
  // curva del valore: 100 all'inizio, poi composizione dei rendimenti trimestrali
  const qs = r.quarters;
  let a = 100, b = 100;
  const main = [{ date: qs[0].date, v: 100 }], bench = [{ date: qs[0].date, v: 100 }];
  qs.forEach((q, i) => {
    a *= 1 + q.return; b = q.benchmark == null || b == null ? null : b * (1 + q.benchmark);
    const next = qs[i + 1]?.date || nextQuarter(q.date);
    main.push({ date: next, v: a }); bench.push({ date: next, v: b });
  });
  drawLineChart(el, [{ label: "Strategia", pts: main, cls: "s-main" }, { label: "S&P 500 (SPY)", pts: bench, cls: "s-bench" }],
    { log: false, fmtV: (v) => nf(0).format(v), fmtDate: (s) => fmtDateIt(s),
      markers: r.config?.split_date ? [{ date: r.config.split_date, label: "verifica →" }] : [] });
}

function nextQuarter(iso) {
  let [y, m] = iso.split("-").map(Number);
  m += 3;
  if (m > 12) { m -= 12; y += 1; }
  return `${y}-${String(m).padStart(2, "0")}-01`;
}

// ---------------------------------------------------------------- titoli in portafoglio (Gantt)
// Periodi di detenzione continuativi per titolo, ricavati dai trimestri del backtest
function holdingSpans(quarters) {
  const spans = {}, open = {};
  quarters.forEach((q, i) => {
    const end = quarters[i + 1]?.date || nextQuarter(q.date);
    const held = new Set();
    for (const h of q.holdings) {
      held.add(h.ticker);
      let sp = open[h.ticker];
      if (!sp) {
        sp = open[h.ticker] = { ticker: h.ticker, from: q.date, to: end, growth: 1, quarters: 0, weight: 0 };
        (spans[h.ticker] ||= []).push(sp);
      }
      sp.to = end; sp.growth *= 1 + h.return; sp.quarters += 1; sp.weight += h.weight;
    }
    for (const t of Object.keys(open)) if (!held.has(t)) delete open[t];
  });
  for (const list of Object.values(spans)) for (const sp of list) finishSpan(sp);
  return spans;
}
function finishSpan(sp) {
  sp.total = sp.growth - 1;
  // sotto l'anno il rendimento annualizzato è fuorviante (un trimestre a -50% diventerebbe -94%/anno)
  sp.annual = sp.quarters < 4 ? null : sp.growth > 0 ? sp.growth ** (4 / sp.quarters) - 1 : -1;
  sp.avgWeight = sp.weight / sp.quarters;
  return sp;
}
const fmtAnnual = (v) => (v == null ? "meno di un anno" : fmtSigned(v));
// Colore per il rendimento del periodo: blu (guadagno) / rosso (perdita), più intenso oltre ±25%
function spanClass(total) {
  if (total >= 0.25) return "g-pos2";
  if (total >= 0) return "g-pos1";
  if (total > -0.25) return "g-neg1";
  return "g-neg2";
}

function renderHoldingsGantt(r) {
  const spans = holdingSpans(r.quarters);
  const rows = Object.entries(spans).sort((a, b) => a[1][0].from.localeCompare(b[1][0].from) || a[0].localeCompare(b[0]));
  const box = document.getElementById("gantt");
  if (!rows.length) { box.innerHTML = `<p class="hint">Nessun titolo acquistato nel periodo.</p>`; return; }
  strat.spans = spans;
  const NS = "http://www.w3.org/2000/svg";
  const W = Math.max(box.clientWidth, 320), LBL = W > 700 ? 230 : 64, R = 56, ROW = 22, BAR = 14;
  const maxName = Math.floor((LBL - 70) / 6.2);
  const iw = W - LBL - R;
  const t = (s) => new Date(s + "T00:00:00").getTime();
  const x0 = t(r.quarters[0].date), x1 = t(nextQuarter(r.quarters[r.quarters.length - 1].date));
  const X = (s) => LBL + ((t(s) - x0) / (x1 - x0)) * iw;
  const mk = (tag, attrs, parent) => {
    const e = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v);
    parent?.appendChild(e); return e;
  };
  const years = [];
  for (let y = new Date(x0).getFullYear() + 1; t(`${y}-01-01`) < x1; y++) years.push(y);
  const step = Math.ceil(years.length / Math.max(2, Math.floor(iw / 48)));

  // asse degli anni (fisso sopra l'area che scorre)
  const axis = mk("svg", { viewBox: `0 0 ${W} 22`, width: W, height: 22, class: "gantt-axis" });
  years.forEach((y, i) => {
    if (i % step) return;
    mk("text", { x: X(`${y}-01-01`), y: 15, "text-anchor": "middle", class: "axis" }, axis).textContent = y;
  });

  const H = rows.length * ROW + 6;
  const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, width: W, height: H, role: "list", "aria-label": "Titoli in portafoglio nel tempo" });
  years.forEach((y) => mk("line", { x1: X(`${y}-01-01`), x2: X(`${y}-01-01`), y1: 0, y2: H, class: "grid" }, svg));
  rows.forEach(([ticker, list], i) => {
    const y = i * ROW + 4;
    if (i % 2) mk("rect", { x: 0, y: y - 4, width: W, height: ROW, class: "gantt-stripe" }, svg);
    const lbl = mk("text", { x: 4, y: y + BAR - 3, class: "gantt-label", "data-ticker": ticker }, svg);
    mk("tspan", { class: "gl-ticker" }, lbl).textContent = ticker;
    const name = companyName(ticker);
    if (LBL > 100 && name) {
      mk("tspan", { x: 58, class: "gl-name" }, lbl).textContent = name.length > maxName ? name.slice(0, maxName - 1) + "…" : name;
      mk("title", {}, lbl).textContent = `${ticker} – ${name}`;
    }
    for (const sp of list) {
      const xa = X(sp.from), xb = Math.max(X(sp.to), xa + 3);
      const g = mk("g", { class: "gantt-bar", tabindex: 0, role: "listitem", "data-ticker": ticker,
        "aria-label": `${ticker}: dal ${fmtDateIt(sp.from)} al ${fmtDateIt(sp.to)}, rendimento totale ${fmtSigned(sp.total)}, annuo ${fmtAnnual(sp.annual)}` }, svg);
      mk("rect", { x: xa, y: y - 3, width: xb - xa, height: BAR + 6, fill: "transparent" }, g);  // area di clic più ampia
      mk("rect", { x: xa + 1, y, width: Math.max(xb - xa - 2, 2), height: BAR, rx: 3, class: spanClass(sp.total) }, g);
      g.__span = sp;
    }
    const last = list[list.length - 1];
    const tot = list.reduce((acc, sp) => acc * sp.growth, 1) - 1;
    mk("text", { x: Math.min(X(last.to) + 6, W - R + 6), y: y + BAR - 3, class: "gantt-value" }, svg).textContent = fmtSigned(tot, 0);
  });

  const scroller = document.createElement("div");
  scroller.className = "gantt-scroll";
  scroller.appendChild(svg);
  const tip = document.createElement("div");
  tip.className = "chart-tip"; tip.hidden = true;
  box.replaceChildren(axis, scroller, tip);

  const showTip = (g, ev) => {
    const sp = g.__span;
    tip.replaceChildren();
    const head = document.createElement("strong"); head.textContent = `${sp.ticker} ${fmtSigned(sp.total)}`;
    const nm = document.createElement("span"); nm.textContent = companyName(sp.ticker);
    const l1 = document.createElement("span"); l1.textContent = `annuo ${fmtAnnual(sp.annual)} · peso medio ${fmtPct(sp.avgWeight, 0)}`;
    const l2 = document.createElement("span"); l2.className = "tip-date";
    l2.textContent = `dal ${fmtDateIt(sp.from)} al ${fmtDateIt(sp.to)} · ${sp.quarters} ${sp.quarters === 1 ? "trimestre" : "trimestri"}`;
    tip.append(head, nm, l1, l2);
    tip.hidden = false;
    const bb = box.getBoundingClientRect(), rb = g.getBoundingClientRect();
    const left = (ev?.clientX ?? rb.left + rb.width / 2) - bb.left;
    tip.style.left = `${Math.min(Math.max(left - tip.offsetWidth / 2, 0), box.clientWidth - tip.offsetWidth)}px`;
    tip.style.top = `${rb.top - bb.top - tip.offsetHeight - 6}px`;
  };
  svg.querySelectorAll(".gantt-bar").forEach((g) => {
    g.addEventListener("pointermove", (ev) => showTip(g, ev));
    g.addEventListener("pointerleave", () => (tip.hidden = true));
    g.addEventListener("focus", () => showTip(g));
    g.addEventListener("blur", () => (tip.hidden = true));
    g.addEventListener("click", () => showHolding(g.dataset.ticker));
    g.addEventListener("keydown", (ev) => { if (ev.key === "Enter" || ev.key === " ") { ev.preventDefault(); showHolding(g.dataset.ticker); } });
  });
  svg.querySelectorAll(".gantt-label").forEach((l) => l.addEventListener("click", () => showHolding(l.dataset.ticker)));
}

async function showHolding(ticker) {
  const list = strat.spans?.[ticker];
  const out = document.getElementById("holding-detail");
  if (!list || !out) return;
  document.querySelectorAll(".gantt-bar, .gantt-label").forEach((e) => e.classList.toggle("selected", e.dataset.ticker === ticker));
  const from = list[0].from, to = list[list.length - 1].to;
  const growth = list.reduce((acc, sp) => acc * sp.growth, 1);
  const quarters = list.reduce((acc, sp) => acc + sp.quarters, 0);
  const total = finishSpan({ growth, quarters, weight: list.reduce((a, sp) => a + sp.weight, 0) });
  const years = (new Date(to) - new Date(from)) / (365.25 * 864e5);
  out.innerHTML = `<div class="loading">Caricamento dei prezzi di ${esc(ticker)}…</div>`;
  out.scrollIntoView({ behavior: "smooth", block: "nearest" });
  let px;
  try {
    const params = new URLSearchParams({ start: from, end: to, interval: years > 4 ? "1wk" : "1d" });
    px = await api(`/api/prices/${encodeURIComponent(ticker)}?${params}`);
  } catch (e) {
    out.innerHTML = `<div class="error">${esc(e.message)}</div>`;
    return;
  }
  const pts = px.prices.filter((p) => p.adj_close != null).map((p) => ({ date: p.date, v: p.adj_close }));
  out.innerHTML = `<div class="holding-card">
    <div class="company-head"><div><h3>${esc(px.name || ticker)} <span class="hint">(${esc(ticker)})</span></h3>
      <div class="sub">In portafoglio dal ${fmtDateIt(from)} al ${fmtDateIt(to)} · ${quarters} trimestri${list.length > 1 ? ` in ${list.length} periodi` : ""}</div></div>
      <button type="button" class="link-btn" id="holding-close">Chiudi</button></div>
    <div class="kpis">
      <div class="kpi"><div class="lbl">Rendimento totale</div><div class="val ${cls(total.total)}">${fmtSigned(total.total)}</div><div class="sub">dividendi inclusi</div></div>
      <div class="kpi"><div class="lbl">Rendimento annuo</div><div class="val ${cls(total.annual)}">${total.annual == null ? "–" : fmtSigned(total.annual)}</div>${total.annual == null ? '<div class="sub">meno di un anno</div>' : ratingBadge(rateReturn(total.annual))}</div>
      <div class="kpi"><div class="lbl">Peso medio in portafoglio</div><div class="val">${fmtPct(total.avgWeight, 0)}</div></div>
    </div>
    ${list.length > 1 ? `<div class="table-wrap"><table><thead><tr><th>Periodo</th><th class="num">Trimestri</th><th class="num">Totale</th><th class="num">Annuo</th></tr></thead>
      <tbody>${list.map((sp) => `<tr><td>${fmtDateIt(sp.from)} → ${fmtDateIt(sp.to)}</td><td class="num">${sp.quarters}</td>
        <td class="num ${cls(sp.total)}">${fmtSigned(sp.total)}</td><td class="num">${sp.annual == null ? '<span class="hint">&lt; 1 anno</span>' : fmtSigned(sp.annual)}</td></tr>`).join("")}</tbody></table></div>` : ""}
    <div class="legend"><span><i class="key"></i>Prezzo rettificato per dividendi e split (${esc(px.currency || "USD")})</span>
      ${list.length > 1 ? `<span><i class="key band-key"></i>Periodi in portafoglio</span>` : ""}</div>
    ${pts.length ? `<div class="chart" id="holding-chart" tabindex="0" aria-label="Prezzo di ${esc(ticker)} nel periodo di detenzione"></div>`
      : `<p class="hint">Prezzi non disponibili per questo periodo.</p>`}
    <p class="hint">Rendimenti calcolati come nel backtest: prezzo di inizio e fine trimestre, dividendi reinvestiti, senza costi di transazione.</p>
  </div>`;
  out.querySelector("#holding-close").addEventListener("click", () => {
    out.innerHTML = "";
    document.querySelectorAll(".gantt-bar, .gantt-label").forEach((e) => e.classList.remove("selected"));
  });
  if (pts.length) {
    strat.holdingChart = { pts, bands: list.length > 1 ? list.map((sp) => ({ from: sp.from, to: sp.to })) : [], cur: px.currency };
    drawHoldingChart();
  }
}

function drawHoldingChart() {
  const el = document.getElementById("holding-chart"), h = strat.holdingChart;
  if (!el || !h) return;
  drawLineChart(el, [{ label: "Prezzo rettificato", pts: h.pts }],
    { log: false, fmtV: (v) => fmtMoney(v, h.cur), fmtDate: (s) => fmtDateIt(s), bands: h.bands, height: 260 });
}

function rateReturn(v) {
  if (v == null || !isFinite(v)) return null;
  return v >= 0.20 ? "eccellente" : v >= 0.15 ? "ottimo" : v >= 0.10 ? "buono" : "scarso";
}

// ---------------------------------------------------------------- dettaglio trimestre per trimestre
// Ricostruisce, per ogni trimestre, pesi prima/dopo il ribilanciamento, operazioni e valori in denaro.
// I risultati sono proporzionali al capitale (nessun lotto minimo), quindi basta scalare.
function quarterLedger(r, capital) {
  const cost = r.config?.cost ?? 0.001;
  const cashQ = (1 + (r.config?.cash_return ?? 0)) ** 0.25 - 1;
  const out = [];
  let value = capital, prevEnd = {};
  for (const q of r.quarters) {
    const after = Object.fromEntries(q.holdings.map((h) => [h.ticker, h]));
    const tickers = [...new Set([...Object.keys(prevEnd), ...Object.keys(after)])];
    const investedBefore = Object.values(prevEnd).reduce((a, b) => a + b, 0);
    const gross = q.holdings.reduce((a, h) => a + h.weight * h.return, 0) + (1 - q.invested) * cashQ;
    const rows = tickers.map((t) => {
      const before = prevEnd[t] || 0, h = after[t], w = h ? h.weight : 0;
      const diff = w - before;
      let action = "Mantieni";
      if (!before && w) action = "Compra";
      else if (before && !w) action = "Vendi tutto";
      else if (diff > 0.0005) action = "Aumenta";
      else if (diff < -0.0005) action = "Riduci";
      return {
        ticker: t, action, before, after: w, ret: h ? h.return : null,
        valueBefore: before * value, trade: diff * value, valueAfter: w * value,
        valueEnd: h ? w * value * (1 + h.return) : 0,
      };
    });
    const order = { "Compra": 0, "Aumenta": 1, "Mantieni": 2, "Riduci": 3, "Vendi tutto": 4 };
    rows.sort((a, b) => order[a.action] - order[b.action] || b.after - a.after || b.before - a.before);
    const end = value * (1 + q.return);
    out.push({
      q, rows, valueStart: value, valueEnd: end, costs: q.turnover * cost * value,
      cashBefore: Math.max(0, 1 - investedBefore) * value, cashAfter: Math.max(0, 1 - q.invested) * value,
      cashEnd: Math.max(0, 1 - q.invested) * value * (1 + cashQ),
    });
    prevEnd = gross > -1 ? Object.fromEntries(q.holdings.map((h) => [h.ticker, h.weight * (1 + h.return) / (1 + gross)])) : {};
    value = end;
  }
  return out;
}

const companyName = (t) => strat.result?.names?.[t] || "";
const fmtUsd = (v) => (v == null || !isFinite(v) ? "–" : `${nf(0).format(v)} $`);
const fmtUsdSigned = (v) => (v == null || !isFinite(v) || Math.abs(v) < 0.5 ? "–" : `${v > 0 ? "+" : "−"}${nf(0).format(Math.abs(v))} $`);

function loadCapital() {
  try { return Number(localStorage.getItem("vit-bt-capital")) || 10000; } catch { return 10000; }
}

function renderLedger(idx) {
  const r = strat.result, box = document.getElementById("ledger");
  if (!r || !box) return;
  const capital = strat.capital ?? (strat.capital = loadCapital());
  const ledger = quarterLedger(r, capital);
  if (idx == null || idx < 0 || idx >= ledger.length) idx = ledger.length - 1;
  strat.ledgerIdx = idx;
  const L = ledger[idx], q = L.q;
  const pct = (v) => (Math.abs(v || 0) < 0.0005 ? "–" : fmtPct(v, 1));  // arrotondamenti: -0,0% -> "–"
  box.innerHTML = `
    <div class="ledger-tools">
      <label>Capitale iniziale <span class="with-unit"><input id="ledger-capital" type="number" min="100" step="1000" value="${capital}"><em>USD</em></span></label>
      <div class="ledger-nav">
        <button type="button" id="ledger-prev" ${idx === 0 ? "disabled" : ""} aria-label="Trimestre precedente">◀</button>
        <select id="ledger-q">${ledger.map((x, i) => `<option value="${i}" ${i === idx ? "selected" : ""}>${quarterLabel(x.q.date)}</option>`).join("")}</select>
        <button type="button" id="ledger-next" ${idx === ledger.length - 1 ? "disabled" : ""} aria-label="Trimestre successivo">▶</button>
        <button type="button" class="primary" id="ledger-why" title="Imbuto delle condizioni e classifica di tutti i titoli a questa data">Perché questi titoli?</button>
      </div>
    </div>
    <div class="ledger-summary">
      <span>Valore a inizio trimestre <strong>${fmtUsd(L.valueStart)}</strong></span>
      <span>Rendimento <strong class="${cls(q.return)}">${fmtSigned(q.return)}</strong> <span class="hint">(S&amp;P 500 ${fmtSigned(q.benchmark)})</span></span>
      <span>Costi <strong>${fmtUsd(L.costs)}</strong></span>
      <span>Valore a fine trimestre <strong>${fmtUsd(L.valueEnd)}</strong></span>
    </div>
    <div class="table-wrap"><table class="ledger">
      <thead><tr><th>Titolo</th><th>Azione</th><th class="num">Peso prima</th><th class="num">Peso dopo</th>
        <th class="num">Valore prima</th><th class="num">Compra / vendi</th><th class="num">Valore dopo</th>
        <th class="num">Rend. nel trimestre</th><th class="num">Valore a fine trim.</th></tr></thead>
      <tbody>${L.rows.map((x) => `<tr>
        <td><button type="button" class="ticker-link" data-ticker="${esc(x.ticker)}">${esc(x.ticker)}</button>
          <span class="co-name" title="${esc(companyName(x.ticker))}">${esc(companyName(x.ticker))}</span></td>
        <td><span class="act act-${x.action.split(" ")[0].toLowerCase()}">${x.action}</span></td>
        <td class="num">${pct(x.before)}</td><td class="num"><strong>${pct(x.after)}</strong></td>
        <td class="num">${x.before ? fmtUsd(x.valueBefore) : "–"}</td>
        <td class="num">${fmtUsdSigned(x.trade)}</td>
        <td class="num">${x.after ? fmtUsd(x.valueAfter) : "–"}</td>
        <td class="num ${cls(x.ret)}">${x.ret == null ? "–" : fmtSigned(x.ret)}</td>
        <td class="num">${x.after ? fmtUsd(x.valueEnd) : "–"}</td></tr>`).join("")}
      <tr class="cash-row"><td>Liquidità</td><td></td><td class="num">${pct(L.cashBefore / L.valueStart)}</td>
        <td class="num"><strong>${pct(1 - q.invested)}</strong></td><td class="num">${L.cashBefore >= 0.5 ? fmtUsd(L.cashBefore) : "–"}</td>
        <td class="num">${fmtUsdSigned(L.cashAfter - L.cashBefore)}</td><td class="num">${L.cashAfter >= 0.5 ? fmtUsd(L.cashAfter) : "–"}</td>
        <td class="num"></td><td class="num">${L.cashEnd >= 0.5 ? fmtUsd(L.cashEnd) : "–"}</td></tr>
      </tbody>
      <tfoot><tr><td>Totale</td><td></td><td class="num">100%</td><td class="num">100%</td><td class="num">${fmtUsd(L.valueStart)}</td>
        <td class="num">costi ${fmtUsd(L.costs)}</td><td class="num">${fmtUsd(L.valueStart)}</td>
        <td class="num ${cls(q.return)}">${fmtSigned(q.return)}</td><td class="num"><strong>${fmtUsd(L.valueEnd)}</strong></td></tr></tfoot>
    </table></div>
    <p class="hint">Peso prima: peso raggiunto a fine trimestre precedente, dopo il movimento dei prezzi. Peso dopo: peso deciso
      dalla strategia a inizio trimestre. Il valore a fine trimestre è al lordo dei costi, che sono sottratti nel totale.
      Importi teorici: nessun lotto minimo di acquisto.</p>`;

  box.querySelector("#ledger-q").addEventListener("change", (e) => renderLedger(Number(e.target.value)));
  box.querySelector("#ledger-prev").addEventListener("click", () => renderLedger(idx - 1));
  box.querySelector("#ledger-next").addEventListener("click", () => renderLedger(idx + 1));
  box.querySelector("#ledger-why").addEventListener("click", () => {
    if (strat.editing?.id) location.hash = `strategie/${strat.editing.id}/selezione/${q.date}`;
  });
  box.querySelector("#ledger-capital").addEventListener("change", (e) => {
    const v = Number(e.target.value);
    if (v > 0) {
      strat.capital = v;
      try { localStorage.setItem("vit-bt-capital", String(v)); } catch { /* ignora */ }
      renderLedger(idx);
    }
  });
  box.querySelectorAll(".ticker-link").forEach((b) => b.addEventListener("click", () => showHolding(b.dataset.ticker)));
}

function quarterLabel(iso) {
  const [y, m] = iso.split("-").map(Number);
  return `${Math.floor((m - 1) / 3) + 1}° trimestre ${y}`;
}

// ---------------------------------------------------------------- ottimizzazione dei parametri
const opt = { poll: null, previewTimer: null, objectives: null };
const OPT_OBJECTIVES = {
  window_median: "Rendimento annuo mediano delle finestre T2", annual_return: "Rendimento annuo sull'intero periodo",
  beat_pct: "Quota di finestre che battono l'S&P 500", calmar: "Rendimento annuo / perdita massima (rischio)",
};
const OPT_RUNNING = ["in attesa", "preparazione", "in corso", "backtest finale"];

// Righe dei parametri nel modulo: valore fisso oppure intervallo da ottimizzare
function paramRows(type, s) {
  const ranges = s?.search?.ranges || {};
  const shown = (p, v) => (p.kind === "pct" ? +(v * 100).toFixed(4) : v);
  const u = (p) => (p.kind === "pct" ? "<em>%</em>" : "");
  return `<div class="table-wrap"><table class="param-table">
    <thead><tr><th>Parametro</th><th>Modalità</th><th>Valore</th><th>Da</th><th>A</th><th>Passo</th><th class="num">Valori</th></tr></thead>
    <tbody>${type.params.map((p) => {
      const r = ranges[p.name], on = !!r;
      return `<tr data-param="${p.name}" data-kind="${p.kind}" class="${on ? "optimizing" : ""}">
        <td><span class="p-label">${esc(p.label)}</span>${p.help ? `<small>${esc(p.help)}</small>` : ""}</td>
        <td><select name="mode_${p.name}" aria-label="Modalità di ${esc(p.label)}">
          <option value="fixed" ${on ? "" : "selected"}>Fisso</option><option value="opt" ${on ? "selected" : ""}>Da ottimizzare</option></select></td>
        <td class="fixed-cell"><span class="with-unit"><input type="number" step="any" name="p_${p.name}" value="${shown(p, s?.params?.[p.name] ?? p.default)}">${u(p)}</span></td>
        <td class="range-cell"><span class="with-unit"><input type="number" step="any" name="min_${p.name}" value="${shown(p, r?.min ?? p.low)}">${u(p)}</span></td>
        <td class="range-cell"><span class="with-unit"><input type="number" step="any" name="max_${p.name}" value="${shown(p, r?.max ?? p.high)}">${u(p)}</span></td>
        <td class="range-cell"><span class="with-unit"><input type="number" step="any" min="0" name="step_${p.name}" value="${shown(p, r?.step ?? p.step)}">${u(p)}</span></td>
        <td class="num" data-count="${p.name}">${on ? "…" : "1"}</td></tr>`;
    }).join("")}</tbody></table></div>`;
}

function searchOptions(s) {
  const se = s?.search || {};
  return `<div id="opt-box" class="opt-box">
    <div class="form-grid opt-options">
      <label>Criterio di scelta<select name="objective">${Object.entries(opt.objectives || OPT_OBJECTIVES).map(([k, v]) =>
        `<option value="${k}" ${(se.objective || "window_median") === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select>
        <small>Calcolato solo sul periodo di addestramento.</small></label>
      <label>Periodo di addestramento<span class="with-unit"><input type="number" name="train" value="${Math.round((se.train_fraction ?? 0.7) * 100)}" min="30" max="90" step="5"><em>%</em></span>
        <small>La parte iniziale del periodo; il resto è la verifica, mai usata per scegliere.</small></label>
      <label>Combinazioni massime<input type="number" name="max_evals" value="${se.max_evals ?? 200}" min="10" max="2000" step="10">
        <small>Oltre questo numero si prova un campione casuale, poi si affina intorno alle migliori.</small></label>
    </div>
    <h4>Test di conformità sul periodo di verifica</h4>
    <p class="hint">Si scorre la classifica dell'addestramento e si sceglie la prima combinazione che supera entrambe le condizioni;
      se nessuna le supera, i parametri della strategia restano invariati.</p>
    <div class="form-grid opt-options">
      <label>Scarto massimo<span class="with-unit"><input type="number" name="max_gap" value="${+((se.max_gap ?? 0.03) * 100).toFixed(1)}" min="0" max="50" step="0.5"><em>punti</em></span>
        <small>(a) La mediana delle finestre in verifica non può essere più bassa di quella in addestramento di oltre questi punti percentuali.</small></label>
      <label>Finestre di verifica almeno "buono"<span class="with-unit"><input type="number" name="min_good_share" value="${Math.round((se.min_good_share ?? 0.7) * 100)}" min="0" max="100" step="5"><em>%</em></span>
        <small>(b) Quota minima delle finestre di verifica con rendimento annuo ≥ 10%.</small></label>
    </div>
    <p id="opt-preview" class="opt-preview hint"></p>
  </div>`;
}

function bindParamModes(form) {
  const sync = () => {
    let any = false;
    form.querySelectorAll("tr[data-param]").forEach((tr) => {
      const on = form.elements[`mode_${tr.dataset.param}`].value === "opt";
      tr.classList.toggle("optimizing", on);
      any ||= on;
    });
    form.querySelector("#opt-box").hidden = !any;
    form.querySelector("#strat-run").textContent = any ? "Ottimizza ed esegui backtest" : "Salva ed esegui backtest";
    schedulePreview(form);
  };
  form.addEventListener("change", (e) => { if (e.target.name?.startsWith("mode_")) sync(); });
  form.addEventListener("input", () => schedulePreview(form));
  sync();
}

function collectSearch(form, type) {
  const ranges = {};
  for (const p of type.params) {
    if (form.elements[`mode_${p.name}`]?.value !== "opt") continue;
    const k = p.kind === "pct" ? 100 : 1, n = (f) => Number(form.elements[`${f}_${p.name}`].value) / k;
    ranges[p.name] = { min: n("min"), max: n("max"), step: n("step") };
  }
  if (!Object.keys(ranges).length) return null;
  return { ranges, objective: form.elements.objective.value, train_fraction: Number(form.elements.train.value) / 100,
           max_evals: Number(form.elements.max_evals.value),
           max_gap: Number(form.elements.max_gap.value) / 100, min_good_share: Number(form.elements.min_good_share.value) / 100 };
}

function schedulePreview(form) {
  clearTimeout(opt.previewTimer);
  opt.previewTimer = setTimeout(() => updatePreview(form), 300);
}

async function updatePreview(form) {
  const out = form.querySelector("#opt-preview");
  if (!out || form.querySelector("#opt-box").hidden) return;
  try {
    const p = await api("/api/optimize/preview", collectStrategy(form));
    if (!opt.objectives) opt.objectives = p.objectives;
    form.querySelectorAll("[data-count]").forEach((td) => (td.textContent = p.values[td.dataset.count]?.length ?? "1"));
    out.innerHTML = `<strong>${nf(0).format(p.grid_size)}</strong> combinazioni possibili ·
      ${p.exhaustive ? "verranno provate tutte" : `ne verranno provate circa <strong>${nf(0).format(p.planned)}</strong>`}
      · tempo stimato <strong>~${Math.max(1, Math.round(p.minutes))} min</strong>
      <span class="hint">(${p.workers} ${p.workers === 1 ? "processo" : "processi"} in parallelo${p.free_memory_mb != null ? `, memoria libera ${nf(1).format(p.free_memory_mb / 1024)} GB` : ""})</span><br>
      Addestramento ${fmtDateIt(p.start)} → ${fmtDateIt(p.split_date)} · verifica ${fmtDateIt(p.split_date)} → ${fmtDateIt(p.end)}`;
  } catch (e) {
    out.innerHTML = `<span class="neg">${esc(e.message)}</span>`;
  }
}

// Esecuzione: backtest diretto, oppure ottimizzazione in background seguita dal backtest finale
async function runStrategy(sid) {
  strat.running = sid;  // finché è in corso, il risultato precedente non sovrascrive l'avanzamento
  const out = document.getElementById("strat-result");
  out.scrollIntoView({ behavior: "smooth", block: "start" });
  out.innerHTML = `<div class="card loading">Avvio… La prima volta per un nuovo periodo o un nuovo T1 servono circa un minuto per preparare i dati.</div>`;
  let res;
  try {
    res = await api(`/api/strategies/${sid}/run`, {}, "POST");
  } finally {
    strat.running = null;
  }
  if (res.backtest) {
    renderBacktest(res.backtest);
    return;
  }
  await followOptimization(res.optimization.id, sid);
}

function followOptimization(oid, sid) {
  clearInterval(opt.poll);
  strat.running = sid;
  return new Promise((resolve) => {
    const tick = async () => {
      let job;
      try { job = await api(`/api/optimizations/${oid}`); } catch { return; }
      const visible = strat.editing?.id === sid;  // l'utente può aver aperto un'altra strategia
      if (visible) renderOptimizationProgress(job);
      if (OPT_RUNNING.includes(job.status)) return;
      clearInterval(opt.poll);
      strat.running = null;
      if (job.status === "completata" && visible) {
        strat.list = await api("/api/strategies");
        renderStrategyList();
        const st = strat.list.find((x) => x.id === sid);
        if (st) openEditor(st);  // mostra i parametri scelti e carica il backtest finale
      }
      resolve(job);
    };
    tick();
    opt.poll = setInterval(tick, 2000);
  });
}

function renderOptimizationProgress(job) {
  const out = document.getElementById("strat-result");
  const pr = job.progress || {};
  const pct = pr.total ? Math.round((100 * pr.done) / pr.total) : 0;
  const phase = { "in attesa": "in attesa", preparazione: "preparazione dei dati (fino a un minuto)",
                  "in corso": pr.total ? `${pr.done} di ${pr.total} combinazioni provate` : "avvio dei processi",
                  "backtest finale": "backtest completo con i parametri migliori" }[job.status];
  if (OPT_RUNNING.includes(job.status)) {
    out.innerHTML = `<div class="card opt-progress"><div class="row"><span>Ottimizzazione in corso: <strong>${esc(phase)}</strong></span>
        <button type="button" class="link-btn danger" id="opt-cancel">Annulla</button></div>
      <div class="bar"><span style="width:${job.status === "backtest finale" ? 100 : pct}%"></span></div></div>`;
    out.querySelector("#opt-cancel").addEventListener("click", () => api(`/api/optimizations/${job.id}/cancel`, {}).catch(() => {}));
  } else if (job.status !== "completata") {
    out.innerHTML = `<div class="${job.status === "errore" ? "error" : "card hint"}">Ottimizzazione ${esc(job.status)}${job.error ? `: ${esc(job.error)}` : ""}.</div>`;
  }
}

// Riquadro in cima al risultato: parametri scelti e addestramento / verifica
function optimizationSummary(o) {
  const r = o.result, type = typeOf(strat.editing?.type || "giudizio_tool");
  const pmeta = Object.fromEntries(type.params.map((p) => [p.name, p]));
  const fmtParam = (n, v) => (pmeta[n]?.kind === "pct" ? fmtPct(v, 1) : fmtNum(v, Number.isInteger(v) ? 0 : 2));
  const names = Object.keys(r.best.combo);
  const objName = opt.objectives?.[r.objective] || OPT_OBJECTIVES[r.objective] || r.objective;
  const objFmt = (v) => (v == null ? "–" : r.objective === "beat_pct" ? fmtPct(v, 0) : r.objective === "calmar" ? fmtNum(v, 2) : fmtPct(v));
  const ranges = o.spec?.ranges || {};
  const base = r.baseline_result;
  const row = (label, sm, c = "") => (sm && sm.quarters ? `<tr class="${c}"><td>${label}</td>
      <td class="num">${fmtPct(sm.annual_return)} ${ratingBadge(sm.rating)}</td>
      <td class="num">${sm.window_median == null ? '<span class="hint">periodo &lt; T2</span>' : `${fmtPct(sm.window_median)} ${ratingBadge(sm.window_rating)}`}</td>
      <td class="num">${fmtNum(sm.avg_positions, 1)}</td></tr>`
    : "");
  const spy = (sm) => (sm && sm.quarters ? `<tr class="ref"><td>S&amp;P 500 (SPY)</td><td class="num">${fmtPct(sm.benchmark_annual_return)}</td><td colspan="2"></td></tr>` : "");
  const bt = r.best.objective_test ?? objective(r.best.test, r.objective);
  const at = base ? base.objective_test ?? objective(base.test, r.objective) : null;
  const testAnnual = r.best.test?.annual_return, spyAnnual = r.best.test?.benchmark_annual_return;
  const stab = r.stability;
  const gap = stab.neighbours ? Math.abs((stab.mean ?? 0) - (r.best.objective ?? 0)) / Math.max(Math.abs(r.best.objective || 0), 1e-9) : null;
  const msgs = [];
  if (bt != null && at != null) {
    msgs.push(bt > at
      ? `in verifica supera i parametri predefiniti del tool (${objFmt(bt)} contro ${objFmt(at)})`
      : `in verifica <strong>non</strong> supera i parametri predefiniti del tool (${objFmt(bt)} contro ${objFmt(at)})`);
  }
  if (testAnnual != null && spyAnnual != null) {
    msgs.push(testAnnual > spyAnnual
      ? `batte l'S&amp;P 500 nel periodo di verifica (${fmtPct(testAnnual)} contro ${fmtPct(spyAnnual)} annuo)`
      : `<strong>non</strong> batte l'S&amp;P 500 nel periodo di verifica (${fmtPct(testAnnual)} contro ${fmtPct(spyAnnual)} annuo)`);
  }
  const good = bt != null && at != null && bt > at && testAnnual > spyAnnual;
  const verdict = msgs.length ? `<div class="opt-verdict ${good ? "good" : "bad"}">La combinazione scelta ${msgs.join(" e ")}.
    ${good ? "Il risultato regge su anni non usati per sceglierla." : "Il vantaggio in addestramento è probabilmente un adattamento al passato: <strong>prudenza</strong>."}
    ${gap != null ? `Stabilità: ${gap <= 0.10 ? "buona" : gap <= 0.25 ? "media" : "bassa (picco isolato)"} — le combinazioni vicine ottengono in media ${objFmt(stab.mean)} contro ${objFmt(r.best.objective)}.` : ""}</div>` : "";
  const rules = r.conformity_rules;
  const conformityBox = rules && r.best.conformity ? `<div class="opt-conformity">
      <strong>Test di conformità superato</strong> (scarto massimo ${fmtNum(rules.max_gap * 100, 1)} punti,
      almeno il ${fmtPct(rules.min_good_share, 0)} delle finestre di verifica ≥ ${fmtPct(rules.good_return, 0)}):
      ${conformityText(r.best.conformity)}.
      ${r.selected_rank > 0 ? `<br>La migliore in addestramento non superava il test: scelta la n. ${r.selected_rank + 1} della classifica.` : ""}
      <span class="hint">${nf(0).format(r.passed_count)} combinazioni su ${nf(0).format(r.evaluated)} superano il test.</span></div>` : "";

  return `<div class="card">
    <h2>Parametri scelti dall'ottimizzazione</h2>
    <p class="sub">${esc(objName)} · ${nf(0).format(r.evaluated)} combinazioni provate su ${nf(0).format(r.grid_size)} ·
      addestramento fino al ${fmtDateIt(r.split_date)}, verifica dopo</p>
    <div class="table-wrap"><table class="opt-best"><thead><tr><th>Parametro</th><th>Intervallo provato</th><th class="num">Scelto</th><th class="num">Predefinito del tool</th></tr></thead>
      <tbody>${names.map((n) => `<tr><td>${esc(pmeta[n]?.label || n)}</td>
        <td>${ranges[n] ? `${fmtParam(n, ranges[n].min)} – ${fmtParam(n, ranges[n].max)}, passo ${fmtParam(n, ranges[n].step)}` : ""}</td>
        <td class="num"><strong>${fmtParam(n, r.best.combo[n])}</strong></td><td class="num">${fmtParam(n, r.baseline[n])}</td></tr>`).join("")}</tbody></table></div>
    ${conformityBox}${verdict}
    <div class="table-wrap"><table class="opt-compare"><thead><tr><th></th><th class="num">Rendimento annuo</th><th class="num">Mediana finestre T2</th>
      <th class="num">Titoli</th></tr></thead>
      <tbody>
        <tr class="group"><td colspan="4">Addestramento (usato per scegliere)</td></tr>
        ${row("Parametri scelti", r.best.train, "best")}${base ? row("Parametri predefiniti", base.train) : ""}${spy(r.best.train)}
        <tr class="group"><td colspan="4">Verifica (anni mai visti dall'ottimizzazione)</td></tr>
        ${row("Parametri scelti", r.best.test, "best")}${base ? row("Parametri predefiniti", base.test) : ""}${spy(r.best.test)}
      </tbody></table></div>
    <p class="hint">Sotto, il backtest completo con i parametri scelti sull'intero periodo; nel grafico la linea verticale separa addestramento e verifica.</p>
  </div>`;
}

// Dettagli in fondo al risultato: le 10 migliori combinazioni e la sensibilità ai parametri
function optimizationDetails(o) {
  const r = o.result, type = typeOf(strat.editing?.type || "giudizio_tool");
  const pmeta = Object.fromEntries(type.params.map((p) => [p.name, p]));
  const fmtParam = (n, v) => (pmeta[n]?.kind === "pct" ? fmtPct(v, 1) : fmtNum(v, Number.isInteger(v) ? 0 : 2));
  const objFmt = (v) => (v == null ? "–" : r.objective === "beat_pct" ? fmtPct(v, 0) : r.objective === "calmar" ? fmtNum(v, 2) : fmtPct(v));
  const names = Object.keys(r.best.combo);
  return `<div class="card"><details><summary>Dettagli dell'ottimizzazione: le 10 migliori combinazioni e la sensibilità ai parametri</summary>
    <div class="table-wrap"><table class="opt-top"><thead><tr><th>#</th>${names.map((n) => `<th class="num">${esc(pmeta[n]?.label || n)}</th>`).join("")}
      <th class="num">Criterio – addestramento</th><th class="num">Criterio – verifica</th><th>Test</th><th></th></tr></thead>
      <tbody>${r.top.map((x, i) => {
        const rank = r.top_ranks ? r.top_ranks[i] : i;
        const chosen = r.robust === undefined ? i === 0 : r.robust && rank === r.selected_rank;
        const c = x.conformity;
        const test = !c ? "" : c.passed ? '<span class="pos" title="supera il test di conformità">✓</span>'
          : `<span class="neg" title="${c.reason ? esc(c.reason) : `${c.gap_ok ? "" : "scarto troppo alto"}${!c.gap_ok && !c.share_ok ? ", " : ""}${c.share_ok ? "" : "poche finestre almeno buono"}`}">✗</span>`;
        return `<tr class="${chosen ? "best" : ""}"><td>${rank + 1}</td>${names.map((n) => `<td class="num">${fmtParam(n, x.combo[n])}</td>`).join("")}
        <td class="num"><strong>${objFmt(x.objective)}</strong></td><td class="num">${objFmt(x.objective_test)}</td><td class="num">${test}</td>
        <td>${chosen ? '<span class="hint">scelta</span>' : `<button type="button" class="link-btn" data-copy="${i}" title="Crea una nuova strategia con questi parametri fissi">Crea strategia</button>`}</td></tr>`;
      }).join("")}</tbody></table></div>
    <h3>Sensibilità ai parametri</h3>
    <p class="hint">Per ogni valore del parametro: miglior risultato del criterio (addestramento) tra le combinazioni provate con quel valore.
      Un andamento regolare è più affidabile di un picco su un solo valore.</p>
    <div class="sens-grid">${names.map((n) => `<div class="sens"><div class="sens-title">${esc(pmeta[n]?.label || n)}</div>
      ${sensitivityChart(r.sensitivity[n], (v) => fmtParam(n, v), objFmt, r.best.combo[n])}</div>`).join("")}</div>
  </details></div>`;
}

function bindOptimizationDetails(root, o) {
  root.querySelectorAll("[data-copy]").forEach((b) => b.addEventListener("click", async () => {
    try {
      const st = await api(`/api/optimizations/${o.id}/apply`, { rank: Number(b.dataset.copy) });
      strat.list = await api("/api/strategies");
      renderStrategyList();
      openEditor(strat.list.find((x) => x.id === st.id) || st);
    } catch (e) { alert(e.message); }
  }));
}

// Criterio calcolato nel browser per un riepilogo (come vit/optimize.py, objective_value)
function objective(sm, name) {
  if (!sm || !sm.quarters) return null;
  if (name === "window_median") return sm.window_median ?? sm.annual_return;
  if (name === "annual_return") return sm.annual_return;
  if (name === "beat_pct") return sm.beat_pct;
  if (name === "calmar") return sm.annual_return == null || sm.max_drawdown == null ? null : sm.annual_return / Math.max(Math.abs(sm.max_drawdown), 0.05);
  return null;
}

// Colonne: miglior valore del criterio per ogni valore del parametro (etichette sopra le colonne)
function sensitivityChart(rows, fmtX, fmtY, bestValue) {
  const vals = rows.map((r) => r.best).filter((v) => v != null);
  if (!vals.length) return '<p class="hint">Nessun dato.</p>';
  const W = 300, H = 150, m = { t: 18, b: 24, l: 6, r: 6 };
  const lo = Math.min(0, ...vals), hi = Math.max(0, ...vals) || 1;
  const bw = (W - m.l - m.r) / rows.length, ih = H - m.t - m.b;
  const Y = (v) => m.t + ih - ((v - lo) / (hi - lo || 1)) * ih;
  const bars = rows.map((r, i) => {
    const x = m.l + i * bw + bw * 0.18, w = Math.min(24, bw * 0.64);
    const cx = m.l + i * bw + bw / 2;
    if (r.best == null) return `<text x="${cx}" y="${H - 8}" text-anchor="middle" class="axis">${esc(fmtX(r.value))}</text>`;
    const y0 = Y(0), y1 = Y(r.best), top = Math.min(y0, y1), h = Math.max(1, Math.abs(y1 - y0));
    return `<rect x="${cx - w / 2}" y="${top}" width="${w}" height="${h}" rx="3" class="sens-bar${r.value === bestValue ? " best" : ""}">
        <title>${esc(fmtX(r.value))}: ${esc(fmtY(r.best))} (${r.count} combinazioni)</title></rect>
      <text x="${cx}" y="${Math.max(top - 4, 10)}" text-anchor="middle" class="sens-val">${esc(fmtY(r.best))}</text>
      <text x="${cx}" y="${H - 8}" text-anchor="middle" class="axis">${esc(fmtX(r.value))}</text>`;
  }).join("");
  return `<svg viewBox="0 0 ${W} ${H}" class="sens-chart" role="img"><line x1="${m.l}" x2="${W - m.r}" y1="${Y(0)}" y2="${Y(0)}" class="baseline"/>${bars}</svg>`;
}



// ---------------------------------------------------------------- selezione al trimestre
// Perché la strategia sceglie certi titoli a una data: imbuto delle condizioni, classifica di tutti
// i componenti dell'indice e, cliccando un titolo, la sua analisi completa com'era a quella data.
const SEL_FILTERS = {
  scelto: "Scelti", compra: "COMPRA non scelti", near: "Esclusi per una sola condizione",
  escluso: "Esclusi", nodata: "Senza dati", all: "Tutti",
};
const SEL_COLS = [
  ["rank", "#", true], ["ticker", "Titolo", false], ["sector", "Settore", false],
  ["business", "Business", true], ["earnings", "Utili", true], ["debt", "Debito", true], ["balance", "Patrimonio", true],
  ["margin", "Margine sic.", true], ["expected", "Rend. atteso", true],
  ["score", "Punteggio", true], ["weight", "Peso", true], ["status", "Esito", false],
];

async function openSelection(sid, when) {
  strat.selecting = sid;
  const out = document.getElementById("strat-result");
  out.innerHTML = `<div class="card loading">Analisi di tutti i titoli dell'indice alla data… (la prima volta per un nuovo periodo o T1 serve circa un minuto)</div>`;
  out.scrollIntoView({ block: "nearest" });
  try {
    const data = await api(`/api/strategies/${sid}/selection${when ? `?date=${encodeURIComponent(when)}` : ""}`);
    if (strat.selecting !== sid) return;
    strat.sel = { sid, data, filter: strat.sel?.filter || "scelto", sort: strat.sel?.sort || null, q: "" };
    renderSelection();
  } catch (e) {
    if (strat.selecting === sid) out.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

function closeSelection() {
  const sid = strat.selecting;
  strat.selecting = null;
  history.replaceState(null, "", `#strategie/${sid}`);
  loadLastBacktest(sid);
}

function selRows() {
  const { data, filter, sort, q } = strat.sel;
  let rows = data.rows.filter((x) => filter === "all" ? true : filter === "near" ? x.near_miss
    : filter === "nodata" ? x.status === "senza dati" : x.status === filter);
  if (q) {
    const k = q.toLowerCase();
    rows = rows.filter((x) => x.ticker.toLowerCase().includes(k) || (x.name || "").toLowerCase().includes(k));
  }
  if (sort) {
    const { key, dir } = sort;
    const val = (x) => (key === "ticker" || key === "sector" || key === "status" ? (x[key] || "") : x[key]);
    rows = [...rows].sort((a, b) => {
      const va = val(a), vb = val(b);
      if (va == null && vb == null) return 0;
      if (va == null) return 1;
      if (vb == null) return -1;
      return (typeof va === "string" ? va.localeCompare(vb) : va - vb) * dir;
    });
  }
  return rows;
}

function selCount(filter) {
  const rows = strat.sel.data.rows;
  return filter === "all" ? rows.length : filter === "near" ? rows.filter((x) => x.near_miss).length
    : filter === "nodata" ? rows.filter((x) => x.status === "senza dati").length : rows.filter((x) => x.status === filter).length;
}

function renderSelection() {
  const { data } = strat.sel;
  const out = document.getElementById("strat-result");
  const th = data.thresholds;
  const i = data.dates.indexOf(data.date);
  const top = data.funnel[0].count || 1;
  const fnLabel = (f) => ({ ...Object.fromEntries(Object.entries(AREA_LABELS).map(([k, l]) => [k, `${l} ≥ ${fmtNum(th[k], 0)}`])),
    margin: `Margine di sicurezza ≥ ${fmtPct(th.margin, 0)}`, expected: `Rendimento atteso ≥ ${fmtPct(th.expected, 0)}` }[f.key] || f.label);
  const funnel = data.funnel.map((f, k) => {
    const drop = k ? data.funnel[k - 1].count - f.count : 0;
    return `<div class="fn-row${f.key === "expected" ? " fn-buy" : ""}${f.key === "chosen" ? " fn-chosen" : ""}">
      <span class="fn-label" title="${esc(fnLabel(f))}">${esc(fnLabel(f))}${f.key === "expected" ? ' <span class="hint">→ COMPRA</span>' : ""}</span>
      <span class="fn-bar"><span style="width:${Math.max(0.5, (100 * f.count) / top)}%"></span></span>
      <span class="fn-count">${f.count}</span><span class="fn-drop">${drop > 0 ? `−${drop}` : ""}</span></div>`;
  }).join("");
  // condizione che esclude più titoli (tra quelle del giudizio)
  const steps = data.funnel.slice(2, -1).map((f, k) => ({ f, drop: data.funnel[k + 1].count - f.count }));
  const worst = steps.reduce((a, b) => (b.drop > a.drop ? b : a), steps[0]);
  const bt = data.backtest;
  out.innerHTML = `<div class="card sel-head">
    <div class="company-head"><div><h2>Selezione al trimestre · ${quarterLabel(data.date)}</h2>
      <div class="sub">Analisi di ogni componente dell'S&amp;P 500 con i dati disponibili al ${fmtDateIt(data.date)} e i parametri attuali della strategia</div></div>
      <div class="ledger-nav">
        <button type="button" id="sel-prev" ${i <= 0 ? "disabled" : ""} aria-label="Trimestre precedente">◀</button>
        <select id="sel-date">${data.dates.map((d) => `<option value="${d}" ${d === data.date ? "selected" : ""}>${quarterLabel(d)}</option>`).join("")}</select>
        <button type="button" id="sel-next" ${i >= data.dates.length - 1 ? "disabled" : ""} aria-label="Trimestre successivo">▶</button>
        <button type="button" id="sel-close">← Torna al backtest</button>
      </div></div>
    <div class="sel-grid">
      <div class="funnel">${funnel}</div>
      <div class="sel-notes">
        <p>La condizione che esclude più titoli è <strong>${esc(fnLabel(worst.f).toLowerCase())}</strong> (−${worst.drop}).</p>
        <p class="hint">Ogni riga conta i titoli che superano quella condizione e tutte le precedenti; a destra quanti ne perde.
          Tra i COMPRA si scelgono i primi per punteggio = rendimento atteso × qualità / 100 (qualità = media delle 4 aree).</p>
        <p class="hint">${data.weights_from_backtest
          ? `Pesi effettivi dal backtest del ${new Date(bt.created_at).toLocaleDateString("it-IT")}.${bt.same_params ? "" : " <strong>Attenzione:</strong> il backtest è stato eseguito con parametri diversi da quelli attuali."}`
          : bt && !bt.same_params
            ? "L'ultimo backtest è stato eseguito con parametri o punteggi diversi da quelli attuali: pesi obiettivo ricalcolati con le regole di oggi. Rilancia il backtest per aggiornarlo."
            : "Nessun backtest salvato per questa data: i pesi sono quelli obiettivo."}</p>
      </div>
    </div>
  </div>
  <div id="sel-detail"></div>
  <div class="card">
    <h2>Classifica dei titoli</h2>
    <div class="table-tools">
      <div class="seg">${Object.entries(SEL_FILTERS).map(([k, v]) =>
        `<button type="button" data-filter="${k}" class="${strat.sel.filter === k ? "on" : ""}">${esc(v)} (${selCount(k)})</button>`).join("")}</div>
      <input type="search" id="sel-q" placeholder="Cerca ticker o nome" value="${esc(strat.sel.q)}">
    </div>
    <div id="sel-table"></div>
    <p class="hint">Verde: supera la soglia della strategia; rosso: no. Clicca un titolo per vederne l'analisi completa a quella data.</p>
  </div>`;
  renderSelTable();
  const go = (d) => { location.hash = `strategie/${strat.sel.sid}/selezione/${d}`; };
  out.querySelector("#sel-prev").addEventListener("click", () => go(data.dates[i - 1]));
  out.querySelector("#sel-next").addEventListener("click", () => go(data.dates[i + 1]));
  out.querySelector("#sel-date").addEventListener("change", (e) => go(e.target.value));
  out.querySelector("#sel-close").addEventListener("click", closeSelection);
  out.querySelectorAll("[data-filter]").forEach((b) => b.addEventListener("click", () => {
    strat.sel.filter = b.dataset.filter;
    out.querySelectorAll("[data-filter]").forEach((x) => x.classList.toggle("on", x === b));
    renderSelTable();
  }));
  out.querySelector("#sel-q").addEventListener("input", (e) => { strat.sel.q = e.target.value.trim(); renderSelTable(); });
}

function renderSelTable() {
  const box = document.getElementById("sel-table");
  const rows = selRows(), { sort } = strat.sel;
  const okCell = (x, k, txt) => `<td class="num ${x.ok?.[k] ? "pos" : x[k] == null ? "" : "neg"}">${txt}</td>`;
  const arrow = (k) => (sort?.key === k ? (sort.dir > 0 ? " ▲" : " ▼") : "");
  const status = (x) => x.status === "scelto" ? '<span class="act act-compra">scelto</span>'
    : x.status === "compra" ? `<span class="act act-aumenta">COMPRA</span> <span class="hint">${esc(x.reason)}</span>`
    : x.status === "senza dati" ? `<span class="hint">${esc(x.reason)}</span>`
    : `<span class="act act-vendi">escluso</span> <span class="hint">${esc(x.reason)}</span>`;
  box.innerHTML = rows.length ? `<div class="table-wrap sel-wrap"><table class="sel-table">
    <thead><tr>${SEL_COLS.map(([k, label, num]) => `<th class="${num ? "num " : ""}sortable" data-sort="${k}">${label}${arrow(k)}</th>`).join("")}</tr></thead>
    <tbody>${rows.map((x) => `<tr class="${x.status === "senza dati" ? "" : "clickable"}" data-t="${esc(x.ticker)}" data-nodata="${x.status === "senza dati" ? 1 : ""}">
      <td class="num">${x.rank ?? ""}</td>
      <td><strong>${esc(x.ticker)}</strong> <span class="co-name-inline">${esc(x.name || "")}</span></td>
      <td class="hint">${esc(x.sector || "")}</td>
      ${Object.keys(AREA_LABELS).map((k) => okCell(x, k, fmtNum(x[k], 0))).join("")}
      ${okCell(x, "margin", fmtPct(x.margin, 0))}${okCell(x, "expected", fmtPct(x.expected, 1))}
      <td class="num">${x.score == null ? "" : fmtNum(x.score * 100, 1)}</td>
      <td class="num">${x.weight ? `<strong>${fmtPct(x.weight, 1)}</strong>` : ""}</td>
      <td>${status(x)}</td></tr>`).join("")}</tbody></table></div>`
    : '<p class="hint">Nessun titolo in questo gruppo.</p>';
  box.querySelectorAll("[data-sort]").forEach((th) => th.addEventListener("click", () => {
    const k = th.dataset.sort, num = SEL_COLS.find((c) => c[0] === k)[2];
    const cur = strat.sel.sort;
    strat.sel.sort = cur?.key === k ? { key: k, dir: -cur.dir } : { key: k, dir: num && k !== "rank" ? -1 : 1 };
    renderSelTable();
  }));
  box.querySelectorAll("tr[data-t]").forEach((tr) => {
    if (!tr.dataset.nodata) tr.addEventListener("click", () => openSelDetail(tr.dataset.t));
  });
}

async function openSelDetail(ticker) {
  const { sid, data } = strat.sel;
  const box = document.getElementById("sel-detail");
  box.innerHTML = `<div class="card loading">Analisi di ${esc(ticker)} al ${fmtDateIt(data.date)}…</div>`;
  box.scrollIntoView({ behavior: "smooth", block: "start" });
  try {
    const r = await api(`/api/strategies/${sid}/selection/${encodeURIComponent(ticker)}?date=${data.date}`);
    const row = data.rows.find((x) => x.ticker === ticker);
    box.innerHTML = renderSelDetail(r, row, data.params);
    box.querySelector("#sel-detail-close").addEventListener("click", () => { box.innerHTML = ""; });
  } catch (e) {
    box.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}

// Analisi di un titolo com'era a una data (come "Analizza titolo", con i parametri della strategia)
function renderSelDetail(r, row, p) {
  const m = r.metrics || {}, s = r.scores || {}, cur = r.currency, gd = m.growth_detail || {};
  const head = `<div class="company-head"><div><h2>${esc(r.ticker)} · ${esc(r.name || "")} · al ${fmtDateIt(r.as_of)}</h2>
      <div class="sub">${esc([r.sector, r.industry].filter(Boolean).join(" · "))} · prezzo ${fmtMoney(r.price, cur)} ·
        bilanci ${r.history.length ? `${r.history[0].year}–${r.history.at(-1).year}` : "–"} · ${row ? esc(row.status === "scelto" ? "scelto" : row.status === "compra" ? `COMPRA, ${row.reason}` : row.reason ? `escluso: ${row.reason}` : "") : ""}</div></div>
      <div class="ledger-nav">${badge(r.verdict)}<button type="button" id="sel-detail-close">Chiudi</button></div></div>`;
  if (r.verdict === "DATI INSUFFICIENTI") return `<div class="card">${head}<p class="hint">${esc(r.verdict_reason)}</p></div>`;
  return `<div class="card sel-detail">${head}
    <div class="kpis">
      ${Object.entries(AREA_LABELS).map(([k, l]) => `<div class="kpi"><div class="lbl">${l} (min ${fmtNum(p[AREA_MIN[k]], 0)})</div>
        <div class="val ${(s[k] ?? 0) >= p[AREA_MIN[k]] ? "pos" : "neg"}">${fmtNum(s[k], 0)}</div></div>`).join("")}
      <div class="kpi"><div class="lbl">Margine di sicurezza (min ${fmtPct(p.min_margin_of_safety, 0)})</div><div class="val ${m.margin_of_safety >= p.min_margin_of_safety ? "pos" : "neg"}">${fmtPct(m.margin_of_safety)}</div></div>
      <div class="kpi"><div class="lbl">Rendimento atteso (min ${fmtPct(p.target_return, 0)})</div><div class="val ${m.expected_return >= p.target_return ? "pos" : "neg"}">${fmtPct(m.expected_return)}</div></div>
      <div class="kpi"><div class="lbl">Valore intrinseco</div><div class="val">${fmtMoney(m.intrinsic_value, cur)}</div><div class="sub">prezzo ${fmtMoney(r.price, cur)}</div></div>
      <div class="kpi"><div class="lbl">Crescita usata</div><div class="val">${fmtPct(m.growth_used)}</div><div class="sub">tetto ${fmtPct(r.settings?.max_growth, 0)}</div></div>
    </div>
    <p class="hint" style="margin-top:6px">Crescita: ricavi ${fmtPct(gd.revenue_cagr)}, utile per azione ${fmtPct(gd.eps_cagr)}, owner earnings ${fmtPct(gd.owner_earnings_cagr)},
      sostenibile ${fmtPct(gd.sustainable_growth)}. Base dei flussi: ${esc(m.base_label || "")} = ${fmtMoney(m.owner_earnings_per_share, cur)} per azione;
      ipotesi fisse: tasso di sconto ${fmtPct(r.settings?.discount_rate, 0)}, crescita perpetua ${fmtPct(r.settings?.terminal_growth, 0)},
      multiplo di uscita ${fmtNum(r.settings?.exit_multiple, 0)}.</p>
    <div class="grid-3">
      ${Object.entries(AREA_LABELS).map(([k, l]) => `<div><h3>${l} · ${fmtNum(s[k], 0)}</h3>${renderChecks(r.checks, k, cur)}</div>`).join("")}
      <div><h3>Prezzo e valutazione</h3>${renderChecks(r.checks, "valutazione", cur)}</div>
    </div>
    <details><summary>Bilanci usati (${r.history.length} anni)</summary><div class="table-wrap"><table>
      <thead><tr><th>Anno</th><th class="num">Ricavi</th><th class="num">Utile netto</th><th class="num">EPS</th>
        <th class="num">Free cash flow</th><th class="num">Margine lordo</th><th class="num">Margine operativo</th>
        <th class="num">ROE</th><th class="num">ROIC</th><th class="num">Debito</th><th class="num">Azioni</th></tr></thead><tbody>
      ${r.history.map((h) => `<tr><td>${h.year}</td><td class="num">${fmtBig(h.revenue)}</td><td class="num">${fmtBig(h.net_income)}</td>
        <td class="num">${fmtNum(h.eps)}</td><td class="num">${fmtBig(h.fcf)}</td><td class="num">${fmtPct(h.gross_margin)}</td>
        <td class="num">${fmtPct(h.operating_margin)}</td><td class="num">${fmtPct(h.roe)}</td><td class="num">${fmtPct(h.roic)}</td>
        <td class="num">${fmtBig(h.debt)}</td><td class="num">${fmtBig(h.shares)}</td></tr>`).join("")}
      </tbody></table></div></details>
  </div>`;
}

// ---------------------------------------------------------------- focus sui parametri
// Pagina "Focus": i 6 parametri della strategia e gli indicatori di qualità di una o più aziende a una
// data, la loro posizione nella distribuzione dell'indice e la loro evoluzione nel tempo.
// I valori non dipendono dalle soglie: queste si confrontano solo qui, senza ricalcoli.
const FOCUS_MAX = 4;
const focus = {
  meta: null, t1: 5, date: null, tickers: [], slots: {}, hist: {}, dist: null, th: {}, thSource: "default",
  area: "business", strategies: [], error: null, loading: false,
};
const focusRoot = document.getElementById("focus-root");

function focusFmt(fmt, v) {
  if (v == null) return "–";
  return fmt === "score" ? fmtNum(v, 1) : fmtPct(v);
}
const focusColor = (t) => `var(--c${(focus.slots[t] ?? 0) + 1})`;

function focusSave() {
  try { localStorage.setItem("vit-focus", JSON.stringify({ tickers: focus.tickers, t1: focus.t1 })); } catch { /* ignora */ }
}

async function openFocus() {
  if (focus.meta || focus.loading) return;
  try {
    const saved = JSON.parse(localStorage.getItem("vit-focus") || "{}");
    if (saved.t1) focus.t1 = saved.t1;
    // le aziende arrivate dall'indirizzo (#focus/KO,AAPL) hanno la precedenza su quelle salvate
    if (!focus.tickers.length && Array.isArray(saved.tickers)) focus.tickers = saved.tickers.slice(0, FOCUS_MAX);
  } catch { /* ignora */ }
  if (!focus.tickers.length) focus.tickers = ["KO"];
  focus.tickers.forEach((t, i) => { if (focus.slots[t] == null) focus.slots[t] = i; });
  focus.strategies = await api("/api/strategies").catch(() => []);
  await focusLoadAll();
}

async function focusLoadAll() {
  focus.loading = true;
  focusRoot.innerHTML = `<div class="card"><p class="loading">Preparazione dei parametri di tutte le aziende dal 2012 con ${focus.t1} anni
    di bilancio… La prima volta serve circa mezzo minuto (qualche minuto se il pacchetto dati non è mai stato preparato).</p></div>`;
  try {
    focus.meta = await api(`/api/focus?t1=${focus.t1}`);
    if (!focus.th.business) focus.meta.params.forEach((p) => (focus.th[p.key] = p.default));
    if (!focus.date || !focus.meta.dates.includes(focus.date)) focus.date = focus.meta.dates.at(-1);
    focus.hist = {};
    await Promise.all([focusLoadDist(), ...focus.tickers.map((t) => focusLoadCompany(t))]);
  } catch (e) {
    focusRoot.innerHTML = `<div class="card"><p class="error">${esc(e.message)}</p></div>`;
    focus.loading = false; return;
  }
  focus.loading = false;
  renderFocus();
}

async function focusLoadDist() {
  focus.dist = await api(`/api/focus/date?date=${focus.date}&t1=${focus.t1}`);
}

async function focusLoadCompany(t) {
  try {
    focus.hist[t] = await api(`/api/focus/company/${encodeURIComponent(t)}?t1=${focus.t1}`);
  } catch (e) {
    focus.hist[t] = { ticker: t, error: e.message, missing: e.missing, history: [] };
  }
}

async function focusAdd(text) {
  const t = resolveTicker(text || "");
  if (!t || focus.tickers.includes(t)) return;
  if (focus.tickers.length >= FOCUS_MAX) { focus.error = `Al massimo ${FOCUS_MAX} aziende a confronto.`; renderFocus(); return; }
  const used = new Set(Object.entries(focus.slots).filter(([k]) => focus.tickers.includes(k)).map(([, v]) => v));
  focus.slots[t] = [0, 1, 2, 3].find((i) => !used.has(i));  // il colore segue l'azienda
  focus.tickers.push(t);
  focus.error = null;
  focusSave();
  if (focus.meta) { await focusLoadCompany(t); renderFocus(); }
}

function focusRemove(t) {
  focus.tickers = focus.tickers.filter((x) => x !== t);
  focusSave();
  renderFocus();
}

// Percentile dell'azienda tra quelle dell'indice alla data (margine e rendimento: solo con flussi positivi)
function focusPercentile(j, v) {
  if (v == null || !focus.dist) return null;
  const xs = focus.dist.rows.filter((r) => (j < 4 || r.ok) && r.p[j] != null).map((r) => r.p[j]);
  return xs.length ? Math.round(100 * xs.filter((x) => x <= v).length / xs.length) : null;
}

function focusPoint(t) {
  return (focus.hist[t]?.history || []).find((h) => h.d === focus.date) || null;
}

function focusPasses(pt) {
  const fails = [];
  if (!pt.ok) fails.push("flussi per l'azionista non positivi o dati insufficienti");
  focus.meta.params.forEach((p, j) => { if (pt.p[j] == null || pt.p[j] < focus.th[p.key]) fails.push(p.label.toLowerCase()); });
  return fails;
}

function renderFocus() {
  const m = focus.meta;
  if (!m) return;
  const di = m.dates.indexOf(focus.date);
  const stratOpts = focus.strategies.filter((s) => s.type === "giudizio_tool")
    .map((s) => `<option value="${s.id}" ${String(focus.thSource) === String(s.id) ? "selected" : ""}>${esc(s.name)}</option>`).join("");
  const chips = focus.tickers.map((t) => `<span class="fchip"><i style="background:${focusColor(t)}"></i>${esc(t)}
    <button type="button" data-frm="${esc(t)}" title="Togli">×</button></span>`).join("");
  focusRoot.innerHTML = `
  <div class="card focus-controls">
    <h2>Focus sui parametri</h2>
    <div class="fc-row">
      <div class="fc-group"><span class="fc-lbl">Aziende</span>${chips}
        ${focus.tickers.length < FOCUS_MAX ? `<form id="focus-add" class="fc-add"><input list="companies-list" placeholder="Ticker o nome" autocomplete="off"><button type="submit">Aggiungi</button></form>` : ""}</div>
      <div class="fc-group"><span class="fc-lbl">Data</span>
        <button type="button" id="focus-prev" ${di <= 0 ? "disabled" : ""}>◀</button>
        <select id="focus-date">${m.dates.map((d) => `<option value="${d}" ${d === focus.date ? "selected" : ""}>${quarterLabel(d)}</option>`).reverse().join("")}</select>
        <button type="button" id="focus-next" ${di >= m.dates.length - 1 ? "disabled" : ""}>▶</button></div>
      <div class="fc-group"><span class="fc-lbl">Anni di bilancio</span>
        <select id="focus-t1">${m.t1_options.map((v) => `<option ${v === focus.t1 ? "selected" : ""}>${v}</option>`).join("")}</select></div>
    </div>
    <div class="fc-row fc-th">
      <div class="fc-group"><span class="fc-lbl">Soglie</span>
        <select id="focus-src"><option value="default">Predefinite del tool</option>${stratOpts}
          <option value="manual" ${focus.thSource === "manual" ? "selected" : ""}>Personalizzate</option></select></div>
      ${m.params.map((p) => `<label class="fc-thr">${esc(p.label)} ≥
        <span class="with-unit"><input type="number" data-th="${p.key}" value="${p.format === "pct" ? +(focus.th[p.key] * 100).toFixed(1) : focus.th[p.key]}"
          step="${p.format === "pct" ? 1 : 5}"><em>${p.format === "pct" ? "%" : "pt"}</em></span></label>`).join("")}
    </div>
    ${focus.error ? `<p class="error">${esc(focus.error)}</p>` : ""}
  </div>
  <div id="focus-body"></div>`;
  renderFocusBody();
}

function renderFocusBody() {
  const body = document.getElementById("focus-body");
  if (!body) return;
  body.innerHTML = focusTable() + focusDistributions() + focusEvolution();
}

// --- A. Tabella dei parametri e degli indicatori alla data
function focusTable() {
  const m = focus.meta, q = m.quartiles[focus.date] || {};
  if (!focus.tickers.length) return `<div class="card"><p class="hint">Aggiungi un'azienda per vederne i parametri.</p></div>`;
  const pts = focus.tickers.map((t) => ({ t, h: focus.hist[t], pt: focusPoint(t) }));
  const head = `<tr><th>Parametro</th><th class="num">Soglia</th>${pts.map(({ t, h, pt }) =>
    `<th class="num"><span class="fsw" style="background:${focusColor(t)}"></span>${esc(t)}<br><span class="hint">${esc((h?.name || "").slice(0, 22))}</span>${
      pt && pt.idx === false ? `<br><span class="hint" title="A questa data l'azienda non era nell'S&amp;P 500: i percentili la confrontano comunque con le aziende dell'indice">fuori S&amp;P 500</span>` : ""}${
      h?.error ? `<div class="focus-err">${errorHtml({ message: h.error, missing: h.missing, ticker: t }, "span")}</div>` : ""}</th>`).join("")}
    <th class="num">Mediana S&amp;P 500</th></tr>`;
  const missing = (x) => x.h?.error ? `<span class="hint">–</span>` : `<span class="hint">dati insufficienti a questa data</span>`;
  const rows = m.params.map((p, j) => `<tr><td>${esc(p.label)}</td><td class="num">≥ ${focusFmt(p.format, focus.th[p.key])}</td>
    ${pts.map((x) => {
      if (!x.pt) return `<td class="num">${missing(x)}</td>`;
      const v = x.pt.p[j], pc = focusPercentile(j, v);
      const na = j >= 4 && !x.pt.ok;
      return `<td class="num ${v == null ? "" : v >= focus.th[p.key] ? "pos" : "neg"}">${focusFmt(p.format, v)}
        ${pc != null && !na ? `<small class="pctl" title="migliore del ${pc}% delle aziende dell'S&amp;P 500">p${pc}</small>` : ""}</td>`;
    }).join("")}
    <td class="num muted">${focusFmt(p.format, q[p.key]?.[1])}</td></tr>`).join("");
  const verdict = `<tr class="fverdict"><td>Con queste soglie</td><td></td>${pts.map((x) => {
    if (!x.pt) return "<td></td>";
    const f = focusPasses(x.pt);
    return `<td class="num">${f.length ? `<span class="badge v-EVITA" title="${esc(f.join(", "))}">non compra</span><br><small class="hint">${esc(f.slice(0, 2).join(", "))}${f.length > 2 ? "…" : ""}</small>`
      : `<span class="badge v-COMPRA">COMPRA</span>`}</td>`;
  }).join("")}<td></td></tr>`;
  const inds = Object.entries(m.areas).map(([a, label]) => {
    const list = m.indicators.map((ind, k) => ({ ind, k })).filter((x) => x.ind.area === a);
    return `<tr class="farea"><td colspan="${pts.length + 3}">${esc(label)}</td></tr>` + list.map(({ ind, k }) => `<tr>
      <td>${esc(ind.label)}</td><td class="num"><small class="hint">${esc(ind.threshold || "")}</small></td>
      ${pts.map((x) => {
        if (!x.pt) return "<td></td>";
        const v = x.pt.v[k], sc = x.pt.s[k];
        return `<td class="num">${v == null && sc == null ? "–" : fmtCheckValue({ value: v, format: ind.format })}
          ${sc != null ? `<small class="fsc ${sc >= 0.67 ? "ok" : sc >= 0.34 ? "mid" : "ko"}" title="punteggio dell'indicatore">${fmtNum(sc * 100, 0)}</small>` : ""}</td>`;
      }).join("")}
      <td class="num muted">${q[ind.id] ? fmtCheckValue({ value: q[ind.id][1], format: ind.format }) : "–"}</td></tr>`).join("");
  }).join("");
  return `<div class="card"><h2>Parametri al ${quarterLabel(focus.date)} · ${fmtDateIt(focus.date)}</h2>
    <div class="table-wrap"><table class="ftable"><thead>${head}</thead><tbody>${rows}${verdict}</tbody></table></div>
    <details class="finds"><summary>Indicatori delle quattro aree (valore e punteggio 0–100)</summary>
      <div class="table-wrap"><table class="ftable"><tbody>${inds}</tbody></table></div></details>
    <p class="hint">Verde: supera la soglia; rosso: no. pNN = percentile tra le aziende dell'S&amp;P 500 alla data (p80: meglio dell'80% delle aziende).
      Margine e rendimento sono confrontati solo tra le aziende con flussi per l'azionista positivi.</p></div>`;
}

// --- B. Distribuzioni nell'indice alla data, con le aziende scelte
const FOCUS_DOMAIN = { score: [0, 100, 5], margin: [-1, 1, 0.1], expected: [-0.1, 0.4, 0.025] };

function focusHistogram(p, j) {
  const [lo, hi, step] = p.format === "score" ? FOCUS_DOMAIN.score : FOCUS_DOMAIN[p.key];
  const nb = Math.round((hi - lo) / step);
  const vals = focus.dist.rows.filter((r) => (j < 4 || r.ok) && r.p[j] != null).map((r) => r.p[j]);
  const bins = new Array(nb).fill(0);
  vals.forEach((v) => { bins[Math.min(nb - 1, Math.max(0, Math.floor((v - lo) / step)))]++; });
  const th = focus.th[p.key], pass = vals.filter((v) => v >= th).length;
  const W = 360, H = 150, L = 8, R = 8, T = 10, B = 56, pw = W - L - R, ph = H - T - B;
  const x = (v) => L + (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo) * pw;
  const maxB = Math.max(1, ...bins), bw = pw / nb;
  const bars = bins.map((n, i) => {
    const b0 = lo + i * step, h = n / maxB * ph;
    const edge = i === 0 && p.format !== "score" ? `≤ ${focusFmt(p.format, b0 + step)}` : i === nb - 1 && p.format !== "score" ? `≥ ${focusFmt(p.format, b0)}` : `${focusFmt(p.format, b0)} – ${focusFmt(p.format, b0 + step)}`;
    return `<rect class="${b0 + step / 2 >= th ? "hb-pass" : "hb-fail"}" x="${(L + i * bw + 1).toFixed(1)}" y="${(T + ph - h).toFixed(1)}" width="${Math.max(1, bw - 2).toFixed(1)}" height="${h.toFixed(1)}"><title>${edge}: ${n} aziende</title></rect>`;
  }).join("");
  const tx = x(th);
  const ticks = (p.format === "score" ? [0, 25, 50, 75, 100] : p.key === "margin" ? [-1, -0.5, 0, 0.5, 1] : [-0.1, 0, 0.1, 0.2, 0.3, 0.4])
    .map((v) => `<text class="ax" x="${x(v)}" y="${T + ph + 12}" text-anchor="middle">${p.format === "score" ? v : fmtPct(v, 0)}</text>`).join("");
  // aziende scelte: punto sotto l'asse e ticker; le etichette vicine scalano di riga
  const marks = [], placed = [];
  focus.tickers.forEach((t) => {
    const pt = focusPoint(t); if (!pt || pt.p[j] == null || (j >= 4 && !pt.ok)) return;
    const px = x(pt.p[j]); let row = 0;
    while (placed.some((q) => q.row === row && Math.abs(q.x - px) < 34)) row++;
    placed.push({ x: px, row });
    const y = T + ph + 22 + row * 12;
    marks.push(`<g><line class="mk-line" x1="${px}" x2="${px}" y1="${T}" y2="${y - 4}"/>
      <circle cx="${px}" cy="${y}" r="4" style="fill:${focusColor(t)}"/><text class="mk-lbl" x="${px + 7}" y="${y + 3.5}">${esc(t)}</text>
      <title>${esc(t)}: ${focusFmt(p.format, pt.p[j])}</title></g>`);
  });
  return `<div class="fdist"><div class="fd-head"><strong>${esc(p.label)}</strong>
      <span class="hint">superano ${pass} su ${vals.length} (${vals.length ? Math.round(100 * pass / vals.length) : 0}%)</span></div>
    <svg viewBox="0 0 ${W} ${H}" class="fsvg" role="img" aria-label="Distribuzione di ${esc(p.label)}">
      ${bars}<line class="th-line" x1="${tx}" x2="${tx}" y1="${T - 4}" y2="${T + ph}"/>
      <text class="th-lbl" x="${Math.min(W - R - 2, tx + 3)}" y="${T + 4}" text-anchor="${tx > W - 70 ? "end" : "start"}">≥ ${focusFmt(p.format, th)}</text>
      <line class="ax-line" x1="${L}" x2="${W - R}" y1="${T + ph}" y2="${T + ph}"/>${ticks}${marks.join("")}</svg></div>`;
}

function focusDistributions() {
  if (!focus.dist) return "";
  return `<div class="card"><h2>Distribuzione nell'S&amp;P 500 al ${quarterLabel(focus.date)}</h2>
    <div class="fdist-grid">${focus.meta.params.map((p, j) => focusHistogram(p, j)).join("")}</div>
    <p class="hint">Barre: numero di aziende dell'S&P 500 per fascia di valore; più scure quelle sopra la soglia.
      Ai bordi di margine e rendimento sono raccolti i valori estremi. Passa il mouse sulle barre per i conteggi.</p></div>`;
}

// --- C. Evoluzione nel tempo (piccoli multipli con la fascia centrale dell'indice)
const focusCharts = [];

function focusLineChart(cfg) {
  // cfg: { title, sub, fmt (funzione), get(pt) -> valore, qKey, th, clamp: [lo, hi] }
  const m = focus.meta, dates = m.dates, n = dates.length;
  const W = 400, H = 170, L = 44, R = 10, T = 10, B = 22, pw = W - L - R, ph = H - T - B;
  const series = focus.tickers.map((t) => {
    const byDate = Object.fromEntries((focus.hist[t]?.history || []).map((h) => [h.d, h]));
    return { t, values: dates.map((d) => (byDate[d] ? cfg.get(byDate[d]) : null)) };
  });
  const band = dates.map((d) => m.quartiles[d]?.[cfg.qKey] || null);
  const all = [...series.flatMap((s) => s.values), ...band.flatMap((b) => (b ? [b[0], b[2]] : [])), cfg.th].filter((v) => v != null);
  let lo = Math.min(...all), hi = Math.max(...all);
  if (cfg.clamp) { lo = Math.max(lo, cfg.clamp[0]); hi = Math.min(hi, cfg.clamp[1]); }
  if (!(hi > lo)) { hi = lo + 1; }
  const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
  const x = (i) => L + (n === 1 ? pw / 2 : i / (n - 1) * pw);
  const y = (v) => T + ph - (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo) * ph;
  const path = (vals) => vals.map((v, i) => (v == null ? null : `${x(i).toFixed(1)},${y(v).toFixed(1)}`))
    .reduce((acc, p, i, arr) => acc + (p == null ? "" : `${i === 0 || arr[i - 1] == null ? "M" : "L"}${p}`), "");
  const bandIdx = band.map((b, i) => (b ? i : null)).filter((i) => i != null);
  const bandPath = bandIdx.length ? `M${bandIdx.map((i) => `${x(i).toFixed(1)},${y(band[i][2]).toFixed(1)}`).join("L")}L${bandIdx.slice().reverse().map((i) => `${x(i).toFixed(1)},${y(band[i][0]).toFixed(1)}`).join("L")}Z` : "";
  const ticks = [0, 1, 2, 3].map((k) => lo + pad + (hi - lo - 2 * pad) * k / 3).map((v) => (Math.abs(v) < 1e-9 ? 0 : v));
  const years = dates.map((d, i) => ({ d, i })).filter(({ d }) => d.endsWith("-01-01") && Number(d.slice(0, 4)) % 2 === 0);
  const fi = dates.indexOf(focus.date);
  const id = focusCharts.push({ cfg, series, band, x, y, L, pw, n, T, ph }) - 1;
  return `<div class="fline"><div class="fd-head"><strong>${esc(cfg.title)}</strong>${cfg.sub ? `<span class="hint">${esc(cfg.sub)}</span>` : ""}</div>
    <div class="fline-wrap"><svg viewBox="0 0 ${W} ${H}" class="fsvg" data-chart="${id}" role="img" aria-label="Evoluzione di ${esc(cfg.title)}">
      ${ticks.map((v) => `<line class="grid" x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/><text class="ax" x="${L - 4}" y="${y(v) + 3}" text-anchor="end">${cfg.fmt(v, true)}</text>`).join("")}
      ${years.map(({ d, i }) => `<text class="ax" x="${x(i)}" y="${H - 6}" text-anchor="middle">${d.slice(0, 4)}</text>`).join("")}
      <path class="band" d="${bandPath}"/><path class="median" d="${path(band.map((b) => (b ? b[1] : null)))}"/>
      ${cfg.th != null ? `<line class="th-line" x1="${L}" x2="${W - R}" y1="${y(cfg.th)}" y2="${y(cfg.th)}"/>` : ""}
      ${fi >= 0 ? `<line class="focus-line" x1="${x(fi)}" x2="${x(fi)}" y1="${T}" y2="${T + ph}"/>` : ""}
      ${series.map((s) => `<path class="sline" style="stroke:${focusColor(s.t)}" d="${path(s.values)}"/>`).join("")}
      <line class="xhair" x1="0" x2="0" y1="${T}" y2="${T + ph}" visibility="hidden"/>
      <rect class="hit" x="${L}" y="${T}" width="${pw}" height="${ph}"/>
    </svg><div class="ftip" hidden></div></div></div>`;
}

function focusEvolution() {
  focusCharts.length = 0;
  const m = focus.meta;
  const legend = `<div class="flegend">${focus.tickers.map((t) => `<span><i class="lg-line" style="background:${focusColor(t)}"></i>${esc(t)}</span>`).join("")}
    <span><i class="lg-band"></i>S&amp;P 500: metà centrale (25–75%) e mediana</span><span><i class="lg-th"></i>Soglia</span>
    <span><i class="lg-focus"></i>Data scelta</span></div>`;
  const params = m.params.map((p, j) => focusLineChart({
    title: p.label, fmt: (v, axis) => (p.format === "score" ? fmtNum(v, axis ? 0 : 1) : fmtPct(v, axis ? 0 : 1)),
    get: (h) => (j >= 4 && !h.ok ? null : h.p[j]), qKey: p.key, th: focus.th[p.key],
    clamp: p.key === "margin" ? [-1, 1] : p.key === "expected" ? [-0.2, 0.5] : [0, 100],
  })).join("");
  // indicatori dell'area; quelli che nessuna delle aziende scelte ha (es. ROA, solo per le banche) si nascondono
  const has = (k) => !focus.tickers.length || focus.tickers.some((t) => (focus.hist[t]?.history || []).some((h) => h.v[k] != null));
  const inds = m.indicators.map((ind, k) => ({ ind, k })).filter((x) => x.ind.area === focus.area && has(x.k)).map(({ ind, k }) => {
    const sc = ind.scale, span = sc ? Math.abs(sc[1] - sc[0]) : null;
    return focusLineChart({
      title: ind.label, sub: ind.threshold, qKey: ind.id, th: null,
      fmt: (v, axis) => (ind.format === "x" ? `${fmtNum(v, axis ? 0 : 1)}x` : ind.format === "years_num" ? fmtNum(v, 1)
        : ind.format === "pts" ? fmtNum(v * 100, 1) : fmtPct(v, axis ? 0 : 1)),
      get: (h) => h.v[k],
      clamp: ind.format === "share" ? [0, 1] : sc ? [Math.min(...sc) - span * 0.6, Math.max(...sc) + span * 0.6] : null,
    });
  }).join("");
  return `<div class="card"><h2>Evoluzione nel tempo · ${focus.t1} anni di bilancio a ogni data</h2>${legend}
      <div class="fline-grid">${params}</div>
      <div class="fc-row farea-pick"><span class="fc-lbl">Indicatori dell'area</span>
        ${Object.entries(m.areas).map(([a, l]) => `<button type="button" class="${a === focus.area ? "primary" : ""}" data-farea="${a}">${esc(l)}</button>`).join("")}</div>
      <div class="fline-grid">${inds}</div>
      <p class="hint">Passa il mouse su un grafico per i valori; clicca per spostare la data del focus a quel trimestre.
        Gli indicatori fuori scala sono disegnati al bordo del grafico.</p></div>`;
}

// --- Eventi
focusRoot.addEventListener("submit", (e) => {
  if (e.target.id !== "focus-add") return;
  e.preventDefault();
  focusAdd(e.target.querySelector("input").value);
});
focusRoot.addEventListener("click", (e) => {
  const rm = e.target.closest("[data-frm]");
  if (rm) return focusRemove(rm.dataset.frm);
  const ar = e.target.closest("[data-farea]");
  if (ar) { focus.area = ar.dataset.farea; return renderFocusBody(); }
  if (e.target.id === "focus-prev" || e.target.id === "focus-next") {
    const i = focus.meta.dates.indexOf(focus.date) + (e.target.id === "focus-next" ? 1 : -1);
    return focusSetDate(focus.meta.dates[i]);
  }
  const svg = e.target.closest("svg[data-chart]");
  if (svg && e.target.classList.contains("hit")) {
    const i = focusChartIndex(svg, e);
    if (i != null) focusSetDate(focus.meta.dates[i]);
  }
});
focusRoot.addEventListener("change", async (e) => {
  if (e.target.id === "focus-date") return focusSetDate(e.target.value);
  if (e.target.id === "focus-t1") { focus.t1 = Number(e.target.value); focusSave(); return focusLoadAll(); }
  if (e.target.id === "focus-src") {
    focus.thSource = e.target.value;
    const st = focus.strategies.find((s) => String(s.id) === e.target.value);
    if (e.target.value === "default" || st) {
      focus.meta.params.forEach((p) => (focus.th[p.key] = st?.params?.[p.setting] ?? p.default));
      if (st && focus.meta.t1_options.includes(st.t1_years) && st.t1_years !== focus.t1) {
        focus.t1 = st.t1_years; focusSave(); return focusLoadAll();
      }
    }
    return renderFocus();
  }
});
focusRoot.addEventListener("input", (e) => {
  const k = e.target.dataset?.th;
  if (!k || e.target.value === "") return;
  const p = focus.meta.params.find((x) => x.key === k);
  focus.th[k] = p.format === "pct" ? Number(e.target.value) / 100 : Number(e.target.value);
  focus.thSource = "manual";
  const src = document.getElementById("focus-src");
  if (src) src.value = "manual";
  renderFocusBody();
});

async function focusSetDate(d) {
  if (!d || d === focus.date) return;
  focus.date = d;
  await focusLoadDist();
  renderFocus();
}

function focusChartIndex(svg, e) {
  const c = focusCharts[Number(svg.dataset.chart)];
  if (!c) return null;
  const r = svg.getBoundingClientRect(), vb = svg.viewBox.baseVal;
  const px = (e.clientX - r.left) * vb.width / r.width;
  const i = Math.round((px - c.L) / c.pw * (c.n - 1));
  return i >= 0 && i < c.n ? i : null;
}

focusRoot.addEventListener("mousemove", (e) => {
  const svg = e.target.closest("svg[data-chart]");
  focusRoot.querySelectorAll(".ftip").forEach((t) => { if (!svg || t.previousElementSibling !== svg) t.hidden = true; });
  focusRoot.querySelectorAll(".xhair").forEach((l) => { if (!svg || !svg.contains(l)) l.setAttribute("visibility", "hidden"); });
  if (!svg) return;
  const i = focusChartIndex(svg, e), c = focusCharts[Number(svg.dataset.chart)];
  if (i == null || !c) return;
  const xh = svg.querySelector(".xhair");
  xh.setAttribute("x1", c.x(i)); xh.setAttribute("x2", c.x(i)); xh.setAttribute("visibility", "visible");
  const tip = svg.nextElementSibling, b = c.band[i];
  tip.innerHTML = `<strong>${quarterLabel(focus.meta.dates[i])}</strong>
    ${c.series.map((s) => `<div><i style="background:${focusColor(s.t)}"></i>${esc(s.t)} <b>${s.values[i] == null ? "–" : c.cfg.fmt(s.values[i])}</b></div>`).join("")}
    ${b ? `<div class="muted">S&amp;P 500: mediana ${c.cfg.fmt(b[1])} (25–75%: ${c.cfg.fmt(b[0])} – ${c.cfg.fmt(b[2])})</div>` : ""}`;
  tip.hidden = false;
  const r = svg.getBoundingClientRect();
  const left = (c.x(i) / svg.viewBox.baseVal.width) * r.width;
  tip.style.left = `${Math.min(r.width - 190, Math.max(0, left + 10))}px`;
});
focusRoot.addEventListener("mouseleave", () => {
  focusRoot.querySelectorAll(".ftip").forEach((t) => (t.hidden = true));
  focusRoot.querySelectorAll(".xhair").forEach((l) => l.setAttribute("visibility", "hidden"));
});

// ---------------------------------------------------------------- init
loadUniverses();
// Indirizzi diretti: #bilancio/KO, #prezzi/KO, #analisi/KO
const HASH_VIEWS = {
  bilancio: (t) => runStatements(t), prezzi: (t) => runPrices(t), analisi: (t) => runAnalyze(t),
  focus: (t) => { t.split(",").forEach((x) => { if (x && !focus.tickers.includes(x.toUpperCase())) focusAdd(x); }); showTab("focus"); },
};
function openFromHash() {
  const [view, ticker, extra, more] = decodeURIComponent(location.hash.slice(1)).split("/");
  if (view === "strategie") {
    const sel = extra === "selezione";
    strat.pendingSelection = sel ? (more || "") : null;
    strat.pendingHolding = extra && !sel ? extra.toUpperCase() : null;
    showTab("strategies"); openStrategies(Number(ticker) || null); return true;
  }
  if (HASH_VIEWS[view] && ticker) { HASH_VIEWS[view](ticker); return true; }
  return false;
}
window.addEventListener("hashchange", openFromHash);
loadCompanies().then(() => {
  if (openFromHash()) return;
  let last = null;
  try { last = localStorage.getItem("vit-company"); } catch { /* ignora */ }
  if (!last) return;
  setCompany(last);
  const active = document.querySelector(".tab.active")?.dataset.tab;
  if (active === "statements") runStatements(last);
  if (active === "prices") runPrices(last);
});
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => {
  // aprendo una vista con un'azienda già scelta, la si carica subito
  const tk = document.getElementById("st-ticker").value;
  if (t.dataset.tab === "statements" && tk && (!stData || stData.ticker !== resolveTicker(tk))) runStatements(tk);
  if (t.dataset.tab === "prices" && tk && pxState.ticker !== resolveTicker(tk)) runPrices(tk);
  if (t.dataset.tab === "prices" && pxState.data) setTimeout(renderPrices, 0); // ridisegna alla larghezza visibile
  if (t.dataset.tab === "strategies") openStrategies();
}));
try { const t = localStorage.getItem("vit-tab"); if (t && document.getElementById("tab-" + t)) showTab(t); } catch { /* ignora */ }
if (document.getElementById("tab-strategies").classList.contains("active")) openStrategies();
