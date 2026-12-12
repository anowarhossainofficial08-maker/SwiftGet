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
  function num(v) {
    if (typeof v === 'number') return Number.isFinite(v) ? v : 0;
    if (v == null) return 0;
    let s = String(v).trim().replace(/[$€\s%]/g, '');
    // "1.234,56" (EU) -> "1234.56"; "1,234.56" -> "1234.56"; "1234,56" -> "1234.56"
    if (/^-?\d{1,3}(\.\d{3})+(,\d+)?$/.test(s)) s = s.replace(/\./g, '').replace(',', '.');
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
  function aggregate(items) {
    const map = new Map();
    for (const it of items) {
      const c = toCountry(pick(it, COUNTRY_KEYS));
      const row = map.get(c.code) || { code: c.code, name: c.name, impressions: 0, revenue: 0, clicks: 0 };
      row.impressions += num(pick(it, IMPR_KEYS));
      row.revenue += num(pick(it, REV_KEYS));
      row.clicks += num(pick(it, CLICK_KEYS));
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
    return aggregate(items);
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

  const api = { toCountry, num, normalizeApi, parseCsv, analyze, money, pct, fmtInt };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.Advisor = api;
})(typeof self !== 'undefined' ? self : this);
