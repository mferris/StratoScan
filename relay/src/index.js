// StratoScan relay (Cloudflare Worker + D1). See docs/ROADMAP.md.
//
// POST /v1/heartbeat   signed by a unit; records its health (never a location)
// POST /v1/events      signed by a unit; moments for its paired phones (never a location)
//
// Pairing (roadmap 2.3), units signing with X-FR-Unit:
// POST /v1/unit/pairing          offer a one-time secret's hash (shown on screen as a QR code)
// POST /v1/unit/pairing/cancel   withdraw it
// GET  /v1/unit/phones           the phones paired with this unit, and any open offer
// POST /v1/unit/unpair           remove one phone, or all
// ...and phones signing with X-FR-Phone:
// POST /v1/pair                  present a unit's secret; become paired with it
// GET  /v1/phone/units           the units this phone is paired with
// POST /v1/phone/unpair          leave a unit
// POST /v1/phone/register        this phone's push token and which alerts it wants (2.1)
// POST /v1/phone/kinds           which alerts it wants, with or without a push token
// POST /v1/phone/name            what its radars call it
// POST /v1/phone/test            send this phone a test notification
// POST /v1/phone/activity        the token of a Live Activity the phone started (to end it later)
// POST /v1/phone/watches         its sealed watch list for one radar (#156; watches.js; off unless WATCH_ALERTS is set)
// POST /v1/phone/watches/status  what is held for it, and alerts it may have missed
// GET  /v1/unit/watches          signed by a unit; the sealed lists left for it
// POST /v1/unit/watch-alert      signed by a unit; one sealed alert for one phone
// POST /v1/unit/shown            signed by a unit; the flights added at its own screen, sealed to one phone (#212)
// POST /v1/routes      signed by any unit or phone; callsigns in, routes out (#118; routes.js)
// GET  /v1/net/aircraft   signed by any unit or phone; the network's aircraft near a rounded place (aircraft.js)
// GET  /v1/net/find       signed by any unit or phone; one aircraft by registration or address, anywhere (aircraft.js)
// GET  /v1/net/turbulence signed by any unit or phone; where turbulence is forecast, the same answer for all (turbulence.js)
// POST /v1/unit/tailnet          a managed radar's one-time Tailscale key (#48; tailnet.js)
// POST /v1/flights     signed by one of the maintainer's own phones; flight times and search, passed through (flights.js)
// GET  /fleet          the maintainer's view of every unit (HTTP Basic auth)
// GET  /fleet.json     the same, as JSON
// POST /fleet/name     name a unit ("Attic radar")
// POST /fleet/tailnet/* approve a managed radar's public address, forget one, mark a phone yours (tailnet.js)
// GET  /health         liveness
//
// A unit that cannot reach this keeps working exactly as before: the radar
// never depends on it.

import { verifyRequest, sha256Hex, b64urlDecode, headerError, readCapped, MAX_SKEW_S } from './auth.js';
import { allow, clientIp, netBlock, addressKey, isV6 } from './ratelimit.js';
import { spend, spendSettled, DELETE_ROOM, alertWeight, farRows, renameWeight, settledUnit, settledPhone, SETTLED_OFFER_SQL, settledOfferArgs } from './budget.js';
import { cleanup } from './cleanup.js';
// Only `default` may be exported from this file: the Workers runtime treats
// every named export of the main module as an entrypoint and refuses to
// start on anything else. Shared constants and helpers live in limits.js.
import {
  MAX_BODY, MIN_INTERVAL_S, MAX_UNITS, HISTORY_PER_UNIT, assess,
  ACTIVE_UNIT_S, YOUNG_UNIT_S, HISTORY_YOUNG, cleanHeartbeat, HEARTBEAT_STORED_MAX,
  MAX_EVENTS_PER_REQUEST, EVENTS_PER_HOUR, EVENTS_PER_UNIT, EVENT_RETENTION_S, cleanEvent, isRetiredEvent,
  PAIRING_TTL_S, MAX_PHONES_PER_UNIT, MAX_UNITS_PER_PHONE, cleanPhoneName,
  MAX_OFFERS_PER_NET, MAX_OPEN_OFFERS, YOUNG_PAIRING_S, YOUNG_PAIRING_URGENT_PER_HOUR,
  PUSHES_PER_HOUR, PUSHES_PER_HOUR_HARD, PUSHES_PER_BATCH, cleanKinds,
  LOCATION_TTL_S, LOCATION_MIN_GAP_S, LOCATION_BLOB_MAX, BOX_KEY_CONTEXT, NEARBY_KINDS,
  approachMiles, wantsAnything, itsRule, takesRadarApproach, DISTANCE_EVENTS_PER_HOUR, DISTANCE_COUNT,
} from './limits.js';
import * as apns from './apns.js';
import { fleetRoutes } from './fleets.js';
import { netRoutes, withCacheBase } from './netcache.js';
// Routes from VRS standing data (#118): callsigns in, routes out; only the
// relay fetches the files.
import { vrsRoutes } from './routes.js';
// The network's aircraft from FlyItalyADSB (2026-12-11), which only the relay asks.
import { aircraftRoutes } from './aircraft.js';
import { turbulenceRoutes } from './turbulence.js';
import { tailnetRoutes } from './tailnet.js';
import { flightRoutes } from './flights.js';
import { quietAlerts } from './quiet.js';
import { watchRoutes, forgetUnpairedWatches, cleanupWatches, WATCH_CRON } from './watches.js';

const nowS = () => Math.floor(Date.now() / 1000);

function json(status, obj) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' },
  });
}

const readBody = (request, max = MAX_BODY) => readCapped(request, max);

// After a signature verifies, and before anything is written (SR-04): the
// signing key's own limit.
const tooMany = () => json(429, { error: 'too many requests; try again in a minute' });
const keyAllowed = (env, id) => allow(env, 'key', id);
// A day's budget is used up (budget.js): a new key's for its address, or the
// wide one for this key or its address.
const overBudget = () => json(429, { error: 'Too many changes today from this device or network. Try again tomorrow.' });

const carriesLocation = text => /"(lat|lon|latitude|longitude)"\s*:/i.test(text);

async function heartbeat(request, env) {
  const early = headerError(request, nowS());
  if (early) return json(401, { error: early });
  const body = await readBody(request);
  if (!body) return json(413, { error: 'too large' });
  const auth = await verifyRequest(request, body, nowS());
  if (auth.error) return json(401, { error: auth.error });
  if (!(await keyAllowed(env, auth.unit))) return tooMany();

  let payload;
  try {
    payload = JSON.parse(new TextDecoder().decode(body));
  } catch {
    return json(400, { error: 'not json' });
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    return json(400, { error: 'expected an object' });
  }
  // A location has no business here. Refuse rather than silently store one
  // if a future client bug ever included it.
  if (carriesLocation(JSON.stringify(payload))) return json(400, { error: 'location fields are not accepted' });
  // Only the fields the fleet pages read, bounded (SR-05, SR-20).
  const text = JSON.stringify(cleanHeartbeat(payload));
  if (text.length > HEARTBEAT_STORED_MAX) return json(413, { error: 'too large' });

  const db = env.DB;
  const seen = nowS();
  const existing = await db.prepare('SELECT last_ts, first_seen FROM units WHERE id = ?').bind(auth.unit).first();
  if (existing) {
    if (auth.ts <= existing.last_ts) return json(409, { error: 'replayed or out of order' });
    if (auth.ts - existing.last_ts < MIN_INTERVAL_S) return json(429, { error: 'too frequent' });
  } else {
    // Only units heard from lately count (SR-03): keys minted once and
    // abandoned stop holding places after ACTIVE_UNIT_S.
    const { n } = await db.prepare('SELECT COUNT(*) AS n FROM units WHERE last_seen > ?').bind(seen - ACTIVE_UNIT_S).first();
    if (n >= MAX_UNITS) return json(503, { error: 'fleet full' });
  }
  // A new radar's reports count toward its address's daily budget (SR-04),
  // a settled one's toward the wide one.
  if (!(await ((await settledUnit(db, auth.unit, seen)) ? spendSettled(env, request, auth.unit, seen) : spend(env, request, seen)))) return overBudget();

  const version = typeof payload.version === 'string' ? payload.version.slice(0, 32) : null;
  // A new unit keeps a few reports, an established one a month's (SR-05).
  const keep = existing && existing.first_seen <= seen - YOUNG_UNIT_S ? HISTORY_PER_UNIT : HISTORY_YOUNG;
  await db.batch([
    db.prepare(
      `INSERT INTO units (id, first_seen, last_seen, last_ts, version, payload, reports)
       VALUES (?1, ?2, ?2, ?3, ?4, ?5, 1)
       ON CONFLICT(id) DO UPDATE SET last_seen = ?2, last_ts = ?3, version = ?4, payload = ?5, reports = reports + 1`
    ).bind(auth.unit, seen, auth.ts, version, text),
    db.prepare('INSERT INTO heartbeats (unit, ts, payload) VALUES (?, ?, ?)').bind(auth.unit, auth.ts, text),
    db.prepare(
      `DELETE FROM heartbeats WHERE unit = ?1 AND ts NOT IN
         (SELECT ts FROM heartbeats WHERE unit = ?1 ORDER BY ts DESC LIMIT ?2)`
    ).bind(auth.unit, keep),
  ]);
  return json(200, { ok: true });
}

// Events are delivered to the unit's paired phones (roadmap 2.1) and kept
// only EVENT_RETENTION_S: "a helicopter passed within 2 miles" says roughly
// where a unit is, to anyone who reads it.
async function events(request, env, ctx) {
  const early = headerError(request, nowS());
  if (early) return json(401, { error: early });
  const body = await readBody(request);
  if (!body) return json(413, { error: 'too large' });
  const auth = await verifyRequest(request, body, nowS());
  if (auth.error) return json(401, { error: auth.error });
  if (!(await keyAllowed(env, auth.unit))) return tooMany();

  let payload;
  try {
    payload = JSON.parse(new TextDecoder().decode(body));
  } catch {
    return json(400, { error: 'not json' });
  }
  if (carriesLocation(JSON.stringify(payload))) return json(400, { error: 'location fields are not accepted' });
  const list = payload && Array.isArray(payload.events) ? payload.events : null;
  if (!list || list.length === 0 || list.length > MAX_EVENTS_PER_REQUEST) {
    return json(400, { error: `expected 1-${MAX_EVENTS_PER_REQUEST} events` });
  }
  const clean = list.map(e => (isRetiredEvent(e) ? undefined : cleanEvent(e, auth.ts)));
  const bad = clean.indexOf(null);
  if (bad !== -1) return json(400, { error: 'bad event', index: bad });
  // An old radar's events of a retired kind (#132) are dropped, not refused.
  let kept = clean.filter(Boolean);
  if (kept.length === 0) return json(200, { ok: true, stored: 0, phones: await phoneCount(env.DB, auth.unit) });

  const db = env.DB;
  // Nobody to deliver to: store nothing, and say so. The unit turns its
  // events off when it hears this, so an unpaired unit stops sending.
  const phones = await phoneCount(db, auth.unit);
  if (phones === 0) return json(200, { ok: true, stored: 0, phones: 0 });

  // The radar runs a rule for each distance its phones chose (#307). An
  // approach by a rule no phone here goes by is dropped the same way.
  let miles = [];                                       // of each phone that takes them
  if (kept.some(e => e.within_mi !== undefined)) {
    miles = (await pairedKinds(db, auth.unit)).filter(p => takesRadarApproach(p.kinds)).map(p => approachMiles(p.kinds));
    kept = kept.filter(e => e.within_mi === undefined || miles.some(mi => itsRule(e, mi)));
    if (kept.length === 0) return json(200, { ok: true, stored: 0, phones });
  }

  const state = await db.prepare('SELECT * FROM event_senders WHERE unit = ?').bind(auth.unit).first();
  if (state) {
    if (auth.ts <= state.last_ts) return json(409, { error: 'replayed or out of order' });
  } else {
    const { n } = await db.prepare('SELECT COUNT(*) AS n FROM event_senders WHERE last_ts > ?')
      .bind(nowS() - ACTIVE_UNIT_S).first();
    if (n >= MAX_UNITS) return json(503, { error: 'fleet full' });
  }
  let start = state ? state.window_start : auth.ts;
  let count = state ? Math.floor(state.window_count) : 0;
  let farCount = state ? Math.round((state.window_count % 1) * DISTANCE_COUNT) : 0;
  if (auth.ts - start >= 3600) { start = auth.ts; count = farCount = 0; }
  const lasting = kept.filter(e => !e.within_mi);       // those by a distance are delivered, not kept
  if (count + lasting.length > EVENTS_PER_HOUR) return json(429, { error: 'too many events' });
  // Those by a distance never use the ordinary room. Past their own they are
  // dropped, not refused: a refusal would hold back the alerts sent with them.
  const room = DISTANCE_EVENTS_PER_HOUR * new Set(miles.filter(Boolean)).size - farCount;
  const far = kept.filter(e => e.within_mi).slice(0, Math.max(0, room));
  kept = kept.filter(e => !e.within_mi || far.includes(e));
  if (kept.length === 0) return json(200, { ok: true, stored: 0, phones });
  // A new radar's events count toward its address's daily budget, one each
  // (SR-04), a settled one's toward the wide one. Those by a distance count
  // for the rows they write.
  const settled = await settledUnit(db, auth.unit, nowS());
  const rows = farRows(far.map(e => miles.filter(mi => itsRule(e, mi)).length), settled);
  if (!(await (settled ? spendSettled(env, request, auth.unit, nowS(), alertWeight(lasting.length, phones, rows))
    : spend(env, request, nowS(), alertWeight(lasting.length, 0, rows))))) return overBudget();

  const received = nowS();
  await db.batch([
    db.prepare(
      `INSERT INTO event_senders (unit, last_ts, window_start, window_count) VALUES (?1, ?2, ?3, ?4)
       ON CONFLICT(unit) DO UPDATE SET last_ts = ?2, window_start = ?3, window_count = ?4`
    ).bind(auth.unit, auth.ts, start, count + lasting.length + (farCount + far.length) / DISTANCE_COUNT),
    ...lasting.map(e => db.prepare('INSERT INTO events (unit, ts, received, kind, payload) VALUES (?, ?, ?, ?, ?)')
      .bind(auth.unit, e.ts, received, e.kind, JSON.stringify(e))),
    db.prepare('DELETE FROM events WHERE unit = ? AND received < ?').bind(auth.unit, received - EVENT_RETENTION_S),
    db.prepare(
      `DELETE FROM events WHERE unit = ?1 AND rowid NOT IN
         (SELECT rowid FROM events WHERE unit = ?1 ORDER BY received DESC, rowid DESC LIMIT ?2)`
    ).bind(auth.unit, EVENTS_PER_UNIT),
  ]);
  // Delivery must never hold up, or fail, the unit's request.
  const delivery = deliver(env, auth.unit, kept).catch(() => {});
  if (ctx && ctx.waitUntil) ctx.waitUntil(delivery); else await delivery;
  return json(200, { ok: true, stored: lasting.length, phones });
}

// ---- push delivery (roadmap 2.1) --------------------------------------------

async function deliver(env, unit, evs) {
  if (!apns.configured(env)) return;
  const db = env.DB;
  const { results } = await db.prepare(
    `SELECT p.*, x.created AS paired_at, x.urgent_start AS urgent_start, x.urgent_count AS urgent_count
       FROM pairings x JOIN phones p ON p.id = x.phone
      WHERE x.unit = ? AND p.token IS NOT NULL`
  ).bind(unit).all();
  // Most important first, so a busy batch never crowds out an emergency.
  const rank = e => (e.kind === 'emergency' ? 0 : e.kind === 'test' ? 1 : 2);
  const ordered = [...evs].sort((a, b) => rank(a) - rank(b));
  // Every phone at once, and the whole delivery within its time (#86,
  // 2026-10-26): one phone after another, a phone whose pushes Apple sat on
  // held back the alerts of every phone after it, and could use up the time
  // Cloudflare allows before the later phones were reached at all.
  const deadline = Date.now() + apns.tune.deliveryMs;
  await Promise.allSettled((results || []).map(phone => deliverTo(env, unit, phone, ordered, deadline)));
}

async function deliverTo(env, unit, phone, ordered, deadline) {
  const db = env.DB;
  let wants = [];
  try { wants = JSON.parse(phone.kinds); } catch { /* none */ }
  // Approaches start and end Live Activities, handled apart from alerts. An
  // approach to a phone's own location (roadmap 2.7) goes to that phone only.
  // A phone near its radar can get both for the same aircraft (the radar's
  // approach and its own); one countdown per aircraft is enough, and the one
  // about where the phone is wins, in one batch or a later one (#307).
  // A phone whose nearby alerts are about where it is alone gets no
  // countdown for its radar either (2026-12-20): far from the radar, "Where
  // I am" still brought the radar's countdowns.
  const aboutRadar = wants.includes('near_radar') || !wants.includes('near_me');
  const aboutMe = wants.includes('near_me');
  const miles = approachMiles(wants);
  const takesRadar = takesRadarApproach(wants), takesMine = wants.includes('approach_me');
  const seenHex = new Set();
  const approaches = ordered.filter(x => x.phone).concat(ordered.filter(x => !x.phone)).filter(x => {
    if (x.kind !== 'approach' && x.kind !== 'approach_end') return false;
    if (x.phone && x.phone !== phone.id) return false;
    const [takes, takesOther] = x.phone ? [takesMine, takesRadar] : [takesRadar, takesMine];
    if (x.kind === 'approach' && !(takes && (x.phone || itsRule(x, miles)))) return false;
    // The end of an approach to the one place is not that of a countdown to
    // the other (#307). A phone that now takes neither gets any end.
    if (x.kind === 'approach_end' && !takes && takesOther) return false;
    const k = x.kind + ':' + x.hex;
    if (seenHex.has(k)) return false;
    seenHex.add(k);
    return true;
  });
  // Nearby alerts by where the owner wants them about (#44): the radar's
  // (no phone named), this phone's own (named), or both -- once each per
  // aircraft. A phone that hasn't chosen gets the radar's, as before.
  const seenNearby = new Set();
  const mine = ordered.filter(e => {
    if (e.kind === 'approach' || e.kind === 'approach_end') return false;
    // A radar's test goes to any phone that takes alerts, whatever kinds;
    // one that asked for nothing gets nothing, a test included.
    if (e.kind === 'test') return wantsAnything(wants);
    if (!wants.includes(e.kind)) return false;
    // Emergencies follow the place too (2026-12-20): the radar's go to a
    // phone that wants alerts about it; one sent to a phone, which the radar
    // does only while that phone is within its reach, goes to it alone if it
    // wants alerts about where it is. So "Where I am" is silent far away.
    if (!NEARBY_KINDS.includes(e.kind) && e.kind !== 'emergency') return !e.phone;
    if (e.phone ? (e.phone !== phone.id || !aboutMe) : !aboutRadar) return false;
    const k = e.kind + ':' + e.hex;
    if (seenNearby.has(k)) return false;
    seenNearby.add(k);
    return true;
  });
  if (!approaches.length && !mine.length) return;       // nothing for this phone, nothing to write
  // Live Activities and alerts go side by side (#86): a countdown push Apple
  // sits on no longer holds back this phone's emergency. Each push takes its
  // place in the hourly allowance before it waits, so the count stays right,
  // and the row is written back once both are done.
  // A pairing less than a day old (SR-03) gets its radar's emergencies and
  // tests only within a small allowance of its own, counted for that
  // pairing alone (another radar's pushes to the same phone don't use it up).
  const young = !(phone.paired_at <= nowS() - YOUNG_PAIRING_S);
  const urgentCap = young ? { start: phone.urgent_start || 0, count: phone.urgent_count || 0, used: false } : true;
  await Promise.allSettled([
    (async () => {
      for (const e of approaches.slice(0, 2)) await liveActivity(env, phone, unit, e, takesRadar && takesMine, deadline);
    })(),
    (async () => {
      let dead = false;
      for (const e of mine.slice(0, PUSHES_PER_BATCH)) {
        const r = await pushTo(env, phone, apns.notificationFor(e, unit), e.kind === 'emergency' || e.kind === 'test' ? urgentCap : false, deadline);
        if (r.dead) { dead = true; break; }
      }
      const rest = mine.length - PUSHES_PER_BATCH;
      if (!dead && rest > 0) {
        await pushTo(env, phone, apns.summaryFor(rest, unit), false, deadline);
      }
    })(),
  ]);
  // One write per phone per request: the free plan also caps D1 queries.
  await savePhone(db, phone);
  if (young && urgentCap.used) {
    await db.prepare('UPDATE pairings SET urgent_start = ?, urgent_count = ? WHERE unit = ? AND phone = ?')
      .bind(urgentCap.start, urgentCap.count, unit, phone.id).run();
  }
}

// Writes back a phone's push count, and forgets its token if Apple called it
// dead -- that token only (SR-21): a phone that registered a new one while
// this delivery was under way keeps it. With no push counted there is
// nothing to write.
const savePhone = async (db, phone) => phone.counted && (phone.dead
  ? db.prepare('UPDATE phones SET window_start = ?, window_count = ?, token = CASE WHEN token = ? THEN NULL ELSE token END WHERE id = ?')
    .bind(phone.window_start, phone.window_count, phone.token, phone.id)
  : db.prepare('UPDATE phones SET window_start = ?, window_count = ? WHERE id = ?')
    .bind(phone.window_start, phone.window_count, phone.id)).run();

// Whether the aircraft is still on its way to where this phone is, by the
// last its radar said of that: then the countdown the phone has is that one.
async function comingToPhone(db, unit, phone, hex, now) {
  const row = await db.prepare(
    `SELECT kind, payload FROM events
      WHERE unit = ?1 AND received > ?2 AND kind IN ('approach', 'approach_end')
        AND json_extract(payload, '$.hex') = ?3 AND json_extract(payload, '$.phone') = ?4
      ORDER BY received DESC, rowid DESC LIMIT 1`
  ).bind(unit, now - 900, hex, phone).first();
  if (!row || row.kind !== 'approach') return false;
  const e = JSON.parse(row.payload);
  return now < e.ts + e.eta_s + 120;                    // an end that never came holds up nothing for long
}

// `both`: this phone takes approaches to its radar and to itself.
async function liveActivity(env, phone, unit, e, both, deadline) {
  const db = env.DB, now = nowS();
  // The radar's approach leaves a countdown to the phone itself alone, both
  // its start and its end (#307).
  if (both && !e.phone && await comingToPhone(db, unit, phone.id, e.hex, now)) return;
  if (e.kind === 'approach') {
    const la = await db.prepare('SELECT start_token FROM live_activity_phones WHERE phone = ?').bind(phone.id).first();
    if (!la) return;                                    // this phone cannot start one (older iOS, or not allowed)
    // One countdown per aircraft (#307): the radar's other rule can come a
    // request later. The phone's own takes over from the radar's.
    const running = await db.prepare('SELECT token FROM live_activities WHERE phone = ? AND hex = ? AND created > ?')
      .bind(phone.id, e.hex, now - 900).first();
    if (running && !e.phone) return;
    // An end kept from before belongs to a pass this phone had no countdown
    // for; it would end this one as soon as the phone reports it.
    await db.prepare('DELETE FROM live_activity_ends WHERE phone = ? AND hex = ?').bind(phone.id, e.hex).run();
    const r = await pushTo(env, phone, apns.approachStart(e, unit, la.start_token, now), false, deadline);
    if (r.dead) await db.prepare('DELETE FROM live_activity_phones WHERE phone = ?').bind(phone.id).run();
    if (r.ok && running) {
      await pushTo(env, phone, apns.approachEnd(e, running.token, now, 0), true, deadline);
      // by its token: the phone may have reported the new one already
      await db.prepare('DELETE FROM live_activities WHERE phone = ? AND hex = ? AND token = ?').bind(phone.id, e.hex, running.token).run();
    }
    return;
  }
  // approach_end: only if the phone told us about the activity it started.
  const act = await db.prepare('SELECT token FROM live_activities WHERE phone = ? AND hex = ?').bind(phone.id, e.hex).first();
  if (!act) {
    // Not reported yet: remember the end, and send it when the token arrives.
    const had = await db.prepare('SELECT 1 FROM live_activity_phones WHERE phone = ?').bind(phone.id).first();
    if (had) {
      await db.prepare(
        `INSERT INTO live_activity_ends (phone, hex, at) VALUES (?1, ?2, ?3)
         ON CONFLICT(phone, hex) DO UPDATE SET at = ?3`
      ).bind(phone.id, e.hex, now).run();
    }
    return;
  }
  await pushTo(env, phone, apns.approachEnd(e, act.token, now), true, deadline);
  await db.prepare('DELETE FROM live_activities WHERE phone = ? AND hex = ?').bind(phone.id, e.hex).run();
}

// One push to one phone, within its hourly allowance. Updates the in-memory
// row only; the caller writes it back. Marks a token Apple calls dead.
// With its delivery's time all but gone (#86), nothing is sent or counted.
// `exempt`: true goes past the ordinary cap up to the hard one; an object
// is a young pairing's own hourly allowance ({ start, count }, SR-03), also
// within the hard cap.
async function pushTo(env, phone, notification, exempt, deadline = Infinity) {
  const now = nowS();
  const timeoutMs = Math.min(apns.tune.sendMs, deadline - Date.now());
  if (timeoutMs < apns.tune.sendMs / 10) return { ok: false, reason: 'out of time' };
  if (now - phone.window_start >= 3600) { phone.window_start = now; phone.window_count = 0; }
  const own = exempt && typeof exempt === 'object' ? exempt : null;
  if (own && now - own.start >= 3600) { own.start = now; own.count = 0; }
  const cap = own || exempt ? PUSHES_PER_HOUR_HARD : PUSHES_PER_HOUR;
  if (phone.window_count >= cap) return { ok: false, reason: 'rate limited' };
  if (own && own.count >= YOUNG_PAIRING_URGENT_PER_HOUR) return { ok: false, reason: 'rate limited' };
  if (own) { own.count += 1; own.used = true; }
  phone.window_count += 1;
  phone.counted = true;                                 // savePhone has something to write
  const r = await apns.send(env, phone, notification, now, env.APNS_FETCH || fetch, timeoutMs);
  // A dead Live Activity token says nothing about the phone's alert token.
  if (r.dead && !notification.token) phone.dead = true;
  return r;
}

// Forget push details of phones no longer paired with anything, then what
// watch alerts (#156) held for a pairing that is gone.
async function forgetUnpairedPhones(db) {
  await db.batch(unpairedPhoneStatements(db));
  await forgetUnpairedWatches(db);
}

const unpairedPhoneStatements = db => [
  db.prepare('DELETE FROM phones WHERE id NOT IN (SELECT phone FROM pairings)'),
  db.prepare('DELETE FROM live_activity_phones WHERE phone NOT IN (SELECT phone FROM pairings)'),
  db.prepare('DELETE FROM live_activities WHERE phone NOT IN (SELECT phone FROM pairings)'),
  db.prepare('DELETE FROM live_activity_ends WHERE phone NOT IN (SELECT phone FROM pairings)'),
  db.prepare(`DELETE FROM phone_locations WHERE NOT EXISTS
    (SELECT 1 FROM pairings p WHERE p.phone = phone_locations.phone AND p.unit = phone_locations.unit)`),
];

function registerRefusal(payload) {
  const token = payload.token;
  if (typeof token !== 'string' || !/^[0-9a-f]{64,200}$/.test(token)) return json(400, { error: 'expected a hex device token' });
  if (!['sandbox', 'production'].includes(payload.env)) return json(400, { error: "env must be 'sandbox' or 'production'" });
  if (!cleanKinds(payload.kinds)) return json(400, { error: 'unknown alert kind' });
  const la = payload.la_start_token;
  if (la !== undefined && la !== null && (typeof la !== 'string' || !/^[0-9a-f]{64,400}$/.test(la))) {
    return json(400, { error: 'expected a hex push-to-start token' });
  }
  return null;
}

// Refuses a phone paired with nothing, and notes what writing `name` to its
// pairings counts as (budget.js).
async function pairedFor(db, auth, name) {
  const { n, renamed } = await db.prepare(
    'SELECT COUNT(*) AS n, COALESCE(SUM(name IS NULL OR name != ?2), 0) AS renamed FROM pairings WHERE phone = ?1'
  ).bind(auth.unit, name || '').first();
  auth.cost = name ? renameWeight(renamed) : 1;
  return n ? null : json(403, { error: 'pair with a radar first' });
}

async function phoneRegister(request, env) {
  const db = env.DB;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    const bad = registerRefusal(p);
    if (bad) return bad;
    // Only a phone that is paired with something has any business here,
    // which bounds this table by the pairings table.
    return pairedFor(db, a, cleanPhoneName(p.name));
  }, phoneBudget);
  if (error) return error;
  const token = payload.token;
  const kinds = cleanKinds(payload.kinds);
  // A countdown is started only for a phone that wants approaches: its
  // start token is kept for nothing else, so a phone that wants none has
  // none here, whatever it sent.
  const la = wantsApproach(kinds) ? payload.la_start_token : null;
  // What its radars call this phone. iOS gives every app the same device
  // name, "iPhone", so a radar with two phones listed two the same; the app
  // now sends the model, or a name its owner typed, at pairing and here, so
  // a phone paired before that is renamed without pairing again
  // (2026-11-15). Only this phone's own pairings, and only a real change.
  const name = cleanPhoneName(payload.name);
  await db.batch([
    ...(name ? [db.prepare('UPDATE pairings SET name = ?1 WHERE phone = ?2 AND (name IS NULL OR name != ?1)').bind(name, auth.unit)] : []),
    db.prepare(
      `INSERT INTO phones (id, token, env, kinds, updated) VALUES (?1, ?2, ?3, ?4, ?5)
       ON CONFLICT(id) DO UPDATE SET token = ?2, env = ?3, kinds = ?4, updated = ?5`
    ).bind(auth.unit, token, payload.env, JSON.stringify(kinds), nowS()),
    la ? db.prepare(
      `INSERT INTO live_activity_phones (phone, start_token, updated) VALUES (?1, ?2, ?3)
       ON CONFLICT(phone) DO UPDATE SET start_token = ?2, updated = ?3`
    ).bind(auth.unit, la, nowS())
       : db.prepare('DELETE FROM live_activity_phones WHERE phone = ?').bind(auth.unit),
  ]);
  return json(200, { ok: true, kinds, push: apns.configured(env) });
}

// A paired phone's name, for one that has no push token to register with
// (notifications off): its own pairings only, as phoneRegister does.
async function phoneName(request, env) {
  const db = env.DB;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    if (!cleanPhoneName(p.name)) return json(400, { error: 'expected a name' });
    return pairedFor(db, a, cleanPhoneName(p.name));
  }, phoneBudget);
  if (error) return error;
  const name = cleanPhoneName(payload.name);
  await db.prepare('UPDATE pairings SET name = ?1 WHERE phone = ?2 AND (name IS NULL OR name != ?1)').bind(name, auth.unit).run();
  return json(200, { ok: true, name });
}

const wantsApproach = kinds => kinds.includes('approach') || kinds.includes('approach_me');

// Which alerts a paired phone wants, on its own. A phone with notifications
// turned off in iOS has no push token, so it could never register, and
// switching an alert off in the app changed nothing here: approach
// countdowns, which iOS allows separately from notifications, kept coming
// (2026-11-17). The list must be sent, and an empty one means "send this
// phone nothing". Only an existing row's list changes: no row is made, and
// its token and environment are left alone.
async function phoneKinds(request, env) {
  const db = env.DB;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    if (!Array.isArray(p.kinds) || !cleanKinds(p.kinds)) return json(400, { error: 'unknown alert kind' });
    const paired = await db.prepare('SELECT 1 FROM pairings WHERE phone = ?').bind(a.unit).first();
    return paired ? null : json(403, { error: 'pair with a radar first' });
  }, phoneBudget);
  if (error) return error;
  const kinds = cleanKinds(payload.kinds);
  const row = await db.prepare('UPDATE phones SET kinds = ?1, updated = ?2 WHERE id = ?3 RETURNING token')
    .bind(JSON.stringify(kinds), nowS(), auth.unit).first();
  if (!wantsApproach(kinds)) await db.prepare('DELETE FROM live_activity_phones WHERE phone = ?').bind(auth.unit).run();
  // Registered means there is a token to push to: a row whose token Apple
  // called dead is not, and the app offers no test for it.
  return json(200, { ok: true, kinds, registered: !!(row && row.token) });
}

// The phone reports the update token of a Live Activity it just started, so
// the relay can end it after the aircraft has passed.
async function phoneActivity(request, env, ctx) {
  const db = env.DB;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async ({ unit, hex, token }, a) => {
    if (!isId(unit) || typeof hex !== 'string' || !/^[0-9a-f]{6}$/.test(hex)
        || typeof token !== 'string' || !/^[0-9a-f]{64,400}$/.test(token)) {
      return json(400, { error: 'expected unit, hex and a hex token' });
    }
    return (await paired(db, unit, a.unit)) ? null : json(403, { error: 'not paired with that radar' });
  }, phoneBudget);
  if (error) return error;
  const { unit, hex, token } = payload;
  const now = nowS();
  // Did the approach already end before this report? Then end it now.
  const ended = await db.prepare('SELECT 1 FROM live_activity_ends WHERE phone = ? AND hex = ? AND at > ?')
    .bind(auth.unit, hex, now - 900).first();
  if (ended && apns.configured(env)) {
    const phone = await db.prepare('SELECT * FROM phones WHERE id = ?').bind(auth.unit).first();
    if (phone) {
      // Sent after the reply, as events' pushes are (#86, 2026-10-26): the
      // phone's report never waits on Apple.
      const ending = (async () => {
        await pushTo(env, phone, apns.approachEnd({ hex }, token, now), true);
        await db.prepare('UPDATE phones SET window_start = ?, window_count = ? WHERE id = ?')
          .bind(phone.window_start, phone.window_count, phone.id).run();
      })().catch(() => {});
      if (ctx && ctx.waitUntil) ctx.waitUntil(ending); else await ending;
    }
    await db.batch([
      db.prepare('DELETE FROM live_activity_ends WHERE phone = ? AND hex = ?').bind(auth.unit, hex),
      db.prepare('DELETE FROM live_activity_ends WHERE at < ?').bind(now - 900),
    ]);
    return json(200, { ok: true, ended: true });
  }
  await db.batch([
    db.prepare(
      `INSERT INTO live_activities (phone, unit, hex, token, created) VALUES (?1, ?2, ?3, ?4, ?5)
       ON CONFLICT(phone, hex) DO UPDATE SET unit = ?2, token = ?4, created = ?5`
    ).bind(auth.unit, unit, hex, token, now),
    // An activity lasts minutes; anything older is stale.
    db.prepare('DELETE FROM live_activities WHERE created < ?').bind(now - 3600),
    db.prepare('DELETE FROM live_activity_ends WHERE at < ?').bind(now - 900),
  ]);
  return json(200, { ok: true });
}

async function phoneTest(request, env) {
  let phone;
  const { error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    if (!apns.configured(env)) return json(503, { error: 'Notifications are not set up on this StratoScan service yet.' });
    phone = await env.DB.prepare('SELECT * FROM phones WHERE id = ?').bind(a.unit).first();
    return phone && phone.token ? null : json(409, { error: 'This phone has not registered for notifications.' });
  }, phoneBudget);
  if (error) return error;
  const r = await pushTo(env, phone, apns.notificationFor({ kind: 'test' }, 'test'), true);
  await savePhone(env.DB, phone);
  // Apple not answering is said as that, and well before the phone gives up
  // (15 s) and blames its own connection (#86, 2026-10-26).
  if (r.reason === 'timed out') return json(504, { error: 'Apple’s notification service did not answer in time. Try again in a few minutes.' });
  if (!r.ok) return json(r.reason === 'rate limited' ? 429 : 502, {
    error: r.reason === 'rate limited' ? 'Too many notifications this hour; try again later.'
                                       : `Apple did not accept it (${r.reason || r.status}).` });
  return json(200, { ok: true });
}

// ---- pairing (roadmap 2.3) --------------------------------------------------

const phoneCount = async (db, unit) =>
  (await db.prepare('SELECT COUNT(*) AS n FROM pairings WHERE unit = ?').bind(unit).first()).n;

// The phones paired with a radar, and what each wants.
const pairedKinds = async (db, unit) => {
  const { results } = await db.prepare(
    'SELECT p.id, p.kinds FROM pairings x JOIN phones p ON p.id = x.phone WHERE x.unit = ?'
  ).bind(unit).all();
  return (results || []).map(({ id, kinds }) => {
    try { return { id, kinds: JSON.parse(kinds) }; } catch { return { id, kinds: [] }; }
  });
};

// A signed request that changes something is accepted once (audit
// 2026-10-12, from Codex's scan). The signature binds the time, method,
// path and body, but for the five minutes it stays fresh an identical copy
// was accepted again: replaying a radar's pairing offer after the radar had
// canceled it brought the canceled code back. Each signature is now kept
// until it could no longer be fresh, and a second use is refused.
// Heartbeats and events have their own ordering guard (last_ts) and don't
// come through here.
const REPLAY_KEEP_S = 2 * MAX_SKEW_S + 60;

async function firstUse(env, sig, now) {
  const db = env.DB;
  if (Math.random() < 1 / 50) await db.prepare('DELETE FROM replay_guard WHERE expires < ?').bind(now).run();
  const row = await db.prepare(
    'INSERT INTO replay_guard (sig, expires) VALUES (?1, ?2) ON CONFLICT(sig) DO NOTHING RETURNING sig'
  ).bind(sig, now + REPLAY_KEEP_S).first();
  return !!row;
}

// A signed request's identity and JSON body. In this order, cheapest first
// (SR-04, SR-19): the headers' shape, the body (bounded), the signature, the
// key's rate limit, the JSON, the route's own checks (`check`, which may
// read the database but never write, and returns a refusal or nothing: a
// request that would change nothing ends here, writing nothing), a daily
// budget (budget.js), and only then the replay record, the first write any
// signed change makes that is not a count. `budget` says what this request
// costs a new key; when that is 0 (a settled key), or the route gives none,
// it counts toward the wide budget instead, so no signed change is free: as
// one, or as `auth.cost` when `check` set it.
// `maxBody` is for the one route whose body may be longer than MAX_BODY
// (watches.js).
async function signedJson(request, idHeader, env, check, budget, maxBody = MAX_BODY) {
  const early = headerError(request, nowS(), idHeader);
  if (early) return { error: json(401, { error: early }) };
  const body = await readBody(request, maxBody);
  if (!body) return { error: json(413, { error: 'too large' }) };
  const auth = await verifyRequest(request, body, nowS(), idHeader);
  if (auth.error) return { error: json(401, { error: auth.error }) };
  if (request.method === 'GET') return { auth, payload: {} };
  if (!env) throw new Error('signedJson needs env for a request that changes something');
  if (!(await keyAllowed(env, auth.unit))) return { error: tooMany() };
  let payload;
  try {
    payload = JSON.parse(new TextDecoder().decode(body));
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error();
  } catch {
    return { error: json(400, { error: 'expected a JSON object' }) };
  }
  const refused = check ? await check(payload, auth) : null;
  if (refused) return { error: refused };
  const weight = budget ? await budget(env.DB, auth, payload, nowS()) : 0;
  // `auth.deletes`: it only deletes something that is there (budget.js, DELETE_ROOM).
  const room = auth.deletes ? DELETE_ROOM : 0;
  if (!(await (weight > 0 ? spend(env, request, nowS(), weight, room) : spendSettled(env, request, auth.unit, nowS(), auth.cost, room)))) {
    return { error: overBudget() };
  }
  if (!(await firstUse(env, request.headers.get('X-FR-Sig'), nowS()))) {
    return { error: json(409, { error: 'this request was already used' }) };
  }
  return { auth, payload };
}

const isId = v => typeof v === 'string' && (b64urlDecode(v) || []).length === 32;

// What a request costs a new key's daily budget (budget.js): nothing once it is settled.
const unitBudget = async (db, auth, payload, now) => ((await settledUnit(db, auth.unit, now)) ? 0 : 1);
const phoneBudget = async (db, auth, payload, now) => ((await settledPhone(db, auth.unit, now)) ? 0 : 1);

// The network block a request came from, as a fingerprint kept only with an
// open pairing code (at most PAIRING_TTL_S): enough to count one network's
// open codes, never the address itself.
async function netTag(request) {
  const block = netBlock(clientIp(request));
  return block ? (await sha256Hex(new TextEncoder().encode('stratoscan-offer-net-v1:' + block))).slice(0, 16) : null;
}

async function unitOffer(request, env) {
  const db = env.DB;
  const net = await netTag(request);
  let had = null, settled = false;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) => {
    if (typeof p.secret_hash !== 'string' || !/^[0-9a-f]{64}$/.test(p.secret_hash)) {
      return json(400, { error: 'secret_hash must be a hex SHA-256' });
    }
    const now = nowS();
    had = await db.prepare('SELECT 1 FROM pairing_offers WHERE unit = ? AND expires > ?').bind(a.unit, now).first();
    settled = await settledUnit(db, a.unit, now);
    // One network can hold only a few open codes from new radars (SR-03).
    if (!had && !settled && net) {
      const { n } = await db.prepare('SELECT COUNT(*) AS n FROM pairing_offers WHERE net = ? AND expires > ?').bind(net, now).first();
      if (n >= MAX_OFFERS_PER_NET) {
        return json(429, { error: 'Too many pairing codes are open from this network. Try again in a few minutes.' });
      }
    }
    return null;
  }, async () => (settled ? 0 : 1));
  if (error) return error;
  const now = nowS();
  // Expired codes are dead weight; left in place they would eventually fill
  // the table and stop every unit from pairing.
  await db.prepare('DELETE FROM pairing_offers WHERE expires <= ?').bind(now).run();
  if (!had && !settled) {
    // The table holds only the newest MAX_OPEN_OFFERS codes of new radars
    // (SR-03): a flood pushes out its own oldest, and a radar that offers
    // again is back at the front. A settled radar's code (budget.js: two
    // days of reports, or a pairing a day old) is never pushed out and
    // doesn't count; there are at most as many of those as settled radars.
    const args = settledOfferArgs(now);
    const { n } = await db.prepare(`SELECT COUNT(*) AS n FROM pairing_offers o WHERE NOT ${SETTLED_OFFER_SQL}`).bind(...args).first();
    if (n >= MAX_OPEN_OFFERS) {
      await db.prepare(
        `DELETE FROM pairing_offers WHERE unit IN
           (SELECT o.unit FROM pairing_offers o WHERE NOT ${SETTLED_OFFER_SQL} ORDER BY o.expires ASC LIMIT ?4)`
      ).bind(...args, n - MAX_OPEN_OFFERS + 1).run();
    }
  }
  const expires = now + PAIRING_TTL_S;
  await db.prepare(
    `INSERT INTO pairing_offers (unit, secret_hash, expires, attempts, net) VALUES (?1, ?2, ?3, 0, ?4)
     ON CONFLICT(unit) DO UPDATE SET secret_hash = ?2, expires = ?3, attempts = 0, net = ?4`
  ).bind(auth.unit, payload.secret_hash, expires, net).run();
  return json(200, { ok: true, expires });
}

async function unitCancelOffer(request, env) {
  // No open code: nothing to do, and nothing written.
  const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) =>
    ((await env.DB.prepare('SELECT 1 FROM pairing_offers WHERE unit = ?').bind(a.unit).first()) ? null : json(200, { ok: true })),
  unitBudget);
  if (error) return error;
  // `secret_hash`, from a radar that knows which code it means: that one alone.
  // A phone that uses a code deletes it, so one found here was not used.
  const h = typeof payload.secret_hash === 'string' ? payload.secret_hash : null;
  const row = await env.DB.prepare('DELETE FROM pairing_offers WHERE unit = ?1 AND (?2 IS NULL OR secret_hash = ?2) RETURNING unit')
    .bind(auth.unit, h).first();
  return json(200, { ok: true, ...(row ? { unused: true } : {}) });
}

async function unitPhones(request, env) {
  const { auth, error } = await signedJson(request, 'X-FR-Unit', env);
  if (error) return error;
  const db = env.DB;
  const { results } = await db.prepare(
    'SELECT phone, name, created FROM pairings WHERE unit = ? ORDER BY created'
  ).bind(auth.unit).all();
  const offer = await db.prepare('SELECT expires FROM pairing_offers WHERE unit = ? AND expires > ?')
    .bind(auth.unit, nowS()).first();
  return json(200, { phones: results || [], offer: offer ? { expires: offer.expires } : null });
}

async function unitUnpair(request, env) {
  const db = env.DB;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) => {
    if (p.all !== true && !isId(p.phone)) return json(400, { error: 'name a phone, or all: true' });
    // Nothing to remove: the same answer, and nothing written.
    a.deletes = true;
    const n = await phoneCount(db, a.unit);
    if (p.all === true) {
      const offered = await db.prepare('SELECT 1 FROM pairing_offers WHERE unit = ?').bind(a.unit).first();
      return n === 0 && !offered ? json(200, { ok: true, phones: 0 }) : null;
    }
    return (await paired(db, a.unit, p.phone)) ? null : json(200, { ok: true, phones: n });
  }, unitBudget);
  if (error) return error;
  if (payload.all === true) {
    await db.batch([
      db.prepare('DELETE FROM pairings WHERE unit = ?').bind(auth.unit),
      db.prepare('DELETE FROM pairing_offers WHERE unit = ?').bind(auth.unit),
      db.prepare('DELETE FROM events WHERE unit = ?').bind(auth.unit),
    ]);
  } else {
    await db.prepare('DELETE FROM pairings WHERE unit = ? AND phone = ?').bind(auth.unit, payload.phone).run();
  }
  await forgetUnpairedPhones(db);
  return json(200, { ok: true, phones: await phoneCount(db, auth.unit) });
}

// One answer whether there is no open code or the secret is wrong (SR-17),
// so a guess learns nothing about the radar's code either way.
const NO_SUCH_CODE = 'That pairing code isn’t open on the radar any more. Start again from the radar’s screen.';

async function phonePair(request, env) {
  const db = env.DB;
  let offer = null;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async ({ unit, secret }, a) => {
    if (!isId(unit) || typeof secret !== 'string' || secret.length < 16 || secret.length > 64) {
      return json(400, { error: 'expected unit and secret' });
    }
    offer = await db.prepare('SELECT * FROM pairing_offers WHERE unit = ?').bind(unit).first();
    // A wrong secret changes nothing (SR-17): five of them from strangers'
    // keys used to void the radar's open code, and anyone who had seen a pair
    // link knew the radar's id. The secret is 128 random bits; the per-key and
    // per-address limits bound how fast anyone can guess, and a guess writes
    // nothing at all, not even its replay record.
    const given = await sha256Hex(new TextEncoder().encode(secret));
    if (!offer || offer.expires <= nowS() || !timingSafeEqual(given, offer.secret_hash)) {
      return json(404, { error: NO_SUCH_CODE });
    }
    if (!(await paired(db, unit, a.unit))) {
      if (await phoneCount(db, unit) >= MAX_PHONES_PER_UNIT) {
        return json(409, { error: `A radar can be paired with at most ${MAX_PHONES_PER_UNIT} phones. Unpair one first.` });
      }
      const { n } = await db.prepare('SELECT COUNT(*) AS n FROM pairings WHERE phone = ?').bind(a.unit).first();
      if (n >= MAX_UNITS_PER_PHONE) {
        return json(409, { error: `A phone can be paired with at most ${MAX_UNITS_PER_PHONE} radars. Unpair one first.` });
      }
    }
    return null;
  }, async (d, a, p, now) => ((await settledPhone(d, a.unit, now)) || (await settledUnit(d, p.unit, now)) ? 0 : 1));
  if (error) return error;
  const { unit } = payload;
  // One use only, in one step: the offer is spent by whichever phone deletes
  // it first. Reading it, then pairing, then deleting let two phones with
  // the same code at the same moment both pair (audit 2026-10-12, from
  // Codex's scan).
  const spent = await db.prepare(
    'DELETE FROM pairing_offers WHERE unit = ?1 AND secret_hash = ?2 AND expires > ?3 RETURNING unit'
  ).bind(unit, offer.secret_hash, nowS()).first();
  if (!spent) return json(404, { error: NO_SUCH_CODE });
  await db.prepare(
    `INSERT INTO pairings (unit, phone, name, created) VALUES (?1, ?2, ?3, ?4)
     ON CONFLICT(unit, phone) DO UPDATE SET name = ?3`
  ).bind(unit, auth.unit, cleanPhoneName(payload.name), nowS()).run();
  return json(200, { ok: true, unit });
}

async function phoneUnits(request, env) {
  const { auth, error } = await signedJson(request, 'X-FR-Phone', env);
  if (error) return error;
  const { results } = await env.DB.prepare(
    'SELECT unit, created FROM pairings WHERE phone = ? ORDER BY created'
  ).bind(auth.unit).all();
  return json(200, { units: results || [] });
}

const unitNamed = p => (isId(p.unit) ? null : json(400, { error: 'name a unit' }));

async function phoneUnpair(request, env) {
  // Not paired with it: nothing to remove, and nothing written.
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    a.deletes = true;
    return unitNamed(p) || ((await paired(env.DB, p.unit, a.unit)) ? null : json(200, { ok: true }));
  }, phoneBudget);
  if (error) return error;
  await env.DB.prepare('DELETE FROM pairings WHERE unit = ? AND phone = ?').bind(payload.unit, auth.unit).run();
  await forgetUnpairedPhones(env.DB);
  return json(200, { ok: true });
}

// ---- fleet view (maintainer only) -----------------------------------------

// ---- where the phone is (roadmap 2.7) ---------------------------------------
// The phone encrypts its location to one radar's box key; the relay keeps the
// ciphertext for that radar to collect, and can never read it.

const paired = (db, unit, phone) =>
  db.prepare('SELECT 1 FROM pairings WHERE unit = ? AND phone = ?').bind(unit, phone).first();

// A radar publishes its box key, signed by its identity key.
async function boxKeyRefusal(payload, auth) {
  const key = b64urlDecode(payload.key || ''), sig = b64urlDecode(payload.sig || '');
  if (!key || key.length !== 32 || !sig || sig.length !== 64) return json(400, { error: 'key and sig expected' });
  // Checked here too, so a bad key never reaches a phone (which checks again).
  const id = await crypto.subtle.importKey('raw', b64urlDecode(auth.unit), { name: 'Ed25519' }, false, ['verify']);
  const ok = await crypto.subtle.verify({ name: 'Ed25519' }, id, sig, new TextEncoder().encode(BOX_KEY_CONTEXT + payload.key));
  return ok ? null : json(400, { error: 'signature does not match the unit' });
}

async function unitBoxKey(request, env) {
  const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, boxKeyRefusal, unitBudget);
  if (error) return error;
  await env.DB.prepare(
    `INSERT INTO unit_box_keys (unit, key, sig, updated) VALUES (?1, ?2, ?3, ?4)
     ON CONFLICT(unit) DO UPDATE SET key = ?2, sig = ?3, updated = ?4`
  ).bind(auth.unit, payload.key, payload.sig, nowS()).run();
  return json(200, { ok: true });
}

// A paired phone fetches that key (and checks the signature itself).
async function phoneBoxKey(request, env) {
  const { payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) =>
    unitNamed(p) || ((await paired(env.DB, p.unit, a.unit)) ? null : json(403, { error: 'not paired with that unit' })), phoneBudget);
  if (error) return error;
  const row = await env.DB.prepare('SELECT key, sig FROM unit_box_keys WHERE unit = ?').bind(payload.unit).first();
  if (!row) return json(404, { error: 'that radar has not published a key yet' });
  return json(200, { key: row.key, sig: row.sig });
}

// A paired phone leaves its encrypted location for one radar; null withdraws it.
function locationRefusal(payload) {
  if (!isId(payload.unit)) return json(400, { error: 'name a unit' });
  if (payload.blob === null) return null;
  if (typeof payload.blob !== 'string' || payload.blob.length > LOCATION_BLOB_MAX
      || !/^[A-Za-z0-9_-]+$/.test(payload.blob) || (b64urlDecode(payload.blob) || []).length < 32 + 12 + 16 + 8) {
    return json(400, { error: 'blob expected' });
  }
  return null;
}

async function phoneLocation(request, env) {
  const db = env.DB;
  let last = null;
  const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
    const bad = locationRefusal(p);
    if (bad) return bad;
    if (!(await paired(db, p.unit, a.unit))) return json(403, { error: 'not paired with that unit' });
    last = await db.prepare('SELECT updated FROM phone_locations WHERE phone = ? AND unit = ?').bind(a.unit, p.unit).first();
    if (p.blob === null) {
      a.deletes = true;
      return last ? null : json(200, { ok: true, cleared: true });
    }
    return last && nowS() - last.updated < LOCATION_MIN_GAP_S ? json(429, { error: 'too soon' }) : null;
  }, phoneBudget);
  if (error) return error;
  const now = nowS();
  if (payload.blob === null) {
    await db.prepare('DELETE FROM phone_locations WHERE phone = ? AND unit = ?').bind(auth.unit, payload.unit).run();
    return json(200, { ok: true, cleared: true });
  }
  await db.prepare(
    `INSERT INTO phone_locations (phone, unit, blob, updated) VALUES (?1, ?2, ?3, ?4)
     ON CONFLICT(phone, unit) DO UPDATE SET blob = ?3, updated = ?4`
  ).bind(auth.unit, payload.unit, payload.blob, now).run();
  // Stale ones go on every write too, not only when a radar reads: a radar
  // that is off or has stopped asking would otherwise leave its phones'
  // (sealed) locations here indefinitely (audit, 2026-10-12).
  await db.prepare('DELETE FROM phone_locations WHERE updated < ?').bind(now - LOCATION_TTL_S).run();
  return json(200, { ok: true });
}

// A radar collects its phones' encrypted locations.
async function unitLocations(request, env) {
  const { auth, error } = await signedJson(request, 'X-FR-Unit', env);
  if (error) return error;
  const db = env.DB, now = nowS();
  await db.prepare('DELETE FROM phone_locations WHERE updated < ?').bind(now - LOCATION_TTL_S).run();
  const { results } = await db.prepare(
    `SELECT l.phone, l.blob, l.updated FROM phone_locations l
       JOIN pairings p ON p.phone = l.phone AND p.unit = l.unit
      WHERE l.unit = ?`
  ).bind(auth.unit).all();
  // How far out its phones want the approach countdown to start (#307); an
  // older radar ignores it.
  const approachMi = {};
  for (const { id, kinds } of await pairedKinds(db, auth.unit)) {
    const miles = approachMiles(kinds);
    if (miles && wantsApproach(kinds)) approachMi[id] = miles;
  }
  return json(200, { locations: results || [], approach_mi: approachMi });
}

function timingSafeEqual(a, b) {
  const ea = new TextEncoder().encode(a), eb = new TextEncoder().encode(b);
  let diff = ea.length ^ eb.length;
  for (let i = 0; i < Math.max(ea.length, eb.length); i++) diff |= (ea[i] || 0) ^ (eb[i] || 0);
  return diff === 0;
}

function maintainer(request, env) {
  // Never open by default: with no token configured, the fleet view does
  // not exist rather than being public.
  if (!env.FLEET_TOKEN) return 'unconfigured';
  const h = request.headers.get('Authorization') || '';
  const m = /^Basic\s+(.+)$/i.exec(h);
  if (!m) return 'denied';
  let decoded = '';
  try { decoded = atob(m[1]); } catch { return 'denied'; }
  const password = decoded.slice(decoded.indexOf(':') + 1);
  return timingSafeEqual(password, env.FLEET_TOKEN) ? 'ok' : 'denied';
}

function needAuth(state) {
  if (state === 'unconfigured') return new Response('fleet view not configured\n', { status: 503 });
  return new Response('authentication required\n', {
    status: 401,
    headers: { 'WWW-Authenticate': 'Basic realm="StratoScan fleet", charset="UTF-8"' },
  });
}

const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

function ago(s) {
  if (s < 90) return `${s}s ago`;
  if (s < 5400) return `${Math.round(s / 60)}m ago`;
  if (s < 172800) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

async function listUnits(env) {
  const { results } = await env.DB.prepare(
    `SELECT u.id, u.name, u.first_seen, u.last_seen, u.version, u.payload,
            (SELECT COUNT(*) FROM events e WHERE e.unit = u.id AND e.received > ?) AS events_24h
       FROM units u ORDER BY u.last_seen DESC`
  ).bind(nowS() - 86400).all();
  return results || [];
}

async function fleetPage(env, fleetsHtml = '') {
  const now = nowS();
  const rows = (await listUnits(env)).map(u => {
    const { flags, p } = assess(u, now);
    const uptimeD = p.uptime_s ? (p.uptime_s / 86400).toFixed(1) + 'd' : '—';
    return `<tr class="${flags.length ? 'warn' : 'ok'}">
      <td><b>${esc(u.name || '(unnamed)')}</b><br><code>${esc(u.id.slice(0, 10))}…</code></td>
      <td>${esc(u.version || '—')}${Number.isInteger(p.ring) ? `<br><small>ring ${p.ring}${p.ota && p.ota.held ? ', update waiting' : ''}</small>` : ''}</td>
      <td>${esc(ago(now - u.last_seen))}</td>
      <td>${esc(uptimeD)}</td>
      <td>${flags.length ? esc(flags.join(', ')) : 'healthy'}</td>
      <td>${esc(u.events_24h || 0)}</td>
      <td><form method="post" action="/fleet/name"><input type="hidden" name="unit" value="${esc(u.id)}">
        <input name="name" maxlength="40" value="${esc(u.name || '')}" placeholder="name"><button>Save</button></form></td>
    </tr>`;
  }).join('');
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>StratoScan fleet</title><link rel="icon" href="data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 100 100%22><rect width=%22100%22 height=%22100%22 rx=%2222%22 fill=%22%230a1a3a%22/><circle cx=%2250%22 cy=%2250%22 r=%2238%22 fill=%22none%22 stroke=%22%23274a86%22 stroke-width=%227%22/><path d=%22M50 50 L50 12 A38 38 0 0 1 82.9 31 Z%22 fill=%22%235ee7ff%22 opacity=%220.35%22/><line x1=%2250%22 y1=%2250%22 x2=%2282.9%22 y2=%2231%22 stroke=%22%235ee7ff%22 stroke-width=%228%22 stroke-linecap=%22round%22/><circle cx=%2230%22 cy=%2264%22 r=%227%22 fill=%22%233ddc97%22/><circle cx=%2245%22 cy=%2236%22 r=%228.5%22 fill=%22%23ffffff%22/></svg>">
<style>
  body{font:15px/1.4 system-ui,sans-serif;margin:16px;background:#0f1417;color:#e6e6e6}
  table{border-collapse:collapse;width:100%}td,th{padding:8px;border-bottom:1px solid #2a3338;text-align:left;vertical-align:top}
  tr.warn td:nth-child(5){color:#ffb44d} tr.ok td:nth-child(5){color:#6fd08c} code{color:#8aa}
  input{background:#1b2226;color:#e6e6e6;border:1px solid #2a3338;padding:4px}
  button{background:#23424f;color:#e6e6e6;border:0;padding:5px 10px;margin-left:4px}
</style></head><body>
<h1>StratoScan fleet</h1><p>${rows ? '' : 'No unit has reported yet.'}</p>
<table><tr><th>Unit</th><th>Version</th><th>Last report</th><th>Uptime</th><th>Status</th><th>Alerts 24h</th><th></th></tr>${rows}</table>
${fleetsHtml}
</body></html>`;
  return new Response(html, {
    headers: {
      'Content-Type': 'text/html; charset=utf-8',
      'Cache-Control': 'no-store',
      'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'",
      'X-Content-Type-Options': 'nosniff',
    },
  });
}

async function nameUnit(request, env) {
  // Browsers resend Basic credentials to any page that posts here, so a form
  // on another site could rename units. Only accept this site's own form.
  const origin = request.headers.get('Origin');
  if (!origin || origin !== new URL(request.url).origin) {
    return new Response('cross-site request refused\n', { status: 403 });
  }
  const form = await request.formData();
  const unit = String(form.get('unit') || '');
  const name = String(form.get('name') || '').trim().slice(0, 40) || null;
  await env.DB.prepare('UPDATE units SET name = ? WHERE id = ?').bind(name, unit).run();
  return new Response(null, { status: 303, headers: { Location: '/fleet' } });
}

const fleets = fleetRoutes({ json, signedJson, nowS, maintainer, needAuth, assess, esc, ago, unitBudget });
const net = netRoutes({ json, readBody, nowS });
const vrs = vrsRoutes({ json, readBody, nowS });
const aircraft = aircraftRoutes({ json, readBody, nowS });
const turbulence = turbulenceRoutes({ json, readBody, nowS });
const tailnet = tailnetRoutes({ json, signedJson, nowS, maintainer, needAuth, esc, ago });
const flights = flightRoutes({ json, signedJson, nowS, esc, ago });
const quietCheck = quietAlerts({ pushTo, savePhone, ago });
const watches = watchRoutes({ json, signedJson, nowS, isId, paired, pushTo, phoneBudget, unitBudget });

// Every response, whatever made it (security and privacy audit, 2026-10-12):
// HSTS, so a browser that has once reached the relay over https never tries
// plain http for it again; and no framing, so the fleet pages, which act on
// a signed-in administrator's clicks, can't be shown inside someone else's
// page and clicked through it.
export const SECURITY_HEADERS = {
  'Strict-Transport-Security': 'max-age=31536000',
  'X-Frame-Options': 'DENY',
  'Content-Security-Policy': "frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
};

export function withSecurityHeaders(response) {
  const r = new Response(response.body, response);
  for (const [k, v] of Object.entries(SECURITY_HEADERS)) {
    // A page that sets its own policy keeps it; the framing rule is added to it.
    if (k === 'Content-Security-Policy' && r.headers.has(k)) {
      if (!/frame-ancestors/.test(r.headers.get(k))) r.headers.set(k, `${r.headers.get(k)}; ${v}`);
    } else {
      r.headers.set(k, v);
    }
  }
  return r;
}

export default {
  async fetch(request, env, ctx) {
    return withSecurityHeaders(await route(request, withCacheBase(env, request), ctx));
  },
  // The daily cleanup (SR-05, SR-22): [triggers] crons in wrangler.toml.
  async scheduled(controller, env, ctx) {
    // The hourly one does only the sealed watch lists and alerts (#156), so
    // they go within the hour of their time; any other trigger does it all.
    const hourly = controller && controller.cron === WATCH_CRON;
    // Every run also looks for radars gone quiet (quiet.js). Side by side:
    // neither waits for the other, and a failure in one leaves the other done.
    const done = Promise.allSettled([(hourly ? cleanupWatches : cleanup)(env.DB, nowS()), quietCheck(env, nowS())])
      .then(all => { for (const r of all) if (r.status === 'rejected') throw r.reason; });
    if (ctx && ctx.waitUntil) ctx.waitUntil(done);
    await done;
  },
};

// Per address, before anything else (SR-04): every request, and more
// tightly anything that can write to the database or checks a password.
// An IPv6 address counts as its /64 (ratelimit.js addressKey), and writes
// from IPv6 also per /48.
//
// Event batches are left out of the tighter limit: a radar may send one
// every 5 s, so a fleet site with several radars behind one address would
// reach it, and they have their own limits (per key, EVENTS_PER_HOUR per
// radar, and a new radar's daily budget). Route lookups are not: any minted
// key may ask, and each ask may fetch files upstream (routes.js).
async function addressRefusal(request, env, pathname, m) {
  const ip = clientIp(request);
  if (!ip) return null;
  const key = addressKey(ip) || ip;
  const slow = () => new Response(JSON.stringify({ error: 'too many requests; try again in a minute' }), {
    status: 429, headers: { 'Content-Type': 'application/json', 'Cache-Control': 'no-store', 'Retry-After': '60' },
  });
  if (!(await allow(env, 'ip', key))) return slow();
  const writes = m !== 'GET' && m !== 'HEAD' && !pathname.startsWith('/v1/net/') && pathname !== '/v1/events';
  const fleetPages = pathname.startsWith('/fleet') || pathname === '/f' || pathname.startsWith('/f/');
  if (writes || fleetPages) {
    if (!(await allow(env, 'strict', key))) return slow();
    if (isV6(ip) && !(await allow(env, 'net', netBlock(ip)))) return slow();
  }
  return null;
}

async function route(request, env, ctx) {
  const { pathname } = new URL(request.url);
  const m = request.method;
  const refused = await addressRefusal(request, env, pathname, m);
  if (refused) return refused;
  if (pathname === '/health' && m === 'GET') return json(200, { ok: true });
  if (pathname === '/v1/heartbeat' && m === 'POST') return heartbeat(request, env);
  if (pathname === '/v1/events' && m === 'POST') return events(request, env, ctx);
  if (pathname === '/v1/unit/pairing' && m === 'POST') return unitOffer(request, env);
  if (pathname === '/v1/unit/pairing/cancel' && m === 'POST') return unitCancelOffer(request, env);
  if (pathname === '/v1/unit/phones' && m === 'GET') return unitPhones(request, env);
  if (pathname === '/v1/unit/unpair' && m === 'POST') return unitUnpair(request, env);
  if (pathname === '/v1/pair' && m === 'POST') return phonePair(request, env);
  if (pathname === '/v1/phone/units' && m === 'GET') return phoneUnits(request, env);
  if (pathname === '/v1/phone/unpair' && m === 'POST') return phoneUnpair(request, env);
  if (pathname === '/v1/phone/register' && m === 'POST') return phoneRegister(request, env);
  if (pathname === '/v1/phone/name' && m === 'POST') return phoneName(request, env);
  if (pathname === '/v1/phone/kinds' && m === 'POST') return phoneKinds(request, env);
  if (pathname === '/v1/phone/test' && m === 'POST') return phoneTest(request, env);
  if (pathname === '/v1/phone/activity' && m === 'POST') return phoneActivity(request, env, ctx);
  if (pathname === '/v1/unit/boxkey' && m === 'POST') return unitBoxKey(request, env);
  if (pathname === '/v1/unit/locations' && m === 'GET') return unitLocations(request, env);
  if (pathname === '/v1/phone/boxkey' && m === 'POST') return phoneBoxKey(request, env);
  if (pathname === '/v1/phone/location' && m === 'POST') return phoneLocation(request, env);
  const watchReply = await watches.route(request, env, ctx, pathname, m);
  if (watchReply) return watchReply;
  if (pathname === '/v1/flights') return (await flights.route(request, env, pathname, m)) || json(404, { error: 'not found' });
  if (pathname === '/v1/routes') return (await vrs.route(request, env, ctx, pathname, m)) || json(404, { error: 'not found' });
  if (pathname === '/v1/net/aircraft' || pathname === '/v1/net/find') return (await aircraft.route(request, env, ctx, pathname, m)) || json(404, { error: 'not found' });
  if (pathname === '/v1/net/turbulence') return turbulence.route(request, env, ctx);
  if (pathname.startsWith('/v1/net/')) return (await net.route(request, env, ctx, pathname, m)) || json(404, { error: 'not found' });
  const tailnetReply = await tailnet.route(request, env, pathname, m);
  if (tailnetReply) return tailnetReply;
  const fleetReply = await fleets.route(request, env, pathname, m);
  if (fleetReply) return fleetReply;
  if (pathname === '/fleet' || pathname === '/fleet.json' || pathname === '/fleet/name') {
    const state = maintainer(request, env);
    if (state !== 'ok') return needAuth(state);
    if (pathname === '/fleet' && m === 'GET') return fleetPage(env, (await fleets.fleetsSection(env)) + (await tailnet.fleetSection(env)) + (await flights.fleetSection(env)));
    if (pathname === '/fleet.json' && m === 'GET') {
      const now = nowS();
      return json(200, (await listUnits(env)).map(u => ({ ...u, payload: undefined, ...assess(u, now) })));
    }
    if (pathname === '/fleet/name' && m === 'POST') return nameUnit(request, env);
  }
  return json(404, { error: 'not found' });
}
