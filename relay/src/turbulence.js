// Turbulence forecast for the flights a phone follows (#256, 2026-12-27).
//
//   GET /v1/net/turbulence      signed by any unit or phone
//
// One answer for everyone: every turbulence area and rough-ride report the
// US publishes just now. It takes no place and no flight, so asking says
// nothing about which flight it is for; the phone does the matching itself.
//
// SOURCE. The Aviation Weather Center (US National Weather Service, public
// domain; https://www.weather.gov/disclaimer), which needs no key:
//   gairmet    G-AIRMET turbulence, moderate, the 48 states: a picture every
//              3 hours up to 12 hours after its issue
//   airsigmet  US SIGMETs: severe turbulence, and thunderstorms (convective)
//   isigmet    the same for the oceans the US looks after. Other countries'
//              are left out: their terms have not been checked
//   pirep      what pilots reported, moderate or worse
// They ask for a User-Agent and restraint: these requests go out at most
// once every KEEP_S for each data center, whoever is asking.
//
// WHEN PART OF IT IS MISSING the last copy of that part is used for up to
// PART_MAX_S; after that it is named in `missing`, so that a phone never
// takes "could not be read" for "nothing is forecast".
import { verifyRequest, headerError } from './auth.js';
import { allow, cacheGet, cachePut, fetchOf, LIMITS, USER_AGENT } from './netcache.js';

const AWC = 'https://aviationweather.gov/api/data/';
export const TURB_SOURCE = {
  name: 'NOAA Aviation Weather Center', url: 'https://aviationweather.gov/', license: 'Public domain',
};
export const KEEP_S = 600;               // a copy this new is not asked for again
export const PART_MAX_S = 3600;          // the oldest part ever served
export const HOLD_S = 60;                // after a failure
export const GAIRMET_HALF_S = 5400;      // each 3-hour picture stands for 1.5 h either side
export const GAIRMET_AHEAD_S = 6 * 3600; // every issue reaches at least this far past its replacement
export const REPORT_MAX_AGE_S = 5400;
const PART_MAX_BYTES = 512 * 1024;
const MAX_AREAS = 150, MAX_POINTS = 400, MAX_REPORTS = 150;
const NAME = 'turbulence-v1';
export const turbulenceTune = { fetchMs: 6000 };   // tests shorten it

let memory = null;            // { at, parts: { name: { at, ... } } }
let flight = null;
let hold = 0;
export function forgetTurbulence() { memory = null; flight = null; hold = 0; }

const num = v => {
  if (v === null || v === undefined || v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : null;
};
const seconds = v => {
  const n = typeof v === 'string' ? Math.floor(Date.parse(v) / 1000) : num(v);
  return Number.isFinite(n) && n > 0 ? n : null;
};
const round2 = x => Math.round(x * 100) / 100;

// [[lat, lon], ...], or null when it is not an area.
function ring(coords) {
  if (!Array.isArray(coords) || coords.length < 3 || coords.length > MAX_POINTS) return null;
  const out = [];
  for (const c of coords) {
    const lat = num(c && c.lat), lon = num(c && c.lon);
    if (lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180) return null;
    out.push([round2(lat), round2(lon)]);
  }
  return out;
}
const rings = coords => (Array.isArray(coords) && Array.isArray(coords[0]) ? coords : [coords]).map(ring).filter(Boolean);

function area(kind, sev, base, top, from, to, coords) {
  if (from === null || to === null || to <= from || top === null || top <= 0) return [];
  return rings(coords).map(pts => ({ kind, sev, base: Math.max(0, base || 0), top: Math.min(60000, top), from, to, pts }));
}

// Hundreds of feet as text, "SFC" for the ground.
const level = v => (v === 'SFC' ? 0 : num(v) === null ? null : num(v) * 100);

export function gairmets(rows, now = Math.floor(Date.now() / 1000)) {
  const out = [];
  let until = now + GAIRMET_AHEAD_S, seen = 0;      // no areas is a forecast too
  for (const g of rows) {
    if (!g || !/^TURB-(HI|LO)$/.test(g.hazard) || g.geom !== 'AREA') continue;
    seen += 1;
    const at = seconds(g.validTime);
    if (at === null) continue;
    until = Math.max(until, at + GAIRMET_HALF_S);
    out.push(...area('turbulence', g.severity === 'SEV' ? 'severe' : 'moderate', level(g.base), level(g.top),
      at - GAIRMET_HALF_S, at + GAIRMET_HALF_S, g.coords));
  }
  // Areas, and not one that can be read: the form has changed, which is not
  // the same as nothing forecast.
  if (seen && !out.length) throw new Error('not read');
  return { areas: out, until };
}

const highest = (...v) => { const n = v.map(num).filter(x => x !== null); return n.length ? Math.max(...n) : null; };
const lowest = (...v) => { const n = v.map(num).filter(x => x !== null); return n.length ? Math.min(...n) : null; };

export function sigmets(rows) {
  return rows.flatMap(s => {
    const kind = s && s.hazard === 'TURB' ? 'turbulence' : s && s.hazard === 'CONVECTIVE' ? 'storms' : null;
    if (!kind || s.airSigmetType !== 'SIGMET') return [];
    return area(kind, 'severe', lowest(s.altitudeLow1, s.altitudeLow2), highest(s.altitudeHi1, s.altitudeHi2) ?? 60000,
      seconds(s.validTimeFrom), seconds(s.validTimeTo), s.coords);
  });
}

// The US offices that write them: Kansas City, Honolulu, Anchorage.
const US_OFFICES = ['KKCI', 'PHFO', 'PAWU'];
export function oceanSigmets(rows) {
  return rows.flatMap(s => {
    const kind = s && (s.hazard === 'TURB' || s.hazard === 'MTW') ? 'turbulence' : s && s.hazard === 'TS' ? 'storms' : null;
    if (!kind || !US_OFFICES.includes(s.icaoId)) return [];
    return area(kind, 'severe', num(s.base), num(s.top) ?? 60000, seconds(s.validTimeFrom), seconds(s.validTimeTo), s.coords);
  });
}

// Pilots' own reports, moderate or worse, with where and how high. Never the
// words of the report, nor the aircraft.
export function reports(rows, now) {
  const out = [];
  for (const p of rows) {
    if (!p || !/PIREP/.test(p.pirepType || '')) continue;
    const said = `${p.tbInt1 || ''} ${p.tbInt2 || ''}`;
    const sev = /SEV|EXTRM/.test(said) ? 'severe' : /MOD/.test(said) ? 'moderate' : null;
    const at = seconds(p.obsTime), lat = num(p.lat), lon = num(p.lon);
    const fl = num(p.fltLvl) || lowest(p.tbBas1, p.tbTop1);
    if (!sev || !at || now - at > REPORT_MAX_AGE_S || at > now + 600 || !fl || fl > 600
        || lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180) continue;
    out.push({ at, lat: round2(lat), lon: round2(lon), alt: fl * 100, sev });
  }
  return out.sort((a, b) => b.at - a.at).slice(0, MAX_REPORTS);
}

const PARTS = {
  gairmetHigh: { path: 'gairmet?format=json&hazard=turb-hi&fore=all', read: gairmets },
  gairmetLow: { path: 'gairmet?format=json&hazard=turb-lo&fore=all', read: gairmets },
  sigmet: { path: 'airsigmet?format=json', read: rows => ({ areas: sigmets(rows) }) },
  oceanSigmet: { path: 'isigmet?format=json', read: rows => ({ areas: oceanSigmets(rows) }) },
  reports: { path: 'pirep?format=json&bbox=15,-180,72,-50&inten=mod&age=2', read: rows => ({ reports: reports(rows, Math.floor(Date.now() / 1000)) }) },
};

async function readPart(env, part) {
  let res = null;
  try {
    res = await fetchOf(env)(AWC + part.path, {
      headers: { 'User-Agent': USER_AGENT, 'Accept': 'application/json' },
      redirect: 'manual', signal: AbortSignal.timeout(turbulenceTune.fetchMs),
    });
    if (res.status === 204) return { at: Date.now(), areas: [], reports: [] };      // nothing just now
    if (res.status !== 200 || Number(res.headers.get('Content-Length') || 0) > PART_MAX_BYTES) throw new Error('refused');
    const text = await res.text();
    if (text.length > PART_MAX_BYTES) return null;
    const rows = JSON.parse(text);
    return Array.isArray(rows) ? { at: Date.now(), ...part.read(rows) } : null;
  } catch {
    if (res && !res.bodyUsed) { try { await res.body?.cancel(); } catch { /* gone */ } }
    return null;
  }
}

const fresh = c => !!c && Date.now() - c.at <= KEEP_S * 1000;

async function refresh(env, ctx, had) {
  const names = Object.keys(PARTS);
  const got = await Promise.all(names.map(n => readPart(env, PARTS[n])));
  const parts = {};
  names.forEach((n, i) => {
    const old = had && had.parts[n];
    const part = got[i] || (old && Date.now() - old.at <= PART_MAX_S * 1000 ? old : null);
    if (part) parts[n] = part;
  });
  // Something failed: tried again after a minute, not after ten.
  if (got.includes(null)) hold = Date.now() + HOLD_S * 1000;
  memory = { at: got.includes(null) ? (had ? had.at : 0) : Date.now(), parts };
  cachePut(env, ctx, NAME, JSON.stringify(memory), PART_MAX_S).catch(() => {});
  return memory;
}

// What a phone gets, with what is over left out.
export function answerOf(copy, now) {
  const all = Object.values(copy.parts);
  const areas = all.flatMap(p => p.areas || []).filter(a => a.to > now)
    .sort((a, b) => (a.sev === b.sev ? a.from - b.from : a.sev === 'severe' ? -1 : 1));
  return {
    at: Math.floor(Math.min(...all.map(p => p.at)) / 1000),
    until: Math.max(0, ...all.map(p => p.until || 0)),
    missing: [...Object.keys(PARTS).filter(n => !copy.parts[n]), ...(areas.length > MAX_AREAS ? ['some'] : [])],
    areas: areas.slice(0, MAX_AREAS),
    reports: all.flatMap(p => p.reports || []).filter(r => now - r.at <= REPORT_MAX_AGE_S),
    source: TURB_SOURCE,
  };
}

export function turbulenceRoutes({ json, readBody, nowS }) {
  const refusal = (status, body, retry) => new Response(JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': String(retry) },
  });
  return {
    async route(request, env, ctx) {
      if (request.method !== 'GET') return json(404, { error: 'not found' });
      const idHeader = request.headers.has('X-FR-Phone') ? 'X-FR-Phone' : 'X-FR-Unit';
      const early = headerError(request, nowS(), idHeader);
      if (early) return json(401, { error: early });
      const body = await readBody(request);
      if (!body) return json(413, { error: 'too large' });
      const auth = await verifyRequest(request, body, nowS(), idHeader);
      if (auth.error) return json(401, { error: auth.error });
      if (!allow(auth.unit, 'turbulence')) return refusal(429, { error: `too many requests; at most ${LIMITS.turbulence} a minute` }, 60);

      let copy = memory;
      if (!fresh(copy)) {
        const hit = await cacheGet(env, NAME).catch(() => null);
        if (hit) {
          try {
            const c = JSON.parse(new TextDecoder().decode(hit.body));
            if (c && c.parts && (!copy || c.at > copy.at)) memory = copy = c;
          } catch { /* asked for again below */ }
        }
      }
      if (!fresh(copy) && Date.now() >= hold) {
        if (!flight) {
          flight = refresh(env, ctx, copy).finally(() => { flight = null; });
          if (ctx && ctx.waitUntil) ctx.waitUntil(flight);
        }
        copy = await flight;
      }
      const parts = copy ? Object.fromEntries(Object.entries(copy.parts).filter(([, p]) => Date.now() - p.at <= PART_MAX_S * 1000)) : {};
      if (!Object.keys(parts).length) return refusal(503, { error: 'the turbulence forecast could not be read; try again shortly' }, HOLD_S);
      return json(200, answerOf({ parts }, nowS()));
    },
  };
}
