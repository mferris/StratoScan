// Flight times and search from AeroDataBox (docs/flight-lookups.md).
//
// POST /v1/flights    signed by a phone (X-FR-Phone); one of four questions
//
// Only the maintainer's own phones may ask: a phone marked "Mine" on /fleet
// (owner_phones, the "(yours)" mark of tailnet.js), still paired with a
// radar, and never a radar's key. Every other phone is refused 403
// not_enabled, whatever else /fleet says, and the app then adds flights with
// the free route lookup, as before. No setting opens it to anyone else:
// that would need AeroDataBox's written permission and a change to this
// code (docs/flight-lookups.md, "Who may ask").
//
// Nothing AeroDataBox sends is kept. Each question is passed through:
// asked, trimmed to the fields the app shows, answered and forgotten. No D1
// row, no Cache API entry and no KV value ever holds an answer, a board, a
// flight number or an airport. The database keeps only counters: the
// cycle's units as totals (flight_usage) and each day's shares under keyed
// tags (flight_spend), numbers with no flight in them.
//
// The order for every upstream call: the phone's day shares for asking, a
// hold, the stop for this level of use, then the day shares for units (the
// phone's and everyone's pacing line), then the cycle's units are reserved,
// and only then is the call made. Each share and the reservation is one
// statement that cannot pass its limit.
//
// Through RapidAPI only, on its free plan (never API.Market, never a plan
// that bills past its units). With no key, or no units configured, every
// question is answered 503 "unconfigured" and nothing is fetched.
//
// Nothing about a person or a flight is logged: the only console lines here
// are fixed strings.
import { budgetDay } from './budget.js';
import { readCapped } from './auth.js';
import { fetchOf, USER_AGENT } from './netcache.js';

// ---- the numbers (docs/flight-lookups.md) ------------------------------------

/** Units each kind of call costs (the provider's tier for these endpoints). */
export const UNITS = Object.freeze({ find: 2, days: 2, board: 2 });
/** Stops, as shares of ADB_MONTHLY_UNITS: past `route` no route search, past `near` only near flights, past `all` nothing. */
export const STOPS = Object.freeze({ route: 0.70, near: 0.80, all: 0.92 });
/** Each UTC day's shares. `paceFloor` is the least the pacing line ever allows in a day. */
export const SHARES = Object.freeze({ phoneAsks: 150, phoneSearches: 40, phoneUnits: 120, paceFloor: 40 });
/** A departures board longer than this is not read. Measured in Node on
 * made-up boards, reading, parsing and trimming one takes about 5.5 ms for
 * 9 asks in 10 at 0.6 MB (relay/README.md), inside the free Workers plan's
 * 10 ms a request with room for the signature check and the rest. */
export const BOARD_MAX_BYTES = 600_000;
/** Route answers hold at most this many flights: a board is never handed out whole. */
export const ROUTE_MAX_FLIGHTS = 60;
/** How long the gate's refusal of a phone is remembered in an isolate. A yes
 * is never remembered: "Not mine" or an unpairing stops answers at once. */
const GATE_MEMO_MS = 60_000;
/** The D1 tables this file may write: counters only (the tests hold it to this). */
export const COUNTER_TABLES = Object.freeze(['flight_usage', 'flight_spend']);

/** Timings, shortened by tests. */
export const flightsTune = {
  fetchTimeoutMs: 5000,     // body included
  rateHoldMinS: 5,          // a rate 429's Retry-After, clamped
  rateHoldMaxS: 60,
  failHoldS: 120,           // 5xx, a timeout, JSON that doesn't parse
  keyHoldS: 3600,           // 401 or 403: the key was turned down
  minGapMs: null,           // tests: the least time between two upstream calls (null: 1000 / ADB_RATE_PER_S)
  // The gateway's own counts, when it sends them. Their names are confirmed
  // with a key (docs/flight-lookups.md); until then these are read if
  // present, and only ever make the relay's count higher.
  remainingHeader: 'x-ratelimit-units-remaining',
  usedHeader: 'x-ratelimit-units-used',
};

/** The source block every answer carries: the credit is always required (the free plan). */
export const SOURCE = Object.freeze({
  id: 'aerodatabox', name: 'AeroDataBox', url: 'https://aerodatabox.com', credit: 'Flight times: AeroDataBox',
  required: true,
});

/** The words the app shows as they are, by reason. */
export const WORDS = Object.freeze({
  bad_request: "The flight service didn't understand that.",
  out_of_range: 'That day is further ahead than flight times reach.',
  not_available: "That flight can't be looked up.",
  not_enabled: "Flight times aren't available for this phone.",
  phone_day: "You've looked up a lot of flights today.",
  unconfigured: "Flight times aren't set up on this relay.",
  near_only: 'Flight lookups are limited to today and tomorrow for now.',
  quota: 'Flight lookups are paused for now.',
  too_long: "That airport's list is too long to read. Search by flight number.",
  busy: "The flight service didn't answer.",
});

/** RapidAPI is the only way in: AeroDataBox's own API.Market listing is for businesses only. */
const GATEWAY = Object.freeze({ name: 'rapidapi', base: 'https://aerodatabox.p.rapidapi.com', host: 'aerodatabox.p.rapidapi.com' });

// ---- memory, per isolate ------------------------------------------------------

// Never an answer: who may ask (for a minute), the hold and the pacing clock.
let memory = { gate: new Map(), hold: 0, lastCall: -Infinity, lastProblem: null };

/** Forget everything this isolate remembers (tests). */
export function resetFlightsMemory() {
  memory = { gate: new Map(), hold: 0, lastCall: -Infinity, lastProblem: null };
}

// The one place the key is read. It goes only into the gateway's header and
// the in-memory tag key; never into an answer, an error, a log, D1 or /fleet.
function keyOf(env) {
  const k = typeof env.ADB_API_KEY === 'string' ? env.ADB_API_KEY.trim() : '';
  return k || null;
}

const intVar = (env, name, dflt) => {
  const n = Number.parseInt(env[name] ?? '', 10);
  return Number.isFinite(n) ? n : dflt;
};

const settings = env => ({
  // Only "rapidapi" (or nothing) is accepted: any other value leaves lookups off.
  gateway: String(env.ADB_GATEWAY || 'rapidapi').trim().toLowerCase(),
  cap: Math.max(0, intVar(env, 'ADB_MONTHLY_UNITS', 0)),
  cycleDay: Math.min(31, Math.max(1, intVar(env, 'ADB_CYCLE_DAY', 1))),
  daysAhead: Math.max(0, intVar(env, 'ADB_DAYS_AHEAD', 180)),
  ratePerS: Math.max(0.01, Number(env.ADB_RATE_PER_S) > 0 ? Number(env.ADB_RATE_PER_S) : 1),
});

/** Whether lookups can run at all: a key, units, and RapidAPI (never API.Market, never another way in). */
export function configured(env) {
  const s = settings(env);
  return !!keyOf(env) && s.cap > 0 && s.gateway === GATEWAY.name;
}

// ---- days and times (pure) ------------------------------------------------------

const DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const dayIndexOf = date => {
  const m = DATE_RE.exec(date);
  if (!m) return null;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const t = Date.UTC(y, mo - 1, d);
  const back = new Date(t);
  if (back.getUTCFullYear() !== y || back.getUTCMonth() !== mo - 1 || back.getUTCDate() !== d) return null;
  return t / 86_400_000;
};
const dateOf = dayIndex => new Date(dayIndex * 86_400_000).toISOString().slice(0, 10);
const nextMidnight = now => (budgetDay(now) + 1) * 86400;

// ---- checks of what the phone sent (pure) --------------------------------------

/**
 * A flight number in its checked form, or null.
 * `by` is 'number' (an airline's two-character code or a three-letter ICAO
 * prefix, then 1 to 4 digits and an optional letter) or 'callsign' (three
 * letters, then 1 to 4 digits and up to two letters). Spaces and dashes are
 * removed, letters made upper case, leading zeros of the digits dropped.
 * @returns {{ number: string, prefix: string, digits: string } | null}  number is prefix + digits
 */
export function checkNumber(raw, by) {
  if (typeof raw !== 'string' || raw.length > 20) return null;
  const s = raw.replace(/[\s-]/g, '').toUpperCase();
  let m = null;
  if (by === 'number') {
    m = /^([A-Z0-9]{2}|[A-Z]{3})0*([0-9]{1,4}[A-Z]?)$/.exec(s);
    // An airline's code always has a letter: "12345" is not XX 345.
    if (m && !/[A-Z]/.test(m[1])) m = null;
  } else if (by === 'callsign') {
    m = /^([A-Z]{3})0*([0-9]{1,4}[A-Z]{0,2})$/.exec(s);
  }
  if (!m) return null;
  return { number: m[1] + m[2], prefix: m[1], digits: m[2] };
}

/**
 * An airport code: three letters (IATA) or four (ICAO), upper case.
 * @returns {{ code: string, kind: 'iata' | 'icao' } | null}
 */
export function checkAirport(raw) {
  if (typeof raw !== 'string') return null;
  const s = raw.trim().toUpperCase();
  if (/^[A-Z]{3}$/.test(s)) return { code: s, kind: 'iata' };
  if (/^[A-Z]{4}$/.test(s)) return { code: s, kind: 'icao' };
  return null;
}

/**
 * A day, "YYYY-MM-DD", from 2 days before today (UTC) to `daysAhead` days ahead.
 * @returns {{ date: string } | { reason: 'bad_request' | 'out_of_range' }}
 */
export function checkDate(raw, now, daysAhead) {
  if (typeof raw !== 'string') return { reason: 'bad_request' };
  const d = dayIndexOf(raw);
  if (d === null) return { reason: 'bad_request' };
  const today = budgetDay(now);
  if (d < today - 2 || d > today + daysAhead) return { reason: 'out_of_range' };
  return { date: raw };
}

const UTC_RE = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})(?::(\d{2}))?Z$/;
const OFFSET_RE = /(Z|[+-]\d{2}:\d{2})$/;

/**
 * One of the API's times, `{ utc, local }`. `utc` is "YYYY-MM-DD HH:mm[:ss]Z"
 * or the same with "T"; `offset` is the minutes at the end of `local`
 * ("…-05:00"), or null. A time that does not parse is null: never guessed.
 * @returns {{ t: number, offset: number | null } | null}
 */
export function parseTime(value) {
  if (!value || typeof value !== 'object' || typeof value.utc !== 'string') return null;
  const m = UTC_RE.exec(value.utc);
  if (!m) return null;
  const [y, mo, d, h, mi, s] = m.slice(1).map(x => (x ? Number(x) : 0));
  if (h > 23 || mi > 59 || s > 59) return null;
  const ms = Date.UTC(y, mo - 1, d, h, mi, s);
  const back = new Date(ms);
  if (back.getUTCFullYear() !== y || back.getUTCMonth() !== mo - 1 || back.getUTCDate() !== d) return null;
  let offset = null;
  if (typeof value.local === 'string') {
    const o = OFFSET_RE.exec(value.local);
    if (o) {
      offset = o[1] === 'Z' ? 0
        : (o[1][0] === '+' ? 1 : -1) * (Number(o[1].slice(1, 3)) * 60 + Number(o[1].slice(4, 6)));
    }
  }
  return { t: ms / 1000, offset };
}

// ---- trimming the API's answers (pure) -----------------------------------------

const STATUS = Object.freeze({
  Unknown: 'unknown', Expected: 'scheduled', CheckIn: 'check_in', Boarding: 'boarding', GateClosed: 'gate_closed',
  Departed: 'departed', EnRoute: 'en_route', Approaching: 'approaching', Delayed: 'delayed', Arrived: 'arrived',
  Canceled: 'cancelled', CanceledUncertain: 'maybe_cancelled', Diverted: 'diverted',
});
const SHARE = Object.freeze({ IsOperator: 'operator', IsCodeshared: 'marketing' });

const isObj = v => !!v && typeof v === 'object' && !Array.isArray(v);
const str = (v, max = 80) => (typeof v === 'string' && v.trim() !== '' ? v.trim().slice(0, max) : null);
// Only the keys that hold something.
const clean = o => Object.fromEntries(Object.entries(o).filter(([, v]) => v !== null && v !== undefined && v !== ''
  && !(isObj(v) && Object.keys(v).length === 0)));

function end(mv, isTo, askedFrom = null) {
  const a = isObj(mv.airport) ? mv.airport : {};
  const sched = parseTime(mv.scheduledTime);
  const rev = parseTime(mv.revisedTime);
  const iata = str(a.iata, 3), icao = str(a.icao, 4);
  const e = {
    iata, icao,
    name: str(a.shortName) || str(a.name), city: str(a.municipalityName),
    tz: str(a.timeZone, 64),
    offset: sched ? sched.offset : null, sched: sched ? sched.t : null, revised: rev ? rev.t : null,
    terminal: str(mv.terminal, 12), gate: str(mv.gate, 12), belt: isTo ? str(mv.baggageBelt, 12) : null,
    live: Array.isArray(mv.quality) && mv.quality.includes('Live'),
  };
  if (askedFrom && !iata && !icao) e[askedFrom.length === 3 ? 'iata' : 'icao'] = askedFrom;
  return clean(e);
}

// Never the aircraft's address, the airport's position or anything else no
// screen shows: nothing of AeroDataBox may pick or place an aircraft on the map.
function leg(c, askedFrom = null) {
  const ac = isObj(c.aircraft) ? c.aircraft : {};
  const al = isObj(c.airline) ? c.airline : {};
  return clean({
    number: str(c.number, 12), callsign: str(c.callSign, 12),
    airline: clean({ name: str(al.name), iata: str(al.iata, 3), icao: str(al.icao, 4) }),
    codeshare: SHARE[c.codeshareStatus] || 'unknown',
    status: STATUS[c.status] || 'unknown',
    from: end(isObj(c.departure) ? c.departure : {}, false, askedFrom),
    to: end(isObj(c.arrival) ? c.arrival : {}, true),
    aircraft: clean({ model: str(ac.model) }),
  });
}

// How full a leg is: its values, counted to the leaves.
const leaves = o => (isObj(o) ? Object.values(o).reduce((n, v) => n + leaves(v), 0) : 1);
const dupKey = l => JSON.stringify([l.number ?? null, (l.from && (l.from.iata || l.from.icao)) ?? null, (l.from && l.from.sched) ?? null]);

/** Legs with the same number, origin and scheduled departure are one: the fuller is kept (the first of two equally full). Sorted by scheduled departure, a leg without one last. */
export function dedupeLegs(legs) {
  const out = [];
  const at = new Map();
  for (const l of legs) {
    const k = dupKey(l);
    if (!at.has(k)) { at.set(k, out.length); out.push(l); }
    else if (leaves(l) > leaves(out[at.get(k)])) out[at.get(k)] = l;
  }
  const s = l => (l.from && typeof l.from.sched === 'number' ? l.from.sched : null);
  return out.map((l, i) => [l, i]).sort(([a, i], [b, j]) => {
    const x = s(a), y = s(b);
    if (x === null && y === null) return i - j;
    if (x === null) return 1;
    if (y === null) return -1;
    return x - y || i - j;
  }).map(([l]) => l);
}

/**
 * A number search's answer (an array of FlightContract) as the app gets it:
 * the legs with exactly the keys of docs/flight-lookups.md, duplicates
 * removed. Never `reg`, `location`, `flightPlan`, `runway` or an image.
 * @returns {object[]} legs
 */
export function trimFind(upstream) {
  if (!Array.isArray(upstream)) return [];
  return dedupeLegs(upstream.filter(isObj).map(c => leg(c)));
}

/** Every row of a departures board that has an arrival airport, trimmed. */
export function boardRows(upstream, from = null) {
  const rows = isObj(upstream) && Array.isArray(upstream.departures) ? upstream.departures : [];
  return dedupeLegs(rows.filter(c => isObj(c) && isObj(c.arrival) && isObj(c.arrival.airport)
    && Object.keys(c.arrival.airport).length > 0).map(c => leg(c, from)));
}

const boundFor = (row, to) => !!row.to && (row.to.iata === to || row.to.icao === to);

/**
 * A departures board: the rows bound for `to`, sorted by scheduled
 * departure, at most 60. `from` fills a row's origin when the
 * board leaves it out.
 * @returns {object[]} flights
 */
export function trimBoard(upstream, to, from = null) {
  return boardRows(upstream, from).filter(r => boundFor(r, to)).slice(0, ROUTE_MAX_FLIGHTS);
}

/** The stretch of time a board covered, in Unix seconds, and its airport's zone when the board names it. */
export function boardWindow(upstream, date, part, fetchedAt) {
  const rows = isObj(upstream) && Array.isArray(upstream.departures) ? upstream.departures.filter(isObj) : [];
  const dep = c => (isObj(c.departure) ? c.departure : {});
  const tzRow = rows.find(c => isObj(dep(c).airport) && str(dep(c).airport.timeZone, 64));
  const tz = tzRow ? str(dep(tzRow).airport.timeZone, 64) : null;
  if (part === 'rest') return clean({ from: fetchedAt - 7200, to: fetchedAt + 36000, tz });
  const first = rows.length ? parseTime(dep(rows[0]).scheduledTime) : null;
  if (!first || first.offset === null) return null;
  const day0 = dayIndexOf(date) * 86400 - first.offset * 60;
  const start = day0 + (part === 'early' ? 0 : 12 * 3600);
  return clean({ from: start, to: start + 11 * 3600 + 59 * 60, tz });
}

/** The days in a window a number flies, sorted, once each. */
export function trimDays(upstream) {
  if (!Array.isArray(upstream)) return [];
  return [...new Set(upstream.filter(d => typeof d === 'string' && dayIndexOf(d) !== null))].sort();
}

// A notice that came with the data is passed on as it was (terms 5.2).
function noticeOf(upstream) {
  const pick = o => (isObj(o) ? str(o.attribution, 300) || str(o.copyright, 300) || str(o.notice, 300) : null);
  if (Array.isArray(upstream)) return upstream.map(pick).find(Boolean) || null;
  return pick(upstream);
}

// ---- cycles, stops, tags (pure) ------------------------------------------------

const daysInMonth = (y, m) => new Date(Date.UTC(y, m + 1, 0)).getUTCDate();
const cycleStart = (y, m, cycleDay) => {
  const yy = y + Math.floor(m / 12), mm = ((m % 12) + 12) % 12;
  return Date.UTC(yy, mm, Math.min(cycleDay, daysInMonth(yy, mm))) / 1000;
};

/** The billing cycle's first day ("YYYY-MM-DD") holding `now`, the next cycle's first day, and days left (today counted). */
export function cycleOf(now, cycleDay) {
  const day = Math.min(31, Math.max(1, Math.trunc(Number(cycleDay)) || 1));
  const d = new Date(now * 1000);
  const y = d.getUTCFullYear(), m = d.getUTCMonth();
  let start = cycleStart(y, m, day), next = cycleStart(y, m + 1, day);
  if (now < start) { next = start; start = cycleStart(y, m - 1, day); }
  return {
    cycle: dateOf(start / 86400), next: dateOf(next / 86400), nextAt: next,
    daysLeft: Math.max(1, Math.ceil((next - now) / 86400)),
  };
}

/**
 * Whether this question may still cause an upstream call at this level of use.
 * `near`: a number search, or the days a number flies, for a day from two
 * days ago to tomorrow (UTC). Route search is never near.
 * @returns {null | 'quota' | 'near_only'}  null: allowed
 */
export function stopFor(ask, used, cap, near) {
  if (!(cap > 0)) return 'quota';
  const share = used / cap;
  if (share >= STOPS.all) return 'quota';
  if (share >= STOPS.near) return ask !== 'route' && near ? null : 'near_only';
  if (share >= STOPS.route) return ask === 'route' ? 'quota' : null;
  return null;
}

// The most units the cycle may reach with this call, by the stop that applies to it.
const stopLimit = (ask, cap, near) => Math.floor(cap * (ask === 'route' ? STOPS.route : near ? STOPS.all : STOPS.near));

const hex = bytes => [...new Uint8Array(bytes)].map(b => b.toString(16).padStart(2, '0')).join('');

/** A day share's tag: HMAC-SHA-256(tagKey, 'adb-v1:' + kind + ':' + day + ':' + id), 16 hex characters. */
export async function tagOf(env, kind, day, id) {
  const k = keyOf(env);
  if (!k) return null;
  // tagKey = SHA-256('stratoscan-flight-tags:' + key), worked out in memory, never stored.
  const tagKey = await crypto.subtle.digest('SHA-256', new TextEncoder().encode('stratoscan-flight-tags:' + k));
  const hmac = await crypto.subtle.importKey('raw', tagKey, { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const sig = await crypto.subtle.sign('HMAC', hmac, new TextEncoder().encode(`adb-v1:${kind}:${day}:${id}`));
  return hex(sig).slice(0, 16);
}

// ---- the daily cleanup --------------------------------------------------------

// The first day of the month thirteen months before `now`: every cycle
// that started since is kept.
function thirteenCyclesAgo(now) {
  const d = new Date(now * 1000);
  const m = d.getUTCFullYear() * 12 + d.getUTCMonth() - 13;
  return `${Math.floor(m / 12)}-${String((m % 12) + 1).padStart(2, '0')}-01`;
}

/** Run by cleanup() as its own batch, so a failure elsewhere cannot roll these back. Counters only. */
export function flightCleanupStatements(db, now) {
  return [
    db.prepare('DELETE FROM flight_spend WHERE day < ?').bind(budgetDay(now)),
    db.prepare('DELETE FROM flight_usage WHERE cycle < ?').bind(thirteenCyclesAgo(now)),
  ];
}

// ---- the database's counters ------------------------------------------------------

// Takes `n` of a day share; false (and nothing written) when it would pass `limit`.
async function takeShare(db, tag, day, n, limit) {
  if (!tag || n > limit) return false;
  const row = await db.prepare(
    `INSERT INTO flight_spend (tag, day, n) SELECT ?1, ?2, ?3 WHERE ?3 <= ?4
     ON CONFLICT(tag, day) DO UPDATE SET n = n + ?3 WHERE flight_spend.n + ?3 <= ?4
     RETURNING n`
  ).bind(tag, day, n, limit).first();
  return !!row;
}

// Reserves the cycle's units for one call; false (and nothing written) past `limit`.
async function reserveUnits(db, cycle, units, limit, now) {
  const row = await db.prepare(
    `INSERT INTO flight_usage (cycle, units, calls, refused, hold_until, remaining, updated)
       SELECT ?1, ?2, 1, 0, 0, NULL, ?4 WHERE ?2 <= ?3
     ON CONFLICT(cycle) DO UPDATE SET units = units + ?2, calls = calls + 1, updated = ?4
       WHERE flight_usage.units + ?2 <= ?3
     RETURNING units`
  ).bind(cycle, units, limit, now).first();
  return !!row;
}

const usageRow = async (db, cycle) => db.prepare('SELECT * FROM flight_usage WHERE cycle = ?').bind(cycle).first();

const touchUsage = (db, cycle, now) => db.prepare(
  `INSERT INTO flight_usage (cycle, units, calls, refused, hold_until, remaining, updated) VALUES (?1, 0, 0, 0, 0, NULL, ?2)
   ON CONFLICT(cycle) DO NOTHING`
).bind(cycle, now).run();

async function countRefused(db, cycle, now) {
  await touchUsage(db, cycle, now);
  await db.prepare('UPDATE flight_usage SET refused = refused + 1, updated = ? WHERE cycle = ?').bind(now, cycle).run();
}

async function setHold(db, cycle, until, now) {
  memory.hold = Math.max(memory.hold, until);
  await touchUsage(db, cycle, now);
  await db.prepare('UPDATE flight_usage SET hold_until = MAX(hold_until, ?), updated = ? WHERE cycle = ?').bind(until, now, cycle).run();
}

// ---- the routes -----------------------------------------------------------------

export function flightRoutes({ json, signedJson, nowS, esc, ago }) {
  const refusal = (status, reason, extra = {}, retryAfter = null) => {
    const r = json(status, { error: WORDS[reason], reason, ...extra });
    if (retryAfter != null) r.headers.set('Retry-After', String(Math.max(0, Math.round(retryAfter))));
    return r;
  };

  const sourceOf = notice => (notice ? { ...SOURCE, notice } : { ...SOURCE });

  // ---- the gate (docs/flight-lookups.md, "Who may ask") ----

  // True only for one of the maintainer's own phones: marked "Mine" on
  // /fleet (owner_phones), still paired with a radar, and not a radar's key.
  // Nothing else is read: no switch anywhere opens this to another phone.
  async function isOwnersPhone(env, phone) {
    const now = Date.now();
    // Only a refusal is remembered; a yes is read again on every request.
    const memo = memory.gate.get(phone);
    if (memo && memo.until > now) return false;
    const row = await env.DB.prepare(
      `SELECT 1 AS ok FROM owner_phones o
         JOIN pairings p ON p.phone = o.phone
        WHERE o.phone = ?1
          AND p.unit <> ?1
          AND NOT EXISTS (SELECT 1 FROM units x WHERE x.id = ?1)
        LIMIT 1`
    ).bind(phone).first();
    if (row) { memory.gate.delete(phone); return true; }
    if (memory.gate.size > 1000) memory.gate.clear();
    memory.gate.set(phone, { until: now + GATE_MEMO_MS });
    return false;
  }

  // ---- what the phone asked, checked ----

  // A question in its checked form, or a refusal. Only the eight keys are read.
  function question(payload, now, s) {
    const bad = () => ({ refused: refusal(400, 'bad_request') });
    const ask = payload.ask;
    const forWatch = payload.for === 'watch';
    if (ask === 'status') return { q: { ask } };
    if (ask === 'find' || ask === 'days') {
      const by = ask === 'days' ? 'number' : payload.by === undefined ? 'number' : payload.by;
      if (by !== 'number' && by !== 'callsign') return bad();
      if (ask === 'days' && payload.by !== undefined && payload.by !== 'number') return bad();
      const n = checkNumber(payload.number, by);
      if (!n) return bad();
      const d = checkDate(payload.date, now, s.daysAhead);
      if (d.reason === 'bad_request') return bad();
      if (d.reason) return { refused: refusal(400, 'out_of_range', { daysAhead: s.daysAhead }) };
      const day = dayIndexOf(d.date);
      if (ask === 'find') {
        return { q: {
          ask, by, number: n.number, date: d.date, day, forWatch, kind: 'find', units: UNITS.find,
          path: `/flights/${by}/${encodeURIComponent(n.number)}/${d.date}?dateLocalRole=Both&withAircraftImage=false&withLocation=false&withFlightPlan=false`,
        } };
      }
      const a = dateOf(day - 3), b = dateOf(day + 3);
      return { q: {
        ask, number: n.number, date: d.date, day, forWatch, kind: 'days', units: UNITS.days,
        path: `/flights/number/${encodeURIComponent(n.number)}/dates/${a}/${b}`,
      } };
    }
    if (ask === 'route') {
      const from = checkAirport(payload.from), to = checkAirport(payload.to);
      if (!from || !to || from.code === to.code) return bad();
      const part = payload.part;
      const board = '?direction=Departure&withLeg=true&withCodeshared=false&withCargo=false&withPrivate=false&withCancelled=true&withLocation=false';
      if (part === 'rest') {
        if (payload.date !== undefined && payload.date !== null) return bad();
        return { q: {
          ask, from: from.code, to: to.code, part, forWatch, kind: 'board', units: UNITS.board,
          path: `/flights/airports/${from.kind}/${from.code}${board.replace('?', '?offsetMinutes=-120&durationMinutes=720&')}`,
        } };
      }
      if (part !== 'early' && part !== 'late') return bad();
      const d = checkDate(payload.date, now, s.daysAhead);
      if (d.reason === 'bad_request') return bad();
      if (d.reason) return { refused: refusal(400, 'out_of_range', { daysAhead: s.daysAhead }) };
      const [t0, t1] = part === 'early' ? ['T00:00', 'T11:59'] : ['T12:00', 'T23:59'];
      return { q: {
        ask, from: from.code, to: to.code, part, date: d.date, day: dayIndexOf(d.date), forWatch, kind: 'board', units: UNITS.board,
        path: `/flights/airports/${from.kind}/${from.code}/${d.date}${t0}/${d.date}${t1}${board}`,
      } };
    }
    return bad();
  }

  // Near enough to look up past the 80% stop: a day from two days ago to
  // tomorrow (UTC). Route search is never near.
  function isNear(q, now) {
    if (q.ask === 'route') return false;
    const today = budgetDay(now);
    return q.day >= today - 2 && q.day <= today + 1;
  }

  // ---- calling AeroDataBox ----

  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

  async function pace(s) {
    const gap = flightsTune.minGapMs ?? 1000 / s.ratePerS;
    const wait = memory.lastCall + gap - clock();
    memory.lastCall = Math.max(clock(), memory.lastCall + gap);
    if (wait > 0) await sleep(Math.min(wait, 2000));
  }

  // One call, and its body, within the timeout. Never throws.
  async function callUpstream(env, path, maxBytes) {
    const headers = {
      'User-Agent': USER_AGENT, 'Accept': 'application/json',
      'X-RapidAPI-Key': keyOf(env), 'X-RapidAPI-Host': GATEWAY.host,
    };
    let timer;
    const timeout = new Promise(resolve => { timer = setTimeout(() => resolve({ failed: true }), flightsTune.fetchTimeoutMs); });
    const work = (async () => {
      try {
        // Never followed elsewhere: a redirect would take the key with it.
        // Never put in Cloudflare's cache either (cacheTtl -1): the answer
        // lives only in this request.
        const res = await fetchOf(env)(GATEWAY.base + path, {
          headers, redirect: 'manual', cache: 'no-store', cf: { cacheTtl: -1, cacheEverything: false },
          signal: AbortSignal.timeout(flightsTune.fetchTimeoutMs),
        });
        const out = { status: res.status, headers: res.headers };
        if (res.status === 200) {
          const bytes = await readCapped(res, maxBytes);
          if (bytes === null) {
            if (res.body && !res.bodyUsed) { try { await res.body.cancel(); } catch { /* gone */ } }
            return { ...out, tooLong: true };
          }
          out.text = new TextDecoder().decode(bytes);
        } else {
          // Only a short refusal is read, to tell a used-up quota from a rate limit.
          const bytes = await readCapped(res, 4096).catch(() => null);
          out.text = bytes ? new TextDecoder().decode(bytes) : '';
          if (!bytes && res.body) { try { await res.body.cancel(); } catch { /* gone */ } }
        }
        return out;
      } catch {
        return { failed: true };
      }
    })();
    const r = await Promise.race([work, timeout]);
    clearTimeout(timer);
    return r;
  }

  // What the gateway's own counts say, after any answer: only ever a higher count.
  async function noteCounts(db, s, cycle, kind, headers, now) {
    const remaining = Number.parseInt(headers.get(flightsTune.remainingHeader) ?? '', 10);
    const used = Number.parseInt(headers.get(flightsTune.usedHeader) ?? '', 10);
    if (Number.isFinite(used) && used > UNITS[kind]) {
      await db.prepare('UPDATE flight_usage SET units = units + ?, updated = ? WHERE cycle = ?')
        .bind(used - UNITS[kind], now, cycle).run();
    }
    if (Number.isFinite(remaining) && remaining >= 0) {
      // Takes the provider's count when it says more was used; never less.
      await db.prepare('UPDATE flight_usage SET remaining = ?1, units = MAX(units, ?2 - ?1), updated = ?3 WHERE cycle = ?4')
        .bind(remaining, s.cap, now, cycle).run();
    }
  }

  // The trimmed answer the phone gets, built from AeroDataBox's answer and
  // then dropped: nothing of it is written anywhere.
  function reply(q, up, now) {
    const notice = up === null ? null : noticeOf(up);
    const out = { source: sourceOf(notice), ask: q.ask, fetched: now, stale: false };
    if (q.ask === 'find') out.legs = up === null ? [] : trimFind(up);
    else if (q.ask === 'days') out.days = up === null ? [] : trimDays(up);
    else {
      out.part = q.part;
      if (up !== null) {
        const w = boardWindow(up, q.date, q.part, now);
        if (w) out.window = w;
      }
      out.flights = up === null ? [] : trimBoard(up, q.to, q.from);
    }
    return json(200, out);
  }

  // One upstream call for `q`, passed through. Returns the answer or a refusal.
  async function askOnce(env, s, q, cyc, now) {
    const db = env.DB;
    await pace(s);
    const r = await callUpstream(env, q.path, BOARD_MAX_BYTES);
    if (r.failed) {
      console.warn('flights: upstream failed');
      memory.lastProblem = 'no answer';
      await setHold(db, cyc.cycle, now + flightsTune.failHoldS, now);
      return refusal(503, 'busy', {}, flightsTune.failHoldS);
    }
    await noteCounts(db, s, cyc.cycle, q.kind, r.headers, now);
    if (r.tooLong) return refusal(503, 'too_long');
    if (r.status === 204) return reply(q, null, now);
    if (r.status === 200) {
      let up;
      try { up = JSON.parse(r.text); } catch {
        console.warn('flights: upstream failed');
        memory.lastProblem = 'an answer that did not parse';
        await setHold(db, cyc.cycle, now + flightsTune.failHoldS, now);
        return refusal(503, 'busy', {}, flightsTune.failHoldS);
      }
      return reply(q, up, now);
    }
    if (r.status === 400) return refusal(400, 'bad_request');
    if (r.status === 451) return refusal(400, 'not_available');
    console.warn('flights: upstream refused');
    if (r.status === 401 || r.status === 403) {
      memory.lastProblem = 'key refused';
      await setHold(db, cyc.cycle, now + flightsTune.keyHoldS, now);
      return refusal(503, 'busy', {}, flightsTune.keyHoldS);
    }
    if (r.status === 429 && /quota/i.test(r.text || '')) {
      memory.lastProblem = 'the provider said the quota is used';
      await db.prepare('UPDATE flight_usage SET units = MAX(units, ?), updated = ? WHERE cycle = ?').bind(s.cap, now, cyc.cycle).run();
      return refusal(503, 'quota', { resumes: cyc.next }, Math.min(3600, cyc.nextAt - now));
    }
    if (r.status === 429) {
      const said = Number.parseInt(r.headers.get('Retry-After') ?? '', 10);
      const hold = Math.min(flightsTune.rateHoldMaxS, Math.max(flightsTune.rateHoldMinS, Number.isFinite(said) ? said : 0));
      memory.lastProblem = 'rate limited';
      await setHold(db, cyc.cycle, now + hold, now);
      return refusal(503, 'busy', {}, hold);
    }
    memory.lastProblem = 'the service failed';
    await setHold(db, cyc.cycle, now + flightsTune.failHoldS, now);
    return refusal(503, 'busy', {}, flightsTune.failHoldS);
  }

  // ---- one question ----

  async function answer(env, s, q, phone) {
    const db = env.DB;
    const now = nowS();
    const day = budgetDay(now);
    const cyc = cycleOf(now, s.cycleDay);
    const resets = nextMidnight(now);

    if (q.ask === 'status') {
      const u = await usageRow(db, cyc.cycle);
      const used = u ? u.units : 0;
      return json(200, {
        ask: 'status', enabled: true,
        route: stopFor('route', used, s.cap, false) === null,
        near_only: used / s.cap >= STOPS.near,
        daysAhead: s.daysAhead, source: sourceOf(null),
      });
    }

    // The phone's asks today, and its searches.
    const asked = await takeShare(db, await tagOf(env, 'asks', day, phone), day, 1, SHARES.phoneAsks)
      && (q.forWatch || await takeShare(db, await tagOf(env, 'searches', day, phone), day, 1, SHARES.phoneSearches));
    if (!asked) return refusal(429, 'phone_day', { resets }, resets - now);

    const u = await usageRow(db, cyc.cycle);
    const hold = Math.max(memory.hold, u ? u.hold_until : 0);
    if (hold > now) return refusal(503, 'busy', {}, hold - now);

    const used = u ? u.units : 0;
    const near = isNear(q, now);
    const stopRefusal = reason => refusal(503, reason, { resumes: cyc.next }, Math.min(3600, cyc.nextAt - now));
    const stop = stopFor(q.ask, used, s.cap, near);
    if (stop) {
      await countRefused(db, cyc.cycle, now);
      return stopRefusal(stop);
    }

    // The day shares for units, then the cycle's units.
    const n = q.units;
    if (!(await takeShare(db, await tagOf(env, 'units', day, phone), day, n, SHARES.phoneUnits))) {
      await countRefused(db, cyc.cycle, now);
      return refusal(429, 'phone_day', { resets }, resets - now);
    }
    const paceLine = Math.floor(Math.max(SHARES.paceFloor, (2 * (STOPS.all * s.cap - used)) / cyc.daysLeft));
    if (!(await takeShare(db, await tagOf(env, 'all', day, ''), day, n, paceLine))) {
      await countRefused(db, cyc.cycle, now);
      return refusal(503, 'quota', { resumes: dateOf(day + 1) }, Math.min(3600, resets - now));
    }
    if (!(await reserveUnits(db, cyc.cycle, n, stopLimit(q.ask, s.cap, near), now))) {
      await countRefused(db, cyc.cycle, now);
      const after = await usageRow(db, cyc.cycle);
      return stopRefusal(stopFor(q.ask, (after ? after.units : used) + n, s.cap, near) || 'quota');
    }
    return askOnce(env, s, q, cyc, now);
  }

  async function flights(request, env) {
    const s = settings(env);
    let gate = null;
    const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (body, who) => {
      if (!configured(env)) return refusal(503, 'unconfigured', {}, 3600);
      if (!(await isOwnersPhone(env, who.unit))) return refusal(403, 'not_enabled');
      const checked = question(body, nowS(), s);
      if (checked.refused) return checked.refused;
      gate = { q: checked.q };
      return null;
    });
    if (error) return error;
    if (!gate || !payload) return refusal(503, 'unconfigured', {}, 3600);
    return answer(env, s, gate.q, auth.unit);
  }

  // ---- the maintainer's /fleet: what is spent, and who gets it ----

  const pct = (n, cap) => (cap > 0 ? `${Math.round((100 * n) / cap)}%` : '—');

  // A failed query (the counter tables not made yet: the Worker deployed
  // before the migration) costs this section, never the whole /fleet page.
  async function fleetSection(env) {
    try {
      return await fleetSectionBody(env);
    } catch {
      console.warn('flights: fleet section failed');
      return `<h2>Flight times (AeroDataBox)</h2>
<p>The flight counters could not be read: run migrations/2026-12-19-flight-lookups.sql (docs/flight-lookups.md).</p>`;
    }
  }

  async function fleetSectionBody(env) {
    const db = env.DB;
    const now = nowS();
    const s = settings(env);
    const cyc = cycleOf(now, s.cycleDay);
    const u = await usageRow(db, cyc.cycle);
    const hold = Math.max(memory.hold, u ? u.hold_until : 0);
    const state = !keyOf(env) ? 'Off: no key is set, and every phone is told so (it adds flights as before).'
      : s.gateway !== GATEWAY.name ? 'Off: ADB_GATEWAY may only be rapidapi (API.Market is for businesses only).'
        : s.cap <= 0 ? 'Off: ADB_MONTHLY_UNITS is 0.'
          : 'On.';
    const used = u ? u.units : 0;
    const usage = `<p>This cycle (from ${esc(cyc.cycle)}, ${esc(cyc.daysLeft)} days left): ${esc(used)} of ${esc(s.cap)} units used (${esc(pct(used, s.cap))}),
${esc(u ? u.calls : 0)} calls, ${esc(u ? u.refused : 0)} refused by the guard.
Stops at ${esc(Math.floor(s.cap * STOPS.route))} (no route search), ${esc(Math.floor(s.cap * STOPS.near))} (near flights only) and ${esc(Math.floor(s.cap * STOPS.all))} units (nothing).
${u && Number.isInteger(u.remaining) && u.remaining >= 0 ? `The provider last said ${esc(u.remaining)} units remain.` : ''}
${hold > now ? `Calls held for ${esc(ago(hold - now).replace(' ago', ''))}${memory.lastProblem ? ` (${esc(memory.lastProblem)})` : ''}.` : ''}</p>
<p>Nothing AeroDataBox sends is kept here: each answer is passed to the phone and forgotten. Only these counts are kept.</p>`;

    const { results: mine } = await db.prepare(
      `SELECT o.phone, (SELECT name FROM pairings p WHERE p.phone = o.phone ORDER BY created LIMIT 1) AS name,
              EXISTS (SELECT 1 FROM pairings p WHERE p.phone = o.phone AND p.unit <> o.phone) AS paired
         FROM owner_phones o WHERE o.phone NOT IN (SELECT id FROM units) ORDER BY o.added LIMIT 50`
    ).all();
    const rows = (mine || []).map(p => `<li>${esc(p.name || 'a phone')} (yours): ${p.paired ? 'gets flight times' : 'not paired with a radar, so none'}</li>`).join('');
    return `<h2>Flight times (AeroDataBox)</h2>
<p>Key set: ${keyOf(env) ? 'yes' : 'no'}. ${esc(state)}</p>
${usage}
<p>Only your own phones get flight times: those marked Mine under "Your phones" above, while paired with a radar. Every other phone is refused, and there is no switch for it here. Opening flight times to anyone else needs AeroDataBox's written permission and a change to the code.</p>
<ul>${rows || '<li>No phone is marked as yours yet.</li>'}</ul>`;
  }

  return {
    async route(request, env, pathname, m) {
      if (pathname === '/v1/flights') return m === 'POST' ? flights(request, env) : null;
      return null;
    },
    fleetSection,
  };
}
