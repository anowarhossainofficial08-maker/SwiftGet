// Isolated content script on Adsterra pages: receives JSON from hook.js, pulls out
// per-country rates, stores them via the background worker, and shows a small status box.
(() => {
  'use strict';
  const isTop = window.top === window; // only the main frame shows the box; every frame captures
  // The marketing site / blog gets the box only once something is captured there.
  const quietSite = /^(www\.)?adsterra\.com$/.test(location.hostname);
  const { extractRates, parsePasted } = self.Advisor;
  let pageCount = 0;
  let box = null;

  function sourceLabel(url) {
    try { const u = new URL(url, location.href); return `${u.hostname}${u.pathname}`; } catch (_) { return location.hostname; }
  }

  function send(rows, source) {
    if (!rows.length) return;
    chrome.runtime.sendMessage({ type: 'rates', rows, source }, (res) => {
      if (chrome.runtime.lastError || !res) return;
      pageCount += rows.length;
      updateBox(res.total);
    });
  }

  window.addEventListener('message', (e) => {
    if (e.source !== window || !e.data || e.data.__cpmAdvisor !== true) return;
    let json;
    try { json = JSON.parse(e.data.text); } catch (_) { return; }
    const rows = extractRates(json);
    if (rows.length) send(rows, sourceLabel(e.data.url));
    // Keep a sample for troubleshooting only when it looks rate-related (not e.g. the account profile).
    else if (/cpm|bid|rate|estimat|price|payout/i.test(e.data.url + e.data.text.slice(0, 20000))) {
      chrome.runtime.sendMessage({ type: 'debug', url: sourceLabel(e.data.url), sample: e.data.text.slice(0, 4000) });
    }
  });

  function readPageText() {
    const rows = parsePasted(document.body.innerText || '');
    if (!rows.length) { setMsg('এই পেজের লেখায় দেশ + রেট পাওয়া যায়নি'); return; }
    send(rows.map(r => ({ ...r, field: 'page text' })), `${location.hostname}${location.pathname} (page text)`);
    setMsg(`পেজের লেখা থেকে ${rows.length}টা দেশ পড়া হয়েছে`);
  }

  // ---------- small status box (shadow DOM so the page's CSS can't touch it) ----------
  function ensureBox() {
    if (box || !isTop || !document.body) return box;
    const host = document.createElement('div');
    host.style.cssText = 'position:fixed;right:16px;bottom:16px;z-index:2147483647;';
    const root = host.attachShadow({ mode: 'open' });
    root.innerHTML = `
      <style>
        .b{font:13px/1.4 "Segoe UI",system-ui,sans-serif;background:#16805c;color:#fff;border-radius:12px;
           box-shadow:0 6px 24px rgba(0,0,0,.25);padding:10px 12px;max-width:290px}
        .t{font-weight:700;display:flex;justify-content:space-between;gap:8px;align-items:center}
        .x{background:none;border:0;color:#fff;cursor:pointer;font-size:16px;line-height:1;padding:0 2px}
        .m{margin:4px 0 8px;opacity:.95}
        .r{display:flex;gap:6px;flex-wrap:wrap}
        .r button{font:inherit;font-weight:600;border:0;border-radius:8px;padding:5px 9px;cursor:pointer;background:#fff;color:#12694b}
        .min .m,.min .r{display:none}
      </style>
      <div class="b">
        <div class="t"><span>🌍 CPM Advisor</span><button class="x" title="ছোট করুন">–</button></div>
        <div class="m">এই পেজে দেশভিত্তিক রেট খুঁজছি…</div>
        <div class="r"><button data-a="read">পেজ থেকে পড়ুন</button><button data-a="open">Dashboard</button></div>
      </div>`;
    root.querySelector('[data-a="read"]').onclick = readPageText;
    root.querySelector('[data-a="open"]').onclick = () => chrome.runtime.sendMessage({ type: 'open' });
    root.querySelector('.x').onclick = () => root.querySelector('.b').classList.toggle('min');
    document.body.appendChild(host);
    box = root;
    return box;
  }
  function setMsg(t) { const b = ensureBox(); if (b) b.querySelector('.m').textContent = t; }
  function updateBox(total) {
    setMsg(`এই পেজ থেকে ${pageCount}টা রেট ধরা হয়েছে। মোট সেভ: ${total}টা।`);
  }

  if (!quietSite) {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', ensureBox);
    else ensureBox();
  }
})();
