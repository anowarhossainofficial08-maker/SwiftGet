// Isolated content script on Adsterra pages: receives JSON from hook.js, pulls out
// per-country rates, stores them via the background worker, and shows a small status box.
(() => {
  'use strict';
  const isTop = window.top === window; // only the main frame shows the box; every frame captures
  // The marketing site / blog gets the box only once something is captured there.
  const quietSite = /^(www\.)?adsterra\.com$/.test(location.hostname);
  const { extractRates, parsePasted } = self.Advisor;
  const pageCountries = new Set();
  let box = null;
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

  function send(rows, source, done) {
    if (!rows.length) return;
    safeSend({ type: 'rates', rows, source }, (res) => {
      if (!res) return;
      rows.forEach(r => pageCountries.add(r.code));
      setMsg(`✅ এই পেজ থেকে ${pageCountries.size}টা দেশের রেট পাওয়া গেছে।`);
      if (done) done();
    });
  }

  window.addEventListener('message', (e) => {
    if (e.source !== window || !e.data || e.data.__cpmAdvisor !== true || typeof e.data.text !== 'string') return;
    let json;
    try { json = JSON.parse(e.data.text); } catch (_) { return; }
    const rows = extractRates(json);
    if (rows.length) send(rows, sourceLabel(e.data.url));
    // Keep a sample for troubleshooting only when it looks rate-related (not e.g. the account profile).
    else if (/cpm|bid|rate|estimat|price|payout/i.test(e.data.url + e.data.text.slice(0, 20000))) {
      safeSend({ type: 'debug', url: sourceLabel(e.data.url), sample: e.data.text.slice(0, 4000) });
    }
  });

  function readPageText() {
    const rows = parsePasted(document.body.innerText || '');
    if (!rows.length) {
      setMsg('এই পেজের লেখায় দেশ আর রেট একসাথে পাওয়া যায়নি। যে পেজে দেশ অনুযায়ী CPM দেখায় সেখানে চাপুন।');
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
           box-shadow:0 6px 24px rgba(0,0,0,.25);padding:10px 12px;width:270px}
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
        <div class="m">Traffic Estimator-এ দেশ বাছলে রেট নিজে থেকে ধরা হবে।</div>
        <div class="r"><button data-a="read" title="এই পেজের লেখা থেকে দেশ আর রেট পড়ুন">পেজ থেকে পড়ুন</button><button data-a="open">ফলাফল দেখুন</button></div>
      </div>`;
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
