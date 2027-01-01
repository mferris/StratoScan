#!/usr/bin/env python3
"""The app's watch tracker (#164, #166, #170, #171, #179).

ios/StratoScan/Models/WatchTracker.swift keeps the watched flights and
aircraft up to date while the app is on screen: it puts what the app already
has to the rules, saves, keeps trails, writes what the map draws, raises
banners and, when its switch is on, asks the network within a budget.

The first part reads the Swift: the four switches are as the privacy review
settled them (#150), the first three on and the timed landing notice off; it
reads no clock of its own, logs nothing, keeps only two bare numbers in the
preferences, and every member it reads of the view model and of an aircraft is
one the real files have.

Where swiftc is installed the second part compiles the real files for the Mac
(Watch.swift, WatchRules.swift, WatchFile.swift, WatchList.swift,
NotableGroups.swift, WatchMatch.swift, FlightSearch.swift and WatchTracker.swift,
with the shared Aircraft.swift and Geo.swift) beside stand-ins for the view
model, the aircraft on screen, the route lookup, the flight lookup and the
tables, and drives the tracker with a clock and answers of the test's own. It
is built twice: as it is, with the first three switches and the airline's
times on, and from a copy with every switch off, so what the switches hold
back is held as well. The airline's times (docs/flight-lookups.md, design 4.3
to 4.5) are driven through the stand-in flight lookup: one lookup a tick, the
waits after a refusal and after an empty answer, the news of a change told
once and by role (in the list and on the page, never a banner over the
map), nothing told of what the card showed, the schedules dropped when the
phone may no longer look up flights and six days after the relay's fetch
for every role, a cancelled flight asked about nowhere, nothing of a lookup
put into what the map draws (airports, path, callsign), and no aircraft
ever picked by a schedule: only the person's callsign matches. The build as it is also runs a whole
UTC day for one, three and ten watched flights, with and without a radar,
and counts the questions asked in each hour and in the day.

Nothing here asks a real service, and every flight, airport and aircraft is
made up.

Run: python3 tests/test_app_watch_tracker.py
"""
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
TRACKER = MODELS / "WatchTracker.swift"
TABLE = ROOT / "shared/notable-groups.json"
REAL = ["Watch.swift", "WatchRules.swift", "WatchFile.swift", "WatchList.swift", "NotableGroups.swift", "WatchMatch.swift",
        "FlightSearch.swift"]
SWITCHES = ["routeLookupForAbsentFlights", "asksNetwork", "tailWatches", "timedLandingNotice"]
# The answers to the privacy review's questions 1 to 4 (#150).
ANSWERS = {"routeLookupForAbsentFlights": True, "asksNetwork": True, "tailWatches": True, "timedLandingNotice": False}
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


raw = TRACKER.read_text()
src = code(raw)

# ---- what the file may know -----------------------------------------------------------------
for name in SWITCHES:
    want = "true" if ANSWERS[name] else "false"
    check(re.search(r"static let %s = %s\b" % (name, want), src) is not None,
          "the switch %s is %s, as the privacy review settled" % (name, "on" if ANSWERS[name] else "off"))

# docs/privacy.md says what the app does with the switches as they are: a
# switch is turned on in the same change that puts its words in the page.
privacy = " ".join((ROOT / "docs/privacy.md").read_text().split())
OFF_WORDS = {
    "routeLookupForAbsentFlights": "Adding a flight sends no one its number or callsign.",
    "asksNetwork": "Until a flight is found the app asks the network for nothing more",
    "tailWatches": None,
    "timedLandingNotice": "The app raises no notification for a watched flight and asks for no permission.",
}
ON_WORDS = {
    "routeLookupForAbsentFlights": "asks the relay for that flight's route",
    "asksNetwork": "areas the map isn't showing",
    "tailWatches": "An aircraft you want alerts for",
    "timedLandingNotice": "The app sets one notification for a watched flight",
}
check("**Flights you watch**" in privacy and "left out of the iPhone's backups" in privacy,
      "the privacy page has the watched flights, and says they are kept out of backups")
for name, off_words in OFF_WORDS.items():
    off = re.search(r"static let %s = false\b" % name, src) is not None
    said_on = ON_WORDS[name] in privacy
    said_off = off_words is None or off_words in privacy
    check(said_on != off and (said_off == off or off_words is None),
          "the privacy page's words match the switch %s (%s)" % (name, "off" if off else "on"))
rules_page = " ".join((ROOT / "docs/watch-rules.md").read_text().split())
check("or one that was asked on that flight's behalf and came back whole" in rules_page
      and "no answer has held it for 720 s" in rules_page and "static let silentAfterS = 2 * WatchBudget.budgetAloneAirborneS" in src,
      "the rules page says when a phone takes a flight as silent: an answer asked for it that lacks it, or 12 minutes unheard")
check("another follow is given up after half an hour" in privacy and "picks the follow up again when the app is reopened" in privacy
      and "every five minutes while it stays open" in privacy,
      "the privacy page says how a watched flight's follow differs from any other, and when a flight is removed")
check(re.findall(r"^\s*import (\w+)", src, re.M) == ["Foundation", "Combine", "CryptoKit", "UserNotifications", "UIKit"]
      and "#if canImport(UIKit)\nimport UIKit\n#endif" in src,
      "it imports Foundation, Combine, CryptoKit and UserNotifications, and UIKit where there is one")
check(not re.search(r"\bDate\(\)|\bDate\.now\b|timeIntervalSinceNow|CFAbsoluteTimeGetCurrent", src),
      "it reads no clock of its own: tick is given the time, and the rest asks `clock`")
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", src), "it logs nothing at all")
for word in ("RelayClient", "URLSession", "fetchView"):
    check(word not in raw, "it does not name %s" % word)
check("antenna: !p.isNetwork, labelled: p.fromFeed" in src,
      "an aircraft on screen is the antenna's when it is not the network's, and labelled when the radar's feed labelled it")
check(src.count("a.antenna = false") == 1 and src.count("a.labelled = false") == 1
      and "a.antenna = false" in body(src, "private func answered("),
      "an aircraft from the tracker's own question is never the antenna's and never labelled")

# the preferences hold a day and a count, and nothing else (the privacy review, F8)
sets = re.findall(r"defaults\.set\(([^,]+), forKey: ([^)]+)\)", src)
check(sorted(sets) == [("budget.day", "Self.asksDayKey"), ("budget.used", "Self.asksUsedKey"), ("last", "Self.asksLastKey")]
      and "if let last = budget.last { defaults.set(last, forKey: Self.asksLastKey) }" in src,
      "the preferences get three bare numbers, the day, the count and the last question's time: %s" % sets)
check("UserDefaults.standard" not in src.replace("defaults: UserDefaults = .standard", "") and "stratoscan.follow" not in raw,
      "nothing else is written to the preferences, and never the follow")
writes = re.findall(r"\.write\(to: [^\n]*\n?[^\n]*", src)
check(len(writes) == 2 and all(".atomic, .completeFileProtectionUntilFirstUserAuthentication" in w for w in writes),
      "its two files (a trail, and its own small one) are written with the watch file's options")
kept = body(src, "private struct Kept")
check(re.findall(r"var (\w+)", kept) == ["v", "follow", "routeAsks", "noRoute", "scheduleAsks", "scheduleHold"]
      and "follow: UUID?" in kept and "[String: [Int]]" in kept
      and "var noRoute: [String]? = nil" in kept and "var scheduleAsks: [String: [Int]]? = nil" in kept
      and "var scheduleHold: [String: Int]? = nil" in kept,
      "its own file holds a watch's id and times, never a position, an address, a callsign or a schedule")

# asking is behind its switch, and goes through the view model alone
check(src.count("model.watchLook(") == 1 and "model.watchLook(" in body(src, "private func askIfDue("),
      "the network is asked in one place")
check(re.search(r"guard let model, asking == nil, asks\(model\) else \{ return \}", body(src, "private func askIfDue(")) is not None
      and "Self.asksNetwork && model.networkOn && !model.isDemo && !model.networkPaused" in body(src, "private func asks("),
      "and only with the switch on, the public network on, no demo, and Sky view not holding the network")
check("isScheduled(w)" in body(src, "private func askIfDue(") and "isScheduledAirline" in body(src, "private func isScheduled("),
      "only a scheduled airline's flight is asked about (F5)")
lookups = [m.start() for m in re.finditer(r"routeClient\.queueLookup\(", src)]
check(len(lookups) == 2 and all("lat: nil, lon: nil" in src[i:i + 80] for i in lookups)
      and "queueLookup" in body(src, "func askRoute(") and "queueLookup" in body(src, "private func retryRoutes("),
      "a route is asked for in two places, with no position")
check("guard routesAsked(for: cs)" in body(src, "func askRoute(") and "guard routesAsked(for: cs)" in body(src, "private func retryRoutes(")
      and "guard Self.routeLookupForAbsentFlights" in body(src, "private func routesAsked("),
      "both behind the switch and the scheduled-airline rule")
check("queueLookup" not in body(src, "func routeAnswer(") and "queueLookup" not in body(src, "func myFlight("),
      "reading an answer asks nothing, and 'Track this flight' sends no lookup")
check("model.routeClient.answer(for: plane)" in body(src, "func myFlight(") and "routeClient.cache[plane.cs]" not in src,
      "'Track this flight' takes the route as judged against the aircraft's own position, never an unjudged answer as fitting")
for fn in ("private func planNotices(", "private func clearNotices(", "private func dropNotice("):
    check(re.search(r"\{\s*guard Self\.timedLandingNotice", body(src, fn)) is not None, "%s does nothing while its switch is off" % fn.split("(")[0])
check(src.count("UNUserNotificationCenter") == len(re.findall("UNUserNotificationCenter", body(src, "private func planNotices(") + body(src, "private func clearNotices("))),
      "no notification is touched anywhere else")
notice = body(src, "private func planNotices(")
check('content.title = "Your flight should be landing about now"' in notice and "name(of:" not in notice and "callsign" not in notice
      and re.findall(r"content\.userInfo = \[([^\]]*)\]", notice) == ['"watch": d.watch.uuidString'],
      "the notice names no flight, and carries only the watch's id (F17)")
# an alert from the radar is shown under the moment's own key: a request with
# that identifier here would replace it, or be replaced by it (#158)
check('nonisolated static func noticeID(_ watch: UUID) -> String { "landing-due-" + watch.uuidString }' in src
      and "due.append((Self.noticeID(id), id," in notice and "clearNotices([Self.noticeID(w.id)])" in body(src, "private func dropNotice("),
      "the notice has an identifier of its own")
LOCAL = [p for d in ("StratoScan", "Shared", "StratoScanNotificationService") for p in sorted((IOS / d).rglob("*.swift"))]
asked = [(p.name, a) for p in LOCAL for a in re.findall(r"UNNotificationRequest\(identifier: ([^,]+),", code(p.read_text()))]
check(("WatchTracker.swift", "d.id") in asked and src.count("momentKey(") == 1 and "momentKey(" in body(src, "private func banner(for fired: Watch.Fired")
      and not any(re.search(r"key|fired|banner", a, re.I) for _, a in asked),
      "no local notification is asked for under a moment's bare key: %s" % asked)

# ---- every member it reads is one the real files have ---------------------------------------
vm = code((IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text())
ps = code((MODELS / "PlaneState.swift").read_text())
rc = code((IOS / "StratoScan/Networking/RouteLookupClient.swift").read_text())
nf = code((IOS / "Shared/NetworkFeed.swift").read_text())
used = sorted(set(re.findall(r"\bmodel\??\.(\w+)", src)) - {"flatMap"})
missing = [m for m in used if not re.search(r"\b(?:var|let|func) %s\b" % m, vm)]
check(len(used) >= 20 and not missing, "the view model has all %d members the tracker reads%s" % (len(used), ": " + ", ".join(missing) if missing else ""))
for decl in ("var onTick: (() -> Void)?", "var watchMarks: [WatchMark]", "func watchLook(around at: Coordinate) async -> NetworkFeed.Look?",
             "func viewCovers(_ at: Coordinate, reach: Double) -> Bool", "func follow(_ hex: String)", "func stopFollowing()",
             "func isHidden(_ hex: String) -> Bool", "func plane(_ hex: String) -> PlaneState?", "let routeClient = RouteLookupClient()",
             "let ringNm: Double"):
    check(decl in vm, "RadarViewModel: %s" % decl)
check(re.search(r"func followWatched\(_ fix: FollowedFix\)", vm) is not None, "RadarViewModel: followWatched(_:)")
fix = body(vm, "struct FollowedFix")
check(re.findall(r"(?:let|var) (\w+):", fix) == ["hex", "cs", "lat", "lon", "track", "speed", "at", "seenAt", "searchingSince", "rangeNm", "centred"],
      "a kept follow has the fields the tracker fills")
plane_used = sorted(set(re.findall(r"\b(?:p|plane|fix)\.(\w+)", src)) - {"hex"})
plane_missing = [m for m in plane_used if not re.search(r"\b(?:var|let) %s\b" % m, ps)]
check(len(plane_used) >= 12 and not plane_missing, "an aircraft on screen has all %d fields the tracker reads%s"
      % (len(plane_used), ": " + ", ".join(plane_missing) if plane_missing else ""))
check("private(set) var cache: [String: FeedRoute?]" in rc and "func queueLookup(callsign: String, lat: Double?, lon: Double?)" in rc
      and "func forget(callsign: String)" in rc, "the route lookup has the answers, the question and the forgetting the tracker uses")
look = body(nf, "struct Look")
check(all(("var %s" % f) in look for f in ("aircraft: [Item]?", "busy", "partial", "quota", "retryAfterS: Double?"))
      and "struct Item { let raw: RawAircraft; let extra: Extra; let reportedAt: Date }" in nf,
      "a look has the fields the tracker reads")

# ---- the airline's times (design 4.3 to 4.5) --------------------------------------------------
check("static let scheduleLookups = FlightSearch.looksUpTimes" in src and "static let looksUpTimes = false" in (MODELS / "FlightSearch.swift").read_text(),
      "the airline's times are off, by the app's one switch for them")
fc = code((IOS / "StratoScan/Networking/FlightLookupClient.swift").read_text())
client_used = sorted(set(re.findall(r"\b(?:flightClient|client)\.(\w+)", src)))
client_missing = [m for m in client_used if not re.search(r"\b(?:var|let|func) %s\b" % m, fc)]
check(set(client_used) >= {"find", "forget", "refreshStatus", "available", "status", "hasRadar"} and not client_missing,
      "the flight lookup has every member the tracker reads (%s)%s" % (", ".join(client_used), ": missing " + ", ".join(client_missing) if client_missing else ""))
check("let flightClient = FlightLookupClient()" in vm, "RadarViewModel owns the flight lookup")
finds = [m.start() for m in re.finditer(r"\.find\(number:", src)]
check(len(finds) == 1 and "forWatch: true" in src[finds[0]:finds[0] + 120] and ".find(number:" in body(src, "private func lookUp("),
      "a saved flight's times are asked for in one place, marked as a saved flight's refresh")
check(re.search(r"guard Self\.scheduleLookups, let model, lookingUp == nil else \{ return \}", body(src, "private func lookUpIfDue(")) is not None
      and "Self.scheduleLookups && (model?.flightClient.available ?? false)" in body(src, "private var flightTimesOn"),
      "and only with its switch on and the flight lookup available")
due = body(src, "private func lookUpIfDue(")
check("FlightSearch.refreshDue(w, now: now, daysAhead: daysAhead)" in due and "FlightSearch.refreshesADay" in due
      and "Self.scheduleAskGapS" in due and "if let best { lookUp(best.w, now: now) }" in due,
      "one flight a tick, when the freshness table says, under a day's ceiling and a gap")
check("static let scheduleWaitMinS = 300" in src and "max(Self.scheduleWaitMinS, retryAfter ?? 0)" in body(src, "private func lookedUp(")
      and "budget." not in body(src, "private func lookedUp("),
      "a refusal waits the relay's Retry-After, at least five minutes, and never touches the network's own waits")
check("forget()" in body(src, "func dropSchedules(") and "w.schedule = nil" in body(src, "func dropSchedules(")
      and "w.lookup = nil" in body(src, "func dropSchedules(") and "save(now: now, urgent: true)" in body(src, "func dropSchedules("),
      "dropping the schedules clears every watch's schedule and lookup in one write and forgets the remembered status")
check("FlightSearch.keepSchedule(w, now: now)" in body(src, "private func dropOldSchedules(")
      and "FlightSearch.keepLookup(w, now: now)" in body(src, "private func dropOldSchedules(")
      and "role" not in body(src, "private func dropOldSchedules(")
      and "if dropOldSchedules(now: now) { urgent = true }" in body(src, "func tick("),
      "every tick drops the schedules and lookups the phone may no longer keep, whatever the role")
check("!cancelled(w)" in body(src, "private func askIfDue(") and "!cancelled(w)" in body(src, "private func isLookedFor("),
      "a cancelled flight is asked about nowhere")
check("w.schedule" not in body(src, "private func fillRoutes(") and "w.schedule" not in body(src, "private func retryRoutes(")
      and "retryRoutes(now: now)" in body(src, "private func add(_ leg: FlightSearch.Leg"),
      "a flight with the airline's schedule takes its route from the route lookup, as a typed one: never from AeroDataBox")
check("plannedHex" not in body(src, "private func choose(") and not re.search(r"\bm\.hex = [^\n]*planned", src)
      and not re.search(r"matched\??\.hex = [^\n]*planned", src),
      "the planned aircraft is never put into matched by the tracker: only the rules match it")
ps_store = code((IOS / "StratoScan/Pairing/PairingStore.swift").read_text())
check("if listed.isEmpty || radars.count != before {" in body(ps_store, "func refresh()")
      and "NotificationCenter.default.post(name: WatchTracker.noPairings, object: nil)" in body(ps_store, "func refresh()")
      and "NotificationCenter.default.post(name: WatchTracker.noPairings, object: nil)" in body(ps_store, "func unpair(_ radar: Radar)")
      and "if radars.isEmpty" not in body(ps_store, "func unpair(_ radar: Radar)")
      and "NotificationCenter.default.publisher(for: Self.noPairings)" in body(src, "func attach(")
      and "self?.dropSchedules()" in body(src, "func attach("),
      "on any unpairing, and when the relay lists no radar, the pairings tell the tracker, which drops every schedule")
check("askFlightStatus()" in body(src, "func cameToFront(") and "askFlightStatus()" in body(src, "func attach(")
      and "await client.refreshStatus()" in body(src, "private func askFlightStatus("),
      "the relay's status is asked when the app opens and comes to the front")
check(re.search(r"case schedule\(FlightSearch\.Change\)", src) is None and "struct News: Identifiable, Equatable" in src
      and "news.append(n)" in body(src, "private func tell("),
      "a schedule change is news for the list and the page, never a banner over the map")

# ---- the compiled checks --------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
    print("\n%d FAILED" % fails if fails else "\nall passed")
    sys.exit(1 if fails else 0)

FAKES = r'''import Foundation

// Stand-ins for what the tracker reads of the rest of the app. Each holds
// only the members it reads, under the real names.

struct Airline { let name: String; let iata: String }
enum AirlineTable {
    // made-up airlines, and one the app leaves out of what may be asked about
    static let byICAO: [String: Airline] = [
        "XXX": Airline(name: "Example Air", iata: "XX"),
        "QQQ": Airline(name: "Sample Air", iata: "QQ"),
        "EJA": Airline(name: "Left out", iata: "EJ"),
    ]
}

struct Airport { let iata: String; let icao: String; let coordinate: Coordinate }
enum AirportTable {
    static let all = [
        Airport(iata: "QQA", icao: "KQQA", coordinate: Coordinate(lat: 33.5, lon: -84.5)),
        Airport(iata: "QQB", icao: "KQQB", coordinate: Coordinate(lat: 35.0, lon: -81.0)),
        Airport(iata: "RDU", icao: "KRDU", coordinate: Coordinate(lat: 35.8776, lon: -78.7875)),
    ]
    static func byCode(_ code: String) -> Airport? { all.first { $0.iata == code.uppercased() || $0.icao == code.uppercased() } }
}

enum NetworkFeed {
    struct Extra { let hex: String; let r: String?; let t: String? }
    struct Item { let raw: RawAircraft; let extra: Extra; let reportedAt: Date }
    struct Look {
        var aircraft: [Item]?
        var busy = false
        var partial = false
        var fromRadar = false
        var quota = false
        var retryAfterS: Double? = nil
    }
}

extension NotableGroups {
    static let shared: NotableGroups = (try? Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1])))
        .flatMap { parse($0) } ?? .empty
}

final class PlaneState {
    let hex: String
    var cs = ""
    var alt: Altitude = .unknown
    var realHdg: Double?
    var speed: Double?
    var lat: Double?
    var lon: Double?
    var fixAt: Date?
    var lastSeen = Date(timeIntervalSince1970: 0)
    var isNetwork = false
    var fromFeed = false
    var feedRoute: FeedRoute?
    var reg: String?
    var vrate: Double?
    var rare: FeedRare?
    var notable: FeedNotable?
    var dbFlags: Int?
    struct Fix { let lat: Double; let lon: Double; let altFt: Double; let at: Date }
    var history: [Fix] = []
    init(hex: String) { self.hex = hex }
}

@MainActor
final class RouteLookupClient {
    var cache: [String: FeedRoute?] = [:]
    var asked: [String] = []
    var positions = 0
    var forgot: [String] = []
    func queueLookup(callsign: String, lat: Double?, lon: Double?) {
        guard cache[callsign] == nil else { return }
        asked.append(callsign)
        if lat != nil || lon != nil { positions += 1 }
    }
    func forget(callsign: String) {
        forgot.append(callsign)
        if case .some(.none) = cache[callsign] { cache[callsign] = nil }
    }
    func answer(for p: PlaneState) -> FeedRoute? { p.feedRoute ?? (cache[p.cs] ?? nil) }
}

/// The flight lookup: the real one's members, answered by the test.
@MainActor
final class FlightLookupClient {
    enum Outcome: Equatable {
        case answer(FlightSearch.Answer)
        case refused(reason: String, words: String, retryAfter: Int?, resets: Int?, resumes: String?)
        case notEnabled
        case noAnswer
    }
    enum Status: Equatable {
        case unknown
        case enabled(route: Bool, nearOnly: Bool, daysAhead: Int)
        case unavailable(String)
        case notEnabled
    }
    var status: Status = .unknown
    var hasRadar = false
    /// The Settings switch and not the demo, in the stand-in.
    var switchOn = true
    var available: Bool {
        guard switchOn, hasRadar, case .enabled = status else { return false }
        return true
    }

    // the stand-in's own: what was asked, and the answers
    var finds: [String] = []
    var findTimes: [Int] = []
    var replies: [Outcome] = []
    var reply: ((String, String) -> Outcome)?
    var statusAsks = 0
    var forgot = 0
    func refreshStatus(force: Bool = false) async { statusAsks += 1 }
    func forget() { forgot += 1; status = .unknown }
    func find(number: String, date: String, by: String, forWatch: Bool) async -> Outcome {
        finds.append("\(number)|\(date)|\(by)|\(forWatch)")
        findTimes.append(Clock.t)
        await Task.yield()
        if let reply { return reply(number, date) }
        return replies.isEmpty ? .noAnswer : replies.removeFirst()
    }
}

@MainActor
final class RadarViewModel {
    struct FollowedFix: Codable, Equatable {
        let hex: String
        var cs: String
        var lat: Double
        var lon: Double
        var track: Double?
        var speed: Double?
        var at: Date
        var seenAt: Date
        var searchingSince: Date?
        var rangeNm: Double
        var centred: Bool? = nil
    }
    static let followMaxS: TimeInterval = 2 * 3600
    var hasRadar = false
    var home: Coordinate?
    var me: Coordinate?
    var networkOn = true
    var isDemo = false
    var networkPaused = false
    var connected = false
    let ringNm: Double = 20
    var rangeNm: Double = 20
    var planes: [String: PlaneState] = [:]
    var viewNetwork: [String: PlaneState] = [:]
    var nearMe: [String: PlaneState] = [:]
    var followHex: String?
    var followSearching = false
    var selectedHex: String?
    var watchMarks: [WatchMark] = []
    var onTick: (() -> Void)?
    let routeClient = RouteLookupClient()
    let flightClient = FlightLookupClient()

    // the stand-in's own: what the view covers, what was asked, what is answered
    var covers = false
    var looks: [Coordinate] = []
    /// When each question was asked, by the test's clock.
    var lookTimes: [Int] = []
    var answers: [NetworkFeed.Look?] = []
    /// When set, every question is answered by this instead.
    var answer: ((Coordinate) -> NetworkFeed.Look)?
    var watched: [FollowedFix] = []
    var stopped = 0

    func follow(_ hex: String) { if !isHidden(hex) { followHex = hex } }
    func leaveTogether() {}
    func stopFollowing() { followHex = nil; stopped += 1 }
    func isHidden(_ hex: String) -> Bool {
        [planes[hex], viewNetwork[hex], nearMe[hex]].contains { WatchRules.isHidden(dbFlags: $0?.dbFlags) }
    }
    func plane(_ hex: String) -> PlaneState? { planes[hex] ?? viewNetwork[hex] ?? nearMe[hex] }
    func watchLook(around at: Coordinate) async -> NetworkFeed.Look? {
        guard networkOn, !isDemo, !networkPaused else { return nil }
        looks.append(at)
        lookTimes.append(Clock.t)
        await Task.yield()
        if let answer { return answer(at) }
        return answers.isEmpty ? NetworkFeed.Look(aircraft: []) : answers.removeFirst()
    }
    func viewCovers(_ at: Coordinate, reach: Double) -> Bool { covers }
    @discardableResult
    func followWatched(_ fix: FollowedFix) -> Bool {
        watched.append(fix)
        followHex = fix.hex
        return true
    }
}
'''

MAIN = r'''import Foundation

// args: the groups table, a work directory
let work = URL(fileURLWithPath: CommandLine.arguments[2])
let ON = WatchTracker.asksNetwork
var failed = 0
func check(_ ok: Bool, _ what: String) {
    print((ok ? "ok   " : "FAIL ") + (ON ? "on: " : "off: ") + what)
    if !ok { failed += 1 }
}

@MainActor enum Clock { static var t = 0 }

// The made-up route: QQA to RDU, and noon of the day at QQA.
let O = [33.5, -84.5], D = [35.8776, -78.7875]
let L = WatchMatch.distanceNm(O, D)
let NOON = 1_768_003_200 + 20_280 + 43_200
func along(_ nm: Double) -> [Double] { WatchMatch.toward(O, D, nm: nm) }

/// Preferences kept in memory: nothing of a test reaches the Mac's own.
final class MemoryDefaults: UserDefaults {
    var store: [String: Any] = [:]
    init() { super.init(suiteName: "stratoscan-watch-tracker-test")! }
    override func object(forKey defaultName: String) -> Any? { store[defaultName] }
    override func set(_ value: Any?, forKey defaultName: String) { store[defaultName] = value }
    override func set(_ value: Int, forKey defaultName: String) { store[defaultName] = value }
    override func removeObject(forKey defaultName: String) { store[defaultName] = nil }
}

@MainActor
final class World {
    let dir: URL
    let defaults: MemoryDefaults
    let list: WatchList
    let model = RadarViewModel()
    let tracker: WatchTracker

    /// `capped`: the day's questions are used up, so that only what the app
    /// already has is at work.
    init(_ name: String, again from: World? = nil, attach: Bool = true, capped: Bool = false) {
        dir = from?.dir ?? work.appendingPathComponent(name, isDirectory: true)
        defaults = from?.defaults ?? MemoryDefaults()
        if capped {
            defaults.set(Clock.t / 86_400, forKey: WatchTracker.asksDayKey)
            defaults.set(1_000, forKey: WatchTracker.asksUsedKey)
        }
        list = WatchList(file: WatchFile(directory: dir), now: Clock.t)
        tracker = WatchTracker(directory: dir, defaults: defaults, clock: { MainActor.assumeIsolated { Clock.t } })
        if attach { self.attach() }
    }
    private(set) var attached = false
    func attach() { attached = true; tracker.attach(list: list, model: model) }
    func tick() async {
        tracker.tick(now: Clock.t)
        await tracker.asking?.value
        await tracker.lookingUp?.value
    }

    @discardableResult
    func flight(callsign: String = "XXX123", number: String = "XX123", moments: [Watch.Moment] = [.tookOff, .approach, .landed],
                route: Bool = true, place: Watch.Place.Kind = .me) -> UUID {
        var m: Watch.Matched?
        if route {
            var x = Watch.Matched(origin: "QQA", destination: "RDU")
            x.originPos = O
            x.destinationPos = D
            m = x
        }
        let made = list.add(target: .init(kind: .flight, number: number, date: "2026-01-10", callsign: callsign),
                            role: .meeting, place: .init(kind: place), moments: moments, dbFlags: nil, rarePrivate: nil,
                            category: nil, matched: m, groups: .shared, now: Clock.t)
        guard case .added(let w) = made else { fatalError("the watch was not added") }
        return w.id
    }
    @discardableResult
    func tail(_ hex: String, reg: String = "N12345") -> UUID {
        let made = list.add(target: .init(kind: .aircraft, hex: hex, reg: reg), place: .init(kind: .radar), moments: [.near],
                            dbFlags: 0, rarePrivate: nil, category: nil, matched: nil, groups: .shared, now: Clock.t)
        guard case .added(let w) = made else { fatalError("the watch was not added") }
        return w.id
    }
    func saved(_ id: UUID) -> Watch? { list.watches.first { $0.id == id } }
    var trailFile: (UUID) -> URL { { self.dir.appendingPathComponent("trails").appendingPathComponent($0.uuidString + ".json") } }
    var kept: String { (try? String(contentsOf: dir.appendingPathComponent("tracker.json"), encoding: .utf8)) ?? "" }
}

@MainActor
func plane(_ hex: String, _ cs: String, at p: [Double], alt: Altitude = .ground, gs: Double? = 0, track: Double? = nil,
           vrate: Double? = nil, network: Bool = true, fromFeed: Bool = false, age: Int = 0) -> PlaneState {
    let s = PlaneState(hex: hex)
    s.cs = cs
    s.lat = p[0]
    s.lon = p[1]
    s.alt = alt
    s.speed = gs
    s.realHdg = track
    s.vrate = vrate
    s.isNetwork = network
    s.fromFeed = fromFeed
    s.lastSeen = Date(timeIntervalSince1970: TimeInterval(Clock.t))
    s.fixAt = Date(timeIntervalSince1970: TimeInterval(Clock.t - age))
    s.dbFlags = 0
    return s
}

/// An aircraft in one of the network's own answers: the relay's keys, and no source.
@MainActor
func item(_ hex: String, _ cs: String, at p: [Double], alt: String, gs: Double = 0, track: Double? = nil, rate: Double? = nil,
          age: Int = 2, flags: Int = 0) -> NetworkFeed.Item {
    var json = "{\"hex\":\"\(hex)\",\"flight\":\"\(cs)\",\"lat\":\(p[0]),\"lon\":\(p[1]),\"alt_baro\":\(alt),\"gs\":\(gs),\"seen_pos\":\(age),\"dbFlags\":\(flags)"
    if let track { json += ",\"track\":\(track)" }
    if let rate { json += ",\"baro_rate\":\(rate)" }
    json += "}"
    let raw = try! JSONDecoder().decode(RawAircraft.self, from: Data(json.utf8))
    return NetworkFeed.Item(raw: raw, extra: .init(hex: hex, r: nil, t: nil), reportedAt: Date(timeIntervalSince1970: TimeInterval(Clock.t - age)))
}

func near(_ a: Double?, _ b: Double, _ by: Double = 0.5) -> Bool { a.map { abs($0 - b) <= by } ?? false }
func moment(_ b: WatchTracker.Banner?) -> Watch.Fired? {
    if case .moment(let f)? = b?.kind { return f }
    return nil
}

// ---- a flight known from the radar's alert alone, never heard by the phone -----------------------
@MainActor
func fromAnAlert() async {
    Clock.t = NOON
    let w = World("alerted")
    func told(_ moment: Watch.Moment, secret: String) -> UUID {
        var x = Watch.Matched(origin: "QQA", destination: "RDU")
        x.originPos = O
        x.destinationPos = D
        x.hex = "a00001"
        x.state = moment == .approach ? .approach : moment == .landed ? .probablyLanded : .airborne
        x.firstMatchedAt = NOON
        if moment == .landed { x.landedAt = NOON } else { x.airborneAt = NOON; x.lastSeenAt = NOON }
        x.fired = [.init(moment: moment, at: NOON)]
        let made = w.list.add(target: .init(kind: .flight, number: secret, date: "2026-01-10", callsign: secret), role: .meeting,
                              place: .init(kind: .me), moments: [.landed], dbFlags: nil, rarePrivate: nil, category: nil,
                              matched: x, groups: .shared, now: Clock.t)
        guard case .added(let made) = made else { fatalError("the watch was not added") }
        return made.id
    }
    let id = told(.tookOff, secret: "XXX123")
    for _ in 0..<70 {
        await w.tick()
        Clock.t += 1
    }
    check((w.model.looks.contains { near($0.lat, D[0], 0.001) } || !WatchTracker.asksNetwork) && w.tracker.current(id)?.matched?.state == .airborne,
          "in the air by an alert's word, it is looked for at its destination too, not at its origin alone (\(w.model.looks.map(\.lat)))")
    check(w.tracker.canLookAgain(id) == WatchTracker.asksNetwork, "'Look again' is offered while where it is is not known")
    let down = told(.landed, secret: "XXX124")
    Clock.t = NOON + 1800
    await w.tick()
    check(w.tracker.current(id)?.matched?.state == .airborne, "it is in the air for as long as it takes to fly there")
    Clock.t = NOON + 3000
    await w.tick()
    check(w.tracker.current(down)?.matched?.state == .probablyLanded, "a probable landing stays one, tick after tick")
    Clock.t = NOON + WatchMatch.round(L / 450 * 3600) + 1801
    await w.tick()
    check(w.tracker.current(id)?.matched?.state == .lost, "and lost half an hour after that, by the clock, though no position of it was ever heard")
}

// ---- a flight, start to finish, from what the map already shows ---------------------------------
@MainActor
func wholeFlight() async {
    Clock.t = NOON
    let w = World("whole", capped: true)
    let id = w.flight()
    await w.tick()
    check(w.tracker.status[id] == .notAsking, "a flight not found yet says so: \(String(describing: w.tracker.status[id]))")
    check(w.model.watchMarks.isEmpty && w.tracker.banner == nil, "and has nothing on the map")

    // at the gate, in the view's network answer
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX0123 ", at: O)
    await w.tick()
    let first = w.saved(id)?.matched
    check(first?.hex == "a00001" && first?.callsign == "XXX123" && first?.firstMatchedAt == NOON && first?.state == .waiting,
          "at the gate it is found, and saved at once")
    check(w.tracker.status[id] == .found && w.tracker.doubts[id] == nil, "its row is the watch's own")
    let mark = w.tracker.mark(of: id)
    check(mark?.hex == "a00001" && mark?.name == "XX 123" && mark?.tag == "XXX123" && mark?.state == .waiting
          && mark?.estimated == false && mark?.pathShown == false, "the map has its mark: named as typed, tagged with the callsign")
    check(first?.last?.antenna == false, "the network's word is not the antenna's")

    // it takes off
    Clock.t += 600
    let track = WatchMatch.bearingDeg(along(5), D)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180, track: track, vrate: 2000, age: 2)
    await w.tick()
    let b = w.tracker.banner
    check(moment(b)?.moment == .tookOff && moment(b)?.at == Clock.t - 2 && moment(b)?.timeEstimated != true
          && b?.name == "XX 123" && b?.origin == "QQA" && b?.destination == "RDU" && b?.hex == "a00001" && b?.watch == id,
          "taking off raises a banner, with the flight as typed and where it flies")
    let key = WatchMatch.momentKey(secret: w.saved(id)!.secret, moment: .tookOff, hex: "a00001", at: Clock.t - 2, hmac: WatchTracker.hmac)
    check(b?.id == key && key.count == 22, "the banner's id is the moment's bare key")
    check(w.saved(id)?.matched?.fired?.map(\.moment) == [.tookOff] && w.saved(id)?.matched?.state == .airborne,
          "the moment is saved at once")
    let up = w.tracker.mark(of: id)
    check(up?.state == .airborne && up?.pathShown == true && up?.destination == D && near(up?.leftNm, L - 5, 1)
          && (up?.etaS ?? 0) > 2400, "in the air the mark has the path, the distance left and a time")

    // the time to go: not at the speed of the climb (2026-12-27)
    let gate = [35.8776, -78.7875], far = [47.449, -122.309], short = [33.6367, -84.4281]
    func shown(_ nm: Double, _ gs: Double?, from o: [Double]? = gate, to d: [Double] = far, climb: Double = 0) -> Double {
        let p = WatchMatch.destination(from: gate, bearing: WatchMatch.bearingDeg(gate, d), nm: nm)
        let h = Watch.Heard(lat: p[0], lon: p[1], ground: false, gs: gs, vrate: climb, at: 0, antenna: false)
        return Double(WatchTracker.shownEta(last: h, origin: o, destination: d) ?? -3600) / 3600
    }
    check((4.2...4.8).contains(shown(3, 200)), "just off, at 200 kt with 2,000 nm to go: about four and a half hours, not ten: \(shown(3, 200))")
    check((4.2...5.4).contains(shown(75, 330)), "and still about right halfway up")
    check(abs(shown(1000, 380) - (WatchMatch.distanceNm(gate, far) - 1000) / 380) < 0.2 && shown(1000, 500) < shown(1000, 380), "from 150 nm out it goes by the aircraft's own speed")
    check(shown(3, 520) < shown(3, 450), "a faster aircraft is never slowed down")
    check(abs(shown(105, 250, to: short) - (WatchMatch.distanceNm(gate, short) - 105) / 250) < 0.2, "on a short route its own speed counts sooner: \(shown(105, 250, to: short))")
    check(shown(3, 200, from: nil, climb: 2000) < 5 && shown(3, 200, from: nil) > 9, "with no origin, a climb is what tells")
    check(shown(3, nil) == -1 && shown(3, 20) == -1, "no speed, no time")

    // a position alone is saved at most once a minute
    Clock.t += 10
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5.5), alt: .feet(2500), gs: 220, track: track, vrate: 2000)
    await w.tick()
    check(w.saved(id)?.matched?.last?.at == Clock.t - 10 - 2 && w.tracker.current(id)?.matched?.last?.at == Clock.t,
          "ten seconds on, the tracker has the new position and the file is not written for it")
    Clock.t += 60
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(9), alt: .feet(6000), gs: 280, track: track, vrate: 1800)
    await w.tick()
    check(w.saved(id)?.matched?.last?.at == Clock.t, "a minute on, it is")
    let trail = WatchTrail.decode((try? Data(contentsOf: w.trailFile(id))) ?? Data())
    check(trail.count == 3 && trail.map(\.at) == [NOON, NOON + 598, NOON + 670] && trail[0].altFt == nil && trail[2].altFt == 6000,
          "its trail is on the phone: the gate, the take-off, and the next position 45 s or more on (\(trail.map(\.at)))")

    // out of everything the app has, and nothing is going to ask about it: by the clock
    w.model.viewNetwork = [:]
    Clock.t += 50
    await w.tick()
    let gone = w.tracker.mark(of: id)
    check(w.tracker.current(id)?.matched?.state == .airborne && gone?.estimated == false
          && near(gone.flatMap { $0.position }.map { WatchMatch.distanceNm(along(9), $0) }, 280.0 * 50 / 3600, 0.5),
          "gone from the map for under a minute, it is still 'in the air', its mark carried on")
    Clock.t += 250
    await w.tick()
    let est = w.tracker.mark(of: id)
    check(w.saved(id)?.matched?.state == .estimated && est?.estimated == true && est?.state == .estimated && est?.pathShown == true
          && near(est.flatMap { $0.position }.map { WatchMatch.distanceNm(along(9), $0) }, 280.0 * 300 / 3600, 1.5),
          "with nothing going to ask about it, it is estimated by the clock, and the mark says so")
    check(w.model.looks.isEmpty, "nothing was asked: it was all from what the app had")

    // heard again near the destination, descending; then down
    Clock.t += 1800
    let near30 = along(L - 30)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: near30, alt: .feet(8000), gs: 250,
                                          track: WatchMatch.bearingDeg(near30, D), vrate: -1200)
    await w.tick()
    check(w.saved(id)?.matched?.state == .approach && w.tracker.mark(of: id)?.estimated == false, "heard again, on approach: no longer an estimate")
    check(moment(w.tracker.banner)?.moment == .tookOff, "a banner still showing is not pushed out")
    Clock.t += 480
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(L - 2), alt: .feet(600), gs: 130,
                                          track: WatchMatch.bearingDeg(along(L - 2), D), vrate: -700)
    await w.tick()
    Clock.t += 120
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: D, alt: .ground, gs: 20)
    await w.tick()
    check(w.saved(id)?.matched?.state == .landed && w.saved(id)?.matched?.landedAt == Clock.t, "down at the destination: landed, saved")
    w.tracker.dismissBanner()
    let second = moment(w.tracker.banner)
    check(second?.moment == .approach && second?.etaS != nil, "the next banner is the approach, with its time")
    w.tracker.dismissBanner()
    let third = moment(w.tracker.banner)
    check(third?.moment == .landed && third?.certain == true && third?.timeEstimated != true && w.tracker.banner?.over == false,
          "then the landing, seen")
    w.tracker.dismissBanner()
    check(w.tracker.banner == nil, "and then none")
    let end = w.tracker.mark(of: id)
    check(end?.state == .landed && end?.pathShown == false && end?.etaS == nil && end?.leftNm == nil && (end?.trail.count ?? 0) >= 5,
          "landed, the mark keeps the trail and has no path or time")

    // later frames change nothing, and a moment is never raised twice
    Clock.t += 600
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX456", at: along(L - 40), alt: .feet(9000), gs: 300, track: 250, vrate: 1500)
    let before = w.saved(id)
    await w.tick()
    check(w.saved(id) == before && w.tracker.banner == nil, "its aircraft's next flight changes nothing")

    // the app leaves the front: the trail is written whole
    w.tracker.leftFront()
    let whole = WatchTrail.decode((try? Data(contentsOf: w.trailFile(id))) ?? Data())
    check(whole.count == end?.trail.count, "leaving the front writes the trail")
    let names = (try? FileManager.default.contentsOfDirectory(atPath: w.dir.path))?.sorted() ?? []
    check(names == ["trails", "watches.json"], "the folder holds the watches and the trails: \(names)")

    // removed: its trail goes with it
    w.list.remove(id)
    check(!FileManager.default.fileExists(atPath: w.trailFile(id).path), "removing the flight removes its trail file")
    await w.tick()
    check(w.model.watchMarks.isEmpty && w.tracker.status.isEmpty, "and its mark")
    w.tracker.leftFront()
    check(!FileManager.default.fileExists(atPath: w.trailFile(id).path), "and nothing writes it back")
}

// ---- which one is it ----------------------------------------------------------------------------
@MainActor
func picking() async {
    Clock.t = NOON
    let w = World("pick")
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    w.model.viewNetwork["a00002"] = plane("a00002", "XXX123", at: [O[0] + 0.05, O[1]])
    let hidden = plane("a00003", "XXX123", at: [O[0], O[1] + 0.05])
    hidden.dbFlags = 8
    w.model.viewNetwork["a00003"] = hidden
    await w.tick()
    check(w.tracker.doubts[id]?.map(\.hex) == ["a00001", "a00002"] && w.tracker.status[id] == .doubtful(.several)
          && w.saved(id)?.matched?.hex == nil, "two aircraft with the callsign: the person is asked, and a hidden one is never offered")
    check(w.model.looks.isEmpty, "nothing is asked of the network while the person is choosing")
    w.tracker.choose(id, hex: "a00009")
    check(!w.tracker.choose(id, hex: "a00009") && w.tracker.doubts[id]?.count == 2, "an aircraft that was not offered cannot be chosen")
    w.tracker.choose(id, hex: nil)
    check(w.saved(id)?.matched?.rejected == ["a00001", "a00002"] && w.tracker.doubts[id] == nil, "none of these: both are turned down, saved")
    await w.tick()
    check(w.tracker.doubts[id] == nil && w.saved(id)?.matched?.hex == nil, "and they are not offered again")

    // a turned-down aircraft that turns out hidden leaves no trace (F12)
    w.model.viewNetwork["a00002"]?.dbFlags = 8
    await w.tick()
    check(w.saved(id)?.matched?.rejected == ["a00001"], "a turned-down aircraft that turns out hidden is taken out of the file")

    // a single late one near midnight would be asked about; one chosen is confirmed
    let v = World("pick2")
    let id2 = v.flight()
    v.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    v.model.viewNetwork["a00002"] = plane("a00002", "XXX123", at: [O[0] + 0.05, O[1]])
    await v.tick()
    v.model.viewNetwork = [:]
    Clock.t += 30
    v.tracker.choose(id2, hex: "a00002")
    let m = v.saved(id2)?.matched
    check(m?.hex == "a00002" && m?.confirmed == true && m?.firstMatchedAt == Clock.t && m?.last?.lat == O[0] + 0.05
          && v.tracker.doubts[id2] == nil && v.tracker.status[id2] == .found,
          "the one chosen is the flight, marked as the person's choice, with where it was when offered")
    Clock.t += 400
    await v.tick()
    check(v.tracker.doubts[id2] == nil, "nothing is left to pick from")

    // "Not this aircraft"
    v.model.viewNetwork["a00002"] = plane("a00002", "XXX123", at: O)
    v.model.followHex = "a00002"
    await v.tick()
    v.tracker.leftFront()
    check(FileManager.default.fileExists(atPath: v.trailFile(id2).path), "it has a trail")
    v.tracker.reject(id2)
    let r = v.saved(id2)?.matched
    check(r?.hex == nil && r?.last == nil && r?.fired == nil && r?.confirmed == nil && r?.rejected == ["a00002"]
          && r?.origin == "QQA" && r?.destinationPos == D, "'Not this aircraft' keeps the route and turns that aircraft down")
    check(!FileManager.default.fileExists(atPath: v.trailFile(id2).path) && v.model.followHex == nil && v.tracker.mark(of: id2) == nil,
          "its trail, its mark and its follow go")
    await v.tick()
    check(v.saved(id2)?.matched?.hex == nil, "and it is not matched again")
}

// ---- an aircraft that turns out hidden ------------------------------------------------------------
@MainActor
func turnsOutHidden() async {
    Clock.t = NOON
    let w = World("hidden")
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await w.tick()
    Clock.t += 600
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180,
                                          track: WatchMatch.bearingDeg(along(5), D), vrate: 2000)
    await w.tick()
    w.tracker.leftFront()
    check(w.saved(id)?.matched?.hex == "a00001" && FileManager.default.fileExists(atPath: w.trailFile(id).path), "a flight in the air, with a trail")
    // the same position, now said to be hidden
    w.model.viewNetwork["a00001"]?.dbFlags = 8
    await w.tick()
    let m = w.saved(id)?.matched
    check(m?.hex == nil && m?.reg == nil && m?.callsign == nil && m?.last == nil && m?.fired == nil && m?.airborneAt == nil
          && m?.state == nil && m?.rejected == nil && m?.origin == "QQA" && m?.destination == "RDU" && m?.originPos == O,
          "it turns out hidden: the watch is back to its route alone, with no trace of the aircraft")
    check(!FileManager.default.fileExists(atPath: w.trailFile(id).path) && w.tracker.mark(of: id) == nil, "its trail file and mark are gone")
    check(w.tracker.status[id] == (ON ? .looking : .notAsking), "the row is looking again, and says nothing of why")
    let text = (try? String(contentsOf: w.dir.appendingPathComponent("watches.json"), encoding: .utf8)) ?? ""
    check(!text.contains("a00001"), "the file does not hold its address")
    await w.tick()
    check(w.saved(id)?.matched?.hex == nil, "and it is never matched again")
}

// ---- a flight that landed, whose aircraft turns out hidden afterwards ------------------------------
@MainActor
func hiddenAfterLanding() async {
    Clock.t = NOON
    let w = World("hidden-landed")
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180,
                                          track: WatchMatch.bearingDeg(along(5), D), vrate: 2000)
    await w.tick()
    Clock.t += 7200
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: D, alt: .ground, gs: 10)
    await w.tick()
    w.tracker.leftFront()
    check(w.saved(id)?.matched?.state == .landed && w.saved(id)?.matched?.hex == "a00001", "a flight that has landed keeps its aircraft")
    Clock.t += 600
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: D, alt: .ground, gs: 0)
    w.model.viewNetwork["a00001"]?.dbFlags = 8
    await w.tick()
    let m = w.saved(id)?.matched
    check(m?.hex == nil && m?.last == nil && m?.fired == nil && m?.landedAt == nil && m?.state == nil && m?.origin == "QQA"
          && m?.destination == "RDU", "landed, then its aircraft turns out hidden: back to the route alone, as a flight in the air is")
    let text = (try? String(contentsOf: w.dir.appendingPathComponent("watches.json"), encoding: .utf8)) ?? ""
    check(!text.contains("a00001") && !FileManager.default.fileExists(atPath: w.trailFile(id).path) && w.tracker.mark(of: id) == nil,
          "and the file, the trail and the map hold nothing of it")
}

// ---- edited ---------------------------------------------------------------------------------------
@MainActor
func editing() async {
    Clock.t = NOON
    let w = World("edit")
    let id = w.flight()
    let stale = w.saved(id)!
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await w.tick()
    var note = stale                      // the screen's copy, from before it was found
    note.note = "placeholder note"
    note.moments = [.landed]
    check(w.tracker.edited(note), "an edit is saved")
    check(w.saved(id)?.secret == stale.secret, "with the secret it had")
    check(w.saved(id)?.note == "placeholder note" && w.saved(id)?.moments == [.landed] && w.saved(id)?.matched?.hex == "a00001",
          "a new note and switches keep the aircraft, though the screen's copy was older")
    var date = w.saved(id)!
    date.target.date = "2026-01-11"
    check(w.tracker.edited(date), "a new date is saved")
    let fresh = w.saved(id)!.secret
    check(fresh.count == 32 && fresh != stale.secret, "with a new secret: nothing told of the old day's flight counts for this one")
    let m = w.saved(id)?.matched
    check(m?.hex == nil && m?.last == nil && m?.origin == "QQA" && m?.destinationPos == D && w.tracker.mark(of: id) == nil,
          "a new date drops the aircraft and keeps the route")
    await w.tick()
    check(w.saved(id)?.matched?.hex == nil, "and the aircraft of the old day is not matched to the new one")
    var late = w.saved(id)!
    late.note = "placeholder"
    late.secret = stale.secret            // a screen's copy from before the new date
    check(w.tracker.edited(late) && w.saved(id)?.secret == fresh, "a screen's older copy does not bring the old secret back")
    var airport = w.saved(id)!
    airport.matched?.origin = "QQB"
    airport.matched?.originPos = [35.0, -81.0]
    check(w.tracker.edited(airport) && w.saved(id)?.secret != fresh && w.saved(id)?.secret.count == 32, "and a new airport makes a new secret too")
}

// ---- an aircraft watch ----------------------------------------------------------------------------
@MainActor
func aircraftWatch() async {
    Clock.t = NOON
    let w = World("tail", attach: false)
    w.model.hasRadar = true
    w.model.connected = true
    w.model.home = Coordinate(lat: D[0], lon: D[1])
    w.attach()
    let id = w.tail("a00002")
    func at(_ nm: Double) -> [Double] { WatchMatch.destination(from: D, bearing: 0, nm: nm) }

    // the network's word alone, even close by: never matched
    w.model.viewNetwork["a00002"] = plane("a00002", "N12345", at: at(5), alt: .feet(3000), gs: 120, track: 180)
    await w.tick()
    check(w.tracker.banner == nil && w.saved(id)?.matched == nil && w.tracker.mark(of: id) == nil,
          "an aircraft only the network reports is never an aircraft watch's")
    w.model.viewNetwork = [:]

    // in the radar's feed from the network's ring, far off: labelled, not heard by the antenna
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(200), alt: .feet(9000), gs: 150, track: 180, network: true, fromFeed: true)
    await w.tick()
    check(w.tracker.banner == nil, "one the antenna does not hear raises no 'is on the map' (F10)")
    check(w.tracker.mark(of: id)?.kind == .aircraft && w.tracker.mark(of: id)?.name == "N12345", "it has a mark all the same")
    w.model.planes = [:]
    await w.tick()

    // heard by the antenna, 30 nm out
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(30), alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    await w.tick()
    let b = w.tracker.banner
    check(b?.kind == .onTheMap && b?.id == id.uuidString + ":map" && b?.name == "N12345" && b?.hex == "a00002",
          "heard by the antenna outside its distance: a quiet 'is on the map'")
    check(w.saved(id)?.matched == nil, "which is not recorded")
    w.tracker.dismissBanner()
    Clock.t += 5
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(29), alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.banner == nil, "and not said again while it stays")

    // inside 10 nm
    Clock.t += 300
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(8), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    await w.tick()
    let n = w.tracker.banner
    check(moment(n)?.moment == .near && moment(n)?.visit == 1 && near(n?.nm, 8, 0.1) && n?.place == .radar && n?.name == "N12345",
          "inside its distance: near, with how far and from where")
    let m = w.saved(id)?.matched
    check(m?.visit == 1 && m?.nearAt == Clock.t && m?.last == nil && m?.hex == nil && m?.fired?.count == 1,
          "the visit is saved; no position of an aircraft watch ever is")
    check(!FileManager.default.fileExists(atPath: w.dir.appendingPathComponent("trails").path), "and it has no trail")
    w.tracker.dismissBanner()
    Clock.t += 20
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(7), alt: .feet(2500), gs: 120, track: 180, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.banner == nil && w.saved(id)?.matched?.nearAt == Clock.t - 20, "once a visit; the time alone waits for the minute's save")

    // gone and back on the map within the hour: not said again
    w.model.planes = [:]
    Clock.t += 600
    await w.tick()
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(40), alt: .feet(5000), gs: 140, track: 0, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.banner == nil, "'is on the map' is said at most once an hour")
    w.model.planes = [:]
    Clock.t += 3600
    await w.tick()
    w.model.planes["a00002"] = plane("a00002", "N12345", at: at(40), alt: .feet(5000), gs: 140, track: 0, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.banner?.kind == .onTheMap, "and again after that")
    w.tracker.dismissBanner()

    // one that becomes hidden (made-up marks: never a real-looking registration)
    w.model.planes = [:]
    let gone = w.tail("a00006", reg: "ZZTEST1")
    w.model.planes["a00006"] = plane("a00006", "ZZTEST1", at: at(100), alt: .feet(5000), gs: 140, track: 0, network: false, fromFeed: true)
    await w.tick()
    while w.tracker.banner != nil { w.tracker.dismissBanner() }
    check(w.saved(gone) != nil && w.tracker.mark(of: gone) != nil && !w.tracker.removedNote, "an aircraft that may be watched stays")
    w.model.planes["a00006"]?.dbFlags = 8
    await w.tick()
    check(w.saved(gone) == nil && w.saved(id) != nil && w.tracker.removedNote && w.tracker.mark(of: gone) == nil && w.tracker.banner == nil,
          "an aircraft that becomes hidden is removed from the list, said once")
    w.tracker.dismissRemovedNote()
    await w.tick()
    check(!w.tracker.removedNote, "and not said again")

    // hidden by the network's word alone
    let other = w.tail("a00004", reg: "ZZTEST2")
    let p = plane("a00004", "ZZTEST2", at: at(100), alt: .feet(5000), gs: 140, track: 0)
    p.dbFlags = 4
    w.model.viewNetwork["a00004"] = p
    await w.tick()
    check(w.saved(other) == nil && w.tracker.removedNote, "whoever says it is hidden, it goes")

    // in a private category by the radar's word
    w.tracker.dismissRemovedNote()
    let third = w.tail("a00005", reg: "ZZTEST3")
    let q = plane("a00005", "ZZTEST3", at: at(100), alt: .feet(5000), gs: 140, track: 0, network: false, fromFeed: true)
    q.rare = FeedRare(kind: "private", label: "Private", isPrivate: true)
    w.model.planes = ["a00005": q]
    await w.tick()
    check(w.saved(third) == nil && w.tracker.removedNote && w.list.watches.map(\.id) == [id], "and so does one the radar marks as a private person's")
}

// ---- from an aircraft's details -------------------------------------------------------------------
@MainActor
func fromDetails() async {
    Clock.t = NOON
    let w = World("details", attach: false)
    w.model.hasRadar = true
    w.model.connected = true
    w.model.home = Coordinate(lat: D[0], lon: D[1])
    w.attach()
    let mid = along(L / 2)
    let airliner = plane("a00001", "XXX0123", at: mid, alt: .feet(30000), gs: 440, track: WatchMatch.bearingDeg(mid, D))
    airliner.reg = "N12345"
    airliner.feedRoute = FeedRoute(text: "A to B", plausible: false,
                                   stops: [FeedRouteStop(code: "QQA", city: nil, name: nil), FeedRouteStop(code: "RDU", city: nil, name: nil)])
    w.model.viewNetwork["a00001"] = airliner
    check(w.tracker.canBeMyFlight(airliner), "'Track this flight' is offered for a scheduled airline's callsign")
    let tail = plane("a00002", "N12345", at: mid, alt: .feet(5000), gs: 140, track: 0)
    let fractional = plane("a00003", "EJA123", at: mid, alt: .feet(40000), gs: 440, track: 0)
    let unknown = plane("a00004", "ZZZ123", at: mid, alt: .feet(40000), gs: 440, track: 0)
    let hidden = plane("a00005", "XXX456", at: mid, alt: .feet(40000), gs: 440, track: 0)
    hidden.dbFlags = 8
    let personal = plane("a00006", "XXX789", at: mid, alt: .feet(40000), gs: 440, track: 0, network: false, fromFeed: true)
    personal.rare = FeedRare(kind: "private", label: "Private", isPrivate: true)
    check(!w.tracker.canBeMyFlight(tail) && !w.tracker.canBeMyFlight(fractional) && !w.tracker.canBeMyFlight(unknown),
          "not for a tail number, an operator the app leaves out, or an airline it does not know (F9)")
    check(!w.tracker.canBeMyFlight(hidden) && !w.tracker.canBeMyFlight(personal), "nor for a hidden aircraft or one the radar marks private")
    // the record tapped says nothing, and another answer's record of the same address says hidden
    let bare = plane("a00010", "XXX321", at: mid, alt: .feet(30000), gs: 440, track: 0, network: false, fromFeed: true)
    bare.dbFlags = nil
    let flagged = plane("a00010", "", at: mid, alt: .feet(30000), gs: 440, track: 0)
    flagged.dbFlags = 8
    check(w.tracker.knowsWhereTo(airliner) && !w.tracker.knowsWhereTo(bare), "and whether it is known where one goes, on which its alerts with the app closed hang")
    check(w.tracker.canBeMyFlight(bare), "(an aircraft nobody says is hidden can be a flight)")
    w.model.nearMe["a00010"] = flagged
    check(!w.tracker.canBeMyFlight(bare), "nor for one that any answer the app has says is hidden, whatever the record tapped says")
    check(w.tracker.myFlight(fractional) == .failed && w.list.watches.isEmpty, "and asking anyway makes nothing")

    guard case .added(let made) = w.tracker.myFlight(airliner) else { check(false, "'Track this flight' makes a watch"); return }
    let f = DateFormatter()
    f.dateFormat = "yyyy-MM-dd"
    f.locale = Locale(identifier: "en_US_POSIX")
    let today = f.string(from: Date(timeIntervalSince1970: TimeInterval(Clock.t)))
    let m = made.matched
    check(made.target.kind == .flight && made.target.callsign == "XXX123" && made.target.number == "XXX123" && made.target.date == today
          && m?.hex == "a00001" && m?.confirmed == true && m?.reg == "N12345" && m?.firstMatchedAt == Clock.t,
          "a flight watch dated today, with the aircraft set as the person's choice")
    check(m?.origin == "QQA" && m?.destination == "RDU" && m?.originPos == O && m?.destinationPos == D && m?.routeUnconfirmed == true,
          "its route is the aircraft's own, placed from the app's airports and marked unconfirmed as the route was")
    check(w.model.routeClient.asked.isEmpty && w.model.looks.isEmpty, "nothing was asked of anyone")
    check(made.place.kind == .open && made.role == .following, "it is watched while the app is open, as a flight added by its number is")
    check(!w.tracker.canBeMyFlight(airliner), "it is not offered twice")
    await w.tick()
    let mark = w.tracker.mark(of: made.id)
    check(w.saved(made.id)?.matched?.state == .airborne && mark?.pathShown == false && mark?.destination == D,
          "it is followed from the next poll, with no path drawn for an unconfirmed route")

    // three stops: the part it is flying
    let leg = plane("a00007", "QQQ45", at: [34.2, -82.8], alt: .feet(30000), gs: 440, track: 60)
    leg.feedRoute = FeedRoute(text: "A to B to C", plausible: true, stops: ["RDU", "QQA", "QQB"].map { FeedRouteStop(code: $0, city: nil, name: nil) })
    w.model.viewNetwork["a00007"] = leg
    if case .added(let part) = w.tracker.myFlight(leg) {
        check(part.matched?.origin == "QQA" && part.matched?.destination == "QQB", "of a route with three stops, the part the aircraft is on")
    } else {
        check(false, "a flight on a route of three stops can be watched")
    }

    // by tail
    let heard = plane("a00008", "N12345", at: WatchMatch.destination(from: D, bearing: 0, nm: 4), alt: .feet(3000), gs: 120, track: 180,
                      network: false, fromFeed: true)
    heard.reg = "N12345"
    w.model.planes["a00008"] = heard
    if !ON {
        check(w.tracker.tailOffer(heard) == .none && w.tracker.keepAnEye(on: heard) == .failed && w.list.watches.count == 2,
              "'Alert me when it is near' is not offered, and makes nothing, while its switch is off")
        return
    }
    check(w.tracker.tailOffer(heard) == .watch, "'Alert me when it is near' is offered for an aircraft the radar has identified")
    check(w.tracker.tailOffer(tail) == .notIdentified, "one the radar has not identified cannot be watched yet")
    check(w.tracker.tailOffer(hidden) == .none, "a hidden one is offered nothing")
    check(w.tracker.tailOffer(bare) == .none, "nor one another answer says is hidden")
    check(w.tracker.tailOffer(personal) == .refused && w.tracker.keepAnEye(on: personal) == .failed, "a private person's is refused")
    guard case .added(let eye) = w.tracker.keepAnEye(on: heard) else { check(false, "'Alert me when it is near' makes a watch"); return }
    check(eye.target.kind == .aircraft && eye.target.hex == "a00008" && eye.target.reg == "N12345" && eye.place.kind == .radar
          && eye.moments == [.near] && eye.matched?.nearAt == Clock.t && eye.matched?.visit == 0 && eye.matched?.last == nil,
          "an aircraft watch near the radar; made inside the distance, it starts as already near")
    check(w.tracker.tailOffer(heard) == .stop(eye.id), "then the details offer to stop")
    await w.tick()
    while w.tracker.banner != nil { w.tracker.dismissBanner() }
    Clock.t += 30
    w.model.planes["a00008"] = plane("a00008", "N12345", at: WatchMatch.destination(from: D, bearing: 0, nm: 3), alt: .feet(2500), gs: 120,
                                     track: 180, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.banner == nil && w.saved(eye.id)?.matched?.visit == 0,
          "nothing is said of an aircraft that was already near when the watch was made")
    // one saved at the radar's screen: told of only when asked, and stopping leaves it there
    var its = WatchRules.make(target: .init(kind: .aircraft, hex: "a00031", reg: "N12346"), place: .init(kind: .radar, nm: 5), moments: [], showOnRadar: false,
                              now: Clock.t, secret: WatchList.randomBytes)!
    its.fromRadar = .init(unit: "unit", id: UUID())
    check(w.tracker.adopt(add: [its], drop: []), "")
    let there = plane("a00031", "N12346", at: WatchMatch.destination(from: D, bearing: 0, nm: 30), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    there.reg = "N12346"
    w.model.planes["a00031"] = there
    await w.tick()
    check(w.tracker.banner == nil && w.tracker.tailOffer(there) == .watch, "saved at the radar: no word of it here, and its details offer the alert")
    let n = w.list.watches.count
    guard case .added(let same) = w.tracker.keepAnEye(on: there) else { return check(false, "the alert is turned on") }
    check(same.id == its.id && w.list.watches.count == n && w.saved(its.id)?.moments == [.near] && w.saved(its.id)?.place.nm == 5 && w.tracker.tailOffer(there) == .stop(its.id),
          "asked for, it is the same entry, at the radar's own distance")
    Clock.t += 30
    w.model.planes["a00031"] = plane("a00031", "N12346", at: WatchMatch.destination(from: D, bearing: 0, nm: 4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    await w.tick()
    check(moment(w.tracker.banner)?.moment == .near && w.tracker.banner?.watch == its.id, "and it is told of when near")
    while w.tracker.banner != nil { w.tracker.dismissBanner() }
    check(w.tracker.stopAlerts(its.id) && w.saved(its.id)?.moments == [] && w.list.watches.count == n, "stopped, it stays in the list, as it stays on the radar")
    guard case .added(let again) = w.tracker.keepAnEye(reg: "N12346", hex: "a00031") else { return check(false, "from a search too") }
    check(again.id == its.id && w.saved(its.id)?.moments == [.near] && w.list.watches.count == n, "from a search too")
    check(w.tracker.stopAlerts(eye.id) && w.saved(eye.id) == nil, "the person's own goes from the list")
}

// ---- when the radar last heard an aircraft ------------------------------------------------------------
@MainActor
func lastHeard() async {
    guard WatchTracker.tailWatches else { return }
    Clock.t = NOON
    let w = World("last-heard", attach: false)
    w.model.hasRadar = true
    w.model.connected = true
    w.model.home = Coordinate(lat: D[0], lon: D[1])
    w.attach()
    let p = plane("a00002", "N12345", at: [D[0] + 25 / 60, D[1]], alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    guard case .added(let seen) = w.tracker.keepAnEye(on: p),
          case .added(let searched) = w.tracker.keepAnEye(reg: nil, hex: "a00008") else { return check(false, "two aircraft are kept an eye on") }
    let id = seen.id, found = searched.id
    check(w.tracker.aircraftKept == ["a00002", "a00008"], "their addresses are known")
    w.tracker.heard(["a00002": NOON - 500, "a00008": NOON - 500, "a00009": NOON], cleared: false)
    check(w.saved(id)?.heardAt == NOON - 500 && w.saved(id)?.matched == nil, "an alert's time is kept at once, and the rules see nothing of it")
    check(w.saved(found)?.heardAt == nil, "a watch made from a search doesn't take it from one that may be about a private aircraft")
    w.tracker.heard(["a00002": NOON - 900, "a00008": NOON - 900], cleared: true)
    check(w.saved(id)?.heardAt == NOON - 500, "an earlier time never replaces a later one")
    check(w.saved(found)?.heardAt == NOON - 900, "the radar's own record, which leaves hidden aircraft out, counts for both")
    w.tracker.heard(["a00002": NOON + 9000], cleared: true)
    check(w.saved(id)?.heardAt == NOON, "and never in the future")
    check(w.tracker.banner == nil, "nothing is raised")
    Clock.t += 600
    w.model.planes["a00002"] = plane("a00002", "N12345", at: [D[0] + 25 / 60, D[1]], alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    await w.tick()
    check(w.tracker.current(id)?.heardAt == Clock.t, "heard by the antenna 25 nm out, with the app open: that counts too")
    Clock.t += 600
    w.model.planes["a00002"] = plane("a00002", "N12345", at: [D[0] + 25 / 60, D[1]], alt: .feet(5000), gs: 140, track: 180, network: true, fromFeed: true)
    await w.tick()
    check(w.tracker.current(id)?.heardAt == Clock.t - 600, "reported by the network alone does not")
}

// ---- heard by the radar, and the radar's trail ------------------------------------------------------
@MainActor
func heardByRadar() async {
    Clock.t = NOON + 2400
    let w = World("heard", attach: false)
    w.model.hasRadar = true
    w.model.connected = true
    w.model.home = Coordinate(lat: D[0], lon: D[1])
    w.attach()
    let id = w.flight(moments: [.heard, .approach, .landed], place: .radar)
    let p = along(L - 32)
    let s = plane("a00001", "XXX123", at: p, alt: .feet(9000), gs: 280, track: WatchMatch.bearingDeg(p, D), vrate: 0, network: false, fromFeed: true)
    s.history = (0..<6).map { i in
        let q = along(L - 32 - Double(5 - i) * 4)
        return PlaneState.Fix(lat: q[0], lon: q[1], altFt: 9000, at: Date(timeIntervalSince1970: TimeInterval(Clock.t - (5 - i) * 50)))
    }
    w.model.planes["a00001"] = s
    await w.tick()
    let b = w.tracker.banner
    check(moment(b)?.moment == .heard && near(b?.nm, 32, 0.2) && w.saved(id)?.matched?.last?.antenna == true,
          "picked up by the antenna: a banner with how far from the radar")
    check(w.tracker.mark(of: id)?.trail.count == 6 && w.tracker.mark(of: id)?.trail.first?.at == Clock.t - 250,
          "its trail begins with the radar's own, which the app already had")
    w.tracker.dismissBanner()
    Clock.t += 60
    let q = along(L - 27)
    w.model.planes["a00001"] = plane("a00001", "XXX123", at: q, alt: .feet(7000), gs: 250, track: WatchMatch.bearingDeg(q, D), vrate: -1500,
                                     network: false, fromFeed: true)
    await w.tick()
    check(moment(w.tracker.banner)?.moment == .approach && w.tracker.banner?.heardNearRadar == true,
          "on approach to an airport by the radar, with the antenna hearing it")

    // inside the radar's ring and gone from its feed: the radar looked there
    w.tracker.dismissBanner()
    Clock.t += 300
    let low = along(L - 6)
    w.model.planes["a00001"] = plane("a00001", "XXX123", at: low, alt: .feet(1200), gs: 140, track: WatchMatch.bearingDeg(low, D), vrate: -700,
                                     network: false, fromFeed: true)
    await w.tick()
    w.model.planes = [:]
    Clock.t += 400
    await w.tick()
    let m = w.saved(id)?.matched
    check(m?.state == .probablyLanded && m?.landedAt == Clock.t - 400 + 1 && moment(w.tracker.banner)?.certain == false,
          "last heard low by the airport and gone from the radar's own ring: probably landed, said as that")
}

// ---- leaving the front saves what the minute had not yet; whose trail the radar's is ----------------
@MainActor
func leaving() async {
    Clock.t = NOON
    let w = World("leaving", capped: true)
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await w.tick()
    Clock.t += 600
    let track = WatchMatch.bearingDeg(along(5), D)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180, track: track, vrate: 2000)
    await w.tick()
    func trailOnDisk() -> [WatchTrail.Point] { WatchTrail.decode((try? Data(contentsOf: w.trailFile(id))) ?? Data()) }
    func lastOnDisk() -> Int? {
        let again = WatchList(file: WatchFile(directory: w.dir), now: Clock.t)
        return again.watches.first { $0.id == id }?.matched?.last?.at
    }
    let took = Clock.t
    check(lastOnDisk() == took && trailOnDisk().count == 2, "(a flight just off the ground, saved with its trail)")
    // fifty seconds on: a new position and a new trail point, neither due to be written yet
    Clock.t += 50
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(8), alt: .feet(4000), gs: 250, track: track, vrate: 2000)
    await w.tick()
    check(lastOnDisk() == took && trailOnDisk().count == 2 && w.tracker.current(id)?.matched?.last?.at == Clock.t,
          "under a minute on, the newer position and trail point are in memory only")
    w.tracker.leftFront()
    check(lastOnDisk() == Clock.t, "leaving the front saves the newest position at once")
    check(trailOnDisk().count == 3 && trailOnDisk().last?.at == Clock.t, "and writes the trail with its newest point")

    // only what the antenna heard is taken as the radar's trail
    for (name, radar) in [("seed-network", false), ("seed-ring", true)] {
        Clock.t = NOON + 2400
        let v = World(name, attach: false, capped: true)
        v.model.hasRadar = true
        v.model.connected = true
        v.model.home = Coordinate(lat: D[0], lon: D[1])
        v.attach()
        let vid = v.flight()
        let p = along(L - 60)
        let s = plane("a00001", "XXX123", at: p, alt: .feet(9000), gs: 280, track: WatchMatch.bearingDeg(p, D), vrate: 0, network: true, fromFeed: radar)
        s.history = (0..<6).map { i in
            let q = along(L - 60 - Double(5 - i) * 4)
            return PlaneState.Fix(lat: q[0], lon: q[1], altFt: 9000, at: Date(timeIntervalSince1970: TimeInterval(Clock.t - (5 - i) * 50)))
        }
        if radar { v.model.planes["a00001"] = s } else { v.model.viewNetwork["a00001"] = s }
        await v.tick()
        check(v.saved(vid)?.matched?.hex == "a00001" && v.tracker.mark(of: vid)?.trail.count == 1,
              radar ? "nor one in the radar's feed that only the network reports"
                    : "a flight matched to an aircraft only the network reports does not begin with a trail of the radar's")
    }
}

// ---- the hours the app was closed, from the radar's own trail (#171) -----------------------------------
@MainActor
func filling() async {
    Clock.t = NOON
    let w = World("filling", capped: true)
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await w.tick()
    Clock.t += 600
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180,
                                          track: WatchMatch.bearingDeg(along(5), D), vrate: 2000)
    await w.tick()
    w.tracker.leftFront()
    let kept = WatchTrail.decode((try? Data(contentsOf: w.trailFile(id))) ?? Data())

    // closed for 25 minutes, and opened again
    Clock.t += 1500
    let v = World("filling", again: w, attach: false, capped: true)
    var asks: [Set<String>] = []
    v.tracker.askTrails = { asks.append($0) }
    v.model.hasRadar = true
    v.attach()
    await v.tick()
    Clock.t += 10
    await v.tick()
    check(asks == [["a00001"]], "opened again, the radar is asked for the flight's trail, once a minute")
    Clock.t += 60
    await v.tick()
    check(asks.count == 2, "and again until it answers")
    func at(_ s: Int, _ nm: Double, ground: Bool = false) -> Watch.Heard {
        Watch.Heard(lat: along(nm)[0], lon: along(nm)[1], altFt: ground ? nil : 20_000, ground: ground, at: NOON + s, antenna: true)
    }
    // the leg before under the same number, then this one
    let before = [at(-9000, 60), at(-7000, 0, ground: true), at(-6900, 0.1, ground: true)]
    let this = [at(620, 6), at(700, 11)] + (0..<20).map { at(800 + 50 * $0, 20 + 5 * Double($0)) }
    v.tracker.radarTrails(["a00001": ["XXX123": before + this, "XXX9": [at(1900, 90)]]], for: ["a00001"])
    let full = v.tracker.mark(of: id)?.trail ?? []
    check(full.count == kept.count + 21 && full.map(\.at) == full.map(\.at).sorted() && full.first?.at == kept.first?.at
          && !full.contains { $0.at == NOON + 620 } && zip(full, full.dropFirst()).allSatisfy { $1.at - $0.at >= 45 },
          "the missed part goes in, in order and 45 s apart; not the leg before, nor another callsign's (\(full.count))")
    v.tracker.leftFront()
    let size = (try? Data(contentsOf: v.trailFile(id)))?.count ?? 0
    check(WatchTrail.decode((try? Data(contentsOf: v.trailFile(id))) ?? Data()).count == full.count && size < 2_000,
          "and is saved with the flight, in a small file (\(size) bytes)")
    Clock.t += 120
    await v.tick()
    check(asks.count == 2, "answered, it is not asked again")
    v.tracker.cameToFront()
    await v.tick()
    check(asks.count == 3, "until the app comes back to the front")
    v.tracker.reject(id)
    v.tracker.radarTrails(["a00001": ["XXX123": this]], for: ["a00001"])
    check(v.tracker.mark(of: id) == nil && !FileManager.default.fileExists(atPath: v.trailFile(id).path),
          "an answer that comes after 'Not this aircraft' brings nothing back")

    // the rules by themselves
    let landing = [at(3000, 80), at(3100, 90, ground: true), at(3200, 90.2, ground: true), at(6000, 20)]
    check(WatchTrail.filling([], heard: landing, from: NOON + 100, to: NOON + 9000, groundS: WatchTracker.trailGroundS, legS: WatchTracker.trailLegS).map(\.at) == [NOON + 3000, NOON + 3100],
          "it ends where it comes down: the next leg is not this flight")
    check(WatchTrail.filling([], heard: this, from: NOON, to: NOON + 750, groundS: WatchTracker.trailGroundS, legS: WatchTracker.trailLegS).count == 2, "nothing after its landing")
    let gate = [at(0, 0, ground: true), at(5000, 0.1, ground: true), at(5400, 3), at(5450, 6)]
    check(WatchTrail.filling([], heard: gate, from: NOON + 5410, to: NOON + 9000, groundS: WatchTracker.trailGroundS, legS: WatchTracker.trailLegS).map(\.at) == [5000, 5400, 5450].map { NOON + $0 },
          "of its time at the gate, the last half hour")
    func fill(_ h: [Watch.Heard], _ from: Int) -> [Int] {
        WatchTrail.filling([], heard: h, from: NOON + from, to: NOON + 20_000, groundS: WatchTracker.trailGroundS,
                           legS: WatchTracker.trailLegS).map { $0.at - NOON }
    }
    // landings the antenna never heard
    check(fill([at(1000, 80), at(1100, 90), at(10_000, 9), at(10_050, 12)], 10_000) == [10_000, 10_050],
          "a leg before it whose landing was not heard is left out")
    check(fill([at(1000, 80), at(1100, 90), at(10_000, 9), at(10_050, 12)], 900) == [1000, 1100], "and so is the leg after it")
    check(fill([at(1000, 80), at(1050, 90), at(9000, 0, ground: true), at(9050, 0.1, ground: true), at(9300, 3)], 8900)
          == [9000, 9050, 9300], "and its own taxi and takeoff are kept after such a leg")

    // an aircraft learned from the radar's alert, with the app already at the front
    let u = World("filling-told", attach: false, capped: true)
    var told: [Set<String>] = []
    u.tracker.askTrails = { told.append($0) }
    u.model.hasRadar = true
    u.attach()
    var x = Watch.Matched(origin: "QQA", destination: "RDU")
    x.hex = "a00001"
    x.state = .airborne
    x.firstMatchedAt = Clock.t
    _ = u.list.add(target: .init(kind: .flight, number: "XX123", date: "2026-01-10", callsign: "XXX123"), role: .meeting,
                   place: .init(kind: .me), moments: [.landed], dbFlags: nil, rarePrivate: nil, category: nil,
                   matched: x, groups: .shared, now: Clock.t)
    await u.tick()
    check(told == [["a00001"]], "a flight whose aircraft came another way than by the rules is asked for too")
}

// ---- following, and taking the follow up after a relaunch -----------------------------------------
@MainActor
func following() async {
    Clock.t = NOON
    let w = World("follow")
    let id = w.flight()
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await w.tick()
    Clock.t += 600
    let p = along(40)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: p, alt: .feet(20000), gs: 400, track: WatchMatch.bearingDeg(p, D), vrate: 1000)
    await w.tick()
    w.tracker.open(id)
    check(w.model.followHex == "a00001" && w.model.selectedHex == "a00001" && w.model.watched.isEmpty,
          "opening a flight that is on the map follows it and shows its details")
    await w.tick()
    check(w.kept.contains(id.uuidString) && !w.kept.contains("a00001") && !w.kept.contains("XXX123") && !w.kept.contains("33."),
          "which watch is followed is kept beside the watches: its id, no address, callsign or position")
    let prefs = w.defaults.store.filter { !($0.value is Int) }
    check(prefs.isEmpty, "and nothing of it is in the preferences")
    w.tracker.leftFront()

    // relaunched, with the aircraft in no answer yet
    Clock.t += 900
    let again = World("follow", again: w)
    let fix = again.model.watched.first
    check(again.model.watched.count == 1 && fix?.hex == "a00001" && fix?.cs == "XXX123" && fix?.lat == p[0] && fix?.lon == p[1]
          && fix?.speed == 400 && fix?.at == Date(timeIntervalSince1970: TimeInterval(Clock.t - 900)),
          "a relaunch takes the follow up from the watch's own last position")
    await again.tick()
    again.tracker.open(id)
    check(again.model.watched.count == 2 && again.model.selectedHex == nil, "opening it from the list does the same when it is in no answer")
    again.model.networkOn = false
    check(!again.tracker.canOpen(id) && !again.tracker.open(id) && again.model.watched.count == 2,
          "with the network off and the aircraft in no answer it cannot be shown on the map, and says so")
    again.model.networkOn = true
    check(again.tracker.canOpen(id), "(with the network on it can)")

    // the follow is looking where it should be and has not found it
    again.model.followSearching = true
    await again.tick()
    check(again.saved(id)?.matched?.state == .estimated, "the follow's own search, coming back empty, makes it estimated")
    check(again.model.looks.isEmpty, "and the tracker asks nothing of its own about a followed flight")

    again.model.followHex = nil
    await again.tick()
    check(again.kept.isEmpty, "the follow ended: nothing is kept of it")
    let third = World("follow", again: w)
    check(third.model.watched.isEmpty, "and a relaunch follows nothing")

    // a stray trail file is swept at launch
    let stray = w.dir.appendingPathComponent("trails").appendingPathComponent(UUID().uuidString + ".json")
    try? Data("{}".utf8).write(to: stray)
    let fourth = World("follow", again: w)
    check(!FileManager.default.fileExists(atPath: stray.path) && FileManager.default.fileExists(atPath: fourth.trailFile(id).path),
          "a trail whose flight is not in the list is removed at launch; the others stay")
    check((fourth.tracker.mark(of: id)?.trail.count ?? 0) == 2, "and the flight's mark has its trail back")
}

// ---- asking the network ---------------------------------------------------------------------------
@MainActor
func asking() async {
    Clock.t = NOON
    let w = World("ask")
    let id = w.flight(moments: [.tookOff, .heard, .approach, .landed])
    w.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: O, alt: "\"ground\""),
                                                    item("a00009", "QQQ77", at: O, alt: "3000", gs: 200, track: 10)])]
    await w.tick()
    if !ON {
        for _ in 0..<40 {
            Clock.t += 400
            await w.tick()
        }
        check(w.model.looks.isEmpty && w.saved(id)?.matched?.hex == nil && w.tracker.status[id] == .notAsking,
              "with its switch off the tracker never asks the network, and the row says where the flight will show")
        check(w.defaults.store.isEmpty, "and keeps nothing in the preferences")
        check(!w.tracker.canLookAgain(id) && !w.tracker.lookAgain(id), "'Look again' can do nothing, and is not offered")
        return
    }
    check(w.model.looks.count == 1 && near(w.model.looks.first?.lat, O[0], 0.001) && near(w.model.looks.first?.lon, O[1], 0.001),
          "a flight not found yet is asked about at its origin")
    let m = w.saved(id)?.matched
    check(m?.hex == "a00001" && m?.last?.antenna == false && m?.fired == nil && w.tracker.status[id] == .found,
          "the answer has it: found, and never taken as heard by the antenna")
    check(w.model.viewNetwork.isEmpty && w.model.planes.isEmpty && w.model.watchMarks.count == 1,
          "only the watched aircraft is taken from the answer: nothing else is put on screen")
    Clock.t += 10
    await w.tick()
    Clock.t += 40
    await w.tick()
    check(w.model.looks.count == 1, "it is not asked about again until it is due, and a found flight has no first look")

    // due again: in the air now
    Clock.t += 310
    let up = along(20)
    w.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: up, alt: "9000", gs: 300, track: WatchMatch.bearingDeg(up, D), rate: 2000)])]
    await w.tick()
    let t = moment(w.tracker.banner)
    check(w.model.looks.count == 2 && w.saved(id)?.matched?.state == .airborne && t?.moment == .tookOff && t?.timeEstimated == true
          && t?.at == Clock.t - 2 - 160, "asked again when due; a take-off that was not seen is told as an estimate")
    w.tracker.dismissBanner()

    // between answers nothing changes, and the mark is carried on, solid
    Clock.t += 100
    await w.tick()
    let carried = w.tracker.mark(of: id)
    check(w.model.looks.count == 2 && w.tracker.current(id)?.matched?.state == .airborne && carried?.estimated == false
          && near(carried.flatMap { $0.position }.map { WatchMatch.distanceNm(up, $0) }, 300.0 * 102 / 3600, 0.5),
          "between two answers it stays 'in the air', its mark carried on from where it was heard")

    // asked where it was last heard; the answer covers where it should be and does not have it
    Clock.t += 260
    w.model.answers = [NetworkFeed.Look(aircraft: [])]
    await w.tick()
    check(w.model.looks.count == 3 && near(w.model.looks.last?.lat, up[0], 0.001) && w.saved(id)?.matched?.state == .estimated
          && w.tracker.mark(of: id)?.estimated == true, "an answer that covers where it should be and lacks it makes it estimated")
    Clock.t += 100
    await w.tick()
    check(w.saved(id)?.matched?.state == .estimated && w.model.looks.count == 3, "between answers its state does not change")

    // busy: every question waits, and the row says so
    Clock.t += 500
    w.model.answers = [NetworkFeed.Look(aircraft: nil, busy: true, retryAfterS: 30)]
    await w.tick()
    check(w.model.looks.count == 4 && w.tracker.status[id] == .unreachable && w.saved(id)?.matched?.state == .estimated,
          "the relay is busy: the row keeps its state and says the network can't be reached")
    Clock.t += 290
    await w.tick()
    check(w.model.looks.count == 4, "nothing is asked for five minutes")
    Clock.t += 400
    w.model.answers = [NetworkFeed.Look(aircraft: nil, quota: true)]
    await w.tick()
    check(w.model.looks.count == 5 && w.tracker.status[id] == .allowanceUsed, "the allowance is used up: said in the row")
    Clock.t += 3500
    await w.tick()
    check(w.model.looks.count == 5, "and nothing is asked for an hour")
    Clock.t += 200
    w.model.answers = [nil]
    await w.tick()
    check(w.model.looks.count == 6 && w.tracker.status[id] == .found, "then it asks again")

    // the count kept is three bare numbers
    let domain = w.defaults.store
    check(domain.keys.sorted() == ["stratoscan.watchAsks.day", "stratoscan.watchAsks.last", "stratoscan.watchAsks.used"]
          && domain["stratoscan.watchAsks.day"] as? Int == Clock.t / 86_400 && domain["stratoscan.watchAsks.used"] as? Int == 6
          && (domain["stratoscan.watchAsks.last"] as? Int).map { $0 <= Clock.t && Clock.t - $0 < 3600 } == true,
          "the preferences hold the day, the count and the last question's time, and nothing else: \(domain)")
    w.tracker.leftFront()
    check(!FileManager.default.fileExists(atPath: w.dir.appendingPathComponent("tracker.json").path), "the tracker's own file is not made for it")

    // the first look, spread out; and "Look again"
    Clock.t = NOON
    let f = World("first")
    let fid = f.flight()
    for _ in 0..<70 {
        await f.tick()
        Clock.t += 1
    }
    let mid = along(L / 2)
    check(f.model.looks.count == 3 && near(f.model.looks[1].lat, D[0], 0.001) && near(f.model.looks[2].lat, mid[0], 0.001)
          && f.tracker.status[fid] == .looking,
          "a new flight: its origin, then once its destination and the middle of its route, half a minute apart (\(f.model.looks.count))")
    check(f.tracker.canLookAgain(fid), "'Look again' is offered for a flight not found yet")
    check(!f.tracker.lookAgain(fid), "'Look again' does nothing within ten minutes of the last look, and says so")
    Clock.t += 600
    check(f.tracker.lookAgain(fid), "after that it runs the first look once more")
    for _ in 0..<40 {
        await f.tick()
        Clock.t += 1
    }
    check(f.model.looks.count == 5 && near(f.model.looks[3].lat, D[0], 0.001), "the destination and the route are asked again (\(f.model.looks.count))")
    Clock.t += 300
    await f.tick()
    check(f.model.looks.count == 6 && near(f.model.looks[5].lat, O[0], 0.001), "and the origin every fifteen minutes, with no radar")

    // who is never asked about
    func quiet(_ name: String, _ what: String, status: WatchTracker.Status?, callsign: String = "XXX123", _ set: (World) -> Void) async {
        Clock.t = NOON
        let q = World(name)
        let qid = q.flight(callsign: callsign, number: callsign)
        set(q)
        for _ in 0..<5 {
            await q.tick()
            Clock.t += 400
        }
        check(q.model.looks.isEmpty && (status == nil || q.tracker.status[qid] == status), what + " (\(String(describing: q.tracker.status[qid])))")
    }
    await quiet("q1", "an operator the app leaves out is never asked about, and its row says it shows on the map (F5)", status: .airlineOnly, callsign: "EJA123") { _ in }
    await quiet("q2", "nor an airline the app does not know", status: .airlineOnly, callsign: "ZZZ123") { _ in }
    await quiet("q3", "with the public network off nothing is asked, and the row says so", status: .networkOff) { $0.model.networkOn = false }
    await quiet("q4", "nothing is asked in the demo", status: .notAsking) { $0.model.isDemo = true }
    await quiet("q5", "nothing is asked while Sky view holds the network", status: nil) { $0.model.networkPaused = true }
    await quiet("q6", "nothing is asked about an area the view's own question covers", status: .looking) { $0.model.covers = true }
    await quiet("q7", "an aircraft watch is never asked about", status: .airlineOnly, callsign: "ZZZ1") { $0.tail("a00002") }
    await quiet("q8", "nothing is asked before a flight's time", status: .beforeWindow(1_768_003_200 + 20_280 + 86_400 - 10_800 - 7_200)) { q in
        var late = q.list.watches[0]
        late.target.date = "2026-01-11"
        _ = q.tracker.edited(late)
        Clock.t = NOON - 86_400
    }

    // the day's cap, kept across a launch
    Clock.t = NOON
    let c = World("cap", attach: false)
    c.defaults.set(Clock.t / 86_400, forKey: WatchTracker.asksDayKey)
    c.defaults.set(40, forKey: WatchTracker.asksUsedKey)
    let capped = World("cap", again: c)
    let cid = capped.flight()
    await capped.tick()
    check(capped.model.looks.isEmpty && capped.tracker.status[cid] == .notAsking, "the day's cap, kept from before the launch, stops the asking")
    Clock.t += 86_400
    var next = capped.saved(cid)!
    next.target.date = "2026-01-11"
    _ = capped.tracker.edited(next)
    await capped.tick()
    check(capped.model.looks.count == 1, "a new day begins a new count")

    // the view's own question looked where it should be
    Clock.t = NOON
    let v = World("view")
    let vid = v.flight()
    v.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    await v.tick()
    Clock.t += 600
    v.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180, track: WatchMatch.bearingDeg(along(5), D), vrate: 2000)
    await v.tick()
    v.model.viewNetwork = [:]
    v.model.covers = true
    Clock.t += 100
    await v.tick()
    check(v.model.looks.isEmpty && v.saved(vid)?.matched?.state == .estimated,
          "gone from under the view's own question: estimated, with no question of the tracker's (\(v.model.looks.count), \(String(describing: v.saved(vid)?.matched?.state)))")

    // a flight on the map, or one the app is following, costs nothing
    Clock.t = NOON
    let s = World("free")
    let sid = s.flight()
    for _ in 0..<6 {
        s.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
        await s.tick()
        Clock.t += 200
    }
    check(s.model.looks.isEmpty && s.saved(sid)?.matched?.hex == "a00001", "a flight the map already shows is never asked about")
}

// ---- a flight in the air that has not been heard for a long while ---------------------------------
@MainActor
func longUnheard() async {
    guard ON else { return }
    // the app was away for an hour: by the clock, and looked for where it should be
    Clock.t = NOON
    let w = World("unheard")
    w.model.hasRadar = true
    let id = w.flight()
    let up = along(20)
    w.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: up, alt: "9000", gs: 300, track: WatchMatch.bearingDeg(up, D), rate: 2000)])]
    await w.tick()
    check(w.saved(id)?.matched?.state == .airborne && w.model.looks.count == 1, "a flight found in the air by the tracker's own question")
    w.tracker.leftFront()
    Clock.t += 3600
    w.tracker.cameToFront()
    w.model.answers = [NetworkFeed.Look(aircraft: [])]
    await w.tick()
    let state = w.tracker.current(id)?.matched?.state
    let mark = w.tracker.mark(of: id)
    check((state == .estimated || state == .lost) && mark?.estimated == true,
          "back after an hour away, a flight last heard in the air is an estimate at once, not 'in the air' (\(String(describing: state)))")
    let asked = w.model.looks.last.map { [$0.lat, $0.lon] } ?? up
    check(w.model.looks.count == 2 && WatchMatch.distanceNm(asked, up) > 100 && WatchMatch.distanceNm(asked, mark?.position ?? up) < 5,
          "and it is asked about where it should be by now, not where it was an hour ago")
    for _ in 0..<1200 {
        Clock.t += 1
        await w.tick()
    }
    check(w.model.looks.dropFirst(1).allSatisfy { WatchMatch.distanceNm([$0.lat, $0.lon], up) > 100 },
          "twenty minutes on, no question has gone back to the old place")

    // an answer asked on its behalf that lacks it makes it silent, wherever it should be by now
    Clock.t = NOON
    let f = World("unheard-fast")
    let fid = f.flight()
    f.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: up, alt: "9000", gs: 640, track: WatchMatch.bearingDeg(up, D), rate: 2000)])]
    await f.tick()
    Clock.t += 700
    f.model.answers = [NetworkFeed.Look(aircraft: [])]
    await f.tick()
    let gone = WatchMatch.distanceNm(up, f.tracker.mark(of: fid)?.position ?? up)
    check(f.model.looks.count == 2 && gone > WatchBudget.budgetReachNm && f.saved(fid)?.matched?.state == .estimated,
          "a fast flight asked about where it was last heard, and not there: estimated, though it should be \(Int(gone)) nm on")

    // the network cannot be asked: by the clock, not 'in the air' for as long as that lasts
    Clock.t = NOON
    let q = World("unheard-quota")
    let qid = q.flight()
    q.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: up, alt: "9000", gs: 300, track: WatchMatch.bearingDeg(up, D), rate: 2000)]),
                       NetworkFeed.Look(aircraft: nil, quota: true)]
    await q.tick()
    Clock.t += 400
    await q.tick()
    check(q.tracker.current(qid)?.matched?.state == .airborne && q.model.looks.count == 2, "the allowance is used up with a flight in the air")
    Clock.t += 400
    await q.tick()
    check(q.tracker.current(qid)?.matched?.state == .estimated && q.model.looks.count == 2 && q.tracker.mark(of: qid)?.estimated == true,
          "not heard for longer than any pace of asking, it is an estimate, though nothing could be asked")
}

// ---- what the app already knows of an address stands against the network's own answer -------------
@MainActor
func knownHidden() async {
    guard ON else { return }
    Clock.t = NOON
    let w = World("known-hidden", attach: false)
    w.model.hasRadar = true
    w.model.connected = true
    w.model.home = Coordinate(lat: O[0], lon: O[1])
    w.attach()
    let id = w.flight()
    var matched = 0, banners = 0
    for _ in 0..<1800 {
        let p = plane("a00001", "XXX123", at: along(5), alt: .feet(3000), gs: 200, track: WatchMatch.bearingDeg(along(5), D), vrate: 1500,
                      network: false, fromFeed: true)
        p.dbFlags = 8
        w.model.planes["a00001"] = p
        w.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: along(5), alt: "3000", gs: 200,
                                                             track: WatchMatch.bearingDeg(along(5), D), rate: 1500)])]
        await w.tick()
        if w.tracker.current(id)?.matched?.hex != nil { matched += 1 }
        if w.tracker.banner != nil { banners += 1; w.tracker.dismissBanner() }
        Clock.t += 1
    }
    check(matched == 0 && banners == 0,
          "an aircraft the radar says is hidden is never matched from the tracker's own answer, which does not say so (\(matched), \(banners))")
    check(w.model.looks.count >= 1 && w.model.looks.count <= 10, "and the questions keep their pace: \(w.model.looks.count) in half an hour")
    let text = (try? String(contentsOf: w.dir.appendingPathComponent("watches.json"), encoding: .utf8)) ?? ""
    check(!text.contains("a00001"), "its address never reaches the file")

    // the radar marks it a private person's; the network's record cannot say
    Clock.t = NOON
    let v = World("known-private", attach: false)
    v.model.hasRadar = true
    v.attach()
    let vid = v.flight()
    let p = plane("a00001", "N12345", at: along(5), alt: .feet(3000), gs: 200, track: 0, network: false, fromFeed: true)
    p.rare = FeedRare(kind: "private", label: "Private", isPrivate: true)
    v.model.planes["a00001"] = p
    v.model.answers = [NetworkFeed.Look(aircraft: [item("a00001", "XXX123", at: O, alt: "\"ground\"")])]
    await v.tick()
    check(v.model.looks.count == 1 && v.saved(vid)?.matched?.hex == nil && v.tracker.doubts[vid] == nil && v.tracker.banner == nil,
          "nor one the radar marks as a private person's")
}

// ---- a banner goes with its watch -----------------------------------------------------------------
@MainActor
func bannersGo() async {
    Clock.t = NOON
    let w = World("banners", capped: true)
    let first = w.flight()
    let second = w.flight(callsign: "QQQ45", number: "QQ45")
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: O)
    w.model.viewNetwork["a00002"] = plane("a00002", "QQQ45", at: O)
    await w.tick()
    Clock.t += 600
    let track = WatchMatch.bearingDeg(along(5), D)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: along(5), alt: .feet(1500), gs: 180, track: track, vrate: 2000, age: 2)
    w.model.viewNetwork["a00002"] = plane("a00002", "QQQ45", at: along(4), alt: .feet(1500), gs: 180, track: track, vrate: 2000, age: 2)
    await w.tick()
    check(w.tracker.banner?.watch == first, "two flights take off: the first one's banner shows, the second waits")
    // the second's aircraft turns out hidden while its banner waits
    w.model.viewNetwork["a00002"]?.dbFlags = 8
    await w.tick()
    check(w.saved(second)?.matched?.hex == nil, "(the second flight's aircraft turns out hidden)")
    w.tracker.dismissBanner()
    check(w.tracker.banner == nil, "a banner waiting for an aircraft that turned out hidden is never shown")
    // the one showing goes when its flight is deleted
    Clock.t += 600
    let near30 = along(L - 30)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: near30, alt: .feet(8000), gs: 250, track: WatchMatch.bearingDeg(near30, D), vrate: -1200)
    await w.tick()
    check(w.tracker.banner?.watch == first && moment(w.tracker.banner)?.moment == .approach, "(the first flight is on approach)")
    w.list.remove(first)
    await w.tick()
    check(w.tracker.banner == nil, "a banner showing goes when its flight is deleted")
}

// ---- a follow is not taken up again, nor a flight kept, for ever ------------------------------------
@MainActor
func staleFollow() async {
    Clock.t = NOON
    let w = World("stale", capped: true)
    let id = w.flight()
    let up = along(60)
    w.model.viewNetwork["a00001"] = plane("a00001", "XXX123", at: up, alt: .feet(30000), gs: 420, track: WatchMatch.bearingDeg(up, D), vrate: 0)
    await w.tick()
    w.tracker.open(id)
    await w.tick()
    w.tracker.leftFront()
    check(w.kept.contains(id.uuidString), "a watched flight in the air is followed, and the app is closed")
    // half an hour on it is still on its way: taken up
    Clock.t += 1800
    let soon = World("stale", again: w, capped: true)
    check(soon.model.watched.count == 1, "relaunched while it should still be on its way, the follow is taken up")
    soon.tracker.leftFront()
    // twenty hours on it has had time to arrive: not taken up
    Clock.t += 20 * 3600
    let late = World("stale", again: w, capped: true)
    check(late.list.watches.count == 1 && late.model.watched.isEmpty && late.model.followHex == nil,
          "relaunched twenty hours on, a flight that has had time to arrive is not followed again")
    await late.tick()
    check(late.tracker.current(id)?.matched?.state == .lost, "(it is lost)")
    // the app stays on screen past the flight's end: it is dropped all the same
    Clock.t += 56 * 3600
    await late.tick()
    await late.tick()
    check(late.list.watches.isEmpty && late.model.watchMarks.isEmpty,
          "a flight whose time is over is dropped while the app stays on screen, with its mark")

    // one that landed while followed, and one that probably did, are not taken up either
    for (name, probably) in [("stale-landed", false), ("stale-probably", true)] {
        Clock.t = NOON
        let v = World(name, attach: false, capped: true)
        v.model.hasRadar = true
        v.model.connected = true
        v.model.home = Coordinate(lat: D[0], lon: D[1])
        v.attach()
        let vid = v.flight()
        let low = along(L - 6)
        v.model.planes["a00001"] = plane("a00001", "XXX123", at: low, alt: .feet(1200), gs: 140, track: WatchMatch.bearingDeg(low, D), vrate: -700,
                                         network: false, fromFeed: true)
        await v.tick()
        v.tracker.open(vid)
        await v.tick()
        check(v.kept.contains(vid.uuidString), "(\(name): followed on its way down)")
        if probably {
            v.model.planes = [:]
            Clock.t += 400
        } else {
            Clock.t += 200
            v.model.planes["a00001"] = plane("a00001", "XXX123", at: D, alt: .ground, gs: 20, network: false, fromFeed: true)
        }
        v.model.followHex = "a00001"
        await v.tick()
        check(v.saved(vid)?.matched?.state == (probably ? .probablyLanded : .landed) && v.kept.contains(vid.uuidString),
              "(\(name): down, the follow still kept)")
        v.tracker.leftFront()
        Clock.t += 60
        let again = World(name, again: v, capped: true)
        check(again.model.watched.isEmpty, probably ? "a relaunch does not follow a flight that has probably landed"
                                                    : "a relaunch does not follow a flight that has landed")
        check(!again.tracker.canOpen(vid) && !again.tracker.open(vid) && again.model.followHex == nil,
              "and a banner's tap on it follows nothing: the screens open its page")
    }
}

// ---- routes ---------------------------------------------------------------------------------------
@MainActor
func routes() async {
    Clock.t = NOON
    let w = World("routes", attach: false)
    let id = w.flight(route: false)
    w.attach()
    let client = w.model.routeClient
    if !ON {
        w.tracker.askRoute(callsign: "XXX123")
        client.cache["XXX123"] = .some(FeedRoute(text: "A to B", plausible: true, stops: [
            FeedRouteStop(code: "QQA", city: nil, name: nil, lat: O[0], lon: O[1]),
            FeedRouteStop(code: "RDU", city: nil, name: nil, lat: D[0], lon: D[1])]))
        for _ in 0..<5 {
            w.tracker.cameToFront()
            await w.tick()
            Clock.t += 4000
        }
        var off = false
        if case .off = w.tracker.routeAnswer(callsign: "XXX123") { off = true }
        check(client.asked.isEmpty && client.forgot.isEmpty && off && w.saved(id)?.matched == nil && w.tracker.status[id] == .noRoute,
              "with its switch off no route is ever asked for or taken, and the row asks for the airports")
        check(!FileManager.default.fileExists(atPath: w.dir.appendingPathComponent("tracker.json").path), "and the tracker keeps no file of its own")
        return
    }
    check(client.asked == ["XXX123"] && client.positions == 0 && w.tracker.status[id] == .noRoute,
          "a saved flight with no route is asked about when the app opens: its one callsign, no position")
    // coming to the front again and again (F2)
    for _ in 0..<30 {
        Clock.t += 60
        w.tracker.cameToFront()
    }
    check(client.asked.count == 1 && client.forgot.count == 1, "thirty returns to the front in half an hour ask nothing more")
    Clock.t += 1800
    w.tracker.cameToFront()
    check(client.asked.count == 2, "an hour on, once more")
    for _ in 0..<12 {
        Clock.t += 3600
        w.tracker.cameToFront()
    }
    check(client.asked.count == 6, "and six times in a day at most (\(client.asked.count))")
    w.tracker.lookAgain(id)
    check(client.asked.count == 6, "'Look again' is held to the same")
    check(w.kept.contains(id.uuidString) && !w.kept.contains("XXX123"), "what is kept of it is the watch's id and times, not its callsign")
    let relaunched = World("routes", again: w)
    check(relaunched.model.routeClient.asked.isEmpty, "a relaunch does not start the count again")
    Clock.t += 86_400
    relaunched.tracker.cameToFront()
    check(relaunched.model.routeClient.asked == ["XXX123"], "the next day it may be asked again")

    // the answer arrives: copied into the watch at once
    relaunched.model.routeClient.cache["XXX123"] = .some(FeedRoute(text: "A to B", plausible: true, stops: [
        FeedRouteStop(code: "QQA", city: nil, name: nil, lat: O[0], lon: O[1]),
        FeedRouteStop(code: "RDU", city: nil, name: nil)]))
    await relaunched.tick()
    let m = relaunched.saved(id)?.matched
    check(m?.origin == "QQA" && m?.destination == "RDU" && m?.originPos == O && m?.destinationPos == D && m?.hex == nil,
          "the route is copied into the watch when it arrives, a stop with no position placed from the app's airports")
    relaunched.model.routeClient.cache = [:]
    await relaunched.tick()
    check(relaunched.saved(id)?.matched?.destinationPos == D, "and the answers being emptied later costs nothing")
    relaunched.list.remove(id)
    await relaunched.tick()
    check(relaunched.kept.isEmpty, "removing the flight removes what was kept of its questions")

    // the person turned the looked-up route down and chose no airports
    relaunched.model.routeClient.cache["XXX124"] = .some(FeedRoute(text: "A to B", plausible: true, stops: [
        FeedRouteStop(code: "QQA", city: nil, name: nil, lat: O[0], lon: O[1]),
        FeedRouteStop(code: "RDU", city: nil, name: nil, lat: D[0], lon: D[1])]))
    let refused = relaunched.flight(callsign: "XXX124", number: "XX124", route: false)
    relaunched.tracker.routeTurnedDown(refused)
    await relaunched.tick()
    Clock.t += 86_400
    relaunched.model.routeClient.cache["XXX124"] = nil
    let askedBefore = relaunched.model.routeClient.asked.count
    relaunched.tracker.cameToFront()
    await relaunched.tick()
    check(relaunched.saved(refused)?.matched?.originPos == nil && relaunched.saved(refused)?.matched?.destinationPos == nil
          && relaunched.model.routeClient.asked.count == askedBefore && relaunched.kept.contains(refused.uuidString),
          "a route the person turned down is not put back from the answers, nor asked for again")
    relaunched.list.remove(refused)
    await relaunched.tick()
    check(!relaunched.kept.contains(refused.uuidString), "and removing the flight removes that too")

    // three stops: the person says which part
    let three = relaunched.flight(callsign: "QQQ45", number: "QQ45", route: false)
    relaunched.model.routeClient.cache["QQQ45"] = .some(FeedRoute(text: "A to B to C", plausible: true,
        stops: ["RDU", "QQA", "QQB"].map { FeedRouteStop(code: $0, city: nil, name: nil) }))
    await relaunched.tick()
    check(relaunched.saved(three)?.matched == nil, "a route of three stops is not guessed at")

    // the add screen
    Clock.t = NOON
    let a = World("add")
    func answer(_ cs: String) -> String {
        switch a.tracker.routeAnswer(callsign: cs) {
        case .off: return "off"
        case .asking: return "asking"
        case .noRoute: return "noRoute"
        case .noAnswer: return "noAnswer"
        case .stops(let s): return "stops " + s.compactMap(\.code).joined(separator: ">")
        }
    }
    check(answer("XXX123") == "off" && a.model.routeClient.asked.isEmpty, "reading an answer asks nothing")
    a.tracker.askRoute(callsign: " xxx0123")
    check(a.model.routeClient.asked == ["XXX123"] && a.model.routeClient.positions == 0 && answer("XXX123") == "asking",
          "asking sends the one callsign, in its normal form, with no position")
    Clock.t += 14
    await a.tick()
    check(answer("XXX123") == "asking", "it waits")
    var told = 0
    let watching = a.tracker.objectWillChange.sink { told += 1 }
    Clock.t += 1
    await a.tick()
    check(answer("XXX123") == "noAnswer" && told >= 1, "nothing in 15 s is said, and the screen hears of it")
    // asked again later, with still no answer: it waits again, as a new question does
    Clock.t += 1200
    a.tracker.askRoute(callsign: "XXX123")
    check(answer("XXX123") == "asking" && a.model.routeClient.asked == ["XXX123", "XXX123"],
          "asked again later, the question goes again and it says it is asking, not that nothing came")
    Clock.t += 15
    await a.tick()
    check(answer("XXX123") == "noAnswer", "and 15 s on with still nothing, says so again")
    a.model.routeClient.cache["XXX123"] = .some(nil)
    check(answer("XXX123") == "noRoute", "no route known is said at once")
    a.model.routeClient.cache["XXX123"] = .some(FeedRoute(text: "A to B", plausible: true, stops: [
        FeedRouteStop(code: "QQA", city: nil, name: nil), FeedRouteStop(code: "RDU", city: nil, name: nil)]))
    check(answer("XXX123") == "stops QQA>RDU", "a route is handed over with its stops")
    watching.cancel()
    a.tracker.askRoute(callsign: "EJA123")
    a.tracker.askRoute(callsign: "ZZZ123")
    a.tracker.askRoute(callsign: "N12345")
    check(a.model.routeClient.asked == ["XXX123", "XXX123"] && answer("EJA123") == "off" && answer("N12345") == "off",
          "only a scheduled airline's flight is ever asked about (F5)")
    a.model.networkOn = false
    a.tracker.askRoute(callsign: "QQQ45")
    check(a.model.routeClient.asked == ["XXX123", "XXX123"] && answer("QQQ45") == "off", "and nothing with the public network off")
}

// ---- a whole day of questions (the #150 review, section 1.2) ------------------------------------
// The app on screen for one UTC day, a tick every 10 s, nothing covered by
// the map's own view and no refusals: one, three and ten flights leaving
// that day, with and without a radar, either never found (waiting at the
// origin) or found in the air at once and followed off screen. Their
// made-up route lies far enough east that their time, and the time their
// aircraft may be matched, cover the whole UTC day. The counts go in the
// review's table, so each line says them.
@MainActor
func dayOfAsking() async {
    guard ON else { return }
    let start = 1_768_003_200                 // 2026-01-10 00:00 UTC, the flights' date
    let from = [33.5, 60.0], to = [35.9, 65.7]
    for radar in [true, false] {
        let r = WatchBudget.rates(radar: radar)
        let refilled = 3600 / r.refillS
        let hourMost = refilled + r.bucket + r.firstLook
        for airborne in [false, true] {
            for n in [1, 3, 10] {
                Clock.t = start
                let w = World("day-\(radar ? "radar" : "alone")-\(airborne ? "up" : "waiting")-\(n)", attach: false)
                w.model.hasRadar = radar
                w.attach()
                let names = (0..<n).map { (hex: String(format: "a0%04x", 0x100 + $0), cs: "XXX\(120 + $0)") }
                var ids: [UUID] = []
                for f in names {
                    var m = Watch.Matched(origin: "QQA", destination: "QQB")
                    m.originPos = from
                    m.destinationPos = to
                    let made = w.list.add(target: .init(kind: .flight, number: f.cs, date: "2026-01-10", callsign: f.cs),
                                          role: .meeting, place: .init(kind: .me), moments: [.tookOff, .approach, .landed],
                                          dbFlags: nil, rarePrivate: nil, category: nil, matched: m, groups: .shared, now: Clock.t)
                    guard case .added(let x) = made else { fatalError("the watch was not added") }
                    ids.append(x.id)
                }
                if airborne {
                    let up = WatchMatch.toward(from, to, nm: 20)
                    w.model.answer = { _ in
                        NetworkFeed.Look(aircraft: names.map { item($0.hex, $0.cs, at: up, alt: "9000", gs: 300,
                                                                     track: WatchMatch.bearingDeg(up, to), rate: 2000) })
                    }
                }
                while Clock.t < start + 86_400 {
                    await w.tick()
                    Clock.t += 10
                }
                var hours = Array(repeating: 0, count: 24)
                for t in w.model.lookTimes where t >= start && t < start + 86_400 { hours[(t - start) / 3600] += 1 }
                let day = hours.reduce(0, +)
                let capHour = (hours.indices.first { hours[0...$0].reduce(0, +) >= r.dayCap } ?? -1) + 1
                let found = ids.filter { w.saved($0)?.matched?.hex != nil }.count
                // once the first looks are done, the bucket's refilling sets the pace
                let later = hours.dropFirst(3)
                check(day == r.dayCap && hours.allSatisfy { $0 <= hourMost } && later.allSatisfy { $0 <= refilled + r.bucket }
                      && w.model.lookTimes.count == day && found == (airborne ? n : 0),
                      "a day, \(radar ? "paired" : "no radar"), \(n) flight\(n == 1 ? "" : "s") \(airborne ? "in the air" : "waiting"): "
                      + "per hour \(hours.map(String.init).joined(separator: ",")); day \(day), the cap \(r.dayCap) reached in hour \(capHour); "
                      + "no hour above \(hourMost)")
            }
        }
    }
}

// ---- a flight that is not a scheduled airline's is never searched for (F5) ------------------------
@MainActor
func unscheduledFollow() async {
    Clock.t = NOON
    let w = World("unscheduled")
    let id = w.flight(callsign: "EJA123", number: "EJA123")
    w.model.viewNetwork["a00003"] = plane("a00003", "EJA123", at: O)
    await w.tick()
    Clock.t += 600
    let p = along(40)
    w.model.viewNetwork["a00003"] = plane("a00003", "EJA123", at: p, alt: .feet(20000), gs: 400, track: WatchMatch.bearingDeg(p, D), vrate: 1000)
    await w.tick()
    let mark = w.model.watchMarks.first { $0.id == id }
    check(w.saved(id)?.matched?.hex == "a00003" && mark != nil && mark?.scheduled == false
          && w.model.watchMarks.allSatisfy { $0.id == id || $0.scheduled },
          "a flight that is not a scheduled airline's is found when it is on the map, and its mark says it is not one")
    check(w.tracker.canOpen(id) && w.tracker.open(id) && w.model.followHex == "a00003" && w.model.watched.isEmpty,
          "on the map it is followed as any aircraft")
    await w.tick()
    w.tracker.leftFront()
    // relaunched, with the aircraft in no answer
    Clock.t += 300
    let again = World("unscheduled", again: w)
    await again.tick()
    check(again.model.watched.isEmpty && again.model.followHex == nil,
          "a relaunch does not take its follow up from where it was last heard")
    check(!again.tracker.canOpen(id) && !again.tracker.open(id) && again.model.watched.isEmpty && again.model.looks.isEmpty,
          "and off the map it cannot be opened: nothing is searched for it")
}

// ---- started again and again (the hour's ceiling holds across launches) --------------------------
// The app is started again every 60 s for three hours, as at a gate, or as
// iOS ending it between each return: the budget is made again each time
// from the three numbers kept, and no hour may hold more than the ceiling.
@MainActor
func relaunching() async {
    guard ON else { return }
    let start = 1_768_003_200
    let from = [33.5, 60.0], to = [35.9, 65.7]
    for radar in [true, false] {
        let r = WatchBudget.rates(radar: radar)
        let hourMost = 3600 / r.refillS + r.bucket + r.firstLook
        for airborne in [false, true] {
            Clock.t = start
            let name = "again-\(radar ? "radar" : "alone")-\(airborne ? "up" : "waiting")"
            var w = World(name, attach: false)
            for i in 0..<6 {
                var m = Watch.Matched(origin: "QQA", destination: "QQB")
                m.originPos = from
                m.destinationPos = to
                _ = w.list.add(target: .init(kind: .flight, number: "XXX\(120 + i)", date: "2026-01-10", callsign: "XXX\(120 + i)"),
                               role: .meeting, place: .init(kind: .me), moments: [.tookOff, .approach, .landed],
                               dbFlags: nil, rarePrivate: nil, category: nil, matched: m, groups: .shared, now: Clock.t)
            }
            var times: [Int] = []
            while Clock.t < start + 3 * 3600 {
                if Clock.t > start, (Clock.t - start) % 60 == 0 {
                    times += w.model.lookTimes
                    w.tracker.leftFront()
                    w = World(name, again: w, attach: false)
                }
                if !w.attached { w.model.hasRadar = radar; w.attach() }
                if airborne {
                    let up = WatchMatch.toward(from, to, nm: 20)
                    w.model.answer = { _ in
                        NetworkFeed.Look(aircraft: (0..<6).map { item(String(format: "a0%04x", 0x100 + $0), "XXX\(120 + $0)", at: up, alt: "9000",
                                                                        gs: 300, track: WatchMatch.bearingDeg(up, to), rate: 2000) })
                    }
                }
                await w.tick()
                Clock.t += 10
            }
            times += w.model.lookTimes
            let most = times.map { t in times.filter { $0 >= t && $0 < t + 3600 }.count }.max() ?? 0
            check(!times.isEmpty && most <= hourMost,
                  "started again every minute, \(radar ? "paired" : "no radar"), six flights \(airborne ? "in the air" : "waiting"): "
                  + "\(times.count) questions in three hours, at most \(most) in any hour, never above \(hourMost)")
        }
    }
}

// ---- the airline's times (docs/flight-lookups.md, design 4.3 to 4.5) -----------------------------
@MainActor
func leg(dep: Int, arr: Int, status: String = "scheduled", revised: Int? = nil, arrRevised: Int? = nil, gate: String? = "C19",
         number: String = "XX 123", callsign: String = "XXX123",
         from: String = "QQA", to: String = "RDU") -> FlightSearch.Leg {
    FlightSearch.Leg(number: number, callsign: callsign, airline: .init(name: "Example Air", iata: "XX", icao: "XXX"),
                     codeshare: "operator", status: status,
                     from: .init(iata: from, icao: "K" + from, name: "Example Field", city: "Exampleton", tz: "America/New_York",
                                 offset: -300, sched: dep, revised: revised, terminal: "2", gate: gate, live: true),
                     to: .init(iata: to, icao: "K" + to, name: "Example Port", city: "Raleigh/Durham", tz: "America/New_York",
                               offset: -300, sched: arr, revised: arrRevised, gate: "B7", belt: "9", live: true),
                     aircraft: .init(model: "Example 320"))
}
func found(_ legs: [FlightSearch.Leg], fetched: Int, stale: Bool = false) -> FlightLookupClient.Outcome {
    .answer(FlightSearch.Answer(ask: "find", fetched: fetched, stale: stale, legs: legs))
}
func refused(_ reason: String, retryAfter: Int? = nil) -> FlightLookupClient.Outcome {
    .refused(reason: reason, words: "The flight service said no.", retryAfter: retryAfter, resets: nil, resumes: nil)
}
/// The airline's latest news (the list and the page; never a banner).
func change(_ n: WatchTracker.News?) -> FlightSearch.Change? { n?.change }

@MainActor
func flightTimes() async {
    let FT = WatchTracker.scheduleLookups
    let enabled = FlightLookupClient.Status.enabled(route: true, nearOnly: false, daysAhead: 180)
    Clock.t = NOON
    let dep = NOON + 4 * 3_600, arr = dep + 7_200

    // ---- added from a search: the leg, its schedule, and what the card showed
    do {
        let w = World("times-add", capped: true)
        w.model.hasRadar = true
        let shown = leg(dep: dep, arr: arr, revised: dep + 20 * 60)
        let made = w.tracker.searched(shown, answer: FlightSearch.Answer(ask: "find", fetched: NOON - 600, stale: false, legs: [shown]),
                                      role: .onIt, also: nil)
        guard case .added(let a) = made, let s = w.saved(a.id) else { check(false, "a flight found by a search is added"); return }
        check(s.target.kind == .flight && s.target.number == "XX123" && s.target.date == "2026-01-10" && s.target.dateIs == .departure
              && s.target.callsign == "XXX123" && s.role == .onIt && s.place.kind == .open
              && s.moments == WatchRules.defaultMoments(target: s.target, role: .onIt),
              "a flight found by a search is added: its number, its day where it leaves, its callsign read from the number, the role's moments, place open")
        check(s.matched?.origin == nil && s.matched?.destination == nil && s.matched?.originPos == nil && s.matched?.destinationPos == nil
              && s.matched?.hex == nil && s.matched?.reg == nil,
              "nothing of the lookup goes into what the map draws: no airports, no path, no aircraft")
        let odd = leg(dep: dep, arr: arr, number: "XX 77", callsign: "XXX990")
        if case .added(let o) = w.tracker.searched(odd, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [odd]),
                                                   role: .following, also: nil) {
            check(w.saved(o.id)?.target.callsign == "XXX77" && w.saved(o.id)?.schedule?.callsign == "XXX990",
                  "the watch's callsign is read from its number, never taken from the answer (the map's tag reads it)")
            w.list.remove(o.id)
        } else { check(false, "a second flight is added") }
        check(s.schedule?.fetchedAt == NOON - 600 && s.schedule?.from.sched == dep && s.schedule?.to.sched == arr,
              "its schedule is kept, dated from the relay's fetch, not the phone's clock")
        check(s.schedule?.told?.delayMin == 20 && s.schedule?.told?.gate == "C19" && s.schedule?.told?.cancelled == nil,
              "what the card showed is remembered as told: 20 min late at gate C19")
        check(s.matched?.hex == nil, "nothing of the lookup picks an aircraft: matched has none")
        let again = WatchList(file: WatchFile(directory: w.dir), now: Clock.t).watches.first { $0.id == a.id }
        check(again?.schedule == s.schedule && again?.schedule != nil, "and it is on disk")
        check(w.model.flightClient.finds.isEmpty, "adding asks nothing")

        // two legs at once
        let first = leg(dep: dep, arr: arr), second = leg(dep: arr + 3_600, arr: arr + 9_000, from: "RDU", to: "QQB")
        let both = w.tracker.searched(first, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [first, second]),
                                      role: .following, also: second)
        if case .added = both {} else { check(false, "both legs are added") }
        check(w.list.watches.filter { $0.schedule?.from.code == "RDU" && $0.schedule?.to.code == "QQB" }.count == 1
              && w.list.watches.count == 3, "'Both legs' adds the next leg too")

    }

    // ---- a saved flight's times are refreshed: once a tick, banners once, by role
    do {
        Clock.t = NOON
        let w = World("times-refresh", capped: true)
        w.model.hasRadar = true
        w.model.flightClient.status = enabled
        let shown = leg(dep: dep, arr: arr, revised: dep + 20 * 60)
        guard case .added(let a) = w.tracker.searched(shown, answer: FlightSearch.Answer(ask: "find", fetched: NOON - 7 * 3_600, stale: false, legs: [shown]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        w.model.flightClient.reply = { _, _ in found([leg(dep: dep, arr: arr, revised: dep + 51 * 60)], fetched: Clock.t) }
        await w.tick()
        check(w.model.flightClient.hasRadar, "the flight lookup is told a radar is set up")
        if !FT {
            for _ in 0..<20 { Clock.t += 600; await w.tick() }
            check(w.model.flightClient.finds.isEmpty && w.tracker.banner == nil,
                  "with its switch off the tracker never asks for a flight's times")
            check(w.model.flightClient.statusAsks == 0, "nor the relay's status")
            let left = WatchList(file: WatchFile(directory: w.dir), now: Clock.t).watches.first { $0.id == a.id }
            check(w.saved(a.id)?.schedule == nil && left != nil && left?.schedule == nil && left?.lookup == nil
                  && left?.target.number == "XX123" && left?.target.date == "2026-01-10",
                  "times an earlier version saved are cleared, on disk too; the flight, its number and its day stay")
            return
        }
        check(w.model.flightClient.finds == ["XX123|2026-01-10|number|true"],
              "a flight whose copy is due is asked about by its number and day, as a saved flight: \(w.model.flightClient.finds)")
        check(change(w.tracker.news.last) == .delayed(51) && w.tracker.news.last?.name == "XX 123" && w.tracker.news.last?.watch == a.id
              && w.tracker.news.last?.schedule?.from.revised == dep + 51 * 60,
              "51 min late, when the card showed 20: 'XX 123 is delayed', with the new time, in the list")
        check(w.tracker.banner == nil, "and never as a banner over the map")
        check(w.saved(a.id)?.schedule?.told?.delayMin == 51 && w.saved(a.id)?.schedule?.fetchedAt == Clock.t,
              "and it is remembered as told, at once")
        w.tracker.dismissNews()
        Clock.t += 60
        await w.tick()
        check(w.model.flightClient.finds.count == 1, "not asked again while the copy is fresh")
        Clock.t += 2 * 3_600
        await w.tick()
        check(w.model.flightClient.finds.count == 2 && w.tracker.news.isEmpty, "asked again when due, and the same delay is not told twice")

        // a new gate before take-off
        w.model.flightClient.reply = { _, _ in found([leg(dep: dep, arr: arr, revised: dep + 51 * 60, gate: "C21")], fetched: Clock.t) }
        Clock.t += 2 * 3_600
        await w.tick()
        check(change(w.tracker.news.last) == .gateChange(from: "C19", to: "C21") && w.saved(a.id)?.schedule?.told?.gate == "C21"
              && w.tracker.banner == nil,
              "a new gate is told once, in the list: \(String(describing: change(w.tracker.news.last)))")
        w.tracker.dismissNews(of: a.id)

        // the leg is gone from the answer: kept, and marked
        w.model.flightClient.reply = { _, _ in found([], fetched: Clock.t) }
        Clock.t += 3_600
        await w.tick()
        let gone = w.saved(a.id)?.schedule
        check(gone != nil && gone?.notFoundAt == Clock.t && gone?.from.gate == "C21" && w.saved(a.id)?.lookup == nil,
              "a leg no longer in the answer keeps its schedule, marked as not found")
        // its old copy's time says it is due, but it waits as an empty answer would: no new call every five minutes
        let notFound = w.model.flightClient.finds.count
        for _ in 0..<12 { Clock.t += 300; await w.tick() }
        check(w.model.flightClient.finds.count == notFound,
              "a leg not found is not asked about again every five minutes: \(w.model.flightClient.finds.count - notFound) more calls in an hour")

        // cancelled: told once, and asked about nowhere afterwards
        w.model.flightClient.reply = { _, _ in found([leg(dep: dep, arr: arr, status: "cancelled", revised: dep + 51 * 60, gate: "C21")],
                                                     fetched: Clock.t) }
        // the person asks: 'Check again' is not held back by the wait
        w.tracker.checkAgain(a.id)
        await w.tracker.lookingUp?.value
        check(change(w.tracker.news.last) == .cancelled && w.saved(a.id)?.schedule?.status == "cancelled"
              && w.saved(a.id)?.schedule?.notFoundAt == nil && w.saved(a.id)?.schedule?.told?.cancelled == true && w.tracker.banner == nil,
              "a cancellation is told, once, in the list")
        if let n = w.tracker.news.last { w.tracker.dismissNews(n.id) }
        let asked = w.model.flightClient.finds.count
        for _ in 0..<8 { Clock.t += 15 * 60; await w.tick() }
        check(w.model.flightClient.finds.count == asked && w.tracker.news.isEmpty && w.tracker.banner == nil,
              "a cancelled flight is final: not asked about again")

        // the day's ceiling: a copy that stays old is asked about at most 12 times a day, and not oftener than 5 min
        Clock.t = NOON
        let far = World("times-ceiling", capped: true)
        far.model.hasRadar = true
        far.model.flightClient.status = enabled
        let later = NOON + 3 * 3_600
        let old = leg(dep: later, arr: later + 7_200)
        guard case .added(let b) = far.tracker.searched(old, answer: FlightSearch.Answer(ask: "find", fetched: NOON - 2 * 86_400, stale: false, legs: [old]),
                                                        role: .onIt, also: nil) else { check(false, "added"); return }
        far.model.flightClient.reply = { _, _ in found([old], fetched: NOON - 2 * 86_400, stale: true) }
        let start = Clock.t
        while Clock.t < start + 86_400 {
            await far.tick()
            Clock.t += 120
        }
        let times = far.model.flightClient.findTimes
        let gaps = zip(times.dropFirst(), times).map { $0 - $1 }
        check(times.count == FlightSearch.refreshesADay && (gaps.min() ?? 300) >= WatchTracker.scheduleAskGapS,
              "a copy that stays old is asked about \(times.count) times in a day, never more than \(FlightSearch.refreshesADay), at least 5 min apart")
        check(far.kept.contains("scheduleAsks") && far.kept.contains(b.id.uuidString) && !far.kept.contains("XX"),
              "the times asked are kept beside the watches, by the watch's id, with nothing of the flight")
    }

    // ---- a flight added without checking: its first lookup, an empty day, a callsign
    do {
        Clock.t = NOON
        let w = World("times-unchecked", capped: true)
        w.model.hasRadar = true
        w.model.flightClient.status = enabled
        let id = w.flight(callsign: "XXX123", number: "XX123")
        w.model.flightClient.replies = [found([], fetched: Clock.t)]
        await w.tick()
        check(w.model.flightClient.finds.count == 1 && w.saved(id)?.lookup == Watch.Lookup(at: Clock.t, result: "empty")
              && w.saved(id)?.schedule == nil,
              "a flight added without checking is looked up once; an empty day is remembered as such")
        for _ in 0..<10 { Clock.t += 1_800; await w.tick() }
        check(w.model.flightClient.finds.count == 1, "and not asked again for six hours")
        Clock.t += 3 * 3_600
        w.model.flightClient.replies = [found([leg(dep: Clock.t + 4 * 3_600, arr: Clock.t + 6 * 3_600, callsign: "XXX456")], fetched: Clock.t)]
        await w.tick()
        let s = w.saved(id)
        check(w.model.flightClient.finds.count == 2 && s?.schedule != nil && s?.lookup == nil,
              "six hours on it is asked again, and takes the airline's schedule")
        check(s?.target.callsign == "XXX123" && w.tracker.callsignNews[id] == "XXX456" && s?.target.number == "XX123"
              && s?.schedule?.callsign == "XXX456",
              "the airline's callsign is said on the page once; the watch keeps its own (the map's tag reads it)")
        w.tracker.sawCallsignNews(id)
        check(w.tracker.callsignNews[id] == nil, "once said, it is not said again")
        check(s?.matched?.hex == nil, "a lookup is never a match")
        check(w.tracker.banner == nil && w.tracker.news.isEmpty, "a meeting flight on time raises nothing")

        // meeting: a later landing is told, also in the air
        var x = w.saved(id)!
        x.matched?.state = .airborne
        x.matched?.airborneAt = Clock.t
        _ = w.list.update(x)
        let s0 = s!.schedule!
        w.model.flightClient.replies = [found([leg(dep: s0.from.sched!, arr: s0.to.sched!, arrRevised: s0.to.sched! + 20 * 60, callsign: "XXX456")],
                                              fetched: Clock.t + 4 * 3_600)]
        Clock.t += 4 * 3_600
        await w.tick()
        check(change(w.tracker.news.last) == .landsLate(20) && w.tracker.banner == nil,
              "meeting it, in the air: the later landing is told, in the list: \(String(describing: w.tracker.news.last))")
        w.tracker.dismissNews()
    }

    // ---- refusals: the relay's wait, the far day, the one it can't read, no answer
    do {
        Clock.t = NOON
        let w = World("times-refused", capped: true)
        w.model.hasRadar = true
        w.model.flightClient.status = enabled
        let id = w.flight()
        w.model.flightClient.replies = [refused("quota", retryAfter: 60)]
        await w.tick()
        check(w.model.flightClient.finds.count == 1, "asked once")
        Clock.t += 120
        await w.tick()
        check(w.model.flightClient.finds.count == 1, "after a refusal it waits at least five minutes, whatever the relay said")
        let networkStatus = w.tracker.status[id]
        check(networkStatus != .allowanceUsed && networkStatus != .unreachable, "and the network's own waits are untouched")
        Clock.t += 200
        w.model.flightClient.replies = [refused("busy", retryAfter: 900)]
        await w.tick()
        check(w.model.flightClient.finds.count == 2, "then asks again")
        Clock.t += 600
        await w.tick()
        check(w.model.flightClient.finds.count == 2, "a longer Retry-After is honoured")
        Clock.t += 301
        w.model.flightClient.replies = [refused("out_of_range")]
        await w.tick()
        check(w.saved(id)?.lookup == Watch.Lookup(at: Clock.t, result: "far"), "a day too far ahead is remembered as far")

        let u = World("times-unreadable", capped: true)
        u.model.hasRadar = true
        u.model.flightClient.status = enabled
        let uid = u.flight()
        u.model.flightClient.replies = [refused("bad_request")]
        await u.tick()
        check(u.saved(uid)?.lookup == Watch.Lookup(at: Clock.t, result: "empty") && u.kept.contains("scheduleHold"),
              "a flight the service can't read is remembered as empty")
        Clock.t += 7 * 3_600
        await u.tick()
        check(u.model.flightClient.finds.count == 1, "and waits a whole day, not six hours")
        Clock.t += 18 * 3_600
        u.model.flightClient.replies = [.noAnswer]
        await u.tick()
        check(u.model.flightClient.finds.count == 2, "then is asked again")
        Clock.t += 60
        await u.tick()
        Clock.t += 200
        await u.tick()
        check(u.model.flightClient.finds.count == 2, "no answer waits five minutes")
    }

    // ---- may no longer look up flights: every schedule goes
    do {
        Clock.t = NOON
        let w = World("times-drop", capped: true)
        w.model.hasRadar = true
        w.model.flightClient.status = enabled
        let l = leg(dep: dep, arr: arr)
        guard case .added(let a) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON - 7 * 3_600, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        let other = w.flight(number: "XX124", route: false)
        var o = w.saved(other)!
        o.lookup = Watch.Lookup(at: Clock.t, result: "empty")
        _ = w.list.update(o)
        w.model.flightClient.replies = [.notEnabled]
        await w.tick()
        if FT {
            check(w.saved(a.id)?.schedule == nil && w.saved(other)?.lookup == nil && w.model.flightClient.forgot >= 1
                  && w.saved(a.id)?.target.number == "XX123" && w.saved(a.id)?.target.date == "2026-01-10",
                  "'not enabled' drops every schedule and lookup and forgets the status; the number and day the person chose stay")
            let disk = WatchList(file: WatchFile(directory: w.dir), now: Clock.t).watches
            check(disk.allSatisfy { $0.schedule == nil && $0.lookup == nil }, "on disk too")
        }
        // the pairings say there is no radar
        guard case .added(let b) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        NotificationCenter.default.post(name: WatchTracker.noPairings, object: nil)
        check(w.saved(b.id)?.schedule == nil, "when the relay lists no radar for this phone, its schedules go")
        // a remembered 'not enabled' status with a schedule left
        guard case .added(let c) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        w.model.flightClient.status = .notEnabled
        Clock.t += 10
        await w.tick()
        check(w.saved(c.id)?.schedule == nil, "a status of 'not enabled' drops what is left")
        // edited into another flight: its schedule goes
        guard case .added(let d) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        var e = w.saved(d.id)!
        e.target.date = "2026-01-11"
        w.tracker.edited(e)
        check(w.saved(d.id)?.schedule == nil && w.saved(d.id)?.target.date == "2026-01-11", "a flight edited to another day loses its schedule")
        guard case .added(let g) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        var h = w.saved(g.id)!
        h.note = "a note"
        h.schedule = nil
        w.tracker.edited(h)
        check(w.saved(g.id)?.schedule != nil && w.saved(g.id)?.note == "a note", "an edit of the note keeps the tracker's schedule")
    }

    // ---- kept six days from the relay's fetch, for every role
    do {
        Clock.t = NOON
        let w = World("times-keep", capped: true)
        let fetched = NOON - 6 * 86_400 - 1
        let l = leg(dep: dep, arr: arr)
        var ids: [Watch.Role: UUID] = [:]
        for role in Watch.Role.allCases {
            guard case .added(let a) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: fetched, stale: false, legs: [l]),
                                                          role: role, also: nil) else { check(false, "added"); return }
            ids[role] = a.id
        }
        let fresh = leg(dep: dep + 86_400, arr: arr + 86_400, number: "XX 124")
        guard case .added(let young) = w.tracker.searched(fresh, answer: FlightSearch.Answer(ask: "find", fetched: NOON - 6 * 86_400 + 60,
                                                                                            stale: false, legs: [fresh]),
                                                          role: .onIt, also: nil) else { check(false, "added"); return }
        let empty = w.flight(number: "XX125", route: false)
        var e = w.saved(empty)!
        e.lookup = Watch.Lookup(at: NOON - 6 * 86_400 - 1, result: "empty")
        _ = w.list.update(e)
        await w.tick()
        check(Watch.Role.allCases.allSatisfy { w.saved(ids[$0]!)?.schedule == nil },
              "a copy fetched more than six days ago goes for every role, 'I'm on it' and 'I'm meeting it' too, even with lookups off")
        check(w.saved(young.id)?.schedule != nil, "one fetched a minute under six days ago stays")
        check(w.saved(empty)?.lookup == nil, "a lookup's result goes after six days too")
        let disk = WatchList(file: WatchFile(directory: w.dir), now: Clock.t).watches
        check(disk.filter { $0.id != young.id }.allSatisfy { $0.schedule == nil && $0.lookup == nil }, "on disk too")
        Clock.t += 61
        await w.tick()
        check(w.saved(young.id)?.schedule == nil, "and it goes a minute later")
    }

    // ---- a cancelled flight asks the network about no area
    if ON {
        Clock.t = NOON
        let w = World("times-cancelled")
        let id = w.flight(moments: [.tookOff, .heard, .approach, .landed])
        var x = w.saved(id)!
        x.schedule = Watch.Schedule(fetchedAt: NOON, status: "cancelled", from: .init(code: "QQA", sched: NOON + 3_600),
                                    to: .init(code: "RDU", sched: NOON + 9_000))
        _ = w.list.update(x)
        for _ in 0..<6 { await w.tick(); Clock.t += 400 }
        check(w.model.looks.isEmpty, "a cancelled flight asks the network about no area")
    }

    // ---- a schedule alone never picks an aircraft: only the person's callsign does
    do {
        Clock.t = NOON
        let w = World("times-planned", capped: true)
        let l = leg(dep: NOON + 1_800, arr: NOON + 9_000, callsign: "XXX123")
        guard case .added(let a) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        // its route as the route records (or the person) give one: never from the lookup
        var r = w.saved(a.id)!
        var m = r.matched ?? Watch.Matched()
        m.origin = "QQA"; m.destination = "RDU"; m.originPos = O; m.destinationPos = D
        r.matched = m
        _ = w.list.update(r)
        await w.tick()
        check(w.saved(a.id)?.matched?.hex == nil, "with nothing in sight nothing is matched")
        // A watch from an earlier build may still name a planned aircraft: it is not read.
        if let data = try? JSONEncoder().encode(w.saved(a.id)!), let text = String(data: data, encoding: .utf8) {
            let old = text.replacingOccurrences(of: "\"model\":\"Example 320\"", with: "\"model\":\"Example 320\",\"plannedHex\":\"a00009\"")
            check(old.contains("plannedHex"), "an old watch with a planned aircraft is made")
            if let back = try? JSONDecoder().decode(Watch.self, from: Data(old.utf8)) {
                _ = w.list.update(back)
                check(w.saved(a.id)?.schedule != nil, "the old watch still reads, with its schedule")
            } else { check(false, "the old watch decodes") }
        }
        // at the gate under no callsign, alone, and under another callsign: never the flight
        w.model.viewNetwork["a00009"] = plane("a00009", "", at: O)
        await w.tick()
        check(w.saved(a.id)?.matched?.hex == nil && w.tracker.doubts[a.id] == nil,
              "an aircraft at the gate showing no callsign is not the flight, whatever a lookup said (section 14)")
        w.model.viewNetwork["a00009"] = plane("a00009", "YYY456", at: O)
        await w.tick()
        check(w.saved(a.id)?.matched?.hex == nil && w.tracker.doubts[a.id] == nil, "nor one under another callsign")
        // the person's callsign at the gate: matched by the rules
        w.model.viewNetwork["a00010"] = plane("a00010", "XXX123", at: O)
        await w.tick()
        check(w.saved(a.id)?.matched?.hex == "a00010", "the aircraft showing the flight's callsign is the flight")
    }

    // ---- 'Check again', the status at the front, and nothing while unavailable
    do {
        Clock.t = NOON
        let w = World("times-front", capped: true)
        w.model.hasRadar = true
        let l = leg(dep: dep, arr: arr)
        guard case .added(let a) = w.tracker.searched(l, answer: FlightSearch.Answer(ask: "find", fetched: NOON, stale: false, legs: [l]),
                                                      role: .onIt, also: nil) else { check(false, "added"); return }
        await Task.yield()
        let atOpen = w.model.flightClient.statusAsks
        w.tracker.cameToFront()
        await Task.yield()
        await Task.yield()
        check(!FT || (atOpen >= 1 && w.model.flightClient.statusAsks == atOpen + 1),
              "the relay's status is asked when the app opens and when it comes to the front")
        w.tracker.checkAgain(a.id)
        await w.tracker.lookingUp?.value
        check(w.model.flightClient.finds.isEmpty, "with lookups unavailable 'Check again' asks nothing")
        w.model.flightClient.status = enabled
        w.model.flightClient.replies = [found([l], fetched: NOON)]
        w.tracker.checkAgain(a.id)
        await w.tracker.lookingUp?.value
        check(w.model.flightClient.finds.count == (FT ? 1 : 0), "'Check again' asks at once, though the copy is fresh")
        w.model.flightClient.switchOn = false
        for _ in 0..<10 { Clock.t += 3_600; await w.tick() }
        check(w.model.flightClient.finds.count == (FT ? 1 : 0), "with the Settings switch off nothing is asked")
    }
}

// ---- "Alert me when" from a search that did not see it (#219) -------------------------------------
// A watch made from a search is never removed, and nothing is said, when its
// aircraft turns out hidden or private: that would tell that it exists and
// is near. A visible one still matches.
@MainActor
func fromSearch() async {
    guard ON else { return }
    func at(_ nm: Double) -> [Double] { WatchMatch.destination(from: D, bearing: 0, nm: nm) }
    func world(_ name: String) -> World {
        let w = World(name, attach: false)
        w.model.hasRadar = true
        w.model.connected = true
        w.model.home = Coordinate(lat: D[0], lon: D[1])
        w.attach()
        return w
    }
    func kept(_ w: World, _ id: UUID, _ what: String) {
        let s = w.saved(id)
        check(s != nil && s?.fromSearch == true && w.list.watches.count == 1 && !w.tracker.removedNote,
              what + ": the watch stays, with nothing said")
        check(s?.matched?.hex == nil && s?.matched?.nearAt == nil && w.tracker.banner == nil && w.tracker.mark(of: id) == nil,
              what + ": no match, no alert, no mark")
    }

    // the reply is the same whether or not the phone already knows it is hidden
    let known = world("search-known-hidden")
    let hid = plane("a00008", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    hid.dbFlags = 8
    known.model.planes["a00008"] = hid
    let unknown = world("search-not-known")
    if case .added(let k) = known.tracker.keepAnEye(reg: nil, hex: "a00008"), case .added = unknown.tracker.keepAnEye(reg: nil, hex: "a00008") {
        await known.tick()
        check(known.saved(k.id) != nil && !known.tracker.removedNote && known.tracker.banner == nil,
              "an aircraft the phone knows is hidden is added just as one it has never seen, and stays")
    } else {
        check(false, "an aircraft the phone knows is hidden is added just as one it has never seen")
    }

    // by its address: hidden by the radar's own record, near and heard
    var w = world("search-hex-hidden")
    guard case .added(let a) = w.tracker.keepAnEye(reg: nil, hex: "A00009") else { check(false, "a watch from a search is made"); return }
    check(a.target.hex == "a00009" && a.target.reg == nil && a.fromSearch == true && a.place.kind == .radar,
          "made from a search: by its address, near the radar, marked as from a search")
    var p = plane("a00009", "N12345", at: at(30), alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    p.dbFlags = 8
    w.model.planes["a00009"] = p
    await w.tick()
    Clock.t += 300
    p = plane("a00009", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    p.dbFlags = 8
    w.model.planes["a00009"] = p
    await w.tick()
    kept(w, a.id, "an address kept from a search, the radar says hidden")

    // by its address, with no radar: hidden by the network's word only (nearMe)
    Clock.t = NOON
    w = World("search-hex-net")
    w.model.me = Coordinate(lat: D[0], lon: D[1])
    guard case .added(let b) = w.tracker.keepAnEye(reg: nil, hex: "a00009") else { check(false, "made with no radar"); return }
    check(b.place.kind == .me, "with no radar it is near the person")
    p = plane("a00009", "N12345", at: at(2), alt: .feet(3000), gs: 120, track: 180)
    p.dbFlags = 4
    w.model.nearMe["a00009"] = p
    await w.tick()
    kept(w, b.id, "an address kept from a search, the network says hidden")

    // by its tail: the radar identifies it, and it is hidden
    Clock.t = NOON
    w = world("search-tail-hidden")
    guard case .added(let c) = w.tracker.keepAnEye(reg: "N-12345", hex: nil) else { check(false, "made by its tail"); return }
    check(c.target.reg == "N12345" && c.target.hex == nil && c.fromSearch == true, "by its tail, in capitals with no dash")
    p = plane("a00009", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    p.reg = "N12345"
    p.dbFlags = 8
    w.model.planes["a00009"] = p
    await w.tick()
    kept(w, c.id, "a tail kept from a search, the radar says hidden")
    check(w.saved(c.id)?.target.hex == nil, "and it takes no address from it")

    // by its tail: a private person's, by the radar's mark
    Clock.t = NOON
    w = world("search-tail-private")
    guard case .added(let d) = w.tracker.keepAnEye(reg: "N12345", hex: nil) else { check(false, "made by its tail"); return }
    p = plane("a00009", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    p.reg = "N12345"
    p.rare = FeedRare(kind: "private", label: "Private", isPrivate: true)
    w.model.planes["a00009"] = p
    await w.tick()
    kept(w, d.id, "a tail kept from a search, a private person's")

    // by its tail: a visible one is matched as any other
    Clock.t = NOON
    w = world("search-tail-visible")
    guard case .added(let e) = w.tracker.keepAnEye(reg: "N12345", hex: nil) else { check(false, "made by its tail"); return }
    p = plane("a00009", "N12345", at: at(30), alt: .feet(5000), gs: 140, track: 180, network: false, fromFeed: true)
    p.reg = "N12345"
    w.model.planes["a00009"] = p
    await w.tick()
    check(w.saved(e.id)?.target.hex == "a00009" && w.tracker.mark(of: e.id)?.hex == "a00009",
          "a visible aircraft with that tail gives the watch its address and a mark")
    w.tracker.dismissBanner()
    Clock.t += 300
    w.model.planes["a00009"] = plane("a00009", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    await w.tick()
    check(moment(w.tracker.banner)?.moment == .near && w.saved(e.id)?.matched?.nearAt != nil, "and it is told when near")

    // the mark is kept in the file, and an older file without it still loads
    let again = World("search-tail-visible", again: w)
    check(again.saved(e.id)?.fromSearch == true, "the mark is saved with the watch")
    let older = #"{"id":"00000000-0000-4000-8000-000000000001","created":1,"target":{"kind":"aircraft","hex":"a00009"},"place":{"kind":"radar"},"moments":["near"],"showOnRadar":false,"secret":"AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA="}"#  // a made-up, all-zero secret: notsecret
    let old = try? JSONDecoder().decode(Watch.self, from: Data(older.utf8))
    check(old != nil && old?.fromSearch == nil, "a watch saved before the mark loads, as not from a search")

    // one made from an aircraft on the map still goes when it turns out hidden
    Clock.t = NOON
    w = world("map-hidden")
    let f = w.tail("a00009")
    p = plane("a00009", "N12345", at: at(4), alt: .feet(3000), gs: 120, track: 180, network: false, fromFeed: true)
    p.dbFlags = 8
    w.model.planes["a00009"] = p
    await w.tick()
    check(w.saved(f) == nil && w.tracker.removedNote, "a watch made from the map whose aircraft turns out hidden goes, as before")
}

check(WatchTracker.silentAfterS == 720 && WatchTracker.pruneEveryS == 300,
      "a flight in the air unheard for 12 minutes is silent by the clock, as the rules page says; the list is pruned every five minutes")
Clock.t = NOON
await fromAnAlert()
await wholeFlight()
await picking()
await turnsOutHidden()
await hiddenAfterLanding()
await editing()
await aircraftWatch()
await fromDetails()
await lastHeard()
await heardByRadar()
await leaving()
await filling()
await following()
await asking()
await longUnheard()
await knownHidden()
await bannersGo()
await staleFollow()
await routes()
await dayOfAsking()
await relaunching()
await unscheduledFollow()
await flightTimes()
await fromSearch()
print(failed == 0 ? "DONE" : "DONE with \(failed) failed")
exit(failed == 0 ? 0 : 1)
'''

with tempfile.TemporaryDirectory() as tmp:
    work = pathlib.Path(tmp)
    (work / "fakes.swift").write_text(FAKES)
    (work / "main.swift").write_text(MAIN)
    off = raw
    for name in SWITCHES[:3]:
        off = off.replace("static let %s = true" % name, "static let %s = false" % name)
    (work / "off").mkdir()
    (work / "off/WatchTracker.swift").write_text(off)
    check(raw.count("= true") - off.count("= true") == 3, "the copy has every switch off and is otherwise the same file")
    search = (MODELS / "FlightSearch.swift").read_text()
    (work / "FlightSearch.swift").write_text(search.replace("looksUpTimes = false", "looksUpTimes = true"))    # "on" runs with the airline's times, "off" as shipped
    shared = [str(MODELS / n) for n in REAL if n != "FlightSearch.swift"] + [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift"),
                                                  str(work / "fakes.swift"), str(work / "main.swift")]
    for label, tracker in (("on", TRACKER), ("off", work / "off/WatchTracker.swift")):
        exe = work / ("run-" + label)
        built = subprocess.run([swiftc, "-swift-version", "5", *shared, str((MODELS if label == "off" else work) / "FlightSearch.swift"), str(tracker), "-o", str(exe)], capture_output=True, text=True)
        check(built.returncode == 0, "the tracker compiles for the Mac with every switch %s%s"
              % (label, "" if built.returncode == 0 else ": " + built.stderr[-4000:]))
        if built.returncode != 0:
            continue
        store = work / ("store-" + label)
        store.mkdir()
        ran = subprocess.run([str(exe), str(TABLE), str(store)], capture_output=True, text=True)
        lines = ran.stdout.splitlines()
        check(bool(lines) and lines[-1] in ("DONE", ) or any(l.startswith("DONE") for l in lines[-1:]),
              "and runs to the end" + ("" if lines and lines[-1].startswith("DONE") else ": " + ran.stderr[-1500:]))
        seen = 0
        for line in lines:
            if line.startswith("ok   ") or line.startswith("FAIL "):
                seen += 1
                check(line.startswith("ok   "), line[5:])
            elif not line.startswith("DONE"):
                check(False, "nothing else is printed: " + line[:160])
        check(seen >= (60 if label == "off" else 110), "%s: %d checks ran" % (label, seen))
        check(not ran.stderr.strip(), "nothing is written to the error stream" + (": " + ran.stderr[-400:] if ran.stderr.strip() else ""))

print("\n%d FAILED" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
