// "Global CPM" tab: rates collected from the Adsterra advertiser panel or pasted by the user.
(() => {
  'use strict';
  const { parsePasted, mergeRates, rankMarket, contextsOf, money, formatName, deviceName } = window.Advisor;
  const el = (id) => document.getElementById(id);
  const DAY = 24 * 3600 * 1000;
  const STALE_MS = 7 * DAY;
  const TIER = { 1: 'সেরা', 2: 'ভালো', 3: 'মাঝারি', 4: 'কম' };
  let market = {};
  let debug = [];
  let last = { list: [] };
  let filter = { format: '', device: '', metric: '' };
  let formatChosen = false; // did the user pick a format themselves?

  const ls = {
    get(k) { try { return localStorage.getItem(k); } catch (_) { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch (_) {} },
  };

  // ---------- tabs ----------
  function showTab(name) {
    document.querySelectorAll('.tabs [data-tab]').forEach(b => b.setAttribute('aria-selected', String(b.dataset.tab === name)));
    el('tab-market').hidden = name !== 'market';
    el('tab-mine').hidden = name !== 'mine';
    ls.set('cpmTab', name);
  }
  document.querySelectorAll('.tabs [data-tab]').forEach(b => b.addEventListener('click', () => showTab(b.dataset.tab)));
  showTab(ls.get('cpmTab') === 'mine' ? 'mine' : 'market');

  const savedFormat = ls.get('cpmFormat');
  if (savedFormat !== null) { filter.format = savedFormat; formatChosen = true; }

  // ---------- helpers ----------
  function ago(ts) {
    if (!ts) return '–';
    const s = Math.max(0, (Date.now() - ts) / 1000);
    if (s < 60) return 'এইমাত্র';
    if (s < 3600) return `${Math.round(s / 60)} মিনিট আগে`;
    if (s < 86400) return `${Math.round(s / 3600)} ঘণ্টা আগে`;
    return `${Math.round(s / 86400)} দিন আগে`;
  }
  function fillSelect(sel, values, allLabel, current) {
    sel.replaceChildren(new Option(allLabel, ''));
    for (const v of values) sel.add(new Option(v, v));
    sel.value = values.includes(current) ? current : '';
    sel.hidden = values.length === 0;
    return sel.value;
  }
  function status(id, msg, kind) {
    const s = el(id);
    s.hidden = !msg; s.className = 'status ' + (kind || 'info'); s.textContent = msg || '';
  }
  function matches(r) {
    return (!filter.format || (r.format || '') === filter.format) &&
      (!filter.device || (r.device || '') === filter.device) &&
      (!filter.metric || (r.metric || 'CPM') === filter.metric);
  }
  // Top / bottom picks: 20% of the list each, at most 15, never overlapping.
  function picks() {
    const n = last.list.length;
    const k = Math.min(15, Math.max(1, Math.ceil(n * 0.2)));
    const top = last.list.slice(0, k);
    const low = n >= 4 ? last.list.slice(Math.max(k, n - k)).reverse() : [];
    return { top, low };
  }

  // ---------- render ----------
  function render() {
    const ctx = contextsOf(market);
    // First time we see several formats, show the one with most countries instead of mixing them.
    if (!formatChosen && ctx.formats.length > 1) {
      const count = {};
      for (const r of Object.values(market)) if (r.format) (count[r.format] ||= new Set()).add(r.code);
      filter.format = ctx.formats.slice().sort((a, b) => count[b].size - count[a].size)[0];
    }
    filter.format = fillSelect(el('fFormat'), ctx.formats, 'সব ধরনের ad', filter.format);
    filter.device = fillSelect(el('fDevice'), ctx.devices, 'সব device', filter.device);
    const metrics = ctx.metrics.length > 1 ? ctx.metrics : [];
    if (!metrics.includes(filter.metric)) filter.metric = metrics.includes('CPM') ? 'CPM' : (metrics[0] || '');
    fillSelect(el('fMetric'), metrics, 'রেটের ধরন', filter.metric);
    el('fMetric').querySelector('option[value=""]')?.remove();

    last = rankMarket(market, filter);
    const has = Object.keys(market).length > 0;
    el('mResults').hidden = !has;
    el('mEmpty').hidden = has;
    // Keep the how-to open until the first rates arrive.
    if (!render.didToggle) { el('startBox').open = !has; render.didToggle = has; }
    el('mRateHead').textContent = filter.metric || 'CPM';

    const newest = Math.max(0, ...Object.values(market).map(r => r.at || 0));
    const old = has && Date.now() - newest > STALE_MS;
    el('staleWarn').hidden = !old;
    if (old) el('staleWarn').textContent = `⚠️ সব রেট ${Math.round((Date.now() - newest) / DAY)} দিন পুরনো। Campaign চালানোর আগে Adsterra খুলে রেট নতুন করে নিন।`;

    if (has) renderResults();
    renderDebug();
  }

  function renderResults() {
    const { list } = last;
    const kinds = [filter.format, filter.device, filter.metric].filter(Boolean).join(' · ');
    el('mSummary').textContent = list.length
      ? `${kinds ? kinds + ': ' : ''}${list.length}টা দেশ · শেষ আপডেট ${ago(Math.max(...list.map(r => r.at)))}`
      : 'এই বাছাইয়ে কোনো রেট নেই';
    const { top, low } = picks();
    chips('mTopChips', top);
    chips('mLowChips', low, list.length < 4 ? 'আরো দেশের রেট এলে দেখাবে' : '');

    const q = el('mSearch').value.trim().toLowerCase();
    const max = list.length ? list[0].value : 1;
    const frag = document.createDocumentFragment();
    for (const r of list) {
      if (q && !r.name.toLowerCase().includes(q) && !r.code.toLowerCase().includes(q)) continue;
      const tr = document.createElement('tr');
      if (Date.now() - r.at > STALE_MS) tr.className = 'stale';
      tr.innerHTML = `
        <td class="num muted"></td>
        <td><span class="flag"></span> <span class="cname"></span> <span class="muted code"></span><div class="ctx"></div></td>
        <td class="num"><b class="val"></b><span class="bar"></span><span class="rng"></span></td>
        <td><span class="tier"></span></td>
        <td class="muted when"></td>
        <td><button class="del" type="button" title="এই দেশের রেট মুছুন">✕</button></td>`;
      tr.children[0].textContent = r.rank;
      tr.querySelector('.flag').textContent = flag(r.code);
      tr.querySelector('.cname').textContent = r.name;
      tr.querySelector('.code').textContent = r.code;
      tr.querySelector('.ctx').textContent = r.contexts.filter(c => c !== '–').join(', ');
      tr.querySelector('.val').textContent = money(r.value);
      tr.querySelector('.bar').style.width = `${Math.max(2, Math.round((r.value / max) * 60))}px`;
      if (r.min !== undefined && r.max !== undefined) tr.querySelector('.rng').textContent = `${money(r.min)} – ${money(r.max)}`;
      const t = tr.querySelector('.tier'); t.className = `tier t${r.tier}`; t.textContent = TIER[r.tier];
      tr.querySelector('.when').textContent = ago(r.at);
      tr.title = `উৎস: ${r.sources.join(', ') || '–'}`;
      tr.querySelector('.del').dataset.code = r.code;
      frag.appendChild(tr);
    }
    document.querySelector('#mTable tbody').replaceChildren(frag);
  }

  function chips(id, list, emptyText = '') {
    const box = el(id);
    box.replaceChildren();
    if (!list.length) {
      const s = document.createElement('span'); s.className = 'muted'; s.textContent = emptyText || '–';
      box.appendChild(s); return;
    }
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
    if (!rows.length) {
      status('pasteStatus', 'কোনো লাইনে দেশ আর দাম পাওয়া যায়নি। প্রতি লাইনে একটা দেশের নাম (বা US, GB-এর মত code) আর তার রেট দিন।', 'error');
      return;
    }
    const format = formatName(el('pasteFormat').value);
    const device = deviceName(el('pasteDevice').value);
    rows = rows.map(r => ({ ...r, format, device }));
    // Switch the view to what was just added (set before saving: saving triggers the re-draw).
    if (format) { filter.format = format; formatChosen = true; ls.set('cpmFormat', format); }
    if (device) filter.device = device;
    const { store, added } = mergeRates(market, rows, 'হাতে যোগ করা');
    await chrome.storage.local.set({ market: store });
    const replaced = rows.length - added;
    status('pasteStatus', `✅ ${rows.length}টা দেশ যোগ হয়েছে${replaced ? ` (${replaced}টার পুরনো রেট বদলানো হয়েছে)` : ''}: ${rows.map(r => r.code).join(', ')}`, 'ok');
    el('pasteBox').value = '';
  });

  // ✕ removes only the rates shown under the current filters, not the same country's other formats.
  document.querySelector('#mTable tbody').addEventListener('click', async (e) => {
    const b = e.target.closest('button.del');
    if (!b) return;
    const code = b.dataset.code;
    const next = Object.fromEntries(Object.entries(market).filter(([, r]) => !(r.code === code && matches(r))));
    await chrome.storage.local.set({ market: next });
  });

  el('mClear').addEventListener('click', async () => {
    if (!confirm('জমা হওয়া সব দেশের রেট মুছে ফেলবেন? এটা ফেরানো যাবে না।')) return;
    await chrome.storage.local.set({ market: {}, debug: [] });
  });

  el('mExport').addEventListener('click', () => {
    const q = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
    const lines = ['Rank,Country,Code,Rate,Min,Max,Level,Format / Device,Updated'];
    for (const r of last.list) {
      lines.push([r.rank, q(r.name), r.code, r.value.toFixed(4), r.min ?? '', r.max ?? '', q(TIER[r.tier]),
        q(r.contexts.join('; ')), new Date(r.at).toISOString()].join(','));
    }
    const a = document.createElement('a');
    a.href = URL.createObjectURL(new Blob(['﻿' + lines.join('\n')], { type: 'text/csv' }));
    a.download = `global-cpm-by-country-${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });

  document.querySelectorAll('[data-mcopy]').forEach(b => b.addEventListener('click', async () => {
    const list = picks()[b.dataset.mcopy === 'top' ? 'top' : 'low'];
    if (!list.length) { toast('Copy করার মত দেশ নেই'); return; }
    const text = list.map(x => x.code).join(',');
    try { await navigator.clipboard.writeText(text); toast(`Copy হয়েছে: ${text}`); } catch (_) { prompt('Copy করুন:', text); }
  }));

  el('debugCopy').addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(el('debugText').textContent); toast('Copy হয়েছে'); } catch (_) {}
  });

  el('fFormat').addEventListener('change', () => {
    filter.format = el('fFormat').value; formatChosen = true; ls.set('cpmFormat', filter.format); render();
  });
  el('fDevice').addEventListener('change', () => { filter.device = el('fDevice').value; render(); });
  el('fMetric').addEventListener('change', () => { filter.metric = el('fMetric').value; render(); });
  el('mSearch').addEventListener('input', () => Object.keys(market).length && renderResults());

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
