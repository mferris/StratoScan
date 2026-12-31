// Routes from VRS standing data (#118): POST /v1/routes. Callsigns in,
// routes out; only the relay fetches the files (raw GitHub, then jsDelivr),
// each kept in the cache; any signed radar or phone may ask, no membership needed.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import worker from '../src/index.js';
import {
  normalCallsign, normalNumber, findRoute, findAirport, resetRoutesMemory, routesTune,
  ROUTE_FILE_TTL_S, AIRPORT_FILE_TTL_S, ROUTES_DOWN_RETRY_S, MAX_ROUTE_FILES, MAX_CALLSIGNS,
} from '../src/routes.js';
import { LIMITS } from '../src/netcache.js';
import { resetLocalLimits, RATES } from '../src/ratelimit.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const BASE = 'https://relay.example';
const RAW = 'https://raw.githubusercontent.com/vradarserver/standing-data/main/';
const JSD = 'https://cdn.jsdelivr.net/gh/vradarserver/standing-data@main/';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
let clock = 1_900_000_000;
Date.now = () => clock * 1000;
routesTune.fetchMs = 1000;

beforeEach(() => { resetRoutesMemory(); resetLocalLimits(); });

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  return { id: b64url(raw), key: kp.privateKey };
}

async function signed(who, body, { path = '/v1/routes', as = 'X-FR-Phone', ip = null } = {}) {
  const msg = signedMessage(clock, 'POST', path, await sha256Hex(new TextEncoder().encode(body)));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    method: 'POST', body,
    headers: { [as]: who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig), 'Content-Type': 'application/json',
               ...(ip ? { 'CF-Connecting-IP': ip } : {}) },
  });
}

function fakeCache() {
  const store = new Map();
  const ttlOf = h => Number((/s-maxage=(\d+)/.exec(h.get('Cache-Control') || '') || [])[1] || 0);
  return {
    store,
    async match(key) {
      const e = store.get(String(key));
      if (!e) return undefined;
      if (Date.now() >= e.at + e.ttl * 1000) { store.delete(String(key)); return undefined; }
      return new Response(e.body.slice(0), { headers: e.headers });
    },
    async put(key, res) {
      store.set(String(key), { body: await res.arrayBuffer(), headers: new Headers(res.headers), ttl: ttlOf(res.headers), at: Date.now() });
    },
    async delete(key) { return store.delete(String(key)); },
  };
}

const BOM = '﻿';
const FILES = {
  'routes/schema-01/A/AAL-all.csv': BOM + 'Callsign,Code,Number,AirlineCode,AirportCodes\r\n'
    + 'AAL1,AAL,1,AAL,KJFK-KLAX\r\nAAL123,AAL,123,AAL,KRDU-KDFW\r\nAAL12,AAL,12,AAL,KJFK-KRDU-KLAX\r\n'
    + 'AAL7,AAL,007,AAL,KDFW-KJFK\r\nAAL9,AAL,9,AAL,\r\n',
  'routes/schema-01/D/DAL-all.csv': BOM + 'Callsign,Code,Number,AirlineCode,AirportCodes\n'
    + 'DAL1488,DAL,1488,DAL,KATL-ZZZZ\n',
  'airports/schema-01/K/KJ.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n'
    + 'JFK,John F Kennedy International Airport,KJFK,JFK,New York,US,40.639801,-73.7789,13\n',
  'airports/schema-01/K/KL.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n'
    + 'LAX,Los Angeles International Airport,KLAX,LAX,Los Angeles,US,33.942501,-118.407997,125\n',
  'airports/schema-01/K/KR.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n'
    + 'RDU,"Raleigh-Durham International Airport, North Carolina",KRDU,RDU,Raleigh,US,35.8776,-78.7875,435\n',
  'airports/schema-01/K/KD.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n'
    + 'DFW,Dallas Fort Worth International Airport,KDFW,DFW,Dallas-Fort Worth,US,32.896801,-97.038002,607\n',
  'airports/schema-01/K/KA.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n'
    + 'ATL,Hartsfield Jackson Atlanta International Airport,KATL,ATL,Atlanta,US,33.6367,-84.428101,1026\n',
  'airports/schema-01/Z/ZZ.csv': BOM + 'Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet\n',
};

// The two mirrors: `raw` and `jsd` decide what each answers for a path
// (default: the file, or 404); every call is recorded.
function fakeFetch({ raw, jsd } = {}) {
  const calls = [];
  const serve = (path, how) => {
    if (how === 'down') throw new TypeError('network down');
    if (typeof how === 'number') return new Response('nope', { status: how });
    return path in FILES ? new Response(FILES[path], { status: 200 }) : new Response('404: Not Found', { status: 404 });
  };
  const f = async (url, init = {}) => {
    calls.push({ url: String(url), init });
    if (url.startsWith(RAW)) { const p = url.slice(RAW.length); return serve(p, raw && raw(p)); }
    if (url.startsWith(JSD)) { const p = url.slice(JSD.length); return serve(p, jsd && jsd(p)); }
    throw new Error(`unexpected fetch ${url}`);
  };
  f.calls = calls;
  return f;
}

const envOf = mirrors => {
  const fetch = fakeFetch(mirrors), cache = fakeCache();
  return { DB: makeD1(SCHEMA), NET_FETCH: fetch, NET_CACHE: cache, fetch, cache };
};
const ask = async (e, who, callsigns, as = 'X-FR-Phone') =>
  worker.fetch(await signed(who, JSON.stringify({ callsigns }), { as }), e);

test('callsigns are normalized as VRS does', () => {
  const table = {
    AAL0123: 'AAL123', AAL123: 'AAL123', 'aal1 ': 'AAL1', BAW0001: 'BAW1', BAW000: 'BAW0',
    BAW00A: 'BAW0A', BAW1A: 'BAW1A', BAW12AB: 'BAW12AB', BAW123A: 'BAW123A', BAW1234: 'BAW1234',
    BAW1AB: 'BAW1AB', BAW01AB: 'BAW1AB',
  };
  for (const [raw, want] of Object.entries(table)) {
    const n = normalCallsign(raw);
    assert.ok(n, `${raw} is an airline callsign`);
    assert.equal(n.code + n.number, want, raw);
  }
  for (const bad of ['N123AB', 'N12', 'G-ABCD', 'BAWA12', 'BAW', 'BAW12345', 'BAW123AB', 'BAW1ABC', 'BA123', 'B4W123', '', 7, null]) {
    assert.equal(normalCallsign(bad), null, String(bad));
  }
  assert.equal(normalNumber('0007'), '7');
  assert.equal(normalNumber('A1'), null, 'a number starts with a digit');
});

test('rows are found by code and normalized number, multi-stop and zero-padded included', () => {
  const t = FILES['routes/schema-01/A/AAL-all.csv'];
  assert.deepEqual(findRoute(t, 'AAL', '1'), ['KJFK', 'KLAX']);
  assert.deepEqual(findRoute(t, 'AAL', '12'), ['KJFK', 'KRDU', 'KLAX']);
  assert.deepEqual(findRoute(t, 'AAL', '7'), ['KDFW', 'KJFK'], 'a number written 007 in the file');
  assert.deepEqual(findRoute(t, 'AAL', '9'), [], 'a row with no airports');
  assert.equal(findRoute(t, 'AAL', '2'), null);
  const kr = FILES['airports/schema-01/K/KR.csv'];
  assert.deepEqual(findAirport(kr, 'KRDU'), {
    icao: 'KRDU', iata: 'RDU', name: 'Raleigh-Durham International Airport, North Carolina',
    city: 'Raleigh', country: 'US', lat: 35.8776, lon: -78.7875,
  });
  assert.deepEqual(findAirport(kr, 'KRXX'), { icao: 'KRXX' });
});

test('a phone (paired or not) gets routes: AAL0123 finds AAL123, airports filled in, registrations null without a fetch', async () => {
  const e = envOf();
  const phone = await newKey();
  const r = await ask(e, phone, ['AAL0123', 'AAL12', 'N123AB', 'aal1', 'AAL0123', 'DAL1488', 'AAL2', 'AAL9']);
  assert.equal(r.status, 200);
  assert.equal(r.headers.get('Cache-Control'), 'no-store');
  const d = await r.json();
  assert.equal(d.source, 'vrs');
  assert.deepEqual(d.routes.AAL0123, { callsign: 'AAL123', stops: [
    { icao: 'KRDU', iata: 'RDU', name: 'Raleigh-Durham International Airport, North Carolina', city: 'Raleigh', country: 'US', lat: 35.8776, lon: -78.7875 },
    { icao: 'KDFW', iata: 'DFW', name: 'Dallas Fort Worth International Airport', city: 'Dallas-Fort Worth', country: 'US', lat: 32.8968, lon: -97.038 },
  ] });
  assert.deepEqual(d.routes.AAL12.stops.map(s => s.icao), ['KJFK', 'KRDU', 'KLAX'], 'more than two stops');
  assert.equal(d.routes.AAL1.callsign, 'AAL1', 'keyed by the callsign as asked, cleaned');
  assert.equal(d.routes.N123AB, null);
  assert.equal(d.routes.AAL2, null, 'not in the file');
  assert.equal(d.routes.AAL9, null, 'a row without airports');
  assert.deepEqual(d.routes.DAL1488.stops[1], { icao: 'ZZZZ' }, 'an airport VRS does not list keeps its code');
  assert.equal(Object.keys(d.routes).length, 7, 'duplicates answered once');
  const urls = e.fetch.calls.map(c => c.url);
  assert.ok(urls.every(u => u.startsWith(RAW)), 'raw GitHub first, no fallback needed');
  assert.equal(new Set(urls).size, urls.length, 'each file fetched once');
  assert.ok(!urls.some(u => /N123AB|\/N\//.test(u)), 'a registration is never looked up');
  assert.match(e.fetch.calls[0].init.headers['User-Agent'], /^StratoScan-relay\/1 \(\+https:\/\/github\.com\/mferris\/StratoScan/);
  assert.ok(!JSON.stringify(e.fetch.calls).match(/lat|lon/), 'nothing but a path goes upstream');
});

test('an airline VRS has no file for is null, and the 404 is cached', async () => {
  const e = envOf();
  const phone = await newKey();
  let d = await (await ask(e, phone, ['XYZ123'])).json();
  assert.deepEqual(d.routes, { XYZ123: null });
  assert.deepEqual(e.fetch.calls.map(c => c.url), [RAW + 'routes/schema-01/X/XYZ-all.csv', RAW + 'routes/schema-01/X/XYZ-1.csv'],
    'neither the airline\'s file nor one for the first digit; raw said 404: jsDelivr is not asked');
  const key = [...e.cache.store.keys()].find(k => k.endsWith('vrs/routes/schema-01/X/XYZ-all.csv'));
  assert.ok(key, 'the 404 is in the cache');
  assert.equal(e.cache.store.get(key).ttl, ROUTE_FILE_TTL_S);
  resetRoutesMemory();
  d = await (await ask(e, phone, ['XYZ124'])).json();
  assert.deepEqual(d.routes, { XYZ124: null });
  assert.equal(e.fetch.calls.length, 2, 'answered from the cache');
});

test('an airline split into a file for each first digit is found in the right one', async () => {
  const head = BOM + 'Callsign,Code,Number,AirlineCode,AirportCodes\n';
  const added = { 'routes/schema-01/S/SPL-1.csv': head + 'SPL12,SPL,12,SPL,KJFK-KLAX\n',
                  'routes/schema-01/S/SPL-0.csv': head + 'SPL0AB,SPL,0AB,SPL,KRDU-KATL\n' };
  Object.assign(FILES, added);
  try {
    const e = envOf({ jsd: () => 500 });
    const phone = await newKey();
    let d = await (await ask(e, phone, ['SPL0012', 'SPL00AB', 'SPL19', 'SPL2', 'AAL1'])).json();
    assert.deepEqual(d.routes.SPL0012.stops.map(s => s.icao), ['KJFK', 'KLAX'], 'by the first digit once the zeros are gone');
    assert.equal(d.routes.SPL0012.callsign, 'SPL12');
    assert.deepEqual(d.routes.SPL00AB.stops.map(s => s.icao), ['KRDU', 'KATL']);
    assert.equal(d.routes.SPL19, null, 'not in its file');
    assert.equal(d.routes.SPL2, null, 'no file for that digit');
    assert.equal(d.routes.AAL1.stops.length, 2, 'an airline with one file is as before');
    assert.equal(e.fetch.calls.filter(c => c.url.includes('AAL-')).length, 1);
    // The split file can't be had: not known this time, never "no route".
    resetRoutesMemory();
    const f = envOf({ raw: p => (p.endsWith('SPL-1.csv') ? 500 : undefined), jsd: () => 500 });
    d = await (await ask(f, phone, ['SPL12', 'AAL1'])).json();
    assert.deepEqual(Object.keys(d.routes), ['AAL1']);
  } finally { for (const p of Object.keys(added)) delete FILES[p]; }
});

test('a cache hit makes no fetch, from Cloudflare\'s cache or from memory; files kept 24 h and 7 days', async () => {
  const e = envOf();
  const phone = await newKey();
  await ask(e, phone, ['AAL1']);
  const n = e.fetch.calls.length;
  assert.equal(n, 3, 'the route file and two airport files');
  const ttls = Object.fromEntries([...e.cache.store].map(([k, v]) => [k.split('/vrs/')[1], v.ttl]));
  assert.equal(ttls['routes/schema-01/A/AAL-all.csv'], ROUTE_FILE_TTL_S);
  assert.equal(ttls['airports/schema-01/K/KJ.csv'], AIRPORT_FILE_TTL_S);
  clock += 1;
  assert.equal((await ask(e, phone, ['AAL1'])).status, 200);
  assert.equal(e.fetch.calls.length, n, 'from memory');
  resetRoutesMemory();
  let reads = 0;
  const match = e.cache.match.bind(e.cache);
  e.cache.match = async k => { reads++; return match(k); };
  const d = await (await ask(e, phone, ['AAL1'])).json();
  assert.equal(d.routes.AAL1.stops[0].name, 'John F Kennedy International Airport');
  assert.equal(e.fetch.calls.length, n, 'from the cache');
  assert.equal(reads, 3);
  clock += ROUTE_FILE_TTL_S + 1;
  resetRoutesMemory();
  await ask(e, phone, ['AAL1']);
  assert.equal(e.fetch.calls.length, n + 1, 'after a day the route file is fetched again, the airports are not');
});

test('jsDelivr is asked when GitHub fails (not when it says 404)', async () => {
  const e = envOf({ raw: p => (p.startsWith('routes/') ? 'down' : 502) });
  const phone = await newKey();
  const d = await (await ask(e, phone, ['AAL1'])).json();
  assert.equal(d.routes.AAL1.stops[1].iata, 'LAX');
  const urls = e.fetch.calls.map(c => c.url);
  assert.equal(urls.filter(u => u.startsWith(JSD)).length, 3);
  assert.equal(urls.filter(u => u.startsWith(RAW)).length, 3);
});

test('a file that cannot be fetched leaves its callsigns out; when everything failed, 503 with a Retry-After', async () => {
  const e = envOf({ raw: p => (p.includes('/D/') ? 500 : undefined), jsd: p => (p.includes('/D/') ? 'down' : undefined) });
  const phone = await newKey();
  const r = await ask(e, phone, ['AAL1', 'DAL1488', 'N1']);
  assert.equal(r.status, 200);
  const d = await r.json();
  assert.ok(d.routes.AAL1);
  assert.equal(d.routes.N1, null);
  assert.ok(!('DAL1488' in d.routes), 'left out: ask again later');
  assert.ok(![...e.cache.store.keys()].some(k => k.includes('DAL')), 'a failure is not cached');

  resetRoutesMemory();
  const down = envOf({ raw: () => 'down', jsd: () => 503 });
  const r2 = await ask(down, phone, ['AAL1', 'DAL1488']);
  assert.equal(r2.status, 503);
  assert.equal(r2.headers.get('Retry-After'), String(ROUTES_DOWN_RETRY_S));

  resetRoutesMemory();
  const airportsDown = envOf({ raw: p => (p.startsWith('airports/') ? 'down' : undefined), jsd: p => (p.startsWith('airports/') ? 'down' : undefined) });
  const r3 = await ask(airportsDown, phone, ['AAL1']);
  assert.equal(r3.status, 503, 'a route without its airports is not answered either');
});

test('more airlines than one request may fetch: the rest are left out, within 45 subrequests, and answered on the next asks', async () => {
  const e = envOf();
  let sub = 0;
  const { match, put } = e.cache;
  e.cache.match = async k => { sub++; return match.call(e.cache, k); };
  e.cache.put = async (k, r) => { sub++; return put.call(e.cache, k, r); };
  const phone = await newKey();
  const codes = [];
  for (let i = 0; i < MAX_ROUTE_FILES + 5; i++) codes.push(`Q${String.fromCharCode(65 + Math.floor(i / 26))}${String.fromCharCode(65 + (i % 26))}1`);
  const counts = [];
  for (let round = 0; round < 12 && counts.at(-1) !== codes.length; round++) {
    const before = sub + e.fetch.calls.length;
    const d = await (await ask(e, phone, codes)).json();
    assert.ok(sub + e.fetch.calls.length - before <= 45, `round ${round}: within the subrequest budget`);
    assert.ok(Object.values(d.routes).every(v => v === null), 'none of these airlines is known');
    counts.push(Object.keys(d.routes).length);
    clock += 5;
  }
  assert.ok(counts[0] <= MAX_ROUTE_FILES, `first ask: ${counts[0]} answered`);
  assert.equal(counts.at(-1), codes.length, `and soon all of them: ${counts}`);
});

test('a cold cache and many airlines with routes: some left out, never a 503, all answered on the next asks', async () => {
  const e = envOf();
  let sub = 0;
  const { match, put } = e.cache;
  e.cache.match = async k => { sub++; return match.call(e.cache, k); };
  e.cache.put = async (k, r) => { sub++; return put.call(e.cache, k, r); };
  const phone = await newKey();
  const codes = [];
  const added = [];
  for (let i = 0; i < MAX_ROUTE_FILES + 4; i++) {
    const code = `R${String.fromCharCode(65 + Math.floor(i / 26))}${String.fromCharCode(65 + (i % 26))}`;
    const path = `routes/schema-01/R/${code}-all.csv`;
    FILES[path] = BOM + 'Callsign,Code,Number,AirlineCode,AirportCodes\n' + `${code}1,${code},1,${code},KJFK-KLAX\n`;
    added.push(path);
    codes.push(`${code}1`);
  }
  try {
    let answered = 0;
    for (let round = 0; round < 6 && answered < codes.length; round++) {
      const before = sub + e.fetch.calls.length;
      const r = await ask(e, phone, codes);
      assert.equal(r.status, 200, `round ${round}: running out of budget is not a failure`);
      assert.ok(sub + e.fetch.calls.length - before <= 45, `round ${round}: within the subrequest budget`);
      const d = await r.json();
      const got = Object.keys(d.routes).length;
      assert.ok(got > answered, `round ${round}: progress (${got})`);
      answered = got;
      assert.ok(Object.values(d.routes).every(v => v && v.stops[1].iata === 'LAX'));
      clock += 5;
    }
    assert.equal(answered, codes.length, 'all answered within a few asks');
  } finally { for (const p of added) delete FILES[p]; }
});

test('a failed file is not asked for again for a while, by anyone; a request out of time starts nothing', async () => {
  const e = envOf({ raw: p => (p.includes('/D/') ? 500 : undefined), jsd: p => (p.includes('/D/') ? 429 : undefined) });
  const phone = await newKey();
  assert.equal((await ask(e, phone, ['DAL1488'])).status, 503);
  const n = e.fetch.calls.length;
  assert.equal(n, 2, 'both mirrors tried once');
  clock += 5;
  const r = await ask(e, phone, ['DAL1488', 'AAL1']);
  assert.equal(r.status, 200);
  const d = await r.json();
  assert.ok(!('DAL1488' in d.routes) && d.routes.AAL1);
  assert.ok(!e.fetch.calls.slice(n).some(c => c.url.includes('/D/')), 'the failed file is held, not refetched');
  clock += 121;
  await ask(e, phone, ['DAL1488']);
  assert.ok(e.fetch.calls.slice(n).some(c => c.url.includes('/D/')), 'after the hold it is tried again');

  resetRoutesMemory();
  const late = envOf();
  const saved = routesTune.requestMs;
  routesTune.requestMs = 0;
  try {
    const r2 = await ask(late, phone, ['AAL1', 'N1']);
    assert.equal(r2.status, 200, 'out of time is not a failure');
    assert.deepEqual((await r2.json()).routes, { N1: null });
    assert.equal(late.fetch.calls.length, 0);
  } finally { routesTune.requestMs = saved; }
});

test('who may ask: signed only; any radar, new or not; a phone always; at most 100 callsigns; rate-limited', async () => {
  const e = envOf();
  const unsigned = await worker.fetch(new Request(BASE + '/v1/routes', { method: 'POST', body: '{"callsigns":["AAL1"]}' }), e);
  assert.equal(unsigned.status, 401);
  const unit = await newKey();
  assert.equal((await ask(e, unit, ['AAL1'], 'X-FR-Unit')).status, 200, 'a radar that has never reported');
  clock += 1;
  e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts, reports) VALUES (?, ?, ?, ?, ?)')
    .run(unit.id, clock - 3 * 86400, clock, clock - 1, 12);
  assert.equal((await ask(e, unit, ['AAL1'], 'X-FR-Unit')).status, 200, 'a member radar');
  const busyRadar = await newKey();
  let lastRadar;
  for (let i = 0; i <= LIMITS.routes; i++) lastRadar = await ask(e, busyRadar, ['AAL1'], 'X-FR-Unit');
  assert.equal(lastRadar.status, 429, 'a new radar is held to the per-asker limit too');
  const phone = await newKey();
  const forged = await signed(phone, JSON.stringify({ callsigns: ['AAL1'] }));
  const tampered = new Request(forged.url, { method: 'POST', headers: forged.headers, body: JSON.stringify({ callsigns: ['AAL2'] }) });
  assert.equal((await worker.fetch(tampered, e)).status, 401, 'the signature covers the body');
  assert.equal((await ask(e, phone, Array(MAX_CALLSIGNS + 1).fill('AAL1'))).status, 400, 'more than 100');
  assert.equal((await ask(e, phone, Array(MAX_CALLSIGNS).fill('AAL1'))).status, 200, '100 is fine');
  assert.equal((await ask(e, phone, [42])).status, 400);
  assert.equal((await worker.fetch(await signed(phone, '{"planes":[]}'), e)).status, 400);
  const busy = await newKey();
  let last;
  for (let i = 0; i <= LIMITS.routes; i++) last = await ask(e, busy, ['AAL1']);
  assert.equal(last.status, 429);
  assert.equal(last.headers.get('Retry-After'), '60');
  assert.match((await last.json()).error, new RegExp(`at most ${LIMITS.routes} a minute`));
  assert.equal((await worker.fetch(new Request(BASE + '/v1/routes'), e)).status, 404, 'POST only');
});

test('a new key for every ask does not get round the limit: one address is held to the strict per-address limit', async () => {
  const e = envOf();
  let ok = 0, first429 = 0;
  for (let i = 0; i < RATES.strict.limit + 5; i++) {
    const r = await worker.fetch(await signed(await newKey(), JSON.stringify({ callsigns: ['AAL1'] }), { ip: '198.51.100.60' }), e);
    if (r.status === 200) ok++;
    else if (!first429) { first429 = i + 1; assert.equal(r.status, 429); }
  }
  assert.equal(ok, RATES.strict.limit);
  assert.equal(first429, RATES.strict.limit + 1);
  const other = await worker.fetch(await signed(await newKey(), JSON.stringify({ callsigns: ['AAL1'] }), { ip: '192.168.1.23' }), e);
  assert.equal(other.status, 200, 'another address is not held to it');
});
