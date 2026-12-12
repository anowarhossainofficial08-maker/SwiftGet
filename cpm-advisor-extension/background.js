importScripts('advisor.js');

// Clicking the toolbar icon opens the dashboard in a new tab.
chrome.action.onClicked.addListener(() => {
  chrome.tabs.create({ url: chrome.runtime.getURL('dashboard.html') });
});

// Storage writes go through one queue so captures from several tabs don't overwrite each other.
let chain = Promise.resolve();
function queue(fn) { chain = chain.then(fn, fn); return chain; }

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (!msg || typeof msg !== 'object') return;
  if (msg.type === 'open') {
    chrome.tabs.create({ url: chrome.runtime.getURL('dashboard.html') });
    return;
  }
  if (msg.type === 'rates' && Array.isArray(msg.rows)) {
    queue(async () => {
      const { market = {} } = await chrome.storage.local.get('market');
      const clean = msg.rows.filter(r => r && /^[A-Z]{2}$/.test(r.code) && Number.isFinite(r.value) && r.value > 0);
      const { store, added } = self.Advisor.mergeRates(market, clean, String(msg.source || '').slice(0, 200));
      await chrome.storage.local.set({ market: store });
      reply({ added, total: Object.keys(store).length });
    });
    return true; // async reply
  }
  if (msg.type === 'debug') {
    queue(async () => {
      const { debug = [] } = await chrome.storage.local.get('debug');
      debug.unshift({ url: String(msg.url).slice(0, 200), sample: String(msg.sample).slice(0, 4000), at: Date.now() });
      await chrome.storage.local.set({ debug: debug.slice(0, 8) });
    });
  }
});
