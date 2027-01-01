// Limits and fleet assessment, shared by the Worker and its tests.

export const MAX_BODY = 8192;
export const MIN_INTERVAL_S = 10 * 60;   // a unit reports every 6 h; this only stops floods
export const MAX_UNITS = 500;            // bounds what an unauthenticated first contact can create
export const HISTORY_PER_UNIT = 120;     // ~30 days at one report per 6 h
export const STALE_AFTER_S = 13 * 3600;  // two missed reports

// Self-minted keys (security review 2026-11-03, SR-03 and SR-05), until
// enrollment (#65) decides who may report at all. Any key can still make
// first contact, but:
// - only units heard from in the last ACTIVE_UNIT_S count toward MAX_UNITS,
//   and the daily cleanup forgets units silent that long (unless they are
//   named, in a fleet or paired), so keys minted once and abandoned stop
//   filling the fleet after a month instead of for good;
// - a unit younger than YOUNG_UNIT_S keeps only HISTORY_YOUNG reports;
// - each stored report is a whitelisted copy (cleanHeartbeat), about 1 KB,
//   not whatever 8 KB the key sent;
// - the shared network cache serves a unit only after MEMBER_MIN_AGE_S and
//   MEMBER_MIN_REPORTS of reports, and while it still reports.
export const ACTIVE_UNIT_S = 30 * 86400;
export const HEARTBEAT_RETENTION_S = 30 * 86400;
export const YOUNG_UNIT_S = 7 * 86400;
export const HISTORY_YOUNG = 3;
export const MEMBER_MIN_AGE_S = 48 * 3600;
export const MEMBER_MIN_REPORTS = 4;     // a unit reports every 6 h: 8 in two days
export const MEMBER_RECENT_S = 2 * 86400;
export const HEARTBEAT_STORED_MAX = 2048;   // the whitelisted copy can never be bigger than this

// The fields of a health report the fleet pages read, and nothing else
// (SR-05; SR-20: a crafted list could break an administrator's page). Unknown
// fields are dropped rather than refused, so a newer unit can add one; it
// shows on the fleet pages once it is added here.
const str = max => v => (typeof v === 'string' ? v.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, '').slice(0, max) : undefined);
const numv = v => (typeof v === 'number' && Number.isFinite(v) && Math.abs(v) <= 1e12 ? v : undefined);
const intv = v => (Number.isInteger(v) && Math.abs(v) <= 1e12 ? v : undefined);
const boolv = v => (typeof v === 'boolean' ? v : undefined);
const HEARTBEAT_SHAPE = {
  v: intv, version: str(32), serial: v => intv(v) ?? str(24)(v), uptime_s: numv, ring: intv, name: str(32),
  last_watchdog_reboot_age_s: numv,
  ota: { state: str(24), held: str(120) },
  receiver: { age_s: numv, aircraft: numv, messages_per_min: numv, signal_db: numv, noise_db: numv, restarts: numv },
  // The weather radar's source and its fallbacks to the Iowa Mesonet (#145).
  display: { painted_age_s: numv,
             storm: { source: str(8), fallbacks: intv, returns: intv, last_why: str(16), last_error: str(16), last_asked: intv, last_fallback_age_s: numv } },
  storage: { device: str(24), gb_per_day: numv, rate_window_h: numv, lifetime_gb: numv, free_pct: numv },
  rtc: { fitted: boolv, battery_mv: numv, charging: boolv },
  thermal: { temp_c: numv, throttled: str(16) },
  power: { undervoltage_24h: numv },
  memory_mb: { MemTotal: numv, MemAvailable: numv, Shmem: numv },
  os: { last_patch_age_s: numv, pending: numv, pending_since: numv, chromium: str(40), kernel: str(64),
        restart_waiting: boolv, trial: boolv, held_update: str(16) },
};
const VISIT_DAY = { date: str(10), views: intv, unique: intv };

function shaped(v, shape) {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return undefined;
  const out = {};
  for (const [k, f] of Object.entries(shape)) {
    if (!(k in v)) continue;
    if (v[k] === null) { out[k] = null; continue; }
    const x = typeof f === 'function' ? f(v[k]) : shaped(v[k], f);
    if (x !== undefined) out[k] = x;
  }
  return out;
}

// The copy of a health report the relay keeps.
export function cleanHeartbeat(p) {
  const out = shaped(p, HEARTBEAT_SHAPE) || {};
  if (Array.isArray(p.visits)) {
    out.visits = p.visits.slice(-7).map(d => shaped(d, VISIT_DAY)).filter(Boolean);
  }
  return out;
}

// Unit events (POST /v1/events). A unit caps itself at 60 ordinary events an
// hour plus any emergencies; these bound what a misbehaving one can do.
export const EVENT_KINDS = ['emergency', 'notable', 'low_overhead', 'helicopter', 'test', 'approach', 'approach_end'];
// Kinds that no longer exist (#132: lightning, removed 2026-12-10). An old
// radar's event of one is dropped, never an error that spoils its batch, and
// a phone's alert list naming one has it left out rather than refused.
export const RETIRED_KINDS = ['lightning'];
export const isRetiredEvent = e => !!e && typeof e === 'object' && RETIRED_KINDS.includes(e.kind);
export const MAX_EVENTS_PER_REQUEST = 20;
export const EVENTS_PER_HOUR = 120;
// Approaches by a distance (#307) have room of their own, this much for each
// distance the radar's phones chose: one event for each of its 60 passes an
// hour (deploy/events.py).
export const DISTANCE_EVENTS_PER_HOUR = 60;
// Both counts are in event_senders.window_count, which takes no new column:
// the ordinary ones, and one part in this many for each one by a distance
// (SQLite keeps a fraction in an INTEGER column). So a relay that knows only
// the ordinary count still reads it right. Must stay above the most there can
// be by a distance in an hour.
export const DISTANCE_COUNT = 1000;
export const EVENTS_PER_UNIT = 500;
export const EVENT_RETENTION_S = 48 * 3600;
export const EVENT_MAX_AGE_S = 3600;     // older than this relative to the request is refused

const COMPASS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
// Printable text only, bounded. These end up on a phone's lock screen.
const text = (v, max) => {
  if (typeof v !== 'string') return undefined;
  const t = v.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, '').trim().slice(0, max);
  return t || undefined;
};
const num = (v, lo, hi) => (typeof v === 'number' && Number.isFinite(v) && v >= lo && v <= hi ? v : undefined);

// The validated, whitelisted copy of one event, or null when it is unusable.
// Unknown fields are dropped rather than refused, so a newer unit can add
// one without breaking; a location is refused before this is ever called.
export function cleanEvent(e, requestTs) {
  if (!e || typeof e !== 'object' || Array.isArray(e)) return null;
  if (!EVENT_KINDS.includes(e.kind)) return null;
  if (!Number.isInteger(e.ts) || e.ts > requestTs + 60 || e.ts < requestTs - EVENT_MAX_AGE_S) return null;
  const out = { kind: e.kind, ts: e.ts };
  if (e.kind === 'test') {
    const label = text(e.label, 60);
    if (label) out.label = label;
    return out;
  }
  if (typeof e.hex !== 'string' || !/^[0-9a-f]{6}$/.test(e.hex)) return null;
  out.hex = e.hex;
  // An approach to one phone's location (roadmap 2.7), or a nearby alert
  // measured from it (#44), names that phone, and goes to it alone.
  // So does an emergency sent once to each phone within the radar's reach
  // (2026-12-20).
  if (['approach', 'approach_end', 'notable', 'low_overhead', 'helicopter', 'emergency'].includes(e.kind) && e.phone !== undefined) {
    if (typeof e.phone !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(e.phone)) return null;
    out.phone = e.phone;
  }
  if (e.kind === 'approach_end') return out;
  if (e.kind === 'approach') {
    if (!Number.isInteger(e.eta_s) || e.eta_s < 0 || e.eta_s > 600) return null;
    out.eta_s = e.eta_s;
    // Which rule raised it (#307): 0 is the time rule, else the distance in
    // statute miles, with every distance the radar runs. Both or neither;
    // an older radar sends neither, and one for a phone never has them.
    if (e.within_mi !== undefined || e.rules !== undefined) {
      const ok = !e.phone && Array.isArray(e.rules) && e.rules.length <= APPROACH_MILES.length
        && e.rules.every((mi, i) => APPROACH_MILES.includes(mi) && (i === 0 || e.rules[i - 1] < mi))
        && (e.within_mi === 0 || e.rules.includes(e.within_mi));
      if (!ok) return null;
      out.within_mi = e.within_mi;
      out.rules = [...e.rules];
    }
  }
  const fields = {
    flight: text(e.flight, 8),
    reg: text(e.reg, 12),
    type: text(e.type, 40),
    type_code: typeof e.type_code === 'string' && /^[A-Z0-9]{1,6}$/.test(e.type_code) ? e.type_code : undefined,
    // Where it is going, as the unit's core feed has it ("Miami → Newark"), #59.
    route: text(e.route, 60),
    label: text(e.label, 60),
    operator: text(e.operator, 60),
    squawk: typeof e.squawk === 'string' && /^[0-7]{4}$/.test(e.squawk) ? e.squawk : undefined,
    alt_ft: Number.isInteger(e.alt_ft) ? num(e.alt_ft, -2000, 80000) : undefined,
    dist_nm: num(e.dist_nm, 0, 1000),
    dir: COMPASS.includes(e.dir) ? e.dir : undefined,
    // The aircraft's own track, whole degrees (roadmap 3.4).
    trk: Number.isInteger(e.trk) && e.trk >= 0 && e.trk < 360 ? e.trk : undefined,
  };
  for (const [k, v] of Object.entries(fields)) if (v !== undefined) out[k] = v;
  return out;
}


// Problems worth a maintainer's attention, derived from the latest report.
export function assess(unit, now) {
  const flags = [];
  if (now - unit.last_seen > STALE_AFTER_S) flags.push('silent');
  let p = {};
  try { p = JSON.parse(unit.payload || '{}'); } catch { /* shown as-is */ }
  if (p.receiver && typeof p.receiver.age_s === 'number' && p.receiver.age_s > 300) flags.push('receiver stale');
  // get_throttled: the low bits are now, bit 16 (under-voltage) and bit 18
  // (throttling) are "has happened since boot" and never clear. A unit that
  // counts its brown-outs (power.undervoltage_24h, 2026-10-09) is judged on
  // the day's count instead of the sticky bit, which on a unit up for weeks
  // says nothing about today.
  const thr = p.thermal && typeof p.thermal.throttled === 'string' ? parseInt(p.thermal.throttled, 16) || 0 : 0;
  if (thr & 0xf) flags.push('throttled now');
  if (p.power && typeof p.power.undervoltage_24h === 'number') {
    if (p.power.undervoltage_24h > 10) flags.push(`power dips (${p.power.undervoltage_24h}/day)`);
  } else if (thr & 0x50000) {
    flags.push('throttled');
  }
  if (p.thermal && p.thermal.temp_c > 80) flags.push('hot');
  if (p.storage && p.storage.gb_per_day > 5) flags.push('heavy writes');
  if (p.storage && p.storage.free_pct < 10) flags.push('disk full');
  if (p.rtc && p.rtc.fitted && p.rtc.battery_mv < 2500) flags.push('RTC battery low');
  // Only the states that mean something went wrong. 'checked' is the normal
  // state after the nightly check finds nothing new, 'staged' and 'applying'
  // are an update in progress, 'ok' is one installed; flagging those made
  // every healthy radar look wrong (2026-10-04).
  if (p.ota && ['error', 'rolled_back'].includes(p.ota.state)) flags.push(`update ${p.ota.state.replace('_', ' ')}`);
  // Operating-system patching (#73). The daily security run touches its stamp
  // each day it runs; a week without one is a radar that has stopped
  // patching. Updates waiting a week means it runs but cannot install them.
  if (p.os && typeof p.os === 'object') {
    const DAY = 86400;
    if (typeof p.os.last_patch_age_s === 'number' && p.os.last_patch_age_s > 7 * DAY) {
      flags.push(`not patching (${Math.floor(p.os.last_patch_age_s / DAY)} days)`);
    }
    if (p.os.pending > 0 && typeof p.os.pending_since === 'number' && now - p.os.pending_since > 7 * DAY) {
      flags.push(`security updates waiting (${p.os.pending})`);
    }
    if (p.os.held_update === 'rolled back') flags.push('OS update rolled back');
  }
  return { flags, p };
}


// Pairing (roadmap 2.3).
export const PAIRING_TTL_S = 10 * 60;
export const MAX_PHONES_PER_UNIT = 10;
export const MAX_UNITS_PER_PHONE = 20;
// Open pairing codes (SR-03): at most MAX_OFFERS_PER_NET from one network
// block (/24 or /48) at a time, and only the newest MAX_OPEN_OFFERS kept in
// all, so minted keys re-offering every 10 minutes can no longer fill the
// table and stop every phone from pairing. A wrong secret no longer voids
// an offer (SR-17): strangers knew the unit id from any pair link, and a
// 128-bit secret is not guessed; the per-key and per-address limits bound
// the guessing anyway.
export const MAX_OFFERS_PER_NET = 8;
export const MAX_OPEN_OFFERS = 500;
// A pairing younger than this (SR-03): only YOUNG_PAIRING_URGENT_PER_HOUR of
// its radar's emergencies and tests reach the phone in an hour, counted for
// that pairing alone (pairings.urgent_*), so a busy older radar on the same
// phone doesn't use them up. A minted radar paired through a link sent to a
// stranger could otherwise send them 60 time-sensitive alerts an hour.
// Open codes from settled radars (budget.js) are neither capped per network
// nor pushed out by newer ones.
export const YOUNG_PAIRING_S = 86400;
export const YOUNG_PAIRING_URGENT_PER_HOUR = 5;
// A pairing neither side has shown any sign of life in for this long is
// forgotten by the daily cleanup (cleanup.js).
export const PAIRING_IDLE_S = 90 * 86400;

export function cleanPhoneName(v) {
  if (typeof v !== 'string') return null;
  // 40 UTF-16 units; a cut through an emoji leaves half of it, which is
  // dropped, and the end is trimmed again (the app cuts the same way).
  const t = v.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]/g, '').trim().slice(0, 40)
    .replace(/[\ud800-\udbff]$/, '').trim();
  return t || null;
}

// Push (roadmap 2.1).
// 'approach' is an aircraft about to pass over the radar; 'approach_me', one
// about to pass over the phone itself (roadmap 2.7).
//
// 'near_radar' and 'near_me' (#44) aren't kinds of event but where the
// nearby alerts (notable, low_overhead, helicopter) are about: the radar,
// the phone, or both. A phone with neither -- every phone before #44 --
// gets the radar's, as it always did.
export const PUSH_KINDS = ['emergency', 'notable', 'low_overhead', 'helicopter', 'approach', 'approach_me',
  'near_radar', 'near_me'];
// Where a phone wants the approach countdown to start (#307), in statute
// miles. Not alerts either: a list with nothing else asks for nothing, and a
// phone that names none gets the radar's time rule, as before.
const APPROACH_AT = { approach_5mi: 5, approach_10mi: 10, approach_20mi: 20 };
export const APPROACH_MILES = Object.values(APPROACH_AT);
export const approachMiles = kinds => APPROACH_AT[kinds.find(k => Object.hasOwn(APPROACH_AT, k))] || 0;
// Whether a phone that chose `miles` gets the radar's approach `e`: the one
// of its own rule, or the time rule's while its radar does not run that
// distance yet. An older radar names no rule.
export const itsRule = (e, miles) => e.within_mi === undefined || e.within_mi === (e.rules.includes(miles) ? miles : 0);
// The approaches to the radar, which a phone whose nearby alerts are about
// where it is alone does not take (2026-12-20).
export const takesRadarApproach = kinds => kinds.includes('approach') && (kinds.includes('near_radar') || !kinds.includes('near_me'));
export const wantsAnything = kinds => kinds.some(k => !Object.hasOwn(APPROACH_AT, k));
export const NEARBY_KINDS = ['notable', 'low_overhead', 'helicopter'];

// Phone locations (roadmap 2.7): encrypted on the phone, for one radar.
// iOS says where the phone is only when it moves, so a phone that sits still
// is still where its last position says (2026-12-20: was 6 hours, which left
// a phone at home with no alerts after 6 hours of not moving).
export const LOCATION_TTL_S = 7 * 86400;    // older than this, it no longer says where the phone is
export const LOCATION_MIN_GAP_S = 20;        // significant-change updates come minutes apart
export const LOCATION_BLOB_MAX = 400;        // a 32-byte key, 12-byte nonce, ~100 bytes of JSON, 16-byte tag
export const BOX_KEY_CONTEXT = 'stratoscan-boxkey-v1:';
export const PUSHES_PER_HOUR = 30;      // per phone, ordinary alerts
export const PUSHES_PER_HOUR_HARD = 60; // per phone, everything: emergencies and tests go past the
                                        // ordinary cap, but a misbehaving unit still cannot flood a phone
export const PUSHES_PER_BATCH = 3;      // per phone per request; the rest become one summary. Bounds the
                                        // outbound requests one invocation makes (Workers free plan: 50)

// Watch alerts with the app closed (#156; watches.js). A sealed list is
// padded by the phone to a multiple of 2 KB, so it has one of eight lengths,
// and a sealed alert always has one: a size says next to nothing.
export const WATCH_BLOB_LENGTHS = [2898, 5628, 8359, 11090, 13820, 16551, 19282, 22012];
export const WATCH_BODY_MAX = 22_528;        // POST /v1/phone/watches only; everything else keeps MAX_BODY
export const WATCH_TTL_S = 7 * 86400;        // from each write; a request can't name another
export const WATCH_MIN_GAP_S = 5;
// Lists held at once, for everyone: every phone of MAX_UNITS radars. At most
// about 31 KB each (the longest list and one SHOWN_BLOB), so 155 MB of the
// free plan's 500 MB. When it is full, expired lists make room, and for a phone
// paired at least YOUNG_PAIRING_S the oldest of those paired since.
export const MAX_WATCH_LISTS = 5000;
export const WATCH_ALERT_BLOB = 764;
export const WATCH_ALERTS_PER_HOUR = 20;     // per phone, a try Apple didn't accept included
export const WATCH_ALERTS_PER_HOUR_YOUNG = 5;   // while the pairing is under YOUNG_PAIRING_S
export const WATCH_SENT_KEEP_S = 86400;      // an alert's opaque key, and its sealed part if not collected; then unused,
                                             // and deleted by the hourly cleanup
export const WATCH_MISSED_MAX = 10;          // sealed alerts in one answer, newest first
export const WATCH_ACK_MAX = 20;
export const SHOWN_BLOB = 8274;              // the flights added at a radar's screen, sealed to one phone (#212): one size
export const SHOWN_BODY_MAX = 9216;          // POST /v1/unit/shown only
export const WATCH_PUSH_TTL_S = 6 * 3600;    // how long Apple keeps trying

export function cleanKinds(v) {
  if (v === undefined) return [...PUSH_KINDS];
  if (!Array.isArray(v)) return null;
  const known = v.filter(k => !RETIRED_KINDS.includes(k));
  const out = [...new Set(known)].filter(k => PUSH_KINDS.includes(k) || Object.hasOwn(APPROACH_AT, k));
  if (out.length !== known.length) return null;
  // One distance at most: the smallest.
  const at = Object.keys(APPROACH_AT).find(k => out.includes(k));
  return out.filter(k => PUSH_KINDS.includes(k) || k === at);
}

// A public address for managed radars, set up for someone else (#48,
// 2026-12-05; tailnet.js). Each key is single use, pre-authorized, tagged, and expires
// in TAILNET_KEY_EXPIRY_S if unused.
export const TAILNET_TAG = 'tag:stratoscan';
export const TAILNET_KEY_EXPIRY_S = 600;
// Per radar id: the first key, and one more if its answer was lost or the
// join failed, only within TAILNET_RETRY_WINDOW_S of the first. Never after
// the radar said it joined. An hour, not 15 minutes (2026-12-05 review): a
// radar told "error" waits up to 15 minutes before it asks again, and that
// second ask has to land inside the window. The maintainer can allow a
// radar that ran out and never joined one more go on /fleet.
export const TAILNET_MAX_ISSUES = 2;
export const TAILNET_RETRY_WINDOW_S = 60 * 60;
// Radars nobody has approved, kept so /fleet has a name to approve; a flood
// pushes out its own oldest, and never holds up an approved radar.
export const TAILNET_MAX_PENDING = 50;
export const TAILNET_ISSUES_PER_DAY = 10;          // relay-wide, keys not radars
// Keys out plus radars joined. A wrangler var of the same name overrides
// it: keep it under the tagged-device limit of the tailnet's plan.
export const TAILNET_MAX_GRANTS = 45;
export const TAILNET_ASK_MIN_S = 60;               // a radar asks every 2 minutes at most
// The maintainer's phone counts only if it paired from TAILNET_PAIR_GRACE_S
// before the radar's first ask to TAILNET_PAIR_WINDOW_S after it. Mostly
// after (2026-12-05 review): the first ask is the radar's word, and the give
// flag is only a request, so a pairing made long before it proves nothing
// about the radar being built as a managed one. Root on the card of a radar the
// maintainer paired with to test or to help set up could touch the flag and
// ask the next morning. The short grace covers pairing just before the
// radar's setup finished and it first asked.
export const TAILNET_PAIR_GRACE_S = 30 * 60;
export const TAILNET_PAIR_WINDOW_S = 24 * 3600;
// Each call to Tailscale. A key can take three (revoke the last key, a
// token, the key), and the radar waits 10 s for the whole answer
// (deploy/pairing.py TIMEOUT_S): an answer it never hears is a key spent
// (2026-12-05 review), so the three fit inside that with room for D1.
export const TAILNET_API_TIMEOUT_MS = 3_000;
// Tailscale refused the client's secret: "off" for this long, not a retry
// from every radar.
export const TAILNET_AUTH_FAIL_PAUSE_S = 600;
// A waiting row nobody approved, from a radar silent this long, is forgotten.
export const TAILNET_WAITING_KEEP_S = 30 * 86400;
