// Watch alerts with the app closed (#156). OFF unless WATCH_ALERTS is set.
//
// POST /v1/phone/watches          signed by a phone; its sealed watch list for one radar, or null to withdraw it
// POST /v1/phone/watches/status   signed by a phone; what is held for it, and the sealed alerts it may have missed
// GET  /v1/unit/watches           signed by a radar; the sealed lists its phones left for it
// POST /v1/unit/watch-alert       signed by a radar; one sealed alert for one phone
// POST /v1/unit/shown             signed by a radar; the flights added at its own screen, sealed to one phone (#212)
//
// The phone signs its list and seals it to one radar; the radar seals each
// alert to the phone. The relay can open neither. It sees which phone and
// radar, when, and a size, and an opaque key per alert that lets one moment
// be sent once. It is never told a watch's end, a flight or an aircraft, and
// the words of the push are the same for every alert. A list is kept
// WATCH_TTL_S from its last write, a sealed alert until the phone says it
// has it. A list past that, or an alert or key past WATCH_SENT_KEEP_S, is
// never handed out or used, and the hourly cleanup (WATCH_CRON) deletes it
// within the hour. A relay without that trigger does so in its daily one.
//
// WATCH_ALERTS: "owner" lets only the maintainer's own phones use this
// (owners.js); "all", any paired phone. Unset, or anything else, is off:
// every path here answers 404, as an older relay does, except a phone
// withdrawing its list, which always works. A database without the two
// tables (the migration not run yet) counts as off too, whoever asks; only a
// malformed request is told so first.
//
// The flights a radar seals to a phone lie in that phone's own row, so
// whatever deletes the list deletes them. They are always one size, wake
// nobody, and are handed out when the phone asks and hasn't had them. Without
// their two columns (2026-12-29-radar-flights.sql) that part alone is off.
//
// Nothing here is ever logged.
import { b64urlDecode } from './auth.js';
import { ownersPhone, ownersPhoneSql } from './owners.js';
import * as apns from './apns.js';
import {
  WATCH_BLOB_LENGTHS, WATCH_BODY_MAX, WATCH_TTL_S, WATCH_MIN_GAP_S, WATCH_ALERT_BLOB,
  WATCH_ALERTS_PER_HOUR, WATCH_ALERTS_PER_HOUR_YOUNG, WATCH_SENT_KEEP_S, WATCH_MISSED_MAX, WATCH_ACK_MAX,
  YOUNG_PAIRING_S, PUSHES_PER_HOUR_HARD, SHOWN_BLOB, SHOWN_BODY_MAX, MAX_WATCH_LISTS,
} from './limits.js';

// The hourly trigger, exactly as in wrangler.example.toml's [triggers].
export const WATCH_CRON = '47 * * * *';

const mode = env => (env.WATCH_ALERTS === 'owner' || env.WATCH_ALERTS === 'all' ? env.WATCH_ALERTS : null);

const isKey = v => typeof v === 'string' && v.length === 22 && (b64urlDecode(v) || []).length === 16;
const B64URL = /^[A-Za-z0-9_-]+$/;
// Length and alphabet only: decoding 22,000 characters to throw the result
// away is CPU the free plan doesn't have to spare.
const isList = v => typeof v === 'string' && WATCH_BLOB_LENGTHS.includes(v.length) && B64URL.test(v);
const isAlert = v => typeof v === 'string' && v.length === WATCH_ALERT_BLOB && B64URL.test(v);

const isShown = v => typeof v === 'string' && v.length === SHOWN_BLOB && B64URL.test(v);
const noShown = e => /no such column: (?:\w+\.)?shown(?:_rev)?\b/.test(String((e && e.message) || e));

const noTables = e => /no such table: (?:main\.)?(?:phone_watches|watch_sent)\b/.test(String((e && e.message) || e));

// ---- deletion ----------------------------------------------------------------

// Lists whose pairing is gone, and everything of a phone paired with nothing.
const orphanStatements = db => [
  db.prepare(`DELETE FROM phone_watches WHERE NOT EXISTS
    (SELECT 1 FROM pairings p WHERE p.phone = phone_watches.phone AND p.unit = phone_watches.unit)`),
  db.prepare('DELETE FROM watch_sent WHERE phone NOT IN (SELECT phone FROM pairings)'),
];

// After an unpairing, from either side, whatever the switch says. In a batch
// of its own, and never the unpairing's failure: that is already done, and
// the daily cleanup deletes what this could not.
export async function forgetUnpairedWatches(db) {
  try { await db.batch(orphanStatements(db)); } catch { /* the cleanup's turn */ }
}

export const watchCleanupStatements = (db, now) => [
  db.prepare('DELETE FROM phone_watches WHERE expires <= ?').bind(now),
  db.prepare('DELETE FROM watch_sent WHERE at < ?').bind(now - WATCH_SENT_KEEP_S),
  ...orphanStatements(db),
];

// Run every hour, and in the daily cleanup. No tables yet means nothing to clean.
export async function cleanupWatches(db, now) {
  try { await db.batch(watchCleanupStatements(db, now)); } catch (e) { if (!noTables(e)) throw e; }
}

// ---- the endpoints -------------------------------------------------------------

export function watchRoutes({ json, signedJson, nowS, isId, paired, pushTo, phoneBudget, unitBudget }) {
  const off = () => json(404, { reason: 'off' });
  const bad = error => json(400, { error });
  const allowed = async (env, phone) => (mode(env) === 'all' ? true : mode(env) === 'owner' && ownersPhone(env.DB, phone));

  const prune = (db, phone, now) =>
    db.prepare('DELETE FROM watch_sent WHERE phone = ? AND at < ?').bind(phone, now - WATCH_SENT_KEEP_S);

  // The lists that go first when there are too many (MAX_WATCH_LISTS): those
  // past their time, then, for a phone whose own pairing is settled, the
  // oldest of phones paired less than a day.
  const toMakeRoom = (db, young, n, go) => {
    const which = `SELECT w.phone FROM phone_watches w WHERE w.expires <= ?1 OR (?2 = 0 AND NOT EXISTS
      (SELECT 1 FROM pairings p WHERE p.phone = w.phone AND p.unit = w.unit AND p.created <= ?3)) ORDER BY w.expires LIMIT ?4`;
    const now = nowS();
    return db.prepare(go ? `DELETE FROM phone_watches WHERE phone IN (${which})` : which)
      .bind(now, young ? 1 : 0, now - YOUNG_PAIRING_S, n);
  };

  async function phoneWatches(request, env) {
    const db = env.DB;
    let tooSoon = false, moved = false, over = 0, young = false;
    const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
      if (p.blob === null) {
        // Needs no switch, no pairing and no gap. With nothing held and
        // nothing that could be, it ends here, unwritten. Otherwise it is
        // used up like any other, even if it finds nothing: repeated later,
        // it would delete a list written since.
        let held;
        try {
          held = await db.prepare(
            `SELECT 1 AS x FROM phone_watches WHERE phone = ?1
             UNION ALL SELECT 1 FROM watch_sent WHERE phone = ?1 AND blob IS NOT NULL LIMIT 1`
          ).bind(a.unit).first();
        } catch (e) {
          if (!noTables(e)) throw e;
          return json(200, { ok: true, cleared: true });
        }
        a.deletes = !!held;
        return held || mode(env) ? null : json(200, { ok: true, cleared: true });
      }
      if (!mode(env)) return off();
      if (!isId(p.unit)) return bad('name a unit');
      if (!isList(p.blob)) return bad('blob expected');
      const is = await db.prepare(
        `SELECT (SELECT created FROM pairings WHERE unit = ?1 AND phone = ?2) AS paired,
                (SELECT updated FROM phone_watches WHERE phone = ?2) AS updated,
                EXISTS (SELECT 1 FROM phone_watches WHERE phone = ?2 AND unit <> ?1) AS moved`
      ).bind(p.unit, a.unit).first();
      if (is.paired === null) return json(403, { error: 'not paired with that unit', reason: 'not_paired' });
      if (!(await allowed(env, a.unit))) return json(403, { error: 'not available for this phone', reason: 'not_allowed' });
      // Used up too, though refused: repeated once the gap is over, it would
      // put this older list back over a newer one.
      tooSoon = is.updated !== null && nowS() - is.updated < WATCH_MIN_GAP_S;
      moved = !!is.moved;
      if (is.updated === null) {
        // One more list than before: is there room, or can some be made?
        const { n } = await db.prepare('SELECT COUNT(*) AS n FROM phone_watches').first();
        over = n - MAX_WATCH_LISTS + 1;
        young = is.paired > nowS() - YOUNG_PAIRING_S;
        if (over > 0) {
          const { results } = await toMakeRoom(db, young, over, false).all();
          if (results.length < over) return json(503, { error: 'no room for another list', reason: 'full' });
        }
      }
      return null;
    }, phoneBudget, WATCH_BODY_MAX);
    if (error) return error;
    if (tooSoon) return json(429, { error: 'too soon', reason: 'too_soon' });
    if (payload.blob === null) {
      // The opaque keys stay, so turning this off and on repeats nothing.
      await db.batch([
        db.prepare('DELETE FROM phone_watches WHERE phone = ?').bind(auth.unit),
        db.prepare('UPDATE watch_sent SET blob = NULL WHERE phone = ? AND blob IS NOT NULL').bind(auth.unit),
      ]);
      return json(200, { ok: true, cleared: true });
    }
    // One row per phone, so choosing another radar replaces the last one's.
    // `rev` always rises. The pairing is looked at again in the same
    // statement: an unpairing since the check must not leave a list behind.
    const now = nowS();
    if (over > 0) await toMakeRoom(db, young, over, true).run();
    // What the last radar sealed to this phone goes with that radar's list.
    if (moved) await db.prepare('DELETE FROM phone_watches WHERE phone = ? AND unit <> ?').bind(auth.unit, payload.unit).run();
    const row = await db.prepare(
      `INSERT INTO phone_watches (phone, unit, blob, rev, expires, updated, collected)
       SELECT ?1, ?2, ?3, ?4, ?5, ?6, NULL WHERE EXISTS (SELECT 1 FROM pairings WHERE unit = ?2 AND phone = ?1)
       ON CONFLICT(phone) DO UPDATE SET unit = ?2, blob = ?3, rev = MAX(phone_watches.rev + 1, ?4),
         expires = ?5, updated = ?6, collected = NULL
       RETURNING rev, expires`
    ).bind(auth.unit, payload.unit, payload.blob, Date.now(), now + WATCH_TTL_S, now).first();
    if (!row) return json(403, { error: 'not paired with that unit', reason: 'not_paired' });
    return json(200, { ok: true, rev: row.rev, expires: row.expires });
  }

  // The radar's flights, when `had` is not the last version. Their columns
  // missing is nothing to give, and no reason to fail the rest.
  async function shownSince(db, phone, unit, had, now) {
    try {
      const row = await db.prepare(
        'SELECT shown_rev AS rev, shown AS blob FROM phone_watches WHERE phone = ? AND unit = ? AND expires > ? AND shown_rev > ? AND shown IS NOT NULL'
      ).bind(phone, unit, now, had).first();
      return row ? { shown: { rev: row.rev, blob: row.blob } } : {};
    } catch (e) {
      if (!noShown(e)) throw e;
      return {};
    }
  }

  async function statusOf(env, phone, may, unit, had) {
    const db = env.DB, now = nowS();
    const row = await db.prepare('SELECT unit, rev, expires, collected FROM phone_watches WHERE phone = ? AND expires > ?')
      .bind(phone, now).first();
    const { results } = await db.prepare(
      `SELECT key, at, blob FROM watch_sent WHERE phone = ? AND at >= ? AND blob IS NOT NULL
        ORDER BY at DESC, rowid DESC LIMIT ?`
    ).bind(phone, now - WATCH_SENT_KEEP_S, WATCH_MISSED_MAX).all();
    return json(200, {
      allowed: may, have: !!row, unit: row ? row.unit : null, rev: row ? row.rev : null,
      expires: row ? row.expires : null, collected: row ? row.collected : null, missed: results || [],
      ...(may && had !== undefined ? await shownSince(db, phone, unit, had, now) : {}),
    });
  }

  async function phoneStatus(request, env) {
    if (!mode(env)) return off();
    const db = env.DB;
    let may = false, acks = [];
    const holes = () => acks.map(() => '?').join(', ');
    const { auth, payload, error } = await signedJson(request, 'X-FR-Phone', env, async (p, a) => {
      if (!isId(p.unit)) return bad('name a unit');
      if (p.shown !== undefined && !(Number.isSafeInteger(p.shown) && p.shown >= 0)) return bad('shown: the last rev');
      const list = p.ack === undefined ? [] : p.ack;
      if (!Array.isArray(list) || list.length > WATCH_ACK_MAX || !list.every(isKey)) return bad(`ack: at most ${WATCH_ACK_MAX} keys`);
      acks = [...new Set(list)];
      may = !!(await paired(db, p.unit, a.unit)) && await allowed(env, a.unit);
      // Usually there is nothing to clear: then this only reads, and writes
      // nothing, not even its replay record.
      const work = await db.prepare(
        `SELECT 1 AS x FROM watch_sent WHERE phone = ? AND (at < ?${acks.length ? ` OR (blob IS NOT NULL AND key IN (${holes()}))` : ''}) LIMIT 1`
      ).bind(a.unit, nowS() - WATCH_SENT_KEEP_S, ...acks).first();
      return work ? null : statusOf(env, a.unit, may, p.unit, p.shown);
    }, phoneBudget);
    if (error) return error;
    await db.batch([
      prune(db, auth.unit, nowS()),
      ...(acks.length ? [db.prepare(`UPDATE watch_sent SET blob = NULL WHERE phone = ? AND blob IS NOT NULL AND key IN (${holes()})`)
        .bind(auth.unit, ...acks)] : []),
    ]);
    return statusOf(env, auth.unit, may, payload.unit, payload.shown);
  }

  async function unitWatches(request, env) {
    if (!mode(env)) return off();
    const { auth, error } = await signedJson(request, 'X-FR-Unit', env);
    if (error) return error;
    const db = env.DB, now = nowS();
    const { results } = await db.prepare(
      `SELECT w.phone, w.rev, w.expires, w.blob, w.collected FROM phone_watches w
         JOIN pairings p ON p.phone = w.phone AND p.unit = w.unit
        WHERE w.unit = ? AND w.expires > ?${mode(env) === 'owner' ? ` AND ${ownersPhoneSql('w.phone')}` : ''}`
    ).bind(auth.unit, now).all();
    const rows = results || [];
    // Written once for each version of a list, not on every poll. `rev` must
    // still match: a list replaced since the read has not been collected.
    const fresh = rows.filter(r => r.collected === null);
    if (fresh.length) {
      await db.batch(fresh.map(r => db.prepare(
        'UPDATE phone_watches SET collected = ? WHERE phone = ? AND unit = ? AND rev = ? AND collected IS NULL'
      ).bind(now, r.phone, auth.unit, r.rev)));
    }
    return json(200, { watches: rows.map(({ phone, rev, expires, blob }) => ({ phone, rev, expires, blob })) });
  }

  // What was added at the radar's own screen, for a phone whose list it holds.
  // Stored in that list's row, over the last one. It is not a new version of
  // the list, and nobody is pushed.
  async function unitShown(request, env) {
    if (!mode(env)) return off();
    const db = env.DB;
    const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) => {
      if (!isId(p.phone) || !isShown(p.blob)) return bad('expected phone and blob');
      const is = await db.prepare(
        `SELECT EXISTS (SELECT 1 FROM pairings WHERE unit = ?1 AND phone = ?2) AS paired,
                (SELECT COALESCE(shown_rev, 0) FROM phone_watches WHERE phone = ?2 AND unit = ?1 AND expires > ?3) AS held`
      ).bind(a.unit, p.phone, nowS()).first();
      if (!is.paired) return json(403, { reason: 'not_paired' });
      return is.held === null || !(await allowed(env, p.phone)) ? json(403, { reason: 'no_list' }) : null;
    }, unitBudget, SHOWN_BODY_MAX);
    if (error) return error;
    // The pairing and the list once more, in the statement that writes.
    const row = await db.prepare(
      `UPDATE phone_watches SET shown = ?3, shown_rev = MAX(COALESCE(shown_rev, 0) + 1, ?4)
        WHERE phone = ?1 AND unit = ?2 AND expires > ?5
          AND EXISTS (SELECT 1 FROM pairings WHERE phone = ?1 AND unit = ?2)
       RETURNING shown_rev AS rev`
    ).bind(payload.phone, auth.unit, payload.blob, Date.now(), nowS()).first();
    return row ? json(200, { ok: true, rev: row.rev }) : json(403, { reason: 'no_list' });
  }

  // Why an alert can't go out now (its answer), or null and what is needed to
  // send it. One query names both tables' rows, so a missing table is always
  // "off", never "not paired".
  async function alertCheck(env, unit, { phone: id, rev, key }) {
    const db = env.DB, now = nowS();
    const is = await db.prepare(
      `SELECT (SELECT created FROM pairings WHERE unit = ?1 AND phone = ?2) AS paired,
              (SELECT rev FROM phone_watches WHERE phone = ?2 AND unit = ?1 AND expires > ?3) AS rev`
    ).bind(unit, id, now).first();
    if (is.paired === null) return { answer: json(403, { reason: 'not_paired' }) };
    if (is.rev === null || !(await allowed(env, id))) return { answer: json(403, { reason: 'no_list' }) };
    if (is.rev !== rev) return { answer: json(409, { reason: 'list_changed' }) };
    const sent = await db.prepare(
      `SELECT COALESCE(SUM(at > ?2), 0) AS hour, COALESCE(SUM(at < ?3), 0) AS old, COALESCE(SUM(key = ?4 AND at >= ?3), 0) AS had
         FROM watch_sent WHERE phone = ?1`
    ).bind(id, now - 3600, now - WATCH_SENT_KEEP_S, key).first();
    const phone = await db.prepare('SELECT * FROM phones WHERE id = ?').bind(id).first();
    const cap = is.paired <= now - YOUNG_PAIRING_S ? WATCH_ALERTS_PER_HOUR : WATCH_ALERTS_PER_HOUR_YOUNG;
    let answer = null;
    if (sent.had) answer = json(200, { sent: false, reason: 'repeat' });
    else if (sent.hour >= cap || (phone && now - phone.window_start < 3600 && phone.window_count >= PUSHES_PER_HOUR_HARD)) {
      answer = json(429, { reason: 'limit' });
    }
    return { answer, old: sent.old, phone, cap };
  }

  async function unitAlert(request, env, ctx) {
    if (!mode(env)) return off();
    let found = null;
    // Only these four fields are ever read.
    const { auth, payload, error } = await signedJson(request, 'X-FR-Unit', env, async (p, a) => {
      if (!isId(p.phone) || !Number.isSafeInteger(p.rev) || p.rev <= 0 || !isKey(p.key) || !isAlert(p.blob)) {
        return bad('expected phone, rev, key and blob');
      }
      found = await alertCheck(env, a.unit, p);
      // Refused here, writing nothing, unless this phone's day-old rows are due.
      return found.answer && !found.old ? found.answer : null;
    }, unitBudget);
    if (error) return error;
    // Finished even if the radar hangs up while Apple is answering.
    const work = sendAlert(env, auth.unit, payload, found);
    if (ctx && ctx.waitUntil) ctx.waitUntil(work.catch(() => {}));
    return work;
  }

  // The key, the sealed copy and the count are all written BEFORE Apple is
  // asked, each in one statement that checks its own limit. So of any number
  // of requests at once only as many get through as the caps allow, and one
  // moment goes out once; and nothing that happens afterwards (a hang-up, a
  // database that won't write) can lose the record of a push already made.
  async function sendAlert(env, unit, { phone: id, rev, key, blob }, { answer, old, phone, cap }) {
    const db = env.DB;
    if (old) await prune(db, id, nowS()).run();
    if (answer) return answer;
    const now = nowS();
    const reserved = await db.prepare(
      `INSERT INTO watch_sent (phone, key, at, blob)
       SELECT ?1, ?2, ?3, ?4
        WHERE EXISTS (SELECT 1 FROM pairings WHERE phone = ?1 AND unit = ?5)
          AND EXISTS (SELECT 1 FROM phone_watches WHERE phone = ?1 AND unit = ?5 AND rev = ?6 AND expires > ?3)
          AND (SELECT COUNT(*) FROM watch_sent WHERE phone = ?1 AND at > ?3 - 3600) < ?7
       ON CONFLICT(phone, key) DO NOTHING RETURNING key`
    ).bind(id, key, now, blob, unit, rev, cap).first();
    // Something changed since the check: say what.
    if (!reserved) return (await alertCheck(env, unit, { phone: id, rev, key })).answer || json(429, { reason: 'limit' });

    const noToken = () => json(200, { sent: false, reason: 'no_token' });
    // No token, or no push set up on this relay: nothing to send it with. It
    // is kept, for the phone to collect when the app is opened.
    if (!phone || !phone.token || !apns.configured(env)) return noToken();

    let to;
    const unsend = () => db.prepare('DELETE FROM watch_sent WHERE phone = ? AND key = ?').bind(id, key).run();
    try {
      to = await db.prepare(
        `UPDATE phones SET window_count = CASE WHEN ?2 - window_start >= 3600 THEN 1 ELSE window_count + 1 END,
                window_start = CASE WHEN ?2 - window_start >= 3600 THEN ?2 ELSE window_start END
          WHERE id = ?1 AND token IS NOT NULL AND (?2 - window_start >= 3600 OR window_count < ?3) RETURNING *`
      ).bind(id, now, PUSHES_PER_HOUR_HARD).first();
    } catch (e) {
      await unsend().catch(() => {});
      throw e;
    }
    if (!to) {
      await unsend();
      return json(429, { reason: 'limit' });
    }
    // This push is counted already; pushTo counts it again, in its own copy.
    const r = await pushTo(env, { ...to, window_count: to.window_count - 1 }, apns.watchNotification(key, blob), true,
      Date.now() + apns.tune.watchMs)
      .catch(() => ({ ok: false }));         // a push key that won't sign is Apple out of reach, too
    if (r.ok) return json(200, { sent: true });
    if (r.dead) {
      // That token only: one registered meanwhile stays. If this fails, the next push finds it dead again.
      await db.prepare('UPDATE phones SET token = NULL WHERE id = ? AND token = ?').bind(id, to.token).run().catch(() => {});
      return noToken();
    }
    // The key is free for the retry and the sealed copy is gone, but the try
    // still counts in the hour: Apple may have taken it after all, and a
    // radar whose pushes keep failing must not use up the phone's hard limit,
    // which its emergencies share. If neither attempt can write, the retry is
    // told "repeat" and the app collects the copy.
    const giveBack = () => db.prepare("UPDATE watch_sent SET key = 'try-' || hex(randomblob(8)), blob = NULL WHERE phone = ? AND key = ?")
      .bind(id, key).run();
    await giveBack().catch(giveBack).catch(() => {});
    return json(502, { reason: 'apple' });
  }

  const PATHS = {
    'POST /v1/phone/watches': phoneWatches,
    'POST /v1/phone/watches/status': phoneStatus,
    'GET /v1/unit/watches': unitWatches,
    'POST /v1/unit/watch-alert': unitAlert,
    'POST /v1/unit/shown': unitShown,
  };

  return {
    async route(request, env, ctx, pathname, method) {
      const f = PATHS[`${method} ${pathname}`];
      if (!f) return null;
      try {
        return await f(request, env, ctx);
      } catch (e) {
        if (noTables(e) || noShown(e)) return off();
        throw e;
      }
    },
  };
}
