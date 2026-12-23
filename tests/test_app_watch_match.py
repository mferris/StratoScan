#!/usr/bin/env python3
"""The app's watch rules against the shared fixture (#154, #164, #163).

docs/watch-rules.md says what a watch matches, where its aircraft is thought
to be, which moments it has reached, where a flight is looked for and how
often. tests/fixtures/watch-rules.json pins it for every engine. This runs
the app's engine, ios/StratoScan/Models/WatchMatch.swift.

The first part reads the Swift: it needs nothing but Foundation, reads no
clock, logs nothing, and its numbers are the fixture's, by name. So are the
budget's caps against the relay's own allowance (relay/src/budget.js and
aircraft.js, read here as text).

Where swiftc is installed the second part compiles the real files for the Mac
(Watch.swift, WatchRules.swift, NotableGroups.swift and WatchMatch.swift, with
the shared Aircraft.swift and Geo.swift) and runs every list of the fixture:
cases, search, budget, keys, apply, numbers and scheduled. It also holds the
engine's callsign form to RouteCallsign's (cut out of RouteLookupClient.swift
as text), a flight's trail, and a number typed with a real airline's code
against the app's own airline table.

Nothing here asks a real service.

Run: python3 tests/test_app_watch_match.py
"""
import json
import math
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
MODELS = IOS / "StratoScan/Models"
FIXTURE = ROOT / "tests/fixtures/watch-rules.json"
TABLE = ROOT / "shared/notable-groups.json"
NEW = {"WatchMatch.swift": MODELS / "WatchMatch.swift", "WatchTracker.swift": MODELS / "WatchTracker.swift",
       "WatchesView.swift": IOS / "StratoScan/Views/WatchesView.swift"}
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def block(text, start):
    """From `start` to the end of its braces; empty when it isn't there."""
    i = text.find(start)
    if i < 0:
        return ""
    j = text.index("{", i)
    depth = 0
    for k in range(j, len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


fixture = json.loads(FIXTURE.read_text())
K = fixture["constants"]
raw = {name: path.read_text() if path.exists() else "" for name, path in NEW.items()}
src = {name: code(text) for name, text in raw.items()}
wm = src["WatchMatch.swift"]

# ---- the engine's file, and what it may know -----------------------------------------------
for name in NEW:
    check(bool(raw[name]), "%s is there" % name)
check(re.findall(r"^\s*import (\w+)", wm, re.M) == ["Foundation"], "WatchMatch.swift imports Foundation alone")
check(not re.search(r"\bDate\(\)|\bDate\.now\b|\bCalendar\b|\bDateFormatter\b|timeIntervalSince", wm),
      "it reads no clock and no calendar of the phone's: now is passed in")
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", wm), "it logs nothing")
check(not re.search(r"\bUserDefaults\b|\bFileManager\b|\bURLSession\b|\bRelayClient\b", wm),
      "it keeps nothing and asks nothing: no file, no settings, no network")
for name in NEW:
    for word in ("RelayClient", "URLSession", "fetchView"):
        check(word not in raw[name], "%s does not name %s" % (name, word))
# the privacy review, F13: nothing about a watch reaches a log
LOG = re.compile(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(")
FIELDS = re.compile(r"callsign|hex|number|note|reg\b|secret|flight|tail|origin|destination|\bwatch\b|\bmark\b|name", re.I)
for name in NEW:
    named = [line.strip() for line in src[name].splitlines() if LOG.search(line) and FIELDS.search(line)]
    check(not named, "%s logs nothing that names a flight, an aircraft or a note%s" % (name, ": " + named[0][:80] if named else ""))

# ---- its numbers are the fixture's, by name ------------------------------------------------


def swift_name(key):
    parts = key.lower().split("_")
    return parts[0] + "".join(p.capitalize() for p in parts[1:])


SHARED = ("HIDDEN_MASK", "FLIGHT_LANDED_KEEP_S", "FLIGHT_CANCELLED_KEEP_S", "FLIGHT_LOST_KEEP_S", "FLIGHT_UNMATCHED_KEEP_S", "TOL_NM", "TOL_S")
rules = code((MODELS / "WatchRules.swift").read_text())
wrong = []
for key, value in K.items():
    if key in ("TOL_NM", "TOL_S"):
        continue                    # for comparing engines, not a rule
    where = rules if key in SHARED else wm
    m = re.search(r"static let %s(?:: \w+)? = (-?[\d_.]+)" % swift_name(key), where)
    if not m or float(m.group(1).replace("_", "")) != float(value):
        wrong.append(key)
check(len(K) >= 70 and not wrong, "every one of the fixture's %d numbers is the Swift's, by name%s" % (len(K), ": " + ", ".join(wrong[:6]) if wrong else ""))
named = set(re.findall(r"static let (\w+)(?:: \w+)? = -?[\d_.]+\s*$", wm, re.M))
extra = sorted(n for n in named if n not in {swift_name(k) for k in K})
check(not extra, "and the engine has no number the fixture does not pin%s" % (": " + ", ".join(extra) if extra else ""))

# ---- the pace against the relay's own allowance (design 5.2) -------------------------------
budget_js = (ROOT / "relay/src/budget.js").read_text()
aircraft_js = (ROOT / "relay/src/aircraft.js").read_text()
m = re.search(r"FETCH_BUDGET\s*=\s*\{(.*?)\};", budget_js, re.S)
shared = {k: int(v) for k, v in re.findall(r"(\w+):\s*\[\s*(\d+)\s*,", m.group(1) if m else "")}
check({"all", "addr"} <= set(shared), "the relay's shared allowance is read: %s" % shared)
if {"all", "addr"} <= set(shared):
    for who, most_all, most_addr in (("RADAR", 0.05, 0.25), ("ALONE", 0.02, 0.10)):
        day = K["BUDGET_%s_DAY" % who]
        check(day <= most_all * shared["all"], "%s: a day's %d questions are at most %g%% of what every such phone shares (%d)"
              % (who.lower(), day, most_all * 100, shared["all"]))
        check(day <= most_addr * shared["addr"], "%s: and at most %g%% of one address's (%d)" % (who.lower(), most_addr * 100, shared["addr"]))
# the caps docs/privacy.md states (the #150 review, 1.2): checked here
# against the engine's numbers, which the fixture pins to the Swift's
check(3600 // K["BUDGET_RADAR_REFILL_S"] == 20 and K["BUDGET_RADAR_DAY"] == 120
      and 3600 // K["BUDGET_ALONE_REFILL_S"] == 10 and K["BUDGET_ALONE_DAY"] == 40,
      "the caps: 20 an hour and 120 a day with a radar, 10 and 40 with none")
hour_most = {who: 3600 // K["BUDGET_%s_REFILL_S" % who] + K["BUDGET_%s_BUCKET" % who] + K["BUDGET_%s_FIRST_LOOK" % who]
             for who in ("RADAR", "ALONE")}
privacy = " ".join((ROOT / "docs/privacy.md").read_text().split())
check(hour_most == {"RADAR": 29, "ALONE": 16}
      and "at most about 20 times an hour for all your flights together, and never more than 120 in a day;" in privacy
      and "with none, about 10 an hour and never more than 40 in a day." in privacy
      and "never more than 29 in an hour with a radar, or 16 with none." in privacy,
      "and the privacy page says them, with the most an hour can hold: %s" % hour_most)
m = re.search(r"requests a month \(([\d,]{6,})", aircraft_js)
month = int(m.group(1).replace(",", "")) if m else 0
hour = month / 720.0
check(month >= 100000, "the network's month is read from aircraft.js: %d, about %d an hour" % (month, hour))
if month:
    check(3600 / K["BUDGET_RADAR_REFILL_S"] <= 0.05 * hour, "an hour's steady questions (%d) are at most 5%% of the network's hour"
          % (3600 // K["BUDGET_RADAR_REFILL_S"]))
    check(3600 / K["BUDGET_ALONE_REFILL_S"] <= 0.025 * hour, "and half that with no radar")
m = re.search(r"MINUTE_FROM\s*=\s*\{[^}]*addr:\s*(\d+)", aircraft_js) or re.search(r"MINUTE_FROM\s*=\s*\{[^}]*addr:\s*(\d+)", budget_js)
check(bool(m) and 60 / K["BUDGET_FIRST_LOOK_EVERY_S"] < int(m.group(1)),
      "a first look's two a minute leave room in one address's minute (%s)" % (m.group(1) if m else "?"))
m = re.search(r"GRID_NM\s*=\s*(\d+)", aircraft_js)
check(bool(m) and K["BUDGET_REACH_NM"] * 1.3 + 22 <= int(m.group(1)), "the reach asked for stays on the relay's shared grid")
m = re.search(r"KEEP_S\s*=\s*(\d+)", aircraft_js)
check(bool(m) and K["BUDGET_MAX_AGE_S"] == int(m.group(1)) == 120, "and the age asked for is the longest the relay keeps a copy")
check(K["BUDGET_RADAR_AIRBORNE_S"] >= K["BUDGET_RADAR_REFILL_S"] and K["BUDGET_ALONE_AIRBORNE_S"] >= K["BUDGET_ALONE_REFILL_S"],
      "no flight is due more often than the bucket refills")

# ---- the fixture's own shape ---------------------------------------------------------------
check(len(fixture["cases"]) >= 40 and len(fixture["search"]) >= 12 and len(fixture["budget"]) >= 8
      and len(fixture["numbers"]["cases"]) >= 10 and len(fixture["scheduled"]["cases"]) >= 6,
      "the fixture has its lists: %d cases, %d search, %d budget" % (len(fixture["cases"]), len(fixture["search"]), len(fixture["budget"])))
check(fixture["keys"]["pinned"] is True and len(fixture["apply"]) >= 30, "the once-only key is pinned, and the fixture says what an alert changes")
lines = FIXTURE.read_text().splitlines()
check(all("notsecret" in line for line in lines if '"secret"' in line), "every line with a placeholder secret says notsecret")
held = [c["watch"] for c in fixture["cases"] + fixture["search"]] + [w for c in fixture["budget"] for w in c["watches"]]
held += [c["watch"] for c in fixture["apply"]]
flights = {w["target"].get(k) for w in held for k in ("number", "callsign")} | {(w.get("matched") or {}).get("callsign") for w in held}
flights |= {a.get("flight") for c in fixture["cases"] for f in c["frames"] for a in f["aircraft"]}
check(all(re.fullmatch(r"(N12345|XX0?123|XX12AB|XXX0?123 ?|XXX12AB?|XXX456)", f) for f in flights - {None}),
      "its flights are placeholders: %s" % sorted(flights - {None}))
hidden_regs = [a for c in fixture["cases"] for f in c["frames"] for a in f["aircraft"]
               if (a.get("dbFlags") or 0) & 12 and (a.get("reg") or a.get("r"))]
check(not hidden_regs, "no hidden aircraft in it has a registration")
# Nor one anywhere in its case: not in an earlier frame, not as the callsign
# it shows (a private aircraft's callsign is its tail), not in the watch.
TAIL = re.compile(r"\s*N[0-9]")
named = []
for c in fixture["cases"]:
    hidden = {a["hex"].lower() for f in c["frames"] for a in f["aircraft"] if (a.get("dbFlags") or 0) & 12}
    for a in (a for f in c["frames"] for a in f["aircraft"] if a["hex"].lower() in hidden):
        if a.get("reg") or a.get("r") or TAIL.match(a.get("flight") or ""):
            named.append(c["name"])
    target, matched = c["watch"]["target"], c["watch"].get("matched") or {}
    if (target.get("hex") in hidden and target.get("reg")) or (matched.get("hex") in hidden and matched.get("reg")):
        named.append(c["name"])
check(not named, "and no aircraft that is hidden in any frame of a case is given a tail there%s" % (": " + sorted(set(named))[0] if named else ""))
check(not [c["aircraft"] for c in fixture["refuse"] if c["aircraft"] and (c["aircraft"].get("dbFlags") or 0) & 12
           and (c["aircraft"].get("reg") or TAIL.match(c["aircraft"].get("flight") or ""))],
      "nor is one in the refusals")
raw_fixture = FIXTURE.read_text()
check(all(ord(ch) < 127 for ch in raw_fixture[raw_fixture.index(' "numbers": '):]),
      "the odd characters among the numbers are written as escapes: none is invisible in the file")

# ---- compiled: the real engine against the fixture ------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
MAIN = r'''import Foundation
import CryptoKit

let args = CommandLine.arguments
let fx = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as! [String: Any]
let groups = NotableGroups.parse(try! Data(contentsOf: URL(fileURLWithPath: args[2])))!
let extra = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[3]))) as! [String: Any]

func emit(_ o: [String: Any]) {
    print(String(data: try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), encoding: .utf8)!)
}
func data(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }
func object<T: Encodable>(_ v: T) -> Any { try! JSONSerialization.jsonObject(with: JSONEncoder().encode(v), options: [.fragmentsAllowed]) }
func watch(_ o: Any) -> Watch { try! JSONDecoder().decode(Watch.self, from: data(o)) }
func orNull(_ v: Any?) -> Any { v ?? NSNull() }
func aircraft(_ o: Any, now: Int) -> WatchAircraft {
    let d = o as! [String: Any]
    let raw = try! JSONDecoder().decode(RawAircraft.self, from: data(o))
    var a = WatchAircraft(record: raw, now: now)
    if a.reg == nil { a.reg = d["r"] as? String }
    if a.typeCode == nil { a.typeCode = d["t"] as? String }
    return a
}

// ---- cases ----
for c in fx["cases"] as! [[String: Any]] {
    var w = watch(c["watch"]!)
    let p = c["places"] as! [String: Any]
    let places = WatchPlaces(radar: p["radar"] as? [Double], me: p["me"] as? [Double])
    for (i, f) in (c["frames"] as! [[String: Any]]).enumerated() {
        let now = f["now"] as! Int
        let step = WatchMatch.step(w, aircraft: (f["aircraft"] as! [Any]).map { aircraft($0, now: now) },
                                   places: places, groups: groups, now: now)
        w = step.watch
        var found = "none", doubt: Any = NSNull(), among: [String] = []
        switch step.found {
        case .none: break
        case .match(let h): found = "match"; among = [h]
        case .doubtful(let hs, let why): found = "doubtful"; among = hs; doubt = why.rawValue
        }
        emit(["t": "frame", "name": c["name"]!, "i": i, "found": found, "doubt": doubt, "among": among,
              "hex": orNull(w.matched?.hex), "state": (w.matched?.state ?? .waiting).rawValue,
              "estimate": orNull(step.estimate), "etaS": orNull(step.etaS), "pathShown": step.pathShown,
              "remove": step.remove, "raised": step.alerts.map { object($0) },
              "reached": (w.matched?.fired ?? []).map(\.moment.rawValue),
              "matched": w.matched.map { object($0) } ?? [String: Any](),
              "again": (try? JSONDecoder().decode(Watch.self, from: JSONEncoder().encode(w))) == w])
    }
}

// ---- search ----
func areas(_ list: [WatchSearch.Area]) -> [[Any]] { list.map { [$0.lat, $0.lon, $0.why] } }
for c in fx["search"] as! [[String: Any]] {
    let w = watch(c["watch"]!), now = c["now"] as! Int
    let win = WatchSearch.window(w)
    emit(["t": "search", "name": c["name"]!, "window": win.map { [$0.lowerBound, $0.upperBound] as Any } ?? NSNull(),
          "waiting": areas(WatchSearch.waiting(w, now: now)), "firstLook": areas(WatchSearch.firstLook(w, now: now))])
}

// ---- budget: the run the spec describes ----
for c in fx["budget"] as! [[String: Any]] {
    let radar = c["radar"] as! Bool, start = c["start"] as! Int, tick = c["tickS"] as! Int, hours = c["hours"] as! Int
    let watches = (c["watches"] as! [Any]).map(watch)
    var refusals = (c["refusals"] as? [[String: Any]] ?? []).sorted { ($0["at"] as! Int) < ($1["at"] as! Int) }
    var again = (c["lookAgain"] as? [[String: Any]] ?? []).sorted { ($0["at"] as! Int) < ($1["at"] as! Int) }
    let covered = Set(c["covered"] as? [String] ?? [])
    var forget = (c["forget"] as? [[String: Any]] ?? []).sorted { ($0["at"] as! Int) < ($1["at"] as! Int) }
    var b = WatchBudget(radar: radar, now: start, day: start / 86_400 + (c["dayAhead"] as? Int ?? 0), used: c["used"] as? Int ?? 0)
    let relaunch = c["relaunchEveryS"] as? Int
    var asks = 0, first = 0, perHour: [Int: Int] = [:], most = 0
    var sequence: [String] = [], allowed: [Bool] = []
    var now = start
    while now < start + hours * 3600 {
        // started again: made from the three numbers kept, and nothing else
        if let relaunch, now > start, (now - start) % relaunch == 0 {
            b = WatchBudget(radar: radar, now: now, day: b.day, used: b.used, last: b.last)
        }
        while let r = refusals.first, (r["at"] as! Int) <= now {
            b.refused((r["why"] as! String) == "quota" ? .quota : .busy, retryAfterS: r["retryAfterS"] as? Int, now: now)
            refusals.removeFirst()
        }
        while let a = again.first, (a["at"] as! Int) <= now {
            allowed.append(b.lookAgain(watches[a["watch"] as! Int].id, now: now))
            again.removeFirst()
        }
        while let f = forget.first, (f["at"] as! Int) <= now {
            b.forget(watches[f["watch"] as! Int].id)
            forget.removeFirst()
        }
        if let ask = b.next(watches, now: now, covered: { covered.contains($0.why) }) {
            asks += 1
            if ask.firstLook { first += 1 }
            perHour[(now - start) / 3600, default: 0] += 1
            sequence.append("\(watches.firstIndex { $0.id == ask.watch } ?? -1):\(ask.area.why)")
        }
        most = max(most, b.used)
        now += tick
    }
    emit(["t": "budget", "name": c["name"]!, "asks": asks, "firstLook": first, "perHourMax": perHour.values.max() ?? 0,
          "dayCap": WatchBudget.rates(radar: radar).dayCap, "mostInADay": most, "sequence": sequence, "lookAgain": allowed])
}

// ---- keys ----
func hmac(_ key: Data, _ message: Data) -> Data {
    Data(HMAC<SHA256>.authenticationCode(for: message, using: SymmetricKey(data: key)))
}
for (i, k) in ((fx["keys"] as! [String: Any])["cases"] as! [[String: Any]]).enumerated() {
    let moment = Watch.Moment(rawValue: k["moment"] as! String)!
    emit(["t": "key", "i": i, "key": WatchMatch.momentKey(secret: Data(base64Encoded: k["secret"] as! String)!, moment: moment,
                                                          hex: k["hex"] as! String, at: k["at"] as! Int, hmac: hmac)])
}
let zero = Data(count: 32), hour = 1_768_075_200
func some(_ m: Watch.Moment, _ hex: String, _ at: Int) -> String { WatchMatch.momentKey(secret: zero, moment: m, hex: hex, at: at, hmac: hmac) }
emit(["t": "keyrules", "capitals": some(.landed, "A00001", hour) == some(.landed, "a00001", hour + 9999),
      "hour": some(.near, "a00001", hour) == some(.near, "a00001", hour + 3599) && some(.near, "a00001", hour) != some(.near, "a00001", hour + 3600)])

// ---- an alert applied to the watch ----
for c in fx["apply"] as! [[String: Any]] {
    let given = watch(c["watch"]!)
    var w = given, applied: [Bool] = [], once = true
    for a in c["alerts"] as! [[String: Any]] {
        let d = a["alert"] as! [String: Any]
        let alert = WatchMatch.Alert(key: a["key"] as! String, watch: UUID(uuidString: d["id"] as! String)!,
                                     moment: Watch.Moment(rawValue: d["moment"] as! String)!, at: d["at"] as! Int, hex: d["hex"] as! String,
                                     reg: d["reg"] as? String, callsign: d["callsign"] as? String, certain: d["certain"] as? Bool,
                                     timeEstimated: d["timeEstimated"] as? Bool, etaS: d["etaS"] as? Int)
        let next = WatchMatch.applying(alert, to: w, hmac: hmac)
        applied.append(next != nil)
        if let next {
            w = next
            once = once && WatchMatch.applying(alert, to: w, hmac: hmac) == w
        }
    }
    var out: [String: Any] = ["t": "apply", "name": c["name"]!, "applied": applied, "once": once, "same": w == given,
                              "state": (w.matched?.state ?? .waiting).rawValue, "hex": orNull(w.matched?.hex),
                              "fired": (w.matched?.fired ?? []).map { object($0) }, "reached": (w.matched?.fired ?? []).map(\.moment.rawValue),
                              "matched": w.matched.map { object($0) } ?? [String: Any]()]
    out["then"] = ((c["expect"] as! [String: Any])["then"] as? [[String: Any]] ?? []).map { f -> [String: Any] in
        let now = f["now"] as! Int, p = f["places"] as? [String: Any] ?? [:]
        let s = WatchMatch.step(w, aircraft: (f["aircraft"] as? [Any] ?? []).map { aircraft($0, now: now) },
                                places: WatchPlaces(radar: p["radar"] as? [Double], me: p["me"] as? [Double]), groups: groups, now: now)
        w = s.watch
        return ["state": (w.matched?.state ?? .waiting).rawValue, "etaS": orNull(s.etaS), "estimate": orNull(s.estimate),
                "raised": s.alerts.map { object($0) }, "reached": (w.matched?.fired ?? []).map(\.moment.rawValue),
                "matched": w.matched.map { object($0) } ?? [String: Any]()]
    }
    emit(out)
}

// ---- numbers ----
func parsed(_ p: WatchFlightNumber.Parsed) -> [String: Any] {
    switch p {
    case .callsign(let c): return ["kind": "callsign", "callsign": c]
    case .airline(let iata, let number, let callsigns): return ["kind": "airline", "iata": iata, "number": number, "callsigns": callsigns]
    case .unknownAirline(let iata, let number): return ["kind": "unknown_airline", "iata": iata, "number": number]
    case .invalid: return ["kind": "invalid"]
    }
}
let numbers = fx["numbers"] as! [String: Any]
let table = numbers["table"] as! [String: [String]]
for (i, n) in (numbers["cases"] as! [[String: Any]]).enumerated() {
    let typed = n["typed"] as! String
    emit(["t": "number", "i": i, "got": parsed(WatchFlightNumber.parse(typed, iataToIcao: table)), "display": WatchFlightNumber.display(typed)])
}
let scheduled = fx["scheduled"] as! [String: Any]
let airlines = Set(scheduled["airlines"] as! [String])
for (i, s) in (scheduled["cases"] as! [[String: Any]]).enumerated() {
    emit(["t": "scheduled", "i": i, "got": WatchFlightNumber.isScheduledAirline(callsign: s["callsign"] as? String, airlines: airlines)])
}

// ---- the app's own airline table (read by the test as text) ----
let pairs = (extra["airlines"] as! [[String]]).map { (icao: $0[0], iata: $0[1]) }
let map = WatchAirlines.iataToIcao(pairs)
emit(["t": "airlines", "map": map, "scheduled": WatchAirlines.scheduled(pairs.map(\.icao)).sorted(),
      "real": parsed(WatchFlightNumber.parse(extra["realTyped"] as! String, iataToIcao: map))])

// ---- callsigns: the engine's form and the route lookup's ----
for cs in extra["callsigns"] as! [String] {
    emit(["t": "callsign", "cs": cs, "normal": WatchMatch.normalCallsign(cs), "route": orNull(RouteCallsign.normalized(cs)),
          "scheduled": WatchFlightNumber.isScheduledAirline(callsign: cs, airlines: airlines)])
}

// ---- geometry the map draws with ----
let rdu = [35.8776, -78.7875], qqa = [33.5, -84.5]
let line = WatchMatch.path(from: qqa, to: rdu)
emit(["t": "path", "points": line, "nm": WatchMatch.distanceNm(qqa, rdu), "bearing": WatchMatch.bearingDeg(qqa, rdu),
      "segment": WatchMatch.segmentDistanceNm(from: [35.0, -81.0], qqa, rdu),
      "out": WatchMatch.destination(from: qqa, bearing: 61.5, nm: 100)])

// ---- a flight's trail ----
func heard(_ at: Int, _ lat: Double = 35.123456) -> Watch.Heard {
    Watch.Heard(lat: lat, lon: -80.654321, altFt: at % 2 == 0 ? 31000 : nil, ground: false, gs: 450, track: 60, vrate: 0, callsign: nil, at: at, antenna: false)
}
var trail: [WatchTrail.Point] = []
for at in [0, 10, 44, 45, 80, 90, 135, 400, 445] { trail = WatchTrail.adding(heard(1_768_066_680 + at), to: trail) }
let back = WatchTrail.decode(WatchTrail.encode(trail))
var long: [WatchTrail.Point] = []
for i in 0...WatchTrail.trailMaxPoints { long = WatchTrail.adding(heard(1_768_066_680 + i * 60), to: long) }
emit(["t": "trail", "kept": trail.map { $0.at - 1_768_066_680 }, "runs": WatchTrail.runs(trail).map(\.count),
      "file": String(data: WatchTrail.encode(Array(trail.prefix(2))), encoding: .utf8) ?? "",
      "back": back.map { [$0.lat, $0.lon, orNull($0.altFt), $0.at] as [Any] },
      "long": long.count, "longFirst": long.prefix(3).map { ($0.at - 1_768_066_680) / 60 }, "longLast": (long.last?.at ?? 0) - 1_768_066_680,
      "junk": WatchTrail.decode(Data("not a trail".utf8)).count])
'''


def nm(p, q):
    la1, lo1, la2, lo2 = map(math.radians, (p[0], p[1], q[0], q[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * math.atan2(math.sqrt(h), math.sqrt(max(0.0, 1 - h))) * K["EARTH_NM"]


def near_time(a, b):
    return isinstance(a, int) and isinstance(b, int) and abs(a - b) <= K["TOL_S"]


def same_place(a, b):
    return (isinstance(a, list) and isinstance(b, list) and len(a) == len(b) == 2
            and all(isinstance(x, (int, float)) for x in a + b) and nm(a, b) <= K["TOL_NM"])


def same_fired(got, want):
    if len(got) != len(want):
        return False
    for g, w in zip(got, want):
        if set(g) != set(w) or not near_time(g["at"], w["at"]):
            return False
        if any(g[k] != w[k] for k in w if k not in ("at", "etaS")):
            return False
        if "etaS" in w and not near_time(g["etaS"], w["etaS"]):
            return False
    return True


def frame_wrong(got, want):
    """The first thing a frame got wrong, or None."""
    for key, value in want.items():
        g = got.get(key)
        if key == "estimate":
            ok = g is None if value is None else same_place(g, value)
        elif key == "etaS":
            ok = g is None if value is None else near_time(g, value)
        elif key == "raised":
            ok = same_fired(g or [], value)
        elif key == "matched":
            ok = True
            for k, v in value.items():
                h = (g or {}).get(k)
                if isinstance(v, int) and not isinstance(v, bool) and k != "visit":
                    ok = ok and near_time(h, v)
                else:
                    ok = ok and h == v
        else:
            ok = g == value
        if not ok:
            return "%s is %s, not %s" % (key, json.dumps(g)[:120], json.dumps(value)[:120])
    return None


if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(MAIN)
    # RouteCallsign, cut out of a file that cannot be compiled here (it names the relay)
    lookup = (IOS / "StratoScan/Networking/RouteLookupClient.swift").read_text()
    cut = block(lookup, "enum RouteCallsign {")
    check(bool(cut) and "static func normalized(_ callsign: String) -> String?" in cut, "RouteCallsign is cut from RouteLookupClient.swift")
    (work / "RouteCallsign.swift").write_text("import Foundation\n\n" + cut + "\n")
    airline_src = (IOS / "Shared/AirlineTable.swift").read_text()
    pairs = re.findall(r'"([A-Z]{3})": Airline\(name: "[^"]*", iata: "([A-Z0-9]{2})"', airline_src)
    check(len(pairs) >= 30 and len({i for i, _ in pairs}) == len(pairs), "the app's airline table is read: %d airlines" % len(pairs))
    first_icao, first_iata = pairs[0] if pairs else ("", "")
    CALLSIGNS = ["XXX123", "xxx123", " XXX123 ", "XXX0123", "XXX00012", "XXX000", "XXX0", "XXX12AB", "XXX012AB", "XXX1A", "XXX0A", "XXX00A", "XXX00AB",
                 "XXX1234", "XXX123A", "XXX12345", "XXX1A2B", "XXX", "XX123", "N12345", "N123AB", "", "XXX 123", "X1X123", "XXXX12"]
    # Text no aircraft sends, which the two engines must still read alike:
    # other scripts' digits, other spaces, marks joined to a digit, and a
    # sign that only compares equal to a letter.
    ODD = ["XXX\u0661\u0662\u0663", "XXX1\uff12", "XXX0\u00b2", "XXX00\u00b2", "XXX\u200b012", "XXX\u001f012", "XXX\u00a0012", "xxx\t0\r\n12 ",
           "XXX01\u0301", "XXX0\u0301", "XX\u212a0012", "XXX\u30000012", "\u00dfxx012", "XXX0012\u0131", "XX\u00c5012", "XXA\u030a012", " \t\r\n"]
    (work / "extra.json").write_text(json.dumps({"airlines": [list(p) for p in pairs], "realTyped": "%s 0123" % first_iata,
                                                 "callsigns": CALLSIGNS + ODD}))
    # An address in capital letters is the same address. The fixture keeps
    # to lower-case placeholders, so two of its cases are run again here
    # with their addresses in capitals, and must come out the same.
    UPPER = []
    for start in ("1. ", "32. "):
        c = next(c for c in fixture["cases"] if c["name"].startswith(start))
        f = dict(c["frames"][0], aircraft=[dict(a, hex=a["hex"].upper()) for a in c["frames"][0]["aircraft"]])
        UPPER.append(dict(c, name="in capital letters: " + c["name"], frames=[f]))
    check(len(UPPER) == 2 and all(a["hex"] != a["hex"].lower() for c in UPPER for a in c["frames"][0]["aircraft"]),
          "two cases are made again with their addresses in capital letters")
    ran_cases = fixture["cases"] + UPPER
    (work / "fixture.json").write_text(json.dumps(dict(fixture, cases=ran_cases)))
    sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift")]
    sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift"), str(work / "RouteCallsign.swift")]
    built = subprocess.run([swiftc, "-D", "DEBUG", *sources, str(work / "main.swift"), "-o", str(work / "run")],
                           capture_output=True, text=True)
    check(built.returncode == 0, "the engine compiles for the Mac with the record, the rules and the shared feed types"
          + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    rows = []
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(work / "fixture.json"), str(TABLE), str(work / "extra.json")], capture_output=True, text=True)
        check(ran.returncode == 0, "and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        for line in ran.stdout.splitlines():
            if line.startswith("{"):
                rows.append(json.loads(line))
            elif line.strip():
                check(False, "nothing else is printed: " + line[:120])
    if rows:
        # ---- cases ----
        got = {(r["name"], r["i"]): r for r in rows if r["t"] == "frame"}
        total = sum(len(c["frames"]) for c in ran_cases)
        check(len(got) == total, "every frame of every case ran (%d of %d)" % (len(got), total))
        for c in ran_cases:
            wrong = None
            for i, f in enumerate(c["frames"]):
                r = got.get((c["name"], i))
                if r is None:
                    wrong = "frame %d did not run" % (i + 1)
                elif not r["again"]:
                    wrong = "frame %d: the watch does not encode and decode to itself" % (i + 1)
                else:
                    w = frame_wrong(r, f.get("expect") or {})
                    wrong = w and "frame %d: %s" % (i + 1, w)
                if wrong:
                    break
            check(not wrong, "case %s%s" % (c["name"], " [%s]" % wrong if wrong else ""))

        # ---- search ----
        got = {r["name"]: r for r in rows if r["t"] == "search"}

        def same_areas(a, b):
            return len(a) == len(b) and all(x[2] == y[2] and nm(x, y) <= K["TOL_NM"] for x, y in zip(a, b))
        for c in fixture["search"]:
            r, e = got.get(c["name"]), c["expect"]
            ok = (bool(r) and (r["window"] is None if e["window"] is None
                               else r["window"] is not None and all(near_time(a, b) for a, b in zip(r["window"], e["window"])))
                  and same_areas(r["waiting"], e["waiting"]) and same_areas(r["firstLook"], e["firstLook"]))
            check(ok, "search: %s%s" % (c["name"], "" if ok else " [%s]" % json.dumps(r)[:200]))

        # ---- budget ----
        got = [r for r in rows if r["t"] == "budget"]
        for i, c in enumerate(fixture["budget"]):
            r, e = (got[i] if i < len(got) and got[i]["name"] == c["name"] else {}), c["expect"]
            # the run's first questions, as far as the case gives them
            ok = all((r.get(k) or [])[:len(e[k])] == e[k] if k == "sequence" else r.get(k) == e[k] for k in e)
            check(ok, "budget (%s): %s%s" % ("with a radar" if c["radar"] else "no radar", c["name"],
                                             "" if ok else " [%s, not %s]" % ({k: r.get(k) for k in e}, e)))
            check(r.get("mostInADay", 10 ** 9) <= e["dayCap"], "        and never more than the day's cap of %d" % e["dayCap"])
        check("init(radar: Bool, now: Int, day: Int? = nil, used: Int = 0, last: Int? = nil)" in block(wm, "struct WatchBudget"),
              "the budget is made again from a day, a count and the last question's time alone: nothing else of it need be kept (the privacy review, F8)")

        # ---- keys ----
        got = {r["i"]: r["key"] for r in rows if r["t"] == "key"}
        keys = fixture["keys"]["cases"]
        check(all(got.get(i) == k["expect"] for i, k in enumerate(keys)), "keys: the once-only key, for every case")
        check(len({k["expect"] for k in keys}) == len(keys), "keys: a moment, an aircraft, an hour and a secret each change it")
        r = next((r for r in rows if r["t"] == "keyrules"), {})
        check(r.get("capitals") is True and r.get("hour") is True, "keys: capitals and a flight's time change nothing, and near counts by the hour")

        # ---- an alert applied to the watch ----
        got = {r["name"]: r for r in rows if r["t"] == "apply"}
        for c in fixture["apply"]:
            r, e = got.get(c["name"]) or {}, c["expect"]
            wrong = [k for k in ("state", "hex", "fired", "reached") if k in e and r.get(k) != (e[k])]
            wrong += ["matched." + k for k, v in (e.get("matched") or {}).items() if k != "fired" and (r.get("matched") or {}).get(k) != v]
            if r.get("applied") != c["applied"]:
                wrong.append("applied")
            if not r.get("once"):
                wrong.append("twice is not once")
            if not any(c["applied"]) and not r.get("same"):
                wrong.append("an ignored alert changed the watch")
            then = r.get("then") or []
            for n, f in enumerate(e.get("then", [])):
                s = then[n] if n < len(then) else {}
                bad = [k for k in ("state", "estimate", "raised", "reached") if k in f and s.get(k, "missing") != f[k]]
                bad += ["matched." + k for k, v in (f.get("matched") or {}).items() if (s.get("matched") or {}).get(k) != v]
                if "etaS" in f and not (s.get("etaS") is None if f["etaS"] is None else near_time(s.get("etaS"), f["etaS"])):
                    bad.append("etaS")
                wrong += ["then, frame %d, %s" % (n + 1, k) for k in bad]
            check(not wrong, "apply: %s%s" % (c["name"], " [%s: %s]" % (", ".join(wrong), json.dumps(r)[:400]) if wrong else ""))

        # ---- numbers ----
        got = {r["i"]: r for r in rows if r["t"] == "number"}
        for i, n in enumerate(fixture["numbers"]["cases"]):
            r = got.get(i) or {}
            check(r.get("got") == n["expect"] and r.get("display") == n["display"],
                  "number %r: %s, shown %r" % (n["typed"], json.dumps(r.get("got")), r.get("display")))
        got = {r["i"]: r["got"] for r in rows if r["t"] == "scheduled"}
        for i, s in enumerate(fixture["scheduled"]["cases"]):
            check(got.get(i) is s["expect"], "scheduled airline %r: %s" % (s["callsign"], s["expect"]))

        # ---- the app's own airlines ----
        a = next((r for r in rows if r["t"] == "airlines"), {})
        left_out = {"EJA", "LXJ", "FDX", "UPS", "GTI", "ABX"}
        check(left_out <= {i for i, _ in pairs}, "the six operators left out are in the app's table")
        check(bool(a) and not left_out & set(a["scheduled"]) and not left_out & {i for v in a["map"].values() for i in v},
              "and none of them is in the map a typed number is read with, or among the airlines searched for")
        check(bool(a) and len(a["scheduled"]) == len(pairs) - 6 and all(len(v) == 1 for v in a["map"].values()),
              "the other %d are, and no code is held twice" % (len(pairs) - 6))
        check(bool(a) and a["real"] == {"kind": "airline", "iata": first_iata, "number": "123", "callsigns": [first_icao + "123"]},
              "a number typed with a real code is read through the app's table")

        # ---- callsigns ----
        got = {r["cs"]: r for r in rows if r["t"] == "callsign"}
        agree = [cs for cs in CALLSIGNS if got.get(cs, {}).get("route") is not None]
        check(len(agree) >= 10 and len(CALLSIGNS) - len(agree) >= 6, "RouteCallsign answers for some of the callsigns tried and not for others")
        bad = [cs for cs in agree if got[cs]["normal"] != got[cs]["route"]]
        check(not bad, "the engine's callsign form is RouteCallsign's wherever that gives one%s" % (": " + ", ".join(bad) if bad else ""))
        check(got.get("N12345", {}).get("normal") == "N12345" and got.get("XXX 123", {}).get("normal") == "XXX123"
              and got.get("xxx123", {}).get("normal") == "XXX123" and got.get("", {}).get("normal") == "",
              "and any other text is compared as it stands, upper case with no spaces: never nothing")
        # the radar's copy of the rules, on the same texts
        import importlib.util
        spec = importlib.util.spec_from_file_location("watchrules", ROOT / "deploy/watchrules.py")
        radar = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(radar)
        apart = [repr(cs) for cs in CALLSIGNS + ODD if got.get(cs, {}).get("normal") != radar.normal_callsign(cs)]
        check(len(got) == len(CALLSIGNS + ODD) and not apart,
              "the app's and the radar's copies give one normal form for every callsign tried, odd characters included%s"
              % (": " + ", ".join(apart[:4]) if apart else ""))
        apart = [repr(cs) for cs in CALLSIGNS + ODD
                 if got.get(cs, {}).get("scheduled") is not radar.is_scheduled_airline(cs, fixture["scheduled"]["airlines"])]
        check(not apart, "and one answer to whether each is a scheduled airline's flight%s" % (": " + ", ".join(apart[:4]) if apart else ""))
        # two of the odd texts are plain once in upper case with their plain spaces gone
        plain_after_all = {"xxx\t0\r\n12 ", "XXX0012\u0131"}
        check([cs for cs in ODD if got.get(cs, {}).get("scheduled")] == [cs for cs in ODD if cs in plain_after_all]
              and got.get("XXX123", {}).get("scheduled") is True,
              "no callsign with another script's digit, another space or a joined mark is a scheduled airline's flight")
        check(got.get("XXX0\u00b2", {}).get("normal") == "XXX0\u00b2" and got.get("XXX\u200b012", {}).get("normal") == "XXX\u200b012"
              and got.get("XXX01\u0301", {}).get("normal") == "XXX1\u0301" and got.get("xxx\t0\r\n12 ", {}).get("normal") == "XXX12",
              "only 0 to 9 are digits and only space, tab and the two line ends are spaces")

        # ---- geometry ----
        g = next((r for r in rows if r["t"] == "path"), {})
        pts = g.get("points") or []
        check(abs(g.get("nm", 0) - 316.011) < 0.01 and abs(g.get("bearing", 0) - 61.546) < 0.01, "QQA to RDU is 316.0 nm at 61.5 degrees")
        check(abs(g.get("segment", -1) - 0.2407) < 0.01, "QQB is a quarter of a mile off the line between them")
        check(len(pts) == 17 and pts[0] == [33.5, -84.5] and pts[-1] == [35.8776, -78.7875]
              and all(abs(nm(pts[i], pts[i + 1]) - 20) < 0.01 for i in range(15)),
              "the projected path is sampled every 20 nm, both ends included (%d points)" % len(pts))
        check(abs(nm([33.5, -84.5], g.get("out") or [0, 0]) - 100) < 0.01, "a point 100 nm out is 100 nm out")

        # ---- the trail ----
        t = next((r for r in rows if r["t"] == "trail"), {})
        check(t.get("kept") == [0, 45, 90, 135, 400, 445], "trail: a position is kept %d s or more after the last kept" % K["TRAIL_MIN_S"])
        check(t.get("runs") == [4, 2], "trail: a gap longer than %d s starts a new run" % K["TRAIL_GAP_S"])
        check(t.get("file") == '{"v":1,"points":[[35.1235,-80.6543,31000,1768066680],[35.1235,-80.6543,null,1768066725]]}',
              "trail: the file is {\"v\":1,\"points\":[[lat,lon,altFt,at],...]} to four decimals: %s" % t.get("file"))
        check(len(t.get("back") or []) == 6 and (t["back"][0] if t.get("back") else None) == [35.1235, -80.6543, 31000, 1768066680],
              "trail: and reads back")
        check(t.get("long", 0) <= K["TRAIL_MAX_POINTS"] and t.get("longFirst") == [0, 2, 4] and t.get("longLast") == K["TRAIL_MAX_POINTS"] * 60,
              "trail: past %d points the older half is thinned to every other one" % K["TRAIL_MAX_POINTS"])
        check(t.get("junk") == 0, "trail: a file that makes no sense is no trail")
    shutil.rmtree(work, ignore_errors=True)

print("app watch match checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
