// "▶ Play in VLC" button shown at the top-left of a video while the mouse is over it.
(() => {
  if (window.__playInVlcButton) return;
  window.__playInVlcButton = true;

  const MIN_W = 200, MIN_H = 110;
  let opts = null;              // settings, re-read now and then
  let host = null, btn = null, label = null;
  let current = null, hideTimer = null, lastMove = 0, busy = false;

  function send(msg) {
    try {
      return Promise.resolve(browser.runtime.sendMessage(msg)).catch(() => null);
    } catch (e) {
      return Promise.resolve(null); // add-on was reloaded; the page needs a refresh
    }
  }

  async function settings() {
    if (!opts) {
      opts = (await send({ type: "settings" })) || { overlay: true, pauseVideo: true };
      setTimeout(() => { opts = null; }, 30000);
    }
    return opts;
  }

  function build() {
    host = document.createElement("div");
    host.style.cssText = "all:initial;position:fixed;z-index:2147483647;top:0;left:0;display:none;";
    const root = host.attachShadow({ mode: "closed" });
    root.innerHTML = `
      <style>
        .btn { display:flex; align-items:center; gap:6px; border:0; cursor:pointer; padding:7px 12px 7px 9px;
               border-radius:8px; background:#e85d00; color:#fff; font:600 13px "Segoe UI", system-ui, sans-serif;
               box-shadow:0 2px 10px rgba(0,0,0,.35); opacity:.95; white-space:nowrap; }
        .btn:hover { background:#ff6f0f; opacity:1; }
        .btn[disabled] { cursor:progress; opacity:.8; }
        .btn.ok { background:#2e7d32; }
        .btn.err { background:#c62828; }
        svg { width:14px; height:14px; }
      </style>
      <button class="btn" title="Open this video in VLC media player">
        <svg viewBox="0 0 24 24" fill="currentColor"><path d="M6 4l14 8-14 8z"/></svg>
        <span>Play in VLC</span>
      </button>`;
    btn = root.querySelector(".btn");
    label = root.querySelector("span");
    for (const type of ["mousedown", "mouseup", "click", "dblclick", "pointerdown", "pointerup"]) {
      host.addEventListener(type, (e) => e.stopPropagation());
    }
    host.addEventListener("mouseenter", () => clearTimeout(hideTimer));
    host.addEventListener("mouseleave", () => scheduleHide(1200));
    btn.addEventListener("click", (e) => { e.preventDefault(); playCurrent(); });
    attach();
  }

  function attach() {
    const parent = document.fullscreenElement || document.documentElement;
    if (host && host.parentNode !== parent) parent.appendChild(host);
  }

  function place() {
    if (!current || !host) return;
    const r = current.getBoundingClientRect();
    if (r.width < MIN_W || r.height < MIN_H || r.bottom < 0 || r.top > innerHeight) { hide(); return; }
    host.style.left = Math.max(4, r.left + 10) + "px";
    host.style.top = Math.max(4, r.top + 10) + "px";
  }

  function setState(text, cls) {
    label.textContent = text;
    btn.className = "btn" + (cls ? " " + cls : "");
  }

  function show(video) {
    if (!host) build();
    attach();
    current = video;
    if (!busy) setState("Play in VLC");
    host.style.display = "block";
    place();
    clearTimeout(hideTimer);
  }

  function hide() {
    if (busy) return;
    if (host) host.style.display = "none";
    current = null;
  }

  function scheduleHide(ms) {
    clearTimeout(hideTimer);
    hideTimer = setTimeout(hide, ms);
  }

  async function playCurrent() {
    if (!current || busy) return;
    const video = current;
    busy = true;
    btn.disabled = true;
    setState("Opening…");
    const src = video.currentSrc || video.src || "";
    const res = await send({ type: "playElement", src, pageUrl: location.href, title: document.title });
    busy = false;
    btn.disabled = false;
    if (res && res.ok) {
      setState(res.direct ? "Playing in VLC" : "Open it from Downloads ↓", "ok");
      if ((await settings()).pauseVideo) { try { video.pause(); } catch (e) { /* ignore */ } }
    } else {
      setState(res && res.drm ? "Protected (DRM)"
        : res && res.error && res.error.startsWith("No video") ? "Start the video first" : "Could not open", "err");
    }
    scheduleHide(4000);
  }

  // Videos are often covered by player controls, so look by position rather than event target.
  function videoAt(x, y) {
    let best = null;
    for (const v of document.querySelectorAll("video")) {
      const r = v.getBoundingClientRect();
      if (r.width < MIN_W || r.height < MIN_H) continue;
      if (x < r.left || x > r.right || y < r.top || y > r.bottom) continue;
      const area = r.width * r.height;
      if (!best || area > best.area) best = { v, area };
    }
    return best && best.v;
  }

  document.addEventListener("mousemove", async (e) => {
    const now = Date.now();
    if (now - lastMove < 120) return;
    lastMove = now;
    if (host && e.composedPath().includes(host)) return;
    const v = videoAt(e.clientX, e.clientY);
    if (v) {
      const s = await settings();
      if (!s.overlay || s.drm) return;
      show(v);
      scheduleHide(3500);
    } else if (current) {
      scheduleHide(1000);
    }
  }, { passive: true, capture: true });

  document.addEventListener("scroll", place, { passive: true, capture: true });
  window.addEventListener("resize", place, { passive: true });
  document.addEventListener("fullscreenchange", () => { attach(); place(); });
})();
