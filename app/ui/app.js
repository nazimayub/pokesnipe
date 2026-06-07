"use strict";

// ---- pywebview bridge ------------------------------------------------------
function api() {
  return new Promise((resolve) => {
    if (window.pywebview && window.pywebview.api) return resolve(window.pywebview.api);
    window.addEventListener("pywebviewready", () => resolve(window.pywebview.api), { once: true });
  });
}
async function call(method, ...args) {
  const a = await api();
  return a[method](...args);
}

// ---- state -----------------------------------------------------------------
const S = {
  config: { settings: {}, watches: [] },
  currentWatchId: null,
  lastResult: null,
  editingId: null,
};

// ---- helpers ---------------------------------------------------------------
const $ = (id) => document.getElementById(id);
const yen = (v) => (v === null || v === undefined ? "—" : "¥" + Number(v).toLocaleString());
const esc = (s) => (s || "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
const splitCsv = (s) => (s || "").split(",").map((x) => x.trim()).filter(Boolean);

function fmtTime(secs) {
  if (secs === null || secs === undefined) return "?";
  if (secs <= 0) return "ended";
  const d = Math.floor(secs / 86400), h = Math.floor((secs % 86400) / 3600), m = Math.floor((secs % 3600) / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}
function timeClass(secs) {
  if (secs === null || secs === undefined) return "";
  if (secs <= 3600) return "time-urgent";
  if (secs <= 6 * 3600) return "time-soon";
  return "";
}
function toast(msg) {
  const t = $("toast");
  t.textContent = msg; t.classList.remove("hidden");
  clearTimeout(t._t); t._t = setTimeout(() => t.classList.add("hidden"), 2600);
}
function setStatus(html) { $("status").innerHTML = html; }

// ---- config load -----------------------------------------------------------
async function loadConfig() {
  S.config = await call("get_config");
  renderWatchList();
}

function renderWatchList() {
  const ul = $("watchList");
  ul.innerHTML = "";
  if (!S.config.watches.length) {
    ul.innerHTML = `<div class="hint" style="padding:6px">No saved watches yet.</div>`;
    return;
  }
  for (const w of S.config.watches) {
    const li = document.createElement("li");
    li.className = "watch-item" + (w.id === S.currentWatchId ? " active" : "");
    li.innerHTML = `
      <div class="wi-top">
        <div class="wi-name">${esc(w.name || w.query)}</div>
        <div class="wi-actions">
          <button class="icon-btn" data-edit title="Edit">✎</button>
          <button class="icon-btn" data-del title="Delete">🗑</button>
        </div>
      </div>
      <div class="wi-query">${esc(w.query)}</div>`;
    li.addEventListener("click", (e) => {
      if (e.target.closest("[data-edit]")) return openWatchModal(w);
      if (e.target.closest("[data-del]")) return delWatch(w);
      runWatch(w.id);
    });
    ul.appendChild(li);
  }
}

// ---- running ---------------------------------------------------------------
async function runWatch(id) {
  S.currentWatchId = id;
  renderWatchList();
  showLoading();
  setStatus(`<span class="spinner"></span>scraping…`);
  try {
    const res = await call("run_watch", id);
    S.lastResult = res;
    renderResult(res);
  } catch (e) {
    renderError(e);
  }
  setStatus("");
}

async function runAdhoc() {
  const q = $("quickQuery").value.trim();
  if (!q) return toast("Type a search first");
  S.currentWatchId = null;
  renderWatchList();
  showLoading();
  setStatus(`<span class="spinner"></span>scraping…`);
  try {
    const res = await call("run_adhoc", { query: q, sort: "end_soon", max_results: 40 });
    S.lastResult = res;
    renderResult(res);
  } catch (e) { renderError(e); }
  setStatus("");
}

async function refreshAll() {
  if (!S.config.watches.length) return toast("No watches to refresh");
  setStatus(`<span class="spinner"></span>refreshing all…`);
  try {
    const all = await call("run_all");
    const total = all.reduce((n, r) => n + (r.count || 0), 0);
    toast(`Refreshed ${all.length} watches · ${total} listings`);
    if (S.currentWatchId) {
      const r = all.find((x) => x.watch_id === S.currentWatchId);
      if (r) { S.lastResult = r; renderResult(r); }
    }
  } catch (e) { renderError(e); }
  setStatus("");
}

// ---- rendering -------------------------------------------------------------
function showLoading() {
  $("empty").classList.add("hidden");
  $("compsBar").classList.add("hidden");
  $("resultsHead").classList.add("hidden");
  $("results").innerHTML = `<div class="hint" style="padding:20px"><span class="spinner"></span>Fetching live auctions and sold comps…</div>`;
}
function renderError(e) {
  $("results").innerHTML = `<div class="reason" style="color:var(--red)">Error: ${esc(String(e && e.message || e))}</div>`;
}

function renderResult(res) {
  $("empty").classList.add("hidden");
  if (res.error) { renderError(res.error); $("compsBar").classList.add("hidden"); $("resultsHead").classList.add("hidden"); return; }
  renderCompsBar(res.markets || { all: res.stats }, res.comps_error);
  renderHead(res);
  renderCards();
  renderHistory(res.watch_id);
}

// SVG sparkline of market value over time for a saved watch
async function renderHistory(watchId) {
  const bar = $("compsBar");
  const old = document.getElementById("histWrap");
  if (old) old.remove();
  if (!watchId) return;
  let hist = [];
  try { hist = await call("get_history", watchId); } catch { return; }
  const pts = hist.filter((h) => h.market || h.raw).map((h) => h.raw || h.market);
  if (pts.length < 2) return;
  const w = 150, h = 36, min = Math.min(...pts), max = Math.max(...pts), span = Math.max(1, max - min);
  const step = w / (pts.length - 1);
  const path = pts.map((v, i) => `${i ? "L" : "M"}${(i * step).toFixed(1)},${(h - ((v - min) / span) * h).toFixed(1)}`).join(" ");
  const first = pts[0], last = pts[pts.length - 1];
  const delta = first ? Math.round(((last - first) / first) * 100) : 0;
  const arrow = delta > 0 ? "▲" : delta < 0 ? "▼" : "▬";
  const cls = delta > 0 ? "up" : delta < 0 ? "down" : "flat";
  const wrap = document.createElement("div");
  wrap.id = "histWrap";
  wrap.className = "cb-metric hist";
  wrap.innerHTML = `<span class="k">Market trend <span class="hint">${pts.length} pts</span></span>
    <span class="v" style="display:flex;align-items:center;gap:8px">
      <svg width="${w}" height="${h}" class="spark"><path d="${path}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>
      <span class="trend ${cls}">${arrow} ${Math.abs(delta)}%</span>
    </span>`;
  bar.appendChild(wrap);
}

function marketBlock(label, s) {
  if (!s || !s.market_value) return "";
  return `<div class="cb-metric"><span class="k">${label} market <span class="conf ${s.confidence}">${s.confidence}</span></span>
    <span class="v big">${yen(s.market_value)}</span>
    <span class="hint">${yen(s.p25)}–${yen(s.p75)} · n=${s.n_used}</span></div>`;
}

function renderCompsBar(markets, compsErr) {
  const bar = $("compsBar");
  bar.classList.remove("hidden");
  const raw = markets.raw, graded = markets.graded, all = markets.all;
  const primary = raw && raw.market_value ? raw : all;
  if ((!primary || !primary.market_value) && (!graded || !graded.market_value)) {
    bar.innerHTML = `<div class="cb-metric"><span class="k">Comps</span><span class="v">No usable sold data</span></div>
      <div class="hint">${compsErr ? "comps lookup failed — " : ""}Try a broader query or fewer “must include” words.</div>`;
    return;
  }
  let blocks = "";
  if (raw && raw.market_value) blocks += marketBlock("Raw", raw);
  if (graded && graded.market_value) blocks += marketBlock("Graded", graded);
  if (!raw && all && all.market_value) blocks += marketBlock("All", all);
  // per-grade and per-type chips
  let chips = "";
  const bg = markets.by_grade || {};
  const gkeys = Object.keys(bg);
  if (gkeys.length) {
    chips += `<div class="cb-metric"><span class="k">By grade</span><span class="v" style="font-size:13px">` +
      gkeys.map((g) => `<span class="pill grade">${g}: ${yen(bg[g].market_value)}</span>`).join(" ") + `</span></div>`;
  }
  const bt = markets.by_type || {};
  const icons = { single: "🃏", sealed: "📦", lot: "🗃", accessory: "🎴" };
  const tkeys = Object.keys(bt).filter((t) => !(raw && t === "single"));
  if (tkeys.length) {
    chips += `<div class="cb-metric"><span class="k">By type</span><span class="v" style="font-size:13px">` +
      tkeys.map((t) => `<span class="pill type">${icons[t] || ""} ${t}: ${yen(bt[t].market_value)} (n${bt[t].n})</span>`).join(" ") + `</span></div>`;
  }
  const s = primary.market_value ? primary : graded;
  const span = Math.max(1, s.high - s.low);
  const pos = (v) => Math.max(0, Math.min(100, ((v - s.low) / span) * 100));
  bar.innerHTML = blocks + chips + `
    <div class="cb-spark">
      <div class="range-track">
        <div class="range-fill" style="left:${pos(s.p25)}%;width:${pos(s.p75) - pos(s.p25)}%"></div>
        <div class="range-mark" style="left:${pos(s.market_value)}%"></div>
      </div>
      <div class="range-labels"><span>${yen(s.low)}</span><span>median</span><span>${yen(s.high)}</span></div>
    </div>`;
}

function renderHead(res) {
  $("resultsHead").classList.remove("hidden");
  $("resultsTitle").textContent = res.name || res.query;
  const t = res.fetched_at ? new Date(res.fetched_at).toLocaleTimeString() : "";
  $("resultsMeta").textContent = `${res.count} listings · query “${res.query}” · updated ${t}`;
}

function currentListings() {
  if (!S.lastResult) return [];
  let rows = S.lastResult.listings.slice();
  if ($("onlyActionable").checked) {
    rows = rows.filter((r) => ["BID", "WATCH"].includes(r.rec.decision));
  }
  const tf = $("typeFilter").value;
  if (tf) rows = rows.filter((r) => r.rec.item_type === tf);
  if ($("hideWeak").checked) rows = rows.filter((r) => (r.rec.relevance ?? 1) >= 0.4);
  const by = $("sortBy").value;
  const key = {
    deal_score: (r) => -r.rec.deal_score,
    ends: (r) => (r.ends_in_seconds ?? 9e9),
    current_price: (r) => (r.current_price ?? 9e15),
    headroom: (r) => -(r.rec.headroom ?? -9e15),
  }[by];
  rows.sort((a, b) => key(a) - key(b));
  return rows;
}

function renderCards() {
  const rows = currentListings();
  const wrap = $("results");
  if (!rows.length) { wrap.innerHTML = `<div class="hint" style="padding:20px">No listings match the current filters.</div>`; return; }
  wrap.innerHTML = "";
  for (const r of rows) wrap.appendChild(card(r));
}

function card(row) {
  const rec = row.rec;
  const dec = rec.decision.toLowerCase();
  const el = document.createElement("div");
  el.className = "card " + dec;
  const allin = rec.all_in ? rec.all_in.total_jpy : null;
  const usd = rec.all_in && rec.all_in.total_usd ? ` ($${rec.all_in.total_usd})` : "";
  const img = row.image_url ? `<img class="thumb" src="${esc(row.image_url)}" referrerpolicy="no-referrer" onerror="this.style.visibility='hidden'">`
                            : `<div class="thumb"></div>`;
  const typeIcon = { single: "🃏", sealed: "📦", lot: "🗃", accessory: "🎴" }[rec.item_type] || "";
  const typeTag = rec.item_type && rec.item_type !== "single" ? `<span class="pill type">${typeIcon} ${esc(rec.item_type)}</span>` : "";
  const gradeTag = row.grade ? `<span class="pill grade">${esc(row.grade)}</span>` : "";
  const relPct = Math.round((rec.relevance ?? 1) * 100);
  const relCls = relPct < 40 ? "rel-low" : relPct < 70 ? "rel-mid" : "rel-hi";
  const relTag = `<span class="pill ${relCls}" title="title match vs your query">⌖ ${relPct}%</span>`;
  const cohortTag = rec.cohort && rec.market_value ? `<span class="pill">vs ${esc(rec.cohort)}</span>` : "";
  const buyout = row.buyout_price ? `<span class="pill">即決 ${yen(row.buyout_price)}</span>` : "";
  const caution = rec.caution ? `<div class="caution">⚠ ${esc(rec.caution)}</div>` : "";
  el.innerHTML = `
    <div class="card-top">
      ${img}
      <div>
        <div class="card-title">${esc(row.title)}</div>
        <div class="card-sub">
          <span class="badge ${dec}">${rec.decision}</span>
          ${typeTag}${gradeTag}
          <span class="pill ${timeClass(row.ends_in_seconds)}">⏱ ${fmtTime(row.ends_in_seconds)}</span>
          <span class="pill">${row.bids} bids</span>
          ${relTag}
          ${buyout}
        </div>
      </div>
    </div>
    <div class="card-grid">
      <div class="cell"><div class="k">Current</div><div class="v">${yen(row.current_price)}</div></div>
      <div class="cell"><div class="k">Recommended max ${cohortTag}</div><div class="v maxbid">${yen(rec.max_bid)}</div></div>
      <div class="cell"><div class="k">Headroom</div><div class="v ${rec.headroom > 0 ? "green" : ""}">${rec.headroom === null ? "—" : yen(rec.headroom)}</div></div>
      <div class="cell"><div class="k">All-in est.</div><div class="v">${yen(allin)}${usd}</div></div>
    </div>
    ${caution}
    <div class="reason">${esc(rec.reason)}</div>
    <div class="reason score-wrap">
      <span class="hint">deal</span>
      <span class="score-bar"><span class="score-fill" style="width:${rec.deal_score}%"></span></span>
      <span class="hint">${rec.deal_score}</span>
    </div>
    <div class="card-foot">
      <button class="btn buyee" data-buyee>Open on Buyee →</button>
      <button class="btn ghost" data-yahoo>Yahoo</button>
    </div>`;
  el.querySelector("[data-buyee]").addEventListener("click", () => { call("open_url", row.buyee_url); toast("Opening Buyee…"); });
  el.querySelector("[data-yahoo]").addEventListener("click", () => call("open_url", row.yahoo_url));
  return el;
}

// ---- watch modal -----------------------------------------------------------
function openWatchModal(w) {
  S.editingId = w ? w.id : null;
  $("watchModalTitle").textContent = w ? "Edit watch" : "New watch";
  const g = (k, d = "") => (w && w[k] !== null && w[k] !== undefined ? w[k] : d);
  $("w_name").value = g("name");
  $("w_query").value = g("query");
  $("w_comps").value = g("comps_query");
  $("w_require").value = (g("require_keywords", []) || []).join(", ");
  $("w_exclude").value = (g("exclude_keywords", []) || []).join(", ");
  $("w_within").value = g("ends_within_hours", "");
  $("w_pmax").value = g("price_max", "");
  $("w_pmin").value = g("price_min", "");
  $("w_sort").value = g("sort", "end_soon");
  $("w_max").value = g("max_results", 40);
  $("w_factor").value = g("target_factor", "");
  const types = new Set(g("include_types", []) || []);
  document.querySelectorAll(".w_type").forEach((c) => { c.checked = types.has(c.value); });
  $("watchModal").classList.remove("hidden");
}
function numOrNull(id) { const v = $(id).value.trim(); return v === "" ? null : Number(v); }

async function saveWatch() {
  const payload = {
    name: $("w_name").value.trim(),
    query: $("w_query").value.trim(),
    comps_query: $("w_comps").value.trim(),
    require_keywords: splitCsv($("w_require").value),
    exclude_keywords: splitCsv($("w_exclude").value),
    include_types: Array.from(document.querySelectorAll(".w_type:checked")).map((c) => c.value),
    ends_within_hours: numOrNull("w_within"),
    price_max: numOrNull("w_pmax"),
    price_min: numOrNull("w_pmin"),
    sort: $("w_sort").value,
    max_results: Number($("w_max").value) || 40,
    target_factor: numOrNull("w_factor"),
    enabled: true,
  };
  if (!payload.query) return toast("A search query is required");
  if (S.editingId) {
    await call("update_watch", S.editingId, payload);
    toast("Watch updated");
  } else {
    const w = await call("add_watch", payload);
    S.currentWatchId = w.id;
  }
  $("watchModal").classList.add("hidden");
  await loadConfig();
  if (S.currentWatchId) runWatch(S.currentWatchId);
}

async function delWatch(w) {
  await call("delete_watch", w.id);
  if (S.currentWatchId === w.id) { S.currentWatchId = null; S.lastResult = null; $("empty").classList.remove("hidden"); $("compsBar").classList.add("hidden"); $("resultsHead").classList.add("hidden"); $("results").innerHTML = ""; }
  await loadConfig();
  toast("Watch deleted");
}

// ---- settings modal --------------------------------------------------------
function openSettings() {
  const r = S.config.settings.rec || {}, f = S.config.settings.fees || {};
  $("s_factor").value = r.target_factor ?? 0.85;
  $("s_round").value = r.bid_increment ?? 100;
  $("s_mincomps").value = r.min_comps ?? 4;
  $("s_exfixed").checked = r.exclude_fixed_price ?? true;
  $("s_exflea").checked = r.exclude_fleamarket ?? true;
  $("f_service").value = f.service_fee_jpy ?? 300;
  $("f_servicepct").value = f.service_fee_pct ?? 0;
  $("f_paypct").value = f.payment_fee_pct ?? 0;
  $("f_domestic").value = f.domestic_shipping_jpy ?? 700;
  $("f_intl").value = f.intl_shipping_jpy ?? 0;
  $("f_fx").value = f.jpy_per_usd ?? 0;
  $("settingsModal").classList.remove("hidden");
}
async function saveSettings() {
  const patch = {
    rec: {
      target_factor: Number($("s_factor").value) || 0.85,
      bid_increment: Number($("s_round").value) || 100,
      min_comps: Number($("s_mincomps").value) || 4,
      exclude_fixed_price: $("s_exfixed").checked,
      exclude_fleamarket: $("s_exflea").checked,
    },
    fees: {
      service_fee_jpy: Number($("f_service").value) || 0,
      service_fee_pct: Number($("f_servicepct").value) || 0,
      payment_fee_pct: Number($("f_paypct").value) || 0,
      domestic_shipping_jpy: Number($("f_domestic").value) || 0,
      intl_shipping_jpy: Number($("f_intl").value) || 0,
      jpy_per_usd: Number($("f_fx").value) || 0,
    },
  };
  await call("update_settings", patch);
  S.config = await call("get_config");
  $("settingsModal").classList.add("hidden");
  toast("Settings saved");
  if (S.currentWatchId) runWatch(S.currentWatchId);
}

// ---- wire up ---------------------------------------------------------------
function init() {
  $("btnNewWatch").addEventListener("click", () => openWatchModal(null));
  $("btnSaveWatch").addEventListener("click", saveWatch);
  $("btnSettings").addEventListener("click", openSettings);
  $("btnSaveSettings").addEventListener("click", saveSettings);
  $("btnRefreshAll").addEventListener("click", refreshAll);
  $("btnQuick").addEventListener("click", runAdhoc);
  $("quickQuery").addEventListener("keydown", (e) => { if (e.key === "Enter") runAdhoc(); });
  $("onlyActionable").addEventListener("change", renderCards);
  $("sortBy").addEventListener("change", renderCards);
  $("typeFilter").addEventListener("change", renderCards);
  $("hideWeak").addEventListener("change", renderCards);
  document.querySelectorAll("[data-close]").forEach((b) =>
    b.addEventListener("click", () => b.closest(".modal").classList.add("hidden")));
  document.querySelectorAll(".modal").forEach((m) =>
    m.addEventListener("click", (e) => { if (e.target === m) m.classList.add("hidden"); }));
  loadConfig();
}
init();
