// "Global CPM" tab: rates collected from the Adsterra advertiser panel or pasted by the user.
(() => {
  'use strict';
  const { parsePasted, mergeRates, rankMarket, contextsOf, money } = window.Advisor;
  const el = (id) => document.getElementById(id);
  const STALE_MS = 7 * 24 * 3600 * 1000;
  let market = {};
  let debug = [];
  let last = { list: [] };

  // ---------- tabs ----------
  function showTab(name) {
    document.querySelectorAll('.tabs [data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
    el('tab-market').hidden = name !== 'market';
    el('tab-mine').hidden = name !== 'mine';
    try { localStorage.setItem('cpmTab', name); } catch (_) {}
  }
  document.querySelectorAll('.tabs [data-tab]').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
  let saved = 'market';
  try { saved = localStorage.getItem('cpmTab') || 'market'; } catch (_) {}
  showTab(saved === 'mine' ? 'mine' : 'market');

  // ---------- helpers ----------
  function ago(ts) {
    if (!ts) return '–';
    const s = Math.max(0, (Date.now() - ts) / 1000);
    if (s < 60) return 'এইমাত্র';
    if (s < 3600) return `${Math.round(s / 60)} মিনিট আগে`;
    if (s < 86400) return `${Math.round(s / 3600)} ঘণ্টা আগে`;
    return `${Math.round(s / 86400)} দিন আগে`;
  }
  function fillSelect(sel, values, allLabel) {
    const cur = sel.value;
    sel.replaceChildren(new Option(allLabel, ''));
    for (const v of values) sel.add(new Option(v, v));
    sel.value = values.includes(cur) ? cur : '';
    sel.hidden = values.length === 0;
  }
  function status(id, msg, kind) {
    const s = el(id);
    s.hidden = !msg; s.className = 'status ' + (kind || 'info'); s.textContent = msg || '';
  }

  // ---------- render ----------
  function render() {
    const ctx = contextsOf(market);
    fillSelect(el('fFormat'), ctx.formats, 'সব format');
    fillSelect(el('fDevice'), ctx.devices, 'সব device');
    fillSelect(el('fMetric'), ctx.metrics.length > 1 ? ctx.metrics : [], 'সব ধরন');
    const metric = el('fMetric').value || (ctx.metrics.includes('CPM') ? 'CPM' : ctx.metrics[0]);
    last = rankMarket(market, { format: el('fFormat').value, device: el('fDevice').value, metric });
    const has = Object.keys(market).length > 0;
    el('mResults').hidden = !has;
    el('mEmpty').hidden = has;
    el('mRateHead').textContent = metric || 'CPM';
    if (has) renderResults();
    renderDebug();
  }

  function renderResults() {
    const { list, avg } = last;
    el('mCount').textContent = list.length;
    el('mTop').textContent = list[0] ? `${flag(list[0].code)} ${money(list[0].value)}` : '–';
    el('mAvg').textContent = list.length ? money(avg) : '–';
    el('mWhen').textContent = list.length ? ago(Math.max(...list.map(r => r.at))) : '–';

    const n = list.length;
    const cut = Math.max(1, Math.ceil(n * 0.2));
    chips('mTopChips', list.slice(0, Math.min(cut, 20)));
    chips('mLowChips', n > 3 ? list.slice(-Math.min(cut, 20)).reverse() : []);

    const q = el('mSearch').value.trim().toLowerCase();
    const max = n ? list[0].value : 1;
    const tierLabel = { 1: 'Tier 1 · সেরা', 2: 'Tier 2 · ভালো', 3: 'Tier 3 · মাঝারি', 4: 'Tier 4 · কম' };
    const frag = document.createDocumentFragment();
    for (const r of list) {
      if (q && !r.name.toLowerCase().includes(q) && !r.code.toLowerCase().includes(q)) continue;
      const tr = document.createElement('tr');
      if (Date.now() - r.at > STALE_MS) tr.className = 'stale';
      tr.innerHTML = `
        <td class="num muted"></td>
        <td><span class="flag"></span> <span class="cname"></span> <span class="muted code"></span></td>
        <td class="num"><b class="val"></b><span class="bar"></span></td>
        <td class="num muted range"></td>
        <td><span class="tier"></span></td>
        <td><div class="ctx"></div><div class="src"></div></td>
        <td class="muted when"></td>
        <td><button class="del" type="button" title="এই দেশের রেট মুছুন">✕</button></td>`;
      tr.children[0].textContent = r.rank;
      tr.querySelector('.flag').textContent = flag(r.code);
      tr.querySelector('.cname').textContent = r.name;
      tr.querySelector('.code').textContent = r.code;
      tr.querySelector('.val').textContent = money(r.value);
      tr.querySelector('.bar').style.width = `${Math.max(2, Math.round((r.value / max) * 60))}px`;
      tr.querySelector('.range').textContent = r.min !== undefined || r.max !== undefined
        ? `${r.min !== undefined ? money(r.min) : '?'} – ${r.max !== undefined ? money(r.max) : '?'}` : '–';
      const t = tr.querySelector('.tier'); t.className = `tier t${r.tier}`; t.textContent = tierLabel[r.tier];
      tr.querySelector('.ctx').textContent = r.contexts.join(', ');
      tr.querySelector('.src').textContent = r.sources.join(', ');
      tr.querySelector('.when').textContent = ago(r.at);
      tr.querySelector('.del').dataset.code = r.code;
      frag.appendChild(tr);
    }
    document.querySelector('#mTable tbody').replaceChildren(frag);
  }

  function chips(id, list) {
    const box = el(id);
    box.replaceChildren();
    if (!list.length) { box.innerHTML = '<span class="muted">–</span>'; return; }
    for (const x of list) {
      const c = document.createElement('span');
      c.className = 'chip';
      c.title = x.name;
      c.innerHTML = '<span class="flag"></span><b></b><small></small>';
      c.querySelector('.flag').textContent = flag(x.code);
      c.querySelector('b').textContent = x.code;
      c.querySelector('small').textContent = money(x.value);
      box.appendChild(c);
    }
  }

  function renderDebug() {
    el('debugBox').hidden = !debug.length;
    el('debugText').textContent = debug.map(d => `# ${new Date(d.at).toLocaleString()}  ${d.url}\n${d.sample}`).join('\n\n');
  }

  // ---------- actions ----------
  el('pasteAdd').addEventListener('click', async () => {
    const text = el('pasteBox').value;
    let rows = parsePasted(text);
    if (!rows.length) { status('pasteStatus', 'কোনো লাইনে দেশ আর দাম একসাথে পাওয়া যায়নি। প্রতি লাইনে একটা দেশ আর তার রেট দিন।', 'error'); return; }
    const format = el('pasteFormat').value.trim() || undefined;
    const device = el('pasteDevice').value.trim() || undefined;
    rows = rows.map(r => ({ ...r, format, device }));
    const { store, added } = mergeRates(market, rows, 'paste');
    await chrome.storage.local.set({ market: store });
    status('pasteStatus', `${rows.length}টা দেশের রেট যোগ হয়েছে${added < rows.length ? ` (${rows.length - added}টা আগেরটা বদলে)` : ''}: ${rows.map(r => r.code).join(', ')}`, 'ok');
    el('pasteBox').value = '';
  });

  document.querySelector('#mTable tbody').addEventListener('click', async (e) => {
    const b = e.target.closest('button.del');
    if (!b) return;
    const code = b.dataset.code;
    const next = Object.fromEntries(Object.entries(market).filter(([, r]) => r.code !== code));
    await chrome.storage.local.set({ market: next });
  });

  el('mClear').addEventListener('click', async () => {
    if (!confirm('জমা হওয়া সব দেশের রেট মুছে ফেলবেন?')) return;
    await chrome.storage.local.set({ market: {}, debug: [] });
  });

  el('mExport').addEventListener('click', () => {
    const lines = ['Rank,Country,Code,Rate,Min,Max,Tier,Contexts,Updated'];
    for (const r of last.list) {
      lines.push([r.rank, `"${r.name.replace(/"/g, '""')}"`, r.code, r.value.toFixed(4),
        r.min ?? '', r.max ?? '', r.tier, `"${r.contexts.join('; ')}"`, new Date(r.at).toISOString()].join(','));
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['﻿' + lines.join('\n')], { type: 'text/csv' }));
    a.download = `global-cpm-by-country-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });

  document.querySelectorAll('[data-mcopy]').forEach(b => b.addEventListener('click', async () => {
    const n = last.list.length;
    const cut = Math.max(1, Math.ceil(n * 0.2));
    const list = b.dataset.mcopy === 'top' ? last.list.slice(0, Math.min(cut, 20)) : last.list.slice(-Math.min(cut, 20)).reverse();
    if (!list.length) return;
    const text = list.map(x => x.code).join(',');
    try { await navigator.clipboard.writeText(text); toast(`Copy হয়েছে: ${text}`); } catch (_) { prompt('Copy করুন:', text); }
  }));

  el('debugCopy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(el('debugText').textContent); toast('Copy হয়েছে'); } catch (_) {}
  });

  for (const id of ['fFormat', 'fDevice', 'fMetric']) el(id).addEventListener('change', render);
  el('mSearch').addEventListener('input', () => last.list.length && renderResults());

  // Live: new captures from an open Adsterra tab show up here immediately.
  chrome.storage.onChanged.addListener((changes, area) => {
    if (area !== 'local') return;
    if (changes.market) market = changes.market.newValue || {};
    if (changes.debug) debug = changes.debug.newValue || [];
    if (changes.market || changes.debug) render();
  });

  chrome.storage.local.get(['market', 'debug'], (s) => {
    market = s.market || {};
    debug = s.debug || [];
    render();
  });
  // keep the "x minutes ago" labels fresh
  setInterval(() => { if (Object.keys(market).length) renderResults(); }, 60000);
})();
