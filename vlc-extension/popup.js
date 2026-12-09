const DEFAULTS = { overlay: true, pauseVideo: true };
const errorEl = document.getElementById("error");
const streamsEl = document.getElementById("streams");
let tab = null;

function fmtSize(n) {
  if (!n || n <= 0) return "";
  const u = ["B", "KB", "MB", "GB"];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return (i ? n.toFixed(1) : n.toFixed(0)) + " " + u[i];
}

function shortUrl(url) {
  try {
    const u = new URL(url);
    return u.hostname + decodeURIComponent(u.pathname);
  } catch (e) {
    return url;
  }
}

async function showStreams() {
  const list = await browser.runtime.sendMessage({ type: "streams", tabId: tab.id });
  if (!list || !list.length) return;
  streamsEl.replaceChildren(...list.map((s) => {
    const row = document.createElement("div");
    row.className = "stream";
    const kind = Object.assign(document.createElement("span"), {
      className: "kind", textContent: s.kind, title: s.playing ? "Playing now" : "" });
    if (s.playing) kind.textContent = "▶ " + s.kind;
    const url = Object.assign(document.createElement("span"), {
      className: "url",
      textContent: [s.info, fmtSize(s.size), s.label || shortUrl(s.url)].filter(Boolean).join(" · "),
      title: s.label || s.url,
    });
    const btn = Object.assign(document.createElement("button"), { textContent: "▶ Play" });
    btn.addEventListener("click", async () => {
      btn.textContent = "…";
      const res = await browser.runtime.sendMessage({
        type: "playUrl", url: s.url, referrer: s.referrer || tab.url, title: tab.title, tabId: tab.id,
      });
      btn.textContent = res && res.ok ? "✓" : "✗";
      if (res && res.ok) setTimeout(() => window.close(), 900);
    });
    row.append(kind, url, btn);
    return row;
  }));
}

async function setupSettings() {
  const s = await browser.storage.local.get(DEFAULTS);
  for (const key of Object.keys(DEFAULTS)) {
    const el = document.getElementById(key);
    if (el.type === "checkbox") {
      el.checked = !!s[key];
      el.addEventListener("change", () => browser.storage.local.set({ [key]: el.checked }));
    }
  }
}

document.getElementById("play").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.textContent = "Preparing…";
  const res = await browser.runtime.sendMessage({ type: "playTab", tabId: tab.id });
  if (res && res.ok) {
    btn.textContent = res.direct ? "✓ Playing in VLC" : "✓ Now open it from Downloads ↓";
    setTimeout(() => window.close(), res.direct ? 700 : 1500);
  } else {
    btn.textContent = "▶ Play this page in VLC";
    errorEl.textContent = (res && res.error) || "Could not prepare the video.";
    errorEl.hidden = false;
  }
});

// For bug reports: copies a short description of the page's video and its playlist.
document.getElementById("report").addEventListener("click", async () => {
  const state = document.getElementById("reportState");
  state.textContent = "Reading…";
  const text = await browser.runtime.sendMessage({ type: "report", tabId: tab.id });
  try {
    await navigator.clipboard.writeText(text);
    state.textContent = "Copied. Paste it in your message.";
  } catch (e) {
    state.textContent = "Could not copy: " + e.message;
  }
});

// Direct play needs the small helper; without it the playlist goes to Downloads.
function link(text, href) {
  return Object.assign(document.createElement("a"), { textContent: text, href, target: "_blank", rel: "noopener" });
}

async function showMode() {
  const el = document.getElementById("mode");
  const h = await browser.runtime.sendMessage({ type: "helperStatus" });
  if (h && h.ok && h.vlc && Array.isArray(h.features) && h.features.includes("site")) {
    el.className = "status on";
    el.textContent = "Direct play is on: ▶ opens VLC right away (YouTube too).";
  } else if (h && h.ok && h.vlc) {
    el.className = "status on";
    el.replaceChildren("Direct play is on. For YouTube, get the ",
      link("new helper", h.downloadUrl || "#"), " and double-click it once.");
  } else if (h && h.ok) {
    el.className = "status off";
    el.replaceChildren("VLC was not found on this computer. Install ",
      link("VLC", "https://www.videolan.org/vlc/"), ", then try again.");
  } else {
    el.className = "status warn";
    el.replaceChildren(
      "Click ▶, then open the saved file from Firefox's downloads (↓). ",
      document.createElement("br"),
      "To open VLC directly, install the ",
      link("Play in VLC helper", (h && h.downloadUrl) || "#"),
      " once (Windows: download, double-click, restart Firefox).",
    );
  }
}

(async () => {
  [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  setupSettings();
  showStreams();
  showMode();
})();
