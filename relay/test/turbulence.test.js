// The turbulence forecast (#256): one answer for everyone, asked of the
// Aviation Weather Center at most every ten minutes, trimmed to what a phone
// needs, and never "nothing forecast" for a part that could not be read.
import { test, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import worker from '../src/index.js';
import { forgetTurbulence, gairmets, sigmets, oceanSigmets, reports, KEEP_S, HOLD_S, PART_MAX_S, REPORT_MAX_AGE_S, TURB_SOURCE } from '../src/turbulence.js';
import { LIMITS } from '../src/netcache.js';
import { sha256Hex, signedMessage } from '../src/auth.js';
import { makeD1 } from './d1-sqlite.js';

const SCHEMA = fileURLToPath(new URL('../schema.sql', import.meta.url));
const T0 = Date.UTC(2026, 11, 27, 12) / 1000;
let clock = T0;
Date.now = () => clock * 1000;
beforeEach(() => { forgetTurbulence(); clock += 1000; });
const b64url = b => Buffer.from(b).toString('base64url');

async function newKey() {
  const kp = await crypto.subtle.generateKey({ name: 'Ed25519' }, true, ['sign', 'verify']);
  return { id: b64url(new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey))), key: kp.privateKey };
}
async function signed(who, path = '/v1/net/turbulence', method = 'GET') {
  const msg = signedMessage(clock, method, path.split('?')[0], await sha256Hex(new Uint8Array(0)));
  const sig = new Uint8Array(await crypto.subtle.sign({ name: 'Ed25519' }, who.key, new TextEncoder().encode(msg)));
  return new Request('https://relay.example' + path, { method, headers: { 'X-FR-Phone': who.id, 'X-FR-Time': String(clock), 'X-FR-Sig': b64url(sig) } });
}
function fakeCache() {
  const store = new Map();
  return {
    async match(k) {
      const e = store.get(String(k));
      return e && Date.now() < e.until ? new Response(e.body.slice(0), { headers: e.headers }) : undefined;
    },
    async put(k, r) {
      const ttl = Number(/s-maxage=(\d+)/.exec(r.headers.get('Cache-Control'))[1]);
      store.set(String(k), { until: Date.now() + ttl * 1000, headers: new Headers(r.headers), body: await r.arrayBuffer() });
    },
    async delete(k) { return store.delete(String(k)); },
  };
}
// A square round RDU (35.8776, -78.7875).
const SQUARE = [[37, -80], [37, -77], [35, -77], [35, -80], [37, -80]].map(([lat, lon]) => ({ lat, lon }));
const iso = s => new Date(s * 1000).toISOString();
const gairmet = (over = {}) => ({ hazard: 'TURB-HI', geom: 'AREA', severity: 'MOD', base: '280', top: '420', issueTime: clock - 900, validTime: iso(clock + 3600),
  coords: SQUARE.map(c => ({ lat: String(c.lat), lon: String(c.lon) })), ...over });
const sigmet = (over = {}) => ({ airSigmetType: 'SIGMET', hazard: 'TURB', altitudeHi1: null, altitudeHi2: 27000, altitudeLow1: 20000, altitudeLow2: null,
  validTimeFrom: clock - 600, validTimeTo: clock + 7200, coords: SQUARE, rawAirSigmet: 'NOT PASSED ON', ...over });
const ocean = (over = {}) => ({ icaoId: 'KKCI', hazard: 'TS', base: null, top: 54000, geom: 'AREA', validTimeFrom: clock - 60, validTimeTo: clock + 3600, coords: SQUARE, ...over });
const pirep = (over = {}) => ({ pirepType: 'PIREP', tbInt1: 'MOD', tbInt2: '', obsTime: clock - 600, lat: 35.8776, lon: -78.7875, fltLvl: 350, acType: 'NOT PASSED ON', rawOb: 'NOT PASSED ON', ...over });

function envOf(over = {}) {
  const calls = [];
  const answers = { 'turb-hi': () => [gairmet()], 'turb-lo': () => [], airsigmet: () => [sigmet()], isigmet: () => [ocean(), ocean({ icaoId: 'EGRR' })], pirep: () => [pirep()], ...over };
  const e = { DB: makeD1(SCHEMA), NET_CACHE: fakeCache(), calls, answers };
  e.NET_FETCH = async (url, init) => {
    calls.push({ url: String(url), init });
    const m = /hazard=(turb-..)/.exec(url) || /data\/(airsigmet|isigmet|pirep)\?/.exec(url);
    const a = answers[m[1]]();
    return a instanceof Response ? a : new Response(JSON.stringify(a), { status: 200 });
  };
  return e;
}
const ask = async (e, who) => worker.fetch(await signed(who), e);

test('one answer, trimmed, with its source', async () => {
  const e = envOf(), r = await ask(e, await newKey());
  assert.equal(r.status, 200);
  const d = await r.json();
  assert.deepEqual(d.missing, []);
  assert.deepEqual(d.source, TURB_SOURCE);
  assert.deepEqual(d.areas.map(a => [a.kind, a.sev, a.base, a.top]).sort(),
    [['storms', 'severe', 0, 54000], ['turbulence', 'moderate', 28000, 42000], ['turbulence', 'severe', 20000, 27000]]);
  assert.deepEqual(d.areas[0].pts[0], [37, -80]);
  assert.deepEqual(d.reports, [{ at: clock - 600, lat: 35.88, lon: -78.79, alt: 35000, sev: 'moderate' }]);
  assert.deepEqual(d.light, []);
  assert.equal(d.until, clock - 900 + 12 * 3600 + 5400);
  assert.ok(!JSON.stringify(d).includes('NOT PASSED ON'));
  assert.equal(e.calls.length, 5);
  for (const c of e.calls) {
    assert.ok(c.url.startsWith('https://aviationweather.gov/api/data/'));
    assert.match(c.init.headers['User-Agent'], /StratoScan-relay/);
    assert.ok(c.init.signal && c.init.redirect === 'manual');
  }
});

test('nobody asks again for ten minutes, on this machine or another', async () => {
  const e = envOf(), a = await newKey(), b = await newKey();
  await Promise.all([ask(e, a), ask(e, b)]);
  assert.equal(e.calls.length, 5);
  clock += KEEP_S - 10;
  forgetTurbulence();
  assert.equal((await ask(e, b)).status, 200);
  assert.equal(e.calls.length, 5);
  clock += 20;
  await ask(e, a);
  assert.equal(e.calls.length, 10);
});

test('signed only, GET only, and held to a rate', async () => {
  const e = envOf(), who = await newKey();
  assert.equal((await worker.fetch(new Request('https://relay.example/v1/net/turbulence'), e)).status, 401);
  assert.equal(e.calls.length, 0);
  assert.equal((await worker.fetch(await signed(who, '/v1/net/turbulence', 'DELETE'), e)).status, 404);
  for (let i = 0; i < LIMITS.turbulence; i++) assert.equal((await ask(e, who)).status, 200);
  const r = await ask(e, who);
  assert.equal(r.status, 429);
  assert.equal(r.headers.get('Retry-After'), '60');
});

test('a part that fails is named, its last copy used for an hour, and tried again after a minute', async () => {
  const bad = () => new Response('no', { status: 500 });
  const e = envOf(), who = await newKey();
  await ask(e, who);
  e.answers['turb-hi'] = bad;
  clock += KEEP_S + 1;
  let d = await (await ask(e, who)).json();
  assert.deepEqual(d.missing, []);
  assert.ok(d.areas.some(a => a.base === 28000), 'the last copy');
  const n = e.calls.length;
  await ask(e, who);
  assert.equal(e.calls.length, n, 'held');
  clock += HOLD_S + 1;
  await ask(e, who);
  assert.equal(e.calls.length, n + 1, 'only what failed');
  clock += PART_MAX_S;
  d = await (await ask(e, who)).json();
  assert.deepEqual(d.missing, ['gairmetHigh']);
  assert.ok(!d.areas.some(a => a.base === 28000));
});

test('the wait after a failure holds on every machine of a data center', async () => {
  const e = envOf({ isigmet: () => new Response('no', { status: 404 }) }), who = await newKey();
  for (let i = 0; i < 4; i++) { forgetTurbulence(); assert.deepEqual((await (await ask(e, who)).json()).missing, ['oceanSigmet']); }
  assert.equal(e.calls.length, 5);
  clock += HOLD_S + 1;
  for (let i = 0; i < 4; i++) { forgetTurbulence(); await ask(e, who); }
  assert.equal(e.calls.length, 6);
});

test('an area that was there and could not be read is said', async () => {
  for (const over of [{ airsigmet: () => [sigmet(), sigmet({ coords: null })] }, { 'turb-hi': () => [gairmet(), gairmet({ top: null })] },
    { isigmet: () => [ocean({ geom: 'LINE', coords: SQUARE.slice(0, 2) })] }, { isigmet: () => [ocean({ coords: [SQUARE, []] })] }]) {
    forgetTurbulence();
    assert.deepEqual((await (await ask(envOf(over), await newKey())).json()).missing, ['some']);
  }
});

test('nothing at all: 503, never an empty forecast', async () => {
  const bad = () => new Response('<html>', { status: 200 });
  const e = envOf({ 'turb-hi': bad, 'turb-lo': bad, airsigmet: bad, isigmet: bad, pirep: () => { throw new Error('down'); } });
  const r = await ask(e, await newKey());
  assert.equal(r.status, 503);
  assert.equal(r.headers.get('Retry-After'), String(HOLD_S));
});

test('204 is "nothing just now", not a failure', async () => {
  const e = envOf({ airsigmet: () => new Response(null, { status: 204 }) });
  assert.deepEqual((await (await ask(e, await newKey())).json()).missing, []);
  forgetTurbulence();
  const none = () => new Response(null, { status: 204 });
  const d = await (await ask(envOf({ 'turb-hi': none, 'turb-lo': none }), await newKey())).json();
  assert.equal(d.until, clock + 6 * 3600, 'a calm day is covered');
});

test('what is read, and what is left out', () => {
  assert.deepEqual(gairmets([gairmet({ hazard: 'ICE' }), null], clock), { areas: [], lost: false, noneUntil: clock + 6 * 3600 });
  const late = gairmets([gairmet({ issueTime: clock - 11 * 3600 })], clock);
  assert.equal(late.until, clock + 3600 + 5400, 'a late forecast reaches no farther than it did');
  assert.equal(gairmets([gairmet({ geom: 'LINE' })], clock).lost, true);
  assert.deepEqual(gairmets([gairmet({ base: 'SFC', top: '080' })]).areas.map(a => [a.base, a.top]), [[0, 8000]]);
  assert.deepEqual(sigmets([sigmet({ hazard: 'ICE' })]), { areas: [], lost: false });
  assert.equal(sigmets([sigmet({ hazard: 'CONVECTIVE' })]).areas[0].kind, 'storms');
  assert.equal(oceanSigmets([ocean({ coords: [SQUARE, SQUARE] })]).areas.length, 2);
  assert.deepEqual(oceanSigmets([ocean({ hazard: 'VA' }), ocean({ icaoId: 'EGRR' })]).areas, []);
  const kept = p => reports([pirep(p)], clock).reports.map(r => r.sev)[0];
  assert.equal(kept({ tbInt1: 'MOD-SEV' }), 'severe');
  assert.equal(kept({ pirepType: 'Urgent PIREP', tbInt1: 'SEV' }), 'severe');
  assert.equal(kept({ tbInt1: 'LGT-MOD' }), 'moderate');
  const mild = reports([pirep({ tbInt1: 'LGT' })], clock);
  assert.deepEqual([mild.reports, mild.light.map(r => r.sev)], [[], ['light']], 'light ones apart: build 31 reads every report as moderate or worse');
  assert.equal(kept({ pirepType: 'AIREP' }), undefined);
  assert.equal(kept({ tbInt1: 'NEG' }), undefined);
  assert.equal(kept({ obsTime: clock - REPORT_MAX_AGE_S - 1 }), undefined);
  assert.equal(kept({ fltLvl: 0 }), undefined);
});
