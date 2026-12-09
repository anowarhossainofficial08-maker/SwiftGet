// "Play in VLC" for Firefox.
// A browser extension cannot start programs by itself, so it talks to a small helper
// (native-host/play_in_vlc_host.py) through Firefox native messaging. The helper finds
// VLC, optionally asks yt-dlp for the real stream address of a page (YouTube, Facebook, …)
// and starts VLC with it.

const HOST = "play_in_vlc";
const DEFAULTS = {
  overlay: true,      // "▶ Play in VLC" button on videos
  useYtdlp: true,     // let the helper resolve pages with yt-dlp
  maxHeight: 1080,    // quality limit for yt-dlp (0 = best)
  pauseVideo: true,   // pause the browser's video once VLC starts
  m3uFallback: true,  // no helper installed -> download a .m3u playlist instead
};
const MAX_PER_TAB = 40;

async function settings() {
  return browser.storage.local.get(DEFAULTS);
}

// ---------------------------------------------------------------- stream detection
// Media requests seen in each tab, so pages whose <video> uses blob: (HLS/DASH players)
// can still be played: the manifest (.m3u8 / .mpd) is picked up here.
const found = new Map(); // tabId -> [{url, kind, size, type, time}]
const tabPage = new Map(); // tabId -> page URL (without #hash) the list belongs to

const EXT_KIND = {
  m3u8: "HLS", mpd: "DASH",
  mp4: "MP4", m4v: "MP4", webm: "WebM", mkv: "MKV", mov: "MOV", avi: "AVI", flv: "FLV", ogv: "OGG",
  mp3: "MP3", m4a: "M4A", aac: "AAC", ogg: "OGG", oga: "OGG", opus: "Opus", flac: "FLAC", wav: "WAV",
};
const SEGMENT_EXT = new Set(["ts", "m4s", "cmfv", "cmfa", "m4f", "m4v_seg"]);
// Hosts whose media requests are only small pieces of a stream: use the page with yt-dlp instead.
const PIECE_HOSTS = /(^|\.)(googlevideo\.com|fbcdn\.net|cdninstagram\.com)$/i;

function extOf(url) {
  try {
    const path = new URL(url).pathname;
    const m = /\.([a-z0-9]{2,5})$/i.exec(path);
    return m ? m[1].toLowerCase() : "";
  } catch (e) {
    return "";
  }
}

function header(headers, name) {
  const h = (headers || []).find((x) => x.name.toLowerCase() === name);
  return h ? h.value || "" : "";
}

function classify(url, contentType) {
  let u;
  try { u = new URL(url); } catch (e) { return null; }
  if (!/^https?:$/.test(u.protocol)) return null;
  const ct = (contentType || "").split(";")[0].trim().toLowerCase();
  const ext = extOf(url);
  if (/mpegurl/.test(ct) || ext === "m3u8") return "HLS";
  if (ct === "application/dash+xml" || ext === "mpd") return "DASH";
  if (PIECE_HOSTS.test(u.hostname)) return null;
  if (SEGMENT_EXT.has(ext) || ct === "video/mp2t" || ct === "video/iso.segment") return null;
  if (/[?&](range|bytestart|byteend)=/i.test(u.search)) return null;
  if (EXT_KIND[ext]) return EXT_KIND[ext];
  if (ct.startsWith("video/") || ct.startsWith("audio/")) {
    const sub = ct.split("/")[1].replace(/^x-/, "");
    return (EXT_KIND[sub] || sub).toUpperCase().slice(0, 6);
  }
  return null;
}

function pageKey(url) {
  return (url || "").split("#")[0];
}

function updateBadge(tabId) {
  const n = (found.get(tabId) || []).length;
  browser.browserAction.setBadgeBackgroundColor({ color: "#e85d00", tabId }).catch(() => {});
  browser.browserAction.setBadgeText({ text: n ? String(n) : "", tabId }).catch(() => {});
}

function remember(tabId, entry) {
  let list = found.get(tabId);
  if (!list) { list = []; found.set(tabId, list); }
  const i = list.findIndex((x) => x.url === entry.url);
  if (i >= 0) list.splice(i, 1);
  list.push(entry);
  if (list.length > MAX_PER_TAB) list.splice(0, list.length - MAX_PER_TAB);
  updateBadge(tabId);
}

browser.webRequest.onHeadersReceived.addListener((d) => {
  if (d.tabId < 0 || d.statusCode >= 400) return;
  const type = header(d.responseHeaders, "content-type");
  const kind = classify(d.url, type);
  if (!kind) return;
  const size = parseInt(header(d.responseHeaders, "content-length"), 10);
  // Content-Range "bytes 0-1/12345" gives the full size of ranged requests.
  const total = /\/(\d+)\s*$/.exec(header(d.responseHeaders, "content-range"));
  remember(d.tabId, {
    url: d.url,
    kind,
    type: type.split(";")[0],
    size: total ? parseInt(total[1], 10) : (size > 0 ? size : -1),
    time: Date.now(),
  });
}, {
  urls: ["http://*/*", "https://*/*"],
  types: ["media", "xmlhttprequest", "object", "other", "main_frame", "sub_frame"],
}, ["responseHeaders"]);

browser.tabs.onUpdated.addListener((tabId, info) => {
  if (!info.url) return;
  const key = pageKey(info.url);
  if (tabPage.get(tabId) !== key) {
    tabPage.set(tabId, key);
    // A real navigation starts a fresh list; keep what the new page itself loaded so far.
    const list = (found.get(tabId) || []).filter((x) => Date.now() - x.time < 1500);
    found.set(tabId, list);
    updateBadge(tabId);
  }
});

browser.tabs.onRemoved.addListener((tabId) => {
  found.delete(tabId);
  tabPage.delete(tabId);
});

// Best guesses first: stream manifests, then big direct files, newest first.
function rankedStreams(tabId) {
  const list = (found.get(tabId) || []).slice().reverse();
  const score = (x) => (x.kind === "HLS" || x.kind === "DASH" ? 2 : 1);
  return list.sort((a, b) => score(b) - score(a) || (b.size || 0) - (a.size || 0));
}

// ---------------------------------------------------------------- talking to VLC
function notify(message, title = "Play in VLC") {
  browser.notifications.create({
    type: "basic",
    iconUrl: browser.runtime.getURL("icons/icon48.png"),
    title,
    message,
  }).catch(() => {});
}

function flashBadge(tabId, text, color) {
  if (tabId == null || tabId < 0) return;
  browser.browserAction.setBadgeBackgroundColor({ color, tabId }).catch(() => {});
  browser.browserAction.setBadgeText({ text, tabId }).catch(() => {});
  setTimeout(() => updateBadge(tabId), 3000);
}

async function askHost(message) {
  try {
    return await browser.runtime.sendNativeMessage(HOST, message);
  } catch (e) {
    // "No such native application" / "Attempt to postMessage on disconnected port"
    return { ok: false, missing: true, error: String((e && e.message) || e) };
  }
}

function safeName(text) {
  const name = (text || "video").replace(/[\\/:*?"<>|\u0000-\u001f]+/g, " ").replace(/\s+/g, " ").trim();
  return (name || "video").slice(0, 80);
}

// Without the helper: save a tiny .m3u playlist. Opening it (from the downloads panel)
// starts VLC if VLC is the program for .m3u files.
async function savePlaylist({ url, referrer, title }) {
  const lines = ["#EXTM3U"];
  if (referrer) lines.push(`#EXTVLCOPT:http-referrer=${referrer}`);
  lines.push(`#EXTVLCOPT:http-user-agent=${navigator.userAgent}`);
  lines.push(`#EXTINF:-1,${(title || "").replace(/[\r\n]+/g, " ")}`);
  lines.push(url);
  const blob = new Blob([lines.join("\n") + "\n"], { type: "audio/x-mpegurl" });
  const href = URL.createObjectURL(blob);
  try {
    await browser.downloads.download({ url: href, filename: safeName(title) + ".m3u", saveAs: false, conflictAction: "uniquify" });
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 60000);
  }
}

/**
 * Ask the helper to play something.
 * req: { url, fallbacks?: [url], referrer?, title?, resolve?: bool, tabId? }
 */
async function play(req) {
  const s = await settings();
  const message = {
    action: "play",
    url: req.url,
    fallbacks: (req.fallbacks || []).filter((u) => u && u !== req.url).slice(0, 5),
    referrer: req.referrer || "",
    userAgent: navigator.userAgent,
    title: req.title || "",
    resolve: s.useYtdlp && req.resolve !== false,
    maxHeight: Number(s.maxHeight) || 0,
  };
  const res = (await askHost(message)) || { ok: false, error: "No answer from the helper" };
  if (res.ok) {
    flashBadge(req.tabId, "▶", "#2e7d32");
    if (res.warning) notify(res.warning);
    return res;
  }
  flashBadge(req.tabId, "!", "#c62828");
  if (res.missing) {
    if (s.m3uFallback) {
      // A detected stream is a better bet than a web page address.
      const fallbackUrl = message.fallbacks[0] || req.url;
      await savePlaylist({ url: fallbackUrl, referrer: message.referrer, title: req.title }).catch(() => {});
      notify("The VLC helper is not installed, so a .m3u playlist was saved instead. Open it from the downloads list, "
        + "or install the helper (see the add-on popup) to play with one click.");
    } else {
      notify("The VLC helper is not installed. Open the add-on popup for the steps.");
    }
  } else {
    notify(res.error || "VLC could not be started.");
  }
  return res;
}

async function tabTitle(tabId) {
  try { return (await browser.tabs.get(tabId)).title || ""; } catch (e) { return ""; }
}

// Play what a tab is showing: the page itself (yt-dlp knows most video sites),
// with the detected streams as fallbacks when yt-dlp does not know the site.
async function playTab(tabId, pageUrl, title) {
  if (!pageUrl) {
    try { pageUrl = (await browser.tabs.get(tabId)).url; } catch (e) { return { ok: false }; }
  }
  const streams = rankedStreams(tabId).map((x) => x.url);
  const direct = classify(pageUrl, "");
  return play({
    url: pageUrl,
    fallbacks: streams,
    referrer: direct ? "" : pageUrl,
    title: title || await tabTitle(tabId),
    resolve: !direct,
    tabId,
  });
}

// A <video>/<audio> element: a real file address is played as is; blob:/MediaSource
// players fall back to the page.
async function playElement(tabId, src, pageUrl, title) {
  if (src && /^https?:/i.test(src)) {
    return play({ url: src, fallbacks: [], referrer: pageUrl, title, resolve: false, tabId });
  }
  return playTab(tabId, pageUrl, title);
}

// ---------------------------------------------------------------- menus, shortcut, messages
async function setupMenus() {
  try { await browser.contextMenus.removeAll(); } catch (e) { /* ignore */ }
  browser.contextMenus.create({ id: "vlc-media", title: "Play this video in VLC", contexts: ["video", "audio"] });
  browser.contextMenus.create({ id: "vlc-link", title: "Play link in VLC", contexts: ["link"] });
  browser.contextMenus.create({ id: "vlc-page", title: "Play this page in VLC", contexts: ["page", "frame"] });
  browser.contextMenus.create({ id: "vlc-tab", title: "Play in VLC", contexts: ["tab"] });
}
setupMenus();

browser.contextMenus.onClicked.addListener((info, tab) => {
  const tabId = tab ? tab.id : -1;
  const pageUrl = info.frameUrl || info.pageUrl || (tab && tab.url);
  const title = tab ? tab.title : "";
  switch (info.menuItemId) {
    case "vlc-media":
      playElement(tabId, info.srcUrl, pageUrl, title);
      break;
    case "vlc-link":
      play({ url: info.linkUrl, referrer: info.pageUrl, title: info.linkText || "", resolve: !classify(info.linkUrl, ""), tabId });
      break;
    case "vlc-page":
      playTab(tabId, pageUrl, title);
      break;
    case "vlc-tab":
      playTab(tabId, tab && tab.url, title);
      break;
  }
});

browser.commands.onCommand.addListener(async (name) => {
  if (name !== "play-page") return;
  const [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  if (tab) playTab(tab.id, tab.url, tab.title);
});

browser.runtime.onMessage.addListener((msg, sender) => {
  if (!msg || typeof msg !== "object") return undefined;
  const senderTab = sender.tab ? sender.tab.id : -1;
  switch (msg.type) {
    case "settings":
      return settings();
    case "status":
      return askHost({ action: "ping" });
    case "streams":
      return Promise.resolve(rankedStreams(msg.tabId));
    case "playElement": // from the button on a video
      return playElement(senderTab, msg.src, msg.pageUrl, msg.title);
    case "playTab": // from the popup
      return playTab(msg.tabId, null, null);
    case "playUrl": // a detected stream, from the popup
      return play({ url: msg.url, referrer: msg.referrer, title: msg.title, resolve: false, tabId: msg.tabId });
    default:
      return undefined;
  }
});
