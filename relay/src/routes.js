// Routes from VRS standing data (#118).
//
//   POST /v1/routes   {"callsigns": ["AAL0123", "DAL1488", ...]}   at most 100
//
// Where a flight is going, for the radars' screens and alerts and for the
// app. The answer comes from Virtual Radar Server's standing data
// (https://github.com/vradarserver/standing-data), which its contributors
// have put in the public domain (CC0). adsb.im, the old source, is for
// non-commercial use only and is no longer asked by anything StratoScan
// runs. VRS does not endorse StratoScan; a credit, where one is shown, reads
// "Route data: Virtual Radar Server standing data (CC0), contributed by VRS
// users".
//
// ONLY THE RELAY FETCHES THE FILES. Radars and phones never ask GitHub or
// jsDelivr themselves: GitHub's terms forbid excessive automated bulk
// activity, and one cache here means each file is fetched about once a day
// for the whole fleet rather than once per radar. They ask this endpoint
// with callsigns only. No position is sent or kept; whether a route is
// plausible for where the aircraft is (the old service's `plausible`) is
// worked out by the radar or phone, which knows the position.
//
// Who may ask: any radar or phone with a validly signed request, a radar
// from its first report on and a phone paired or not, so a new radar and the
// app without a radar get routes at once. Route data is CC0, so there is
// nothing to guard here as there is for the shared cache, whose two-day
// membership rule (isMember in netcache.js) protects the discs radars hand up.
// Each is held to LIMITS.routes asks a minute. Keys cost nothing to mint, so
// every caller is also held to the strict per-address limit in index.js
// (addressRefusal), which a new key per ask does not get round; each ask may
// fetch files from GitHub or jsDelivr. The relay keeps nothing about who
// asked for what: the cache is keyed by file, never by asker.
//
// THE ANSWER. 200 {"source": "vrs", "routes": {...}}, keyed by each callsign
// as asked (spaces trimmed, upper case):
//   {"callsign": "AAL123", "stops": [{"icao": "KJFK", "iata": "JFK",
//     "name": "John F Kennedy International Airport", "city": "New York",
//     "country": "US", "lat": 40.6398, "lon": -73.7789}, ...]}
//       a route; `callsign` is the normalized one VRS knows it by, and
//       there may be more than two stops. A stop whose airport VRS does not
//       list carries its `icao` only; the other fields are left out when
//       VRS has nothing for them.
//   null
//       known to have no route: not an airline callsign (a registration
//       such as N123AB is never looked up), an airline VRS has no file for,
//       or a flight number not in its file.
//   (left out)
//       not known this time: a file could not be fetched, or the request
//       needed more files than one request may fetch. Ask again later.
// When files were needed and every one failed, the answer is 503 with a
// Retry-After instead.
//
// VRS LAYOUT (routes/schema-01/README.md in their repository):
//   routes/schema-01/<A>/<AAL>-all.csv     Callsign,Code,Number,AirlineCode,AirportCodes
//                                          AAL1,AAL,1,AAL,KJFK-KLAX
//   routes/schema-01/<A>/<AFR>-<digit>.csv the same, for an airline with more
//                                          than 10,000 routes: a file for each
//                                          first digit, and no -all file
//   airports/schema-01/<K>/<KR>.csv        Code,Name,ICAO,IATA,Location,CountryISO2,Latitude,Longitude,AltitudeFeet
// Both UTF-8 with a byte-order mark. A route file that is not there (404)
// means VRS knows no routes for that airline, or has split it: the file for
// the number's first digit is asked for next. Either 404 is cached too.
//
// COST. A Worker on the free plan has 10 ms of CPU and 50 subrequests per
// request (cache reads and writes count as well as fetches). Each file is
// kept in Cloudflare's cache (routes ROUTE_FILE_TTL_S, airports
// AIRPORT_FILE_TTL_S) and, for as long as the isolate lives, in memory, so
// most requests make no subrequest at all. A request reads at most
// MAX_ROUTE_FILES route files and MAX_AIRPORT_FILES airport files and spends
// at most SUBREQUEST_BUDGET subrequests, of which the route files may use
// ROUTE_SUBREQUESTS so the airport files always have some left. Callsigns
// past any of these caps are left out for the asker to ask again; that is
// not a failure and never turns the answer into a 503. Rows are found with
// indexOf on the file's text; nothing is parsed into a table.
//
// TIME. Radars and phones give up after 10 s, so a request starts no new
// file after REQUEST_MS and each mirror is given at most FETCH_MS (and never
// past that deadline); what is not known by then is left out.
//
// FAILURES. A file that failed on both mirrors is not asked for again for
// FAIL_HOLD_MS (per isolate), so a GitHub outage or rate limit does not turn
// into a stream of retries from every asker. A file larger than
// FILE_MAX_CHARS is never fetched again: it is cached as "not there".
import { verifyRequest, headerError } from './auth.js';
import { allow, cacheGet, cachePut, fetchOf, LIMITS, USER_AGENT } from './netcache.js';

export const MAX_CALLSIGNS = 100;
export const MAX_CALLSIGN_LEN = 16;               // longer than any callsign; refused, not looked up
export const ROUTE_FILE_TTL_S = 86400;
export const AIRPORT_FILE_TTL_S = 7 * 86400;
export const MAX_ROUTE_FILES = 20;                // per request
export const MAX_AIRPORT_FILES = 20;              // per request
export const SUBREQUEST_BUDGET = 45;              // of the free plan's 50
export const ROUTE_SUBREQUESTS = 24;              // of SUBREQUEST_BUDGET; the rest is the airports'
export const ROUTES_DOWN_RETRY_S = 300;
export const FILE_MAX_CHARS = 2 * 1024 * 1024;    // the largest route file is ~250 KB
export const FAIL_HOLD_MS = 120_000;              // a failed file is not asked for again this long
// fetchMs: one mirror; requestMs: no new file is started after this. Both
// well inside the 10 s that radars and phones wait. Tests shorten them.
export const routesTune = { fetchMs: 3000, requestMs: 6000 };

const RAW = 'https://raw.githubusercontent.com/vradarserver/standing-data/main/';
const JSDELIVR = 'https://cdn.jsdelivr.net/gh/vradarserver/standing-data@main/';
const MEMORY_MAX_CHARS = 8 * 1024 * 1024;
const POOL = 6;                                   // files fetched at once
const FAILED_MAX = 1000;                          // remembered failures, oldest dropped
// A file this request did not start (a cap, the budget or the deadline):
// its callsigns are left out, and it is not a failure.
export const NOT_STARTED = Symbol('not started');
const TOO_LARGE = Symbol('too large');

// ---- callsigns ------------------------------------------------------------------
// VRS's normalization (routes/schema-01/README.md): a three-letter ICAO
// airline code, then a flight number that starts with a digit; leading zeros
// go (and one "0" comes back if nothing, or only letters, is left); the
// number must then be one of n, nn, nA, nnn, nnA, nAA, nnnn, nnnA, nnAA.
// VRS also turns two-character IATA codes into ICAO ones; ADS-B callsigns
// use ICAO codes, so that step is left out here and an IATA-style callsign
// is treated as not an airline's (null).
const VALID_NUMBER = /^(?:\d{1,4}|\d{1,3}[A-Z]|\d{1,2}[A-Z]{2})$/;

export function normalNumber(raw) {
  if (typeof raw !== 'string' || !/^\d[A-Z0-9]*$/.test(raw)) return null;
  let n = raw.replace(/^0+/, '');
  if (!/^\d/.test(n)) n = '0' + n;
  return VALID_NUMBER.test(n) ? n : null;
}

// { code, number } for an airline callsign, or null for anything else.
export function normalCallsign(raw) {
  if (typeof raw !== 'string') return null;
  const m = /^([A-Z]{3})(\d[A-Z0-9]*)$/.exec(raw.trim().toUpperCase());
  if (!m) return null;
  const number = normalNumber(m[2]);
  return number ? { code: m[1], number } : null;
}

const routePath = code => `routes/schema-01/${code[0]}/${code}-all.csv`;
const splitPath = n => `routes/schema-01/${n.code[0]}/${n.code}-${n.number[0]}.csv`;
const airportPath = icao => `airports/schema-01/${icao[0]}/${icao.slice(0, 2)}.csv`;
const AIRPORT_CODE = /^[A-Z0-9]{3,4}$/;

// ---- finding rows ---------------------------------------------------------------
const lineAt = (text, i) => {
  const start = text.lastIndexOf('\n', i) + 1;
  let end = text.indexOf('\n', i);
  if (end < 0) end = text.length;
  return text.slice(start, end).replace(/\r$/, '');
};

// The airports of `code`+`number` in a route file: an array of ICAO codes,
// [] when the row has none, null when there is no row. Fast path: the
// number as VRS normally writes it. A number written with leading zeros
// in the file is found by looking only at rows whose number starts with 0.
export function findRoute(text, code, number) {
  const stopsOf = line => {
    const f = line.split(',');
    if (f.length < 5 || f[1] !== code) return undefined;
    return f[4].split('-').map(s => s.trim()).filter(s => AIRPORT_CODE.test(s));
  };
  const direct = `,${code},${number},`;
  for (let i = text.indexOf(direct); i >= 0; i = text.indexOf(direct, i + 1)) {
    const s = stopsOf(lineAt(text, i + 1));
    if (s) return s;
  }
  const zero = `,${code},0`;
  for (let i = text.indexOf(zero); i >= 0; i = text.indexOf(zero, i + 1)) {
    const line = lineAt(text, i + 1);
    const f = line.split(',');
    if (f[1] === code && normalNumber(f[2]) === number) {
      const s = stopsOf(line);
      if (s) return s;
    }
  }
  return null;
}

// One CSV line's fields, quotes allowed (airport names may hold commas).
function csvFields(line) {
  const out = [];
  let cur = '', q = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i];
    if (q) {
      if (c === '"') {
        if (line[i + 1] === '"') { cur += '"'; i++; } else q = false;
      } else cur += c;
    } else if (c === '"') q = true;
    else if (c === ',') { out.push(cur); cur = ''; }
    else cur += c;
  }
  out.push(cur);
  return out;
}

const round4 = x => Math.round(x * 1e4) / 1e4;

// A stop for `icao` from an airport file: whatever VRS has for it, or the
// code alone when it has no row.
export function findAirport(text, icao) {
  const needle = `,${icao},`;
  for (let i = text.indexOf(needle); i >= 0; i = text.indexOf(needle, i + 1)) {
    const f = csvFields(lineAt(text, i + 1));
    if (f[2] !== icao) continue;
    const stop = { icao };
    const put = (k, v) => { v = (v || '').trim(); if (v) stop[k] = v.slice(0, 120); };
    put('iata', /^[A-Z0-9]{3}$/.test(f[3]) ? f[3] : '');
    put('name', f[1]);
    put('city', f[4]);
    put('country', /^[A-Z]{2}$/.test(f[5]) ? f[5] : '');
    const lat = Number(f[6]), lon = Number(f[7]);
    if (f[6] !== '' && f[7] !== '' && Number.isFinite(lat) && Number.isFinite(lon)
        && Math.abs(lat) <= 90 && Math.abs(lon) <= 180) {
      stop.lat = round4(lat);
      stop.lon = round4(lon);
    }
    return stop;
  }
  return { icao };
}

// ---- the files ------------------------------------------------------------------
// In memory: path -> { text, until (ms) }; '' is "not there" (404).
const memory = new Map();
let memoryChars = 0;
const inflight = new Map();                       // only real outcomes: text, '' or null
const failedUntil = new Map();                    // path -> ms

export function resetRoutesMemory() { memory.clear(); memoryChars = 0; inflight.clear(); failedUntil.clear(); }

function heldAsFailed(path) {
  const until = failedUntil.get(path);
  if (until === undefined) return false;
  if (until > Date.now()) return true;
  failedUntil.delete(path);
  return false;
}

function markFailed(path) {
  failedUntil.delete(path);
  while (failedUntil.size >= FAILED_MAX) failedUntil.delete(failedUntil.keys().next().value);
  failedUntil.set(path, Date.now() + FAIL_HOLD_MS);
}

function remember(path, text, ttlS) {
  const old = memory.get(path);
  if (old) { memoryChars -= old.text.length; memory.delete(path); }
  while (memoryChars + text.length > MEMORY_MAX_CHARS && memory.size) {
    const [k, v] = memory.entries().next().value;
    memory.delete(k);
    memoryChars -= v.text.length;
  }
  memory.set(path, { text, until: Date.now() + ttlS * 1000 });
  memoryChars += text.length;
}

function recalled(path) {
  const m = memory.get(path);
  if (!m) return undefined;
  if (m.until <= Date.now()) { memory.delete(path); memoryChars -= m.text.length; return undefined; }
  return m.text;
}

const dec = new TextDecoder();
const stripBom = t => (t.charCodeAt(0) === 0xfeff ? t.slice(1) : t);

// One try at one mirror: text, '' for "not there", TOO_LARGE, or null for a
// failure (including running out of time).
async function tryMirror(env, url, until) {
  const ms = Math.min(routesTune.fetchMs, until - Date.now());
  if (ms <= 0) return null;
  let res;
  try {
    res = await fetchOf(env)(url, {
      headers: { 'User-Agent': USER_AGENT, 'Accept': 'text/csv, text/plain' },
      signal: AbortSignal.timeout(ms),
    });
  } catch { return null; }
  if (res.status === 404) { try { await res.body?.cancel(); } catch { /* gone */ } return ''; }
  if (!res.ok) { try { await res.body?.cancel(); } catch { /* gone */ } return null; }
  try {
    const t = await res.text();
    return t.length > FILE_MAX_CHARS ? TOO_LARGE : stripBom(t);
  } catch { return null; }
}

// A file's text ('' when VRS has no such file), null when it could not be
// had (both mirrors failed, now or within FAIL_HOLD_MS), or NOT_STARTED when
// this request had no budget or time left to start it. `budget.left` counts
// the subrequests this request may still make; a file is only started with
// enough left for its worst case (a cache read, both mirrors and a cache
// write). `budget.until` is the time after which nothing new is started.
async function vrsFile(env, ctx, path, ttlS, budget) {
  const mem = recalled(path);
  if (mem !== undefined) return mem;
  if (heldAsFailed(path)) return null;
  if (inflight.has(path)) return inflight.get(path);
  if (budget.left < 4 || Date.now() >= budget.until) return NOT_STARTED;
  budget.left -= 4;
  const until = budget.until;
  const p = (async () => {
    let used = 1;
    const hit = await cacheGet(env, `vrs/${path}`).catch(() => null);
    if (hit) {
      const text = dec.decode(hit.body);
      remember(path, text, Math.min(ttlS, 3600));
      budget.left += 3;
      return text;
    }
    let text = await tryMirror(env, RAW + path, until);
    used++;
    if (text === null) { text = await tryMirror(env, JSDELIVR + path, until); used++; }
    if (text === null) { budget.left += 4 - used; markFailed(path); return null; }
    if (text === TOO_LARGE) {
      console.log(`routes: ${path} is larger than ${FILE_MAX_CHARS} characters; treated as not there`);
      text = '';
    }
    remember(path, text, ttlS);
    // Not awaited: cachePut hands the write to ctx.waitUntil, so the answer
    // does not wait for it.
    cachePut(env, ctx, `vrs/${path}`, text, ttlS, 'text/csv; charset=utf-8').catch(() => {});
    used++;
    budget.left += 4 - used;
    return text;
  })();
  inflight.set(path, p);
  try { return await p; } finally { inflight.delete(path); }
}

// Every path's outcome (text, '', null or NOT_STARTED) through a small
// pool, in the order given.
async function vrsFiles(env, ctx, paths, ttlS, budget) {
  const out = new Map();
  let next = 0;
  const worker = async () => {
    while (next < paths.length) {
      const path = paths[next++];
      out.set(path, await vrsFile(env, ctx, path, ttlS, budget));
    }
  };
  await Promise.all(Array.from({ length: Math.min(POOL, paths.length) }, worker));
  return out;
}

// ---- the lookup -----------------------------------------------------------------
// The paths to read this time: every one already in memory (free), and of
// the rest the first `max`. A callsign whose file is left out is asked
// again by its radar or phone, and by then the files read this time are
// in memory, so a long list is worked through over a few asks.
function capped(paths, max) {
  const out = [];
  let costly = 0;
  for (const p of paths) {
    if (recalled(p) !== undefined) out.push(p);
    else if (costly < max) { out.push(p); costly++; }
  }
  return out;
}

// The answer for a list of cleaned callsigns: { routes, failed, answered }
// where `failed` counts callsigns left out because a fetch failed (not
// because of the per-request caps, budget or deadline).
export async function lookupRoutes(env, ctx, callsigns) {
  const routes = {};
  const until = Date.now() + routesTune.requestMs;
  const budget = { left: ROUTE_SUBREQUESTS, until };
  const wanted = [];                              // [asked, {code, number}]
  for (const asked of callsigns) {
    const n = normalCallsign(asked);
    if (!n) routes[asked] = null;
    else wanted.push([asked, n]);
  }
  const routePaths = capped([...new Set(wanted.map(([, n]) => routePath(n.code)))], MAX_ROUTE_FILES);
  const routeTexts = await vrsFiles(env, ctx, routePaths, ROUTE_FILE_TTL_S, budget);
  // No file for the whole airline: the one for the number's first digit.
  const pathOf = n => (routeTexts.get(routePath(n.code)) === '' ? splitPath(n) : routePath(n.code));
  const splitPaths = capped([...new Set(wanted.map(([, n]) => pathOf(n)))].filter(p => !routeTexts.has(p)), MAX_ROUTE_FILES);
  const splitTexts = await vrsFiles(env, ctx, splitPaths, ROUTE_FILE_TTL_S, budget);

  let failed = 0, answered = 0;
  const found = [];                               // [asked, normalized, icaos]
  for (const [asked, n] of wanted) {
    const path = pathOf(n);
    const text = routeTexts.has(path) ? routeTexts.get(path) : splitTexts.get(path);
    if (text === undefined || text === NOT_STARTED) continue;   // past a cap: ask again
    if (text === null) { failed++; continue; }
    const icaos = text ? findRoute(text, n.code, n.number) : null;
    if (!icaos || !icaos.length) { routes[asked] = null; answered++; continue; }
    found.push([asked, n.code + n.number, icaos]);
  }

  const shards = capped([...new Set(found.flatMap(([, , icaos]) => icaos.map(airportPath)))], MAX_AIRPORT_FILES);
  // The airports get whatever the route files left of the whole budget.
  const airportBudget = { left: SUBREQUEST_BUDGET - (ROUTE_SUBREQUESTS - budget.left), until };
  const airportTexts = await vrsFiles(env, ctx, shards, AIRPORT_FILE_TTL_S, airportBudget);
  for (const [asked, callsign, icaos] of found) {
    const paths = icaos.map(airportPath);
    if (paths.some(p => !airportTexts.has(p) || airportTexts.get(p) === NOT_STARTED)) continue;   // past a cap
    if (paths.some(p => airportTexts.get(p) === null)) { failed++; continue; }
    const stops = icaos.map((icao, i) => {
      const text = airportTexts.get(paths[i]);
      return text ? findAirport(text, icao) : { icao };
    });
    routes[asked] = { callsign, stops };
    answered++;
  }
  return { routes, failed, answered };
}

// ---- the endpoint ---------------------------------------------------------------
export function vrsRoutes({ json, readBody, nowS }) {
  async function routes(request, env, ctx) {
    const asPhone = request.headers.has('X-FR-Phone');
    const idHeader = asPhone ? 'X-FR-Phone' : 'X-FR-Unit';
    const early = headerError(request, nowS(), idHeader);
    if (early) return json(401, { error: early });
    const body = await readBody(request);
    if (!body) return json(413, { error: 'too large' });
    const auth = await verifyRequest(request, body, nowS(), idHeader);
    if (auth.error) return json(401, { error: auth.error });
    // Any signed radar or phone: no membership needed (the data is CC0).
    if (!allow(auth.unit, 'routes')) {
      return new Response(JSON.stringify({ error: `too many route lookups; at most ${LIMITS.routes} a minute` }),
        { status: 429, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': '60' } });
    }
    let payload;
    try { payload = JSON.parse(new TextDecoder().decode(body)); } catch { return json(400, { error: 'not JSON' }); }
    const list = payload && payload.callsigns;
    if (!Array.isArray(list)) return json(400, { error: 'callsigns is a list' });
    if (list.length > MAX_CALLSIGNS) return json(400, { error: `at most ${MAX_CALLSIGNS} callsigns` });
    const asked = [];
    for (const c of list) {
      if (typeof c !== 'string' || c.length > MAX_CALLSIGN_LEN) return json(400, { error: 'a callsign is a short string' });
      const clean = c.trim().toUpperCase();
      if (clean && !asked.includes(clean)) asked.push(clean);
    }
    const { routes: found, failed, answered } = await lookupRoutes(env, ctx, asked);
    if (failed > 0 && answered === 0) {
      return new Response(JSON.stringify({ error: 'route data could not be fetched; try again later' }), {
        status: 503,
        headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': String(ROUTES_DOWN_RETRY_S) },
      });
    }
    return json(200, { source: 'vrs', routes: found });
  }

  async function route(request, env, ctx, pathname, m) {
    if (pathname === '/v1/routes' && m === 'POST') return routes(request, env, ctx);
    return null;
  }

  return { route };
}
