// Run: node cpm-advisor-extension/tests/test_advisor.js
const assert = require('assert');
const A = require('../advisor.js');

// API shapes
let rows = A.normalizeApi({ items: [
  { country: 'US', impression: 20000, clicks: 10, revenue: 60 },
  { country: 'United Kingdom', impression: '10,000', revenue: '25.5' },
  { country: 'BD', impression: 50000, revenue: 10 },
  { country: 'NO', impression: 200, revenue: 5 },   // tiny sample, huge raw CPM
  { country: 'US', impression: 5000, revenue: 15 }, // merged with first US row
]});
const by = Object.fromEntries(rows.map(r => [r.code, r]));
assert.strictEqual(by.US.impressions, 25000);
assert.strictEqual(by.US.revenue, 75);
assert.strictEqual(by.GB.impressions, 10000);
assert.ok(A.normalizeApi({ items: { DE: { impression: 1, revenue: 1 } } })[0].code === 'DE');
assert.throws(() => A.normalizeApi({ items: [{ date: '2026-01-01', impression: 1 }] }), /country/);
assert.throws(() => A.normalizeApi({ message: 'x' }), /statistics/);

// numbers
assert.strictEqual(A.num('$1,234.50'), 1234.5);
assert.strictEqual(A.num('1.234,50'), 1234.5);
assert.strictEqual(A.num('12,5'), 12.5);

// analysis
let r = A.analyze(rows, [], { minImpr: 1000, margin: 30, costs: {} });
const a = Object.fromEntries(r.rows.map(x => [x.code, x]));
assert.strictEqual(a.NO.verdict, 'test', 'small sample must not be a top pick');
assert.ok(a.NO.adjCpm < a.NO.cpm);
assert.strictEqual(a.US.verdict, 'top');
assert.strictEqual(a.BD.verdict, 'avoid');
assert.ok(Math.abs(a.US.maxBid - a.US.adjCpm * 0.7) < 1e-9);
assert.deepStrictEqual(r.good.map(x => x.code)[0], 'US');
assert.ok(r.bad.some(x => x.code === 'BD'));

// costs -> scale / lower / pause
r = A.analyze(rows, [], { minImpr: 1000, margin: 30, costs: { US: 1.5, GB: 2.4, BD: 0.5 } });
const c = Object.fromEntries(r.rows.map(x => [x.code, x]));
assert.strictEqual(c.US.verdict, 'scale');  // cpm 3.0 vs cost 1.5 -> ROI 100%
assert.strictEqual(c.GB.verdict, 'lower');  // cpm 2.55 vs 2.4 -> ROI 6%
assert.strictEqual(c.BD.verdict, 'pause');  // cpm 0.2 vs 0.5 -> loss
assert.strictEqual(r.bad[0].code, 'BD');

// trend
r = A.analyze(rows, [{ code: 'US', impressions: 20000, revenue: 100 }], { minImpr: 1000, margin: 30 });
const us = r.rows.find(x => x.code === 'US');
assert.ok(Math.abs(us.trend - (3 - 5) / 5) < 1e-9);
assert.match(us.note, /কমেছে/);

// CSV (semicolon, quotes, total row)
rows = A.parseCsv('﻿Country;Impressions;Clicks;CTR;CPM;Revenue\n"United States";"1.000";1;0,1%;3,00;"3,00"\nGermany;2000;0;0;1;2\nTotal;3000;1;;;5\n');
assert.strictEqual(rows.length, 2);
assert.strictEqual(rows.find(x => x.code === 'US').impressions, 1000);
assert.strictEqual(rows.find(x => x.code === 'DE').revenue, 2);
assert.throws(() => A.parseCsv('a,b\n1,2'), /Country/);

// ---------- market rates ----------
let m = A.extractRates({ data: {
  popunder: [
    { country: 'US', recommended_cpm: '1.250', min_cpm: 0.9, max_cpm: 2, impressions: 12345 },
    { country: { code: 'in', name: 'India' }, bid: { amount: 0.05, currency: 'USD' } },
  ],
  social_bar: { US: 1.1, GB: 0.7, DE: { cpm: 0.6 } },
}, list: [{ geo: 'United Kingdom', device: 'Mobile', estimate: { recommended_bid: 0.8 } }] });
const mk = Object.fromEntries(m.map(r => [A.rateKey(r), r]));
assert.strictEqual(mk['US|Popunder||CPM'].value, 1.25);
assert.strictEqual(mk['US|Popunder||CPM'].min, 0.9);
assert.strictEqual(mk['US|Popunder||CPM'].max, 2);
assert.strictEqual(mk['IN|Popunder||CPM'].value, 0.05);
assert.strictEqual(mk['US|Social Bar||CPM'].value, 1.1);
assert.strictEqual(mk['DE|Social Bar||CPM'].value, 0.6);
assert.strictEqual(mk['GB||Mobile|CPM'].value, 0.8);
assert.strictEqual(m.length, 6);
// no false positives from account data / ids / lower-case words
assert.deepStrictEqual(A.extractRates({ user: { id: 5, name: 'Bob', country: 'US', balance: 12.5 } }), []);
assert.deepStrictEqual(A.extractRates([{ id: 'in', price: 3 }, { name: 'no', rate: 2 }]), []);
assert.strictEqual(A.extractRates([{ country: 'US', cpc: 0.02 }])[0].metric, 'CPC');

let pz = A.parsePasted('Country\tRecommended CPM\nUnited States\t$1.25\nGermany 0.65\nIN 0.040 USD\nCanada\nRecommended: $0.98\nin 2025 total 12.5%');
assert.deepStrictEqual(pz.map(r => [r.code, r.value]), [['US', 1.25], ['DE', 0.65], ['IN', 0.04], ['CA', 0.98]]);

let st = A.mergeRates({}, m, 'test', 1000).store;
st = A.mergeRates(st, [{ code: 'US', name: 'United States', value: 1.5, metric: 'CPM', format: 'Popunder' }], 'paste', 2000).store;
assert.strictEqual(st['US|Popunder||CPM'].value, 1.5);
const rk = A.rankMarket(st, { format: 'Popunder', metric: 'CPM' });
assert.deepStrictEqual(rk.list.map(r => r.code), ['US', 'IN']);
assert.strictEqual(rk.list[0].tier, 1);
assert.deepStrictEqual(A.contextsOf(st).formats, ['Popunder', 'Social Bar']);

// regressions found in review
assert.deepStrictEqual(A.parsePasted('Germany 1,234 0.65').map(r => r.value), [0.65]);      // count is not a price
assert.deepStrictEqual(A.parsePasted('France 0,65').map(r => r.value), [0.65]);
assert.deepStrictEqual(A.parsePasted('Canada\nfoo\nbar\nbaz\nprice 0.99'), []);           // country too far from price
assert.deepStrictEqual(A.parsePasted('New Jersey office 3.50'), []);
assert.deepStrictEqual(A.parsePasted('Japan 12.5% 0.80').map(r => r.value), [0.8]);
assert.strictEqual(A.extractRates([{ country: 'US', min_cpm: 0.5, max_cpm: 2 }])[0].value, 1.25); // range only
assert.strictEqual(A.extractRates([{ type: 'country', country: 'US', cpm: 1.2 }])[0].format, undefined);
assert.strictEqual(A.extractRates([{ type: 'Social Bar', country: 'US', cpm: 1.2 }])[0].format, 'Social Bar');
assert.deepStrictEqual(A.extractRates({ pop_under: { US: 1, GB: 2 } }).map(r => r.format), ['Popunder', 'Popunder']);

// Adsterra "Create campaign": estimate for the one country chosen in the form
let meta = A.requestMeta('/api/v3/campaign/estimation', JSON.stringify({
  name: 'Germany test', device_format: 'Mobile + Tablet', ad_unit: 'Social Bar', pricing_type: 'cpc', countries: [{ code: 'GB' }] }));
assert.deepStrictEqual(meta, { country: 'GB', format: 'Social Bar', device: 'Mobile', metric: 'CPC' });
let est = A.extractRates({ data: { traffic: 120000, recommended_bid: 0.05, min_bid: 0.04, max_bid: 0.07 } }, meta);
assert.deepStrictEqual(est.map(r => [r.code, r.value, r.min, r.max, r.metric, r.format]), [['GB', 0.05, 0.04, 0.07, 'CPC', 'Social Bar']]);
assert.deepStrictEqual(A.requestMeta('/x?country[]=US&country[]=GB&ad_unit=6', ''), {});   // 2 countries / numeric id: no guess
assert.deepStrictEqual(A.extractRates({ ok: true, balance: 5 }, {}), []);
assert.deepStrictEqual(A.readEstimatePanel('Smart traffic estimation\nRecommended price\n$0.450\nEstimated impressions 1,234,000',
  { country: 'US', format: 'popunder', device: 'Desktop', metric: 'CPM' }).map(r => [r.code, r.value, r.format, r.device]), [['US', 0.45, 'Popunder', 'Desktop']]);
assert.deepStrictEqual(A.readEstimatePanel('Recommended bid: $0.010 - $0.030', { country: 'IN', metric: 'CPC' })
  .map(r => [r.value, r.min, r.max, r.metric]), [[0.02, 0.01, 0.03, 'CPC']]);
assert.deepStrictEqual(A.readEstimatePanel('Smart traffic estimation\nAdd ad unit, pricing type and country for estimation', { country: 'US' }), []);
assert.deepStrictEqual(A.readEstimatePanel('Balance: $5.00', { country: 'US' }), []);

console.log('all advisor tests passed');
