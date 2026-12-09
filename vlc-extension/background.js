// "Play in VLC" for Firefox - no extra software besides VLC itself.
//
// Firefox does not let an add-on start other programs. What it can do is save a file, and
// VLC is the program that opens playlist files (.m3u) once it is installed. So "Play in VLC"
// saves a tiny playlist with the video's address (plus the referrer / user agent the site
// expects) and the user opens it from Firefox's downloads list. Old playlists are cleaned up.

const DEFAULTS = {
  overlay: true,      // "▶ Play in VLC" button on videos
  pauseVideo: true,   // pause the browser's video once the playlist is ready
  hintShown: false,   // first-time explanation already shown
  ytHint: "",         // YouTube tip already shown: "install" or "update" (the helper)
};
const MAX_PER_TAB = 40;
const FOLDER = "Play in VLC";
const KEEP_MINUTES = 30; // playlists older than this are deleted

async function settings() {
  return browser.storage.local.get(DEFAULTS);
}

// ---------------------------------------------------------------- stream detection
// Media requests seen in each tab, so pages whose <video> uses blob: (HLS/DASH players)
// can still be played: the manifest (.m3u8 / .mpd) or file is picked up here.
const found = new Map();   // tabId -> [{url, kind, size, type, referrer, time, ...}]

const EXT_KIND = {
  m3u8: "HLS", mpd: "DASH",
  mp4: "MP4", m4v: "MP4", webm: "WebM", mkv: "MKV", mov: "MOV", avi: "AVI", flv: "FLV", ogv: "OGG",
  mp3: "MP3", m4a: "M4A", aac: "AAC", ogg: "OGG", oga: "OGG", opus: "Opus", flac: "FLAC", wav: "WAV",
};
const SEGMENT_EXT = new Set(["ts", "m4s", "cmfv", "cmfa", "m4f"]);
// Hosts whose media requests are only small pieces of a stream.
const PIECE_HOSTS = /(^|\.)(googlevideo\.com|fbcdn\.net|cdninstagram\.com)$/i;
// Sites VLC opens by itself from the page address (its built-in playlist scripts).
const VLC_SITES = /(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com|vimeo\.com|dailymotion\.com|soundcloud\.com)$/i;
// Sites whose real video address only yt-dlp (run by the helper) can work out: the page
// splits it into pieces or scrambles it.
const YTDLP_SITES = /(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com|vimeo\.com|dailymotion\.com|soundcloud\.com|facebook\.com|fb\.watch|instagram\.com|x\.com|twitter\.com|tiktok\.com|twitch\.tv|reddit\.com|bilibili\.com|streamable\.com)$/i;
// Paid streaming services lock their videos with DRM (copy protection). Only the browser's
// protected player can show them; VLC, or any other program, gets only encrypted data.
const DRM_SITES = /(^|\.)(netflix\.com|primevideo\.com|disneyplus\.com|hotstar\.com|hulu\.com|max\.com|hbomax\.com|peacocktv\.com|paramountplus\.com|tv\.apple\.com|music\.apple\.com|open\.spotify\.com|zee5\.com|sonyliv\.com|jiocinema\.com|crunchyroll\.com|hoichoi\.tv)$/i;

function isDrmSite(pageUrl) {
  let u;
  try { u = new URL(pageUrl); } catch (e) { return false; }
  if (DRM_SITES.test(u.hostname)) return true;
  return /(^|\.)amazon\.[a-z.]+$/i.test(u.hostname) && /^\/(gp\/video|[^/]+\/dp\/[^/]+\/?\?.*autoplay)/.test(u.pathname + u.search);
}

const DRM_ERROR = "This site locks its videos with DRM copy protection, so VLC cannot play them "
  + "(no program outside the browser can). Please watch it in the browser.";

function extOf(url) {
  try {
    const m = /\.([a-z0-9]{2,5})$/i.exec(new URL(url).pathname);
    return m ? m[1].toLowerCase() : "";
  } catch (e) {
    return "";
  }
}

function header(headers, name) {
  const h = (headers || []).find((x) => x.name.toLowerCase() === name);
  return h ? h.value || "" : "";
}

// isMedia: the browser itself loads it as media (<video>/<audio>), whatever the server
// calls it - many sites send movies as "application/octet-stream" without a file extension.
function classify(url, contentType, isMedia = false, fileName = "") {
  let u;
  try { u = new URL(url); } catch (e) { return null; }
  if (!/^https?:$/.test(u.protocol)) return null;
  const ct = (contentType || "").split(";")[0].trim().toLowerCase();
  const ext = extOf(url) || extOf("http://x/" + (fileName || ""));
  if (/mpegurl/.test(ct) || ext === "m3u8") return "HLS";
  if (ct === "application/dash+xml" || ext === "mpd") return "DASH";
  if (PIECE_HOSTS.test(u.hostname)) return null;
  if (SEGMENT_EXT.has(ext) || ct === "video/mp2t" || ct === "video/iso.segment") return null;
  if (/[?&](range|bytestart|byteend)=/i.test(u.search)) return null;
  // Playlists hidden behind scripts: /stream.m3u8.php, /hls/index?format=m3u8, ...
  if (/m3u8/i.test(u.pathname + u.search) && !/^(image|text\/css|font)/.test(ct)) return "HLS";
  if (/\.mpd\b/i.test(u.pathname)) return "DASH";
  if (EXT_KIND[ext]) return EXT_KIND[ext];
  if (ct.startsWith("video/") || ct.startsWith("audio/")) {
    const sub = ct.split("/")[1].replace(/^x-/, "");
    return (EXT_KIND[sub] || sub).toUpperCase().slice(0, 6);
  }
  if (isMedia && !ct.startsWith("image/") && !ct.startsWith("text/")) return "Video";
  return null;
}

function dispositionName(value) {
  const m = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(value || "");
  try { return m ? decodeURIComponent(m[1]) : ""; } catch (e) { return m[1]; }
}

function updateBadge(tabId) {
  const n = rankedStreams(tabId).length;
  browser.browserAction.setBadgeBackgroundColor({ color: "#e85d00", tabId }).catch(() => {});
  browser.browserAction.setBadgeText({ text: n ? String(n) : "", tabId }).catch(() => {});
}

// One HLS video = a master playlist plus one playlist per quality (and subtitle/audio tracks).
// Only the master is listed; the playlists it names are remembered here and left out.
const children = new Map(); // tabId -> Set of addresses that belong to a listed master

function parseMaster(text, base) {
  const uris = new Set();
  const heights = [];
  const lines = text.split(/\r?\n/).map((l) => l.trim());
  lines.forEach((line, i) => {
    if (line.startsWith("#EXT-X-STREAM-INF")) {
      const res = /RESOLUTION=\d+x(\d+)/.exec(line);
      if (res) heights.push(parseInt(res[1], 10));
      const next = lines.slice(i + 1).find((l) => l && !l.startsWith("#"));
      if (next) uris.add(absolute(next, base));
    }
    const media = /^#EXT-X-(MEDIA|I-FRAME-STREAM-INF):.*URI="([^"]*)"/.exec(line);
    if (media) uris.add(absolute(media[2], base));
  });
  const qualities = new Set(heights).size || uris.size;
  const best = heights.length ? `, up to ${Math.max(...heights)}p` : "";
  return { uris, info: `${qualities} ${qualities === 1 ? "quality" : "qualities"}${best}` };
}

function applyMaster(tabId, masterUrl, text) {
  const { uris, info } = parseMaster(text, /^https?:/i.test(masterUrl) ? masterUrl : "http://invalid.invalid/");
  uris.delete(masterUrl);
  const set = children.get(tabId) || new Set();
  uris.forEach((u) => set.add(u));
  children.set(tabId, set);
  const list = (found.get(tabId) || []).filter((x) => !set.has(x.url));
  for (const x of list) if (x.url === masterUrl) { x.info = info; x.parsed = true; }
  found.set(tabId, list);
  updateBadge(tabId);
}

async function learnMaster(tabId, entry) {
  try {
    applyMaster(tabId, entry.url, entry.text || await fetchText(entry.url));
  } catch (e) {
    // Could not read it: same-site quality playlists are hidden by guess (see rankedStreams).
    for (const x of found.get(tabId) || []) if (x.url === entry.url) x.parsed = false;
  }
}

function remember(tabId, entry) {
  if ((children.get(tabId) || new Set()).has(entry.url)) return;
  let list = found.get(tabId);
  if (!list) { list = []; found.set(tabId, list); }
  const i = list.findIndex((x) => x.url === entry.url);
  if (i >= 0) {
    const old = list.splice(i, 1)[0];
    entry = { ...old, ...entry, master: old.master || entry.master,
              size: entry.size > 0 ? entry.size : old.size,
              referrer: entry.referrer !== undefined ? entry.referrer : old.referrer };
  }
  list.push(entry);
  if (list.length > MAX_PER_TAB) list.splice(0, list.length - MAX_PER_TAB);
  updateBadge(tabId);
  if (entry.kind === "HLS" && entry.master && entry.parsed === undefined) {
    entry.parsed = null; // being read
    learnMaster(tabId, entry);
  }
}

// The Referer the browser really sent ("" = none, e.g. pages with referrerpolicy="no-referrer").
// VLC gets exactly that: some servers refuse requests whose Referer does not match.
const sentReferrer = new Map(); // requestId -> header value
const WATCH = { urls: ["http://*/*", "https://*/*"], types: ["media", "xmlhttprequest", "object", "other"] };
browser.webRequest.onSendHeaders.addListener((d) => {
  sentReferrer.set(d.requestId, header(d.requestHeaders, "referer"));
}, WATCH, ["requestHeaders"]);
const forgetRequest = (d) => { setTimeout(() => sentReferrer.delete(d.requestId), 2000); };
browser.webRequest.onCompleted.addListener(forgetRequest, WATCH);
browser.webRequest.onErrorOccurred.addListener(forgetRequest, WATCH);

function referrerOf(d) {
  // undefined = not known: the page address is used then.
  return sentReferrer.has(d.requestId) ? sentReferrer.get(d.requestId) : (d.documentUrl || d.originUrl || undefined);
}

// Requests made by a page's service worker have no tab; give them to the tabs of that site.
function rememberFor(d, entry) {
  if (d.tabId >= 0) { remember(d.tabId, entry); return; }
  let origin;
  try { origin = new URL(d.originUrl || d.documentUrl || "").origin; } catch (e) { return; }
  if (!/^https?:/.test(origin)) return; // the browser itself or another add-on
  browser.tabs.query({ url: origin + "/*" })
    .then((tabs) => tabs.forEach((t) => remember(t.id, { ...entry })))
    .catch(() => {});
}

browser.webRequest.onHeadersReceived.addListener((d) => {
  if (d.statusCode >= 400) return;
  const type = header(d.responseHeaders, "content-type");
  const kind = classify(d.url, type, d.type === "media",
    dispositionName(header(d.responseHeaders, "content-disposition")));
  if (!kind) return;
  const size = parseInt(header(d.responseHeaders, "content-length"), 10);
  // Content-Range "bytes 0-1/12345" gives the full size of ranged requests.
  const total = /\/(\d+)\s*$/.exec(header(d.responseHeaders, "content-range"));
  rememberFor(d, {
    url: d.url,
    kind,
    type: type.split(";")[0],
    size: total ? parseInt(total[1], 10) : (size > 0 ? size : -1),
    referrer: referrerOf(d),
    time: Date.now(),
  });
}, {
  urls: ["http://*/*", "https://*/*"],
  types: ["media", "xmlhttprequest", "object", "other", "main_frame", "sub_frame"],
}, ["responseHeaders"]);

// Many players load their playlist from an address that hides what it is (no .m3u8, sent
// as text/plain, octet-stream, JSON ...). Peek at the first bytes of script-loaded responses:
// a playlist starts with "#EXTM3U" (HLS) or "<MPD" (DASH). Only the first chunk is looked at,
// then the response flows on untouched.
const SNIFF_SKIP = /\.(js|mjs|css|woff2?|ttf|otf|eot|svg|gif|ico|webp|avif|jpe?g|png|bmp|ts|m4s|m4v|mp4|webm|mkv|mp3|aac|m4a|wasm|map|vtt|srt)$/i;

function sniff(buffer) {
  const bytes = new Uint8Array(buffer, 0, Math.min(buffer.byteLength, 1024));
  let text = "";
  for (const b of bytes) text += String.fromCharCode(b);
  text = text.replace(/^(\xEF\xBB\xBF|\uFEFF)/, "").trimStart();
  if (text.startsWith("#EXTM3U")) return { kind: "HLS", master: text.includes("#EXT-X-STREAM-INF") };
  if (/^(<\?xml[^>]*\?>\s*)?<MPD[\s>]/i.test(text)) return { kind: "DASH", master: true };
  return null;
}

function watchResponse(d) {
  if (typeof browser.webRequest.filterResponseData !== "function") return;
  if (d.tabId < 0 && !/^https?:/.test(d.originUrl || "")) return;
  let path;
  try { path = new URL(d.url).pathname; } catch (e) { return; }
  if (SNIFF_SKIP.test(path)) return;
  let filter;
  try { filter = browser.webRequest.filterResponseData(d.requestId); } catch (e) { return; }
  filter.ondata = (event) => {
    filter.write(event.data); // the page always gets its data first
    try {
      const hit = sniff(event.data);
      if (hit) {
        rememberFor(d, { url: d.url, kind: hit.kind, master: hit.master, type: "", size: -1,
                         referrer: referrerOf(d), time: Date.now() });
      }
    } catch (e) { /* ignore */ }
    filter.disconnect();
  };
  filter.onstop = () => { try { filter.close(); } catch (e) { /* already done */ } };
  filter.onerror = () => {};
}

browser.webRequest.onBeforeRequest.addListener((d) => {
  if (d.type === "main_frame") {
    // A real page load starts a fresh list (address changes made by the page itself do not).
    found.delete(d.tabId);
    children.delete(d.tabId);
    updateBadge(d.tabId);
    return;
  }
  watchResponse(d);
}, { urls: ["http://*/*", "https://*/*"], types: ["main_frame", "xmlhttprequest", "other"] }, ["blocking"]);

browser.tabs.onRemoved.addListener((tabId) => {
  found.delete(tabId);
  children.delete(tabId);
});

// Playlists that a player builds inside the page and hands over as a blob: address
// (reported by hook.js). They never travel over the network, so they are saved as a file.
function textId(text) {
  let h = 5381;
  for (let i = 0; i < text.length; i++) h = ((h * 33) ^ text.charCodeAt(i)) >>> 0;
  return h.toString(36) + text.length.toString(36);
}

function rememberPagePlaylist(tabId, msg) {
  const text = String(msg.text || "");
  if (tabId < 0 || !text.trimStart().startsWith("#EXTM3U") || text.length > 5e6) return;
  // Without absolute addresses VLC could not find the video pieces.
  const uris = text.split(/\r?\n/).map((l) => l.trim()).filter((l) => l && !l.startsWith("#"));
  if (!uris.length || !uris.every((u) => /^https?:\/\//i.test(u))) return;
  remember(tabId, {
    url: "inline:" + textId(text),
    label: "Playlist made by the video player",
    kind: "HLS",
    master: text.includes("#EXT-X-STREAM-INF"),
    text,
    type: "",
    size: -1,
    referrer: msg.noReferrer ? "" : String(msg.page || ""),
    time: Date.now(),
  });
}

// Look at the <video>/<audio> elements of every frame (embedded players live in iframes).
// This also finds videos that were already loaded before the add-on was installed.
const SCAN_CODE = `(() => {
  const out = [];
  for (const el of document.querySelectorAll("video, audio, video source, audio source")) {
    const media = el.tagName === "SOURCE" ? el.parentElement : el;
    const src = el.tagName === "SOURCE" ? el.src : (el.currentSrc || el.src || "");
    if (!/^https?:/i.test(src)) continue;
    out.push({ url: src, playing: !!(media && media.currentTime > 0 && !media.paused),
               area: media ? (media.clientWidth * media.clientHeight) : 0 });
  }
  return { page: location.href, items: out };
})();`;

async function scanTab(tabId) {
  let frames = [];
  try {
    frames = await browser.tabs.executeScript(tabId, { allFrames: true, code: SCAN_CODE });
  } catch (e) {
    return; // about: pages, addons.mozilla.org, ...
  }
  for (const frame of frames || []) {
    if (!frame || !Array.isArray(frame.items)) continue;
    for (const item of frame.items) {
      const known = (found.get(tabId) || []).find((x) => x.url === item.url);
      if (known) { known.playing = item.playing; known.area = item.area; continue; }
      remember(tabId, {
        url: item.url,
        kind: classify(item.url, "", true) || "Video",
        type: "",
        size: -1,
        referrer: frame.page || "",
        playing: item.playing,
        area: item.area,
        time: Date.now(),
      });
    }
  }
}

// Best guesses first: what is playing, then stream manifests, then big files, newest first.
function hostOf(url) {
  try { return new URL(url).host; } catch (e) { return ""; }
}

function rankedStreams(tabId) {
  let list = (found.get(tabId) || []).slice().reverse();
  // A master we could not read: its quality playlists are probably the other HLS from that site.
  const unread = new Set(list.filter((x) => x.master && x.parsed === false).map((x) => hostOf(x.url)));
  if (unread.size) list = list.filter((x) => x.kind !== "HLS" || x.master || !unread.has(hostOf(x.url)));
  const score = (x) => (x.playing ? 4 : 0) + (x.kind === "HLS" || x.kind === "DASH" ? 2 : 1) + (x.master ? 1 : 0);
  return list.sort((a, b) => score(b) - score(a) || (b.size || 0) - (a.size || 0) || (b.area || 0) - (a.area || 0));
}

// ---------------------------------------------------------------- choosing what VLC gets
function vlcSiteUrl(pageUrl, sites = VLC_SITES) {
  let u;
  try { u = new URL(pageUrl); } catch (e) { return null; }
  if (!sites.test(u.hostname)) return null;
  // YouTube: a clean watch address works best (also for youtu.be and Shorts links).
  if (/youtu/.test(u.hostname)) {
    let id = u.searchParams.get("v");
    const m = /^\/(?:shorts|embed|live|v)\/([\w-]{6,})/.exec(u.pathname);
    if (!id && m) id = m[1];
    if (!id && /youtu\.be$/.test(u.hostname)) id = u.pathname.slice(1).split("/")[0];
    return id ? `https://www.youtube.com/watch?v=${encodeURIComponent(id)}` : null;
  }
  return pageUrl;
}

// The page address yt-dlp should read (YouTube: a clean watch address), or null.
function ytdlpSiteUrl(pageUrl) {
  return vlcSiteUrl(pageUrl, YTDLP_SITES);
}

function isYtdlpHost(pageUrl) {
  try { return YTDLP_SITES.test(new URL(pageUrl).hostname); } catch (e) { return false; }
}

// What to play for a tab: a page that is itself a media file -> that address; a site yt-dlp
// or VLC knows -> the page ("site"); otherwise the best stream the page loaded; with nothing
// found, yt-dlp may still recognise the page (one of its ~1800 sites) -> "guess".
function pickForTab(tabId, pageUrl, canSite = false) {
  if (classify(pageUrl, "")) return { url: pageUrl, referrer: "" };
  const site = (canSite && ytdlpSiteUrl(pageUrl)) || vlcSiteUrl(pageUrl);
  if (site) return { url: site, referrer: "", site: true };
  const best = rankedStreams(tabId)[0];
  if (best) return { url: best.url, kind: best.kind, text: best.text, referrer: best.referrer !== undefined ? best.referrer : pageUrl };
  if (canSite && /^https?:/i.test(pageUrl || "") && !isYtdlpHost(pageUrl)) {
    return { url: pageUrl, referrer: "", site: true, guess: true };
  }
  return null;
}

// ---------------------------------------------------------------- the playlist file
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

function oneLine(text) {
  return String(text || "").replace(/[\r\n]+/g, " ").trim();
}

function safeName(text) {
  const name = oneLine(text).replace(/[\\/:*?"<>|\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ")
    .replace(/^[.\s]+|[.\s]+$/g, "");
  return (name || "video").slice(0, 80);
}

function playlistText({ url, referrer, title }) {
  const lines = ["#EXTM3U", `#EXTINF:-1,${oneLine(title) || url}`];
  if (referrer) lines.push(`#EXTVLCOPT:http-referrer=${oneLine(referrer)}`);
  lines.push(`#EXTVLCOPT:http-user-agent=${navigator.userAgent}`);
  lines.push(oneLine(url));
  return lines.join("\r\n") + "\r\n";
}

// Remember our playlists so they can be deleted once VLC has read them.
async function cleanup() {
  const { saved = [] } = await browser.storage.local.get({ saved: [] });
  const cutoff = Date.now() - KEEP_MINUTES * 60000;
  const keep = [];
  for (const item of saved) {
    if (item.time > cutoff) { keep.push(item); continue; }
    try { await browser.downloads.removeFile(item.id); } catch (e) { /* already gone */ }
    try { await browser.downloads.erase({ id: item.id }); } catch (e) { /* ignore */ }
  }
  await browser.storage.local.set({ saved: keep });
  return keep;
}

async function saveFile(text, name, type) {
  const href = URL.createObjectURL(new Blob([text], { type }));
  try {
    const id = await browser.downloads.download({
      url: href,
      filename: `${FOLDER}/${name}`,
      saveAs: false,
      conflictAction: "uniquify",
    });
    const saved = await cleanup();
    saved.push({ id, time: Date.now() });
    await browser.storage.local.set({ saved });
    return id;
  } finally {
    setTimeout(() => URL.revokeObjectURL(href), 60000);
  }
}

async function finished(id) {
  for (let i = 0; i < 100; i++) {
    const [item] = await browser.downloads.search({ id });
    if (!item || item.state === "interrupted") throw new Error("Firefox could not save the playlist.");
    if (item.state === "complete") return item;
    await new Promise((resolve) => setTimeout(resolve, 100));
  }
  throw new Error("Saving the playlist took too long.");
}

// ---------------------------------------------------------------- HLS length fix
// VLC 3 shows the longest track of an HLS stream as the movie length. Some servers give
// their subtitle (or audio) track a single huge piece, e.g. 36000 s, so VLC shows 10:00:00
// and the seek bar is useless. When a track is much longer than the video, VLC gets a copy
// of the playlists in which that track is cut to the video's length. Subtitles stay.
const LENGTH_SLACK = 60; // seconds a track may run past the video before it is fixed

async function fetchText(url, timeoutMs = 10000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeoutMs);
  try {
    const res = await fetch(url, { credentials: "include", cache: "no-store", signal: ctrl.signal });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    return (await res.text()).slice(0, 2e6);
  } finally {
    clearTimeout(timer);
  }
}

function absolute(uri, base) {
  try { return new URL(uri, base).href; } catch (e) { return uri; }
}

function absoluteTag(line, base) {
  return line.replace(/URI="([^"]*)"/g, (m, uri) => `URI="${absolute(uri, base)}"`);
}

function playlistLength(text) {
  return [...text.matchAll(/#EXTINF:\s*([-\d.]+)/g)].reduce((a, m) => a + Math.max(0, parseFloat(m[1]) || 0), 0);
}

// A media playlist with absolute addresses, ending at `limit` seconds.
function clampPlaylist(text, base, limit) {
  const header = [];
  const segments = [];
  let cur = null;
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || /^#EXT-X-(ENDLIST|TARGETDURATION)/.test(line)) continue;
    if (!cur && !segments.length && line.startsWith("#") && !line.startsWith("#EXTINF")) {
      header.push(absoluteTag(line, base));
      continue;
    }
    cur = cur || { lines: [], dur: 0, inf: -1 };
    if (line.startsWith("#EXTINF")) {
      cur.dur = Math.max(0, parseFloat(line.slice(8)) || 0);
      cur.inf = cur.lines.length;
      cur.lines.push(line);
    } else if (line.startsWith("#")) {
      cur.lines.push(absoluteTag(line, base));
    } else {
      cur.lines.push(absolute(line, base));
      segments.push(cur);
      cur = null;
    }
  }
  const body = [];
  let total = 0;
  let longest = 1;
  for (const seg of segments) {
    if (total >= limit - 0.001) break;
    const dur = Math.min(seg.dur, limit - total);
    if (seg.inf >= 0) seg.lines[seg.inf] = seg.lines[seg.inf].replace(/^#EXTINF:\s*[-\d.]+/, `#EXTINF:${dur.toFixed(3)}`);
    body.push(...seg.lines);
    total += dur;
    longest = Math.max(longest, dur);
  }
  if (header[0] !== "#EXTM3U") header.unshift("#EXTM3U");
  header.splice(1, 0, `#EXT-X-TARGETDURATION:${Math.ceil(longest)}`);
  return [...header, ...body, "#EXT-X-ENDLIST", ""].join("\n");
}

/**
 * For an HLS master playlist whose subtitle/audio tracks are far longer than the video:
 * returns { master, files: [{ key, text }] } where the master has absolute addresses and
 * refers to the fixed tracks as "{{key}}" (replaced by their file names once saved).
 * Returns null when nothing needs fixing or the playlists cannot be read.
 */
async function fixTrackLengths(url, text) {
  const base = url && /^https?:/i.test(url) ? url : "http://invalid.invalid/";
  const master = text || await fetchText(url);
  if (!/#EXT-X-STREAM-INF/.test(master)) return null;
  const lines = master.split(/\r?\n/);
  const i = lines.findIndex((l) => l.startsWith("#EXT-X-STREAM-INF"));
  const variant = lines.slice(i + 1).find((l) => l.trim() && !l.startsWith("#"));
  if (!variant) return null;
  const videoLength = playlistLength(await fetchText(absolute(variant.trim(), base)));
  if (!(videoLength > 0)) return null;

  const files = [];
  const fixedUri = new Map();
  const tracks = lines.filter((l) => l.startsWith("#EXT-X-MEDIA") && /URI="/.test(l)).slice(0, 8);
  for (const track of tracks) {
    const uri = absolute(/URI="([^"]*)"/.exec(track)[1], base);
    if (fixedUri.has(uri)) continue;
    let trackText;
    try { trackText = await fetchText(uri); } catch (e) { continue; }
    if (playlistLength(trackText) <= videoLength + LENGTH_SLACK) continue;
    const key = `track${files.length + 1}`;
    files.push({ key, text: clampPlaylist(trackText, uri, videoLength) });
    fixedUri.set(uri, key);
  }
  if (!files.length) return null;

  const out = lines.map((line) => {
    const t = line.trim();
    if (!t) return t;
    if (t.startsWith("#EXT-X-MEDIA")) {
      return t.replace(/URI="([^"]*)"/, (m, u) => {
        const abs = absolute(u, base);
        return fixedUri.has(abs) ? `URI="{{${fixedUri.get(abs)}}}"` : `URI="${abs}"`;
      });
    }
    return t.startsWith("#") ? absoluteTag(t, base) : absolute(t, base);
  });
  return { master: out.join("\n"), files };
}

async function savePlaylist(item) {
  let target = item.url;
  let text = item.text;
  const fileOf = async (id) => (await finished(id)).filename.split(/[\\/]/).pop();
  // Fixed tracks first: the stream playlist needs their file names. Plain names (no spaces)
  // because HLS resolves them like web addresses.
  const plain = safeName(item.title).replace(/[^\w-]+/g, "_").slice(0, 40) || "video";
  for (const file of item.extraFiles || []) {
    const name = await fileOf(await saveFile(file.text, `${plain}-${file.key}.m3u8`, "application/vnd.apple.mpegurl"));
    text = text.split(`{{${file.key}}}`).join(encodeURIComponent(name));
  }
  if (text) {
    // Save the stream playlist next to ours and point to it by file name.
    const base = safeName(item.title).replace(/[#%;]+/g, " ").replace(/\s+/g, " ").trim() || "video";
    target = await fileOf(await saveFile(text, `${base} - stream.m3u8`, "application/vnd.apple.mpegurl"));
  }
  return saveFile(playlistText({ ...item, url: target }), `${safeName(item.title)}.m3u`, "audio/x-mpegurl");
}

// ---------------------------------------------------------------- direct play (optional helper)
// Firefox does not let add-ons start programs. When the small "Play in VLC helper" is
// installed (one double-click on Windows), the add-on hands it the playlist it built and the
// helper starts VLC right away. Without it, the playlist is saved to Downloads instead.
const HOST = "play_in_vlc";
const HELPER_URL = "https://github.com/anowarhossainofficial08-maker/SwiftGet/releases/latest/download/PlayInVLC-Helper.exe";
let helperCache = null; // { ok, vlc, version, time }

async function helperStatus(force = false) {
  // A missing helper is asked again soon, so a fresh install is noticed quickly.
  const maxAge = helperCache && helperCache.ok ? 60000 : 15000;
  if (!force && helperCache && Date.now() - helperCache.time < maxAge) return helperCache;
  let res;
  try {
    res = await browser.runtime.sendNativeMessage(HOST, { action: "ping" });
  } catch (e) {
    res = { ok: false, missing: true };
  }
  helperCache = { ...(res || { ok: false }), time: Date.now() };
  return helperCache;
}

// The same files the Downloads way would save, with fixed names, for the helper to write.
function helperFiles(item) {
  const files = [];
  let target = item.url;
  let text = item.text;
  for (const file of item.extraFiles || []) {
    const name = `${file.key}.m3u8`;
    files.push({ name, text: file.text });
    text = text.split(`{{${file.key}}}`).join(name);
  }
  if (text) {
    files.push({ name: "stream.m3u8", text });
    target = "stream.m3u8";
  }
  files.push({ name: "play.m3u", text: playlistText({ ...item, url: target }) });
  return { action: "open", main: "play.m3u", files };
}

function canSite(helper) {
  return !!(helper && helper.ok && Array.isArray(helper.features) && helper.features.includes("site"));
}

function isYouTube(url) {
  try { return /(^|\.)(youtube\.com|youtu\.be|youtube-nocookie\.com)$/i.test(new URL(url).hostname); } catch (e) { return false; }
}

// The helper runs yt-dlp on the page and starts VLC with the real video (+ audio) address.
async function playSiteWithHelper(req, helper) {
  const tools = helper.tools || {};
  if (!tools.ytdlp || (isYouTube(req.url) && !tools.js)) {
    notify("First time only: the helper is getting its video tools (yt-dlp"
      + (isYouTube(req.url) ? " and Deno, about 60 MB" : ", about 20 MB")
      + "). VLC opens by itself when they are ready, usually within a minute or two.", "Setting up");
  }
  let res;
  try {
    res = await browser.runtime.sendNativeMessage(HOST, { action: "site", url: req.url, title: req.title || "" });
  } catch (e) {
    res = { ok: false, missing: true };
  }
  helperCache = null; // tools may have changed
  return res || { ok: false };
}

async function openWithHelper(item) {
  try {
    return await browser.runtime.sendNativeMessage(HOST, helperFiles(item));
  } catch (e) {
    helperCache = null;
    return { ok: false, missing: true };
  }
}

/** req: { url, kind?, text?, referrer?, title?, tabId? } -> { ok, direct?, id?, error? } */
async function play(req) {
  if (!req.text && (!req.url || !/^(https?|rtmps?|rtsp|mms):\/\//i.test(req.url))) {
    flashBadge(req.tabId, "!", "#c62828");
    return { ok: false, error: "This address cannot be played in VLC." };
  }
  if (req.kind === "HLS") {
    try {
      const fixed = await fixTrackLengths(req.text ? "" : req.url, req.text);
      if (fixed) req = { ...req, text: fixed.master, extraFiles: fixed.files };
    } catch (e) { /* playlists not readable from here: VLC reads them itself */ }
  }
  const helper = await helperStatus();
  if (req.site && canSite(helper)) {
    const res = await playSiteWithHelper(req, helper);
    if (res.ok) {
      flashBadge(req.tabId, "▶", "#2e7d32");
      return { ok: true, direct: true };
    }
    // Not readable by yt-dlp (e.g. needs a login): what the page itself loaded may still play.
    const best = !res.noVlc && !req.guess && req.tabId >= 0 ? rankedStreams(req.tabId)[0] : null;
    if (best && !vlcSiteUrl(req.url)) {
      return play({ url: best.url, kind: best.kind, text: best.text, title: req.title, tabId: req.tabId,
                    referrer: best.referrer !== undefined ? best.referrer : req.referrer });
    }
    if (res.noVlc || req.guess || !vlcSiteUrl(req.url)) {
      flashBadge(req.tabId, "!", "#c62828");
      const error = res.noVlc ? res.error : req.guess ? NO_VIDEO_ERROR
        : "Could not read this video: " + (res.error || "the helper did not answer");
      notify(error);
      return { ok: false, error };
    }
    // VLC knows this site itself: let it try with its own reader.
    notify("yt-dlp could not read this video (" + (res.error || "no answer") + "). Trying VLC's own way.");
  } else if (req.site && isYouTube(req.url)) {
    const s = await settings();
    const tip = helper.ok ? "update" : "install";
    if (s.ytHint !== tip) {
      await browser.storage.local.set({ ytHint: tip });
      notify(helper.ok
        ? "For YouTube, update the Play in VLC helper (download it again from the add-on popup and double-click it). "
          + "VLC's own YouTube support often stops working."
        : "YouTube plays reliably only with the Play in VLC helper (see the add-on popup). "
          + "Without it, VLC's own YouTube support is used, which often stops working.", "Tip for YouTube");
    }
  }
  if (req.guess) {
    flashBadge(req.tabId, "?", "#8a4b00");
    notify(NO_VIDEO_ERROR);
    return { ok: false, error: NO_VIDEO_ERROR };
  }
  if (helper.ok) {
    const res = await openWithHelper(req);
    if (res && res.ok) {
      flashBadge(req.tabId, "▶", "#2e7d32");
      return { ok: true, direct: true };
    }
    if (res && res.noVlc) {
      flashBadge(req.tabId, "!", "#c62828");
      notify(res.error);
      return { ok: false, error: res.error };
    }
    // Helper gone or refused: fall back to the Downloads way below.
  }
  try {
    const id = await savePlaylist(req);
    flashBadge(req.tabId, "▶", "#2e7d32");
    const s = await settings();
    if (!s.hintShown) {
      await browser.storage.local.set({ hintShown: true });
      notify("Open the saved file from Firefox's downloads list (the ↓ arrow) and it plays in VLC. "
        + "To skip this step, install the Play in VLC helper (see the add-on popup).", "Ready to play in VLC");
    }
    return { ok: true, id };
  } catch (e) {
    flashBadge(req.tabId, "!", "#c62828");
    return { ok: false, error: String((e && e.message) || e) };
  }
}

async function tabInfo(tabId) {
  try { return await browser.tabs.get(tabId); } catch (e) { return null; }
}

const NO_VIDEO_ERROR = "No video found yet. Play the video for a few seconds and try again. "
  + "If it still fails, reload the page (F5), play the video, then try again.";

async function playTab(tabId, pageUrl, title) {
  if (!pageUrl || title == null) {
    const tab = await tabInfo(tabId);
    if (!tab) return { ok: false, error: "Tab not found" };
    pageUrl = pageUrl || tab.url;
    title = title == null ? tab.title : title;
  }
  if (isDrmSite(pageUrl)) {
    flashBadge(tabId, "✕", "#c62828");
    notify(DRM_ERROR, "Protected video");
    return { ok: false, error: DRM_ERROR, drm: true };
  }
  const [helper] = await Promise.all([helperStatus(), scanTab(tabId)]);
  const pick = pickForTab(tabId, pageUrl, canSite(helper));
  if (!pick) {
    flashBadge(tabId, "?", "#8a4b00");
    notify(NO_VIDEO_ERROR);
    return { ok: false, error: NO_VIDEO_ERROR };
  }
  return play({ ...pick, title, tabId });
}

// A <video>/<audio> element: a real file address is used as is; blob:/MediaSource players
// fall back to what the tab loaded.
function playElement(tabId, src, pageUrl, title) {
  if (src && /^https?:/i.test(src) && !isDrmSite(pageUrl)) return play({ url: src, referrer: pageUrl, title, tabId });
  return playTab(tabId, pageUrl, title);
}

// ---------------------------------------------------------------- "Copy stream details"
// A short text report for bug reports: what the browser plays, and how the HLS playlist
// describes it (length, number of pieces, live or not). Long addresses are shortened.
const DURATION_CODE = `(() => [...document.querySelectorAll("video")].map((v) => ({
  duration: v.duration, time: v.currentTime, blob: (v.currentSrc || "").startsWith("blob:"),
  size: v.videoWidth + "x" + v.videoHeight })))();`;

function shortRef(text, base) {
  try {
    const u = new URL(text, base);
    // Long path parts are cut: enough to see the shape, without access tokens.
    const parts = u.pathname.split("/").map((p) => (p.length > 6 ? p.slice(0, 4) + "…" : p));
    const path = parts.length > 6 ? parts.slice(0, 6).join("/") + "/…" : parts.join("/");
    return u.host + path + (u.search ? "?…" : "");
  } catch (e) {
    return text.length > 48 ? text.slice(0, 48) + "…" : text;
  }
}

function shortenPlaylist(text, base) {
  return text.split(/\r?\n/).map((line) => {
    if (!line || line.startsWith("#")) {
      return line.replace(/URI="([^"]*)"/g, (m, uri) => `URI="${shortRef(uri, base)}"`);
    }
    return shortRef(line.trim(), base);
  });
}

function hms(sec) {
  if (!isFinite(sec)) return String(sec);
  const s = Math.round(sec);
  return `${Math.floor(s / 3600)}:${String(Math.floor(s / 60) % 60).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
}

function describeMedia(text) {
  const durations = [...text.matchAll(/#EXTINF:\s*([-\d.]+)/g)].map((m) => parseFloat(m[1]));
  const total = durations.reduce((a, b) => a + (b > 0 ? b : 0), 0);
  const counts = {};
  for (const d of durations) counts[d] = (counts[d] || 0) + 1;
  const common = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 5)
    .map(([d, n]) => `${d}s×${n}`).join(", ");
  const hosts = new Set(text.split(/\r?\n/).filter((l) => l && !l.startsWith("#"))
    .map((l) => { try { return new URL(l, "http://relative.invalid/").host; } catch (e) { return "?"; } }));
  return [
    `pieces: ${durations.length}, total by playlist: ${hms(total)} (${Math.round(total)} s)`,
    `most common piece lengths: ${common || "-"}`,
    `ENDLIST: ${/#EXT-X-ENDLIST/.test(text) ? "yes" : "NO (looks live)"}, `
      + `type: ${(/#EXT-X-PLAYLIST-TYPE:(\w+)/.exec(text) || [, "-"])[1]}, `
      + `discontinuities: ${(text.match(/#EXT-X-DISCONTINUITY\b/g) || []).length}, `
      + `encrypted: ${/#EXT-X-KEY:METHOD=(?!NONE)/.test(text) ? "yes" : "no"}`,
    `piece hosts: ${[...hosts].join(", ")}`,
  ];
}


async function streamReport(tabId) {
  const tab = await tabInfo(tabId);
  const h = await helperStatus(true);
  const out = [`Play in VLC ${browser.runtime.getManifest().version} – stream details`,
    `helper: ${h.ok ? `${h.version}, VLC ${h.vlc ? "found" : "NOT found"}`
      + (canSite(h) ? `, yt-dlp ${h.tools && h.tools.ytdlp ? "ready" : "not yet"}` : ", no site support") : "not installed"}`,
    ...(tab && isDrmSite(tab.url) ? ["site: DRM-protected service"] : []),
    `page: ${tab ? shortRef(tab.url) : "?"}`];
  try {
    const frames = await browser.tabs.executeScript(tabId, { allFrames: true, code: DURATION_CODE });
    const vids = [].concat(...(frames || []).filter(Array.isArray));
    for (const v of vids) {
      out.push(`browser video: length ${hms(v.duration)}, at ${hms(v.time)}, ${v.size}${v.blob ? ", blob" : ""}`);
    }
    if (!vids.length) out.push("browser video: none found");
  } catch (e) {
    out.push("browser video: cannot look (" + e.message + ")");
  }
  await scanTab(tabId);
  const streams = rankedStreams(tabId);
  out.push(`found: ${streams.map((x) => x.kind + (x.master ? "(master)" : "")).join(", ") || "nothing"}`);
  const hls = streams.find((x) => x.kind === "HLS");
  if (!hls) return out.join("\n");
  out.push("", `HLS: ${hls.label || shortRef(hls.url)}`, `referrer: ${hls.referrer === "" ? "(none)" : shortRef(hls.referrer || "-")}`);
  try {
    let base = hls.url.startsWith("inline:") ? "http://relative.invalid/" : hls.url;
    let text = hls.text || await fetchText(hls.url);
    if (/#EXT-X-STREAM-INF/.test(text)) {
      out.push("--- master playlist ---", ...shortenPlaylist(text, base).slice(0, 20));
      for (const m of text.matchAll(/#EXT-X-MEDIA:[^\n]*?TYPE=(\w+)[^\n]*?URI="([^"]*)"/g)) {
        try {
          out.push(`track ${m[1]}: ${hms(playlistLength(await fetchText(absolute(m[2], base))))}`);
        } catch (e) {
          out.push(`track ${m[1]}: not readable (${e.message})`);
        }
      }
      const lines = text.split(/\r?\n/);
      const i = lines.findIndex((l) => l.startsWith("#EXT-X-STREAM-INF"));
      const variant = lines.slice(i + 1).find((l) => l.trim() && !l.startsWith("#"));
      base = new URL(variant.trim(), base).href;
      text = await fetchText(base);
    }
    const lines = shortenPlaylist(text, base);
    out.push("--- media playlist ---", ...describeMedia(text), "--- first lines ---", ...lines.slice(0, 15),
      "--- last lines ---", ...lines.filter((l) => l !== "").slice(-6));
  } catch (e) {
    out.push("could not read the playlist: " + e.message);
  }
  return out.join("\n");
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
  const title = tab ? tab.title : "";
  switch (info.menuItemId) {
    case "vlc-media":
      playElement(tabId, info.srcUrl, info.frameUrl || info.pageUrl, title);
      break;
    case "vlc-link": {
      const site = ytdlpSiteUrl(info.linkUrl);
      play({ url: site || info.linkUrl, site: !!site, referrer: info.pageUrl, title: info.linkText || title, tabId });
      break;
    }
    case "vlc-page":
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
    case "settings": // content.js: no button on videos VLC can never play
      return settings().then((s) => ({ ...s, drm: isDrmSite((sender.tab && sender.tab.url) || sender.url) }));
    case "streams":
      return scanTab(msg.tabId).then(() => rankedStreams(msg.tabId));
    case "playElement": // the button on a video
      return playElement(senderTab, msg.src, msg.pageUrl, msg.title);
    case "playTab": // popup
      return playTab(msg.tabId, null, null);
    case "helperStatus": // popup
      return helperStatus(true).then((h) => ({ ...h, downloadUrl: HELPER_URL }));
    case "report": // popup: "Copy stream details"
      return streamReport(msg.tabId).catch((e) => "report failed: " + e.message);
    case "playUrl": { // a detected stream, from the popup
      const entry = (found.get(msg.tabId) || []).find((x) => x.url === msg.url);
      return play({ url: msg.url, kind: entry && entry.kind, text: entry && entry.text, title: msg.title, tabId: msg.tabId,
                    referrer: entry && entry.referrer !== undefined ? entry.referrer : msg.referrer });
    }
    case "pagePlaylist": // hook.js
      rememberPagePlaylist(senderTab, msg);
      return undefined;
    default:
      return undefined;
  }
});

browser.runtime.onStartup.addListener(() => { cleanup().catch(() => {}); });
