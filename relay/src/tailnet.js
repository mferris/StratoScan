// A public address for managed radars, and only those (#48, 2026-12-05). A
// managed radar is one the maintainer sets up for someone else.
//
// POST /v1/unit/tailnet               signed by a unit; asks for, or reports on, a one-time key
// POST /fleet/tailnet/approve         the maintainer approves one waiting radar (/fleet)
// POST /fleet/tailnet/forget          the maintainer retires a row (/fleet)
// POST /fleet/tailnet/phone           the maintainer marks a phone as theirs, or not (/fleet)
//
// A radar built from an image for managed radars (/etc/stratoscan/give) asks
// here during first setup for a pre-authorized, single-use auth key tagged
// tag:stratoscan, joins the maintainer's tailnet with it, and turns its
// public address (Funnel) on. Nothing secret is on the radar or in the
// image: anyone can build an image from this public code with the flag set,
// so the flag only asks. The relay decides, from things only the
// maintainer controls:
//
//   - one of the maintainer's own phones (owner_phones, marked on /fleet)
//     paired with this radar from TAILNET_PAIR_GRACE_S before its first ask
//     to TAILNET_PAIR_WINDOW_S after it. Pairing needs the one-time code on
//     the radar's own screen, so this means the maintainer had the radar in
//     front of them while it was already asking (and listed as waiting on
//     /fleet), or within minutes of it starting to. A pairing from before
//     that doesn't count: the first ask is the radar's own word, so an
//     earlier pairing with a radar that wasn't built as a managed one (one
//     paired to test, or to help someone) would let root on its card touch the flag
//     and be approved (2026-12-05 review);
//   - or an Approve click on /fleet, behind FLEET_TOKEN, for a radar that
//     was erased away from the maintainer (an erase gives the radar a new
//     id: pairing.forget_everything retires its key), or that used up its
//     two keys without joining.
//
// Whoever can mint keys is the OAuth client in the Worker's secrets
// (TS_OAUTH_CLIENT_ID, TS_OAUTH_CLIENT_SECRET), scoped to auth_keys and the
// one tag. With either unset every radar is told "off". The relay keeps
// Tailscale's id for each key it made, never the key.
//
// What this can't stop, and docs/managed-radars.md says so: root on a managed
// radar's SD card can read the key in the few seconds before it is used, or
// use the node afterwards, to put another machine on the tailnet as tag:stratoscan
// and publish it with Funnel. The ACL wall (no rule with the tag as source)
// is what keeps that machine from reaching anything; the key is single use,
// expires in TAILNET_KEY_EXPIRY_S, and each radar id gets at most
// TAILNET_MAX_ISSUES of them, within TAILNET_RETRY_WINDOW_S of the first.
// Revoking the first key when a second is made does not remove a node the
// first key already made, so root on the card can end up with two nodes;
// TAILNET_ISSUES_PER_DAY counts keys, the second included.
// "joined" is the radar's word: the client has no devices scope, so the
// relay can't see the tailnet's machines (the maintainer checks the console).
import {
  TAILNET_KEY_EXPIRY_S, TAILNET_MAX_ISSUES, TAILNET_RETRY_WINDOW_S, TAILNET_MAX_PENDING,
  TAILNET_ISSUES_PER_DAY, TAILNET_MAX_GRANTS, TAILNET_ASK_MIN_S, TAILNET_PAIR_WINDOW_S,
  TAILNET_TAG, TAILNET_API_TIMEOUT_MS, TAILNET_AUTH_FAIL_PAUSE_S, TAILNET_PAIR_GRACE_S,
} from './limits.js';
import { sha256Hex } from './auth.js';
import { settledUnit } from './budget.js';

const API = 'https://api.tailscale.com/api/v2';
const RE_NAME = /^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$/;
const RE_WHY = /^[a-z0-9_]{1,40}$/;

// The relay's answer to a radar is always 200 with a state (pairing.py
// turns anything else into a bare error), except for a malformed request.
const ASKS = ['key', 'joined', 'failed', 'reset'];

export function configured(env) {
  return !!(env.TS_OAUTH_CLIENT_ID && env.TS_OAUTH_CLIENT_SECRET);
}

// The most managed radars the plan allows: a wrangler var can change it without a
// code change, since plans change.
const maxGrants = env => {
  const n = Number(env.TAILNET_MAX_GRANTS);
  return Number.isInteger(n) && n > 0 ? n : TAILNET_MAX_GRANTS;
};

// A name that says nothing about the radar or its owner: six hex digits of
// a hash of its id. A unit id has capitals and '_', which a Tailscale
// hostname can't.
export async function tailnetHostname(unit, len = 6) {
  return 'stratoscan-' + (await sha256Hex(new TextEncoder().encode('stratoscan-tailnet-v1:' + unit))).slice(0, len);
}

// ---- Tailscale's API ------------------------------------------------------
// Through env.TS_FETCH in tests, as APNS_FETCH and NET_FETCH are. Its status
// code is all that is ever logged: never a body, a key or the secret.

const fetchTs = env => env.TS_FETCH || fetch;
let token = { value: null, until: 0 };
// A token endpoint that refused the client (revoked or expired secret): the
// radars are told "off" for a while rather than each retry trying again.
let authFailedUntil = 0;

export function _resetForTests() {
  token = { value: null, until: 0 };
  authFailedUntil = 0;
}

class TsError extends Error {
  constructor(what, status) {
    super(`${what}: HTTP ${status}`);
    this.status = status;
    this.what = what;
  }
}

async function tsToken(env, now) {
  if (token.value && now < token.until) return token.value;
  const body = new URLSearchParams({
    client_id: env.TS_OAUTH_CLIENT_ID, client_secret: env.TS_OAUTH_CLIENT_SECRET, grant_type: 'client_credentials',
  });
  const r = await fetchTs(env)(`${API}/oauth/token`, {
    method: 'POST', headers: { 'Content-Type': 'application/x-www-form-urlencoded' }, body,
    signal: AbortSignal.timeout(TAILNET_API_TIMEOUT_MS),
  });
  if (!r.ok) throw new TsError('token', r.status);
  const d = await r.json();
  if (!d || typeof d.access_token !== 'string') throw new TsError('token', 0);
  const life = Number.isFinite(d.expires_in) ? d.expires_in : 3600;
  token = { value: d.access_token, until: now + Math.max(0, life - 300) };
  return token.value;
}

async function mintKey(env, hostname, now) {
  const bearer = await tsToken(env, now);
  const r = await fetchTs(env)(`${API}/tailnet/-/keys`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${bearer}`, 'Content-Type': 'application/json' },
    // '-' is the client's own tailnet, so its name is never in this code.
    body: JSON.stringify({
      capabilities: { devices: { create: { reusable: false, ephemeral: false, preauthorized: true, tags: [TAILNET_TAG] } } },
      expirySeconds: TAILNET_KEY_EXPIRY_S,
      // Letters, digits and hyphens only, which every version of the API takes.
      description: hostname,
    }),
    signal: AbortSignal.timeout(TAILNET_API_TIMEOUT_MS),
  });
  if (!r.ok) throw new TsError('key', r.status);
  const d = await r.json();
  if (!d || typeof d.key !== 'string' || !d.key.startsWith('tskey-') || typeof d.id !== 'string') throw new TsError('key', 0);
  return { id: d.id.slice(0, 64), key: d.key };
}

// Best effort: a key already used, expired or gone is the same as revoked.
async function revokeKey(env, id, now) {
  if (!id) return;
  try {
    const bearer = await tsToken(env, now);
    const r = await fetchTs(env)(`${API}/tailnet/-/keys/${encodeURIComponent(id)}`, {
      method: 'DELETE', headers: { Authorization: `Bearer ${bearer}` },
      signal: AbortSignal.timeout(TAILNET_API_TIMEOUT_MS),
    });
    if (!r.ok && r.status !== 404) console.log(`tailnet: revoking a key: HTTP ${r.status}`);
  } catch (e) {
    console.log(`tailnet: revoking a key: ${e instanceof TsError ? e.message : 'no answer'}`);
  }
}

// ---- who may have a key ---------------------------------------------------

// The maintainer's phone paired with this radar close enough to its first
// ask: [first ask - grace, first ask + window]. A pairing's `created` is
// its first time; an erase retires the radar's id, so a radar set up again
// is a new id with new pairings.
async function ownerPairing(db, unit, requested) {
  return db.prepare(
    `SELECT p.phone FROM pairings p JOIN owner_phones o ON o.phone = p.phone
      WHERE p.unit = ?1 AND p.created >= ?2 AND p.created <= ?3 ORDER BY p.created LIMIT 1`
  ).bind(unit, requested - TAILNET_PAIR_GRACE_S, requested + TAILNET_PAIR_WINDOW_S).first();
}

// Keys, not radars (2026-12-05 review): a radar's second key counts too.
// `issued` is a row's first key, so a second key late in its hour is
// counted with the day of the first; near enough for a cap.
async function issuedToday(db, now) {
  const { n } = await db.prepare('SELECT COALESCE(SUM(issues), 0) AS n FROM tailnet_grants WHERE issued > ?').bind(now - 86400).first();
  return n;
}

async function grantsInUse(db) {
  const { n } = await db.prepare("SELECT COUNT(*) AS n FROM tailnet_grants WHERE state IN ('issued', 'joined')").first();
  return n;
}

// ---- the radar's request --------------------------------------------------

function shapeRefusal(p, json) {
  const keys = Object.keys(p);
  if (p.v !== 1 || !ASKS.includes(p.ask)) return json(400, { error: 'expected {"v":1,"ask":"key|joined|failed|reset"}' });
  const allowed = { key: [], joined: ['name'], failed: ['why'], reset: [] }[p.ask];
  if (keys.some(k => k !== 'v' && k !== 'ask' && !allowed.includes(k))) return json(400, { error: 'unexpected field' });
  if (p.name !== undefined && (typeof p.name !== 'string' || !RE_NAME.test(p.name))) return json(400, { error: 'bad name' });
  if (p.why !== undefined && (typeof p.why !== 'string' || !RE_WHY.test(p.why))) return json(400, { error: 'bad why' });
  return null;
}

export function tailnetRoutes({ json, signedJson, nowS, maintainer, needAuth, esc, ago }) {
  const answer = obj => json(200, obj);

  // What a radar's ask:"key" comes to, decided before anything is written
  // (signedJson's `check`). `plan.write` says what to do afterwards.
  async function decideKey(env, unit, row, now, plan) {
    const db = env.DB;
    if (row && ['joined', 'erased', 'forgotten'].includes(row.state)) return answer({ state: 'used' });
    if (row && row.state === 'issued') {
      // The radar didn't get its answer, or its join failed: one more key,
      // soon after the first, and the one before it revoked. Never after
      // the radar said it joined, and never later on, so a card's holder
      // can't draw keys from here.
      if (row.issues >= TAILNET_MAX_ISSUES || now - row.issued > TAILNET_RETRY_WINDOW_S) return answer({ state: 'used' });
      // The day's cap holds for a second key as well (2026-12-05 review).
      if (await issuedToday(db, now) >= TAILNET_ISSUES_PER_DAY) return answer({ state: 'busy', retry: 600 });
      plan.write = 'mint';
      return null;
    }
    // A radar asking faster than it should is told what it was told last.
    if (row && now - row.last_ask < TAILNET_ASK_MIN_S) {
      return answer({ state: 'waiting', hostname: row.hostname, retry: TAILNET_ASK_MIN_S });
    }
    const requested = row ? row.requested : now;
    let approvedBy = row && row.approved ? row.approved_by : null;
    if (!approvedBy) {
      const owner = await ownerPairing(db, unit, requested);
      if (owner) approvedBy = 'phone ' + owner.phone.slice(0, 8);
    }
    if (!approvedBy) {
      // Not (yet) one of the maintainer's: recorded, so /fleet has a name to
      // approve, and the radar keeps asking. Strangers' asks can't crowd out
      // a managed radar: an approved one is never refused for this.
      plan.write = row ? 'touch' : 'insert';
      return null;
    }
    if (await issuedToday(db, now) >= TAILNET_ISSUES_PER_DAY || await grantsInUse(db) >= maxGrants(env)) {
      return answer({ state: 'busy', retry: 3600 });
    }
    plan.write = 'mint';
    plan.approvedBy = approvedBy;
    return null;
  }

  async function unitTailnet(request, env) {
    const db = env.DB;
    const now = nowS();
    const plan = { write: null, row: null };
    const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) => {
      const bad = shapeRefusal(p, json);
      if (bad) return bad;
      plan.row = await db.prepare('SELECT * FROM tailnet_grants WHERE unit = ?').bind(a.unit).first();
      const row = plan.row;
      if (p.ask === 'key') {
        if (!configured(env) || now < authFailedUntil) return answer({ state: 'off' });
        return decideKey(env, a.unit, row, now, plan);
      }
      if (p.ask === 'joined') {
        if (!row || row.state !== 'issued') return answer({ state: row ? (row.state === 'joined' ? 'joined' : 'used') : 'none' });
        plan.write = 'joined';
        return null;
      }
      if (p.ask === 'failed') {
        // Only for a key just handed out: it is revoked, and the next ask
        // may have one more (decideKey's rule).
        if (!row || row.state !== 'issued' || now - row.issued > TAILNET_RETRY_WINDOW_S) return answer({ state: 'used' });
        plan.write = 'failed';
        return null;
      }
      // reset: the radar is being erased. Its id is retired with it, so this
      // only tidies the row and revokes whatever key it last had.
      if (!row || row.state === 'erased') return answer({ state: 'ok' });
      plan.write = 'reset';
      return null;
    }, async (d, a, p, t) => (plan.write === 'insert' && !(await settledUnit(d, a.unit, t)) ? 1 : 0));
    if (error) return error;
    const unit = auth.unit;
    const row = plan.row;

    if (plan.write === 'insert' || plan.write === 'touch') {
      let hostname = row && row.hostname;
      if (!row) {
        // The table holds at most TAILNET_MAX_PENDING radars nobody has
        // approved: a flood pushes out its own oldest.
        const { n } = await db.prepare("SELECT COUNT(*) AS n FROM tailnet_grants WHERE state = 'waiting' AND approved IS NULL").first();
        if (n >= TAILNET_MAX_PENDING) {
          await db.prepare(
            `DELETE FROM tailnet_grants WHERE unit IN (SELECT unit FROM tailnet_grants
               WHERE state = 'waiting' AND approved IS NULL ORDER BY last_ask ASC LIMIT ?)`
          ).bind(n - TAILNET_MAX_PENDING + 1).run();
        }
        for (const len of [6, 8, 10, 12]) {
          const name = await tailnetHostname(unit, len);
          const taken = await db.prepare('SELECT 1 FROM tailnet_grants WHERE hostname = ?').bind(name).first();
          if (!taken) { hostname = name; break; }
        }
        if (!hostname) return answer({ state: 'busy', retry: 3600 });
        await db.prepare(
          `INSERT INTO tailnet_grants (unit, hostname, state, requested, last_ask) VALUES (?1, ?2, 'waiting', ?3, ?3)
           ON CONFLICT(unit) DO UPDATE SET last_ask = ?3`
        ).bind(unit, hostname, now).run();
      } else {
        await db.prepare('UPDATE tailnet_grants SET last_ask = ? WHERE unit = ?').bind(now, unit).run();
      }
      return answer({ state: 'waiting', hostname, retry: 120 });
    }

    if (plan.write === 'mint') {
      let hostname = row && row.hostname;
      if (!row) {
        hostname = await tailnetHostname(unit);
        if (await db.prepare('SELECT 1 FROM tailnet_grants WHERE hostname = ?').bind(hostname).first()) {
          hostname = await tailnetHostname(unit, 10);
        }
        await db.prepare(
          `INSERT INTO tailnet_grants (unit, hostname, state, requested, last_ask) VALUES (?1, ?2, 'waiting', ?3, ?3)
           ON CONFLICT(unit) DO NOTHING`
        ).bind(unit, hostname, now).run();
      }
      const again = row && row.state === 'issued';
      // Claimed in one step before Tailscale is asked, so two asks at once
      // can't both mint.
      const claimed = await db.prepare(
        `UPDATE tailnet_grants SET state = 'issued', issues = issues + 1, last_ask = ?2,
            issued = CASE WHEN ?3 THEN issued ELSE ?2 END,
            approved = COALESCE(approved, ?2), approved_by = COALESCE(approved_by, ?4), problem = NULL
          WHERE unit = ?1 AND issues = ?5 AND state = ?6 RETURNING key_id`
      ).bind(unit, now, again ? 1 : 0, plan.approvedBy || 'fleet', row ? row.issues : 0, row ? row.state : 'waiting').first();
      if (!claimed) return answer({ state: 'busy', retry: 120 });
      try {
        if (claimed.key_id) await revokeKey(env, claimed.key_id, now);
        const minted = await mintKey(env, hostname, now);
        await db.prepare('UPDATE tailnet_grants SET key_id = ? WHERE unit = ?').bind(minted.id, unit).run();
        console.log(`tailnet: a key for ${hostname} (${plan.approvedBy || row.approved_by || 'approved'})`);
        return answer({ state: 'issued', key: minted.key, hostname, expires: now + TAILNET_KEY_EXPIRY_S });
      } catch (e) {
        const status = e instanceof TsError ? e.status : 0;
        const problem = status === 401 || status === 403 ? 'credentials rejected' : `tailscale ${status || 'no answer'}`;
        console.log(`tailnet: could not make a key for ${hostname}: ${problem}`);
        if (status === 401 || status === 403) authFailedUntil = now + TAILNET_AUTH_FAIL_PAUSE_S;
        token = { value: null, until: 0 };
        // Nothing was handed out: the row goes back to where it was.
        await db.prepare(
          `UPDATE tailnet_grants SET state = ?2, issues = issues - 1, issued = ?3, problem = ?4 WHERE unit = ?1`
        ).bind(unit, row ? row.state : 'waiting', row ? row.issued : null, problem).run();
        // 'error' asks again in 5 minutes (the radar may wait longer, up to
        // 15), well inside TAILNET_RETRY_WINDOW_S for a radar on its second.
        return answer({ state: status === 401 || status === 403 ? 'off' : 'error', retry: 300 });
      }
    }

    if (plan.write === 'joined') {
      await db.prepare("UPDATE tailnet_grants SET state = 'joined', joined = ?2, joined_name = ?3 WHERE unit = ?1")
        .bind(unit, now, payload.name || null).run();
      return answer({ state: 'joined' });
    }
    if (plan.write === 'failed') {
      await db.prepare('UPDATE tailnet_grants SET problem = ? WHERE unit = ?').bind(`join failed: ${payload.why || 'unknown'}`, unit).run();
      if (row.key_id) await revokeKey(env, row.key_id, now);
      return answer({ state: 'ok' });
    }
    // reset
    await db.prepare("UPDATE tailnet_grants SET state = 'erased', problem = NULL WHERE unit = ?").bind(unit).run();
    if (row.key_id && configured(env)) await revokeKey(env, row.key_id, now);
    return answer({ state: 'ok' });
  }

  // ---- the maintainer's /fleet --------------------------------------------

  const sameSite = request => {
    const origin = request.headers.get('Origin');
    return origin && origin === new URL(request.url).origin;
  };

  async function fleetPost(request, env, pathname) {
    const state = maintainer(request, env);
    if (state !== 'ok') return needAuth(state);
    // Browsers resend Basic credentials to any page that posts here (as
    // /fleet/name): only this site's own forms.
    if (!sameSite(request)) return new Response('cross-site request refused\n', { status: 403 });
    const form = await request.formData();
    const db = env.DB;
    const now = nowS();
    if (pathname === '/fleet/tailnet/approve') {
      // A radar still waiting, or one that had its keys and never said it
      // joined (2026-12-05 review: two failed joins, a lost answer or a
      // collision with another change left it answered "used" for good,
      // with no way back short of an erase). That one starts again from
      // its first key; the last key it had is revoked when the next is
      // made. A radar that said it joined, was erased or forgotten never
      // re-arms.
      await db.prepare(
        `UPDATE tailnet_grants SET approved = ?2, approved_by = 'fleet', state = 'waiting', issues = 0, issued = NULL,
            problem = CASE WHEN state = 'issued' THEN 'allowed again' ELSE problem END
          WHERE unit = ?1 AND (state = 'waiting' OR (state = 'issued' AND joined IS NULL))`
      ).bind(String(form.get('unit') || ''), now).run();
    } else if (pathname === '/fleet/tailnet/forget') {
      const unit = String(form.get('unit') || '');
      const row = await db.prepare('SELECT key_id FROM tailnet_grants WHERE unit = ?').bind(unit).first();
      await db.prepare("UPDATE tailnet_grants SET state = 'forgotten' WHERE unit = ?").bind(unit).run();
      if (row && row.key_id && configured(env)) await revokeKey(env, row.key_id, now);
    } else {
      const phone = String(form.get('phone') || '');
      if (form.get('mine') === '1') {
        // Only a phone the page offered: paired with a radar the maintainer
        // named that has no row here. That can be an older managed radar's
        // (before #48, or a hand-installed one) the maintainer named, so the page
        // lists every radar each phone is paired with.
        const offered = await db.prepare(`SELECT 1 FROM pairings p JOIN units u ON u.id = p.unit
            WHERE p.phone = ? AND u.name IS NOT NULL AND p.unit NOT IN (SELECT unit FROM tailnet_grants)`).bind(phone).first();
        if (offered) await db.prepare('INSERT INTO owner_phones (phone, added) VALUES (?, ?) ON CONFLICT(phone) DO NOTHING').bind(phone, now).run();
      } else {
        await db.prepare('DELETE FROM owner_phones WHERE phone = ?').bind(phone).run();
      }
    }
    return new Response(null, { status: 303, headers: { Location: '/fleet' } });
  }

  async function fleetSection(env) {
    const db = env.DB;
    const now = nowS();
    const day = t => (t ? new Date(t * 1000).toISOString().slice(0, 10) : '—');
    const { results: grants } = await db.prepare(
      'SELECT * FROM tailnet_grants ORDER BY last_ask DESC LIMIT 200'
    ).all();
    const rows = (grants || []).map(g => `<tr>
      <td><b>${esc(g.hostname)}</b>${g.joined_name && g.joined_name !== g.hostname ? `<br><small>joined as ${esc(g.joined_name)}</small>` : ''}<br><code>${esc(g.unit.slice(0, 10))}…</code></td>
      <td>${esc(g.state)}${g.problem ? `<br><small>${esc(g.problem)}</small>` : ''}</td>
      <td>first asked ${esc(ago(now - g.requested))}<br><small>last ${esc(ago(now - g.last_ask))}</small></td>
      <td>${g.approved ? `${esc(g.approved_by)}, ${esc(day(g.approved))}` : '—'}</td>
      <td>${g.issued ? `${esc(day(g.issued))} (${esc(g.issues)})` : '—'}${g.joined ? `<br><small>joined ${esc(day(g.joined))}</small>` : ''}</td>
      <td>${g.state === 'waiting' && !g.approved ? `<form method="post" action="/fleet/tailnet/approve"><input type="hidden" name="unit" value="${esc(g.unit)}"><button>Approve</button></form>` : ''}
        ${g.state === 'issued' && !g.joined ? `<form method="post" action="/fleet/tailnet/approve"><input type="hidden" name="unit" value="${esc(g.unit)}"><button>Allow again</button></form>` : ''}
        ${g.state !== 'forgotten' ? `<form method="post" action="/fleet/tailnet/forget"><input type="hidden" name="unit" value="${esc(g.unit)}"><button>Forget</button></form>` : ''}</td>
    </tr>`).join('');
    const { results: mine } = await db.prepare(
      `SELECT o.phone, o.added, (SELECT name FROM pairings p WHERE p.phone = o.phone ORDER BY created LIMIT 1) AS name
         FROM owner_phones o ORDER BY o.added`
    ).all();
    // Phones paired with a radar the maintainer named that has no row above.
    // That is not only the maintainer's own: a managed radar from before
    // #48, or a hand-installed one, has no row, so its owner's phone is offered too
    // if the maintainer named it (2026-12-05 review). Each phone is listed
    // once with every radar it is paired with, its first pairing's date and
    // the start of its id, so the maintainer can tell their own phone from
    // another owner's. The phone names itself, so its name alone proves nothing.
    const { results: offered } = await db.prepare(
      `SELECT p.phone, MIN(p.name) AS name, MIN(p.created) AS created,
              (SELECT GROUP_CONCAT(COALESCE(u2.name, '(unnamed)'), ', ') FROM pairings p2 LEFT JOIN units u2 ON u2.id = p2.unit
                WHERE p2.phone = p.phone) AS radars
         FROM pairings p JOIN units u ON u.id = p.unit
        WHERE u.name IS NOT NULL AND p.unit NOT IN (SELECT unit FROM tailnet_grants)
          AND p.phone NOT IN (SELECT phone FROM owner_phones)
        GROUP BY p.phone ORDER BY created DESC LIMIT 50`
    ).all();
    const mineRows = (mine || []).map(p => `<li>${esc(p.name || 'a phone')} <code>${esc(p.phone.slice(0, 8))}</code>, since ${esc(day(p.added))}
      <form method="post" action="/fleet/tailnet/phone" style="display:inline"><input type="hidden" name="phone" value="${esc(p.phone)}"><button>Not mine</button></form></li>`).join('');
    const offerRows = (offered || []).map(p => `<li>${esc(p.name || 'a phone')} <code>${esc(p.phone.slice(0, 8))}</code>, first paired ${esc(day(p.created))}, paired with: ${esc(p.radars || '')}
      <form method="post" action="/fleet/tailnet/phone" style="display:inline"><input type="hidden" name="phone" value="${esc(p.phone)}"><input type="hidden" name="mine" value="1"><button>Mine</button></form></li>`).join('');
    return `<h2>Public addresses for managed radars</h2>
<p>${configured(env) ? 'On.' : 'Off: the Tailscale client secrets are not set, and every radar is told so.'}
A managed radar gets a one-time key when one of your phones below pairs with it while it is asking (from half an hour before its first ask to a day after), or when you approve it here.
<b>Allow again</b> gives a radar that had its keys and never joined one more go.</p>
${rows ? `<table><tr><th>Radar</th><th>State</th><th>Asked</th><th>Approved</th><th>Key</th><th></th></tr>${rows}</table>` : '<p>No radar has asked yet.</p>'}
<h3>Your phones</h3>
<p>Pairing one of these with a managed radar lets it join your tailnet. Don't scan radars you didn't build. These phones, and only these, also get flight times (AeroDataBox): mark only phones that are really yours.</p>
<ul>${mineRows || '<li>None yet.</li>'}</ul>
${offerRows
    ? `<p>Phones paired with radars you named. Before clicking Mine, check the radars each is paired with: the phone of someone whose managed radar you named is listed too, and a phone names itself.</p><ul>${offerRows}</ul>`
    : '<p>No phone to offer: phones are offered once a radar they are paired with has a name in the table above (give your own radar one).</p>'}`;
  }

  return {
    async route(request, env, pathname, m) {
      if (pathname === '/v1/unit/tailnet' && m === 'POST') return unitTailnet(request, env);
      if (['/fleet/tailnet/approve', '/fleet/tailnet/forget', '/fleet/tailnet/phone'].includes(pathname) && m === 'POST') {
        return fleetPost(request, env, pathname);
      }
      return null;
    },
    fleetSection,
  };
}
