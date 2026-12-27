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
//   pirep      what pilots reported. Light ones go out in a list of their own,
//              `light`: app build 31 would call them moderate
// They ask for a User-Agent and restraint: these requests go out at most
// once every KEEP_S for each data center, whoever is asking.
//
// WHEN PART OF IT IS MISSING the last copy of that part is used for up to
// PART_MAX_S; after that it is named in `missing`, so that a phone never
// takes "could not be read" for "nothing is forecast". So is `some`: an area
// that was there and could not be read. Only what failed is asked for again,
// after HOLD_S, and that wait is kept with the shared copy, so every machine
// in a data center keeps to it.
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
export const GAIRMET_SPAN_S = 12 * 3600; // the last picture, after the issue
export const GAIRMET_AHEAD_S = 6 * 3600; // how far no areas at all is taken to reach
export const REPORT_MAX_AGE_S = 5400;
const PART_MAX_BYTES = 512 * 1024;
const MAX_AREAS = 150, MAX_POINTS = 400, MAX_REPORTS = 150;
const NAME = 'turbulence-v2';
export const turbulenceTune = { fetchMs: 6000 };   // tests shorten it

let memory = null;            // { at, retryAt, parts: { name: { at, ... } } }
let flight = null;
export function forgetTurbulence() { memory = null; flight = null; }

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

// The areas read, and whether one that was there could not be.
function read(rows, each) {
  const areas = [];
  let lost = false;
  for (const r of rows) {
    const got = each(r);
    if (!got) continue;                  // not one of ours
    const want = Array.isArray(r.coords) && Array.isArray(r.coords[0]) ? r.coords.length : 1;
    if (got.length < want) lost = true;
    areas.push(...got);
  }
  return { areas, lost };
}

export function gairmets(rows, now = Math.floor(Date.now() / 1000)) {
  const until = [];
  const got = read(rows, g => {
    if (!g || !/^TURB-(HI|LO)$/.test(g.hazard)) return null;
    const at = seconds(g.validTime), issued = seconds(g.issueTime);
    if (at === null) return [];
    until.push((issued === null ? at : Math.max(at, issued + GAIRMET_SPAN_S)) + GAIRMET_HALF_S);
    return g.geom !== 'AREA' ? [] : area('turbulence', g.severity === 'SEV' ? 'severe' : 'moderate', level(g.base), level(g.top),
      at - GAIRMET_HALF_S, at + GAIRMET_HALF_S, g.coords);
  });
  // No areas is a forecast too, but says nothing of when it was made.
  return until.length ? { ...got, until: Math.max(...until) } : { ...got, noneUntil: now + GAIRMET_AHEAD_S };
}

const highest = (...v) => { const n = v.map(num).filter(x => x !== null); return n.length ? Math.max(...n) : null; };
const lowest = (...v) => { const n = v.map(num).filter(x => x !== null); return n.length ? Math.min(...n) : null; };

export function sigmets(rows) {
  return read(rows, s => {
    const kind = s && s.hazard === 'TURB' ? 'turbulence' : s && s.hazard === 'CONVECTIVE' ? 'storms' : null;
    if (!kind || s.airSigmetType !== 'SIGMET') return null;
    return area(kind, 'severe', lowest(s.altitudeLow1, s.altitudeLow2), highest(s.altitudeHi1, s.altitudeHi2) ?? 60000,
      seconds(s.validTimeFrom), seconds(s.validTimeTo), s.coords);
  });
}

// The US offices that write them: Kansas City, Honolulu, Anchorage.
const US_OFFICES = ['KKCI', 'PHFO', 'PAWU'];
export function oceanSigmets(rows) {
  return read(rows, s => {
    const kind = s && (s.hazard === 'TURB' || s.hazard === 'MTW') ? 'turbulence' : s && s.hazard === 'TS' ? 'storms' : null;
    if (!kind || !US_OFFICES.includes(s.icaoId)) return null;
    return area(kind, 'severe', num(s.base), num(s.top) ?? 60000, seconds(s.validTimeFrom), seconds(s.validTimeTo), s.coords);
  });
}

// Pilots' own reports, with where and how high. Never the words of the
// report, nor the aircraft.
export function reports(rows, now) {
  const out = [];
  for (const p of rows) {
    if (!p || !/PIREP/.test(p.pirepType || '')) continue;
    const said = `${p.tbInt1 || ''} ${p.tbInt2 || ''}`;
    const sev = /SEV|EXTRM/.test(said) ? 'severe' : /MOD/.test(said) ? 'moderate' : /LGT/.test(said) ? 'light' : null;
    const at = seconds(p.obsTime), lat = num(p.lat), lon = num(p.lon);
    const fl = num(p.fltLvl) || lowest(p.tbBas1, p.tbTop1);
    if (!sev || !at || now - at > REPORT_MAX_AGE_S || at > now + 600 || !fl || fl > 600
        || lat === null || lon === null || Math.abs(lat) > 90 || Math.abs(lon) > 180) continue;
    out.push({ at, lat: round2(lat), lon: round2(lon), alt: fl * 100, sev });
  }
  out.sort((a, b) => b.at - a.at);
  return { reports: out.filter(r => r.sev !== 'light').slice(0, MAX_REPORTS), light: out.filter(r => r.sev === 'light').slice(0, MAX_REPORTS) };
}

const PARTS = {
  gairmetHigh: { path: 'gairmet?format=json&hazard=turb-hi&fore=all', read: rows => gairmets(rows) },
  gairmetLow: { path: 'gairmet?format=json&hazard=turb-lo&fore=all', read: rows => gairmets(rows) },
  sigmet: { path: 'airsigmet?format=json', read: sigmets },
  oceanSigmet: { path: 'isigmet?format=json', read: oceanSigmets },
  reports: { path: 'pirep?format=json&bbox=15,-180,72,-50&inten=lgt&age=2', read: rows => reports(rows, Math.floor(Date.now() / 1000)) },
};

async function readPart(env, part) {
  let res = null;
  try {
    res = await fetchOf(env)(AWC + part.path, {
      headers: { 'User-Agent': USER_AGENT, 'Accept': 'application/json' },
      redirect: 'manual', signal: AbortSignal.timeout(turbulenceTune.fetchMs),
    });
    if (res.status === 204) return { at: Date.now(), ...part.read([]) };      // nothing just now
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

const isNew = p => !!p && Date.now() - p.at <= KEEP_S * 1000;
const usable = p => !!p && Date.now() - p.at <= PART_MAX_S * 1000;
const wanted = c => Object.keys(PARTS).filter(n => !isNew(c && c.parts[n]));
const due = c => wanted(c).length > 0 && !(c && c.retryAt > Date.now());

async function refresh(env, ctx, had) {
  const names = wanted(had);
  const got = await Promise.all(names.map(n => readPart(env, PARTS[n])));
  const parts = { ...(had && had.parts) };
  names.forEach((n, i) => { if (got[i]) parts[n] = got[i]; });
  for (const n of Object.keys(parts)) if (!usable(parts[n])) delete parts[n];
  memory = { at: Date.now(), retryAt: got.includes(null) ? Date.now() + HOLD_S * 1000 : 0, parts };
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
    until: Math.max(0, ...(all.some(p => p.until) ? all.map(p => p.until || 0) : all.map(p => p.noneUntil || 0))),
    missing: [...Object.keys(PARTS).filter(n => !copy.parts[n]), ...(areas.length > MAX_AREAS || all.some(p => p.lost) ? ['some'] : [])],
    areas: areas.slice(0, MAX_AREAS),
    reports: all.flatMap(p => p.reports || []).filter(r => now - r.at <= REPORT_MAX_AGE_S),
    light: all.flatMap(p => p.light || []).filter(r => now - r.at <= REPORT_MAX_AGE_S),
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
      if (due(copy)) {
        const hit = await cacheGet(env, NAME).catch(() => null);
        if (hit) {
          try {
            const c = JSON.parse(new TextDecoder().decode(hit.body));
            if (c && c.parts && (!copy || c.at > copy.at)) memory = copy = c;
          } catch { /* asked for again below */ }
        }
      }
      if (due(copy)) {
        if (!flight) {
          flight = refresh(env, ctx, copy).finally(() => { flight = null; });
          if (ctx && ctx.waitUntil) ctx.waitUntil(flight);
        }
        copy = await flight;
      }
      const parts = copy ? Object.fromEntries(Object.entries(copy.parts).filter(([, p]) => usable(p))) : {};
      if (!Object.keys(parts).length) return refusal(503, { error: 'the turbulence forecast could not be read; try again shortly' }, HOLD_S);
      return json(200, answerOf({ parts }, nowS()));
    },
  };
}
