// Flight times and search from AeroDataBox (docs/flight-lookups.md;
// src/flights.js). The flight service is a stand-in (NET_FETCH) answering
// from relay/test/fixtures/adb-*.json, all made up: the tests see every
// request the relay would make to it. No real key, no real call.
//
// The owner's decision (2026-12-18) these tests hold the relay to:
//   1. only the maintainer's own phones get AeroDataBox data; every other
//      phone is refused, and no /fleet setting can change that;
//   2. nothing AeroDataBox sends is stored: every D1 write in the flight
//      path touches only the counter tables, and no table holds a flight.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import { DatabaseSync } from 'node:sqlite';
import worker from '../src/index.js';
import {
  UNITS, STOPS, SHARES, BOARD_MAX_BYTES, WORDS, SOURCE, COUNTER_TABLES,
  flightsTune, resetFlightsMemory, configured, checkNumber, checkAirport, checkDate, parseTime, trimFind, trimBoard,
  dedupeLegs, cycleOf, stopFor, tagOf, flightCleanupStatements,
} from '../src/flights.js';
import { cleanup, cleanupStatements } from '../src/cleanup.js';
import { watchCleanupStatements } from '../src/watches.js';
import { resetLocalLimits } from '../src/ratelimit.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { budgetDay } from '../src/budget.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const MIGRATION = fileURLToPath(new URL('../migrations/2026-12-19-flight-lookups.sql', import.meta.url));
const SRC = fileURLToPath(new URL('../src/flights.js', import.meta.url));
const CLEANUP_SRC = fileURLToPath(new URL('../src/cleanup.js', import.meta.url));
const LOOKUP = JSON.parse(readFileSync(new URL('../../tests/fixtures/flight-lookup.json', import.meta.url), 'utf8'));
const FIX = name => JSON.parse(readFileSync(new URL(`./fixtures/${name}`, import.meta.url), 'utf8'));
const BASE = 'https://relay.example';
const KEY = 'test-not-a-real-key';          // notsecret
const FLEET = 'fleet-test-token';           // notsecret
const RAPID = 'https://aerodatabox.p.rapidapi.com';
const b64url = bytes => Buffer.from(bytes).toString('base64url');
const H = 3600, D = 86400;

// The fixture's fetch time: 2026-01-10 05:30 UTC.
const F = 1768023000;
let clock = F;
Date.now = () => clock * 1000;
flightsTune.minGapMs = 0;

beforeEach(() => { resetFlightsMemory(); resetLocalLimits(); clock = F; });

// The per-key limit as Cloudflare's binding would answer it: always yes, so
// a test may ask many times in its minute.
const anyRate = { limit: async () => ({ success: true }) };

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  const raw = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
  return { id: b64url(raw), key: kp.privateKey };
}

async function signed(who, body, { path = '/v1/flights', method = 'POST', as = 'X-FR-Phone', headers = {} } = {}) {
  const bytes = new TextEncoder().encode(method === 'GET' ? '' : body);
  const msg = signedMessage(clock, method, path, await sha256Hex(bytes));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request(BASE + path, {
    method, ...(method === 'GET' ? {} : { body }),
    headers: { [as]: who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig), 'Content-Type': 'application/json', ...headers },
  });
}

// The flight service. `answer(url, n)` gives, for each call: a fixture's
// name, a status, { status, headers, body }, 'hang' or 'throw'. Every call
// is recorded with its headers and its other options.
function service(how = 404) {
  const answer = typeof how === 'function' ? how : () => how;
  const calls = [];
  const f = async (url, init = {}) => {
    calls.push({ url: String(url), headers: { ...(init.headers || {}) }, redirect: init.redirect, cache: init.cache, cf: init.cf });
    let a = answer(String(url), calls.length);
    if (a === 'hang') return new Promise(() => {});
    if (a === 'throw') throw new TypeError('network down');
    if (typeof a === 'string') a = FIX(a);
    if (typeof a === 'number') a = { status: a };
    if (a instanceof Response) return a;
    const body = a.status === 204 || a.body === undefined ? null : typeof a.body === 'string' ? a.body : JSON.stringify(a.body);
    return new Response(body, { status: a.status, headers: a.headers || {} });
  };
  f.calls = calls;
  return f;
}

// Every statement that changes the database, with the table it changes.
const WRITE_RE = /^\s*(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|UPDATE|DELETE\s+FROM|REPLACE\s+INTO)\s+"?(\w+)/i;
function recording(db) {
  const writes = [];
  const prepare = db.prepare;
  db.prepare = sql => {
    const m = WRITE_RE.exec(sql);
    if (m) writes.push(m[1]);
    return prepare(sql);
  };
  db.writes = writes;
  return db;
}

function makeEnv(answer, vars = {}) {
  const up = service(answer);
  const e = {
    DB: recording(makeD1(SCHEMA)), FLEET_TOKEN: FLEET, ADB_API_KEY: KEY, ADB_MONTHLY_UNITS: '10000', NET_FETCH: up, RL_KEY: anyRate,
    ...vars,
  };
  return { e, up };
}

const addRadar = (e, id = 'radar-1', name = 'Test radar') => {
  e.DB.raw.prepare('INSERT INTO units (id, name, first_seen, last_seen, last_ts, reports) VALUES (?, ?, ?, ?, 0, 5)').run(id, name, clock - 10 * D, clock);
  return id;
};
// `mine`: marked as the maintainer's own phone on /fleet (owner_phones).
const pairPhone = (e, unit, phone, name = 'Test iPhone', mine = true, at = clock) => {
  e.DB.raw.prepare('INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, ?, ?)').run(unit, phone.id, name, at);
  e.DB.raw.prepare("INSERT OR IGNORE INTO phones (id, token, env, kinds, updated) VALUES (?, NULL, 'sandbox', '[]', ?)").run(phone.id, at);
  if (mine) e.DB.raw.prepare('INSERT OR IGNORE INTO owner_phones (phone, added) VALUES (?, ?)').run(phone.id, at);
};

// One radar, and the maintainer's own phone paired with it.
async function world(answer, vars) {
  const { e, up } = makeEnv(answer, vars);
  const phone = await newKey();
  addRadar(e);
  pairPhone(e, 'radar-1', phone);
  return { e, up, phone };
}

let nonce = 0;
// The phone asks. `nonce` is a key the relay ignores, so no two asks are the same request.
async function ask(e, who, body, headers = {}) {
  const r = await worker.fetch(await signed(who, JSON.stringify({ ...body, nonce: ++nonce }), { headers }), e);
  const text = await r.text();
  let parsed = null;
  try { parsed = JSON.parse(text); } catch { /* not JSON */ }
  return { status: r.status, retry: r.headers.get('Retry-After'), body: parsed, text, headers: r.headers };
}

const findAsk = (date = '2026-01-10', number = 'XX123', extra = {}) => ({ ask: 'find', number, date, by: 'number', ...extra });
const rows = (e, t) => e.DB.raw.prepare(`SELECT * FROM ${t}`).all();
const usage = e => e.DB.raw.prepare('SELECT * FROM flight_usage').get();
const allTables = e => e.DB.raw.prepare("SELECT name FROM sqlite_master WHERE type = 'table'").all().map(t => t.name);
const everyRow = e => JSON.stringify(allTables(e).map(t => [t, e.DB.raw.prepare(`SELECT * FROM "${t}"`).all()]));

const fleetGet = e => worker.fetch(new Request(BASE + '/fleet', { headers: { Authorization: 'Basic ' + btoa('m:' + FLEET) } }), e);
const fleetPost = (e, path, form) => worker.fetch(new Request(BASE + path, {
  method: 'POST', body: new URLSearchParams(form).toString(),
  headers: { Authorization: 'Basic ' + btoa('m:' + FLEET), 'Content-Type': 'application/x-www-form-urlencoded', Origin: BASE },
}), e);

// ---- the key, and "unconfigured" -------------------------------------------------

test('with no key the relay answers unconfigured, fetches nothing and writes nothing', async () => {
  const { e, up, phone } = await world('adb-find-two-legs.json', { ADB_API_KEY: undefined });
  for (const body of [{ ask: 'status' }, findAsk()]) {
    const r = await ask(e, phone, body);
    assert.equal(r.status, 503);
    assert.equal(r.retry, '3600');
    assert.deepEqual(r.body, LOOKUP.refusals.find(x => x.name === 'no key').expect);
  }
  assert.equal(up.calls.length, 0);
  assert.equal(rows(e, 'replay_guard').length, 0, 'refused before the replay record');
  assert.equal(rows(e, 'flight_spend').length, 0);
});

test('no units, or any way in but RapidAPI, is unconfigured too (never API.Market)', async () => {
  for (const vars of [{ ADB_MONTHLY_UNITS: '0' }, { ADB_MONTHLY_UNITS: undefined }, { ADB_GATEWAY: 'apimarket' },
    { ADB_GATEWAY: 'api.market' }, { ADB_GATEWAY: 'direct' }, { ADB_GATEWAY: 'other' }]) {
    const { e, up, phone } = await world('adb-find-two-legs.json', vars);
    assert.equal(configured(e), false, JSON.stringify(vars));
    const r = await ask(e, phone, findAsk());
    assert.equal(r.status, 503);
    assert.equal(r.body.reason, 'unconfigured');
    assert.equal(up.calls.length, 0);
  }
  assert.equal(configured({ ADB_API_KEY: KEY, ADB_MONTHLY_UNITS: '10' }), true);
  assert.equal(configured({ ADB_API_KEY: KEY, ADB_MONTHLY_UNITS: '10', ADB_GATEWAY: 'RapidAPI' }), true);
  assert.equal(configured({ ADB_API_KEY: '  ', ADB_MONTHLY_UNITS: '10' }), false);
  const src = readFileSync(SRC, 'utf8');
  const hosts = new Set([...src.matchAll(/https:\/\/([a-z0-9.-]+)/gi)].map(m => m[1]).filter(h => /aerodatabox|api\.market/i.test(h)));
  assert.deepEqual([...hosts].sort(), ['aerodatabox.com', 'aerodatabox.p.rapidapi.com'], 'no address but RapidAPI\'s (and the credit link)');
});

test('only POST, only signed: GET is 404, an unsigned request 401, a copied request 409', async () => {
  const { e, phone } = await world('adb-find-two-legs.json');
  assert.equal((await worker.fetch(new Request(BASE + '/v1/flights'), e)).status, 404);
  assert.equal((await worker.fetch(await signed(phone, '', { method: 'GET' }), e)).status, 404);
  const unsigned = await worker.fetch(new Request(BASE + '/v1/flights', { method: 'POST', body: '{"ask":"status"}' }), e);
  assert.equal(unsigned.status, 401);
  const req = await signed(phone, JSON.stringify({ ask: 'status' }));
  assert.equal((await worker.fetch(req.clone(), e)).status, 200);
  assert.equal((await worker.fetch(req, e)).status, 409);
});

// ---- the gate: the maintainer's own phones only (decision point 1) -----------------

test('only a phone marked as the maintainer\'s own, still paired, gets anything; every other phone is refused', async () => {
  const { e, up } = makeEnv('adb-find-two-legs.json');
  addRadar(e);
  const status = async who => (await ask(e, who, { ask: 'status' })).status;
  const notEnabled = LOOKUP.refusals.find(x => x.name === 'not switched on').expect;

  const stranger = await newKey();
  assert.equal(await status(stranger), 403, 'not paired');

  // A giftee's or a friend's phone, paired with a named radar: refused.
  const other = await newKey();
  pairPhone(e, 'radar-1', other, 'Friend iPhone', false);
  for (const body of [{ ask: 'status' }, findAsk(), { ask: 'days', number: 'XX123', date: '2026-01-10' },
    { ask: 'route', from: 'QQA', to: 'RDU', part: 'rest' }]) {
    const r = await ask(e, other, body);
    assert.equal(r.status, 403, JSON.stringify(body));
    assert.deepEqual(r.body, notEnabled, 'the reason the app takes as "not available"');
  }

  const mine = await newKey();
  pairPhone(e, 'radar-1', mine, 'Owner iPhone', true);
  const r = await ask(e, mine, { ask: 'status' });
  assert.equal(r.status, 200);
  assert.deepEqual(r.body, LOOKUP.status.find(x => x.name === 'on').expect);

  // Marked as the maintainer's, but no longer paired: refused at once (a yes is never remembered).
  e.DB.raw.prepare('DELETE FROM pairings WHERE phone = ?').run(mine.id);
  assert.equal(await status(mine), 403, 'no longer paired');

  // Marked as the maintainer's phone in the table, but a radar's own key.
  const radar = await newKey();
  addRadar(e, radar.id, 'Self radar');
  pairPhone(e, 'radar-1', radar, 'Sneaky', true);
  assert.equal(await status(radar), 403, "a radar's key is never a phone");

  // Unmarking it ("Not mine") closes it at once.
  const later = await newKey();
  pairPhone(e, 'radar-1', later, 'Second owner phone', true);
  assert.equal(await status(later), 200);
  e.DB.raw.prepare('DELETE FROM owner_phones WHERE phone = ?').run(later.id);
  assert.equal(await status(later), 403);

  assert.equal(up.calls.length, 0, 'none of this fetches');
  assert.equal(rows(e, 'flight_spend').length, 0, 'status and refusals cost nothing');
  assert.equal(rows(e, 'flight_usage').length, 0);
});

test('no /fleet setting can open flight times to another phone: the old switches are gone', async () => {
  const { e, up } = makeEnv('adb-find-two-legs.json', { ADB_PHONES_PER_RADAR: '9' });
  addRadar(e);
  const other = await newKey();
  pairPhone(e, 'radar-1', other, 'Friend iPhone', false);
  for (const path of ['/fleet/flights/unit', '/fleet/flights/phone', '/fleet/flights/purge']) {
    const r = await fleetPost(e, path, { unit: 'radar-1', phone: other.id, on: '1' });
    assert.equal(r.status, 404, path);
  }
  for (const t of ['flight_units', 'flight_phones', 'flight_answers']) assert.ok(!allTables(e).includes(t), `no ${t} table`);
  assert.equal((await ask(e, other, findAsk())).status, 403);
  assert.equal(up.calls.length, 0);
  // The page offers no switch for flight times.
  const page = await (await fleetGet(e)).text();
  const section = page.slice(page.indexOf('<h2>Flight times (AeroDataBox)</h2>'));
  assert.ok(!/<form|<button/.test(section), 'no form in the flight section');
  assert.match(section, /needs AeroDataBox's written permission and a change to the code/);
  // In the code: the gate reads owner_phones and pairings only.
  const src = readFileSync(SRC, 'utf8');
  assert.ok(!/ADB_PHONES_PER_RADAR|flight_phones|flight_units/.test(src));
  const gate = src.slice(src.indexOf('async function isOwnersPhone'), src.indexOf('// ---- what the phone asked'));
  assert.match(gate, /await ownersPhone\(env\.DB, phone\)/);
  const shared = readFileSync(fileURLToPath(new URL('../src/owners.js', import.meta.url)), 'utf8');
  assert.match(shared, /FROM owner_phones o/);
  assert.ok(!/env\b/.test(shared), 'the shared test reads no setting');
});

// ---- checks (T5) -------------------------------------------------------------------

test('numbers, airports, days and parts are checked; anything else is refused at no cost', () => {
  assert.deepEqual(checkNumber('XX 123', 'number'), { number: 'XX123', prefix: 'XX', digits: '123' });
  assert.equal(checkNumber('XX0123', 'number').number, 'XX123');
  assert.equal(checkNumber('xx-123', 'number').number, 'XX123');
  assert.equal(checkNumber('XXX123', 'number').number, 'XXX123');
  assert.equal(checkNumber('Q9 45', 'number').number, 'Q945');
  assert.equal(checkNumber('XXX12AB', 'callsign').number, 'XXX12AB');
  assert.equal(checkNumber('xxx 0123', 'callsign').number, 'XXX123');
  for (const bad of ['../x', 'XX?1', 'XXXX1', 'XX12345', '12345', '', 'XX', 'XX 1/2', 'XX%2F1']) {
    assert.equal(checkNumber(bad, 'number'), null, bad);
  }
  assert.equal(checkNumber('XXX12AB', 'number'), null);
  assert.equal(checkNumber('XX123', 'callsign'), null);
  assert.equal(checkNumber(123, 'number'), null);
  assert.equal(checkNumber('XX123', 'reg'), null);

  assert.deepEqual(checkAirport('rdu'), { code: 'RDU', kind: 'iata' });
  assert.deepEqual(checkAirport('KRDU'), { code: 'KRDU', kind: 'icao' });
  for (const bad of ['RD', 'RDU1', 'KRDUX', '../', '', null]) assert.equal(checkAirport(bad), null, String(bad));

  assert.deepEqual(checkDate('2026-01-10', F, 180), { date: '2026-01-10' });
  assert.deepEqual(checkDate('2026-01-08', F, 180), { date: '2026-01-08' }, 'two days back');
  assert.deepEqual(checkDate('2026-01-07', F, 180), { reason: 'out_of_range' }, 'three days back');
  assert.deepEqual(checkDate('2026-07-09', F, 180), { date: '2026-07-09' }, '180 days ahead');
  assert.deepEqual(checkDate('2026-07-10', F, 180), { reason: 'out_of_range' });
  for (const bad of ['2026-02-30', '2026-1-10', '10/01/2026', '2026-01-10T00:00', '', 5]) {
    assert.deepEqual(checkDate(bad, F, 180), { reason: 'bad_request' }, String(bad));
  }
});

test('the relay refuses a bad question with no fetch, and ignores keys it does not know', async () => {
  const { e, up, phone } = await world('adb-find-two-legs.json');
  const refused = [
    { ask: 'board', from: 'QQA' }, { ask: 'raw', path: '/flights/airports/iata/QQA' }, {},
    findAsk('2026-01-10', '../x'), findAsk('2026-01-10', 'XX?1'), findAsk('2026-01-10', 'XXXX1'),
    findAsk('2026-01-10', 'XX123', { by: 'reg' }),
    { ask: 'days', number: 'XXX12AB', date: '2026-01-10', by: 'callsign' },
    { ask: 'route', from: 'QQA', to: 'QQA', date: '2026-01-10', part: 'early' },
    { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'rest' },
    { ask: 'route', from: 'QQA', to: 'RDU', part: 'early' },
    { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'all' },
  ];
  for (const body of refused) {
    const r = await ask(e, phone, body);
    assert.equal(r.status, 400, JSON.stringify(body));
    assert.deepEqual(r.body, { error: WORDS.bad_request, reason: 'bad_request' });
  }
  const far = await ask(e, phone, findAsk('2026-07-10'));
  assert.equal(far.status, 400);
  assert.deepEqual(far.body, LOOKUP.refusals.find(x => x.name === 'too far ahead').expect);
  assert.equal((await ask(e, phone, findAsk('2026-01-07'))).body.reason, 'out_of_range');
  assert.equal(up.calls.length, 0);
  assert.equal(rows(e, 'flight_usage').length, 0, 'no unit spent');

  // Extra keys change nothing that reaches the flight service.
  const r = await ask(e, phone, { ...findAsk(), url: 'https://example.com/', path: '/x', headers: { a: 1 }, withLocation: true });
  assert.equal(r.status, 200);
  assert.equal(up.calls.length, 1);
  assert.equal(up.calls[0].url, `${RAPID}/flights/number/XX123/2026-01-10?dateLocalRole=Both&withAircraftImage=false&withLocation=false&withFlightPlan=false`);
});

test('the relay refuses a bad question with no fetch, and ignores keys it does not know', async () => {
  const { e, up, phone } = await world('adb-find-two-legs.json');
  const refused = [
    { ask: 'board', from: 'QQA' }, { ask: 'raw', path: '/flights/airports/iata/QQA' }, {},
    findAsk('2026-01-10', '../x'), findAsk('2026-01-10', 'XX?1'), findAsk('2026-01-10', 'XXXX1'),
    findAsk('2026-01-10', 'XX123', { by: 'reg' }),
    { ask: 'days', number: 'XXX12AB', date: '2026-01-10', by: 'callsign' },
    { ask: 'route', from: 'QQA', to: 'QQA', date: '2026-01-10', part: 'early' },
    { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'rest' },
    { ask: 'route', from: 'QQA', to: 'RDU', part: 'early' },
    { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'all' },
    { ask: 'export' }, { ask: 'bulk', numbers: ['XX1', 'XX2'] },
  ];
  for (const body of refused) {
    const r = await ask(e, phone, body);
    assert.equal(r.status, 400, JSON.stringify(body));
    assert.deepEqual(r.body, { error: WORDS.bad_request, reason: 'bad_request' });
  }
  const far = await ask(e, phone, findAsk('2026-07-10'));
  assert.equal(far.status, 400);
  assert.deepEqual(far.body, LOOKUP.refusals.find(x => x.name === 'too far ahead').expect);
  assert.equal((await ask(e, phone, findAsk('2026-01-07'))).body.reason, 'out_of_range');
  assert.equal(up.calls.length, 0);
  assert.equal(rows(e, 'flight_usage').length, 0, 'no unit spent');

  // Extra keys change nothing that reaches the flight service.
  const r = await ask(e, phone, { ...findAsk(), url: 'https://example.com/', path: '/x', headers: { a: 1 }, withLocation: true });
  assert.equal(r.status, 200);
  assert.equal(up.calls.length, 1);
  assert.equal(up.calls[0].url, `${RAPID}/flights/number/XX123/2026-01-10?dateLocalRole=Both&withAircraftImage=false&withLocation=false&withFlightPlan=false`);
});

// ---- the upstream request ----------------------------------------------------------

test('every upstream URL is built by the relay, goes to RapidAPI with the key header only, uncached, and nothing about the phone', async () => {
  const { e, up, phone } = await world(url => (url.includes('/dates/') ? 'adb-days.json'
    : url.includes('/airports/') ? 'adb-board-early.json' : 'adb-find-two-legs.json'));
  const asks = [
    [findAsk(), `/flights/number/XX123/2026-01-10?dateLocalRole=Both&withAircraftImage=false&withLocation=false&withFlightPlan=false`],
    [{ ask: 'find', number: 'XXX 0123', date: '2026-01-11', by: 'callsign' }, `/flights/callsign/XXX123/2026-01-11?dateLocalRole=Both&withAircraftImage=false&withLocation=false&withFlightPlan=false`],
    [{ ask: 'days', number: 'XX 123', date: '2026-01-10' }, '/flights/number/XX123/dates/2026-01-07/2026-01-13'],
    [{ ask: 'route', from: 'qqa', to: 'RDU', date: '2026-01-10', part: 'early' }, '/flights/airports/iata/QQA/2026-01-10T00:00/2026-01-10T11:59?direction=Departure&withLeg=true&withCodeshared=false&withCargo=false&withPrivate=false&withCancelled=true&withLocation=false'],
    [{ ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-11', part: 'late' }, '/flights/airports/iata/QQA/2026-01-11T12:00/2026-01-11T23:59?direction=Departure&withLeg=true&withCodeshared=false&withCargo=false&withPrivate=false&withCancelled=true&withLocation=false'],
    [{ ask: 'route', from: 'KQQA', to: 'RDU', part: 'rest' }, '/flights/airports/icao/KQQA?offsetMinutes=-120&durationMinutes=720&direction=Departure&withLeg=true&withCodeshared=false&withCargo=false&withPrivate=false&withCancelled=true&withLocation=false'],
  ];
  for (const [body, path] of asks) {
    const r = await ask(e, phone, body, { 'CF-Connecting-IP': '192.168.1.23' });
    assert.equal(r.status, 200, JSON.stringify(body));
    assert.equal(up.calls.at(-1).url, RAPID + path);
  }
  for (const c of up.calls) {
    assert.deepEqual(Object.keys(c.headers).sort(), ['Accept', 'User-Agent', 'X-RapidAPI-Host', 'X-RapidAPI-Key']);
    assert.equal(c.headers['X-RapidAPI-Key'], KEY);
    assert.equal(c.headers['X-RapidAPI-Host'], 'aerodatabox.p.rapidapi.com');
    assert.equal(c.redirect, 'manual', 'a redirect would take the key with it');
    assert.equal(c.cache, 'no-store', 'never in a cache');
    assert.equal(c.cf.cacheTtl, -1, "never in Cloudflare's cache");
    const all = c.url + JSON.stringify(c.headers);
    assert.ok(!all.includes(phone.id) && !all.includes('192.168.1.23') && !/X-FR-|CF-Connecting/i.test(all));
    if (!c.url.includes('/dates/')) assert.match(c.url, /withLocation=false/);
  }
});

// ---- nothing is stored (decision point 2) -------------------------------------------

const SIGNING_TABLES = ['replay_guard', 'write_budget'];
test('nothing AeroDataBox sends is stored: every D1 write in the flight path is to a counter table', async () => {
  const answers = url => (url.includes('/dates/') ? 'adb-days.json' : url.includes('/airports/') ? 'adb-board-early.json'
    : url.includes('XX55') ? 'adb-find-schedule-only.json' : 'adb-find-two-legs.json');
  const { e, up, phone } = await world(answers);
  const before = everyRow(e);
  const bodies = [findAsk(), findAsk('2026-01-10', 'XX55', { for: 'watch' }), { ask: 'days', number: 'XX123', date: '2026-01-10' },
    { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'early' }, { ask: 'route', from: 'QQA', to: 'RDU', part: 'rest' },
    { ask: 'status' }];
  e.DB.writes.length = 0;
  for (const body of bodies) assert.equal((await ask(e, phone, body)).status, 200, JSON.stringify(body));
  // Failures and refusals too.
  for (const how of [204, 400, 451, 500, 401, { status: 429, body: 'quota' }, { status: 200, body: '{not json' }]) {
    resetFlightsMemory();
    clock += 2 * H;
    const w = await world(how);
    w.e.DB.writes.length = 0;
    await ask(w.e, w.phone, findAsk('2026-01-11'));
    // The signature check's own two are the only others: a signature, and a day's count of changes. Never a flight.
    assert.deepEqual([...new Set(w.e.DB.writes)].filter(t => !COUNTER_TABLES.includes(t) && !SIGNING_TABLES.includes(t)), [], JSON.stringify(how));
  }
  const tables = [...new Set(e.DB.writes)];
  assert.ok(tables.includes('flight_usage') && tables.includes('flight_spend'));
  assert.deepEqual(tables.filter(t => !COUNTER_TABLES.includes(t) && !SIGNING_TABLES.includes(t)), []);
  assert.deepEqual([...COUNTER_TABLES].sort(), ['flight_spend', 'flight_usage']);
  // No row anywhere holds a flight, an airport, a time or a word from an answer.
  const after = everyRow(e);
  for (const word of ['XX123', 'XX 123', 'XX55', 'XXX123', 'QQA', 'RDU', 'Example', 'C19', '1768050300', 'a00001', '2026-01-10']) {
    assert.ok(!after.includes(word) || before.includes(word), word);
  }
  // Each counter row holds numbers and keyed tags only.
  for (const r of rows(e, 'flight_spend')) {
    assert.match(r.tag, /^[0-9a-f]{16}$/);
    assert.ok(Number.isInteger(r.day) && Number.isInteger(r.n));
  }
  const cols = t => e.DB.raw.prepare(`SELECT name FROM pragma_table_info('${t}')`).all().map(c => c.name);
  assert.deepEqual(cols('flight_spend'), ['tag', 'day', 'n']);
  assert.deepEqual(cols('flight_usage'), ['cycle', 'units', 'calls', 'refused', 'hold_until', 'remaining', 'updated']);
  assert.ok(up.calls.length >= bodies.length - 1);
});

test('the same question twice is asked twice: no copy is kept to answer from', async () => {
  const { e, up, phone } = await world('adb-find-two-legs.json');
  const second = await newKey();
  pairPhone(e, 'radar-1', second, 'Owner iPad', true);
  const a = await ask(e, phone, findAsk());
  const b = await ask(e, second, findAsk());
  assert.equal(a.status, 200);
  assert.equal(b.status, 200);
  assert.equal(up.calls.length, 2, 'one call each');
  assert.equal(a.body.fetched, clock, "the relay's fetch time: now");
  assert.equal(a.body.stale, false);
  assert.equal(usage(e).units, 2 * UNITS.find);
});

test('the code keeps no answer: no Cache API, no KV, and SQL writes only to the counter tables', () => {
  const src = readFileSync(SRC, 'utf8');
  const code = src.replace(/\/\/.*$/gm, '').replace(/\/\*\*?[^]*?\*\//g, '');
  assert.ok(!/\bcaches\b|cacheGet|cachePut|\.put\(|KV\b|env\.\w*KV|ctx\.waitUntil/.test(code), 'no cache or store of any kind');
  const written = [...code.matchAll(/(?:INSERT\s+(?:OR\s+\w+\s+)?INTO|(?<!DO\s)UPDATE|DELETE\s+FROM|REPLACE\s+INTO)\s+(\w+)/gi)].map(m => m[1]);
  assert.ok(written.length >= 4);
  for (const t of written) assert.ok(COUNTER_TABLES.includes(t), t);
  // The cleanup touches only the counter tables, and no table of answers remains anywhere.
  for (const file of [SRC, CLEANUP_SRC, SCHEMA, MIGRATION]) {
    assert.ok(!/flight_answers|flight_units|flight_phones/.test(readFileSync(file, 'utf8')), file);
  }
});

// ---- trimming -------------------------------------------------------------------------

test('each made-up answer is trimmed to exactly the shared fixture', async () => {
  assert.equal(LOOKUP.madeUp, true);
  for (const c of LOOKUP.answers) {
    if (c.upstream) assert.equal(FIX(c.upstream).madeUp, true, c.upstream);
    const { e, phone } = await world(c.upstream || 204);
    const r = await ask(e, phone, c.ask);
    assert.equal(r.status, 200, c.name);
    assert.deepEqual(r.body, c.expect, c.name);
    for (const word of ['N0000X', '"reg"', 'runway', 'location', 'image', 'predicted', 'checkInDesk', 'greatCircle', 'lastUpdated', 'A00001']) {
      assert.ok(!r.text.includes(word), `${c.name}: ${word}`);
    }
  }
  assert.deepEqual(SOURCE, { ...LOOKUP.status[0].expect.source }, 'the credit is always required');
});

test('times are read in each form; a time that does not parse is left out', () => {
  assert.deepEqual(parseTime({ utc: '2026-01-10 13:05Z', local: '2026-01-10 08:05-05:00' }), { t: 1768050300, offset: -300 });
  assert.deepEqual(parseTime({ utc: '2026-01-10T13:05Z' }), { t: 1768050300, offset: null });
  assert.deepEqual(parseTime({ utc: '2026-01-10T13:05:00Z', local: '2026-01-10T18:35:00+05:30' }), { t: 1768050300, offset: 330 });
  assert.deepEqual(parseTime({ utc: '2026-01-10 13:05Z', local: '2026-01-10 13:05Z' }), { t: 1768050300, offset: 0 });
  for (const bad of [{ utc: 'unknown' }, { utc: '2026-01-10 13:05' }, { utc: '2026-02-30 13:05Z' }, { utc: '2026-01-10 25:05Z' }, {}, null, '2026-01-10 13:05Z']) {
    assert.equal(parseTime(bad), null, JSON.stringify(bad));
  }
  const [two] = trimFind(FIX('adb-find-two-legs.json').body).slice(1);
  assert.equal(two.from.revised, undefined, 'the unreadable revised time is not guessed');
  assert.equal(two.from.sched, 1768057800);
});

test('statuses and codeshares are mapped, the aircraft address and airport position never passed, duplicates removed, and a notice passed on', async () => {
  const contract = (status, codeshareStatus, extra = {}) => ({
    number: 'XX 1', status, codeshareStatus, departure: { airport: { iata: 'QQA' }, scheduledTime: { utc: '2026-01-10 13:05Z' } },
    arrival: { airport: { iata: 'RDU' } }, ...extra,
  });
  const map = { Expected: 'scheduled', CheckIn: 'check_in', GateClosed: 'gate_closed', EnRoute: 'en_route', Canceled: 'cancelled',
    CanceledUncertain: 'maybe_cancelled', Diverted: 'diverted', Approaching: 'approaching', Departed: 'departed', Nonsense: 'unknown' };
  for (const [from, to] of Object.entries(map)) assert.equal(trimFind([contract(from, 'IsOperator')])[0].status, to);
  assert.equal(trimFind([contract('Expected', 'IsCodeshared')])[0].codeshare, 'marketing');
  assert.equal(trimFind([contract('Expected', 'Whatever')])[0].codeshare, 'unknown');
  // Nothing of AeroDataBox may pick an aircraft on the map: the planned address never reaches the phone.
  assert.equal(trimFind([contract('Expected', 'IsOperator', { aircraft: { modeS: 'ABC123', reg: 'N0000X' } })])[0].aircraft, undefined);
  assert.deepEqual(trimFind([contract('Expected', 'IsOperator', { aircraft: { modeS: 'ABC123', model: 'Example 320' } })])[0].aircraft, { model: 'Example 320' });
  const placed = trimFind([contract('Expected', 'IsOperator', { arrival: { airport: { iata: 'RDU', name: 'Raleigh-Durham', location: { lat: 35.8776, lon: -78.7875 } } } })])[0];
  assert.deepEqual(placed.to, { iata: 'RDU', name: 'Raleigh-Durham', live: false });
  assert.equal(trimFind([contract('Expected', 'IsOperator', { aircraft: { modeS: 'not hex' } })])[0].aircraft, undefined);
  assert.equal(trimFind(FIX('adb-find-duplicate.json').body).length, 1);
  assert.equal(dedupeLegs([{ number: 'A', from: { iata: 'X', sched: 2 } }, { number: 'A', from: { iata: 'X' } }, { number: 'A', from: { iata: 'X', sched: 1 } }])
    .map(l => l.from.sched ?? null).join(','), '1,2,');
  assert.deepEqual(trimFind({ not: 'a list' }), []);

  const body = FIX('adb-find-schedule-only.json').body;
  body[0].notice = 'Made-up notice that came with the data.';
  const { e, phone } = await world({ status: 200, body });
  const r = await ask(e, phone, findAsk('2026-01-10', 'XX55'));
  assert.equal(r.body.source.notice, 'Made-up notice that came with the data.');
  assert.equal(r.body.legs[0].notice, undefined);
});

test('a route answer holds only flights to the asked airport, at most 60, without addresses', async () => {
  const board = FIX('adb-board-early.json').body;
  const many = Array.from({ length: 70 }, (_, i) => ({
    ...structuredClone(board.departures[1]), number: `XX ${500 + i}`,
    departure: { ...board.departures[1].departure, scheduledTime: { utc: `2026-01-10 ${String(5 + Math.floor(i / 10)).padStart(2, '0')}:${String(i % 10)}0Z`, local: '2026-01-10 00:00-05:00' } },
  }));
  const big = { departures: [...board.departures, ...many], arrivals: [] };
  const trimmed = trimBoard(big, 'RDU', 'QQA');
  assert.equal(trimmed.length, 60);
  assert.ok(trimmed.every(f => f.to.iata === 'RDU' && !f.aircraft?.hex));
  const { e, up, phone } = await world({ status: 200, body: big });
  const r = await ask(e, phone, { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'early' });
  assert.equal(r.body.flights.length, 60);
  assert.ok(!r.text.includes('a00002') && !r.text.includes('A00002') && !r.text.includes('N0000X'));
  assert.ok(!r.text.includes('XX 400'), 'a row with no arrival airport is never passed on');
  // Another destination is a new call: the board was not kept.
  const other = await ask(e, phone, { ask: 'route', from: 'QQA', to: 'QQB', date: '2026-01-10', part: 'early' });
  assert.deepEqual(other.body.flights.map(f => f.number), ['XX 200']);
  assert.equal(up.calls.length, 2);
});

// ---- the daily cleanup ---------------------------------------------------------------

test('the flight counters are deleted in their own batch: a failure in either batch does not stop the other', async () => {
  const { e } = makeEnv();
  const db = e.DB.raw;
  const now = clock;
  const seed = () => {
    db.prepare("INSERT OR REPLACE INTO flight_spend (tag, day, n) VALUES ('old', ?, 1)").run(budgetDay(now) - 1);
    db.prepare("INSERT OR REPLACE INTO replay_guard (sig, expires) VALUES ('old', ?)").run(now - 1);
  };
  const batches = [];
  const spy = { ...e.DB, batch: async stmts => { batches.push(stmts.length); return e.DB.batch(stmts); } };
  seed();
  await cleanup(spy, now);
  assert.deepEqual(batches, [flightCleanupStatements(e.DB, now).length, cleanupStatements(e.DB, now).length, watchCleanupStatements(e.DB, now).length]);
  assert.equal(flightCleanupStatements(e.DB, now).length, 2, 'two counter tables, nothing else');
  assert.equal(cleanupStatements(e.DB, now).length, 19, 'the main batch is unchanged');

  seed();
  db.exec('DROP TABLE live_activity_ends');          // the main batch now fails
  await assert.rejects(cleanup(e.DB, now));
  assert.equal(rows(e, 'flight_spend').length, 0, 'the flight batch still ran');
  assert.equal(rows(e, 'replay_guard').length, 1, 'the failed batch rolled back');

  const { e: e2 } = makeEnv();
  e2.DB.raw.prepare("INSERT INTO replay_guard (sig, expires) VALUES ('old', ?)").run(now - 1);
  e2.DB.raw.exec('DROP TABLE flight_spend');         // the flight batch now fails
  await assert.rejects(cleanup(e2.DB, now));
  assert.equal(rows(e2, 'replay_guard').length, 0, 'the main batch still ran');
});

test('the cleanup forgets yesterday\'s day shares and cycles over a year old', async () => {
  const { e } = await world();
  const db = e.DB.raw;
  db.prepare("INSERT INTO flight_spend (tag, day, n) VALUES ('t-old', ?, 1), ('t-now', ?, 1)").run(budgetDay(clock) - 1, budgetDay(clock));
  db.prepare("INSERT INTO flight_usage (cycle, units, calls, refused, updated) VALUES ('2024-06-01', 1, 1, 0, 0), ('2025-12-01', 1, 1, 0, 0)").run();
  await cleanup(e.DB, clock);
  assert.deepEqual(rows(e, 'flight_spend').map(r => r.tag), ['t-now']);
  assert.deepEqual(rows(e, 'flight_usage').map(r => r.cycle), ['2025-12-01']);
});

// ---- size ---------------------------------------------------------------------------

function bodyStream(bytes, chunk, seen) {
  let sent = 0;
  return new ReadableStream({
    pull(c) {
      seen.read = true;
      if (sent >= bytes) { c.close(); return; }
      const n = Math.min(chunk, bytes - sent);
      sent += n;
      seen.sent = sent;
      c.enqueue(new Uint8Array(n).fill(32));
    },
  });
}

test('a board too long to read is never read whole, and is refused as too long', async () => {
  for (const withLength of [true, false]) {
    const seen = {};
    const res = () => new Response(bodyStream(BOARD_MAX_BYTES + 100_000, 64 * 1024, seen), {
      status: 200, headers: withLength ? { 'Content-Length': String(BOARD_MAX_BYTES + 100_000) } : {},
    });
    const { e, phone } = await world(url => (url.includes('/airports/') ? res() : 'adb-find-two-legs.json'));
    const route = { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'early' };
    const r = await ask(e, phone, route);
    assert.equal(r.status, 503);
    assert.deepEqual(r.body, { error: WORDS.too_long, reason: 'too_long' });
    if (withLength) assert.ok(!seen.read || (seen.sent || 0) <= 64 * 1024, 'not read past its length');
    else assert.ok(seen.sent <= BOARD_MAX_BYTES + 4 * 64 * 1024, `abandoned at the cap (${seen.sent})`);
    assert.equal((await ask(e, phone, findAsk())).status, 200, 'number search is not held');
  }
});

test('a route ask parses the board once and never turns the whole board to text', async () => {
  const proto = FIX('adb-board-early.json').body.departures[0];
  const departures = Array.from({ length: 400 }, (_, i) => {
    const c = structuredClone(proto);
    c.number = `XX ${i}`;
    c.callSign = `XXX${i}`;
    c.arrival.airport.iata = i % 2 ? 'RDU' : 'QQB';
    return c;
  });
  const { e, phone } = await world({ status: 200, body: { departures } });
  const big = 50_000;
  const seen = { parse: 0, stringify: 0 };
  const { parse, stringify } = JSON;
  JSON.parse = function (t, ...a) { if (typeof t === 'string' && t.length > big) seen.parse++; return parse.call(this, t, ...a); };
  JSON.stringify = function (...a) { const t = stringify.apply(this, a); if (typeof t === 'string' && t.length > big) seen.stringify++; return t; };
  let r;
  try {
    r = await ask(e, phone, { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'early' });
  } finally {
    JSON.parse = parse;
    JSON.stringify = stringify;
  }
  assert.equal(r.status, 200);
  assert.ok(r.body.flights.length > 0 && r.body.flights.every(f => f.to.iata === 'RDU'));
  // The stand-in service's own stringify of its body is the one big stringify.
  assert.deepEqual(seen, { parse: 1, stringify: 1 });
});

// ---- the budget ---------------------------------------------------------------------

test('cycles start on ADB_CYCLE_DAY, across month ends and short months', () => {
  assert.deepEqual(cycleOf(F, 1), { cycle: '2026-01-01', next: '2026-02-01', nextAt: Date.UTC(2026, 1, 1) / 1000, daysLeft: 22 });
  assert.equal(cycleOf(F, 15).cycle, '2025-12-15');
  assert.equal(cycleOf(F, 15).next, '2026-01-15');
  assert.equal(cycleOf(Date.UTC(2026, 1, 10) / 1000, 31).cycle, '2026-01-31');
  assert.equal(cycleOf(Date.UTC(2026, 1, 10) / 1000, 31).next, '2026-02-28');
  assert.equal(cycleOf(Date.UTC(2026, 1, 28, 12) / 1000, 31).cycle, '2026-02-28');
  assert.equal(cycleOf(Date.UTC(2026, 1, 28, 12) / 1000, 31).next, '2026-03-31');
  assert.equal(cycleOf(Date.UTC(2026, 11, 31) / 1000, 5).next, '2027-01-05');
  assert.equal(cycleOf(Date.UTC(2026, 0, 31, 23) / 1000, 1).daysLeft, 1);
});

test('the stops: route search to 70%, everything to 80%, near flights to 92%, then nothing', () => {
  const cap = 1000;
  assert.equal(stopFor('route', 699, cap, false), null);
  assert.equal(stopFor('route', 700, cap, false), 'quota');
  assert.equal(stopFor('find', 799, cap, false), null);
  assert.equal(stopFor('find', 800, cap, false), 'near_only');
  assert.equal(stopFor('find', 800, cap, true), null);
  assert.equal(stopFor('route', 800, cap, true), 'near_only');
  assert.equal(stopFor('find', 919, cap, true), null);
  assert.equal(stopFor('find', 920, cap, true), 'quota');
  assert.equal(stopFor('days', 0, 0, true), 'quota');
  assert.deepEqual(STOPS, { route: 0.7, near: 0.8, all: 0.92 });
});

test('at each stop the relay refuses as it says, and tells the phone when it resumes', async () => {
  const setUsed = (e, units) => e.DB.raw.prepare(
    "INSERT INTO flight_usage (cycle, units, calls, refused, updated) VALUES ('2026-01-01', ?, 0, 0, 0) ON CONFLICT(cycle) DO UPDATE SET units = excluded.units"
  ).run(units);
  const { e, up, phone } = await world(url => (url.includes('/airports/') ? 'adb-board-early.json' : 'adb-find-two-legs.json'));
  const route = { ask: 'route', from: 'QQA', to: 'RDU', date: '2026-01-10', part: 'early' };

  setUsed(e, 7000);
  let r = await ask(e, phone, route);
  assert.equal(r.status, 503);
  assert.deepEqual(r.body, { error: WORDS.quota, reason: 'quota', resumes: '2026-02-01' });
  assert.equal(r.retry, '3600');
  assert.deepEqual((await ask(e, phone, { ask: 'status' })).body, LOOKUP.status.find(x => x.name === 'route search paused').expect);
  assert.equal((await ask(e, phone, findAsk('2026-01-20'))).status, 200, 'number search still runs');

  setUsed(e, 8000);
  r = await ask(e, phone, findAsk('2026-01-25'));
  assert.equal(r.status, 503);
  assert.equal(r.body.reason, 'near_only');
  assert.equal(r.body.resumes, '2026-02-01');
  assert.deepEqual((await ask(e, phone, { ask: 'status' })).body, LOOKUP.status.find(x => x.name === 'near flights only').expect);
  assert.equal((await ask(e, phone, findAsk('2026-01-11'))).status, 200, 'tomorrow still runs');

  setUsed(e, 9200);
  const calls = up.calls.length;
  r = await ask(e, phone, findAsk('2026-01-10'));
  assert.equal(r.body.reason, 'quota');
  assert.equal(up.calls.length, calls);
  assert.ok(usage(e).refused >= 2, 'refusals are counted');
});

test('the reservation cannot pass its stop, and a refused share leaves the units untouched', async () => {
  const { e, up, phone } = await world('adb-find-two-legs.json');
  e.DB.raw.prepare("INSERT INTO flight_usage (cycle, units, calls, refused, updated) VALUES ('2026-01-01', 7999, 0, 0, 0)").run();
  const r = await ask(e, phone, findAsk('2026-01-25'));
  assert.equal(r.body.reason, 'near_only', '7999 + 2 would pass the 80% stop');
  assert.equal(usage(e).units, 7999);
  assert.equal(up.calls.length, 0);

  const { e: e2, up: up2, phone: p2 } = await world('adb-find-two-legs.json');
  const day = budgetDay(clock);
  e2.DB.raw.prepare('INSERT INTO flight_spend (tag, day, n) VALUES (?, ?, ?)').run(await tagOf(e2, 'units', day, p2.id), day, SHARES.phoneUnits - 1);
  const r2 = await ask(e2, p2, findAsk());
  assert.equal(r2.status, 429);
  assert.equal(r2.body.reason, 'phone_day');
  assert.equal(up2.calls.length, 0);
  assert.equal(usage(e2)?.units ?? 0, 0);
});

test('the day shares: a phone\'s asks and searches, and its units, each with its reason', async () => {
  const day = budgetDay(clock);
  const fill = async (e, kind, id, n) => e.DB.raw.prepare('INSERT INTO flight_spend (tag, day, n) VALUES (?, ?, ?)').run(await tagOf(e, kind, day, id), day, n);

  let w = await world('adb-find-two-legs.json');
  await fill(w.e, 'searches', w.phone.id, SHARES.phoneSearches);
  clock = 1768089600 - 18000;
  let r = await ask(w.e, w.phone, findAsk());
  assert.equal(r.status, 429);
  const fixture = LOOKUP.refusals.find(x => x.name === "the phone's day");
  assert.deepEqual(r.body, fixture.expect);
  assert.equal(r.retry, String(fixture.retryAfter));
  assert.equal((await ask(w.e, w.phone, findAsk('2026-01-10', 'XX123', { for: 'watch' }))).status, 200, 'a saved flight\'s refresh is not a search');

  clock = F;
  w = await world('adb-find-two-legs.json');
  await fill(w.e, 'asks', w.phone.id, SHARES.phoneAsks);
  r = await ask(w.e, w.phone, findAsk('2026-01-10', 'XX123', { for: 'watch' }));
  assert.equal(r.body.reason, 'phone_day');
  assert.equal(w.up.calls.length, 0);
});

test('the pacing line keeps a cycle from being spent in its first days', async () => {
  // 1000 units, 22 days left: 2 x 920 / 22 = 83 units today.
  const { e, up, phone } = await world('adb-find-two-legs.json', { ADB_MONTHLY_UNITS: '1000' });
  const day = budgetDay(clock);
  e.DB.raw.prepare('INSERT INTO flight_spend (tag, day, n) VALUES (?, ?, ?)').run(await tagOf(e, 'all', day, ''), day, 82);
  const r = await ask(e, phone, findAsk());
  assert.equal(r.status, 503);
  assert.deepEqual(r.body, { error: WORDS.quota, reason: 'quota', resumes: '2026-01-11' });
  assert.equal(up.calls.length, 0);
  e.DB.raw.prepare('UPDATE flight_spend SET n = 81 WHERE tag = ?').run(await tagOf(e, 'all', day, ''));
  assert.equal((await ask(e, phone, findAsk())).status, 200);
});

test('the provider\'s counts: more used is taken, less is not, and a call reported as 6 units is charged 6', async () => {
  const run = async headers => {
    const { e, phone } = await world({ ...FIX('adb-find-two-legs.json'), headers });
    assert.equal((await ask(e, phone, findAsk())).status, 200);
    return usage(e);
  };
  assert.equal((await run({})).units, UNITS.find);
  const more = await run({ 'x-ratelimit-units-remaining': '9000' });
  assert.deepEqual([more.units, more.remaining], [1000, 9000]);
  assert.equal((await run({ 'x-ratelimit-units-remaining': '9999' })).units, UNITS.find);
  assert.equal((await run({ 'x-ratelimit-units-used': '6' })).units, 6);
});

test('a 429 that says the quota is used marks the cycle used up', async () => {
  const { e, up, phone } = await world({ status: 429, body: '{"message":"You have exceeded the MONTHLY quota"}' });
  const r = await ask(e, phone, findAsk());
  assert.equal(r.status, 503);
  assert.equal(r.body.reason, 'quota');
  assert.equal(usage(e).units, 10000);
  assert.equal((await ask(e, phone, findAsk('2026-01-11'))).body.reason, 'quota');
  assert.equal(up.calls.length, 1);
});

test('a 429 that says the quota is used marks the cycle used up', async () => {
  const { e, up, phone } = await world({ status: 429, body: '{"message":"You have exceeded the MONTHLY quota"}' });
  const r = await ask(e, phone, findAsk());
  assert.equal(r.status, 503);
  assert.equal(r.body.reason, 'quota');
  assert.equal(usage(e).units, 10000);
  assert.equal((await ask(e, phone, findAsk('2026-01-11'))).body.reason, 'quota');
  assert.equal(up.calls.length, 1);
});

test('day tags are keyed: not the unkeyed budget form, different with another key, never a phone id', async () => {
  const { e, phone } = await world('adb-find-two-legs.json');
  await ask(e, phone, findAsk());
  const day = budgetDay(clock);
  const tag = await tagOf(e, 'asks', day, phone.id);
  assert.match(tag, /^[0-9a-f]{16}$/);
  const unkeyed = (await sha256Hex(new TextEncoder().encode(`stratoscan-budget-v1:${day}:asks:${phone.id}`))).slice(0, 16);
  assert.notEqual(tag, unkeyed);
  assert.notEqual(tag, await tagOf({ ADB_API_KEY: 'another-made-up-key' }, 'asks', day, phone.id));
  assert.equal(await tagOf({}, 'asks', day, phone.id), null);
  const tags = rows(e, 'flight_spend').map(r => r.tag);
  assert.ok(tags.includes(tag));
  assert.ok(!JSON.stringify(rows(e, 'flight_spend')).includes(phone.id));
  assert.ok(!JSON.stringify(rows(e, 'flight_spend')).includes('radar-1'));
});

// ---- failures ------------------------------------------------------------------------

test('the service\'s refusals and failures hold calls for their time', async () => {
  const cases = [
    [401, flightsTune.keyHoldS], [403, flightsTune.keyHoldS],
    [{ status: 429, headers: { 'Retry-After': '2' } }, flightsTune.rateHoldMinS],
    [{ status: 429, headers: { 'Retry-After': '600' } }, flightsTune.rateHoldMaxS],
    [{ status: 429, headers: { 'Retry-After': '30' } }, 30],
    [500, flightsTune.failHoldS], [503, flightsTune.failHoldS], ['throw', flightsTune.failHoldS],
    [{ status: 200, body: '{not json' }, flightsTune.failHoldS],
  ];
  for (const [how, hold] of cases) {
    resetFlightsMemory();
    clock = F;
    const { e, up, phone } = await world(how);
    const r = await ask(e, phone, findAsk());
    assert.equal(r.status, 503, JSON.stringify(how));
    assert.deepEqual(r.body, { error: WORDS.busy, reason: 'busy' });
    assert.equal(r.retry, String(hold), JSON.stringify(how));
    assert.equal(usage(e).hold_until, clock + hold);
    resetFlightsMemory();       // another isolate sees the hold too
    clock += 1;
    assert.equal((await ask(e, phone, findAsk('2026-01-11'))).body.reason, 'busy');
    assert.equal(up.calls.length, 1, `held: ${JSON.stringify(how)}`);
  }
});

test('a service that never answers is given up on in time', async () => {
  const saved = flightsTune.fetchTimeoutMs;
  flightsTune.fetchTimeoutMs = 100;
  try {
    const { e, phone } = await world('hang');
    const t0 = performance.now();
    const r = await ask(e, phone, findAsk());
    assert.equal(r.body.reason, 'busy');
    assert.ok(performance.now() - t0 < 2000);
  } finally {
    flightsTune.fetchTimeoutMs = saved;
  }
});

test('a 400 is bad_request, a 451 not_available, and a 204 an empty answer, each passed on and not kept', async () => {
  for (const [status, reason] of [[400, 'bad_request'], [451, 'not_available']]) {
    const { e, up, phone } = await world(status);
    const r = await ask(e, phone, findAsk());
    assert.equal(r.status, 400);
    assert.deepEqual(r.body, { error: WORDS[reason], reason });
    await ask(e, phone, findAsk());
    assert.equal(up.calls.length, 2, 'asked again: nothing was kept');
  }
  const { e, up, phone } = await world(204);
  for (const body of [findAsk(), { ask: 'days', number: 'XX123', date: '2026-01-10' }, { ask: 'route', from: 'QQA', to: 'RDU', part: 'rest' }]) {
    const r = await ask(e, phone, body);
    assert.equal(r.status, 200);
    assert.deepEqual(r.body.legs ?? r.body.days ?? r.body.flights, []);
  }
  assert.equal(up.calls.length, 3);
});

// ---- the key and the logs ---------------------------------------------------------------

test('the key is never in an answer, a header, a stored row, the fleet page or a log line', async () => {
  const lines = [];
  const saved = {};
  for (const k of ['log', 'warn', 'error', 'info', 'debug']) {
    saved[k] = console[k];
    console[k] = (...a) => lines.push(a.map(String).join(' '));
  }
  const seen = [];
  try {
    for (const how of ['adb-find-two-legs.json', 401, 429, 500, 'throw', 400, 451, 204, { status: 200, body: 'x' }]) {
      resetFlightsMemory();
      const { e, phone } = await world(how);
      for (const body of [{ ask: 'status' }, findAsk(), { ask: 'route', from: 'QQA', to: 'RDU', part: 'rest' }]) {
        const r = await ask(e, phone, body);
        seen.push(r.text, JSON.stringify([...r.headers]));
      }
      seen.push(everyRow(e));
      const page = await fleetGet(e);
      seen.push(await page.text(), JSON.stringify([...page.headers]));
    }
  } finally {
    Object.assign(console, saved);
  }
  const all = seen.join('\n') + lines.join('\n');
  assert.ok(!all.includes(KEY));
  assert.ok(lines.length > 0 && lines.every(l => /^flights: upstream (refused|failed)$/.test(l)), lines.join('|'));
});

test('flights.js logs only fixed words, never with console.log', () => {
  const src = readFileSync(SRC, 'utf8');
  assert.ok(!/console\.log/.test(src));
  const calls = [...src.matchAll(/console\.\w+\(([^)]*)\)/g)].map(m => m[1]);
  assert.ok(calls.length >= 2);
  for (const a of calls) assert.match(a, /^'flights: [a-z ]+'$/, a);
  // The key is read in one place, and set in one header line.
  const reads = src.split('\n').filter(l => /ADB_API_KEY/.test(l) && !/^\s*(\/\/|\*|\/\*\*)/.test(l));
  assert.equal(reads.length, 1, reads.join('\n'));
  assert.match(reads[0], /env\.ADB_API_KEY/);
  assert.equal(src.split('\n').filter(l => /X-RapidAPI-Key|X-Api-Key/.test(l) && !/^\s*\/\//.test(l)).length, 1);
});

// ---- /fleet ---------------------------------------------------------------------------

test('/fleet shows the counts and the maintainer\'s own phones by name, never a phone id, a flight or a route', async () => {
  const { e, phone } = await world('adb-find-two-legs.json');
  const friend = await newKey(), loose = await newKey();
  pairPhone(e, 'radar-1', friend, 'Friend iPhone', false);
  e.DB.raw.prepare('INSERT INTO owner_phones (phone, added) VALUES (?, ?)').run(loose.id, clock);
  await ask(e, phone, findAsk());
  await ask(e, phone, { ask: 'route', from: 'QQA', to: 'RDU', part: 'rest' });

  const page = await (await fleetGet(e)).text();
  const section = page.slice(page.indexOf('<h2>Flight times (AeroDataBox)</h2>'));
  assert.match(section, /Key set: yes\. On\./);
  assert.match(section, /4 of 10000 units used/);
  assert.match(section, /Test iPhone \(yours\): gets flight times/);
  assert.match(section, /a phone \(yours\): not paired with a radar, so none/);
  assert.ok(!section.includes('Friend iPhone'), "another phone is not listed: it can't be switched on");
  assert.match(section, /Nothing AeroDataBox sends is kept here/);
  for (const word of [phone.id, friend.id, loose.id, 'radar-1', 'XX 123', 'XX123', 'QQA', 'RDU', 'Example', KEY]) {
    assert.ok(!section.includes(word), word);
  }
  // The tailnet section's own list says those phones also get flight times.
  assert.match(page, /These phones, and only these, also get flight times/);
});

test('/fleet with no key, or a way in that is not RapidAPI, says so', async () => {
  const { e } = makeEnv(undefined, { ADB_API_KEY: undefined });
  assert.match(await (await fleetGet(e)).text(), /Key set: no\. Off: no key is set/);
  for (const g of ['apimarket', 'direct']) {
    const market = makeEnv(undefined, { ADB_GATEWAY: g });
    assert.match(await (await fleetGet(market.e)).text(), /ADB_GATEWAY may only be rapidapi/);
  }
});

test('/fleet still opens when the flight tables are missing (deployed before the migration)', async () => {
  for (const vars of [{ ADB_API_KEY: undefined }, {}]) {
    const { e } = makeEnv(undefined, vars);
    for (const t of ['flight_usage', 'flight_spend']) e.DB.raw.exec(`DROP TABLE ${t}`);
    const r = await fleetGet(e);
    assert.equal(r.status, 200);
    assert.match(await r.text(), /The flight counters could not be read: run migrations\/2026-12-19-flight-lookups\.sql/);
  }
});

// ---- the schema --------------------------------------------------------------------

test('the migration and schema.sql make the same two counter tables, and nothing else for flights', () => {
  const flightTables = db => db.prepare("SELECT name FROM sqlite_master WHERE type IN ('table', 'index') AND name LIKE 'flight_%' ORDER BY name").all().map(r => r.name);
  const columns = db => Object.fromEntries(COUNTER_TABLES.map(t => [t, db.prepare(`SELECT name, type, "notnull", pk FROM pragma_table_info('${t}')`).all()]));
  const fromSchema = new DatabaseSync(':memory:');
  fromSchema.exec(readFileSync(SCHEMA, 'utf8'));
  const fromMigration = new DatabaseSync(':memory:');
  const migration = readFileSync(MIGRATION, 'utf8');
  fromMigration.exec(migration);
  fromMigration.exec(migration);     // repeatable
  assert.deepEqual(flightTables(fromSchema), ['flight_spend', 'flight_usage']);
  assert.deepEqual(flightTables(fromMigration), ['flight_spend', 'flight_usage']);
  assert.deepEqual(columns(fromMigration), columns(fromSchema));
  for (const line of migration.split('\n').filter(l => /^CREATE/.test(l))) assert.ok(line.trim().endsWith(';'), 'one statement per line');
});
