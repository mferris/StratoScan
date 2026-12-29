// A managed radar's public address (#48, 2026-12-05). Tailscale's API is a
// stand-in (TS_FETCH): the tests see every request the relay would make to it.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import worker from '../src/index.js';
import { _resetForTests, tailnetHostname } from '../src/tailnet.js';
import { cleanup } from '../src/cleanup.js';
import {
  TAILNET_KEY_EXPIRY_S, TAILNET_MAX_ISSUES, TAILNET_RETRY_WINDOW_S, TAILNET_MAX_PENDING,
  TAILNET_ISSUES_PER_DAY, TAILNET_PAIR_WINDOW_S, TAILNET_WAITING_KEEP_S, TAILNET_AUTH_FAIL_PAUSE_S,
  TAILNET_PAIR_GRACE_S, TAILNET_API_TIMEOUT_MS,
} from '../src/limits.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { SETTLED_BUDGET } from '../src/budget.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const MIGRATION = fileURLToPath(new URL('../migrations/2026-12-05-tailnet-grants.sql', import.meta.url));
const BASE = 'https://relay.example';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
const CLIENT_ID = 'test-client-id';            // notsecret
const CLIENT_SECRET = 'test-client-secret';    // notsecret
const TEST_PAIRING_CODE = 'test-pairing-code-for-unit-tests'; // notsecret

let clock = 1_900_000_000;
Date.now = () => clock * 1000;

async function newUnit() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  return { id: b64url(raw), key: kp.privateKey };
}

async function signed(who, body, { path = '/v1/unit/tailnet', as = 'X-FR-Unit' } = {}) {
  const bytes = new TextEncoder().encode(body);
  const msg = signedMessage(clock, 'POST', path, await sha256Hex(bytes));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    method: 'POST', body,
    headers: { [as]: who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig), 'Content-Type': 'application/json' },
  });
}

// Tailscale, as far as the relay uses it. `fail` makes the next calls of a
// kind answer with that status.
function tailscale() {
  const calls = [];
  const fail = {};
  let n = 0;
  const fetchImpl = async (url, init) => {
    const call = { url, method: init.method, headers: init.headers, body: init.body, signal: init.signal };
    calls.push(call);
    if (url.endsWith('/oauth/token')) {
      if (fail.token) return new Response('{}', { status: fail.token });
      return Response.json({ access_token: 'test-access-token', expires_in: 3600 });   // notsecret
    }
    if (init.method === 'POST' && url.endsWith('/tailnet/-/keys')) {
      if (fail.key) return new Response('{}', { status: fail.key });
      n += 1;
      return Response.json({ id: `kid${n}`, key: `tskey-auth-testkey${n}-notsecret` });
    }
    if (init.method === 'DELETE') return new Response(null, { status: 200 });
    return new Response('{}', { status: 404 });
  };
  return { calls, fail, fetchImpl };
}

function env(ts, extra = {}) {
  return {
    DB: makeD1(SCHEMA), TS_OAUTH_CLIENT_ID: CLIENT_ID, TS_OAUTH_CLIENT_SECRET: CLIENT_SECRET,
    TS_FETCH: ts.fetchImpl, FLEET_TOKEN: 'fleet-test-token', ...extra,
  };
}

const ask = async (e, u, body) => {
  clock += 1;
  const r = await worker.fetch(await signed(u, JSON.stringify({ v: 1, ...body })), e);
  return { status: r.status, body: await r.json() };
};
const askKey = (e, u) => ask(e, u, { ask: 'key' });
const row = (e, u) => e.DB.raw.prepare('SELECT * FROM tailnet_grants WHERE unit = ?').get(u.id);

async function pair(e, u, phone, name = 'Test iPhone') {
  clock += 1;
  const hash = await sha256Hex(new TextEncoder().encode(TEST_PAIRING_CODE));
  assert.equal((await worker.fetch(await signed(u, JSON.stringify({ secret_hash: hash }), { path: '/v1/unit/pairing' }), e)).status, 200);
  clock += 1;
  const r = await worker.fetch(await signed(phone, JSON.stringify({ unit: u.id, secret: TEST_PAIRING_CODE, name }),
    { path: '/v1/pair', as: 'X-FR-Phone' }), e);
  assert.equal(r.status, 200);
}

const ownerPhone = (e, phone) => e.DB.raw.prepare('INSERT INTO owner_phones (phone, added) VALUES (?, ?)').run(phone.id, clock);

const fleetPost = (e, path, form, origin = BASE) => worker.fetch(new Request(BASE + path, {
  method: 'POST', body: new URLSearchParams(form).toString(),
  headers: {
    Authorization: 'Basic ' + btoa('m:fleet-test-token'), 'Content-Type': 'application/x-www-form-urlencoded',
    ...(origin ? { Origin: origin } : {}),
  },
}), e);

beforeEach(() => _resetForTests());

test('with the client secrets unset, every radar is told the service is off, and nothing is written', async () => {
  const ts = tailscale();
  const e = env(ts, { TS_OAUTH_CLIENT_ID: undefined });
  const u = await newUnit();
  assert.deepEqual((await askKey(e, u)).body, { state: 'off' });
  assert.equal(row(e, u), undefined);
  assert.equal(ts.calls.length, 0);
});

test('a radar no phone of the maintainer paired with waits, under a name that says nothing about it', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), stranger = await newUnit();
  await pair(e, u, stranger);
  const r = await askKey(e, u);
  assert.equal(r.status, 200);
  assert.equal(r.body.state, 'waiting');
  assert.match(r.body.hostname, /^stratoscan-[0-9a-f]{6}$/);
  assert.equal(r.body.hostname, await tailnetHostname(u.id));
  assert.equal(row(e, u).state, 'waiting');
  assert.equal(ts.calls.length, 0, 'Tailscale is never asked for a radar nobody approved');
  // Asking again within the minute changes nothing.
  const before = row(e, u).last_ask;
  assert.equal((await askKey(e, u)).body.state, 'waiting');
  assert.equal(row(e, u).last_ask, before);
});

test("the maintainer's phone pairing at setup gets the radar one single-use, tagged, pre-authorized key", async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  const logs = [];
  const log = console.log;
  console.log = (...a) => logs.push(a.join(' '));
  let r;
  try {
    assert.equal((await askKey(e, u)).body.state, 'waiting');
    await pair(e, u, phone);
    clock += 120;
    r = await askKey(e, u);
  } finally {
    console.log = log;
  }
  assert.equal(r.body.state, 'issued');
  assert.equal(r.body.key, 'tskey-auth-testkey1-notsecret');
  assert.equal(r.body.hostname, await tailnetHostname(u.id));
  assert.equal(r.body.expires, clock + TAILNET_KEY_EXPIRY_S);

  const token = ts.calls.find(c => c.url.endsWith('/oauth/token'));
  assert.equal(token.url, 'https://api.tailscale.com/api/v2/oauth/token');
  const form = new URLSearchParams(token.body.toString());
  assert.equal(form.get('client_id'), CLIENT_ID);
  assert.equal(form.get('client_secret'), CLIENT_SECRET);
  const mint = ts.calls.find(c => c.url.endsWith('/keys'));
  assert.equal(mint.url, 'https://api.tailscale.com/api/v2/tailnet/-/keys', "the client's own tailnet, never a name");
  assert.equal(mint.headers.Authorization, 'Bearer test-access-token');
  const body = JSON.parse(mint.body);
  assert.deepEqual(body.capabilities.devices.create,
    { reusable: false, ephemeral: false, preauthorized: true, tags: ['tag:stratoscan'] });
  assert.equal(body.expirySeconds, 600);
  assert.match(body.description, /^[a-z0-9-]+$/);
  for (const c of ts.calls) assert.ok(c.signal, 'every call to Tailscale has a time limit');

  const g = row(e, u);
  assert.equal(g.state, 'issued');
  assert.equal(g.key_id, 'kid1');
  assert.equal(g.approved_by, 'phone ' + phone.id.slice(0, 8));
  assert.ok(!JSON.stringify(g).includes('tskey'), 'the key itself is never stored');
  const said = logs.join('\n');
  assert.ok(!said.includes('tskey') && !said.includes(CLIENT_SECRET) && !said.includes('test-access-token'),
    'nor logged, nor the secret');
});

test('a pairing long before or after the first ask approves nothing', async () => {
  const ts = tailscale();
  const e = env(ts);
  const early = await newUnit(), late = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, early, phone);
  clock += TAILNET_PAIR_WINDOW_S + 60;
  assert.equal((await askKey(e, early)).body.state, 'waiting', 'paired over a day before it first asked');
  assert.equal((await askKey(e, late)).body.state, 'waiting');
  clock += TAILNET_PAIR_WINDOW_S + 60;
  await pair(e, late, phone);
  clock += 120;
  assert.equal((await askKey(e, late)).body.state, 'waiting', 'paired over a day after it first asked');
  assert.equal(ts.calls.length, 0);
});

test("an owner pairing hours before a radar's first ask approves nothing (2026-12-05 review)", async () => {
  // A radar the maintainer paired with to test or to help set up, not built
  // as a managed one: root on its card touches the flag and asks the next morning.
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  clock += 3 * 3600;
  assert.equal((await askKey(e, u)).body.state, 'waiting');
  clock += 120;
  assert.equal((await askKey(e, u)).body.state, 'waiting', 'and asking on changes nothing');
  assert.equal(ts.calls.length, 0);
  // Just past the grace, the same.
  const v = await newUnit();
  await pair(e, v, phone);
  clock += TAILNET_PAIR_GRACE_S + 60;
  assert.equal((await askKey(e, v)).body.state, 'waiting');
  // Within it: the maintainer paired while the radar was finishing setup.
  const w = await newUnit();
  await pair(e, w, phone);
  clock += TAILNET_PAIR_GRACE_S - 120;
  assert.equal((await askKey(e, w)).body.state, 'issued');
});

test('an owner phone already paired when the radar first asks counts at once', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.state, 'issued');
});

test('once the radar says it joined, it never gets another key, and unpairing changes nothing', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.state, 'issued');
  assert.deepEqual((await ask(e, u, { ask: 'joined', name: 'stratoscan-abc123-1' })).body, { state: 'joined' });
  assert.equal(row(e, u).joined_name, 'stratoscan-abc123-1');
  clock += 300;
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' });
  assert.deepEqual((await ask(e, u, { ask: 'failed', why: 'tailscale_up_failed' })).body, { state: 'used' },
    'a failure can no longer be claimed once joined');
  e.DB.raw.prepare('DELETE FROM pairings').run();
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' });
  assert.equal(ts.calls.filter(c => c.url.endsWith('/keys')).length, 1);
});

test('a lost answer or a failed join gets one more key, soon, with the first revoked; then no more', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.key, 'tskey-auth-testkey1-notsecret');
  assert.deepEqual((await ask(e, u, { ask: 'failed', why: 'tailscale_up_failed' })).body, { state: 'ok' });
  assert.ok(ts.calls.some(c => c.method === 'DELETE' && c.url.endsWith('/keys/kid1')), 'the failed key is revoked');
  clock += 120;
  const again = await askKey(e, u);
  assert.equal(again.body.key, 'tskey-auth-testkey2-notsecret');
  assert.equal(row(e, u).issues, 2);
  assert.equal(TAILNET_MAX_ISSUES, 2);
  clock += 120;
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' }, 'the cap');
  assert.equal(ts.calls.filter(c => c.url.endsWith('/keys')).length, 2);
});

test('a second key needs a place under the day\'s cap, which counts keys (2026-12-05 review)', async () => {
  const ts = tailscale();
  const e = env(ts);
  const phone = await newUnit();
  ownerPhone(e, phone);
  const first = await newUnit();
  await pair(e, first, phone);
  assert.equal((await askKey(e, first)).body.state, 'issued');
  for (let i = 1; i < TAILNET_ISSUES_PER_DAY; i++) {
    const u = await newUnit();
    await pair(e, u, phone);
    assert.equal((await askKey(e, u)).body.state, 'issued');
  }
  clock += 120;
  assert.deepEqual((await askKey(e, first)).body, { state: 'busy', retry: 600 }, 'its second key waits for the day');
  assert.equal(row(e, first).issues, 1);
});

test("a second key asked for after an 'error' answer still lands in the window", async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.state, 'issued');
  await ask(e, u, { ask: 'failed', why: 'tailscale_up_failed' });
  clock += 120;
  ts.fail.key = 500;
  const r = await askKey(e, u);
  assert.equal(r.body.state, 'error');
  assert.ok(r.body.retry <= 900, 'the radar is asked back within 15 minutes');
  assert.equal(row(e, u).issues, 1, 'nothing was spent');
  delete ts.fail.key;
  clock += 900;
  assert.ok(900 + 120 < TAILNET_RETRY_WINDOW_S);
  assert.equal((await askKey(e, u)).body.state, 'issued');
});

test('a radar that used its keys and never joined can be allowed again on /fleet; a joined one never', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), done = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.state, 'issued');
  await ask(e, u, { ask: 'failed', why: 'busy' });
  clock += 120;
  assert.equal((await askKey(e, u)).body.state, 'issued');
  await ask(e, u, { ask: 'failed', why: 'busy' });
  clock += 120;
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' });
  const page = await (await worker.fetch(new Request(BASE + '/fleet', {
    headers: { Authorization: 'Basic ' + btoa('m:fleet-test-token') } }), e)).text();
  assert.ok(page.includes('Allow again'));
  assert.equal((await fleetPost(e, '/fleet/tailnet/approve', { unit: u.id })).status, 303);
  assert.equal(row(e, u).state, 'waiting');
  assert.equal(row(e, u).issues, 0);
  clock += 120;
  const again = await askKey(e, u);
  assert.equal(again.body.state, 'issued');
  assert.ok(ts.calls.some(c => c.method === 'DELETE' && c.url.endsWith('/keys/kid2')), 'the last key it had is revoked');
  assert.equal(row(e, u).approved_by, 'fleet');

  await pair(e, done, phone);
  await askKey(e, done);
  await ask(e, done, { ask: 'joined' });
  await fleetPost(e, '/fleet/tailnet/approve', { unit: done.id });
  assert.equal(row(e, done).state, 'joined');
  clock += 120;
  assert.deepEqual((await askKey(e, done)).body, { state: 'used' });
});

test("a key's calls to Tailscale fit inside the radar's 10 s wait for the answer", () => {
  const py = readFileSync(fileURLToPath(new URL('../../deploy/pairing.py', import.meta.url)), 'utf8');
  const radarS = Number(py.match(/^TIMEOUT_S = (\d+)/m)[1]);
  assert.ok(3 * TAILNET_API_TIMEOUT_MS + 1000 <= radarS * 1000, 'revoke, token and key, with a second for D1');
});

test('a second key is not handed out long after the first', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  assert.equal((await askKey(e, u)).body.state, 'issued');
  clock += TAILNET_RETRY_WINDOW_S + 1;
  assert.deepEqual((await ask(e, u, { ask: 'failed', why: 'x' })).body, { state: 'used' });
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' });
});

test("Tailscale failing hands out nothing and leaves the radar where it was", async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  ts.fail.key = 500;
  const r = await askKey(e, u);
  assert.equal(r.body.state, 'error');
  assert.equal(r.body.key, undefined);
  assert.equal(row(e, u).state, 'waiting');
  assert.equal(row(e, u).issues, 0);
  assert.equal(row(e, u).problem, 'tailscale 500');
  delete ts.fail.key;
  clock += 120;
  assert.equal((await askKey(e, u)).body.state, 'issued', 'and it gets its key once Tailscale answers');
  assert.equal(row(e, u).issues, 1);
});

test('a client Tailscale refuses turns the service off for a while rather than being retried by every radar', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  ts.fail.token = 401;
  assert.equal((await askKey(e, u)).body.state, 'off');
  assert.equal(row(e, u).problem, 'credentials rejected');
  const n = ts.calls.length;
  clock += 120;
  assert.equal((await askKey(e, u)).body.state, 'off');
  assert.equal(ts.calls.length, n, 'not asked again during the pause');
  delete ts.fail.token;
  clock += TAILNET_AUTH_FAIL_PAUSE_S;
  assert.equal((await askKey(e, u)).body.state, 'issued');
});

test('the relay-wide caps hold approved radars back with "busy", and strangers can never cause it', async () => {
  const ts = tailscale();
  const e = env(ts, { TAILNET_MAX_GRANTS: '3' });
  const phone = await newUnit();
  ownerPhone(e, phone);
  // Strangers fill the waiting list well past its cap...
  for (let i = 0; i < TAILNET_MAX_PENDING + 5; i++) await askKey(e, await newUnit());
  const { n } = e.DB.raw.prepare("SELECT COUNT(*) AS n FROM tailnet_grants WHERE state = 'waiting'").get();
  assert.equal(n, TAILNET_MAX_PENDING, 'a flood pushes out its own oldest');
  // ...and an approved radar still gets its key.
  const granted = [];
  for (let i = 0; i < 4; i++) {
    const u = await newUnit();
    await pair(e, u, phone);
    granted.push(await askKey(e, u));
  }
  assert.deepEqual(granted.map(g => g.body.state), ['issued', 'issued', 'issued', 'busy'], 'TAILNET_MAX_GRANTS from the wrangler var');

  const e2 = env(tailscale());
  ownerPhone(e2, phone);
  const states = [];
  for (let i = 0; i <= TAILNET_ISSUES_PER_DAY; i++) {
    const u = await newUnit();
    await pair(e2, u, phone);
    states.push((await askKey(e2, u)).body.state);
  }
  assert.equal(states.filter(s => s === 'issued').length, TAILNET_ISSUES_PER_DAY);
  assert.equal(states.at(-1), 'busy');
});

test('requests are signed, replay-guarded and closed in shape', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  clock += 1;
  const req = await signed(u, JSON.stringify({ v: 1, ask: 'key' }));
  const copy = req.clone();
  assert.equal((await (await worker.fetch(req, e)).json()).state, 'issued');
  assert.equal((await worker.fetch(copy, e)).status, 409, 'the same request again is refused');
  for (const bad of [{ v: 2, ask: 'key' }, { v: 1, ask: 'give' }, { v: 1, ask: 'key', key: 'x' },
    { v: 1, ask: 'joined', name: 'Not A Name' }, { v: 1, ask: 'failed', why: 'has spaces' }]) {
    clock += 1;
    assert.equal((await worker.fetch(await signed(u, JSON.stringify(bad)), e)).status, 400, JSON.stringify(bad));
  }
  const forged = await signed(u, JSON.stringify({ v: 1, ask: 'key' }));
  forged.headers.set('X-FR-Unit', (await newUnit()).id);
  assert.equal((await worker.fetch(forged, e)).status, 401);
});

test('an erased radar retires its row and its key; the new id waits for the maintainer', async () => {
  const ts = tailscale();
  const e = env(ts);
  const u = await newUnit(), phone = await newUnit(), other = await newUnit();
  ownerPhone(e, phone);
  await pair(e, u, phone);
  await askKey(e, u);
  await ask(e, u, { ask: 'joined' });
  assert.deepEqual((await ask(e, u, { ask: 'reset' })).body, { state: 'ok' });
  assert.equal(row(e, u).state, 'erased');
  assert.ok(ts.calls.some(c => c.method === 'DELETE' && c.url.endsWith('/keys/kid1')));
  assert.deepEqual((await askKey(e, u)).body, { state: 'used' }, 'the old id can never re-arm itself');
  // At its owner's: a new id, their phone, and no key until the maintainer says so.
  const fresh = await newUnit();
  clock += 3 * 86400;
  await pair(e, fresh, other);
  assert.equal((await askKey(e, fresh)).body.state, 'waiting');
  const r = await fleetPost(e, '/fleet/tailnet/approve', { unit: fresh.id });
  assert.equal(r.status, 303);
  assert.equal(row(e, fresh).approved_by, 'fleet');
  clock += 120;
  assert.equal((await askKey(e, fresh)).body.state, 'issued');
});

test('the fleet page shows the rows and the phones, and its forms need the token and this site', async () => {
  const ts = tailscale();
  const e = env(ts);
  const mine = await newUnit(), phone = await newUnit(), managed = await newUnit(), other = await newUnit();
  // The maintainer's own named radar, and a managed one with its owner's phone on it.
  e.DB.raw.prepare("INSERT INTO units (id, name, first_seen, last_seen, last_ts) VALUES (?, 'Home', ?, ?, 0)").run(mine.id, clock, clock);
  await pair(e, mine, phone, 'iPhone');
  await askKey(e, managed);
  await pair(e, managed, other, 'iPhone');
  e.DB.raw.prepare("UPDATE units SET name = 'Managed' WHERE id = ?").run(managed.id);

  const page = await (await worker.fetch(new Request(BASE + '/fleet', {
    headers: { Authorization: 'Basic ' + btoa('m:fleet-test-token') } }), e)).text();
  assert.ok(page.includes('Public addresses for managed radars'));
  assert.ok(page.includes(await tailnetHostname(managed.id)));
  assert.ok(page.includes(phone.id.slice(0, 8)), 'the phone on the maintainer\'s own radar is offered');
  assert.ok(page.includes('paired with: Home'), 'with the radars it is paired with');
  assert.ok(!page.includes(other.id.slice(0, 8)), "another owner's phone, paired only with a managed radar, never is");

  assert.equal((await fleetPost(e, '/fleet/tailnet/phone', { phone: other.id, mine: '1' })).status, 303);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM owner_phones').get().n, 0, 'and a forged post for it does nothing');
  assert.equal((await fleetPost(e, '/fleet/tailnet/phone', { phone: phone.id, mine: '1' }, 'https://evil.example')).status, 403);
  assert.equal((await fleetPost(e, '/fleet/tailnet/phone', { phone: phone.id, mine: '1' }, null)).status, 403);
  const noAuth = await worker.fetch(new Request(BASE + '/fleet/tailnet/approve', {
    method: 'POST', body: 'unit=' + managed.id, headers: { Origin: BASE, 'Content-Type': 'application/x-www-form-urlencoded' } }), e);
  assert.equal(noAuth.status, 401);
  assert.equal(row(e, managed).approved, null);
  assert.equal((await fleetPost(e, '/fleet/tailnet/phone', { phone: phone.id, mine: '1' })).status, 303);
  assert.deepEqual(e.DB.raw.prepare('SELECT phone FROM owner_phones').all().map(r => r.phone), [phone.id]);
  assert.equal((await fleetPost(e, '/fleet/tailnet/phone', { phone: phone.id })).status, 303);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM owner_phones').get().n, 0, 'and taken off again');

  assert.equal((await fleetPost(e, '/fleet/tailnet/forget', { unit: managed.id })).status, 303);
  assert.equal(row(e, managed).state, 'forgotten');
  assert.deepEqual((await askKey(e, managed)).body, { state: 'used' });
});

test('the daily cleanup forgets only asks nobody approved, from radars long silent', async () => {
  const ts = tailscale();
  const e = env(ts);
  const old = await newUnit(), kept = await newUnit(), phone = await newUnit();
  ownerPhone(e, phone);
  await askKey(e, old);
  await pair(e, kept, phone);
  await askKey(e, kept);
  await ask(e, kept, { ask: 'joined' });
  clock += TAILNET_WAITING_KEEP_S + 86400;
  await cleanup(e.DB, clock);
  assert.equal(row(e, old), undefined);
  assert.equal(row(e, kept).state, 'joined', 'a joined radar keeps the record of its one key');
});

test('the migration makes the same tables as the schema, and can be run twice', () => {
  const db = new DatabaseSync(':memory:');
  const sql = readFileSync(MIGRATION, 'utf8');
  db.exec(sql);
  db.exec(sql);
  const fresh = new DatabaseSync(':memory:');
  fresh.exec(readFileSync(SCHEMA, 'utf8'));
  for (const t of ['tailnet_grants', 'owner_phones']) {
    const cols = d => d.prepare(`PRAGMA table_info(${t})`).all().map(c => `${c.name} ${c.type} ${c.notnull} ${c.pk}`).sort();
    assert.deepEqual(cols(db), cols(fresh), t);
  }
  // One statement per line, for --command.
  const statements = sql.split('\n').filter(l => l.trim() && !l.startsWith('--'));
  assert.ok(statements.every(l => l.trim().endsWith(';')), 'each statement on one line');
});

test('a waiting radar\'s repeated asks have a daily limit, far above its real pace', async () => {
  const was = { ...SETTLED_BUDGET };
  try {
    SETTLED_BUDGET.step = 1;
    const e = env(tailscale());
    const u = await newUnit();
    // Every 2 minutes, all day: more than a real radar asks.
    clock = Math.ceil(clock / 86400) * 86400;
    for (let i = 0; i < 700; i++) { clock += 119; assert.equal((await askKey(e, u)).status, 200); }
    e.DB.raw.prepare('UPDATE write_budget SET n = ?').run(SETTLED_BUDGET.key);
    clock += 119;
    assert.equal((await askKey(e, u)).status, 429);
  } finally { Object.assign(SETTLED_BUDGET, was); }
});
