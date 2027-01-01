// Abuse (security review 2026-11-03): rate limits before any write (SR-04),
// self-minted keys (SR-03, SR-05), offer flooding and voiding (SR-03,
// SR-17), oversized and early bodies (SR-19), the daily cleanup (SR-22),
// and the small hardenings beside them (SR-14, SR-15, SR-20, SR-21, SR-50,
// SR-52). Every test also checks that a real unit, phone and pairing keep
// working.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import worker from '../src/index.js';
import {
  MAX_UNITS, ACTIVE_UNIT_S, YOUNG_UNIT_S, HISTORY_YOUNG, HISTORY_PER_UNIT, MIN_INTERVAL_S,
  MAX_OFFERS_PER_NET, MAX_OPEN_OFFERS, YOUNG_PAIRING_S, YOUNG_PAIRING_URGENT_PER_HOUR, PUSHES_PER_HOUR_HARD,
  EVENT_RETENTION_S, EVENTS_PER_HOUR, HEARTBEAT_STORED_MAX, cleanHeartbeat, BOX_KEY_CONTEXT, PAIRING_IDLE_S, MEMBER_MIN_AGE_S,
} from '../src/limits.js';
import { RATES, resetLocalLimits, netBlock, addressKey, allow, localSize, LOCAL_MAX_KEYS } from '../src/ratelimit.js';
import { NEW_KEY_BUDGET, SETTLED_BUDGET, spendSettled, alertWeight, farRows } from '../src/budget.js';
import { checkedDisc, nearOf, latticeCentre } from '../src/netcache.js';
import { sha256Hex, signedMessage, b64urlDecode } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const MIGRATION = fileURLToPath(new URL('../migrations/2026-11-04-relay-harden.sql', import.meta.url));
const MIGRATION2 = fileURLToPath(new URL('../migrations/2026-11-04-relay-budget.sql', import.meta.url));
const BASE = 'https://relay.example';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
let clock = 1_850_000_000;
Date.now = () => clock * 1000;

beforeEach(() => resetLocalLimits());

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  return { id: b64url(raw), key: kp.privateKey };
}

async function signed(who, body, { path = '/v1/heartbeat', method = 'POST', as = 'X-FR-Unit', ip = null, ts = clock } = {}) {
  const bytes = new TextEncoder().encode(method === 'GET' ? '' : body);
  const msg = signedMessage(ts, method, path.split('?')[0], await sha256Hex(bytes));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    method,
    headers: { [as]: who.id, 'X-FR-Time': String(ts), 'X-FR-Sig': b64url(sig), 'Content-Type': 'application/json',
               ...(ip ? { 'CF-Connecting-IP': ip } : {}) },
    ...(method === 'GET' ? {} : { body }),
  });
}

const env = (extra = {}) => ({ DB: makeD1(SCHEMA), ...extra });
const count = (e, sql, ...a) => e.DB.raw.prepare(sql).get(...a).n;
const hb = (o = {}) => JSON.stringify({ version: '2026.11.04.1', uptime_s: 3600, ...o });
const heartbeat = async (e, u, opts) => worker.fetch(await signed(u, hb(), opts), e);
const secretHash = s => sha256Hex(new TextEncoder().encode(s));
const CODE = 'abuse-test-pairing-code-0001'; // notsecret: a stand-in for the code on a unit's screen
const offer = async (e, u, opts = {}) => worker.fetch(await signed(u, JSON.stringify({ secret_hash: await secretHash(opts.code || CODE) }),
  { path: '/v1/unit/pairing', ...opts }), e);
const pair = async (e, phone, u, secret = CODE, opts = {}) => worker.fetch(await signed(phone,
  JSON.stringify({ unit: u.id, secret, name: 'Test iPhone' }), { path: '/v1/pair', as: 'X-FR-Phone', ...opts }), e);
const ip4 = (i, net = 7) => `198.51.${net}.${i % 250 + 1}`;
const spread = i => `203.${Math.floor(i / 250) % 250}.${i % 250}.9`;   // a different /24 for each i

// ---- SR-04: rate limits before any write ----------------------------------------

test('one address is limited before anything is written, and gets back in after a minute', async () => {
  const e = env();
  const unit = await newKey();
  // A fresh key each time: only the address is in common.
  const leave = async ip => worker.fetch(await signed(await newKey(), JSON.stringify({ unit: unit.id }),
    { path: '/v1/phone/unpair', as: 'X-FR-Phone', ip }), e);
  for (let i = 0; i < RATES.strict.limit; i++) assert.equal((await leave('198.51.100.7')).status, 200);
  const before = count(e, 'SELECT COUNT(*) AS n FROM replay_guard');
  const r = await leave('198.51.100.7');
  assert.equal(r.status, 429);
  assert.equal(r.headers.get('Retry-After'), '60');
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), before, 'refused before its replay record was written');
  assert.equal((await leave('198.51.100.8')).status, 200, 'another address is not affected');
  clock += 61;
  assert.equal((await leave('198.51.100.7')).status, 200, 'a minute later it may again');
});

test('one signing key is limited after its signature, before its replay record', async () => {
  const e = env();
  const phone = await newKey();
  const unit = await newKey();
  const body = n => JSON.stringify({ unit: unit.id, blob: null, n });
  for (let i = 0; i < RATES.key.limit; i++) {
    clock += 1;
    await worker.fetch(await signed(phone, body(i), { path: '/v1/phone/location', as: 'X-FR-Phone', ip: spread(i) }), e);
  }
  const before = count(e, 'SELECT COUNT(*) AS n FROM replay_guard');
  clock += 1;
  const r = await worker.fetch(await signed(phone, body('x'), { path: '/v1/phone/location', as: 'X-FR-Phone', ip: spread(999) }), e);
  assert.equal(r.status, 429);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), before);
});

test('naming someone else\'s key without its signature uses none of its allowance', async () => {
  const e = env();
  const victim = await newKey(), forger = await newKey();
  for (let i = 0; i < RATES.key.limit * 2; i++) {
    clock += 1;
    const req = await signed(forger, JSON.stringify({ secret_hash: '0'.repeat(64) }), { path: '/v1/unit/pairing', ip: spread(i) });
    req.headers.set('X-FR-Unit', victim.id);
    assert.equal((await worker.fetch(req, e)).status, 401);
  }
  clock += 1;
  assert.equal((await offer(e, victim, { ip: spread(5000) })).status, 200);
});

test('the route\'s own checks come before the replay record', async () => {
  const e = env();
  const u = await newKey();
  clock += 1;
  const bad = await worker.fetch(await signed(u, JSON.stringify({ secret_hash: 'nope' }), { path: '/v1/unit/pairing' }), e);
  assert.equal(bad.status, 400);
  const phone = await newKey();
  for (const p of [{ unit: 'x' }, { unit: u.id, secret: 'short' }]) {
    clock += 1;
    assert.equal((await worker.fetch(await signed(phone, JSON.stringify(p), { path: '/v1/pair', as: 'X-FR-Phone' }), e)).status, 400);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), 0, 'nothing written for requests that were never going to do anything');
});

test('every request counts per address, /health included', async () => {
  const e = env();
  let last;
  for (let i = 0; i <= RATES.ip.limit; i++) {
    last = await worker.fetch(new Request(BASE + '/health', { headers: { 'CF-Connecting-IP': '2001:db8::1' } }), e);
  }
  assert.equal(last.status, 429);
  assert.equal((await worker.fetch(new Request(BASE + '/health', { headers: { 'CF-Connecting-IP': '2001:db8::2' } }), e)).status, 429,
    'the same /64');
  assert.equal((await worker.fetch(new Request(BASE + '/health', { headers: { 'CF-Connecting-IP': '2001:db8:0:1::1' } }), e)).status, 200,
    'another /64');
});

test('fleet page passwords are tried a limited number of times a minute per address (SR-18)', async () => {
  const e = env({ FLEET_TOKEN: 'a-long-random-fleet-password' });
  const tryPw = pw => worker.fetch(new Request(BASE + '/fleet', {
    headers: { Authorization: 'Basic ' + btoa('m:' + pw), 'CF-Connecting-IP': '198.51.100.20' } }), e);
  for (let i = 0; i < RATES.strict.limit; i++) assert.equal((await tryPw('guess' + i)).status, 401);
  assert.equal((await tryPw('a-long-random-fleet-password')).status, 429, 'even the right one, until the minute is up');
  clock += 61;
  assert.equal((await tryPw('a-long-random-fleet-password')).status, 200);
});

test('a Workers Rate Limiting binding is used when configured, and a failing one falls back', async () => {
  const keys = [];
  const binding = ok => ({ limit: async ({ key }) => { keys.push(key); return { success: ok }; } });
  const e = env({ RL_IP: binding(true), RL_STRICT: binding(true), RL_KEY: binding(false) });
  const u = await newKey();
  clock += 1;
  const r = await offer(e, u, { ip: '198.51.100.30' });
  assert.equal(r.status, 429, 'the binding said no');
  assert.deepEqual(keys, ['ip:198.51.100.30', 'strict:198.51.100.30', `key:${u.id}`]);
  const broken = { limit: async () => { throw new Error('binding down'); } };
  const e2 = env({ RL_IP: broken, RL_STRICT: broken, RL_KEY: broken });
  clock += 1;
  assert.equal((await offer(e2, u, { ip: '198.51.100.31' })).status, 200, 'counted in memory instead');
});

// ---- SR-03 / SR-05: minted keys ---------------------------------------------------

test('500 minted keys: one address gets nowhere, 500 addresses fill the fleet only for a month', async () => {
  const e = env({ NET_CACHE: { match: async () => undefined, put: async () => {}, delete: async () => true } });
  const real = await newKey();
  clock += 1000;
  assert.equal((await heartbeat(e, real)).status, 200);
  e.DB.raw.prepare('UPDATE units SET first_seen = first_seen - ?, reports = 40 WHERE id = ?').run(30 * 86400, real.id);

  // From one address: the per-address limit stops it long before the fleet fills.
  let through = 0;
  for (let i = 0; i < 500; i++) {
    if ((await heartbeat(e, await newKey(), { ip: '198.51.100.66' })).status === 200) through++;
  }
  assert.equal(through, RATES.strict.limit);

  // From 500 addresses: the fleet fills...
  const minted = [];
  for (let i = 0; minted.length + through + 1 < MAX_UNITS; i++) {
    const k = await newKey();
    assert.equal((await heartbeat(e, k, { ip: spread(i) })).status, 200);
    minted.push(k);
  }
  assert.equal((await heartbeat(e, await newKey(), { ip: spread(9000) })).status, 503, 'the fleet is full');
  // ...but every report kept is small, a young key keeps only a few, and the
  // real unit carries on.
  assert.ok(e.DB.raw.prepare('SELECT MAX(LENGTH(payload)) AS n FROM heartbeats').get().n < 400);
  clock += MIN_INTERVAL_S;
  assert.equal((await heartbeat(e, real, { ip: '192.168.1.23' })).status, 200, 'a real unit keeps reporting');
  // A minted key can't use the shared cache.
  const owner = await worker.fetch(await signed(minted[0], '', { path: '/v1/net/owner/a1b2c3', method: 'GET', ip: spread(1) }), e);
  assert.equal(owner.status, 403);

  // A month of silence later they hold no places, and the cleanup forgets them.
  clock += ACTIVE_UNIT_S;
  assert.equal((await heartbeat(e, real, { ip: '192.168.1.23' })).status, 200);
  const newcomer = await newKey();
  assert.equal((await heartbeat(e, newcomer, { ip: spread(9001) })).status, 200, 'a genuine new radar gets in');
  await worker.scheduled({}, e, { waitUntil() {} });
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM units'), 2);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM heartbeats WHERE unit NOT IN (?, ?)', real.id, newcomer.id), 0);
});

test('a stored report is the whitelisted copy, and a young unit keeps only a few', async () => {
  const e = env();
  const u = await newKey();
  clock += 1000;
  const fat = hb({ junk: 'x'.repeat(6000), thermal: { temp_c: 51.2, throttled: '0x0', extra: 'y'.repeat(500) },
                   visits: [null, { date: '2026-11-03', views: 4, unique: 2, note: '<b>' }], os: { pending: 0, kernel: '6.18.50' } });
  assert.equal((await worker.fetch(await signed(u, fat), e)).status, 200);
  const row = e.DB.raw.prepare('SELECT payload FROM units WHERE id = ?').get(u.id);
  const p = JSON.parse(row.payload);
  assert.ok(row.payload.length < HEARTBEAT_STORED_MAX);
  assert.equal(p.junk, undefined);
  assert.deepEqual(p.thermal, { temp_c: 51.2, throttled: '0x0' });
  assert.deepEqual(p.visits, [{ date: '2026-11-03', views: 4, unique: 2 }], 'holes and unknown fields dropped (SR-20)');
  assert.deepEqual(p.os, { pending: 0, kernel: '6.18.50' });
  for (let i = 0; i < 6; i++) {
    clock += MIN_INTERVAL_S;
    assert.equal((await worker.fetch(await signed(u, hb()), e)).status, 200);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM heartbeats WHERE unit = ?', u.id), HISTORY_YOUNG);
  assert.equal(e.DB.raw.prepare('SELECT reports FROM units WHERE id = ?').get(u.id).reports, 7);
  clock += YOUNG_UNIT_S;
  for (let i = 0; i < 5; i++) {
    clock += MIN_INTERVAL_S;
    await worker.fetch(await signed(u, hb()), e);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM heartbeats WHERE unit = ?', u.id), HISTORY_YOUNG + 5,
    'a week on, it keeps a month\'s');
  assert.ok(HISTORY_PER_UNIT > HISTORY_YOUNG + 5);
});

test('cleanHeartbeat keeps what the fleet pages read from a real report', () => {
  const real = {
    v: 1, version: '2026.10.30.1', serial: 2026103001, uptime_s: 86400,
    ota: { state: 'checked', held: 'ring 1 waits for ring 0 (soak)' },
    receiver: { age_s: 1, aircraft: 41, messages_per_min: 9000, signal_db: -12.3, noise_db: -30.1, restarts: 0 },
    display: { painted_age_s: 2, storm: { source: 'iem', fallbacks: 3, returns: 2, last_why: 'silent', last_error: 'fetch', last_asked: 12, last_fallback_age_s: 600 } },
    storage: { device: 'mmcblk0', gb_per_day: 0.81, rate_window_h: 6, lifetime_gb: 412.5, free_pct: 71.2 },
    rtc: { fitted: true, battery_mv: 3010, charging: false }, thermal: { temp_c: 55.1, throttled: '0x50000' },
    power: { undervoltage_24h: 0 }, ring: 0, memory_mb: { MemTotal: 3794, MemAvailable: 2101, Shmem: 210 },
    last_watchdog_reboot_age_s: null,
    os: { last_patch_age_s: 3600, pending: 0, pending_since: null, chromium: '154.0.1', kernel: '6.18.50', restart_waiting: false, trial: false, held_update: 'ok' },
    name: 'Test radar', visits: [{ date: '2026-11-03', views: 12, unique: 5 }],
  };
  assert.deepEqual(cleanHeartbeat(real), real);
});

test('a young pairing gets only a few urgent alerts an hour; a day on, the usual allowance', async () => {
  const sent = [];
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
  const e = env({
    APNS_KEY: `-----BEGIN PRIVATE KEY-----\n${der.match(/.{1,64}/g).join('\n')}\n-----END PRIVATE KEY-----\n`, // notsecret: made for this test
    APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
    APNS_FETCH: async url => { sent.push(url); return new Response(null, { status: 200 }); },
  });
  const unit = await newKey(), phone = await newKey();
  clock += 1000;
  await offer(e, unit);
  assert.equal((await pair(e, phone, unit)).status, 200);
  clock += 1;
  assert.equal((await worker.fetch(await signed(phone, JSON.stringify({ token: 'ab'.repeat(32), env: 'sandbox', kinds: ['emergency'] }),
    { path: '/v1/phone/register', as: 'X-FR-Phone' }), e)).status, 200);
  const emergency = async i => {
    clock += 6;
    return worker.fetch(await signed(unit, JSON.stringify({ v: 1, events: [{ kind: 'emergency', ts: clock, hex: (0x400000 + i).toString(16), squawk: '7700' }] }),
      { path: '/v1/events' }), e);
  };
  for (let i = 0; i < 20; i++) assert.equal((await emergency(i)).status, 200);
  assert.equal(sent.length, YOUNG_PAIRING_URGENT_PER_HOUR);
  clock += YOUNG_PAIRING_S;
  sent.length = 0;
  for (let i = 0; i < PUSHES_PER_HOUR_HARD + 5; i++) await emergency(100 + i);
  assert.equal(sent.length, PUSHES_PER_HOUR_HARD, 'an established pairing: emergencies up to the hard cap');
});

test('a dead token is forgotten only if it is still the one on file (SR-21)', async () => {
  let e;
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
  const fresh = 'cd'.repeat(32);
  e = env({
    APNS_KEY: `-----BEGIN PRIVATE KEY-----\n${der.match(/.{1,64}/g).join('\n')}\n-----END PRIVATE KEY-----\n`, // notsecret: made for this test
    APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
    APNS_FETCH: async () => {
      // The phone re-registers with a new token while Apple is answering.
      e.DB.raw.prepare('UPDATE phones SET token = ?').run(fresh);
      return new Response(JSON.stringify({ reason: 'Unregistered' }), { status: 410 });
    },
  });
  const unit = await newKey(), phone = await newKey();
  clock += 1000;
  await offer(e, unit);
  await pair(e, phone, unit);
  clock += 1;
  await worker.fetch(await signed(phone, JSON.stringify({ token: 'ab'.repeat(32), env: 'sandbox' }), { path: '/v1/phone/register', as: 'X-FR-Phone' }), e);
  clock += 1;
  await worker.fetch(await signed(unit, JSON.stringify({ v: 1, events: [{ kind: 'test', ts: clock }] }), { path: '/v1/events' }), e);
  assert.equal(e.DB.raw.prepare('SELECT token FROM phones').get().token, fresh);
});

// ---- SR-03 / SR-17: pairing offers ------------------------------------------------

test('offer flooding: a few per network, the newest 500 in all, and real radars still pair', async () => {
  const e = env();
  clock += 1000;
  let open = 0;
  for (let i = 0; i < 20; i++) {
    clock += 1;
    const r = await offer(e, await newKey(), { ip: ip4(i) });
    if (r.status === 200) open++; else assert.equal(r.status, 429);
  }
  assert.equal(open, MAX_OFFERS_PER_NET, 'one /24 holds only a few open codes');
  // The same for an IPv6 /48, whatever the rest of the address.
  open = 0;
  for (let i = 0; i < 12; i++) {
    clock += 1;
    if ((await offer(e, await newKey(), { ip: `2001:db8:42:${i.toString(16)}::${i + 1}` })).status === 200) open++;
  }
  assert.equal(open, MAX_OFFERS_PER_NET);

  // Many networks: the table keeps the newest MAX_OPEN_OFFERS, so a real
  // radar's fresh code always goes in, and the flood pushes out its own.
  for (let i = 0; i < MAX_OPEN_OFFERS + 50; i++) {
    resetLocalLimits();
    assert.equal((await offer(e, await newKey(), { ip: spread(i), code: `flood-code-${i}-xxxxxxxx` })).status, 200);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), MAX_OPEN_OFFERS);
  const unit = await newKey(), phone = await newKey();
  clock += 1;
  assert.equal((await offer(e, unit, { ip: '192.168.1.23' })).status, 200);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), MAX_OPEN_OFFERS);
  clock += 1;
  assert.equal((await pair(e, phone, unit)).status, 200, 'and its phone pairs');
  // No address is kept, only a short fingerprint of the network block.
  const nets = e.DB.raw.prepare('SELECT DISTINCT net FROM pairing_offers').all().map(r => r.net);
  assert.ok(nets.every(n => n === null || /^[0-9a-f]{16}$/.test(n)));
});

test('a stranger cannot void a radar\'s open code with wrong guesses (SR-17)', async () => {
  const e = env();
  const unit = await newKey(), owner = await newKey();
  clock += 1000;
  assert.equal((await offer(e, unit)).status, 200);
  for (let i = 0; i < 50; i++) {
    clock += 1;
    const r = await pair(e, await newKey(), unit, `wrong-guess-${i}-0123456789`, { ip: spread(i) });
    assert.equal(r.status, 404);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), 1, 'the code is still open');
  assert.equal(e.DB.raw.prepare('SELECT attempts FROM pairing_offers').get().attempts, 0, 'and guesses wrote nothing');
  clock += 1;
  assert.equal((await pair(e, owner, unit)).status, 200, 'the owner\'s phone pairs');
});

// ---- SR-19: bodies --------------------------------------------------------------

function streamOf(bytes, chunk = 1024) {
  let at = 0, pulled = 0;
  const s = new ReadableStream({
    pull(c) {
      pulled++;
      if (at >= bytes.length) { c.close(); return; }
      c.enqueue(bytes.slice(at, at + chunk));
      at += chunk;
    },
  }, { highWaterMark: 0 });
  s.pulled = () => pulled;
  return s;
}

test('an oversized body is refused however it is sent, and read no further than the limit', async () => {
  const e = env();
  const u = await newKey();
  clock += 1000;
  const big = new TextEncoder().encode(JSON.stringify({ pad: 'x'.repeat(100_000) }));
  const signedReq = await signed(u, '{}', { path: '/v1/unit/pairing' });
  const body = streamOf(big);
  const chunked = new Request(BASE + '/v1/unit/pairing', { method: 'POST', headers: signedReq.headers, body, duplex: 'half' });
  assert.equal(chunked.headers.get('Content-Length'), null);
  assert.equal((await worker.fetch(chunked, e)).status, 413);
  assert.ok(body.pulled() < 20, `read ${body.pulled()} chunks of a 100 KB body before refusing`);

  const said = new Request(BASE + '/v1/heartbeat', { method: 'POST', headers: { ...Object.fromEntries(signedReq.headers), 'Content-Length': '999999' }, body: '{}' });
  assert.equal((await worker.fetch(said, e)).status, 413);
});

test('a disc handed up is read no further than its limit', async () => {
  const e = env({ NET_CACHE: { match: async () => undefined, put: async () => {}, delete: async () => true } });
  const u = await newKey();
  clock += 1000;
  const c = latticeCentre(35.8776, -78.7875);
  const path = `/v1/net/disc/${c.lat}/${c.lon}`;
  const head = await signed(u, '{}', { path, method: 'PUT' });
  const body = streamOf(new Uint8Array(4 * 1024 * 1024).fill(32), 64 * 1024);
  const r = await worker.fetch(new Request(BASE + path, { method: 'PUT', headers: head.headers, body, duplex: 'half' }), e);
  assert.equal(r.status, 413);
  assert.ok(body.pulled() <= 50 + 2);
});

test('signing headers that can never verify are refused before the body is read', async () => {
  const e = env();
  for (const [path, method] of [['/v1/heartbeat', 'POST'], ['/v1/events', 'POST'], ['/v1/unit/pairing', 'POST']]) {
    const body = streamOf(new Uint8Array(4096));
    const bad = new Request(BASE + path, { method, body, duplex: 'half',
      headers: { 'X-FR-Unit': 'not-a-key', 'X-FR-Time': String(clock), 'X-FR-Sig': 'x' } });
    assert.equal((await worker.fetch(bad, e)).status, 401, path);
    assert.equal(body.pulled(), 0, `${path}: nothing read`);
    const stale = new Request(BASE + path, { method, body: streamOf(new Uint8Array(10)), duplex: 'half',
      headers: { 'X-FR-Unit': 'A'.repeat(43), 'X-FR-Time': String(clock - 3600), 'X-FR-Sig': 'A'.repeat(86) } });
    assert.equal((await worker.fetch(stale, e)).status, 401, `${path}: stale`);
  }
});

// ---- SR-22: the daily cleanup ----------------------------------------------------

test('the daily cleanup keeps every promise and every real radar', async () => {
  const e = env();
  const db = e.DB.raw, now = clock += 1000;
  const old = now - ACTIVE_UNIT_S - 1;
  const ins = db.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts, name, reports) VALUES (?, ?, ?, 0, ?, 1)');
  ins.run('minted', old, old, null);
  ins.run('named', old, old, 'Test radar');
  ins.run('in-fleet', old, old, null);
  ins.run('paired', old, old, null);
  ins.run('recent', now - 86400, now - 3600, null);
  db.prepare("INSERT INTO fleet_members (unit, fleet, joined) VALUES ('in-fleet', 'f', 0)").run();
  db.prepare("INSERT INTO pairings (unit, phone, name, created) VALUES ('paired', 'phone-a', NULL, 0)").run();
  for (const u of ['minted', 'named', 'recent']) {
    db.prepare('INSERT INTO heartbeats (unit, ts, payload) VALUES (?, ?, ?)').run(u, now - 3600, '{}');
    db.prepare('INSERT INTO heartbeats (unit, ts, payload) VALUES (?, ?, ?)').run(u, old, '{}');
  }
  db.prepare("INSERT INTO events (unit, ts, received, kind, payload) VALUES ('silent', 0, ?, 'test', '{}')").run(now - EVENT_RETENTION_S - 1);
  db.prepare("INSERT INTO events (unit, ts, received, kind, payload) VALUES ('paired', 0, ?, 'test', '{}')").run(now - 60);
  db.prepare('INSERT INTO replay_guard (sig, expires) VALUES (?, ?), (?, ?)').run('old', now - 1, 'fresh', now + 100);
  db.prepare('INSERT INTO pairing_offers (unit, secret_hash, expires) VALUES (?, ?, ?), (?, ?, ?)').run('a', '0'.repeat(64), now - 1, 'b', '0'.repeat(64), now + 100);
  db.prepare('INSERT INTO event_senders (unit, last_ts, window_start, window_count) VALUES (?, ?, 0, 0), (?, ?, 0, 0)').run('gone', old, 'paired', now - 60);
  db.prepare("INSERT INTO phones (id, token, env, kinds, updated) VALUES ('phone-a', 't', 'sandbox', '[]', 0), ('phone-b', 't', 'sandbox', '[]', 0)").run();
  db.prepare("INSERT INTO phone_locations (phone, unit, blob, updated) VALUES ('phone-a', 'paired', 'x', ?)").run(now - 7 * 3600);
  db.prepare("INSERT INTO live_activities (phone, unit, hex, token, created) VALUES ('phone-a', 'paired', 'abc123', 't', ?)").run(now - 7200);
  db.prepare("INSERT INTO unit_box_keys (unit, key, sig, updated) VALUES ('paired', 'k', 's', 0)").run();

  await worker.scheduled({ cron: '17 4 * * *' }, e, { waitUntil() {} });
  const ids = t => db.prepare(`SELECT * FROM ${t}`).all();
  assert.deepEqual(ids('units').map(u => u.id).sort(), ['in-fleet', 'named', 'paired', 'recent']);
  assert.deepEqual(ids('heartbeats').map(h => `${h.unit}@${h.ts === old ? 'old' : 'new'}`).sort(), ['named@new', 'recent@new']);
  assert.deepEqual(ids('events').map(x => x.unit), ['paired']);
  assert.deepEqual(ids('replay_guard').map(x => x.sig), ['fresh']);
  assert.deepEqual(ids('pairing_offers').map(x => x.unit), ['b']);
  assert.deepEqual(ids('event_senders').map(x => x.unit), ['paired']);
  assert.deepEqual(ids('phones').map(x => x.id), ['phone-a'], 'a phone paired with nothing is forgotten');
  assert.deepEqual(ids('pairings').map(x => x.unit), ['paired'], 'pairings are never touched');
  assert.equal(ids('phone_locations').length, 1, 'a phone that has not moved for 7 hours is still where it was');
  db.prepare('UPDATE phone_locations SET updated = ?').run(now - 8 * 86400);
  await worker.scheduled({ cron: '17 4 * * *' }, e, { waitUntil() {} });
  assert.equal(ids('phone_locations').length, 0, 'after a week it is gone');
  assert.equal(ids('live_activities').length, 0);
  assert.equal(ids('unit_box_keys').length, 1, 'box keys are kept');
});

// ---- the cache: aged membership (SR-03), discs (SR-14), near (SR-52) ----

test('the shared cache serves a radar only after two days of reports, and its phones with it', async () => {
  const cache = new Map();
  const e = env({
    NET_CACHE: { match: async k => cache.get(String(k)), put: async (k, r) => { cache.set(String(k), r); }, delete: async k => cache.delete(String(k)) },
    NET_FETCH: async () => new Response('{"response":"unknown aircraft"}', { status: 404 }),
  });
  const u = await newKey(), phone = await newKey();
  // Asked through owners (routes are retired, #118); a member's ask reaches
  // adsbdb, which knows nothing of this aircraft.
  const asks = (who, as = 'X-FR-Unit') => signed(who, '', { path: '/v1/net/owner/a1b2c3', method: 'GET', as }).then(r => worker.fetch(r, e));
  clock += 1000;
  assert.equal((await heartbeat(e, u)).status, 200);
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(u.id, phone.id, clock);
  assert.equal((await asks(u)).status, 403, 'one report is not enough');
  assert.equal((await asks(phone, 'X-FR-Phone')).status, 403, 'nor is a pairing with such a radar');
  for (let i = 0; i < 8; i++) {
    clock += 6 * 3600;
    assert.equal((await heartbeat(e, u)).status, 200);
  }
  assert.equal((await asks(u)).status, 404, 'two days of reports');
  assert.equal((await asks(phone, 'X-FR-Phone')).status, 404);
});

test('a disc handed up keeps aircraft fields only in their real form (SR-14)', () => {
  const c = latticeCentre(35.8776, -78.7875);
  const real = { ac: [{ hex: 'a1b2c3', flight: 'DAL123  ', r: 'N123AB', t: 'B738', squawk: '1200', lat: 36, lon: -79,
    alt_baro: 35000, gs: 450.2, nav_modes: ['autopilot', 'vnav'], lastPosition: { lat: 36, lon: -79, seen_pos: 3 } },
    { hex: '~2d0f11', alt_baro: 'ground', lat: 35.9, lon: -78.8 }], total: 2, now: 1 };
  const buf = new TextEncoder().encode(JSON.stringify(real));
  assert.equal(checkedDisc(buf, c), buf, 'adsb.lol\'s own answer passes through untouched');
  const evil = { ac: [
    { hex: 'a1b2c3', flight: '<script>', r: 'N123AB', t: 'Boeing 737 with a long story', squawk: '7700 MAYDAY', lat: 36, lon: -79, alt_baro: 1e300, desc: 'z'.repeat(500), ctl: 'a b' },
    { hex: 'not-hex', lat: 36, lon: -79 },
    { hex: 'c0ffee', lat: 36, lon: -79, deep: { a: { b: { c: 1 } } } },
  ], total: 3 };
  const out = JSON.parse(checkedDisc(new TextEncoder().encode(JSON.stringify(evil)), c));
  assert.deepEqual(out.ac, [{ hex: 'a1b2c3', r: 'N123AB', lat: 36, lon: -79 }, { hex: 'c0ffee', lat: 36, lon: -79 }]);
  assert.equal(out.total, 2);
  assert.equal(checkedDisc(new TextEncoder().encode('{"ac":[{"hex":"a1b2c3","lat":-30,"lon":100}]}'), c), null, 'still: positions outside the disc');
});

test('a phone\'s view is a multiple of 0.05 degrees (SR-52)', () => {
  assert.deepEqual(nearOf('35.85,-78.80,40'), { lat: 35.85, lon: -78.8, nm: 40 });
  assert.deepEqual(nearOf('36,-79,40'), { lat: 36, lon: -79, nm: 40 });
  assert.equal(nearOf('35.87,-78.80,40'), false);
  assert.equal(nearOf('35.85,-78.79,40'), false);
});

// ---- SR-50: one spelling per signature and id ------------------------------------

test('a signature or id spelled any way but the canonical one is refused', async () => {
  const e = env();
  const u = await newKey();
  clock += 1000;
  const req = await signed(u, hb());
  const sig = req.headers.get('X-FR-Sig');
  // The last character of an 86-character signature carries 4 unused bits.
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_';
  const last = alphabet.indexOf(sig.at(-1));
  const twin = sig.slice(0, -1) + alphabet[last ^ 1];
  assert.equal(b64urlDecode(twin), null);
  const forged = new Request(req.url, { method: 'POST', headers: { ...Object.fromEntries(req.headers), 'X-FR-Sig': twin }, body: hb() });
  assert.equal((await worker.fetch(forged, e)).status, 401);
  const idLast = alphabet.indexOf(u.id.at(-1));
  assert.equal(b64urlDecode(u.id.slice(0, -1) + alphabet[idLast ^ 1]), null);
  assert.equal((await worker.fetch(req, e)).status, 200, 'the canonical one is fine');
});

// ---- addresses ------------------------------------------------------------------

test('network blocks: /24 for IPv4, /48 for IPv6', () => {
  assert.equal(netBlock('192.168.1.23'), '192.168.1.0/24');
  assert.equal(netBlock('2001:db8:42:1::5'), '2001:db8:42::/48');
  assert.equal(netBlock('2001:0db8:0042:ffff:1:2:3:4'), '2001:db8:42::/48');
  assert.equal(netBlock('2001:db8::1'), '2001:db8:0::/48');
  assert.equal(netBlock('::1'), '0:0:0::/48');
  assert.equal(netBlock('999.1.1.1'), null);
  assert.equal(netBlock('nonsense'), null);
  assert.equal(netBlock(null), null);
});

// ---- the migration --------------------------------------------------------------

test('the migration adds what the new code needs to an existing database, losing nothing', () => {
  const db = new DatabaseSync(':memory:');
  // The two tables it changes, as an older database has them.
  db.exec(`CREATE TABLE units (id TEXT PRIMARY KEY, name TEXT, first_seen INTEGER NOT NULL, last_seen INTEGER NOT NULL,
             last_ts INTEGER NOT NULL, version TEXT, payload TEXT);
           CREATE TABLE heartbeats (unit TEXT NOT NULL, ts INTEGER NOT NULL, payload TEXT NOT NULL);
           CREATE TABLE pairing_offers (unit TEXT PRIMARY KEY, secret_hash TEXT NOT NULL, expires INTEGER NOT NULL, attempts INTEGER NOT NULL DEFAULT 0);
           CREATE TABLE events (unit TEXT NOT NULL, ts INTEGER NOT NULL, received INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL);`);
  const now = Math.floor(Date.now() / 1000);
  const real = Math.floor(new Date().getTime() / 1000);   // strftime('now') is the real clock, not the test's
  db.prepare("INSERT INTO units VALUES ('radar-1', 'Test radar', ?, ?, ?, '2026.10.30.1', '{}')").run(real - 60 * 86400, real, now);
  db.prepare("INSERT INTO units VALUES ('young', NULL, ?, ?, ?, NULL, '{}')").run(real - 86400, real, now);
  for (let i = 0; i < 3; i++) db.prepare("INSERT INTO heartbeats VALUES ('young', ?, '{}')").run(i);
  db.prepare("INSERT INTO pairing_offers VALUES ('radar-1', ?, ?, 0)").run('0'.repeat(64), now + 600);
  db.exec(readFileSync(MIGRATION, 'utf8'));
  const units = db.prepare('SELECT id, name, reports FROM units ORDER BY id').all().map(r => ({ ...r }));
  assert.deepEqual(units, [{ id: 'radar-1', name: 'Test radar', reports: 4 }, { id: 'young', name: null, reports: 3 }]);
  assert.deepEqual({ ...db.prepare('SELECT unit, net FROM pairing_offers').get() }, { unit: 'radar-1', net: null });
  // And the result has every column the fresh schema has.
  const fresh = new DatabaseSync(':memory:');
  fresh.exec(readFileSync(SCHEMA, 'utf8'));
  for (const t of ['units', 'pairing_offers']) {
    const cols = d => d.prepare(`PRAGMA table_info(${t})`).all().map(c => c.name).sort();
    assert.deepEqual(cols(db), cols(fresh), t);
  }
});

test('the second migration adds the budget table and the pairings\' counters, losing nothing', () => {
  const db = new DatabaseSync(':memory:');
  db.exec(`CREATE TABLE pairings (unit TEXT NOT NULL, phone TEXT NOT NULL, name TEXT, created INTEGER NOT NULL, PRIMARY KEY (unit, phone));`);
  db.prepare("INSERT INTO pairings VALUES ('radar-1', 'phone-a', 'Test iPhone', 5)").run();
  db.exec(readFileSync(MIGRATION2, 'utf8'));
  assert.deepEqual({ ...db.prepare('SELECT * FROM pairings').get() },
    { unit: 'radar-1', phone: 'phone-a', name: 'Test iPhone', created: 5, urgent_start: 0, urgent_count: 0 });
  const fresh = new DatabaseSync(':memory:');
  fresh.exec(readFileSync(SCHEMA, 'utf8'));
  for (const t of ['pairings', 'write_budget']) {
    const cols = d => d.prepare(`PRAGMA table_info(${t})`).all().map(c => c.name).sort();
    assert.deepEqual(cols(db), cols(fresh), t);
  }
  assert.throws(() => db.exec(readFileSync(MIGRATION2, 'utf8')), /duplicate column/, 'a second run changes nothing');
});

// ---- the 2026-11-04 re-review -----------------------------------------------------

const settle = (e, u, { age = 3 * 86400, reports = 12 } = {}) => {
  e.DB.raw.prepare(`INSERT INTO units (id, first_seen, last_seen, last_ts, reports) VALUES (?1, ?2, ?3, 0, ?4)
    ON CONFLICT(id) DO UPDATE SET first_seen = ?2, reports = ?4`).run(u.id, clock - age, clock, reports);
};
const leaveFrom = async (e, unit, ip) => worker.fetch(await signed(await newKey(), JSON.stringify({ unit: unit.id }),
  { path: '/v1/phone/unpair', as: 'X-FR-Phone', ip }), e);

test('IPv6: rotating addresses inside one /64 is one address, and a /48 has a limit of its own', async () => {
  const e = env();
  const unit = await newKey();
  assert.equal(addressKey('2001:db8:1:2::1'), '2001:db8:1:2::/64');
  assert.equal(addressKey('2001:0db8:0001:0002:ffff:1:2:3'), '2001:db8:1:2::/64');
  assert.equal(addressKey('198.51.100.7'), '198.51.100.7');
  let ok = 0, first429 = null;
  for (let i = 1; i <= 300; i++) {
    const r = await leaveFrom(e, unit, `2001:db8:1:2::${i.toString(16)}`);
    if (r.status === 200) ok++; else if (first429 === null) first429 = i;
  }
  assert.equal(ok, RATES.strict.limit, 'one /64, however many addresses: the strict limit');
  assert.equal(first429, RATES.strict.limit + 1);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), 0);

  // A different /64 in each request, all in one /48.
  resetLocalLimits();
  ok = 0;
  for (let i = 0; i < RATES.net.limit + 20; i++) {
    if ((await leaveFrom(e, unit, `2001:db8:5:${i.toString(16)}::1`)).status === 200) ok++;
  }
  assert.equal(ok, RATES.net.limit, 'one /48: its own, looser limit');
  assert.equal((await leaveFrom(e, unit, '2001:db8:6::1')).status, 200, 'another /48 is not affected');
});

test('the in-memory limiter makes room without forgetting who is being limited', async () => {
  const which = 'strict';
  for (let i = 0; i < RATES[which].limit; i++) assert.ok(await allow({}, which, 'victim'));
  assert.equal(await allow({}, which, 'victim'), false);
  for (let i = 0; i < LOCAL_MAX_KEYS + 500; i++) await allow({}, which, `flood-${i}`);
  assert.ok(localSize(which) <= LOCAL_MAX_KEYS);
  // The flood pushed out the oldest; the victim, the oldest of all, may be
  // forgotten only once its minute is up -- so check a key counted late.
  const late = `flood-${LOCAL_MAX_KEYS + 499}`;
  for (let i = 1; i < RATES[which].limit; i++) await allow({}, which, late);
  assert.equal(await allow({}, which, late), false, 'a fresh flood of new keys does not reset a busy one');
  clock += 61;
  for (let i = 0; i < 10; i++) await allow({}, which, `after-${i}`);
  assert.ok(await allow({}, which, late), 'a minute later it may again');
});

async function boxKeyReq(u, ip) {
  const kp = await crypto.subtle.generateKey({ name: 'X25519' }, true, ['deriveBits']);
  const key = b64url(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey)));
  const sig = b64url(new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, u.key, new TextEncoder().encode(BOX_KEY_CONTEXT + key))));
  return signed(u, JSON.stringify({ key, sig }), { path: '/v1/unit/boxkey', ip });
}

test('a day\'s writes from new keys are budgeted per address, and a settled radar is not', async () => {
  const e = env();
  clock += 1000;
  const real = await newKey();
  settle(e, real);
  let ok = 0, refused = 0;
  for (let i = 0; i < NEW_KEY_BUDGET.addr + 50; i++) {
    if (i % 50 === 49) clock += 61;                 // stay under the per-minute limit
    const r = await worker.fetch(await boxKeyReq(await newKey(), '198.51.100.40'), e);
    if (r.status === 200) ok++;
    else { assert.equal(r.status, 429); assert.match((await r.json()).error, /today/); refused++; }
  }
  assert.equal(ok, NEW_KEY_BUDGET.addr);
  assert.equal(refused, 50);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM unit_box_keys'), NEW_KEY_BUDGET.addr, 'nothing written once over');
  const replays = count(e, 'SELECT COUNT(*) AS n FROM replay_guard');
  clock += 61;
  assert.equal((await worker.fetch(await boxKeyReq(await newKey(), '198.51.100.40'), e)).status, 429);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), replays, 'not even a replay record');
  // A settled radar on the same address carries on; so does a new key elsewhere.
  assert.equal((await worker.fetch(await boxKeyReq(real, '198.51.100.40'), e)).status, 200);
  clock += 10 * 60;
  assert.equal((await heartbeat(e, real, { ip: '198.51.100.40' })).status, 200);
  assert.equal((await worker.fetch(await boxKeyReq(await newKey(), '198.51.100.41'), e)).status, 200);
  // Only fingerprints are kept, and only for the day.
  assert.ok(e.DB.raw.prepare('SELECT tag FROM write_budget').all().every(r => /^[0-9a-f]{16}$/.test(r.tag)));
  clock += 86400;
  assert.equal((await worker.fetch(await boxKeyReq(await newKey(), '198.51.100.40'), e)).status, 200, 'the next day');
  await worker.scheduled({}, e, { waitUntil() {} });
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM write_budget'), 1, 'yesterday\'s counts are deleted');
});

test('taking a code back says whether it was still there, and takes that one alone', async () => {
  const e = env(), u = await newKey();
  clock += 1000;
  const back = async body => (await worker.fetch(await signed(u, JSON.stringify(body), { path: '/v1/unit/pairing/cancel' }), e)).json();
  const hash = await secretHash(CODE);
  assert.equal((await offer(e, u)).status, 200);
  clock += 1;
  assert.deepEqual(await back({ secret_hash: 'ab'.repeat(32) }), { ok: true }, 'another code is open: it stays');
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), 1);
  clock += 3600;
  assert.deepEqual(await back({ secret_hash: hash }), { ok: true, unused: true }, 'also one that ran out');
  clock += 1;
  assert.deepEqual(await back({ secret_hash: hash }), { ok: true });
  assert.equal((await offer(e, u)).status, 200);
  clock += 1;
  assert.equal((await pair(e, await newKey(), u)).status, 200);
  clock += 1;
  assert.deepEqual(await back({ secret_hash: hash }), { ok: true }, 'a used one is not called unused');
  assert.equal((await offer(e, u)).status, 200);
  clock += 1;
  assert.deepEqual(await back({}), { ok: true, unused: true }, 'an older radar takes back whatever is open');
});

test('IPv6: the daily budget is per /64 and per /48', async () => {
  const e = env();
  clock += 1000;
  let ok = 0;
  // Every request from a new /64 of one /48, a minute apart in tens.
  for (let i = 0; i < NEW_KEY_BUDGET.net + 20; i++) {
    if (i % 10 === 9) { clock += 61; resetLocalLimits(); }
    if ((await worker.fetch(await boxKeyReq(await newKey(), `2001:db8:9:${i.toString(16)}::1`), e)).status === 200) ok++;
  }
  assert.equal(ok, NEW_KEY_BUDGET.net);
  assert.equal((await worker.fetch(await boxKeyReq(await newKey(), '2001:db8:a::1'), e)).status, 200);
});

test('a new household fits its first day in the budget', async () => {
  const e = env();
  clock += 1000;
  const ip = '192.168.1.23';
  const unit = await newKey(), phone = await newKey();
  for (let i = 0; i < 12; i++) { clock += MIN_INTERVAL_S; assert.equal((await heartbeat(e, unit, { ip })).status, 200); }
  for (let i = 0; i < 5; i++) { clock += 1; assert.equal((await offer(e, unit, { ip })).status, 200); }
  clock += 1;
  assert.equal((await pair(e, phone, unit, CODE, { ip })).status, 200);
  clock += 1;
  assert.equal((await worker.fetch(await signed(phone, JSON.stringify({ token: 'ab'.repeat(32), env: 'sandbox' }),
    { path: '/v1/phone/register', as: 'X-FR-Phone', ip }), e)).status, 200);
  clock += 1;
  assert.equal((await worker.fetch(await boxKeyReq(unit, ip), e)).status, 200);
  for (let i = 0; i < 60; i++) {
    clock += 30;
    const ev = { v: 1, events: [{ kind: 'test', ts: clock }] };
    assert.equal((await worker.fetch(await signed(unit, JSON.stringify(ev), { path: '/v1/events', ip }), e)).status, 200);
  }
  assert.ok(e.DB.raw.prepare('SELECT MAX(n) AS n FROM write_budget').get().n < NEW_KEY_BUDGET.addr / 2);
});

test('event batches from several radars behind one address are not held to the strict limit', async () => {
  const e = env();
  clock += 1000;
  const radars = [await newKey(), await newKey(), await newKey()];
  let ok = 0;
  for (let i = 0; i < 25; i++) {
    clock += 1;
    for (const u of radars) {
      const r = await worker.fetch(await signed(u, JSON.stringify({ v: 1, events: [{ kind: 'test', ts: clock }] }),
        { path: '/v1/events', ip: '198.51.100.50' }), e);
      if (r.status === 200) ok++;
    }
  }
  assert.ok(ok > RATES.strict.limit, `${ok} batches`);
});

test('a flood of minted offers cannot push out a settled radar\'s open code', async () => {
  const e = env();
  clock += 1000;
  const settled = await newKey(), viaPairing = await newKey(), oldPhone = await newKey();
  settle(e, settled);
  // A radar with health reports off, settled by a pairing older than a day.
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(viaPairing.id, oldPhone.id, clock - 2 * 86400);
  assert.equal((await offer(e, settled, { ip: '192.168.1.23' })).status, 200);
  assert.equal((await offer(e, viaPairing, { ip: '192.168.1.23', code: 'second-radar-code-0000001' })).status, 200);
  // 500 minted keys, 8 from each of 63 different /24s, one request per address.
  for (let i = 0; i < MAX_OPEN_OFFERS + 4; i++) {
    clock += 1;
    const ip = `203.0.${Math.floor(i / 8)}.${i % 8 + 1}`;
    assert.equal((await offer(e, await newKey(), { ip, code: `flood-code-${i}-xxxxxxxx` })).status, 200);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers WHERE unit IN (?, ?)', settled.id, viaPairing.id), 2,
    'both settled radars\' codes are still open');
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), MAX_OPEN_OFFERS + 2);
  clock += 1;
  assert.equal((await pair(e, await newKey(), settled)).status, 200, 'and their phones pair');
  clock += 1;
  assert.equal((await pair(e, await newKey(), viaPairing, 'second-radar-code-0000001')).status, 200);
});

test('wrong guesses and no-op requests write nothing, not even a replay record', async () => {
  const e = env();
  clock += 1000;
  const unit = await newKey();
  assert.equal((await offer(e, unit)).status, 200);
  const before = count(e, 'SELECT COUNT(*) AS n FROM replay_guard');
  for (let i = 0; i < 20; i++) {
    clock += 1;
    assert.equal((await pair(e, await newKey(), unit, `wrong-guess-${i}-0123456789`)).status, 404);
    assert.equal((await leaveFrom(e, unit)).status, 200);
    assert.equal((await worker.fetch(await signed(await newKey(), '{}', { path: '/v1/unit/pairing/cancel' }), e)).status, 200);
    assert.equal((await worker.fetch(await signed(await newKey(), JSON.stringify({ all: true }), { path: '/v1/unit/unpair' }), e)).status, 200);
    const reg = await worker.fetch(await signed(await newKey(), JSON.stringify({ token: 'ab'.repeat(32), env: 'sandbox' }),
      { path: '/v1/phone/register', as: 'X-FR-Phone' }), e);
    assert.equal(reg.status, 403);
  }
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM replay_guard'), before);
  // The radar can still cancel its own code, once.
  clock += 1;
  const req = await signed(unit, '{}', { path: '/v1/unit/pairing/cancel' });
  assert.equal((await worker.fetch(req.clone(), e)).status, 200);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), 0);
});

test('the cleanup forgets minted box keys and minted pairs, and keeps real ones', async () => {
  const e = env();
  const db = e.DB.raw;
  clock += 1000;
  // 60 box keys from minted keys that never reported or paired.
  for (let i = 0; i < 60; i++) {
    clock += 1;
    assert.equal((await worker.fetch(await boxKeyReq(await newKey(), spread(i)), e)).status, 200);
  }
  // A minted phone paired with 5 minted (self-offered) units.
  const mintedPhone = await newKey();
  for (let i = 0; i < 5; i++) {
    const u = await newKey();
    clock += 1;
    await offer(e, u, { ip: spread(100 + i) });
    clock += 1;
    assert.equal((await pair(e, mintedPhone, u, CODE, { ip: spread(100 + i) })).status, 200);
  }
  // A real radar with health reports off and its phone: it republishes its
  // box key every day.
  const real = await newKey(), phone = await newKey();
  clock += 1;
  await offer(e, real, { ip: '192.168.1.23' });
  clock += 1;
  assert.equal((await pair(e, phone, real, CODE, { ip: '192.168.1.23' })).status, 200);
  for (let d = 0; d < 400; d += 1) {
    clock += 86400;
    if (d % 7 === 0) await worker.fetch(await boxKeyReq(real, '192.168.1.23'), e);
    if (d === 40) {
      await worker.scheduled({}, e, { waitUntil() {} });
      assert.equal(count(e, 'SELECT COUNT(*) AS n FROM unit_box_keys'), 1, 'minted box keys gone after a month');
    }
  }
  await worker.scheduled({}, e, { waitUntil() {} });
  assert.deepEqual(db.prepare('SELECT unit, phone FROM pairings').all().map(r => ({ ...r })), [{ unit: real.id, phone: phone.id }],
    'the minted pairs are forgotten; the real one stays');
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM unit_box_keys'), 1);
  assert.ok(PAIRING_IDLE_S < 400 * 86400);
});

test('a young pairing\'s emergencies are its own allowance, not used up by another radar\'s pushes', async () => {
  const sent = [];
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
  const e = env({
    APNS_KEY: `-----BEGIN PRIVATE KEY-----\n${der.match(/.{1,64}/g).join('\n')}\n-----END PRIVATE KEY-----\n`, // notsecret: made for this test
    APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
    APNS_FETCH: async url => { sent.push(url); return new Response(null, { status: 200 }); },
  });
  const busy = await newKey(), fresh = await newKey(), phone = await newKey();
  clock += 1000;
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(busy.id, phone.id, clock - 10 * 86400);
  clock += 1;
  assert.equal((await worker.fetch(await signed(phone, JSON.stringify({ token: 'ab'.repeat(32), env: 'sandbox', kinds: ['emergency', 'helicopter'] }),
    { path: '/v1/phone/register', as: 'X-FR-Phone' }), e)).status, 200);
  const send = async (u, kind, i) => {
    clock += 6;
    const ev = kind === 'emergency' ? { kind, ts: clock, hex: (0x400000 + i).toString(16), squawk: '7700' }
                                    : { kind, ts: clock, hex: (0x500000 + i).toString(16), dist_nm: 1 };
    return worker.fetch(await signed(u, JSON.stringify({ v: 1, events: [ev] }), { path: '/v1/events' }), e);
  };
  for (let i = 0; i < 10; i++) await send(busy, 'emergency', i);
  assert.equal(sent.length, 10, 'the older radar\'s pushes this hour');
  // A second, real radar paired today.
  await offer(e, fresh);
  clock += 1;
  assert.equal((await pair(e, phone, fresh)).status, 200);
  sent.length = 0;
  for (let i = 0; i < 8; i++) assert.equal((await send(fresh, 'emergency', 100 + i)).status, 200);
  assert.equal(sent.length, YOUNG_PAIRING_URGENT_PER_HOUR, 'its own five, though the phone had ten already');
  clock += 3600;
  sent.length = 0;
  for (let i = 0; i < 8; i++) await send(fresh, 'emergency', 200 + i);
  assert.equal(sent.length, YOUNG_PAIRING_URGENT_PER_HOUR, 'five more the next hour');
});

test('500 minted keys from one /64, each from a new address, get only the strict limit through', async () => {
  const e = env();
  clock += 1000;
  let through = 0;
  for (let i = 0; i < 500; i++) {
    const r = await offer(e, await newKey(), { ip: `2001:db8:77:1:${(i + 1).toString(16)}::1`, code: `mint-${i}-xxxxxxxxxxxxxx` });
    if (r.status === 200) through++;
  }
  assert.ok(through <= MAX_OFFERS_PER_NET, `${through} offers`);
  assert.ok(count(e, 'SELECT COUNT(*) AS n FROM replay_guard') <= RATES.strict.limit);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM pairing_offers'), through);
});

// ---- 2026-12-28: no signed change is free -------------------------------------------

const changed = e => e.DB.raw.prepare('SELECT total_changes() AS n').get().n;
const joinReq = (u, code, opts) => signed(u, JSON.stringify({ code }), { path: '/v1/unit/fleet', ...opts });
const leaveFleet = async (e, u, opts) => worker.fetch(await signed(u, '{}', { path: '/v1/unit/fleet/leave', ...opts }), e);
const INVITE = 'ABCD-EFGH-JKMN';       // notsecret: made for this test
const makeFleet = async e => e.DB.raw.prepare('INSERT INTO fleets (id, name, invite_hash, created) VALUES (?, ?, ?, ?)')
  .run('f1', 'Neighbors', await secretHash(INVITE.replace(/-/g, '')), clock);

// Runs `f` with a repeatable stand-in for chance (mulberry32), so a test never fails by luck.
async function withChance(seed, f) {
  const chance = Math.random;
  Math.random = () => {
    seed = (seed + 0x6D2B79F5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  try { await f(); } finally { Math.random = chance; }
}

// Runs `f` with the settled keys' budget set to `limits`.
async function withSettled(limits, f) {
  const was = { ...SETTLED_BUDGET };
  Object.assign(SETTLED_BUDGET, limits);
  try { await f(); } finally { Object.assign(SETTLED_BUDGET, was); }
}

test('a wrong invite code, or leaving a fleet the radar is not in, writes nothing at all', async () => {
  const e = env();
  clock += 1000;
  await makeFleet(e);
  const before = changed(e);
  for (let i = 0; i < 20; i++) {
    const u = await newKey(), ip = spread(i);
    assert.equal((await worker.fetch(await joinReq(u, '0000-0000-0000', { ip }), e)).status, 404);
    assert.equal((await worker.fetch(await joinReq(u, 'nope', { ip }), e)).status, 400);
    const r = await leaveFleet(e, u, { ip });
    assert.equal(r.status, 200);
    assert.deepEqual(await r.json(), { ok: true, fleet: null });
  }
  assert.equal(changed(e), before);
});

test('a radar joins and leaves, and a leave sent again still succeeds', async () => {
  const e = env();
  clock += 1000;
  await makeFleet(e);
  const u = await newKey(), members = () => count(e, 'SELECT COUNT(*) AS n FROM fleet_members');
  assert.equal((await worker.fetch(await joinReq(u, INVITE), e)).status, 200);
  assert.equal(members(), 1);
  const leave = await signed(u, '{}', { path: '/v1/unit/fleet/leave' });
  assert.equal((await worker.fetch(leave.clone(), e)).status, 200);
  assert.equal(members(), 0);
  assert.equal((await worker.fetch(leave, e)).status, 200, 'the very same request');
  clock += 5;
  assert.equal((await leaveFleet(e, u)).status, 200, 'and a new one');
});

test('joining and leaving a fleet come out of a new radar\'s daily budget', async () => {
  const e = env();
  clock += 1000;
  await makeFleet(e);
  const ip = '198.51.100.70', u = await newKey();
  assert.equal((await worker.fetch(await joinReq(u, INVITE, { ip }), e)).status, 200);
  assert.equal((await leaveFleet(e, u, { ip })).status, 200);
  assert.equal(e.DB.raw.prepare('SELECT n FROM write_budget').get().n, 2);
  e.DB.raw.prepare('UPDATE write_budget SET n = ?').run(NEW_KEY_BUDGET.addr);
  clock += 1;
  assert.equal((await worker.fetch(await joinReq(u, INVITE, { ip }), e)).status, 429);
  assert.equal(count(e, 'SELECT COUNT(*) AS n FROM fleet_members'), 0);
});

test('settled keys have a daily limit too, for each key and for each address', async () => {
  await withSettled({ key: 20, addr: 50, step: 1 }, async () => {
    const e = env();
    clock += 1000;
    // Paired two days ago, so settled.
    const unit = await newKey(), phones = [await newKey(), await newKey(), await newKey()];
    for (const p of phones) {
      e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(unit.id, p.id, clock - 2 * 86400);
    }
    const rename = async (p, i, ip) => {
      clock += 3;
      return (await worker.fetch(await signed(p, JSON.stringify({ name: `Phone ${i}` }), { path: '/v1/phone/name', as: 'X-FR-Phone', ip }), e)).status;
    };
    const ip = '198.51.100.71', done = [];
    for (const p of phones) {
      let ok = 0;
      for (let i = 0; i < 25; i++) if (await rename(p, i, ip) === 200) ok++;
      done.push(ok);
    }
    assert.deepEqual(done, [20, 20, 10], 'each key its 20, and the address its 50');
    const before = changed(e);
    assert.equal(await rename(phones[2], 'x', ip), 429);
    assert.equal(changed(e), before, 'refused with nothing written');
    assert.equal(await rename(phones[2], 'y', '198.51.100.72'), 200, 'the third key has some left, elsewhere');
    assert.equal(await rename(phones[0], 'z', '198.51.100.72'), 429, 'the first has none anywhere');
    assert.ok(e.DB.raw.prepare('SELECT tag FROM write_budget').all().every(r => /^[0-9a-f]{16}$/.test(r.tag)), 'fingerprints only');
    clock += 86400;
    assert.equal(await rename(phones[0], 'w', ip), 200, 'the next day');
  });
});

test('a settled radar\'s reports and alerts count, an alert each, and IPv6 per /48 as well', async () => {
  await withSettled({ key: 10, addr: 100, net: 14, step: 1 }, async () => {
    const e = env();
    clock += 1000;
    const u = await newKey(), other = await newKey(), phone = await newKey();
    for (const r of [u, other]) {
      settle(e, r);
      e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(r.id, phone.id, clock);
    }
    const alerts = async (r, n, ip) => {
      clock += 6;
      return (await worker.fetch(await signed(r, JSON.stringify({ v: 1, events: Array.from({ length: n }, () => ({ kind: 'test', ts: clock })) }),
        { path: '/v1/events', ip }), e)).status;
    };
    assert.equal((await heartbeat(e, u, { ip: '2001:db8:9:1::1' })).status, 200);
    assert.equal(await alerts(u, 8, '2001:db8:9:1::1'), 200);
    assert.equal(await alerts(u, 2, '2001:db8:9:1::1'), 429, '1 + 8 + 2 is over 10');
    assert.equal(await alerts(u, 1, '2001:db8:9:1::1'), 200);
    clock += MIN_INTERVAL_S;
    assert.equal((await heartbeat(e, u, { ip: '2001:db8:9:1::1' })).status, 429);
    assert.equal(await alerts(other, 5, '2001:db8:9:2::1'), 429, 'another /64 of the same /48: 10 + 5 is over 14');
    assert.equal(await alerts(other, 5, '2001:db8:a::1'), 200, 'another /48');
  });
});

test('one alert to many phones counts for more than one', () => {
  assert.deepEqual([[1, 1], [1, 3], [1, 10], [2, 3], [2, 10], [3, 4], [20, 10]].map(([n, phones]) => alertWeight(n, phones)), [1, 1, 4, 2, 7, 3, 20]);
});

test('a phone\'s new name counts by how many pairings it is written to', async () => {
  await withSettled({ step: 1 }, async () => {
    const e = env();
    clock += 1000;
    const p = await newKey();
    for (let i = 0; i < 20; i++) {
      e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run((await newKey()).id, p.id, clock - 2 * 86400);
    }
    const used = () => e.DB.raw.prepare('SELECT COALESCE(MAX(n), 0) AS n FROM write_budget').get().n;
    const send = async (path, body) => {
      clock += 3;
      const was = used();
      assert.equal((await worker.fetch(await signed(p, JSON.stringify(body), { path, as: 'X-FR-Phone' }), e)).status, 200);
      return used() - was;
    };
    const reg = { token: 'ab'.repeat(32), env: 'production', kinds: ['emergency'] };
    assert.equal(await send('/v1/phone/name', { name: 'One' }), 5);
    assert.equal(await send('/v1/phone/name', { name: 'One' }), 1, 'the name it has');
    assert.equal(await send('/v1/phone/register', { ...reg, name: 'Two' }), 5);
    assert.equal(await send('/v1/phone/register', reg), 1, 'no name');
  });
});

test('counting settled keys writes about one change in ten, and still holds near the limit', async () => {
  const e = env();
  await withChance(28, async () => {
    const req = new Request(BASE, { headers: { 'CF-Connecting-IP': '198.51.100.73' } });
    const before = changed(e);
    let ok = 0;
    for (let i = 0; i < SETTLED_BUDGET.addr * 2; i++) if (await spendSettled(e, req, `key-${i % 4}`, clock)) ok++;
    assert.ok(ok > SETTLED_BUDGET.addr * 0.8 && ok < SETTLED_BUDGET.addr * 1.2, `${ok} allowed`);
    // Two rows a time without IPv6: the key's and the address's.
    assert.ok(changed(e) - before < ok * 0.25, `${changed(e) - before} rows for ${ok} changes`);
  });
});

test('a radar at every limit all day, and its phones, fit a day\'s limits, counted by chance too', async () => {
  await withChance(307, async () => {
    const e = env();
    const req = new Request(BASE, { headers: { 'CF-Connecting-IP': '198.51.100.79' } });
    const far = alertWeight(0, 3, farRows([1], true));
    let refused = 0;
    for (let day = 0; day < 6; day++) {
      const now = clock + day * 86400;
      const send = async (who, weight) => { if (!(await spendSettled(e, req, who, now, weight))) refused++; };
      for (let i = 0; i < 24 * EVENTS_PER_HOUR + 5; i++) await send('loud', 1);
      for (let i = 0; i < 24 * 180; i++) await send('loud', far);
      for (let i = 0; i < 150; i++) await send(`phone-${i % 3}`, 1);
    }
    assert.equal(refused, 0);
  });
  // And one radar that uses up its own day leaves its phones theirs.
  assert.ok(SETTLED_BUDGET.addr - SETTLED_BUDGET.key >= 200);
});

test('a busy household, a shared address and a radar alerting flat out all fit a day\'s limits', async () => {
  await withSettled({ step: 0.1 }, async () => {
    const e = env();
    const at = ip => new Request(BASE, { headers: { 'CF-Connecting-IP': ip } });
    const spendAll = async (ip, who, n) => { for (let i = 0; i < n; i++) assert.ok(await spendSettled(e, at(ip), who, clock), `${who}: ${i}`); };
    // Five radars (4 reports, a box key, 100 alerts) and fifteen phones (50 locations each).
    for (let r = 0; r < 5; r++) await spendAll('198.51.100.74', `radar-${r}`, 105);
    for (let p = 0; p < 15; p++) await spendAll('198.51.100.74', `phone-${p}`, 50);
    // Twenty busy radars at one site.
    for (let r = 0; r < 20; r++) await spendAll('198.51.100.75', `site-${r}`, 105);
    // One radar at the relay's limit for it all day, and its phones.
    await spendAll('198.51.100.76', 'loud', 24 * EVENTS_PER_HOUR + 5);
    // The same with three phones, one on each approach distance (#307): 60 passes an hour, three more events each.
    for (let i = 0; i < 24 * 60; i++) {
      for (const [stored, far] of [[1, 0], [0, 1], [0, 1], [0, 1], [1, 0]]) {
        assert.ok(await spendSettled(e, at('198.51.100.78'), 'loud-far', clock, alertWeight(stored, 3, farRows(far ? [1] : [], true))), `loud-far: ${i}`);
      }
    }
    for (let p = 0; p < 3; p++) await spendAll('198.51.100.78', `loud-far-phone-${p}`, 50);
    for (let p = 0; p < 10; p++) await spendAll('198.51.100.76', `loud-phone-${p}`, 50);
    // One under a flight path: 1,500 alerts a day, sent one at a time to six phones.
    for (let i = 0; i < 1500; i++) assert.ok(await spendSettled(e, at('198.51.100.77'), 'near-airport', clock, alertWeight(1, 6)));
  });
});
