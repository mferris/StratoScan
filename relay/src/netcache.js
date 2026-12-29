// One cache for every radar (performance audit 2026-10-09, §3 and §7.4).
//
// Each radar used to ask the public services itself -- adsb.lol for the
// network's aircraft round its view, adsbdb for the registered owner of a
// private aircraft -- so their load was the fleet's size times a radar's
// questions, and the fleet's growth was their problem. Here the relay asks
// once and serves every unit and phone that wants the same thing:
//
//   GET  /v1/net/disc/<lat>/<lon>   the aircraft in a 250 nm disc on a FIXED
//                                   world lattice (below), kept DISC_TTL_S;
//                                   ?near=<lat>,<lon>,<nm> only those within
//                                   nm of a place (a phone's view, #68)
//   GET  /v1/net/owner/<hex>        adsbdb's registered owner, kept OWNER_TTL_S
//   POST /v1/net/routes             retired: always 503 (below, #118)
//
// ROUTES moved to POST /v1/routes (routes.js, #118), answered from Virtual
// Radar Server's standing data, which only the relay fetches. adsb.im, the
// old source, is for non-commercial use only and is no longer asked by
// anything StratoScan runs. The old path stays, answering 503, for radars
// and apps from before the move.
//
// THE NETWORK'S AIRCRAFT MOVED TOO, to GET /v1/net/aircraft (aircraft.js,
// 2026-12-11): the relay now fetches them itself, from FlyItalyADSB.
// /v1/net/disc below stays exactly as it was, for radars and apps from
// before that; current ones no longer ask adsb.lol or hand discs up.
//
// The discs are on a lattice rather than round each radar on purpose: two
// radars looking at the same part of the sky then ask for the same disc,
// and it is fetched once. A radar asks for the discs that cover its view
// and filters them itself; the relay passes adsb.lol's answer through
// untouched (no parsing of megabytes on every request).
//
// WHO FETCHES A DISC. Not the relay: adsb.lol rate-limits by address, and a
// Worker's address is Cloudflare's, shared with everyone else's Workers --
// the first disc asked for from here came back "429 Too Many Requests"
// (2026-10-09) while the same request from a home connection was fine. So
// the unit that finds a disc missing fetches it from adsb.lol with its own
// address, exactly as it always did, and hands it up (PUT) for the others;
// a short lease tells the next radar to wait a moment rather than fetch
// too. adsb.lol sees one fetch per disc per DISC_TTL_S whoever is looking,
// and never a burst from one address. Owners the relay does fetch itself;
// adsbdb answers it.
//
// PHONES (#68) ask too, for the view on their screen, but only take what
// a radar has already fetched: a phone may not hand a disc up (anyone with
// a pairing could then draw aircraft on every radar's screen), so it is
// never asked to fetch one, takes no lease from the radars, and on a miss
// asks adsb.lol itself, round its own view, as it always did. A disc is
// about 400 KB and a phone's view a few dozen aircraft, so a phone names
// its view (`near`, the middle rounded to 0.05 degrees, as adsb.lol gets
// it; anything finer is refused) and gets only the aircraft in it.
//
// Who may ask: a unit that has reported to the relay for two days (it is in
// `units`, which only a signed health report puts it in; see isMember) or a
// phone paired with one. The
// signature is the same as every other request's; membership keeps this
// from being an open proxy to two volunteer-run services. The relay
// keeps nothing about who asked for what: the cache is keyed by the thing
// asked for, never by the asker.
//
// Toward the upstream services the relay behaves as one well-mannered
// client: one fetch at a time per key (single-flight), a short gap between
// fetches (adsb.lol refuses bursts, 420/429 measured on a radar), and a
// refusal passed on as 503 with a Retry-After rather than retried.
//
// Both the cache (Cloudflare's, per data center) and the upstream fetch can
// be handed in through env (NET_CACHE, NET_FETCH) so the tests run the
// real code against a fake of each.
import { verifyRequest, headerError, readCapped } from './auth.js';
import { MEMBER_MIN_AGE_S, MEMBER_MIN_REPORTS, MEMBER_RECENT_S } from './limits.js';

export const DISC_R_NM = 250;                      // what adsb.lol serves at most
export const DISC_SPACING_NM = DISC_R_NM * Math.SQRT2;   // discs this far apart leave no gap
export const LATTICE_ROWS = Math.ceil(10800 / DISC_SPACING_NM);   // 31 rows of discs pole to pole
export const DISC_TTL_S = 10;
// A real disc is about 400 KB (791 aircraft, 2026-10-13); the
// busiest is a few times that. Checked in full before it is shared, so the
// cap also bounds that check's CPU (1.2 ms for 400 KB, 4.8 ms for 2 MB).
export const DISC_MAX_BYTES = 3 * 1024 * 1024;
export const DISC_MAX_AIRCRAFT = 10000;
export const DISC_SLACK_NM = 50;                   // positions may sit a little outside the disc
export const GRANT_TTL_S = 60;                     // how long a radar asked to fetch may hand it up
export const LEASE_TTL_S = 6;                      // how long "a radar is fetching it" holds
export const LEASE_RETRY_S = 2;                    // what a waiting radar is told
// What an old radar or app asking the retired /v1/net/routes is told to
// wait (#118); current ones ask POST /v1/routes (routes.js).
export const ROUTES_RETRY_S = 3600;
export const OWNER_TTL_S = 7 * 86400;
// routes: POST /v1/routes (routes.js, #118); a radar or phone asks at most
// once every 5 s, so 30 leaves room for a retry or two.
// aircraft: GET /v1/net/aircraft (aircraft.js); a wide view is at most 9 discs.
// find: GET /v1/net/find (aircraft.js, #219); one search is one ask.
// turbulence: GET /v1/net/turbulence (turbulence.js, #256); a phone asks every ten minutes.
export const LIMITS = { disc: 120, owner: 90, routes: 30, aircraft: 60, find: 30, turbulence: 10 };   // per asker, per minute
export const MEMBER_TTL_MS = 60_000;               // how long "is a member" is remembered
// How long adsbdb is waited on (#86, 2026-10-26): less than a radar waits
// for the relay (8 s for owners), so a slow answer still reaches the asker
// and the cache. At 9 s it could arrive after the asker had hung up, which
// also stops the Worker before it is cached, and the asker then went to the
// service itself anyway.
export const tune = { upstreamGapMs: 250, ownerMs: 6000 };   // tests shorten them

const ADSBDB = 'https://api.adsbdb.com/v0/aircraft/';
export const USER_AGENT = 'StratoScan-relay/1 (+https://github.com/mferris/StratoScan; one cache for every StratoScan radar)';
// Cache keys are URLs that nothing serves; they only name entries in the data
// center's cache. They sit on the origin the request came to, so each relay
// uses its own (index.js puts it in env for every request): the name of a site
// that isn't the Worker's own is not one to give Cloudflare's cache.
export const withCacheBase = (env, request) => ({ ...env, CACHE_BASE: `https://${new URL(request.url).host}/_cache/` });
const keyOf = (env, name) => env.CACHE_BASE + name;

// ---- the lattice ------------------------------------------------------------
// Rows of disc centers every 180/LATTICE_ROWS degrees of latitude (about
// 348 nm), and in each row as many columns as fit DISC_SPACING_NM apart at
// that latitude, so a disc's nearest neighbor is at most ~354 nm away and
// every point on Earth is inside at least one 250 nm disc. The unit computes
// the same lattice (deploy/network-compare.py) and must land on the same
// centers to four decimals, so the two formulas are kept identical.
const ROW_STEP = 180 / LATTICE_ROWS;

export function latticeCols(lat) {
  return Math.max(1, Math.ceil(21600 * Math.cos(lat * Math.PI / 180) / DISC_SPACING_NM));
}

// The lattice center whose cell holds (lat, lon): the nearest one.
export function latticeCentre(lat, lon) {
  const k = Math.min(LATTICE_ROWS - 1, Math.max(0, Math.floor((lat + 90) / ROW_STEP)));
  const clat = -90 + (k + 0.5) * ROW_STEP;
  const n = latticeCols(clat), dlon = 360 / n;
  const j = ((Math.floor((lon + 180) / dlon) % n) + n) % n;
  return { lat: Number(clat.toFixed(4)), lon: Number((-180 + (j + 0.5) * dlon).toFixed(4)) };
}

export function isLatticeCentre(lat, lon) {
  const c = latticeCentre(lat, lon);
  return Math.abs(c.lat - lat) < 1e-3 && Math.abs(c.lon - lon) < 1e-3;
}

// ---- small in-isolate state ---------------------------------------------------
// Workers keep a module's state between requests on the same machine, not
// across machines, so these are best-effort: enough to stop one busy radar
// from turning into a burst upstream.
const members = new Map();      // "unit:<id>" / "phone:<id>" -> { until (ms), unit }
const buckets = new Map();      // "<id>|<kind>" -> {n, start}
let lastUpstream = 0;

const sleep = ms => new Promise(r => setTimeout(r, ms));

async function paced(fn) {
  const wait = lastUpstream + tune.upstreamGapMs - Date.now();
  if (wait > 0) await sleep(wait);
  lastUpstream = Date.now();
  return fn();
}

export function allow(id, kind) {
  const key = `${id}|${kind}`, now = Date.now();
  let b = buckets.get(key);
  if (!b || now - b.start >= 60_000) {
    if (buckets.size > 10_000) buckets.clear();
    b = { n: 0, start: now };
    buckets.set(key, b);
  }
  b.n += 1;
  return b.n <= LIMITS[kind];
}

// A member is a unit that has reported for MEMBER_MIN_AGE_S, at least
// MEMBER_MIN_REPORTS times, and still does; or a phone paired with one
// (security review 2026-11-03, SR-03, SR-14, SR-15: one heartbeat from a
// freshly minted key used to be enough to hand discs up and to ask routes
// for everyone). A unit not yet a member is told 403 and asks the services
// itself, as it always did.
export const isMember = async (env, kind, id) => !!(await memberUnit(env, kind, id));

// The same question, answered with the member's radar: itself, or the one a
// phone has been paired with longest (aircraft.js counts by it). null when
// not a member.
export async function memberUnit(env, kind, id) {
  const key = `${kind}:${id}`, now = Date.now();
  const known = members.get(key);
  if (known && known.until > now) return known.unit;
  const s = Math.floor(now / 1000);
  const row = kind === 'phone'
    ? await env.DB.prepare(
      `SELECT p.unit AS unit FROM pairings p JOIN units u ON u.id = p.unit
        WHERE p.phone = ? AND u.first_seen <= ? AND u.last_seen >= ? AND u.reports >= ? ORDER BY p.created, p.unit LIMIT 1`
    ).bind(id, s - MEMBER_MIN_AGE_S, s - MEMBER_RECENT_S, MEMBER_MIN_REPORTS).first()
    : await env.DB.prepare(
      'SELECT id AS unit FROM units WHERE id = ? AND first_seen <= ? AND last_seen >= ? AND reports >= ? LIMIT 1'
    ).bind(id, s - MEMBER_MIN_AGE_S, s - MEMBER_RECENT_S, MEMBER_MIN_REPORTS).first();
  if (!row) return null;
  if (members.size > 10_000) members.clear();
  members.set(key, { until: now + MEMBER_TTL_MS, unit: row.unit });
  return row.unit;
}

// ---- the cache ----------------------------------------------------------------
export const cacheOf = env => env.NET_CACHE || caches.default;
export const fetchOf = env => env.NET_FETCH || ((...a) => fetch(...a));

export async function cacheGet(env, name) {
  const hit = await cacheOf(env).match(keyOf(env, name));
  if (!hit) return null;
  const at = Number(hit.headers.get('X-Fetched-At') || 0);
  return { body: await hit.arrayBuffer(), ageS: at ? Math.max(0, Math.round((Date.now() - at) / 1000)) : 0 };
}

export function cachePut(env, ctx, name, body, ttlS, contentType = 'application/json') {
  const res = new Response(body, {
    headers: {
      'Content-Type': contentType,
      'Cache-Control': `public, s-maxage=${ttlS}, max-age=${ttlS}`,
      'X-Fetched-At': String(Date.now()),
    },
  });
  const p = cacheOf(env).put(keyOf(env, name), res);
  if (ctx && ctx.waitUntil) ctx.waitUntil(p);
  return p;
}

const cacheDrop = (env, name) => cacheOf(env).delete(keyOf(env, name));

export function nmBetween(lat1, lon1, lat2, lon2) {
  const r = Math.PI / 180, p1 = lat1 * r, p2 = lat2 * r;
  const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((lon2 - lon1) * r / 2) ** 2;
  return 3440.065 * 2 * Math.asin(Math.min(1, Math.sqrt(a)));
}

// A phone's view (#68): "lat,lon,nm", the middle a multiple of 0.05 degrees
// as privacy.md says (SR-52: two decimals of any kind were taken) and a
// radius no wider than a disc. null when not asked for, false when wrong.
const NEAR = /^(-?\d{1,2}(?:\.\d{1,2})?),(-?\d{1,3}(?:\.\d{1,2})?),(\d{1,3})$/;
const twentieths = x => Math.abs(Math.round(x * 100)) % 5 === 0;
export function nearOf(raw) {
  if (raw === null || raw === undefined) return null;
  const m = NEAR.exec(raw);
  if (!m) return false;
  const lat = Number(m[1]), lon = Number(m[2]), nm = Number(m[3]);
  if (Math.abs(lat) > 90 || Math.abs(lon) > 180 || nm < 1 || nm > DISC_R_NM) return false;
  if (!twentieths(lat) || !twentieths(lon)) return false;
  return { lat, lon, nm };
}

// The aircraft of a cached disc within `near` of a place; everything else in
// adsb.lol's answer is kept as it was. The disc was checked when it was
// handed up, so it parses; if it somehow doesn't, the whole disc goes out.
export function nearOnly(buf, near) {
  let d;
  try { d = parse(buf); } catch { return buf; }
  if (!d || !Array.isArray(d.ac)) return buf;
  d.ac = d.ac.filter(a => a && Number.isFinite(a.lat) && Number.isFinite(a.lon)
    && nmBetween(near.lat, near.lon, a.lat, a.lon) <= near.nm);
  if ('total' in d) d.total = d.ac.length;
  return JSON.stringify(d);
}

// Whether what a radar hands up is adsb.lol's answer for this disc, as far as
// the relay can tell without asking adsb.lol: an object with an aircraft
// list, every aircraft an object, and every position inside the disc (audit
// 2026-10-12: anything starting with "{" was shared before, so a radar could
// draw fake aircraft, or none, on every other radar for that cell).
export function discLooksRight(buf, centre) {
  let d;
  try { d = JSON.parse(dec.decode(buf)); } catch { return false; }
  return looksRight(d, centre);
}

function looksRight(d, centre) {
  if (!d || typeof d !== 'object' || Array.isArray(d) || !Array.isArray(d.ac)) return false;
  if (d.ac.length > DISC_MAX_AIRCRAFT) return false;
  for (const a of d.ac) {
    if (!a || typeof a !== 'object' || Array.isArray(a)) return false;
    const has = typeof a.lat === 'number' || typeof a.lon === 'number';
    if (!has) continue;
    if (!Number.isFinite(a.lat) || !Number.isFinite(a.lon) || Math.abs(a.lat) > 90 || Math.abs(a.lon) > 180) return false;
    if (nmBetween(centre.lat, centre.lon, a.lat, a.lon) > DISC_R_NM + DISC_SLACK_NM) return false;
  }
  return true;
}

// The aircraft's fields in their real form only (SR-14): a disc handed up
// could carry any text as a callsign, registration, type or squawk, and
// numbers such as an altitude of 1e300 that crash the iOS app. A field not
// in its real form is dropped (the aircraft stays); an aircraft without a
// real address is dropped. Other fields keep finite, bounded numbers and
// short strings only. The disc is rewritten only when something changed,
// which for adsb.lol's own answer is never, so the usual case costs one
// walk and no re-serializing.
export const AC_FORMS = {
  flight: /^[A-Z0-9 ]{1,8}$/,
  r: /^[A-Z0-9-]{1,10}$/,
  t: /^[A-Z0-9]{2,4}$/,
  squawk: /^[0-7]{4}$/,
};
export const AC_HEX = /^~?[0-9a-f]{6}$/;
const AC_NUM_MAX = 1e9;            // message counters run to millions; 1e300 is what crashed the app
const AC_STR_MAX = 100;

function cleanValue(v, depth) {
  if (typeof v === 'number') return Number.isFinite(v) && Math.abs(v) <= AC_NUM_MAX ? v : undefined;
  if (typeof v === 'string') return v.length <= AC_STR_MAX && !/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/.test(v) ? v : undefined;
  if (v === null || typeof v === 'boolean') return v;
  if (depth >= 2) return undefined;
  if (Array.isArray(v)) {
    if (v.length > 32) return undefined;
    const out = v.map(x => cleanValue(x, depth + 1));
    return out.includes(undefined) ? undefined : out;
  }
  if (typeof v === 'object') {
    const out = {};
    for (const [k, x] of Object.entries(v)) {
      const c = cleanValue(x, depth + 1);
      if (c === undefined) return undefined;
      out[k] = c;
    }
    return out;
  }
  return undefined;
}

// Returns { ac, changed } for one aircraft, or null to drop it.
function cleanAircraft(a) {
  if (typeof a.hex !== 'string' || !AC_HEX.test(a.hex)) return null;
  let changed = false;
  const out = {};
  for (const [k, v] of Object.entries(a)) {
    const form = AC_FORMS[k];
    const ok = form ? (typeof v === 'string' && form.test(v) ? v : undefined) : cleanValue(v, 0);
    if (ok === undefined) { changed = true; continue; }
    out[k] = ok;
  }
  return { ac: out, changed };
}

// The disc a radar handed up, checked (discLooksRight) and cleaned, parsed
// once: what to cache, or null when it is not a disc.
export function checkedDisc(buf, centre) {
  let d;
  try { d = parse(buf); } catch { return null; }
  if (!looksRight(d, centre)) return null;
  return cleanDisc(d, buf);
}

function cleanDisc(d, buf) {
  let changed = false;
  const ac = [];
  for (const a of d.ac) {
    const c = cleanAircraft(a);
    if (!c) { changed = true; continue; }
    if (c.changed) changed = true;
    ac.push(c.ac);
  }
  if (!changed) return buf;
  d.ac = ac;
  if ('total' in d) d.total = ac.length;
  return JSON.stringify(d);
}

// A disc handed up by a unit: bigger than any other body the relay takes.
// Read only up to the cap, however it is sent (SR-19).
const readDisc = request => readCapped(request, DISC_MAX_BYTES);

const dec = new TextDecoder();
const parse = buf => JSON.parse(dec.decode(buf));

// ---- the routes ---------------------------------------------------------------
export function netRoutes({ json, readBody, nowS }) {
  // `detail` is the first line of what the service said (its status page,
  // never a secret): the one clue when a volunteer-run service changes its
  // mind about serving a cache.
  const upstreamDown = (status, detail = '') =>
    [420, 429, 503].includes(status)
      ? new Response(JSON.stringify({ error: 'the service asked us to slow down', status, detail }),
          { status: 503, headers: { 'Content-Type': 'application/json', 'Retry-After': '3', 'Cache-Control': 'no-store' } })
      : json(502, { error: 'the service did not answer', status, detail });
  const snippet = async r => { try { return (await r.text()).replace(/\s+/g, ' ').slice(0, 160); } catch { return ''; } };

  // The signing headers, checked before any body is read (SR-19).
  const early = request => {
    const e = headerError(request, nowS(), request.headers.has('X-FR-Phone') ? 'X-FR-Phone' : 'X-FR-Unit');
    return e ? json(401, { error: e }) : null;
  };

  // The asker: a unit that reports, or a phone that is paired. Both sign.
  async function who(request, body, env) {
    const asPhone = request.headers.has('X-FR-Phone');
    const auth = await verifyRequest(request, body, nowS(), asPhone ? 'X-FR-Phone' : 'X-FR-Unit');
    if (auth.error) return { error: json(401, { error: auth.error }) };
    const kind = asPhone ? 'phone' : 'unit';
    if (!(await isMember(env, kind, auth.unit))) {
      return { error: json(403, { error: asPhone ? 'pair with a radar that has reported for two days first'
                                                  : 'the shared cache serves radars that have reported for two days' }) };
    }
    return { id: auth.unit, kind };
  }

  async function disc(request, env, ctx, latRaw, lonRaw) {
    const lat = Number(latRaw), lon = Number(lonRaw);
    if (!/^-?\d{1,2}(\.\d{1,4})?$/.test(latRaw) || !/^-?\d{1,3}(\.\d{1,4})?$/.test(lonRaw)
        || !Number.isFinite(lat) || !Number.isFinite(lon) || !isLatticeCentre(lat, lon)) {
      return json(400, { error: 'not a disc on the lattice', nearest: Number.isFinite(lat) && Number.isFinite(lon) ? latticeCentre(lat, lon) : null });
    }
    const putting = request.method === 'PUT';
    const near = putting ? null : nearOf(new URL(request.url).searchParams.get('near'));
    if (near === false) return json(400, { error: 'near is lat,lon,nm: multiples of 0.05 degrees, 1 to 250 nm' });
    const refused = early(request);
    if (refused) return refused;
    const body = putting ? await readDisc(request) : await readBody(request);
    if (!body) return json(413, { error: 'too large' });
    const w = await who(request, body, env);
    if (w.error) return w.error;
    if (!allow(w.id, 'disc')) return json(429, { error: 'too many discs; a view is a few a minute' });
    const c = latticeCentre(lat, lon);
    const name = `disc/${c.lat}/${c.lon}`, lease = `lease/${c.lat}/${c.lon}`;
    const grant = `grant/${c.lat}/${c.lon}/${w.id}`;
    if (putting) {
      // Only a radar, only one the relay asked to fetch this disc, and only
      // once per ask (audit 2026-10-12, from Codex's scan: any reporting
      // radar, or any paired phone, could hand up any cell, and the same
      // signed upload could be sent again). Phones never fetch discs.
      if (w.kind !== 'unit') return json(403, { error: 'only a radar hands up a disc' });
      if (!(await cacheOf(env).match(keyOf(env, grant)))) {
        return json(409, { error: 'this radar was not asked to fetch that disc' });
      }
      const clean = checkedDisc(body, c);
      if (!clean) return json(400, { error: 'not a disc' });
      await cachePut(env, ctx, name, clean, DISC_TTL_S);
      await cacheDrop(env, lease);
      await cacheDrop(env, grant);
      return new Response(null, { status: 204 });
    }
    const hit = await cacheGet(env, name);
    if (hit) return discResponse(near ? nearOnly(hit.body, near) : hit.body, 'hit', hit.ageS);
    // A phone never fetches for the others (it may not hand up), so it is
    // not asked to and takes no lease that would keep a radar waiting.
    if (w.kind === 'phone') return json(404, { error: 'not cached' });
    if (await cacheOf(env).match(keyOf(env, lease))) {
      return new Response(JSON.stringify({ error: 'not cached', fetching: true, retry_after: LEASE_RETRY_S }),
        { status: 404, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': String(LEASE_RETRY_S) } });
    }
    await cachePut(env, ctx, lease, '1', LEASE_TTL_S, 'text/plain');
    await cachePut(env, ctx, grant, '1', GRANT_TTL_S, 'text/plain');
    return json(404, { error: 'not cached', fetch: true });
  }

  function discResponse(body, how, ageS) {
    return new Response(body, {
      status: 200,
      headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'X-Net-Cache': how, 'Age': String(ageS) },
    });
  }

  // Routes (#118): retired, see the top of this file. Every request is
  // answered 503 at once, before any body is read or signature checked:
  // there is nothing left to guard. Routes are now at POST /v1/routes.
  function routes() {
    return new Response(JSON.stringify({
      error: 'routes moved to POST /v1/routes; update to the latest release',
    }), { status: 503, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': String(ROUTES_RETRY_S) } });
  }

  async function owner(request, env, ctx, hex) {
    if (!/^[0-9a-f]{6}$/.test(hex)) return json(400, { error: 'a hex address is six hex digits, lower case' });
    const refused = early(request);
    if (refused) return refused;
    const body = await readBody(request);
    if (!body) return json(413, { error: 'too large' });
    const w = await who(request, body, env);
    if (w.error) return w.error;
    if (!allow(w.id, 'owner')) return json(429, { error: 'too many owner lookups' });
    const name = `owner/${hex}`;
    const hit = await cacheGet(env, name);
    const answer = v => (v === null ? json(404, { response: 'unknown aircraft' }) : json(200, v));
    if (hit) return answer(parse(hit.body));
    const got = await paced(() => fetchOf(env)(ADSBDB + hex, {
      headers: { 'User-Agent': USER_AGENT, 'Accept': 'application/json' }, signal: AbortSignal.timeout(tune.ownerMs),
    })).catch(() => null);
    if (!got) return upstreamDown(0);
    let value;
    if (got.status === 404) {
      value = null;
    } else if (got.ok) {
      let d;
      try { d = await got.json(); } catch { return json(502, { error: 'the service did not answer' }); }
      const a = (d && d.response && d.response.aircraft) || {};
      value = { response: { aircraft: {
        registered_owner: typeof a.registered_owner === 'string' ? a.registered_owner.slice(0, 120) : null,
        registered_owner_country_name: typeof a.registered_owner_country_name === 'string' ? a.registered_owner_country_name.slice(0, 60) : null,
      } } };
    } else {
      return upstreamDown(got.status, await snippet(got));
    }
    await cachePut(env, ctx, name, JSON.stringify(value), OWNER_TTL_S);
    return answer(value);
  }

  async function route(request, env, ctx, pathname, m) {
    let mm;
    if ((mm = pathname.match(/^\/v1\/net\/disc\/([^/]+)\/([^/]+)$/)) && (m === 'GET' || m === 'PUT')) return disc(request, env, ctx, mm[1], mm[2]);
    if (pathname === '/v1/net/routes' && m === 'POST') return routes();
    if ((mm = pathname.match(/^\/v1\/net\/owner\/([^/]+)$/)) && m === 'GET') return owner(request, env, ctx, mm[1]);
    return null;
  }

  return { route };
}
