// The network's aircraft from FlyItalyADSB (2026-12-11): only the relay asks,
// with one key, once per disc however many look; rounded places only; the
// month's quota paced; the key and FIA's own words never in an answer.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import worker from '../src/index.js';
import {
  gridCenter, discFor, placeOf, maxAgeOf, paceFloor, aheadOf, monthElapsed, forgetAircraft, aircraftTune, slim,
  SOURCE, BODY_MAX_BYTES, DISC_NM, DISC_KM, GRID_NM, GRID_SPACING_NM, KEEP_S, HOLD_S, HOLD_KEY_S, QUOTA_STOP, PROBE_S, AHEAD_MAX,
} from '../src/aircraft.js';
import { LIMITS, nmBetween } from '../src/netcache.js';
import { FETCH_BUDGET, MEMBER_BUDGET } from '../src/budget.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const BASE = 'https://relay.example';
const KEY = 'fia-test-key-notsecret';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
// The 11th of a 31-day month: about a third of it gone.
const T0 = Date.UTC(2026, 11, 11, 12) / 1000;
let clock = T0;
Date.now = () => clock * 1000;
beforeEach(() => { forgetAircraft(); clock = Math.max(clock, T0) + 1000; });

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  return { id: b64url(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))), key: kp.privateKey };
}

async function signed(who, path, { as = 'X-FR-Unit', ip, signPath = path.split('?')[0] } = {}) {
  const msg = signedMessage(clock, 'GET', signPath, await sha256Hex(new Uint8Array(0)));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    headers: { [as]: who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig), ...(ip ? { 'CF-Connecting-IP': ip } : {}) },
  });
}

function fakeCache() {
  const store = new Map();
  return {
    store,
    async match(key) {
      const e = store.get(String(key));
      if (!e) return undefined;
      if (Date.now() >= e.at + e.ttl * 1000) { store.delete(String(key)); return undefined; }
      return new Response(e.body.slice(0), { headers: e.headers });
    },
    async put(key, res) {
      const ttl = Number(/s-maxage=(\d+)/.exec(res.headers.get('Cache-Control'))[1]);
      const at = Date.now();
      store.set(String(key), { body: await res.arrayBuffer(), headers: new Headers(res.headers), ttl, at });
    },
    async delete(key) { return store.delete(String(key)); },
  };
}

const RDU = { lat: 35.8776, lon: -78.7875 };
const PLANE = { hex: 'a1b2c3', flight: 'UAL1    ', lat: 36.1, lon: -79.1, alt_baro: 35000, gs: 450, track: 90, seen: 0.4, seen_pos: 1.2 };
const FAR = { hex: 'a9b9c9', lat: 37.5, lon: -79, alt_baro: 30000, seen: 0.1, seen_pos: 0.3 };       // ~90 nm off
const usageHeaders = (used = 100_000, quota = 300_000, perMin = 30) =>
  ({ 'x-fia-used-month': String(used), 'x-fia-quota-month': String(quota), 'x-fia-limit-per-min': String(perMin) });
const good = (ac = [PLANE, FAR], headers = usageHeaders()) => () =>
  new Response(JSON.stringify({ now: Date.now(), count: ac.length, total: ac.length, ac }), { status: 200, headers });

// env with a fake FIA; `e.answer` may be changed as a test goes.
function envOf(answer = good(), extra = {}) {
  const calls = [];
  const e = { DB: makeD1(SCHEMA), NET_CACHE: fakeCache(), FIA_API_KEY: KEY, calls, answer, ...extra };
  e.NET_FETCH = async (url, init) => { calls.push({ url: String(url), init }); return e.answer(url, init, calls.length); };
  return e;
}
const VIEW = '/v1/net/aircraft?near=36,-79,60';
const ask = async (e, who, path = VIEW, opts = {}) => worker.fetch(await signed(who, path, opts), e);
async function member(e) {
  const u = await newKey();
  e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts, reports) VALUES (?, ?, ?, 0, 12)')
    .run(u.id, clock - 5 * 86400, clock);
  return u;
}
const rows = e => e.DB.raw.prepare('SELECT tag, day, n FROM write_budget').all();
async function withBudget(caps, fn, of = FETCH_BUDGET) {
  const was = { ...of };
  Object.assign(of, caps);
  try { await fn(); } finally { Object.assign(of, was); }
}
// What FIA would say had been used, `ahead` of the month (aheadOf) just now.
const usedAt = (ahead, quota = 1e6) => {
  const e = monthElapsed(clock * 1000);
  return Math.round((e + ahead * (1 - e)) * QUOTA_STOP * quota);
};
const reasonOf = async r => (await r.json()).reason;

test('the grid leaves no gap: every view of 160 nm, anywhere, fits in its disc', () => {
  assert.equal(DISC_KM, 498);
  assert.equal(10800 / GRID_SPACING_NM % 1, 0);
  let worst = 0;
  const look = (lat, lon) => {
    const c = gridCenter(lat, lon);
    const d = nmBetween(lat, lon, c.lat, c.lon);
    assert.ok(d + GRID_NM <= DISC_KM / 1.852, `${lat},${lon} is ${d.toFixed(1)} nm from ${c.lat},${c.lon}`);
    worst = Math.max(worst, d);
  };
  // Every place that can be asked for, the poles and the date line included.
  for (let lat = -90; lat <= 90; lat += 0.5) for (let lon = -180; lon <= 180; lon += 0.5) look(lat, lon);
  // And places between them, so the grid does not lean on the rounding.
  for (let lat = -89.99; lat < 90; lat += 0.83) for (let lon = -180; lon < 180; lon += 0.77) look(lat, lon);
  assert.ok(worst <= 106.5, `the farthest is ${worst.toFixed(1)} nm`);
  assert.deepEqual(gridCenter(10, 180), gridCenter(10, -180), 'the date line is one place');
});

test('a wide view is centered on the place asked for; a narrower one shares the grid', () => {
  assert.deepEqual(discFor({ lat: 35.5, lon: -78.5, nm: 161 }), { lat: 35.5, lon: -78.5 });
  assert.deepEqual(discFor({ lat: 35.5, lon: -78.5, nm: 160 }), gridCenter(35.5, -78.5));
  assert.deepEqual(discFor({ lat: 35.5, lon: 180, nm: 200 }), discFor({ lat: 35.5, lon: -180, nm: 200 }));
  assert.deepEqual(discFor({ lat: 90, lon: 12, nm: 200 }), discFor({ lat: 90, lon: -50, nm: 200 }));
});

test('only places to half a degree are taken', async () => {
  for (const ok of ['36,-79,60', '36.0,-79.5,1', '-0.5,180,269', '90,-180,50', '36.50,-79.00,60']) assert.ok(placeOf(ok), ok);
  for (const bad of [null, '', '36,-79', '36.1,-79,60', '36.25,-79,60', '35.8776,-78.7875,60', '36.05,-79,60', '91,0,60',
    '90.5,0,60', '36,180.5,60', '36,-79,0', '36,-79,270', '36,-79,6.5', '36,-79,-5', 'a,b,c', '36,-79,60,1', '+36,-79,60', '1e1,0,60']) {
    assert.equal(placeOf(bad), null, String(bad));
  }
  const e = envOf(), u = await member(e);
  assert.equal((await ask(e, u, '/v1/net/aircraft')).status, 400);
  assert.equal((await ask(e, u, '/v1/net/aircraft?near=35.88,-78.79,60')).status, 400);
  assert.equal(e.calls.length, 0);
});

test('max_age is clamped, never refused', () => {
  for (const [raw, want] of [[null, 15], ['', 15], ['x', 15], ['-5', 15], ['1', 15], ['15', 15], ['60', 60], ['120', 120], ['9999', 120]]) {
    assert.equal(maxAgeOf(raw), want, String(raw));
  }
});

test('only a valid signature over the bare path is answered', async () => {
  const e = envOf(), u = await member(e);
  assert.equal((await worker.fetch(new Request(BASE + VIEW), e)).status, 401, 'unsigned');
  assert.equal((await ask(e, u, VIEW, { signPath: VIEW })).status, 401, 'the query is not part of what is signed');
  const other = await newKey();
  assert.equal((await ask(e, { id: other.id, key: u.key })).status, 401, 'somebody else\'s key');
  assert.equal(e.calls.length, 0);
  assert.equal((await ask(e, u)).status, 200);
  const post = new Request(BASE + VIEW, { method: 'POST', body: '{}' });
  assert.equal((await worker.fetch(post, e)).status, 404);
});

test('one answer: FIA is asked for the grid disc, the view cut, the credit given, the key kept', async () => {
  const e = envOf(), u = await member(e);
  const r = await ask(e, u);
  assert.equal(r.status, 200);
  const text = await r.text(), d = JSON.parse(text);
  const c = gridCenter(36, -79);
  assert.equal(e.calls[0].url, `https://api.flyitalyadsb.com/v2/lat/${c.lat}/lon/${c.lon}/dist/498`);
  assert.equal(e.calls[0].init.headers['X-Api-Key'], KEY);
  assert.equal(e.calls[0].init.redirect, 'manual', 'the key never follows a redirect');
  assert.deepEqual(d.ac, [PLANE], 'FAR is past 60 nm');
  assert.equal(d.total, 1);
  assert.deepEqual([d.now, d.age, d.stale], [clock, 0, false]);
  assert.deepEqual(d.source, SOURCE);
  assert.equal(d.source.credit, 'Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0');
  assert.ok(!text.includes(KEY));
  for (const v of e.NET_CACHE.store.values()) assert.ok(!new TextDecoder().decode(v.body).includes(KEY));
  assert.equal(r.headers.get('Cache-Control'), 'no-store');
});

test('only known fields in their real form leave the relay', () => {
  const real = { hex: '~a1b2c3', flight: 'UAL1', r: 'N123AB', t: 'B738', lat: 36, lon: -79, alt_baro: 'ground', alt_geom: 100, gs: 1,
    track: 2, baro_rate: -64, geom_rate: 64, squawk: '7700', emergency: 'general', category: 'A3', seen: 1, seen_pos: 2, dbFlags: 8,
    true_heading: 3, mag_heading: 4, type: 'adsb_icao' };
  const kept = a => JSON.parse(JSON.stringify(slim(a)));
  assert.deepEqual(kept({ ...real, ownOp: 'A Person', desc: 'x', rssi: -3, messages: 5, mlat: [] }), real);
  assert.deepEqual(kept({ hex: 'a1b2c3', lat: 1, lon: 2, flight: '<b>', r: 'n1', t: 'TOOLONG', alt_baro: 1e300, alt_geom: '5', gs: -1, track: 400,
    squawk: '9999', emergency: 'A b', category: 'Z9', seen: -1, seen_pos: null, dbFlags: 1.5, type: {} }), { hex: 'a1b2c3', lat: 1, lon: 2 });
  for (const bad of [null, 5, 'x', [], {}, { hex: 'XYZ', lat: 1, lon: 1 }, { hex: 123456, lat: 1, lon: 1 }, { hex: 'a1b2c3' }, { hex: 'a1b2c3', lat: 91, lon: 0 },
    { hex: 'a1b2c3', lat: '1', lon: 0 }]) assert.equal(slim(bad), null);
});

test('one fetch per disc however many ask, at once or after, from any isolate', async () => {
  let open;
  const gate = new Promise(r => { open = r; });
  const e = envOf(async () => { await gate; return good()(); });
  const asks = [];
  for (let i = 0; i < 5; i++) asks.push(ask(e, await member(e), `/v1/net/aircraft?near=36,-79,${60 + i}`));
  for (let i = 0; i < 3; i++) asks.push(ask(e, await newKey(), VIEW, { as: 'X-FR-Phone' }));
  setTimeout(open, 50);
  for (const r of await Promise.all(asks)) assert.equal(r.status, 200);
  assert.equal(e.calls.length, 1, 'asked together');
  clock += 10;
  forgetAircraft();
  const r = await ask(e, await member(e), '/v1/net/aircraft?near=36.5,-79,150');
  const d = await r.json();
  assert.equal(d.ac.length, 2);
  assert.equal(e.calls.length, 1, 'another isolate takes the data center\'s copy');
});

test('seen and seen_pos are as of the answer, and a shared copy is not changed by it', async () => {
  const e = envOf(), u = await member(e);
  await ask(e, u);
  for (const fresh of [false, true, true]) {
    clock += 5;
    if (fresh) forgetAircraft();
    const d = await (await ask(e, u, VIEW + '&max_age=60')).json();
    const age = d.age;
    assert.equal(d.ac[0].seen, Math.round((0.4 + age) * 10) / 10);
    assert.equal(d.ac[0].seen_pos, Math.round((1.2 + age) * 10) / 10);
    assert.equal(d.now, clock);
  }
  assert.equal(e.calls.length, 1);
});

test('a copy is taken up to max_age and replaced after it', async () => {
  const e = envOf(), u = await member(e);
  await ask(e, u);
  clock += 16;
  assert.equal((await (await ask(e, u, VIEW + '&max_age=60')).json()).age, 16);
  assert.equal(e.calls.length, 1);
  const d = await (await ask(e, u)).json();
  assert.deepEqual([d.age, d.stale], [0, false]);
  assert.equal(e.calls.length, 2, '16 s is too old for 15');
});

test('the pace: the floor rises as the month\'s use runs ahead of the month', async () => {
  assert.deepEqual([-1, 0, 0.05, 0.06, 0.10, 0.11, 0.20, 0.21, 0.9].map(a => paceFloor(a)), [15, 15, 15, 30, 30, 60, 60, 120, 120]);
  assert.deepEqual([0, 0.05, 0.06].map(a => paceFloor(a, true)), [15, 15, 120], 'a wide view gives way sooner');
  assert.equal(aheadOf(0.5 * QUOTA_STOP, 0.5), 0);
  for (const e of [0, 0.5, 0.99]) assert.ok(Math.abs(aheadOf(QUOTA_STOP, e) - 1) < 1e-9);
  assert.equal(monthElapsed(Date.UTC(2026, 11, 1)), 0);
  assert.equal(monthElapsed(Date.UTC(2027, 1, 15)), 0.5);
  for (const [ahead, floor] of [[0, 15], [0.08, 30], [0.15, 60], [0.25, 120]]) {
    forgetAircraft();
    const e = envOf(good([PLANE], usageHeaders(usedAt(ahead), 1e6))), u = await member(e);
    await ask(e, u);
    clock += floor - 1;
    forgetAircraft();                          // the pace is in the data center's cache too
    let d = await (await ask(e, u)).json();
    assert.deepEqual([e.calls.length, d.stale], [1, false], `${floor} s floor holds`);
    clock += 2;
    d = await (await ask(e, u)).json();
    assert.deepEqual([e.calls.length, d.age], [2, 0], `${floor} s floor ends`);
  }
});

test('the month used up: nothing is fetched until the next one, but for a try an hour', async () => {
  const e = envOf(good([PLANE], usageHeaders(Math.ceil(QUOTA_STOP * 300_000)))), u = await member(e);
  assert.equal((await ask(e, u)).status, 200);
  const r = await ask(e, u, '/v1/net/aircraft?near=50,10,60');
  assert.equal(r.status, 503);
  assert.equal((await r.json()).reason, 'quota');
  assert.ok(Number(r.headers.get('Retry-After')) > 0);
  forgetAircraft();
  assert.equal((await (await ask(e, u, '/v1/net/aircraft?near=50,10,60')).json()).reason, 'quota', 'another isolate knows');
  clock += 119;
  const old = await (await ask(e, u)).json();
  assert.equal(old.age, 119, 'a copy is still served');
  assert.equal(e.calls.length, 1);
  for (const tries of [2, 3]) {
    clock += PROBE_S;
    forgetAircraft();
    assert.equal((await ask(e, u)).status, 200);
    assert.equal(await reasonOf(await ask(e, u, '/v1/net/aircraft?near=50,10,60')), 'quota');
    assert.equal(e.calls.length, tries, 'one try');
  }
  clock += PROBE_S;
  e.answer = () => new Response('', { status: 500 });
  await ask(e, u);
  clock += 60;
  assert.equal(await reasonOf(await ask(e, u)), 'quota');
  assert.equal(e.calls.length, 4, 'one that fails is one too');
  clock += PROBE_S;
  e.answer = good([PLANE], usageHeaders(294_000, 3_000_000));
  for (const at of ['50,10,60', '10,10,60']) assert.equal((await ask(e, u, '/v1/net/aircraft?near=' + at)).status, 200, 'a bigger plan is noticed');

  forgetAircraft();
  const was = clock;
  clock = Date.UTC(2026, 11, 31, 23, 59) / 1000;
  const e2 = envOf(good([PLANE], usageHeaders(300_000))), u2 = await member(e2);
  await ask(e2, u2);
  clock += 120;
  assert.equal((await ask(e2, u2)).status, 200, 'a new month starts afresh');
  assert.equal(e2.calls.length, 2);
  // FIA's own count starts its month a little late: an hour is lost, not a day.
  forgetAircraft();
  clock = Date.UTC(2027, 0, 1, 0, 0, 2) / 1000;
  const e3 = envOf(good([PLANE], usageHeaders(294_000))), u3 = await member(e3);
  await ask(e3, u3);
  clock += 1800;
  assert.equal(await reasonOf(await ask(e3, u3)), 'quota');
  clock += 1801;
  e3.answer = good([PLANE], usageHeaders(40));
  assert.equal((await ask(e3, u3)).status, 200);
  assert.equal((await ask(e3, u3, '/v1/net/aircraft?near=50,10,60')).status, 200);
  clock = was;
});

test('429 from FIA: an old copy marked stale, else busy, and FIA left alone as long as it says', async () => {
  const e = envOf(), u = await member(e);
  await ask(e, u);
  e.answer = () => new Response(`no, ${KEY}`, { status: 429, headers: { 'Retry-After': '40' } });
  clock += 30;
  const d = await (await ask(e, u)).json();
  assert.deepEqual([d.stale, d.age, d.ac.length], [true, 30, 1]);
  assert.equal(d.ac[0].seen_pos, 31.2);
  const r = await ask(e, u, '/v1/net/aircraft?near=50,10,60');
  assert.equal(r.status, 503);
  assert.equal(r.headers.get('Retry-After'), '40');
  const text = await r.text();
  assert.equal(JSON.parse(text).reason, 'busy');
  assert.ok(!text.includes(KEY) && !text.includes('no,'), 'nothing of FIA\'s is passed on');
  assert.equal(e.calls.length, 2);
  clock += 39;
  forgetAircraft();
  assert.equal((await (await ask(e, u)).json()).stale, true, 'another isolate holds too');
  assert.equal(e.calls.length, 2);
  clock += 2;
  e.answer = good();
  assert.equal((await (await ask(e, u)).json()).stale, false);
  assert.equal(e.calls.length, 3);
});

test('trouble with the key holds a minute; failures of other kinds ten seconds', async () => {
  const page = status => () => new Response(`<html>${KEY}</html>`, { status });
  for (const [answer, secs] of [
    [page(403), HOLD_KEY_S], [page(401), HOLD_KEY_S], [page(500), HOLD_S], [page(302), HOLD_S], [page(200), HOLD_S],
    [() => Response.json({ ac: 'x' }), HOLD_S],
    [(_u, init) => { throw new Error(`fetch failed: ${JSON.stringify(init.headers)}`); }, HOLD_S],
  ]) {
    forgetAircraft();
    const e = envOf(answer), u = await member(e);
    const said = [];
    const was = { log: console.log, error: console.error, warn: console.warn };
    for (const k of Object.keys(was)) console[k] = (...a) => said.push(a.join(' '));
    let r;
    try { r = await ask(e, u); } finally { Object.assign(console, was); }
    const text = await r.text();
    assert.equal(r.status, 503);
    assert.equal(r.headers.get('Retry-After'), String(secs));
    assert.ok(!text.includes(KEY) && !text.includes('html') && said.length === 0);
    clock += secs - 1;
    await ask(e, u);
    assert.equal(e.calls.length, 1, 'held');
    clock += 2;
    await ask(e, u);
    assert.equal(e.calls.length, 2, 'tried again');
  }
});

test('a FIA that never answers is given up on', async () => {
  const was = aircraftTune.fetchMs;
  aircraftTune.fetchMs = 50;
  try {
    const e = envOf((_u, init) => new Promise((_, no) => init.signal.addEventListener('abort', () => no(init.signal.reason))));
    const keep = setTimeout(() => {}, 5000);     // AbortSignal.timeout alone does not keep Node alive
    const r = await ask(e, await member(e));
    clearTimeout(keep);
    assert.equal(r.status, 503);
  } finally { aircraftTune.fetchMs = was; }
});

test('a copy older than two minutes is never served', async () => {
  const e = envOf(), u = await member(e);
  await ask(e, u);
  e.answer = () => new Response('', { status: 500 });
  clock += KEEP_S + 1;
  assert.equal((await ask(e, u)).status, 503);
});

test('FIA\'s answer is read whole or in pieces, compressed or not, and never past its cap', async () => {
  const text = JSON.stringify({ now: Date.now(), count: 1, total: 1, ac: [PLANE] });
  const bytes = new TextEncoder().encode(text);
  // A body in small pieces, as a stream with no length gives it.
  const pieces = (total, fill, type = 'bytes') => new ReadableStream({
    type,
    start(c) {
      for (let at = 0; at < total; at += 4096) c.enqueue(fill(at, Math.min(4096, total - at)));
      c.close();
    },
  });
  const said = { 'Content-Length': String(bytes.byteLength), ...usageHeaders() };
  const zipped = { 'Content-Encoding': 'gzip', ...usageHeaders() };
  const slice = (at, n) => bytes.slice(at, at + n);
  const ok = [
    () => new Response(text, { headers: said }),
    () => new Response(pieces(bytes.byteLength, slice), { headers: zipped }),
    () => new Response(pieces(bytes.byteLength, slice, undefined), { headers: usageHeaders() }),
  ];
  for (const answer of ok) {
    forgetAircraft();
    const e = envOf(answer), u = await member(e);
    const r = await ask(e, u);
    assert.equal(r.status, 200);
    assert.deepEqual((await r.json()).ac, [PLANE]);
  }
  const big = BODY_MAX_BYTES + 1;
  // Valid JSON however long: an answer with no aircraft, then spaces.
  const head = new TextEncoder().encode('{"ac":[]}');
  const spaces = (at, n) => { const b = new Uint8Array(n).fill(0x20); if (at === 0) b.set(head); return b; };
  const tooLong = [
    () => new Response(pieces(big, spaces), { headers: { ...said, 'Content-Length': String(big) } }),
    () => new Response(pieces(big, spaces), { headers: zipped }),
    () => new Response(pieces(big, spaces), { headers: usageHeaders() }),
    () => new Response(pieces(big, spaces, undefined), { headers: usageHeaders() }),
  ];
  for (const answer of tooLong) {
    forgetAircraft();
    clock += 1000;
    const e = envOf(answer), u = await member(e);
    assert.equal((await ask(e, u)).status, 503);
  }
});

test('five a minute are left of FIA\'s own limit, whatever the plan', async () => {
  for (const [perMin, room] of [[30, 25], [12, 7]]) {
    forgetAircraft();
    clock += 100;
    const e = envOf(good([], usageHeaders(0, 300_000, perMin)));
    const u = await member(e), others = [u, await member(e), await member(e)];
    const got = [];
    for (let i = 0; i < room + 2; i++) got.push((await ask(e, others[i % 3], `/v1/net/aircraft?near=0,${i * 5},200`)).status);
    assert.equal(e.calls.length, room);
    assert.deepEqual(got.slice(-3), [200, 503, 503]);
    clock += 61;
    assert.equal((await ask(e, u, '/v1/net/aircraft?near=0,100,200')).status, 200);
  }
});

test('an unpaired phone is served; only its fetches are counted, members\' never', async () => {
  const e = envOf(), phone = await newKey(), ip = '203.0.113.9';
  const r = await ask(e, phone, VIEW, { as: 'X-FR-Phone', ip });
  assert.equal(r.status, 200);
  assert.deepEqual(rows(e).map(x => x.n), [1, 1], 'the address and everyone');
  assert.ok(!JSON.stringify(rows(e)).includes(ip));
  await ask(e, phone, VIEW, { as: 'X-FR-Phone', ip });
  assert.deepEqual(rows(e).map(x => x.n), [1, 1], 'a cached answer is free');
  clock += 20;
  const u = await member(e);
  await ask(e, u, VIEW, { ip });
  assert.equal(e.calls.length, 2);
  assert.deepEqual(rows(e).map(x => x.n), [1, 1], 'a member writes nothing');
  clock += 20;
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, ?, ?)').run(u.id, phone.id, null, clock);
  await ask(e, phone, VIEW, { as: 'X-FR-Phone', ip });
  assert.equal(e.calls.length, 3);
  assert.deepEqual(rows(e).map(x => x.n), [1, 1], 'nor does its phone');
});

test('keys that are not members stop at the day\'s budgets; members and copies do not', async () => {
  assert.deepEqual(FETCH_BUDGET, { addr: [500, 1500], net: [1000, 2000], all: [2500, 5000] });
  for (const i of [0, 1]) assert.ok(FETCH_BUDGET.addr[i] < FETCH_BUDGET.net[i] && FETCH_BUDGET.net[i] * 2 <= FETCH_BUDGET.all[i]);
  const v6 = i => `2001:db8:1:${i}::5`;
  for (const [caps, ips, over, free] of [
    [{ addr: [2, 2] }, ['203.0.113.9', '203.0.113.9'], '203.0.113.9', '203.0.113.10'],
    [{ net: [2, 2] }, [v6(1), v6(2)], v6(3), '2001:db8:2:1::5'],
    [{ all: [2, 2] }, ['203.0.113.1', '203.0.113.2'], '203.0.113.3', null],
  ]) {
    await withBudget(caps, async () => {
      forgetAircraft();
      const e = envOf(), at = i => `/v1/net/aircraft?near=0,${i * 5},200`, as = 'X-FR-Phone';
      let i = 0;
      for (const ip of ips) assert.equal((await ask(e, await newKey(), at(i++), { as, ip })).status, 200);
      const r = await ask(e, await newKey(), at(i), { as, ip: over });
      assert.equal(r.status, 503, JSON.stringify(caps));
      assert.equal((await r.json()).reason, 'busy');
      assert.equal(e.calls.length, 2);
      clock += 60;
      const old = await (await ask(e, await newKey(), at(0), { as, ip: over })).json();
      assert.deepEqual([old.stale, old.age], [true, 60], 'a copy is still served');
      assert.equal((await ask(e, await member(e), at(i), { ip: over })).status, 200, 'a member goes on');
      if (free) assert.equal((await ask(e, await newKey(), at(i + 1), { as, ip: free })).status, 200, 'and so does another network');
      clock += 86400;
      assert.equal((await ask(e, await newKey(), at(9), { as, ip: over })).status, 200, 'a new day');
    });
  }
});

test('a database that takes no writes stops uncounted fetches, not members', async () => {
  const e = envOf(), u = await member(e);
  e.DB.batch = async () => { throw new Error('D1: daily limit'); };
  assert.equal((await ask(e, await newKey())).status, 503);
  assert.equal(e.calls.length, 0);
  assert.equal((await ask(e, u)).status, 200);
});

test('one asker is held to its own limit', async () => {
  const e = envOf(), u = await member(e);
  for (let i = 0; i < LIMITS.aircraft; i++) assert.equal((await ask(e, u)).status, 200);
  const r = await ask(e, u);
  assert.equal(r.status, 429);
  assert.ok(r.headers.get('Retry-After'));
  assert.equal((await ask(e, await member(e))).status, 200);
});

test('no key set: unconfigured, and FIA is not asked', async () => {
  for (const key of [undefined, '', ' \n']) {
    const e = envOf(good(), { FIA_API_KEY: key });
    const r = await ask(e, await member(e));
    assert.equal(r.status, 503);
    assert.equal((await r.json()).reason, 'unconfigured');
    assert.equal(e.calls.length, 0);
  }
});

test('FIA without its usage headers: the pace stays at its quickest', async () => {
  const e = envOf(good([PLANE], {})), u = await member(e);
  await ask(e, u);
  clock += 16;
  await ask(e, u);
  assert.equal(e.calls.length, 2);
});

test('nothing kept says who asked', async () => {
  const e = envOf(), phone = await newKey();
  await ask(e, phone, VIEW, { as: 'X-FR-Phone', ip: '203.0.113.9' });
  const kept = [...e.NET_CACHE.store].map(([k, v]) => k + new TextDecoder().decode(v.body)).join('\n') + JSON.stringify(rows(e));
  assert.ok(!kept.includes(phone.id) && !kept.includes('203.0.113.9'));
  assert.ok(RDU.lat && !kept.includes(String(RDU.lat)));
});

test('well ahead of the month nothing is fetched until it catches up; wide views and non-members stop first', async () => {
  const grid = '/v1/net/aircraft?near=50,10,60', wide = '/v1/net/aircraft?near=50,10,269';
  for (const [ahead, want] of [
    [AHEAD_MAX.low - 0.01, { grid: 200, wide: 200, phone: 200 }],
    [AHEAD_MAX.low + 0.01, { grid: 200, wide: 503, phone: 503 }],
    [AHEAD_MAX.member + 0.01, { grid: 503, wide: 503, phone: 503 }],
  ]) {
    for (const [who, path] of [['grid', grid], ['wide', wide], ['phone', grid]]) {
      forgetAircraft();
      const e = envOf(good([PLANE], usageHeaders(usedAt(ahead), 1e6)));
      await ask(e, await member(e));
      const r = await ask(e, who === 'phone' ? await newKey() : await member(e), path);
      assert.equal(r.status, want[who], `${who} at ${ahead}`);
      if (r.status === 503) {
        assert.equal(r.headers.get('Retry-After'), '60');
        assert.equal(await reasonOf(r), 'busy');
      }
      assert.equal(e.calls.length, r.status === 200 ? 2 : 1);
    }
  }
  // It opens again as the month goes on, with the same count.
  forgetAircraft();
  const e = envOf(good([PLANE], usageHeaders(usedAt(AHEAD_MAX.member + 0.0001), 1e6))), u = await member(e);
  await ask(e, u);
  assert.equal((await ask(e, u, grid)).status, 503);
  clock += 600;
  assert.equal((await ask(e, u, grid)).status, 200);
});

test('a radar and its phones share a day\'s limit, whichever isolate counts; the ring outlasts wide views', async () => {
  await withBudget({ day: 8, ahead: 5, ring: 3, step: 4 }, async () => {
    const e = envOf(), u = await member(e), phone = await newKey();
    e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, ?, ?)').run(u.id, phone.id, null, clock);
    let i = 0;
    const next = (who, nm, opts) => { clock += 10; forgetAircraft(); return ask(e, who, `/v1/net/aircraft?near=0,${i++ * 5},${nm}`, opts); };
    for (let k = 0; k < 5; k++) assert.equal((await next(u, 269)).status, 200);
    assert.deepEqual(rows(e).map(r => r.n), [4], 'written every fourth only');
    assert.ok(!JSON.stringify(rows(e)).includes(u.id));
    const r = await next(u, 269);
    assert.deepEqual([r.status, await reasonOf(r)], [503, 'busy'], 'no more wide views');
    for (let k = 0; k < 3; k++) assert.equal((await next(phone, 60, { as: 'X-FR-Phone' })).status, 200);
    assert.equal((await next(u, 60)).status, 503);
    assert.deepEqual(rows(e).map(x => x.n), [8]);
    assert.equal((await next(await member(e), 60)).status, 200, 'another radar goes on');
    e.NET_CACHE.store.clear();
    assert.equal((await next(u, 60)).status, 503, 'another data center has D1\'s count');
    clock += 86400;
    assert.equal((await next(u, 60)).status, 200, 'a new day');

    forgetAircraft();
    const e2 = envOf(good([], usageHeaders(usedAt(0.12), 1e6))), u2 = await member(e2), got = [];
    for (let k = 0; k < 6; k++) got.push((await ask(e2, u2, `/v1/net/aircraft?near=0,${k * 5},60`)).status);
    assert.deepEqual(got, [200, 200, 200, 200, 200, 503], 'less while the month is behind');
  }, MEMBER_BUDGET);
});

test('a wide view open all day is fetched less often; a narrower one is not', async () => {
  await withBudget({ slow: 1 }, async () => {
    for (const [nm, fetches] of [[269, 2], [60, 4]]) {
      forgetAircraft();
      const e = envOf(good([PLANE], usageHeaders(0))), u = await member(e);
      for (let k = 0; k < 4; k++) {
        const d = await (await ask(e, u, `/v1/net/aircraft?near=36,-79,${nm}`)).json();
        assert.equal(d.stale, false);
        clock += 50;
      }
      assert.equal(e.calls.length, fetches, `${nm} nm`);
    }
  }, MEMBER_BUDGET);
});

test('a member whose count can\'t be read or written is served', async () => {
  await withBudget({ step: 1 }, async () => {
    const e = envOf(), u = await member(e), prepare = e.DB.prepare;
    e.DB.prepare = sql => { if (sql.includes('write_budget')) throw new Error('D1'); return prepare(sql); };
    assert.equal((await ask(e, u)).status, 200);
    assert.equal((await ask(e, u, '/v1/net/aircraft?near=0,0,60')).status, 200);
  }, MEMBER_BUDGET);
});

test('a minute is shared: strangers, one address and one household each get only a part of it', async () => {
  const at = i => `/v1/net/aircraft?near=0,${i * 5},200`;
  const run = async (e, n, who) => {
    const got = [];
    for (let i = 0; i < n; i++) { const [key, opts] = await who(i); got.push((await ask(e, key, at(i), opts)).status); }
    return got.filter(s => s === 200).length;
  };
  let e = envOf(), phone = await newKey();
  assert.equal(await run(e, 30, () => [phone, { as: 'X-FR-Phone', ip: '203.0.113.9' }]), 6, 'one address');
  assert.equal((await ask(e, await member(e), '/v1/net/aircraft?near=50,10,60')).status, 200, 'a radar\'s ring goes on');

  forgetAircraft();
  e = envOf();
  assert.equal(await run(e, 12, async i => [await newKey(), { ip: `2001:db8:1:${i}::5` }]), 8, 'one /48');

  forgetAircraft();
  e = envOf();
  assert.equal(await run(e, 20, async i => [await newKey(), { ip: `203.0.113.${i + 1}` }]), 10, 'all that are not members');
  forgetAircraft();
  assert.equal((await ask(e, await newKey(), at(30), { ip: '198.51.100.1' })).status, 503, 'another isolate counts them too');
  const u = await member(e);
  assert.equal(await run(e, 30, i => [u, {}]), 25, 'ten copies and fifteen fetches: one household');
  assert.equal(e.calls.length, 25);
  assert.equal((await ask(e, await member(e), at(35))).status, 503, 'FIA\'s own limit, less five');
  clock += 61;
  assert.equal((await ask(e, u, at(35))).status, 200);
});

test('one network can\'t use up everyone\'s day, and a burst leaves the rest of it something', async () => {
  await withBudget({ addr: [2, 4], net: [3, 6], all: [4, 8] }, async () => {
    const day = Math.ceil(clock / 86400) * 86400;
    clock = day;
    const e = envOf(), as = 'X-FR-Phone';
    let i = 0;
    const next = async ip => { clock += 70; return (await ask(e, await newKey(), `/v1/net/aircraft?near=0,${i++ * 5},60`, { as, ip })).status; };
    assert.deepEqual([await next('2001:db8:1:1::5'), await next('2001:db8:1:2::5'), await next('2001:db8:1:3::5'), await next('2001:db8:1:4::5')],
      [200, 200, 200, 503], 'a /48');
    assert.equal(await next('203.0.113.1'), 200, 'somebody else');
    assert.equal(await next('203.0.113.2'), 503, 'everyone\'s start used up');
    clock = day + 43200;
    assert.equal(await next('203.0.113.2'), 200, 'more as the day goes on');
  });
});
