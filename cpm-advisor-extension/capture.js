// Isolated content script on Adsterra pages. Two ways of collecting per-country rates:
//  1. JSON the page loads (from hook.js), with the request's country/ad unit as context.
//  2. On the "Create campaign" page: watches the "Smart traffic estimation" panel and, whenever it
//     shows a price, reads the country / ad unit / device / pricing type chosen in the form.
// Rates go to the background worker; a small box on the page shows what was collected.
(() => {
  'use strict';
  const isTop = window.top === window; // only the main frame shows the box; every frame captures
  // The marketing site / blog gets the box only once something is captured there.
  const quietSite = /^(www\.)?adsterra\.com$/.test(location.hostname);
  const A = self.Advisor;
  const pageCountries = new Set();
  let box = null;
  let lastNetSave = 0;
  let dead = false; // extension was reloaded/removed: this old copy must stop talking to it

  function sourceLabel(url) {
    try { const u = new URL(url, location.href); return `${u.hostname}${u.pathname}`; } catch (_) { return location.hostname; }
  }

  function safeSend(msg, cb) {
    if (dead) return;
    try {
      chrome.runtime.sendMessage(msg, (res) => {
        if (chrome.runtime.lastError) return;
        if (cb) cb(res);
      });
    } catch (_) {
      dead = true;
      setMsg('Extension আপডেট হয়েছে। রেট ধরতে এই পেজটা একবার reload করুন।', true);
    }
  }

  function flagOf(code) { return /^[A-Z]{2}$/.test(code) ? String.fromCodePoint(...[...code].map(c => 0x1f1e6 + c.charCodeAt(0) - 65)) : ''; }
  function send(rows, source) {
    if (!rows.length) return;
    safeSend({ type: 'rates', rows, source }, (res) => {
      if (!res) return;
      rows.forEach(r => pageCountries.add(r.code));
      const last = rows[rows.length - 1];
      const one = rows.length === 1 ? ` শেষটা: ${flagOf(last.code)} ${last.name} ${A.money(last.value)}.` : '';
      setMsg(`✅ এই পেজ থেকে ${pageCountries.size}টা দেশের রেট সেভ হয়েছে।${one}`);
    });
  }
  function debugNote(url, sample) { safeSend({ type: 'debug', url, sample: String(sample).slice(0, 4000) }); }

  // ---------- 1. JSON responses ----------
  window.addEventListener('message', (e) => {
    if (e.source !== window || !e.data || e.data.__cpmAdvisor !== true || typeof e.data.text !== 'string') return;
    let json;
    try { json = JSON.parse(e.data.text); } catch (_) { return; }
    const url = String(e.data.url || '');
    const meta = A.requestMeta(url, e.data.req || '');
    // the request's single country only counts for estimate-like calls, not e.g. a campaign list
    if (!/estimat|recommend|forecast|suggest|predict|traffic|rate|bid|price/i.test(url)) delete meta.country;
    const rows = A.extractRates(json, meta);
    if (rows.length) { lastNetSave = Date.now(); send(rows, sourceLabel(url)); }
    // Keep a sample for troubleshooting only when it looks rate-related (not e.g. the account profile).
    else if (/cpm|bid|rate|estimat|price|payout|recommend/i.test(url + e.data.text.slice(0, 20000))) {
      debugNote(sourceLabel(url), `request: ${String(e.data.req || '').slice(0, 600)}\nresponse: ${e.data.text}`);
    }
  });

  // ---------- 2. "Smart traffic estimation" panel on the Create campaign page ----------
  const FORMATS = ['Popunder', 'Social Bar', 'Native Banner', 'In-Page Push', 'Interstitial', 'Banner', 'Direct Link'];
  const SELECTED_RE = /(^|[\s_-])(active|selected|checked|chosen|current)([\s_-]|$)|Mui-checked|Mui-selected/i;

  function textNodeMatching(re, root = document.body) {
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
      acceptNode: n => (re.test(n.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP),
    });
    return w.nextNode();
  }
  function classOf(el) {
    const c = el.className;
    return typeof c === 'string' ? c : (c && c.baseVal) || '';
  }

  let panel = null;
  function findPanel() {
    if (panel && panel.isConnected) return panel;
    const t = textNodeMatching(/smart\s+traffic\s+estimation/i);
    if (!t) return null;
    let el = t.parentElement;
    // climb to the box that holds the heading and the estimate, but not the whole form
    for (let i = 0; i < 6 && el.parentElement && el.parentElement !== document.body; i++) {
      const up = el.parentElement;
      if ((up.innerText || '').length > 2500 || up.querySelector('input[type="text"], textarea')) break;
      el = up;
    }
    panel = el;
    return panel;
  }

  // The visible value(s) of a form field, found by its label ("Countries *", "Device format *"),
  // most specific first: what is typed/selected in the input, then the field's other text.
  function fieldParts(labelRe) {
    const labels = [...document.querySelectorAll('label, legend, span, p, div')]
      .filter(e => e.childElementCount === 0 && labelRe.test((e.textContent || '').trim()));
    for (const lab of labels) {
      let wrap = lab.parentElement;
      for (let i = 0; i < 3 && wrap; i++, wrap = wrap.parentElement) {
        if (!wrap.querySelector('input, select, [role="combobox"], [role="button"], [aria-haspopup]')) continue;
        const parts = [];
        wrap.querySelectorAll('input:not([type="hidden"]):not([type="radio"]):not([type="checkbox"])').forEach(i => i.value && parts.push(i.value));
        wrap.querySelectorAll('select').forEach(s => s.selectedOptions[0] && parts.push(s.selectedOptions[0].textContent));
        wrap.querySelectorAll('input[type="hidden"]').forEach(i => i.value && parts.push(i.value));
        parts.push((wrap.innerText || '').replace(lab.textContent, ''));
        const clean = parts.map(x => String(x).trim()).filter(Boolean);
        if (clean.length) return clean;
      }
    }
    return [];
  }
  const fieldValue = (re) => fieldParts(re).join('\n');

  // The ad unit card that looks selected. Only the card itself counts: an ancestor that also holds
  // another ad unit's name is the whole list, and a checked radio elsewhere in it means nothing.
  function selectedFormat() {
    const others = (name) => FORMATS.filter(f => f !== name && !name.includes(f) && !f.includes(name));
    for (const name of FORMATS) {
      const t = textNodeMatching(new RegExp(`^\\s*${name}\\s*$`, 'i'));
      if (!t) continue;
      let el = t.parentElement;
      for (let i = 0; i < 5 && el; i++, el = el.parentElement) {
        const txt = el.textContent || '';
        if (others(name).some(f => txt.includes(f))) break;
        const on = SELECTED_RE.test(classOf(el)) ||
          ['aria-checked', 'aria-pressed', 'aria-selected'].some(a => el.getAttribute(a) === 'true') ||
          !!el.querySelector('input[type="radio"]:checked, input[type="checkbox"]:checked');
        if (on) return name;
      }
    }
    return undefined;
  }

  function selectedMetric() {
    for (const r of document.querySelectorAll('input[type="radio"]:checked')) {
      const holder = r.closest('label') || (r.parentElement && r.parentElement.parentElement) || r.parentElement;
      const m = `${holder ? holder.innerText : ''} ${r.value || ''}`.toUpperCase().match(/\b(CPM|CPC|CPA)\b/);
      if (m) return m[1];
    }
    return undefined;
  }

  function selections(panelText) {
    const countryParts = fieldParts(/^countries\s*\*?$/i);
    const countryText = countryParts.join(' | ');
    let country;
    for (const part of countryParts) { country = A.findCountryInText(part); if (country) break; }
    const fmtInPanel = FORMATS.find(f => new RegExp(`\\b${f}\\b`, 'i').test(panelText));
    const deviceText = (fieldValue(/^device\s+format\s*\*?$/i).match(/mobile[^\n]*|desktop|tablet/i) || [])[0];
    return {
      country: country || undefined,
      format: selectedFormat() || fmtInPanel,
      device: A.deviceName(deviceText),
      metric: selectedMetric(),
      countryField: countryText.slice(0, 120),
    };
  }

  let lastPanelText = '';
  let lastSaved = '';
  function checkPanel(force = false) {
    const p = findPanel();
    if (!p) return false;
    const text = (p.innerText || '').trim();
    if (!force && (!text || text === lastPanelText)) return true;
    lastPanelText = text;
    if (!/\d/.test(text.replace(/smart\s+traffic\s+estimation/i, ''))) return true; // still the "add ad unit…" hint
    const sel = selections(text);
    const rows = A.readEstimatePanel(text, sel);
    if (rows.length) {
      const key = rows.map(r => A.rateKey(r) + '=' + r.value).join(';');
      if (key !== lastSaved || force) {
        lastSaved = key;
        send(rows, `${location.hostname}${location.pathname} (Smart traffic estimation)`);
      }
    } else if (/\$/.test(text) && Date.now() - lastNetSave > 3000) {
      // the panel shows a price we couldn't pair up (and the page's data didn't give it to us either)
      setMsg(`Estimation-এ রেট দেখা যাচ্ছে, কিন্তু ${sel.country ? 'রেটটা' : 'দেশটা'} বোঝা যায়নি। Dashboard-এর "সমস্যা হলে" অংশটা পাঠান।`, true);
      debugNote(`${location.pathname} (estimation panel)`, `panel:\n${text}\n\nselections: ${JSON.stringify(sel)}`);
    }
    return true;
  }

  if (isTop && !quietSite) {
    let timer = null;
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => checkPanel(), 700); };
    const start = () => {
      new MutationObserver(schedule).observe(document.body, { childList: true, subtree: true, characterData: true });
      // radio / select changes don't always change the page text
      document.addEventListener('change', schedule, true);
      document.addEventListener('click', schedule, true);
      schedule();
    };
    if (document.body) start(); else document.addEventListener('DOMContentLoaded', start);
  }

  // ---------- "read this page" button ----------
  function readPageText() {
    if (checkPanel(true) && lastSaved) return;
    const rows = A.parsePasted(document.body.innerText || '');
    if (!rows.length) {
      setMsg('এই পেজে দেশ আর রেট একসাথে পাওয়া যায়নি। Create campaign পেজে ডানে Smart traffic estimation-এ রেট এলে চাপুন।', true);
      return;
    }
    send(rows, `${location.hostname}${location.pathname} (পেজের লেখা)`);
  }

  // ---------- small status box (shadow DOM so the page's CSS can't touch it) ----------
  function ensureBox() {
    if (box || !isTop || !document.body) return box;
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;';
    const root = host.attachShadow({ mode: 'open' });
    root.innerHTML = `
      <style>
        .b{font:13px/1.45 "Segoe UI","Noto Sans Bengali",system-ui,sans-serif;background:#16805c;color:#fff;border-radius:12px;
           box-shadow:0 6px 24px rgba(0,0,0,.25);padding:10px 12px;width:280px}
        .b.warn{background:#a15c00}
        .t{font-weight:700;display:flex;justify-content:space-between;gap:8px;align-items:center}
        .x{background:none;border:0;color:#fff;cursor:pointer;font-size:18px;line-height:1;padding:0 4px}
        .m{margin:4px 0 8px}
        .r{display:flex;gap:6px;flex-wrap:wrap}
        .r button{font:inherit;font-weight:600;border:0;border-radius:8px;padding:6px 10px;cursor:pointer;background:#fff;color:#12694b}
        .min{width:auto}
        .min .m,.min .r{display:none}
      </style>
      <div class="b">
        <div class="t"><span>🌍 CPM Advisor</span><button class="x" title="ছোট / বড় করুন">–</button></div>
        <div class="m"></div>
        <div class="r"><button data-a="read" title="এই পেজ থেকে দেশ আর রেট পড়ুন">পেজ থেকে পড়ুন</button><button data-a="open">ফলাফল দেখুন</button></div>
      </div>`;
    root.querySelector('.m').textContent = /campaign/i.test(location.pathname)
      ? 'Ad unit, CPM আর একটা দেশ বাছুন। ডানে রেট এলেই নিজে থেকে সেভ হবে। তারপর পরের দেশ বাছুন।'
      : 'Create campaign পেজে গেলে রেট নিজে থেকে ধরা শুরু হবে।';
    root.querySelector('[data-a="read"]').onclick = readPageText;
    root.querySelector('[data-a="open"]').onclick = () => safeSend({ type: 'open' });
    root.querySelector('.x').onclick = () => root.querySelector('.b').classList.toggle('min');
    document.body.appendChild(host);
    box = root;
    return box;
  }
  function setMsg(t, warn = false) {
    const b = ensureBox();
    if (!b) return;
    b.querySelector('.m').textContent = t;
    b.querySelector('.b').classList.toggle('warn', warn);
    b.querySelector('.b').classList.remove('min');
  }

  if (!quietSite) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ensureBox);
    else ensureBox();
  }
})();
