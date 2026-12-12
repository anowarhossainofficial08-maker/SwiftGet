// Runs in the Adsterra page itself (MAIN world). Copies JSON that the page loads
// (fetch / XHR), plus what the page asked for, to capture.js, which looks for per-country
// rates in it. Nothing is sent anywhere else, and the page's own requests are not changed.
(() => {
  if (window.__cpmAdvisorHooked) return;
  window.__cpmAdvisorHooked = true;
  const MAX = 3 * 1024 * 1024;
  const MAX_REQ = 20000;
  // Cheap pre-filters so we only pass on responses that might hold rates.
  const HINT = /country|countries|"geo|"[A-Z]{2}"\s*:|"iso/i;
  const REQ_HINT = /countr|geo|estimat|recommend|forecast|suggest|bid|rate|price/i;

  function bodyText(b) {
    if (typeof b === 'string') return b.slice(0, MAX_REQ);
    if (b instanceof URLSearchParams) return b.toString().slice(0, MAX_REQ);
    if (typeof FormData !== 'undefined' && b instanceof FormData) {
      const p = new URLSearchParams();
      for (const [k, v] of b.entries()) if (typeof v === 'string') p.append(k, v);
      return p.toString().slice(0, MAX_REQ);
    }
    return '';
  }

  function forward(url, req, text) {
    if (typeof text !== 'string' || text.length < 2 || text.length > MAX) return;
    const t = text.trimStart();
    if (t[0] !== '{' && t[0] !== '[') return;
    if (!HINT.test(text) && !REQ_HINT.test(String(url) + req)) return;
    window.postMessage({ __cpmAdvisor: true, url: String(url), req, text }, '/');
  }

  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = function (input, init) {
      const p = origFetch.apply(this, arguments);
      let req = '';
      try { req = bodyText(init && init.body); } catch (_) {}
      p.then(res => {
        try {
          const ct = res.headers.get('content-type') || '';
          // JSON only: cloning a streaming response (event-stream, video) would buffer it forever
          const len = +(res.headers.get('content-length') || 0);
          if (/json/i.test(ct) && len <= MAX) res.clone().text().then(t => forward(res.url, req, t)).catch(() => {});
        } catch (_) {}
      }).catch(() => {});
      return p;
    };
  }

  const XHR = XMLHttpRequest.prototype;
  const origOpen = XHR.open;
  const origSend = XHR.send;
  XHR.open = function (method, url) { this.__cpmUrl = url; return origOpen.apply(this, arguments); };
  XHR.send = function (body) {
    let req = '';
    try { req = bodyText(body); } catch (_) {}
    this.addEventListener('load', () => {
      try {
        let text = null;
        if (this.responseType === '' || this.responseType === 'text') text = this.responseText;
        else if (this.responseType === 'json' && this.response) text = JSON.stringify(this.response);
        if (text) forward(this.responseURL || this.__cpmUrl, req, text);
      } catch (_) {}
    });
    return origSend.apply(this, arguments);
  };
})();
