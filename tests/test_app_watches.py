#!/usr/bin/env python3
"""The app's watches: the record, its rules and its file (#153, #152).

A watch is one thing the owner asked to be told about: a flight on a date,
one aircraft, a type, or a group of notable aircraft. This build only keeps
them, on the phone: Application Support/Watches/watches.json, in a directory
left out of backups, with each watch's 32-byte secret beside it. Nothing is
sent anywhere.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the real files for the Mac (Watch.swift, WatchRules.swift,
WatchFile.swift, WatchList.swift and NotableGroups.swift, with the shared
Aircraft.swift and Geo.swift) and runs them against
tests/fixtures/watch-rules.json, the fixture the radar's own engine will be
held to as well: every expiry case, every refusal, the file read back the
same after a restart, a file that makes no sense moved aside, a newer
build's file left alone, and the directory still out of backups after two
saves. Nothing here asks a real service or touches the app's own files: the
watches go to a temporary directory.

Run: python3 tests/test_app_watches.py
"""
import calendar
import datetime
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
FIVE = ["Watch.swift", "WatchRules.swift", "WatchFile.swift", "WatchList.swift", "NotableGroups.swift"]
FIXTURE = ROOT / "tests/fixtures/watch-rules.json"
TABLE = ROOT / "shared/notable-groups.json"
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


fixture = json.loads(FIXTURE.read_text())
table = json.loads(TABLE.read_text())
raw = {name: (MODELS / name).read_text() if (MODELS / name).exists() else "" for name in FIVE}
src = {name: code(text) for name, text in raw.items()}

# ---- the five files, and what they may know ------------------------------------------------
for name in FIVE:
    check(bool(raw[name]), "ios/StratoScan/Models/%s is there" % name)
for name in FIVE:
    # comments too: nothing about them is sent, so nothing names what sends
    for word in ("RelayClient", "PushManager", "URLSession", "WatchSync", "URLRequest", "WCSession"):
        check(word not in raw[name], "%s does not name %s: watches stay on the phone" % (name, word))
imports = {name: re.findall(r"^\s*import (\w+)", text, re.M) for name, text in src.items()}
check([n for n in FIVE if "Combine" in imports[n]] == ["WatchList.swift"], "only WatchList.swift imports Combine")
for name in ("Watch.swift", "WatchRules.swift", "WatchFile.swift"):
    check(imports[name] == ["Foundation"], "%s imports Foundation alone" % name)
check(imports["WatchList.swift"] == ["Foundation", "Combine"], "WatchList.swift imports Foundation and Combine")
ng = src["NotableGroups.swift"]
check(imports["NotableGroups.swift"] == ["Foundation", "UIKit"] and ng.count("NSDataAsset") == 1
      and "#if canImport(UIKit)" in ng
      and ng.index("#if canImport(UIKit)") < ng.index("import UIKit") < ng.index("NSDataAsset") < ng.rindex("#endif"),
      "NotableGroups.swift keeps UIKit and NSDataAsset inside #if canImport(UIKit)")
for name in ("Watch.swift", "WatchRules.swift", "WatchFile.swift", "NotableGroups.swift"):
    check("Security" not in imports[name] and "SecRandomCopyBytes" not in src[name],
          "%s makes no random bytes itself: the maker is passed in" % name)

# ---- the rules, as written -----------------------------------------------------------------
rules = src["WatchRules.swift"]
consts = fixture["constants"]
for swift_name, key in (("hiddenMask", "HIDDEN_MASK"), ("flightLandedKeepS", "FLIGHT_LANDED_KEEP_S"),
                        ("flightCancelledKeepS", "FLIGHT_CANCELLED_KEEP_S"),
                        ("flightLostKeepS", "FLIGHT_LOST_KEEP_S"), ("flightUnmatchedKeepS", "FLIGHT_UNMATCHED_KEEP_S")):
    m = re.search(r"static let %s = ([\d_]+)" % swift_name, rules)
    check(bool(m) and int(m.group(1).replace("_", "")) == consts[key],
          "WatchRules.%s is the fixture's %s (%s)" % (swift_name, key, consts[key]))
check(consts["HIDDEN_MASK"] == table["hiddenMask"] == 12, "and the hidden mask is the shared table's")
check("Date()" not in rules and "Calendar" not in rules and "DateFormatter" not in rules,
      "the rules read no clock and no calendar of the phone's: now is passed in")

# ---- the file, as written -------------------------------------------------------------------
wf = src["WatchFile.swift"]
check(".applicationSupportDirectory" in wf and 'appendingPathComponent("Watches", isDirectory: true)' in wf
      and 'static let name = "watches.json"' in wf,
      "kept in Application Support/Watches/watches.json")
check("forSecurityApplicationGroupIdentifier" not in wf and "group." not in wf and "UserDefaults" not in wf,
      "in the app's own container, not the app group the widgets read")
check("[.atomic, .completeFileProtectionUntilFirstUserAuthentication]" in wf,
      "one atomic write, protected until the first unlock")
check("encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]" in wf, "keys sorted")
check("values.isExcludedFromBackup = true" in wf and "dir.setResourceValues(values)" in wf
      and "var dir = directory" in wf and "url.setResourceValues" not in wf,
      "the directory, not the file, is marked out of backups (an atomic write replaces the file)")
check("keepOutOfBackups()" in body(wf, "func load() -> Loaded") and body(wf, "func save(").count("keepOutOfBackups()") == 2,
      "and the mark is looked at again on every load and save")

# ---- the list, as written -------------------------------------------------------------------
wl = src["WatchList.swift"]
check("@MainActor\nfinal class WatchList: ObservableObject {" in wl, "WatchList is a main-actor observable object")
check("SecRandomCopyBytes(kSecRandomDefault, count, &bytes) == errSecSuccess" in wl
      and "secret: Self.randomBytes" in body(wl, "func add("),
      "a watch's secret is the system's random bytes")
check("static let secretBytes = 32" in rules and "bytes.count == secretBytes" in rules, "32 of them, or no watch")
check("WatchRules.refusal(target: target, aircraft: aircraft, groups: groups)" in body(wl, "func add("),
      "adding asks the rules first: a hidden or private aircraft is refused")
check("prune(now: now)" in body(wl, "func load(") and "prune(now: now)" in body(wl, "func becameActive("),
      "flights that are over are dropped on load and when the app comes to the front")
prints = [line for line in raw["WatchList.swift"].splitlines() if "print(" in line]
check(bool(prints) and not any(w in line for line in prints for w in ("secret", "note", "hex", "reg", "number", "callsign")),
      "what is logged is a count and kinds: never a secret, a note or which aircraft")
depth, bare = 0, []
for line in raw["WatchList.swift"].splitlines():
    s = line.strip()
    if s.startswith("#if DEBUG"):
        depth += 1
    elif s.startswith("#endif"):
        depth -= 1
    elif "print(" in s and depth == 0:
        bare.append(s)
check(not bare, "and only in a debug build")
for name in ("Watch.swift", "WatchRules.swift", "WatchFile.swift", "NotableGroups.swift"):
    check("print(" not in src[name] and "NSLog" not in src[name] and "Logger" not in src[name], "%s logs nothing" % name)
seed = body(raw["WatchList.swift"], "func seedIfAsked(")
check('arguments.contains("-seedWatches")' in seed and "watches.isEmpty" in seed
      and raw["WatchList.swift"].index("#if DEBUG\n    /// For checking by hand") < raw["WatchList.swift"].index("func seedIfAsked("),
      "-seedWatches seeds once, in a debug build only")
check(all(w in seed for w in ('"DAL123"', '"a00001"', '"N12345"', '"A388"', '"display_teams"', "now - 5 * 86_400")),
      "with placeholders: a flight, a tail, a type, a group, and a flight five days back")

# ---- what stage A added to the record and the list (#154, #162) ------------------------------
wsrc = src["Watch.swift"]
for line in ("var dateIs: DateIs? = nil", "var nm: Double? = nil", "var originPos: [Double]? = nil", "var destinationPos: [Double]? = nil",
             "var routeUnconfirmed: Bool? = nil", "var confirmed: Bool? = nil", "var rejected: [String]? = nil", "var last: Heard? = nil",
             "var airborneAt: Int? = nil", "var awaySince: Int? = nil", "var elsewhere: Bool? = nil", "var over: Bool? = nil",
             "var nearAt: Int? = nil", "var visit: Int? = nil", "var fired: [Fired]? = nil"):
    check(line in wsrc, "Watch.swift: %s (optional, so an older file still reads)" % line)
check("enum DateIs: String, Codable, CaseIterable { case departure, arrival }" in wsrc
      and "struct Heard: Codable, Equatable {" in wsrc and "struct Fired: Codable, Equatable {" in wsrc,
      "and the three new types")
check("static let version = 1" in wf, "the file is still version 1")

# ---- what flight lookups add to the record (docs/flight-lookups.md) -----------------------
for line in ("var schedule: Schedule? = nil", "var scheduleAlerts: Bool? = nil", "var lookup: Lookup? = nil",
             "var told: Told? = nil", "var notFoundAt: Int? = nil"):
    check(line in wsrc, "Watch.swift: %s (optional, so an older file still reads)" % line)
check("struct Schedule: Codable, Equatable {" in wsrc and "struct Lookup: Codable, Equatable {" in wsrc
      and "struct End: Codable, Equatable {" in wsrc and "struct Told: Codable, Equatable {" in wsrc
      and "var status: String" in wsrc and "var result: String" in wsrc,
      "and their types, whose words are strings: no stored enum changes, so the file stays version 1")
check("enum Status" not in wsrc and "enum Result" not in wsrc, "no new stored enum in the record")
fs_raw = (MODELS / "FlightSearch.swift").read_text() if (MODELS / "FlightSearch.swift").exists() else ""
fs = code(fs_raw)
check(bool(fs_raw), "ios/StratoScan/Models/FlightSearch.swift is there")
check(re.findall(r"^\s*import (\w+)", fs, re.M) == ["Foundation"], "FlightSearch.swift imports Foundation alone")
for word in ("RelayClient", "URLSession", "URLRequest", "FlightLookupClient", "PushManager", "WatchSync"):
    check(word not in fs_raw, "FlightSearch.swift does not name %s: it is pure, and asks nobody" % word)
check("Date()" not in fs and "print(" not in fs and "NSLog" not in fs and "Logger" not in fs,
      "FlightSearch.swift reads no clock and logs nothing")
check('static let timesSwitchKey = "stratoscan.flightTimes"' in fs and "meetingIsUserRecord" not in fs
      and "static let keepS = 6 * 86_400" in fs,
      "the Settings switch's key, and every role keeps AeroDataBox's data six days at most")
check("static func defaultMoments(target: Watch.Target, role: Watch.Role?) -> [Watch.Moment]" in rules, "WatchRules.defaultMoments is there")
check(wl.index("aircraft: RawAircraft? = nil, groups: NotableGroups,") < wl.index("dbFlags: Int?, rarePrivate: Bool?, category: String?,")
      and "WatchRules.refusal(target: target, dbFlags: dbFlags, rarePrivate: rarePrivate,\n" in wl,
      "WatchList adds by values too, after asking the rules")
check("func update(_ watch: Watch, dbFlags: Int? = nil, rarePrivate: Bool? = nil, category: String? = nil,\n" in wl
      and "func update(all changed: [Watch]) -> Bool" in wl, "and replaces one watch, or several in one write")

# ---- the app makes one ----------------------------------------------------------------------
app = code((IOS / "StratoScan/App/StratoScanApp.swift").read_text())
check("@StateObject private var watches = WatchList()" in app and ".environmentObject(watches)" in app,
      "StratoScanApp makes the list and hands it to the views")
front = ".onReceive(NotificationCenter.default.publisher(for: UIApplication.didBecomeActiveNotification))"
check("watches.becameActive()" in body(app[app.rindex(front):], front), "and tells it when the app comes to the front")
i = app.find("watches.seedIfAsked()")
check(i > 0 and app.rfind("#if DEBUG", 0, i) > app.rfind("#endif", 0, i), "the seed is asked for in a debug build only")

# ---- the project builds them ----------------------------------------------------------------
pbx = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
# the engine, the tracker and the screens of stage A (#154, #161) with them
STAGE_A = ["WatchMatch.swift", "WatchTracker.swift", "WatchesView.swift"]
check((MODELS / "WatchMatch.swift").exists() and (MODELS / "WatchTracker.swift").exists()
      and (IOS / "StratoScan/Views/WatchesView.swift").exists(), "the engine, the tracker and the screens are where the project looks for them")
# the flight lookups' three files (docs/flight-lookups.md)
LOOKUPS = {"FlightSearch.swift": MODELS / "FlightSearch.swift",
           "FlightLookupClient.swift": IOS / "StratoScan/Networking/FlightLookupClient.swift",
           "FlightSearchView.swift": IOS / "StratoScan/Views/FlightSearchView.swift"}
check(all(p.exists() for p in LOOKUPS.values()), "the flight lookups' files are where the project looks for them")
check((MODELS / "FlightRoutes.swift").exists() and (IOS / "StratoScan/Views/SearchView.swift").exists(), "and the search's")
for name in FIVE + STAGE_A + list(LOOKUPS) + ["FlightRoutes.swift", "SearchView.swift"]:
    n = re.escape(name)
    check(len(re.findall(r"/\* %s in Sources \*/ = \{isa = PBXBuildFile; fileRef = \w+ /\* %s \*/; \};" % (n, n), pbx)) == 1
          and len(re.findall(r"/\* %s \*/ = \{isa = PBXFileReference; lastKnownFileType = sourcecode\.swift; path = %s;" % (n, n), pbx)) == 1
          and len(re.findall(r"^\t\t\t\t\w+ /\* %s in Sources \*/,$" % n, pbx, re.M)) == 1
          and len(re.findall(r"^\t\t\t\t\w+ /\* %s \*/,$" % n, pbx, re.M)) == 1,
          "the project compiles %s into the app, once" % name)
for other in ("StratoScanWatch", "StratoScanWatchWidget", "StratoScanWidget", "StratoScanNotificationService", "Shared"):
    for f in (IOS / other).rglob("*.swift"):
        if re.search(r"\bWatchList\b|\bWatchFile\b|\bWatchRules\b|\bWatchMatch\b|\bWatchTracker\b|\bWatchMark\b|\bWatchesHost\b", f.read_text()):
            check(False, "%s knows nothing of the watches" % f.relative_to(ROOT))

# ---- compiled: the real files against the shared fixture -------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    DATES = ["2026-01-10", "2026-01-20", "2024-02-29", "2026-02-28", "2026-12-31", "2000-02-29", "2100-03-01", "1970-01-01",
             "2026-02-29", "2026-02-30", "2026-13-45", "2026-00-10", "2026-01-00", "2026-04-31", "2100-02-29",
             "2026-1-10", "20260110", " 2026-01-10", "2026-01-10 ", "2026-01-10T00:00", "2026/01/10", "+026-01-10",
             "2026-01--1", "", "today", "٢٠٢٦-٠١-١٠"]
    work = pathlib.Path(tempfile.mkdtemp())
    store = work / "store"
    (work / "dates.json").write_text(json.dumps(DATES))
    (work / "main.swift").write_text(r'''import Foundation

let args = CommandLine.arguments
let fixtureData = try! Data(contentsOf: URL(fileURLWithPath: args[1]))
let groups = NotableGroups.parse(try! Data(contentsOf: URL(fileURLWithPath: args[2])))!
let root = URL(fileURLWithPath: args[3], isDirectory: true)
let dates = try! JSONDecoder().decode([String].self, from: Data(contentsOf: URL(fileURLWithPath: args[4])))

struct Expiry: Decodable { let name: String; let watch: Watch; let now: Int }
struct Refuse: Decodable { let name: String; let target: Watch.Target; let aircraft: RawAircraft? }
struct Fixture: Decodable { let expiry: [Expiry]; let refuse: [Refuse] }
let fx = try! JSONDecoder().decode(Fixture.self, from: fixtureData)

func emit(_ o: [String: Any]) {
    print(String(data: try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), encoding: .utf8)!)
}
func say(_ tag: String, _ ok: Bool, _ detail: String = "") { emit(["t": "say", "tag": tag, "ok": ok, "detail": detail]) }
func bytes(_ url: URL) -> Data? { try? Data(contentsOf: url) }
func exists(_ url: URL) -> Bool { FileManager.default.fileExists(atPath: url.path) }
var rng = SystemRandomNumberGenerator()
func random(_ n: Int) -> Data? { Data((0..<n).map { _ in UInt8.random(in: 0...255, using: &rng) }) }

// ---- every expiry and refusal case ----
for e in fx.expiry {
    let again = try! JSONDecoder().decode(Watch.self, from: JSONEncoder().encode(e.watch))
    emit(["t": "expiry", "name": e.name, "expiresAt": WatchRules.expiresAt(e.watch) as Any? ?? NSNull(),
          "expired": WatchRules.isExpired(e.watch, now: e.now), "same": again == e.watch,
          "normal": WatchRules.normalized(e.watch) == e.watch])
}
for r in fx.refuse {
    emit(["t": "refuse", "name": r.name,
          "answer": WatchRules.refusal(target: r.target, aircraft: r.aircraft, groups: groups)?.rawValue as Any? ?? NSNull()])
}
for d in dates { emit(["t": "date", "date": d, "start": WatchRules.dayStart(d) as Any? ?? NSNull()]) }
for f in [nil, 0, 1, 2, 3, 4, 5, 8, 9, 12, 13, 15, 16, 24, 0xfff0, 0xfff3] as [Int?] {
    emit(["t": "hidden", "flags": f as Any? ?? NSNull(), "hidden": WatchRules.isHidden(dbFlags: f)])
}

// ---- the file: every kind of watch through it, and read back after a restart ----
let dir = root.appendingPathComponent("Watches", isDirectory: true)
let file = WatchFile(directory: dir)
let all = fx.expiry.map(\.watch)
say("MISSING_EMPTY", file.load() == WatchFile.Loaded() && !exists(dir), "a missing file is an empty list, and nothing is made")
try! file.save(all)
let first = file.load()
say("ROUND_TRIP", first.watches == all && !first.readOnly && !first.movedAside)
say("KINDS_COVERED", Set(all.map(\.target.kind)) == Set(Watch.Target.Kind.allCases))
say("EXCLUDED_AFTER_ONE", file.isExcludedFromBackup)
try! file.save(all)
say("EXCLUDED_AFTER_TWO", file.isExcludedFromBackup && WatchFile(directory: dir).isExcludedFromBackup)
let restart = WatchFile(directory: URL(fileURLWithPath: dir.path, isDirectory: true)).load()
say("RESTART", restart.watches == all && !restart.readOnly)
say("ONE_FILE", (try! FileManager.default.contentsOfDirectory(atPath: dir.path)) == [WatchFile.name])
// the mark put back if something took it off
var d2 = dir
var off = URLResourceValues(); off.isExcludedFromBackup = false
try! d2.setResourceValues(off)
let cleared = !file.isExcludedFromBackup
_ = file.load()
say("EXCLUDED_AGAIN_ON_LOAD", cleared && file.isExcludedFromBackup)

// ---- new watches ----
let now = 1_768_046_400
let me = Watch.Place(kind: .me)
func target(_ k: Watch.Target.Kind) -> Watch.Target {
    switch k {
    case .flight: return .init(kind: .flight, number: "DAL123", date: "2026-01-10", callsign: "DAL123")
    case .aircraft: return .init(kind: .aircraft, hex: "a00001", reg: "N12345")
    case .type: return .init(kind: .type, typeCode: "A388")
    case .group: return .init(kind: .group, group: "display_teams")
    }
}
let made = Watch.Target.Kind.allCases.map { WatchRules.make(target: target($0), role: .meeting, place: me, moments: [.landed, .near, .landed, .tookOff], note: "placeholder note", now: now, secret: random)! }
say("SECRET_32", made.allSatisfy { $0.secret.count == 32 })
say("SECRETS_DIFFER", Set(made.map(\.secret)).count == made.count && Set(made.map(\.id)).count == made.count)
say("NO_SECRET_NO_WATCH", WatchRules.make(target: target(.type), place: me, moments: [.near], now: now, secret: { _ in nil }) == nil
    && WatchRules.make(target: target(.type), place: me, moments: [.near], now: now, secret: { _ in Data(count: 16) }) == nil
    && WatchRules.make(target: target(.type), place: me, moments: [.near], now: now, secret: { _ in Data(count: 33) }) == nil)
say("MOMENTS_SORTED", made.allSatisfy { $0.moments == [.tookOff, .near, .landed] })
say("ROLE_FLIGHT_ONLY", made[0].role == .meeting && made[1...].allSatisfy { $0.role == nil })
say("CREATED_NOW", made.allSatisfy { $0.created == now && $0.matched == nil && $0.note == "placeholder note" })
var shows: [String] = []
for k in Watch.Target.Kind.allCases {
    for r in [nil] + Watch.Role.allCases.map(Optional.some)
    where WatchRules.make(target: target(k), role: r, place: me, moments: [.near], now: now, secret: random)!.showOnRadar {
        shows.append("\(k.rawValue)/\(r?.rawValue ?? "-")")
    }
}
say("DEFAULT_SHOW", shows == ["flight/-", "flight/on_it", "flight/meeting", "flight/following", "aircraft/-", "aircraft/on_it", "aircraft/meeting", "aircraft/following"], shows.joined(separator: " "))
let forced = WatchRules.make(target: target(.group), place: me, moments: [.near], showOnRadar: true, now: now, secret: random)!
var g = fx.expiry.last!.watch; g.showOnRadar = true
say("GROUP_NEVER_ON_RADAR", !forced.showOnRadar && g.target.kind == .group && !WatchRules.normalized(g).showOnRadar)
let asked = WatchRules.make(target: target(.aircraft), place: me, moments: [.near], showOnRadar: true, now: now, secret: random)!
say("OTHERS_AS_ASKED", asked.showOnRadar)
try! file.save(made)
say("NEW_ROUND_TRIP", file.load().watches == made)

// ---- stage A's keys: through the file and back, and an older file still reads ----
var full = fx.expiry[0].watch
full.target.dateIs = .arrival
full.place.nm = 25
full.matched = Watch.Matched(hex: "a00001", reg: "N12345", callsign: "XXX123", origin: "QQA", destination: "RDU",
                             state: .probablyLanded, firstMatchedAt: now, lastSeenAt: now + 60, landedAt: now + 900)
full.matched!.originPos = [33.5, -84.5]; full.matched!.destinationPos = [35.8776, -78.7875]
full.matched!.routeUnconfirmed = true; full.matched!.confirmed = true; full.matched!.rejected = ["a00002"]
full.matched!.last = Watch.Heard(lat: 35.5, lon: -79.5, altFt: 3500, ground: false, gs: 150, track: 61.5, vrate: -600,
                                 callsign: "XXX123", at: now + 60, antenna: true)
full.matched!.airborneAt = now + 10; full.matched!.awaySince = now + 20; full.matched!.elsewhere = true; full.matched!.over = true
full.matched!.nearAt = now + 30; full.matched!.visit = 2
full.matched!.fired = [Watch.Fired(moment: .tookOff, at: now + 10, timeEstimated: true),
                       Watch.Fired(moment: .approach, at: now + 50, etaS: 144),
                       Watch.Fired(moment: .landed, at: now + 900, certain: false, timeEstimated: true),
                       Watch.Fired(moment: .near, at: now + 30, visit: 2)]
let adir = root.appendingPathComponent("StageA", isDirectory: true)
let afile = WatchFile(directory: adir)
try! afile.save([full, all[1]])
let aback = afile.load().watches
let atext = String(data: bytes(afile.url)!, encoding: .utf8)!
say("STAGE_A_ROUND_TRIP", aback == [full, all[1]] && WatchRules.normalized(full) == full)
say("STAGE_A_ON_DISK", atext.hasPrefix("{\"v\":1,") && ["\"dateIs\":\"arrival\"", "\"nm\":25", "\"originPos\":[33.5,-84.5]", "\"rejected\":[\"a00002\"]",
    "\"over\":true", "\"visit\":2", "\"antenna\":true", "\"timeEstimated\":true", "\"certain\":false", "\"etaS\":144"].allSatisfy(atext.contains))
let plain = try! JSONEncoder().encode(all[0])
// ---- flight lookups' keys: through the file and back, and an older file still reads ----
var timed = fx.expiry[0].watch
timed.scheduleAlerts = false
timed.lookup = Watch.Lookup(at: now, result: "far")
var sched = Watch.Schedule(fetchedAt: now - 3_600, number: "XX 123", callsign: "XXX123", airline: "Example Air",
                           status: "delayed", codeshare: "operator",
                           from: .init(code: "QQA", city: "Exampleton", tz: "America/New_York", offset: -300, sched: now + 600,
                                       revised: now + 1_560, terminal: "2", gate: "C19", live: true),
                           to: .init(code: "RDU", city: "Raleigh/Durham", tz: "America/New_York", sched: now + 5_100,
                                     revised: now + 5_760, gate: "B7", belt: "9", live: true),
                           model: "Example 320")
sched.told = Watch.Schedule.Told(delayMin: 16, arrDelayMin: 11, gate: "C19", cancelled: false)
sched.notFoundAt = now + 60
timed.schedule = sched
let tdir = root.appendingPathComponent("Timed", isDirectory: true)
let tfile = WatchFile(directory: tdir)
try! tfile.save([timed, all[1]])
let tback = tfile.load()
let ttext = String(data: bytes(tfile.url)!, encoding: .utf8)!
say("SCHEDULE_ROUND_TRIP", tback.watches == [timed, all[1]] && !tback.readOnly && WatchRules.normalized(timed) == timed)
say("SCHEDULE_ON_DISK", ttext.hasPrefix("{\"v\":1,") && ["\"scheduleAlerts\":false", "\"lookup\":{\"at\":", "\"result\":\"far\"",
    "\"fetchedAt\":", "\"status\":\"delayed\"", "\"belt\":\"9\"", "\"arrDelayMin\":11", "\"notFoundAt\":"].allSatisfy(ttext.contains))
let older = try! JSONDecoder().decode(Watch.self, from: JSONEncoder().encode(all[0]))
let laterWord = Data(String(data: try! JSONEncoder().encode(timed), encoding: .utf8)!
    .replacingOccurrences(of: "\"delayed\"", with: "\"a_later_word\"").replacingOccurrences(of: "\"far\"", with: "\"another\"").utf8)
let fromLater = try? JSONDecoder().decode(Watch.self, from: laterWord)
say("SCHEDULE_OLDER_FILE", older == all[0] && older.schedule == nil && older.scheduleAlerts == nil && older.lookup == nil
    && fromLater?.schedule?.status == "a_later_word" && fromLater?.lookup?.result == "another")
say("STAGE_A_NIL_LEFT_OUT", !["dateIs", "originPos", "rejected", "fired", "nearAt", "\"nm\"", "last\"", "schedule", "lookup"].contains { String(data: plain, encoding: .utf8)!.contains($0) })
var moments: [String] = []
for k in Watch.Target.Kind.allCases {
    for r in [nil] + Watch.Role.allCases.map(Optional.some) {
        moments.append("\(k.rawValue)/\(r?.rawValue ?? "-")=" + WatchRules.defaultMoments(target: target(k), role: r).map(\.rawValue).joined(separator: "+"))
    }
}
say("DEFAULT_MOMENTS", moments.filter { $0.hasPrefix("flight") } == ["flight/-=took_off+approach+landed", "flight/on_it=landed",
    "flight/meeting=took_off+approach+landed", "flight/following=took_off+approach+landed"]
    && moments.filter { !$0.hasPrefix("flight") }.allSatisfy { $0.hasSuffix("=near") }, moments.joined(separator: " "))

// ---- a file that makes no sense is moved aside, never written over ----
let junk = Data("{\"v\":1,\"watches\":[{\"id\":\"not a watch\"}]} placeholder".utf8)
let cdir = root.appendingPathComponent("Corrupt", isDirectory: true)
try! FileManager.default.createDirectory(at: cdir, withIntermediateDirectories: true)
let cfile = WatchFile(directory: cdir)
try! junk.write(to: cfile.url)
let c1 = cfile.load()
let aside = cdir.appendingPathComponent(WatchFile.corruptName)
say("CORRUPT_ASIDE", c1.watches.isEmpty && c1.movedAside && !c1.readOnly && !exists(cfile.url) && bytes(aside) == junk)
try! cfile.save(made)
say("CORRUPT_THEN_SAVED", cfile.load().watches == made && bytes(aside) == junk)
// a second one, with good JSON of the wrong shape, saved over without a load
let junk2 = Data("{\"v\":1,\"watches\":{\"placeholder\":true}}".utf8)
try! junk2.write(to: cfile.url)
try! cfile.save(all)
let aside2 = cdir.appendingPathComponent("watches.corrupt.2.json")
say("SECOND_ASIDE_FIRST_KEPT", bytes(aside) == junk && bytes(aside2) == junk2 && cfile.load().watches == all)
for (i, text) in ["", "[]", "{}", "{\"watches\":[]}", "{\"v\":0,\"watches\":[]}", "{\"v\":\"1\",\"watches\":[]}"].enumerated() {
    let d = root.appendingPathComponent("Odd\(i)", isDirectory: true)
    try! FileManager.default.createDirectory(at: d, withIntermediateDirectories: true)
    let f = WatchFile(directory: d)
    try! Data(text.utf8).write(to: f.url)
    let l = f.load()
    say("ODD_\(i)", l.watches.isEmpty && l.movedAside && bytes(d.appendingPathComponent(WatchFile.corruptName)) == Data(text.utf8), text)
}
let emptyDir = root.appendingPathComponent("Empty", isDirectory: true)
try! WatchFile(directory: emptyDir).save([])
say("EMPTY_LIST", WatchFile(directory: emptyDir).load() == WatchFile.Loaded()
    && String(data: bytes(WatchFile(directory: emptyDir).url)!, encoding: .utf8) == "{\"v\":1,\"watches\":[]}")

// ---- nothing from AeroDataBox stays in a file set aside ----
var withTimes = try! JSONSerialization.jsonObject(with: JSONEncoder().encode(timed)) as! [String: Any]
withTimes["id"] = "not a watch"
let sdir = root.appendingPathComponent("Scrub", isDirectory: true)
try! FileManager.default.createDirectory(at: sdir, withIntermediateDirectories: true)
let sfile = WatchFile(directory: sdir)
try! JSONSerialization.data(withJSONObject: ["v": 1, "watches": [withTimes]]).write(to: sfile.url)
let s1 = sfile.load()
let sText = bytes(sdir.appendingPathComponent(WatchFile.corruptName)).map { String(decoding: $0, as: UTF8.self) } ?? ""
say("ASIDE_SCRUBBED", s1.movedAside && sText.contains("not a watch") && sText.contains("\"note\"") && sText.contains("\"target\"")
    && !sText.contains("\"schedule\"") && !sText.contains("\"lookup\"") && !sText.contains("fetchedAt"),)
let xdir = root.appendingPathComponent("ScrubCut", isDirectory: true)
try! FileManager.default.createDirectory(at: xdir, withIntermediateDirectories: true)
let xfile = WatchFile(directory: xdir)
let whole = String(decoding: try! JSONEncoder().encode(timed), as: UTF8.self)
try! Data(("{\"v\":1,\"watches\":[" + String(whole.dropLast(12))).utf8).write(to: xfile.url)
let x1 = xfile.load()
say("ASIDE_CUT_DELETED", x1.movedAside && whole.contains("\"schedule\"") && !exists(xdir.appendingPathComponent(WatchFile.corruptName)))

// ---- a newer build's file is left exactly as it is ----
let newer = Data("{\"v\":2,\"watches\":[{\"shape\":\"of a later build\"}],\"more\":true}".utf8)
let ndir = root.appendingPathComponent("Newer", isDirectory: true)
try! FileManager.default.createDirectory(at: ndir, withIntermediateDirectories: true)
let nfile = WatchFile(directory: ndir)
try! newer.write(to: nfile.url)
let n1 = nfile.load()
var refused = false
do { try nfile.save(made) } catch { refused = (error as? WatchFile.SaveError) == .newerFile }
say("NEWER_UNTOUCHED", n1.watches.isEmpty && n1.readOnly && !n1.movedAside && refused && bytes(nfile.url) == newer
    && (try! FileManager.default.contentsOfDirectory(atPath: ndir.path)) == [WatchFile.name])

// ---- the list itself: add, refuse, remove, drop what is over, and a restart ----
@MainActor func listChecks() {
let ldir = root.appendingPathComponent("List", isDirectory: true)
let today = 1_768_046_400      // 2026-01-10 12:00 UTC
let list = WatchList(file: WatchFile(directory: ldir), now: today)
say("LIST_STARTS_EMPTY", list.watches.isEmpty && !list.readOnly)
var kept: [Watch] = []
for k in Watch.Target.Kind.allCases {
    if case .added(let w) = list.add(target: target(k), role: k == .flight ? .onIt : nil, place: me, moments: [.near], groups: groups, now: today) { kept.append(w) }
}
say("LIST_ADDS", kept.count == 4 && list.watches == kept && Set(kept.map(\.secret)).count == 4 && kept.allSatisfy { $0.secret.count == 32 }
    && kept[0].showOnRadar && !kept[3].showOnRadar)
let hiddenOne = fx.refuse.first { $0.aircraft?.dbFlags == 8 }!
let privateOne = fx.refuse.first { $0.aircraft?.rare?.isPrivate == true && ($0.aircraft?.dbFlags ?? 0) == 0 }!
say("LIST_REFUSES", list.add(target: hiddenOne.target, place: me, moments: [.near], aircraft: hiddenOne.aircraft, groups: groups, now: today) == .refused(.hidden)
    && list.add(target: privateOne.target, place: me, moments: [.near], aircraft: privateOne.aircraft, groups: groups, now: today) == .refused(.privateCategory)
    && list.add(target: .init(kind: .group, group: "no_such_group"), place: me, moments: [.near], groups: groups, now: today) == .refused(.unknownGroup)
    && list.watches == kept)
let again = WatchList(file: WatchFile(directory: ldir), now: today)
say("LIST_RESTART", again.watches == kept)
again.remove(kept[1].id)
let fileText = String(data: bytes(WatchFile(directory: ldir).url)!, encoding: .utf8)!
say("LIST_REMOVE_TAKES_SECRET", again.watches.count == 3 && !fileText.contains(kept[1].secret.base64EncodedString())
    && fileText.contains(kept[0].secret.base64EncodedString()))
again.prune(now: today + 3 * 86_400 - 1)        // one second before the flight's date + 3.5 days
let before = again.watches.count
again.becameActive(now: today + 3 * 86_400)      // at that second
say("LIST_PRUNES", before == 3 && again.watches.count == 2 && !again.watches.contains { $0.target.kind == .flight }
    && WatchList(file: WatchFile(directory: ldir), now: today + 3 * 86_400).watches == again.watches)
let over = WatchList(file: WatchFile(directory: ldir), now: today)
_ = over.add(target: target(.flight), role: .following, place: me, moments: [.landed], groups: groups, now: today)
let later = WatchList(file: WatchFile(directory: ldir), now: today + 30 * 86_400)
say("LIST_PRUNES_ON_LOAD", over.watches.count == 3 && later.watches.count == 2)
// AeroDataBox's fields go six days after the relay's fetch, on load and on
// coming to the front, before any tick: however long the app was closed
var aged = timed
aged.target.date = "2026-02-10"
let adir = root.appendingPathComponent("Aged", isDirectory: true)
try! WatchFile(directory: adir).save([aged])
let fresh = WatchList(file: WatchFile(directory: adir), now: now)
let keptFresh = fresh.watches.first?.schedule != nil && fresh.watches.first?.lookup != nil
fresh.becameActive(now: now + 6 * 86_400 + 1)
let aText = String(decoding: bytes(WatchFile(directory: adir).url)!, as: UTF8.self)
say("ADB_DROPPED_ON_ACTIVE", keptFresh && fresh.watches.count == 1 && fresh.watches[0].schedule == nil && fresh.watches[0].lookup == nil
    && !aText.contains("fetchedAt") && !aText.contains("\"lookup\""))
try! WatchFile(directory: adir).save([aged])
let reopened = WatchList(file: WatchFile(directory: adir), now: now + 8 * 86_400)
let rText = String(decoding: bytes(WatchFile(directory: adir).url)!, as: UTF8.self)
say("ADB_DROPPED_ON_LOAD", reopened.watches.count == 1 && reopened.watches[0].schedule == nil && reopened.watches[0].lookup == nil
    && reopened.watches[0].target.number == aged.target.number && !rText.contains("fetchedAt"))
// stage A: add by what is known of the aircraft, and replace
let udir = root.appendingPathComponent("Update", isDirectory: true)
let ulist = WatchList(file: WatchFile(directory: udir), now: today)
let route = Watch.Matched(hex: "a00001", origin: "QQA", destination: "RDU")
var byValues: Watch?
if case .added(let w) = ulist.add(target: target(.flight), role: .meeting, place: me, moments: [.landed], dbFlags: 0, rarePrivate: nil,
                                  category: nil, matched: route, groups: groups, now: today) { byValues = w }
let privateCategory = groups.privateCategories.first ?? ""
say("LIST_ADD_BY_VALUES", byValues?.matched == route && ulist.watches == [byValues!] && byValues!.secret.count == 32
    && ulist.add(target: target(.aircraft), place: me, moments: [.near], dbFlags: 8, rarePrivate: nil, category: nil, groups: groups, now: today) == .refused(.hidden)
    && ulist.add(target: target(.aircraft), place: me, moments: [.near], dbFlags: 0, rarePrivate: true, category: nil, groups: groups, now: today) == .refused(.privateCategory)
    && ulist.add(target: target(.aircraft), place: me, moments: [.near], dbFlags: nil, rarePrivate: nil, category: privateCategory, groups: groups, now: today) == .refused(.privateCategory)
    && ulist.watches.count == 1)
var changed = byValues!
changed.matched?.state = .airborne
changed.moments = [.landed, .tookOff, .landed]
let saved = ulist.update(changed)
say("LIST_UPDATE", saved && ulist.watches.first?.matched?.state == .airborne && ulist.watches.first?.moments == [.tookOff, .landed]
    && WatchList(file: WatchFile(directory: udir), now: today).watches == ulist.watches)
var other = ulist.watches[0]
other.matched?.hex = "a00002"
let refusedHex = ulist.update(other, dbFlags: 8, groups: groups)
let keptHex = ulist.watches[0].matched?.hex
var same = ulist.watches[0]
same.note = "placeholder note"
let sameHex = ulist.update(same, dbFlags: 8, groups: groups)      // not a new aircraft: not asked again
other = ulist.watches[0]
other.matched?.hex = "a00002"
let allowed = ulist.update(other, dbFlags: 0, groups: groups)
say("LIST_UPDATE_ASKS_THE_RULES", !refusedHex && keptHex == "a00001" && sameHex && allowed && ulist.watches[0].matched?.hex == "a00002"
    && ulist.watches[0].note == "placeholder note")
var stranger = ulist.watches[0]
stranger.id = UUID()
say("LIST_UPDATE_UNKNOWN", !ulist.update(stranger) && ulist.watches.count == 1)
_ = ulist.add(target: target(.aircraft), place: me, moments: [.near], groups: groups, now: today)
var a0 = ulist.watches[0], a1 = ulist.watches[1]
a0.matched?.state = .landed; a0.matched?.landedAt = today
a1.matched = Watch.Matched(); a1.matched?.nearAt = today; a1.matched?.visit = 1
let both = ulist.update(all: [a1, stranger, a0])
say("LIST_UPDATE_ALL", both && ulist.watches.map(\.id) == [a0.id, a1.id] && ulist.watches[0].matched?.state == .landed
    && ulist.watches[1].matched?.visit == 1 && WatchList(file: WatchFile(directory: udir), now: today).watches == ulist.watches
    && ulist.update(all: []) && ulist.update(all: [a0]))
let nlist = WatchList(file: nfile, now: today)
say("LIST_READ_ONLY", nlist.readOnly && nlist.watches.isEmpty
    && nlist.add(target: target(.type), place: me, moments: [.near], groups: groups, now: today) == .failed && bytes(nfile.url) == newer
    && nlist.add(target: target(.type), place: me, moments: [.near], dbFlags: nil, rarePrivate: nil, category: nil, groups: groups, now: today) == .failed
    && !nlist.update(a0) && !nlist.update(all: [a0]) && bytes(nfile.url) == newer)
#if DEBUG
let sdir = root.appendingPathComponent("Seed", isDirectory: true)
let seeded = WatchList(file: WatchFile(directory: sdir), now: today)
seeded.seedIfAsked(arguments: ["app"], now: today)
let unasked = seeded.watches.isEmpty
seeded.seedIfAsked(arguments: ["app", "-seedWatches"], now: today)
let kinds = seeded.watches.map(\.target.kind.rawValue)
seeded.seedIfAsked(arguments: ["app", "-seedWatches"], now: today)
let once = seeded.watches.count == 5
let next = WatchList(file: WatchFile(directory: sdir), now: today)
say("SEED", unasked && kinds == ["flight", "aircraft", "type", "group", "flight"] && once
    && next.watches.map(\.target.kind.rawValue) == ["flight", "aircraft", "type", "group"]
    && seeded.watches[4].target.date == "2026-01-05" && seeded.watches[0].target.date == "2026-01-10",
    kinds.joined(separator: " "))
// The list's time order: flights by day, then by when they were seen, then
// by when they were added; anything with no day after every flight.
var f1 = seeded.watches[0], f2 = seeded.watches[0], f3 = seeded.watches[0], f4 = seeded.watches[0]
let plane = seeded.watches[1]
f1.id = UUID(); f1.target.date = "2026-03-02"; f1.created = 50
f2.id = UUID(); f2.target.date = "2026-03-01"; f2.created = 90
f3.id = UUID(); f3.target.date = "2026-03-02"; f3.created = 10
f4.id = UUID(); f4.target.date = "2026-03-02"; f4.created = 99
f4.matched = Watch.Matched(firstMatchedAt: 5)
let ordered = [plane, f1, f3, f4, f2].sorted(by: Watch.chronological).map(\.id)
say("ORDER", ordered == [f2.id, f4.id, f3.id, f1.id, plane.id], "")
// once a schedule is known, flights on the same day go by their scheduled departure
var f5 = f1, f6 = f1
f5.id = UUID(); f5.created = 300
f5.schedule = Watch.Schedule(fetchedAt: 0, status: "scheduled", from: .init(code: "QQA", sched: 3), to: .init(code: "RDU", sched: 9))
f6.id = UUID(); f6.created = 1
f6.schedule = Watch.Schedule(fetchedAt: 0, status: "scheduled", from: .init(code: "QQA", sched: 7), to: .init(code: "RDU", sched: 9))
let scheduled = [plane, f6, f1, f3, f4, f2, f5].sorted(by: Watch.chronological).map(\.id)
say("ORDER_SCHEDULE", scheduled == [f2.id, f5.id, f4.id, f6.id, f3.id, f1.id, plane.id], "")
#endif
}
MainActor.assumeIsolated { listChecks() }     // main.swift runs on the main thread
''')
    # FlightSearch.swift holds the six days the list keeps AeroDataBox's fields for.
    sources = [str(MODELS / n) for n in FIVE + ["FlightSearch.swift"]] + [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift")]
    built = subprocess.run([swiftc, "-D", "DEBUG", *sources, str(work / "main.swift"), "-o", str(work / "run")],
                           capture_output=True, text=True)
    check(built.returncode == 0, "the watches compile for the Mac, whole" + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(FIXTURE), str(TABLE), str(store), str(work / "dates.json")],
                             capture_output=True, text=True)
        check(ran.returncode == 0, "and run" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        rows = []
        for line in ran.stdout.splitlines():
            if line.startswith("{"):
                rows.append(json.loads(line))
            elif line.strip() and not line.startswith("watches: "):
                check(False, "nothing else is printed: " + line[:120])
        logged = [line for line in ran.stdout.splitlines() if line.startswith("watches: ")]
        check(bool(logged) and all(re.fullmatch(r"watches: (\d+ over and dropped \[[a-z, ]*\], \d+ kept|seeded \d+ \[[a-z, ]*\])", line)
                                   for line in logged),
              "the debug log says only how many and which kinds (%d lines)" % len(logged))
        check(not any(w in ran.stdout for w in ("DAL123", "N12345", "a00001", "placeholder note")),
              "never a flight, a tail or a note")

        got = {r["name"]: r for r in rows if r["t"] == "expiry"}
        check(len(got) == len(fixture["expiry"]) >= 20, "every expiry case ran (%d)" % len(got))
        for case in fixture["expiry"]:
            r = got.get(case["name"], {})
            check(r.get("expiresAt", "?") == case["expect"]["expiresAt"] and r.get("expired") is case["expect"]["expired"],
                  "expiry: %s (ends %s, over %s)" % (case["name"], r.get("expiresAt", "?"), r.get("expired")))
            check(r.get("same") is True and r.get("normal") is True, "        and it encodes, decodes and is already in its kept form")
        got = {r["name"]: r for r in rows if r["t"] == "refuse"}
        check(len(got) == len(fixture["refuse"]) >= 20, "every refusal case ran (%d)" % len(got))
        for case in fixture["refuse"]:
            check(got.get(case["name"], {}).get("answer", "?") == case["expect"],
                  "refuse: %s -> %s" % (case["name"], got.get(case["name"], {}).get("answer", "?")))
        want = {c["expect"] for c in fixture["refuse"]}
        check(want == {"hidden", "private_category", "unknown_group", None}, "the cases cover every answer")
        names = " | ".join(c["name"] for c in fixture["refuse"] if c["expect"] is None)
        check("government" in names and "ungrouped" in names, "a government aircraft and an ungrouped one are among those not refused")
        check(any(c["expect"] == "private_category" and "dbFlags" not in c["aircraft"] and "private" not in (c["aircraft"].get("rare") or {})
                  for c in fixture["refuse"]), "and an older radar's private category among those refused")

        def start(d):
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d, re.A):
                return None
            try:
                return calendar.timegm(datetime.date(int(d[:4]), int(d[5:7]), int(d[8:])).timetuple())
            except ValueError:
                return None
        got = {r["date"]: r["start"] for r in rows if r["t"] == "date"}
        for d in DATES:
            check(got.get(d, "?") == start(d), "date %r starts at %s" % (d, start(d)))
        check(sum(start(d) is not None for d in DATES) >= 8 and sum(start(d) is None for d in DATES) >= 12,
              "real days and impossible ones both tried")
        got = {r["flags"]: r["hidden"] for r in rows if r["t"] == "hidden"}
        check(len(got) >= 16 and all(h is (f is not None and f & 12 != 0) for f, h in got.items()),
              "isHidden is flags & 12: no flags, 0, 1, 2 and 3 are not hidden; 4, 8 and 12 are")

        said = {r["tag"]: r for r in rows if r["t"] == "say"}
        for tag, what in (
                ("MISSING_EMPTY", "a missing file is an empty list, and loading makes nothing"),
                ("ROUND_TRIP", "the fixture's watches through the file come back equal"),
                ("KINDS_COVERED", "a flight, a tail, a type and a group among them"),
                ("EXCLUDED_AFTER_ONE", "the Watches directory is out of backups after the first save"),
                ("EXCLUDED_AFTER_TWO", "and still after a second, which replaced the file"),
                ("RESTART", "a second load after the saves (the restart) reads the same list"),
                ("ONE_FILE", "one file, and no temporary left beside it"),
                ("EXCLUDED_AGAIN_ON_LOAD", "a load puts the backup mark back if it is gone"),
                ("SECRET_32", "a new watch's secret is 32 bytes"),
                ("SECRETS_DIFFER", "and differs for every watch, as its id does"),
                ("NO_SECRET_NO_WATCH", "no secret, or one of the wrong length, makes no watch"),
                ("MOMENTS_SORTED", "moments are kept in order with no repeats"),
                ("ROLE_FLIGHT_ONLY", "a role is kept on a flight only"),
                ("CREATED_NOW", "made at the time passed in, unmatched, with its note"),
                ("DEFAULT_SHOW", "shown on the radar by default: every flight, whatever the role, every aircraft, and nothing else"),
                ("GROUP_NEVER_ON_RADAR", "a group is never shown on the radar, asked for or not"),
                ("OTHERS_AS_ASKED", "an aircraft is shown when asked"),
                ("NEW_ROUND_TRIP", "new watches of every kind come back equal from the file"),
                ("CORRUPT_ASIDE", "a file that makes no sense is moved to watches.corrupt.json, byte for byte, and the list starts empty"),
                ("CORRUPT_THEN_SAVED", "then a save works and the one set aside stays"),
                ("SECOND_ASIDE_FIRST_KEPT", "a second is set aside under its own name, even by a save without a load: neither is written over"),
                ("ODD_0", "an empty file is set aside"), ("ODD_1", "a list where an object belongs is set aside"),
                ("ODD_2", "an empty object is set aside"), ("ODD_3", "no version is set aside"),
                ("ODD_4", "version 0 is set aside"), ("ODD_5", "a version that is not a number is set aside"),
                ("EMPTY_LIST", "an empty list is {\"v\":1,\"watches\":[]}"),
                ("ASIDE_SCRUBBED", "a file set aside keeps no schedule or lookup: they are taken out, the rest is kept"),
                ("ASIDE_CUT_DELETED", "one set aside that cannot be read and may hold them is deleted"),
                ("ADB_DROPPED_ON_ACTIVE", "a schedule and a lookup go six days after the fetch when the app comes to the front, from the file too"),
                ("ADB_DROPPED_ON_LOAD", "and when the list is loaded after the app was closed for days: the watch itself stays"),
                ("NEWER_UNTOUCHED", "a v2 file is read-only: loading and saving leave its bytes alone, and nothing is set aside"),
                ("LIST_STARTS_EMPTY", "WatchList starts empty with no file"),
                ("LIST_ADDS", "it adds a flight, a tail, a type and a group, each with its own secret"),
                ("LIST_REFUSES", "it refuses a hidden aircraft, a private category and an unknown group, and keeps nothing of them"),
                ("LIST_RESTART", "a new WatchList on the same directory has them all"),
                ("LIST_REMOVE_TAKES_SECRET", "removing a watch removes its secret from the file"),
                ("LIST_PRUNES", "a flight that is over is dropped when the app comes to the front, and from the file"),
                ("LIST_PRUNES_ON_LOAD", "and on load"),
                ("LIST_READ_ONLY", "on a newer build's file the list is read-only: it adds nothing and replaces nothing"),
                ("STAGE_A_ROUND_TRIP", "a watch with every key stage A added comes back equal from the file"),
                ("STAGE_A_ON_DISK", "and the keys are in the file, which is still version 1"),
                ("STAGE_A_NIL_LEFT_OUT", "a key that holds nothing is left out, as before"),
                ("DEFAULT_MOMENTS", "by default a traveler is told of the landing; someone meeting or following, of take-off, approach and landing; the rest, when near"),
                ("LIST_ADD_BY_VALUES", "WatchList adds by what is known of the aircraft, with its route, and refuses a hidden or private one"),
                ("LIST_UPDATE", "it replaces a watch, in its kept form, and saves"),
                ("LIST_UPDATE_ASKS_THE_RULES", "a watch given another aircraft is put to the rules first; the same aircraft is not asked about again"),
                ("LIST_UPDATE_UNKNOWN", "a watch that is not in the list is not added by replacing"),
                ("LIST_UPDATE_ALL", "several are replaced in one write, in the list's order, leaving out any that is gone"),
                ("SEED", "-seedWatches adds the five placeholders once; the flight five days back is gone at the next load"),
                ("ORDER", "the list is in time order: flights by day, then by when seen, then by when added; aircraft last"),
                ("ORDER_SCHEDULE", "on the same day a flight with a schedule goes by its scheduled departure"),
                ("SCHEDULE_ROUND_TRIP", "a watch with a schedule, its alerts switch and a lookup comes back equal from the file"),
                ("SCHEDULE_ON_DISK", "and its keys are in the file, which is still version 1"),
                ("SCHEDULE_OLDER_FILE", "a watch written before them reads with none, and a later build's words read as they are")):
            r = said.get(tag)
            check(bool(r) and r["ok"] is True, what + ("" if r and r["ok"] else " [%s]" % (r or {}).get("detail", "did not run")))

        # ---- the file as it lies on the disk, read here -------------------------------------
        text = (store / "Watches/watches.json").read_text()

        def pairs(p):
            keys = [k for k, _ in p]
            check(keys == sorted(keys), "keys sorted: " + ",".join(keys)) if keys != sorted(keys) else None
            return dict(p)
        on_disk = json.loads(text, object_pairs_hook=pairs)
        check(text.startswith('{"v":1,"watches":[') and set(on_disk) == {"v", "watches"} and len(on_disk["watches"]) == 4,
              "on the disk: {\"v\":1,\"watches\":[...]}, keys sorted")
        w = on_disk["watches"][0]
        check(set(w) <= {"id", "created", "target", "role", "place", "moments", "showOnRadar", "secret", "note", "matched"}
              and re.fullmatch(r"[A-Za-z0-9+/]{43}=", w["secret"]) and isinstance(w["created"], int)
              and w["moments"] == ["took_off", "near", "landed"] and w["target"]["kind"] == "flight" and w["role"] == "meeting",
              "a watch there has the spec's keys, its secret in base64, its times whole seconds")
        if shutil.which("xattr"):
            x = subprocess.run(["xattr", str(store / "Watches")], capture_output=True, text=True).stdout
            f = subprocess.run(["xattr", str(store / "Watches/watches.json")], capture_output=True, text=True).stdout
            check("com.apple.metadata:com_apple_backup_excludeItem" in x and "backup_excludeItem" not in f,
                  "the backup mark is on the directory itself, as the system records it, not on the file")
    shutil.rmtree(work, ignore_errors=True)

print("app watches checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
