#!/usr/bin/env python3
"""A followed aircraft stays followed while the map is zoomed and moved (#147 follow-up).

Since 2026-12-17: follow an aircraft from its details, close the
details, then zoom in and out and move the map, with the aircraft still
followed and plainly marked among the others. It lost its circle when the
details closed (the circle was the tapped aircraft's, not the follow's), and
a drag ended the follow.

Now following (followHex) and keeping the view on it (followCentred) are
apart. A new follow does both. A pinch zooms round the aircraft and stays on
it. A drag, RESET VIEW and the location arrow take the view off it and the
follow goes on: still marked, kept fresh from the network and looked for
when it goes missing, with a small question of its own when the view's does
not cover it. A chip under the header names it, opens its details, puts the
view back on it, and ends the follow. The radar draws its own mark, apart
from the tapped ring: a double ring in the theme's follow color, pulsing
unless Reduce Motion is on, a larger blip over the others, its tag always
shown, and a pointer at the edge when it is off the screen.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the view model's follow and view code, with stand-ins for the rest,
and runs a session through it: nothing here asks a real service.

A hidden aircraft (the FAA's LADD list or a privacy address, #152) is never
followed: Follow ignores it, the details do not offer it, and one already
followed is let go at the next answer that says it is hidden.

Run: python3 tests/test_app_follow_view.py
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
raw_radar = (IOS / "StratoScan/Views/RadarView.swift").read_text()
vm = code(raw_vm)
content = code((IOS / "StratoScan/Views/ContentView.swift").read_text())
radar = code((IOS / "StratoScan/Views/RadarView.swift").read_text())
detail = code((IOS / "StratoScan/Views/AircraftDetailView.swift").read_text())
palette = code((IOS / "StratoScan/Theme/Palette.swift").read_text())

# ---- followed, and the view on it, are two things ---------------------------------------
check("@Published private(set) var followCentred = false {" in vm, "the view kept on it is a flag of its own")
fc = body(vm, "@Published private(set) var followCentred = false {")
check("if followCentred { centreOnMe = false; panCentre = nil }" in fc and "if followCentred != oldValue { keepFollow() }" in fc,
      "kept on it, the view is the aircraft's, and that is kept on the phone when it changes")
check("else if oldValue { holdViewOffFollow() }" in fc, "taken off it, a view with nowhere else to rest holds still")
check("if followHex != nil { centreOnMe = false }" not in vm, "following alone does not move the view")
changed = body(vm, "private func followChanged(")
check("followCentred = true" not in changed and "if followCentred { followCentred = false }" in changed,
      "following alone never puts the view on it (a relaunch cleared the view on the phone), and an ended one lets the view go")
check("if followCentred { keepFollow() }" in changed, "one save for one Follow")
check("followHex = hex\n        followCentred = true" in body(vm, "    func follow(_ hex: String)"),
      "Follow, from the details or an alert, puts the view on it")
check("guard followHex != nil else { return }" in body(vm, "func recentreOnFollow()")
      and "followCentred = true" in body(vm, "func recentreOnFollow()") and "rangeNm" not in body(vm, "func recentreOnFollow()"),
      "the chip's recenter puts it back on, at the zoom it has")
end = body(vm, "private func endFollow()")
check("if followCentred, hasViewCentre { panCentre = viewCentre }" in end and "followHex = nil" in end
      and "endFollow()" in body(vm, "func stopFollowing()"),
      "stopping leaves the view where the aircraft was")
check("endFollow()" in body(vm, "private func checkFollow()") and "endFollow()" in body(vm, "private func followMissed()")
      and "followHex = nil" not in body(vm, "private func checkFollow()") and "followHex = nil" not in body(vm, "private func followMissed()"),
      "and so does one given up")
hv = body(vm, "private func holdViewOffFollow()")
check("guard !followCentred, panCentre == nil, radarPlace == nil, me == nil, followHex != nil" in hv and "panCentre = e" in hv,
      "with no radar and no location, a view off it holds at where it is now")

# ---- what moves the view, and what doesn't end the follow --------------------------------
check("var centreIsLocked: Bool { followCentred || (centreOnMe && me != nil) }" in vm,
      "the center is locked only while the view is kept on it")
check("guard !centreIsLocked else { rangeNm = newRange; return }" in body(vm, "func zoom(to nm: Double"),
      "a pinch or a double tap zooms round it and stays on it")
pan = body(vm, "func pan(to c: Coordinate)")
check("followCentred = false" in pan and "followHex = nil" not in pan, "a drag takes the view off it; the follow goes on")
check("followCentred = false" in body(vm, "func resetView()") and "followHex = " not in body(vm, "func resetView()"),
      "RESET VIEW goes back to the radar; the follow goes on")
arrow = body(vm, "func tapLocationArrow()")
check("followCentred = false" in arrow and "followHex = nil" not in arrow, "so does the location arrow")
check("if centreOnMe { followCentred = false }" in vm, "centring on the phone keeps the follow")
check("if panCentre == nil && !followCentred { centreOnMe = true }" in body(vm, "private func autoCentre()"),
      "the app never moves a view kept on it to the phone by itself")
check("followCentred" in body(vm, "var isZoomed: Bool") and "followHex" not in body(vm, "var isZoomed: Bool"),
      "RESET VIEW shows while the view is off the radar, not for a follow alone")
check("!followCentred" in body(vm, "var onPhone: Bool"), "and the location arrow reads the same")
centre = body(vm, "var keptCentre: Coordinate {")
check("if followCentred, let h = followHex {" in centre, "the middle is the aircraft only while the view is kept on it")
# with the start place open (#211) that is somewhere to be, and wins
check("if panCentre == nil, radarPlace == nil, me == nil, startPlace == nil, followHex != nil, let e = followEstimate() { return e }" in centre
      and centre.index("let e = followEstimate() { return e }\n        return panCentre") > 0,
      "a follow taken up with the view off it, and nowhere else to be, is still never 0 N 0 E")

# ---- what ends a follow ---------------------------------------------------------------------
for where, start in (("another radar or none", "    func radarChanged()"), ("the demo", "func setDemo(")):
    check("followHex = nil" in body(vm, start), "%s ends the follow" % where)
check(content.count("viewModel.stopFollowing()") == 1 and detail.count("viewModel.stopFollowing()") == 1,
      "the chip's cross and Stop following in the details end it")
check("viewModel.followHex = nil" not in content and "viewModel.followHex = nil" not in detail
      and "viewModel.followHex = " not in content, "nothing else on the screen does")
sheet = content.split("get: { detailsInSheet },")[1].split("}), onDismiss")[0]
check("viewModel.selectedHex = nil" in sheet and "follow" not in sheet.lower(),
      "closing the details changes only what is selected")

# ---- still kept track of with the view off it ------------------------------------------------
wants = body(vm, "private var wantsViewNetwork: Bool")
check("followSearching && followCentred" in wants, "the view's own question is widened round the estimate only with the view on it")
wf = body(vm, "private var wantsFollowNetwork: Bool")
check("!followCentred || viewAtRest" in wf and "planes[h] == nil" in wf and "networkOn" in wf and "!DemoFeed.isOn" in wf,
      "with the view off it, the network is wanted for it when the radar doesn't hear it")
po = body(vm, "private func pollOnce()")
check("} else if wantsViewNetwork || wantsFollowNetwork {" in po and "if !wantsViewNetwork { clearViewNetwork() }" in po
      and po.index("await self?.pollNetworkAroundView()") < po.index("await self?.pollNetworkAroundFollow()"),
      "the view's question first, then the followed aircraft's, in the same task; near the radar only the latter")
check(po.index("if networkPaused {") < po.index("wantsFollowNetwork"), "not while Sky view asks the network instead")
check("guard wantsViewNetwork else { return }" in body(vm, "private func pollNetworkAroundView()"),
      "the view's own question only when the view wants one")
pf = body(vm, "private func pollNetworkAroundFollow()")
check("reach.map({ Self.planCovers(asked, at: at, reach: $0) }) ?? asked.holds(at.lat, at.lon)" in pf,
      "no question of its own when the view's covers it: its blip, or, missing, the whole search round its estimate")
check("let every = isIdle || followSearchSlow ? Self.networkIdleInterval : Self.networkInterval" in pf
      and "guard Date().timeIntervalSince(followAskedAt) >= every else { return }" in pf,
      "at most one question for it on the view's own cadence (15 s, 30 s idle or after three minutes of looking)")
check("NetworkFeed.fetchView(around: at, halfNm: reach ?? 1, radar: radarForView(centre: at))" in pf
      and "if look.busy { noteNetwork(busy: true) }" in pf and "noteNetwork(busy: look.busy)" in pf,
      "the smallest disc round it while it is found, the search's width while it is missing, the radar first when near; it only ever says busy")
check("list.first(where: { $0.raw.hex == h })" in pf and "viewNetwork[h] = p" in pf and "followSeen(p)" in pf
      and "viewNetwork = " not in pf, "only it is taken from that answer, and it is seen")
check("else if !look.partial, Date().timeIntervalSince(followLastHeard(h)) > Self.followGraceS {" in pf
      and "followMissed()" in pf, "missing from a whole answer for 30 s it is looked for, round where it should be")
check("guard let list = look.aircraft, followHex == h, wantsFollowNetwork else { return }" in pf,
      "an answer for a follow ended, or a view put back on it, meanwhile is not used")
ask = body(vm, "private var followAskAt: Coordinate?")
check("if !followSearching, let c = viewNetwork[h]?.coordinate { return c }" in ask and "return followEstimate()" in ask,
      "asked round its last report, or round where it should be by now")
check("followAskedAt = .distantPast" in changed, "a new follow is asked about at once")

# ---- kept across a relaunch ------------------------------------------------------------------
check("var centred: Bool? = nil" in body(vm, "struct FollowedFix: Codable, Equatable {"),
      "what is kept on the phone says whether the view was on it, and one kept by an older build still reads")
check("f.centred = followCentred" in body(vm, "func keepFollow("), "and it is saved")
rs = body(vm, "private func restoreFollow()")
# off it with no radar and no location, the map is where it last was, the
# start place, since #211 (it was held at the aircraft, with nowhere else)
check("followCentred = f.centred ?? true" in rs and "if followCentred {\n            setRange(f.rangeNm)\n        } else {" in rs
      and "lookAround()" in rs.split("setRange(f.rangeNm)")[1]
      and rs.index("followHex = f.hex") < rs.index("followCentred = f.centred"),
      "a relaunch puts the view back as it was, on it at its range or off it")

# ---- the chip --------------------------------------------------------------------------------
buttons = body(content, "struct FollowButtons: View") + body(content, "struct StopFollowButton: View")
chip = body(content, "private var followChip: some View")
check("if !inWallMode { FollowButtons(viewModel: viewModel, ui: ui, name: name) }" in chip, "with the follow's buttons, but on a wall screen")
check("if viewModel.followHex != nil, !followHasRow {" in content and "followChip" in body(content, "private func cards("),
      "a chip under the header while following")
check("viewModel.selectedHex = h" in chip, "its name opens the aircraft's details")
check("if !viewModel.followCentred && !inWallMode {" in chip and "viewModel.recentreOnFollow()" in chip,
      "a recenter button while the view is off it")
check("viewModel.stopFollowing()" in buttons, "and a cross that ends the follow")
for label in ('"Following \\(name)"', '"Center on \\(name)"', '"Stop following \\(name)"', '"Shows its details"'):
    check(label in chip + buttons, "VoiceOver: " + label.strip('"'))
check('"LOOKING FOR \\(name)"' in chip and "dash: searching ? [4, 3] : []" in chip,
      "while it is looked for the chip says so, dashed like its mark")
check("pal.follow" in chip and "in: Capsule()" in chip and "design: .monospaced" in chip,
      "in the follow mark's color, styled as the header's RESET VIEW")
after = body(content, "private func cards(").split("followChip\n")[1].split("WatchChip(")[0]
check(".keepsTagsOut()" in after and ".padding(.trailing, isPad && viewModel.selectedHex != nil ? panelW + 16 : 0)" in after
      and after.index(".keepsTagsOut()") < after.index(".padding(.trailing"),
      "tags keep out of where it is drawn, and on the iPad it moves clear of the details panel")
check("if !viewModel.followCentred && !inWallMode {" in chip and "viewModel.stopFollowing()" not in chip,
      "on a wall screen only its name: no recenter or cross with no one there")
check('", off the screen"' in chip and "viewModel.followPointerRect != nil" in chip and "+ offScreen" in chip,
      "VoiceOver hears when it is off the screen")
check(".clearOfScreenCorners()" in content.split("if !cardsLow { cards(panelW) }")[1].split("if inWallMode {")[0],
      "in the header's column, clear of the iPhone Duo's corners")
loc = body(content, "private var locationText: String")
check("viewModel.followCentred, viewModel.followSearching" in loc and "viewModel.followCentred, let p = viewModel.plane(h)" in loc,
      "the header's line says FOLLOWING only while the view is on it, and where the view is otherwise")
check("viewModel.follow(hex)" in content and "viewModel.follow(hex)" in detail,
      "an alert and the details' Follow put the view on it")

# ---- the mark --------------------------------------------------------------------------------
fm = body(radar, "private func drawFollowMark(")
dp = body(radar, "private func drawPlanes(")
check("@Environment(\\.accessibilityReduceMotion) private var reduceMotion" in radar
      and "reduceMotion || searching ? 0 :" in fm, "it pulses gently, and not with Reduce Motion on, nor while it is an estimate")
check("pal.follow" in fm and "ring(inner)" in fm and "ring(outer)" in fm and "ticks" in fm,
      "a double ring with ticks in the theme's follow color")
check("viewModel.selectedHex" not in fm, "whatever is tapped: its own mark, not the tapped ring")
check("for p in inView where p !== followed { drawBlip" in dp
      and dp.index("drawFollowMark(") < dp.index("if let followed { drawBlip(&context, p: followed, dense: dense) }"),
      "drawn over every other aircraft")
check("isFollowed(p) ? 1.25 :" in body(radar, "private func drawBlip("), "its blip a size up, and never shrunk zoomed out")
check("$0.hex == viewModel.selectedHex || $0.hex == viewModel.followHex" in dp
      and "if p.hex == viewModel.selectedHex || p.hex == viewModel.followHex { return 0 }" in dp
      and "} else if rank(p) == 0 {" in dp, "its tag always shown, never decluttered, placed first")
check("isFollowed(p) ? followRingPt(pulse: 1) + 3 : labelGap" in radar and "let gap = gapOf(p)" in dp
      and "-gapOf(p) - p.labelW : gapOf(p)" in dp, "its tag sits clear of its rings")
check("isFollowed(p)" in body(radar, "private func drawLabel(") and "pal.follow" in body(radar, "private func drawLabel("),
      "its tag outlined in the follow color")
check("let r = (isFollowed(p) ? 16 : 19) * uiScale" in body(radar, "private func drawBlip(") and "let inner = 20 * s" in fm,
      "tapped as well, the tapped ring sits inside its mark and doesn't clash")
check("if searching {" in fm and "dash: [4, 4]" in fm and "dash: [2, 5]" in fm,
      "an estimate stays dashed and faint")
check('let last = isEstimate(p) ? "LAST " : ""' in radar, "and its tag still says LAST")
check("if blip == nil {" in fm and "viewModel.followName" in fm, "with no blip yet, its name under the mark")
check("if CGRect(origin: .zero, size: canvasSize).contains(at) {" in fm and "atan2(at.y - cy, at.x - cx)" in fm,
      "off the screen, a pointer at the edge toward it, with its name")
check("let room = CGRect(x: safeArea.leading + m, y: safeArea.top + m," in fm
      and "walls.contains(where: { $0.intersects(spot.arrow) || $0.intersects(spot.label) })" in fm
      and "walls: walls)" in dp and "safeArea: geo.safeAreaInsets" in content,
      "inside the safe area, and in along its line until neither it nor its name is under a control")
check("viewModel.followPointerRect = nil" in fm and "viewModel.followPointerRect = spot.arrow.union(spot.label)" in fm,
      "where it is drawn is kept for a tap")
tap = radar.split("SpatialTapGesture().onEnded")[1].split("}))")[0]
check("viewModel.followPointerRect" in tap and "viewModel.recentreOnFollow()" in tap
      and tap.index("recentreOnFollow") < tap.index("viewModel.plane(at:"),
      "a tap on it puts the view back on it")
check("still, with no pulse, when Reduce Motion is on" in (IOS / "StratoScan/Views/RadarView.swift").read_text(),
      "its comment says it is still, not pulsing, with Reduce Motion on")
fol = body(palette, "var follow: Color {")
colors = re.findall(r'#([0-9a-fA-F]{6})', fol)
check(len(colors) == 4 and len(set(c.lower() for c in colors)) == 4,
      "each theme has a follow color")
for theme, hexes in re.findall(r'static let (\w+) = Palette\((.*?)\n\n', palette + "\n\n", re.S):
    used = {h.lower() for h in re.findall(r'#([0-9a-fA-F]{6})', hexes)}
    check(not (used & {c.lower() for c in colors}), "the follow color is none of %s's own colors" % theme)

# ---- the others hidden while following (#232) --------------------------------------------------
only = body(vm, "var onlyShown: Set<String>? {")
check("guard othersHidden else { return nil }" in only and "[followHex, selectedHex]" in only
      and "WatchMapShape.live(watchMarks)" in only, "left on the map: the followed one, a tapped one and your own flights")
check("var othersHidden: Bool { aircraftHidden || followOnly && followHex != nil }" in vm
      and "@Published var aircraftHidden = false" in vm, "the eye beside a follow, or all aircraft put away, which is off at every start")
check("!viewAtRest" in body(vm, "private var wantsViewNetwork: Bool")
      and "guard othersHidden, !skyOpen else { return false }" in body(vm, "private var viewAtRest: Bool"), "hidden aircraft are not asked about")
eye = body(content, "private var aircraftSwitch: some View {")
check("viewModel.toggleOthers()" in eye and '"Show aircraft" : "Hide aircraft"' in eye
      and "ColorKey.tapSide" in eye, "a switch over the color key puts every aircraft away and back")
check("viewModel.followHex == nil || viewModel.aircraftHidden) { aircraftSwitch }" in content, "with a follow, its own eye does it")
check('didSet { UserDefaults.standard.set(followOnly, forKey: "stratoscan.followOnly") }' in vm
      and 'UserDefaults.standard.bool(forKey: "stratoscan.followOnly")' in vm, "the choice is kept, off until asked for")
check("if onScreen.contains(at), only?.contains(p.hex) ?? true { inView.append(p) } else { p.clearLabel() }" in radar,
      "the others are not drawn, and have no tag")
check("allPlanes.filter { only?.contains($0.hex) ?? true }.filter { $0.labelX != nil" in vm, "nor picked by a tap")
chip232 = body(content, "struct FollowButtons: View {")
check("viewModel.toggleOthers()" in chip232 and '"Show other aircraft" : "Hide other aircraft"' in chip232
      and 'viewModel.followHex == nil ? "AIRCRAFT HIDDEN" : "OTHERS HIDDEN"' in content, "the chip's button, and the count line says so")

# ---- never an aircraft that asked not to be tracked (#152) ----------------------------------
fo = body(vm, "    func follow(_ hex: String)")
check("guard !isHidden(hex) else { return }" in fo and fo.index("guard !isHidden(hex)") < fo.index("followHex = hex"),
      "Follow does nothing for a hidden aircraft, before anything is changed")
hid = body(vm, "func isHidden(_ hex: String) -> Bool")
check(all(w in hid for w in ("planes[hex]", "viewNetwork[hex]", "nearMe[hex]")),
      "hidden by the radar's word, the network's, or Sky view's own list")
acts = body(detail, "private func actions(")
check("if !viewModel.isHidden(hex) || viewModel.followHex == hex," in acts
      and acts.index("!viewModel.isHidden(hex)") < acts.index('"Stop following" : "Follow on map", line: "Just for now, on this screen"'),
      "the details offer no Follow for a hidden aircraft; one already followed can be let go")
words = (IOS / "StratoScan/Views/WatchesView.swift").read_text()
check("if viewModel.isHidden(hex), viewModel.followHex != hex {\n                        Text(WatchWords.cantBeFollowed)" in detail
      and '"Can\'t follow: the owner opted out of tracking."' in words,
      "and say why, only when the button is missing (#230)")
grid_fn, foot = body(detail, "private func grid(_ p: PlaneState)"), body(detail, "private func footer(_ p: PlaneState?)")
check("if let r = p.rare, !viewModel.isHidden(p.hex) {" in grid_fn and grid_fn.count("p.rare") == 1
      and grid_fn.index("!viewModel.isHidden(p.hex)") < grid_fn.index("NotablePeople.shared.name")
      and grid_fn.index("!viewModel.isHidden(p.hex)") < grid_fn.index('rows.append(("Notable"'),
      "nor a Notable row, a group or a name for one, though an older radar's feed still sends a reason")
check('if p?.rare?.kind == "notable", !viewModel.isHidden(hex) {' in foot and foot.count("rare") == 1,
      "nor the notable list's credit under it")

# ---- the Watch and the widgets are not touched -----------------------------------------------
others = [f for d in ("StratoScanWatch", "StratoScanWatchWidget", "StratoScanWidget", "Shared") for f in (IOS / d).rglob("*.swift")]
check(len(others) > 5, "the Watch's, the widgets' and the shared code are there to read")
for f in others:
    if "followCentred" in f.read_text():
        check(False, "%s knows nothing of the view on a follow" % f.relative_to(ROOT))

# ---- compiled: a session through the follow and the view -----------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    def decl(start):
        b = body(raw_vm, start)
        check(bool(b), "the code to compile is there: " + start.strip())
        return b
    # the one hidden rule, the real one, out of WatchRules.swift
    raw_rules = (IOS / "StratoScan/Models/WatchRules.swift").read_text()
    hidden_mask = (re.search(r"static let hiddenMask = \d+", raw_rules) or [""])[0]
    hidden_rule = body(raw_rules, "static func isHidden(dbFlags: Int?) -> Bool {")
    check(bool(hidden_mask and hidden_rule), "the code to compile is there: WatchRules.isHidden")
    gate_src = body(raw_radar, "struct PinchDragGate {")
    check(bool(gate_src), "the code to compile is there: struct PinchDragGate")
    parts = [decl(s) for s in (
        "@Published var rangeNm: Double = 20", "@Published var followHex: String? {",
        "@Published private(set) var followCentred = false {", "@Published var centreOnMe = false {",
        "@Published var panCentre: Coordinate? {", "@Published private(set) var detailsShift", "private func dropDetailsShift() {", "var isZoomed: Bool {", "var restsOnPhone: Bool {",
        "var centreIsLocked: Bool {", "func setRange(_ nm: Double) {", "func resetView() {", "    func follow(_ hex: String) {",
        "func recentreOnFollow() {", "func stopFollowing() {", "private func endFollow() {", "private func holdViewOffFollow() {",
        "func tapLocationArrow() {", "var onPhone: Bool {",
        "private var viewMovedAt",
        "func zoom(to nm: Double, anchor: CGPoint", "func pan(to c: Coordinate) {", "var viewCentre: Coordinate {", "var keptCentre: Coordinate {",
        "var hasViewCentre: Bool {", "private func followChanged(from old: String?) {",
        "func isHidden(_ hex: String) -> Bool {", "private func followSeen(_ p: PlaneState) {")]
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text('''import Foundation
import Combine
struct Coordinate: Equatable { let lat: Double; let lon: Double }
enum Geo {
    static func moved(_ c: Coordinate, east: Double, north: Double) -> Coordinate {
        Coordinate(lat: c.lat + north / 60, lon: c.lon + east / (60 * cos(c.lat * .pi / 180)))
    }
}
final class P { let hex: String; var displayCoordinate: Coordinate?
    var dbFlags: Int?
    init(_ hex: String, _ c: Coordinate) { self.hex = hex; displayCoordinate = c } }
typealias PlaneState = P
enum WatchRules {
    %s
    %s
}
struct FollowedFix { let hex: String }
final class M: ObservableObject {
    func leaveTogether() {}
    let ringNm: Double = 20
    static let minRangeNm = 1.0
    static let maxRangeNm = 2000.0
    static let followKey = "stratoscan.test.follow"
    var me: Coordinate?
    var hasRadar = true
    var isDemo = false
    var home: Coordinate? = Coordinate(lat: 35.8776, lon: -78.7875)
    var radarPlace: Coordinate? { (hasRadar || isDemo) ? home : nil }
    var planes: [String: P] = [:]
    var viewNetwork: [String: P] = [:]
    var nearMe: [String: P] = [:]
    var followFix: FollowedFix?
    var followSearching = false
    var followAskedAt = Date.distantPast
    var est: Coordinate?
    // the start place (#211) is tests/test_app_no_fix.py's: none here
    struct Start { let coordinate: Coordinate }
    var startPlace: Start?
    var restRangeNm: Double { ringNm }
    var needsPlace: Bool { false }
    var selectedHex: String?
    var personMoved = false
    func openStartPlace() {}
    func dropWaitingArrow() {}
    func checkPlace() {}
    func followEstimate() -> Coordinate? { est }
    func fix(of p: P) -> FollowedFix? { FollowedFix(hex: p.hex) }
    func keepFollow(now: Bool = true) {}
    func touched() {}
    %s
}
extension M { func seen(_ p: P) { followSeen(p) } }
%s
let rdu = Coordinate(lat: 35.8776, lon: -78.7875)
let a = Coordinate(lat: 36.2, lon: -78.4)
let m = M()
m.planes["a1"] = P("a1", a)
func near(_ x: Coordinate, _ y: Coordinate) -> Bool { abs(x.lat - y.lat) < 1e-6 && abs(x.lon - y.lon) < 1e-6 }
func say(_ tag: String, _ ok: Bool) { print(tag, ok ? "yes" : "no") }
var lockedWithoutFollow = false
let watch = m.$followCentred.sink { on in if on && m.followHex == nil { lockedWithoutFollow = true } }
let stopped = Date(timeIntervalSince1970: 1_800_000_000)
func settled(_ s: Double) -> Bool { M.viewSettled(movedAt: stopped, now: stopped.addingTimeInterval(s)) }
let moving = !settled(0) && !settled(0.9), still = settled(1) && settled(-60)
say("SETTLE", moving && still)
m.follow("a1"); m.setRange(5)
say("FOLLOW", m.followHex == "a1" && m.followCentred && near(m.viewCentre, a) && m.isZoomed)
m.zoom(to: 2, anchor: CGPoint(x: 0.6, y: -0.4), from: (5, m.viewCentre))
say("PINCH", m.followHex == "a1" && m.followCentred && m.rangeNm == 2 && near(m.viewCentre, a) && m.panCentre == nil)
let away = Coordinate(lat: 36.5, lon: -79.2)
m.pan(to: away)
say("DRAG", m.followHex == "a1" && !m.followCentred && near(m.viewCentre, away))
m.zoom(to: 4, anchor: CGPoint(x: 0.5, y: 0.5), from: (2, m.viewCentre))
say("PINCHOFF", m.followHex == "a1" && !m.followCentred && m.rangeNm == 4 && !near(m.viewCentre, a))
m.recentreOnFollow()
say("RECENTRE", m.followCentred && m.panCentre == nil && m.rangeNm == 4 && near(m.viewCentre, a))
m.resetView()
say("RESET", m.followHex == "a1" && !m.followCentred && m.rangeNm == 20 && near(m.viewCentre, rdu) && !m.isZoomed)
m.recentreOnFollow()
m.me = Coordinate(lat: 35.8, lon: -78.6)
m.tapLocationArrow()
say("ARROW", m.followHex == "a1" && !m.followCentred && m.centreOnMe && near(m.viewCentre, m.me!))
m.follow("a1")
say("BACK", m.followCentred && !m.centreOnMe && near(m.viewCentre, a))
m.centreOnMe = true
say("ONME", m.followHex == "a1" && !m.followCentred)
m.follow("a1")
m.stopFollowing()
say("STOP", m.followHex == nil && !m.followCentred && m.panCentre.map { near($0, a) } == true && m.isZoomed)
m.follow("a1")
m.followHex = nil
say("GIVENUP", !m.followCentred && m.followFix == nil)
m.followHex = "a1"
say("NEWFOLLOW", !m.followCentred)
// a follow taken up again as a relaunch does, with the view off it and on the phone
m.followHex = nil
m.centreOnMe = true
m.followHex = "a1"
say("RESTOREOFF", m.centreOnMe && !m.followCentred && near(m.viewCentre, m.me!))
m.followHex = nil
m.centreOnMe = false
say("NEVERLOCKEDALONE", !lockedWithoutFollow)
withExtendedLifetime(watch) {}

// Hidden aircraft (#152): never followed, and one followed is let go when it turns out hidden.
let h = M()
h.planes["a1"] = P("a1", a)
h.planes["a2"] = P("a2", a); h.planes["a2"]!.dbFlags = 8
h.viewNetwork["a3"] = P("a3", a); h.viewNetwork["a3"]!.dbFlags = 4
h.nearMe["a4"] = P("a4", a); h.nearMe["a4"]!.dbFlags = 12
h.planes["a5"] = P("a5", a); h.planes["a5"]!.dbFlags = 3
h.follow("a2"); let noLadd = h.followHex == nil && !h.followCentred && !h.personMoved
h.follow("a3"); let noPia = h.followHex == nil
h.follow("a4"); let noBoth = h.followHex == nil
say("HIDDEN_REFUSED", noLadd && noPia && noBoth)
h.follow("a5")
say("MILITARY_FOLLOWED", h.followHex == "a5" && h.followCentred)
h.follow("a1")
h.seen(h.planes["a1"]!)
say("CLEAR_KEPT", h.followHex == "a1" && h.followCentred && h.followFix?.hex == "a1")
h.planes["a1"]!.dbFlags = 0
h.seen(h.planes["a1"]!)
say("ZERO_KEPT", h.followHex == "a1")
h.planes["a1"]!.dbFlags = 8
h.seen(h.planes["a2"]!)
say("OTHER_IGNORED", h.followHex == "a1")
h.seen(h.planes["a1"]!)
say("TURNED_HIDDEN", h.followHex == nil && !h.followCentred && h.followFix == nil
    && h.panCentre.map { near($0, a) } == true)
h.follow("a1")
say("STAYS_REFUSED", h.followHex == nil)

// No radar, no location (in flight): off it, the view holds still where it was.
let f = M()
f.hasRadar = false
f.planes["a1"] = P("a1", a)
f.est = a
f.follow("a1")
f.centreOnMe = true
f.est = Coordinate(lat: 37, lon: -77)
f.planes["a1"]!.displayCoordinate = f.est
say("HOLD", !f.followCentred && f.followHex == "a1" && near(f.viewCentre, a))

// One touch's pinch and drag, as RadarView's handlers run them.
var gate = PinchDragGate()
var pinching = false
var dragFrom: Bool? = nil
let t0 = Date()
func pinch(_ to: Double) {
    if !pinching {
        if gate.pinchBegan(dragFromCentred: dragFrom), !m.followCentred { m.recentreOnFollow() }
        pinching = true
    }
    m.zoom(to: to, anchor: CGPoint(x: 0.3, y: 0.2), from: (m.rangeNm, m.viewCentre))
}
func pinchUp(_ at: Double) { pinching = false; gate.pinchEnded(at: t0.addingTimeInterval(at)) }
func drag(_ travel: CGFloat, _ at: Double) {
    guard gate.dragMayPan(pinching: pinching, travel: travel, at: t0.addingTimeInterval(at)) else { dragFrom = nil; return }
    if dragFrom == nil { dragFrom = m.followCentred }
    m.pan(to: Geo.moved(m.viewCentre, east: Double(travel) / 100, north: 0))
}
func lift() { dragFrom = nil; gate.touchEnded() }
m.follow("a1"); m.setRange(5)
pinch(3); drag(14, 0.1); drag(20, 0.2); pinch(2); pinchUp(0.3); drag(24, 0.4); drag(26, 0.6); lift()
say("G_LIFTONE", m.followCentred && near(m.viewCentre, a) && m.rangeNm == 2)
drag(12, 1.0); pinch(1.5); drag(16, 1.1); pinchUp(1.2); lift()
say("G_SLIPFIRST", m.followCentred && near(m.viewCentre, a) && m.rangeNm == 1.5)
pinch(3); pinchUp(2.0); drag(4, 2.3)          // the pinch's drag never got going: no end comes
say("G_RESTSOON", m.followCentred)
lift()
pinch(4); pinchUp(3.0); drag(30, 5.0)        // a new touch's drag, well after: it moves the view
say("G_NEWTOUCH", !m.followCentred && m.followHex == "a1")
lift()
m.recentreOnFollow()
drag(20, 6.0); drag(200, 6.5); pinch(5)       // a real drag, then a pinch: the drag stands
say("G_LONGDRAG", !m.followCentred && m.followHex == "a1")
pinchUp(7); lift()
''' % (hidden_mask, hidden_rule, "\n    ".join(parts), gate_src))
    built = subprocess.run([swiftc, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "the follow and the view compile" + ("" if built.returncode == 0 else ": " + built.stderr[-1500:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run")], capture_output=True, text=True, timeout=60)
        out = dict(l.split() for l in ran.stdout.splitlines() if l.strip())
        for tag, what in (
                ("SETTLE", "a view counts as still a second after the last zoom or drag, whatever the clock does"),
                ("FOLLOW", "Follow: followed, the view on it, zoomed"),
                ("PINCH", "a pinch zooms round it and stays on it"),
                ("DRAG", "a drag moves the view off it, the follow goes on"),
                ("PINCHOFF", "a pinch off it zooms where the fingers are, still following"),
                ("RECENTRE", "recenter: back on it at the zoom it has"),
                ("RESET", "RESET VIEW: back to the radar at its ring, still following, no RESET VIEW button"),
                ("ARROW", "the location arrow: the view on the phone, still following"),
                ("BACK", "Follow again: the view back on it, off the phone"),
                ("ONME", "centring on the phone keeps the follow"),
                ("STOP", "stop: the follow ends, the view stays where it was"),
                ("GIVENUP", "a follow given up lets the view go"),
                ("NEWFOLLOW", "following alone does not put the view on it: Follow does"),
                ("RESTOREOFF", "a follow taken up as a relaunch does leaves a view on the phone there"),
                ("HOLD", "with no radar and no location, the view off it holds still and does not drift with it"),
                ("HIDDEN_REFUSED", "Follow ignores a hidden aircraft (LADD, PIA or both), wherever it is listed, and moves nothing"),
                ("MILITARY_FOLLOWED", "flags 1 and 2 hide nothing: that aircraft is followed"),
                ("CLEAR_KEPT", "a fresh answer with no flags keeps the follow"),
                ("ZERO_KEPT", "and so does one whose flags are 0"),
                ("OTHER_IGNORED", "another aircraft's answer does not end it"),
                ("TURNED_HIDDEN", "a followed aircraft that turns up hidden is let go, the view left where it was"),
                ("STAYS_REFUSED", "and cannot be followed again"),
                ("G_LIFTONE", "pinch, lift one finger, move the other a little: still on it, at the pinch's zoom"),
                ("G_SLIPFIRST", "a drag that got going just before the pinch: back on it, zoomed round it"),
                ("G_RESTSOON", "the finger left after a pinch, slow to move: still on it"),
                ("G_NEWTOUCH", "a new drag after a pinch moves the view off it, the follow goes on"),
                ("G_LONGDRAG", "a real drag, then a pinch: the drag stands"),
                ("NEVERLOCKEDALONE", "the view is never kept on a follow that isn't there")):
            check(out.get(tag) == "yes", what)
    shutil.rmtree(work, ignore_errors=True)

    # ---- compiled: the followed aircraft's own question, with the view off it ----------------
    def decl2(start, src=raw_vm):
        b = body(src, start)
        check(bool(b), "the code to compile is there: " + start.strip())
        return b
    lattice = decl2("enum NetLattice {", (IOS / "Shared/NetLattice.swift").read_text())
    ask = [decl2(x) for x in ("private var wantsFollowNetwork: Bool {", "private var followAskAt: Coordinate? {",
                              "private func pollNetworkAroundFollow() async {", "static func planCovers(")]
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text('''import Foundation
struct Coordinate: Equatable { let lat: Double; let lon: Double }
%(lattice)s
enum Geo {
    static func localOffset(of c: Coordinate, from centre: Coordinate) -> (east: Double, north: Double) {
        ((c.lon - centre.lon) * 60 * cos(centre.lat * .pi / 180), (c.lat - centre.lat) * 60)
    }
}
enum DemoFeed { static var isOn = false }
struct RawAircraft { let hex: String; let lat: Double; let lon: Double }
struct N { let c: Coordinate }
enum NormalizedAircraft {
    static func normalize(_ r: RawAircraft, home: Coordinate, trustPrecomputed: Bool) -> N? { N(c: Coordinate(lat: r.lat, lon: r.lon)) }
}
enum AircraftArt { static func typeCode(_ s: String?) -> String? { s?.uppercased() } }
final class PlaneState {
    let hex: String; var coordinate: Coordinate?; var fromView = false; var reg: String?; var typeLabel: String?; var typeCode: String?
    init(hex: String, from n: N, reportedAt: Date, every: TimeInterval) { self.hex = hex; coordinate = n.c }
    func apply(_ n: N, reportedAt: Date, every: TimeInterval) { coordinate = n.c }
}
/// What the stand-in network answers next, and what happens while it is asked.
var answer = NetworkFeed.Look()
var whileAsked: () -> Void = {}
var asked: [(at: Coordinate, halfNm: Double)] = []
enum NetworkFeed {
    struct Plan {
        let centre: Coordinate; let coveredNm: Double; var isTiled = false
        func holds(_ lat: Double, _ lon: Double) -> Bool { NetLattice.nm(centre.lat, centre.lon, lat, lon) <= coveredNm }
    }
    struct Extra { let r: String?; let t: String? }
    struct Item { let raw: RawAircraft; let extra: Extra; let reportedAt: Date }
    struct Look { var aircraft: [Item]?; var busy = false; var partial = false; var fromRadar = false }
    @MainActor static func fetchView(around centre: Coordinate, halfNm: Double, radar: Coordinate?) async -> Look {
        asked.append((centre, halfNm)); whileAsked(); return answer
    }
}
@MainActor final class M {
    static let networkInterval: TimeInterval = 15
    static let networkIdleInterval: TimeInterval = 30
    static let followGraceS: TimeInterval = 30
    var networkOn = true
    var followCentred = false
    var viewAtRest = false
    var networkFailures = 0
    var networkFailing = false
    var followHex: String? = "a1"
    var followSearching = false
    var followSearchReachNm: Double?
    var est: Coordinate?
    var planes: [String: PlaneState] = [:]
    var viewNetwork: [String: PlaneState] = [:]
    var viewNetworkPlan: NetworkFeed.Plan?
    var wantsViewNetwork = false
    var isIdle = false
    var followSearchSlow = false
    var radarPlace: Coordinate? = Coordinate(lat: 35.8776, lon: -78.7875)
    var me: Coordinate?
    var lastHeard = Date.distantPast
    var followAskedAt = Date.distantPast
    var seen = 0, missed = 0
    var busyNoted: [Bool] = []
    func followEstimate() -> Coordinate? { est }
    func noteNetwork(busy: Bool) { busyNoted.append(busy) }
    func radarForView(centre: Coordinate) -> Coordinate? { nil }
    func applyRadarTrail(to p: PlaneState) {}
    func countRing() {}
    func followSeen(_ p: PlaneState) { seen += 1 }
    func followMissed() { missed += 1 }
    func followLastHeard(_ h: String) -> Date { lastHeard }
    %(ask)s
}
func item(_ hex: String, _ c: Coordinate) -> NetworkFeed.Item {
    NetworkFeed.Item(raw: RawAircraft(hex: hex, lat: c.lat, lon: c.lon), extra: .init(r: nil, t: nil), reportedAt: Date())
}
func say(_ tag: String, _ ok: Bool) { print(tag, ok ? "yes" : "no") }
let here = Coordinate(lat: 36.9, lon: -77.4)
let m = M()
m.viewNetwork["a1"] = PlaneState(hex: "a1", from: N(c: here), reportedAt: Date(), every: 15)
answer = .init(aircraft: [item("a1", here), item("b2", Coordinate(lat: 36.95, lon: -77.45))])
await m.pollNetworkAroundFollow()
say("ASKED", asked.count == 1 && asked[0].at == here && asked[0].halfNm == 1)
say("ONLYIT", m.viewNetwork.count == 1 && m.viewNetwork["a1"] != nil && m.seen == 1)
say("QUIETBUSY", !m.busyNoted.contains(true))
await m.pollNetworkAroundFollow()
say("CADENCE", asked.count == 1)
m.followAskedAt = Date().addingTimeInterval(-16)
await m.pollNetworkAroundFollow()
say("AGAIN", asked.count == 2)

// found, and the view's own question holds it: none of its own
m.followAskedAt = .distantPast
m.wantsViewNetwork = true
m.viewNetworkPlan = .init(centre: Coordinate(lat: 36.92, lon: -77.42), coveredNm: 6.5)
await m.pollNetworkAroundFollow()
say("VIEWHOLDS", asked.count == 2)

// missing, the view moved near its estimate at 5 nm: the search's own reach is asked
m.followSearching = true
m.est = here
m.followSearchReachNm = 106
await m.pollNetworkAroundFollow()
say("WIDER", asked.count == 3 && asked[2].halfNm == 106 && asked[2].at == here)
// a view that does reach all round it: none of its own
m.followAskedAt = .distantPast
m.viewNetworkPlan = .init(centre: Coordinate(lat: 36.5, lon: -77.0), coveredNm: 200)
await m.pollNetworkAroundFollow()
say("VIEWCOVERS", asked.count == 3)
m.wantsViewNetwork = false
m.viewNetworkPlan = nil

// missing from part of an answer: not looked for yet; from a whole one: looked for
m.followSearching = false
m.viewNetwork.removeAll()
m.followAskedAt = .distantPast
answer = .init(aircraft: [item("b2", here)], partial: true)
await m.pollNetworkAroundFollow()
say("PARTIAL", m.missed == 0)
m.followAskedAt = .distantPast
answer = .init(aircraft: [item("b2", here)])
await m.pollNetworkAroundFollow()
say("WHOLE", m.missed == 1)
// heard of a moment ago: one gap is not missing
m.followAskedAt = .distantPast
m.lastHeard = Date()
await m.pollNetworkAroundFollow()
say("GRACE", m.missed == 1)

// the follow ended while the question was out: the answer is not used
m.followAskedAt = .distantPast
answer = .init(aircraft: [item("a1", here)])
whileAsked = { m.followHex = nil }
let seenBefore = m.seen
await m.pollNetworkAroundFollow()
say("ENDED", m.viewNetwork["a1"] == nil && m.seen == seenBefore)
// or the view put back on it meanwhile
m.followHex = "a1"
m.followAskedAt = .distantPast
whileAsked = { m.followCentred = true }
await m.pollNetworkAroundFollow()
say("RECENTRED", m.viewNetwork["a1"] == nil && m.seen == seenBefore)
whileAsked = {}
m.followCentred = false

// the others hidden, the view on it: the view asks nothing, so this does
m.followCentred = true
m.followAskedAt = .distantPast
let shut = asked.count
await m.pollNetworkAroundFollow()
say("SHOWN", asked.count == shut)
m.viewAtRest = true
await m.pollNetworkAroundFollow()
say("HIDDEN", asked.count == shut + 1 && m.viewNetwork["a1"] != nil)
m.viewAtRest = false
m.followCentred = false

// busy: said, and only ever busy
m.followAskedAt = .distantPast
m.busyNoted = []
m.wantsViewNetwork = true
answer = .init(aircraft: nil, busy: true)
await m.pollNetworkAroundFollow()
m.followAskedAt = .distantPast
answer = .init(aircraft: [item("a1", here)])
await m.pollNetworkAroundFollow()
say("BUSY", m.busyNoted == [true])
// the only question there is: it says busy, and no longer busy, and failing
m.wantsViewNetwork = false
for a in [NetworkFeed.Look(aircraft: nil, busy: true), .init(aircraft: [item("a1", here)]), .init(), .init()] {
    m.followAskedAt = .distantPast; answer = a
    await m.pollNetworkAroundFollow()
}
let failed = m.networkFailing
m.followAskedAt = .distantPast; answer = .init(aircraft: [item("a1", here)])
await m.pollNetworkAroundFollow()
say("ALONE", m.busyNoted == [true, true, false, false, false, false] && failed && !m.networkFailing)

// the radar hears it: no question of its own
m.followAskedAt = .distantPast
m.planes["a1"] = PlaneState(hex: "a1", from: N(c: here), reportedAt: Date(), every: 15)
let before = asked.count
await m.pollNetworkAroundFollow()
say("RADARHEARS", asked.count == before)
''' % {"lattice": lattice, "ask": "\n    ".join(a.replace("private ", "") for a in ask)})
    built = subprocess.run([swiftc, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "the followed aircraft's own question compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-1500:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run")], capture_output=True, text=True, timeout=60)
        out = dict(l.split() for l in ran.stdout.splitlines() if l.strip())
        for tag, what in (
                ("ALONE", "with the view asking nothing, it says busy and failing, and takes both back"),
                ("SHOWN", "with the view on it, the view's own question does it"),
                ("HIDDEN", "with the others hidden, one small question does it instead"),
                ("ASKED", "with the view off it, it is asked about round its blip, in the smallest disc"),
                ("ONLYIT", "only it is taken from the answer, and it is seen"),
                ("QUIETBUSY", "an answer that is not busy leaves the busy flag to the view's question"),
                ("CADENCE", "no second question within 15 s"),
                ("AGAIN", "and one again after 15 s"),
                ("VIEWHOLDS", "found, and the view's question holds it: none of its own"),
                ("WIDER", "missing, a view near its estimate holding the point but not the search: the search's reach is asked"),
                ("VIEWCOVERS", "a view that reaches all round the search: none of its own"),
                ("PARTIAL", "missing from part of an answer is not looked for"),
                ("WHOLE", "missing from a whole answer, long unheard: looked for"),
                ("GRACE", "heard of a moment ago, one gap is not missing"),
                ("ENDED", "a follow ended while the question was out is not updated"),
                ("RECENTRED", "nor one whose view was put back on it meanwhile"),
                ("BUSY", "a busy answer says so"),
                ("RADARHEARS", "while the radar hears it, the network is not asked about it")):
            check(out.get(tag) == "yes", what)
    shutil.rmtree(work, ignore_errors=True)

print("follow-view checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
