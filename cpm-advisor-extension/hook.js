// Runs in the Adsterra page itself (MAIN world). Copies JSON that the page loads
// (fetch / XHR) to capture.js, which looks for per-country rates in it.
// Nothing is sent anywhere else, and the page's own requests are not changed.
(() => {
  if (window.__cpmAdvisorHooked) return;
  window.__cpmAdvisorHooked = true;
  const MAX = 3 * 1024 * 1024;
  // Cheap pre-filter so we only pass on responses that might hold country data.
  const HINT = /country|countries|"geo|"[A-Z]{2}"\s*:|"iso/i;

  function forward(url, text) {
    if (typeof text !== 'string' || text.length < 20 || text.length > MAX) return;
    const t = text.trimStart();
    if (t[0] !== '{' && t[0] !== '[') return;
    if (!HINT.test(text)) return;
    window.postMessage({ __cpmAdvisor: true, url: String(url), text }, '/');
  }

  const origFetch = window.fetch;
  if (origFetch) {
    window.fetch = function (...args) {
      const p = origFetch.apply(this, args);
      p.then(res => {
        try {
          const ct = res.headers.get('content-type') || '';
          // JSON only: cloning a streaming response (event-stream, video) would buffer it forever
          const len = +(res.headers.get('content-length') || 0);
          if (/json/i.test(ct) && len <= MAX) res.clone().text().then(t => forward(res.url, t)).catch(() => {});
        } catch (_) {}
      }).catch(() => {});
      return p;
    };
  }

  const XHR = XMLHttpRequest.prototype;
  const origOpen = XHR.open;
  const origSend = XHR.send;
  XHR.open = function (method, url, ...rest) { this.__cpmUrl = url; return origOpen.call(this, method, url, ...rest); };
  XHR.send = function (...args) {
    this.addEventListener('load', () => {
      try {
        let text = null;
        if (this.responseType === '' || this.responseType === 'text') text = this.responseText;
        else if (this.responseType === 'json' && this.response) text = JSON.stringify(this.response);
        if (text) forward(this.responseURL || this.__cpmUrl, text);
      } catch (_) {}
    });
    return origSend.apply(this, args);
  };
})();
