// Run: npm test  (node --test). Uses Node's WebCrypto (same Ed25519 API as
// Workers) and built-in SQLite behind a D1 stand-in, so the Worker code and
// its real SQL run unmodified.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import worker, { withSecurityHeaders } from '../src/index.js';
import {
  assess, HISTORY_PER_UNIT, MAX_UNITS, ACTIVE_UNIT_S, YOUNG_UNIT_S, MIN_INTERVAL_S, STALE_AFTER_S,
  EVENTS_PER_HOUR, EVENTS_PER_UNIT, EVENT_RETENTION_S, MAX_EVENTS_PER_REQUEST,
  PAIRING_TTL_S, MAX_PHONES_PER_UNIT, YOUNG_PAIRING_S, cleanEvent, cleanKinds, wantsAnything } from '../src/limits.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const BASE = 'https://relay.example';
const b64url = bytes => Buffer.from(bytes).toString('base64url');

let clock = 1_800_000_000;
Date.now = () => clock * 1000;

async function newUnit() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  return { id: b64url(raw), key: kp.privateKey };
}

async function signed(unit, body, { ts = clock, path = '/v1/heartbeat', tamper = null, method = 'POST', as = 'X-FR-Unit' } = {}) {
  const bytes = new TextEncoder().encode(method === 'GET' ? '' : body);
  const msg = signedMessage(ts, method, path, await sha256Hex(bytes));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, unit.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    method,
    headers: { [as]: unit.id, 'X-FR-Time': String(ts), 'X-FR-Sig': b64url(sig), 'Content-Type': 'application/json' },
    ...(method === 'GET' ? {} : { body: tamper ?? body }),
  });
}

const env = (extra = {}) => ({ DB: makeD1(SCHEMA), ...extra });
const hb = obj => JSON.stringify({ version: '2026.09.27.16', uptime_s: 3600, ...obj });
const basic = pw => 'Basic ' + btoa('m:' + pw);

test('a signed heartbeat is stored, and its version recorded', async () => {
  const e = env(), u = await newUnit();
  const r = await worker.fetch(await signed(u, hb()), e);
  assert.equal(r.status, 200);
  const row = await e.DB.prepare('SELECT * FROM units WHERE id = ?').bind(u.id).first();
  assert.equal(row.version, '2026.09.27.16');
  assert.equal(row.last_ts, clock);
});

test('forged, altered, replayed and badly-timed requests are refused', async () => {
  const e = env(), u = await newUnit(), other = await newUnit();
  assert.equal((await worker.fetch(await signed(u, hb()), e)).status, 200);

  const replay = await worker.fetch(await signed(u, hb()), e);
  assert.equal(replay.status, 409, 'same timestamp again');

  clock += 60;
  assert.equal((await worker.fetch(await signed(u, hb()), e)).status, 429, 'faster than the minimum interval');

  const altered = await signed(u, hb(), { tamper: hb({ version: 'evil' }) });
  assert.equal((await worker.fetch(altered, e)).status, 401, 'body changed after signing');

  const wrongKey = await signed(other, hb());
  wrongKey.headers.set('X-FR-Unit', u.id);
  assert.equal((await worker.fetch(wrongKey, e)).status, 401, 'signed by a different key');

  const skewed = await signed(u, hb(), { ts: clock - 1000 });
  assert.equal((await worker.fetch(skewed, e)).status, 401, 'outside the clock window');

  const otherPath = await signed(u, hb(), { path: '/v1/other' });
  const moved = new Request(BASE + '/v1/heartbeat', { method: 'POST', headers: otherPath.headers, body: hb() });
  assert.equal((await worker.fetch(moved, e)).status, 401, 'signature bound to another path');

  clock += MIN_INTERVAL_S;
  assert.equal((await worker.fetch(await signed(u, hb()), e)).status, 200, 'a genuine later report');
});

test('a location is never accepted', async () => {
  const e = env(), u = await newUnit();
  clock += 1000;
  const r = await worker.fetch(await signed(u, hb({ receiver: { lat: 35.8, lon: -78.7 } })), e);
  assert.equal(r.status, 400);
  assert.equal(await e.DB.prepare('SELECT * FROM units').first(), null);
});

test('oversized and malformed bodies are refused', async () => {
  const e = env(), u = await newUnit();
  clock += 1000;
  assert.equal((await worker.fetch(await signed(u, JSON.stringify({ pad: 'x'.repeat(9000) })), e)).status, 413);
  assert.equal((await worker.fetch(await signed(u, '[1,2]'), e)).status, 400);
  assert.equal((await worker.fetch(await signed(u, 'not json'), e)).status, 400);
});

test('history is trimmed per unit', async () => {
  const e = env(), u = await newUnit();
  clock += 1000;
  e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts) VALUES (?, ?, ?, 0)').run(u.id, clock - YOUNG_UNIT_S, clock - 86400);
  for (let i = 0; i < HISTORY_PER_UNIT + 20; i++) {
    e.DB.raw.prepare('INSERT INTO heartbeats (unit, ts, payload) VALUES (?, ?, ?)').run(u.id, 1_000 + i, '{}');
  }
  assert.equal((await worker.fetch(await signed(u, hb()), e)).status, 200);
  const { n } = e.DB.raw.prepare('SELECT COUNT(*) AS n FROM heartbeats WHERE unit = ?').get(u.id);
  assert.equal(n, HISTORY_PER_UNIT);
});

test('first contact cannot grow the fleet without bound', async () => {
  const e = env();
  clock += 1000;
  const ins = e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts) VALUES (?, ?, ?, 0)');
  for (let i = 0; i < MAX_UNITS; i++) ins.run('filler' + i, clock - 86400, clock - 86400);
  assert.equal((await worker.fetch(await signed(await newUnit(), hb()), e)).status, 503);
});

test('only units heard from in the last 30 days fill the fleet', async () => {
  const e = env();
  clock += 1000;
  const ins = e.DB.raw.prepare('INSERT INTO units (id, first_seen, last_seen, last_ts) VALUES (?, ?, ?, 0)');
  for (let i = 0; i < MAX_UNITS; i++) ins.run('filler' + i, clock - ACTIVE_UNIT_S - 2, clock - ACTIVE_UNIT_S - 1);
  assert.equal((await worker.fetch(await signed(await newUnit(), hb()), e)).status, 200, 'keys silent for a month hold no place');
});

test('the fleet view is never open', async () => {
  const u = await newUnit();
  const unconfigured = env();
  assert.equal((await worker.fetch(new Request(BASE + '/fleet'), unconfigured)).status, 503);

  const e = env({ FLEET_TOKEN: 's3cret' });
  clock += 1000;
  await worker.fetch(await signed(u, hb()), e);
  assert.equal((await worker.fetch(new Request(BASE + '/fleet'), e)).status, 401);
  assert.equal((await worker.fetch(new Request(BASE + '/fleet', { headers: { Authorization: basic('wrong') } }), e)).status, 401);

  const ok = await worker.fetch(new Request(BASE + '/fleet', { headers: { Authorization: basic('s3cret') } }), e);
  assert.equal(ok.status, 200);
  assert.match(await ok.text(), new RegExp(u.id.slice(0, 10)));
});

test('naming a unit works from the fleet page, not from another site, and is escaped', async () => {
  const e = env({ FLEET_TOKEN: 's3cret' }), u = await newUnit();
  clock += 1000;
  await worker.fetch(await signed(u, hb()), e);
  const form = n => new URLSearchParams({ unit: u.id, name: n });
  const post = origin => new Request(BASE + '/fleet/name', {
    method: 'POST', body: form('<b>Attic</b>'),
    headers: { Authorization: basic('s3cret'), 'Content-Type': 'application/x-www-form-urlencoded', ...(origin ? { Origin: origin } : {}) },
  });
  assert.equal((await worker.fetch(post('https://evil.example'), e)).status, 403);
  assert.equal((await worker.fetch(post(null), e)).status, 403);
  assert.equal((await worker.fetch(post(BASE), e)).status, 303);
  const page = await (await worker.fetch(new Request(BASE + '/fleet', { headers: { Authorization: basic('s3cret') } }), e)).text();
  assert.ok(page.includes('&lt;b&gt;Attic&lt;/b&gt;') && !page.includes('<b>Attic</b>'));
});

test('assess flags what needs attention', () => {
  const now = 2_000_000_000;
  const unit = (p, lastSeen = now) => ({ last_seen: lastSeen, payload: JSON.stringify(p) });
  assert.deepEqual(assess(unit({}), now).flags, []);
  assert.ok(assess(unit({}, now - STALE_AFTER_S - 1), now).flags.includes('silent'));
  assert.ok(assess(unit({ receiver: { age_s: 900 } }), now).flags.includes('receiver stale'));
  assert.ok(assess(unit({ rtc: { fitted: true, battery_mv: 2100 } }), now).flags.includes('RTC battery low'));
  assert.ok(!assess(unit({ rtc: { fitted: false, battery_mv: 2 } }), now).flags.includes('RTC battery low'));
  assert.ok(assess(unit({ storage: { gb_per_day: 9 } }), now).flags.includes('heavy writes'));
  assert.ok(assess(unit({ ota: { state: 'rolled_back' } }), now).flags.includes('update rolled back'));
  assert.ok(assess(unit({ ota: { state: 'error' } }), now).flags.includes('update error'));
  // OS patching (#73): a week without the daily security run, updates waiting
  // a week, or a held package put back.
  const DAY = 86400;
  assert.deepEqual(assess(unit({ os: { last_patch_age_s: DAY, pending: 0 } }), now).flags, []);
  assert.ok(assess(unit({ os: { last_patch_age_s: 9 * DAY } }), now).flags.includes('not patching (9 days)'));
  assert.ok(assess(unit({ os: { pending: 4, pending_since: now - 8 * DAY } }), now).flags.includes('security updates waiting (4)'));
  assert.deepEqual(assess(unit({ os: { pending: 4, pending_since: now - 2 * DAY } }), now).flags, []);
  assert.ok(assess(unit({ os: { held_update: 'rolled back' } }), now).flags.includes('OS update rolled back'));
  assert.deepEqual(assess(unit({ os: null }), now).flags, []);
  // Power (2026-10-09): a unit that counts its brown-outs is judged on the
  // day's count; one that does not, on get_throttled's sticky bits as before.
  assert.ok(assess(unit({ power: { undervoltage_24h: 260 }, thermal: { throttled: '0x50000' } }), now).flags.includes('power dips (260/day)'));
  assert.deepEqual(assess(unit({ power: { undervoltage_24h: 3 }, thermal: { throttled: '0x50000' } }), now).flags, [],
    'a few dips a day with nothing throttled now is not a warning');
  assert.ok(assess(unit({ thermal: { throttled: '0x50000' } }), now).flags.includes('throttled'), 'no count: the sticky bit still counts');
  assert.ok(assess(unit({ thermal: { throttled: '0x50005' } }), now).flags.includes('throttled now'));
  assert.deepEqual(assess(unit({ thermal: { throttled: '0x0' } }), now).flags, []);
  // the nightly check's normal result, and an update in progress, are not problems
  for (const state of ['checked', 'staged', 'applying', 'ok']) {
    assert.ok(!assess(unit({ ota: { state } }), now).flags.some(f => f.startsWith('update')), `${state} is not flagged`);
  }
});

// ---- unit events (roadmap 2.2) ---------------------------------------------

const evBody = (events) => JSON.stringify({ v: 1, events });
const evt = (o = {}) => ({ kind: 'helicopter', ts: clock, hex: 'abc123', flight: 'N407XX', type: 'Bell 407',
  alt_ft: 1000, dist_nm: 1.5, dir: 'NE', ...o });
const postEvents = async (e, u, events, opts = {}) =>
  worker.fetch(await signed(u, evBody(events), { path: '/v1/events', ...opts }), e);
const stored = (e, u) => e.DB.raw.prepare('SELECT kind, payload FROM events WHERE unit = ? ORDER BY rowid').all(u.id);
// Events are only kept for a unit with a paired phone; most tests just need one.
const paired = (e, u, phone = 'P'.repeat(43)) =>
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, ?, ?)').run(u.id, phone, null, clock);

test('signed events are stored, whitelisted, with no need for health reports', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  const r = await postEvents(e, u, [evt(), evt({ kind: 'emergency', hex: 'aaaaa1', squawk: '7700', label: 'emergency', extra: 'x' })]);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, stored: 2, phones: 1 });
  const rows = stored(e, u);
  assert.deepEqual(rows.map(x => x.kind), ['helicopter', 'emergency']);
  const em = JSON.parse(rows[1].payload);
  assert.equal(em.squawk, '7700');
  assert.equal(em.extra, undefined, 'unknown fields are dropped');
  assert.equal(await e.DB.prepare('SELECT * FROM units').first(), null, 'events do not register a health-report unit');
});

test('an event carrying a location is refused, and nothing is stored', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  assert.equal((await postEvents(e, u, [evt({ lat: 35.8, lon: -78.7 })])).status, 400);
  assert.equal((await postEvents(e, u, [evt({ where: { latitude: 1 } })], { ts: clock + 1 })).status, 400);
  assert.equal(stored(e, u).length, 0);
});

test('bad events are refused whole', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  let ts = clock;
  const refused = async (events, why) => {
    ts += 1; clock = ts;
    assert.equal((await postEvents(e, u, events)).status, 400, why);
  };
  await refused([], 'empty');
  await refused(Array.from({ length: MAX_EVENTS_PER_REQUEST + 1 }, () => evt()), 'too many at once');
  await refused([evt({ kind: 'party' })], 'unknown kind');
  await refused([evt({ hex: 'ABC12' })], 'bad hex');
  await refused([evt({ ts: ts - 7200 })], 'too old');
  await refused([evt({ ts: ts + 3600 })], 'from the future');
  await refused([evt(), 'x'], 'one bad event spoils the batch');
  assert.equal(stored(e, u).length, 0);
});

test('an old radar\'s lightning events are dropped, not refused (#132)', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  const lightning = { kind: 'lightning', ts: clock, dist_nm: 8, label: 'Lightning 8 nm' };
  let r = await postEvents(e, u, [lightning, evt()]);
  assert.equal(r.status, 200, 'a batch with a lightning event still goes through');
  assert.deepEqual(await r.json(), { ok: true, stored: 1, phones: 1 });
  assert.deepEqual(stored(e, u).map(x => x.kind), ['helicopter'], 'only the helicopter is kept');
  clock += 1;
  r = await postEvents(e, u, [lightning]);
  assert.equal(r.status, 200, 'lightning alone is not an error');
  assert.deepEqual(await r.json(), { ok: true, stored: 0, phones: 1 });
  assert.equal(stored(e, u).length, 1, 'and nothing more is stored');
});

test('event text is made safe for a lock screen', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  await postEvents(e, u, [evt({ label: 'Air\u0000 ambulance\u2028' + 'x'.repeat(100), dir: 'up', alt_ft: 1e9, squawk: '9999' })]);
  const p = JSON.parse(stored(e, u)[0].payload);
  assert.ok(p.label.startsWith('Air ambulance') && p.label.length <= 60 && !/[\u0000\u2028]/.test(p.label));
  assert.equal(p.dir, undefined);
  assert.equal(p.alt_ft, undefined);
  assert.equal(p.squawk, undefined);
});

test('events are replay-guarded and rate-limited per unit', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  clock += 1000;
  assert.equal((await postEvents(e, u, [evt()])).status, 200);
  assert.equal((await postEvents(e, u, [evt()])).status, 409, 'same timestamp again');
  let sent = 1;
  while (sent + MAX_EVENTS_PER_REQUEST <= EVENTS_PER_HOUR) {
    clock += 5;
    assert.equal((await postEvents(e, u, Array.from({ length: MAX_EVENTS_PER_REQUEST }, () => evt()))).status, 200);
    sent += MAX_EVENTS_PER_REQUEST;
  }
  clock += 5;
  assert.equal((await postEvents(e, u, Array.from({ length: EVENTS_PER_HOUR - sent + 1 }, () => evt()))).status, 429);
  clock += 3600;
  assert.equal((await postEvents(e, u, [evt()])).status, 200, 'a new hour, a new allowance');
});

test('events are kept only briefly, and bounded per unit', async () => {
  const e = env(), u = await newUnit();
  paired(e, u);
  const ins = e.DB.raw.prepare('INSERT INTO events (unit, ts, received, kind, payload) VALUES (?, ?, ?, ?, ?)');
  clock += 1000;
  ins.run(u.id, clock - EVENT_RETENTION_S - 10, clock - EVENT_RETENTION_S - 10, 'notable', '{}');
  for (let i = 0; i < EVENTS_PER_UNIT + 5; i++) ins.run(u.id, clock - 100, clock - 100, 'low_overhead', '{}');
  assert.equal((await postEvents(e, u, [evt()])).status, 200);
  const rows = stored(e, u);
  assert.equal(rows.length, EVENTS_PER_UNIT);
  assert.ok(!rows.some(r => r.kind === 'notable'), 'expired events are gone');
  assert.equal(rows.at(-1).kind, 'helicopter', 'the newest is kept');
});

test('the fleet page counts a unit\'s recent alerts', async () => {
  const e = env({ FLEET_TOKEN: 's3cret' }), u = await newUnit();
  paired(e, u);
  clock += 1000;
  await worker.fetch(await signed(u, hb()), e);
  clock += 1;
  await postEvents(e, u, [evt(), evt({ kind: 'notable', label: 'Air ambulance' })]);
  const list = await (await worker.fetch(new Request(BASE + '/fleet.json', { headers: { Authorization: basic('s3cret') } }), e)).json();
  assert.equal(list[0].events_24h, 2);
  const page = await (await worker.fetch(new Request(BASE + '/fleet', { headers: { Authorization: basic('s3cret') } }), e)).text();
  assert.ok(!page.includes('Air ambulance'), 'the fleet page shows counts, not what a unit saw');
});

test('a unit with no paired phone has its events dropped, and is told so', async () => {
  const e = env(), u = await newUnit();
  clock += 1000;
  const r = await postEvents(e, u, [evt()]);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, stored: 0, phones: 0 });
  assert.equal(stored(e, u).length, 0);
});

// ---- pairing (roadmap 2.3) ---------------------------------------------------

const offer = async (e, u, secret) => worker.fetch(await signed(u,
  JSON.stringify({ secret_hash: await sha256Hex(new TextEncoder().encode(secret)) }), { path: '/v1/unit/pairing' }), e);
const pair = async (e, phone, unit, secret, name = 'Test iPhone') => worker.fetch(await signed(phone,
  JSON.stringify({ unit: unit.id, secret, name }), { path: '/v1/pair', as: 'X-FR-Phone' }), e);
const getAs = async (e, who, path, as = 'X-FR-Unit') => (await worker.fetch(await signed(who, '', { path, method: 'GET', as }), e)).json();
// A stand-in for the one-time code a unit shows on its screen. Not a credential:
// real codes are random, made on the unit when pairing starts, and never stored.
const TEST_PAIRING_CODE = 'test-pairing-code-for-unit-tests'; // notsecret

test('a phone that presents the code on screen is paired, once', async () => {
  const e = env(), u = await newUnit(), phone = await newUnit(), late = await newUnit();
  clock += 1000;
  assert.equal((await offer(e, u, TEST_PAIRING_CODE)).status, 200);
  const offered = await getAs(e, u, '/v1/unit/phones');
  assert.ok(offered.offer && offered.offer.expires === clock + PAIRING_TTL_S);
  assert.equal(e.DB.raw.prepare('SELECT secret_hash FROM pairing_offers').get().secret_hash.includes(TEST_PAIRING_CODE), false,
    'the relay never stores the secret itself');

  const r = await pair(e, phone, u, TEST_PAIRING_CODE);
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, unit: u.id });
  const list = await getAs(e, u, '/v1/unit/phones');
  assert.deepEqual(list.phones.map(p => [p.phone, p.name]), [[phone.id, 'Test iPhone']]);
  assert.equal(list.offer, null, 'the code is spent');
  assert.deepEqual((await getAs(e, phone, '/v1/phone/units', 'X-FR-Phone')).units.map(x => x.unit), [u.id]);

  // Renamed when it registers for alerts (iOS calls every phone "iPhone";
  // the app sends its model, or a name its owner typed): this phone's
  // pairings only, cleaned as at pairing, and nothing without a name.
  const other = await newUnit(), u2 = await newUnit();
  clock += 1;
  await offer(e, u2, TEST_PAIRING_CODE); assert.equal((await pair(e, other, u2, TEST_PAIRING_CODE, 'iPhone')).status, 200);
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', name: '  iPhone Duo\u0007  ' })).status, 200);
  assert.deepEqual((await getAs(e, u, '/v1/unit/phones')).phones.map(p => p.name), ['iPhone Duo']);
  assert.deepEqual((await getAs(e, u2, '/v1/unit/phones')).phones.map(p => p.name), ['iPhone'], "another phone's name is not touched");
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox' })).status, 200);
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', name: 7 })).status, 200);
  assert.deepEqual((await getAs(e, u, '/v1/unit/phones')).phones.map(p => p.name), ['iPhone Duo'], 'no name, or not a name, changes nothing');

  // A phone with notifications off has no token to register with: it names
  // itself on its own. Cut at 40 units without leaving half an emoji.
  const named = async (who, body) => worker.fetch(await signed(who, JSON.stringify(body), { path: '/v1/phone/name', as: 'X-FR-Phone' }), e);
  clock += 1;
  assert.equal((await named(phone, { name: 'Kitchen phone' })).status, 200);
  assert.deepEqual((await getAs(e, u, '/v1/unit/phones')).phones.map(p => p.name), ['Kitchen phone']);
  assert.deepEqual((await getAs(e, u2, '/v1/unit/phones')).phones.map(p => p.name), ['iPhone']);
  clock += 1;
  assert.equal((await named(phone, { name: '   ' })).status, 400, 'an empty name is refused');
  assert.equal((await named(await newUnit(), { name: 'Stranger' })).status, 403, 'a phone paired with nothing has no name to set');
  clock += 1;
  assert.equal((await named(phone, { name: 'x'.repeat(39) + '\u{1F6E9}tail' })).status, 200);
  assert.deepEqual((await getAs(e, u, '/v1/unit/phones')).phones.map(p => p.name), ['x'.repeat(39)], 'no half emoji at the cut');

  clock += 1;
  assert.equal((await pair(e, late, u, TEST_PAIRING_CODE)).status, 404, 'a second phone cannot reuse the same code');
});

test('a wrong, expired or guessed code pairs nothing', async () => {
  const e = env(), u = await newUnit(), phone = await newUnit();
  clock += 1000;
  await offer(e, u, TEST_PAIRING_CODE);
  const wrong = await pair(e, phone, u, 'wrong-secret-0123456');
  assert.equal(wrong.status, 404);
  clock += 1;
  const none = await pair(e, phone, await newUnit(), 'wrong-secret-0123456');
  assert.deepEqual(await wrong.json(), await none.json(), 'a wrong code and no code get the same answer');
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM pairings').get().n, 0);

  clock += 1;
  await offer(e, u, TEST_PAIRING_CODE);
  clock += PAIRING_TTL_S + 1;
  assert.equal((await pair(e, phone, u, TEST_PAIRING_CODE)).status, 404, 'expired');
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM pairings').get().n, 0);

  clock += 1;
  await offer(e, u, TEST_PAIRING_CODE);
  const forged = await signed(phone, JSON.stringify({ unit: u.id, secret: TEST_PAIRING_CODE }), { path: '/v1/pair', as: 'X-FR-Unit' });
  assert.equal((await worker.fetch(forged, e)).status, 401, 'a phone must name itself as a phone');
});

test('the unit can withdraw a code, and remove one phone or all', async () => {
  const e = env(), u = await newUnit(), a = await newUnit(), b = await newUnit();
  clock += 1000;
  await offer(e, u, TEST_PAIRING_CODE);
  assert.equal((await worker.fetch(await signed(u, '{}', { path: '/v1/unit/pairing/cancel' }), e)).status, 200);
  assert.equal((await pair(e, a, u, TEST_PAIRING_CODE)).status, 404, 'withdrawn');

  for (const p of [a, b]) { clock += 1; await offer(e, u, TEST_PAIRING_CODE); await pair(e, p, u, TEST_PAIRING_CODE); }
  clock += 1;
  let r = await worker.fetch(await signed(u, JSON.stringify({ phone: a.id }), { path: '/v1/unit/unpair' }), e);
  assert.deepEqual(await r.json(), { ok: true, phones: 1 });
  clock += 1;
  await postEvents(e, u, [evt()]);
  clock += 1;
  r = await worker.fetch(await signed(u, JSON.stringify({ all: true }), { path: '/v1/unit/unpair' }), e);
  assert.deepEqual(await r.json(), { ok: true, phones: 0 });
  assert.equal(stored(e, u).length, 0, 'unpairing everyone also clears undelivered events');
});

test('a phone can leave a unit, and only its own pairing', async () => {
  const e = env(), u = await newUnit(), a = await newUnit(), b = await newUnit();
  clock += 1000;
  for (const p of [a, b]) { clock += 1; await offer(e, u, TEST_PAIRING_CODE); await pair(e, p, u, TEST_PAIRING_CODE); }
  clock += 1;
  const r = await worker.fetch(await signed(a, JSON.stringify({ unit: u.id }), { path: '/v1/phone/unpair', as: 'X-FR-Phone' }), e);
  assert.equal(r.status, 200);
  assert.deepEqual((await getAs(e, u, '/v1/unit/phones')).phones.map(p => p.phone), [b.id]);
});

test('pairing is bounded', async () => {
  const e = env(), u = await newUnit();
  const ins = e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, 0)');
  for (let i = 0; i < MAX_PHONES_PER_UNIT; i++) ins.run(u.id, String(i).padStart(43, 'x'));
  clock += 1000;
  await offer(e, u, TEST_PAIRING_CODE);
  assert.equal((await pair(e, await newUnit(), u, TEST_PAIRING_CODE)).status, 409);
});

test('a phone name is made safe', async () => {
  const e = env(), u = await newUnit(), phone = await newUnit();
  clock += 1000;
  await offer(e, u, TEST_PAIRING_CODE);
  await pair(e, phone, u, TEST_PAIRING_CODE, 'Mike\u0000s\u2028 phone' + 'x'.repeat(80));
  const name = e.DB.raw.prepare('SELECT name FROM pairings').get().name;
  assert.ok(name.startsWith('Mikes phone') && name.length <= 40);
});

// The unit signs in Python (deploy/heartbeat.py), the relay verifies in
// JavaScript. This fixture was signed by that client with a throwaway key; if
// either side's canonical message drifts, every real unit gets rejected.
test('a request signed by the Python unit client verifies', async () => {
  const { readFileSync } = await import('node:fs');
  const fx = JSON.parse(readFileSync(new URL('./python-signed.fixture.json', import.meta.url)));
  clock = Number(fx.headers['X-FR-Time']);
  const e = env();
  const req = new Request(BASE + '/v1/heartbeat', { method: 'POST', headers: fx.headers, body: fx.body });
  assert.equal((await worker.fetch(req, e)).status, 200);
  const tampered = new Request(BASE + '/v1/heartbeat', { method: 'POST', headers: fx.headers, body: fx.body.replace('fixture', 'fixturf') });
  clock += 1;
  assert.equal((await worker.fetch(tampered, env())).status, 401);
});

// The phone signs in Swift (ios/StratoScan/Pairing/RelayIdentity.swift, CryptoKit).
// Same guarantee as the Python fixture above, for the other client.
test('a request signed by the iOS app verifies', async () => {
  const { readFileSync } = await import('node:fs');
  const fx = JSON.parse(readFileSync(new URL('./swift-signed.fixture.json', import.meta.url)));
  clock = Number(fx.headers['X-FR-Time']);
  const ok = await worker.fetch(new Request(BASE + fx.path, { method: 'GET', headers: fx.headers }), env());
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { units: [] });
  const moved = await worker.fetch(new Request(BASE + '/v1/unit/phones', { method: 'GET', headers: fx.headers }), env());
  assert.equal(moved.status, 401, 'the signature is bound to its path');
});

// ---- push (roadmap 2.1) ------------------------------------------------------
// Apple is replaced by a recorder (env.APNS_FETCH): real APNs needs HTTP/2
// from Cloudflare's edge, so it can only be exercised once deployed.

import { PUSHES_PER_HOUR, PUSHES_PER_HOUR_HARD, PUSHES_PER_BATCH } from '../src/limits.js';
import * as apns from '../src/apns.js';
import { SETTLED_BUDGET } from '../src/budget.js';

async function apnsKey() {
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
  return { pem: `-----BEGIN PRIVATE KEY-----\n${der.match(/.{1,64}/g).join('\n')}\n-----END PRIVATE KEY-----\n`, pub: kp.publicKey }; // notsecret
}

function apple(replies = []) {
  const sent = [];
  const fetchImpl = async (url, init) => {
    sent.push({ url, headers: init.headers, body: JSON.parse(init.body) });
    const [status, reason] = replies.shift() || [200];
    return new Response(reason ? JSON.stringify({ reason }) : null, { status });
  };
  return { sent, fetchImpl };
}

async function pushEnv(replies) {
  const key = await apnsKey();
  const a = apple(replies);
  return { e: env({ APNS_KEY: key.pem, APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456',
                    APNS_TOPIC: 'com.example.stratoscan', APNS_FETCH: a.fetchImpl }), key, a };
}

const TOKEN = 'ab'.repeat(32);
const register = async (e, phone, body) => worker.fetch(await signed(phone, JSON.stringify(body),
  { path: '/v1/phone/register', as: 'X-FR-Phone' }), e);

async function pairedPhone(e, u, opts = {}) {
  const phone = await newUnit();
  await offer(e, u, TEST_PAIRING_CODE); await pair(e, phone, u, TEST_PAIRING_CODE);
  clock += 1;
  const r = await register(e, phone, { token: opts.token || TOKEN, env: opts.env || 'sandbox', kinds: opts.kinds });
  assert.equal(r.status, 200);
  return phone;
}

test('a paired phone gets its alerts, signed the way Apple requires', async () => {
  const { e, key, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  await pairedPhone(e, u);
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'abc123', flight: 'N407XX', alt_ft: 1000, dist_nm: 1.5, dir: 'NE' })]);
  assert.equal(a.sent.length, 1);
  const p = a.sent[0];
  assert.equal(p.url, `https://api.sandbox.push.apple.com/3/device/${TOKEN}`, 'a development build uses the sandbox');
  assert.equal(p.headers['apns-topic'], 'com.example.stratoscan');
  assert.equal(p.headers['apns-push-type'], 'alert');
  assert.equal(p.body.aps.alert.title, 'Helicopter nearby');
  assert.equal(p.body.aps.alert.body, 'Bell 407 · 1,000 ft · 2 mi NE (N407XX)');
  assert.equal(p.body.aps['thread-id'], u.id);

  const [h, c, s] = p.headers.authorization.replace('bearer ', '').split('.');
  const dec = x => JSON.parse(Buffer.from(x, 'base64url').toString());
  assert.deepEqual(dec(h), { alg: 'ES256', kid: 'KEYID12345' });
  assert.equal(dec(c).iss, 'TEAM123456');
  assert.ok(await crypto.subtle.verify({ name: 'ECDSA', hash: 'SHA-256' }, key.pub,
    Buffer.from(s, 'base64url'), new TextEncoder().encode(`${h}.${c}`)), 'the provider token verifies with the key');
});

test('a notification never carries a position', async () => {
  const n = apns.notificationFor({ kind: 'emergency', ts: 1, hex: 'aaaaa1', squawk: '7700', label: 'emergency',
    flight: 'DAL123', alt_ft: 3000, dist_nm: 4, dir: 'SW' }, 'U'.repeat(43));
  const text = JSON.stringify(n).toLowerCase();
  for (const w of ['"lat"', '"lon"', 'latitude', 'longitude']) assert.ok(!text.includes(w));
  assert.equal(n.urgent, true);
  assert.equal(n.payload.aps.alert.title, 'Emergency · squawk 7700');
  assert.equal(n.payload.aps['interruption-level'], 'time-sensitive');
});

test('an alert leads with the type and the route, and ends with the callsign (#59)', () => {
  const n = apns.notificationFor({ kind: 'low_overhead', ts: 1, hex: 'aaaaa1', flight: 'AAL1801', type: 'Boeing 737 Max 8',
    route: 'Miami → Newark', operator: 'American Airlines', alt_ft: 1200, dist_nm: 1.5, dir: 'NE' }, 'U'.repeat(43));
  assert.equal(n.payload.aps.alert.title, 'Low overhead');
  assert.equal(n.payload.aps.alert.body, 'Boeing 737 Max 8 · Miami → Newark · American Airlines · 1,200 ft · 2 mi NE (AAL1801)');
  // nothing known but the callsign: it stands alone
  const bare = apns.notificationFor({ kind: 'helicopter', ts: 1, hex: 'aaaaa1', flight: 'N123AB' }, 'U'.repeat(43));
  assert.equal(bare.payload.aps.alert.body, 'N123AB');
  // the unit's route field survives cleaning, and is bounded
  const c = cleanEvent({ kind: 'notable', ts: 100, hex: 'aaaaa1', route: 'A → B', label: 'x' }, 100);
  assert.equal(c.route, 'A → B');
  assert.equal(cleanEvent({ kind: 'notable', ts: 100, hex: 'aaaaa1', route: 'x'.repeat(80) }, 100).route.length, 60);
});

test('phones get only the kinds they asked for; emergencies are never rate-limited', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  await pairedPhone(e, u, { kinds: ['emergency'], env: 'production' });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter' }), evt({ kind: 'emergency', hex: 'aaaaa1', squawk: '7700' })]);
  assert.equal(a.sent.length, 1);
  assert.ok(a.sent[0].url.startsWith('https://api.push.apple.com/'), 'an App Store build uses production');
  assert.equal(a.sent[0].headers['apns-priority'], '10');

  const { e: e2, a: a2 } = await pushEnv();
  const u2 = await newUnit();
  clock += 1000;
  await pairedPhone(e2, u2);
  clock += YOUNG_PAIRING_S;
  for (let i = 0; i < PUSHES_PER_HOUR + 5; i++) {
    clock += 5;
    await postEvents(e2, u2, [evt({ kind: 'low_overhead', hex: (0x100000 + i).toString(16) })]);
  }
  assert.equal(a2.sent.length, PUSHES_PER_HOUR, 'ordinary alerts are capped per phone per hour');
  clock += 5;
  await postEvents(e2, u2, [evt({ kind: 'emergency', hex: 'aaaaa2' })]);
  assert.equal(a2.sent.length, PUSHES_PER_HOUR + 1, 'an emergency still goes through');
});

test('a token Apple says is dead is forgotten', async () => {
  const { e, a } = await pushEnv([[410, 'Unregistered']]);
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u);
  clock += 1;
  await postEvents(e, u, [evt()]);
  clock += 5;
  await postEvents(e, u, [evt({ hex: 'abc124' })]);
  assert.equal(a.sent.length, 1, 'nothing more is sent to a dead token');
  assert.equal(e.DB.raw.prepare('SELECT token FROM phones WHERE id = ?').get(phone.id).token, null);
});

test('registering needs a pairing, a real token and known kinds', async () => {
  const { e } = await pushEnv();
  const stranger = await newUnit();
  clock += 1000;
  assert.equal((await register(e, stranger, { token: TOKEN, env: 'sandbox' })).status, 403);
  const u = await newUnit();
  const phone = await pairedPhone(e, u);
  clock += 1;
  assert.equal((await register(e, phone, { token: 'xyz', env: 'sandbox' })).status, 400);
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'staging' })).status, 400);
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['fireworks'] })).status, 400);
});

test('a phone can ask for a test notification', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u);
  clock += 1;
  const r = await worker.fetch(await signed(phone, '{}', { path: '/v1/phone/test', as: 'X-FR-Phone' }), e);
  assert.equal(r.status, 200);
  assert.equal(a.sent.at(-1).body.aps.alert.title, 'StratoScan test');

  const unset = env();
  const p2 = await newUnit();
  clock += 1;
  assert.equal((await worker.fetch(await signed(p2, '{}', { path: '/v1/phone/test', as: 'X-FR-Phone' }), unset)).status, 503,
    'says plainly when push is not set up');
});

test('a burst of alerts stays within Cloudflare limits: a few pushes, then one summary', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  // Phones are sent to side by side (#86), so each is followed by its own token.
  const tokens = ['a1'.repeat(32), 'b2'.repeat(32)];
  for (const token of tokens) await pairedPhone(e, u, { token });
  clock += 1;
  const burst = Array.from({ length: 8 }, (_, i) => evt({ kind: 'low_overhead', hex: (0x200000 + i).toString(16) }));
  burst.push(evt({ kind: 'emergency', hex: 'aaaaa9', squawk: '7700' }));
  await postEvents(e, u, burst);
  assert.equal(a.sent.length, 2 * (PUSHES_PER_BATCH + 1), 'per phone: PUSHES_PER_BATCH alerts and one summary');
  for (const token of tokens) {
    const to = a.sent.filter(p => p.url.endsWith(token));
    assert.ok(to[0].body.aps.alert.title.startsWith('Emergency'), 'the emergency goes first, not crowded out');
    assert.equal(to[PUSHES_PER_BATCH].body.aps.alert.body, `${9 - PUSHES_PER_BATCH} more alerts from this radar`);
  }
});

test('emergencies pass the ordinary cap, but not the hard one', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  await pairedPhone(e, u, { kinds: ['emergency'] });
  clock += YOUNG_PAIRING_S;
  for (let i = 0; i < PUSHES_PER_HOUR_HARD + 5; i++) {
    clock += 5;
    await postEvents(e, u, [evt({ kind: 'emergency', hex: (0x300000 + i).toString(16) })]);
  }
  assert.equal(a.sent.length, PUSHES_PER_HOUR_HARD);
});

test('expired pairing codes never block new ones', async () => {
  const e = env(), u = await newUnit();
  const ins = e.DB.raw.prepare('INSERT INTO pairing_offers (unit, secret_hash, expires) VALUES (?, ?, ?)');
  clock += 1000;
  for (let i = 0; i < MAX_UNITS; i++) ins.run('old' + i, '0'.repeat(64), clock - 1);
  assert.equal((await offer(e, u, TEST_PAIRING_CODE)).status, 200);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM pairing_offers').get().n, 1);
});

test('a phone paired with nothing is forgotten, token and all', async () => {
  const { e } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u);
  clock += 1;
  await worker.fetch(await signed(phone, JSON.stringify({ unit: u.id }), { path: '/v1/phone/unpair', as: 'X-FR-Phone' }), e);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM phones').get().n, 0);
  const again = await pairedPhone(e, u);
  clock += 1;
  await worker.fetch(await signed(u, JSON.stringify({ all: true }), { path: '/v1/unit/unpair' }), e);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM phones WHERE id = ?').get(again.id).n, 0,
    'the unit unpairing everyone forgets them too');
});

// ---- Live Activities (roadmap 2.4) --------------------------------------------

const LA_TOKEN = 'cd'.repeat(40);
const ACT_TOKEN = 'ef'.repeat(40);

test('an approaching aircraft starts a Live Activity, and its end ends it', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['approach'] });
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['approach'], la_start_token: LA_TOKEN })).status, 200);
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', flight: 'AAL1801', label: 'Low overhead', eta_s: 160, trk: 45,
                                type: 'Airbus A321', route: 'Miami → Newark', operator: 'American Airlines' })]);
  assert.equal(a.sent.length, 1);
  const start = a.sent[0];
  // The card shows the route and operator itself (#225): iPhone shows no
  // alert text for a Live Activity push.
  assert.equal(start.body.aps.attributes.route, 'Miami → Newark');
  assert.equal(start.body.aps.attributes.operator, 'American Airlines');
  assert.equal(start.body.aps.attributes.type, 'Airbus A321');
  assert.ok(start.url.endsWith(`/3/device/${LA_TOKEN}`), 'sent to the push-to-start token, not the alert token');
  assert.equal(start.headers['apns-push-type'], 'liveactivity');
  assert.equal(start.headers['apns-topic'], 'com.example.stratoscan.push-type.liveactivity');
  assert.equal(start.body.aps.event, 'start');
  assert.equal(start.body.aps['attributes-type'], 'ApproachAttributes');
  assert.equal(start.body.aps['content-state'].etaUnix, clock + 160);
  // Direction of travel (roadmap 3.4): track 45 comes from the SW, heading NE.
  assert.equal(start.body.aps['content-state'].trk, 45);
  assert.equal(start.body.aps['content-state'].from, 'SW');
  assert.equal(start.body.aps['content-state'].to, 'NE');
  assert.match(start.body.aps.alert.body, /coming from the SW, heading NE/);
  assert.ok(!JSON.stringify(start.body).match(/"(lat|lon)"/), 'no position');

  clock += 1;
  const r = await worker.fetch(await signed(phone, JSON.stringify({ unit: u.id, hex: 'a90002', token: ACT_TOKEN }),
    { path: '/v1/phone/activity', as: 'X-FR-Phone' }), e);
  assert.equal(r.status, 200);
  clock += 200;
  await postEvents(e, u, [evt({ kind: 'approach_end', hex: 'a90002' })]);
  const end = a.sent.at(-1);
  assert.ok(end.url.endsWith(`/3/device/${ACT_TOKEN}`), 'ended through the activity\'s own token');
  assert.equal(end.body.aps.event, 'end');
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activities').get().n, 0);
});

test('no Live Activity unless the phone asked for one and can start one', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  await pairedPhone(e, u);                               // alerts only, no push-to-start token
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120 })]);
  assert.equal(a.sent.length, 0, 'no token: nothing');
  const p2 = await pairedPhone(e, u, { kinds: ['helicopter'] });
  clock += 1;
  await register(e, p2, { token: TOKEN, env: 'sandbox', kinds: ['helicopter'], la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90003', eta_s: 120 })]);
  assert.equal(a.sent.length, 0, 'not in its chosen kinds: nothing');
});

test('a dead push-to-start token is forgotten, and the alert token kept', async () => {
  const { e } = await pushEnv([[410, 'Unregistered']]);
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['approach'] });
  clock += 1;
  await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['approach'], la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120 })]);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activity_phones').get().n, 0);
  assert.equal(e.DB.raw.prepare('SELECT token FROM phones WHERE id = ?').get(phone.id).token, TOKEN);
});

test('only a paired phone can register an activity; approach events are validated', async () => {
  const { e } = await pushEnv();
  const u = await newUnit(), stranger = await newUnit();
  clock += 1000;
  const r = await worker.fetch(await signed(stranger, JSON.stringify({ unit: u.id, hex: 'a90002', token: ACT_TOKEN }),
    { path: '/v1/phone/activity', as: 'X-FR-Phone' }), e);
  assert.equal(r.status, 403);
  paired(e, u);
  clock += 1;
  assert.equal((await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 5000 })])).status, 400, 'eta out of range');
});

test('an end that beats the phone\'s report is kept, and sent when the report arrives', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['approach'] });
  clock += 1;
  await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['approach'], la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 60 })]);
  clock += 110;
  await postEvents(e, u, [evt({ kind: 'approach_end', hex: 'a90002' })]);       // before the phone reported
  assert.equal(a.sent.length, 1, 'nothing to end yet');
  clock += 20;
  const r = await worker.fetch(await signed(phone, JSON.stringify({ unit: u.id, hex: 'a90002', token: ACT_TOKEN }),
    { path: '/v1/phone/activity', as: 'X-FR-Phone' }), e);
  assert.deepEqual(await r.json(), { ok: true, ended: true });
  const end = a.sent.at(-1);
  assert.ok(end.url.endsWith(`/3/device/${ACT_TOKEN}`) && end.body.aps.event === 'end', 'ended as soon as the token arrived');
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activities').get().n, 0);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activity_ends').get().n, 0);
});

// ---- where the phone is (roadmap 2.7) ------------------------------------------

const BOX_CONTEXT = 'stratoscan-boxkey-v1:';
async function boxKey(u, keyBytes = crypto.getRandomValues(new Uint8Array(32))) {
  const key = b64url(keyBytes);
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, u.key, new TextEncoder().encode(BOX_CONTEXT + key)));
  return { key, sig: b64url(sig) };
}
const asPhone = async (e, phone, path, body) => worker.fetch(await signed(phone, JSON.stringify(body), { path, as: 'X-FR-Phone' }), e);
const BLOB = b64url(crypto.getRandomValues(new Uint8Array(32 + 12 + 60 + 16)));

test('a radar publishes a signed box key; only its paired phones can fetch it', async () => {
  const e = env(), u = await newUnit(), stranger = await newUnit();
  clock += 1000;
  const k = await boxKey(u);
  assert.equal((await worker.fetch(await signed(u, JSON.stringify(k), { path: '/v1/unit/boxkey' }), e)).status, 200);
  clock += 1;
  const forged = await boxKey(stranger);       // signed by someone else
  assert.equal((await worker.fetch(await signed(u, JSON.stringify(forged), { path: '/v1/unit/boxkey' }), e)).status, 400,
    'a key the unit did not sign is refused');
  const phone = await newUnit();
  await offer(e, u, TEST_PAIRING_CODE); await pair(e, phone, u, TEST_PAIRING_CODE);
  clock += 1;
  const got = await (await asPhone(e, phone, '/v1/phone/boxkey', { unit: u.id })).json();
  assert.deepEqual(got, k);
  clock += 1;
  assert.equal((await asPhone(e, stranger, '/v1/phone/boxkey', { unit: u.id })).status, 403, 'not paired: refused');
});

test('a phone leaves an encrypted location for its radar, which collects it; nobody else can', async () => {
  const e = env(), u = await newUnit(), other = await newUnit();
  clock += 1000;
  const phone = await newUnit();
  await offer(e, u, TEST_PAIRING_CODE); await pair(e, phone, u, TEST_PAIRING_CODE);
  clock += 1;
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: BLOB })).status, 200);
  clock += 1;
  const mine = await getAs(e, u, '/v1/unit/locations');
  assert.equal(mine.locations.length, 1);
  assert.equal(mine.locations[0].phone, phone.id);
  assert.equal(mine.locations[0].blob, BLOB, 'stored exactly as sent: opaque to the relay');
  clock += 1;
  assert.equal((await getAs(e, other, '/v1/unit/locations')).locations.length, 0, 'another unit sees nothing');
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: BLOB })).status, 429, 'too soon after the last');
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: other.id, blob: BLOB })).status, 403, 'not paired with that unit');
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: 'x'.repeat(500) })).status, 400, 'too big');
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: { lat: 35.8, lon: -78.7 } })).status, 400,
    'a plain position is not a blob');
  clock += 1;
  assert.equal((await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: null })).status, 200, 'withdrawn');
  clock += 1;
  assert.equal((await getAs(e, u, '/v1/unit/locations')).locations.length, 0);
});

test('a location expires, and goes with the pairing', async () => {
  const e = env(), u = await newUnit();
  clock += 1000;
  const phone = await newUnit();
  await offer(e, u, TEST_PAIRING_CODE); await pair(e, phone, u, TEST_PAIRING_CODE);
  clock += 1;
  await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: BLOB });
  clock += 6 * 3600 + 1;
  assert.equal((await getAs(e, u, '/v1/unit/locations')).locations.length, 1, 'a phone that has not moved for 6 hours is still where it was');
  clock += 7 * 86400;
  assert.equal((await getAs(e, u, '/v1/unit/locations')).locations.length, 0, 'stale after a week: gone');
  await asPhone(e, phone, '/v1/phone/location', { unit: u.id, blob: BLOB });
  clock += 1;
  await worker.fetch(await signed(u, JSON.stringify({ phone: phone.id }), { path: '/v1/unit/unpair' }), e);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM phone_locations').get().n, 0, 'unpaired: gone');
});

test('an approach to a phone goes to that phone alone, and says "you"', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const me = await pairedPhone(e, u, { kinds: ['approach_me'] });
  clock += 1;
  await register(e, me, { token: TOKEN, env: 'sandbox', kinds: ['approach_me'], la_start_token: LA_TOKEN });
  const other = await pairedPhone(e, u, { kinds: ['approach', 'approach_me'] });
  clock += 1;
  await register(e, other, { token: TOKEN, env: 'sandbox', kinds: ['approach', 'approach_me'], la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120, phone: me.id, label: 'Low overhead' })]);
  assert.equal(a.sent.length, 1, 'one phone only');
  assert.equal(a.sent[0].body.aps.alert.title, 'Low overhead approaching you');
  assert.equal(a.sent[0].body.aps.attributes.about, 'you');
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90003', eta_s: 120 })]);
  assert.equal(a.sent.length, 2, 'an approach to the radar: only the phone that wants those');
  assert.equal(a.sent[1].body.aps.attributes.route, '', 'no route known: an empty one, not a missing key');
  assert.equal(a.sent[1].body.aps.attributes.operator, '');
  assert.equal(a.sent[1].body.aps.attributes.about, 'radar');
  clock += 1;
  assert.equal((await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90004', eta_s: 120, phone: 'not-an-id' })])).status, 400);
});

test('a phone near its radar gets one countdown per aircraft, not two', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const me = await pairedPhone(e, u, { kinds: ['approach', 'approach_me'] });
  clock += 1;
  await register(e, me, { token: TOKEN, env: 'sandbox', kinds: ['approach', 'approach_me'], la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120 }),
                          evt({ kind: 'approach', hex: 'a90002', eta_s: 120, phone: me.id })]);
  assert.equal(a.sent.length, 1, 'one Live Activity for the one aircraft');
});

// ---- alerts about where I am, the radar, or both (#44) --------------------------

test('nearby alerts follow where the phone wants them about', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const legacy = await pairedPhone(e, u, { kinds: ['helicopter'] });                        // never chose
  const radar = await pairedPhone(e, u, { kinds: ['helicopter', 'near_radar'] });
  const me = await pairedPhone(e, u, { kinds: ['helicopter', 'near_me'] });
  const both = await pairedPhone(e, u, { kinds: ['helicopter', 'near_radar', 'near_me'] });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'a11111' })]);                     // near the radar
  assert.equal(a.sent.length, 3, 'legacy, radar and both get the radar\'s');
  a.sent.length = 0;
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'a22222', phone: me.id, dist_nm: undefined, dir: undefined }),
                          evt({ kind: 'helicopter', hex: 'a33333', phone: both.id, dist_nm: undefined, dir: undefined })]);
  assert.equal(a.sent.length, 2, 'each phone-measured alert goes to its own phone, if it wants them');
  assert.ok(a.sent.every(x => x.body.aps.alert.title === 'Helicopter near you'));
  a.sent.length = 0;
  clock += 1;
  // the same aircraft, both near the radar and near "both": one alert to that phone
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'a44444' }),
                          evt({ kind: 'helicopter', hex: 'a44444', phone: both.id })]);
  assert.equal(a.sent.filter(x => x.body.aps.alert.title.startsWith('Helicopter')).length, 3,
    'legacy + radar get one each, both gets one, me gets none');
});

test('a phone whose alerts are about where it is gets nothing of its radar\'s, only what is sent to it', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const me = await pairedPhone(e, u, { kinds: ['approach', 'approach_me', 'emergency', 'near_me'] });
  clock += 1;
  await register(e, me, { token: TOKEN, env: 'sandbox', kinds: ['approach', 'approach_me', 'emergency', 'near_me'], la_start_token: LA_TOKEN });
  const both = await pairedPhone(e, u, { kinds: ['approach', 'near_radar', 'near_me'] });
  clock += 1;
  await register(e, both, { token: TOKEN, env: 'sandbox', kinds: ['approach', 'near_radar', 'near_me'], la_start_token: LA_TOKEN });
  clock += 1;
  a.sent.length = 0;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120 })]);           // over the radar
  assert.equal(a.sent.length, 1, 'only the phone that wants alerts about its radar gets the countdown');
  a.sent.length = 0;
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90003', eta_s: 120, phone: me.id })]);
  assert.equal(a.sent.length, 1, 'its own countdown still comes');
  a.sent.length = 0;
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'emergency', hex: 'a90004', squawk: '7700' })]);
  assert.equal(a.sent.length, 0, 'nor the radar\'s emergency: the radar sends one to it while it is within reach');
  a.sent.length = 0;
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'emergency', hex: 'a90005', squawk: '7700', phone: me.id, dist_nm: undefined, dir: undefined })]);
  assert.equal(a.sent.length, 1, 'an emergency sent to it reaches it');
  assert.ok(a.sent[0].body.aps.alert.title.startsWith('Emergency'));
});

test('emergencies follow where each phone wants alerts about, once each', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const legacy = await pairedPhone(e, u, { kinds: ['emergency'] });
  const radar = await pairedPhone(e, u, { kinds: ['emergency', 'near_radar'] });
  const me = await pairedPhone(e, u, { kinds: ['emergency', 'near_me'] });
  const both = await pairedPhone(e, u, { kinds: ['emergency', 'near_radar', 'near_me'] });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'emergency', hex: 'a91111', squawk: '7700' })]);
  assert.equal(a.sent.length, 3, 'the radar\'s emergency: legacy, radar and both');
  a.sent.length = 0;
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'emergency', hex: 'a92222', squawk: '7600' }),
                          evt({ kind: 'emergency', hex: 'a92222', squawk: '7600', phone: me.id }),
                          evt({ kind: 'emergency', hex: 'a92222', squawk: '7600', phone: both.id }),
                          evt({ kind: 'emergency', hex: 'a92222', squawk: '7600', phone: radar.id })]);
  assert.equal(a.sent.length, 4, 'legacy, radar and both once each, me once by its own; radar ignores one sent to it');
  assert.equal((await postEvents(e, u, [evt({ kind: 'emergency', hex: 'a93333', squawk: '7700', phone: 'not-an-id' })])).status, 400);
});

test('every response carries HSTS and refuses framing', async () => {
  const r = withSecurityHeaders(new Response('x', { status: 401, headers: { 'Content-Type': 'text/plain' } }));
  assert.equal(r.status, 401);
  assert.equal(r.headers.get('Strict-Transport-Security'), 'max-age=31536000');
  assert.equal(r.headers.get('X-Frame-Options'), 'DENY');
  assert.equal(r.headers.get('Content-Security-Policy'), "frame-ancestors 'none'");
  assert.equal(await r.text(), 'x');
  const own = withSecurityHeaders(new Response('', { headers: { 'Content-Security-Policy': "default-src 'none'" } }));
  assert.equal(own.headers.get('Content-Security-Policy'), "default-src 'none'; frame-ancestors 'none'");
});

// ---- which alerts a phone wants, on their own (/v1/phone/kinds) --------------

const setKinds = async (e, phone, body, opts = {}) => worker.fetch(await signed(phone, JSON.stringify(body),
  { path: '/v1/phone/kinds', as: 'X-FR-Phone', ...opts }), e);
const phoneRow = (e, phone) => e.DB.raw.prepare('SELECT token, env, kinds FROM phones WHERE id = ?').get(phone.id);
const startTokens = (e, phone) => e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activity_phones WHERE phone = ?').get(phone.id).n;

test('a phone with no push token can still say which alerts it wants, and no row is made for it', async () => {
  const { e } = await pushEnv();
  const u = await newUnit(), phone = await newUnit();
  clock += 1000;
  await offer(e, u, TEST_PAIRING_CODE);
  assert.equal((await pair(e, phone, u, TEST_PAIRING_CODE)).status, 200);    // paired, never registered
  clock += 1;
  const r = await setKinds(e, phone, { kinds: ['emergency'] });
  assert.equal(r.status, 200);
  assert.deepEqual(await r.json(), { ok: true, kinds: ['emergency'], registered: false });
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM phones').get().n, 0, 'nothing to push to, so nothing stored');
});

test('changing the alerts a phone wants leaves its push token and environment alone', async () => {
  const { e } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { env: 'production', kinds: ['helicopter', 'notable'] });
  clock += 1;
  const r = await setKinds(e, phone, { kinds: ['notable', 'near_me'] });
  assert.deepEqual(await r.json(), { ok: true, kinds: ['notable', 'near_me'], registered: true });
  assert.deepEqual({ ...phoneRow(e, phone) }, { token: TOKEN, env: 'production', kinds: '["notable","near_me"]' });
});

test('a phone that wants no alerts is sent none, of any kind', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['emergency', 'notable', 'low_overhead', 'helicopter', 'approach', 'approach_me'] });
  clock += 1;
  await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['emergency', 'notable', 'low_overhead', 'helicopter', 'approach', 'approach_me'],
                             la_start_token: LA_TOKEN });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'a00001' })]);
  assert.equal(a.sent.length, 1, 'wanted: sent');
  a.sent.length = 0;
  clock += 1;
  const r = await setKinds(e, phone, { kinds: [] });
  assert.deepEqual(await r.json(), { ok: true, kinds: [], registered: true });
  clock += 1;
  await postEvents(e, u, [
    evt({ kind: 'emergency', hex: 'a00002', squawk: '7700' }),
    evt({ kind: 'notable', hex: 'a00003' }),
    evt({ kind: 'low_overhead', hex: 'a00004' }),
    evt({ kind: 'helicopter', hex: 'a00005' }),
    evt({ kind: 'helicopter', hex: 'a00006', phone: phone.id, dist_nm: undefined, dir: undefined }),
    evt({ kind: 'approach', hex: 'a00007', eta_s: 120 }),
    evt({ kind: 'approach', hex: 'a00008', eta_s: 120, phone: phone.id }),
    { kind: 'test', ts: clock },
  ]);
  assert.equal(a.sent.length, 0, "nothing, not even an emergency, a countdown or its radar's test");
  assert.equal(phoneRow(e, phone).token, TOKEN, 'and it can turn them back on without registering again');
  clock += 1;
  assert.equal((await setKinds(e, phone, { kinds: ['helicopter'] })).status, 200);
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'helicopter', hex: 'a00009' })]);
  assert.equal(a.sent.length, 1, 'back on');
});

test('a phone that turns approaches off can no longer be sent a countdown', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['helicopter', 'approach'] });
  clock += 1;
  await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['helicopter', 'approach'], la_start_token: LA_TOKEN });
  assert.equal(startTokens(e, phone), 1);

  // Other alerts change; approaches stay wanted, either kind.
  clock += 1;
  await setKinds(e, phone, { kinds: ['approach'] });
  assert.equal(startTokens(e, phone), 1, 'still wanted: kept');
  clock += 1;
  await setKinds(e, phone, { kinds: ['notable', 'approach_me'] });
  assert.equal(startTokens(e, phone), 1, 'approaches to the phone itself count too');

  clock += 1;
  await setKinds(e, phone, { kinds: ['helicopter'] });
  assert.equal(startTokens(e, phone), 0, 'no approaches wanted: the start token is forgotten');
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90002', eta_s: 120 })]);
  assert.equal(a.sent.length, 0);
  // Wanting them again is not enough without a fresh start token: the app registers one.
  clock += 1;
  await setKinds(e, phone, { kinds: ['approach'] });
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90003', eta_s: 120 })]);
  assert.equal(a.sent.length, 0, 'wanted, but no start token: none');
  // The app's way back: it registers again, start token and all.
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['approach'], la_start_token: LA_TOKEN })).status, 200);
  assert.equal(startTokens(e, phone), 1, 'kept again');
  clock += 1;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90004', eta_s: 120 })]);
  assert.equal(a.sent.length, 1, 'and countdowns are back');
  assert.ok(a.sent[0].url.endsWith('/3/device/' + LA_TOKEN), 'to the start token');
});

test("a phone whose push token Apple called dead is not told it is registered", async () => {
  const { e } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['helicopter'] });
  e.DB.raw.prepare('UPDATE phones SET token = NULL WHERE id = ?').run(phone.id);
  clock += 1;
  const r = await setKinds(e, phone, { kinds: ['notable'] });
  assert.deepEqual(await r.json(), { ok: true, kinds: ['notable'], registered: false });
  assert.equal(phoneRow(e, phone).kinds, '["notable"]', 'its choice is kept all the same');
});

test('registering keeps a start token only for a phone that wants approaches', async () => {
  const { e } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['approach_me'] });
  clock += 1;
  await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['approach_me'], la_start_token: LA_TOKEN });
  assert.equal(startTokens(e, phone), 1, 'wanted: kept');
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: ['helicopter'], la_start_token: LA_TOKEN })).status, 200);
  assert.equal(startTokens(e, phone), 0, 'sent, but not wanted: dropped');
  clock += 1;
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds: [], la_start_token: LA_TOKEN })).status, 200);
  assert.equal(startTokens(e, phone), 0);
  assert.equal(phoneRow(e, phone).kinds, '[]');
});

test('only a paired phone, signing for itself, with kinds the relay knows, can change its alerts', async () => {
  const { e } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const phone = await pairedPhone(e, u, { kinds: ['helicopter'] });
  const before = { ...phoneRow(e, phone) };
  clock += 1;
  assert.equal((await setKinds(e, await newUnit(), { kinds: ['helicopter'] })).status, 403, 'paired with nothing');
  for (const kinds of [['helicopter', 'everything'], ['test'], 'helicopter', null, 7]) {
    clock += 1;
    const r = await setKinds(e, phone, { kinds });
    assert.equal(r.status, 400, JSON.stringify(kinds));
    assert.deepEqual(await r.json(), { error: 'unknown alert kind' });
  }
  clock += 1;
  assert.equal((await setKinds(e, phone, {})).status, 400, 'no list is not "everything"');

  clock += 1;
  const body = JSON.stringify({ kinds: [] });
  const unsigned = new Request(BASE + '/v1/phone/kinds', { method: 'POST', body, headers: { 'X-FR-Phone': phone.id } });
  assert.equal((await worker.fetch(unsigned, e)).status, 401, 'no signature');
  assert.equal((await setKinds(e, phone, { kinds: [] }, { tamper: JSON.stringify({ kinds: ['emergency'] }) })).status, 401, 'body changed after signing');
  const forged = await signed(await newUnit(), body, { path: '/v1/phone/kinds', as: 'X-FR-Phone' });
  forged.headers.set('X-FR-Phone', phone.id);
  assert.equal((await worker.fetch(forged, e)).status, 401, "another key, this phone's name");
  assert.equal((await setKinds(e, phone, { kinds: [] }, { as: 'X-FR-Unit' })).status, 401, 'signed as a radar');
  assert.equal((await setKinds(e, phone, { kinds: [] }, { method: 'GET' })).status, 404);
  assert.deepEqual({ ...phoneRow(e, phone) }, before, 'none of it changed anything');

  const real = await signed(phone, body, { path: '/v1/phone/kinds', as: 'X-FR-Phone' });
  const again = real.clone();
  assert.equal((await worker.fetch(real, e)).status, 200);
  assert.notEqual((await worker.fetch(again, e)).status, 200, 'the same signed request is taken once');

  clock += 1;
  const old = await setKinds(e, phone, { kinds: ['helicopter', 'lightning'] });
  assert.equal(old.status, 200, 'an old app naming lightning (#132) is not refused');
  assert.deepEqual((await old.json()).kinds, ['helicopter'], 'lightning is left out of its list');
  assert.equal(phoneRow(e, phone).kinds, '["helicopter"]');
});

// ---- the approach countdown by distance (#307) ------------------------------------

const countdownPhone = async (e, u, kinds) => {
  const phone = await pairedPhone(e, u, { kinds });
  clock += 1;
  // a start token of its own, to tell whose countdown a push starts
  phone.la = Buffer.from(crypto.getRandomValues(new Uint8Array(40))).toString('hex');
  assert.equal((await register(e, phone, { token: TOKEN, env: 'sandbox', kinds, la_start_token: phone.la })).status, 200);
  clock += 1;
  return phone;
};
const startsFor = (a, phone) => a.sent.filter(s => s.url.endsWith('/' + phone.la)).map(s => s.body.aps.attributes.hex);

test('the distance is an entry in the kinds list, never an alert of its own', async () => {
  assert.deepEqual(cleanKinds(['approach', 'approach_10mi']), ['approach', 'approach_10mi']);
  assert.deepEqual(cleanKinds(['approach_20mi', 'approach_5mi', 'approach', 'approach_10mi']), ['approach_5mi', 'approach'], 'one at most: the smallest');
  assert.equal(cleanKinds(['approach', 'approach_7mi']), null);
  assert.equal(cleanKinds(['approach', 'toString']), null);
  assert.ok(!cleanKinds(undefined).some(k => /mi$/.test(k)), 'a phone that names no kinds has chosen no distance');
  assert.equal(wantsAnything(['approach_5mi']), false);
  assert.equal(wantsAnything([]), false);
  assert.equal(wantsAnything(['approach', 'approach_5mi']), true);

  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  await pairedPhone(e, u, { kinds: ['approach_5mi'] });
  clock += 1;
  await postEvents(e, u, [{ kind: 'test', ts: clock }]);
  assert.equal(a.sent.length, 0, 'a list of nothing but a distance wants nothing, a test included');
});

test('a radar is told which of its phones chose a distance, and nobody else is', async () => {
  const e = env(), u = await newUnit(), other = await newUnit();
  clock += 1000;
  const five = await pairedPhone(e, u, { kinds: ['approach', 'approach_5mi'] });
  const twenty = await pairedPhone(e, u, { kinds: ['approach_me', 'approach_20mi', 'near_me'] });
  await pairedPhone(e, u, { kinds: ['approach'] });
  await pairedPhone(e, u, { kinds: ['helicopter', 'approach_10mi'] });       // wants no approaches
  await pairedPhone(e, other, { kinds: ['approach', 'approach_10mi'] });
  clock += 1;
  assert.deepEqual(await getAs(e, u, '/v1/unit/locations'), { locations: [], approach_mi: { [five.id]: 5, [twenty.id]: 20 } });
  clock += 1;
  assert.deepEqual((await getAs(e, await newUnit(), '/v1/unit/locations')).approach_mi, {});
  assert.equal((await setKinds(e, five, { kinds: ['approach'] })).status, 200);
  clock += 1;
  assert.deepEqual((await getAs(e, u, '/v1/unit/locations')).approach_mi, { [twenty.id]: 20 }, 'back to the time: gone from the list');
});

test('the rule an approach came by is checked strictly', () => {
  const at = 1_800_000_000;
  const clean = extra => cleanEvent({ kind: 'approach', ts: at, hex: 'a90002', eta_s: 300, ...extra }, at);
  assert.deepEqual(clean({}), { kind: 'approach', ts: at, hex: 'a90002', eta_s: 300 }, 'an older radar names no rule');
  for (const [within_mi, rules] of [[0, []], [0, [5, 20]], [5, [5]], [20, [5, 10, 20]]]) {
    const got = clean({ within_mi, rules });
    assert.deepEqual([got.within_mi, got.rules], [within_mi, rules]);
  }
  for (const bad of [{ within_mi: 0 }, { rules: [5] }, { within_mi: 7, rules: [7] }, { within_mi: 5, rules: [10] }, { within_mi: 5, rules: [] },
    { within_mi: '5', rules: [5] }, { within_mi: 5, rules: '5' }, { within_mi: 5, rules: [5, 5] }, { within_mi: 5, rules: [10, 5] },
    { within_mi: 0, rules: [5, null] }, { within_mi: null, rules: [] }, { within_mi: 5, rules: [5], phone: 'A'.repeat(43) }]) {
    assert.equal(clean(bad), null, JSON.stringify(bad));
  }
  assert.deepEqual(cleanEvent({ kind: 'approach_end', ts: at, hex: 'a90002', within_mi: 5, rules: [5] }, at),
    { kind: 'approach_end', ts: at, hex: 'a90002' }, 'an end is for every rule');
});

test('each phone gets the approach by the rule it chose', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 1000;
  const byTime = await countdownPhone(e, u, ['approach']);
  const five = await countdownPhone(e, u, ['approach', 'approach_5mi']);
  const ten = await countdownPhone(e, u, ['approach', 'approach_10mi']);     // chosen since the radar last asked
  const send = async (hex, extra) => { clock += 5; assert.equal((await postEvents(e, u, [evt({ kind: 'approach', hex, eta_s: 120, ...extra })])).status, 200); };

  await send('a90001', { within_mi: 0, rules: [5, 20] });
  assert.deepEqual([byTime, five, ten].map(p => startsFor(a, p)), [['a90001'], [], ['a90001']],
    'a distance the radar does not run yet falls back to the time rule');
  await send('a90001', { within_mi: 20, rules: [5, 20] });
  await send('a90001', { within_mi: 5, rules: [5, 20] });
  assert.deepEqual([byTime, five, ten].map(p => startsFor(a, p)), [['a90001'], ['a90001'], ['a90001']]);
  await send('a90002', {});
  assert.deepEqual([byTime, five, ten].map(p => startsFor(a, p).at(-1)), ['a90002', 'a90002', 'a90002'], 'an older radar: everyone');

  // every rule met at once, in one request
  clock += 5;
  await postEvents(e, u, [0, 5, 20].map(within_mi => evt({ kind: 'approach', hex: 'a90003', eta_s: 100, within_mi, rules: [5, 20] })));
  assert.deepEqual([byTime, five, ten].map(p => startsFor(a, p).filter(h => h === 'a90003').length), [1, 1, 1]);
});

// The countdown pushes a phone got, in order: 'radar' or 'you' for a start, and which activity an end was for.
const story = a => a.sent.map(s => (s.body.aps.event === 'start' ? s.body.aps.attributes.about : 'end ' + s.url.slice(-2)));
const RADAR_CARD = 'a1'.repeat(40), OWN_CARD = 'b2'.repeat(40);

async function onePhone(kinds, replies) {
  const { e, a } = await pushEnv(replies);
  const u = await newUnit();
  clock += 1000;
  const phone = await countdownPhone(e, u, kinds);
  return {
    e, a, phone,
    send: async (...evs) => { clock += 5; assert.equal((await postEvents(e, u, evs.map(x => evt({ hex: 'a90002', ...x })))).status, 200); },
    report: async token => { clock += 1; return (await asPhone(e, phone, '/v1/phone/activity', { unit: u.id, hex: 'a90002', token })).json(); },
  };
}

test('one countdown per aircraft, whatever rule comes a request later (#307)', async () => {
  const { a, phone, send, report } = await onePhone(['approach', 'approach_10mi']);
  await send({ kind: 'approach', eta_s: 170, within_mi: 0, rules: [] });      // the radar had no distances yet
  assert.deepEqual(await report(RADAR_CARD), { ok: true });
  await send({ kind: 'approach', eta_s: 150, within_mi: 10, rules: [10] });
  assert.equal(startsFor(a, phone).length, 1);
  await send({ kind: 'approach_end' });
  assert.deepEqual(story(a), ['radar', 'end a1'], 'the end reaches it whatever its rule');
  // An end for a pass this phone had no countdown for must not end the next one.
  await send({ kind: 'approach_end' });
  await send({ kind: 'approach', eta_s: 150, within_mi: 10, rules: [10] });
  assert.equal(startsFor(a, phone).length, 2);
  assert.deepEqual(await report(RADAR_CARD), { ok: true }, 'the new countdown runs on');
});

test('the end of the radar\'s approach is not that of a countdown to the phone (#307)', async () => {
  for (const kinds of [['approach_me', 'near_me', 'approach_20mi'], ['approach', 'approach_me', 'near_me']]) {
    const { e, a, phone, send, report } = await onePhone(kinds);
    await send({ kind: 'approach', eta_s: 520, phone: phone.id });
    await report(OWN_CARD);
    clock += 180;
    await send({ kind: 'approach_end' });
    assert.deepEqual(story(a), ['you'], 'it takes nothing about the radar');
    assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activity_ends').get().n, 0, 'nor is it kept for later');
    clock += 390;
    await send({ kind: 'approach_end', phone: phone.id });
    assert.deepEqual(story(a), ['you', 'end b2']);
  }
  // and the other way round: a phone that shares its location for other alerts
  const { a, phone, send, report } = await onePhone(['approach', 'helicopter', 'near_radar', 'near_me']);
  await send({ kind: 'approach', eta_s: 170 });
  await report(RADAR_CARD);
  await send({ kind: 'approach_end', phone: phone.id });
  assert.deepEqual(story(a), ['radar']);
  await send({ kind: 'approach_end' });
  assert.deepEqual(story(a), ['radar', 'end a1']);
});

test('a countdown to the phone takes over from the radar\'s, and runs to its own end (#307)', async () => {
  const { e, a, phone, send, report } = await onePhone(['approach', 'approach_me']);
  await send({ kind: 'approach', eta_s: 180, within_mi: 0, rules: [] });
  await report(RADAR_CARD);
  clock += 150;
  await send({ kind: 'approach', eta_s: 170, phone: phone.id });
  assert.deepEqual(story(a), ['radar', 'you', 'end a1'], 'the new one starts, and the old one comes down');
  assert.equal(a.sent.at(-1).body.aps['dismissal-date'], clock, 'at once');
  clock += 5;
  await send({ kind: 'approach_end' });                                        // before the phone reported the new one
  assert.deepEqual(await report(OWN_CARD), { ok: true });
  await send({ kind: 'approach_end' });
  assert.equal(a.sent.length, 3, 'the radar\'s end leaves it alone, reported or not');
  await send({ kind: 'approach', eta_s: 100, within_mi: 0, rules: [] });
  assert.equal(a.sent.length, 3, 'and so does its approach');
  clock += 100;
  await send({ kind: 'approach_end' }, { kind: 'approach_end', phone: phone.id });
  assert.deepEqual(story(a), ['radar', 'you', 'end a1', 'end b2'], 'its own end ends it, the radar\'s in the same request or not');
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM live_activities').get().n, 0);

  // that pass over, the radar's countdowns start and end as ever
  await send({ kind: 'approach', eta_s: 100, within_mi: 0, rules: [] });
  await report(RADAR_CARD);
  await send({ kind: 'approach_end' });
  assert.deepEqual(story(a).slice(4), ['radar', 'end a1']);
});

test('both in one request: the countdown to the phone', async () => {
  const { a, phone, send, report } = await onePhone(['approach', 'approach_me']);
  await send({ kind: 'approach', eta_s: 60 }, { kind: 'approach', eta_s: 170, phone: phone.id });
  await report(OWN_CARD);
  clock += 110;
  await send({ kind: 'approach_end' });
  assert.deepEqual(story(a), ['you']);
});

test('a countdown to the phone that could not start leaves the radar\'s running', async () => {
  const { a, phone, send, report } = await onePhone(['approach', 'approach_me'], [[200], [500, 'InternalServerError']]);
  await send({ kind: 'approach', eta_s: 180 });
  await report(RADAR_CARD);
  await send({ kind: 'approach', eta_s: 170, phone: phone.id });
  assert.deepEqual(story(a), ['radar', 'you'], 'refused by Apple, so nothing was ended');
});

const DISTANCES = [5, 10, 20];
const pass = i => [0, ...DISTANCES].map(within_mi => evt({ kind: 'approach', hex: (0xa90000 + i).toString(16), eta_s: 120, within_mi, rules: DISTANCES }));
// [ordinary events, those by a distance] so far this hour
const hourCounts = e => {
  const { window_count: n } = e.DB.raw.prepare('SELECT window_count FROM event_senders').get() || { window_count: 0 };
  return [Math.floor(n), Math.round((n % 1) * 1000)];
};

test('a radar at its own hourly cap is not refused, whatever distances its phones chose', async () => {
  const e = env(), u = await newUnit();
  clock += 4000;
  for (const at of [[], ['approach_5mi'], ['approach_10mi'], ['approach_20mi']]) await pairedPhone(e, u, { kinds: ['approach', ...at] });
  // 60 passes: four rules and an end each, 300 events in the hour
  for (let i = 0; i < 60; i += 4) {
    clock += 5;
    assert.equal((await postEvents(e, u, [0, 1, 2, 3].flatMap(k => [...pass(i + k), evt({ kind: 'approach_end', hex: (0xa90000 + i + k).toString(16) })]))).status, 200);
  }
  assert.deepEqual(hourCounts(e), [120, 180]);
  assert.equal(stored(e, u).length, 120, 'those by a distance are not kept');
  clock += 5;
  assert.equal((await postEvents(e, u, [pass(99)[0]])).status, 429, 'and that is the limit');
  await postEvents(e, u, [pass(99)[1]]);
  assert.deepEqual(hourCounts(e), [120, 180], 'by a distance too');
});

test('approaches by a distance and the other events never use each other\'s hourly room', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 4000;
  const phone = await countdownPhone(e, u, ['approach', 'approach_5mi', 'emergency']);
  const far = (n, from) => Array.from({ length: n }, (_, k) => pass(from + k)[1]);
  const send = async evs => { clock += 5; return postEvents(e, u, evs); };
  for (let i = 0; i < 60; i += 20) assert.equal((await send(far(20, i))).status, 200);
  assert.deepEqual(hourCounts(e), [0, 60]);
  const { window_count: plain } = e.DB.raw.prepare('SELECT window_count FROM event_senders').get();
  assert.ok(plain < 1, `an older relay, after a rollback, reads ${plain} as the ordinary count`);
  const r = await send([...far(19, 60), evt({ kind: 'emergency', hex: 'a90fff' })]);
  assert.deepEqual([r.status, (await r.json()).stored], [200, 1], 'those past their room do not hold back an emergency');
  assert.deepEqual(hourCounts(e), [1, 60]);
  const pushes = a.sent.length, starts = startsFor(a, phone).length;
  assert.deepEqual(await (await send(far(1, 90))).json(), { ok: true, stored: 0, phones: 1 });
  assert.equal(a.sent.length, pushes, 'dropped, so not delivered');
  assert.ok(starts > 0);
  // all the ordinary room, still there
  for (let i = 0; i < 119; i += 17) assert.equal((await send(Array.from({ length: 17 }, () => evt({ kind: 'helicopter' })))).status, 200);
  assert.equal((await send([evt({ kind: 'helicopter' })])).status, 429);
  // and the other way round: a new hour, the ordinary room used up first
  clock += 3600;
  for (let i = 0; i < 120; i += 20) assert.equal((await send(Array.from({ length: 20 }, () => evt({ kind: 'helicopter' })))).status, 200);
  assert.equal((await send(far(5, 200))).status, 200);
  assert.deepEqual(hourCounts(e), [120, 5]);
});

test('approaches by a distance are charged for at least the rows they write', async () => {
  const was = SETTLED_BUDGET.step;
  SETTLED_BUDGET.step = 0.1;                            // counts every change, none by chance
  try {
    for (const settled of [true, false]) {
      const { e } = await pushEnv();
      const u = await newUnit();
      clock += 4000;
      for (const at of ['5mi', '5mi', '5mi', '5mi', '10mi', '20mi']) await countdownPhone(e, u, ['approach', `approach_${at}`]);
      if (settled) e.DB.raw.prepare('UPDATE pairings SET created = ?').run(clock - 2 * YOUNG_PAIRING_S);
      const n = sql => e.DB.raw.prepare(sql).get().n;
      const charged = () => n(`SELECT COALESCE(MAX(n), 0) AS n FROM write_budget`);
      const send = async evs => {
        clock += 5;
        const before = [n('SELECT total_changes() AS n'), charged()];
        const req = await signed(u, evBody(evs), { path: '/v1/events' });
        const r = await worker.fetch(new Request(req, { headers: { ...Object.fromEntries(req.headers), 'CF-Connecting-IP': '2001:db8:7::1' } }), e);
        assert.equal(r.status, 200);
        // a settled key's counts are sampled in real use, so they are left out (three here, with IPv6)
        return { rows: n('SELECT total_changes() AS n') - before[0] - (settled ? 3 : 0), charge: Math.round((charged() - before[1]) * 10) };
      };
      const own = settled ? 1 : 3;                      // the radar's row, and a new key's two counts
      for (const [i, phones] of [[1, 4], [2, 1], [3, 1]]) {
        assert.deepEqual(await send([pass(i)[i]]), { rows: own + phones, charge: own + phones }, `settled ${settled}, ${DISTANCES[i - 1]} miles`);
      }
      const together = await send([4, 5, 6].flatMap(k => pass(k).slice(1)));
      assert.ok(together.rows <= together.charge, `${together.rows} rows, charged for ${together.charge}`);
    }
  } finally { SETTLED_BUDGET.step = was; }
});

test('a phone past its hourly pushes has nothing written to it', async () => {
  const { e, a } = await pushEnv();
  const u = await newUnit();
  clock += 4000;
  const phone = await countdownPhone(e, u, ['approach', 'approach_5mi']);
  const send = async i => {
    clock += 5;
    const before = e.DB.raw.prepare('SELECT total_changes() AS n').get().n;
    await postEvents(e, u, [pass(i)[1]]);
    return e.DB.raw.prepare('SELECT total_changes() AS n').get().n - before;
  };
  for (let i = 0; i < PUSHES_PER_HOUR; i++) assert.equal(await send(i), 2, 'the radar\'s row and the phone\'s');
  assert.equal(await send(50), 1, 'the radar\'s alone');
  assert.equal(startsFor(a, phone).length, PUSHES_PER_HOUR);
  assert.equal(e.DB.raw.prepare('SELECT window_count FROM phones WHERE id = ?').get(phone.id).window_count, PUSHES_PER_HOUR);
});

test('an approach by a rule no phone goes by is dropped, and gives no way round the limit', async () => {
  const e = env(), u = await newUnit();
  clock += 4000;
  await pairedPhone(e, u, { kinds: ['approach', 'approach_10mi'] });
  await pairedPhone(e, u, { kinds: ['approach_me', 'near_me', 'approach_5mi'] });       // nothing of the radar's
  clock += 5;
  const r = await postEvents(e, u, pass(0));
  assert.deepEqual(await r.json(), { ok: true, stored: 0, phones: 2 });
  assert.deepEqual(hourCounts(e), [0, 1], 'the 10 mile one alone');
  clock += 5;
  assert.equal((await postEvents(e, u, [pass(1)[1]])).status, 200);
  assert.deepEqual(hourCounts(e), [0, 1], 'the 5 mile one is nobody\'s');
  clock += 5;
  await postEvents(e, u, [evt({ kind: 'approach', hex: 'a90009', eta_s: 120, within_mi: 0, rules: [5] })]);
  assert.deepEqual(stored(e, u).map(x => JSON.parse(x.payload).hex), ['a90009'], 'the time rule\'s, while the radar does not run 10 miles');
  // a flood of the distance a phone did choose
  for (let sent = 0; sent < 400; sent += 20) {
    clock += 5;
    await postEvents(e, u, Array.from({ length: 20 }, (_, k) => pass(sent + k)[2]));
  }
  assert.deepEqual(hourCounts(e), [1, 60], 'one distance, one distance\'s room');
});

test('approaches by a distance use little of the day\'s budget', async () => {
  const e = env(), u = await newUnit();
  clock += 4000;
  await pairedPhone(e, u, { kinds: ['approach', 'approach_5mi'] });
  const from = { headers: { 'CF-Connecting-IP': '198.51.100.90' } };
  clock += 5;
  const body = JSON.stringify({ v: 1, events: [pass(0)[1], pass(1)[1], evt({ kind: 'approach_end' })] });
  const req = await signed(u, body, { path: '/v1/events' });
  const r = await worker.fetch(new Request(req, { headers: { ...Object.fromEntries(req.headers), ...from.headers } }), e);
  assert.equal(r.status, 200);
  assert.deepEqual(e.DB.raw.prepare('SELECT n FROM write_budget').all().map(x => x.n), [1.8], 'one alert, and two of four rows: the radar\'s, the phone\'s and a new key\'s two counts');
});
