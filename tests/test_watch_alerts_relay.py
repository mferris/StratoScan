#!/usr/bin/env python3
"""Watch alerts, a radar and the relay together (#157, #156): deploy/events.py
against the relay's own code (relay/src), run by Node on 127.0.0.1 with SQLite
for its database and a recorder for Apple. A made-up phone leaves a list, the
radar collects it, hears the flight land, and the phone opens what Apple was
given. Each side has its own test with stand-ins (test_watch_alerts_radar.py,
relay/test/watches.test.js); this is that they mean the same thing.

Run: python3 tests/test_watch_alerts_relay.py   (needs cryptography, and Node 22 or later)
"""
import base64
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
node = shutil.which("node")
try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)
if not node or subprocess.run([node, "-e", "require('node:sqlite')"], capture_output=True).returncode:
    print("skip: no Node with SQLite")
    sys.exit(0)

SERVER = """
import http from 'node:http';
const root = process.env.RELAY_ROOT;
const { default: worker } = await import(root + '/src/index.js');
const { makeD1 } = await import(root + '/test/d1-sqlite.js');
const kp = await crypto.subtle.generateKey({ name: 'ECDSA', namedCurve: 'P-256' }, true, ['sign', 'verify']);
const der = Buffer.from(await crypto.subtle.exportKey('pkcs8', kp.privateKey)).toString('base64');
const label = 'PRIVATE KEY', apple = { status: 200, sent: [] };
const env = { DB: makeD1(new URL(root + '/schema.sql')), APNS_KEY: `-----BEGIN ${label}-----\\n${der}\\n-----END ${label}-----\\n`,
  APNS_KEY_ID: 'KEYID12345', APNS_TEAM_ID: 'TEAM123456', APNS_TOPIC: 'com.example.stratoscan',
  APNS_FETCH: async (url, init) => { apple.sent.push(JSON.parse(init.body)); return new Response(null, { status: apple.status }); } };
http.createServer(async (req, res) => {
  const parts = []; for await (const c of req) parts.push(c);
  const body = Buffer.concat(parts);
  let r;
  if (req.url === '/test') {                 // the test's own door: SQL, the switch, Apple's answer
    const t = JSON.parse(body);
    for (const [sql, args] of t.sql || []) env.DB.raw.prepare(sql).run(...args);
    if ('mode' in t) env.WATCH_ALERTS = t.mode;
    if (t.apple) apple.status = t.apple;
    r = Response.json({ sent: apple.sent, collected: env.DB.raw.prepare('SELECT collected FROM phone_watches').all().map(x => x.collected) });
  } else {
    r = await worker.fetch(new Request('https://relay.example' + req.url, { method: req.method, headers: req.headers,
      ...(req.method === 'GET' ? {} : { body }) }), env);
  }
  res.writeHead(r.status, { 'Content-Type': 'application/json' }); res.end(Buffer.from(await r.arrayBuffer()));
}).listen(0, '127.0.0.1', function () { console.log(this.address().port); });
"""
tmp = tempfile.mkdtemp()
relay = subprocess.Popen([node, "--input-type=module", "-e", SERVER], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=dict(os.environ, RELAY_ROOT=(ROOT / "relay").as_uri()))
port = relay.stdout.readline().strip()
if not port.isdigit():
    print("FAIL the relay did not start: " + relay.stderr.read()[-600:])
    sys.exit(1)
URL = "http://127.0.0.1:" + port
for d in ("relay", "state"):
    os.makedirs(os.path.join(tmp, d))
os.environ.update(STRATOSCAN_RELAY_STATE=os.path.join(tmp, "relay"), STRATOSCAN_RELAY_URL=URL, STRATOSCAN_EVENTS_RUN=os.path.join(tmp, "run"),
                  STRATOSCAN_EVENTS_STATE=os.path.join(tmp, "state"), STRATOSCAN_CORE_FEED="", STRATOSCAN_TAR1090_DB=os.path.join(tmp, "db-*"),
                  STRATOSCAN_NOTABLE_JSON=os.path.join(tmp, "none"), STRATOSCAN_FLAGS_JSON=os.path.join(tmp, "none"))
spec = importlib.util.spec_from_file_location("events", ROOT / "deploy" / "events.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
rules, box = ev._watch_modules()
ev.stay_in_memory = lambda: True        # the service's right, not this test's
passed = fails = 0


def check(ok, what):
    global passed, fails
    passed, fails = passed + bool(ok), fails + (not ok)
    if not ok:
        print("FAIL " + what)


def ask(path, body, headers=None):
    req = urllib.request.Request(URL + path, data=body, headers=headers or {}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def door(**kw):
    return ask("/test", json.dumps(kw).encode())[1]


sign, priv, auth = Ed25519PrivateKey.generate(), X25519PrivateKey.generate(), os.urandom(32)
PHONE = ev.hb.unit_id(sign)
unit_key = ev.hb.load_key(create=True)
UNIT = ev.hb.unit_id(unit_key)
LAST = {"at": 0, "ts": 0}


def phone_asks(path, payload):
    LAST["ts"] = max(int(time.time()), LAST["ts"] + 1)
    body = json.dumps(payload).encode()
    h = ev.hb.sign_headers(sign, "POST", path, body, ts=LAST["ts"])
    h["X-FR-Phone"] = h.pop("X-FR-Unit")
    return ask(path, body, h)


def write(*watches, **more):
    LAST["at"] = at = max(int(time.time()), LAST["at"] + 1)
    d = {"v": 1, "at": at, "until": at + 604800, "alert": {"pub": box.b64(box._raw_public(priv)), "auth": box.b64(auth)}, "watches": list(watches), **more}
    plain = json.dumps(d).encode().ljust(2048)
    eph, nonce, to = X25519PrivateKey.generate(), os.urandom(12), box._raw_public(ev.box_private(unit_key))
    e = box._raw_public(eph)
    blob = box.b64(box.FORMAT + e + nonce + box._cipher(eph, to, b"", box.LIST_INFO + e + to).encrypt(
        nonce, sign.sign(box.signed_text(UNIT, PHONE, plain)) + plain, (PHONE + "\n" + UNIT).encode()))
    door(sql=[["UPDATE phone_watches SET updated = updated - 60", []]])         # the gap between two lists, gone by
    return phone_asks("/v1/phone/watches", {"unit": UNIT, "blob": blob})


def opened(blob, key):
    raw = box.unb64(blob)
    return json.loads(box._cipher(priv, raw[1:33], auth, box.ALERT_INFO + raw[1:33] + box._raw_public(priv)).decrypt(raw[33:45], raw[45:], (UNIT + "\n" + key).encode()))


RDU, QQA = [35.8776, -78.7875], [33.5, -84.5]
SECRET = base64.b64encode(bytes(32)).decode()       # notsecret
now = int(time.time())
low = dict(zip(("lat", "lon"), rules.destination(RDU, 230, 6)), altFt=1500, ground=False, gs=140, track=50, vrate=-700, callsign="XXX123", at=now - 40, antenna=True)
flight = {"id": "00000000-0000-4000-8000-000000000001", "created": now - 9000, "expires": now + 90000, "secret": SECRET, "moments": ["landed"],
          "target": {"kind": "flight", "number": "XX123", "date": time.strftime("%Y-%m-%d", time.gmtime(now - 9000)), "callsign": "XXX123"},
          "matched": {"origin": "QQA", "destination": "RDU", "originPos": QQA, "destinationPos": RDU, "hex": "a00001", "state": "approach", "airborneAt": now - 4000,
                      "lastSeenAt": now - 40, "last": low, "fired": [{"moment": "took_off", "at": now - 4000}]}}
air = []
detector = ev.Detector()
detector.home = tuple(RDU)
out = io.StringIO()
engine = ev.WatchEngine(detector, ev.Sender(post=lambda b: (200, b"{}")),
                        feed=lambda: {"heardAt": time.time(), "flags": "both", "aircraft": air})
engine.on = True


def tick(again=True):
    if again:
        engine.lists.next_poll = 0
    engine.pause, engine.retry = 0, {}
    with contextlib.redirect_stdout(out):
        engine.tick()


try:
    door(sql=[["INSERT INTO pairings (unit, phone, name, created) VALUES (?, ?, NULL, ?)", [UNIT, PHONE, now - 9 * 86400]],
              ["INSERT INTO owner_phones (phone, added) VALUES (?, ?)", [PHONE, now]],
              ["INSERT INTO phones (id, token, env, kinds, updated) VALUES (?, ?, 'sandbox', '[]', ?)", [PHONE, "ab" * 32, now]]])
    ev.set_watch_phones([PHONE])
    tick()
    check(engine.lists.next_poll > time.time() + 3000, "a relay with the switch off: 404, and an hour's wait")
    door(mode="owner")
    TEST = box.b64(os.urandom(16))
    check(write(flight, test={"key": TEST, "at": now})[0] == 200, "the phone's list is stored")
    tick()
    sent = door()
    check(sent["collected"][0] is not None and len(engine.lists.held) == 1, "the radar collects it, opens it and holds it")
    check(len(sent["sent"]) == 1 and opened(sent["sent"][0]["stratoscan"]["blob"], TEST)["moment"] == "test", "and answers the test through Apple")
    air[:] = [{"hex": "a00001", "source": "antenna", "flight": "XXX123", "lat": RDU[0], "lon": RDU[1], "alt": "ground", "gs": 30, "track": 50, "seenPos": 0, "seen": 0, "dbFlags": 0, "reg": "N12345"}]
    # Apple refuses, and then the phone writes another list before the radar tries again.
    door(apple=503)
    tick(again=False)
    check(len(engine.lists.held[PHONE]["queue"]) == 1, "Apple out of reach: 502, and the alert waits")
    check(write(flight, test={"key": TEST, "at": now})[0] == 200, "(another list)")
    door(apple=200)
    n = len(door()["sent"])
    tick(again=False)
    check(len(door()["sent"]) == n and len(engine.lists.held[PHONE]["queue"]) == 1, "409 list_changed: nothing goes to Apple")
    tick(again=False)
    sent = door()["sent"]
    push = sent[-1]
    a = opened(push["stratoscan"]["blob"], push["stratoscan"]["key"])
    check(len(sent) == n + 1 and a["moment"] == "landed" and a["certain"] is True and a["name"] == "XX123" and a["hex"] == "a00001", "the newer list fetched, it goes, and the phone opens a landing")
    check(push["stratoscan"]["key"] == rules.moment_key(SECRET, "landed", "a00001", a["at"]), "under the key the phone works out")
    check(not any(x in json.dumps(sent) for x in ("XX123", "a00001", "RDU", "landed")), "Apple is told nothing of it")
    missed = phone_asks("/v1/phone/watches/status", {"unit": UNIT, "ack": [TEST]})[1]
    check([m["key"] for m in missed["missed"]] == [push["stratoscan"]["key"]], "the phone can collect it too")
    tick()
    check(len(door()["sent"]) == n + 1, "and it is told once")
    check(phone_asks("/v1/phone/watches", {"blob": None})[0] == 200, "the phone withdraws its list")
    tick()
    check(not engine.lists.held and not os.path.exists(ev.WATCH_COPY) and engine.lists.marks.marks[PHONE]["closed"], "and the radar forgets it")
    check(write(flight)[0] == 200, "(on again)")
    tick()
    check(len(engine.lists.held) == 1 and len(door()["sent"]) == n + 1, "off and on repeats nothing at Apple")
    door(sql=[["DELETE FROM pairings", []]])
    engine.lists.held[PHONE]["queue"] = [{"moment": "test", "key": box.b64(os.urandom(16)), "at": now, "until": now + 7200, "tries": 0, "alert": {"moment": "test", "at": now}}]
    tick(again=False)
    check(not engine.lists.held, "unpaired: 403, and the radar forgets that phone")
    check("a step failed" not in out.getvalue() and not any(x in out.getvalue() for x in ("XX", "a00001", PHONE)), "the radar's log has counts alone")
finally:
    relay.kill()
print("%d checks passed, %d failed" % (passed, fails))
sys.exit(1 if fails else 0)
