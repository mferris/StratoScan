#!/usr/bin/env python3
"""Turbulence ahead of the flights on the radar's screen (#168, #256).

The radar matches the relay's forecast to a flight's way as the app does:
deploy/watchrules.py, "turbulence ahead of a flight", is
ios/StratoScan/Models/Turbulence.swift in Python. Where swiftc is installed
the app's file is compiled as it stands and both answer the same made-up
flights. Then when the radar asks (TurbulenceWatch in deploy/events.py), and
what its screen gets.

Run: python3 tests/test_radar_turbulence.py   (needs the cryptography package)
"""
import copy
import http.server
import importlib.util
import json
import math
import os
import pathlib
import platform
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
D, MODELS = ROOT / "deploy", ROOT / "ios/StratoScan/Models"
tmp = tempfile.mkdtemp()
none = os.path.join(tmp, "none.json")
os.environ.update(STRATOSCAN_RELAY_STATE=os.path.join(tmp, "relay"), STRATOSCAN_RELAY_URL="https://relay.example.com",
                  STRATOSCAN_EVENTS_RUN=os.path.join(tmp, "run"), STRATOSCAN_EVENTS_STATE=tmp, STRATOSCAN_CORE_FEED="",
                  STRATOSCAN_SHOWN_PORT="0", STRATOSCAN_TAR1090_DB=os.path.join(tmp, "db-*"), STRATOSCAN_NOTABLE_JSON=none,
                  STRATOSCAN_FLAGS_JSON=none, STRATOSCAN_RECEIVER_JSON=none, STRATOSCAN_AIRCRAFT_JSON=none)
spec = importlib.util.spec_from_file_location("events", D / "events.py")
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)
rules = ev._watch_modules()[0]
ev.AIRLINES = {"XXX": {}}
passed = fails = 0


def check(ok, what):
    global passed, fails
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


T0 = 1_798_372_800
RDU, WEST = [35.8776, -78.7875], [35.8776, -100.0]


def box(s, w, n, e):
    return [[n, w], [n, e], [s, e], [s, w], [n, w]]


def area(pts, sev="moderate", kind="turbulence", base=28000, top=42000, start=0, end=20000):
    return {"kind": kind, "sev": sev, "base": base, "top": top, "from": T0 + start, "to": T0 + end, "pts": pts}


def forecast(areas=(), reports=(), light=(), missing=(), until=40000, at=T0):
    return {"at": at, "until": at + until, "missing": list(missing), "areas": list(areas), "reports": list(reports), "light": list(light)}


def report(lat=35.9, lon=-83, sev="moderate", alt=34000, age=600):
    return {"at": T0 - age, "lat": lat, "lon": lon, "alt": alt, "sev": sev}


def case(name, f, start=RDU, dest=WEST, alt=35000, vrate=0, gs=450, eta=9000, airliner=True, age=0):
    return {"name": name, "forecast": f, "from": start, "to": dest, "alt": alt, "vrate": vrate, "gs": gs, "eta": eta,
            "airliner": airliner, "heardAt": T0 - age, "now": T0}


# ---- the same answers as the app's ---------------------------------------------------
mid, near = box(30, -92, 42, -88), box(33, -80.5, 38, -78)
DATE = [[58, 170], [58, -170], [35, -170], [35, 170]]
CASES = [
    case("one area on the way", forecast([area(mid)])),
    case("beside the way", forecast([area(box(40, -92, 45, -88))])),
    case("below it", forecast([area(mid, base=0, top=18000)])),
    case("just under it", forecast([area(mid, base=0, top=34500)])),
    case("over before it gets there", forecast([area(mid, end=1800)])),
    case("not begun", forecast([area(mid, start=8500)])),
    case("climbing, under a high area", forecast([area(near)]), alt=4000, vrate=2000, gs=280),
    case("climbing, up in one farther on", forecast([area(mid)]), alt=4000, vrate=2000, gs=280),
    case("a small aircraft climbing", forecast([area(mid)]), alt=4000, vrate=2000, gs=110, airliner=False),
    case("low at its destination", forecast([area(box(33, -101, 38, -99.4), base=0, top=8000)])),
    case("held level at 11,000 ft", forecast([area(mid)]), alt=11000, gs=290),
    case("held level, a low area", forecast([area(mid, base=0, top=12000)]), alt=11000, gs=290),
    case("off the runway, no climb rate", forecast([area(mid)]), alt=1500, vrate=None, gs=170),
    case("level at 20,000 ft", forecast([area(mid)]), alt=20000, gs=280),
    case("low and arriving", forecast([area(box(30, -81, 42, -78), base=20000)]), dest=[35.8776, -80.0], alt=9000, gs=250, eta=900),
    case("descending", forecast([area(mid), area(box(30, -99, 42, -94), base=0, top=20000)]), alt=33000, vrate=-1500),
    case("heard climbing 20 minutes ago", forecast([area(near)]), alt=6000, vrate=2000, gs=330, age=1200),
    case("severe inside moderate", forecast([area(box(30, -95, 42, -85)), area(mid, "severe")])),
    case("storms over moderate", forecast([area(mid), area(mid, "severe", "storms", 0, 45000)])),
    case("severe turbulence over storms", forecast([area(mid, "severe", "storms", 0, 45000), area(mid, "severe")])),
    case("a pilot's report", forecast(reports=[report()])),
    case("a light one", forecast(light=[report(sev="light")])),
    case("light under moderate", forecast(reports=[report()], light=[report(sev="light")])),
    case("light under a forecast", forecast([area(box(30, -95, 42, -82))], light=[report(sev="light")])),
    case("a severe report in a moderate area", forecast([area(box(30, -95, 42, -78))], [report(sev="severe")])),
    case("reports that do not count", forecast(reports=[report(alt=24000), report(age=5000), report(lat=38), report(lat=36.6)])),
    case("over the ocean", forecast(), dest=[51.5, -0.5], eta=26000),
    case("abroad", forecast(), start=[51.5, -0.5], dest=[48.0, 8.0]),
    case("later than the forecast", forecast(until=4000)),
    case("a part not read", forecast([area(mid)], missing=["gairmetHigh"])),
    case("the reports not read", forecast([area(mid)], missing=["reports"])),
    case("an area off the earth", forecast([area(mid), area([[95, 0], [0, 0], [0, 9]])])),
    case("an area of two points", forecast([area(mid), area([[35, 0], [0, 0]])])),
    case("there", forecast([area(mid)]), dest=RDU, eta=60),
    case("nearly there", forecast([area(near, base=0)]), dest=[35.8776, -78.95], eta=60, alt=1000, gs=140),
    case("no time to go", forecast([area(mid)]), eta=0),
    case("over the date line, west", forecast([area(DATE)]), start=[37.6, -122.4], dest=[35.8, 140.4], eta=36000),
    case("over the date line, east", forecast([area(DATE, end=40000), area([[60, 175], [60, -160], [30, -160], [30, 175]], "severe", end=40000)],
                                              [report(47, 179.8, age=-14000), report(47.5, -179.9, "severe", age=-14000)]),
         start=[35.8, 140.4], dest=[37.6, -122.4], eta=36000),
    case("along the date line", forecast([area(DATE)]), start=[60, 180], dest=[-20, -179.99], eta=36000),
    case("near the pole", forecast([area([[80, 0], [80, 90], [80, 180], [80, -90]])]), start=[60, 20], dest=[60, -160], eta=30000),
]
rng = random.Random(168)
for i in range(120):
    lon = rng.choice((-95, -95, 178))
    here, dest = ([rng.uniform(26, 48), (lon + rng.uniform(-28, 28) + 180) % 360 - 180] for _ in "ab")
    areas = []
    for _ in range(rng.randrange(40)):
        la, lo, n = rng.uniform(25, 49), lon + rng.uniform(-28, 28), rng.randrange(3, 9)
        pts = [[round(max(-90, min(90, la + rng.uniform(-7, 7))), 2), round((lo + rng.uniform(-9, 9) + 180) % 360 - 180, 2)] for _ in range(n)]
        base, start = rng.randrange(0, 40000, 1000), rng.randrange(-4000, 9000)
        areas.append(area(pts, *rng.choice((("moderate", "turbulence"), ("severe", "turbulence"), ("severe", "storms"))),
                          base, base + rng.randrange(2000, 25000, 1000), start, start + rng.randrange(3000, 20000)))
    said = [report(round(rng.uniform(26, 48), 2), round((lon + rng.uniform(-28, 28) + 180) % 360 - 180, 2), rng.choice(("moderate", "severe")),
                   rng.randrange(3000, 41000, 1000), rng.randrange(0, 6000)) for _ in range(rng.randrange(90))]
    gs = rng.uniform(90, 520)
    CASES.append(case("made up %d" % i, forecast(areas, said, [dict(r, sev="light") for r in said[::3]], until=rng.choice((4000, 40000))),
                      here, dest, rng.uniform(1000, 41000), rng.choice((None, 0, 2000, 499, 500, -499, -500, -1800)), gs,
                      int(rules.distance_nm(here, dest) / gs * 3600), rng.random() < 0.7, rng.randrange(0, 1500)))


def ours(c):
    f = rules.turbulence_read(copy.deepcopy(c["forecast"]))
    return rules.turbulence_ahead(f, c["from"], c["to"], c["alt"], c["vrate"], c["gs"], c["airliner"], c["heardAt"], c["eta"], c["now"])


mine = [ours(c) for c in CASES]
by_name = {c["name"]: a for c, a in zip(CASES, mine)}


def levels(name):
    return [(s["kind"], s["level"], s["reported"]) for s in by_name[name]["stretches"]]


# What a few of them must be, so that these hold where there is no swiftc.
check(levels("one area on the way") == [("turbulence", "moderate", False)] and by_name["one area on the way"]["cover"] == "whole", "one area on the way: one stretch")
check([x[1] for x in levels("severe inside moderate")] == ["moderate", "severe", "moderate"], "severe inside moderate: three")
check(not levels("climbing, under a high area") and len(levels("climbing, up in one farther on")) == 1, "climbing out, it is under a high area and up in one farther on")
check(len(levels("held level at 11,000 ft")) == 1 and len(levels("held level, a low area")) == 1 and not levels("level at 20,000 ft"), "held level and low: what is above counts too")
check(len(levels("over the date line, west")) == 1 and len(levels("over the date line, east")) >= 2, "areas across the 180th meridian")
check([by_name[n]["cover"] for n in ("over the ocean", "abroad", "a part not read", "the reports not read", "an area off the earth")]
      == ["part", "none", "unread", "whole", "unread"], "how much of the way the forecast covers")
check(by_name["there"] is None and by_name["no time to go"] is None, "there: nothing")
check(levels("a pilot's report") == [("turbulence", "moderate", True)] and levels("a light one") == [("turbulence", "light", True)], "pilots' reports")

MAIN = r'''import Foundation
let d = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) as! [[String: Any]]
func n(_ v: Any?) -> Double { (v as! NSNumber).doubleValue }
var out: [Any] = []
for c in d {
    let f = TurbulenceForecast.read(try! JSONSerialization.data(withJSONObject: c["forecast"]!))!
    let a = TurbulenceAhead.look(f, from: c["from"] as! [Double], to: c["to"] as! [Double], alt: n(c["alt"]),
                                 vrate: (c["vrate"] as? NSNumber)?.doubleValue, gs: n(c["gs"]), airliner: c["airliner"] as! Bool,
                                 heardAt: Int(n(c["heardAt"])), etaS: Int(n(c["eta"])), now: Int(n(c["now"])))
    out.append(a.map { a -> Any in
        ["cover": "\(a.coverage)", "at": a.readAt,
         "stretches": a.stretches.map { ["kind": $0.kind, "level": "\($0.level)", "reported": $0.reported, "from": $0.from, "to": $0.to, "points": $0.points] as [String: Any] }] as [String: Any]
    } ?? NSNull())
}
let covered = TurbulenceAhead.covered
FileHandle.standardOutput.write(try! JSONSerialization.data(withJSONObject: ["answers": out, "covered": covered] as [String: Any]))
'''


def same(a, b):
    """The same stretches: whole seconds to one, places to a few feet."""
    if a is None or b is None:
        return a is None and b is None
    if a["cover"] != b["cover"] or len(a["stretches"]) != len(b["stretches"]):
        return False
    return all((x["kind"], x["level"], x["reported"]) == (y["kind"], y["level"], y["reported"]) and abs(x["from"] - y["from"]) <= 1
               and abs(x["to"] - y["to"]) <= 1 and len(x["points"]) == len(y["points"])
               and all(rules.distance_nm(p, q) < 0.001 for p, q in zip(x["points"], y["points"])) for x, y in zip(a["stretches"], b["stretches"]))


if not shutil.which("swiftc") or platform.system() != "Darwin":
    print("skip the comparison with the app's file: no swiftc here (it runs on the Mac that builds the app)")
else:
    with tempfile.TemporaryDirectory() as work:
        work = pathlib.Path(work)
        (work / "main.swift").write_text(MAIN)
        (work / "cases.json").write_text(json.dumps(CASES))
        sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift", "Turbulence.swift")]
        sources += [str(ROOT / "ios/Shared/Aircraft.swift"), str(ROOT / "ios/Shared/Geo.swift")]
        built = subprocess.run(["swiftc", "-D", "DEBUG", *sources, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
        check(built.returncode == 0, "the app's file compiles on its own\n" + built.stderr[-3000:])
        if built.returncode == 0:
            ran = subprocess.run([str(work / "run"), str(work / "cases.json")], capture_output=True)
            check(ran.returncode == 0, "and runs\n" + ran.stderr.decode(errors="replace")[-2000:])
            got = json.loads(ran.stdout) if ran.returncode == 0 else {"answers": [], "covered": None}
            check(len(got["answers"]) == len(CASES), "every case answered")
            for c, a, b in zip(CASES, mine, got["answers"]):
                check(same(a, b), "the app and the radar agree: %s\n  radar %s\n  app   %s" % (c["name"], a, b))
            check(got["covered"] == rules._TURB_COVERED, "the same outline of where there is a forecast")
            n = sum(len(a["stretches"]) for a in mine if a)
            check(n > 100 and {a["cover"] for a in mine if a} == {"whole", "part", "none", "unread"}, "the cases say something: %d stretches" % n)
            print("%d flights compared with the app's own file, %d stretches" % (len(CASES), n))

# ---- what is read --------------------------------------------------------------------------
read = rules.turbulence_read
check(read(forecast([area(mid)]))["missing"] == [] and read({k: v for k, v in forecast().items() if k != "light"})["reports"] == [], "an older relay sends no light ones")
for name, doc in {"nothing": None, "a list": [], "an error": {"error": "no"}, "no areas": {**forecast(), "areas": None}, "a time in words": {**forecast(), "at": "now"},
                  "an area without a top": forecast([{k: v for k, v in area(mid).items() if k != "top"}]), "a truth for a height": forecast([area(mid, base=True)]),
                  "no number": forecast([area(mid, top=float("nan"))]), "a report with no place": forecast(reports=[{"at": T0}]), "words for areas": {**forecast(), "areas": "abc"}}.items():
    check(read(doc) is None, "not a forecast: " + name)
check(read(forecast([area(mid)] * 301))["missing"] == ["some"] and len(read(forecast([area(mid)] * 301))["areas"]) == 300
      and read(forecast([area([[35, -80]] * 401)]))["missing"] == ["some"], "more than the relay ever sends is cut, and said")
circle = [[38 + 6 * math.sin(k / 200 * 6.283), -85 + 10 * math.cos(k / 200 * 6.283)] for k in range(200)]
much = read(forecast([area(circle, end=90000)] * 150, [report()] * 150, [report(sev="light")] * 150))
t = time.perf_counter()
rules.turbulence_ahead(much, RDU, [21.3, -157.9], 35000, 0, 450, True, T0, 36000, T0)
took = time.perf_counter() - t
check(took < 1, "a long flight through 150 areas is quick enough (%d ms)" % (took * 1000))

# ---- when it is asked ---------------------------------------------------------------------------
SWIFT = (MODELS / "TurbulenceWatch.swift").read_text()
check("everyS = %d, againS = %d, keepS = 3_600" % (ev.TURB_EVERY_S, ev.TURB_AGAIN_S) in SWIFT and ev.TURB_KEEP_S == 3600
      and "Self.againS << min(misses - 1, 4)" in SWIFT, "as often as the app")
check("$0.pathShown && $0.position != nil && ($0.etaS ?? 0) > 0" in SWIFT and "let alt = last.altFt else { continue }" in SWIFT, "of the same flights")
SECRET = "AQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQEBAQE="       # notsecret


def flight(nm=600, **matched):
    pos = rules.toward(RDU, WEST, nm)
    return {"id": "00000000-0000-4000-8000-000000000001", "created": T0 - 90000, "expires": T0 + 400000, "secret": SECRET, "moments": [], "show": True,
            "target": {"kind": "flight", "number": "XXX123", "date": time.strftime("%Y-%m-%d", time.gmtime(T0)), "dateIs": "departure", "callsign": "XXX123"},
            "matched": dict({"origin": "QQA", "destination": "RDU", "originPos": WEST, "destinationPos": RDU, "hex": "a00001", "callsign": "XXX123",
                             "state": "airborne", "airborneAt": T0 - 3600, "firstMatchedAt": T0 - 3600, "lastSeenAt": T0,
                             "last": {"lat": pos[0], "lon": pos[1], "altFt": 35000, "ground": False, "gs": 450, "track": 90, "vrate": 0, "at": T0,
                                      "antenna": True, "callsign": "XXX123"}}, **matched)}


class Rig:
    def __init__(self, watch, net=True, heard=True):
        self.now, self.net, self.heard, self.asked, self.nm = float(T0), net, heard, [], 600
        self.answers, self.later = [], None
        self.alt = 35000
        self.s = ev.ShownFlights(ev.Detector(), self.feed, clock=lambda: self.now, unit_key=lambda: None, ask=lambda lat, lon: (429, {}),
                                 trails=lambda prefix: None)
        self.s.network_on = lambda: self.net
        self.s.rough.ask, self.s.rough.spawn = self.ask, lambda work: work() if self.later is None else self.later.append(work)
        self.held = {"phone": {"until": T0 + 600000, "watches": [watch] if watch else []}}

    def ask(self, r):
        self.asked.append(self.now - T0)
        got = self.answers.pop(0) if self.answers else (forecast([area(box(30, -88, 42, -84), end=90000)], at=int(self.now)), None)
        return (r.turbulence_read(got[0]) if got[0] else None), got[1]

    def feed(self):
        pos = rules.toward(RDU, WEST, max(0, self.nm - (self.now - T0) / 8))
        air = [{"hex": "a00001", "source": "antenna", "flight": "XXX123", "lat": pos[0], "lon": pos[1], "alt": self.alt, "gs": 450, "track": 90,
                "vrate": 0, "seenPos": 0, "dbFlags": 0}] if self.heard else []
        return {"heardAt": self.now, "flags": "installed", "aircraft": air}

    def tick(self, seconds=5, n=1):
        for _ in range(n):
            self.now += seconds
            self.s.give(self.held)
            self.s.tick()
        return self

    @property
    def row(self):
        return self.s.answer()["flights"][0]


r = Rig(flight()).tick(n=2)
f = r.row
check(f["cover"] == "whole" and len(f["ahead"]) == 1 and set(f["ahead"][0]) == {"kind", "level", "reported", "from", "to", "points"}, "what is ahead of it goes to the screen")
s = f["ahead"][0]
check((s["kind"], s["level"], s["reported"]) == ("turbulence", "moderate", False) and type(s["from"]) is int and T0 < s["from"] < s["to"]
      and abs(s["points"][0][1] + 88) < 0.4 and abs(s["points"][-1][1] + 84) < 0.4 and r.s.answer()["forecastAt"] == T0 + 5, "where, when, and when the forecast was read")
check(json.dumps(r.s.answer(), allow_nan=False), "as plain JSON")
r.tick(5, n=1500 // 5)
check(r.asked == [5, 605, 1205], "asked every ten minutes: %s" % r.asked)
r.net = False
r.tick()
check(r.row["cover"] is None and r.row["ahead"] == [] and r.s.answer()["forecastAt"] is None, "the network turned off: nothing is said, not even from what is kept")
r.tick(5, n=300)
check(len(r.asked) == 3, "and nothing is asked")

for name, w, more in (("no flight", None, {}), ("a route that doesn't fit", flight(routeUnconfirmed=True), {}), ("no destination", flight(destinationPos=None), {}),
                      ("no height", flight(), {"alt": None}), ("one that is lost", flight(state="lost", last=dict(flight()["matched"]["last"], at=T0 - 90000), lastSeenAt=T0 - 90000), {"heard": False}),
                      ("one on the ground", flight(state="waiting", last=dict(flight()["matched"]["last"], ground=True)), {"heard": False})):
    r = Rig(w)
    if w:
        w["matched"] = {k: v for k, v in w["matched"].items() if v is not None}
        if "alt" in more:
            w["matched"]["last"].pop("altFt")
    r.alt, r.heard = more.get("alt", 35000), more.get("heard", True)
    r.tick(n=30)
    check(r.asked == [] and all((x["ahead"], x["cover"]) == ([], None) for x in r.s.answer()["flights"]), "nothing is asked for " + name)
w = flight()
w.pop("show")
check(Rig(w).tick(n=30).asked == [], "nor for a flight that is not shown")

r = Rig(flight())
r.answers = [(None, None)] * 7
r.tick(5, n=2400 // 5)
gaps = [b - a for a, b in zip(r.asked, r.asked[1:])]
check(gaps[:6] == [60, 120, 240, 480, 600, 600], "no answer: again in a minute, then less often (%s)" % gaps)
r = Rig(flight())
r.answers = [(None, 900)]
r.tick(5, n=1000 // 5)
check(r.asked == [5, 905] and r.row["cover"] == "whole", "the relay's own wait is kept to")
r = Rig(flight(5000))
r.nm = 1000
part = forecast(missing=["sigmet"])
r.answers = [(forecast([area(box(30, -88, 42, -84), end=90000)]), None)] + [(part, None)] * 30
r.tick(5, n=700 // 5)
check(len(r.asked) == 3 and r.row["cover"] == "whole", "a whole forecast is not given up for a part of one")
r.tick(5, n=3700 // 5)
check(r.row["cover"] == "unread", "until it is an hour old")
r = Rig(flight(5000))
r.nm = 1000
r.answers = [(forecast(), None)] + [(None, None)] * 30
r.tick(5, n=3590 // 5)
kept = r.row["cover"]
r.tick(5, n=6)
check(kept is not None and r.row["cover"] is None and r.s.answer()["forecastAt"] is None, "one an hour old is not used")
r = Rig(flight())
r.later = []
r.tick(n=5)
check(len(r.later) == 1 and r.row["cover"] is None, "the flights do not wait for it, and it is asked for once")
r.later.pop()()
check(r.tick().row["cover"] == "whole", "there at the next look")
looks = []
real = rules.turbulence_ahead
rules.turbulence_ahead = lambda *a: looks.append(1) or real(*a)
r.tick(n=30)
rules.turbulence_ahead = real
check(8 <= len(looks) <= 11, "the way is looked along every 15 s (%d times in 150 s)" % len(looks))
r = Rig(flight())
r.answers = [("x", None)]
r.s.rough.ask = lambda rules: 1 / 0
r.tick(n=3)
check(len(r.s.answer()["flights"]) == 1 and not r.s.rough.asking, "a fault in it leaves the flights on the screen")
few = ev.TurbulenceWatch.few([[i, i] for i in range(300)])
check(len(few) == 60 and few[0] == [0, 0] and few[-1] == [299, 299] and ev.TurbulenceWatch.few([[1, 1], [2, 2]]) == [[1, 1], [2, 2]], "a long stretch is drawn through at most 60 points")

# ---- the question itself ------------------------------------------------------------------------------
KEY = Ed25519PrivateKey.generate()
seen, reply = [], [200, json.dumps(forecast([area(mid)])).encode(), {}]


class Relay(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        seen.append((self.path, dict(self.headers)))
        self.send_response(reply[0])
        for k, v in reply[2].items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(reply[1])))
        self.end_headers()
        self.wfile.write(reply[1])

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Relay)
threading.Thread(target=srv.serve_forever, daemon=True).start()
ev.hb.RELAY_URL = "http://127.0.0.1:%d" % srv.server_address[1]
ev.hb.load_key = lambda create=True: KEY
got, wait = ev.turbulence_forecast(rules)
check(got and len(got["areas"]) == 1 and wait is None, "read from the relay")
path, sent = seen[0]
sent = {k.lower(): v for k, v in sent.items()}
want = ev.hb.sign_headers(KEY, "GET", "/v1/net/turbulence", b"", ts=int(sent["x-fr-time"]))
check(path == "/v1/net/turbulence" and all(sent[k.lower()] == v for k, v in want.items()), "signed as the service's other calls")
check(not [v for v in sent.values() if re.search(r"XXX|a00001|35\.8|78\.7", str(v))], "naming no flight and no place")
reply[:] = [503, b"{}", {"Retry-After": "60"}]
check(ev.turbulence_forecast(rules) == (None, 60), "a refusal, and its wait")
reply[:] = [429, b"{}", {"Retry-After": "Wed, 21 Oct"}]
check(ev.turbulence_forecast(rules) == (None, None), "a wait that is no number is none")
reply[:] = [200, b" " * (ev.TURB_READ_MAX + 1), {}]
check(ev.turbulence_forecast(rules) == (None, None), "an answer too long is none")
reply[:] = [200, b"<html>", {}]
check(ev.turbulence_forecast(rules) == (None, None), "nor is a page")
srv.shutdown()
srv.server_close()
check(ev.turbulence_forecast(rules) == (None, None), "nor nothing at all")
ev.hb.load_key = lambda create=True: None
check(ev.turbulence_forecast(rules) == (None, None), "with no key nothing is asked")

print("%d checks passed, %d failed" % (passed, fails))
sys.stdout.flush()
os._exit(1 if fails else 0)
