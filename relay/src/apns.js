// Apple Push Notification service, token-based (roadmap 2.1).
//
// The .p8 signing key lives only in the relay's secrets (APNS_KEY), set by
// the maintainer with `wrangler secret put`; units never hold anything that
// can push. Key id, team id and topic are not secret (wrangler.toml [vars]).
//
// APNs speaks only HTTP/2. A Worker's fetch() is HTTP/1.1 to Cloudflare's
// edge, which talks HTTP/2 to Apple on its behalf -- so this works deployed,
// and cannot be exercised against Apple from a local runtime.

import { WATCH_PUSH_TTL_S } from './limits.js';

const enc = new TextEncoder();
const b64url = bytes => btoa(String.fromCharCode(...new Uint8Array(bytes)))
  .replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');

let cached = null;   // { jwt, iat, keyId }: Apple wants one token reused for 20-60 minutes

async function signingKey(pem) {
  const b64 = String(pem).replace(/-----[^-]+-----/g, '').replace(/\s+/g, '');
  const der = Uint8Array.from(atob(b64), c => c.charCodeAt(0));
  return crypto.subtle.importKey('pkcs8', der, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);
}

export async function providerToken(env, nowS) {
  if (cached && cached.keyId === env.APNS_KEY_ID && nowS - cached.iat < 45 * 60) return cached.jwt;
  const header = b64url(enc.encode(JSON.stringify({ alg: 'ES256', kid: env.APNS_KEY_ID })));
  const claims = b64url(enc.encode(JSON.stringify({ iss: env.APNS_TEAM_ID, iat: nowS })));
  const key = await signingKey(env.APNS_KEY);
  // WebCrypto's ECDSA signature is already the raw r||s form JWS wants.
  const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, enc.encode(`${header}.${claims}`));
  cached = { jwt: `${header}.${claims}.${b64url(sig)}`, iat: nowS, keyId: env.APNS_KEY_ID };
  return cached.jwt;
}

export const configured = env => !!(env.APNS_KEY && env.APNS_KEY_ID && env.APNS_TEAM_ID && env.APNS_TOPIC);

// How long Apple is waited on (#86, 2026-10-26). A push had no limit: a
// stalled api.push.apple.com held the app's test button until the phone gave
// up and blamed its own connection, and held every later phone's alerts. One
// push now gives up after sendMs; one delivery, all its phones together,
// after deliveryMs, well inside the 30 s Cloudflare allows after a reply.
// A watch alert (#156) waits watchMs: the radar gives up on the relay at 10 s.
export const tune = { sendMs: 10_000, deliveryMs: 20_000, watchMs: 6_000 };   // tests shorten them

// Sends one notification. Returns { ok, status, reason, dead } -- dead means
// the token will never work again (the app was deleted, or the token is
// for the other environment) and should be forgotten.
export async function send(env, phone, notification, nowS, fetchImpl = fetch, timeoutMs = tune.sendMs) {
  const host = phone.env === 'sandbox' ? 'api.sandbox.push.apple.com' : 'api.push.apple.com';
  const live = notification.liveActivity === true;
  const headers = {
    authorization: `bearer ${await providerToken(env, nowS)}`,
    // Live Activity pushes have their own type and topic.
    'apns-topic': live ? `${env.APNS_TOPIC}.push-type.liveactivity` : env.APNS_TOPIC,
    'apns-push-type': live ? 'liveactivity' : 'alert',
    // `priority` and `ttlS` when a notification names its own (#156).
    'apns-priority': String(notification.priority ?? (notification.urgent ? 10 : 5)),
    // A stale "helicopter nearby" is worse than none.
    'apns-expiration': String(nowS + (notification.ttlS ?? (notification.urgent ? 3600 : 600))),
  };
  if (notification.collapseId) headers['apns-collapse-id'] = notification.collapseId.slice(0, 64);
  let r;
  try {
    // The signal covers Apple's reply body too, read below.
    r = await fetchImpl(`https://${host}/3/device/${notification.token || phone.token}`, {
      method: 'POST', headers, body: JSON.stringify(notification.payload), signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (e) {
    const late = e && (e.name === 'TimeoutError' || e.name === 'AbortError');
    return { ok: false, status: 0, reason: late ? 'timed out' : 'unreachable', dead: false };
  }
  if (r.status === 200) return { ok: true, status: 200 };
  let reason = '';
  try { reason = (await r.json()).reason || ''; } catch { /* no body, or it never came */ }
  const dead = r.status === 410 || (r.status === 400 && ['BadDeviceToken', 'DeviceTokenNotForTopic'].includes(reason));
  return { ok: false, status: r.status, reason, dead };
}

// ---- what a notification says --------------------------------------------------
// Aircraft only, like the event it comes from: never a position.

const ft = n => `${Number(n).toLocaleString('en-US')} ft`;

// What it is and where it is going first, then whose, how high and how far,
// and the callsign last (#59): "Boeing 737 Max 8 · Miami → Newark · American
// Airlines · 24,200 ft · 9 mi NE (AAL1801)". A callsign means little to the
// person reading it; the type and the route mean a lot.
function details(e) {
  const who = e.flight || e.reg || e.hex?.toUpperCase();
  const parts = [e.type, e.route, e.operator].filter(Boolean);
  if (typeof e.alt_ft === 'number') parts.push(e.alt_ft <= 0 ? 'on the ground' : ft(e.alt_ft));
  if (typeof e.dist_nm === 'number') {
    const mi = e.dist_nm * 1.15078;
    parts.push(`${mi < 1 ? 'under a mile' : `${Math.round(mi)} mi`}${e.dir ? ' ' + e.dir : ''}`);
  }
  const body = parts.join(' · ');
  if (!who) return body;
  return body ? `${body} (${who})` : who;
}

// A nearby alert measured from the phone (#44) says so: "near you".
const TITLES = {
  emergency: e => `Emergency${e.squawk ? ` · squawk ${e.squawk}` : ''}`,
  notable: e => `${e.label || 'Notable aircraft'}${e.phone ? ' near you' : ''}`,
  low_overhead: e => (e.phone ? 'Low overhead near you' : 'Low overhead'),
  helicopter: e => (e.phone ? 'Helicopter near you' : 'Helicopter nearby'),
  test: () => 'StratoScan test',
};

export function notificationFor(event, unit) {
  const title = (TITLES[event.kind] || (() => 'StratoScan'))(event);
  let body = event.kind === 'test' ? (event.label || 'Notifications from this radar are working.') : details(event);
  if (event.kind === 'emergency' && event.label) body = `${event.label[0].toUpperCase()}${event.label.slice(1)} · ${body}`;
  return {
    urgent: event.kind === 'emergency',
    collapseId: event.hex ? `${event.kind}-${event.hex}` : undefined,
    payload: {
      aps: {
        alert: { title, body },
        sound: event.kind === 'emergency' ? 'default' : undefined,
        'thread-id': unit,
        'interruption-level': event.kind === 'emergency' ? 'time-sensitive' : 'active',
        // The app's notification service extension attaches the airline's
        // logo (#60), fetched on the phone from the airline's own site.
        'mutable-content': 1,
      },
      stratoscan: { unit, kind: event.kind, hex: event.hex, flight: event.flight, operator: event.operator },
    },
  };
}

// When one request carries more alerts than a phone should get at once.
export function summaryFor(n, unit) {
  return {
    urgent: false,
    collapseId: `summary-${unit.slice(0, 20)}`,
    payload: {
      aps: { alert: { title: 'More aircraft', body: `${n} more alert${n === 1 ? '' : 's'} from this radar` },
             'thread-id': unit, 'interruption-level': 'passive' },
      stratoscan: { unit, kind: 'summary' },
    },
  };
}

// A watch alert (#156; watches.js). The words, priority and lifetime are the
// same for every one, so none of them says which moment it was. The app's
// notification extension opens `blob` and writes the real text.
export function watchNotification(key, blob) {
  return {
    priority: 10,
    ttlS: WATCH_PUSH_TTL_S,
    collapseId: key,
    payload: {
      aps: {
        alert: { title: 'StratoScan', body: 'A flight or aircraft has news' },
        sound: 'default',
        'thread-id': 'watch',
        'interruption-level': 'active',
        'mutable-content': 1,
      },
      stratoscan: { kind: 'watch', key, blob },
    },
  };
}

// To the maintainer, about a radar (quiet.js). Kept a day by Apple for a
// phone that is off: the news doesn't go stale as an aircraft's does.
export function quietNotification(title, body) {
  return {
    priority: 10,
    ttlS: 86400,
    payload: {
      aps: { alert: { title, body }, sound: 'default', 'thread-id': 'quiet', 'interruption-level': 'active' },
      stratoscan: { kind: 'quiet' },
    },
  };
}

// ---- Live Activity: an aircraft about to pass over ------------------------------
// ContentState and Attributes mirror ios/Shared/ApproachActivity.swift exactly.
// The card counts down on the phone by itself; the relay only starts and ends it.

const POINTS = ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'];
const point = (deg) => POINTS[Math.round(((deg % 360) + 360) % 360 / 45) % 8];

// Where it's coming from and heading, from its track (roadmap 3.4).
export function travel(e) {
  if (!Number.isInteger(e.trk)) return null;
  return { from: point(e.trk + 180), to: point(e.trk) };
}

function approachState(e, nowS, passed) {
  const s = { etaUnix: nowS + (e.eta_s || 0), passed };
  if (typeof e.alt_ft === 'number') s.altFt = e.alt_ft;
  if (typeof e.dist_nm === 'number') s.distNm = e.dist_nm;
  if (e.dir) s.dir = e.dir;
  const t = travel(e);
  if (t) { s.trk = e.trk; s.from = t.from; s.to = t.to; }
  return s;
}

export function approachStart(e, unit, startToken, nowS) {
  const who = e.flight || e.reg || e.hex.toUpperCase();
  return {
    liveActivity: true,
    urgent: true,
    token: startToken,
    payload: {
      aps: {
        timestamp: nowS,
        event: 'start',
        'attributes-type': 'ApproachAttributes',
        // about: whose position it's approaching -- the radar, or this phone
        // itself (roadmap 2.7). route and operator (#225): iPhone shows no
        // alert text for a Live Activity push, so the card needs them itself.
        // Both already capped by cleanEvent; older apps ignore them.
        attributes: { unit, hex: e.hex, callsign: who, type: e.type || '', reason: e.label || '', about: e.phone ? 'you' : 'radar',
                      route: e.route || '', operator: e.operator || '' },
        'content-state': approachState(e, nowS, false),
        'stale-date': nowS + (e.eta_s || 0) + 120,
        alert: { title: `${e.label || 'Aircraft'} approaching${e.phone ? ' you' : ''}`, body: `${e.type || who}${e.route ? ' · ' + e.route : ''} · ${travel(e) ? `coming from the ${travel(e).from}, heading ${travel(e).to} · ` : ''}overhead in about ${Math.max(1, Math.round((e.eta_s || 0) / 60))} min${e.type ? ` (${who})` : ''}` },
      },
    },
  };
}

// The card stays `keepS` more, saying the aircraft passed; 0 takes it down now.
export function approachEnd(e, activityToken, nowS, keepS = 120) {
  return {
    liveActivity: true,
    urgent: false,
    token: activityToken,
    payload: {
      aps: {
        timestamp: nowS,
        event: 'end',
        'content-state': { etaUnix: nowS, passed: true },
        'dismissal-date': nowS + keepS,
      },
    },
  };
}
