// A word to the maintainer when a radar goes quiet, and when it is back.
// OFF unless QUIET_ALERTS is "owner".
//
// The fleet page already marks a radar "silent" after STALE_AFTER_S without a
// health report, but only for whoever looks. With this on, every scheduled
// run (hourly) compares last_seen with that same limit and pushes to the
// maintainer's own phones (owners.js) alone: never to anybody else paired
// with the radar. It asks the radars nothing, and is told nothing new.
//
// Only radars the maintainer has named on /fleet count. Any key can report
// once, so an unnamed one that stops means nothing.
//
// quiet_units holds a row from the push that said a radar was quiet to the
// push that says it is back, so each is said once. The row is written after
// Apple takes the push: a run that dies in between says it twice rather than
// never, and a push nobody got is tried again the next hour.
import { ownersPhoneSql } from './owners.js';
import { STALE_AFTER_S, wantsAnything } from './limits.js';
import * as apns from './apns.js';

const on = env => env.QUIET_ALERTS === 'owner';
const noTable = e => /no such table: (?:main\.)?quiet_units\b/.test(String((e && e.message) || e));

// "all alerts off" in the app is an empty list, and means these too.
const wantsAny = phone => {
  try { return wantsAnything(JSON.parse(phone.kinds)); } catch { return false; }
};

export function quietAlerts({ pushTo, savePhone, ago }) {
  // One push to each of the maintainer's phones; true when any took it.
  async function tell(env, title, body) {
    const { results } = await env.DB.prepare(
      `SELECT * FROM phones WHERE token IS NOT NULL AND ${ownersPhoneSql('phones.id')}`
    ).all();
    const deadline = Date.now() + apns.tune.deliveryMs;
    const sent = await Promise.allSettled((results || []).filter(wantsAny).map(async phone => {
      const r = await pushTo(env, phone, apns.quietNotification(title, body), true, deadline);
      await savePhone(env.DB, phone).catch(() => {});      // a lost count is no reason to say it again
      return r.ok;
    }));
    return sent.some(s => s.status === 'fulfilled' && s.value);
  }

  async function check(env, now) {
    const db = env.DB, limit = now - STALE_AFTER_S;
    // A radar whose name was taken away, or that was forgotten, is no longer watched.
    await db.prepare('DELETE FROM quiet_units WHERE unit NOT IN (SELECT id FROM units WHERE name IS NOT NULL)').run();
    const { results: quiet } = await db.prepare(
      `SELECT id, name, last_seen FROM units WHERE name IS NOT NULL AND last_seen < ?
          AND id NOT IN (SELECT unit FROM quiet_units) ORDER BY name`
    ).bind(limit).all();
    const { results: back } = await db.prepare(
      `SELECT u.id, u.name, q.last_seen FROM quiet_units q JOIN units u ON u.id = q.unit
        WHERE u.last_seen >= ? ORDER BY u.name`
    ).bind(limit).all();

    // Several at once are one push: more likely one cause than several.
    const names = list => list.map(u => u.name).join(', ').slice(0, 300);
    if (quiet.length && await tell(env,
      quiet.length === 1 ? `${quiet[0].name} has gone quiet` : `${quiet.length} radars have gone quiet`,
      quiet.length === 1
        ? `Last heard from ${ago(now - quiet[0].last_seen)}. It may be off, offline, or have health reports switched off.`
        : names(quiet))) {
      await db.batch(quiet.map(u => db.prepare(
        'INSERT INTO quiet_units (unit, last_seen) VALUES (?, ?) ON CONFLICT(unit) DO NOTHING'
      ).bind(u.id, u.last_seen)));
    }
    if (back.length && await tell(env,
      back.length === 1 ? `${back[0].name} is back` : `${back.length} radars are back`,
      back.length === 1 ? 'It is sending health reports again.' : names(back))) {
      await db.batch(back.map(u => db.prepare('DELETE FROM quiet_units WHERE unit = ?').bind(u.id)));
    }
  }

  return async function quietCheck(env, now) {
    if (!on(env) || !apns.configured(env)) return;
    try {
      await check(env, now);
    } catch (e) {
      if (!noTable(e)) throw e;      // the migration not run yet counts as off
    }
  };
}
