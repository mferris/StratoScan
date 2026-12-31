// Telling the maintainer a radar has gone quiet, and that it is back (src/quiet.js).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { fileURLToPath } from 'node:url';
import { readFileSync } from 'node:fs';
import worker from '../src/index.js';
import { STALE_AFTER_S } from '../src/limits.js';
import { makeD1 } from './d1-sqlite.js';

const path = rel => fileURLToPath(new URL(rel, import.meta.url));
let clock = 1_800_000_000;
Date.now = () => clock * 1000;

const pem = async () => {
  const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
  return `-----BEGIN PRIVATE KEY-----\n${Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64')}\n-----END PRIVATE KEY-----`;
};
const APNS_KEY = await pem();   // made here: notsecret

function env(extra = {}) {
  const sent = [];
  const e = {
    DB: makeD1(path('../schema.sql')), APNS_KEY, APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAMID1234',
    APNS_TOPIC: 'com.example.stratoscan', QUIET_ALERTS: 'owner', sent, answer: () => new Response(null, { status: 200 }),
    APNS_FETCH: async (url, init) => {
      const r = e.answer(url);
      if (r.status === 200) sent.push({ to: url.split('/').pop(), headers: init.headers, ...JSON.parse(init.body) });
      return r;
    },
    ...extra,
  };
  return e;
}
const sql = (e, s, ...a) => e.DB.raw.prepare(s).run(...a);
const radar = (e, id, name, age = 0) => sql(e,
  'INSERT INTO units (id, name, first_seen, last_seen, last_ts) VALUES (?, ?, ?, ?, ?)', id, name, clock - 9e6, clock - age, clock - age);
function phone(e, id, unit, { mine = false, kinds = '["emergency"]', token = `token-${id}` } = {}) {
  sql(e, 'INSERT INTO phones (id, token, env, kinds, updated) VALUES (?, ?, ?, ?, ?)', id, token, 'production', kinds, clock);
  sql(e, 'INSERT INTO pairings (unit, phone, created) VALUES (?, ?, ?)', unit, id, clock);
  if (mine) sql(e, 'INSERT INTO owner_phones (phone, added) VALUES (?, ?)', id, clock);
}
const heard = (e, id) => sql(e, 'UPDATE units SET last_seen = ? WHERE id = ?', clock, id);
const hourly = async (e, cron = '47 * * * *') => {
  e.sent.length = 0;
  await worker.scheduled({ cron }, e, { waitUntil() {} });
  return e.sent.map(n => [n.to, n.aps.alert.title]);
};
const QUIET = STALE_AFTER_S + 60;

function two() {
  const e = env();
  radar(e, 'u1', 'Attic radar');
  radar(e, 'u2', 'Porch radar');
  phone(e, 'me', 'u1', { mine: true });
  phone(e, 'them', 'u2');
  return e;
}

test('a phone whose list is only a countdown distance has its alerts off (#307)', async () => {
  const e = env();
  radar(e, 'u1', 'Attic radar', QUIET);
  phone(e, 'me', 'u1', { mine: true, kinds: '["approach_10mi"]' });
  assert.deepEqual(await hourly(e), []);
});

test('quiet is said once, then its return once, to the maintainer alone', async () => {
  const e = two();
  assert.deepEqual(await hourly(e), []);
  clock += QUIET;
  heard(e, 'u1');
  assert.deepEqual(await hourly(e), [['token-me', 'Porch radar has gone quiet']]);
  assert.match(e.sent[0].aps.alert.body, /^Last heard from 13h ago\./);
  assert.equal(e.sent[0].headers['apns-priority'], '10');
  assert.deepEqual(await hourly(e), []);
  assert.deepEqual(await hourly(e, '17 4 * * *'), []);
  heard(e, 'u2');
  assert.deepEqual(await hourly(e), [['token-me', 'Porch radar is back']]);
  assert.deepEqual(await hourly(e), []);
  clock += QUIET;
  heard(e, 'u1');
  assert.deepEqual(await hourly(e), [['token-me', 'Porch radar has gone quiet']]);   // and again the next time
});

test('exactly the limit is not quiet yet, as on the fleet page', async () => {
  const e = two();
  clock += STALE_AFTER_S;
  assert.deepEqual(await hourly(e), []);
  clock += 1;
  assert.equal((await hourly(e)).length, 1);
});

test('several at once are one push', async () => {
  const e = two();
  clock += QUIET;
  assert.deepEqual(await hourly(e), [['token-me', '2 radars have gone quiet']]);
  assert.equal(e.sent[0].aps.alert.body, 'Attic radar, Porch radar');
  heard(e, 'u1'); heard(e, 'u2');
  assert.deepEqual(await hourly(e), [['token-me', '2 radars are back']]);
});

test('off unless set to "owner", and without the table', async () => {
  for (const v of [undefined, '', 'all', 'true']) {
    const e = two();
    e.QUIET_ALERTS = v;
    clock += QUIET;
    assert.deepEqual(await hourly(e), []);
  }
  const e = two();
  e.DB.raw.exec('DROP TABLE quiet_units');
  clock += QUIET;
  assert.deepEqual(await hourly(e), []);
  e.DB.raw.exec(readFileSync(path('../migrations/2026-12-30-quiet-radars.sql'), 'utf8'));
  assert.equal((await hourly(e)).length, 1);
});

test('a radar with no name is not watched, and one that loses it is dropped', async () => {
  const e = two();
  radar(e, 'u3', null, QUIET);
  assert.deepEqual(await hourly(e), []);
  clock += QUIET;
  heard(e, 'u1');
  await hourly(e);
  sql(e, "UPDATE units SET name = NULL WHERE id = 'u2'");
  heard(e, 'u2');
  assert.deepEqual(await hourly(e), []);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM quiet_units').get().n, 0);
});

test('a push Apple refuses is tried again the next hour', async () => {
  const e = two();
  clock += QUIET;
  heard(e, 'u1');
  e.answer = () => new Response('{}', { status: 503 });
  assert.deepEqual(await hourly(e), []);
  e.answer = () => new Response(null, { status: 200 });
  assert.equal((await hourly(e)).length, 1);
  assert.deepEqual(await hourly(e), []);
});

test('no phone to tell: nothing is marked as said', async () => {
  const e = env();
  radar(e, 'u1', 'Attic radar', QUIET);
  phone(e, 'off', 'u1', { mine: true, kinds: '[]' });
  phone(e, 'gone', 'u1', { mine: true, token: null });
  assert.deepEqual(await hourly(e), []);
  phone(e, 'me', 'u1', { mine: true });
  assert.deepEqual(await hourly(e), [['token-me', 'Attic radar has gone quiet']]);
});

test('a dead push token is forgotten', async () => {
  const e = two();
  clock += QUIET;
  e.answer = () => new Response('{"reason":"Unregistered"}', { status: 410 });
  await hourly(e);
  assert.equal(e.DB.raw.prepare("SELECT token FROM phones WHERE id = 'me'").get().token, null);
});

test('a failure here leaves the cleanup done, and is still an error', async () => {
  const e = two();
  clock += QUIET;
  sql(e, 'INSERT INTO replay_guard (sig, expires) VALUES (?, ?)', 'old', clock - 1);
  const prepare = e.DB.prepare;
  e.DB.prepare = s => { if (/quiet_units/.test(s)) throw new Error('D1 is away'); return prepare(s); };
  await assert.rejects(hourly(e, '17 4 * * *'), /D1 is away/);
  assert.equal(e.DB.raw.prepare('SELECT COUNT(*) AS n FROM replay_guard').get().n, 0);
});
