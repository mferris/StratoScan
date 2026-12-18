#!/usr/bin/env python3
"""Following a watched flight through gaps in coverage (#170).

An ordinary follow is given up after half an hour of looking, or two hours
from its last report, and is kept in the app's preferences across a relaunch
(#147). A watched flight on its way is different in four ways, all in
RadarViewModel:

- neither limit ends it; after half an hour of looking it is asked about
  every 60 s, not every 30;
- while it is missing it is shown where its watch works it out to be, which
  bends toward the destination, not straight on along its last track;
- it is never written to preferences, which are backed up: where it is stays
  with its watch, in a folder that is not. The watches' tracker takes the
  follow up again after a relaunch, from the watch's own last position;
- a flight opened from the list is followed from that position even when no
  answer the app has holds it (followWatched).

A watched aircraft (not a flight) has no estimate and no kept position, and a
flight that has landed is over: both are followed as any other aircraft.

The first part reads the Swift. Where swiftc is installed the second compiles
the view model's own follow code, cut from the file, with stand-ins round it,
and runs it. tests/test_app_netview.py runs the network's side (watchLook and
a watch's own refusals).

Run: python3 tests/test_app_watch_follow.py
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


raw_vm = (IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text()
vm = code(raw_vm)
match = code((IOS / "StratoScan/Models/WatchMatch.swift").read_text())


def secs(name):
    m = re.search(r"static let %s: TimeInterval = ([\d* ]+)" % name, vm)
    return eval(m.group(1)) if m else None


# ---- which follow is a watched flight's -------------------------------------------------
check("var watchMarks: [WatchMark] = []" in vm and "@Published var watchMarks" not in vm,
      "the watches' marks are a plain list the tracker writes: the canvas reads it every frame")
poll = body(vm, "private func pollOnce()")
check(poll.rstrip("} \n").endswith("onTick?()") and poll.count("onTick?()") == 1,
      "the tracker is told at the end of every poll, after the follow has been checked")
mark = body(match, "struct WatchMark: Identifiable, Equatable")
check(all(x in mark for x in ("var kind: Watch.Target.Kind", "var hex: String?", "var state: Watch.State",
                              "var position: [Double]?", "var estimated: Bool")),
      "a mark says what kind of watch it is, which aircraft, its state, and a place that may be an estimate")
fm = body(vm, "var followMark: WatchMark?")
check("watchMarks.first { $0.kind == .flight && $0.hex == h }" in fm and "guard let h = followHex" in fm,
      "the followed aircraft is a watched flight when a flight's mark has its address: never a watched aircraft's")
gaps = body(vm, "var followThroughGaps: Bool")
check("m.scheduled && m.state != .landed && m.state != .probablyLanded && m.state != .lost" in gaps and "followTakenFromWatch" in gaps
      and "var scheduled: Bool" in mark,
      "followed through gaps while it is on its way: not once it has landed, probably has, or is lost")
grace = body(vm, "private var followTakenFromWatch: Bool")
check("w.hex == followHex" in grace and "< Self.followFromWatchGraceS" in grace and secs("followFromWatchGraceS") == 60,
      "a follow just taken up from a watch counts as one for a minute, until the tracker's marks are written")

# ---- not given up ------------------------------------------------------------------------
cf = body(vm, "private func checkFollow()")
check(re.search(r"if !networkOn \|\| DemoFeed\.isOn \|\| !followThroughGaps\s+&& \(now\.timeIntervalSince\(f\.searchingSince \?\? now\) > "
                r"Self\.followSearchMaxS\s+\|\| now\.timeIntervalSince\(f\.seenAt\) > Self\.followMaxS\) \{\s+endFollow\(\)", cf) is not None,
      "neither limit ends a watched flight's follow; the network turned off still does")
check((secs("followSearchMaxS"), secs("followMaxS"), secs("followLongInterval")) == (1800, 7200, 60),
      "the limits are 30 minutes of looking and 2 hours from its last report; past the first, every 60 s")
long_ = body(vm, "private var followSearchLong: Bool")
check("guard followSearching, followThroughGaps," in long_ and "> Self.followSearchMaxS" in long_,
      "only a watched flight is ever looked for that long")
pv = body(vm, "private func pollNetworkAroundView()")
check(pv.count("followSearchLong ? Self.followLongInterval") == 2
      and all(before in pv for before in ("plan.isTiled ? Self.networkTiledInterval : followSearchLong ? Self.followLongInterval",
                                          "plan.isTiled && !look.partial ? Self.networkTiledInterval : followSearchLong ? Self.followLongInterval")),
      "with the view on it, the view's question waits 60 s then (a wide view its own minute)")
due = body(vm, "private var followAskDue: Bool")
check("!followSearchLong || Date().timeIntervalSince(followAskedAt) >= Self.followLongInterval" in due
      and "if self?.followAskDue ?? true { await self?.pollNetworkAroundFollow() }" in poll,
      "with the view off it, its own question waits 60 s too")
check("followThroughGaps" not in body(vm, "private var followSearchReachNm: Double?")
      and "min(Self.followSearchMaxHalfNm," in body(vm, "private var followSearchReachNm: Double?"),
      "its search stays one shared disc round the estimate, as any follow's")
check("followSearching && followThroughGaps" in body(vm, "var followOutOfCoverage: Bool"),
      'the screens can tell "out of coverage, estimated" from "looking for"')
content = (IOS / "StratoScan/Views/ContentView.swift").read_text()
check('viewModel.followOutOfCoverage ? "\\(name) · OUT OF COVERAGE, ESTIMATED"' in content
      and '"\\(viewModel.followName) · OUT OF COVERAGE, ESTIMATED · \\(rangeText)"' in content
      and '"\\(name), out of coverage, estimated position, followed"' in content,
      "and do: the follow chip, what VoiceOver reads of it, and the line under the bar")

# ---- where it should be ------------------------------------------------------------------
est = body(vm, "func followEstimate(at now: Date = Date()) -> Coordinate?")
check("if followSearching, let m = followMark, m.estimated, let p = m.position, p.count == 2 {" in est
      and est.index("m.estimated") < est.index("f.speed"),
      "missing, a watched flight is where its watch works it out to be, before its last track is carried on")

# ---- not in preferences ------------------------------------------------------------------
keep = body(vm, "func keepFollow(")
check("if followMark != nil || followTakenFromWatch {" in keep
      and keep.index("followMark != nil") < keep.index("UserDefaults.standard.set(data, forKey: Self.followKey)")
      and keep.index("followMark != nil") < keep.index("followSavedAt = Date()"),
      "a watched flight's follow is never written to preferences, which are backed up")
skipped = keep[keep.index("if followMark != nil"):keep.index("guard now ||")]
check("UserDefaults.standard.removeObject(forKey: Self.followKey)" in skipped and "return" in skipped,
      "and a copy made before it was watched is removed")
check(vm.count("UserDefaults.standard.set(data, forKey: Self.followKey)") == 1 and vm.count("forKey: Self.followKey") == 7,
      "nothing else writes the kept follow (%d uses of its key)" % vm.count("forKey: Self.followKey"))

# ---- taken up from the watch -------------------------------------------------------------
fw = body(vm, "func followWatched(_ fix: FollowedFix) -> Bool")
check(fw.startswith("func followWatched(") and "guard !isHidden(fix.hex) else { return false }" in fw,
      "an aircraft whose operator asked not to be tracked is not followed this way either")
check("guard inHand || (networkOn && !DemoFeed.isOn) else { return false }" in fw,
      "nor one in no answer with nothing that could find it")
check("followFix = f" in fw and "followSearching = true" in fw and fw.index("followFix = f") < fw.index("followHex = f.hex"),
      "it is looked for from the watch's own last position, which is in hand before the follow begins")
check("print(" not in fw and "NSLog" not in vm.split("func followWatched(")[1].split("var isStale")[0],
      "nothing about it is logged")

# ---- compiled ----------------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    def decl(start, src=raw_vm):
        b = body(src, start)
        check(bool(b), "the code to compile is there: " + start.strip())
        return b

    lattice = decl("enum NetLattice {", (IOS / "Shared/NetLattice.swift").read_text())
    cut = "\n    ".join(decl(x) for x in (
        "struct FollowedFix: Codable, Equatable {",
        "func follow(_ hex: String) {",
        "private func endFollow() {",
        "func followEstimate(at now: Date = Date()) -> Coordinate? {",
        "private var followSearchLong: Bool {",
        "private var followAskDue: Bool {",
        "private func followChanged(from old: String?) {",
        "private func checkFollow() {",
        "func keepFollow(now: Bool = true) {",
        "var followMark: WatchMark? {",
        "var followThroughGaps: Bool {",
        "private var followTakenFromWatch: Bool {",
        "var followOutOfCoverage: Bool {",
        "func viewCovers(_ at: Coordinate, reach: Double) -> Bool {",
        "static func planCovers(",
    ))
    # its attribute comes with it
    cut += "\n    @discardableResult\n    " + decl("func followWatched(_ fix: FollowedFix) -> Bool {")
    # the checks below call them from outside the class
    cut = re.sub(r"(?m)^(\s*)private (func|var) ", r"\1\2 ", cut)
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text('''import Foundation
struct Coordinate: Equatable, Codable { let lat: Double; let lon: Double }
%(lattice)s
enum Geo {
    static func localOffset(of c: Coordinate, from centre: Coordinate) -> (east: Double, north: Double) {
        ((c.lon - centre.lon) * 60 * cos(centre.lat * .pi / 180), (c.lat - centre.lat) * 60)
    }
}
enum DemoFeed { static var isOn = false }
/// As much of the watches' types as the follow reads.
enum Watch {
    enum State { case waiting, airborne, estimated, approach, landed, probablyLanded, lost }
    enum Target { enum Kind { case flight, aircraft, type, group } }
}
struct WatchMark {
    var kind: Watch.Target.Kind = .flight
    var hex: String?
    var state: Watch.State = .airborne
    var position: [Double]?
    var estimated = false
    var scheduled = true
}
enum WatchRules { static func isHidden(dbFlags: Int?) -> Bool { false } }
final class PlaneState { let hex: String; init(hex: String) { self.hex = hex } }
enum NetworkFeed {
    struct Plan {
        let centre: Coordinate; let coveredNm: Double; var isTiled = false
        func holds(_ lat: Double, _ lon: Double) -> Bool { NetLattice.nm(centre.lat, centre.lon, lat, lon) <= coveredNm }
    }
}
@MainActor final class M {
    static let followQuietS: TimeInterval = 90
    static let followSearchMaxS: TimeInterval = 30 * 60
    static let followSlowAfterS: TimeInterval = 3 * 60
    static let followMaxS: TimeInterval = 2 * 3600
    static let followLongInterval: TimeInterval = 60
    static let followFromWatchGraceS: TimeInterval = 60
    static let networkDropInterval: TimeInterval = 120
    static let followKey = "stratoscan.follow"
    var followSavedAt = Date.distantPast
    var followFromWatch: (hex: String, at: Date)?
    var followHex: String? { didSet { followChanged(from: oldValue) } }
    var followCentred = false { didSet { if followCentred != oldValue { keepFollow() } } }
    var followFix: FollowedFix?
    var followSearching = false
    var followAskedAt = Date.distantPast
    var watchMarks: [WatchMark] = []
    var networkOn = true
    var networkPaused = false
    var isDemo = false
    var rangeNm = 40.0
    var personMoved = false
    var hasViewCentre = true
    var viewCentre = Coordinate(lat: 0, lon: 0)
    var panCentre: Coordinate?
    var planes: [String: PlaneState] = [:]
    var viewNetwork: [String: PlaneState] = [:]
    var nearMe: [String: PlaneState] = [:]
    var hidden: Set<String> = []
    var lastHeard = Date()
    var missed = 0
    var wantsViewNetwork = true
    var viewNetworkShown: NetworkFeed.Plan?
    var viewNetworkAnsweredAt = Date.distantPast
    func isHidden(_ hex: String) -> Bool { hidden.contains(hex) }
    func plane(_ hex: String) -> PlaneState? { planes[hex] ?? viewNetwork[hex] ?? nearMe[hex] }
    func fix(of p: PlaneState) -> FollowedFix? {
        FollowedFix(hex: p.hex, cs: "XXX123", lat: 35.8776, lon: -78.7875, track: 90, speed: 300, at: Date(), seenAt: Date(), searchingSince: nil, rangeNm: rangeNm)
    }
    func followLastHeard(_ h: String) -> Date { lastHeard }
    func followMissed() { missed += 1 }
    %(cut)s
}
func say(_ tag: String, _ ok: Bool) { print(tag, ok ? "yes" : "no") }
let key = "stratoscan.follow"
@MainActor func kept() -> String? {
    UserDefaults.standard.data(forKey: key).flatMap { try? JSONDecoder().decode(M.FollowedFix.self, from: $0) }?.hex
}
UserDefaults.standard.removeObject(forKey: key)
/// Last heard `ago` seconds back, east of RDU, flying east at 420 kt; looked for since `looking` seconds back.
@MainActor func fix(_ hex: String, ago: TimeInterval, looking: TimeInterval?) -> M.FollowedFix {
    M.FollowedFix(hex: hex, cs: "XXX123", lat: 35.8776, lon: -78.7875, track: 90, speed: 420,
                  at: Date().addingTimeInterval(-ago), seenAt: Date().addingTimeInterval(-ago),
                  searchingSince: looking.map { Date().addingTimeInterval(-$0) }, rangeNm: 25)
}
/// An aircraft followed and being looked for, as the view model would hold it.
@MainActor func looking(_ hex: String, ago: TimeInterval, for s: TimeInterval, marks: [WatchMark] = []) -> M {
    let m = M()
    m.watchMarks = marks
    m.followFix = fix(hex, ago: ago, looking: s)
    m.followSearching = true
    m.followHex = hex
    return m
}
// (in a function of the main actor's: the second half of an && is not, at the top of a file)
@MainActor func run() {
let est = [41.25, -30.5]
let flight = WatchMark(kind: .flight, hex: "a1", state: .estimated, position: est, estimated: true)

// ---- an ordinary follow: as before
var m = looking("a1", ago: 600, for: 1700)
m.checkFollow()
say("O_KEPT", m.followHex == "a1")
m = looking("a1", ago: 600, for: 1801)
m.checkFollow()
say("O_SEARCHED", m.followHex == nil)
m = looking("a1", ago: 7300, for: 10)
m.checkFollow()
say("O_OLD", m.followHex == nil)
m = looking("a1", ago: 600, for: 1801)
say("O_PACE", m.followAskDue && !m.followSearchLong && !m.followThroughGaps && !m.followOutOfCoverage)
m = looking("a1", ago: 600, for: 100)
m.keepFollow()
say("O_SAVED", kept() == "a1")
let dead = m.followEstimate()!
// ten minutes at 420 kt is 70 nm east
say("O_ESTIMATE", abs(dead.lat - 35.8776) < 0.01 && abs(NetLattice.nm(35.8776, -78.7875, dead.lat, dead.lon) - 70) < 1.5)
m.followHex = nil
say("O_FORGOTTEN", kept() == nil)

// ---- a watched flight on its way
m = looking("a1", ago: 5 * 3600, for: 3 * 3600, marks: [flight])
m.checkFollow()
say("W_KEPT", m.followHex == "a1" && m.followSearching)
say("W_SAYS", m.followOutOfCoverage && m.followThroughGaps && m.followMark != nil)
say("W_ESTIMATE", m.followEstimate() == Coordinate(lat: est[0], lon: est[1]))
m.followAskedAt = Date().addingTimeInterval(-40)
say("W_PACE", m.followSearchLong && !m.followAskDue)
m.followAskedAt = Date().addingTimeInterval(-61)
say("W_PACEDUE", m.followAskDue)
// not long yet: the usual pace
m = looking("a1", ago: 900, for: 900, marks: [flight])
say("W_NOTLONG", !m.followSearchLong && m.followAskDue)
// a copy from before it was watched goes, and none is written
UserDefaults.standard.set(try! JSONEncoder().encode(fix("a1", ago: 5, looking: nil)), forKey: key)
m.keepFollow()
say("W_UNSAVED", UserDefaults.standard.object(forKey: key) == nil)
m.followCentred = true
m.keepFollow(now: true)
say("W_NEVERSAVED", UserDefaults.standard.object(forKey: key) == nil)
// heard again: its own report leads, not the watch's estimate
m.followSearching = false
let heard = m.followEstimate()!
say("W_HEARD", heard != Coordinate(lat: est[0], lon: est[1]) && abs(heard.lat - 35.8776) < 0.01)
// the watch has no estimate yet: its last track, as any follow
var plain = flight
plain.estimated = false
plain.state = .airborne
m = looking("a1", ago: 600, for: 100, marks: [plain])
say("W_NOESTIMATE", abs(m.followEstimate()!.lat - 35.8776) < 0.01 && m.followThroughGaps)
// the network turned off: nothing is looking, and it ends
m = looking("a1", ago: 600, for: 100, marks: [flight])
m.networkOn = false
m.checkFollow()
say("W_NETOFF", m.followHex == nil)
// Sky view has the network: left alone meanwhile, as any follow
m = looking("a1", ago: 5 * 3600, for: 3 * 3600, marks: [flight])
m.networkPaused = true
m.checkFollow()
say("W_PAUSED", m.followHex == "a1")

// ---- landed, another aircraft's mark, a watched aircraft: an ordinary follow's limits
for (tag, mk) in [("L_LANDED", WatchMark(kind: .flight, hex: "a1", state: .landed)),
                  ("L_PROBABLY", WatchMark(kind: .flight, hex: "a1", state: .probablyLanded)),
                  ("L_LOST", WatchMark(kind: .flight, hex: "a1", state: .lost, position: est, estimated: true)),
                  ("L_OTHER", WatchMark(kind: .flight, hex: "b2", state: .estimated, position: est, estimated: true)),
                  ("L_AIRCRAFT", WatchMark(kind: .aircraft, hex: "a1", state: .airborne)),
                  ("L_NOHEX", WatchMark(kind: .flight, hex: nil, state: .waiting)),
                  ("L_UNSCHEDULED", WatchMark(kind: .flight, hex: "a1", state: .estimated, position: est, estimated: true, scheduled: false))] {
    m = looking("a1", ago: 600, for: 1801, marks: [mk])
    let through = m.followThroughGaps, out = m.followOutOfCoverage, long = m.followSearchLong
    m.checkFollow()
    say(tag, m.followHex == nil && !through && !out && !long)
}
// a landed flight's place still stays out of preferences; a watched aircraft's follow is an ordinary one
m = looking("a1", ago: 60, for: 10, marks: [WatchMark(kind: .flight, hex: "a1", state: .landed)])
m.keepFollow()
say("L_UNSAVED", UserDefaults.standard.object(forKey: key) == nil)
m = looking("a1", ago: 60, for: 10, marks: [WatchMark(kind: .aircraft, hex: "a1", state: .airborne)])
m.keepFollow()
say("L_AIRCRAFTSAVED", kept() == "a1")
m.followHex = nil

// ---- taken up from the watch: in no answer the app has
m = M()
m.rangeNm = 60
var took = m.followWatched(fix("a1", ago: 5 * 3600, looking: nil))
say("T_TAKEN", took && m.followHex == "a1" && m.followSearching && m.followCentred && m.personMoved)
say("T_FIX", m.followFix?.lat == 35.8776 && m.followFix?.rangeNm == 60 && m.followFix?.centred == true
    && abs(m.followFix?.searchingSince?.timeIntervalSinceNow ?? -99) < 2)
say("T_UNSAVED", UserDefaults.standard.object(forKey: key) == nil)
// the tracker has not written its marks yet: the five-hour-old report does not end it
m.checkFollow()
say("T_GRACE", m.followHex == "a1" && m.followThroughGaps)
// a minute on with still no mark, it is an ordinary follow, and given up as one
m.followFromWatch = ("a1", Date().addingTimeInterval(-61))
say("T_GRACEOVER", !m.followThroughGaps)
m.checkFollow()
say("T_GIVENUP", m.followHex == nil)
// with its mark, it goes on
m = M()
m.watchMarks = [flight]
m.followWatched(fix("a1", ago: 5 * 3600, looking: nil))
m.followFromWatch = nil
m.checkFollow()
say("T_MARKED", m.followHex == "a1" && m.followEstimate() == Coordinate(lat: est[0], lon: est[1]))
// the view left where it was
m = M()
var off = fix("a1", ago: 300, looking: nil)
off.centred = false
took = m.followWatched(off)
say("T_OFFVIEW", took && m.followHex == "a1" && !m.followCentred && !m.personMoved && m.followSearching)
// another aircraft was followed: its copy in preferences does not stay behind
m = M()
m.planes["c3"] = PlaneState(hex: "c3")
m.follow("c3")
say("T_BEFORE", kept() == "c3")
took = m.followWatched(fix("a1", ago: 300, looking: nil))
say("T_REPLACES", took && m.followHex == "a1" && m.followFix?.hex == "a1" && m.followSearching && UserDefaults.standard.object(forKey: key) == nil)
// in an answer the app has: an ordinary take-up, its own report leading, and still not saved
m = M()
m.viewNetwork["a1"] = PlaneState(hex: "a1")
took = m.followWatched(fix("a1", ago: 5 * 3600, looking: nil))
say("T_INHAND", took && m.followHex == "a1" && !m.followSearching && m.followCentred
    && abs(m.followFix?.at.timeIntervalSinceNow ?? -99) < 2 && UserDefaults.standard.object(forKey: key) == nil)
// followed already, and missing: what is known of it stays
m = looking("a1", ago: 100, for: 50, marks: [flight])
let was = m.followFix
took = m.followWatched(fix("a1", ago: 5 * 3600, looking: nil))
say("T_ALREADY", took && m.followFix?.at == was?.at && m.followCentred && m.followSearching)
// refused: hidden, or nothing could find it; whatever was followed is untouched
m = M()
m.hidden = ["a1"]
say("T_HIDDEN", !m.followWatched(fix("a1", ago: 300, looking: nil)) && m.followHex == nil && m.followFix == nil)
m = M()
m.planes["c3"] = PlaneState(hex: "c3")
m.follow("c3")
m.networkOn = false
say("T_NETOFF", !m.followWatched(fix("a1", ago: 300, looking: nil)) && m.followHex == "c3" && kept() == "c3" && !m.followThroughGaps)
m.networkOn = true
DemoFeed.isOn = true
say("T_DEMO", !m.followWatched(fix("a1", ago: 300, looking: nil)) && m.followHex == "c3")
// the demo's own aircraft can be followed from a watch: it is in hand
m.planes["a1"] = PlaneState(hex: "a1")
say("T_DEMOINHAND", m.followWatched(fix("a1", ago: 300, looking: nil)) && m.followHex == "a1")
DemoFeed.isOn = false
m.followHex = nil

// ---- what the view's own question covers
let rdu = Coordinate(lat: 35.8776, lon: -78.7875)
let near = Coordinate(lat: 36.3776, lon: -78.7875)        // 30 nm north
m = M()
say("C_NOTHING", !m.viewCovers(rdu, reach: 10))
m.viewNetworkShown = NetworkFeed.Plan(centre: rdu, coveredNm: 260)
m.viewNetworkAnsweredAt = Date().addingTimeInterval(-20)
say("C_COVERS", m.viewCovers(near, reach: 138) && m.viewCovers(rdu, reach: 260))
say("C_SHORT", !m.viewCovers(near, reach: 231) && !m.viewCovers(Coordinate(lat: 40.4, lon: -78.7875), reach: 1))
m.viewNetworkAnsweredAt = Date().addingTimeInterval(-121)
say("C_OLD", !m.viewCovers(near, reach: 138))
m.viewNetworkAnsweredAt = Date()
m.networkPaused = true
say("C_PAUSED", !m.viewCovers(near, reach: 138))
m.networkPaused = false
m.wantsViewNetwork = false
say("C_NOTASKING", !m.viewCovers(near, reach: 138))
m.wantsViewNetwork = true
m.viewNetworkShown = NetworkFeed.Plan(centre: rdu, coveredNm: 480, isTiled: true)
say("C_WIDE", m.viewCovers(near, reach: 138) && !m.viewCovers(Coordinate(lat: 41.8776, lon: -78.7875), reach: 138))
UserDefaults.standard.removeObject(forKey: key)
}
await run()
''' % {"lattice": lattice, "cut": cut})
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "follow"), str(work / "main.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the view model's follow code compiles on its own" + ("" if built.returncode == 0 else ": " + built.stderr[-1500:]))
    if built.returncode == 0:
        home = work / "home"
        home.mkdir()
        # its settings in a home of its own, not this Mac's
        env = {"CFFIXED_USER_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin"}
        ran = subprocess.run([str(work / "follow")], capture_output=True, text=True, timeout=120, env=env)
        out = dict(l.split(" ", 1) for l in ran.stdout.splitlines() if " " in l)
        for tag, what in (
                ("O_KEPT", "an ordinary follow is still looked for inside its limits"),
                ("O_SEARCHED", "and given up after half an hour of looking"),
                ("O_OLD", "or two hours from its last report"),
                ("O_PACE", "it is never asked about at the long search's pace"),
                ("O_SAVED", "it is kept in preferences, as before"),
                ("O_ESTIMATE", "and looked for along its last track"),
                ("O_FORGOTTEN", "and forgotten there when it ends"),
                ("W_KEPT", "a watched flight missing for three hours, five from its last report, is still followed"),
                ("W_SAYS", "and the screens are told it is out of coverage"),
                ("W_ESTIMATE", "it is where its watch works it out to be"),
                ("W_PACE", "after half an hour of looking it is asked about every 60 s"),
                ("W_PACEDUE", "and again once the 60 s are up"),
                ("W_NOTLONG", "before that, at the usual pace"),
                ("W_UNSAVED", "a copy in preferences from before it was watched is removed"),
                ("W_NEVERSAVED", "and none is written, whatever changes"),
                ("W_HEARD", "heard again, its own report leads, not the estimate"),
                ("W_NOESTIMATE", "with no estimate from the watch yet, its last track is carried on"),
                ("W_NETOFF", "the network turned off ends it: nothing is looking"),
                ("W_PAUSED", "while Sky view has the network it is left alone"),
                ("L_LANDED", "a flight that has landed is given up as any other follow"),
                ("L_PROBABLY", "and one that probably has"),
                ("L_LOST", "and one that is lost: it is not asked about every minute without end"),
                ("L_OTHER", "a mark for another aircraft changes nothing"),
                ("L_AIRCRAFT", "a watched aircraft, not a flight, is followed as any other"),
                ("L_NOHEX", "and a flight not yet matched to an aircraft marks none"),
                ("L_UNSCHEDULED", "and a flight that is not a scheduled airline's: never searched for through gaps (F5)"),
                ("L_UNSAVED", "a landed flight's place still stays out of preferences"),
                ("L_AIRCRAFTSAVED", "a watched aircraft's follow is kept as an ordinary one"),
                ("T_TAKEN", "a flight in no answer is followed from the watch's last position, looked for at once, the view on it"),
                ("T_FIX", "from that position, at the view's own zoom, looked for from now"),
                ("T_UNSAVED", "and not written to preferences"),
                ("T_GRACE", "a report hours old does not end it before the tracker's marks are written"),
                ("T_GRACEOVER", "that allowance lasts a minute"),
                ("T_GIVENUP", "after which, with no mark, it is given up as any follow"),
                ("T_MARKED", "with its mark it goes on, at the watch's estimate"),
                ("T_OFFVIEW", "taken up with the view off it, the view is left where it was"),
                ("T_BEFORE", "(another aircraft followed first is in preferences)"),
                ("T_REPLACES", "another follow's copy does not stay in preferences behind it"),
                ("T_INHAND", "one in an answer the app has is taken up from that, and still not saved"),
                ("T_ALREADY", "one followed already keeps what is known of it"),
                ("T_HIDDEN", "an aircraft not to be tracked is refused"),
                ("T_NETOFF", "with the network off it is refused, and the follow in hand is untouched"),
                ("T_DEMO", "and in the demo"),
                ("T_DEMOINHAND", "but the demo's own aircraft can be followed from a watch"),
                ("C_NOTHING", "with no answer in hand the view covers nothing"),
                ("C_COVERS", "a view that reaches all round a place covers it"),
                ("C_SHORT", "one that does not reach all round it does not"),
                ("C_OLD", "nor an answer more than two minutes old"),
                ("C_PAUSED", "nor while Sky view has the network"),
                ("C_NOTASKING", "nor a view that is not asking the network"),
                ("C_WIDE", "a wide view covers what its square holds")):
            check(out.get(tag) == "yes", what)
        if ran.returncode != 0:
            check(False, "the run ended badly: " + ran.stderr[-600:])
    shutil.rmtree(work, ignore_errors=True)

print("app watched-follow checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
