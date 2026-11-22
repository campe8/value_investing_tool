"use strict";

// ---------------------------------------------------------------- parametri
const DEFAULTS = {
  target_return: 0.15, min_margin_of_safety: 0.25, discount_rate: 0.10,
  max_growth: 0.15, terminal_growth: 0.03, exit_multiple: 15,
};
const PCT_FIELDS = ["target_return", "min_margin_of_safety", "discount_rate", "max_growth", "terminal_growth"];

function loadSettings() {
  try {
    const s = JSON.parse(localStorage.getItem("vit-settings") || "{}");
    return { ...DEFAULTS, ...s };
  } catch { return { ...DEFAULTS }; }
}
function saveSettings(s) {
  try { localStorage.setItem("vit-settings", JSON.stringify(s)); } catch { /* storage non disponibile */ }
}
let settings = loadSettings();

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
    default: return fmtNum(v);
  }
}

// ---------------------------------------------------------------- API
async function api(path, body) {
  const opts = body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {};
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : `Errore ${res.status}`);
  return data;
}
const settingsQuery = () => new URLSearchParams(Object.entries(settings).map(([k, v]) => [k, String(v)])).toString();

// ---------------------------------------------------------------- tabs
function showTab(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  document.querySelectorAll(".panel").forEach((p) => p.classList.toggle("active", p.id === "tab-" + name));
  try { localStorage.setItem("vit-tab", name); } catch { /* ignora */ }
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
  const refresh = document.getElementById("analyze-refresh").checked;
  try {
    const r = await api(`/api/analyze/${encodeURIComponent(ticker)}?${settingsQuery()}${refresh ? "&refresh=true" : ""}`);
    analyzeOut.innerHTML = renderAnalysis(r);
    bindQuestions(r.ticker);
    bindGoto(analyzeOut, r.ticker);
    setCompany(r.ticker);
  } catch (e) {
    analyzeOut.innerHTML = `<div class="error">${esc(e.message)}</div>`;
  }
}
analyzeForm.addEventListener("submit", (e) => { e.preventDefault(); runAnalyze(document.getElementById("ticker-input").value); });

function scoreBar(label, v) {
  const color = v == null ? "var(--muted)" : v >= 70 ? "var(--good)" : v >= 50 ? "var(--warn)" : "var(--bad)";
  return `<div class="score"><div class="row"><span>${label}</span><strong>${v == null ? "–" : nf(0).format(v)}/100</strong></div>
    <div class="bar"><span style="width:${v ?? 0}%;background:${color}"></span></div></div>`;
}

function renderChecks(checks, cat, cur) {
  const items = checks.filter((c) => c.category === cat);
  if (!items.length) return "";
  return items.map((c) => {
    const icon = c.passed === true ? `<span class="icon ok">✓</span>` : c.passed === false ? `<span class="icon ko">✗</span>` : `<span class="icon na">–</span>`;
    return `<div class="check">${icon}
      <div><span class="lbl">${esc(c.label)}</span><span class="src">${esc(c.source)}</span>
        <div class="exp">${esc(c.explanation)}</div></div>
      <div class="v">${fmtCheckValue(c, cur)}${c.threshold ? `<small>soglia ${esc(c.threshold)}</small>` : ""}${c.weight === 0 ? "<small>informativo</small>" : ""}</div>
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
    ${scoreBar("Qualità del business", s.qualita)}${scoreBar("Solidità finanziaria", s.solidita)}
    ${scoreBar("Convenienza del prezzo", s.valutazione)}${scoreBar("Totale", s.totale)}</div></div>`;

  html += `<div class="grid-2">
    <div class="card"><h2>Qualità del business</h2>${renderChecks(r.checks, "qualita", cur)}</div>
    <div>
      <div class="card"><h2>Solidità finanziaria</h2>${renderChecks(r.checks, "solidita", cur)}</div>
      <div class="card"><h2>Prezzo e valutazione</h2>${renderChecks(r.checks, "valutazione", cur)}</div>
    </div>
  </div>`;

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
    document.getElementById("pf-universe").innerHTML = `<option value="">— nessuno (solo ticker aggiuntivi) —</option>` + opts;
    document.getElementById("screen-universe").value = list[0]?.id || "";
    document.getElementById("pf-universe").value = list[0]?.id || "";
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
    <th class="num">Qualità</th><th class="num">Solidità</th><th class="num">Totale</th></tr></thead><tbody>
    ${data.results.map((r) => `<tr class="clickable" data-ticker="${esc(r.ticker)}">
      <td><strong>${esc(r.ticker)}</strong><br><span class="hint">${esc(r.name)}</span></td>
      <td>${badge(r.verdict)}</td>
      <td class="num">${fmtMoney(r.price, r.currency)}</td>
      <td class="num">${fmtMoney(r.metrics.intrinsic_value, r.currency)}</td>
      <td class="num ${cls(r.metrics.margin_of_safety)}">${fmtPct(r.metrics.margin_of_safety)}</td>
      <td class="num">${fmtPct(r.metrics.expected_return)}</td>
      <td class="num">${fmtMoney(r.metrics.buy_below_price, r.currency)}</td>
      <td class="num">${fmtNum(r.scores.qualita, 0)}</td>
      <td class="num">${fmtNum(r.scores.solidita, 0)}</td>
      <td class="num"><strong>${fmtNum(r.scores.totale, 0)}</strong></td></tr>`).join("")}
    </tbody></table></div><p class="hint">Clicca su una riga per l'analisi completa.</p></div>`;
  if (data.errors.length) {
    html += `<div class="card"><h2>Titoli non analizzati (${data.errors.length})</h2><ul>
      ${data.errors.map((e) => `<li><strong>${esc(e.ticker)}</strong>: <span class="hint">${esc(e.error)}</span></li>`).join("")}</ul></div>`;
  }
  return html;
}

// ---------------------------------------------------------------- portafoglio
document.getElementById("portfolio-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = document.getElementById("portfolio-result");
  const btn = e.submitter; btn.disabled = true;
  out.innerHTML = `<div class="loading">Analisi dei titoli e costruzione del portafoglio…</div>`;
  try {
    const data = await api("/api/portfolio", {
      universe: document.getElementById("pf-universe").value || null,
      tickers: parseTickers(document.getElementById("pf-tickers").value),
      capital: Number(document.getElementById("pf-capital").value),
      base_currency: document.getElementById("pf-currency").value,
      max_positions: Number(document.getElementById("pf-maxpos").value),
      max_weight: Number(document.getElementById("pf-maxw").value) / 100,
      max_sector: Number(document.getElementById("pf-maxs").value) / 100,
      settings,
    });
    out.innerHTML = renderPortfolio(data);
    out.querySelectorAll("tr[data-ticker]").forEach((tr) => tr.addEventListener("click", () => runAnalyze(tr.dataset.ticker)));
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally { btn.disabled = false; }
});

function renderPortfolio(p) {
  const bc = p.base_currency;
  let html = `<div class="card"><div class="kpis">
    <div class="kpi"><div class="lbl">Investito</div><div class="val">${fmtMoney(p.invested, bc, 0)}</div></div>
    <div class="kpi"><div class="lbl">Liquidità</div><div class="val">${fmtMoney(p.cash, bc, 0)} <span class="hint">(${fmtPct(p.cash_weight, 0)})</span></div></div>
    <div class="kpi"><div class="lbl">Rend. atteso parte investita</div><div class="val">${fmtPct(p.expected_return_invested)}</div></div>
    <div class="kpi"><div class="lbl">Rend. atteso totale</div><div class="val">${fmtPct(p.expected_return_total)}</div></div>
  </div>${p.message ? `<div class="verdict-box">${esc(p.message)}</div>` : ""}</div>`;
  if (p.positions.length) {
    html += `<div class="card"><h2>Titoli da acquistare</h2><div class="table-wrap"><table><thead><tr>
      <th>Titolo</th><th>Settore</th><th class="num">Prezzo</th><th class="num">N° azioni</th><th class="num">Importo (${esc(bc)})</th>
      <th class="num">Peso</th><th class="num">Rend. atteso</th><th class="num">Margine sicurezza</th><th class="num">Comprare sotto</th></tr></thead><tbody>
      ${p.positions.map((x) => `<tr class="clickable" data-ticker="${esc(x.ticker)}">
        <td><strong>${esc(x.ticker)}</strong><br><span class="hint">${esc(x.name)}</span></td><td>${esc(x.sector)}</td>
        <td class="num">${fmtMoney(x.price, x.currency)}</td><td class="num"><strong>${x.shares}</strong></td>
        <td class="num">${fmtNum(x.amount, 0)}</td><td class="num">${fmtPct(x.weight)}</td>
        <td class="num">${fmtPct(x.expected_return)}</td><td class="num">${fmtPct(x.margin_of_safety)}</td>
        <td class="num">${fmtMoney(x.buy_below_price, x.currency)}</td></tr>`).join("")}
      </tbody></table></div>
      <p class="hint">Se il prezzo sale sopra "Comprare sotto", meglio rimandare l'acquisto. Un numero di azioni pari a 0 indica capitale insufficiente per quel titolo.</p></div>`;
  }
  if (p.watchlist.length) {
    html += `<div class="card"><h2>Lista d'attesa: ottime aziende, oggi troppo care</h2><div class="table-wrap"><table><thead><tr>
      <th>Titolo</th><th class="num">Prezzo</th><th class="num">Comprare sotto</th><th class="num">Distanza</th><th class="num">Qualità</th></tr></thead><tbody>
      ${p.watchlist.map((w) => {
        const dist = w.buy_below_price ? w.price / w.buy_below_price - 1 : null;
        return `<tr class="clickable" data-ticker="${esc(w.ticker)}"><td><strong>${esc(w.ticker)}</strong><br><span class="hint">${esc(w.name)}</span></td>
          <td class="num">${fmtMoney(w.price, w.currency)}</td><td class="num">${fmtMoney(w.buy_below_price, w.currency)}</td>
          <td class="num neg">${dist == null ? "–" : "+" + fmtPct(dist, 0)}</td><td class="num">${fmtNum(w.quality, 0)}</td></tr>`;
      }).join("")}</tbody></table></div></div>`;
  }
  return html;
}

// ---------------------------------------------------------------- form parametri
const settingsForm = document.getElementById("settings-form");
function fillSettingsForm() {
  for (const [k, v] of Object.entries(settings)) {
    const el = settingsForm.elements[k];
    if (el) el.value = PCT_FIELDS.includes(k) ? +(v * 100).toFixed(2) : v;
  }
}
settingsForm.addEventListener("submit", (e) => {
  e.preventDefault();
  const s = {};
  for (const k of Object.keys(DEFAULTS)) {
    const v = Number(settingsForm.elements[k].value);
    s[k] = PCT_FIELDS.includes(k) ? v / 100 : v;
  }
  if (s.terminal_growth >= s.discount_rate) {
    document.getElementById("settings-saved").textContent = "La crescita perpetua deve essere inferiore al tasso di sconto.";
    return;
  }
  settings = s; saveSettings(s);
  document.getElementById("settings-saved").textContent = "Salvato ✓";
  setTimeout(() => (document.getElementById("settings-saved").textContent = ""), 2000);
});
document.getElementById("settings-reset").addEventListener("click", () => {
  settings = { ...DEFAULTS }; saveSettings(settings); fillSettingsForm();
});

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
// Fonte preferita: "sec" (storico completo, predefinita se disponibile) o "yahoo" (tutte le voci, ultimi anni)
let stSource = "sec";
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
    stData = await api(`/api/statements/${encodeURIComponent(ticker)}${stSource === "yahoo" ? "?source=yahoo" : ""}`);
    renderStatements();
  } catch (e) {
    stData = null;
    out.innerHTML = `<div class="error">${esc(e.message)}</div>`;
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
  const sectionKey = (id) => id.replace(/^sec_/, "");  // stessa sotto-scheda per entrambe le fonti
  const sec = d.sections.find((s) => sectionKey(s.id) === stSection) || d.sections[0];
  const isSec = d.source === "sec";
  const q = stQuery.trim().toLowerCase();
  const rows = sec.rows.filter((r) => (!stOnlyKey || r.key_item) && (!q || r.label.toLowerCase().includes(q)));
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
        <button type="button" data-source="sec" class="${isSec ? "on" : ""}">SEC · storico completo</button>
        <button type="button" data-source="yahoo" class="${isSec ? "" : "on"}">Yahoo Finance · tutte le voci</button>
      </div></div>` : ""}
    <nav class="subtabs" role="tablist">
      ${d.sections.map((s) => `<button type="button" role="tab" class="subtab${s.id === sec.id ? " active" : ""}" data-section="${s.id}"
        aria-selected="${s.id === sec.id}">${esc(s.title)} <span class="count">${s.rows.length}</span></button>`).join("")}
    </nav>
    <div class="table-tools">
      <input id="st-search" type="search" placeholder="Cerca voce (es. revenue, debt, capex)" value="${esc(stQuery)}">
      <label class="chk"><input type="checkbox" id="st-keyonly" ${stOnlyKey ? "checked" : ""}> solo voci principali</label>
    </div>
    ${d.years.length ? `<div class="table-wrap statement-wrap"><table class="statement">
      <thead><tr><th>Voce</th>${d.years.map((y) => `<th class="num">${y}</th>`).join("")}</tr></thead>
      <tbody>${rows.map((r) => {
        const unit = unitFor(r.kind, d.currency);
        return `<tr class="${r.key_item ? "key" : ""}"><td title="${esc(r.key)}">${esc(r.label)}${unit ? ` <span class="unit">${esc(unit)}</span>` : ""}</td>
          ${d.years.map((y) => { const v = r.values[y]; return `<td class="num${v != null && v < 0 ? " negv" : ""}">${fmtItem(v, r.kind)}</td>`; }).join("")}</tr>`;
      }).join("") || `<tr><td colspan="${d.years.length + 1}" class="hint">Nessuna voce corrisponde alla ricerca.</td></tr>`}</tbody>
    </table></div>` : `<p class="hint">Nessun bilancio disponibile per questo titolo.</p>`}
    <p class="hint">${isSec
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
    out.innerHTML = `<div class="error">${esc(e.message)}</div>`;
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
  drawLineChart(document.getElementById("px-chart"), pts.map((p) => ({ date: p.date, v: p[series] })),
    { currency: cur, log: document.getElementById("px-log").checked, label: seriesLabel, fmtDate });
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

function drawLineChart(el, pts, opt) {
  const NS = "http://www.w3.org/2000/svg";
  const W = Math.max(el.clientWidth, 280), H = 300;
  const m = { t: 12, r: 16, b: 28, l: 60 };
  const iw = W - m.l - m.r, ih = H - m.t - m.b;
  const xs = pts.map((p) => new Date(p.date + "T00:00:00").getTime());
  const vs = pts.map((p) => p.v);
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

  // linea
  const dPath = pts.map((p, i) => `${i ? "L" : "M"}${X(xs[i]).toFixed(1)},${Y(p.v).toFixed(1)}`).join("");
  mk("path", { d: dPath, class: "series-line" }, svg);

  // hover
  const cross = mk("line", { y1: m.t, y2: m.t + ih, class: "crosshair", visibility: "hidden" }, svg);
  const dot = mk("circle", { r: 4.5, class: "hover-dot", visibility: "hidden" }, svg);
  const hit = mk("rect", { x: m.l, y: m.t, width: iw, height: ih, fill: "transparent" }, svg);
  el.replaceChildren(svg);
  const tip = document.createElement("div");
  tip.className = "chart-tip"; tip.hidden = true;
  const tv = document.createElement("strong"), td = document.createElement("span");
  tip.append(tv, td); el.appendChild(tip);

  let idx = pts.length - 1;
  const show = (i) => {
    idx = Math.max(0, Math.min(pts.length - 1, i));
    const x = X(xs[idx]), y = Y(pts[idx].v);
    cross.setAttribute("x1", x); cross.setAttribute("x2", x); cross.setAttribute("visibility", "visible");
    dot.setAttribute("cx", x); dot.setAttribute("cy", y); dot.setAttribute("visibility", "visible");
    tv.textContent = fmtMoney(pts[idx].v, opt.currency);
    td.textContent = `${opt.label} · ${opt.fmtDate(pts[idx].date)}`;
    tip.hidden = false;
    const scale = el.clientWidth / W;
    const left = x * scale, tw = tip.offsetWidth;
    tip.style.left = `${Math.min(Math.max(left - tw / 2, 0), el.clientWidth - tw)}px`;
    tip.style.top = `${Math.max(y * scale - 58, 0)}px`;
  };
  const hide = () => { cross.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); tip.hidden = true; };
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
  resizeTimer = setTimeout(() => { if (pxState.data && document.getElementById("tab-prices").classList.contains("active")) renderPrices(); }, 200);
});

// ---------------------------------------------------------------- init
fillSettingsForm();
loadUniverses();
// Indirizzi diretti: #bilancio/KO, #prezzi/KO, #analisi/KO
const HASH_VIEWS = { bilancio: (t) => runStatements(t), prezzi: (t) => runPrices(t), analisi: (t) => runAnalyze(t) };
function openFromHash() {
  const [view, ticker] = decodeURIComponent(location.hash.slice(1)).split("/");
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
}));
try { const t = localStorage.getItem("vit-tab"); if (t && document.getElementById("tab-" + t)) showTab(t); } catch { /* ignora */ }
