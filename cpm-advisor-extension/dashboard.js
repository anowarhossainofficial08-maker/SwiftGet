'use strict';
const { normalizeApi, parseCsv, analyze, money, pct, fmtInt, num } = window.Advisor;
const API_URL = 'https://api3.adsterra.com/publisher/stats.json';
const $ = (id) => document.getElementById(id);

const store = {
  get: (keys) => new Promise(res => chrome.storage.local.get(keys, res)),
  set: (obj) => new Promise(res => chrome.storage.local.set(obj, res)),
};

let state = { rows: [], prevRows: [], costs: {}, sort: { key: 'rank', dir: 1 }, source: '', result: null };

// ---------- helpers ----------
function ymd(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}
function addDays(d, n) { const x = new Date(d); x.setDate(x.getDate() + n); return x; }
function showStatus(msg, kind = 'info') {
  const el = $('status');
  el.hidden = !msg;
  el.className = 'status ' + kind;
  el.textContent = msg || '';
}
function toast(msg) {
  const t = $('toast');
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, 1800);
}
function flag(code) {
  if (!/^[A-Z]{2}$/.test(code)) return '🏳';
  return String.fromCodePoint(...[...code].map(c => 0x1f1e6 + c.charCodeAt(0) - 65));
}

// ---------- Adsterra API ----------
async function fetchStats(key, start, end) {
  const url = new URL(API_URL);
  url.searchParams.set('start_date', ymd(start));
  url.searchParams.set('finish_date', ymd(end));
  url.searchParams.set('group_by', 'country');
  let res;
  try {
    res = await fetch(url, { headers: { 'X-API-Key': key, Accept: 'application/json' } });
  } catch (_) {
    throw new Error('Adsterra-তে connect করা যায়নি। Internet চালু আছে কিনা দেখে আবার চেষ্টা করুন।');
  }
  const text = await res.text();
  let json = null;
  try { json = JSON.parse(text); } catch (_) {}
  if (!res.ok) {
    const why = res.status === 401 || res.status === 403 ? 'API key ভুল বা মেয়াদ শেষ'
      : res.status === 429 ? 'অনেক বেশি request, এক মিনিট পরে আবার চেষ্টা করুন'
      : 'Adsterra error';
    const err = new Error(`${why} (HTTP ${res.status})`);
    err.raw = text;
    throw err;
  }
  if (!json) { const e = new Error('Adsterra থেকে JSON আসেনি'); e.raw = text; throw e; }
  try { return { rows: normalizeApi(json), raw: json }; }
  catch (e) { e.raw = text; throw e; }
}

async function loadFromApi() {
  const key = $('apiKey').value.trim();
  if (!key) { showStatus('আগে API key দিন।', 'error'); $('apiKey').focus(); return; }
  const days = parseInt($('period').value, 10);
  const end = new Date();
  const start = addDays(end, -(days - 1));
  const prevEnd = addDays(start, -1);
  const prevStart = addDays(prevEnd, -(days - 1));

  $('loadApi').disabled = true;
  showStatus('Adsterra থেকে data আনা হচ্ছে…', 'info');
  $('rawBox').hidden = true;
  try {
    const cur = await fetchStats(key, start, end);
    let prev = { rows: [] };
    try { prev = await fetchStats(key, prevStart, prevEnd); } catch (_) { /* trend is optional */ }
    $('raw').textContent = JSON.stringify(cur.raw, null, 2).slice(0, 20000);
    $('rawBox').hidden = false;
    if (!cur.rows.length) {
      showStatus(`${ymd(start)} থেকে ${ymd(end)} পর্যন্ত কোনো data নেই।`, 'error');
      return;
    }
    state.rows = cur.rows; state.prevRows = prev.rows;
    state.source = `Adsterra API, ${ymd(start)} থেকে ${ymd(end)}`;
    await store.set({ apiKey: key, period: String(days), cache: { rows: state.rows, prevRows: state.prevRows, source: state.source, at: Date.now() } });
    showStatus(`${state.rows.length}টা দেশের data পাওয়া গেছে (${state.source})।`, 'ok');
    render();
  } catch (e) {
    showStatus(e.message || String(e), 'error');
    if (e.raw) { $('raw').textContent = String(e.raw).slice(0, 20000); $('rawBox').hidden = false; }
  } finally {
    $('loadApi').disabled = false;
  }
}

async function loadCsv(file) {
  try {
    const rows = parseCsv(await file.text());
    if (!rows.length) throw new Error('CSV-তে কোনো দেশের data নেই');
    state.rows = rows; state.prevRows = [];
    state.source = `CSV: ${file.name}`;
    await store.set({ cache: { rows, prevRows: [], source: state.source, at: Date.now() } });
    showStatus(`${rows.length}টা দেশের data পাওয়া গেছে (${file.name})।`, 'ok');
    render();
  } catch (e) {
    showStatus(e.message || String(e), 'error');
  }
}

// ---------- render ----------
function opts() {
  return { minImpr: $('minImpr').value, margin: $('margin').value, costs: state.costs };
}

function render() {
  if (!state.rows.length) { $('results').hidden = true; return; }
  const r = analyze(state.rows, state.prevRows, opts());
  state.result = r;
  $('results').hidden = false;

  $('tRev').textContent = '$' + r.totals.revenue.toFixed(2);
  $('tImpr').textContent = fmtInt(r.totals.impressions);
  $('tCpm').textContent = money(r.totals.cpm);
  $('tCountries').textContent = r.totals.countries;

  renderChips('goodChips', r.good.slice(0, 15), x => x.verdict === 'scale' ? `ROI ${pct(x.roi)}` : `CPM ${money(x.adjCpm)}`);
  renderChips('badChips', r.bad.slice(0, 25), x => x.verdict === 'pause' ? `ক্ষতি` : `CPM ${money(x.adjCpm)}`);
  $('goodNote').textContent = r.good.length
    ? `সবচেয়ে বেশি CPM দেওয়া দেশ আগে। প্রতিটার জন্য টেবিলের Max bid-এর বেশি দামে traffic কিনবেন না।`
    : `এখনো যথেষ্ট data নেই। কয়েকটা দেশে অল্প budget দিয়ে test চালান।`;
  $('badNote').textContent = r.bad.length
    ? `CPM গড়ের অর্ধেকের কম, অথবা খরচ বাদ দিলে ক্ষতি হচ্ছে।`
    : `কোনো দেশ এই তালিকায় পড়েনি।`;

  renderTable();
}

function renderChips(id, list, sub) {
  const box = $(id);
  box.replaceChildren();
  if (!list.length) { box.innerHTML = '<span class="muted">–</span>'; return; }
  for (const x of list) {
    const c = document.createElement('span');
    c.className = 'chip';
    c.title = `${x.name}: ${x.note}`;
    c.innerHTML = `<span class="flag"></span><b></b><small></small>`;
    c.querySelector('.flag').textContent = flag(x.code);
    c.querySelector('b').textContent = x.code;
    c.querySelector('small').textContent = sub(x);
    box.appendChild(c);
  }
}

function renderTable() {
  const tbody = document.querySelector('#table tbody');
  const q = $('search').value.trim().toLowerCase();
  const { key, dir } = state.sort;
  const rows = state.result.rows
    .filter(r => !q || r.name.toLowerCase().includes(q) || r.code.toLowerCase().includes(q))
    .sort((a, b) => {
      const av = a[key], bv = b[key];
      if (key === 'name') return dir * a.name.localeCompare(b.name);
      const an = av === null || av === undefined ? -Infinity : av;
      const bn = bv === null || bv === undefined ? -Infinity : bv;
      if (key === 'rank') return dir * (an - bn) || b.adjCpm - a.adjCpm;
      return dir * (bn - an);
    });

  document.querySelectorAll('#table th[data-sort]').forEach(th => {
    th.classList.toggle('sorted', th.dataset.sort === key);
    th.dataset.dir = th.dataset.sort === key ? (dir === 1 ? '▼' : '▲') : '';
  });

  const frag = document.createDocumentFragment();
  for (const r of rows) {
    const tr = document.createElement('tr');
    tr.className = r.enough ? '' : 'low';
    const cells = [
      `<span class="flag"></span> <span class="cname"></span> <span class="muted code"></span>`,
      fmtInt(r.impressions),
      '$' + r.revenue.toFixed(2),
      money(r.cpm),
      `<b>${money(r.adjCpm)}</b>`,
      r.trend === null ? '<span class="muted">–</span>'
        : `<span class="${r.trend >= 0 ? 'up' : 'down'}">${r.trend >= 0 ? '▲' : '▼'} ${pct(Math.abs(r.trend))}</span>`,
      money(r.maxBid),
      `<input class="cost" type="number" min="0" step="0.01" placeholder="–" aria-label="খরচ">`,
      r.profit === null ? '<span class="muted">–</span>'
        : `<span class="${r.profit >= 0 ? 'up' : 'down'}">${r.profit >= 0 ? '' : '−'}${money(Math.abs(r.profit))}</span>`,
      `<span class="badge ${r.verdict}"></span><div class="note muted"></div>`,
    ];
    cells.forEach((html, i) => {
      const td = document.createElement('td');
      if (i > 0 && i < 9) td.className = 'num';
      td.innerHTML = html;
      tr.appendChild(td);
    });
    tr.querySelector('.flag').textContent = flag(r.code);
    tr.querySelector('.cname').textContent = r.name;
    tr.querySelector('.code').textContent = r.code;
    tr.querySelector('.badge').textContent = r.label;
    tr.querySelector('.note').textContent = r.note;
    const inp = tr.querySelector('.cost');
    inp.value = r.cost === null ? '' : r.cost;
    inp.dataset.code = r.code;
    frag.appendChild(tr);
  }
  tbody.replaceChildren(frag);
}

// ---------- export / copy ----------
function exportCsv() {
  const head = ['Country', 'Code', 'Impressions', 'Revenue', 'CPM', 'Adjusted CPM', 'Trend %', 'Max bid /1000', 'Your cost /1000', 'Profit /1000', 'Advice'];
  const lines = [head.join(',')];
  for (const r of state.result.rows) {
    lines.push([
      `"${r.name.replace(/"/g, '""')}"`, r.code, Math.round(r.impressions), r.revenue.toFixed(4), r.cpm.toFixed(4),
      r.adjCpm.toFixed(4), r.trend === null ? '' : (r.trend * 100).toFixed(1), r.maxBid.toFixed(4),
      r.cost === null ? '' : r.cost, r.profit === null ? '' : r.profit.toFixed(4), `"${r.label}"`,
    ].join(','));
  }
  const blob = new Blob(['﻿' + lines.join('\n')], { type: 'text/csv' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = `cpm-by-country-${ymd(new Date())}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 2000);
}

async function copyCodes(which) {
  const list = which === 'good' ? state.result.good : state.result.bad;
  if (!list.length) return;
  const text = list.map(x => x.code).join(',');
  try { await navigator.clipboard.writeText(text); toast(`Copy হয়েছে: ${text}`); }
  catch (_) { prompt('Copy করুন:', text); }
}

// ---------- wire up ----------
let saveTimer;
function saveSettingsSoon() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => store.set({ minImpr: $('minImpr').value, margin: $('margin').value, costs: state.costs }), 300);
}

async function init() {
  const s = await store.get(['apiKey', 'period', 'minImpr', 'margin', 'costs', 'cache']);
  if (s.apiKey) $('apiKey').value = s.apiKey;
  if (s.period) $('period').value = s.period;
  if (s.minImpr !== undefined) $('minImpr').value = s.minImpr;
  if (s.margin !== undefined) $('margin').value = s.margin;
  state.costs = s.costs || {};
  if (s.cache && s.cache.rows && s.cache.rows.length) {
    state.rows = s.cache.rows; state.prevRows = s.cache.prevRows || []; state.source = s.cache.source;
    const when = new Date(s.cache.at).toLocaleString();
    showStatus(`আগের data দেখানো হচ্ছে (${state.source}, আনা হয়েছে ${when})। নতুন data-র জন্য আবার আনুন।`, 'info');
    render();
  }

  $('loadApi').addEventListener('click', loadFromApi);
  $('apiKey').addEventListener('keydown', e => { if (e.key === 'Enter') loadFromApi(); });
  $('toggleKey').addEventListener('click', () => {
    $('apiKey').type = $('apiKey').type === 'password' ? 'text' : 'password';
  });
  $('csvFile').addEventListener('change', e => { if (e.target.files[0]) loadCsv(e.target.files[0]); e.target.value = ''; });
  for (const id of ['minImpr', 'margin']) {
    $(id).addEventListener('input', () => { saveSettingsSoon(); if (state.rows.length) render(); });
  }
  $('search').addEventListener('input', () => state.result && renderTable());
  $('exportCsv').addEventListener('click', exportCsv);
  document.querySelectorAll('[data-copy]').forEach(b => b.addEventListener('click', () => copyCodes(b.dataset.copy)));
  document.querySelectorAll('#table th[data-sort]').forEach(th => th.addEventListener('click', () => {
    const k = th.dataset.sort;
    state.sort = state.sort.key === k ? { key: k, dir: -state.sort.dir } : { key: k, dir: 1 };
    renderTable();
  }));
  // Cost inputs: re-render on change (not on every keystroke, so typing isn't interrupted).
  document.querySelector('#table tbody').addEventListener('change', e => {
    if (!e.target.classList.contains('cost')) return;
    const v = e.target.value.trim();
    if (v === '') delete state.costs[e.target.dataset.code];
    else state.costs[e.target.dataset.code] = num(v);
    saveSettingsSoon();
    // Re-draw after focus has moved (Tab / click), then put the cursor back where the user went,
    // so typing costs for several countries in a row isn't interrupted.
    setTimeout(() => {
      const a = document.activeElement;
      const next = a && a.classList && a.classList.contains('cost') ? a.dataset.code : null;
      render();
      if (next) document.querySelector(`input.cost[data-code="${next}"]`)?.focus();
    }, 0);
  });
}

init();
