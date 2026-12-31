// Daily write budgets: a small one for new keys, per address (security
// review 2026-11-03, SR-04; the 2026-11-04 re-review), and a wide one for
// everything else, per key and per address (2026-12-28).
//
// The per-minute limits stop bursts, but not a day: 60 writes a minute from
// one address is 86,400 a day, and the free plan allows 100,000 rows written
// a day for everyone. Anyone can mint keys, so what a new key may write is
// also counted per address for the whole UTC day, in D1 (a minute is all
// Cloudflare's rate-limit bindings can count).
//
// The small budget is for keys not yet settled. Settled (`settledUnit`,
// `settledPhone`) is a radar with two days of reports, or a radar or phone
// with a pairing more than a day old. A real setup (a few reports, a few
// pairing codes, a pairing, a registration) uses a small part of it.
// Settled proves only that a key is not brand new, so what settled keys
// write is counted too, in SETTLED_BUDGET.
//
// What is stored: a 16-hex-digit fingerprint of the address's /64 (IPv4:
// the address), mixed with the day, so one day's rows say nothing about
// another's; for IPv6 the same for its /48; and in the wide budget the same
// for the signing key. The cleanup deletes the rows once their day is over.
// Never the address itself.
import { sha256Hex } from './auth.js';
import { clientIp, addressKey, netBlock, isV6 } from './ratelimit.js';
import { MEMBER_MIN_AGE_S, MEMBER_MIN_REPORTS, YOUNG_PAIRING_S } from './limits.js';

// Per UTC day. README.md, "D1 quota arithmetic", says what these come to in
// rows of the 100,000 a day.
export const NEW_KEY_BUDGET = { addr: 250, net: 1000 };

const fingerprint = async (kind, key, day) =>
  (await sha256Hex(new TextEncoder().encode(`stratoscan-budget-v1:${day}:${kind}:${key}`))).slice(0, 16);

export const budgetDay = now => Math.floor(now / 86400);

// What a request that only deletes (a list or a location taken back, an
// unpairing) may use beyond each of the budgets here, as a part of them: a day
// that is used up must not keep what somebody wants gone. It counts like any
// other, and is let through only for a row that is there, which was paid for.
export const DELETE_ROOM = 0.1;

// Spends `weight` of the caller's budget. False (and nothing written) when
// it would go over; true otherwise, and always without an address (tests,
// local development). `room`: DELETE_ROOM, for a request that only deletes.
export async function spend(env, request, now, weight = 1, room = 0) {
  const ip = clientIp(request);
  const addr = addressKey(ip) || ip;
  if (!addr || weight <= 0) return true;
  const day = budgetDay(now);
  const rows = [[await fingerprint('a', addr, day), NEW_KEY_BUDGET.addr]];
  if (isV6(ip)) rows.push([await fingerprint('n', netBlock(ip), day), NEW_KEY_BUDGET.net]);
  const db = env.DB;
  for (const [tag, cap] of rows) {
    const row = await db.prepare('SELECT n FROM write_budget WHERE tag = ?').bind(tag).first();
    if ((row ? row.n : 0) + weight > cap * (1 + room)) return false;
  }
  await db.batch(rows.map(([tag]) => db.prepare(
    'INSERT INTO write_budget (tag, day, n) VALUES (?1, ?2, ?3) ON CONFLICT(tag) DO UPDATE SET n = n + ?3'
  ).bind(tag, day, weight)));
  return true;
}

// Everything the budget above does not count: what settled keys write, and
// the few signed changes that cost a new key nothing. Per UTC day, for one
// signing key, one address (or IPv6 /64) and one IPv6 /48.
//
// What a day of real use comes to: a radar sends 4 reports, one box key and
// its alerts, allowed here at some 100 for a busy day; at EVENTS_PER_HOUR
// all day long it is 2,885, and 3,749 with three phones, one on each
// approach distance: 60 events more an hour for each distance, 4,320 a day,
// at two rows and so 0.2 each (864). `key` takes that with room for chance
// (below), and `addr` still has room for its phones' 150 when one radar uses
// all of `key`. More phones count for more: alertWeight. A phone leaves its
// location when it moves about 500 m, allowed here at some 50 a day for each
// radar, and sends little else. So five busy radars and fifteen phones
// behind one address come to about 1,300, and twenty busy radars to 2,100.
//
// Counted by sampling, so that counting costs next to nothing: one change in
// `step`, picked at random, adds `step`. The count is right on average (give
// or take about 200 at 4,000: keep that much and more between a real day and
// its limit), and no caller can tell which one is picked. Tests lower them.
export const SETTLED_BUDGET = { key: 4300, addr: 4500, net: 8000, step: 10 };

// Counts `weight` changes by `id`. False (and nothing written) when that
// would go over any of the three. The key's holds without an address too.
// `room` as above.
export async function spendSettled(env, request, id, now, weight = 1, room = 0) {
  const ip = clientIp(request), addr = addressKey(ip) || ip, day = budgetDay(now);
  const rows = [[await fingerprint('settled-k', id, day), SETTLED_BUDGET.key]];
  if (addr) rows.push([await fingerprint('settled-a', addr, day), SETTLED_BUDGET.addr]);
  if (isV6(ip)) rows.push([await fingerprint('settled-n', netBlock(ip), day), SETTLED_BUDGET.net]);
  const db = env.DB;
  const { results } = await db.prepare(
    `SELECT tag, n FROM write_budget WHERE tag IN (${rows.map(() => '?').join(', ')})`
  ).bind(...rows.map(([tag]) => tag)).all();
  const used = new Map(results.map(r => [r.tag, r.n]));
  if (rows.some(([tag, cap]) => (used.get(tag) || 0) + weight > cap * (1 + room))) return false;
  const { step } = SETTLED_BUDGET;
  const add = weight >= step ? weight : Math.random() * step < weight ? step : 0;
  if (add) {
    await db.batch(rows.map(([tag]) => db.prepare(
      'INSERT INTO write_budget (tag, day, n) VALUES (?1, ?2, ?3) ON CONFLICT(tag) DO UPDATE SET n = n + ?3'
    ).bind(tag, day, add)));
  }
  return true;
}

// What a batch of alerts counts as: one each, or one for every three phones
// it goes to if that is more (twice that for two or more alerts), since each
// phone's rows are written as well. `farRows` are the rows that approaches by
// a distance (#307) write (farRows below): not being stored, they cost far
// less than an alert, so ten rows count as one.
export const alertWeight = (alerts, phones, farRows = 0) => Math.max(alerts, Math.ceil(Math.min(alerts, 2) * phones / 3)) + farRows / 10;

// The rows approaches by a distance write, given how many phones each goes
// to: the radar's own and each phone's, and for a new key the two counts in
// `spend`, which are not sampled. As if each came in a request of its own;
// several in one write fewer.
export const farRows = (phones, settled) => phones.reduce((sum, n) => sum + (settled ? 1 : 3) + n, 0);

// What a phone's new name counts as: one more for every five of its pairings
// it is written to. A name it already has writes nothing.
export const renameWeight = renamed => 1 + Math.floor(renamed / 5);

// Fetches of the network's aircraft that keys outside the shared cache's
// membership may cause, per UTC day (aircraft.js, 2026-12-11): a new radar,
// or a phone with no radar. The source allows 300,000 a month for everyone,
// so `all` of them together may use about half of it; `addr` is one address
// or /64, `net` one IPv6 /48, and neither can use up `all` by itself.
//
// Each is [at once, by the day's end]: what may be used grows evenly through
// the day, so a burst leaves the rest of the day something. A new radar asks
// for its ring about 60 times an hour, which `addr` always leaves room for.
//
// Counted in the same table with the same kind of fingerprints, and only
// when something is really fetched, so this is at most 15,000 rows written a
// day. Tests lower them.
export const FETCH_BUDGET = { addr: [500, 1500], net: [1000, 2000], all: [2500, 5000] };

// The day's counters for one more such fetch, to hand to countFetch; null
// when one of them is used up for now. Writes nothing.
export async function aircraftBudgetLeft(env, request, now) {
  const ip = clientIp(request), addr = addressKey(ip) || ip, day = budgetDay(now);
  const gone = now / 86400 - day;
  const cap = ([first, last]) => first + (last - first) * gone;
  const rows = [[await fingerprint('fetch-all', '', day), cap(FETCH_BUDGET.all)]];
  if (addr) rows.push([await fingerprint('fetch-a', addr, day), cap(FETCH_BUDGET.addr)]);
  if (isV6(ip)) rows.push([await fingerprint('fetch-n', netBlock(ip), day), cap(FETCH_BUDGET.net)]);
  const { results } = await env.DB.prepare(
    `SELECT tag, n FROM write_budget WHERE tag IN (${rows.map(() => '?').join(', ')})`
  ).bind(...rows.map(([tag]) => tag)).all();
  const used = new Map(results.map(r => [r.tag, r.n]));
  if (rows.some(([tag, most]) => (used.get(tag) || 0) + 1 > most)) return null;
  return { day, tags: rows.map(([tag]) => tag) };
}

export const countFetch = (env, { day, tags }) => env.DB.batch(tags.map(tag => env.DB.prepare(
  'INSERT INTO write_budget (tag, day, n) VALUES (?1, ?2, 1) ON CONFLICT(tag) DO UPDATE SET n = n + 1'
).bind(tag, day)));

// Searches for one aircraft (GET /v1/net/find, aircraft.js; #219) that cause
// an upstream fetch, on top of the budgets above: `key` an hour for one
// signing key, `addr` a UTC day for one IPv4 address or IPv6 /64, and
// `member` times both for members. Keys are free to mint, so the address's
// day is the bound that holds. A search answered from the 20 s copy is free
// and not counted. This bounds only fetching searches: following an aircraft
// once found uses the shared area copies (/v1/net/aircraft), which these
// budgets do not count. Counted in the same table with the same kind of
// fingerprints, never what was searched. Tests lower them.
export const FIND_BUDGET = { key: 60, addr: 300, member: 2 };

// The counters for one more fetching search, to hand to countFetch, or
// { full: 'hour' | 'day' } when one is used up. Writes nothing.
export async function findBudgetLeft(env, request, id, member, now) {
  const ip = clientIp(request), addr = addressKey(ip) || ip, day = budgetDay(now);
  const times = member ? FIND_BUDGET.member : 1;
  const rows = [[await fingerprint('find-k', id, `${day}:${Math.floor(now / 3600)}`), FIND_BUDGET.key * times, 'hour']];
  if (addr) rows.push([await fingerprint('find-a', addr, day), FIND_BUDGET.addr * times, 'day']);
  const { results } = await env.DB.prepare(
    `SELECT tag, n FROM write_budget WHERE tag IN (${rows.map(() => '?').join(', ')})`
  ).bind(...rows.map(([tag]) => tag)).all();
  const used = new Map(results.map(r => [r.tag, r.n]));
  const over = rows.find(([tag, most]) => (used.get(tag) || 0) + 1 > most);
  return over ? { full: over[2] } : { day, tags: rows.map(([tag]) => tag) };
}

// Members' fetches per UTC day, a radar and its phones counted together
// (2026-12-11: one settled key asking for new places all day could use up
// everyone's month). A radar's ring is about 1,400 a day, and a wide view (9
// discs a minute) left open all day about 7,000, because after `slow` a wide
// view takes copies up to two minutes old. `ahead` is the limit while the
// month's use runs ahead of the month; the last `ring` of either are kept
// from wide views, so that they never stop their own radar's ring.
// Counted in memory and the data center's cache (aircraft.js), and here only
// every `step`: 14 rows written a day for a ring, about 100 at most.
export const MEMBER_BUDGET = { day: 10000, slow: 2000, ahead: 2000, ring: 1500, step: 100 };

export const memberTag = (unit, day) => fingerprint('fetch-m', unit, day);

export async function memberFetches(env, tag) {
  const row = await env.DB.prepare('SELECT n FROM write_budget WHERE tag = ?').bind(tag).first();
  return row ? row.n : 0;
}

// Adds to the count and returns the new total, other data centers' included.
export const addMemberFetches = async (env, tag, day, n) => (await env.DB.prepare(
  `INSERT INTO write_budget (tag, day, n) VALUES (?1, ?2, ?3)
   ON CONFLICT(tag) DO UPDATE SET n = n + ?3 RETURNING n`
).bind(tag, day, n).first()).n;

// A radar with two days of reports (as the shared cache counts them), or
// with a pairing more than a day old. A radar whose health reports are off
// has no reports, so it settles through its first pairing.
export const settledUnit = async (db, unit, now) => !!(await db.prepare(
  `SELECT 1 AS x FROM units WHERE id = ?1 AND first_seen <= ?2 AND reports >= ?3
   UNION ALL SELECT 1 FROM pairings WHERE unit = ?1 AND created <= ?4 LIMIT 1`
).bind(unit, now - MEMBER_MIN_AGE_S, MEMBER_MIN_REPORTS, now - YOUNG_PAIRING_S).first());

// A phone with a pairing more than a day old.
export const settledPhone = async (db, phone, now) => !!(await db.prepare(
  'SELECT 1 AS x FROM pairings WHERE phone = ? AND created <= ? LIMIT 1'
).bind(phone, now - YOUNG_PAIRING_S).first());

// The same test as SQL, for the pairing offer of unit `o.unit`: ?1 is
// now - MEMBER_MIN_AGE_S, ?2 MEMBER_MIN_REPORTS, ?3 now - YOUNG_PAIRING_S.
export const SETTLED_OFFER_SQL = `(EXISTS (SELECT 1 FROM units u WHERE u.id = o.unit AND u.first_seen <= ?1 AND u.reports >= ?2)
  OR EXISTS (SELECT 1 FROM pairings x WHERE x.unit = o.unit AND x.created <= ?3))`;
export const settledOfferArgs = now => [now - MEMBER_MIN_AGE_S, MEMBER_MIN_REPORTS, now - YOUNG_PAIRING_S];
