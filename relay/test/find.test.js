// One aircraft by registration or address (#219): signed like the network's
// aircraft, FIA asked the same way and under the same limits, a hidden
// aircraft answered exactly as one not in the air, the answer kept by the
// search alone, and each asker held to its own budget of searches.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import worker from '../src/index.js';
import { forgetAircraft, searchOf, slim, SOURCE, FIND_KEEP_S, HOLD_KEY_S, QUOTA_STOP } from '../src/aircraft.js';
import { FIND_BUDGET, FETCH_BUDGET } from '../src/budget.js';
import { LIMITS } from '../src/netcache.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const BASE = 'https://relay.example';
const KEY = 'fia-test-key-notsecret';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
const T0 = Date.UTC(2026, 11, 11, 12) / 1000;
let clock = T0;
Date.now = () => clock * 1000;
beforeEach(() => { forgetAircraft(); clock = Math.max(clock, T0) + 1000; });

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  return { id: b64url(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))), key: kp.privateKey };
}

async function signed(who, path, { as = 'X-FR-Phone', ip } = {}) {
  const msg = signedMessage(clock, 'GET', path.split('?')[0], await sha256Hex(new Uint8Array(0)));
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
      store.set(String(key), { body: await res.arrayBuffer(), headers: new Headers(res.headers), ttl, at: Date.now() });
    },
    async delete(key) { return store.delete(String(key)); },
  };
}

// A placeholder aircraft near RDU (35.8776, -78.7875).
const PLANE = { hex: 'abc123', r: 'N12345', t: 'C172', lat: 35.9, lon: -78.8, alt_baro: 4500, gs: 110, track: 270, seen: 0.5, seen_pos: 1.1,
  dbFlags: 0, ownOp: 'not passed on', rssi: -20 };
const usage = { 'x-fia-used-month': '100000', 'x-fia-quota-month': '300000', 'x-fia-limit-per-min': '30' };
const one = (a = PLANE, headers = usage) => () => new Response(JSON.stringify(a), { status: 200, headers });
const missing = () => new Response(JSON.stringify({ error: 'not found', notsecret: true }), { status: 404, headers: usage });

function envOf(answer = one(), extra = {}) {
  const calls = [];
  const e = { DB: makeD1(SCHEMA), NET_CACHE: fakeCache(), FIA_API_KEY: KEY, calls, answer, ...extra };
  e.NET_FETCH = async (url, init) => { calls.push({ url: String(url), init }); return e.answer(url, init, calls.length); };
  return e;
}
const ask = async (e, who, path, opts) => worker.fetch(await signed(who, path, opts), e);
async function member(e) {
  const u = await newKey();
  e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts, reports) VALUES (?, ?, ?, 0, 12)')
    .run(u.id, clock - 5 * 86400, clock);
  return u;
}
async function withBudget(caps, fn, of = FIND_BUDGET) {
  const was = { ...of };
  Object.assign(of, caps);
  try { await fn(); } finally { Object.assign(of, was); }
}
const NOT_FOUND = JSON.stringify({ found: false, source: SOURCE });

test('a registration is read with or without its dash, in any case; an address in any case', () => {
  const q = s => searchOf(new URLSearchParams(s));
  for (const s of ['reg=N12345', 'reg=n12345', 'reg=N-12345', 'reg=n%2012345', 'reg=%20N12345%20']) assert.equal(q(s).name, 'find/reg:N12345', s);
  assert.equal(q('reg=G-ABCD').path, 'reg/GABCD');
  assert.equal(q('hex=ABC123').path, 'hex/abc123');
  for (const bad of ['', 'reg=', 'reg=N', 'reg=123456', 'reg=N1234567X', 'reg=N12%2F45', 'reg=N12.45', 'reg=N%C3%A912',
    'hex=abc12', 'hex=abc1234', 'hex=abcxyz', 'hex=~abc123', 'reg=N12345&hex=abc123', 'reg=N12345&reg=N1', 'near=36,-79,60']) {
    assert.equal(q(bad), null, bad);
  }
});

test('found by registration: FIA asked once with the key, the aircraft as slim gives it, the key never in an answer', async () => {
  const e = envOf(), phone = await newKey();
  const r = await ask(e, phone, '/v1/net/find?reg=n-12345');
  assert.equal(r.status, 200);
  const text = await r.text(), d = JSON.parse(text);
  assert.equal(e.calls[0].url, 'https://api.flyitalyadsb.com/v2/reg/N12345');
  assert.equal(e.calls[0].init.headers['X-Api-Key'], KEY);
  assert.equal(e.calls[0].init.redirect, 'manual');
  assert.deepEqual(d, { found: true, aircraft: JSON.parse(JSON.stringify(slim(PLANE))), at: clock * 1000, source: SOURCE });
  assert.ok(!text.includes('not passed on') && !text.includes(KEY));
  assert.equal(r.headers.get('Cache-Control'), 'no-store');
  for (const v of e.NET_CACHE.store.values()) assert.ok(!new TextDecoder().decode(v.body).includes(KEY));
});

test('found by address, and an answer wrapped in "ac" is read too', async () => {
  const e = envOf(() => new Response(JSON.stringify({ ac: [PLANE] }), { status: 200, headers: usage }));
  const d = await (await ask(e, await newKey(), '/v1/net/find?hex=ABC123')).json();
  assert.equal(e.calls[0].url, 'https://api.flyitalyadsb.com/v2/hex/abc123');
  assert.equal(d.found, true);
  assert.equal(d.aircraft.r, 'N12345');
});

test('not in the air, hidden (LADD or PIA), without a position, or unreadable: all the same answer', async () => {
  for (const answer of [
    missing,
    one({ ...PLANE, dbFlags: 8 }),
    one({ ...PLANE, dbFlags: 4 }),
    one({ ...PLANE, dbFlags: 12 }),
    one({ ...PLANE, lat: undefined, lon: undefined }),
    () => new Response('<html>no</html>', { status: 200, headers: usage }),
    () => new Response(JSON.stringify({ ac: [] }), { status: 200, headers: usage }),
  ]) {
    forgetAircraft();
    clock += 100;
    const e = envOf(answer);
    const r = await ask(e, await newKey(), '/v1/net/find?reg=N12345');
    assert.equal(r.status, 200);
    assert.equal(await r.text(), NOT_FOUND);
    assert.equal(r.headers.get('Cache-Control'), 'no-store');
    const kept = [...e.NET_CACHE.store.entries()].filter(([k]) => k.includes('find/'));
    assert.equal(kept.length, 1, 'kept the same way');
    assert.equal(kept[0][1].ttl, FIND_KEEP_S);
    const note = JSON.parse(new TextDecoder().decode(kept[0][1].body));
    assert.deepEqual(note, { at: clock * 1000, aircraft: null }, 'nothing of a hidden aircraft is kept');
    clock += 5;
    assert.equal(await (await ask(e, await newKey(), '/v1/net/find?reg=N12345')).text(), NOT_FOUND);
    assert.equal(e.calls.length, 1, 'and served from the copy the same way');
  }
});

test('bad questions are refused before anything is asked', async () => {
  const e = envOf(), phone = await newKey();
  for (const bad of ['/v1/net/find', '/v1/net/find?reg=N', '/v1/net/find?hex=xyz', '/v1/net/find?reg=N12345&hex=abc123', '/v1/net/find?reg=12345']) {
    assert.equal((await ask(e, phone, bad)).status, 400, bad);
  }
  assert.equal(e.calls.length, 0);
});

test('only a valid signature is answered, a radar\'s or a phone\'s, paired or not', async () => {
  const e = envOf(), phone = await newKey();
  assert.equal((await worker.fetch(new Request(BASE + '/v1/net/find?reg=N12345'), e)).status, 401, 'unsigned');
  const other = await newKey();
  assert.equal((await ask(e, { id: other.id, key: phone.key }, '/v1/net/find?reg=N12345')).status, 401, 'somebody else\'s key');
  assert.equal((await worker.fetch(new Request(BASE + '/v1/net/find?reg=N12345', { method: 'POST', body: '{}' }), e)).status, 404);
  assert.equal(e.calls.length, 0);
  assert.equal((await ask(e, phone, '/v1/net/find?reg=N12345')).status, 200);
  assert.equal((await ask(e, await newKey(), '/v1/net/find?hex=abc123', { as: 'X-FR-Unit' })).status, 200);
});

test('an answer is kept 20 s under the search alone, and shared by everyone and every isolate', async () => {
  const e = envOf();
  await ask(e, await newKey(), '/v1/net/find?reg=N12345', { ip: '192.168.1.23' });
  clock += 10;
  forgetAircraft();
  const d = await (await ask(e, await member(e), '/v1/net/find?reg=n-12345', { as: 'X-FR-Unit' })).json();
  assert.equal(d.found, true);
  assert.equal(e.calls.length, 1, 'another asker, another isolate: no second fetch');
  const keys = [...e.NET_CACHE.store.keys()].filter(k => k.includes('find/'));
  assert.equal(keys.length, 1);
  assert.ok(keys[0].endsWith('find/reg:N12345'));
  clock += FIND_KEEP_S;
  await ask(e, await newKey(), '/v1/net/find?reg=N12345');
  assert.equal(e.calls.length, 2, 'fetched again after 20 s');
  await ask(e, await newKey(), '/v1/net/find?hex=abc123');
  assert.equal(e.calls.length, 3, 'an address is a search of its own');
});

test('nothing kept says who searched', async () => {
  const e = envOf(), phone = await newKey();
  const said = [], was = { log: console.log, error: console.error, warn: console.warn, info: console.info };
  for (const k of Object.keys(was)) console[k] = (...a) => said.push(a.join(' '));
  try { await ask(e, phone, '/v1/net/find?reg=N12345', { ip: '192.168.1.23' }); } finally { Object.assign(console, was); }
  assert.equal(said.length, 0, 'nothing logged');
  const rows = e.DB.raw.prepare('SELECT tag, day, n FROM write_budget').all();
  assert.ok(rows.length >= 2);
  const kept = [...e.NET_CACHE.store].map(([k, v]) => k + new TextDecoder().decode(v.body)).join('\n');
  assert.ok(!kept.includes(phone.id) && !kept.includes('192.168.1.23'));
  assert.ok(!JSON.stringify(rows).includes(phone.id) && !JSON.stringify(rows).includes('192.168.1.23') && !JSON.stringify(rows).includes('N12345'));
});

test('each key has its own hour of searches that fetch, members twice as many; copies are free', async () => {
  await withBudget({ key: 2, addr: 100 }, async () => {
    const e = envOf(missing), phone = await newKey(), u = await member(e);
    const search = i => `/v1/net/find?reg=N1234${i}`;
    for (const i of [1, 2]) assert.equal((await ask(e, phone, search(i))).status, 200);
    assert.equal((await ask(e, phone, search(1))).status, 200, 'a copy is free');
    const r = await ask(e, phone, search(3));
    assert.equal(r.status, 503);
    assert.equal((await r.json()).reason, 'busy');
    assert.ok(Number(r.headers.get('Retry-After')) > 0 && Number(r.headers.get('Retry-After')) <= 3600);
    assert.equal(e.calls.length, 2);
    for (const i of [3, 4, 5, 6]) assert.equal((await ask(e, u, search(i), { as: 'X-FR-Unit' })).status, 200, 'a member');
    assert.equal((await ask(e, u, search(7), { as: 'X-FR-Unit' })).status, 503, 'twice as many, no more');
    assert.equal((await ask(e, await newKey(), search(8))).status, 200, 'another key goes on');
    clock += 3600;
    assert.equal((await ask(e, phone, search(9))).status, 200, 'a new hour');
  });
});

test('each address has its own day of searches that fetch', async () => {
  await withBudget({ key: 100, addr: 3 }, async () => {
    const e = envOf(missing), ip = '192.168.1.23';
    for (const i of [1, 2, 3]) assert.equal((await ask(e, await newKey(), `/v1/net/find?reg=N1234${i}`, { ip })).status, 200);
    const r = await ask(e, await newKey(), '/v1/net/find?reg=N12344', { ip });
    assert.deepEqual([r.status, (await r.json()).reason], [503, 'busy']);
    assert.equal((await ask(e, await newKey(), '/v1/net/find?reg=N12344', { ip: '203.0.113.9' })).status, 200, 'another address');
    clock += 86400;
    assert.equal((await ask(e, await newKey(), '/v1/net/find?reg=N12345', { ip })).status, 200, 'a new day');
  });
});

test('a search that fetches counts against the network\'s day budget too', async () => {
  await withBudget({ all: [1, 1] }, async () => {
    const e = envOf(missing);
    assert.equal((await ask(e, await newKey(), '/v1/net/find?reg=N12341', { ip: '203.0.113.1' })).status, 200);
    const r = await ask(e, await newKey(), '/v1/net/aircraft?near=36,-79,60', { ip: '203.0.113.2' });
    assert.equal(r.status, 503, 'the find used it');
    assert.equal(e.calls.length, 1);
  }, FETCH_BUDGET);
});

test('the month used up: quota; no key: unconfigured; FIA in trouble: busy, and FIA left alone', async () => {
  const full = { ...usage, 'x-fia-used-month': String(Math.ceil(QUOTA_STOP * 300_000)) };
  let e = envOf(one(PLANE, full));
  assert.equal((await ask(e, await newKey(), '/v1/net/find?reg=N12345')).status, 200);
  let r = await ask(e, await newKey(), '/v1/net/find?hex=abc123');
  assert.deepEqual([r.status, (await r.json()).reason], [503, 'quota']);
  assert.ok(Number(r.headers.get('Retry-After')) > 0);
  assert.equal(e.calls.length, 1);

  for (const key of [undefined, '', ' ']) {
    forgetAircraft();
    e = envOf(one(), { FIA_API_KEY: key });
    r = await ask(e, await newKey(), '/v1/net/find?reg=N12345');
    assert.deepEqual([r.status, (await r.json()).reason, e.calls.length], [503, 'unconfigured', 0]);
  }

  forgetAircraft();
  e = envOf(() => new Response(`<html>${KEY}</html>`, { status: 403, headers: usage }));
  r = await ask(e, await newKey(), '/v1/net/find?reg=N12345');
  const text = await r.text();
  assert.equal(r.status, 503);
  assert.equal(JSON.parse(text).reason, 'busy');
  assert.equal(r.headers.get('Retry-After'), String(HOLD_KEY_S));
  assert.ok(!text.includes(KEY) && !text.includes('html'));
  assert.equal((await (await ask(e, await newKey(), '/v1/net/aircraft?near=36,-79,60')).json()).reason, 'busy', 'the hold is shared');
  assert.equal(e.calls.length, 1);
  clock += HOLD_KEY_S + 1;
  e.answer = missing;
  assert.equal(await (await ask(e, await newKey(), '/v1/net/find?reg=N12345')).text(), NOT_FOUND);
  assert.equal(e.calls.length, 2);
});

test('one asker is held to its own minute', async () => {
  const e = envOf(missing), phone = await newKey();
  for (let i = 0; i < LIMITS.find; i++) await ask(e, phone, '/v1/net/find?reg=N12345');
  const r = await ask(e, phone, '/v1/net/find?reg=N12345');
  assert.equal(r.status, 429);
  assert.ok(r.headers.get('Retry-After'));
});

// Holds the next read of the shared minute (the last wait before the
// database is read for who asks) until let go: `reached` when it is held.
function holdMinute(e) {
  const match = e.NET_CACHE.match.bind(e.NET_CACHE);
  let go, reached;
  const held = new Promise(r => { go = r; }), at = new Promise(r => { reached = r; });
  let armed = true;
  e.NET_CACHE.match = async key => {
    if (armed && String(key).includes('aircraft-minute')) { armed = false; reached(); await held; }
    return match(key);
  };
  return { at, go };
}

test('a copy that lands while a search waits is served before any budget is read', async () => {
  await withBudget({ key: 1, addr: 100 }, async () => {
    // its own hour used up
    const e = envOf(), late = await newKey();
    assert.equal((await ask(e, late, '/v1/net/find?reg=N12341')).status, 200);
    const gate = holdMinute(e);
    const waiting = ask(e, late, '/v1/net/find?reg=N12345');
    await gate.at;
    // meanwhile another phone's search fetches and fills the copy
    assert.equal((await (await ask(e, await newKey(), '/v1/net/find?reg=N12345')).json()).found, true);
    gate.go();
    const r = await waiting;
    assert.equal(r.status, 200, 'the fresh copy, not busy');
    assert.equal((await r.json()).aircraft.r, 'N12345');
    assert.equal(e.calls.length, 2, 'and nothing fetched for it');
  });

  // the database fails for the one that waited: the copy is served all the same
  forgetAircraft();
  clock += 100;
  const e = envOf(), late = await newKey();
  const gate = holdMinute(e);
  const waiting = ask(e, late, '/v1/net/find?hex=abc123');
  await gate.at;
  assert.equal((await ask(e, await newKey(), '/v1/net/find?hex=abc123')).status, 200);
  const prepare = e.DB.prepare;
  e.DB.prepare = () => { throw new Error('the database did not answer'); };
  gate.go();
  const r = await waiting;
  e.DB.prepare = prepare;
  assert.equal(r.status, 200);
  assert.equal((await r.json()).found, true);
  assert.equal(e.calls.length, 1);
});
