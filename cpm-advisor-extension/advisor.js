// Pure logic: parsing Adsterra data and ranking countries. No DOM or chrome.* here,
// so it can be tested with Node (see tests/test_advisor.js).
(function (root) {
  'use strict';

  // ---------- country names <-> ISO codes (built from the browser's own data) ----------
  const regionNames = new Intl.DisplayNames(['en'], { type: 'region' });
  const nameToCode = new Map();
  // Region groups, pseudo codes and retired codes that ICU still names (DD = Germany, SU = Russia, ...).
  const NOT_COUNTRIES = new Set(['UK', 'EU', 'EZ', 'UN', 'ZZ', 'QO', 'XA', 'XB',
    'AN', 'HV', 'DY', 'BU', 'ZR', 'CS', 'YU', 'DD', 'FX', 'NH', 'RH', 'SU', 'TP', 'VD', 'YD']);
  const A = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';
  for (const a of A) for (const b of A) {
    const code = a + b;
    if (NOT_COUNTRIES.has(code)) continue;
    let name;
    try { name = regionNames.of(code); } catch (_) { continue; }
    const key = name && name.toLowerCase();
    if (key && name !== code && !nameToCode.has(key)) nameToCode.set(key, code);
  }
  const ALIASES = {
    'usa': 'US', 'united states of america': 'US', 'uk': 'GB', 'great britain': 'GB', 'england': 'GB',
    'russian federation': 'RU', 'korea, republic of': 'KR', 'south korea': 'KR', 'viet nam': 'VN',
    'czech republic': 'CZ', 'uae': 'AE', 'iran, islamic republic of': 'IR', 'turkey': 'TR',
    'hong kong sar china': 'HK', 'macao sar china': 'MO', 'ivory coast': 'CI',
  };
  for (const [k, v] of Object.entries(ALIASES)) nameToCode.set(k, v);

  function toCountry(raw) {
    const s = String(raw == null ? '' : raw).trim();
    if (!s) return { code: '??', name: 'Unknown' };
    if (/^[A-Za-z]{2}$/.test(s)) {
      const code = s.toUpperCase() === 'UK' ? 'GB' : s.toUpperCase();
      let name = code;
      try { name = regionNames.of(code) || code; } catch (_) {}
      return { code, name };
    }
    const code = nameToCode.get(s.toLowerCase());
    return { code: code || s.slice(0, 2).toUpperCase(), name: s, known: !!code };
  }

  // ---------- numbers ----------
  // eu: the source writes "1.000" for a thousand (semicolon CSVs). Otherwise "1.250" is 1.25,
  // which is how ad panels print CPMs.
  function num(v, eu = false) {
    if (typeof v === 'number') return Number.isFinite(v) ? v : 0;
    if (v == null) return 0;
    let s = String(v).trim().replace(/[$€\s%]/g, '').replace(/usd$/i, '');
    // "1.234,56" / "1.234.567" (EU) -> "1234.56"; "1,234.56" -> "1234.56"; "1234,56" -> "1234.56"
    const euThousands = eu ? /^-?\d{1,3}(\.\d{3})+(,\d+)?$/ : /^-?\d{1,3}((\.\d{3}){2,}(,\d+)?|(\.\d{3})+,\d+)$/;
    if (euThousands.test(s)) s = s.replace(/\./g, '').replace(',', '.');
    else if (/^-?\d+,\d{1,2}$/.test(s)) s = s.replace(',', '.');
    else s = s.replace(/,/g, '');
    const n = parseFloat(s);
    return Number.isFinite(n) ? n : 0;
  }

  function pick(obj, keys) {
    for (const k of keys) if (obj[k] !== undefined && obj[k] !== null && obj[k] !== '') return obj[k];
    return undefined;
  }

  const COUNTRY_KEYS = ['country', 'country_code', 'countryCode', 'country_name', 'geo', 'name', 'Country', 'Geo'];
  const IMPR_KEYS = ['impression', 'impressions', 'views', 'Impression', 'Impressions'];
  const REV_KEYS = ['revenue', 'income', 'earnings', 'profit', 'Revenue', 'Income'];
  const CLICK_KEYS = ['clicks', 'click', 'Clicks'];

  // Merge rows of the same country (the API or a CSV can return one row per day/placement).
  function aggregate(items, eu = false) {
    const map = new Map();
    for (const it of items) {
      const c = toCountry(pick(it, COUNTRY_KEYS));
      const row = map.get(c.code) || { code: c.code, name: c.name, impressions: 0, revenue: 0, clicks: 0 };
      row.impressions += num(pick(it, IMPR_KEYS), eu);
      row.revenue += num(pick(it, REV_KEYS), eu);
      row.clicks += num(pick(it, CLICK_KEYS), eu);
      map.set(c.code, row);
    }
    return [...map.values()].filter(r => r.impressions > 0 || r.revenue > 0);
  }

  // Adsterra JSON -> rows. Accepts {items:[...]}, {data:[...]}, {items:{US:{...}}} or a bare array.
  function normalizeApi(json) {
    let items = json && (json.items || json.data || json.stats || json.result);
    if (!items && Array.isArray(json)) items = json;
    if (items && !Array.isArray(items) && typeof items === 'object') {
      items = Object.entries(items).map(([k, v]) => (typeof v === 'object' ? { country: k, ...v } : null)).filter(Boolean);
    }
    if (!Array.isArray(items)) throw new Error('Response-এ কোনো statistics list পাওয়া যায়নি');
    if (items.length && pick(items[0], COUNTRY_KEYS) === undefined) {
      throw new Error('Response-এ country কলাম নেই (group_by=country কাজ করেনি)');
    }
    return aggregate(items);
  }

  // ---------- CSV ----------
  function parseCsv(text) {
    text = text.replace(/^﻿/, '');
    const firstLine = text.split(/\r?\n/, 1)[0];
    const counts = { ',': 0, ';': 0, '\t': 0 };
    for (const ch of firstLine) if (ch in counts) counts[ch]++;
    const delim = Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0];

    const rows = [];
    let row = [], cell = '', q = false;
    for (let i = 0; i < text.length; i++) {
      const ch = text[i];
      if (q) {
        if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; }
        else if (ch === '"') q = false;
        else cell += ch;
      } else if (ch === '"') q = true;
      else if (ch === delim) { row.push(cell); cell = ''; }
      else if (ch === '\n' || ch === '\r') {
        if (ch === '\r' && text[i + 1] === '\n') i++;
        row.push(cell); cell = '';
        if (row.some(c => c.trim() !== '')) rows.push(row);
        row = [];
      } else cell += ch;
    }
    row.push(cell);
    if (row.some(c => c.trim() !== '')) rows.push(row);
    if (rows.length < 2) throw new Error('CSV-তে কোনো data row নেই');

    const header = rows[0].map(h => h.trim().toLowerCase());
    const find = (re) => header.findIndex(h => re.test(h));
    const ci = find(/country|geo/);
    const ii = find(/impression|views/);
    const ri = find(/revenue|income|earning/);
    const ki = find(/^clicks?$/);
    if (ci < 0 || ii < 0 || ri < 0) {
      throw new Error('CSV-তে Country, Impressions আর Revenue কলাম লাগবে। পাওয়া গেছে: ' + rows[0].join(', '));
    }
    const items = rows.slice(1)
      .filter(r => !/^(total|sum|all)$/i.test((r[ci] || '').trim()))
      .map(r => ({ country: r[ci], impressions: r[ii], revenue: r[ri], clicks: ki >= 0 ? r[ki] : 0 }));
    return aggregate(items, delim === ';');
  }

  // ---------- analysis ----------
  // rows: current period, prevRows: previous period (optional), costs: {CODE: cost per 1000 visits}
  function analyze(rows, prevRows, opts) {
    const minImpr = Math.max(0, num(opts.minImpr));
    const margin = Math.min(0.95, Math.max(0, num(opts.margin) / 100));
    const costs = opts.costs || {};

    const totalImpr = rows.reduce((s, r) => s + r.impressions, 0);
    const totalRev = rows.reduce((s, r) => s + r.revenue, 0);
    const avgCpm = totalImpr ? (totalRev / totalImpr) * 1000 : 0;
    const prev = new Map((prevRows || []).map(r => [r.code, r]));
    const k = minImpr; // weight of the prior (in impressions)

    const out = rows.map(r => {
      const cpm = r.impressions ? (r.revenue / r.impressions) * 1000 : 0;
      // Shrink small samples toward the account average so 200 lucky impressions don't top the list.
      const adjCpm = (r.impressions + k) ? ((r.revenue + (k * avgCpm) / 1000) / (r.impressions + k)) * 1000 : 0;
      const enough = r.impressions >= minImpr;

      let trend = null;
      const p = prev.get(r.code);
      if (p && p.impressions >= Math.max(1, minImpr / 2) && enough) {
        const pc = (p.revenue / p.impressions) * 1000;
        if (pc > 0) trend = (cpm - pc) / pc;
      }

      const maxBid = adjCpm * (1 - margin);
      const costRaw = costs[r.code];
      const cost = costRaw === undefined || costRaw === '' || costRaw === null ? null : num(costRaw);
      const profit = cost === null ? null : cpm - cost;
      const roi = cost ? (cpm - cost) / cost : null;

      return { ...r, cpm, adjCpm, enough, trend, maxBid, cost, profit, roi };
    });

    // Verdicts. rank: lower is better (used for sorting the "পরামর্শ" column).
    const ranked = out.filter(r => r.enough).sort((a, b) => b.adjCpm - a.adjCpm);
    const topCut = Math.max(1, Math.ceil(ranked.length * 0.2));
    const topSet = new Set(ranked.slice(0, topCut).map(r => r.code));

    for (const r of out) {
      if (r.cost !== null && r.enough) {
        if (r.roi >= margin) set(r, 'scale', 1, 'Scale করুন', `ROI ${pct(r.roi)}`);
        else if (r.roi >= 0) set(r, 'lower', 4, 'Bid কমান', `লাভ কম, ${money(r.maxBid)}-এর নিচে কিনুন`);
        else set(r, 'pause', 8, 'Pause করুন', `ক্ষতি ${money(-r.profit)} /1000`);
      } else if (!r.enough) {
        set(r, 'test', 6, 'আরো test', `${fmtInt(r.impressions)} impression, ভরসার জন্য কম`);
      } else if (topSet.has(r.code)) {
        set(r, 'top', 2, 'Top, target করুন', 'CPM সবচেয়ে বেশিগুলোর মধ্যে');
      } else if (r.adjCpm >= avgCpm) {
        set(r, 'good', 3, 'ভালো', 'গড়ের চেয়ে বেশি');
      } else if (r.adjCpm < avgCpm * 0.5) {
        set(r, 'avoid', 7, 'এড়িয়ে চলুন', 'গড়ের অর্ধেকেরও কম');
      } else {
        set(r, 'ok', 5, 'সাধারণ', 'গড়ের নিচে');
      }
      if (r.trend !== null && r.trend <= -0.3 && (r.verdict === 'top' || r.verdict === 'good' || r.verdict === 'scale')) {
        r.note += `, তবে CPM ${pct(-r.trend)} কমেছে`;
      }
    }

    const good = out.filter(r => ['scale', 'top', 'good'].includes(r.verdict))
      .sort((a, b) => a.rank - b.rank || b.adjCpm - a.adjCpm);
    const bad = out.filter(r => ['pause', 'avoid'].includes(r.verdict))
      .sort((a, b) => b.rank - a.rank || a.adjCpm - b.adjCpm);

    return { rows: out, totals: { impressions: totalImpr, revenue: totalRev, cpm: avgCpm, countries: rows.length }, good, bad };
  }

  function set(r, verdict, rank, label, note) { r.verdict = verdict; r.rank = rank; r.label = label; r.note = note; }
  function pct(x) { return Math.round(x * 100) + '%'; }
  function money(x) { return '$' + (Math.abs(x) >= 10 ? x.toFixed(2) : x.toFixed(3)); }
  function fmtInt(x) { return Math.round(x).toLocaleString('en-US'); }

  // =====================================================================================
  // Market (global) rates: what advertisers bid per country, read from the Adsterra
  // advertiser panel (Traffic Estimator) or from text the user pastes.
  // =====================================================================================

  // Strict lookup: only real countries, so random words/ids never become a "country".
  function countryCode(raw, { allowLower = true } = {}) {
    if (raw == null || typeof raw === 'object') return null;
    const s = String(raw).trim();
    if (/^[A-Za-z]{2}$/.test(s)) {
      if (!allowLower && s !== s.toUpperCase()) return null;
      let code = s.toUpperCase();
      if (code === 'UK') code = 'GB';
      if (NOT_COUNTRIES.has(code)) return null;
      let name;
      try { name = regionNames.of(code); } catch (_) { return null; }
      return name && name !== code ? code : null;
    }
    return nameToCode.get(s.toLowerCase().replace(/\s+/g, ' ')) || null;
  }
  function countryName(code) {
    try { return regionNames.of(code) || code; } catch (_) { return code; }
  }

  const COUNTRY_KEY_RE = /^(country|countries|country_?code|country_?iso|country_?name|geo|geo_?code|iso|iso2|iso_?code|code|name|title|label|value|id)$/i;
  // Most specific first: the "recommended" bid is what the Traffic Estimator suggests.
  const PRICE_KEYS = [
    /recommend/i, /suggest/i, /optimal/i, /avg|average|mean|median/i, /^e?cpm$/i, /cpm/i, /^bid$/i, /bid/i,
    /^rate$/i, /rate/i, /^price$/i, /price/i, /cpc/i, /cpa/i, /payout/i, /cost/i,
  ];
  const SKIP_PRICE_RE = /(^|_)id$|count|impress|click|volume|traffic|reach|total|budget|limit|percent|share|ctr|^min|^max|_min$|_max$|min_|max_/i;
  const FORMAT_WORD_RE = /^(pop_?under|popunder|social_?bar|banner|native(_banner)?|direct_?link|smart_?link|push|in_?page_?push|interstitial|video|pop)s?$/i;
  const DEVICE_WORD_RE = /^(mobile|desktop|tablet|android|ios|windows|mac_?os|linux)$/i;
  const CONTEXT_KEYS = { format: /^(format|ad_?format|format_?name|ad_?type|product|placement_?type)$/i, device: /^(device|device_?type|platform|os)$/i };

  // Same format written many ways ("pop_under", "Popunder") -> one name, so filters don't split.
  const FORMAT_NAMES = {
    popunder: 'Popunder', pop: 'Popunder', socialbar: 'Social Bar', banner: 'Banner', nativebanner: 'Native Banner',
    native: 'Native Banner', directlink: 'Direct Link', smartlink: 'Direct Link', inpagepush: 'In-Page Push',
    push: 'In-Page Push', interstitial: 'Interstitial', video: 'Video',
  };
  const DEVICE_NAMES = { mobiletablet: 'Mobile', mobileandtablet: 'Mobile', mobile: 'Mobile', desktop: 'Desktop', tablet: 'Tablet', android: 'Android', ios: 'iOS', windows: 'Windows', macos: 'macOS', linux: 'Linux' };
  function cleanLabel(v, table) {
    if (v == null) return undefined;
    const s = String(v).trim();
    if (!s || /^\d+$/.test(s)) return undefined; // numeric ids say nothing to the user
    const k = s.toLowerCase().replace(/[^a-z]/g, '').replace(/s$/, '');
    return table[k] || table[k + 's'] || s.slice(0, 30);
  }
  const formatName = (v) => cleanLabel(v, FORMAT_NAMES);
  const deviceName = (v) => cleanLabel(v, DEVICE_NAMES);

  function priceOf(obj) {
    const entries = Object.entries(obj).filter(([k, v]) => !SKIP_PRICE_RE.test(k) && isPrice(v));
    for (const re of PRICE_KEYS) {
      const hit = entries.find(([k]) => re.test(k));
      if (hit) return { field: hit[0], value: priceNum(hit[1]) };
    }
    return null;
  }
  // Price, or the middle of a min–max range when the panel only shows a range.
  function priceOrRange(obj) {
    const p = priceOf(obj);
    if (p) return p;
    const lo = rangeOf(obj, 'min'), hi = rangeOf(obj, 'max');
    if (lo !== undefined && hi !== undefined && hi >= lo) return { field: 'min–max', value: (lo + hi) / 2 };
    return null;
  }
  function priceNum(v) { return v && typeof v === 'object' ? num(v.amount ?? v.value) : num(v); }
  function isPrice(v) {
    if (typeof v === 'number') return v > 0 && v < 1000;
    if (typeof v === 'string' && /^\s*\$?\s*\d+([.,]\d+)?\s*$/.test(v)) { const n = num(v); return n > 0 && n < 1000; }
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      // {amount: 1.2, currency: "USD"} style
      const a = v.amount ?? v.value;
      return a !== undefined && isPrice(a);
    }
    return false;
  }
  function rangeOf(obj, which) {
    const re = which === 'min' ? /(^|_)min|min(_|$)|minimum|lowest/i : /(^|_)max|max(_|$)|maximum|highest/i;
    for (const [k, v] of Object.entries(obj)) if (re.test(k) && !/count|impress|click|budget/i.test(k) && isPrice(v)) return priceNum(v);
    return undefined;
  }
  function metricOf(field, ctx) {
    const s = `${field} ${ctx || ''}`.toLowerCase();
    if (/cpc/.test(s)) return 'CPC';
    if (/cpa/.test(s)) return 'CPA';
    return 'CPM';
  }
  function ctxValue(obj, which) {
    for (const [k, v] of Object.entries(obj)) {
      if (typeof v !== 'string' && typeof v !== 'number') continue;
      const s = String(v);
      if (s.length >= 40) continue;
      if (CONTEXT_KEYS[which].test(k)) return s;
      // a plain "type" key counts only when its value is clearly a format / device name
      if (/^type$/i.test(k)) {
        const w = s.toLowerCase().replace(/[\s-]+/g, '_');
        if (which === 'format' && FORMAT_WORD_RE.test(w)) return s;
        if (which === 'device' && DEVICE_WORD_RE.test(w)) return s;
      }
    }
    return undefined;
  }

  // Walk any JSON and pull out {code, value, ...} rows. Handles:
  //   [{country:"US", recommended_cpm: 1.2}, ...]
  //   [{geo:{code:"US", name:"United States"}, bid:{amount:1.2}}]
  //   {US: 1.2, GB: 0.8}   and   {US: {cpm: 1.2}, ...}
  function extractRates(json, meta = {}) {
    const out = [];
    const seen = new WeakSet();
    function countryIn(obj) {
      // Lower-case 2-letter values ("in", "no") count only under an explicit country/geo key.
      const look = (k, v) => countryCode(v, { allowLower: /country|geo|iso/i.test(k) });
      for (const [k, v] of Object.entries(obj)) {
        if (!COUNTRY_KEY_RE.test(k)) continue;
        if (v && typeof v === 'object' && !Array.isArray(v)) {
          if (!/country|geo/i.test(k)) continue;
          for (const [k2, v2] of Object.entries(v)) if (COUNTRY_KEY_RE.test(k2)) { const c = look(k + k2, v2); if (c) return c; }
        } else {
          const c = look(k, v);
          if (c) return c;
        }
      }
      return null;
    }
    function push(code, price, obj, ctx) {
      out.push({
        code, name: countryName(code), value: price.value, field: price.field,
        metric: metricOf(price.field, ctx.metric || meta.metric),
        min: obj ? rangeOf(obj, 'min') : undefined, max: obj ? rangeOf(obj, 'max') : undefined,
        format: formatName((obj && ctxValue(obj, 'format')) || ctx.format || meta.format),
        device: deviceName((obj && ctxValue(obj, 'device')) || ctx.device || meta.device),
      });
    }
    function walk(node, ctx, depth) {
      if (!node || typeof node !== 'object' || depth > 12 || seen.has(node)) return;
      seen.add(node);
      if (Array.isArray(node)) { for (const x of node) walk(x, ctx, depth + 1); return; }

      const here = { ...ctx };
      const f = ctxValue(node, 'format'); if (f) here.format = f;
      const d = ctxValue(node, 'device'); if (d) here.device = d;

      const code = countryIn(node);
      if (code) {
        const p = priceOrRange(node);
        if (p) { push(code, p, node, here); }
        else {
          // price may sit one level down: {country:"US", estimate:{recommended_cpm:1.2}}
          for (const v of Object.values(node)) {
            if (v && typeof v === 'object' && !Array.isArray(v)) { const p2 = priceOrRange(v); if (p2) { push(code, p2, v, here); break; } }
          }
        }
      }
      // Map keyed by country code: {US: 1.2} or {US: {cpm: 1.2}}
      const keys = Object.keys(node);
      const codeKeys = keys.filter(k => countryCode(k, { allowLower: false }));
      if (codeKeys.length >= 2 && codeKeys.length >= keys.length * 0.6) {
        for (const k of codeKeys) {
          const v = node[k];
          if (isPrice(v)) push(countryCode(k), { field: 'value', value: priceNum(v) }, null, here);
          else if (v && typeof v === 'object' && !Array.isArray(v)) { const p = priceOrRange(v); if (p) push(countryCode(k), p, v, here); }
        }
      }
      // Groups keyed by format or device: {popunder: [...], social_bar: [...]} / {mobile: {...}}
      for (const [k, v] of Object.entries(node)) {
        if (!v || typeof v !== 'object') continue;
        let sub = here;
        if (FORMAT_WORD_RE.test(k)) sub = { ...here, format: k };
        else if (DEVICE_WORD_RE.test(k)) sub = { ...here, device: k };
        walk(v, sub, depth + 1);
      }
    }
    walk(json, {}, 0);
    // The estimate for ONE country chosen in the form often comes back without the country in it
    // ({"recommended_price": 0.5}); then the country comes from the request (meta.country).
    if (!out.length && meta.country) {
      const queue = [json];
      for (let i = 0; i < queue.length && i < 500; i++) {
        const n = queue[i];
        if (!n || typeof n !== 'object') continue;
        if (!Array.isArray(n)) {
          const p = priceOrRange(n);
          if (p) { push(meta.country, p, n, {}); break; }
        }
        for (const v of Object.values(n)) if (v && typeof v === 'object') queue.push(v);
      }
    }
    // de-duplicate (same country/format/device/metric): keep the last one seen
    const map = new Map();
    for (const r of out) map.set(rateKey(r), r);
    return [...map.values()];
  }

  let NAMES_BY_LENGTH = null;
  function findCountryInText(line) {
    NAMES_BY_LENGTH ||= [...nameToCode.keys()].sort((a, b) => b.length - a.length);
    const lower = String(line).toLowerCase();
    for (const n of NAMES_BY_LENGTH) {
      if (n.length < 4) continue;
      const i = lower.indexOf(n);
      if (i >= 0 && !/[a-z]/.test(lower[i - 1] || '') && !/[a-z]/.test(lower[i + n.length] || '')
          && !/\bnew\s$/.test(lower.slice(Math.max(0, i - 4), i))) return nameToCode.get(n);
    }
    for (const t of String(line).split(/[^A-Za-z]+/)) { const c = /^[A-Z]{2}$/.test(t) && countryCode(t, { allowLower: false }); if (c) return c; }
    return null;
  }
  function findPriceInText(line) {
    // "$1.25" / "1.25 $" / "1.25 USD" wins over any other number on the line
    const dollar = line.match(/\$\s*(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?)\s*(?:\$|usd\b)/i);
    if (dollar) { const v = num(dollar[1] || dollar[2]); if (v > 0 && v < 1000) return v; }
    // otherwise the first decimal number that isn't a count ("1,234"), a percentage or a whole number
    const re = /(\d[\d.,]*)(\s*%)?/g;
    let m;
    while ((m = re.exec(line))) {
      const t = m[1].replace(/[.,]+$/, '');
      if (m[2]) continue;
      if (!/[.,]\d/.test(t)) continue;
      if ((t.match(/[.,]/g) || []).length > 1) continue;
      if (/^[1-9]\d{0,2},\d{3}$/.test(t)) continue;
      const v = num(t);
      if (v > 0 && v < 1000) return v;
    }
    return null;
  }

  // Text copied from a page or a spreadsheet: one country + one price per line,
  // or the country on one line and its price on a following line.
  function parsePasted(text) {
    const out = new Map();
    const lines = String(text).split(/\r?\n/).map(l => l.trim()).filter(Boolean);
    const findCountry = findCountryInText;
    const findPrice = findPriceInText;
    let pending = null, pendingAge = 0;
    for (const line of lines) {
      const c = findCountry(line);
      const p = findPrice(line);
      if (c && p) { out.set(c, p); pending = null; }
      else if (c) { pending = c; pendingAge = 0; }
      else if (p && pending) { out.set(pending, p); pending = null; }
      // a country waits at most 2 lines for its price
      else if (pending && ++pendingAge > 2) pending = null;
    }
    const metric = /\bcpc\b/i.test(text) && !/\bcpm\b/i.test(text) ? 'CPC' : 'CPM';
    return [...out].map(([code, value]) => ({ code, name: countryName(code), value, field: 'pasted', metric }));
  }

  // Adsterra "Create campaign" page: the "Smart traffic estimation" side panel shows the
  // estimate for what is chosen in the form. sel = {country, format, device, metric} read from the form.
  function readEstimatePanel(panelText, sel = {}) {
    const text = String(panelText || '');
    const metric = sel.metric || (/\bcpc\b/i.test(text) ? 'CPC' : /\bcpa\b/i.test(text) ? 'CPA' : 'CPM');
    const base = { metric, format: formatName(sel.format), device: deviceName(sel.device) };
    // several countries listed in the panel (bulk input)
    const many = parsePasted(text);
    if (many.length >= 2) return many.map(r => ({ ...r, ...base, field: 'estimation panel' }));

    const lines = text.split(/\r?\n/).map(l => l.trim()).filter(Boolean)
      .filter(l => !/balance|budget|spent|deposit/i.test(l));
    const preferred = lines.filter(l => /recommend|suggest|optimal|bid|cpm|cpc|cpa|price|rate/i.test(l));
    let value = null, min, max;
    for (const l of [...preferred, ...lines.filter(l => /\$/.test(l))]) {
      const amounts = [...l.matchAll(/\$\s*(\d+(?:[.,]\d+)?)/g)].map(m => num(m[1])).filter(v => v > 0 && v < 1000);
      if (amounts.length >= 2 && /[-–—]|to/i.test(l)) { min = Math.min(...amounts); max = Math.max(...amounts); value = (min + max) / 2; break; }
      const v = findPriceInText(l);
      if (v) { value = v; break; }
    }
    const code = sel.country || (many[0] && many[0].code) || findCountryInText(text);
    if (!value || !code) return [];
    return [{ code, name: countryName(code), value, min, max, ...base, field: 'estimation panel' }];
  }

  // What the page asked for: country / ad unit / device / pricing type, from the request URL and body.
  // Used when the answer itself doesn't repeat them.
  function requestMeta(url, body) {
    const params = {};
    const add = (k, v) => { (params[k] ||= []).push(v); };
    try { new URL(url, 'https://x.invalid').searchParams.forEach((v, k) => add(k, v)); } catch (_) {}
    if (typeof body === 'string' && body) {
      let j = null;
      try { j = JSON.parse(body); } catch (_) {}
      if (j && typeof j === 'object') {
        // keys keep their path ("countries.code") so a nested {code:"GB"} under "countries" still reads as a country
        (function walk(o, depth, path) {
          if (!o || typeof o !== 'object' || depth > 6) return;
          for (const [k, v] of Object.entries(o)) {
            const key = path ? `${path}.${k}` : k;
            if (v && typeof v === 'object' && !Array.isArray(v)) walk(v, depth + 1, key);
            else if (Array.isArray(v)) v.forEach(x => (x && typeof x === 'object' ? walk(x, depth + 1, key) : add(key, x)));
            else add(key, v);
          }
        })(j, 0, '');
      } else {
        try { new URLSearchParams(body).forEach((v, k) => add(k, v)); } catch (_) {}
      }
    }
    const meta = {};
    const keysLike = (re) => Object.keys(params).filter(k => re.test(k.replace(/\[\]$/, '')));
    const countries = new Set();
    for (const k of keysLike(/country|countries|geo/i)) {
      for (const v of params[k]) for (const part of String(v).split(/[,;|]/)) {
        const c = countryCode(part.trim(), { allowLower: true });
        if (c) countries.add(c);
      }
    }
    if (countries.size === 1) meta.country = [...countries][0];
    for (const k of keysLike(/format|ad_?unit|adunit|ad_?type|product/i)) {
      const f = params[k].map(formatName).find(Boolean);
      if (f && FORMAT_WORD_RE.test(f.toLowerCase().replace(/[\s-]+/g, '_'))) { meta.format = f; break; }
    }
    for (const k of keysLike(/device/i)) {
      const d = params[k].map(deviceName).find(Boolean);
      if (d) { meta.device = d; break; }
    }
    for (const k of keysLike(/pricing|price_?type|pricing_?model|model/i)) {
      const m = params[k].map(v => String(v).toUpperCase()).find(v => ['CPM', 'CPC', 'CPA'].includes(v));
      if (m) { meta.metric = m; break; }
    }
    return meta;
  }

  function rateKey(r) { return [r.code, r.format || '', r.device || '', r.metric || 'CPM'].join('|'); }

  // Merge new rows into the saved store {key: row}. Newer rows replace older ones.
  function mergeRates(store, rows, source, at = Date.now()) {
    const next = { ...(store || {}) };
    let added = 0;
    for (const r of rows) {
      const k = rateKey(r);
      if (!next[k]) added++;
      next[k] = { ...r, source, at };
    }
    return { store: next, added };
  }

  // Rank countries from the saved store, optionally filtered by format/device/metric.
  function rankMarket(store, filter = {}) {
    const rows = Object.values(store || {}).filter(r =>
      (!filter.format || (r.format || '') === filter.format) &&
      (!filter.device || (r.device || '') === filter.device) &&
      (!filter.metric || (r.metric || 'CPM') === filter.metric));
    // One line per country: average over matching contexts, keep the newest timestamp.
    const by = new Map();
    for (const r of rows) {
      const x = by.get(r.code) || { code: r.code, name: r.name, values: [], mins: [], maxs: [], at: 0, contexts: new Set(), sources: new Set() };
      x.values.push(r.value);
      if (r.min !== undefined) x.mins.push(r.min);
      if (r.max !== undefined) x.maxs.push(r.max);
      x.at = Math.max(x.at, r.at || 0);
      x.contexts.add([r.format, r.device].filter(Boolean).join(' · ') || '–');
      x.sources.add(r.source || '');
      by.set(r.code, x);
    }
    const list = [...by.values()].map(x => ({
      code: x.code, name: x.name,
      value: x.values.reduce((s, v) => s + v, 0) / x.values.length,
      min: x.mins.length ? Math.min(...x.mins) : undefined,
      max: x.maxs.length ? Math.max(...x.maxs) : undefined,
      at: x.at, contexts: [...x.contexts], sources: [...x.sources].filter(Boolean),
    })).sort((a, b) => b.value - a.value);

    const n = list.length;
    list.forEach((r, i) => {
      const p = n > 1 ? i / (n - 1) : 0;
      r.tier = n < 4 ? (i === 0 ? 1 : 2) : p < 0.2 ? 1 : p < 0.5 ? 2 : p < 0.8 ? 3 : 4;
      r.rank = i + 1;
    });
    const avg = n ? list.reduce((s, r) => s + r.value, 0) / n : 0;
    return { list, avg };
  }

  function contextsOf(store) {
    const f = new Set(), d = new Set(), m = new Set();
    for (const r of Object.values(store || {})) { if (r.format) f.add(r.format); if (r.device) d.add(r.device); m.add(r.metric || 'CPM'); }
    return { formats: [...f].sort(), devices: [...d].sort(), metrics: [...m].sort() };
  }

  const api = {
    toCountry, num, normalizeApi, parseCsv, analyze, money, pct, fmtInt,
    countryCode, countryName, extractRates, parsePasted, mergeRates, rankMarket, contextsOf, rateKey, formatName, deviceName, requestMeta, findCountryInText, findPriceInText, readEstimatePanel,
  };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Advisor = api;
})(typeof self !== 'undefined' ? self : this);
