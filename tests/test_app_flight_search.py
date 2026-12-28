#!/usr/bin/env python3
"""The pure half of flight lookups (docs/flight-lookups.md; design 4.2).

ios/StratoScan/Models/FlightSearch.swift reads what was typed or pasted
(a flight number, a route, or an aircraft's tail number or address, with both
offered when a text reads as a flight and an aircraft, #219),
makes the day chips, decodes the relay's answers, sorts several results into
legs, says the status and the times in words, keeps the same freshness table
as the relay, works out what to tell when the times change, and how long the
phone keeps its copy.

The first part reads the Swift: it imports Foundation alone, never names the
relay or the network, reads no clock and logs nothing.

Where swiftc is installed the second part compiles the real files for the Mac
(Watch.swift, WatchRules.swift and FlightSearch.swift, with NotableGroups.swift
and the shared Aircraft.swift and Geo.swift that the rules need) with a
main.swift of its own, and runs every list of tests/fixtures/flight-lookup.json:
answers, status and refusals (decoding), fresh, queries, pastes, words, times,
yourTime, shifts, rowDays, groups, changes and keep. It also checks the day
chips across a month's end and a leap day, `beyondReach`, "+1" and "-1",
`rowDay`, `keepSchedule` and `keepLookup` for every role (six days, no exception),
`refreshDue` and `nextCheck` for a schedule, for a lookup that found nothing
and for one that was too far ahead.

Nothing here asks a real service, and every flight, airline and airport is
made up.

Run: python3 tests/test_app_flight_search.py
"""
import json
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
SEARCH = MODELS / "FlightSearch.swift"
FIXTURE = ROOT / "tests/fixtures/flight-lookup.json"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


raw = SEARCH.read_text()
src = code(raw)
fixture = json.loads(FIXTURE.read_text())


def body_of_keep(text):
    """The two keep functions' bodies."""
    i = text.index("static func keepSchedule(")
    return text[i:text.index("static let weekdays")]

# ---- what the file may know ------------------------------------------------------------------
check(re.findall(r"^\s*import (\w+)", src, re.M) == ["Foundation"], "FlightSearch.swift imports Foundation alone")
for word in ("RelayClient", "URLSession", "URLRequest", "FlightLookupClient", "UserDefaults", "PushManager"):
    check(word not in raw, "it does not name %s: it is pure, and asks nobody" % word)
check(not re.search(r"\bDate\(\)|\bDate\.now\b|timeIntervalSinceNow|CFAbsoluteTimeGetCurrent|TimeZone\.current|Locale\.current", src),
      "it reads no clock, and neither the phone's zone nor its locale: they are passed in")
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", src), "it logs nothing")
check('static let timesSwitchKey = "stratoscan.flightTimes"' in src, "the Settings switch's key")
check("meetingIsUserRecord" not in src and "static let keepS = 6 * 86_400" in src and "onIt" not in body_of_keep(src),
      "every role keeps AeroDataBox's data six days from the relay's fetch: no \"own record\" exception")
check("static let refreshesADay = 12" in src, "a watch is refreshed at most 12 times in 24 hours")
check("reg" not in re.findall(r"struct Aircraft: Codable, Equatable \{([^}]*)\}", src, re.S)[0] if "struct Aircraft: Codable" in src else False,
      "a leg's aircraft has no registration")
check(fixture.get("madeUp") is True, "the fixture is marked made up")

# ---- the compiled checks ---------------------------------------------------------------------
MAIN = r'''
import Foundation

let args = CommandLine.arguments
let fx = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: args[1]))) as! [String: Any]
let dec = JSONDecoder()
let enc = JSONEncoder()
enc.outputFormatting = [.sortedKeys]

func data(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o, options: [.fragmentsAllowed]) }
func decode<T: Decodable>(_ t: T.Type, _ o: Any) -> T? { try? dec.decode(T.self, from: data(o)) }
func json<T: Encodable>(_ v: T) -> Any { try! JSONSerialization.jsonObject(with: enc.encode(v), options: [.fragmentsAllowed]) }
func out(_ o: [String: Any]) {
    print(String(data: try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), encoding: .utf8)!)
}
func list(_ k: String) -> [[String: Any]] { fx[k] as? [[String: Any]] ?? [] }
func int(_ v: Any?) -> Int? { (v as? NSNumber)?.intValue }

// answers, status and refusals: decoded and encoded again, nothing lost
for (i, c) in list("answers").enumerated() {
    let a = decode(FlightSearch.Answer.self, c["expect"]!)
    out(["list": "answers", "i": i, "ok": a != nil, "again": a.map { json($0) } ?? NSNull()])
}
for (i, c) in list("status").enumerated() {
    let a = decode(FlightSearch.StatusAnswer.self, c["expect"]!)
    out(["list": "status", "i": i, "ok": a != nil, "again": a.map { json($0) } ?? NSNull()])
}
for (i, c) in list("refusals").enumerated() {
    let a = decode(FlightSearch.Refusal.self, c["expect"]!)
    out(["list": "refusals", "i": i, "ok": a != nil, "again": a.map { json($0) } ?? NSNull()])
}

// fresh
for (i, c) in list("fresh").enumerated() {
    let v = FlightSearch.freshFor(dep: int(c["dep"]), arr: int(c["arr"]), status: c["status"] as! String,
                                  empty: c["empty"] as! Bool, now: int(c["now"])!)
    out(["list": "fresh", "i": i, "got": v.map { $0 as Any } ?? NSNull()])
}

// queries
let airlines = (fx["airlines"] as! [[String: String]]).map { FlightSearch.AirlineRef(iata: $0["iata"]!, icao: $0["icao"]!, name: $0["name"]!) }
let airports = fx["airports"] as! [String: [String]]
let names = fx["names"] as! [String: String]
func lookup(_ s: String) -> [String] { airports[s.uppercased()] ?? [] }
func kind(_ q: FlightSearch.Query) -> [String: Any] {
    switch q {
    case .empty: return ["kind": "empty"]
    case let .number(code, number, airline): return ["kind": "number", "code": code, "number": number, "airline": airline ?? NSNull()]
    case let .callsign(c): return ["kind": "callsign", "callsign": c]
    case let .bare(n): return ["kind": "bare", "number": n]
    case let .route(f, t): return ["kind": "route", "from": f, "to": t]
    case let .from(c): return ["kind": "from", "codes": c]
    case let .to(c): return ["kind": "to", "codes": c]
    case let .airportOnly(c): return ["kind": "airportOnly", "codes": c]
    case let .tail(t): return ["kind": "tail", "tail": t]
    case let .hex(h): return ["kind": "hex", "hex": h]
    case let .either(f, a): return ["kind": "either", "flight": kind(f), "aircraft": kind(a)]
    case .unreadable: return ["kind": "unreadable"]
    }
}
for (i, c) in list("queries").enumerated() {
    let q = FlightSearch.read(c["typed"] as! String, airlines: airlines, airports: lookup)
    out(["list": "queries", "i": i, "got": kind(q), "line": FlightSearch.understood(q, name: { names[$0] })])
}

// pastes
for (i, c) in list("pastes").enumerated() {
    let p = FlightSearch.fromPaste(c["text"] as! String, airlines: airlines, today: c["today"] as! String,
                                   locale: Locale(identifier: c["locale"] as! String))
    out(["list": "pastes", "i": i, "got": p.map { ["number": $0.number, "date": $0.date ?? NSNull()] as [String: Any] } ?? NSNull()])
}

// words, times, your time, shifts, row days
for (i, c) in list("words").enumerated() {
    let s = decode(Watch.Schedule.self, c["schedule"]!)!
    let w = FlightSearch.Words.status(s, now: int(c["now"])!)
    out(["list": "words", "i": i, "got": ["words": w.words, "symbol": w.symbol]])
}
func end(_ o: Any?) -> Watch.Schedule.End { decode(Watch.Schedule.End.self, o!)! }
for (i, c) in list("times").enumerated() {
    out(["list": "times", "i": i, "got": FlightSearch.Words.time(int(c["t"])!, end: end(c["end"]))])
}
for (i, c) in list("yourTime").enumerated() {
    let v = FlightSearch.Words.yourTime(int(c["t"])!, end: end(c["end"]), phone: TimeZone(identifier: c["phone"] as! String)!)
    out(["list": "yourTime", "i": i, "got": v ?? NSNull()])
}
for (i, c) in list("shifts").enumerated() {
    out(["list": "shifts", "i": i, "got": FlightSearch.Words.dayShift(int(c["t"])!, from: int(c["from"])!, end: end(c["end"]), start: end(c["start"]))])
}
for (i, c) in list("rowDays").enumerated() {
    out(["list": "rowDays", "i": i, "got": FlightSearch.Words.rowDay(int(c["t"])!, end: end(c["end"]), now: int(c["now"])!) ?? NSNull()])
}

// groups: indexes into the case's legs
for (i, c) in list("groups").enumerated() {
    let legs = (c["legs"] as! [Any]).map { decode(FlightSearch.Leg.self, $0)! }
    let g = FlightSearch.group(legs, chosenDate: c["chosenDate"] as! String)
    func idx(_ ls: [FlightSearch.Leg]) -> [Int] { ls.map { l in legs.firstIndex(of: l) ?? -1 } }
    out(["list": "groups", "i": i, "got": ["legs": idx(g.legs), "alsoLands": idx(g.alsoLands), "others": idx(g.others)]])
}

// changes
func change(_ c: FlightSearch.Change) -> [String: Any] {
    switch c {
    case let .delayed(n): return ["kind": "delayed", "min": n]
    case let .landsLate(n): return ["kind": "landsLate", "min": n]
    case let .gateChange(a, b): return ["kind": "gateChange", "from": a, "to": b]
    case .cancelled: return ["kind": "cancelled"]
    }
}
for (i, c) in list("changes").enumerated() {
    let old = c["old"].flatMap { $0 is NSNull ? nil : decode(Watch.Schedule.self, $0) }
    let new = decode(Watch.Schedule.self, c["new"]!)!
    let role = (c["role"] as? String).flatMap(Watch.Role.init(rawValue:))
    let alerts = c["alerts"] as? Bool
    let got = FlightSearch.changes(old: old, new: new, role: role, alerts: alerts, airborne: c["airborne"] as! Bool)
    let told = FlightSearch.told(new, after: got).told
    out(["list": "changes", "i": i, "got": got.map(change), "told": told.map { json($0) } ?? NSNull()])
}

// keep
func watch(role: Watch.Role?, date: String = "2026-01-10", schedule: Watch.Schedule? = nil, lookup: Watch.Lookup? = nil,
           created: Int = 1767000000) -> Watch {
    var w = WatchRules.make(target: Watch.Target(kind: .flight, number: "XX123", date: date, callsign: "XXX123"),
                            role: role, place: Watch.Place(kind: .open), moments: [.landed], now: created,
                            secret: { Data(repeating: 7, count: $0) })!
    w.schedule = schedule
    w.lookup = lookup
    return w
}
func plain(fetchedAt: Int, dep: Int = 1768050300, arr: Int = 1768054800, status: String = "scheduled") -> Watch.Schedule {
    Watch.Schedule(fetchedAt: fetchedAt, number: "XX 123", status: status,
                   from: .init(code: "QQA", tz: "America/New_York", sched: dep), to: .init(code: "RDU", tz: "America/New_York", sched: arr))
}
for (i, c) in list("keep").enumerated() {
    let role = (c["role"] as? String).flatMap(Watch.Role.init(rawValue:))
    let w = watch(role: role, schedule: plain(fetchedAt: int(c["fetchedAt"])!))
    out(["list": "keep", "i": i, "got": FlightSearch.keepSchedule(w, now: int(c["now"])!)])
}

// ---- extra: the design's own checks (8.2) ----
var x: [String: Any] = [:]
x["chipsMonthEnd"] = FlightSearch.dayChips(today: "2026-01-31").map { [$0.date, $0.label, $0.spoken] }
x["chipsLeap"] = FlightSearch.dayChips(today: "2028-02-28").map { $0.date }
x["chipsYearEnd"] = FlightSearch.dayChips(today: "2026-01-01", count: 3).map { $0.date }
x["chipsBad"] = FlightSearch.dayChips(today: "2026-02-30").count
x["reach"] = [FlightSearch.beyondReach(date: "2026-07-09", today: "2026-01-10", daysAhead: 180),
              FlightSearch.beyondReach(date: "2026-07-10", today: "2026-01-10", daysAhead: 180),
              FlightSearch.beyondReach(date: "2027-01-10", today: "2026-01-10", daysAhead: 180),
              FlightSearch.beyondReach(date: "2026-01-09", today: "2026-01-10", daysAhead: 180)]
let ny = Watch.Schedule.End(code: "QQA", tz: "America/New_York")
let lon = Watch.Schedule.End(code: "QQL", tz: "Europe/London")
// leaves 21:00 New York (02:00Z the 11th), lands 09:00 London the 11th: +1; and back the other way, -1
x["plusMinus"] = [FlightSearch.Words.dayShift(1768125600, from: 1768096800, end: lon, start: ny),
                  FlightSearch.Words.dayShift(1768028400, from: 1768014000,
                                              end: .init(code: "QQH", tz: "Pacific/Honolulu"), start: .init(code: "QQN", tz: "Pacific/Auckland"))]
x["yourSame"] = FlightSearch.Words.yourTime(1768055460, end: ny, phone: TimeZone(identifier: "America/Toronto")!) ?? "nil"
x["yourDiffers"] = FlightSearch.Words.yourTime(1768055460, end: ny, phone: TimeZone(identifier: "Asia/Tokyo")!) ?? "nil"
x["rowDay"] = [FlightSearch.Words.rowDay(1768050300, end: ny, now: 1768039500) ?? "nil",
               FlightSearch.Words.rowDay(1768050300 + 86400, end: ny, now: 1768039500) ?? "nil",
               FlightSearch.Words.rowDay(1768050300 + 7 * 86400, end: ny, now: 1768039500) ?? "nil"]
let T = 1768050300 - 2 * 86400
var keepRows: [[Any]] = []
for role in [Watch.Role.onIt, .meeting, .following, nil] {
    for now in [T + 6 * 86400, T + 6 * 86400 + 1, T + 30 * 86400] {
        let w = watch(role: role, schedule: plain(fetchedAt: T), lookup: Watch.Lookup(at: T, result: "empty"))
        keepRows.append([role?.rawValue ?? "none", now - T, FlightSearch.keepSchedule(w, now: now), FlightSearch.keepLookup(w, now: now)])
    }
}
x["keep"] = keepRows
x["keepNoSchedule"] = FlightSearch.keepSchedule(watch(role: .following), now: 1900000000) && FlightSearch.keepLookup(watch(role: .onIt), now: 1900000000)
x["keepBuilt"] = FlightSearch.keepSchedule(watch(role: .meeting, schedule: plain(fetchedAt: T)), now: T + 7 * 86400)

// refreshDue and nextCheck
let DEP = 1768050300
let added = watch(role: .onIt)
x["dueNoLookup"] = FlightSearch.refreshDue(added, now: DEP - 3 * 86400, daysAhead: 180)
x["dueNoLookupFar"] = FlightSearch.refreshDue(watch(role: .onIt, date: "2026-09-01"), now: DEP - 3 * 86400, daysAhead: 180)
let day10 = WatchRules.dayStart("2026-01-10")!
x["dueNoLookupEarly"] = [FlightSearch.refreshDue(added, now: day10 - 72 * 3600 - 1, daysAhead: 180),
                         FlightSearch.refreshDue(added, now: day10 - 72 * 3600, daysAhead: 180)]
let emptyFar = watch(role: .onIt, date: "2026-01-20", lookup: .init(at: 1768000000, result: "empty"))
x["emptyFar"] = [FlightSearch.refreshDue(emptyFar, now: 1768000000 + 24 * 3600 - 1, daysAhead: 180),
                 FlightSearch.refreshDue(emptyFar, now: 1768000000 + 24 * 3600, daysAhead: 180)]
x["emptyFarNext"] = FlightSearch.nextCheck(emptyFar, now: 1768000000) ?? -1
let emptyNear = watch(role: .onIt, date: "2026-01-10", lookup: .init(at: 1768000000, result: "empty"))
x["emptyNear"] = [FlightSearch.refreshDue(emptyNear, now: 1768000000 + 6 * 3600 - 1, daysAhead: 180),
                  FlightSearch.refreshDue(emptyNear, now: 1768000000 + 6 * 3600, daysAhead: 180)]
let odd = watch(role: .onIt, date: "2026-01-10", lookup: .init(at: 1768000000, result: "whatever"))
x["oddWord"] = [FlightSearch.refreshDue(odd, now: 1768000000 + 6 * 3600 - 1, daysAhead: 180),
                FlightSearch.refreshDue(odd, now: 1768000000 + 6 * 3600, daysAhead: 180)]
let far = watch(role: .onIt, date: "2026-09-01", lookup: .init(at: 1768000000, result: "far"))
x["far"] = [FlightSearch.refreshDue(far, now: 1768000000, daysAhead: 180),
            FlightSearch.refreshDue(far, now: WatchRules.dayStart("2026-03-05")!, daysAhead: 180),
            FlightSearch.refreshDue(far, now: WatchRules.dayStart("2026-03-04")! + 86399, daysAhead: 180),
            FlightSearch.refreshDue(far, now: WatchRules.dayStart("2026-09-01")! - 72 * 3600, daysAhead: 180)]
x["farNext"] = FlightSearch.nextCheck(far, now: 1768000000) ?? -1
// a schedule fetched a week ahead is next asked about 72 h before departure
let weekAhead = watch(role: .onIt, schedule: plain(fetchedAt: DEP - 7 * 86400))
x["sched"] = [FlightSearch.refreshDue(weekAhead, now: DEP - 3 * 86400 - 1, daysAhead: 180),
              FlightSearch.refreshDue(weekAhead, now: DEP - 3 * 86400, daysAhead: 180)]
x["schedNext"] = FlightSearch.nextCheck(weekAhead, now: DEP - 7 * 86400)! - (DEP - 7 * 86400)
// a copy fetched near the gate: 35 min after departure
let gate = watch(role: .onIt, schedule: plain(fetchedAt: DEP - 600))
x["gateNext"] = FlightSearch.nextCheck(gate, now: DEP - 600)! - (DEP - 600)
// final: nothing more to ask
let landed = watch(role: .onIt, schedule: plain(fetchedAt: DEP, status: "arrived"))
x["landed"] = [FlightSearch.refreshDue(landed, now: DEP + 3600, daysAhead: 180) ? 1 : 0, FlightSearch.nextCheck(landed, now: DEP) ?? -1]
var ended = watch(role: .onIt)
ended.matched = Watch.Matched(hex: "a00001", state: .landed, landedAt: DEP)
x["ended"] = FlightSearch.refreshDue(ended, now: DEP + 600, daysAhead: 180)
var aircraft = added
aircraft.target = Watch.Target(kind: .aircraft, hex: "a00001")
x["aircraft"] = FlightSearch.refreshDue(aircraft, now: DEP, daysAhead: 180)

// One flight's whole life by the table, asked whenever due (the app open all
// the time), from a search three days ahead (and from one long before): the
// calls on each UTC day, and in all. Every ask brings a new copy with the
// same times.
func calls(_ w0: Watch, from start: Int) -> [Int: Int] {
    var w = w0, t = start, out: [Int: Int] = [:]
    while t < start + 200 * 86400, let next = FlightSearch.nextCheck(w, now: t) {
        t = max(t + 1, next)
        guard FlightSearch.refreshDue(w, now: t, daysAhead: 180) else { break }
        out[t / 86400, default: 0] += 1
        w.schedule?.fetchedAt = t
    }
    return out
}
let D15 = day10 + 15 * 3600
func trip(_ dep: Int, _ hours: Int, searched: Int) -> [Int: Int] {
    calls(watch(role: .meeting, schedule: plain(fetchedAt: searched, dep: dep, arr: dep + hours * 3600)), from: searched)
}
let short = trip(D15, 2, searched: D15 - 3 * 86400)
let long = trip(D15, 5, searched: D15 - 3 * 86400)
let early = trip(D15, 2, searched: D15 - 90 * 86400)
let back = trip(D15 + 4 * 3600, 2, searched: D15 - 3 * 86400)
x["tripShort"] = [short.values.reduce(0, +), short.values.max() ?? 0]
x["tripLong"] = [long.values.reduce(0, +), long.values.max() ?? 0]
x["tripEarly"] = [early.values.reduce(0, +), early.values.max() ?? 0]
x["tripBoth"] = short.merging(back, uniquingKeysWith: +).values.max() ?? 0

// schedule(from:answer:shown:): what the watch keeps of a leg
let a0 = decode(FlightSearch.Answer.self, list("answers")[0]["expect"]!)!
let kept = FlightSearch.schedule(from: a0.legs![0], answer: a0, shown: .init(delayMin: 16, gate: "C19"))
x["kept"] = json(kept)
// a leg from an earlier relay that still names an aircraft's address: never kept
let oldLeg = try! JSONDecoder().decode(FlightSearch.Leg.self, from: Data(String(data: try! JSONEncoder().encode(a0.legs![0]), encoding: .utf8)!
    .replacingOccurrences(of: "\"model\":\"Example 320\"", with: "\"model\":\"Example 320\",\"hex\":\"a00001\"").utf8))
x["keptHex"] = String(data: try! JSONEncoder().encode(FlightSearch.schedule(from: oldLeg, answer: a0, shown: nil)), encoding: .utf8)!.contains("a00001")
// a stale old copy with a duplicate leg is shown once
x["dedupe"] = FlightSearch.dedupe(a0.legs! + a0.legs!).count
x["groupEmpty"] = FlightSearch.group([], chosenDate: "2026-01-10") == FlightSearch.Grouped(legs: [], alsoLands: [], others: [])
out(["list": "extra", "x": x])
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(MAIN)
    sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "FlightSearch.swift")]
    sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift")]
    built = subprocess.run([swiftc, *sources, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "FlightSearch compiles for the Mac with the record and the rules"
          + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    rows = []
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(FIXTURE)], capture_output=True, text=True)
        check(ran.returncode == 0, "and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        rows = [json.loads(line) for line in ran.stdout.splitlines() if line.startswith("{")]
    shutil.rmtree(work, ignore_errors=True)

    got = {}
    for r in rows:
        got.setdefault(r["list"], []).append(r)

    def drop_none(o):
        if isinstance(o, dict):
            return {k: drop_none(v) for k, v in o.items() if v is not None}
        if isinstance(o, list):
            return [drop_none(v) for v in o]
        return o

    def rows_of(name):
        want = fixture.get(name, [])
        have = got.get(name, [])
        check(len(have) == len(want) and len(want) > 0, "%s: all %d cases ran" % (name, len(want)))
        return zip(want, have)

    for name in ("answers", "status", "refusals"):
        for c, r in rows_of(name):
            check(r["ok"] and r["again"] == drop_none(c["expect"]),
                  "%s decodes, nothing lost: %s" % (name, c["name"]) + ("" if r["ok"] and r["again"] == drop_none(c["expect"]) else
                                                                      " (got %s)" % json.dumps(r["again"])[:400]))
    for c, r in rows_of("fresh"):
        check(r["got"] == c["expect"], "fresh: %s is %s (got %s)" % (c["name"], c["expect"], r["got"]))
    for c, r in rows_of("queries"):
        want = drop_none(c["expect"])
        have = drop_none(r["got"])
        check(have == want and r["line"] == c["line"],
              "read %r: %s, %r" % (c["typed"], want, c["line"]) + ("" if have == want and r["line"] == c["line"] else
                                                                  " (got %s, %r)" % (have, r["line"])))
    for c, r in rows_of("pastes"):
        check(r["got"] == c["expect"], "paste %r gives %s (got %s)" % (c["text"], c["expect"], r["got"]))
    for c, r in rows_of("words"):
        check(r["got"] == c["expect"], "words: %s is %s (got %s)" % (c["name"], c["expect"], r["got"]))
    for name in ("times", "yourTime", "shifts", "rowDays"):
        for c, r in rows_of(name):
            check(r["got"] == c["expect"], "%s at %s: %r (got %r)" % (name, c["t"], c["expect"], r["got"]))
    for c, r in rows_of("groups"):
        check(r["got"] == c["expect"], "groups: %s (got %s)" % (c["name"], r["got"]))
    for c, r in rows_of("changes"):
        ok = r["got"] == c["expect"] and r["told"] == c["told"]
        check(ok, "changes: %s" % c["name"] + ("" if ok else " (got %s, told %s)" % (r["got"], r["told"])))
    for c, r in rows_of("keep"):
        check(r["got"] == c["expect"], "keep: %s (got %s)" % (c["name"], r["got"]))

    x = (got.get("extra") or [{}])[0].get("x", {})
    check(x.get("chipsMonthEnd") == [
        ["2026-01-30", "Yesterday", "Yesterday, Friday 30 January"], ["2026-01-31", "Today", "Today, Saturday 31 January"],
        ["2026-02-01", "Tomorrow", "Tomorrow, Sunday 1 February"], ["2026-02-02", "Mon 2 Feb", "Monday 2 February"],
        ["2026-02-03", "Tue 3 Feb", "Tuesday 3 February"], ["2026-02-04", "Wed 4 Feb", "Wednesday 4 February"],
        ["2026-02-05", "Thu 5 Feb", "Thursday 5 February"]],
        "day chips across a month's end, with their words and spoken dates: %s" % x.get("chipsMonthEnd"))
    check(x.get("chipsLeap") == ["2028-02-27", "2028-02-28", "2028-02-29", "2028-03-01", "2028-03-02", "2028-03-03", "2028-03-04"],
          "day chips across a leap day")
    check(x.get("chipsYearEnd") == ["2025-12-31", "2026-01-01", "2026-01-02"] and x.get("chipsBad") == 0,
          "yesterday across a year's end; no chips for a day that is not one")
    check(x.get("reach") == [False, True, True, False], "beyond reach: 180 days ahead is within, 181 is not, the past is never (%s)" % x.get("reach"))
    check(x.get("plusMinus") == [1, -1], "+1 for a landing the next local day, -1 across the date line back (%s)" % x.get("plusMinus"))
    check(x.get("yourSame") == "nil" and x.get("yourDiffers") == "11:31 pm your time",
          "your time only when the zones differ, with the weekday when the day does (%s, %s)" % (x.get("yourSame"), x.get("yourDiffers")))
    check(x.get("rowDay") == ["nil", "Tomorrow", "Sat 17 Jan"], "the row's day: nothing today, Tomorrow, then the date (%s)" % x.get("rowDay"))
    want_keep = []
    for role in ("on_it", "meeting", "following", "none"):
        for age in (6 * 86400, 6 * 86400 + 1, 30 * 86400):
            kept = age <= 6 * 86400
            want_keep.append([role, age, kept, kept])
    check(x.get("keep") == want_keep,
          "keepSchedule and keepLookup: six days from the relay's fetch for every role, 'I'm on it' and 'I'm meeting it' too (%s)" % x.get("keep"))
    check(x.get("keepNoSchedule") is True and x.get("keepBuilt") is False,
          "nothing to drop without a schedule; a meeting copy goes after six days")
    check(x.get("dueNoLookup") is True and x.get("dueNoLookupFar") is False,
          "a flight added without checking gets a first lookup, unless its day is beyond reach")
    check(x.get("dueNoLookupEarly") == [False, True],
          "a flight with no copy is first asked about 72 h before 00:00 UTC of its date, not sooner (%s)" % x.get("dueNoLookupEarly"))
    check(x.get("emptyFar") == [False, True] and x.get("emptyFarNext") == 1768000000 + 24 * 3600,
          "nothing that day, more than 2 days away: asked again after 24 h (%s)" % x.get("emptyFar"))
    check(x.get("emptyNear") == [False, True] and x.get("oddWord") == [False, True],
          "nothing that day, nearer: after 6 h; a word from a later build reads as empty")
    check(x.get("far") == [False, False, False, True] and x.get("farNext") == -1,
          "too far ahead: asked again only once the day is within reach and three days away (%s)" % x.get("far"))
    check(x.get("sched") == [False, True] and x.get("schedNext") == 4 * 86400 and x.get("gateNext") == 2700,
          "a schedule is asked again by the table, from the relay's fetch (%s, %s, %s)" % (x.get("sched"), x.get("schedNext"), x.get("gateNext")))
    # The free plan: the relay's least day line, in calls of a find.
    relay = (ROOT / "relay/src/flights.js").read_text()
    floor = int(re.search(r"paceFloor: (\d+)", relay).group(1))
    per_find = int(re.search(r"UNITS = Object\.freeze\(\{ find: (\d+)", relay).group(1))
    day_calls = floor // per_find
    for key in ("tripShort", "tripLong", "tripEarly"):
        total, busiest = x.get(key) or [99, 99]
        check(total <= 15 and busiest <= 10,
              "%s: one flight's whole life is %s calls, %s on its busiest UTC day (at most 15, and 10)" % (key, total, busiest))
    check((x.get("tripBoth") or 99) <= day_calls,
          "two flights on one UTC day (a return trip) fit the relay's least day line: %s calls of %s" % (x.get("tripBoth"), day_calls))
    check(x.get("landed") == [0, -1] and x.get("ended") is False and x.get("aircraft") is False,
          "nothing is asked for a landed flight, an ended watch or an aircraft")
    kept = x.get("kept") or {}
    check(kept.get("fetchedAt") == 1768023000 and "plannedHex" not in kept and kept.get("number") == "XX 123"
          and kept.get("callsign") == "XXX123" and kept.get("airline") == "Example Air" and kept.get("status") == "boarding"
          and kept.get("model") == "Example 320" and kept.get("told") == {"delayMin": 16, "gate": "C19"}
          and kept.get("from", {}).get("code") == "QQA" and kept.get("to", {}).get("belt") == "9"
          and "reg" not in json.dumps(kept) and "lat" not in kept.get("from", {}),
          "a watch keeps the leg's times from the relay's fetch and what the card showed: never an aircraft's address")
    check(x.get("keptHex") is False, "an address in an old answer is never kept: nothing of a lookup picks an aircraft")
    check(x.get("dedupe") == 2 and x.get("groupEmpty") is True, "an old copy cannot show one flight twice; no legs, no groups")

print("all passed" if fails == 0 else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
