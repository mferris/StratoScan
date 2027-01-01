#!/usr/bin/env python3
"""The radar's half of watch alerts with the app closed (#157): the "watch
alerts" part of deploy/events.py. Which phones it accepts, which lists it
believes, what it keeps and forgets, what it says of what it hears, and what
it does with each of the relay's answers. A made-up phone seals the lists and
opens the alerts; relay and core feed are stand-ins, and the clock is ours.

The seals are test_watch_box.py's, the rules test_watch_rules_py.py's, the
relay's side relay/test/watches.test.js's; test_watch_alerts_relay.py runs
this against the relay's own code.

Run: python3 tests/test_watch_alerts_radar.py   (needs the cryptography package)
"""
import base64
import contextlib
import copy
import importlib.util
import io
import json
import math
import os
import pathlib
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
tmp = tempfile.mkdtemp()
STATE, RUN, SEEN = (os.path.join(tmp, d) for d in ("relay", "run", "state"))
os.makedirs(STATE)
os.makedirs(SEEN)
os.environ.update(STRATOSCAN_RELAY_STATE=STATE, STRATOSCAN_RELAY_URL="https://relay.example", STRATOSCAN_EVENTS_RUN=RUN,
                  STRATOSCAN_EVENTS_STATE=SEEN, STRATOSCAN_CORE_FEED="", STRATOSCAN_SHOWN_PORT="0", STRATOSCAN_TAR1090_DB=os.path.join(tmp, "db-*"),
                  STRATOSCAN_NOTABLE_JSON=os.path.join(tmp, "none.json"), STRATOSCAN_FLAGS_JSON=os.path.join(tmp, "none.json"),
                  STRATOSCAN_RECEIVER_JSON=os.path.join(tmp, "receiver.json"), STRATOSCAN_AIRCRAFT_JSON=os.path.join(tmp, "aircraft.json"),
                  STRATOSCAN_PAIRING_RUN=os.path.join(tmp, "pairing"))


def load(name):
    spec = importlib.util.spec_from_file_location(name, D / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ev = load("events")
rules, box = ev._watch_modules()
real_lock, ev.stay_in_memory = ev.stay_in_memory, lambda: True       # the service's right, not this test's
passed = fails = 0


def check(ok, what):
    global passed, fails
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


# Whatever is printed, by anything here, is looked through at the end.
LOG = io.StringIO()
T0 = 1_768_068_000
RDU, QQA = [35.8776, -78.7875], [33.5, -84.5]
HOME = (35.90, -78.80)
UNIT_KEY = Ed25519PrivateKey.generate()
UNIT = ev.hb.unit_id(UNIT_KEY)
SECRET = base64.b64encode(bytes(32)).decode()       # notsecret


class Phone:
    def __init__(self):
        self.sign, self.priv = Ed25519PrivateKey.generate(), X25519PrivateKey.generate()
        self.auth = os.urandom(32)
        self.id = ev.hb.unit_id(self.sign)
        self.rev = 1000

    def to(self):
        return {"pub": box.b64(box._raw_public(self.priv)), "auth": box.b64(self.auth)}

    def list(self, *watches, at=T0, **more):
        return {"v": 1, "at": at, "until": at + 604800, "alert": self.to(), "watches": list(watches), **more}

    def seal(self, d, unit=UNIT, signer=None, plain=None):
        plain = plain if plain is not None else json.dumps(d).encode()
        plain = plain.ljust(-(-len(plain) // 2048) * 2048)
        sig = (signer or self.sign).sign(box.signed_text(unit, self.id, plain))
        eph, nonce, to = X25519PrivateKey.generate(), os.urandom(12), box._raw_public(ev.box_private(UNIT_KEY))
        e = box._raw_public(eph)
        return box.b64(box.FORMAT + e + nonce + box._cipher(eph, to, b"", box.LIST_INFO + e + to).encrypt(
            nonce, sig + plain, (self.id + "\n" + unit).encode()))

    def row(self, d=None, **kw):
        self.rev += 1
        return {"phone": self.id, "rev": self.rev, "expires": 0, "blob": kw.get("blob") or self.seal(d, **kw)}

    def open(self, sent):
        raw = box.unb64(sent["blob"])
        salt = self.auth
        plain = box._cipher(self.priv, raw[1:33], salt, box.ALERT_INFO + raw[1:33] + box._raw_public(self.priv)).decrypt(
            raw[33:45], raw[45:], (UNIT + "\n" + sent["key"]).encode())
        return json.loads(plain)


    def flights(self, sent, unit=UNIT):
        raw, me = box.unb64(sent["blob"]), box._raw_public(self.priv)
        return json.loads(box._cipher(self.priv, raw[1:33], self.auth, box.SHOWN_INFO + raw[1:33] + me).decrypt(raw[33:45], raw[45:], (unit + "\n" + self.id).encode()))


def uid(n):
    return "00000000-0000-4000-8000-%012d" % n


def flight(n=1, callsign="XXX123", moments=("took_off", "approach", "landed"), secret=SECRET, **matched):
    return {"id": uid(n), "created": T0 - 90000, "expires": T0 + 200000, "secret": secret, "moments": list(moments),
            "target": {"kind": "flight", "number": "XX123", "date": "2026-01-10", "dateIs": "departure", "callsign": callsign},
            "matched": {"origin": "QQA", "destination": "RDU", "originPos": QQA, "destinationPos": RDU, **matched}}


def tail(n=2, hex="a00001", kind="radar", nm=10, moments=("near",), secret=SECRET, **matched):
    place = {"kind": kind, "nm": nm} if nm else {"kind": kind}
    w = {"id": uid(n), "created": T0 - 90000, "secret": secret, "moments": list(moments), "place": place,
         "target": {"kind": "aircraft", "hex": hex, "reg": "N12345"}}
    if matched:
        w["matched"] = matched
    return w


def at_nm(nm, bearing=230, of=RDU):
    return rules.destination(of, bearing, nm)


def rec(hex="a00001", flight="XXX123", pos=None, alt=3000, gs=160, track=50, vrate=-900, seen=0, flags=0, **more):
    pos = pos or at_nm(20)
    return {"hex": hex, "source": "antenna", "flight": flight, "lat": pos[0], "lon": pos[1], "alt": alt, "gs": gs, "track": track,
            "vrate": vrate, "seenPos": seen, "seen": seen, "dbFlags": flags, "reg": "N12345", "rare": None, "notable": None, **more}


class Rig:
    """An engine with a relay, a feed and a clock that do as they are told."""

    def __init__(self, *phones, fresh=True, on=None):
        if fresh:
            for f in (ev.WATCH_SWITCH, ev.WATCH_COPY, ev.WATCH_SEEN, ev.SHOWN_OWN, ev.SAVED_OWN, ev.SHOWN_AWAY, ev.PAIR_KEYS, ev.PAIR_PROVED):
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(f)
        if phones:
            ev.set_watch_phones([p.id for p in phones])
        self.now, self.rows, self.air, self.flags = float(T0), [], [], "installed"
        self.calls, self.sent, self.answers = [], [], []
        self.given, self.takes = [], []         # the flights added here, as posted, and the answers to that
        self.listed = list(phones)              # who the relay says is paired
        self.fetch = None                       # an answer to every fetch, in place of the rows
        self.beat = True                        # the receiver writes its list
        self.others = [rec("a000ff", "ZZZ999", at_nm(90))]       # and hears somebody else
        self.heard = self.now
        self.start()

    def start(self):
        self.det = ev.Detector()
        self.det.home = HOME
        self.det.notable = type("N", (), {"get": lambda s, h: None, "loaded": True})()
        self.sender = ev.Sender(post=lambda b: (200, b"{}"))
        self.e = ev.WatchEngine(self.det, self.sender, call=self.call, feed=self.feed, clock=lambda: self.now, unit_key=lambda: UNIT_KEY)
        self.e.on = True

    def call(self, method, path, payload=None):
        self.calls.append((method, path))
        if path == "/v1/unit/watches":
            return self.fetch if self.fetch is not None else (200, {"watches": copy.deepcopy(self.rows)})
        if path == "/v1/unit/phones":
            assert method == "GET" and payload is None
            return (200, {"phones": [{"phone": p.id, "name": "Test phone", "created": 1} for p in self.listed], "offer": None}) if self.listed is not None else (None, None)
        if path == "/v1/unit/shown":
            assert method == "POST" and set(payload) == {"phone", "blob"} and len(payload["blob"]) == 8274
            self.given.append(payload)
            return self.takes.pop(0) if self.takes else (200, {"ok": True, "rev": 1})
        assert (method, path) == ("POST", "/v1/unit/watch-alert") and set(payload) == {"phone", "rev", "key", "blob"}
        assert len(payload["blob"]) == 764 and len(payload["key"]) == 22
        self.sent.append(payload)
        a = self.answers.pop(0) if self.answers else (200, {"sent": True})
        return a(payload) if callable(a) else a

    def feed(self):
        if self.beat:
            self.heard = self.now
        return {"now": self.now, "heardAt": self.heard, "flags": self.flags, "aircraft": copy.deepcopy(self.air + self.others)}

    def tick(self, seconds=5, n=1):
        with contextlib.redirect_stdout(LOG):
            for _ in range(n):
                self.now += seconds
                self.e.tick()
        return self

    def hold(self, *rows):
        self.rows = list(rows)
        self.e.lists.next_poll = 0
        return self.tick()

    def held(self, phone):
        return self.e.lists.held.get(phone.id)

    def watch(self, phone, n=1):
        return next((w for w in self.held(phone)["watches"] if w["id"] == uid(n)), None)

    def fetches(self):
        return sum(1 for c in self.calls if c[0] == "GET")


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


# ---- off is off -------------------------------------------------------------------------
p = Phone()
r = Rig()
r.rows = [p.row(p.list(flight()))]
r.tick(n=50)
check(set(r.calls) == {("GET", "/v1/unit/watches")} and r.fetches() == 1 and not r.held(p) and not r.given
      and not any(os.path.exists(f) for f in (ev.WATCH_COPY, ev.WATCH_SEEN, ev.PAIR_PROVED)), "with nobody accepted: one look, and nothing held, written or answered")
r.tick(n=80)
check(r.fetches() == 2, "and the next ten minutes later")
for text in ("", "[]", "{", '{"enabled": true}', '{"enabled": true, "phones": []}', '{"enabled": false, "phones": ["%s"]}' % p.id,
             '{"enabled": 1, "phones": ["%s"]}' % p.id, '{"enabled": true, "phones": "%s"}' % p.id, '{"enabled": true, "phones": ["x", 7, null]}'):
    pathlib.Path(ev.WATCH_SWITCH).write_text(text)
    r.hold(*r.rows)
    check(not r.held(p) and ev.watch_phones() == frozenset(), "a switch file of %r is off" % text[:40])
other = Phone()
r = Rig(other)
r.hold(p.row(p.list(flight())))
check(r.fetches() == 1 and not r.held(p) and not os.path.exists(ev.WATCH_SEEN), "a correctly signed list from a phone root did not name is ignored")
r.tick(n=23)
check(r.fetches() == 1, "and a row that is nobody's here is asked about at the idle pace")
r.tick(n=2)
check(r.fetches() == 2, "every two minutes")
r.e.on = False
n = len(r.calls)
r.tick(n=200)
check(len(r.calls) == n, "with events off or no phone paired, nothing is asked")

# ---- the switch command ------------------------------------------------------------------
Rig()


def command(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
        code = ev.main(["events.py", "watch-alerts", *args])
    return code, out.getvalue()


check(command() == (0, "watch alerts: off\n"), "the command says off")
check(command("on", p.id) == (0, "watch alerts: on for 1 phone(s)\n") and ev.watch_phones() == {p.id}, "on names a phone")
check(mode(ev.WATCH_SWITCH) == 0o640 and json.loads(pathlib.Path(ev.WATCH_SWITCH).read_text()) == {"enabled": True, "phones": [p.id]},
      "in a file its group may read and only root write")
check(command("on", other.id)[0] == 0 and ev.watch_phones() == {p.id, other.id}, "a second one is added")
bad = [p.id[:-1], p.id + "A", p.id[:-1] + "!", "", "x" * 42 + "-", p.id[:-1] + chr(ord(p.id[-1]) + 1)]
check(all(command("on", b)[0] == 2 for b in bad) and len(ev.watch_phones()) == 2, "an id copied wrongly is refused")
check(command("on")[0] == 2 and command("of")[0] == 2 and command("off", p.id, "x")[0] == 2, "so is a command that is none")
check(command("off", p.id)[0] == 0 and ev.watch_phones() == {other.id}, "off with an id takes that one away")
os.chmod(ev.WATCH_SWITCH, 0)
if os.geteuid():
    check(command() == (1, "this needs root\n"), "it does not say off of a file it may not read")
os.chmod(ev.WATCH_SWITCH, 0o640)
check(command("off") == (0, "watch alerts: off\n") and not os.path.exists(ev.WATCH_SWITCH), "off alone, all of them, and the file with it")
real, ev.WATCH_SEEN = ev.WATCH_SEEN, os.path.join(tmp, "nowhere", "seen.json")
check("installer" in command("on", p.id)[1], "and it says so on a radar whose service has nowhere to keep its record")
ev.WATCH_SEEN = real

# ---- what is accepted -----------------------------------------------------------------------
r = Rig(p)
r.hold(p.row(p.list(flight(), tail())))
check(len(r.held(p)["watches"]) == 2 and json.loads(pathlib.Path(ev.WATCH_SEEN).read_text()) == {p.id: {"at": T0, "closed": False}},
      "a good list is held, and its time is noted")
check(mode(ev.WATCH_SEEN) == 0o600 and mode(ev.WATCH_COPY) == 0o600, "both files are the service's alone")
check("a00001" not in pathlib.Path(ev.WATCH_SEEN).read_text() and "XX" not in pathlib.Path(ev.WATCH_SEEN).read_text().replace(p.id, ""), "the note on storage names no flight")
n = r.fetches()
r.tick(n=23)
check(r.fetches() == n, "it is not asked again within two minutes")
r.tick(n=2)
check(r.fetches() == n + 1, "and is after them")


def refused(row, what, at=T0, clock=None):
    r = Rig(p)
    if clock is not None:
        r.now = float(clock)
    r.hold(row)
    check(r.fetches() == 1 and not r.held(p) and not os.path.exists(ev.WATCH_SEEN) and not os.path.exists(ev.WATCH_COPY), "refused: " + what)


good = p.list(flight(), tail())
refused(p.row(good, signer=other.sign), "a list signed by somebody else")
refused(p.row(good, unit=other.id), "a list for another radar")
refused(dict(other.row(other.list(flight())), phone=p.id), "another phone's list under this one's name")
refused(p.row(good, blob="A" * 2898), "what does not open")
refused(dict(p.row(good), blob=None), "a row with no list")
refused(dict(p.row(good), rev="7"), "a row with no number")
refused(p.row(good), "a list past its end", clock=T0 + 604800)
refused(p.row(p.list(flight(), at=T0 + 700)), "one made too far ahead of this clock")
refused(p.row(dict(good, until=T0 + 604801)), "one that would last longer than a week")
r = Rig(p)
r.hold(p.row(p.list(flight(), at=T0 + 500)))
check(r.held(p) is not None, "a phone's clock may be a little ahead")
r = Rig(p)
r.now = T0 + 604790.0
r.hold(p.row(good))
check(r.held(p) is not None, "a list is good to its last second")
r.fetch = (None, None)
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "and not past it, even with no word from the relay")

# every malformed shape
def broken(change):
    d = json.loads(json.dumps(good))
    change(d, d["watches"][0], d["watches"][1])
    return d


def put(where, key, value):
    def change(d, f, t):
        o = {"d": d, "f": f, "t": t}[where[0]]
        for k in where[1:]:
            o = o[k]
        o[key] = value
    return change


LASTPOS = {"lat": 35.8, "lon": -78.9, "ground": False, "at": T0 - 60, "antenna": True}
SHAPES = {
    "watches missing": lambda d, f, t: d.pop("watches"), "watches an object": put("d", "watches", {}), "a watch that is a text": put("d", "watches", ["x"]),
    "21 watches": put("d", "watches", [tail(n) for n in range(21)]), "two of one id": lambda d, f, t: t.update(id=f["id"]),
    "at a text": put("d", "at", str(T0)), "at a fraction": put("d", "at", T0 + 0.5), "at true": put("d", "at", True), "until missing": lambda d, f, t: d.pop("until"),
    "alert missing": lambda d, f, t: d.pop("alert"), "auth of 31 bytes": put(["d", "alert"], "auth", box.b64(bytes(31))), "pub with padding": put(["d", "alert"], "pub", box.b64(bytes(32)) + "="),
    "a test without a key": put("d", "test", {"at": T0}), "a test key of 15 bytes": put("d", "test", {"key": box.b64(bytes(15)), "at": T0}),
    "an id that is none": put("f", "id", "7"), "no secret": lambda d, f, t: f.pop("secret"), "a secret of 31 bytes": put("f", "secret", base64.b64encode(bytes(31)).decode()),
    "a secret in base64url": put("f", "secret", base64.urlsafe_b64encode(b"\xff" * 32).decode()),
    "an unknown kind": put(["f", "target"], "kind", "group"), "a kind that is a list": put(["f", "target"], "kind", ["flight"]), "an unknown moment": put("f", "moments", ["delayed"]), "moments a text": put("f", "moments", "landed"),
    "an unknown place": put(["t", "place"], "kind", "saved"), "no place": lambda d, f, t: t.pop("place"), "a distance that is a text": put(["t", "place"], "nm", "10"), "a distance below nothing": put(["t", "place"], "nm", -1),
    "an aircraft with no address": lambda d, f, t: t["target"].pop("hex"), "an address of five": put(["t", "target"], "hex", "a0001"), "an address and a line break": put(["t", "target"], "hex", "a00001\n"),
    "a latitude of 95": put(["f", "matched"], "originPos", [95, 0]), "a longitude of 181": put(["f", "matched"], "destinationPos", [0, 181]), "a place of one number": put(["f", "matched"], "originPos", [1]), "a place of true": put(["f", "matched"], "originPos", [True, 0]),
    "an unknown state": put(["f", "matched"], "state", "delayed"), "101 rejected": put(["f", "matched"], "rejected", ["a00001"] * 101), "a rejected that is none": put(["f", "matched"], "rejected", ["zz"]),
    "21 fired": put(["f", "matched"], "fired", [{"moment": "landed", "at": T0}] * 21), "a fired without a time": put(["f", "matched"], "fired", [{"moment": "landed"}]),
    "a last position without a time": put(["f", "matched"], "last", {"lat": 1, "lon": 1, "ground": False, "antenna": True}), "a last speed that is a text": put(["f", "matched"], "last", dict(LASTPOS, gs="fast")),
    "a callsign of 41": put(["f", "target"], "callsign", "X" * 41), "a number a number": put(["f", "target"], "number", 123), "confirmed a 1": put(["f", "matched"], "confirmed", 1), "matched a list": put("f", "matched", []),
    "a time past any": put(["f", "matched"], "lastSeenAt", 10 ** 30),
}
for name, change in SHAPES.items():
    refused(p.row(broken(change)), name)
for name, text in {"a NaN": "NaN", "an infinity": "Infinity", "a number too great to hold": "1e999", "an integer too great to hold": "9" * 400}.items():
    for spot in ('"originPos": [33.5, -84.5]', '"nm": 10', '"at": %d' % T0):
        raw = json.dumps(good)
        assert spot in raw
        value = re.sub(r"(-?[\d.]+)(\]?)$", lambda m: text + m[2], spot)
        refused(p.row(None, plain=raw.replace(spot, value).encode()), "%s in %s" % (name, spot.split(":")[0]))
refused(p.row(None, plain=b'{"v":1,"watches":' + b"[" * 8000 + b"]" * 8000 + b"}"), "16,000 brackets")
refused(p.row(None, plain=b"[" * 16384), "nothing but brackets")
refused(p.row(broken(put("f", "show", 1))), "a show that is a 1")
c = ev.clean_list(p.list(dict(flight(), show=True), flight(3), dict(tail(), show=True), dict(tail(4), show=False)))
check([w.get("show") for w in c["watches"]] == [True, None, True, False], "a flight and an aircraft say whether the screen may show them")
c = ev.clean_list(p.list(tail(nm=99999), tail(3, nm=0.2), tail(4, nm=None), tail(5, kind="me", nm=7), dict(flight(), note="notsecret", schedule={"status": "arrived", "from": {"sched": T0, "gate": "B7"}, "to": {"sched": T0 + 9}, "until": T0 + 99}, place={"kind": "radar"}), extra=1))
check([w["place"].get("nm") for w in c["watches"][:3]] == [50, 1, None], "a watch of 99,999 nm is held to 50, one of 0.2 to 1")
check("nm" not in c["watches"][3]["place"], "how near to the person is not taken, even when it is sent")
check(set(c) == {"at", "until", "alert", "watches"} and set(c["watches"][4]) == {"id", "created", "expires", "target", "moments", "secret", "matched", "schedule"}, "what is not known is not passed on")
check(c["watches"][4]["schedule"] == {"from": {"sched": T0}, "to": {"sched": T0 + 9}, "until": T0 + 99}, "of the airline's schedule, its two times and until when")
check("schedule" not in ev.clean_list(p.list(dict(tail(), schedule={"from": {"sched": T0}, "to": {"sched": T0}, "until": T0})))["watches"][0], "an aircraft has none")
for bad in ({}, {"from": {"sched": T0}, "to": {"sched": T0}}, {"from": {}, "to": {"sched": T0}, "until": T0}, {"from": {"sched": "x"}, "to": {"sched": T0}, "until": T0}, []):
    check(ev.clean_list(p.list(dict(flight(), schedule=bad))) is None, "a schedule of %r" % (bad,))
c = ev.clean_list(p.list(tail(nearAt=T0 - 7000, visit=2, fired=[{"moment": "near", "at": T0 - 7000}])))
check(c["watches"][0]["matched"] == {"nearAt": T0 - 7000, "visit": 2, "fired": []}, "a near entry with no visit, made on the phone by an alert, is dropped, and when it was near is kept")
c = ev.clean_list(p.list(tail(nearAt=T0 - 7000, visit=2, fired=[{"moment": "near", "at": T0 - 7000, "visit": 2}])))
check(len(c["watches"][0]["matched"]["fired"]) == 1, "one with a visit is kept")
r = Rig(p)
r.air = [rec(pos=at_nm(3, of=list(HOME)))]
r.hold(p.row(p.list(tail(nearAt=T0 - 7000, visit=2, fired=[{"moment": "near", "at": T0 - 7000}]))))
r.tick()
check([q["moment"] for q in map(p.open, r.sent)] == ["near"], "so the radar tells of the visit it hears itself")

# ---- the high-water mark -----------------------------------------------------------------------
r = Rig(p)
first, second = p.row(p.list(flight(), at=T0)), p.row(p.list(flight(), at=T0 + 50))
r.hold(first)
r.hold(second)
check(r.held(p)["at"] == T0 + 50, "a newer list takes the place of the last")
r.hold(dict(first, rev=p.rev + 5))
check(not r.held(p) and r.e.lists.marks.marks[p.id] == {"at": T0 + 50, "closed": False}, "an older one, whatever its number, is refused, and what was held goes with it")
r.hold(dict(second, rev=p.rev + 6))
check(r.held(p) is not None, "the newest is still good")
r.start()                                               # the service again, with /run gone: a reboot
os.unlink(ev.WATCH_COPY)
r.hold(first)
check(not r.held(p), "refused after a reboot too")
r.hold(second)
check(r.held(p) is not None, "where the newest is taken again")
r.hold()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY) and json.loads(pathlib.Path(ev.WATCH_SEEN).read_text())[p.id]["closed"] is True, "a phone no longer listed: its list is gone, and is closed")
r.hold(second)
check(not r.held(p), "and does not come back")
r.start()
r.hold(second)
check(not r.held(p), "not after a reboot either")
r.hold(p.row(p.list(flight(), at=T0 + 60)))
check(r.held(p) is not None, "a newer one from the phone is taken")
r.hold()
r.tick(3700, n=200)
check(not os.path.exists(ev.WATCH_SEEN), "a week on, the note is gone from storage")
r = Rig(p)
r.hold(p.row(p.list(flight())))
ev.set_watch_phones([])
r.now += 604900
r.start()
with contextlib.redirect_stdout(LOG):
    r.e.keep(False)
check(r.e.thread is None and not os.path.exists(ev.WATCH_SEEN) and not os.path.exists(ev.WATCH_COPY), "even when events are off since, and no thread was ever started")
r = Rig(p)
real, ev.WATCH_SEEN = ev.WATCH_SEEN, os.path.join(tmp, "nowhere", "seen.json")
r.hold(p.row(p.list(flight())))
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "a radar that cannot write its note down accepts nothing")
ev.WATCH_SEEN = real
check("run the installer again" in LOG.getvalue(), "and says why")
r.hold(p.row(p.list(flight(), at=T0 + 5)))
check(r.held(p) is not None, "until it can")
pathlib.Path(ev.WATCH_SEEN).write_text('{"x": 1')
r.start()
r.hold(p.row(p.list(flight(), at=T0 + 9)))
check(r.held(p) is not None, "a note that is damaged is begun again")

# ---- the relay's answers to a fetch ---------------------------------------------------------------
r = Rig(p)
row = p.row(p.list(flight()))
r.hold(row)
for bad in ((None, None), (500, None), (429, {}), (401, {"error": "clock skew"}), (200, None), (200, {}), (200, {"watches": None}), (200, [])):
    r.fetch, r.e.lists.next_poll = bad, 0
    r.tick()
    check(r.held(p) is not None and r.e.lists.next_poll == r.now + 300, "an answer of %r is no answer: the list stays, and it asks again in five minutes" % (bad,))
r.fetch = (404, {"reason": "off"})
r.e.lists.next_poll = 0
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY) and r.e.lists.next_poll == r.now + 3600, "404: everything is forgotten, and it asks again in an hour")
check(r.e.lists.marks.marks[p.id]["closed"] is False, "the mark is left as it is")
r.fetch = None
r.tick(3601)
check(r.held(p) is not None, "so the same list is good when the service is back")
r.now -= 86400 * 3                                      # the clock is set back
r.rows = []
r.tick()
check(not r.held(p), "a clock set back does not put the next question days off")
r = Rig(p)
r.hold(p.row(p.list(flight())))
ev.set_watch_phones([other.id])
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "a phone taken off the accepted list is forgotten at once")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.e.on = False
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "so is everybody when events go off or no phone is paired")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.hold(p.row(None, blob="A" * 2898))
check(not r.held(p) and r.e.lists.marks.marks[p.id]["closed"] is False, "a list that is refused takes the held one with it, and leaves the mark")


# ---- a flight, from the gate to the ground ------------------------------------------------------------
def fly(r, *legs, step=30):
    """legs: (nm from RDU, alt, gs, vrate), one heard every `step` seconds."""
    for nm, alt, gs, vrate in legs:
        r.air = [rec(pos=at_nm(nm), alt=alt, gs=gs, vrate=vrate)]
        r.tick(step)
    return r


def alerts(r, phone=None):
    return [(phone or p).open(s) for s in r.sent]


r = Rig(p)
r.hold(p.row(p.list(flight(moments=("took_off", "heard", "approach", "landed")))))
fly(r, (120, 20000, 420, 0), (90, 18000, 400, -500))
a = alerts(r)
check([x["moment"] for x in a] == ["took_off", "heard"] and a[0]["timeEstimated"] is True, "first heard on its way: a takeoff that was worked out, and that it is heard")
fly(r, (45, 12000, 300, -1200), (20, 5000, 200, -900), (8, 1800, 150, -700))
a = alerts(r)
check([x["moment"] for x in a] == ["took_off", "heard", "approach"], "then on approach")
a, first = a[1:], r.sent.pop(0)
check(a[1]["name"] == "XX123" and a[1]["hex"] == "a00001" and a[1]["origin"] == "QQA" and a[1]["destination"] == "RDU" and a[1]["home"] is True
      and a[1]["etaS"] > 0 and a[1]["kind"] == "flight" and a[1]["id"] == uid(1) and a[1]["callsign"] == "XXX123" and "nm" not in a[1], "with what the phone needs to say it")
check(r.sent[1]["key"] == rules.moment_key(SECRET, "approach", "a00001", a[1]["at"]) and r.sent[1]["rev"] == r.held(p)["rev"] and r.sent[1]["phone"] == p.id, "under the key the phone works out too")
r.air = []
r.tick(5, n=59)
check(len(r.sent) == 2, "silence is not yet a landing")
r.tick(5, n=5)
a = alerts(r)
check([x["moment"] for x in a] == ["heard", "approach", "landed"] and a[2]["certain"] is False and a[2]["at"] == r.watch(p)["matched"]["last"]["at"] + 1, "five minutes of it, low and near, is a probable one")
r.tick(60, n=62)
check(r.held(p)["watches"] == [], "an hour later the flight has ended here")
r = Rig(p)
r.hold(p.row(p.list(flight())))
fly(r, (30, 6000, 250, -900), (12, 3000, 170, -800), (3, 1000, 140, -700))
r.air = [rec(pos=at_nm(0.3), alt="ground", gs=40, vrate=None)]
r.tick(30)
check(alerts(r)[-1]["moment"] == "landed" and alerts(r)[-1]["certain"] is True and r.watch(p)["matched"]["state"] == "landed", "heard on the ground at the airport, it landed")

# seen taking off, with "heard" asked for too (#270)
def leaving(moments, **more):
    r = Rig(p)
    r.hold(p.row(p.list(dict(flight(moments=moments, origin="RDU", destination="QQA", originPos=RDU, destinationPos=QQA), **more))))
    r.air = [rec(pos=at_nm(4), alt=2000, gs=180, track=230, vrate=2000)]
    r.tick(n=3)
    return r
check([x["moment"] for x in alerts(leaving(("took_off", "heard", "approach", "landed")))] == ["took_off"], "a takeoff it sees is told as one, not as being picked up")
check([x["moment"] for x in alerts(leaving(("heard", "landed")))] == ["heard"], "being picked up is told when no takeoff was asked for")

# a flight that leaves around midnight: only the airline's times say which day's it is (#270)
late = {"kind": "flight", "number": "XX123", "date": "2026-01-09", "dateIs": "departure", "callsign": "XXX123"}
times = {"from": {"sched": T0 - 600}, "to": {"sched": T0 + 5000}, "until": T0 + 60}
# the version before dropped the times it was sent: its copy is read again from the relay, once
r = Rig(p)
r.hold(p.row(p.list(dict(flight(moments=("took_off",), origin="RDU", destination="QQA", originPos=RDU, destinationPos=QQA), target=late,
                        schedule=dict(times, until=T0 + 90000)))))
r.tick()
old = json.loads(pathlib.Path(ev.WATCH_COPY).read_text())
old["v"] = 1
del old["phones"][p.id]["watches"][0]["schedule"]
pathlib.Path(ev.WATCH_COPY).write_text(json.dumps(old))
again = Rig(p, fresh=False)
again.rows = r.rows
again.tick()
check("schedule" in again.watch(p) and again.held(p)["rev"] == r.held(p)["rev"], "after an update the times come from the relay's copy of the same list")
old = json.loads(pathlib.Path(ev.WATCH_COPY).read_text())
check(old["v"] == 5, "(the copy says which version wrote it)")
old["v"] = 3
third = Rig(p, fresh=False)
pathlib.Path(ev.WATCH_COPY).write_text(json.dumps(old))
shows = p.list(dict(flight(moments=("took_off",), origin="RDU", destination="QQA", originPos=RDU, destinationPos=QQA), target=late, show=True))
third.rows = [dict(p.row(shows), rev=old["phones"][p.id]["rev"])]
third.tick()
check(third.watch(p).get("show") is True, "the version before knew no \"show\": its copy is read again too, under the same number")
again.held(p)["watches"][0].pop("schedule")
again.tick(ev.WATCH_POLL_S + 5)
check("schedule" not in again.watch(p), "and it is read once")
check(alerts(leaving(("took_off",), target=late)) == [], "with no times it can't tell, and says nothing")
r = leaving(("took_off",), target=late, schedule=times)
check([x["moment"] for x in alerts(r)] == ["took_off"], "with them it takes off")
check("schedule" in r.watch(p), "they are held until their time")
r.air = []
r.tick(60)
check("schedule" not in r.watch(p) and r.watch(p)["matched"]["hex"] == "a00001" and '"until": %d' % (T0 + 60) not in pathlib.Path(ev.WATCH_COPY).read_text(),
      "and then gone, from the copy too; the flight goes on")
r = Rig(p)
r.hold(p.row(p.list(flight(moments=("took_off",), origin="RDU", destination="QQA", originPos=RDU, destinationPos=QQA))))
r.air = [rec(pos=at_nm(4), alt=2000, gs=180, track=230, vrate=2000)]
r.tick()
check([x["moment"] for x in alerts(r)] == ["took_off"] and "timeEstimated" not in alerts(r)[0] and alerts(r)[0]["home"] is False, "seen leaving the airport it is near")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.air = [rec(pos=at_nm(60), alt=30000, gs=450, vrate=0)]
r.tick()
check(r.sent == [] and r.watch(p)["matched"]["fired"][0]["moment"] == "took_off", "a departure worked out to be over half an hour old is recorded, not told")

r = Rig(p)
r.hold(p.row(p.list(flight(moments=("heard",), routeUnconfirmed=True))))
fly(r, (90, 18000, 400, -500))
a = alerts(r)
check(len(a) == 1 and not {"origin", "destination"} & set(a[0]) and a[0]["callsign"] == "XXX123", "a route that doesn't fit is not said to be where it is going")

# the screen's copy of a flight changes nothing of what is told (#168)
def told(show, looks):
    """A whole flight, with every alert, watch and queue on the way."""
    r = Rig(p)
    r.e.shown.around = lambda lat, lon: (200, {"ac": looks(r), "credit": "x"})
    r.e.shown.network_on, ev.AIRLINES = lambda: True, {"XXX": {}}
    said = []
    r.hold(p.row(p.list(dict(flight(moments=("took_off", "heard", "approach", "landed")), **show), test={"key": box.b64(bytes(16)), "at": T0})))
    for nm, alt, gs, vrate, beat in ((120, 20000, 420, 0, 1), (None, 0, 0, 0, 130), (90, 18000, 400, -500, 1), (None, 0, 0, 0, 100), (45, 12000, 300, -1200, 1),
                                     (20, 5000, 200, -900, 1), (8, 1800, 150, -700, 1), (None, 0, 0, 0, 80)):
        r.air = [rec(pos=at_nm(nm), alt=alt, gs=gs, vrate=vrate)] if nm else []
        for _ in range(beat):
            r.tick()
            r.e.shown.tick()
            w = {k: v for k, v in r.watch(p).items() if k != "show"} if r.watch(p) else None
            said.append(json.dumps([w, r.held(p)["queue"], r.held(p)["here"]], sort_keys=True))
    return [json.dumps(a, sort_keys=True) for a in alerts(r)], [s["key"] for s in r.sent], said, r


def landed_there(r):
    return [{"hex": "a00001", "flight": "XXX123", "lat": RDU[0], "lon": RDU[1], "alt": "ground", "seen_pos": 0}]


plain, shown, looking = told({}, landed_there), told({"show": True}, lambda r: []), told({"show": True}, landed_there)
check(plain[:3] == shown[:3] == looking[:3] and len(plain[0]) >= 4, "alerts, their keys and what is held are the same with a flight shown, whatever the network says of it")
check(looking[3].e.shown.flights and next(iter(looking[3].e.shown.flights.values()))["m"]["state"] == "landed", "(which the screen's own copy took up)")

# silence that says nothing
low = dict(LASTPOS, lat=at_nm(5)[0], lon=at_nm(5)[1], altFt=1500, gs=140, track=50, vrate=-700, callsign="XXX123")
under_way = dict(hex="a00001", state="approach", airborneAt=T0 - 4000, lastSeenAt=T0 - 60, last=low, fired=[{"moment": "took_off", "at": T0 - 4000}, {"moment": "approach", "at": T0 - 600}])
r = Rig(p)
r.hold(p.row(p.list(flight(**under_way))))
r.tick(5, n=300)
check(r.sent == [] and r.watch(p)["matched"]["state"] == "approach", "an aircraft only the phone has heard: this radar's silence says nothing of it")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.tick(5, n=70)
fly(r, (12, 3000, 170, -800), (8, 1800, 150, -700))
r.beat = False
r.tick(5, n=200)
check([x["moment"] for x in alerts(r)] == ["approach"], "a receiver that has stopped is not a landing")
r.beat, r.air = True, []
r.tick(5, n=55)
check(len(r.sent) == 1, "nor is one that has only just come back")
r.tick(5, n=10)
check([x["moment"] for x in alerts(r)] == ["approach", "landed"], "until it has been listening for five minutes")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.tick(5, n=70)
fly(r, (12, 3000, 170, -800))
r.feed_was, r.e.feed = r.e.feed, lambda: None
r.tick(5, n=200)
check(len(r.sent) == 1 and r.held(p) is not None, "a core feed that is down is neither a landing nor the end of the watch")
for name, others in {"no other aircraft": [], "only that one, without a position": [dict(rec(), lat=None, lon=None, seenPos=None)],
                     "others not heard for minutes": [rec("a000ff", "ZZZ999", at_nm(90), seen=61)],
                     "others whose age is not known": [dict(rec("a000ff", "ZZZ999", at_nm(90)), seen=None)],
                     "others from the network alone": [dict(rec("a000ff", "ZZZ999", at_nm(90)), source="network")]}.items():
    r = Rig(p)
    r.hold(p.row(p.list(flight())))
    fly(r, (12, 3000, 170, -800), (8, 1800, 150, -700))
    r.air, r.others = [], others
    r.tick(5, n=200)
    check([x["moment"] for x in alerts(r)] == ["approach"], "a receiver that writes its list and hears %s may be deaf: not a landing" % name)
r.others = [dict(rec("a000ff", "ZZZ999"), lat=None, lon=None, seenPos=None)]
r.tick()
check([x["moment"] for x in alerts(r)] == ["approach", "landed"], "until it hears somebody, with or without a position")

# the phone's list, with the same last position by the phone's clock or a little later
for later, antenna, lands in ((0, True, True), (1, True, True), (30, True, True), (30, False, True), (60, True, True), (61, True, False), (180, False, False)):
    r = Rig(p)
    r.hold(p.row(p.list(flight())))
    r.tick(5, n=70)
    fly(r, (30, 6000, 250, -900), (12, 3000, 170, -800), (8, 1800, 150, -700))
    m = copy.deepcopy(r.watch(p)["matched"])
    m["lastSeenAt"] = m["last"]["at"] = m["last"]["at"] + later
    m["last"]["antenna"] = antenna
    r.air = []
    r.hold(p.row(p.list(flight(**m), at=int(r.now))))
    r.tick(5, n=100)
    r.hold(p.row(p.list(flight(**m), at=int(r.now))))
    r.tick(5, n=20)
    check([x["moment"] for x in alerts(r)] == ["approach"] + ["landed"] * lands and r.watch(p)["matched"]["last"]["at"] == m["last"]["at"],
          "a list with the last position %d s later (%s): %s" % (later, "antenna" if antenna else "network", "one landing" if lands else "not this radar's to say"))

# what turned up on a later flight
gone = dict(under_way, lastSeenAt=T0 - 3000, last=dict(low, at=T0 - 3000), state="lost")
r = Rig(p)
r.hold(p.row(p.list(flight(**gone))))
r.air = [rec(flight="YYY456", pos=at_nm(60), alt=20000, gs=400, track=230, vrate=1500)]
r.tick()
check(r.sent == [] and r.watch(p)["matched"].get("over") is True and r.watch(p)["matched"]["fired"][-1]["moment"] == "landed", "a landing only worked out from a later flight is not sent: the antenna did not hear it")

# ---- hidden, private, and not knowing ---------------------------------------------------------------------
for name, rcd in {"asked not to be tracked": rec(flags=8), "has a privacy address": rec(flags=4), "is in a private category": rec(rare={"private": True}),
                  "is listed in one": rec(notable={"category": "Oligarch"})}.items():
    r = Rig(p)
    r.hold(p.row(p.list(flight(), tail(nm=50))))
    r.air = [dict(rcd, lat=at_nm(20)[0])]
    r.tick(n=3)
    check(r.sent == [] and r.watch(p, 2) is None and "hex" not in r.watch(p)["matched"], "an aircraft that %s: nothing is said, and its watch goes" % name)
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.answers = [(None, None)]
r.air = [rec(pos=at_nm(20))]
r.tick()
check(len(r.held(p)["queue"]) == 1, "(an alert waits for the relay)")
r.air = [rec(pos=at_nm(19), flags=8)]
r.tick(n=20)
check(len(r.sent) == 1 and r.held(p)["queue"] == [] and "a00001" not in pathlib.Path(ev.WATCH_COPY).read_text(), "one that turns out hidden: the alert still waiting is not sent, and its address is gone")
def waiting():
    """A radar with an approach alert the relay did not take."""
    r = Rig(p)
    r.hold(p.row(p.list(flight())))
    r.answers = [(502, {"reason": "apple"})] * 2
    r.air = [rec(pos=at_nm(20))]
    r.tick(n=2)
    assert len(r.sent) == 2 and len(r.held(p)["queue"]) == 1
    return r


for name, change in {"flags none": lambda r: setattr(r, "flags", "none"), "no flags": lambda r: setattr(r, "flags", None),
                     "no answer from the core feed": lambda r: setattr(r.e, "feed", lambda: None)}.items():
    r = waiting()
    change(r)
    r.rows = [p.row(p.list(flight(), test={"key": box.b64(bytes(16)), "at": T0}, at=T0 + 20))]
    r.e.lists.next_poll = 0
    r.tick(n=100)
    check([a["moment"] for a in alerts(r)] == ["approach", "approach", "test"] and len(r.held(p)["queue"]) == 1, "with %s an alert already waiting stays, and only a test goes" % name)
    r.flags, r.e.feed = "both", r.feed
    r.tick()
    check(len(r.sent) == 4 and r.held(p)["queue"] == [], "and it goes when who is hidden is known again")
for flags in (8, 0):
    r = waiting()
    r.held(p)["watches"][0]["expires"] = int(r.now)
    r.tick()
    check(r.held(p)["watches"] == [] and len(r.held(p)["queue"]) == 1 and len(r.sent) == 2, "(its watch has ended, and it still waits)")
    r.air = [rec(pos=at_nm(19), flags=flags)]
    r.tick(n=20)
    check(len(r.sent) == (2 if flags else 3) and r.held(p)["queue"] == [], "an alert that outlived its watch is %s" % ("dropped when the aircraft turns out hidden" if flags else "still sent"))
for flags in ("none", None, "later"):
    r = Rig(p)
    r.flags = flags
    r.hold(p.row(p.list(flight(), tail(nm=50))))
    r.air = [rec(pos=at_nm(20))]
    r.tick(n=5)
    check(r.sent == [] and "hex" not in r.watch(p)["matched"], "with flags %r it cannot tell who is hidden, and everything is held" % flags)
r.flags = "weekly"
r.tick()
check(len(r.sent) == 1, "and goes on when it can")
r = Rig(p)
r.hold(p.row(p.list(flight(), tail(nm=50))))
r.air = [dict(rec(pos=at_nm(20)), source="network")]
r.tick(n=3)
check(r.sent == [], "an aircraft the network reports is not one the antenna heard")
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.air = [rec(pos=at_nm(20)), rec("a00002", pos=at_nm(25))]
r.tick(n=3)
check(r.sent == [], "two aircraft with its callsign: not sure, so nothing")

# ---- near ----------------------------------------------------------------------------------------------------
r = Rig(p)
r.hold(p.row(p.list(tail(), tail(3, kind="me", nm=None))))
r.air = [rec(pos=at_nm(6, of=list(HOME)))]
r.tick(n=3)
a = alerts(r)
check(len(a) == 1 and a[0]["place"] == "radar" and a[0]["name"] == "N12345" and abs(a[0]["nm"] - 6) < 0.11 and a[0]["kind"] == "aircraft", "near the radar, and how near")
r.det.points = {p.id: (HOME[0], HOME[1], T0)}
r.tick(n=3)
a = alerts(r)
check(len(a) == 2 and a[1]["place"] == "me" and "nm" not in a[1] and "nm" not in json.dumps(a[1]), "near the person, only once the phone says where it is, and never how near")
r.det.points = {other.id: (HOME[0], HOME[1], T0)}
r.air = []
r.tick(60, n=70)
r.air = [rec(pos=at_nm(6, of=list(HOME)))]
r.tick(n=3)
check([x["place"] for x in alerts(r)] == ["radar", "me", "radar"], "another phone's place is not this one's; an hour later is another visit")

# ---- the same with only the records that matter ------------------------------------------------------------------
import random  # noqa: E402
rng = random.Random(157)
same = 0
for _ in range(400):
    hexes = ["a0000%d" % i for i in range(1, 7)]
    signs = ["XXX123", "XXX0123", "YYY456", " XXX123 ", "", None]
    air = [rec(rng.choice(hexes), rng.choice(signs), at_nm(rng.choice([1, 4, 9, 30, 48, 90]), rng.choice([50, 230])), rng.choice([3000, "ground", None]),
               rng.choice([None, 0, 150, 400]), rng.choice([None, 50, 230]), rng.choice([None, -900, 0, 900]), rng.choice([0, 20, 200]), rng.choice([0, 0, 0, 8, 4]))
           for _ in range(rng.randint(0, 8))]
    m = rng.choice([{}, dict(under_way), dict(rejected=["a00002", "a00003"]), dict(under_way, rejected=["a00004"])])
    w = ev.clean_list(p.list(rng.choice([flight(**m), tail(hex=rng.choice(hexes), nm=50)])))["watches"][0]
    by_a, by_c = {}, {}
    for x in air:
        by_a.setdefault(x["hex"], []).append(x)
        if x["flight"] is not None:
            by_c.setdefault(rules.normal_callsign(x["flight"]), set()).add(x["hex"])
    places = {"radar": list(HOME), "me": None}
    some, every = (rules.step(w, x, places, {}, T0) for x in (ev.WatchEngine.records(w, by_a, by_c, rules), air))
    for o in (some, every):
        o["among"].sort()
    same += some == every
check(same == 400, "a watch shown only the records that can matter comes out as with all of them (%d of 400)" % same)


# ---- a newer list, and what the radar has worked out ----------------------------------------------------------------
def merged(mine, new):
    a, b = (ev.clean_list(p.list(w))["watches"][0] for w in (mine, new))
    return ev.merge_watch(a, b)


mine = dict(under_way, lastSeenAt=T0, last=dict(low, at=T0))
m = merged(flight(**mine), flight())
check(m["matched"]["hex"] == "a00001" and m["matched"]["state"] == "approach" and [f["moment"] for f in m["matched"]["fired"]] == ["took_off", "approach"], "only the radar has its aircraft: kept")
m = merged(flight(**mine), flight(rejected=["a00001"]))
check(m["matched"].get("hex") is None and "fired" not in m["matched"] and m["matched"]["rejected"] == ["a00001"], "unless the person turned it down")
m = merged(flight(), flight(**mine))
check(m["matched"]["hex"] == "a00001", "only the phone has one: taken")
m = merged(flight(**mine), flight(hex="a00002", state="airborne", lastSeenAt=T0 - 900, fired=[{"moment": "took_off", "at": T0 - 1000}]))
check(m["matched"]["hex"] == "a00002" and m["matched"]["state"] == "airborne" and len(m["matched"]["fired"]) == 1, "different ones: the phone's, and nothing told of the other counts")
older = dict(hex="a00001", state="airborne", lastSeenAt=T0 - 900, fired=[{"moment": "heard", "at": T0 - 1000}], confirmed=True, destination="QQB")
m = merged(flight(**mine), flight(moments=("landed",), **older))
check(m["matched"]["state"] == "approach" and m["matched"]["last"]["at"] == T0 and m["matched"]["confirmed"] is True and m["matched"]["destination"] == "QQB" and m["moments"] == ["landed"],
      "the same: whoever heard it last says how it is, and the person's choices are the phone's")
check([f["moment"] for f in m["matched"]["fired"]] == ["took_off", "heard", "approach"], "and what either told is told")
m = merged(flight(**mine), flight(**dict(mine, state="landed", landedAt=T0 + 60, lastSeenAt=T0 + 60, fired=[{"moment": "landed", "at": T0 + 60, "certain": True}])))
check(m["matched"]["state"] == "landed" and [f["moment"] for f in m["matched"]["fired"]] == ["took_off", "approach", "landed"], "the phone heard it later: the phone's")
m = merged(flight(**mine), flight(secret=base64.b64encode(b"\x01" * 32).decode()))
check(m["matched"].get("hex") is None, "an edited watch has a new secret, and starts from the phone's word")
m = merged(tail(nearAt=T0, visit=4, fired=[{"moment": "near", "at": T0, "visit": 4}]), tail(nearAt=T0 - 9000, visit=1, fired=[{"moment": "near", "at": T0 - 9000, "visit": 1}]))
check(m["matched"] == {"nearAt": T0, "visit": 4, "fired": [{"moment": "near", "at": T0, "visit": 4}]}, "an aircraft: the later visit")
r = Rig(p)
r.hold(p.row(p.list(flight())))
fly(r, (30, 6000, 250, -900), (12, 3000, 170, -800))
n = len(r.sent)
r.hold(p.row(p.list(flight(), at=T0 + 70)))
fly(r, (10, 3000, 170, -800), (8, 1800, 150, -700))
check(len(r.sent) == n and r.watch(p)["matched"]["state"] == "approach", "a list written again in mid-flight repeats nothing")
r.air = []
r.tick(5, n=75)
check(alerts(r)[-1]["moment"] == "landed", "and the radar still knows that it heard the aircraft itself")

# ---- a restart of the service, and of the radar --------------------------------------------------------------------------
r = Rig(p)
r.hold(p.row(p.list(flight())))
r.answers = [(None, None)] * 50
fly(r, (30, 6000, 250, -900))
check(len(r.held(p)["queue"]) == 1, "(an alert is waiting)")
before = r.held(p)
r.air = []
r.start()
r.answers = []
r.fetch = (None, None)
r.tick()
check(r.held(p) is not None and r.held(p)["watches"] == before["watches"] and [x["moment"] for x in alerts(r)][-1] == "approach", "the service started again goes on where it was, the waiting alert too, before the relay answers")
r.start()
saved = pathlib.Path(ev.WATCH_COPY).read_text()
for name, text in {"not JSON": "{", "another shape": "[]", "a watch changed": saved.replace('"kind":"flight"', '"kind":"group"'), "no queue": saved.replace('"queue"', '"q"')}.items():
    pathlib.Path(ev.WATCH_COPY).write_text(text)
    r.start()
    r.tick()
    check(not r.held(p), "a copy that is %s is not used" % name)
pathlib.Path(ev.WATCH_COPY).write_text(saved)
r.start()
r.now += 604800
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "nor one past its end")

# ---- and never on the card, by way of swap ---------------------------------------------------------------------------------
r = Rig(p)
r.hold(p.row(p.list(flight())))
check(r.e.lists.pinned[:].decode() == pathlib.Path(ev.WATCH_COPY).read_text(), "the copy that is written is mapped, so that it is locked with the rest")
r.hold(p.row(p.list(flight(), tail(), at=T0 + 9)))
check(r.e.lists.pinned[:].decode() == pathlib.Path(ev.WATCH_COPY).read_text() and b"N12345" in r.e.lists.pinned[:], "and so is each that takes its place")
r.hold()
check(r.e.lists.pinned is None, "and let go when it goes")
r = Rig(p)
real_pin, r.e.lists.pin = r.e.lists.pin, lambda path: (_ for _ in ()).throw(OSError("no")) if path else None
r.hold(p.row(p.list(flight())))
check(r.held(p) is not None and not os.path.exists(ev.WATCH_COPY), "a copy that cannot be mapped is not kept")
r.e.lists.pin = real_pin
r.tick()
check(os.path.exists(ev.WATCH_COPY), "until it can")
locked = [False]
ev.stay_in_memory = lambda: locked[0]
r = Rig(p)
r.hold(p.row(p.list(flight())))
check(r.calls == [] and not os.path.exists(ev.WATCH_COPY) and "cannot keep a list off its card" in LOG.getvalue(), "a radar that cannot stay out of swap asks for no list, and says why")
locked[0] = True
r.tick()
check(r.held(p) is not None, "until it can")
ev.stay_in_memory = lambda: True


class Libc:
    def __init__(self, answer):
        self.answer, self.asked = answer, []

    def mlockall(self, how):
        self.asked.append(how)
        return self.answer


real_platform, real_cdll = ev.sys.platform, ev.ctypes.CDLL
for answer in (0, -1):
    libc = Libc(answer)
    ev.sys.platform, ev.ctypes.CDLL = "linux", lambda *a, **kw: libc
    check(real_lock() is (answer == 0) and libc.asked == [7], "the system says whether it is locked: %d" % answer)
ev.sys.platform, ev.ctypes.CDLL = real_platform, real_cdll

# ---- sending -------------------------------------------------------------------------------------------------------------
def due(moments=("near",), answers=(), **kw):
    r = Rig(p)
    r.answers = list(answers)
    r.hold(p.row(p.list(tail(moments=moments), **kw)))
    r.air = [rec(pos=at_nm(6, of=list(HOME)))]
    return r.tick()


for status in (True, False):
    r = due(answers=[(200, {"sent": status, "reason": "no_token"})])
    r.tick(n=100)
    check(len(r.sent) == 1 and r.held(p)["queue"] == [], "200 with sent %s: done" % status)
for code in (400, 413):
    r = due(answers=[(code, {"error": "x"})])
    r.tick(n=100)
    check(len(r.sent) == 1 and r.held(p) is not None, "%d: that alert is dropped" % code)
for answer in ((401, {"error": "clock skew"}), (409, {"error": "replayed"}), (429, {"reason": "limit"}), (502, {"reason": "apple"}), (500, None), (None, None), (200, None), (200, {"ok": True})):
    r = due(answers=[answer] * 40)
    start, times = r.now, [0]
    for _ in range(280):
        n = len(r.sent)
        r.tick()
        if len(r.sent) > n:
            times.append(r.now - start)
    check(times == [0, 5, 35, 95, 215, 515, 815], "%r: again after 5, 30, 60 and 120 s, then every 5 minutes until it is too old (%s)" % (answer, times))
    check(len({s["blob"] for s in r.sent}) == len(r.sent) and [a["sent"] for a in alerts(r)] == sorted({a["sent"] for a in alerts(r)}), "sealed afresh each time, with its own time")
r = due(answers=[(403, {"reason": "not_paired"})])
check(not r.held(p) and not os.path.exists(ev.WATCH_COPY), "403: the phone is forgotten")
r = due(answers=[(404, {"reason": "off"})])
check(not r.held(p) and r.e.lists.next_poll == r.now + 3600, "404: everybody is, for an hour")

# the list changed under it
changed = (409, {"reason": "list_changed"})
r = due(answers=[changed])
n = r.fetches()
r.rows = [p.row(p.list(tail(), at=T0 + 5))]
r.tick()
check(r.fetches() == n + 1 and len(r.sent) == 2 and r.sent[1]["rev"] == p.rev and r.sent[1]["key"] == r.sent[0]["key"], "list_changed: fetched at once, and sent again with the new number")
for name, new in {"the watch is gone": [], "it was edited": [tail(secret=base64.b64encode(b"\x02" * 32).decode())], "the moment is not wanted": [tail(moments=())], "it is another aircraft": [tail(hex="a00002")]}.items():
    r = due(answers=[changed])
    r.air = []
    r.rows = [p.row(p.list(*new, at=T0 + 5))]
    r.tick(n=20)
    check(len(r.sent) == 1, "not when " + name)
r = due(answers=[changed] * 9)
for i in range(9):
    r.rows = [p.row(p.list(tail(), at=T0 + 5 + i))]
    r.tick()
check(len(r.sent) == 3 and r.held(p)["queue"] == [], "three times at most")
r = due(answers=[changed] * 9)
r.fetch = (None, None)
r.tick(n=30)
check(len(r.sent) == 1 and len(r.held(p)["queue"]) == 1, "and not at all until the newer list is here")

# the test
KEY, KEY2 = box.b64(bytes(range(16))), box.b64(bytes(range(16, 32)))
r = Rig(p)
r.hold(p.row(p.list(test={"key": KEY, "at": T0})))
check([(a["moment"], a["at"], set(a)) for a in alerts(r)] == [("test", int(r.now), {"v", "moment", "at", "sent"})] and r.sent[0]["key"] == KEY, "a test in the list is answered under its own key, naming nothing")
r.hold(p.row(p.list(test={"key": KEY, "at": T0}, at=T0 + 9)))
r.start()
r.tick(n=3)
check(len(r.sent) == 1, "once, though every list repeats it and the service was restarted")
r.hold(p.row(p.list(test={"key": KEY2, "at": T0 + 20}, at=T0 + 20)))
check(len(r.sent) == 2, "another test is another")
r = Rig(p)
r.hold(p.row(p.list(test={"key": KEY, "at": T0 - 7300})))
check(r.sent == [], "one over two hours old is not answered")
r = Rig(p)
r.answers = [changed]
r.hold(p.row(p.list(test={"key": KEY, "at": T0})))
r.hold(p.row(p.list(tail(), test={"key": KEY, "at": T0}, at=T0 + 9)))
check(len(r.sent) == 2, "a test the list changed under is sent again while the new list has it")
r = Rig(p)
r.answers = [changed]
r.hold(p.row(p.list(test={"key": KEY, "at": T0})))
r.hold(p.row(p.list(tail(), at=T0 + 9)))
check(len(r.sent) == 1, "and not when it does not")

# ---- one phone and another ------------------------------------------------------------------------------------------------
near_home = [rec("a0000%d" % i, "N%d" % i, at_nm(5, of=list(HOME))) for i in range(1, 10)]
bad, flood, ok = Phone(), Phone(), Phone()
r = Rig(bad, flood, ok)
r.answers = [lambda q: (502, {"reason": "apple"}) if q["phone"] == flood.id else (200, {"sent": True})] * 200
r.air = near_home
r.hold(bad.row(None, blob="A" * 2898), {"phone": flood.id}, 7, None, {"phone": 7}, ok.row(ok.list(tail(hex="a00009"))), flood.row(flood.list(*[tail(i, hex="a0000%d" % i) for i in range(1, 9)])))
check(r.held(bad) is None and r.held(ok) is not None and r.held(flood) is None, "a list that does not open, and a row of the wrong shape, cost the others nothing")
r.hold(ok.row(ok.list(tail(hex="a00009"), at=T0 + 9)), flood.row(flood.list(*[tail(i, hex="a0000%d" % i) for i in range(1, 9)])))
r.tick(n=2)
got = [s for s in r.sent if s["phone"] == ok.id]
check(len(got) == 1, "with another phone's eight alerts waiting and all refused, the good phone's still goes")
check(len(r.held(flood)["queue"]) == 8, "the other keeps its own")
r = Rig(p, ok)
r.answers = [(403, {"reason": "no_list"}) if i == 0 else (200, {"sent": True}) for i in range(5)]
r.air = near_home
r.hold(p.row(p.list(tail(hex="a00001"))), ok.row(ok.list(tail(hex="a00001"))))
r.tick()
check(len(r.sent) == 2 and len(r.e.lists.held) == 1, "one alert a tick, in turn; a refusal is for one phone")
r = Rig(p, ok)
r.air = near_home
r.hold(*[x.row(x.list(*[tail(i, hex="a0000%d" % i) for i in range(1, 5)])) for x in (p, ok)])
r.tick(n=7)
check([a["phone"] == b["phone"] for a, b in zip(r.sent, r.sent[1:])] == [False] * 7, "two phones with four alerts each take turns")
r = Rig(p)
real_step = rules.step
rules.step = lambda w, *a: (_ for _ in ()).throw(RuntimeError("XX123 a00001")) if w["id"] == uid(5) else real_step(w, *a)
r.air = near_home
r.hold(p.row(p.list(tail(5, hex="a00002"), tail(6, hex="a00003"))))
rules.step = real_step
check([w["id"] for w in r.held(p)["watches"]] == [uid(6)] and alerts(r)[0]["id"] == uid(6), "a watch that fails is dropped, and the next one runs")
r = Rig(p)
r.air = near_home
r.hold(p.row(p.list(tail(5, hex="a00002"), flight(6))))
r.held(p)["queue"] = [{"moment": "landed", "key": KEY, "at": T0, "until": T0 + 9999, "tries": 0, "alert": {"moment": "landed", "at": math.nan}},
                      {"moment": "test", "key": KEY2, "at": T0, "until": T0 + 9999, "tries": 0, "alert": {"moment": "test", "at": T0}}]
n = len(r.sent)
r.tick()
check(len(r.sent) == n + 1 and r.sent[-1]["key"] == KEY2, "an alert that cannot be sealed is dropped and counted, and the one behind it goes")
r = Rig(p)
r.answers = [(None, None)] * 99
r.hold(p.row(p.list(*[tail(i, hex="a0000%d" % (i % 9 + 1)) for i in range(20)])))
for q in range(30):
    r.e.add(r.held(p), {"moment": "test", "key": str(q), "until": T0 + 9999})
check([q["key"] for q in r.held(p)["queue"]] == [str(i) for i in range(10, 30)], "at most twenty wait, and the oldest go first")
r = Rig(p)
r.air = [dict(rec(pos=at_nm(20)), **bad) for bad in ({"lat": math.nan}, {"lat": math.inf}, {"gs": "x"}, {"flight": 7}, {"hex": None}, {"seenPos": math.nan}, {"vrate": math.inf})] + [7, None]
r.hold(p.row(p.list(flight(), tail(nm=50))))
r.tick(n=3)
check(len(r.held(p)["watches"]) >= 1, "a feed with nonsense in it stops nothing")

# ---- ordinary alerts come first ------------------------------------------------------------------------------------------
r = due(answers=[(None, None)] * 1)
r.sender.queue.append({"kind": "emergency", "ts": int(r.now), "hex": "a00009"})
real_time, ev.time.time = ev.time.time, lambda: r.now
r.tick(n=10)
check(len(r.sent) == 1, "while an ordinary alert is due to go, no watch alert is sent")
r.sender.next_try = r.now + 600
r.tick()
check(len(r.sent) == 2, "one the relay will not take for now does not hold them for ever")
ev.time.time = real_time

# The real service, with a relay that never answers a watch question.
Rig(p)
ev.set_enabled(True)
hung, asked = threading.Event(), threading.Event()


def stuck(*a):
    asked.set()
    hung.wait(20)
    return None, None


def aircraft(hex_, squawk):
    with open(ev.AIRCRAFT_JSON, "w") as f:
        json.dump({"now": time.time(), "aircraft": [{"hex": hex_, "seen": 1, "r_dst": 10.0, "r_dir": 90, "alt_baro": 9000, "squawk": squawk}]}, f)


posts = []
det = ev.Detector()
snd = ev.Sender(post=lambda b: (posts.append(b), (200, b'{"ok":true}'))[1])
svc = ev.Service(detector=det, sender=snd, locations=ev.PhoneLocations(call=lambda *a: (None, None)),
                 watches=ev.WatchEngine(det, snd, call=stuck, feed=lambda: None, unit_key=lambda: UNIT_KEY))
with contextlib.redirect_stdout(LOG):
    svc.tick()
    check(asked.wait(5), "(the watch thread is waiting on the relay)")
    aircraft("a00077", "7700")
    began = time.monotonic()
    svc.tick()
    took = time.monotonic() - began
check(took < 1 and [e["kind"] for b in posts for e in b] == ["emergency"], "an emergency goes at once while a watch question hangs (%.2f s)" % took)
thread = svc.watches.thread
with contextlib.redirect_stdout(LOG):
    svc.tick()
check(svc.watches.thread is thread and thread.daemon, "there is one thread, and it does not keep the service from stopping")
svc.watches.keep = lambda on: (_ for _ in ()).throw(RuntimeError("no"))
aircraft("a00078", "7500")
os.utime(ev.AIRCRAFT_JSON, (1, 1))
snd.next_try = 0
with contextlib.redirect_stdout(LOG):
    svc.tick()
check(len(posts) == 2, "and one goes even when the watch part fails outright")
hung.set()
svc.watches.on = False
Rig()
ev.set_enabled(False)
idle = ev.Service(detector=ev.Detector(), sender=ev.Sender(post=lambda b: (200, b"{}")), locations=ev.PhoneLocations(call=lambda *a: (None, None)))
with contextlib.redirect_stdout(LOG):
    idle.tick()
check(idle.watches.thread is None, "with no phone paired there is no thread at all")
code = "import sys; sys.path.insert(0, %r)\nimport events\ns = events.Service()\ns.tick()\nprint([m for m in ('watchrules', 'watchbox') if m in sys.modules])" % str(D)
out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
check(out.stdout.strip().endswith("[]"), "nor are the rules or the seals loaded: %s%s" % (out.stdout, out.stderr[-300:]))
r = Rig(p)
real, ev._watch_modules = ev._watch_modules, lambda: None
r.tick(n=3)
check(r.calls == [], "a radar an update has not given the rules yet asks for nothing")
ev._watch_modules = real

# ---- the relay call ----------------------------------------------------------------------------------------------------------
class Reply(io.BytesIO):
    status = 200


real_open, real_key = ev.urllib.request.urlopen, ev._unit_key
ev._unit_key = lambda: UNIT_KEY
big = json.dumps({"watches": ["x" * 200000]}).encode()
ev.urllib.request.urlopen = lambda req, timeout: Reply(big)
check(ev.watch_call("GET", "/v1/unit/watches") == (200, json.loads(big)), "an answer of 200,000 bytes is read")
ev.urllib.request.urlopen = lambda req, timeout: Reply(b" " * (ev.WATCH_REPLY_MAX + 5))
check(ev.watch_call("GET", "/v1/unit/watches") == (200, None), "one over the limit is no answer")
ev.urllib.request.urlopen = lambda req, timeout: Reply(b"[" * 200000)
check(ev.watch_call("GET", "/v1/unit/watches") == (200, None), "nor is one of brackets")


def refuse(body):
    def f(req, timeout):
        raise ev.urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(body))
    return f


ev.urllib.request.urlopen = refuse(b'{"reason":"list_changed"}')
check(ev.watch_call("POST", "/v1/unit/watch-alert", {}) == (409, {"reason": "list_changed"}), "an error's reason is read")
check(ev.relay_call("GET", "/v1/unit/locations") == (409, None), "the other calls are as they were")
ev.urllib.request.urlopen = refuse(b"<html>")
check(ev.watch_call("POST", "/v1/unit/watch-alert", {}) == (409, None), "or none, if it has none")


class Drip:
    status = 200
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read1(self, n): return b"x"


real_mono, tick = ev.time.monotonic, [0.0]
ev.time.monotonic = lambda: tick.__setitem__(0, tick[0] + 5) or tick[0]
ev.urllib.request.urlopen = lambda req, timeout: Drip()
check(ev.watch_call("GET", "/v1/unit/watches") == (None, None) and tick[0] < 100, "an answer that comes a byte at a time is given up on")
ev.time.monotonic, ev.urllib.request.urlopen, ev._unit_key = real_mono, real_open, real_key

# ---- the flights added at the screen, on the phones (#212) ---------------------------------------------------------------------
def added(n, callsign="XXX123", **matched):
    return {"id": uid(n), "created": T0 - 100, "until": T0 + 600000, "target": {"kind": "flight", "number": "XX123", "date": "2026-01-10", "dateIs": "departure", "callsign": callsign},
            "matched": {"origin": "QQA", "destination": "RDU", "originPos": QQA, "destinationPos": RDU, **matched}}


def own(r, *flights):
    """As a person at the screen left them."""
    with r.e.shown.lock:
        r.e.shown.own = {w["id"]: w for w in flights}
        r.e.shown.own_turn += 1
        r.e.shown.offer()
    return r


a, b = Phone(), Phone()
r = own(Rig(a, b), added(51, state="airborne", hex="a00001", last={"lat": 1, "lon": 2, "at": T0, "ground": False, "antenna": True}))
r.hold(a.row(a.list(gone=[])), b.row(b.list()))
check(not r.given, "a change waits a little, so that several go as one")
r.tick(20)
want = {"id": uid(51), "number": "XX123", "callsign": "XXX123", "date": "2026-01-10", "from": {"code": "QQA", "pos": QQA}, "to": {"code": "RDU", "pos": RDU}}
check([g["phone"] for g in r.given] == [a.id] and a.flights(r.given[0])["flights"] == [want], "the phone whose app knows of them is given them, and nothing of where the aircraft is; an older app is sent nothing")
r.tick(60, 5)
check(len(r.given) == 1, "once")
r.e.shown.own[uid(51)] = added(51, state="landed", landedAt=T0)
r.tick(20, 3)
check(len(r.given) == 1, "nor again for how one stands")
own(r, added(51, state="landed", landedAt=T0), added(52, "XXX456")).tick(20, 3)
first, second = a.flights(r.given[0]), a.flights(r.given[-1])
check(len(r.given) == 2 and [f["id"] for f in second["flights"]] == [uid(51), uid(52)] and second["at"] > first["at"], "again when one is added")
short = added(53, routeUnconfirmed=True)
short["matched"].pop("originPos")
own(r, short)
r.tick(20, 3)
check(a.flights(r.given[-1])["flights"] == [] and len(r.given) == 3, "none left is told too; one without a whole route is never sent")
r.start()
own(r, added(51)).tick(5)
r.tick(20)
check(len(r.given) == 4, "after a restart it is sent once more")

# taken off on a phone
r.hold(a.row(a.list(gone=[uid(51).upper()], at=T0 + 1)), b.row(b.list(at=T0 + 1)))
check(not r.e.shown.own and not os.path.exists(ev.SHOWN_OWN), "taken off on one phone, it ends on the radar")
r.tick(20, 2)
check(a.flights(r.given[-1])["flights"] == [], "and on every phone")
n = len(r.given)
r.tick(5, 3)
check(len(r.given) == n, "the same word again does nothing more")

# one that is over by itself: a copy sent then would say when
r = own(Rig(a), added(51), added(52, "XXX456", state="landed", landedAt=T0 - 100), added(53, "XXX789"))
r.hold(a.row(a.list(gone=[])))
r.tick(20)
r.e.shown.keep_own(rules, T0 + 7200)
r.tick(20, 3)
check(set(r.e.shown.own) == {uid(51), uid(53)} and len(r.given) == 1, "one that ended by itself sends nothing")
r.e.shown.rows["f3"] = ({uid(53)}, r.now)
check(r.e.shown.remove("f3"), "(one removed at the screen)")
r.tick(20, 3)
check(len(r.given) == 2 and [f["id"] for f in a.flights(r.given[-1])["flights"]] == [uid(51)], "it goes with the next change a person makes")
r.e.shown.end({uid(51)})
r.tick(20, 3)
check(len(r.given) == 3 and a.flights(r.given[-1])["flights"] == [], "one ended on a phone goes by itself")
own(r, added(54, state="landed", landedAt=T0 - 100)).tick(20, 3)
r.e.shown.keep_own(rules, T0 + 7200)
r.e.shown.end({uid(54)})
r.tick(20, 3)
check(len(r.given) == 5 and a.flights(r.given[-1])["flights"] == [], "also when it was over here already: the other phones may still show it")
r.e.shown.end({uid(54)})
r.tick(20, 3)
check(len(r.given) == 5, "once")

# an alert asked for on a phone
r = own(Rig(a), added(51))
tied = dict(flight(moments=("approach", "landed")), own=uid(51))
r.hold(a.row(a.list(tied, flight(2, "YYY456"), gone=[], at=T0)))
check(r.watch(a) is not None and "show" not in r.watch(a), "a phone can ask to be told of it")
r.answers = [(None, None)] * 50
fly(r, (30, 6000, 250, -900))
check(len(r.held(a)["queue"]) == 1, "(an alert is waiting)")
r.e.shown.end({uid(51)})
r.tick()
check(r.watch(a) is None and not r.held(a)["queue"] and r.watch(a, 2) is not None, "ended at the radar, it is told no more, the waiting alert neither; the others go on")

# what goes wrong here is no list's business
for answer, wait, what in ((404, {}), 3700, "switched off, or an older relay: asked again in an hour"), ((403, {"reason": "no_list"}), 125, "no list there"), ((None, None), 10, "no answer"), ((503, {}), 10, "a busy relay"):
    r = own(Rig(a), added(51))
    r.takes = [answer]
    r.hold(a.row(a.list(flight(2, "YYY456"), gone=[])))
    r.tick(20)
    check(len(r.given) == 1 and r.watch(a, 2) is not None, "%s: the list stays" % what)
    r.tick(5 if wait > 10 else 1)
    check(len(r.given) == 1, "%s: not at once" % what)
    r.e.lists.held[a.id]["until"] = T0 + 604800
    r.tick(wait)
    check(len(r.given) == 2, "%s: later it is sent" % what)
# the relay may have kept the one whose answer was lost
r = own(Rig(a))
r.hold(a.row(a.list(gone=[])))
r.tick(20, 3)
n = len(r.given)
r.takes = [(None, None)]
own(r, added(51)).tick(20, 2)
check(n == 1 and len(r.given) == 2, "(none; then one is added, and no answer comes)")
own(r).tick(20, 6)
check(len(r.given) == 3, "removed before it was sent again: that is still said, once")
r = own(Rig(a), added(51))
r.takes = [(400, {})]
r.hold(a.row(a.list(gone=[])))
r.tick(20, 6)
check(len(r.given) == 1, "refused as malformed: not sent again")
r.sender.queue.append({"kind": "emergency"})
r.sender.next_try = 0
own(r, added(51), added(52, "XXX456")).tick(20, 3)
check(len(r.given) == 1, "an ordinary alert goes first")
check(ev.clean_list({**a.list(), "gone": [uid(1)] * 41}) is None and ev.clean_list({**a.list(), "gone": ["x"]}) is None and "gone" not in ev.clean_list(a.list())
      and ev.clean_list(a.list(gone=[]))["gone"] == [] and "own" not in ev.clean_list(a.list(dict(tail(), own=uid(1))))["watches"][0], "what a list may say of them")

# ---- the aircraft and types saved at the screen, on the phones ------------------------------------------------------------------
def save(r, *rows):
    """Saved at the screen: {id: it}, as SavedAircraft keeps it."""
    r.e.shown.saved.own = {uid(n): {"id": uid(n), "created": T0 - 50, "nm": 10, **x} for n, x in rows}
    r.e.shown.saved.turn += 1
    r.e.shown.saved.tick()
    return r


def near(n, own, secret=SECRET):
    return {"id": uid(n), "own": uid(own), "secret": secret}


def fly_past(r, *nm, step=30, **kw):
    for d in nm:
        r.air = [rec(pos=at_nm(d, of=HOME), flight="N12345", **kw)] if d is not None else []
        r.tick(step)
    return r


a, b, old = Phone(), Phone(), Phone()
r = save(Rig(a, b, old), (60, {"hex": "a00001", "reg": "N12345"}), (61, {"type": "A388", "nm": 20}))
r.hold(a.row(a.list(dict(tail(5, "a00077"), show=True), gone=[])), b.row(b.list(gone=[])), old.row(old.list(dict(tail(6, "a00066"), show=True))))
r.tick(20, 4)
rows = [{"id": uid(60), "hex": "a00001", "reg": "N12345", "nm": 10}, {"id": uid(61), "type": "A388", "nm": 20}]
check(sorted(g["phone"] for g in r.given) == sorted([a.id, b.id]), "what was saved here goes to each phone whose app knows of it")
check(all((a if g["phone"] == a.id else b).flights(g)["aircraft"] == rows for g in r.given), "all of it, to each")
check(not any(x in json.dumps((a if g["phone"] == a.id else b).flights(g)) for g in r.given for x in ("a00077", "a00066")), "and never what another phone's list holds, nor its own")
check(all(set((a if g["phone"] == a.id else b).flights(g)) == {"v", "at", "flights", "aircraft"} for g in r.given) and r.e.shown.sharing, "in the sealed part, beside the flights an older app reads")
n = len(r.given)
save(r, (60, {"hex": "a00001", "reg": "N12345"}))
r.tick(20, 3)
check(len(r.given) == n + 2 and a.flights(next(g for g in r.given[n:] if g["phone"] == a.id))["aircraft"] == rows[:1], "one removed here is gone from every phone")
r.hold(a.row(a.list(gone=[uid(60)], at=T0 + 1)), b.row(b.list(gone=[], at=T0 + 1)))
check(not r.e.shown.saved.own and not os.path.exists(ev.SAVED_OWN), "removed on one phone, it ends on the radar")
r.tick(20, 3)
check(b.flights([g for g in r.given if g["phone"] == b.id][-1])["aircraft"] == [], "and on the others")
r.hold(a.row(a.list(gone=[], at=T0 + 2)), b.row(b.list(gone=[], at=T0 + 2)))
r.start()
r.tick(5, 3)
check(not r.e.shown.saved.own, "nothing brings it back: a later list, nor a restart")
# only what a person did makes a copy go: one that came on the air just then would show in the time of it
r = Rig(a, old)
r.others = []
save(r, (60, {"reg": "N12345"}), (61, {"hex": "a00002", "reg": "N12346"}))
r.hold(a.row(a.list(gone=[], nears=[])), old.row(old.list(gone=[])))
r.tick(20, 4)
n = len(r.given)
check(n == 2 and r.e.shown.sharing_aircraft and [x["reg"] for x in a.flights(next(g for g in r.given if g["phone"] == a.id))["aircraft"]] == ["N12345", "N12346"], "(both given)")
r.air = [rec("a00001", "N12345", at_nm(30, of=HOME), reg="N12345"), rec("a00002", "N12346", at_nm(30, of=HOME), reg="N12346", dbFlags=8)]
r.now += 61
r.e.shown.saved.tick()
r.tick(20, 4)
check([x.get("hex") for x in r.e.shown.saved.own.values()] == ["a00001"] and len(r.given) == n, "an address learned, or one found hidden, sends nothing by itself")
check(r.e.shown.add_flight({"aircraft": {"type": "A388"}}) == {"ok": True}, "(a person saves another)")
r.e.shown.saved.tick()
r.tick(20, 4)
got = a.flights([g for g in r.given if g["phone"] == a.id][-1])["aircraft"]
check(len(r.given) == n + 2 and [(x.get("hex"), x.get("type")) for x in sorted(got, key=lambda x: "type" in x)] == [("a00001", None), (None, "A388")], "both go with the next change a person makes: %s" % got)
r.hold(old.row(old.list(gone=[], at=T0 + 1)))
r.tick(5)
check(r.e.shown.sharing and not r.e.shown.sharing_aircraft and r.e.shown.answer()["sharesAircraft"] is False, "a phone whose app has flights only: the screen doesn't say that aircraft go to it")
# a restart with one kept: nothing is said of the aircraft until the radar has looked
r = save(Rig(a), (60, {"hex": "a00001", "reg": "N12345"}))
r.e.shown.saved.save()
r.flags = "none"
r.start()
r.hold(a.row(a.list(gone=[])))
r.tick(20, 2)
check(len(r.given) == 1 and "aircraft" not in a.flights(r.given[0]), "while the radar can't tell who is hidden it says nothing of them, so the phone keeps what it has")
r.flags = "installed"
r.e.shown.saved.tick()
r.tick(20, 2)
check(a.flights(r.given[-1])["aircraft"] == rows[:1], "then it does")
# unpaired: nothing more goes to that phone, and what it asked for ends
ev.set_watch_phones([b.id])
n = len(r.given)
save(r, (60, {"hex": "a00001", "reg": "N12345"}), (62, {"reg": "N12346"}))
r.tick(20, 3)
check(len(r.given) == n and a.id not in r.e.lists.held, "a phone no longer paired is given nothing")

# a phone asks to be told when one of them is near
r = save(Rig(a, b), (60, {"hex": "a00001", "reg": "N12345"}))
r.hold(a.row(a.list(gone=[], nears=[near(70, 60)])), b.row(b.list(gone=[])))
fly_past(r, 30, 14, 9, 7, 5)
got = [a.open(s) for s in r.sent]
check(len(got) == 1 and got[0]["id"] == uid(70) and got[0]["moment"] == "near" and got[0]["hex"] == "a00001" and got[0]["name"] == "N12345" and got[0]["place"] == "radar" and got[0]["nm"] <= 10 and r.sent[0]["phone"] == a.id,
      "near, that phone is told, once, and no other: %s" % got)
check(r.sent[0]["key"] == rules.moment_key(SECRET, "near", "a00001", got[0]["at"]), "under the rules' own key")
fly_past(r, None, step=120)
fly_past(r, 30, 9)
check(len(r.sent) == 1, "back inside the hour is the same visit")
r.tick()
r.start()
r.e.shown.saved.tick()
r.tick(5)
fly_past(r, 9, 8)
check(len(r.sent) == 1, "and so it is after a restart")
fly_past(r, None, step=1900)
fly_past(r, None, None, None, step=1900)
r.e.shown.saved.tick()
fly_past(r, 20, 9)
check(len(r.sent) == 2, "an hour gone, it has come again: %s" % len(r.sent))
# another distance: what is there already is no news, and what was only passed over is news when it comes
r = save(Rig(a), (61, {"type": "A388", "nm": 20}))
r.hold(a.row(a.list(gone=[], nears=[near(71, 61)])))
big = {"type": {"code": "A388"}}
fly_past(r, 45, 45, **big)
def reach(nm):
    r.e.shown.saved.own = {i: dict(x, nm=nm) for i, x in r.e.shown.saved.own.items()}
reach(50)
fly_past(r, 45, 45, **big)
check(not r.sent and not r.held(a)["queue"], "made longer, one that was inside it already is no news")
r.tick()
r.start()
r.e.shown.saved.tick()
r.tick(5)
reach(5)
fly_past(r, 45, 20, 8, **big)
check(not r.sent, "(outside the shorter one)")
fly_past(r, 3, **big)
got = [a.open(s) for s in r.sent]
check(len(got) == 1 and got[0]["nm"] <= 5, "then shorter, and it comes near: told, across a restart too: %s" % got)
reach(20)
fly_past(r, 3, 12, **big)
check(len(r.sent) == 1, "and once a visit still")
# there already when asked: no news
r = save(Rig(a), (60, {"hex": "a00001", "reg": "N12345"}))
r.air = [rec(pos=at_nm(5, of=HOME), flight="N12345")]
r.hold(a.row(a.list(gone=[], nears=[near(70, 60)])))
fly_past(r, 5, 4, 3)
check(not r.sent, "one that was near when it was asked for is no news")
# the phone's own watch and the radar's row for the same aircraft: one alert
r = save(Rig(a), (60, {"hex": "a00001", "reg": "N12345"}), (61, {"type": "A388"}))
r.hold(a.row(a.list(tail(5), gone=[], nears=[near(70, 60), near(71, 61)])))
fly_past(r, 30, 14, 9, 7, type={"code": "A388"})
check(len(r.sent) == 1, "one aircraft, one alert, however many ways it is saved: %s" % [a.open(s)["id"] for s in r.sent])
# a type: at most every half hour, never a government's or a hidden one
r = save(Rig(a), (61, {"type": "A388"}))
r.hold(a.row(a.list(gone=[], nears=[near(71, 61)])))
def many(r, nm, **kw):
    r.air = [rec(h, h.upper(), at_nm(nm, of=HOME), reg=reg, type={"code": "A388"}, **(kw if h == "a00002" else {})) for h, reg in (("a00002", "N12346"), ("a00003", "N12347"))]
    r.tick(30)
many(r, 30), many(r, 9), many(r, 8)
got = [a.open(s) for s in r.sent]
check(len(got) == 1 and got[0]["name"] == "A388 N12346" and got[0]["hex"] == "a00002" and got[0]["kind"] == "aircraft", "one of a type is told by its type and its tail number, the next not at once: %s" % got)
for kw, what in (({"dbFlags": 8}, "hidden"), ({"rare": {"group": "government"}}, "a government's"), ({"notable": {"category": "Governments"}}, "a government's, by the list"), ({"rare": {"private": True}}, "a private person's")):
    r = save(Rig(a), (61, {"type": "A388"}))
    r.hold(a.row(a.list(gone=[], nears=[near(71, 61)])))
    for nm in (30, 9, 8):
        x = rec("a00002", "N12346", at_nm(nm, of=HOME), reg="N12346", type={"code": "A388"})
        x.update(kw)
        r.air = [x]
        r.tick(30)
    check(not r.sent, "one of a type that is %s is never told" % what)
# removed while its alert waits
r = save(Rig(a), (60, {"hex": "a00001", "reg": "N12345"}))
r.hold(a.row(a.list(gone=[], nears=[near(70, 60)])))
r.answers = [(None, None)] * 50
fly_past(r, 30, 14, 9)
check(len(r.held(a)["queue"]) == 1 and r.held(a)["visits"], "(an alert is waiting)")
r.e.shown.end({uid(60)})
r.tick()
check(not r.held(a)["queue"] and not r.held(a)["nears"] and not r.held(a)["visits"], "ended at the radar, the waiting alert goes too")
r = save(Rig(a), (60, {"hex": "a00001", "reg": "N12345"}))
r.hold(a.row(a.list(gone=[], nears=[near(70, 60)])))
r.answers = [(None, None)] * 50
fly_past(r, 30, 14, 9)
r.hold(a.row(a.list(gone=[], nears=[], at=T0 + 1)))
check(not r.held(a)["queue"], "nor is it sent once the phone has turned it off")
# what a list may say
l = a.list()
check(ev.clean_list({**l, "nears": [near(70, 60)]})["nears"] == [near(70, 60)] and "nears" not in ev.clean_list(l) and ev.clean_list({**l, "nears": []})["nears"] == [] and ev.clean_list({**l, "nears": [dict(near(70, 60), lat=1)]})["nears"] == [near(70, 60)]
      and all(ev.clean_list({**l, "nears": x}) is None for x in ([near(i, 60) for i in range(70, 91)], [near(70, 60)] * 2, [{"id": uid(70)}], [dict(near(70, 60), secret="no")], "x"))
      and ev.clean_list({**a.list(tail(70)), "nears": [near(70, 60)]}) is None, "twenty at most, each with its own id and secret")
# ---- a phone proves it read the pairing code ------------------------------------------------------------------------------
def proof(phone, k, unit=UNIT):
    return box.pair_proof(box.unb64(k, 16), unit, phone.id)


def proving(phone, k, *watches, **more):
    return phone.list(*watches, gone=[], proof=proof(phone, k) if k else "", **more)


a, b, c = Phone(), Phone(), Phone()
r = Rig()
pairs = load("pairing")
pairs._events = lambda: ev
name, k = ev.issue_pair_key()
name2, k2 = ev.issue_pair_key()
check(len(k) == 22 and k != k2 and mode(ev.PAIR_KEYS) == 0o600, "a key is 128 random bits, in a file for its reader alone")
r.hold(a.row(proving(a, k, flight())), b.row(proving(b, None, flight(2))), c.row(c.list(flight(3), gone=[])))
check(r.held(a) and not r.held(b) and not r.held(c) and ev.watch_phones() == {a.id} and ev.named_phones() == frozenset(), "the phone whose list proves it read the code is accepted, and no other")
check(mode(ev.PAIR_PROVED) == 0o600 and k not in pathlib.Path(ev.PAIR_PROVED).read_text(), "written down by the service, without the key")
r.tick(20, n=20)
told = [(g["phone"], (b if g["phone"] == b.id else a).flights(g)) for g in r.given]
said = [d for i, d in told if i == b.id]
check(len(said) == 1 and said[0]["scan"] == T0 and said[0]["flights"] == [], "a phone with an app that can is told, once, to scan the code, and given no flight")
check(any(i == a.id for i, _ in told) and all("scan" not in d for i, d in told if i == a.id) and not any(i == c.id for i, _ in told),
      "the accepted one is not; nor one whose app is older")
r.e.shown.routes = None
r.start()
r.hold(*r.rows)
check(r.held(a) and not r.held(b), "it is still accepted after a restart")

# what the relay could try
r.hold(a.row(proving(a, k, flight())), b.row(b.list(flight(2), gone=[], proof=proof(a, k))))
check(not r.held(b), "another phone's proof is no proof")
r.hold(a.row(proving(a, k, flight())), b.row(proving(b, k, flight(2))))
check(not r.held(b) and ev.watch_phones() == {a.id}, "one key confirms one phone: the next with it is refused")
for bad, what in ((proof(b, k2, unit=a.id), "a proof for another radar"), (proof(b, box.b64(bytes(16))), "a proof with a key this radar never gave"),
                  (proof(b, k2)[:-1], "a proof cut short"), (7, "a proof that is no text"), ("\ud800", "a proof that is no text at all")):
    r.hold(b.row(b.list(flight(2), gone=[], proof=bad)))
    check(not r.held(b) and b.id not in ev.watch_phones(), "refused: " + what)
forged = b.row(proving(b, k2, flight(2)), signer=c.sign)
r.hold(forged)
check(not r.held(b), "refused: the right proof in a list the phone did not sign")
r.hold(b.row(proving(b, k2, flight(2), at=T0 - 604800)))
check(not r.held(b), "refused: the right proof in a list that is over")
real, ev.PAIR_PROVED = ev.PAIR_PROVED, os.path.join(tmp, "nowhere", "proved.json")
r.hold(b.row(proving(b, k2, flight(2))))
check(not r.held(b), "with nowhere to write it down, nobody is confirmed")
n = len(r.given)
r.hold(c.row(proving(c, None, flight(3), at=int(r.now))))
r.tick(100, n=8)
check(len(r.given) == n, "and nobody is told to scan a code that would not help")
ev.PAIR_PROVED = real
r.hold(b.row(proving(b, k2, flight(2), at=int(r.now))))
check(r.held(b), "(and with it, it is)")

# scanned again, taken away, unpaired
r = Rig()
name, k = ev.issue_pair_key()
r.hold(a.row(proving(a, k, flight())))
name2, k2 = ev.issue_pair_key()
r.hold(a.row(proving(a, k2, flight(), at=T0 + 60)))
check(r.held(a) and ev._pair_proved()[0] == {a.id: name2}, "scanned again: the phone goes by the new key")
r.hold(a.row(proving(a, k2, flight(), at=T0 + 61)), b.row(proving(b, k, flight(2))))
check(not r.held(b), "and the old one is used up")
name3, k3 = ev.issue_pair_key()
ev.forget_pair_keys(a.id)
check(ev.watch_phones() == frozenset() and [e.get("not") for e in ev._pair_keys()[0].values()] == [[a.id]], "removed at the radar: it is accepted no more, and a key still open is no good to it")
r.hold(a.row(proving(a, k3, flight(), at=T0 + 80)))
check(not r.held(a) and ev.watch_phones() == frozenset(), "so the proof of a code it read just before does not bring it back")
r.hold(c.row(proving(c, k3, flight(3), at=T0 + 80)))
check(r.held(c), "but that key is good to the phone that came in its place")
ev.forget_pair_keys(c.id)
r.hold(a.row(proving(a, k2, flight(), at=T0 + 90)))
check(not r.held(a), "its old proof does not bring it back")
r.tick(100, n=4)
check([a.flights(g).get("scan") for g in r.given if g["phone"] == a.id][-1:] == [T0 + 90], "and it is told to scan the code")
name, k = ev.issue_pair_key()
r.hold(a.row(proving(a, k, flight(), at=T0 + 120)))
check(r.held(a) is not None, "paired again, with a new code: accepted")
ev.PairProofs.write({a.id: name, c.id: "0" * 16}, {"1" * 16})
check(ev.watch_phones() == {a.id} and c.id not in pathlib.Path(ev.PAIR_PROVED).read_text(), "the service can't accept a phone by a key root did not give")

# taken away between the look that confirmed it and the next
r = Rig()
name, k = ev.issue_pair_key()
r.e.on = True
r.rows = [a.row(proving(a, k, flight()))]
r.tick()
check(r.held(a) is not None and not r.e.phones, "(confirmed and held in this very look)")
n = len(r.given)
ev.forget_pair_keys(a.id)
r.tick()
check(not r.held(a), "its list goes at once, whatever the relay goes on saying")
r.tick(100, n=20)
check(not r.held(a) and all(a.flights(g).get("scan") for g in r.given[n:]), "and stays gone, with nothing given but the word to scan")

r = Rig()
name, k = ev.issue_pair_key()
r.listed = [a]
r.hold(a.row(proving(a, k, flight())))
r.rows = []
r.tick(130)
check(ev.watch_phones() == {a.id} and r.calls.count(("GET", "/v1/unit/phones")) == 1, "a list taken back by a phone still paired: it stays accepted")
r.tick(120, n=20)
check(r.calls.count(("GET", "/v1/unit/phones")) == 1, "and is not asked about all the time")
r.listed = None
r.hold(a.row(proving(a, k, flight(), at=int(r.now))))
r.hold()
check(ev.watch_phones() == {a.id}, "no answer about who is paired says nothing")
r.listed = []
r.hold()
check(ev.watch_phones() == frozenset(), "the phone unpaired itself: forgotten")
r.hold(a.row(proving(a, k, flight(), at=int(r.now))))
check(not r.held(a), "and its old proof is used up")

# how long, how many
Rig()
real_time, ev.time.time = ev.time.time, lambda: float(T0)
names = [ev.issue_pair_key()[0] for _ in range(25)]
check(len(ev._pair_keys()[0]) == ev.PAIR_KEYS_MOST, "a bounded number is kept")
ev.time.time = lambda: float(T0 + ev.PAIR_KEY_LIFE_S - 1)
check(len(ev._unused(ev._pair_keys()[0], ev.time.time())) == ev.PAIR_KEYS_MOST, "for a year")
ev.time.time = lambda: float(T0 + ev.PAIR_KEY_LIFE_S + 1)
name, k = ev.issue_pair_key()
check(set(ev._pair_keys()[0]) == {name}, "and no longer")
check(ev.issue_pair_key(k)[0] == name and len(ev._pair_keys()[0]) == 1, "the same key handed over twice is one")
for bad in ("", "A" * 21, "A" * 21 + "B", "A" * 23, 7):
    try:
        ev.issue_pair_key(bad)
        check(False, "not a key: %r" % (bad,))
    except (ValueError, TypeError):
        pass
# the relay's word on who is paired only ever takes away
ev.PairProofs.write({a.id: name}, set())
ev.note_pair_phones([a.id])
name2, k2 = ev.issue_pair_key()
ev.note_pair_phones([a.id, b.id])
check(ev.watch_phones() == {a.id}, "a phone the relay lists is not accepted for that")
ev.note_pair_phones([b.id])
check(ev.watch_phones() == frozenset() and set(ev._pair_keys()[0]) == {name2}, "one it no longer lists is forgotten; the key of a code still open stays")
ev.time.time = real_time
# root reads the service's file as data
os.unlink(ev.PAIR_PROVED)
os.symlink(ev.PAIR_KEYS, ev.PAIR_PROVED)
check(ev._pair_proved() == ({}, set()), "root follows no link there")
os.unlink(ev.PAIR_PROVED)
os.mkfifo(ev.PAIR_PROVED)
check(ev._pair_proved() == ({}, set()), "and waits for no pipe")
os.unlink(ev.PAIR_PROVED)
for junk in ("", "[]", '{"phones": 7, "used": {}}', '{"phones": {"x": "y"}, "used": [7]}', "[" * 60000, '"' + "x" * 70000 + '"'):
    pathlib.Path(ev.PAIR_PROVED).write_text(junk)
    pathlib.Path(ev.PAIR_KEYS).write_text(junk.replace("phones", "keys"))
    check(ev.watch_phones() == frozenset() and ev._pair_keys()[0] == {}, "a spoiled file accepts nobody: %r" % junk[:20])
Rig()
check(command("on", b.id)[0] == 0 and ev.named_phones() == {b.id}, "(root names one)")
name, k = ev.issue_pair_key()
ev.PairProofs.write({a.id: name}, set())
check(command() == (0, "watch alerts: on for 2 phone(s)\n") and command("on", c.id)[0] == 0 and ev.named_phones() == {b.id, c.id},
      "the command counts both, and never writes a confirmed one down as named")
check(command("off", a.id)[0] == 0 and ev.watch_phones() == {b.id, c.id}, "off takes a confirmed one away too")
command("off")
real, ev.stay_in_memory = ev.stay_in_memory, lambda: False
r = Rig()
name, k = ev.issue_pair_key()
r.hold(a.row(proving(a, k, flight())), b.row(proving(b, None)))
r.tick(100, n=4)
check(ev.watch_phones() == frozenset() and not r.given, "where a list can't be kept off the card none is opened, not even for its proof")
ev.stay_in_memory = real

# ---- a factory reset -------------------------------------------------------------------------------------------------------
r = Rig(p)
r.hold(p.row(p.list(flight())))
pairing = load("pairing")
pairing._call = lambda *a: {}
pairing.forget_everything()
check(not any(os.path.exists(f) for f in (ev.WATCH_SWITCH, ev.WATCH_COPY, ev.WATCH_SEEN, ev.SAVED_OWN, ev.PAIR_KEYS, ev.PAIR_PROVED)), "a factory reset takes the accepted phones, the copy and the note")
r.tick()
check(not r.held(p) and not os.path.exists(ev.WATCH_SEEN), "and the service forgets the rest")

# ---- nothing in the log, and the files that ship -----------------------------------------------------------------------------
log = LOG.getvalue()
told = [x for x in ("XX123", "XXX123", "N12345", "a00001", "a0000", "RDU", "QQA", p.id, other.id, ok.id, UNIT, SECRET, KEY, uid(1)[:8], "a00077 watch") if x in log.replace("sent 1 emergency a00077", "").replace("sent 1 emergency a00078", "")]
check(not told and "events: watch alerts: sent 1" in log, "the log has counts, and never a flight, an address, a phone or a key: %s" % told)
check("Traceback" not in log and "a step failed" not in log, "and no step failed on the way")
svcfile = (D / "stratoscan-events.service").read_text()
check("\nStateDirectory=stratoscan-events\nStateDirectoryMode=0700\n" in svcfile and "ProtectSystem=strict" in svcfile, "the service may write its state directory, 0700, and nothing else new")
src = (D / "events.py").read_text()
block = src[src.index("# ---- watch alerts (#157)"):src.index("\n# ---- the watched flights on the radar's own screen (#168)")]
check("network=1" not in block and "status()" not in block, "the alerts never ask the network for aircraft")
check(block.count("/v1/unit/phones") == 1 and '"/v1/unit/phones"' in block[block.index("    def gone(self"):block.index("    def tell(self")],
      "nor the relay which phones to accept: only which to forget")
image = (ROOT / "image/build.sh").read_text()
check("/var/lib/stratoscan-relay/watch-alerts.json /var/lib/stratoscan-relay/pair-keys.json" in image, "an image ships neither the accepted phones nor a key")

print("%d checks passed, %d failed" % (passed, fails))
sys.stdout.flush()
os._exit(1 if fails else 0)
