// Watch alerts with the app closed (#156, src/watches.js): sealed lists from
// phone to radar, sealed alerts from radar to phone, the push, the catch-up,
// and everything being deleted when it should be. The relay never opens
// either blob, so the tests use blobs of the right size and nothing else.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import worker from '../src/index.js';
import { cleanup } from '../src/cleanup.js';
import * as apns from '../src/apns.js';
import {
  WATCH_BLOB_LENGTHS, WATCH_BODY_MAX, WATCH_TTL_S, WATCH_MIN_GAP_S, WATCH_ALERT_BLOB, WATCH_ALERTS_PER_HOUR,
  WATCH_ALERTS_PER_HOUR_YOUNG, WATCH_SENT_KEEP_S, WATCH_MISSED_MAX, WATCH_PUSH_TTL_S,
  SHOWN_BLOB, YOUNG_PAIRING_S, PUSHES_PER_HOUR_HARD, MAX_BODY, MAX_PHONES_PER_UNIT, MAX_WATCH_LISTS,
} from '../src/limits.js';
import { NEW_KEY_BUDGET, SETTLED_BUDGET, DELETE_ROOM } from '../src/budget.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const path = rel => fileURLToPath(new URL(rel, import.meta.url));
const SCHEMA = path('../schema.sql');
const MIGRATION = path('../migrations/2026-12-23-watch-alerts.sql');
const MIGRATION2 = path('../migrations/2026-12-29-radar-flights.sql');
const BASE = 'https://relay.example';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
const TABLES = ['phone_watches', 'watch_sent'];

let clock = 1_800_000_000, ms = 0;
Date.now = () => clock * 1000 + ms;

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  return { id: b64url(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))), key: kp.privateKey };
}

async function request(who, method, p, body, { ip } = {}) {
  const as = p.startsWith('/v1/unit/') || p === '/v1/events' ? 'X-FR-Unit' : 'X-FR-Phone';
  const text = method === 'GET' ? '' : typeof body === 'string' ? body : JSON.stringify(body);
  const msg = signedMessage(clock, method, p, await sha256Hex(new TextEncoder().encode(text)));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + p, {
    method,
    headers: { [as]: who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig), ...(ip ? { 'CF-Connecting-IP': ip } : {}) },
    ...(method === 'GET' ? {} : { body: text }),
  });
}

const reply = async r => ({ status: r.status, body: await r.json() });
// Each call a second after the last: the same body signed in the same second is a replay.
const call = async (e, who, method, p, body, opts) => {
  clock += 1;
  return reply(await worker.fetch(await request(who, method, p, body, opts), e));
};

const rnd = n => b64url(crypto.getRandomValues(new Uint8Array(n)));
const listBlob = (len = WATCH_BLOB_LENGTHS[0]) => rnd(len).slice(0, len);
const alertBlob = () => rnd(573);
const newAlertKey = () => rnd(16);

const write = (e, phone, unit, blob = listBlob(), extra = {}) => call(e, phone, 'POST', '/v1/phone/watches', { unit: unit.id, blob, ...extra });
const withdraw = (e, phone) => call(e, phone, 'POST', '/v1/phone/watches', { blob: null });
const status = (e, phone, unit, ack = []) => call(e, phone, 'POST', '/v1/phone/watches/status', { unit: unit.id, ack });
const fetchLists = (e, unit) => call(e, unit, 'GET', '/v1/unit/watches');
const alert = (e, unit, phone, rev, key = newAlertKey(), blob = alertBlob()) =>
  call(e, unit, 'POST', '/v1/unit/watch-alert', { phone: phone.id, rev, key, blob });

const rows = (e, t) => e.DB.raw.prepare(`SELECT * FROM ${t}`).all().map(r => ({ ...r }));
const count = (e, t) => e.DB.raw.prepare(`SELECT COUNT(*) AS n FROM ${t}`).get().n;
const sentRow = (e, key) => e.DB.raw.prepare('SELECT * FROM watch_sent WHERE key = ?').get(key);

let pem = null;
async function apnsKey() {
  if (pem) return pem;
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
  return (pem = `-----BEGIN PRIVATE KEY-----\n${der}\n-----END PRIVATE KEY-----\n`); // notsecret
}

// Apple, as a recorder; `apple.how` is the answer to every push from now on.
async function makeEnv(extra = {}) {
  const apple = { how: () => new Response(null, { status: 200 }), sent: [] };
  const e = {
    DB: makeD1(SCHEMA), WATCH_ALERTS: 'owner',
    APNS_KEY: await apnsKey(), APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
    APNS_FETCH: async (url, init) => { apple.sent.push({ url, headers: init.headers, body: JSON.parse(init.body), bytes: init.body.length }); return apple.how(init); },
    ...extra,
  };
  return { e, apple };
}

const TOKEN = 'ab'.repeat(32);
function pair(e, unit, phone, { mine = true, age = YOUNG_PAIRING_S + 60, token = TOKEN } = {}) {
  const db = e.DB.raw;
  db.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)').run(unit.id, phone.id, clock - age);
  if (mine) db.prepare('INSERT OR IGNORE INTO owner_phones (phone, added) VALUES (?, ?)').run(phone.id, clock);
  if (token) db.prepare("INSERT OR IGNORE INTO phones (id, token, env, kinds, updated) VALUES (?, ?, 'sandbox', '[]', ?)").run(phone.id, token, clock);
}

async function world(extra, how) {
  const { e, apple } = await makeEnv(extra);
  const unit = await newKey(), phone = await newKey();
  pair(e, unit, phone, how);
  return { e, apple, unit, phone };
}

// ---- the switch ------------------------------------------------------------------

test('off by default: every path is a 404, nothing is read or written, and an unknown word is off', async () => {
  for (const value of [undefined, '', 'on', 'true', '1', 'Owner', 'owners', ' all']) {
    const { e, apple, unit, phone } = await world({ WATCH_ALERTS: value });
    for (const r of [await write(e, phone, unit), await status(e, phone, unit), await fetchLists(e, unit), await alert(e, unit, phone, 1)]) {
      assert.deepEqual(r, { status: 404, body: { reason: 'off' } }, String(value));
    }
    for (const t of [...TABLES, 'replay_guard']) assert.equal(count(e, t), 0, t);
    assert.equal(apple.sent.length, 0);
  }
});

test('other methods on these paths are not found', async () => {
  const { e, unit, phone } = await world();
  assert.equal((await call(e, phone, 'GET', '/v1/phone/watches')).status, 404);
  assert.equal((await call(e, unit, 'POST', '/v1/unit/watches', {})).status, 404);
  assert.equal((await call(e, unit, 'GET', '/v1/unit/watch-alert')).status, 404);
});

test('"owner" is the maintainer\'s own paired phones; "all" is any paired phone', async () => {
  const { e, unit, phone } = await world();
  const friend = await newKey(), stranger = await newKey();
  pair(e, unit, friend, { mine: false });
  assert.equal((await write(e, phone, unit)).status, 200);
  let r = await write(e, friend, unit);
  assert.equal(r.status, 403);
  assert.equal(r.body.reason, 'not_allowed');
  assert.equal((await status(e, friend, unit)).body.allowed, false);
  assert.equal((await status(e, phone, unit)).body.allowed, true);

  e.WATCH_ALERTS = 'all';
  assert.equal((await status(e, friend, unit)).body.allowed, true);
  const { body } = await write(e, friend, unit);
  assert.equal((await fetchLists(e, unit)).body.watches.length, 2);
  r = await write(e, stranger, unit);
  assert.equal(r.status, 403);
  assert.equal(r.body.reason, 'not_paired');
  assert.equal((await status(e, stranger, unit)).body.allowed, false);

  // Back to "owner": the other phone's list is neither served nor alerted for.
  e.WATCH_ALERTS = 'owner';
  assert.deepEqual((await fetchLists(e, unit)).body.watches.map(w => w.phone), [phone.id]);
  assert.deepEqual(await alert(e, unit, friend, body.rev), { status: 403, body: { reason: 'no_list' } });
  // And "Not mine" closes it for the owner's at once.
  e.DB.raw.prepare('DELETE FROM owner_phones').run();
  assert.equal((await fetchLists(e, unit)).body.watches.length, 0);
});

// ---- the list ------------------------------------------------------------------------

test('a list is stored for seven days, for the radar it names and no other', async () => {
  const { e, unit, phone } = await world();
  const other = await newKey();
  const blob = listBlob();
  const r = await write(e, phone, unit, blob, { expires: 1, until: 9e9, rev: 7 });
  assert.equal(r.status, 200);
  assert.deepEqual(r.body, { ok: true, rev: clock * 1000, expires: clock + WATCH_TTL_S }, 'the request names no expiry of its own');
  assert.deepEqual(rows(e, 'phone_watches'), [{ phone: phone.id, unit: unit.id, blob, rev: r.body.rev,
    expires: r.body.expires, updated: clock, collected: null, shown: null, shown_rev: null }]);
  assert.deepEqual((await fetchLists(e, other)).body, { watches: [] });
  assert.equal(rows(e, 'phone_watches')[0].collected, null, 'another radar\'s poll collects nothing');
  assert.deepEqual((await fetchLists(e, unit)).body, { watches: [{ phone: phone.id, rev: r.body.rev, expires: r.body.expires, blob }] });
  assert.equal((await fetchLists(e, unit)).body.watches.length, 1, 'reading never deletes');
  clock = r.body.expires;
  assert.equal((await fetchLists(e, unit)).body.watches.length, 0, 'and an expired one is not served');
  assert.equal((await status(e, phone, unit)).body.have, false);
});

test('collected is the first fetch of each version, and written once', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  assert.equal((await status(e, phone, unit)).body.collected, null);
  await fetchLists(e, unit);
  const first = clock;
  await fetchLists(e, unit);
  assert.equal((await status(e, phone, unit)).body.collected, first);
  clock += 60;
  await write(e, phone, unit);
  assert.equal((await status(e, phone, unit)).body.collected, null, 'a new version is not collected yet');
});

test('a list replaced while the radar was reading the last one is not marked collected', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  const db = e.DB;
  e.DB = { ...db, batch: async s => { db.raw.prepare('UPDATE phone_watches SET rev = rev + 1').run(); return db.batch(s); } };
  assert.equal((await fetchLists(e, unit)).body.watches.length, 1);
  assert.equal(rows(e, 'phone_watches')[0].collected, null);
});

test('rev always rises, even if the clock does not', async () => {
  const { e, unit, phone } = await world();
  const a = (await write(e, phone, unit)).body.rev;
  e.DB.raw.prepare('UPDATE phone_watches SET rev = ?, updated = 0').run(a + 10_000_000);
  assert.equal((await write(e, phone, unit)).body.rev, a + 10_000_001);
});

test('only the eight sizes are accepted, up to the largest, and only here is a body that long', async () => {
  const { e, unit, phone } = await world();
  for (const len of WATCH_BLOB_LENGTHS) {
    clock += WATCH_MIN_GAP_S;
    assert.equal((await write(e, phone, unit, listBlob(len))).status, 200, String(len));
  }
  clock += WATCH_MIN_GAP_S;
  const good = listBlob();
  for (const blob of [undefined, '', 5, {}, 'A'.repeat(2897), 'A'.repeat(2899), 'A'.repeat(764), good.slice(1) + '=', good.slice(1) + '\n']) {
    const r = await call(e, phone, 'POST', '/v1/phone/watches', { unit: unit.id, blob });
    assert.equal(r.status, 400, JSON.stringify(blob)?.slice(0, 20));
  }
  assert.equal((await call(e, phone, 'POST', '/v1/phone/watches', { blob: good })).status, 400, 'no unit');
  assert.equal((await call(e, phone, 'POST', '/v1/phone/watches', { unit: unit.id, blob: good, pad: 'x'.repeat(WATCH_BODY_MAX) })).status, 413);
  const big = { unit: unit.id, pad: 'x'.repeat(MAX_BODY) };
  assert.equal((await call(e, phone, 'POST', '/v1/phone/watches/status', big)).status, 413);
  assert.equal((await call(e, unit, 'POST', '/v1/unit/watch-alert', big)).status, 413);
  assert.equal((await call(e, phone, 'POST', '/v1/phone/location', big)).status, 413, 'every other route keeps its limit');
});

test('writes have a gap, and choosing another radar replaces the row', async () => {
  const { e, unit, phone } = await world();
  const second = await newKey();
  pair(e, second, phone);
  assert.equal((await write(e, phone, unit)).status, 200);
  const r = await write(e, phone, second);
  assert.equal(r.status, 429);
  assert.equal(r.body.reason, 'too_soon');
  clock += WATCH_MIN_GAP_S;
  assert.equal((await write(e, phone, second)).status, 200);
  assert.deepEqual(rows(e, 'phone_watches').map(x => x.unit), [second.id]);
  assert.equal((await fetchLists(e, unit)).body.watches.length, 0);
});

test('a phone unpaired between the check and the write leaves no list behind', async () => {
  const { e, unit, phone } = await world();
  const db = e.DB;
  e.DB = { ...db, prepare: sql => { if (/INSERT INTO phone_watches/.test(sql)) db.raw.exec('DELETE FROM pairings'); return db.prepare(sql); } };
  const r = await write(e, phone, unit);
  assert.equal(r.status, 403);
  assert.equal(r.body.reason, 'not_paired');
  assert.equal(count(e, 'phone_watches'), 0);
});

test('ten phones\' largest lists fit in what a radar reads', async () => {
  const { e, unit } = await world({ WATCH_ALERTS: 'all' });
  e.DB.raw.exec('DELETE FROM pairings');
  for (let i = 0; i < MAX_PHONES_PER_UNIT; i++) {
    const phone = await newKey();
    pair(e, unit, phone);
    assert.equal((await write(e, phone, unit, listBlob(22012))).status, 200);
  }
  const r = await worker.fetch(await request(unit, 'GET', '/v1/unit/watches'), e);
  const n = (await r.arrayBuffer()).byteLength;
  assert.ok(n > 220_000 && n < 262_144, `${n} bytes`);
});

// ---- withdrawing ----------------------------------------------------------------------

test('withdrawing works with the switch off, unpaired and at once; it clears blobs and keeps keys', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true });
  assert.ok(sentRow(e, key).blob);
  await write(e, phone, unit);
  delete e.WATCH_ALERTS;
  e.DB.raw.exec('DELETE FROM pairings');
  assert.deepEqual(await withdraw(e, phone), { status: 200, body: { ok: true, cleared: true } });
  assert.equal(count(e, 'phone_watches'), 0);
  assert.equal(sentRow(e, key).blob, null);
  // Again: the same answer, and nothing written.
  const before = count(e, 'replay_guard');
  assert.equal((await withdraw(e, phone)).status, 200);
  assert.equal(count(e, 'replay_guard'), before);

  // On again: the same moment is still a repeat.
  e.WATCH_ALERTS = 'owner';
  pair(e, unit, phone);
  const again = (await write(e, phone, unit)).body.rev;
  assert.ok(again > rev);
  assert.deepEqual(await alert(e, unit, phone, again, key), { status: 200, body: { sent: false, reason: 'repeat' } });
  assert.equal(apple.sent.length, 1);
});

// The day's budget of every address here, as used up as it can be.
const useUp = (e, n) => {
  for (const { tag } of e.DB.raw.prepare('SELECT tag FROM write_budget').all()) e.DB.raw.prepare('UPDATE write_budget SET n = ? WHERE tag = ?').run(n, tag);
};

test('with the day\'s budget used up, what deletes something still works, counts, and has an end', async () => {
  const ip = '198.51.100.90', step = SETTLED_BUDGET.step;
  SETTLED_BUDGET.step = 1;
  try {
    for (const age of [60, YOUNG_PAIRING_S + 60]) {
      const cap = age === 60 ? NEW_KEY_BUDGET.addr : SETTLED_BUDGET.key, { e, unit, phone } = await world({}, { age });
      const post = (who, p, body) => call(e, who, 'POST', p, body, { ip });
      const list = () => post(phone, '/v1/phone/watches', { unit: unit.id, blob: listBlob() });
      const place = blob => post(phone, '/v1/phone/location', { unit: unit.id, blob });
      const used = () => e.DB.raw.prepare('SELECT MAX(n) AS n FROM write_budget').get().n;
      const other = await newKey();
      pair(e, unit, other, { age });
      assert.equal((await list()).status, 200);
      assert.equal((await place(rnd(150))).status, 200);
      assert.equal((await post(other, '/v1/phone/register', { token: TOKEN, env: 'sandbox' })).status, 200);
      assert.equal((await post(unit, '/v1/unit/unpair', { phone: (await newKey()).id })).status, 200);
      clock += WATCH_MIN_GAP_S;
      useUp(e, cap);
      assert.equal((await list()).status, 429, 'a new list waits for tomorrow');
      assert.equal((await place(rnd(150))).status, 429);
      const guard = count(e, 'replay_guard');
      assert.equal((await post(other, '/v1/phone/watches', { blob: null })).status, 429, 'nothing held: nothing let through');
      assert.equal(count(e, 'replay_guard'), guard);
      assert.deepEqual(await post(phone, '/v1/phone/watches', { blob: null }), { status: 200, body: { ok: true, cleared: true } });
      assert.equal(count(e, 'phone_watches'), 0);
      assert.equal(used(), cap + 1, 'it counts');
      assert.equal((await place(null)).status, 200);
      assert.equal(count(e, 'phone_locations'), 0);
      assert.equal((await post(phone, '/v1/phone/unpair', { unit: unit.id })).status, 200);
      useUp(e, cap * (1 + DELETE_ROOM));
      assert.equal((await post(other, '/v1/phone/unpair', { unit: unit.id })).status, 429, 'to an end');
      useUp(e, cap);
      const r = await post(unit, '/v1/unit/unpair', { phone: other.id });
      assert.equal(r.status, 200, JSON.stringify(r.body));
      assert.equal(count(e, 'pairings'), 0);
    }
  } finally { SETTLED_BUDGET.step = step; }
});

test('lists have a number: one more waits or takes an expired or a new phone\'s place; a renewal and a withdrawal never do', async () => {
  const { e, unit, phone } = await world();
  assert.equal((await write(e, phone, unit)).status, 200);
  const far = await newKey(), put = e.DB.raw.prepare('INSERT INTO phone_watches (phone, unit, blob, updated, expires, rev) VALUES (?, ?, ?, ?, ?, 1)');
  const settle = e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)');
  e.DB.raw.exec('BEGIN');
  for (let i = 1; i < MAX_WATCH_LISTS; i++) {
    const id = String(i).padStart(43, 'q');
    put.run(id, far.id, 'x', clock, clock + WATCH_TTL_S);
    settle.run(far.id, id, clock - YOUNG_PAIRING_S - 60);
  }
  e.DB.raw.exec('COMMIT');
  const has = p => e.DB.raw.prepare('SELECT COUNT(*) AS n FROM phone_watches WHERE phone = ?').get(p).n === 1;
  const settled = await newKey(), young = await newKey();
  pair(e, unit, settled);
  pair(e, unit, young, { age: 60 });
  const guard = count(e, 'replay_guard');
  for (const p of [settled, young]) assert.deepEqual([(await write(e, p, unit)).status, has(p.id)], [503, false]);
  assert.equal(count(e, 'replay_guard'), guard, 'a refusal writes nothing');
  clock += WATCH_MIN_GAP_S;
  assert.equal((await write(e, phone, unit)).status, 200, 'a renewal');
  assert.equal((await withdraw(e, phone)).status, 200, 'a withdrawal');
  assert.equal((await write(e, young, unit)).status, 200, 'the free place goes to anyone');
  assert.equal((await write(e, settled, unit)).status, 200, 'a settled pairing comes before a new one');
  assert.deepEqual([has(young.id), has(settled.id), count(e, 'phone_watches')], [false, true, MAX_WATCH_LISTS]);
  e.DB.raw.prepare('UPDATE phone_watches SET expires = ? WHERE phone = ?').run(clock, '1'.padStart(43, 'q'));
  assert.equal((await write(e, young, unit)).status, 200, 'one past its time makes room for anyone');
  assert.deepEqual([has(young.id), has('1'.padStart(43, 'q')), count(e, 'phone_watches')], [true, false, MAX_WATCH_LISTS]);
});

test('a withdrawal takes nothing of another phone\'s, and a used request is refused', async () => {
  const { e, unit, phone } = await world();
  const second = await newKey();
  pair(e, unit, second);
  await write(e, phone, unit);
  clock += 1;
  const req = await request(second, 'POST', '/v1/phone/watches', { unit: unit.id, blob: listBlob() });
  const copy = req.clone();
  assert.equal((await worker.fetch(req, e)).status, 200);
  assert.equal((await withdraw(e, second)).status, 200);
  assert.deepEqual(rows(e, 'phone_watches').map(r => r.phone), [phone.id]);
  const r = await reply(await worker.fetch(copy, e));
  assert.equal(r.status, 409, 'a withdrawn list can\'t be put back by repeating the request');
  assert.equal(r.body.reason, undefined, 'the replay guard gives no reason, so a radar can tell it apart');
});

// ---- the alert: every row of the table ---------------------------------------------------

test('an alert is pushed once, sealed, with the same words, priority and lifetime for every moment', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey(), blob = alertBlob();
  assert.equal(blob.length, WATCH_ALERT_BLOB);
  assert.deepEqual(await alert(e, unit, phone, rev, key, blob), { status: 200, body: { sent: true } });
  assert.equal(apple.sent.length, 1);
  const [push] = apple.sent;
  assert.equal(push.url, `https://api.sandbox.push.apple.com/3/device/${TOKEN}`);
  assert.deepEqual(push.body, {
    aps: { alert: { title: 'StratoScan', body: 'A flight or aircraft has news' }, sound: 'default',
           'thread-id': 'watch', 'interruption-level': 'active', 'mutable-content': 1 },
    stratoscan: { kind: 'watch', key, blob },
  });
  assert.equal(push.headers['apns-collapse-id'], key);
  assert.equal(push.headers['apns-priority'], '10');
  assert.equal(push.headers['apns-expiration'], String(clock + WATCH_PUSH_TTL_S));
  assert.equal(push.headers['apns-push-type'], 'alert');
  assert.equal(push.headers['apns-topic'], 'com.example.stratoscan');
  assert.ok(push.bytes < 1100, `${push.bytes} bytes of Apple's 4,096`);
  assert.deepEqual(rows(e, 'watch_sent'), [{ phone: phone.id, key, at: clock, blob }]);
  assert.equal(e.DB.raw.prepare('SELECT window_count FROM phones').get().window_count, 1, 'it counts in the phone\'s hour');
  assert.equal(count(e, 'events'), 0, 'never an event');
  assert.equal(count(e, 'event_senders'), 0);

  assert.deepEqual(await alert(e, unit, phone, rev, key, alertBlob()), { status: 200, body: { sent: false, reason: 'repeat' } });
  assert.equal(apple.sent.length, 1);
  assert.equal(sentRow(e, key).blob, blob, 'the first copy stays');
});

test('ordinary pushes keep their own priority and lifetime', async () => {
  const seen = [];
  const env = { APNS_KEY: await apnsKey(), APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan' };
  for (const kind of ['emergency', 'helicopter']) {
    await apns.send(env, { token: TOKEN, env: 'production' }, apns.notificationFor({ kind, hex: 'a00001' }, 'u'), 1000,
      async (_, init) => { seen.push([init.headers['apns-priority'], init.headers['apns-expiration']]); return new Response(null, { status: 200 }); });
  }
  assert.deepEqual(seen, [['10', '4600'], ['5', '1600']]);
});

test('a malformed alert is 400, whatever part is wrong', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const good = { phone: phone.id, rev, key: newAlertKey(), blob: alertBlob() };
  for (const wrong of [{ phone: undefined }, { phone: 'x' }, { rev: undefined }, { rev: String(rev) }, { rev: rev + 0.5 }, { rev: -1 }, { rev: 1e300 },
    { key: undefined }, { key: good.key.slice(1) }, { key: 'A'.repeat(21) + 'B' }, { key: ['A'] }, { key: 'A'.repeat(21) + '/' },
    { blob: undefined }, { blob: null }, { blob: good.blob.slice(1) }, { blob: good.blob + 'A' }, { blob: good.blob.slice(1) + '+' }]) {
    const r = await call(e, unit, 'POST', '/v1/unit/watch-alert', { ...good, ...wrong });
    assert.equal(r.status, 400, JSON.stringify(wrong).slice(0, 40));
  }
  for (const text of ['[]', 'nope', 'null']) assert.equal((await call(e, unit, 'POST', '/v1/unit/watch-alert', text)).status, 400);
  assert.equal(apple.sent.length, 0);
  assert.equal(count(e, 'watch_sent'), 0);
  assert.deepEqual((await call(e, unit, 'POST', '/v1/unit/watch-alert', { ...good, note: 'landed at RDU' })).body, { sent: true });
  assert.ok(!JSON.stringify([apple.sent, rows(e, 'watch_sent')]).includes('landed at RDU'), 'a field it doesn\'t know goes nowhere');
});

test('not paired, no list, and a changed list are told apart', async () => {
  const { e, apple, unit, phone } = await world();
  const second = await newKey(), other = await newKey();
  assert.deepEqual(await alert(e, unit, phone, 1), { status: 403, body: { reason: 'no_list' } });
  const { body: { rev } } = await write(e, phone, unit);
  assert.deepEqual(await alert(e, other, phone, rev), { status: 403, body: { reason: 'not_paired' } }, 'a radar the phone isn\'t paired with');
  assert.deepEqual(await alert(e, unit, second, rev), { status: 403, body: { reason: 'not_paired' } });
  pair(e, other, phone);
  assert.deepEqual(await alert(e, other, phone, rev), { status: 403, body: { reason: 'no_list' } }, 'paired, but the list is for another radar');
  assert.deepEqual(await alert(e, unit, phone, rev - 1), { status: 409, body: { reason: 'list_changed' } });
  clock += WATCH_TTL_S;
  assert.deepEqual(await alert(e, unit, phone, rev), { status: 403, body: { reason: 'no_list' } }, 'an expired list');
  assert.equal(apple.sent.length, 0);
  assert.equal(count(e, 'watch_sent'), 0);
});

test('a second phone gets nothing of the first\'s', async () => {
  const { e, apple, unit, phone } = await world();
  const second = await newKey();
  pair(e, unit, second, { token: 'cd'.repeat(32) });
  const { body: { rev } } = await write(e, phone, unit);
  await write(e, second, unit);
  await alert(e, unit, phone, rev);
  assert.deepEqual(apple.sent.map(s => s.url.slice(-64)), [TOKEN]);
  assert.equal((await status(e, second, unit)).body.missed.length, 0);
  assert.equal((await status(e, phone, unit)).body.missed.length, 1);
});

test('twenty an hour, five for a pairing under a day old, and the hard sixty', async () => {
  for (const [age, cap] of [[YOUNG_PAIRING_S + 60, WATCH_ALERTS_PER_HOUR], [60, WATCH_ALERTS_PER_HOUR_YOUNG]]) {
    const { e, apple, unit, phone } = await world({}, { age });
    const { body: { rev } } = await write(e, phone, unit);
    for (let i = 0; i < cap; i++) {
      clock += 5;
      assert.deepEqual((await alert(e, unit, phone, rev)).body, { sent: true }, `${i + 1} of ${cap}`);
    }
    const guard = count(e, 'replay_guard');
    assert.deepEqual(await alert(e, unit, phone, rev), { status: 429, body: { reason: 'limit' } });
    assert.equal(count(e, 'replay_guard'), guard, 'a refusal writes nothing');
    assert.equal(apple.sent.length, cap);
    const known = rows(e, 'watch_sent')[0].key;
    assert.equal((await alert(e, unit, phone, rev, known)).body.reason, 'repeat', 'a repeat is said before the limit');
    clock += 3600;
    assert.deepEqual((await alert(e, unit, phone, rev)).body, { sent: true }, 'an hour later');
  }
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  e.DB.raw.prepare('UPDATE phones SET window_start = ?, window_count = ?').run(clock, 31);
  assert.deepEqual((await alert(e, unit, phone, rev)).body, { sent: true }, 'past the ordinary thirty');
  e.DB.raw.prepare('UPDATE phones SET window_count = ?').run(PUSHES_PER_HOUR_HARD);
  assert.deepEqual(await alert(e, unit, phone, rev), { status: 429, body: { reason: 'limit' } });
  assert.equal(apple.sent.length, 1);
  assert.equal(count(e, 'watch_sent'), 1);
});

test('no push token, or one Apple calls dead: kept for the app to collect', async () => {
  const { e, apple, unit, phone } = await world({}, { token: null });
  const { body: { rev } } = await write(e, phone, unit);
  const none = { status: 200, body: { sent: false, reason: 'no_token' } };
  assert.deepEqual(await alert(e, unit, phone, rev), none, 'never registered');
  e.DB.raw.prepare("INSERT INTO phones (id, token, env, kinds, updated) VALUES (?, ?, 'production', '[]', 0)").run(phone.id, TOKEN);
  apple.how = () => new Response('{"reason":"Unregistered"}', { status: 410 });
  assert.deepEqual(await alert(e, unit, phone, rev), none, 'dead');
  assert.equal(e.DB.raw.prepare('SELECT token FROM phones').get().token, null, 'and forgotten');
  assert.deepEqual(await alert(e, unit, phone, rev), none, 'registered once, no token now');
  assert.equal(apple.sent.length, 1);
  delete e.APNS_KEY;
  e.DB.raw.prepare('UPDATE phones SET token = ?').run(TOKEN);
  assert.deepEqual(await alert(e, unit, phone, rev), none, 'a relay with no push set up');
  assert.equal((await status(e, phone, unit)).body.missed.length, 4);
});

test('Apple refusing, unreachable or slow is 502 and stores nothing, so the retry goes through', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  const failed = { status: 502, body: { reason: 'apple' } };
  apple.how = () => new Response('{"reason":"InternalServerError"}', { status: 500 });
  assert.deepEqual(await alert(e, unit, phone, rev, key), failed);
  apple.how = () => { throw new Error('unreachable'); };
  assert.deepEqual(await alert(e, unit, phone, rev, key), failed);
  // Slow: given up on by the watch alerts' own, shorter limit.
  const shipped = apns.tune.watchMs;
  assert.ok(shipped <= 6000, 'the radar gives up on the relay at 10 s');
  assert.ok(shipped >= apns.tune.sendMs / 10);
  apns.tune.watchMs = 1100;
  apple.how = init => new Promise((_, no) => {
    const keep = setTimeout(() => {}, 5000);
    init.signal.addEventListener('abort', () => { clearTimeout(keep); no(init.signal.reason); });
  });
  const t0 = performance.now();
  assert.deepEqual(await alert(e, unit, phone, rev, key), failed);
  assert.ok(performance.now() - t0 < 3000);
  apns.tune.watchMs = shipped;
  assert.equal(sentRow(e, key), undefined, 'neither the key nor the sealed alert');
  assert.deepEqual(rows(e, 'watch_sent').map(r => [r.key.slice(0, 4), r.blob]), Array(3).fill(['try-', null]), 'only that there was a try');
  assert.deepEqual((await status(e, phone, unit)).body.missed, []);
  assert.equal(e.DB.raw.prepare('SELECT window_count FROM phones').get().window_count, 3, 'each try counts toward the hard limit');
  apple.how = () => new Response(null, { status: 200 });
  assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true });
});

test('a list withdrawn, or a phone unpaired, while Apple was answering keeps no sealed alert', async () => {
  const { e, apple, unit, phone } = await world();
  let { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  apple.how = async () => { assert.equal((await withdraw(e, phone)).status, 200); return new Response(null, { status: 200 }); };
  assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true });
  assert.equal(sentRow(e, key).blob, null, 'the key alone');
  ({ body: { rev } } = await write(e, phone, unit));
  apple.how = () => { e.DB.raw.exec('DELETE FROM pairings; DELETE FROM watch_sent'); return new Response(null, { status: 200 }); };
  assert.deepEqual((await alert(e, unit, phone, rev)).body, { sent: true });
  assert.equal(count(e, 'watch_sent'), 0);
});

// ---- many at once, hang-ups and failures -----------------------------------------------------

// Signed one by one, then all sent at once, with a database slow enough to
// read that every request has made its checks before any has written.
async function atOnce(e, unit, phone, rev, keys, ctx) {
  const db = e.DB;
  const slow = (sql, st) => ({ ...st, bind: (...a) => slow(sql, st.bind(...a)),
    first: async () => {
      const row = await st.first();
      if (/^\s*SELECT/.test(sql)) await new Promise(ok => setTimeout(ok, 25));
      return row;
    } });
  e = { ...e, DB: { ...db, prepare: sql => slow(sql, db.prepare(sql)) } };
  const reqs = [];
  for (const key of keys) {
    reqs.push(await request(unit, 'POST', '/v1/unit/watch-alert', { phone: phone.id, rev, key, blob: alertBlob() }));
  }
  return Promise.all(reqs.map(async r => reply(await worker.fetch(r, e, ctx))));
}
const windowCount = e => e.DB.raw.prepare('SELECT window_count FROM phones').get().window_count;
const slowly = (status = 200) => () => new Promise(ok => setTimeout(() => ok(new Response(status === 200 ? null : '{}', { status })), 40));
const answers = rs => rs.reduce((n, r) => { const k = r.body.reason || (r.body.sent ? 'sent' : r.body.error); n[k] = (n[k] || 0) + 1; return n; }, {});

test('alerts sent all at once: one moment goes out once, and no more than the caps allow', async () => {
  for (const [age, cap] of [[60, WATCH_ALERTS_PER_HOUR_YOUNG], [YOUNG_PAIRING_S + 60, WATCH_ALERTS_PER_HOUR]]) {
    const { e, apple, unit, phone } = await world({}, { age });
    const { body: { rev } } = await write(e, phone, unit);
    apple.how = slowly();
    const same = await atOnce(e, unit, phone, rev, Array(25).fill(newAlertKey()));
    assert.deepEqual(answers(same), { sent: 1, repeat: 24 });
    assert.equal(apple.sent.length, 1);
    clock += 60;               // past the 30 a minute any one key may send
    const many = await atOnce(e, unit, phone, rev, Array.from({ length: 25 }, newAlertKey));
    assert.deepEqual(answers(many), { sent: cap - 1, limit: 26 - cap });
    assert.equal(apple.sent.length, cap);
    assert.equal(windowCount(e), cap, 'every push is counted');
    assert.equal(count(e, 'watch_sent'), cap);
  }
});

test('the hard sixty holds for alerts sent at once, and another delivery\'s count is not undone', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  e.DB.raw.prepare('UPDATE phones SET window_start = ?, window_count = ?').run(clock, PUSHES_PER_HOUR_HARD - 3);
  apple.how = slowly();
  assert.deepEqual(answers(await atOnce(e, unit, phone, rev, Array.from({ length: 10 }, newAlertKey))), { sent: 3, limit: 7 });
  assert.equal(windowCount(e), PUSHES_PER_HOUR_HARD);
  assert.equal(count(e, 'watch_sent'), 3, 'one refused at the hard limit can be sent later');
  // An event delivery finishing while Apple has the alert.
  e.DB.raw.prepare('UPDATE phones SET window_count = 4').run();
  apple.how = () => { e.DB.raw.exec('UPDATE phones SET window_count = window_count + 2'); return new Response(null, { status: 200 }); };
  assert.deepEqual((await alert(e, unit, phone, rev)).body, { sent: true });
  assert.equal(windowCount(e), 7);
});

test('a list changed or withdrawn between the check and the push sends nothing, and says why', async () => {
  for (const [sql, want] of [
    ['UPDATE phone_watches SET rev = rev + 1', { status: 409, body: { reason: 'list_changed' } }],
    ['DELETE FROM phone_watches', { status: 403, body: { reason: 'no_list' } }],
    ['DELETE FROM pairings', { status: 403, body: { reason: 'not_paired' } }],
  ]) {
    const { e, apple, unit, phone } = await world();
    const { body: { rev } } = await write(e, phone, unit);
    const db = e.DB;
    e.DB = { ...db, prepare: q => { if (/INSERT INTO watch_sent/.test(q)) db.raw.exec(sql); return db.prepare(q); } };
    assert.deepEqual(await alert(e, unit, phone, rev), want);
    assert.equal(apple.sent.length, 0);
    assert.equal(count(e, 'watch_sent'), 0);
  }
});

test('a radar that hangs up while Apple is answering has still used its key and its allowance', async () => {
  // The runtime stops a handler whose client is gone, unless waitUntil holds
  // the work. Apple never answers here, as if everything after stopped.
  const { e, apple, unit, phone } = await world({}, { age: 60 });
  const { body: { rev } } = await write(e, phone, unit);
  apple.how = () => new Promise(() => {});
  const held = [];
  for (let i = 0; i < 12; i++) {
    clock += 1;
    const req = await request(unit, 'POST', '/v1/unit/watch-alert', { phone: phone.id, rev, key: newAlertKey(), blob: alertBlob() });
    worker.fetch(req, e, { waitUntil: p => held.push(p) });
    await new Promise(ok => setTimeout(ok, 5));
  }
  assert.equal(apple.sent.length, WATCH_ALERTS_PER_HOUR_YOUNG);
  assert.equal(held.length, WATCH_ALERTS_PER_HOUR_YOUNG, 'each is held open to finish');
  assert.equal(windowCount(e), WATCH_ALERTS_PER_HOUR_YOUNG);
  assert.equal((await status(e, phone, unit)).body.missed.length, WATCH_ALERTS_PER_HOUR_YOUNG, 'and the app can still collect them');
});

test('the work given to waitUntil finishes the alert, and never rejects', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const held = [], ctx = { waitUntil: p => held.push(p) };
  apple.how = slowly(500);
  const [r] = await atOnce(e, unit, phone, rev, [newAlertKey()], ctx);
  assert.deepEqual(r, { status: 502, body: { reason: 'apple' } });
  assert.equal(held.length, 1);
  await held[0];
  const db = e.DB;
  e.DB = { ...db, prepare: q => { if (/INSERT INTO watch_sent/.test(q)) throw new Error('database is down'); return db.prepare(q); } };
  await assert.rejects(atOnce(e, unit, phone, rev, [newAlertKey()], ctx), /database is down/);
  await held[1];
});

test('with Apple failing throughout, tries stop at the cap and an emergency still goes out', async () => {
  for (const [age, cap] of [[60, WATCH_ALERTS_PER_HOUR_YOUNG], [YOUNG_PAIRING_S + 60, WATCH_ALERTS_PER_HOUR]]) {
    const { e, apple, unit, phone } = await world({}, { age });
    e.DB.raw.prepare("UPDATE phones SET kinds = '[\"emergency\"]'").run();
    const { body: { rev } } = await write(e, phone, unit);
    apple.how = () => new Response('{"reason":"InternalServerError"}', { status: 500 });
    const key = newAlertKey(), got = [];
    for (let i = 0; i < 60; i++) { clock += 5; got.push(await alert(e, unit, phone, rev, i % 2 ? key : newAlertKey())); }
    assert.deepEqual(answers(got), { apple: cap, limit: 60 - cap });
    assert.equal(windowCount(e), cap);
    apple.how = () => new Response(null, { status: 200 });
    const before = apple.sent.length;
    await call(e, unit, 'POST', '/v1/events', { v: 1, events: [{ kind: 'emergency', ts: clock, hex: 'a00001', squawk: '7700' }] });
    assert.equal(apple.sent.length, before + 1);
    clock += 3600;
    assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true }, 'the alert itself goes once the hour is over');
  }
});

// The database, failing `times` times on statements that match.
function failing(e, pattern, times = Infinity) {
  const db = e.DB;
  e.DB = { ...db, prepare: q => {
    if (!pattern.test(q)) return db.prepare(q);
    const s = db.prepare(q);
    const wrap = st => ({ ...st, bind: (...a) => wrap(st.bind(...a)),
      run: async () => { if (times-- > 0) throw new Error('database is down'); return st.run(); },
      first: async () => { if (times-- > 0) throw new Error('database is down'); return st.first(); } });
    return wrap(s);
  } };
  return () => { e.DB = db; };
}

test('once Apple has accepted, nothing is left to write; a failure before it pushes nothing', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  let key = newAlertKey(), heal;
  apple.how = () => { heal = failing(e, /./); return new Response(null, { status: 200 }); };
  assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true });
  heal();
  assert.equal((await alert(e, unit, phone, rev, key)).body.reason, 'repeat');
  assert.equal(windowCount(e), 1);
  assert.ok(sentRow(e, key).blob);

  apple.how = () => new Response(null, { status: 200 });
  for (const pattern of [/INSERT INTO watch_sent/, /UPDATE phones/]) {
    key = newAlertKey();
    const was = apple.sent.length;
    heal = failing(e, pattern);
    await assert.rejects(alert(e, unit, phone, rev, key), /database is down/);
    heal();
    assert.equal(apple.sent.length, was);
    assert.deepEqual((await alert(e, unit, phone, rev, key)).body, { sent: true }, 'so the retry goes through');
    assert.equal(apple.sent.length, was + 1);
  }
});

test('with no push token, a copy that can\'t be stored is a failure, not an answer', async () => {
  const { e, unit, phone } = await world({}, { token: null });
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey(), heal = failing(e, /INSERT INTO watch_sent/);
  await assert.rejects(alert(e, unit, phone, rev, key), /database is down/);
  heal();
  assert.equal((await alert(e, unit, phone, rev, key)).body.reason, 'no_token');
  assert.ok(sentRow(e, key).blob);
});

test('after Apple refuses, freeing the key is tried twice; failing that, the app collects the alert', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  for (const [times, want] of [[1, { sent: true }], [2, { sent: false, reason: 'repeat' }]]) {
    const key = newAlertKey();
    apple.how = () => new Response('{}', { status: 500 });
    const heal = failing(e, /SET key = 'try-'/, times);
    assert.deepEqual(await alert(e, unit, phone, rev, key), { status: 502, body: { reason: 'apple' } });
    heal();
    apple.how = () => new Response(null, { status: 200 });
    assert.deepEqual((await alert(e, unit, phone, rev, key)).body, want);
    assert.ok(sentRow(e, key).blob);
  }
});

test('a token registered while Apple was calling the last one dead is kept', async () => {
  const { e, apple, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const fresh = 'cd'.repeat(32);
  apple.how = () => { e.DB.raw.prepare('UPDATE phones SET token = ?').run(fresh); return new Response('{}', { status: 410 }); };
  assert.equal((await alert(e, unit, phone, rev)).body.reason, 'no_token');
  assert.equal(e.DB.raw.prepare('SELECT token FROM phones').get().token, fresh);
});

test('a withdrawal that found nothing, and a list refused as too soon, can\'t be repeated later', async () => {
  const { e, unit, phone } = await world();
  const make = async body => { clock += 1; const r = await request(phone, 'POST', '/v1/phone/watches', body); return [r, r.clone()]; };
  const send = async r => reply(await worker.fetch(r, e));
  const [first, firstAgain] = await make({ blob: null });
  assert.deepEqual(await send(first), { status: 200, body: { ok: true, cleared: true } });
  assert.equal((await write(e, phone, unit)).status, 200);
  assert.equal((await send(firstAgain)).status, 409);
  assert.equal(count(e, 'phone_watches'), 1);

  const [b, bAgain] = await make({ unit: unit.id, blob: listBlob() });
  assert.deepEqual(await send(b), { status: 429, body: { error: 'too soon', reason: 'too_soon' } });
  clock += WATCH_MIN_GAP_S;
  const newest = listBlob();
  assert.equal((await write(e, phone, unit, newest)).status, 200);
  clock += WATCH_MIN_GAP_S;
  assert.equal((await send(bAgain)).status, 409);
  assert.equal(rows(e, 'phone_watches')[0].blob, newest);
});

// ---- the catch-up -------------------------------------------------------------------------

test('status says what is held; missed alerts come back until acknowledged', async () => {
  const { e, unit, phone } = await world();
  assert.deepEqual(await status(e, phone, unit), { status: 200, body: { allowed: true, have: false, unit: null, rev: null, expires: null, collected: null, missed: [] } });
  const { body: { rev, expires } } = await write(e, phone, unit);
  await fetchLists(e, unit);
  const collected = clock;
  const sent = [];
  for (let i = 0; i < 12; i++) {
    const key = newAlertKey(), blob = alertBlob();
    await alert(e, unit, phone, rev, key, blob);
    sent.unshift({ key, at: clock, blob });
  }
  let r = (await status(e, phone, unit)).body;
  assert.deepEqual(r, { allowed: true, have: true, unit: unit.id, rev, expires, collected, missed: sent.slice(0, WATCH_MISSED_MAX) }, 'the newest ten, newest first');
  assert.deepEqual((await status(e, phone, unit)).body.missed, r.missed, 'asking is not acknowledging');
  r = (await status(e, phone, unit, sent.slice(0, 10).map(s => s.key))).body;
  assert.deepEqual(r.missed, sent.slice(10), 'the older two are next');
  assert.equal(sentRow(e, sent[0].key).blob, null);
  assert.equal((await alert(e, unit, phone, rev, sent[0].key)).body.reason, 'repeat', 'an acknowledged moment is still not sent again');
  r = (await status(e, phone, unit, [sent[10].key, sent[11].key, newAlertKey()])).body;
  assert.deepEqual(r.missed, [], 'an unknown key is no error');
});

test('a status with nothing to clear writes nothing; one that clears is accepted once', async () => {
  const { e, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  await alert(e, unit, phone, rev, key);
  const guard = count(e, 'replay_guard');
  await status(e, phone, unit);
  await status(e, phone, unit, [newAlertKey()]);
  assert.equal(count(e, 'replay_guard'), guard);
  await status(e, phone, unit, [key]);
  assert.equal(count(e, 'replay_guard'), guard + 1);
  await status(e, phone, unit, [key]);
  assert.equal(count(e, 'replay_guard'), guard + 1, 'already cleared');
});

test('a status names a unit, and at most twenty real keys', async () => {
  const { e, unit, phone } = await world();
  const ask = body => call(e, phone, 'POST', '/v1/phone/watches/status', body);
  assert.equal((await ask({ ack: [] })).status, 400);
  assert.equal((await ask({ unit: unit.id, ack: 'x' })).status, 400);
  assert.equal((await ask({ unit: unit.id, ack: ['x'] })).status, 400);
  assert.equal((await ask({ unit: unit.id, ack: Array.from({ length: 21 }, newAlertKey) })).status, 400);
  assert.equal((await ask({ unit: unit.id, ack: Array.from({ length: 20 }, newAlertKey) })).status, 200);
  assert.equal((await ask({ unit: unit.id })).status, 200, 'none to acknowledge');
});

test('one phone cannot read or acknowledge another\'s alerts', async () => {
  const { e, unit, phone } = await world();
  const second = await newKey();
  pair(e, unit, second);
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  await alert(e, unit, phone, rev, key);
  assert.deepEqual((await status(e, second, unit, [key])).body.missed, []);
  assert.ok(sentRow(e, key).blob);
});

test('a day later an alert is gone, without waiting for the cron', async () => {
  const { e, unit, phone } = await world();
  let { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  await alert(e, unit, phone, rev, key);
  const at = clock;
  clock = at + WATCH_SENT_KEEP_S - 1;
  assert.equal((await status(e, phone, unit)).body.missed.length, 1, 'to the end of the day');
  assert.deepEqual((await status(e, phone, unit)).body.missed, []);
  assert.equal(count(e, 'watch_sent'), 0, 'a status deletes it');

  await alert(e, unit, phone, rev, key);
  clock += WATCH_SENT_KEEP_S + 1;
  assert.deepEqual((await alert(e, unit, phone, rev, newAlertKey())).body, { sent: true });
  assert.equal(count(e, 'watch_sent'), 1, 'and so does an alert');

  // One that is refused as a repeat, too.
  const now = rows(e, 'watch_sent')[0].key;
  e.DB.raw.prepare("INSERT INTO watch_sent (phone, key, at, blob) VALUES (?, 'old', ?, 'x')").run(phone.id, clock - WATCH_SENT_KEEP_S - 5);
  assert.equal((await alert(e, unit, phone, rev, now)).body.reason, 'repeat');
  assert.equal(sentRow(e, 'old'), undefined);
});

test('a collected-by-nobody alert or list is never handed out late, and a cleanup deletes it', async () => {
  const { e, unit, phone } = await world();
  const { body: { rev, expires } } = await write(e, phone, unit);
  await alert(e, unit, phone, rev);
  const at = clock;
  await cleanup(e.DB, at + WATCH_SENT_KEEP_S - 10);
  assert.equal(count(e, 'watch_sent'), 1, 'not a day old yet');
  await cleanup(e.DB, at + 2 * 86400 - 10);
  assert.equal(count(e, 'watch_sent'), 0, 'gone');
  assert.equal(count(e, 'phone_watches'), 1);
  await cleanup(e.DB, expires);
  assert.equal(count(e, 'phone_watches'), 0);
});

// ---- deletion ------------------------------------------------------------------------------

test('unpairing, from either side, deletes the list and the phone\'s alerts', async () => {
  for (const how of ['phone', 'unit', 'unit all']) {
    const { e, unit, phone } = await world();
    const second = await newKey();
    pair(e, unit, second);
    const { body: { rev } } = await write(e, phone, unit);
    await alert(e, unit, phone, rev);
    await write(e, second, unit);
    delete e.WATCH_ALERTS;             // with the switch off, too
    const r = how === 'phone' ? await call(e, phone, 'POST', '/v1/phone/unpair', { unit: unit.id })
      : await call(e, unit, 'POST', '/v1/unit/unpair', how === 'unit' ? { phone: phone.id } : { all: true });
    assert.equal(r.status, 200, how);
    assert.deepEqual(rows(e, 'phone_watches').map(x => x.phone), how === 'unit all' ? [] : [second.id], how);
    assert.equal(count(e, 'watch_sent'), 0, how);
    e.WATCH_ALERTS = 'owner';
    assert.deepEqual(await alert(e, unit, phone, rev), { status: 403, body: { reason: 'not_paired' } });
  }
});

test('leaving one radar of two: its list goes, what was sent stays a repeat', async () => {
  const { e, unit, phone } = await world();
  const second = await newKey();
  pair(e, second, phone);
  const { body: { rev } } = await write(e, phone, unit);
  await alert(e, unit, phone, rev);
  await call(e, phone, 'POST', '/v1/phone/unpair', { unit: second.id });
  assert.equal(count(e, 'phone_watches'), 1, 'leaving the other radar touches nothing');
  pair(e, second, phone);
  await call(e, phone, 'POST', '/v1/phone/unpair', { unit: unit.id });
  assert.equal(count(e, 'phone_watches'), 0);
  assert.equal(count(e, 'watch_sent'), 1);
});

test('the daily cleanup deletes expired lists, orphans and day-old alerts, and nothing live', async () => {
  const { e, unit, phone } = await world();
  const { body: { rev } } = await write(e, phone, unit);
  const key = newAlertKey();
  await alert(e, unit, phone, rev, key);
  const db = e.DB.raw;
  const late = await newKey(), gone = await newKey();
  pair(e, unit, late);
  const list = db.prepare("INSERT INTO phone_watches (phone, unit, blob, rev, expires, updated) VALUES (?, ?, 'x', 1, ?, 0)");
  list.run(late.id, unit.id, clock);
  list.run(gone.id, unit.id, clock + 1000);
  const sent = db.prepare("INSERT INTO watch_sent (phone, key, at, blob) VALUES (?, ?, ?, 'x')");
  sent.run(phone.id, 'old', clock - WATCH_SENT_KEEP_S - 1);
  sent.run(gone.id, 'orphan', clock);
  await worker.scheduled({ cron: '17 4 * * *' }, e, { waitUntil() {} });
  assert.deepEqual(rows(e, 'phone_watches').map(r => r.phone), [phone.id]);
  assert.deepEqual(rows(e, 'watch_sent').map(r => r.key), [key]);
});

test('the hourly trigger deletes what is past its time within the hour, and touches nothing else', async () => {
  const { e, unit, phone } = await world();
  const { body: { rev, expires } } = await write(e, phone, unit);
  await alert(e, unit, phone, rev);
  e.DB.raw.prepare("INSERT INTO replay_guard (sig, expires) VALUES ('other', 1)").run();
  const at = clock, hourly = () => worker.scheduled({ cron: '47 * * * *' }, e, { waitUntil() {} });
  await hourly();
  assert.equal(count(e, 'watch_sent'), 1);
  clock = at + WATCH_SENT_KEEP_S + 3600;
  await hourly();
  assert.equal(count(e, 'watch_sent'), 0, 'within the hour of a day');
  assert.equal(count(e, 'phone_watches'), 1);
  clock = expires + 3600;
  await hourly();
  assert.equal(count(e, 'phone_watches'), 0);
  assert.ok(e.DB.raw.prepare("SELECT 1 FROM replay_guard WHERE sig = 'other'").get(), 'the daily cleanup\'s work');
  const example = readFileSync(new URL('../wrangler.example.toml', import.meta.url), 'utf8');
  assert.match(example, /^crons = \["17 4 \* \* \*", "47 \* \* \* \*"\]$/m);
});

test('a pairing the cleanup itself forgets takes its list in the same run', async () => {
  const { e, unit, phone } = await world({}, { age: 200 * 86400 });
  await write(e, phone, unit);
  e.DB.raw.exec('UPDATE phones SET updated = 0');
  await cleanup(e.DB, clock);
  assert.equal(count(e, 'pairings'), 0);
  assert.equal(count(e, 'phone_watches'), 0);
});

// ---- the flights added at the radar's screen (#212) ---------------------------------------------

const shownBlob = () => listBlob(SHOWN_BLOB);
const give = (e, unit, phone, blob = shownBlob()) => call(e, unit, 'POST', '/v1/unit/shown', { phone: phone.id, blob });
const ask = (e, phone, unit, shown = 0, ack = []) => call(e, phone, 'POST', '/v1/phone/watches/status', { unit: unit.id, ack, shown });

test('a radar leaves its flights for a phone whose list it holds; the phone gets each version once, and nobody is pushed', async () => {
  const { e, apple, unit, phone } = await world();
  await write(e, phone, unit);
  await fetchLists(e, unit);
  const [before] = rows(e, 'phone_watches');
  const blob = shownBlob();
  const r = await give(e, unit, phone, blob);
  assert.equal(r.status, 200);
  assert.deepEqual(rows(e, 'phone_watches'), [{ ...before, shown: blob, shown_rev: r.body.rev }], 'the list and its number stay');
  const writes = count(e, 'replay_guard');
  assert.deepEqual((await ask(e, phone, unit)).body.shown, { rev: r.body.rev, blob });
  assert.equal('shown' in (await ask(e, phone, unit, r.body.rev)).body, false, 'had already');
  assert.equal('shown' in (await status(e, phone, unit)).body, false, 'an older app is told as before');
  assert.equal(count(e, 'replay_guard'), writes, 'asking writes nothing');
  const again = await give(e, unit, phone);
  assert.ok(again.body.rev > r.body.rev);
  assert.equal((await ask(e, phone, unit, r.body.rev)).body.shown.rev, again.body.rev);
  await write(e, phone, unit);
  assert.equal((await ask(e, phone, unit)).body.shown.rev, again.body.rev, 'a newer list keeps them');
  assert.equal(apple.sent.length, 0);
});

test('its flights: refused when off, malformed, not paired or with no live list, for this radar and phone alone', async () => {
  for (const WATCH_ALERTS of [undefined, 'on']) {
    const { e, unit, phone } = await world({ WATCH_ALERTS });
    assert.deepEqual(await give(e, unit, phone), { status: 404, body: { reason: 'off' } });
  }
  const { e, unit, phone } = await world();
  const other = await newKey(), friend = await newKey();
  pair(e, unit, friend, { mine: false });
  assert.deepEqual(await give(e, unit, phone), { status: 403, body: { reason: 'no_list' } });
  await write(e, phone, unit);
  assert.deepEqual(await give(e, other, phone), { status: 403, body: { reason: 'not_paired' } });
  pair(e, other, phone);
  assert.deepEqual(await give(e, other, phone), { status: 403, body: { reason: 'no_list' } }, 'the list is another radar\'s');
  assert.deepEqual(await give(e, unit, friend), { status: 403, body: { reason: 'no_list' } });
  for (const bad of [null, '', shownBlob().slice(1), shownBlob() + 'A', '*'.repeat(SHOWN_BLOB)]) assert.equal((await give(e, unit, phone, bad)).status, 400);
  assert.equal((await call(e, unit, 'POST', '/v1/unit/shown', 'x'.repeat(9300))).status, 413);
  for (const bad of [-1, 1.5, '0', null]) assert.equal((await ask(e, phone, unit, bad)).status, 400);
  assert.equal(rows(e, 'phone_watches')[0].shown, null);
  await give(e, unit, phone);
  assert.equal('shown' in (await ask(e, phone, other)).body, false, 'asked for another radar, nothing');
  e.DB.raw.prepare('DELETE FROM owner_phones').run();
  assert.equal('shown' in (await ask(e, phone, unit)).body, false, 'nor once the phone is not allowed');
  assert.equal((await give(e, unit, phone)).status, 403);
  clock += WATCH_TTL_S;
  e.WATCH_ALERTS = 'all';
  assert.equal('shown' in (await ask(e, phone, unit)).body, false, 'nor past the list\'s end');
  assert.equal((await give(e, unit, phone)).status, 403);
});

test('a used request to give them can\'t be repeated, and an unpairing meanwhile leaves nothing', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  clock += 1;
  const req = await request(unit, 'POST', '/v1/unit/shown', { phone: phone.id, blob: shownBlob() });
  assert.equal((await worker.fetch(req.clone(), e)).status, 200);
  const newer = shownBlob();
  await give(e, unit, phone, newer);
  assert.equal((await worker.fetch(req, e)).status, 409);
  assert.equal(rows(e, 'phone_watches')[0].shown, newer);
});

test('whatever ends a list ends them: withdrawing, another radar, unpairing and the cleanup', async () => {
  for (const end of [
    (e, unit, phone) => withdraw(e, phone),
    (e, unit, phone) => call(e, unit, 'POST', '/v1/unit/unpair', { phone: phone.id }),
    async e => { clock += WATCH_TTL_S + 60; await cleanup(e.DB, clock); },
    async (e, unit, phone) => { const other = await newKey(); pair(e, other, phone); clock += 10; assert.equal((await write(e, phone, other)).status, 200); },
  ]) {
    const { e, unit, phone } = await world();
    await write(e, phone, unit);
    await give(e, unit, phone);
    assert.ok(rows(e, 'phone_watches')[0].shown);
    await end(e, unit, phone);
    assert.equal(rows(e, 'phone_watches').filter(r => r.shown).length, 0);
  }
});

test('before its migration that part alone is off: lists, status and alerts work', async () => {
  const { e, unit, phone } = await world();
  for (const c of ['shown', 'shown_rev']) e.DB.raw.exec(`ALTER TABLE phone_watches DROP COLUMN ${c}`);
  const { body } = await write(e, phone, unit);
  assert.deepEqual(await give(e, unit, phone), { status: 404, body: { reason: 'off' } });
  const r = await ask(e, phone, unit);
  assert.deepEqual([r.status, r.body.have, 'shown' in r.body], [200, true, false]);
  assert.equal((await fetchLists(e, unit)).body.watches.length, 1);
  assert.equal((await alert(e, unit, phone, body.rev)).body.sent, true);
});

// ---- before the migration --------------------------------------------------------------------

const OLD = e => { for (const t of TABLES) e.DB.raw.exec(`DROP TABLE ${t}`); };

test('without the tables: the cleanup and unpairing work as before, and the switch counts as off', async () => {
  for (const WATCH_ALERTS of [undefined, 'owner', 'all']) {
    const { e, unit, phone } = await world({ WATCH_ALERTS });
    OLD(e);
    for (const r of [await write(e, phone, unit), await status(e, phone, unit), await fetchLists(e, unit), await alert(e, unit, phone, 1)]) {
      assert.deepEqual(r, { status: 404, body: { reason: 'off' } });
    }
    // Off for everyone, not "not paired": a radar forgets a phone for that.
    const stranger = await newKey();
    for (const r of [await write(e, stranger, unit), await status(e, stranger, unit), await fetchLists(e, stranger), await alert(e, stranger, phone, 1)]) {
      assert.deepEqual(r, { status: 404, body: { reason: 'off' } });
    }
    assert.deepEqual(await withdraw(e, phone), { status: 200, body: { ok: true, cleared: true } });
    e.DB.raw.prepare("INSERT INTO replay_guard (sig, expires) VALUES ('old', 1)").run();
    await cleanup(e.DB, clock);
    assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM replay_guard WHERE sig = 'old'").get().n, 0);
    assert.deepEqual((await call(e, unit, 'POST', '/v1/unit/unpair', { phone: phone.id })), { status: 200, body: { ok: true, phones: 0 } });
    assert.equal(count(e, 'phones'), 0);
  }
});

test('the cleanup still reports a real failure in this batch, and one in the main batch does not stop it', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  e.DB.raw.prepare('UPDATE phone_watches SET expires = 0').run();
  e.DB.raw.exec('DROP TABLE live_activity_ends');
  await assert.rejects(cleanup(e.DB, clock), /live_activity_ends/);
  assert.equal(count(e, 'phone_watches'), 0);
  const { e: e2 } = await world();
  e2.DB.raw.exec('ALTER TABLE watch_sent DROP COLUMN blob; ALTER TABLE watch_sent RENAME COLUMN at TO was');
  await assert.rejects(cleanup(e2.DB, clock), /no such column/);
});

test('events, registration and pairing never touch the new tables, with the switch on or off', async () => {
  for (const WATCH_ALERTS of [undefined, 'all']) {
    const { e, apple, unit, phone } = await world({ WATCH_ALERTS });
    OLD(e);                    // any use of them would now fail
    const kinds = ['emergency', 'helicopter'];
    let r = await call(e, phone, 'POST', '/v1/phone/register', { token: TOKEN, env: 'sandbox', kinds });
    assert.deepEqual(r, { status: 200, body: { ok: true, kinds, push: true } });
    assert.equal((await call(e, phone, 'POST', '/v1/phone/register', { token: TOKEN, env: 'sandbox', kinds: ['watch'] })).status, 400, 'watch is not a kind');
    r = await call(e, unit, 'POST', '/v1/events', { v: 1, events: [{ kind: 'helicopter', ts: clock, hex: 'a00001' }] });
    assert.deepEqual(r, { status: 200, body: { ok: true, stored: 1, phones: 1 } });
    assert.equal(apple.sent.length, 1);
    assert.equal(apple.sent[0].headers['apns-priority'], '5');
    assert.equal((await call(e, unit, 'POST', '/v1/events', { v: 1, events: [{ kind: 'watch', ts: clock }] })).status, 400, 'nor of event');
  }
});

test('the migration makes the same tables as the schema, and can be run twice', () => {
  const db = new DatabaseSync(':memory:');
  const sql = readFileSync(MIGRATION, 'utf8');
  db.exec(sql);
  db.exec(sql);
  const later = readFileSync(MIGRATION2, 'utf8');
  db.exec("INSERT INTO phone_watches VALUES ('p', 'u', 'b', 5, 6, 7, NULL)");
  db.exec(later);
  assert.deepEqual({ ...db.prepare('SELECT * FROM phone_watches').get() }, { phone: 'p', unit: 'u', blob: 'b', rev: 5, expires: 6, updated: 7, collected: null, shown: null, shown_rev: null });
  assert.throws(() => db.exec(later), /duplicate column/, 'a second run changes nothing');
  assert.ok(later.split('\n').filter(l => l.trim() && !l.startsWith('--')).every(l => /^ALTER TABLE .*;$/.test(l)), 'each statement on one line');
  const fresh = new DatabaseSync(':memory:');
  fresh.exec(readFileSync(SCHEMA, 'utf8'));
  const cols = (d, t) => d.prepare(`PRAGMA table_info(${t})`).all().map(c => `${c.name} ${c.type} ${c.notnull} ${c.pk}`);
  for (const t of TABLES) assert.deepEqual(cols(db, t), cols(fresh, t), t);
  const index = d => d.prepare("SELECT name FROM sqlite_master WHERE type = 'index' AND name = 'phone_watches_unit'").all().length;
  assert.deepEqual([index(db), index(fresh)], [1, 1]);
  const statements = sql.split('\n').filter(l => l.trim() && !l.startsWith('--'));
  assert.equal(statements.length, 3);
  assert.ok(statements.every(l => l.trim().endsWith(';')), 'each statement on one line');
});

// ---- signing, cost and logs --------------------------------------------------------------------

test('each side signs as itself: a radar\'s key can\'t write a list, nor an unsigned request read one', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  const req = await request(unit, 'GET', '/v1/unit/watches');
  req.headers.set('X-FR-Unit', phone.id);
  assert.equal((await worker.fetch(req, e)).status, 401);
  assert.equal((await worker.fetch(new Request(BASE + '/v1/unit/watches'), e)).status, 401);
  assert.equal((await write(e, unit, unit)).status, 403);
});

test('a new phone\'s writes come out of its address\'s daily budget', async () => {
  const { e, unit, phone } = await world({}, { age: 60 });
  assert.equal((await call(e, phone, 'POST', '/v1/phone/watches', { unit: unit.id, blob: listBlob() }, { ip: '192.0.2.7' })).status, 200);
  assert.equal(e.DB.raw.prepare('SELECT n FROM write_budget').get().n, 1);
  e.DB.raw.prepare('UPDATE write_budget SET n = ?').run(NEW_KEY_BUDGET.addr);
  clock += WATCH_MIN_GAP_S;
  assert.equal((await call(e, phone, 'POST', '/v1/phone/watches', { unit: unit.id, blob: listBlob() }, { ip: '192.0.2.7' })).status, 429);
});

test('a poll with nothing new only reads', async () => {
  const { e, unit, phone } = await world();
  await write(e, phone, unit);
  await fetchLists(e, unit);
  const db = e.DB, writes = [];
  e.DB = { ...db, batch: async s => { writes.push(s.length); return db.batch(s); },
    prepare: sql => { if (!/^\s*SELECT/.test(sql)) writes.push(sql); return db.prepare(sql); } };
  await fetchLists(e, unit);
  await status(e, phone, unit);
  assert.deepEqual(writes, []);
});

test('nothing is logged, whatever happens', async () => {
  const lines = [], real = {};
  for (const k of ['log', 'info', 'warn', 'error', 'debug']) { real[k] = console[k]; console[k] = (...a) => lines.push(a); }
  try {
    const { e, apple, unit, phone } = await world();
    const { body: { rev } } = await write(e, phone, unit);
    await fetchLists(e, unit);
    const key = newAlertKey();
    await alert(e, unit, phone, rev, key);
    await alert(e, unit, phone, rev, key);
    await alert(e, unit, phone, 1);
    apple.how = () => { throw new Error('unreachable'); };
    await alert(e, unit, phone, rev);
    await status(e, phone, unit, [key]);
    await withdraw(e, phone);
    OLD(e);
    await status(e, phone, unit);
    await call(e, phone, 'POST', '/v1/phone/unpair', { unit: unit.id });
    await cleanup(e.DB, clock);
  } finally { Object.assign(console, real); }
  assert.deepEqual(lines, []);
  const src = readFileSync(path('../src/watches.js'), 'utf8');
  assert.ok(!/console\./.test(src));
});
