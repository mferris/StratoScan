#!/usr/bin/env python3
"""The app's flight lookup client (docs/flight-lookups.md; design 3.8, 4.6).

ios/StratoScan/Networking/FlightLookupClient.swift asks the relay's POST
/v1/flights, the relay's four questions, and remembers whether this phone may
look up flights. Search is offered (`available`) only with the Settings
switch on, a radar paired, not in the demo, and a remembered enabled status;
otherwise "Add a flight" is the form with the route from VRS, as before.

The first part reads the Swift: it goes through RelayClient.flights (a
signed POST to /v1/flights with a 12 s timeout), builds no request of its
own, logs nothing, and remembers one word and the reach, never a flight.

Where swiftc is installed the second part compiles the client for the Mac
with the real FlightSearch.swift and the record, beside stand-ins for the
relay client and the demo switch, and drives it with a relay of the test's
own and a clock of its own: the bodies it sends; the status asked at most
every 600 s and remembered across launches as a word; Retry-After, `resets`
and `resumes` honoured; 403 not_enabled giving `.notEnabled`; answers kept
for a minute; and `available` needing all four things.

Nothing here asks a real service, and every flight and airport is made up.

Run: python3 tests/test_app_flight_client.py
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
CLIENT = IOS / "StratoScan/Networking/FlightLookupClient.swift"
RELAY = IOS / "StratoScan/Pairing/RelayClient.swift"
FIXTURE = ROOT / "tests/fixtures/flight-lookup.json"
EIGHT = {"ask", "number", "date", "by", "from", "to", "part", "for"}
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def body(text, start):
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


raw = CLIENT.read_text()
src = code(raw)
relay = code(RELAY.read_text())

# ---- what the file may know ------------------------------------------------------------------
check(re.findall(r"^\s*import (\w+)", src, re.M) == ["Foundation"], "the client imports Foundation alone")
check("@MainActor\nfinal class FlightLookupClient: ObservableObject" in src, "it is a main-actor ObservableObject")
check("RelayClient().flights($0)" in src and src.count("RelayClient") == 1,
      "it asks the relay only through RelayClient.flights")
for word in ("URLSession", "URLRequest", "aerodatabox", "rapidapi", "ADB_API_KEY", "X-RapidAPI"):
    check(word.lower() not in src.lower(), "it does not name %s: the phone never talks to the flight service" % word)
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", src), "it logs nothing")
fl = body(relay, "func flights(_ body: [String: Any]) async")
check('let path = "/v1/flights"' in fl and 'req.httpMethod = "POST"' in fl and "req.timeoutInterval = 12" in fl
      and "RelayIdentity.headers(method: \"POST\", path: path, body: data)" in fl and ".reloadIgnoringLocalCacheData" in fl,
      "RelayClient.flights is a signed POST to /v1/flights, 12 s, uncached")
m = re.search(r"static let bodyKeys: Set<String> = \[([^\]]*)\]", src)
check(m is not None and set(re.findall(r'"(\w+)"', m.group(1))) == EIGHT,
      "the body may hold only the eight keys of the contract")
check("question.filter { Self.bodyKeys.contains($0.key) }" in src, "and every body is cut to them before it is sent")
for word in ("lat", "lon", "note", "role", "secret", "watch.id", "position"):
    check(not re.search(r'"%s"\s*:' % re.escape(word), src), "no body carries %s" % word)
check('static let statusKey = "stratoscan.flightStatus"' in src and "static let statusEveryS = 600" in src,
      "the status is remembered under stratoscan.flightStatus and asked at most every 600 s")
sets = re.findall(r"defaults\.set\(([^,]+), forKey: ([^)]+)\)", src)
check(sets == [("kept", "Self.statusKey")] and 'var kept: [String: Any] = ["word": word]' in src
      and 'kept["daysAhead"] = days' in src,
      "the preferences get one word and the reach, and nothing else: %s" % sets)
check("FlightSearch.timesSwitchKey" in src and "as? Bool ?? true" in src, "it reads the Settings switch, on when never set")
check("var switchOn: Bool { FlightSearch.looksUpTimes && (" in src and "guard switchOn" in body(src, "func refreshStatus(")
      and "static let looksUpTimes = false" in (MODELS / "FlightSearch.swift").read_text(), "and with the app's own switch off, as it is, asks nobody")
avail = body(src, "var available: Bool")
check("switchOn" in avail and "hasRadar" in avail and "isDemo()" in avail and "case .enabled = status" in avail,
      "available needs the switch, a radar, no demo and an enabled status")
check("DemoFeed.isOn" in src, "the demo is the app's own switch")

# ---- the compiled checks ---------------------------------------------------------------------
STUBS = r'''
import Foundation

struct RelayClient {
    func flights(_ body: [String: Any]) async -> (status: Int, data: Data, retryAfter: String?) { (0, Data(), nil) }
}

enum DemoFeed { static var isOn = false }
'''

MAIN = r'''
import Foundation

let fx = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) as! [String: Any]
func list(_ k: String) -> [[String: Any]] { fx[k] as? [[String: Any]] ?? [] }
func data(_ o: Any) -> Data { try! JSONSerialization.data(withJSONObject: o) }

var results: [String: Any] = [:]
var bodies: [[String: Any]] = []
var replies: [(Int, Data, String?)] = []
var now = 1768000000
var demo = false

func reply(_ status: Int, _ o: Any?, _ retry: String? = nil) { replies.append((status, o.map(data) ?? Data(), retry)) }
func fresh(_ name: String) -> UserDefaults {
    let d = UserDefaults(suiteName: "flight-client-test-" + name)!
    d.removePersistentDomain(forName: "flight-client-test-" + name)
    return d
}
@MainActor func client(_ d: UserDefaults) -> FlightLookupClient {
    FlightLookupClient(defaults: d, send: { b in
        bodies.append(b)
        if replies.isEmpty { return (0, Data(), nil) }
        let r = replies.removeFirst()
        return (status: r.0, data: r.1, retryAfter: r.2)
    }, clock: { now }, isDemo: { demo })
}
func word(_ o: FlightLookupClient.Outcome) -> String {
    switch o {
    case .answer(let a): return "answer:" + a.ask
    case let .refused(reason, words, retry, resets, resumes):
        return "refused:\(reason):\(words):\(retry.map(String.init) ?? "-"):\(resets.map(String.init) ?? "-"):\(resumes ?? "-")"
    case .notEnabled: return "notEnabled"
    case .noAnswer: return "noAnswer"
    }
}
func st(_ s: FlightLookupClient.Status) -> String {
    switch s {
    case .unknown: return "unknown"
    case let .enabled(route, near, days): return "enabled:\(route):\(near):\(days)"
    case .unavailable(let w): return "unavailable:" + w
    case .notEnabled: return "notEnabled"
    }
}
let statusOn = list("status")[0]["expect"]!
let statusNoRoute = list("status")[1]["expect"]!
let statusNear = list("status")[2]["expect"]!
let findAnswer = list("answers")[0]["expect"]!
let refusals = Dictionary(uniqueKeysWithValues: list("refusals").map { (($0["expect"] as! [String: Any])["reason"] as! String, $0) })
func refusal(_ reason: String) -> (Int, Any, String?) {
    let r = refusals[reason]!
    return (r["status"] as! Int, r["expect"]!, (r["retryAfter"] as? Int).map(String.init))
}

@MainActor func run() async {
    // available: nothing without an enabled status, a radar, the switch, and no demo
    var d = fresh("a")
    var c = client(d)
    results["startUnknown"] = st(c.status)
    results["unknownNotAvailable"] = c.available
    await c.refreshStatus()
    results["noRadarAsksNothing"] = bodies.count
    c.hasRadar = true
    reply(200, statusOn)
    await c.refreshStatus()
    results["statusBody"] = bodies.last ?? [:]
    results["enabled"] = st(c.status)
    results["available"] = c.available
    c.hasRadar = false
    results["noRadar"] = c.available
    c.hasRadar = true
    demo = true
    results["demo"] = c.available
    demo = false
    d.set(false, forKey: FlightSearch.timesSwitchKey)
    results["switchOff"] = c.available
    let before = bodies.count
    results["switchOffFind"] = word(await c.find(number: "XX 123", date: "2026-01-10", by: "number", forWatch: false))
    await c.refreshStatus(force: true)
    results["switchOffSent"] = bodies.count - before
    d.set(true, forKey: FlightSearch.timesSwitchKey)
    results["switchOn"] = c.available

    // the status: at most every 600 s, unless forced; remembered as a word and the reach
    var n = bodies.count
    now += 599
    await c.refreshStatus()
    results["within600"] = bodies.count - n
    now += 1
    reply(200, statusNoRoute)
    await c.refreshStatus()
    results["after600"] = bodies.count - n
    results["routePaused"] = st(c.status)
    n = bodies.count
    reply(200, statusNear)
    await c.refreshStatus(force: true)
    results["forced"] = bodies.count - n
    results["near"] = st(c.status)
    results["kept"] = d.dictionary(forKey: FlightLookupClient.statusKey) ?? [:]
    let again = client(d)
    again.hasRadar = true
    results["relaunch"] = st(again.status)
    results["relaunchAvailable"] = again.available
    reply(200, statusOn)
    await c.refreshStatus(force: true)

    // the bodies: only the contract's keys, numbers as one word
    n = bodies.count
    reply(200, findAnswer)
    results["find"] = word(await c.find(number: "xx 0123", date: "2026-01-10", by: "number", forWatch: false))
    results["findBody"] = bodies.last ?? [:]
    results["findCached"] = word(await c.find(number: "XX0123", date: "2026-01-10", by: "number", forWatch: false))
    results["findCachedSent"] = bodies.count - n
    now += 61
    reply(200, findAnswer)
    _ = await c.find(number: "XX0123", date: "2026-01-10", by: "number", forWatch: false)
    results["findAfterMinute"] = bodies.count - n
    reply(200, findAnswer)
    _ = await c.find(number: "XX123", date: "2026-01-10", by: "number", forWatch: true)
    results["watchBody"] = bodies.last ?? [:]
    reply(200, ["source": NSNull(), "ask": "days", "fetched": 1768023000, "stale": false, "days": ["2026-01-09"]] as [String: Any])
    results["days"] = word(await c.days(number: "XX 123", date: "2026-01-10"))
    results["daysBody"] = bodies.last ?? [:]
    reply(200, ["ask": "route", "fetched": 1768023000, "stale": false, "part": "rest", "flights": []] as [String: Any])
    _ = await c.route(from: "rdu", to: "qqa", date: "2026-01-10", part: "rest")
    results["restBody"] = bodies.last ?? [:]
    reply(200, ["ask": "route", "fetched": 1768023000, "stale": false, "part": "early", "flights": []] as [String: Any])
    _ = await c.route(from: "RDU", to: "QQA", date: "2026-01-10", part: "early")
    results["earlyBody"] = bodies.last ?? [:]
    reply(200, ["nonsense": true])
    results["garbage"] = word(await c.find(number: "XX9", date: "2026-01-10", by: "number", forWatch: false))
    results["nothing"] = word(await c.find(number: "XX8", date: "2026-01-10", by: "number", forWatch: false))

    // busy: Retry-After held, the refusal given again without asking
    reply(503, ["error": "The flight service didn't answer.", "reason": "busy"], "30")
    results["busy"] = word(await c.find(number: "XX7", date: "2026-01-10", by: "number", forWatch: false))
    n = bodies.count
    now += 10
    results["busyHeld"] = word(await c.find(number: "XX6", date: "2026-01-10", by: "number", forWatch: false))
    results["busyHeldSent"] = bodies.count - n
    now += 20
    reply(200, findAnswer)
    results["busyOver"] = word(await c.find(number: "XX6", date: "2026-01-10", by: "number", forWatch: false))

    // route paused (quota on a route): route held, number search not
    reply(503, ["error": "Flight lookups are paused for now.", "reason": "quota", "resumes": "2026-01-18"], "3600")
    results["routeQuota"] = word(await c.route(from: "RDU", to: "QQB", date: nil, part: "rest"))
    results["routeQuotaStatus"] = st(c.status)
    n = bodies.count
    results["routeHeld"] = word(await c.route(from: "RDU", to: "QQC", date: nil, part: "rest"))
    reply(200, findAnswer)
    results["findNotHeld"] = word(await c.find(number: "XX5", date: "2026-01-10", by: "number", forWatch: false))
    results["routeHeldSent"] = bodies.count - n
    now += 3600
    reply(200, statusOn)
    await c.refreshStatus(force: true)

    // the phone's day: held until resets
    let (s1, b1, r1) = refusal("phone_day")
    let resets = (b1 as! [String: Any])["resets"] as! Int
    now = resets - 18000
    reply(s1, b1, r1)
    results["phoneDay"] = word(await c.find(number: "XX4", date: "2026-01-10", by: "number", forWatch: false))
    n = bodies.count
    now = resets - 1
    results["phoneDayHeld"] = word(await c.find(number: "XX4", date: "2026-01-10", by: "number", forWatch: false))
    results["phoneDayHeldSent"] = bodies.count - n
    now = resets
    reply(200, findAnswer)
    results["phoneDayOver"] = word(await c.find(number: "XX4", date: "2026-01-10", by: "number", forWatch: false))

    // paused for everything: resumes passed on, held for Retry-After
    let (s2, b2, r2) = refusal("quota")
    reply(s2, b2, r2)
    results["quota"] = word(await c.find(number: "XX3", date: "2026-01-10", by: "number", forWatch: false))
    n = bodies.count
    results["quotaDays"] = word(await c.days(number: "XX3", date: "2026-01-10"))
    results["quotaSent"] = bodies.count - n
    now += 3600

    // too far ahead: no wait, and the reach is taken
    let (s3, b3, r3) = refusal("out_of_range")
    reply(s3, b3, r3)
    results["outOfRange"] = word(await c.find(number: "XX2", date: "2027-01-10", by: "number", forWatch: false))
    results["nearOnlyStatus"] = st(c.status)
    reply(503, ["error": "Flight lookups are limited to today and tomorrow for now.", "reason": "near_only", "resumes": "2026-01-18"], "3600")
    results["nearOnly"] = word(await c.find(number: "XX1", date: "2026-02-10", by: "number", forWatch: false))
    results["nearOnlyAfter"] = st(c.status)
    reply(200, findAnswer)
    results["nearOnlyNotHeld"] = word(await c.find(number: "XX1", date: "2026-01-10", by: "number", forWatch: false))

    // not switched on: .notEnabled, remembered, and nothing more is asked
    let (s4, b4, r4) = refusal("not_enabled")
    reply(s4, b4, r4)
    results["notEnabled"] = word(await c.find(number: "XX10", date: "2026-01-10", by: "number", forWatch: true))
    results["notEnabledStatus"] = st(c.status)
    results["notEnabledAvailable"] = c.available
    n = bodies.count
    results["notEnabledAgain"] = word(await c.find(number: "XX10", date: "2026-01-10", by: "number", forWatch: true))
    results["notEnabledSent"] = bodies.count - n
    results["notEnabledKept"] = d.dictionary(forKey: FlightLookupClient.statusKey) ?? [:]
    c.forget()
    results["forgotten"] = st(c.status)
    results["forgottenKept"] = d.object(forKey: FlightLookupClient.statusKey) == nil

    // no key on the relay: unavailable, and the status asks wait for Retry-After even when forced
    d = fresh("b")
    c = client(d)
    c.hasRadar = true
    let (s5, b5, r5) = refusal("unconfigured")
    reply(s5, b5, r5)
    await c.refreshStatus()
    results["unconfigured"] = st(c.status)
    results["unconfiguredAvailable"] = c.available
    n = bodies.count
    now += 3599
    await c.refreshStatus(force: true)
    results["unconfiguredHeld"] = bodies.count - n
    now += 1
    reply(200, statusOn)
    await c.refreshStatus(force: true)
    results["unconfiguredOver"] = st(c.status)
    results["unconfiguredKept"] = client(fresh("c")).available

    results["allBodies"] = bodies
    print(String(data: try! JSONSerialization.data(withJSONObject: results, options: [.sortedKeys]), encoding: .utf8)!)
}

await run()
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "Stubs.swift").write_text(STUBS)
    (work / "main.swift").write_text(MAIN)
    sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift")]
    # the client as it is with flight times on
    (work / "FlightSearch.swift").write_text((MODELS / "FlightSearch.swift").read_text().replace("looksUpTimes = false", "looksUpTimes = true"))
    sources.append(str(work / "FlightSearch.swift"))
    sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift"), str(CLIENT), str(work / "Stubs.swift")]
    built = subprocess.run([swiftc, "-swift-version", "5", *sources, str(work / "main.swift"), "-o", str(work / "run")],
                           capture_output=True, text=True)
    check(built.returncode == 0, "the client compiles for the Mac with the record, the rules and FlightSearch"
          + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    warned = [l for l in built.stderr.splitlines() if "FlightLookupClient.swift" in l and "warning" in l]
    check(not warned, "with no warnings in the client" + ("" if not warned else ": " + " | ".join(warned[:5])))
    r = {}
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(FIXTURE)], capture_output=True, text=True)
        check(ran.returncode == 0, "and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        line = next((l for l in ran.stdout.splitlines() if l.startswith("{")), "{}")
        r = json.loads(line)
    shutil.rmtree(work, ignore_errors=True)

    check(r.get("startUnknown") == "unknown" and r.get("unknownNotAvailable") is False,
          "a phone never answered has no search: the form opens, as before")
    check(r.get("noRadarAsksNothing") == 0, "with no radar paired the status is not even asked")
    check(r.get("statusBody") == {"ask": "status"}, "the status ask is {ask: status}")
    check(r.get("enabled") == "enabled:true:false:180" and r.get("available") is True, "an enabled status offers search")
    check(r.get("noRadar") is False and r.get("demo") is False and r.get("switchOff") is False and r.get("switchOn") is True,
          "and only with a radar, outside the demo and with the switch on")
    check(r.get("switchOffFind") == "noAnswer" and r.get("switchOffSent") == 0, "with the switch off nothing is sent at all")
    check(r.get("within600") == 0 and r.get("after600") == 1 and r.get("forced") == 1,
          "the status is asked at most every 600 s, unless forced")
    check(r.get("routePaused") == "enabled:false:false:180" and r.get("near") == "enabled:false:true:180",
          "route search paused and near flights only are kept as the relay said them")
    check(r.get("kept") == {"word": "near_only", "daysAhead": 180}, "the preferences hold one word and the reach: %s" % r.get("kept"))
    check(r.get("relaunch") == "enabled:false:true:180" and r.get("relaunchAvailable") is True,
          "the status is remembered across launches, so the sheet can open search before the relay answers")
    check(r.get("find") == "answer:find" and r.get("findBody") == {"ask": "find", "number": "XX0123", "date": "2026-01-10", "by": "number"},
          "find sends the number in one word, the day and how to search: %s" % r.get("findBody"))
    check(r.get("findCached") == "answer:find" and r.get("findCachedSent") == 1 and r.get("findAfterMinute") == 2,
          "an answer is kept for a minute, then asked again (%s %s %s)" % (r.get("findCached"), r.get("findCachedSent"), r.get("findAfterMinute")))
    check(r.get("watchBody") == {"ask": "find", "number": "XX123", "date": "2026-01-10", "by": "number", "for": "watch"},
          "a saved flight's refresh says so, and asks the relay, not the minute's copy")
    check(r.get("days") == "answer:days" and r.get("daysBody") == {"ask": "days", "number": "XX123", "date": "2026-01-10"},
          "days sends the number and the day")
    check(r.get("restBody") == {"ask": "route", "from": "RDU", "to": "QQA", "part": "rest"}
          and r.get("earlyBody") == {"ask": "route", "from": "RDU", "to": "QQA", "part": "early", "date": "2026-01-10"},
          "a route sends the two airports and the part, with a day except for rest")
    check(r.get("garbage") == "noAnswer" and r.get("nothing") == "noAnswer", "an answer that makes no sense, or none, is no answer")
    check(r.get("busy") == "refused:busy:The flight service didn't answer.:30:-:-" and r.get("busyHeld", "").startswith("refused:busy:")
          and r.get("busyHeld", "").split(":")[3] == "20" and r.get("busyHeldSent") == 0 and r.get("busyOver") == "answer:find",
          "busy: Retry-After is honoured without asking, with the seconds left (%s)" % r.get("busyHeld"))
    check(r.get("routeQuota") == "refused:quota:Flight lookups are paused for now.:3600:-:2026-01-18"
          and r.get("routeHeld", "").startswith("refused:quota") and r.get("findNotHeld") == "answer:find" and r.get("routeHeldSent") == 1
          and r.get("routeQuotaStatus") == "enabled:false:false:180",
          "route search paused: routes wait, number search does not, and resumes is passed on")
    check(r.get("phoneDay", "").startswith("refused:phone_day:You've looked up a lot of flights today.:18000:1768089600")
          and r.get("phoneDayHeld", "").startswith("refused:phone_day") and r.get("phoneDayHeldSent") == 0
          and r.get("phoneDayOver") == "answer:find",
          "the phone's day: held until resets, then asked again")
    check(r.get("quota", "").startswith("refused:quota:") and r.get("quota", "").endswith(":2026-01-18")
          and r.get("quotaDays", "").startswith("refused:quota") and r.get("quotaSent") == 0,
          "paused for everything: every question waits, and resumes is passed on")
    check(r.get("outOfRange") == "refused:out_of_range:That day is further ahead than flight times reach.:-:-:-",
          "too far ahead: the relay's words, nothing to wait for")
    check(r.get("nearOnly", "").startswith("refused:near_only") and r.get("nearOnlyAfter") == "enabled:true:true:180"
          and r.get("nearOnlyNotHeld") == "answer:find",
          "near flights only: remembered, and a near flight is still asked")
    check(r.get("notEnabled") == "notEnabled" and r.get("notEnabledStatus") == "notEnabled" and r.get("notEnabledAvailable") is False
          and r.get("notEnabledAgain") == "notEnabled" and r.get("notEnabledSent") == 0
          and r.get("notEnabledKept") == {"word": "not_enabled"},
          "403 not_enabled gives .notEnabled, is remembered, and nothing more is asked")
    check(r.get("forgotten") == "unknown" and r.get("forgottenKept") is True, "forget() leaves nothing in the preferences")
    check(r.get("unconfigured") == "unavailable:Flight times aren't set up on this relay." and r.get("unconfiguredAvailable") is False
          and r.get("unconfiguredHeld") == 0 and r.get("unconfiguredOver") == "enabled:true:false:180"
          and r.get("unconfiguredKept") is False,
          "a relay with no key: no search, and the status waits out its Retry-After even when forced")
    every = r.get("allBodies") or []
    check(len(every) > 20 and all(set(b) <= EIGHT for b in every),
          "every one of the %d bodies sent holds only the contract's keys" % len(every))
    check(all(isinstance(v, str) for b in every for v in b.values()), "and only words")

print("all passed" if fails == 0 else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
