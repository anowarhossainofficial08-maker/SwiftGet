const DEFAULTS = { overlay: true, useYtdlp: true, maxHeight: 1080, pauseVideo: true, m3uFallback: true };
const statusEl = document.getElementById("status");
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

async function showStatus() {
  const res = await browser.runtime.sendMessage({ type: "status" });
  if (res && res.ok && res.vlc) {
    statusEl.className = "status on";
    statusEl.textContent = "Ready: VLC found" + (res.ytdlp ? " · yt-dlp found" : " · yt-dlp not found (YouTube etc. may not play)");
    if (!res.ytdlp) statusEl.className = "status warn";
  } else if (res && res.ok) {
    statusEl.className = "status off";
    statusEl.textContent = "The helper works, but VLC was not found. Install VLC from videolan.org, "
      + "or set \"vlc_path\" in the helper's settings file: " + (res.configFile || "");
  } else {
    statusEl.className = "status off";
    statusEl.replaceChildren(
      "The VLC helper is not installed. Unzip ",
      Object.assign(document.createElement("code"), { textContent: "PlayInVLC-helper.zip" }),
      ", run ",
      Object.assign(document.createElement("code"), { textContent: "install_windows.bat" }),
      " (Windows) or ",
      Object.assign(document.createElement("code"), { textContent: "install.sh" }),
      " (Linux/macOS), then restart Firefox.",
    );
  }
}

async function showStreams() {
  const list = await browser.runtime.sendMessage({ type: "streams", tabId: tab.id });
  if (!list || !list.length) return;
  streamsEl.replaceChildren(...list.map((s) => {
    const row = document.createElement("div");
    row.className = "stream";
    const kind = Object.assign(document.createElement("span"), { className: "kind", textContent: s.kind });
    const url = Object.assign(document.createElement("span"), {
      className: "url",
      textContent: [fmtSize(s.size), shortUrl(s.url)].filter(Boolean).join(" · "),
      title: s.url,
    });
    const btn = Object.assign(document.createElement("button"), { textContent: "▶ Play" });
    btn.addEventListener("click", async () => {
      btn.textContent = "…";
      const res = await browser.runtime.sendMessage({
        type: "playUrl", url: s.url, referrer: tab.url, title: tab.title, tabId: tab.id,
      });
      btn.textContent = res && res.ok ? "✓" : "✗";
      if (res && res.ok) setTimeout(() => window.close(), 600);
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
    } else {
      el.value = String(s[key]);
      el.addEventListener("change", () => browser.storage.local.set({ [key]: Number(el.value) }));
    }
  }
}

document.getElementById("play").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  btn.textContent = "Opening VLC…";
  const res = await browser.runtime.sendMessage({ type: "playTab", tabId: tab.id });
  btn.textContent = res && res.ok ? "✓ Playing in VLC" : "✗ " + ((res && res.error) || "Could not open VLC");
  if (res && res.ok) setTimeout(() => window.close(), 800);
});

(async () => {
  [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  setupSettings();
  showStreams();
  showStatus();
})();
