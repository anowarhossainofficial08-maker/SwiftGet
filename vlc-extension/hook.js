// Runs before the page's own scripts. Some video players build their HLS playlist inside the
// page and give it to the player as a blob: address, so it never shows up on the network.
// Watching URL.createObjectURL lets the add-on see those playlists (only text that starts
// with "#EXTM3U" is reported; nothing else is read or kept).
(() => {
  if (window.__playInVlcHook) return;
  window.__playInVlcHook = true;
  if (typeof exportFunction !== "function" || !window.wrappedJSObject) return; // Firefox only

  const page = window.wrappedJSObject;
  const pageURL = page.URL;
  const original = pageURL && pageURL.createObjectURL;
  if (typeof original !== "function") return;
  const reported = new Set();

  function noReferrer() {
    try {
      const meta = document.querySelector('meta[name="referrer" i]');
      if (meta && /no-referrer/i.test(meta.content || "")) return true;
      const frame = window.frameElement; // same-site player frames
      if (frame && /no-referrer/i.test(frame.getAttribute("referrerpolicy") || "")) return true;
    } catch (e) { /* cross-site frame */ }
    return false;
  }

  function inspect(obj) {
    // Blobs only (a MediaSource has no slice); playlists are small.
    if (!obj || typeof obj.slice !== "function" || typeof obj.size !== "number") return;
    if (obj.size < 8 || obj.size > 5e6) return;
    const reader = new FileReader();
    reader.onload = () => {
      const text = String(reader.result || "");
      if (!text.replace(/^﻿/, "").trimStart().startsWith("#EXTM3U")) return;
      if (reported.has(text)) return;
      reported.add(text);
      try {
        browser.runtime.sendMessage({ type: "pagePlaylist", text, page: location.href, noReferrer: noReferrer() })
          .catch(() => {});
      } catch (e) { /* add-on reloaded */ }
    };
    try { reader.readAsText(obj); } catch (e) { /* not readable */ }
  }

  exportFunction(function createObjectURL(obj) {
    const url = original.call(pageURL, obj);
    try { inspect(obj); } catch (e) { /* never break the page */ }
    return url;
  }, pageURL, { defineAs: "createObjectURL" });
})();
