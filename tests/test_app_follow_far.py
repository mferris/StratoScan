#!/usr/bin/env python3
"""Following an aircraft beyond the radar's range outlives a phone asleep (#147).

Owner's report, 2026-12-17: a followed aircraft from the public network was
gone, and the follow with it, after the phone slept for a few minutes (not
killed). The network's aircraft were dropped as too old, and the next
question was asked round where the aircraft had been, at the 5 nm the follow
zooms to, so it was never found again.

Now the followed aircraft is kept, with its last report, and when it is
missing it is looked for round where it should be by now (its last report
carried along its track at its ground speed), in a disc as wide as it may
have gone, up to one of the relay's shared discs. The screen says the place
is an estimate, and its blip is drawn as one. It is given up after 30 minutes
of looking, or 2 hours from its last report; time asleep or ended by iOS is
not counted as looking. The follow is kept on the phone, so a relaunch after
iOS ended the app takes it up again.

Review of the first build, 2026-12-17: a long sleep no longer uses up the
search; the search stays on the relay's shared grid and slows after three
minutes; an answer asked for another follow, or one gap in the network's
picture, does not start it; an unpaired radar ends the follow; Sky view's
sightings count.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the estimate and the search's width out of the view model and runs
them: nothing here asks a real service.

Run: python3 tests/test_app_follow_far.py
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
content = code((IOS / "StratoScan/Views/ContentView.swift").read_text())
radar = code((IOS / "StratoScan/Views/RadarView.swift").read_text())
detail = code((IOS / "StratoScan/Views/AircraftDetailView.swift").read_text())
feed = code((IOS / "Shared/NetworkFeed.swift").read_text())


def secs(name):
    m = re.search(r"static let %s: TimeInterval = ([\d* ]+)" % name, vm)
    return eval(m.group(1)) if m else None


# ---- never dropped for being old, only given up ------------------------------------------
stale = body(vm, "private func checkStale()")
check("let kept = followHex.flatMap { viewNetwork[$0] }" in stale
      and "if let kept { viewNetwork[kept.hex] = kept }" in stale,
      "the network's aircraft too old to show are dropped, but not the followed one")
check("if networkOn, !DemoFeed.isOn, let h = followHex, let p = planes[h] { p.fromView = true; viewNetwork[h] = p }" in stale,
      "the radar gone quiet hands the followed aircraft to the network's picture")
clear = body(vm, "private func clearViewNetwork()")
check("networkOn && !DemoFeed.isOn ? followHex.flatMap { viewNetwork[$0] } : nil" in clear,
      "put away near the radar, the followed one stays while the network is on")
pv = body(vm, "private func pollNetworkAroundView()")
check("if let h = followHex, next[h] == nil, planes[h] == nil, let p = viewNetwork[h] {" in pv
      and "networkDropInterval {\n            next[h] = p" not in pv,
      "an answer that missed it keeps it, however old")
check("followHex = nil" not in pv and "followHex = nil" not in body(vm, "private func applyUpdate("),
      "neither an answer nor the radar ends the follow by itself")
check("followSeen(p)" in pv and "else if !look.partial, h == askedFollow," in pv
      and pv.index("let askedFollow = followHex") < pv.index("await NetworkFeed.fetchView("),
      "found again in an answer it carries on; missing from a whole answer asked for this follow it is looked for")
check("followEstimate().map({ plan.holds($0.lat, $0.lon) }) ?? true" in pv
      and "Date().timeIntervalSince(followLastHeard(h)) > Self.followGraceS" in pv and secs("followGraceS") == 30,
      "only where the question was asked round it, and after 30 s without it, not one gap")
up = body(vm, "private func applyUpdate(")
check("if let p = planes[h] { followSeen(p) }" in up and "else if plane(h) == nil { followMissed() }" in up,
      "and the same for the radar's own aircraft")

# ---- looked for where it should be by now ---------------------------------------------------
centre = body(vm, "var keptCentre: Coordinate {")
check(centre.index("if followSearching, let e = followEstimate() { return e }") < centre.index("planes[h] ?? viewNetwork[h]")
      < centre.rindex("if let e = followEstimate() { return e }") < centre.index("panCentre ??"),
      "while it is missing the view's middle is the estimate, not its last blip, and never 0°N 0°E")
# (and, since #211, so is the start place: tests/test_app_no_fix.py)
check("var hasViewCentre: Bool { panCentre != nil || radarPlace != nil || me != nil || startPlace != nil || followFix != nil }" in vm,
      "and that is somewhere to be, before the phone's location is in")
check("let half = max(viewHalf, followSearchHalfNm ?? 0)" in pv
      and "let plan = NetworkFeed.discs(around: centre, halfNm: half)" in pv
      and "NetworkFeed.fetchView(around: centre, halfNm: half, radar: radar)" in pv,
      "the question is widened round the estimate, by the usual discs")
check("let shown = half > viewHalf ? NetworkFeed.discs(around: centre, halfNm: viewHalf) : nil" in pv
      and "if let shown, raw.hex != followHex, let la = raw.lat, let lo = raw.lon, !shown.holds(la, lo) { continue }" in pv
      and pv.index("!shown.holds(la, lo)") < pv.index("NormalizedAircraft.normalize("),
      "and only the view's own aircraft, and the followed one, are kept from the wider answer, before any work on the rest")
wsh = body(vm, "private var followSearchHalfNm: Double?")
reach = body(vm, "private var followSearchReachNm: Double?")
check("min(Self.followSearchMaxHalfNm," in reach and "gone * 1.25 + 20" in reach
      and "max(rangeNm, reach)" in wsh and "guard followCentred," in wsh,
      "as wide as it may have gone and 20 nm, one shared disc at most; the view's own question, with the view on it, never narrower than the view")
check("static let followSearchMaxHalfNm = ((160 - NetworkFeed.areaSlackNm) / 1.3).rounded(.down)" in vm
      and "export const GRID_NM = 160;" in (ROOT / "relay/src/aircraft.js").read_text(),
      "the widest search fits the relay's 160 nm grid discs, so it is never a disc for this phone alone")
check(secs("followSlowAfterS") == 180 and pv.count("isIdle || followSearchSlow ? Self.networkIdleInterval") == 2,
      "after three minutes of looking it is asked every 30 s, not 15")
check("setRange(" not in pv and "rangeNm =" not in pv and "rangeNm =" not in body(vm, "private func followMissed()"),
      "the view keeps the owner's zoom: only the question is widened")
check("followSearching" in body(vm, "private var wantsViewNetwork: Bool"),
      "while it is looked for the network is asked, near the radar too")
missed = body(vm, "private func followMissed()")
# endFollow sets followHex = nil, the view left where the aircraft was (#147 follow-up review)
check("guard networkOn, !DemoFeed.isOn," in missed and "endFollow()" in missed,
      "with the network off, or in the demo, nothing could find it: the follow ends as before")
check("carryS" not in missed and "isNetwork" not in missed and "dispLat" not in missed,
      "its blip is left as it was: drawing it as an estimate is RadarView's")
dp = body(radar, "private func drawPlanes(")
check("if isEstimate(p), let e = viewModel.followEstimate(at: now) {" in dp,
      "the blip of the one looked for is drawn at the estimate")
check("if isEstimate(p) {" in body(radar, "private func drawTrail(") and "dash: [1.5, 5]" in radar,
      "with only a faint dotted line from its last report, not a flown track")
check("if isEstimate(p) {" in body(radar, "private func drawBlip(") and "dash: [2, 2]" in radar,
      "as a faint outline")
check('let last = isEstimate(p) ? "LAST " : ""' in body(radar, "private func labelContent("),
      "and its height and speed are labelled as its last report's")
check("viewModel.followSearching && p.hex == viewModel.followHex" in body(radar, "private func isEstimate("),
      "the followed one while it is looked for, and a watched one whose place is an estimate")

# ---- given up in the end -------------------------------------------------------------------
check((secs("followQuietS"), secs("followSearchMaxS"), secs("followMaxS")) == (90, 1800, 7200),
      "looked for after 90 s with no word, given up after 30 min of looking or 2 h from its last report")
cf = body(vm, "private func checkFollow()")
check("if !networkOn || DemoFeed.isOn ||" in cf, "the network turned off while it is looked for ends the follow at once")
check("now.timeIntervalSince(followLastHeard(h)) > Self.followQuietS" in cf,
      "looked for after 90 s with no word from any answer")
lh = body(vm, "private func followLastHeard(")
check("followFix?.seenAt" in lh and "lastSeen" in lh, "the kept report counts as word of it")
check("@Published var nearMe: [String: PlaneState] = [:] { didSet { followSeenNearMe() } }" in vm
      and "followSeen(p)" in body(vm, "private func followSeenNearMe()"),
      "Sky view's sightings keep the kept report fresh")
check("!networkPaused" in cf and "Self.followSearchMaxS" in cf and "Self.followMaxS" in cf and "endFollow()" in cf,
      "checked every poll, not while Sky view asks the network instead")
check("checkFollow()" in body(vm, "private func pollOnce()"), "every poll")

# ---- said on screen ------------------------------------------------------------------------
check('"LOOKING FOR \\(viewModel.followName) · ESTIMATED · \\(rangeText)"' in content
      and content.index("viewModel.followSearching") < content.index('"FOLLOWING \\(p.cs)'),
      "the header says it is being looked for, and that the place is an estimate")
fm = body(radar, "private func drawFollowMark(")
check("drawFollowMark(" in body(radar, "private func drawPlanes(") and "if searching {" in fm and "dash: [4, 4]" in fm
      and "viewModel.followEstimate(at: now)" in fm,
      "a dashed ring marks the estimate on the radar, where it is, in the middle or not")
check("|| viewModel.followHex == hex {" in body(detail, "private func actions("),
      "a follow being looked for can still be stopped from the details")

# ---- kept across a relaunch ----------------------------------------------------------------
check('private static let followKey = "stratoscan.follow"' in vm, "the follow is kept on the phone")
keep = body(vm, "func keepFollow(")
check("guard !isDemo" in keep and "UserDefaults.standard.set(data, forKey: Self.followKey)" in keep,
      "outside the demo")
check("if phase == .background { viewModel.keepFollow() }" in content, "and kept when the app goes to the background")
fc = body(vm, "private func followChanged(")
check("UserDefaults.standard.removeObject(forKey: Self.followKey)" in fc, "and forgotten when the follow ends, given up or let go")
rs = body(vm, "private func restoreFollow()")
check("Date().timeIntervalSince(f.seenAt) < Self.followMaxS" in rs and "followSearching = true" in rs
      and "followHex = f.hex" in rs and "setRange(f.rangeNm)" in rs,
      "a relaunch within 2 hours takes it up again, looking, at the range it was followed at")
check("restoreFollow()" in body(vm, "    func start()"), "when the app starts")
check("f.searchingSince = Date()" in rs and "f.searchingSince ??" not in rs,
      "and looked for from then: the time the app was gone is not time spent looking")
res = body(vm, "    func resume()")
check("if followSearching, followFix != nil {" in res and "followFix?.searchingSince = Date()" in res,
      "back from sleep, the 30 minutes of looking start again; only the 2 h limit counts the time away")
check("followHex = nil" in body(vm, "    func radarChanged()"),
      "another radar, or none: the follow ends, and is forgotten")
cr = body(vm, "private func countRing()")
check("let lost = followSearching ? followHex : nil" in cr and "$0.hex != lost" in cr,
      "one being looked for is not counted as not heard by the radar")
check("@Published private(set) var followFix: FollowedFix?" in vm, "the kept report is published")

# ---- a hidden aircraft is let go, not looked for (#152) ------------------------------------
plane_state = code((IOS / "StratoScan/Models/PlaneState.swift").read_text())
seen_fn = body(vm, "private func followSeen(_ p: PlaneState)")
check("if WatchRules.isHidden(dbFlags: p.dbFlags) { endFollow(); return }" in seen_fn
      and seen_fn.index("guard p.hex == followHex else { return }") < seen_fn.index("if WatchRules.isHidden")
      < seen_fn.index("followFix = f"),
      "a followed aircraft a fresh answer says is hidden is let go by the usual stop, before anything is kept")
check("followHex = nil" not in seen_fn, "by the stop path, which leaves the view where it was")
check(vm.count("followSeen(p)") >= 4 and "followSeen(p)" in body(vm, "private func followSeenNearMe()")
      and "followSeen(p)" in body(vm, "private func pollNetworkAroundFollow()"),
      "every answer goes through it: the radar's, the view's, the follow's own and Sky view's")
check("var dbFlags: Int?" in plane_state and "& 12" not in plane_state and "& 12" not in vm
      and "WatchRules.isHidden(dbFlags: $0?.dbFlags)" in body(vm, "func isHidden(_ hex: String) -> Bool"),
      "an aircraft carries the database's flags, and the one rule (WatchRules) says whether they hide it")
ap = body(plane_state, "func apply(_ n: NormalizedAircraft")
check("if let flags = n.raw.dbFlags { dbFlags = flags }" in ap
      and "dbFlags" not in body(plane_state, "private func applyLabels("),
      "the flags are taken from every answer that has them, whatever the report's age; an old radar's nil hides nothing")
rs2 = body(vm, "private func restoreFollow()")
check("isHidden" not in rs2 and "followSearching = true" in rs2,
      "a follow kept from before is taken up and looked for; found hidden, the first answer lets it go")

# ---- what it must not break ---------------------------------------------------------------
# Since the follow-up of 2026-12-17 a drag, RESET VIEW and the location arrow
# move the view off the followed aircraft and the follow goes on:
# tests/test_app_follow_view.py checks that.
check("followHex = nil" not in body(vm, "func resetView()") and "followCentred = false" in body(vm, "func resetView()"),
      "RESET VIEW takes the view off it, and the follow goes on")
check("followHex = nil" not in body(vm, "func pan(to c: Coordinate)"), "a drag does not end the follow")
check("@Published var centreOnMe = false { didSet { touched(); if centreOnMe { followCentred = false }; if centreOnMe != oldValue" in vm
      and "if panCentre == nil && !followCentred { centreOnMe = true }" in body(vm, "private func autoCentre()"),
      "centring on the phone takes the view off it, and the app never does that by itself to a view kept on it")
check("followHex = nil" not in body(vm, "func tapLocationArrow()"), "the location arrow does not end the follow")

# ---- compiled: the estimate and how wide the search is ----------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    fix_struct = body(raw_vm, "struct FollowedFix: Codable, Equatable {")
    estimate = body(raw_vm, "func followEstimate(at now: Date = Date()) -> Coordinate? {")
    width = (body(raw_vm, "private var followSearchReachNm: Double? {") + "\n    "
             + body(raw_vm, "private var followSearchHalfNm: Double? {")).replace("Date()", "clock")
    slack = re.search(r"static let areaSlackNm = ([\d.]+)", feed).group(1)
    cap = re.search(r"static let followSearchMaxHalfNm = .*", raw_vm).group(0)
    check(bool(fix_struct and estimate and width), "the estimate's code is there to compile")
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text('''import Foundation
struct Coordinate { let lat: Double; let lon: Double }
enum NetworkFeed { static let areaSlackNm = %(slack)s }
final class M {
    %(fix)s
    var followFix: FollowedFix?
    var followSearching = true
    var followCentred = true
    /// No watched flight here (#170): the estimate is the last track carried on.
    var followMark: (estimated: Bool, position: [Double]?)? { nil }
    var rangeNm = 5.0
    var clock = Date()
    static let followMaxS: TimeInterval = %(maxs)r
    %(cap)s
    %(est)s
    %(width)s
    var half: Double? { followSearchHalfNm }
}
let now = Date()
func show(_ tag: String, track: Double?, speed: Double?, ago: Double, range: Double = 5) {
    let m = M()
    m.rangeNm = range
    m.clock = now
    m.followFix = M.FollowedFix(hex: "a00001", cs: "DAL123", lat: 35.8776, lon: -78.7875, track: track, speed: speed,
                                at: now.addingTimeInterval(-ago), seenAt: now.addingTimeInterval(-ago), searchingSince: now, rangeNm: range)
    let e = m.followEstimate(at: now)!
    let data = try! JSONEncoder().encode(m.followFix!)
    let back = try! JSONDecoder().decode(M.FollowedFix.self, from: data)
    print(tag, e.lat, e.lon, m.half ?? -1, back == m.followFix! ? "same" : "differs")
}
show("EAST10", track: 90, speed: 450, ago: 600)
show("NORTH3H", track: 0, speed: 450, ago: 3 * 3600)
show("NOTRACK", track: nil, speed: 450, ago: 600)
show("GROUND", track: 90, speed: nil, ago: 600)
show("SLOW", track: 90, speed: 20, ago: 600)
show("WIDE", track: 90, speed: 450, ago: 60, range: 300)
show("NEAR", track: 90, speed: 450, ago: 300)
print("CAP", M.followSearchMaxHalfNm)
''' % {"slack": slack, "cap": cap, "fix": fix_struct, "maxs": float(secs("followMaxS")), "est": estimate, "width": width})
    built = subprocess.run([swiftc, "-O", str(work / "main.swift"), "-o", str(work / "est")], capture_output=True, text=True)
    check(built.returncode == 0, "the estimate compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-800:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "est")], capture_output=True, text=True, timeout=60)
        out = {l.split()[0]: l.split()[1:] for l in ran.stdout.splitlines() if l.strip()}

        def nm(a, b):
            la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
            h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
            return 2 * 3440.065 * math.asin(math.sqrt(h))

        RDU = (35.8776, -78.7875)
        e = out.get("EAST10", ["0", "0", "0", "?"])
        lat, lon, half = float(e[0]), float(e[1]), float(e[2])
        check(abs(lat - RDU[0]) < 0.01 and lon > RDU[1] and 70 <= nm(RDU, (lat, lon)) <= 80,
              "ten minutes at 450 kt heading east is about 75 nm east (%.1f nm)" % nm(RDU, (lat, lon)))
        check(half == 106, "and is looked for 106 nm round that, the widest shared disc (%.1f)" % half)
        cap = float(out.get("CAP", ["0"])[0])
        check(cap == 106 and math.ceil(cap * 1.3 + float(slack)) <= 160,
              "106 nm asks the relay for a disc within its 160 nm grid (%.0f nm)" % math.ceil(cap * 1.3 + float(slack)))
        nr = out.get("NEAR", ["0", "0", "0"])
        check(abs(float(nr[2]) - (37.5 * 1.25 + 20)) < 1, "five minutes gone, 67 nm round (%.1f)" % float(nr[2]))
        check(e[3] == "same", "what is kept on the phone reads back the same")
        n3 = out.get("NORTH3H", ["0", "0", "0"])
        check(abs((float(n3[0]) - RDU[0]) * 60 - 900) < 1 and float(n3[2]) == 106,
              "carried two hours at most (%.0f nm north), and asked in one shared disc at most (%s nm)" % ((float(n3[0]) - RDU[0]) * 60, n3[2]))
        nt = out.get("NOTRACK", ["0", "0", "0"])
        check((float(nt[0]), float(nt[1])) == RDU and float(nt[2]) == 106,
              "with no track it is looked for where it was, as far round as it may have gone, up to a shared disc")
        g = out.get("GROUND", ["0", "0", "0"])
        check((float(g[0]), float(g[1])) == RDU and float(g[2]) == 20, "on the ground: where it was, 20 nm round")
        s = out.get("SLOW", ["0", "0", "0"])
        check((float(s[0]), float(s[1])) == RDU, "too slow to carry (under 40 kt), as RadarView carries a blip")
        w = out.get("WIDE", ["0", "0", "0"])
        check(float(w[2]) == 300, "a view wider than the search keeps its own width (%s)" % w[2])
    shutil.rmtree(work, ignore_errors=True)

print("follow-far checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
