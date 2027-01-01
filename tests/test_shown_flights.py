#!/usr/bin/env python3
"""The watched flights on the radar's own screen (#168): "ShownFlights" in
deploy/events.py works out where they are, asks the network where the antenna
can't hear, and hands them to the core feed, which answers this radar's own
screen and nobody else (/api/watch-positions).

That no alert changes by any of it is tests/test_watch_alerts_radar.py's.

Run: python3 tests/test_shown_flights.py   (needs the cryptography package)
"""
import base64
import contextlib
import copy
import http.server
import importlib.util
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
tmp = tempfile.mkdtemp()
none = os.path.join(tmp, "none.json")
os.environ.update(STRATOSCAN_RELAY_STATE=os.path.join(tmp, "relay"), STRATOSCAN_RELAY_URL="https://relay.example.com",
                  STRATOSCAN_EVENTS_RUN=os.path.join(tmp, "run"), STRATOSCAN_EVENTS_STATE=tmp, STRATOSCAN_CORE_FEED="",
                  STRATOSCAN_SHOWN_PORT="0", STRATOSCAN_TAR1090_DB=os.path.join(tmp, "db-*"), STRATOSCAN_NOTABLE_JSON=none,
                  STRATOSCAN_FLAGS_JSON=os.path.join(tmp, "flags.json"), STRATOSCAN_RECEIVER_JSON=none, STRATOSCAN_AIRCRAFT_JSON=none,
                  STRATOSCAN_CORE_LOOKUPS="0", STRATOSCAN_NET_RELAY="0", STRATOSCAN_CORE_PORT="0")


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), D / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ev, cf = load("events"), load("core-feed")
rules = ev._watch_modules()[0]
ev.AIRLINES = {"XXX": {}, "YYY": {}}
passed = fails = 0
LOG = io.StringIO()


def check(ok, what):
    global passed, fails
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


T0 = 1_768_068_000
RDU, FAR = [35.8776, -78.7875], [51.0, -1.0]
SECRETS = [base64.b64encode(bytes([i]) * 32).decode() for i in range(9)]       # notsecret
KEYS = {"hex", "name", "callsign", "state", "how", "lat", "lon", "at", "heardAt", "altFt", "gs", "track", "etaS", "from", "to", "dest", "path", "trail", "ahead", "cover"}


def flight(n=1, cs="XXX123", show=True, day="2026-01-10", **matched):
    w = {"id": "00000000-0000-4000-8000-%012d" % n, "created": T0 - 90000, "expires": T0 + 400000, "secret": SECRETS[n % 9],
         "moments": ["landed"], "target": {"kind": "flight", "number": cs, "date": day, "dateIs": "departure", "callsign": cs},
         "matched": {"origin": "QQA", "destination": "RDU", "originPos": FAR, "destinationPos": RDU, **matched}}
    if cs is None:
        w["target"] = {"kind": "flight", "date": day}
    if show is not None:
        w["show"] = show
    return w


def heard(nm, at=T0, hex="a00001", state="airborne", antenna=False, **more):
    """What a phone knows of a flight in the air, `nm` from RDU."""
    pos = rules.toward(RDU, FAR, nm)
    return dict(hex=hex, callsign="XXX123", state=state, airborneAt=T0 - 7200, firstMatchedAt=T0 - 7200, lastSeenAt=at,
                fired=[{"moment": "took_off", "at": T0 - 7200}],
                last=dict({"lat": pos[0], "lon": pos[1], "altFt": 35000, "ground": False, "gs": 450, "track": 260, "vrate": 0,
                           "at": at, "antenna": antenna, "callsign": "XXX123"}, **more))


def rec(nm, hex="a00001", flight="XXX123", source="antenna", seen=0, **more):
    pos = rules.toward(RDU, FAR, nm)
    return {"hex": hex, "source": source, "flight": flight, "lat": pos[0], "lon": pos[1], "alt": 34000, "gs": 440, "track": 250, "vrate": 0,
            ("seenPos" if source == "antenna" else "seen_pos"): seen, "dbFlags": 0, **more}


stop = lambda code, pos, city="Town": {"code": code, "city": city, "pos": pos}
TWO = [stop("QQA", FAR), stop("RDU", RDU)]


class Rig:
    def __init__(self, *lists, net=False):
        for path in (ev.SHOWN_BOOK, ev.SHOWN_AWAY, ev.SHOWN_OWN, ev.SAVED_OWN):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
        self.now, self.air, self.flags = float(T0), [], "installed"
        self.asked, self.answer, self.sky = [], None, []
        self.trails, self.net, self.listed = None, net, {}
        self.routes, self.looked = {"XXX123": TWO}, []
        self.start()
        self.lists(*lists)

    def start(self):
        det = ev.Detector()
        det.notable = type("N", (), {"get": lambda s, h: self.listed.get(h), "loaded": True})()
        self.s = ev.ShownFlights(det, self.feed, clock=lambda: self.now, unit_key=lambda: None, ask=self.around,
                                 trails=lambda prefix: self.trails)
        self.s.network_on = lambda: self.net
        self.s.routes.ask, self.s.routes.spawn = self.route, lambda work: work()
        self.s.rough.ask = lambda rules: (None, None)       # tests/test_radar_turbulence.py's

    def lists(self, *lists):
        """One list for each phone."""
        self.held = {}
        for i, watches in enumerate(lists):
            got = ev.clean_list({"at": T0, "until": T0 + 604800, "alert": {"pub": ev.hb.b64url(bytes(32)), "auth": ev.hb.b64url(bytes(32))},
                                 "watches": copy.deepcopy(watches)})
            assert got is not None
            self.held["phone%d" % i] = got
        self.s.give(self.held)
        return self

    def lists_again(self):
        self.s.give(self.held)
        return self

    def route(self, callsign):
        self.looked.append(callsign)
        return self.routes.get(callsign)

    def feed(self):
        return {"heardAt": self.now, "flags": self.flags, "aircraft": copy.deepcopy(self.air)}

    def around(self, lat, lon):
        self.asked.append((self.now, lat, lon))
        if self.answer is not None:
            return self.answer.pop(0) if isinstance(self.answer, list) else self.answer
        return 200, {"ac": copy.deepcopy(self.sky), "pending": 0, "partial": False, "credit": "Flight data: a network"}

    def tick(self, seconds=5, n=1):
        for _ in range(n):
            self.now += seconds
            self.s.give(self.held)
            self.s.tick()
        return self

    @property
    def doc(self):
        return self.s.answer()

    @property
    def rows(self):
        return self.doc["flights"]


# ---- what may be shown ------------------------------------------------------------------
r = Rig()
check(r.s.answer() == {"v": 1, "now": T0, "credit": None, "forecastAt": None, "flights": [], "list": [], "removed": 0, "add": True, "routes": "off", "find": True, "aircraft": [], "shares": False, "sharesAircraft": False}, "nothing watched: an empty answer")
r = Rig([flight(show=None, **heard(100, antenna=True)), flight(2, show=False, **heard(100, hex="a00002"))])
r.air = [rec(90), rec(90, hex="a00002")]
r.tick(n=3)
check(r.rows == [] and r.s.given == [] and not r.s.flights, "a flight whose list says nothing of the screen is not shown, nor is a private one")
r = Rig([flight(**heard(100))])
check(r.doc is None, "before the first look there is no answer, not an empty one")
r.air = [rec(90, seen=2)]
r.tick()
check(len(r.rows) == 1 and set(r.rows[0]) == KEYS and set(r.doc) == {"v", "now", "credit", "forecastAt", "flights", "list", "removed", "add", "routes", "find", "aircraft", "shares", "sharesAircraft"} and r.doc["v"] == 1, "the answer holds these fields and no others")
f = r.rows[0]
check((f["hex"], f["name"], f["callsign"], f["state"], f["how"], f["at"]) == ("a00001", "XXX 123", "XXX123", "airborne", "antenna", T0 + 3), "heard by the antenna, and when")
check((f["altFt"], f["gs"], f["track"], f["from"], f["to"], f["dest"], f["path"]) == (34000, 440, 250, "QQA", "RDU", RDU, True) and 700 < f["etaS"] < 1500, "where it goes, and about when")
check(all(type(f[k]) is int for k in ("at", "altFt", "gs", "track", "etaS")) and f["trail"][-1] == [f["lat"], f["lon"], 34000, f["at"]] and json.dumps(r.doc), "in whole numbers, its trail ending where it is")
text = json.dumps(r.doc)
check(not [x for x in (SECRETS[1], "phone0", "0000-4000", "moments", '"landed"', "secret", "fired") if x in text] and "secret" not in json.dumps(r.s.given), "nothing of a phone, a secret or an alert")
check(r.doc["credit"] is None, "with the antenna's positions alone there is nobody to credit")
for number, more, name in ((" xx0123", {}, "XX 0123"), ("XXX 123", {}, "XXX 123"), (None, {}, "XXX123"), ("  ", {}, "XXX123"), ("XX123", {}, "XX 123")):
    r = Rig([flight(**heard(100))])
    t = r.held["phone0"]["watches"][0]["target"]
    t.pop("number") if number is None else t.update(number=number)
    r.lists_again().tick()
    check(r.rows[0]["name"] == name, "named as the app's rows are: %r is %r (%r)" % (number, r.rows[0]["name"], name))
r = Rig([flight()])
r.air = [rec(600)]
r.tick()
check(len(r.rows) == 1 and r.doc["credit"] is None, "found by the antenna by its callsign; nothing to credit")
for name, change in {"landed": dict(state="landed", landedAt=T0), "over": dict(state="airborne", over=True), "on the ground elsewhere": dict(elsewhere=True),
                     "still at its gate": dict(state="waiting", last=dict(heard(100)["last"], ground=True))}.items():
    r = Rig([flight(**dict(heard(100), **change))]).tick()
    check(r.rows == [], "not one that is " + name)
r = Rig([flight(cs=None, **heard(100))])
for k in ("originPos", "destinationPos", "origin", "destination"):
    r.held["phone0"]["watches"][0]["matched"].pop(k)
r.air = [rec(90)]
r.tick()
check(len(r.rows) == 1 and (r.rows[0]["dest"], r.rows[0]["etaS"], r.rows[0]["path"], r.rows[0]["from"]) == (None, None, False, None), "an aircraft with no route is shown, with no path and no time")
r = Rig([flight(routeUnconfirmed=True, **heard(100))]).tick()
check((r.rows[0]["from"], r.rows[0]["to"], r.rows[0]["dest"], r.rows[0]["path"]) == (None, None, None, False), "a route that doesn't fit is not said to be where it is going")
r = Rig([flight(**heard(100))]).tick()
r.now += 61
check(r.rows == [] and r.doc["credit"] is None, "what is over a minute old is not given out")

# ---- where it is when nobody hears it ----------------------------------------------------
r = Rig([flight(**heard(2000))]).tick(30)
check((r.rows[0]["how"], r.rows[0]["at"]) == ("network", T0), "the phone's last position, while it is new")
check(r.doc["credit"] == ev.SHOWN_CREDIT, "which came from the network, so that is named")
r.tick(3600)
f = r.rows[0]
gone = rules.distance_nm([f["lat"], f["lon"]], rules.toward(RDU, FAR, 2000))
check((f["state"], f["how"], f["at"]) == ("estimated", "estimated", int(r.now)) and 380 < gone < 480, "an hour on it is where it should be by now, and says it is estimated")
r.tick(5 * 3600)
check(r.rows[0]["state"] == "lost" and r.rows[0]["path"] is False, "long after it was due it is lost, and still listed")

# "Estimated" is said exactly when the app says it: its state is estimated or
# lost. Silence counts at once inside the antenna's ring, and beyond it once
# the network was asked and does not have it, when nothing will ask, or after
# twelve minutes (WatchTracker.tick and mark).
tracker = (ROOT / "ios/StratoScan/Models/WatchTracker.swift").read_text()
view = (ROOT / "ios/StratoScan/ViewModels/RadarViewModel.swift").read_text()
check("if state == .estimated || state == .lost {\n                    estimated = true" in tracker
      and "self.lookedAndMissed($0, at: $1, model: model) || !self.isLookedFor($0, now: now, model: model)\n                    || self.unheardLong($0, now: now)" in tracker
      and "WatchMatch.distanceNm(radar, place) <= model.ringNm" in tracker and "let ringNm: Double = %d" % ev.SHOWN_RING_NM in view
      and "silentAfterS = 2 * WatchBudget.budgetAloneAirborneS" in tracker and ev.SHOWN_SILENT_S == 2 * rules.BUDGET_ALONE_AIRBORNE_S,
      "the app's own rules for it are still these")
leftout = (ROOT / "ios/StratoScan/Models/WatchMatch.swift").read_text()
check("leftOut: Set<String> = [%s]" % ", ".join('"%s"' % x for x in ev.SHOWN_NOT_AIRLINES) in leftout, "and so are the airlines it leaves out")


def silent(nm, seconds, net=True, home=RDU, **more):
    """Heard once by the antenna `nm` from RDU, then not for `seconds`."""
    r = Rig([flight(**heard(nm + 1, altFt=9000))], net=net)
    r.s.detector.home = home and tuple(home)
    r.air = [rec(nm, alt=9000, **more)]
    r.tick()
    r.air = []
    r.answer = (429, {})                # the network never gets to say anything
    return r.tick(5, n=seconds // 5)


def said(r):
    return r.rows[0]["state"], r.rows[0]["how"]


check(said(silent(18, 55)) == ("airborne", "antenna"), "silent under a minute: as heard")
r = silent(18, 120)
check(said(r) == ("estimated", "estimated") and r.rows[0]["at"] == int(r.now), "two minutes silent inside the antenna's ring: estimated")
r.air = [rec(12, alt=7000)]
check(said(r.tick()) == ("airborne", "antenna"), "heard again: not any more")
check(said(silent(60, 120)) == ("airborne", "antenna") and said(silent(60, 725)) == ("estimated", "estimated"),
      "outside it, while the network is still to be asked: after twelve minutes")
check(said(silent(60, 120, net=False)) == ("estimated", "estimated"), "or at once when nothing will ask")
check(said(silent(18, 120, home=None)) == ("airborne", "antenna"), "a radar that does not know where it is has no ring")
r = silent(18, 30)
r.feed = r.s.feed = lambda: {"heardAt": r.now - 500, "flags": "installed", "aircraft": []}
check(said(r.tick(5, n=12)) == ("airborne", "antenna"), "a receiver that says nothing has not missed it")
r = silent(60, 30)
r.answer = None
r.tick(5, n=40)
check(r.asked and said(r) == ("estimated", "estimated"), "asked about, and not in the answer: estimated")
r = Rig([flight(cs="FDX123", **heard(100))], net=True)
ev.AIRLINES["FDX"] = {}
check(r.tick(60, n=9).asked == [], "a cargo airline's flight is not asked about, as in the app")
del ev.AIRLINES["FDX"]

# ---- hidden and private ---------------------------------------------------------------------
for name, more in {"hidden": dict(dbFlags=8), "under a privacy address": dict(dbFlags=4), "in a private category": dict(rare={"private": True})}.items():
    r = Rig([flight(**heard(100))]).tick()
    check(len(r.rows) == 1, "(shown)")
    r.air = [rec(90, **more)]
    r.tick()
    check(r.rows == [] and not r.s.flights, "found to be %s: gone at once" % name)
    r.air = []
    r.tick(n=20)
    check(r.rows == [], "and it stays so when nobody mentions it")
r = Rig([flight(**heard(100))]).tick()
r.air = [rec(90, dbFlags=8)]
r.tick()
r.air = []
r.tick()
r.tick(90000)
check(r.rows == [], "not even a day later")
r = Rig([flight(**heard(100))]).tick()
r.listed = {"a00001": ["Oligarch", "", "", ""]}
r.tick()
check(r.rows == [], "one this radar's own list has in a private category, though no antenna hears it")
r = Rig([flight(**heard(100))]).tick()
pathlib.Path(os.environ["STRATOSCAN_FLAGS_JSON"]).write_text(json.dumps({"v": 1, "ladd": "a00001", "pia": ""}))
r.s.hidden = ev.HiddenDb()
r.tick()
check(r.rows == [], "one that this week's list of hidden addresses has")
os.unlink(os.environ["STRATOSCAN_FLAGS_JSON"])
r = Rig([flight(**heard(100))], net=True)
r.tick(120)
r.sky = [rec(60, source="network", dbFlags=8)]
r.tick(400, n=2)
check(len(r.asked) > 0 and r.rows == [], "one the network says is hidden")
r = Rig([flight()], net=True)
r.sky = [rec(60, source="network", dbFlags=8)]
r.tick(60, n=30)
check(r.rows == [], "and such a one is never found")
r = Rig([flight(**heard(100))]).tick()
r.flags = "none"
r.tick()
check(r.rows == [], "where nobody can say who is hidden, nothing is shown")

# Only the network knows: held back until it has spoken, or can't, or 30 s.
hidden, plain = [rec(60, source="network", dbFlags=8)], [rec(60, source="network")]
r = Rig([flight(**heard(100))], net=True)
r.sky = hidden
seen = []
publish = r.s.publish
r.s.publish = lambda *a: (publish(*a), seen.append(len(r.rows)))
r.tick(n=12)
check(len(r.asked) == 1 and set(seen) == {0} and not r.s.flights, "hidden by the network's word alone: not shown for a moment, not even at the start")
r = Rig([flight(**heard(100))], net=True)
r.sky, r.answer = plain, (429, {})
r.tick()
check(r.doc["flights"] == [] and len(r.asked) == 1, "held back while the network is busy with the screen's own view")
r.answer = None
check(len(r.tick().rows) == 1 and r.rows[0]["how"] == "network", "shown with the first answer")
r = Rig([flight(**heard(100))], net=True)
r.answer = (200, {"ac": [], "pending": 1, "partial": True})
gone = [len(r.tick().rows) for _ in range(9)]
check(gone == [0] * 6 + [1] * 3, "no answer: shown after 30 s (%s)" % gone)
r = Rig([flight(**heard(100))], net=True)
check(len(r.tick().rows) == 1 and len(r.asked) == 1, "asked, and not in the answer: shown")
for answer in ((None, None), (500, {}), (503, {"reason": "quota"}), (503, {"reason": "busy"}), (503, {"reason": "off"}), (200, {"ac": [], "reason": "busy"})):
    r = Rig([flight(1, **heard(100)), flight(2, "XXX9", **heard(900, hex="a00002"))], net=True)
    r.answer = answer
    check(len(r.tick().rows) == 2, "a try that fails or is refused holds nothing back: %s" % (answer,))
r = Rig([flight(**heard(100))])
r.sky = hidden
check(len(r.tick().rows) == 1 and r.asked == [], "with the look off there is no wait")
r = Rig([flight(cs="ABC9", **heard(100))], net=True)
check(len(r.tick().rows) == 1, "nor for one the network is never asked about")
r = Rig([flight(1, **heard(100)), flight(2, "XXX9", **heard(900, hex="a00002"))], net=True)
r.tick()
r.start()
r.now += 400                            # a new count has a question to ask again
r.s.give(r.held)
r.s.around = lambda lat, lon: seen.append(r.doc) or (429, {})
r.air, seen = [rec(90)], []
r.tick()
check(seen[0] is None and [f["hex"] for f in r.rows] == ["a00001"], "what the antenna hears waits for nobody, but a start's first answer is not half a list")

# ---- several phones, one flight ----------------------------------------------------------------
r = Rig([flight(1, **heard(100))], [flight(2, **heard(90, at=T0 + 1))], [flight(3, show=False, **heard(100, hex="a00003"))])
r.tick()
check(len(r.rows) == 1 and r.rows[0]["at"] == T0 + 1, "two phones, one flight: once, by whoever heard it last")
r.lists([flight(1, **heard(100))])
r.tick()
check(len(r.rows) == 1 and r.rows[0]["at"] == T0 + 1 and len(r.s.flights) == 1, "one phone stops: it stays, and nothing known of it is lost")
r.lists([])
check(r.rows == [], "the last one stops: it goes at once")
r.tick()
check(not r.s.flights and not r.s.learned, "and is forgotten")
r = Rig([flight(1, **heard(100))], [flight(2, day="2026-01-09")])
r.air = [rec(90)]
r.tick(n=2)
check(len(r.rows) == 1, "one phone knows its aircraft and the other does not: once, as soon as they meet")
r = Rig([flight(1, **heard(2000))], [flight(2)], net=True)
r.tick(60, n=60)
check(len(r.rows) == 1 and not r.s.waiting and {k for k in r.s.budget.asked} == {"a00001|XXX123"},
      "and what one phone knows of it is not asked about again for the other")
r = Rig([flight(1, **heard(2000))], [flight(2, rejected=["a00001"])]).tick()
check(len(r.rows) == 1 and len(r.s.waiting) == 1, "unless the other turned that aircraft down")
r = Rig([flight(1)], [flight(2, **heard(700))], net=True)
r.sky = [rec(690, source="network")]
r.tick(200, n=3)
check(len(r.rows) == 1 and len(r.s.flights) == 1, "the same when only the network says so")
r = Rig([flight(1, **heard(100))])
r.air = [rec(90)]
r.tick(20, n=10)
back = heard(20, at=int(r.now), airborneAt=int(r.now) - 60)
back["last"]["callsign"] = back["callsign"] = "XXX456"
r.air = []
r.lists([flight(2, "XXX456", **back)]).tick()
check(len(r.rows) == 1 and r.rows[0]["callsign"] == "XXX456" and len(r.rows[0]["trail"]) == 1, "an aircraft's next flight does not get the trail of the one before it")
r = Rig([flight(1, **heard(100))])
r.air = [rec(90)]
r.tick(50, n=3)
r.lists([flight(2, "XXX9", **heard(100))]).tick()
check(len(r.rows) == 1 and len(r.rows[0]["trail"]) > 2, "one written down under another number keeps its own")
# One number, one aircraft, two days running: yesterday's is still in the list.
for name, phones in {"found here": lambda: [flight(2, day="2026-01-11")], "found by the phone": lambda: [flight(2, day="2026-01-11", **heard(2100, at=T0 + 20 * 3600 + 60, airborneAt=T0 + 17 * 3600))]}.items():
    r = Rig([flight(1, **heard(100)), flight(2, day="2026-01-11")])
    r.trails = {"now": T0, "trails": {}}
    for nm in range(90, 0, -10):
        r.air = [rec(nm)]
        r.tick(60)
    r.air = [rec(0, alt="ground", gs=20)]
    r.tick(60, n=2)
    check(r.rows == [], "(landed)")
    r.now = T0 + 20 * 3600 + 60
    r.lists([flight(1, **heard(100)), *phones()])
    r.air = [rec(2090)]
    r.tick(5, n=3)
    f = r.rows[0] if r.rows else {"state": None, "trail": []}
    check(len(r.rows) == 1 and f["state"] == "airborne" and all(p[3] > T0 + 20 * 3600 for p in f["trail"]) and [w["target"]["date"] for w in [r.s.flights[("a00001", "XXX123")]["watch"]]] == ["2026-01-11"],
          "the next day's flight by the same aircraft is shown, with a trail of its own: " + name)
    r.lists(phones()).tick()
    check(len(r.rows) == 1 and not r.s.flown, "and stays when the list lets go of the first")
r = Rig([flight(1, **heard(100))], [flight(2, day="2026-01-09")])
r.air = [rec(0, alt="ground", gs=20)]
r.tick(60, n=5)
check(r.rows == [] and not r.s.flown, "another phone's word for the one that landed does not bring it back")

r = Rig([flight(1, rejected=["a00001"])])
r.air = [rec(690)]
r.tick(n=3)
check(r.rows == [], "an aircraft the person turned down is not the flight")
r = Rig([flight(1, **heard(100))]).tick()
out = r.s.out
r.s.give({})
r.s.publish(r.s.turn - 1, *out[1:])
check(r.rows == [], "a look begun before a phone was unpaired puts nothing back")

# ---- the network -----------------------------------------------------------------------------------
r = Rig([flight(**heard(2000))])
r.tick(60, n=100)
check(r.asked == [], "with health reports off nothing is asked")
r = Rig([flight(cs="ABC9", **heard(2000))], net=True)
r.tick(60, n=30)
check(r.asked == [], "nor about what is no scheduled airline's flight")


def cross(r, hours, start, step=5):
    """A flight that goes on to RDU at 450 kt, and is where the network looks."""
    end = r.now + hours * 3600
    while r.now < end:
        nm = max(0, start - (r.now + step - T0) / 3600 * 450)
        r.sky = [rec(nm, source="network", seen=3)] if nm > 4 else [rec(0, source="network", alt="ground", gs=20)]
        r.tick(step)
        yield nm


r = Rig([flight(**heard(3000))], net=True)
r.trails = {"now": T0, "trails": {}}
off, states = 0, set()
for nm in cross(r, 6.2, 3000):
    f = r.rows[0]
    off = max(off, rules.distance_nm([f["lat"], f["lon"]], rules.toward(RDU, FAR, nm)))
    states.add((f["state"], f["how"]))
check(states == {("airborne", "network")} and off < 12, "over an ocean it is followed as it flies, never lost: at most %.1f nm out" % off)
check(all(abs(b[0] - a[0]) >= 180 for a, b in zip(r.asked, r.asked[1:])), "never two questions within three minutes")
mid = [b[0] - a[0] for a, b in zip(r.asked, r.asked[1:]) if T0 + 1000 < a[0] < T0 + 5 * 3600]
check(min(mid) >= 600 and max(mid) < 700, "every ten minutes far from both ends")
end = [b[0] - a[0] for a, b in zip(r.asked, r.asked[1:]) if a[0] > T0 + 5.8 * 3600]
check(end and max(end) <= 200, "and every three near its end")
check(r.doc["credit"] == "Flight data: a network" and len(r.rows[0]["trail"]) > 30, "with a trail, and the source of it named")
for nm in cross(r, 1, 3000):
    pass
check(r.rows == [] and len(r.asked) < 60, "landed, it leaves the screen (%d questions in all)" % len(r.asked))
n = len(r.asked)
r.tick(60, n=30)
check(len(r.asked) == n, "and is not asked about again")

# The area asked about is where it was last heard: ten minutes on, with a jet
# stream behind it, it must still be in the answer.
nc = load("network-compare")
r = Rig([flight(**heard(3000, gs=580))], net=True)
r.trails, missed, states = {"now": T0, "trails": {}}, [], set()


def there(lat, lon):
    circles, reach = nc.view_circles(lat, lon, ev.SHOWN_HALF_NM)
    a = rec(3000 - (r.now - T0) / 3600 * 580, source="network", seen=3, gs=580)
    at = [a["lat"], a["lon"]]
    got = rules.distance_nm([lat, lon], at) <= reach and any(rules.distance_nm(c[:2], at) <= c[2] for c in circles)
    missed.append(not got)
    return 200, {"ac": [a] if got else [], "pending": 0, "partial": False}


r.s.around = there
while r.now < T0 + 4.8 * 3600:
    states |= {f["state"] for f in r.tick().rows}
check(len(missed) > 25 and not any(missed) and states == {"airborne"}, "a fast one is in every area asked about (%d of %d missed)" % (sum(missed), len(missed)))

r = Rig([flight(i, "XXX%d" % i, **heard(2500 - i, hex="a0000%d" % i)) for i in range(1, 6)], net=True)
n = 0
while r.now < T0 + 5 * 3600:
    nm = 2500 - (r.now + 5 - T0) / 3600 * 450
    r.sky = [rec(nm - i, hex="a0000%d" % i, flight="XXX%d" % i, source="network") for i in range(1, 6)]
    r.tick()
check(len(r.rows) == 5 and len(r.asked) < 45, "one answer serves every flight in it: five for %d questions" % len(r.asked))
r = Rig(*[[flight(i, "XXX%d" % i, **heard(2500 - 300 * i, hex="a0000%d" % i)) for i in range(1, 7)]], net=True)
r.tick(5, n=17280 // 2)
days = [sum(1 for a in r.asked if a[0] // 86400 == d) for d in (T0 // 86400, T0 // 86400 + 1)]
check(sum(days) == len(r.asked) and max(days) == 120 and r.rows, "a UTC day's questions stop at 120 (%s), and the estimates go on" % days)
used = r.s.budget.used
r.start()
r.tick()
check(r.s.count(rules, int(r.now)).used >= used and json.loads(pathlib.Path(ev.SHOWN_BOOK).read_text()).keys() == {"day", "used", "last"},
      "the service started again goes on with the same count, kept as bare numbers")
r = Rig([flight(**heard(100))], net=True)
r.air = [rec(90)]
r.tick(5, n=200)
check(r.asked == [], "what the antenna hears is not asked about")
r.air = []
r.tick(5, n=60)
check(len(r.asked) >= 1, "until it no longer does")
# ... nor does an answer about its neighbor take the antenna's place
r = Rig([flight(1, **heard(300, antenna=True)), flight(2, "XXX9", **heard(330, hex="a00002"))], net=True)
hows = set()
for i in range(60):
    nm = 300 - i * 5 * 450 / 3600
    r.air, r.sky = [rec(nm, seen=4)], [rec(nm, source="network"), rec(nm + 30, hex="a00002", flight="XXX9", source="network")]
    hows |= {f["how"] for f in r.tick().rows if f["hex"] == "a00001"}
check(r.asked and hows == {"antenna"}, "a flight the antenna hears stays the antenna's when the network has it too")
r.sky = [rec(200, source="network", dbFlags=8), rec(230, hex="a00002", flight="XXX9", source="network")]
r.tick(5, n=60)
check([f["hex"] for f in r.rows] == ["a00002"], "but it goes when the network says it is hidden")

# a connection not found yet, beside a long flight
r = Rig([flight(1, **heard(6000)), flight(2, "YYY5", originPos=RDU, destinationPos=[33.9, -118.4], origin="RDU", destination="QQB")], net=True)
r.now = start = (T0 // 86400 + 1) * 86400.0
m = r.held["phone0"]["watches"][0]["matched"]
m.update(lastSeenAt=int(start) - 60, airborneAt=int(start) - 7200, fired=[{"moment": "took_off", "at": int(start) - 7200}])
m["last"]["at"] = int(start) - 60
states = set()
while r.now < start + 13 * 3600:
    r.sky = [rec(6000 - (r.now + 5 - start) / 3600 * 450, source="network")]
    states |= {f["state"] for f in r.tick().rows}
check(states == {"airborne"} and 60 < r.s.budget.used < 120 and len(r.asked) > 100, "one still to be found does not use up the questions of one in the air")

r = Rig([flight(cs=None, **heard(2000))], net=True)
for k in ("originPos", "destinationPos", "origin", "destination"):
    r.held["phone0"]["watches"][0]["matched"].pop(k)
r.tick(100)
check(len(r.asked) == 1, "a flight with no route is looked for too, straight on from where it was")

# busy, refused, pending
r = Rig([flight(**heard(2000))], net=True)
r.answer = (429, {"error": "asked too often"})
r.tick(100)
r.tick(n=10)
check(len(r.asked) == 11 and r.s.budget.used == 0 and r.s.budget.tokens == 3 and not r.s.budget.asked and not os.path.exists(ev.SHOWN_BOOK),
      "busy with the screen's own view: not asked, nothing spent, and tried at the next look")
r.answer = None
r.sky = [rec(1980, source="network")]
r.tick()
check(r.s.budget.used == 1 and r.rows[0]["at"] == int(r.now), "then it is")
r = Rig([flight(**heard(2000))], net=True)
r.answer = [(200, {"ac": [], "pending": 1, "partial": True}), (200, {"ac": [], "pending": 1, "partial": True}), (200, {"ac": [rec(1980, source="network")], "pending": 0})]
r.tick(100, n=1).tick(n=2)
check(len(r.asked) == 3 and r.s.budget.used == 1 and r.rows[0]["how"] == "network" and r.s.question is None, "an answer still coming is waited for, and is one question")
for answer, wait in (((503, {"reason": "quota"}), 3600), ((503, {"reason": "busy"}), 300), ((200, {"ac": [], "reason": "busy"}), 300)):
    r = Rig([flight(**heard(2000))], net=True)
    r.answer = answer
    r.tick(100)
    n = len(r.asked)
    r.tick(5, n=wait // 5 - 2)
    check(n == 1 and len(r.asked) == 1 and len(r.rows) == 1, "%s: nothing for %d s, and the flight stays" % (answer[1]["reason"], wait))
r = Rig([flight(**heard(2000))], net=True)
r.answer = (None, None)
r.tick(100, n=10)
check(len(r.asked) <= 5 and r.rows[0]["state"] in ("airborne", "estimated"), "a service that does not answer is not hammered")
r = Rig([flight(**heard(2000))], net=True)
r.answer = (200, {"ac": [7, {"hex": "zz"}, rec(1990, source="network", seen=None), rec(1990, source="network", seen=float("nan"))]})
r.tick(100)
check(r.rows[0]["at"] == int(r.now) and r.s.flights[("a00001", "XXX123")]["m"]["last"]["at"] == T0, "nonsense in an answer is passed over")

# ---- the trail ----------------------------------------------------------------------------------------
points = [[600 - 45 * i, *rules.toward(RDU, FAR, 200 - 5 * i), 30000] for i in range(12)]
r = Rig([flight(**heard(140))])
r.trails = {"now": T0 + 5, "trails": {"a00001": [{"flight": "XXX999", "points": [[9000, 1, 1, 900]]}, {"flight": "XXX123", "points": points}]}}
r.air = [rec(139)]
r.tick()
t = r.rows[0]["trail"]
check(len(t) >= 12 and t == sorted(t, key=lambda p: p[3]) and t[0][:2] == [round(x, 4) for x in points[0][1:3]] and 1 not in [p[0] for p in t],
      "it begins with what the antenna heard before, of this flight alone")
old = [[t + 9000, *p] for t, *p in points]
r = Rig([flight(**heard(140, state="airborne"))])
r.trails = {"now": T0, "trails": {"a00001": [{"flight": "XXX123", "points": old}]}}
check(len(r.tick().rows[0]["trail"]) == 1, "not with a flight before it under the same number")
r.trails = {"now": T0, "trails": {"a00001": [{"flight": "XXX123", "points": points + [[20, *RDU, 0]]}]}}
r.start()
r.lists([flight(**heard(140))])
check(len(r.tick().rows[0]["trail"]) == 1, "nor one that had already landed")
long = [[35 + i / 1000, -78, 9000, T0 + 45 * i] for i in range(390)]
t = ev.thinned(long)
check(len(t) == 200 and t[0] == long[0] and t[-1] == long[-1] and max(b[3] - a[3] for a, b in zip(t, t[1:])) <= 90, "at most 200 points, with no gap made that would be drawn as one")

# ---- the whole list, and what is taken off it at the screen ------------------------------------------------
LISTED = {"addedAt", "news", "here", "shared", "id", "hex", "name", "state", "date", "landedAt", "from", "to"}


def states(r):
    return {x["name"]: x["state"] for x in r.doc["list"]}


def row(r, name):
    return next(x for x in r.doc["list"] if x["name"] == name)


four = [flight(1, **heard(100)), flight(2, "XXX200", day="2026-01-12"),
        flight(3, "XXX300", **dict(heard(5, hex="a00003", state="landed"), landedAt=T0 - 60, fired=[{"moment": "landed", "at": T0 - 60}])),
        flight(4, "XXX400", **dict(heard(5, hex="a00004", state="waiting"), last=dict(heard(5)["last"], ground=True, callsign="XXX400")))]
r = Rig(four).tick()
check(states(r) == {"XXX 123": "airborne", "XXX 200": "waiting", "XXX 300": "landed", "XXX 400": "ground"}, "every flight is on the list, and how it stands: %s" % states(r))
check(all(set(x) == LISTED for x in r.doc["list"]), "with these fields and no others")
check([x["hex"] for x in r.doc["list"] if x["hex"]] == ["a00001"] == [f["hex"] for f in r.rows], "an address only for one that is in the air")
check(row(r, "XXX 300")["landedAt"] == T0 - 60 and row(r, "XXX 200")["date"] == "2026-01-12" and (row(r, "XXX 200")["from"], row(r, "XXX 200")["to"]) == ("QQA", "RDU"), "when it landed; the day, and where it goes")
text = json.dumps(r.doc)
check(not [x for x in (SECRETS[1], "phone0", "0000-4000", "moments", "secret", "fired", "sched") if x in text], "nothing of a phone, a watch's own id or an alert")
r = Rig([flight(3, "XXX300", **dict(heard(5, state="landed"), landedAt=T0, fired=[{"moment": "landed", "at": T0, "timeEstimated": True}]))]).tick()
check(row(r, "XXX 300")["landedAt"] is None, "a landing whose time was only due has no time")
r = Rig([flight(2, "XXX200", schedule={"from": {"sched": T0 + 777}, "to": {"sched": T0 + 7777}, "until": T0 + 99999})]).tick()
check(states(r) == {"XXX 200": "waiting"} and "777" not in json.dumps(r.doc["list"]), "the airline's times are not in it")
# ---- what the screen is told when it happens (#168) ----
def news(r):
    return {x["name"]: x["news"] for x in r.doc["list"] if x["news"]}


r = Rig([flight()])
r.air = [rec(1500, alt="ground", gs=0)]
check(news(r.tick(n=3)) == {}, "nothing told while it waits")
gate = rules.toward(FAR, RDU, 6)
r.air = [rec(0, lat=gate[0], lon=gate[1], alt=3000, vrate=2000)]
r.tick()
check(news(r) == {"XXX 123": [["took_off", False], ["heard", False]]}, "it took off, and this antenna hears it: %s" % news(r))
check(news(r.tick(5, n=30)) != {} and news(r.tick(5, n=10)) == {}, "told for three minutes")
r.air = [rec(20, alt=6000, vrate=-1200)]
check(news(r.tick()) == {"XXX 123": [["approach", False]]}, "then on approach: %s" % news(r))
r.tick(5, n=60)
r.air = [rec(2, alt=1000, vrate=-700)]
r.tick(5)
r.air = [rec(0, alt="ground", gs=30)]
check(news(r.tick()) == {"XXX 123": [["landed", False]]} and row(r, "XXX 123")["state"] == "landed", "then landed: %s" % news(r))
check(news(r.tick(5, n=60)) == {}, "once each")
check(news(Rig([flight(**heard(100))]).tick()) == {}, "what had happened before this was asked to show it is no news")
r = Rig([flight(3, "XXX300", **dict(heard(5, state="landed"), landedAt=T0, fired=[{"moment": "landed", "at": T0, "timeEstimated": True, "certain": False}]))]).tick()
check(news(r) == {}, "nor a landing nobody saw, worked out from its aircraft's next flight")
r = Rig([flight()]).tick(n=3)
off = int(r.now) - 600
r.lists([flight(**dict(heard(900, at=int(r.now)), airborneAt=off, firstMatchedAt=off, fired=[{"moment": "took_off", "at": off}]))])
check(news(r.tick()) == {"XXX 123": [["took_off", False]]}, "a takeoff a phone was first to find is told, ten minutes on: %s" % news(r))
r = Rig([flight(3, "XXX300", **dict(heard(5, state="landed"), landedAt=T0, fired=[{"moment": "landed", "at": T0, "timeEstimated": True, "certain": True}]))]).tick()
check(news(r) == {"XXX 300": [["landed", False]]}, "a landing that is sure, though not when, is no guess")
r = Rig([flight()])
r.air = [rec(20, alt=6000, vrate=-1200, dbFlags=8)]
check(r.tick(n=3).doc["list"] == [], "and nothing of a hidden aircraft")
r = Rig([flight(**heard(100))])
r.air = [rec(90, dbFlags=8)]
check(r.tick().doc["list"] == [], "a hidden aircraft's flight is not on the list either")
r = Rig([flight()])
r.air = [rec(90, dbFlags=8)]
check(r.tick(n=3).doc["list"] == [], "nor when this radar is the one that finds the aircraft: it isn't called 'not found'")
r = Rig([flight()])
r.air = [rec(90)]
check(states(r.tick(n=2)) == {"XXX 123": "airborne"}, "(found)")
r.air = [rec(90, dbFlags=8)]
r.tick()
r.air = []
check(r.tick(n=3).doc["list"] == [], "nor when it is found to be hidden later")
r = Rig([flight(**dict(heard(5), state="waiting", last=dict(heard(5)["last"], ground=True)))], net=True)
r.sky = [rec(300, flight="XXX999", source="network")]
seen = [states(r.tick(2)) for _ in range(200)]
check(all(list(s) == ["XXX 123"] for s in seen) and r.asked, "one whose aircraft flies something else first stays on the list at every look")
r = Rig([flight(**heard(100))])
r.flags = "none"
check(r.tick().doc["list"] == [], "nor is anything while it can't be told who is hidden")
r = Rig([flight(**heard(2000))], net=True)
r.answer = (200, {"ac": [], "pending": 1})
r.tick()
check(r.rows == [] and [(x["state"], x["hex"]) for x in r.doc["list"]] == [("waiting", None)], "one that waits for the network's word is listed without its aircraft")

watches = [flight(1, **heard(100)), flight(2, "XXX200", **dict(heard(200, hex="a00002")))]
r = Rig(watches, [flight(5, **heard(100))]).tick()
r.air = [rec(95)]
gone = row(r, "XXX 123")["id"]
check(r.s.remove(gone) and [f["hex"] for f in r.rows] == ["a00002"] and list(states(r)) == ["XXX 200"] and r.doc["removed"] == 1, "removed: off the map and the list at once, whichever phones show it")
check(json.loads(pathlib.Path(ev.SHOWN_AWAY).read_text()).keys() == {watches[0]["id"], "00000000-0000-4000-8000-000000000005"} and os.stat(ev.SHOWN_AWAY).st_mode & 0o777 == 0o600,
      "kept on storage: the watches' ids and nothing else")
check(not r.s.remove(gone) and not r.s.remove("x") and r.doc["removed"] == 1, "once; and what is no row removes nothing")
r.tick(n=5)
check(list(states(r)) == ["XXX 200"] and len(r.held["phone0"]["watches"]) == 2, "it stays off, though the antenna hears it, and the phones' lists are whole")
r.start()
check(r.lists_again().tick() and list(states(r)) == ["XXX 200"] and r.doc["removed"] == 1, "after a restart too")
r.s.give({})
check(len(r.s.away) == 2, "with no list held, nothing is known, so nothing is forgotten")
r.lists_again().tick()
r.lists(watches, [flight(5, **heard(100)), flight(6, **heard(100))]).tick()
check("XXX 123" in states(r), "a phone that adds it later shows it")
r = Rig(watches).tick()
r.s.remove(row(r, "XXX 123")["id"])
r.lists([dict(watches[0], show=False), watches[1]]).tick()
check(not os.path.exists(ev.SHOWN_AWAY) and r.doc["removed"] == 0 and "XXX 123" not in states(r), "the phone stops showing it: nothing left to keep")
check("XXX 123" in states(r.lists(watches).tick()), "and shows it again: it is back")
for name in list(states(r)):
    r.s.remove(row(r, name)["id"])
check((r.doc["list"], r.rows, r.doc["removed"]) == ([], [], 2) and r.doc["credit"] is None, "all of them removed: an empty list that says how many")
r.tick()
check(r.doc["removed"] == 2 and not r.s.flights, "and nothing is worked out or asked for them")
r.s.put_back()
r.tick()
check(set(states(r)) == {"XXX 123", "XXX 200"} and r.doc["removed"] == 0 and not os.path.exists(ev.SHOWN_AWAY), "put back: all of them")
r = Rig(watches).tick()
turn, stale = r.s.turn, r.s.drawn(rules, int(r.now))
r.s.remove(row(r, "XXX 123")["id"])
r.s.publish(turn, *stale)
check("XXX 123" not in states(r), "a look that was under way does not bring it back")
r = Rig([flight(2, "XXX200")]).tick()
name = row(r, "XXX 200")["id"]
r.air = [rec(90, flight="XXX200")]
r.tick()
check(states(r) == {"XXX 200": "airborne"} and row(r, "XXX 200")["id"] != name and r.s.remove(name) and r.doc["list"] == [] or r.doc["removed"] == 1, "a row the screen had a moment ago still removes its flight")
r = Rig(watches).tick()
r.s.remove(row(r, "XXX 123")["id"])
wrote = os.stat(ev.SHOWN_AWAY).st_mtime_ns
r.tick(n=30)
check(os.stat(ev.SHOWN_AWAY).st_mtime_ns == wrote, "it is not written again at every look")
for w in [x for p in r.held.values() for x in p["watches"]]:
    w["expires"] += 3 * 86400
for p in r.held.values():
    p["until"] += 3 * 86400
r.tick()
check(json.loads(pathlib.Path(ev.SHOWN_AWAY).read_text())[watches[0]["id"]] == T0 + 400000 + 3 * 86400, "but it is when the list was made to last longer")
r.s.give({})
r.now += 20 * 86400
r.s.give({})
check(not os.path.exists(ev.SHOWN_AWAY) and not r.s.away, "with no list held it goes once its own time has passed")
r = Rig(watches).tick()
r.s.remove(row(r, "XXX 123")["id"])
r.now += 20 * 86400
r.start()
r.s.give({})
check(not os.path.exists(ev.SHOWN_AWAY), "after a restart too")
for bad in ("[]", "{", '{"x": 1}', '{"00000000-0000-4000-8000-000000000001": "a"}', '{"00000000-0000-4000-8000-000000000001": 5}'):
    pathlib.Path(ev.SHOWN_AWAY).write_text(bad)
    check(ev.ShownFlights.read_away(T0) == {}, "a file that makes no sense removes nothing: " + bad)
os.unlink(ev.SHOWN_AWAY)

# ---- who may read it --------------------------------------------------------------------------------------
KEY = Ed25519PrivateKey.generate()
r = Rig([flight(**heard(100))]).tick()
r.s.unit_key, r.s.clock = lambda: KEY, lambda: r.now
srv = ev.ShownServer(("127.0.0.1", 0), r.s)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = "http://127.0.0.1:%d" % srv.server_address[1]


def get(url, headers=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers or {}), timeout=5) as a:
            return a.status, json.load(a)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


sign = lambda key=KEY, path=ev.SHOWN_PATH, **kw: ev.hb.sign_headers(key, "GET", path, b"", **kw)
with contextlib.redirect_stdout(LOG), contextlib.redirect_stderr(LOG):
    check(get(base + ev.SHOWN_PATH, sign())[1] == r.doc, "the core feed, which has the radar's key, gets them")
    for name, h in {"no signature": {}, "another key's": sign(Ed25519PrivateKey.generate()), "an old one": sign(ts=time.time() - 90),
                    "one for another path": sign(path="/v1/unit/watches")}.items():
        check(get(base + ev.SHOWN_PATH, h)[0] == 404, "another program on the radar does not: " + name)
    check(get(base + "/", sign())[0] == 404, "and there is nothing else there")

    # the core feed's side
    cf.SHOWN_URL, cf.heartbeat = base + ev.SHOWN_PATH, ev.hb
    ev.hb.load_key, uid = lambda create=True: KEY, [33]
    cf.proxy_uid, cf.peer_uid = lambda: 33, lambda peer, local: uid[0]
    front = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cf.Handler)
    threading.Thread(target=front.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d/api/watch-positions" % front.server_address[1]
    for ip in ("127.0.0.1", "::1", "::ffff:127.0.0.1", "192.168.1.23, 127.0.0.1"):
        check(get(url, {"X-Forwarded-For": ip}) == (200, r.doc), "the radar's own screen is answered: " + ip)
    for ip in ("192.168.1.23", "127.0.0.1, 192.168.1.23", "", "localhost", "127.0.0.1,"):
        check(get(url, {"X-Forwarded-For": ip})[0] == 404, "a device at home is not, whatever it claims: %r" % ip)
    check(get(url, {"X-Forwarded-For": "127.0.0.1", cf.PUBLIC_MARKER: "1"})[0] == 404, "nor the public address")
    check(get(url)[0] == 404, "nor a question that did not come by way of lighttpd")
    for other in (1000, None):
        uid[0] = other
        check(get(url, {"X-Forwarded-For": "127.0.0.1"})[0] == 404, "nor one from another user that says it did (%s)" % other)
    uid[0] = 33
    srv.shutdown()
    srv.server_close()
    check(get(url, {"X-Forwarded-For": "127.0.0.1"})[0] == 503, "the events service just gone: no answer, so the screen keeps what it has for a minute")
    cf.SHOWN.last = None
    check(get(url, {"X-Forwarded-For": "127.0.0.1"})[1]["flights"] == [], "nothing there at all: nothing is watched")
    there, stub = r.s.answer(), get(url, {"X-Forwarded-For": "127.0.0.1"})[1]
    check({"list", "aircraft"} <= set(there) and not {"list", "aircraft"} & set(stub), "and the screen can tell that from a service with an empty list")
    front.shutdown()

    # taking one off: from the same screen alone
    r = Rig(watches).tick()
    r.s.unit_key = lambda: KEY
    srv = ev.ShownServer(("127.0.0.1", 0), r.s)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % srv.server_address[1]
    cf.SHOWN_URL = base + ev.SHOWN_PATH
    front = http.server.ThreadingHTTPServer(("127.0.0.1", 0), cf.Handler)
    threading.Thread(target=front.serve_forever, daemon=True).start()
    door = "http://127.0.0.1:%d" % front.server_address[1]

    def post(url, body, **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method="POST"), timeout=5) as a:
                return a.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    take, js = {"id": row(r, "XXX 123")["id"]}, {"Content-Type": "application/json"}
    signed = lambda body, path=ev.SHOWN_REMOVE_PATH, key=KEY, method="POST": ev.hb.sign_headers(key, method, path, json.dumps(body).encode())
    for name, h in {"no signature": {}, "another key's": signed(take, key=Ed25519PrivateKey.generate()), "one for another body": signed({"id": "x"}),
                    "one for reading": signed(take, path=ev.SHOWN_PATH, method="GET")}.items():
        check(post(base + ev.SHOWN_REMOVE_PATH, take, **h) == 404, "another program on the radar removes nothing: " + name)
    own = {"X-Forwarded-For": "127.0.0.1", **js}
    for name, h in {"a device at home": {**own, "X-Forwarded-For": "127.0.0.1, 192.168.1.23"}, "the public address": {**own, cf.PUBLIC_MARKER: "1"}, "not by way of lighttpd": js}.items():
        check(post(door + cf.REMOVE_PATH, take, **h) == 404, "nor does " + name)
    uid[0] = 1000
    check(post(door + cf.REMOVE_PATH, take, **own) == 404, "nor another user")
    uid[0] = 33
    check(post(door + cf.REMOVE_PATH, take, **{**own, "Content-Type": "text/plain"}) == 400, "nor a page from elsewhere, which can't send JSON unasked")
    check(post(door + cf.REMOVE_PATH, b"x" * 600, **own) == 400 and post(door + cf.REMOVE_PATH, b"{", **own) == 400 and post(door + cf.REMOVE_PATH, {"id": 5}, **own) == 400
          and post(door + cf.REMOVE_PATH, {**take, "putBack": True}, **own) == 400, "nor what makes no sense")
    check(post(door + "/api/aircraft", take, **own) == 405 and post(door + cf.SHOWN_PATH, take, **own) == 405, "and nothing else there can be written to")
    check(r.doc["removed"] == 0, "(nothing was removed by any of these)")
    ask = {"number": "XXX 7"}
    check(post(base + ev.SHOWN_ADD_PATH, ask, **signed(ask)) == 404 and post(base + ev.SHOWN_ADD_PATH, ask) == 404 and post(door + cf.ADD_PATH, ask, **{**own, "X-Forwarded-For": "127.0.0.1, 192.168.1.23"}) == 404
          and post(door + cf.ADD_PATH, ask, **{**own, cf.PUBLIC_MARKER: "1"}) == 404 and post(door + cf.ADD_PATH, {"what": 1}, **own) == 400, "nobody else adds one either, nor with another request's signature")
    with urllib.request.urlopen(urllib.request.Request(door + cf.ADD_PATH, data=json.dumps(ask).encode(), headers=own, method="POST"), timeout=5) as a:
        check(json.load(a) == {"choices": [{"callsign": "XXX7", "airline": None}]}, "the radar's own screen gets its answer")
    check(post(door + cf.REMOVE_PATH, take, **own) == 200 and r.doc["removed"] == 1 and list(states(r)) == ["XXX 200"], "the radar's own screen does")
    check(post(door + cf.REMOVE_PATH, take, **own) == 404 and post(door + cf.REMOVE_PATH, {"putBack": True}, **own) == 200 and r.doc["removed"] == 0, "and puts it back")
    srv.shutdown()
    srv.server_close()
    check(post(door + cf.REMOVE_PATH, take, **own) == 503, "with the events service gone it says so")
    front.shutdown()

table = os.path.join(tmp, "tcp")
real = importlib.util.module_from_spec(importlib.util.spec_from_file_location("core2", D / "core-feed.py"))
real.__spec__.loader.exec_module(real)
tcp = "   0: %s %s 01 00000000:00000000 00:00000000 00000000    33        0 1 1 0\n"
for a, b in ((("127.0.0.1", 5000), ("127.0.0.1", 8088)), (("::ffff:127.0.0.1", 5000), ("::ffff:127.0.0.1", 8088))):
    pathlib.Path(table).write_text("header\n" + tcp % (real._proc_addr(*b), real._proc_addr(*a)) + tcp % (real._proc_addr(*a), real._proc_addr(*b)))
    check(real.peer_uid(("127.0.0.1", 5000), ("127.0.0.1", 8088), [table]) == 33, "the kernel's list says whose the far end is")
check(real.peer_uid(("127.0.0.1", 5001), ("127.0.0.1", 8088), [table]) is None and real.peer_uid(("127.0.0.1", 5000), ("127.0.0.1", 8088), [none]) is None,
      "and when it does not, nobody is guessed")

# ---- Add a flight -------------------------------------------------------------------------------------------------
ev.AIRLINES = {"XXX": {"iata": "XX", "name": "Example Air"}, "YYY": {"iata": "YY", "name": "Other Air"}, "ZZZ": {"iata": "YY", "name": "Third Air"}, "FDX": {"iata": "FX", "name": "Cargo"}}
ev.hb.relay_on, relay_was = lambda: True, ev.hb.relay_on
def add(r, number="XX 123", callsign="XXX123", **kw):
    """As the form does: the route, then the flight."""
    r.s.add_flight({"route": callsign})
    return r.s.add_flight(new(number, callsign, **kw))


DAY = "2026-01-10"
new = lambda number="XX 123", callsign="XXX123", date=DAY, **kw: {"add": {"number": number, "callsign": callsign, "date": date, **kw}}
r = Rig()
say = lambda d: r.s.add_flight(d)
check(say({"number": "xx 123"}) == {"choices": [{"callsign": "XXX123", "airline": "Example Air"}]}, "a flight number, and whose it is")
check([c["callsign"] for c in say({"number": "YY0045"})["choices"]] == ["YYY45", "ZZZ45"], "two airlines with one code: the person says which")
check(say({"number": "QQQ12"})["choices"] == [{"callsign": "QQQ12", "airline": None}], "a callsign of an airline that isn't known is taken as it is")
check(say({"number": "QX12"}) == {"problem": "unknown_airline"} and say({"number": "hello"}) == {"problem": "invalid"}, "what can't be read says why")
check(say({"number": "FX12"}) == {"problem": "unknown_airline"}, "cargo airlines are left out, as in the app")
r.s.routes.look("XXX123")
for bad in (None, [], {}, {"number": 5}, {"number": "x" * 13}, {"route": "xxx123"}, {"route": 5}, {"number": "XX1", "route": "XXX1"}, {"add": None}, {"add": {}}, {"else": 1},
            new(callsign="YYY123"), new(callsign="XXX124"), new(callsign="QQQ123"), new(leg=-1), new(leg=1), new(leg=True), new(leg="0"), new(extra=1), new(number="hello"), new(number=5)):
    check(say(bad) is None, "refused: %r" % (bad,))
check(r.doc["list"] == [] and not os.path.exists(ev.SHOWN_OWN), "(and none of these added anything)")
r = Rig()
check(say(new()) == {"problem": "route"} and say(new()) == {"ok": True} and r.s.remove(r.doc["list"][0]["id"]), "not before its route is known")
check(say(new(date="2026-01-01")) == {"problem": "date"} == say(new(date="2026-02-01")) == say(new(date="2026-13-01")) == say(new(date="soon")), "a day too far off, or none at all")

r = Rig()
r.routes = {"XXX123": TWO}
check(say({"route": "XXX123"}) == {"route": "asking", "stops": [], "asked": True} and say({"route": "XXX123"}) == {"route": "known", "stops": [{"code": "QQA", "city": "Town"}, {"code": "RDU", "city": "Town"}], "asked": True},
      "the route is asked for, then known; the places stay here")
check(r.looked == ["XXX123"], "asked for once")
check(say(new()) == {"ok": True} and set(r.doc["list"][0]) == LISTED and r.doc["list"][0]["here"] is True and states(r) == {"XX 123": "waiting"},
      "added: on the list at once, with no phone paired: %s" % r.doc["list"])
name = next(iter(states(r)))
check((row(r, name)["from"], row(r, name)["to"]) == ("QQA", "RDU"), "with its route")
check(say(new()) == {"ok": True} and len(r.doc["list"]) == 1, "the same one twice is one flight")
r.tick()
check(len(r.doc["list"]) == 1 and row(r, name)["here"] is True, "and after a look")
r.air = [rec(90)]
r.tick(n=3)
check([f["hex"] for f in r.rows] == ["a00001"] and r.rows[0]["to"] == "RDU" and row(r, name)["here"] is True, "heard: on the map as any other")
kept = open(ev.SHOWN_OWN).read()
check("a00001" not in kept and '"last"' not in kept and "lat" not in kept and oct(os.stat(ev.SHOWN_OWN).st_mode & 0o777) == "0o600", "storage has the flight, not its aircraft or where it was: %s" % kept)
r.start()
r.lists_again().tick()
check(row(r, name)["here"] is True and [f["hex"] for f in r.rows] == ["a00001"], "there after a restart")

r.held = {}
r.lists([flight(7)]).tick()
check(len(r.doc["list"]) == 1 and r.doc["list"][0]["here"] is False and r.doc["list"][0]["shared"] is True, "a phone shows the same one: one row, the phone's")
r.lists().tick()
check(r.doc["list"][0]["here"] is True, "the phone lets it go: added here again")
check(r.s.remove(r.doc["list"][0]["id"]) and r.doc["list"] == [] and r.doc["removed"] == 0 and not os.path.exists(ev.SHOWN_OWN), "removed: gone for good, with nothing to put back")
r.tick()
check(r.doc["list"] == [] and r.rows == [], "and it stays gone")

r = Rig()
r.routes = {"XXX123": [stop("QQA", FAR), stop("QQB", [40.0, -40.0]), stop("RDU", RDU)]}
say({"route": "XXX123"})
check(len(say({"route": "XXX123"})["stops"]) == 3 and say(new(leg=2)) is None and say(new(leg=1)) == {"ok": True}, "a route of three stops: which part")
check((r.doc["list"][0]["from"], r.doc["list"][0]["to"]) == ("QQB", "RDU"), "and that part it is")
r = Rig()
r.routes = {"XXX123": [stop("QQA", FAR), stop("QQB", [40.0, -40.0]), stop("RDU", RDU)]}
say({"route": "XXX123"})
check(say(new()) is None and say(new(leg=0)) == {"ok": True} and say(new(leg=1)) == {"problem": "there"} and say(new(leg=0)) == {"ok": True} and len(r.doc["list"]) == 1, "unsaid, it is not guessed; another part of one that is there says so")

r = Rig()
r.routes = {}
for _ in range(200):
    r.now += 60
    got = add(r)
check(got == {"problem": "route"} and r.doc["list"] == [] and 90 < len(r.looked) <= 200, "no answer about its route: not added, and asked at most once a minute: %d in 200 minutes" % len(r.looked))
r = Rig()
r.routes = {"XXX123": []}
check(add(r) == {"problem": "route"} and say({"route": "XXX123"})["route"] == "none", "nor one with no route on record")
ev.hb.relay_on = lambda: False
r = Rig()
check(say({"route": "XXX123"})["route"] == "off" and say(new()) == {"problem": "route"} and r.looked == [], "health reports off: nothing is asked")
check(r.doc["routes"] == "off", "and the screen is told before anyone types")
relay_url, ev.hb.RELAY_URL = ev.hb.RELAY_URL, ""
check(r.doc["routes"] == "norelay" == say({"route": "XXX999"})["route"], "a radar with no relay says that instead")
ev.hb.RELAY_URL = relay_url
ev.hb.relay_on = lambda: True
r = Rig()
r.routes = {"XXX%d" % n: TWO for n in range(100)}
check(all(add(r, "XX %d" % n, "XXX%d" % n) == {"ok": True} for n in range(1, ev.SHOWN_OWN_MOST + 1)) and add(r, "XX 99", "XXX99") == {"problem": "full"}, "so many and no more")

# ---- one tapped on the map: looked for where it is, at once ----
SPOT = rules.toward(RDU, FAR, 1500)
tapped = lambda hex="a00001", pos=SPOT, **kw: {"add": {"number": "XXX123", "callsign": "XXX123", "seen": {"hex": hex, "lat": pos[0], "lon": pos[1]}, **kw}}
def waits(*before, body=None, sky=None):
    """Seconds from the tap until it is on the map, after other flights were added."""
    r = Rig(net=True)
    r.routes.update({"XXX%d" % n: TWO for n in range(500, 510)})
    for n in before:
        add(r, "XX %d" % n, "XXX%d" % n)
        r.tick(n=12)
    far = lambda lat, lon: rules.distance_nm([lat, lon], SPOT) < 80      # the network's answer is of the place asked about
    r.sky = sky or [rec(1500, source="network")]
    whole, r.s.around = r.around, lambda lat, lon: whole(lat, lon) if far(lat, lon) else (r.asked.append((r.now, lat, lon)), (200, {"ac": [], "pending": 0, "partial": False}))[1]
    r.s.add_flight({"route": "XXX123"})
    got, t0, asked = r.s.add_flight(body or tapped()), r.now, len(r.asked)
    while not r.rows and r.now - t0 < 3600:
        r.tick()
    return got, r.now - t0, len(r.asked) - asked, r
got, after, questions, r = waits()
check((got, after, questions) == ({"ok": True}, 5, 1) and r.rows[0]["hex"] == "a00001" and r.rows[0]["to"] == "RDU", "tapped on the map: there at the first look, with one question: %s" % ((got, after, questions),))
slow = waits(body=new("XXX123"))[1]
got, after, questions, r = waits(*range(500, 508))
slower = waits(*range(500, 508), body=new("XXX123"))[1]
check(after == 5 and questions == 1 and slow >= 60 and slower > slow, "also after eight others; by its number alone it takes %d s, and %d s after them" % (slow, slower))
check(r.s.budget.used == len(r.asked) and r.s.budget.tokens >= 0, "and it counts as a question of the day's")
r = waits(sky=[rec(1500, source="network", hex="a00009"), rec(1500, source="network", flight="YYY9")])[3]
check([f["hex"] for f in r.rows] == ["a00009"] and r.tick(n=40).s.tapped == {}, "only while it flies as that flight, and the place is forgotten after")
r = Rig(net=True)
r.answer = [(429, None), (200, {"ac": [rec(1500, source="network")], "pending": 0, "partial": False})]
r.s.add_flight({"route": "XXX123"})
r.s.add_flight(tapped())
r.tick(n=2)
check([f["hex"] for f in r.rows] == ["a00001"], "busy just then: it is asked again")
r = Rig(net=True)
r.listed["a00001"] = [sorted(ev.NOTABLE_GROUPS["private"])[0], "x"]
r.s.add_flight({"route": "XXX123"}), r.s.add_flight(tapped())
r.sky = [rec(1500, source="network")]
r.tick(n=40)
check(r.rows == [] and list(states(r).values()) == ["waiting"], "one that may not be shown stays as one never heard")
r = Rig()
r.s.add_flight({"route": "XXX123"}), r.s.add_flight(tapped())
r.air = [rec(90)]
r.tick()
check([f["hex"] for f in r.rows] == ["a00001"] and r.asked == [], "heard by the antenna: nothing is asked")
# late in its day's flight: it left the evening before, and that is its day
at = lambda nm, origin: rules.toward(origin, RDU, nm)
noon = 1_768_046_400            # 2026-01-10, 12:00 UTC
check([ev.ShownFlights.left_on(rules, [40.0, 0.0], at(nm, [40.0, 0.0]), noon + h * 3600) for nm, h in ((0, 0), (1800, -10), (0, 13))] == ["2026-01-10", "2026-01-09", "2026-01-11"], "its day is the one it left on, where it left")
for bad in (dict(hex="zz"), dict(pos=[95, 0]), dict(pos=["1", 2]), dict(pos=[None, 2]), dict(leg=5)):
    check(say(tapped(**bad)) is None, "refused: %r" % (bad,))
check(say({"add": {"number": "XXX123", "callsign": "XXX123"}}) is None, "no day, and no aircraft to tell it by")
check(say(tapped(date="2026-01-10")) is None, "nor a day beside the aircraft, which has its own")
r = Rig(net=True)
looked = []
was, r.s.routes.look = r.s.routes.look, lambda c: looked.append(c) or was(c)
check(r.s.add_flight({"add": {"number": "x", "callsign": "hello world " * 50, "seen": {"hex": "a00001", "lat": 40, "lon": -90}}}) is None and looked == [], "what is no flight is never looked up")
# its entry says it has landed, and here it is in the air
r = Rig(net=True)
r.s.add_flight({"route": "XXX123"}), r.s.add_flight(tapped())
r.sky = [rec(1500, source="network")]
r.tick(n=2)
first = list(r.s.own)[0]
r.s.own[first]["matched"].update(state="landed", landedAt=r.now, over=True)
check(r.s.add_flight(tapped()) == {"ok": True} and list(r.s.own) == [first], "tapped again when it was over, it starts afresh, under the id a phone's alerts go by")
r.sky = [rec(1500, source="network")]
r.tick(n=40)
check([f["hex"] for f in r.rows] == ["a00001"] and list(states(r).values()) == ["airborne"], "and is found: %s" % states(r))
# the same when a phone's list has it as over, alone or beside the one added here; or it stood elsewhere
for what, phone, own in (("a phone's", dict(state="landed", over=True), None), ("both", dict(state="landed", over=True), dict(state="landed", over=True)),
                         ("elsewhere", None, dict(state="airborne", elsewhere=True))):
    r = Rig([flight(hex="a00001", landedAt=T0, **phone)] if phone else [], net=True)
    r.s.add_flight({"route": "XXX123"})
    if own:
        r.s.add_flight(tapped())
        r.sky = [rec(1500, source="network")]
        r.tick(n=2)
        r.s.own[list(r.s.own)[0]]["matched"].update(hex="a00001", **own)
    check(r.s.add_flight(tapped()) == {"ok": True}, "(tapped)")
    r.sky = [rec(1500, source="network")]
    r.tick(n=40)
    check("airborne" in states(r).values() and [f["hex"] for f in r.rows] == ["a00001"] and r.s.tapped == {}, "over in %s list, and tapped in the air: found: %s" % (what, states(r)))
# still on the ground where it landed, it is over: nothing is begun again
r = Rig()
r.s.add_flight({"route": "XXX123"}), r.s.add_flight(tapped(pos=rules.toward(RDU, FAR, 5)))
r.air = [rec(5)]
r.tick(n=2)
mine = list(r.s.own)[0]
r.s.own[mine]["matched"].update(state="landed", landedAt=r.now, over=True)
r.air = [dict(rec(0), alt_baro="ground")]
r.s.frame = (r.now, {"aircraft": r.air})
check(r.s.add_flight(tapped(pos=RDU)) == {"ok": True} and r.s.own[mine]["matched"].get("state") == "landed", "just landed and tapped: its row stays as it is")
# late in the day's questions, with another in the air, the tapped one is still asked for
r = Rig(net=True)
r.routes["XXX777"] = TWO
add(r, "XX 777", "XXX777")
r.sky = [rec(1200, source="network", hex="a00007", flight="XXX777")]
r.s.add_flight({"route": "XXX123"})
for _ in range(400):
    if r.rows: break
    r.tick()
r.s.budget.used = ev.SHOWN_UNFOUND_MOST
r.sky = r.sky + [rec(1500, source="network")]
r.s.add_flight(tapped()); r.tick(n=3)
check(sorted(f["hex"] for f in r.rows) == ["a00001", "a00007"], "late in the day's questions, one tapped is still looked for: %s" % [f["hex"] for f in r.rows])
check("a00001" not in open(ev.SHOWN_OWN).read() and "seen" not in open(ev.SHOWN_OWN).read(), "nothing of the tap is stored")

# ---- added by a phone: the screen is told, for a while ----
r = Rig()
r.lists([dict(flight(7), created=T0 - 30)]).tick()
when = r.doc["list"][0]["addedAt"]
r.tick(60, 20)
check(when == T0 - 30 and r.doc["list"][0]["addedAt"] is None, "a phone's new flight says when it was added, for a quarter of an hour")
r = Rig()
add(r)
r.lists([dict(flight(7), created=T0)]).tick()
check(r.doc["list"][0]["addedAt"] is None and len(r.doc["list"]) == 1, "not one added here, which the phone shows too")

r = Rig()
add(r)
r.tick(3600, 24 * 4)
check(r.doc["list"] == [] and not r.s.own and not os.path.exists(ev.SHOWN_OWN), "never heard: gone some days after its day")
r = Rig()
add(r)
r.air = [rec(3, alt=900, vrate=-700)]
r.tick(n=2)
r.air = [rec(0.5, alt="ground", gs=20)]
r.tick(n=8)
landed = states(r)
r.air = []
r.tick(60, 5)
r.start()
r.lists_again().tick()
check(list(landed.values()) == ["landed"] and list(states(r).values()) == ["landed"], "landed, and still so after a restart: %s, %s" % (landed, states(r)))
r.tick(60, 62)
check(r.doc["list"] == [] and not os.path.exists(ev.SHOWN_OWN), "gone an hour after")

r = Rig()
add(r)
r.air = [rec(90)]
r.tick(n=2)
os.unlink(ev.SHOWN_OWN)
r.tick()
check(r.doc["list"] == [] and r.rows == [] and not r.s.own and not os.path.exists(ev.SHOWN_OWN), "erased while it runs: gone, and not written again")
add(r)
ev.forget_watches()
check(not os.path.exists(ev.SHOWN_OWN), "a factory reset takes the file")

# one added here whose aircraft may not be shown looks as one never heard: gone, it would tell that a hidden aircraft flies it
def story(net, before, *air, phone=False):
    """All that can be read of it, look by look, to its end."""
    r = Rig(*([[flight(7)]] if phone else []), net=net)
    r.air = before
    if phone:
        r.tick()
    r.s.add_flight({"route": "XXX123"})
    got = r.s.add_flight(new())
    assert got.get("ok") is True, got
    out, i, ids = [], next(iter(r.s.own)), {}
    def look():
        d = copy.deepcopy(r.s.answer())
        for x in d["list"]:
            x["id"] = ids.setdefault(x["id"], len(ids))
        kept = pathlib.Path(ev.SHOWN_OWN).read_text() if os.path.exists(ev.SHOWN_OWN) else ""
        return json.loads(json.dumps([d, [dict(x, id=0) for x in r.s.added()], len(r.asked), r.looked]).replace(i, "ours")), kept.replace(i, "ours")
    out.append(look())
    for step in (*air, *[[]] * 6):
        r.air = step
        r.tick(60, 3)
        out.append(look())
    for _ in range(80):
        r.tick(3600)
        out.append(look())
    return out, r
hidden = [rec(90, dbFlags=8)]
for net in (False, True):
    for phone in (False, True):
        never, r0 = story(net, [], [], [], phone=phone)
        met, r = story(net, [], hidden, hidden, phone=phone)
        check([x[0] for x in met] == [x[0] for x in never], "flown by a hidden aircraft, it looks as one never heard, to its end (%s, %s)" % (net, phone))
        check([x[1] for x in met] == [x[1] for x in never] and "a00001" not in json.dumps(met), "and what is kept of it says no more (%s, %s)" % (net, phone))
        there, _ = story(net, hidden, hidden, hidden, phone=phone)
        check([x[0] for x in there[1:]] == [x[0] for x in never[1:]] and "a00001" not in json.dumps(there), "nor when it is added while that one flies (%s, %s)" % (net, phone))
        check([x["state"] for x in never[1][0][0]["list"]] == ["waiting"] and never[-1][0][0]["list"] == [] and not r.s.own, "(listed, and ended)")
r = Rig()
add(r)
r.air = [rec(90)]
r.tick(n=2)
check(states(r) == {"XX 123": "airborne"}, "(shown, then found hidden)")
r.air = [rec(80, dbFlags=8)]
r.tick(n=3)
check(list(r.s.own) and r.rows == [] and "a00001" not in json.dumps(r.doc) and "a00001" not in pathlib.Path(ev.SHOWN_OWN).read_text() and len(r.doc["list"]) == 1, "one found hidden later stays, without its aircraft: %s" % r.doc)
r = Rig([flight(7)])
r.air = hidden
r.tick(n=3)
check(r.doc["list"] == [], "one that only a phone asks about is still not listed: %s" % r.doc["list"])
for junk in ("", "[", "{}", "[5]", '[{"id": "x"}]', json.dumps([{"id": "00000000-0000-4000-8000-000000000001", "created": T0, "target": {"kind": "aircraft", "hex": "a00001"}}]), "[" * 5000):
    pathlib.Path(ev.SHOWN_OWN).write_text(junk)
    r.start()
    r.lists_again().tick()
    check(r.doc["list"] == [], "a spoilt file is no flight: %r" % junk[:30])

# its aircraft leaves as another flight, and another one flies it
for when in (None, 1800):              # by day, and just after midnight, where another rule picks it
    r = Rig()
    add(r)
    r.now = float(T0 if when is None else rules.day_start("2026-01-10") + 240 + when)
    gate = rec(0, flight="XXX123", alt="ground", gs=0)
    gate.update(lat=FAR[0], lon=FAR[1])
    r.air = [gate]
    r.tick(n=3)
    r.air = [dict(gate, flight="XXX999", alt=9000, gs=300, lat=FAR[0], lon=FAR[1] - 0.5)]
    r.tick(n=5)
    r.air = [rec(600, flight="XXX999"), dict(gate, hex="a00002", alt=9000, gs=300, track=280, vrate=1800, lon=FAR[1] - 0.3)]
    r.tick(n=5)
    check([f["hex"] for f in r.rows] == ["a00002"], "another aircraft flies it after all: found: %s" % states(r))

# lost low, "probably landed", and started again before its aircraft's next flight
r = Rig()
add(r)
r.air = [rec(4, alt=1200, vrate=-700, gs=140)]
r.tick(n=3)
r.air = []
r.tick(60, 20)
was = states(r)
r.start()
r.lists_again()
r.air = [rec(20, flight="XXX500")]
r.tick(n=5)
check(list(was.values()) == ["probably_landed"] == list(states(r).values()) and r.rows == [], "its aircraft's next flight is not it: %s, %s" % (was, states(r)))

# near midnight by the sun at its origin: longitude -1 is four minutes after
for minute, ok, what in ((23 * 60 + 25, True, "late on the day"), (30, True, "early on the day"), (-25, False, "late the day before"), (24 * 60 + 30, False, "early the day after")):
    r = Rig()
    add(r, date="2026-01-11")
    r.now = float(rules.day_start("2026-01-11") + 240 + minute * 60)
    up = rec(0, alt=9000, gs=300, track=280, vrate=1800)
    up.update(lat=FAR[0], lon=FAR[1] - 0.3)
    r.air = [up]
    r.tick(n=4)
    check((r.rows != []) is ok, "one that leaves %s: %s" % (what, states(r)))

# nothing of one added here is swapped to the card, with no phone at all
Rig()                                   # its files cleared
engine, locks = ev.WatchEngine(ev.Detector(), None), []
stay, ev.stay_in_memory, engine.shown.start = ev.stay_in_memory, lambda: locks.append(1) or True, lambda: None
engine.keep(False)
before = len(locks)
engine.shown.own = {"x": {"id": "x", "until": T0}}
engine.keep(False)
engine.keep(False)
check(before == 0 and locks == [1] and engine.locked, "the service is kept out of swap for it, once")
ev.stay_in_memory = stay

# what the relay says of a route
B, asked_relay = ev.RouteBook, []
def relay(status, doc):
    ev.hb.relay_fetch = lambda *a, **kw: (asked_relay.append(a), (status, doc if isinstance(doc, bytes) else json.dumps(doc).encode()))[1]
    try:
        return B.from_relay("XXX123")
    except ValueError:
        return "bad"
was = ev.hb.relay_fetch
s1, s2 = {"iata": "QQA", "icao": "QQQA", "city": "Town", "lat": 51, "lon": -1}, {"iata": None, "icao": "KRDU", "city": 5, "lat": "x", "lon": None}
check(relay(200, {"routes": {"XXX123": {"stops": [s1, s2]}}}) == [] and relay(200, {"routes": {"XXX123": {"stops": [s1, {**s2, "lat": 35, "lon": -78}]}}}) == [stop("QQA", [51, -1]), {"code": "KRDU", "city": None, "pos": [35, -78]}], "its stops, each read; one with no place is no use")
check(json.loads(asked_relay[0][2]) == {"callsigns": ["XXX123"]} and asked_relay[0][:2] == ("POST", "/v1/routes"), "the callsign is all that is asked with")
check(relay(200, {"routes": {"XXX123": None}}) == [] and relay(200, {"routes": {}}) is None and relay(503, {}) is None and relay(200, {"routes": {"XXX123": {"stops": [{**s1, "iata": "<b>", "icao": 5}, s1]}}}) == []
      and relay(200, b"{") == "bad", "no route, no answer, and nonsense")
ev.hb.relay_fetch, ev.hb.relay_on = was, relay_was
ev.AIRLINES = {"XXX": {}, "YYY": {}}

# ---- the aircraft and types saved at the screen and on the phones ------------------------------------------------
def craft(n=30, hex="a00011", reg="N12345", show=True, nm=10, **more):
    w = {"id": "00000000-0000-4000-8000-%012d" % n, "created": T0 - 100, "secret": SECRETS[n % 9], "moments": [], "place": {"kind": "radar", "nm": nm},
         "target": {"kind": "aircraft", "hex": hex, "reg": reg}, **more}
    return {**w, "show": show} if show is not None else w


def saved(r):
    r.s.saved.tick()
    return r.s.answer()["aircraft"]


def put(r, **a):
    return r.s.add_flight({"aircraft": a})


FIELDS = {"id", "name", "type", "hex", "reg", "nm", "here", "shared"}
r = Rig([craft(), craft(31, "a00012", "N12346", show=None), craft(32, "a00013", "N12347", show=False)])
check(r.s.answer()["aircraft"] == [], "until the radar has looked at who is hidden, a phone's is not listed")
got = saved(r)
check([(x["name"], x["hex"], x["nm"], x["here"], x["shared"]) for x in got] == [("N12345", "a00011", 10, False, False)] and set(got[0]) == FIELDS, "only what the phone marked for this screen is listed: %s" % got)
check("00000000" not in json.dumps(got) and "phone" not in json.dumps(got), "with nothing of whose it is")
check(not os.path.exists(ev.SAVED_OWN) and "a00011" not in "".join(p.read_text() for p in pathlib.Path(tmp).glob("*.json")), "and is on no storage")
r.lists([craft(show=False)])
check(saved(r) == [], "turned off on the phone, it leaves")
r = Rig([craft(50, "a00031", "N12349"), craft(51, "a00032", "N12341")], [craft(52, "a00033", "N12345"), craft(53, "a00034", "N12340")])
put(r, reg="N12348")
put(r, reg="N12342")
check([x["name"] for x in saved(r)] == ["N12348", "N12342", "N12340", "N12341", "N12345", "N12349"], "the phones' are listed by name, not phone by phone: that would tell whose go together")
# one row for one aircraft
r = Rig([craft(nm=20)], [craft(40, nm=30)])
check([(x["nm"], x["shared"]) for x in saved(r)] == [(30, False)], "on two phones it is one row")
check(put(r, hex="a00011", reg="N12345", nm=5) == {"ok": True} and [(x["nm"], x["here"], x["shared"]) for x in saved(r)] == [(5, False, True)], "added here too, still one, by the distance set here")
check(put(r, hex="a00011") == {"problem": "there"} == put(r, reg="N12345"), "not twice")
check(put(r, type="A388", nm=10) == {"ok": True} and saved(r)[1]["name"] == "A388" and saved(r)[1]["here"] and saved(r)[1]["type"] == "A388", "and a type")
check(put(r, type="A388") == {"problem": "there"}, "not twice either")
for bad in ({}, {"nm": 10}, {"hex": "a00011", "type": "A388"}, {"hex": "xyz"}, {"type": "a388"}, {"reg": "n12345"}, {"reg": "N1", "lat": 1}, {"reg": "N12349", "nm": 7}, {"reg": "N12349", "nm": True}, {"reg": "<b>"}, [], "N12345", None):
    check(r.s.add_flight({"aircraft": bad}) is None, "makes no sense: %r" % (bad,))
# storage
kept = json.loads(pathlib.Path(ev.SAVED_OWN).read_text())
check(oct(os.stat(ev.SAVED_OWN).st_mode & 0o777) == "0o600" and [set(x) - {"hex", "reg", "type"} for x in kept] == [{"id", "created", "nm"}] * 2, "kept in a file of this service's alone, with no place and no phone: %s" % kept)
written = os.stat(ev.SAVED_OWN).st_mtime_ns
r.tick(60, 20)
check(os.stat(ev.SAVED_OWN).st_mtime_ns == written, "written when it changes, and not by the clock")
who = saved(r)[1]["id"]
check([r.s.add_flight({"reach": {"id": who, "nm": n}}) for n in (20, 50, 5)] == [{"ok": True}] * 3 and os.stat(ev.SAVED_OWN).st_mtime_ns == written, "another distance is not written at every tap")
check(saved(r)[1]["nm"] == 5 and json.loads(pathlib.Path(ev.SAVED_OWN).read_text())[1]["nm"] == 5, "but once, a little later")
check(r.s.add_flight({"reach": {"id": who, "nm": 7}}) is None and r.s.add_flight({"reach": {"id": "no", "nm": 5}}) == {"problem": "gone"}, "and only one of the four, of one that is there")
r.start()
r.lists_again()
check([(x["name"], x["nm"], x["here"]) for x in saved(r)] == [("N12345", 5, False), ("A388", 5, True)], "a restart keeps them")
# removed: an own one for good, a phone's from this screen
rows = saved(r)
check(r.s.remove(rows[1]["id"]) and [x["name"] for x in saved(r)] == ["N12345"] and r.s.answer()["removed"] == 0, "one added here is gone for good, with nothing to put back")
check(r.s.remove(rows[0]["id"]) and saved(r) == [] and not r.s.saved.own and r.s.answer()["removed"] == 1, "one on a phone too: gone here, and the phones' leave this screen")
r.start()
r.lists_again()
check(saved(r) == [] and not os.path.exists(ev.SAVED_OWN), "and a restart brings neither back")
r.lists([], [])                         # the phones' lists without it for a moment, then as they were
r.lists([craft(show=False)], [craft(40, nm=30, show=False)])
check(r.s.answer()["removed"] == 0, "no longer marked on the phones: there is nothing to put back")
r.lists([craft(nm=20)], [craft(40, nm=30)])
check(len(saved(r)) == 1, "marked again there, it is back")
r.s.remove(saved(r)[0]["id"])
r.s.put_back()
check(len(saved(r)) == 1, "and so by the way there is for flights")
check(r.s.remove("nothing") is False, "one that is not there")
# unpaired: what that phone brought is gone, what was added here stays
r = Rig([craft()], [craft(41, "a00012", "N12346")])
put(r, reg="N12347", nm=10)
check([x["name"] for x in saved(r)] == ["N12347", "N12345", "N12346"], "(two phones and the screen)")
r.lists([craft()])
check([x["name"] for x in saved(r)] == ["N12347", "N12345"], "a phone unpaired takes its aircraft off the screen")
r.s.give({})
check([x["name"] for x in saved(r)] == ["N12347"], "with none left, what was added here is still there")
# the radar gives the phones what was added here, and nothing of another phone
r = Rig([craft()], [craft(41, "a00012", "N12346")])
put(r, reg="N12347", nm=20)
check(r.s.saved.for_phones() is None, "not told of before the radar has looked at who is hidden")
saved(r)
out = r.s.saved.for_phones()
check([{k: v for k, v in x.items() if k != "id"} for x in out] == [{"reg": "N12347", "nm": 20}], "a phone's aircraft is never in what the others are given: %s" % out)
# its address is learned when it is heard
r.air = [rec(30, hex="a00014", flight="N12347", reg="N12347")]
r.now += 61
r.tick()
check(saved(r)[0]["hex"] == "a00014" and r.s.saved.for_phones()[0]["hex"] == "a00014", "heard, its address is known")
r.lists([craft(hex="a00014", reg="N12347")])
check(len(saved(r)) == 1 and saved(r)[0]["shared"] and not saved(r)[0]["here"], "and it is one with a phone's of that address")
# hidden, or on the list under a private person
for how in ("flag", "list", "record"):
    r = Rig([craft()])
    put(r, reg="N12345", hex="a00011")
    put(r, type="A388")
    check(len(saved(r)) == 2, "(%s: shown so far)" % how)
    if how == "list":
        r.listed = {"a00011": [sorted(r.s.table["private"])[0], "", "", ""]}
    else:
        r.air = [rec(20, hex="a00011", flight="N12345", reg="N12345", **({"dbFlags": 8} if how == "flag" else {"rare": {"private": True}}))]
    r.now += 61
    r.tick()
    check([x["name"] for x in r.s.answer()["aircraft"]] == ["A388"] and [set(x) - {"id"} for x in r.s.saved.for_phones()] == [{"type", "nm"}] and "a00011" not in pathlib.Path(ev.SAVED_OWN).read_text(),
          "one that becomes hidden (%s) leaves the screen, the file and the phones" % how)
# one only typed, never told which it is: hidden, its row neither goes nor changes, or it would tell that the tail is hidden and near
for how in ("flag", "list", "record", "address"):
    r = Rig()
    typed = "A00011" if how == "address" else "N12345"
    put(r, reg=typed)
    put(r, reg="N12346")
    before, given = next(x for x in saved(r) if x["name"] == typed), r.s.saved.for_phones()
    if how == "list":
        r.listed = {"a00011": [sorted(r.s.table["private"])[0], "", "", ""]}
    r.air = [rec(20, hex="a00011", flight="N12345", reg="N12345", **({"dbFlags": 8} if how in ("flag", "address") else {"rare": {"private": True}} if how == "record" else {})),
             rec(30, hex="a00012", flight="N12346", reg="N12346")]
    r.now += 61
    r.tick()
    after = sorted(r.s.answer()["aircraft"], key=lambda x: x["name"] != typed)
    check(len(after) == 2 and after[0] == before and [x for x in r.s.saved.for_phones() if x.get("reg") == typed] == [x for x in given if x["reg"] == typed]
          and "a00011" not in pathlib.Path(ev.SAVED_OWN).read_text(), "a typed one that is hidden (%s) stays a row that says nothing: %s" % (how, after))
    check(after[1]["hex"] == "a00012", "(an ordinary one's address is learned)")
r.air = [rec(30, hex="a00012", flight="N12346", reg="N12346", dbFlags=8)]
r.now += 61
r.tick()
check([x["name"] for x in r.s.answer()["aircraft"]] == ["A00011"], "one this radar had said it knew goes once it is hidden")
# a tail number that could be an address is a tail number first
r = Rig()
put(r, reg="A0B0C0")
saved(r)
r.air = [rec(30, hex="899123", flight="XXX1", reg="A0-B0C0"), rec(30, hex="a0b0c0", flight="XXX2", reg="N12349")]
r.now += 61
r.tick()
check(r.s.answer()["aircraft"][0]["hex"] == "899123", "by its tail number")
r = Rig()
put(r, reg="A00014")
saved(r)
r.air = [rec(30, hex="a00014", flight="N12347", reg="N12347")]
r.now += 61
r.tick()
check((r.s.answer()["aircraft"][0]["hex"], r.s.answer()["aircraft"][0]["reg"]) == ("a00014", "A00014"), "else by the address, still under what was typed")
r = Rig([craft()])
put(r, reg="N12347")
r.flags = "none"
check([x["name"] for x in saved(r)] == ["N12347"] and r.s.saved.for_phones() is None, "a radar that can't tell who is hidden shows no phone's and tells the phones nothing")
# as many as can be, spoilt files, and an erased radar
r = Rig()
check([put(r, reg="N%d" % (12300 + i)) for i in range(ev.SAVED_MOST)] == [{"ok": True}] * 20 and put(r, reg="N12399") == {"problem": "full"}, "twenty at most")
os.unlink(ev.SAVED_OWN)
r.s.tick()
check(r.s.saved.own == {} and not os.path.exists(ev.SAVED_OWN), "erased while it runs: gone, and not written again")
put(r, type="A388")
ev.forget_watches()
check(not os.path.exists(ev.SAVED_OWN), "a factory reset takes the file")
for junk in ("", "[", "{}", "[5]", '[{"id": "x"}]', "[" * 5000, json.dumps([{"id": "00000000-0000-4000-8000-000000000001", "created": T0, "nm": 10}])):
    pathlib.Path(ev.SAVED_OWN).write_text(junk)
    r.start()
    r.lists_again()
    check(saved(r) == [], "a spoilt file is no aircraft: %r" % junk[:30])
Rig()

# ---- the thread, and the log ----------------------------------------------------------------------------------
src = (D / "events.py").read_text()
part = src[src.index("# ---- the watched flights on the radar's own screen (#168)"):src.index("\ndef write_status(")]
check('SOURCE_CREDIT = "%s"' % ev.SHOWN_CREDIT in (D / "network-compare.py").read_text(), "the credit is the one network-compare begins with")
import re
check("print(" not in part and set(re.findall(r"/v1/[\w/-]+", part)) == {"/v1/net/turbulence", "/v1/routes", "/v1/net/find"} and ".queue" not in part,
      "it logs nothing, asks the relay itself for the forecast, for routes and for an aircraft searched for alone, and touches no alert")
check(LOG.getvalue() == "", "and nothing was logged here")
r = Rig([flight(**heard(100))]).tick()
ev.POLL_S, r.s.clock = 0.05, lambda: r.now
r.s.start()
one = r.s.thread
deadline = time.time() + 5
while r.s.server is None and time.time() < deadline:
    time.sleep(0.02)
r.s.start()
check(r.s.server is not None and r.s.thread is one and one.daemon, "one thread, one listener, and neither keeps the service from stopping")
check(r.s.server.server_address[0] == "127.0.0.1", "on loopback only")

print("%d checks passed, %d failed" % (passed, fails))
sys.stdout.flush()
os._exit(1 if fails else 0)
