// The network's aircraft, from FlyItalyADSB (2026-12-11; #127, #128).
//
//   GET /v1/net/aircraft?near=LAT,LON,NM&max_age=S
//
// The aircraft other people's receivers hear, for the radars' comparison and
// wide views and for the app. adsb.lol, the old source, refuses Cloudflare's
// addresses and its free access is not meant for an app many people run, so
// radars and phones had to ask it themselves. FlyItalyADSB (FIA) answers the
// relay with the project's own key, and now ONLY THE RELAY ASKS. The key is
// the Worker secret FIA_API_KEY; it never leaves this file's one fetch, not
// in an answer, an error or a log.
//
// The data is CC BY-SA 4.0 and may be used in our own apps and radars, not
// handed on as a feed for others: every answer carries the credit (SOURCE),
// and only signed radars and phones are answered.
//
// The old /v1/net/disc (netcache.js: adsb.lol's discs, handed up by radars)
// stays exactly as it was, for radars and apps from before this.
//
// WHERE. LAT and LON are multiples of 0.5 degrees and anything finer is
// refused: the relay must never be told a finer place than that. NM is 1 to
// 269. The relay asks FIA for one disc of DISC_NM, and cuts the answer to NM:
//   NM <= GRID_NM   the disc of a fixed grid that holds the place, so that
//                   everyone looking at the same part of the sky shares it;
//                   no point is farther than ~106 nm from its disc's center,
//                   so the disc holds the whole view
//   NM >  GRID_NM   a disc centered on LAT,LON itself
// So one request causes at most one fetch. The relay keeps nothing about who
// asked for where: the cache is keyed by disc alone.
//
// HOW OFTEN. FIA's plan allows so many requests a month (300,000 on the free
// one, about 7 a minute for every radar and phone together) and so many a
// minute. Both limits, and what has been used, come with every answer
// (x-fia-*), so a bigger plan needs no change here. What keeps within them:
//   - a disc is kept KEEP_S and shared; a request takes a copy no older than
//     its max_age, or than the pace's floor if that is longer;
//   - the floor (paceFloor) grows from 15 s to 120 s as the month's use runs
//     ahead of the month, sooner for a wide view;
//   - past AHEAD_MAX ahead nothing is fetched until the month catches up, so
//     heavy use makes copies older all month long instead of using the month
//     up a week early. Wide views and keys that are not members stop first;
//   - one fetch per disc at a time, and MINUTE_SPARE under the minute limit,
//     of which non-members, and any one radar with its phones, get a part;
//   - after a refusal or a failure FIA is left alone for a while (hold).
// The pace, the hold and the copies are remembered in this isolate and in the
// data center's cache; both are best effort, as in netcache.js. While FIA's
// count stops fetches, one is still tried every PROBE_S, to notice a bigger
// plan or a count that started its new month late.
//
// WHO. Any signed radar or phone, paired or not. Members (isMember in
// netcache.js: radars that have reported for two days, and their phones)
// cause fetches within the pace and a generous day's limit for each radar
// and its phones (MEMBER_BUDGET in budget.js). Keys cost nothing to mint, so
// everyone else causes them only within smaller budgets per address and for
// all of them together (FETCH_BUDGET there). Answers from a copy are free for
// all. What is counted is how many, under a day's fingerprint, never where.
//
// WHEN NOTHING MAY BE FETCHED the copy is served if it is at most KEEP_S old
// ("stale": true), else 503 with a Retry-After and a reason: "busy" (FIA
// refused or failed, or too much was asked), "quota" (the month is used up)
// or "unconfigured" (no key set).
//
// COST. The free plan has 10 ms of CPU a request. FIA's body (~460 KB, 675
// aircraft round RDU) is taken in whole or in a few big reads (readAnswer) and
// parsed once; the slim copy and the answer come from the same objects.
// Measured in Node and local workerd 2026-12-11; see README.md.
//
// ONE AIRCRAFT (#219, 2026-12-20):
//
//   GET /v1/net/find?reg=REG   or   GET /v1/net/find?hex=HEX
//
// Where one aircraft is now, by its registration (a tail number) or its
// address, anywhere FIA sees it. Signed and answered like the above, and
// FIA is asked the same way, under the same hold, pace, minute and month: a
// search that fetches is one fetch. On top of that FIND_BUDGET (budget.js)
// bounds the searches that cause a fetch: so many an hour for one signing
// key and so many a day for one IPv4 address or IPv6 /64. Keys are free to
// mint, so the address's day is the bound that holds. It does not bound
// following an aircraft once found: the app follows it through the shared
// area copies above (/v1/net/aircraft), as any other. The answer, found or
// not, is kept FIND_KEEP_S under the search alone, never under who asked,
// and a search answered from it is free.
//
// An aircraft on the LADD or PIA lists (dbFlags & HIDDEN_FLAGS) is answered
// exactly as one that is not in the air, and kept the same way, so that a
// search never says a hidden aircraft exists.
import { verifyRequest, headerError, readCapped } from './auth.js';
import {
  allow, memberUnit, cacheGet, cachePut, fetchOf, nmBetween, AC_FORMS, AC_HEX, DISC_MAX_AIRCRAFT, LIMITS, USER_AGENT,
} from './netcache.js';
import {
  aircraftBudgetLeft, countFetch, budgetDay, memberTag, memberFetches, addMemberFetches, MEMBER_BUDGET, findBudgetLeft,
} from './budget.js';
import { addressKey, clientIp, isV6, netBlock } from './ratelimit.js';

const FIA = 'https://api.flyitalyadsb.com/v2';
export const SOURCE = {
  id: 'flyitalyadsb',
  name: 'FlyItalyADSB',
  url: 'https://flyitalyadsb.com',
  credit: 'Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0',
  license: 'CC BY-SA 4.0',
  license_url: 'https://creativecommons.org/licenses/by-sa/4.0/',
};

export const DISC_NM = 269;
export const DISC_KM = Math.floor(DISC_NM * 1.852);   // 498; the free plan allows 500
export const GRID_NM = 160;                       // the widest view a grid disc is sure to hold
export const GRID_SPACING_NM = 150;
export const MAX_AGE_MIN_S = 15;
export const MAX_AGE_MAX_S = 120;
export const KEEP_S = 120;                        // how long a copy is kept, and the oldest ever served
export const HOLD_S = 10;                         // no fetch this long after a failure, unless FIA says
export const HOLD_KEY_S = 60;                     // ...and after a 401 or 403: trouble with the key
export const HOLD_MAX_S = 3600;
export const QUOTA_STOP = 0.98;                   // the part of the month's quota the pace shares out
// No fetch while the use is this far ahead (aheadOf). Below `low`, a wide
// view or a key that is not a member must wait too.
export const AHEAD_MAX = { member: 0.30, low: 0.15 };
export const AHEAD_TIGHT = 0.10;                  // past this a member's day is MEMBER_BUDGET.ahead
export const PROBE_S = 3600;
const AHEAD_RETRY_S = 60;                         // a radar that is told to wait stops asking for its ring too
export const MINUTE_DEFAULT = 30;                 // until FIA's headers have said
export const MINUTE_SPARE = 5;
// The most of a minute's fetches that all keys that are not members may
// start together, and that one radar and its phones may; and how many one
// address or /64, and one IPv6 /48, of non-members may.
export const MINUTE_SHARE = { strangers: 0.4, household: 0.6 };
export const MINUTE_FROM = { addr: 6, net: 8 };
export const USAGE_TTL_S = 86400;                 // after a day without a fetch, one is tried again
export const BODY_MAX_BYTES = 6 * 1024 * 1024;
const ANSWER_START_BYTES = 1024 * 1024;           // FIA's answers are 0.5-0.65 MB unpacked
const USAGE_RECHECK_MS = 60_000;                  // how often other isolates' count is looked at
const MEMORY_DISCS = 6;
export const FIND_KEEP_S = 20;                    // how long a search's answer is kept, found or not
export const HIDDEN_FLAGS = 4 | 8;                // dbFlags: PIA 4, LADD 8 (the app's WatchRules.hiddenMask)
const FIND_MAX_BYTES = 64 * 1024;                 // one aircraft is well under 2 KB
const MEMORY_FINDS = 200;
// fetchMs: FIA is waited on this long, body included. Less than the 10 s
// radars and phones wait. Tests shorten it.
export const aircraftTune = { fetchMs: 5000 };

// ---- the grid -------------------------------------------------------------------
// 72 rows of 2.5 degrees (150 nm), and in each as many columns as are at most
// 150 nm apart where the row is widest, its edge toward the equator. The
// disc is the one whose cell holds the place.
const ROWS = 10800 / GRID_SPACING_NM;
const ROW_STEP = 180 / ROWS;

export function gridCenter(lat, lon) {
  const k = Math.min(ROWS - 1, Math.max(0, Math.floor((lat + 90) / ROW_STEP)));
  const clat = -90 + (k + 0.5) * ROW_STEP;
  const widest = Math.max(0, Math.abs(clat) - ROW_STEP / 2);
  const n = Math.ceil(21600 * Math.cos(widest * Math.PI / 180) / GRID_SPACING_NM);
  const step = 360 / n;
  const j = ((Math.floor((lon + 180) / step) % n) + n) % n;
  return { lat: clat, lon: Number((-180 + (j + 0.5) * step).toFixed(4)) };
}

// The one disc that holds the view.
export function discFor({ lat, lon, nm }) {
  if (nm <= GRID_NM) return gridCenter(lat, lon);
  // One name for each place: the poles have no longitude, and 180 is -180.
  return { lat, lon: Math.abs(lat) === 90 ? 0 : lon === 180 ? -180 : lon };
}

// ---- the question ---------------------------------------------------------------
const NEAR = /^(-?\d{1,2}(?:\.[05]0{0,3})?),(-?\d{1,3}(?:\.[05]0{0,3})?),(\d{1,3})$/;

// "lat,lon,nm", or null when it is anything else, a finer place included.
export function placeOf(raw) {
  const m = NEAR.exec(raw || '');
  if (!m) return null;
  const lat = Number(m[1]) + 0, lon = Number(m[2]) + 0, nm = Number(m[3]);
  if (Math.abs(lat) > 90 || Math.abs(lon) > 180 || nm < 1 || nm > DISC_NM) return null;
  return { lat, lon, nm };
}

// Seconds, clamped rather than refused.
export function maxAgeOf(raw) {
  const n = raw === null || raw === '' ? NaN : Number(raw);
  if (Number.isNaN(n)) return MAX_AGE_MIN_S;
  return Math.min(MAX_AGE_MAX_S, Math.max(MAX_AGE_MIN_S, Math.round(n)));
}

// ---- the aircraft ---------------------------------------------------------------
// Only these fields, each only in its real form: the app and the radars draw
// what is here, and nothing else of FIA's leaves the relay.
// Written out field by field, with undefined (which JSON leaves out) for what
// is missing, because a disc can be 2,000 aircraft: several times faster than
// a loop over a table of fields (2026-12-11).
const num = (v, lo, hi) => (typeof v === 'number' && v >= lo && v <= hi ? v : undefined);   // not NaN
const text = (v, re) => (typeof v === 'string' && re.test(v) ? v : undefined);
const alt = v => num(v, -5000, 200_000);
const rate = v => num(v, -100_000, 100_000);
const heading = v => num(v, 0, 360);
const ago = v => num(v, 0, 1e6);
const EMERGENCY = /^[a-z]{1,12}$/, CATEGORY = /^[A-D][0-7]$/, TYPE = /^[a-z0-9_]{1,16}$/;

// The slim copy of one aircraft, or null without an address or a position.
export function slim(a) {
  if (!a || typeof a !== 'object') return null;
  const hex = text(a.hex, AC_HEX), lat = num(a.lat, -90, 90), lon = num(a.lon, -180, 180);
  if (hex === undefined || lat === undefined || lon === undefined) return null;
  return {
    hex,
    flight: text(a.flight, AC_FORMS.flight),
    r: text(a.r, AC_FORMS.r),
    t: text(a.t, AC_FORMS.t),
    lat,
    lon,
    alt_baro: a.alt_baro === 'ground' ? 'ground' : alt(a.alt_baro),
    alt_geom: alt(a.alt_geom),
    gs: num(a.gs, 0, 5000),
    track: heading(a.track),
    baro_rate: rate(a.baro_rate),
    geom_rate: rate(a.geom_rate),
    squawk: text(a.squawk, AC_FORMS.squawk),
    emergency: text(a.emergency, EMERGENCY),
    category: text(a.category, CATEGORY),
    seen: ago(a.seen),
    seen_pos: ago(a.seen_pos),
    dbFlags: Number.isInteger(a.dbFlags) ? num(a.dbFlags, 0, 0xffff) : undefined,
    true_heading: heading(a.true_heading),
    mag_heading: heading(a.mag_heading),
    type: text(a.type, TYPE),
  };
}

const tenth = x => Math.round(x * 10) / 10;

// A copy's aircraft within the view, as of now: the copy's age is added to
// how long ago each was heard. The copy's own objects are shared, never changed.
function answerFrom(copy, place, stale) {
  const now = Date.now(), ageS = Math.max(0, (now - copy.at) / 1000);
  const ac = [];
  for (const a of copy.ac) {
    if (nmBetween(place.lat, place.lon, a.lat, a.lon) > place.nm) continue;
    const b = { ...a };
    if (b.seen !== undefined) b.seen = tenth(b.seen + ageS);
    if (b.seen_pos !== undefined) b.seen_pos = tenth(b.seen_pos + ageS);
    ac.push(b);
  }
  return { now: Math.floor(now / 1000), ac, total: ac.length, age: Math.round(ageS), stale, source: SOURCE };
}

// ---- in-isolate state -----------------------------------------------------------
const flights = new Map();      // disc -> { started, promise }
const memory = new Map();       // disc -> { at, ac }: the last few, so a hit need not be parsed again
const found = new Map();        // search -> { at, aircraft }: aircraft null when not found
let starts = [];                // the last minute's fetches: { id, at (ms), by: member's unit or null, addr, net }
let usage = null;               // { month, used, quota, limit, at, probed }: FIA's last word
const tallies = new Map();      // a member's tag -> { n, written }: the day's fetches, and those in D1
let usageChecked = 0;           // when the data center's copy of it was last read
let hold = 0;                   // no fetch before this (ms)

// For tests: what a new isolate knows.
export function forgetAircraft() {
  flights.clear(); memory.clear(); found.clear(); tallies.clear(); starts = []; usage = null; usageChecked = 0; hold = 0;
}

function remember(name, copy) {
  memory.delete(name);
  memory.set(name, copy);
  if (memory.size > MEMORY_DISCS) memory.delete(memory.keys().next().value);
}

const dec = new TextDecoder();
const parsed = hit => { try { return JSON.parse(dec.decode(hit.body)); } catch { return null; } };
const readNote = async (env, name) => { const hit = await cacheGet(env, name).catch(() => null); return hit && parsed(hit); };
// Not awaited: cachePut hands the write to ctx.waitUntil.
const writeNote = (env, ctx, name, value, ttlS) => { cachePut(env, ctx, name, JSON.stringify(value), ttlS).catch(() => {}); };

// ---- the pace -------------------------------------------------------------------
const monthOf = ms => new Date(ms).toISOString().slice(0, 7);

// How much of the UTC month has gone by, 0 to 1.
export function monthElapsed(ms) {
  const d = new Date(ms), y = d.getUTCFullYear(), m = d.getUTCMonth();
  const from = Date.UTC(y, m, 1);
  return (ms - from) / (Date.UTC(y, m + 1, 1) - from);
}

// How far the use runs ahead of the month: the part of what the rest of the
// month should get that is already used. 0 is even, 1 is the quota used up.
// Measured against what is left, so that it tightens as the month runs out.
export const aheadOf = (used, elapsed) => (used / QUOTA_STOP - elapsed) / (1 - elapsed);

// The youngest copy worth replacing, in seconds.
export const paceFloor = (ahead, wide = false) =>
  (ahead <= 0.05 ? 15 : wide ? 120 : ahead <= 0.10 ? 30 : ahead <= 0.20 ? 60 : 120);

const usageHolds = u => !!u && u.month === monthOf(Date.now()) && Date.now() - u.at < USAGE_TTL_S * 1000;

const lastWord = u => Math.max(u.at, u.probed || 0);

// How far ahead the month's use is now, by what is remembered; even (0) at
// most when nothing recent says.
const aheadNow = () => aheadOf(usageHolds(usage) ? usage.used / usage.quota : 0, monthElapsed(Date.now()));

// Other isolates' fetches count too, so the data center's note is read now
// and then.
async function refreshUsage(env) {
  if (!usageHolds(usage) || Date.now() - usageChecked >= USAGE_RECHECK_MS) {
    usageChecked = Date.now();
    const note = await readNote(env, 'aircraft-usage');
    if (note && (!usage || lastWord(note) > lastWord(usage))) usage = note;
  }
}

const count = (headers, name) => {
  const v = headers.get(name);
  return v !== null && /^\d{1,12}$/.test(v.trim()) ? Number(v) : null;
};

function noteUsage(env, ctx, headers) {
  const used = count(headers, 'x-fia-used-month'), quota = count(headers, 'x-fia-quota-month');
  if (used === null || !quota) return;
  const at = Date.now();
  usage = { month: monthOf(at), used, quota, limit: count(headers, 'x-fia-limit-per-min') || MINUTE_DEFAULT, at };
  usageChecked = at;
  writeNote(env, ctx, 'aircraft-usage', usage, USAGE_TTL_S);
}

const minuteRoom = () => Math.max(1, ((usage && usage.limit) || MINUTE_DEFAULT) - MINUTE_SPARE);
const secondsTo = ms => Math.max(1, Math.ceil((ms - Date.now()) / 1000));
const busy = retry => ({ reason: 'busy', retry });

// Why the pace allows no fetch now, or null: for wide views and non-members
// (`low`) sooner than for the rest.
function paceStops(low) {
  const ahead = aheadNow(), most = low ? AHEAD_MAX.low : AHEAD_MAX.member;
  if (ahead <= most) return null;
  const probe = lastWord(usage) + PROBE_S * 1000;
  if (probe <= Date.now()) return null;             // one fetch, to see whether FIA's count still stands
  return ahead >= 1 ? { reason: 'quota', retry: secondsTo(probe) } : busy(AHEAD_RETRY_S);
}

// Why FIA may not be asked just now, whoever is asking: { reason, retry }, or null.
async function closed(env) {
  if (!keyOf(env)) return { reason: 'unconfigured', retry: 300 };
  await refreshUsage(env);
  const stop = paceStops(false);
  if (stop) return stop;
  if (hold <= Date.now()) {
    const note = await readNote(env, 'aircraft-hold');
    if (note && note.until > Date.now()) hold = note.until;
  }
  return hold > Date.now() ? busy(secondsTo(hold)) : null;
}

// ---- the minute -----------------------------------------------------------------
// Whom a non-member's fetches are counted under, in memory for that minute only.
function comesFrom(request) {
  const ip = clientIp(request);
  return { by: null, addr: addressKey(ip) || ip, net: isV6(ip) ? netBlock(ip) : null };
}

// Read and taken (begin) without a pause between, so requests arriving
// together cannot pass it together.
function minuteFull(who) {
  const now = Date.now(), room = minuteRoom();
  starts = starts.filter(s => now - s.at < 60_000);
  const full = (mine, most) => (mine.length >= Math.max(1, Math.floor(most))
    ? busy(secondsTo(Math.min(...mine.map(s => s.at)) + 60_000)) : null);
  if (who.by) return full(starts, room) || full(starts.filter(s => s.by === who.by), room * MINUTE_SHARE.household);
  return full(starts, room)
    || full(starts.filter(s => !s.by), room * MINUTE_SHARE.strangers)
    || (who.addr ? full(starts.filter(s => s.addr === who.addr), MINUTE_FROM.addr) : null)
    || (who.net ? full(starts.filter(s => s.net === who.net), MINUTE_FROM.net) : null);
}

// Other isolates' fetches of the last minute, from the data center's note:
// FIA counts them all. It says when, and whether a member's, not whose.
async function shareMinute(env) {
  const note = await readNote(env, 'aircraft-minute');
  if (!Array.isArray(note)) return;
  const known = new Set(starts.map(s => s.id));
  for (const [id, at, member] of note) {
    if (!known.has(id)) starts.push({ id, at, by: member ? 'another isolate' : null, addr: null, net: null });
  }
}

function begin(env, ctx, who) {
  const now = Date.now();
  starts.push({ id: crypto.randomUUID().slice(0, 8), at: now, ...who });
  writeNote(env, ctx, 'aircraft-minute', starts.map(s => [s.id, s.at, s.by ? 1 : 0]), 60);
  if (aheadNow() > AHEAD_MAX.low && now - lastWord(usage) >= PROBE_S * 1000) {
    usage = { ...usage, probed: now };              // the others wait for what this one finds
    writeNote(env, ctx, 'aircraft-usage', usage, USAGE_TTL_S);
  }
}

// ---- a member's day -------------------------------------------------------------
// The day's fetches of a radar and its phones: the most that this isolate or
// the data center's note knows of, else what D1 has.
async function tallyOf(env, unit) {
  const day = budgetDay(Math.floor(Date.now() / 1000)), tag = await memberTag(unit, day);
  const note = await readNote(env, `aircraft-tally/${tag}`);
  const stored = note || tallies.has(tag) ? 0 : await memberFetches(env, tag).catch(() => 0);
  let t = tallies.get(tag);
  if (!t) {
    if (tallies.size > 5000) tallies.clear();
    tallies.set(tag, t = { tag, day, n: stored, written: stored });
  }
  if (note && note.n > t.n) Object.assign(t, { n: note.n, written: note.written });
  return t;
}

function dayFull(t, wide) {
  const cap = (aheadNow() > AHEAD_TIGHT ? MEMBER_BUDGET.ahead : MEMBER_BUDGET.day) - (wide ? MEMBER_BUDGET.ring : 0);
  return t.n >= cap ? busy(wide ? AHEAD_RETRY_S : 300) : null;
}

// One more. A database that takes no writes does not stop a member.
function countMember(env, ctx, t) {
  const note = () => writeNote(env, ctx, `aircraft-tally/${t.tag}`, { n: t.n, written: t.written }, USAGE_TTL_S);
  t.n += 1;
  const more = t.n - t.written, at = t.n;
  if (more >= MEMBER_BUDGET.step) {
    t.written = t.n;
    const p = addMemberFetches(env, t.tag, t.day, more).then(total => {
      if (total <= at) return;
      t.n += total - at;                            // other data centers' fetches
      t.written = total;
      note();
    }).catch(() => {});
    if (ctx && ctx.waitUntil) ctx.waitUntil(p);
  }
  note();
}

// ---- the fetch ------------------------------------------------------------------
const keyOf = env => (typeof env.FIA_API_KEY === 'string' ? env.FIA_API_KEY.trim() : '');

function holdOff(env, ctx, seconds) {
  hold = Date.now() + seconds * 1000;
  writeNote(env, ctx, 'aircraft-hold', { until: hold }, seconds);
}

// FIA's answer, parsed, or null when it is longer than `max` bytes. Taking
// the body in was a quarter of a fresh fetch's CPU when it came 4 KB at a
// time, as readCapped reads it (2026-12-11). A plain answer that says its
// length is taken whole: the runtime holds a body to its Content-Length. A
// compressed one says only its compressed length, so it is read into one
// buffer in large pieces and stopped past `max` as the bytes arrive. Where a
// stream cannot be read that way, readCapped reads it.
async function readAnswer(res, max) {
  const said = res.headers.get('Content-Length');
  const coding = (res.headers.get('Content-Encoding') || 'identity').trim().toLowerCase();
  if (said !== null && coding === 'identity') {
    if (!(Number(said) <= max)) return null;
    return JSON.parse(await res.text());
  }
  if (!res.body) return null;
  let reader;
  try { reader = res.body.getReader({ mode: 'byob' }); } catch {
    const body = await readCapped(res, max);
    return body && JSON.parse(dec.decode(body));
  }
  // One byte more than the cap, so that a body over it is seen to be.
  let buf = new ArrayBuffer(Math.min(max + 1, ANSWER_START_BYTES)), n = 0;
  for (;;) {
    if (n === buf.byteLength) {
      if (n > max) {
        try { await reader.cancel(); } catch { /* gone anyway */ }
        return null;
      }
      const more = new ArrayBuffer(Math.min(max + 1, n * 2));
      new Uint8Array(more).set(new Uint8Array(buf, 0, n));
      buf = more;
    }
    // Each read hands the buffer over and back: the next goes into the one returned.
    const { done, value } = await reader.read(new Uint8Array(buf, n, buf.byteLength - n));
    if (value) { buf = value.buffer; n += value.byteLength; }
    if (done) break;
  }
  return n > max ? null : JSON.parse(dec.decode(new Uint8Array(buf, 0, n)));
}

// One disc from FIA: { at, ac }, remembered and cached, or null. Never throws,
// and says nothing about why: an error could quote the request, key and all.
async function askFia(env, ctx, name, disc) {
  let res = null;
  try {
    // Never followed elsewhere: a redirect would take the key with it.
    // Uncompressed: the edge would otherwise ask for gzip itself, and a plain
    // answer with its length costs less CPU to take in (measured 2026-12-11).
    // A compressed one is still read, more slowly.
    res = await fetchOf(env)(`${FIA}/lat/${disc.lat}/lon/${disc.lon}/dist/${DISC_KM}`, {
      headers: {
        'X-Api-Key': keyOf(env), 'User-Agent': USER_AGENT, 'Accept': 'application/json', 'Accept-Encoding': 'identity',
      },
      redirect: 'manual',
      signal: AbortSignal.timeout(aircraftTune.fetchMs),
    });
    noteUsage(env, ctx, res.headers);
    if (res.status === 200) {
      const d = await readAnswer(res, BODY_MAX_BYTES);
      if (d && Array.isArray(d.ac) && d.ac.length <= DISC_MAX_AIRCRAFT) {
        const copy = { at: Date.now(), ac: d.ac.map(slim).filter(Boolean) };
        remember(name, copy);
        writeNote(env, ctx, name, copy, KEEP_S);
        return copy;
      }
    }
  } catch { /* refused, too slow or not JSON: all the same from here */ }
  const status = res ? res.status : 0;
  if (res && !res.bodyUsed) { try { await res.body?.cancel(); } catch { /* gone */ } }
  const said = res ? count(res.headers, 'Retry-After') : null;
  holdOff(env, ctx, status === 401 || status === 403 ? HOLD_KEY_S : Math.min(HOLD_MAX_S, said || HOLD_S));
  return null;
}

// Another request's fetch of the same disc. It is kept alive by its own
// ctx.waitUntil, but is never waited on past its time, in case that failed.
async function join(flight) {
  let timer;
  const late = new Promise(r => { timer = setTimeout(r, aircraftTune.fetchMs + 1000, null); });
  try { return await Promise.race([flight.promise, late]); } finally { clearTimeout(timer); }
}

const flightOf = name => {
  const f = flights.get(name);
  return f && Date.now() - f.started <= aircraftTune.fetchMs + 1000 ? f : null;
};

// A new copy of the disc, or why there is none: { copy } or { reason, retry }.
async function refresh(request, env, ctx, asker, name, disc, wide, freshEnough) {
  let f = flightOf(name);
  if (!f) {
    const why = await closed(env);
    if (why) return why;
    const unit = await memberUnit(env, asker.kind, asker.id);
    const who = unit ? { by: unit, addr: null, net: null } : comesFrom(request);
    await shareMinute(env);
    const wait = () => paceStops(wide || !unit) || minuteFull(who);
    const first = wait();
    if (first) return first;
    const budget = unit ? null : await aircraftBudgetLeft(env, request, Math.floor(Date.now() / 1000));
    if (!unit && !budget) return busy(60);
    const tally = unit ? await tallyOf(env, unit) : null;
    // Others may have asked, and been answered, while the database was read.
    // A wide view open all day makes do with two-minute-old copies after a while.
    const had = memory.get(name), slow = wide && tally && tally.n >= MEMBER_BUDGET.slow;
    if (freshEnough(had) || (slow && had && Date.now() - had.at <= KEEP_S * 1000)) return { copy: had };
    f = flightOf(name);
    if (!f) {
      const full = hold > Date.now() ? busy(secondsTo(hold)) : wait() || (tally && dayFull(tally, wide));
      if (full) return full;
      begin(env, ctx, who);
      if (tally) countMember(env, ctx, tally);
      const flight = { started: Date.now() };
      flight.promise = (async () => {
        // Counted before the fetch, so that a database that takes no more
        // writes stops these fetches rather than leaving them uncounted.
        try { if (budget) await countFetch(env, budget); } catch { return null; }
        return askFia(env, ctx, name, disc);
      })().finally(() => { if (flights.get(name) === flight) flights.delete(name); });
      flights.set(name, flight);
      if (ctx && ctx.waitUntil) ctx.waitUntil(flight.promise);
      f = flight;
    }
  }
  const copy = await join(f);
  return copy ? { copy } : (await closed(env)) || busy(HOLD_S);
}

// ---- one aircraft ---------------------------------------------------------------
// A search as FIA's path and the name it is kept under, or null.
export function searchOf(q) {
  const reg = q.get('reg'), hex = q.get('hex');
  if ((reg === null) === (hex === null) || q.getAll('reg').length + q.getAll('hex').length !== 1) return null;
  if (reg !== null) {
    const r = reg.toUpperCase().replace(/[-\s]/g, '');
    return /^[A-Z0-9]{2,8}$/.test(r) && /[A-Z]/.test(r) ? { path: `reg/${r}`, name: `find/reg:${r}` } : null;
  }
  const h = hex.toLowerCase();
  return /^[0-9a-f]{6}$/.test(h) ? { path: `hex/${h}`, name: `find/hex:${h}` } : null;
}

// FIA's aircraft as kept: its slim copy, or null when it has no position or
// is hidden. FIA gives the one aircraft as it is; {"ac": [...]} is read too.
function foundIn(d) {
  const a = d && Array.isArray(d.ac) ? d.ac[0] : d;
  const s = slim(a);
  if (!s) return null;
  const flags = Number(a.dbFlags);
  return Number.isFinite(flags) && (flags & HIDDEN_FLAGS) ? null : s;
}

function rememberFound(name, copy) {
  found.delete(name);
  found.set(name, copy);
  if (found.size > MEMORY_FINDS) found.delete(found.keys().next().value);
}

// One search from FIA: { at, aircraft }, remembered and cached, or null when
// FIA refused or failed. As askFia: never throws, says nothing about why.
async function askFiaFor(env, ctx, search) {
  let res = null;
  try {
    res = await fetchOf(env)(`${FIA}/${search.path}`, {
      headers: {
        'X-Api-Key': keyOf(env), 'User-Agent': USER_AGENT, 'Accept': 'application/json', 'Accept-Encoding': 'identity',
      },
      redirect: 'manual',
      signal: AbortSignal.timeout(aircraftTune.fetchMs),
    });
    noteUsage(env, ctx, res.headers);
    if (res.status === 200 || res.status === 404) {
      let aircraft = null;
      if (res.status === 200) { try { aircraft = foundIn(await readAnswer(res, FIND_MAX_BYTES)); } catch { /* not found */ } }
      if (!res.bodyUsed) { try { await res.body?.cancel(); } catch { /* gone */ } }
      const copy = { at: Date.now(), aircraft };
      rememberFound(search.name, copy);
      writeNote(env, ctx, search.name, copy, FIND_KEEP_S);
      return copy;
    }
  } catch { /* refused, too slow: all the same from here */ }
  const status = res ? res.status : 0;
  if (res && !res.bodyUsed) { try { await res.body?.cancel(); } catch { /* gone */ } }
  const said = res ? count(res.headers, 'Retry-After') : null;
  holdOff(env, ctx, status === 401 || status === 403 ? HOLD_KEY_S : Math.min(HOLD_MAX_S, said || HOLD_S));
  return null;
}

const freshFind = c => !!c && Date.now() - c.at <= FIND_KEEP_S * 1000;
const untilHour = () => secondsTo((Math.floor(Date.now() / 3_600_000) + 1) * 3_600_000);
const untilDay = () => secondsTo((Math.floor(Date.now() / 86_400_000) + 1) * 86_400_000);

// A new answer to the search, or why there is none: { copy } or { reason, retry }.
// As refresh, with the search's own budget as well.
async function refreshFind(request, env, ctx, asker, search) {
  let f = flightOf(search.name);
  if (!f) {
    const why = await closed(env);
    if (why) return why;
    await shareMinute(env);
    // Looked at again before the database is read for who asks and their
    // budgets: a copy that landed, or a fetch that began, while this one
    // waited is shared, and free, even when the asker's own budget is spent
    // or the database is slow.
    const ready = found.get(search.name);
    if (freshFind(ready)) return { copy: ready };
    f = flightOf(search.name);
  }
  if (!f) {
    const unit = await memberUnit(env, asker.kind, asker.id);
    const who = unit ? { by: unit, addr: null, net: null } : comesFrom(request);
    const wait = () => paceStops(!unit) || minuteFull(who);
    const first = wait();
    if (first) return first;
    const now = Math.floor(Date.now() / 1000);
    const mine = await findBudgetLeft(env, request, asker.id, !!unit, now);
    if (mine.full) return busy(mine.full === 'hour' ? untilHour() : untilDay());
    const budget = unit ? null : await aircraftBudgetLeft(env, request, now);
    if (!unit && !budget) return busy(60);
    const tally = unit ? await tallyOf(env, unit) : null;
    const had = found.get(search.name);
    if (freshFind(had)) return { copy: had };
    f = flightOf(search.name);
    if (!f) {
      const full = hold > Date.now() ? busy(secondsTo(hold)) : wait() || (tally && dayFull(tally, false));
      if (full) return full;
      begin(env, ctx, who);
      if (tally) countMember(env, ctx, tally);
      const flight = { started: Date.now() };
      flight.promise = (async () => {
        // Counted before the fetch, as in refresh.
        try { await countFetch(env, { day: mine.day, tags: [...mine.tags, ...(budget ? budget.tags : [])] }); } catch { return null; }
        return askFiaFor(env, ctx, search);
      })().finally(() => { if (flights.get(search.name) === flight) flights.delete(search.name); });
      flights.set(search.name, flight);
      if (ctx && ctx.waitUntil) ctx.waitUntil(flight.promise);
      f = flight;
    }
  }
  const copy = await join(f);
  return copy ? { copy } : (await closed(env)) || busy(HOLD_S);
}

// Found or not: nothing else, so a hidden aircraft reads as one not in the air.
const findAnswer = copy => (copy.aircraft
  ? { found: true, aircraft: copy.aircraft, at: copy.at, source: SOURCE }
  : { found: false, source: SOURCE });

// ---- the endpoint ---------------------------------------------------------------
export function aircraftRoutes({ json, readBody, nowS }) {
  const refusal = (status, body, retry) => new Response(JSON.stringify(body), {
    status, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': String(retry) },
  });
  const WORDS = {
    busy: 'the public network is busy; try again shortly',
    quota: 'the public network\'s allowance for this month is used up',
    unconfigured: 'this relay has no key for the public network',
  };

  // The signed asker, as { asPhone, id }, or the refusal to send.
  async function signedAsker(request, kind) {
    const asPhone = request.headers.has('X-FR-Phone');
    const idHeader = asPhone ? 'X-FR-Phone' : 'X-FR-Unit';
    const early = headerError(request, nowS(), idHeader);
    if (early) return { refused: json(401, { error: early }) };
    const body = await readBody(request);
    if (!body) return { refused: json(413, { error: 'too large' }) };
    const auth = await verifyRequest(request, body, nowS(), idHeader);
    if (auth.error) return { refused: json(401, { error: auth.error }) };
    if (!allow(auth.unit, kind)) {
      return { refused: refusal(429, { error: `too many requests; at most ${LIMITS[kind]} a minute` }, 60) };
    }
    return { asPhone, id: auth.unit };
  }

  async function aircraft(request, env, ctx) {
    const q = new URL(request.url).searchParams;
    const place = placeOf(q.get('near'));
    if (!place) return json(400, { error: `near is lat,lon,nm: multiples of 0.5 degrees, 1 to ${DISC_NM} nm` });
    const auth = await signedAsker(request, 'aircraft');
    if (auth.refused) return auth.refused;
    const asPhone = auth.asPhone;

    const wide = place.nm > GRID_NM, disc = discFor(place), name = `aircraft/${disc.lat}/${disc.lon}`;
    const ageMs = c => Date.now() - c.at;
    let accept = maxAgeOf(q.get('max_age'));
    const freshEnough = c => !!c && ageMs(c) <= accept * 1000;

    let copy = memory.get(name);
    if (!freshEnough(copy)) {
      const cached = await readNote(env, name);
      if (cached && Array.isArray(cached.ac) && (!copy || cached.at > copy.at)) remember(name, copy = cached);
    }
    if (!freshEnough(copy)) {
      await refreshUsage(env);
      accept = Math.max(accept, paceFloor(aheadNow(), wide));
    }
    if (freshEnough(copy)) return json(200, answerFrom(copy, place, false));

    let got;
    try {
      got = await refresh(request, env, ctx, { kind: asPhone ? 'phone' : 'unit', id: auth.id }, name, disc, wide, freshEnough);
    } catch { got = busy(HOLD_S); }            // the database did not answer
    if (got.copy) return json(200, answerFrom(got.copy, place, false));
    if (copy && ageMs(copy) <= KEEP_S * 1000) return json(200, answerFrom(copy, place, true));
    return refusal(503, { error: WORDS[got.reason], reason: got.reason }, got.retry);
  }

  async function find(request, env, ctx) {
    const search = searchOf(new URL(request.url).searchParams);
    if (!search) return json(400, { error: 'one of reg (2 to 8 letters and digits) or hex (6 hex digits)' });
    const auth = await signedAsker(request, 'find');
    if (auth.refused) return auth.refused;

    let copy = found.get(search.name);
    if (!freshFind(copy)) {
      const cached = await readNote(env, search.name);
      if (cached && typeof cached.at === 'number' && 'aircraft' in cached) rememberFound(search.name, copy = cached);
    }
    if (freshFind(copy)) return json(200, findAnswer(copy));

    let got;
    try {
      got = await refreshFind(request, env, ctx, { kind: auth.asPhone ? 'phone' : 'unit', id: auth.id }, search);
    } catch { got = busy(HOLD_S); }            // the database did not answer
    if (got.copy) return json(200, findAnswer(got.copy));
    return refusal(503, { error: WORDS[got.reason], reason: got.reason }, got.retry);
  }

  async function route(request, env, ctx, pathname, m) {
    if (pathname === '/v1/net/aircraft' && m === 'GET') return aircraft(request, env, ctx);
    if (pathname === '/v1/net/find' && m === 'GET') return find(request, env, ctx);
    return null;
  }

  return { route };
}
