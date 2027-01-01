#!/usr/bin/env python3
"""Several flights followed at once (#259): a row for each one in the air, a
tap to go from one to another, and a view that holds them all.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the view model's own code for the view of them all, with the app's
Geo, and checks every flight lands in the clear part of the screen.

Run: python3 tests/test_app_flights_together.py
"""
import pathlib
import platform
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "ios/StratoScan"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


def body(text, start):
    i = text.find(start)
    if i < 0:
        return ""
    depth = 0
    for k in range(text.index("{", i), len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


vm = (APP / "ViewModels/RadarViewModel.swift").read_text()
view = (APP / "Views/WatchesView.swift").read_text()
content = (APP / "Views/ContentView.swift").read_text()
tracker = (APP / "Models/WatchTracker.swift").read_text()
chip = body(view, "struct WatchChip: View {")
row, tapped, card = body(chip, "private func row("), body(chip, "private func tapped("), body(chip, "private func card(")

check("filter { $0.target.kind == .flight && section($0) == 1 }" in body(view, "static func flying("), "every flight in the air, not the first")
check("static let maxRows = 4" in chip and "first.dropLast() + [f]" in chip and "bar(rest: all.count - shown.count, at: at)" in card, "four rows at most, the followed one among them; the rest in the list")
check("WatchWords.chip(w, mark: mark)" in row and "turbulence.next(w.id" in row, "each row has its own landing time and turbulence")
check("tracker.follow(w.id)" in tapped and "model.leaveTogether()" in body(tracker, "    func follow(_ watch: UUID) -> Bool {")
      and "if centred { viewModel.selectedHex = viewModel.followHex; return }" in tapped,
      "a tap follows that flight; on the one the view is on, its details")
follow = body(tracker, "    func follow(_ watch: UUID) -> Bool {")
check("canOpen(watch)" in follow and "selectedHex" not in follow and "guard follow(watch) else" in body(tracker, "func open(_ watch: UUID)"),
      "following from a row leaves the details closed; opening one still shows them")
bar = body(chip, "private func bar(")
check("if followed && !wall { StopFollowButton(" in row and "FollowButtons(" not in chip.replace("StopFollowButton(", "") and "!followHasRow {" in content, "the followed flight's row has its cross, and no chip of its own")
order = [bar.index(x) for x in ('"My flights"', "WatchWords.together(", "viewModel.toggleOthers()", "folded = true")]
check(order == sorted(order) and "if !wall {" in card, "under them, for all: the list, the view of them all, the eye, the fold; nothing to press on a wall screen")
check("if folded && !wall { badge(all.count)" in chip and "@AppStorage(Self.foldedKey) private var folded = false" in chip
      and 'foldedKey = "stratoscan.flightsFolded"' in chip and "{ folded = false }" in body(chip, "private func badge(") and "minHeight: 44 * ui" in body(chip, "private func badge("),
      "folded, a badge says how many there are and opens the card; kept, and never on a wall screen")
check("at.count > 1" in bar and "show(at, false)" in bar and "show(at, true)" in chip, "with two or more, a button shows them all, and the view keeps up")
check("ViewThatFits(in: .horizontal)" in card, "a card is never wider than the screen")
check("viewModel.endTogether()" in chip and "let size = screenSize" in content, "it ends with one flight left, and follows a turned screen")
check("in: CGRect" not in chip and "topBox.maxY" in body(content, "private func showTogether(") and "footerBox.minY" in body(content, "private func showTogether("),
      "in the part of the screen the header and the footer leave")

swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    parts = [body(vm, s) for s in ("var showingTogether: Bool {", "func showTogether(", "var togetherTooFar: Bool {", "func endTogether() {", "func leaveTogether() {", "static func fit(")]
    check(all(parts), "the code to compile is there")
    main = """import Foundation
import CoreGraphics
import Combine
var bad = 0
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what); if !ok { bad += 1 } }
final class M: ObservableObject {
    static let maxRangeNm = 2000.0, minRangeNm = 1.0, togetherMinNm = 10.0
    var followCentred = true, centreOnMe = false, personMoved = false, hasViewCentre = true
    var panCentre: Coordinate?, rangeNm = 46.0
    var viewMovedAt = Date.distantPast, touchedAt = Date.distantPast
    var keptCentre: Coordinate { panCentre! }
    func setRange(_ nm: Double) { rangeNm = nm }
    private var together: (centre: Coordinate, range: Double, before: Double, whole: Bool)?
    var detailsShift = 0.0, ridingSanta = false
""" + "\n".join(parts) + """
}
let size = CGSize(width: 393, height: 852), radius: CGFloat = 393 / 2 - 12
let room = CGRect(x: 48, y: 380, width: 297, height: 300)
func C(_ a: Double, _ b: Double) -> Coordinate { Coordinate(lat: a, lon: b) }
func on(_ c: Coordinate, _ m: (centre: Coordinate, range: Double, whole: Bool)) -> CGPoint {
    let o = Geo.localOffset(of: c, from: m.centre), k = Double(radius) / m.range
    return CGPoint(x: Double(size.width) / 2 + o.east * k, y: Double(size.height) / 2 - o.north * k)
}
let cases: [(String, [Coordinate])] = [
    ("two near one another", [C(39.6, -110.8), C(39.4, -110.2)]),
    ("two across the country", [C(39.6, -110.8), C(35.9, -78.8)]),
    ("three", [C(39.6, -110.8), C(35.9, -78.8), C(47.4, -122.3)]),
    ("four, one over the Atlantic", [C(39.6, -110.8), C(35.9, -78.8), C(47.4, -122.3), C(45, -60)]),
    ("two either side of the 180th meridian", [C(50, 175), C(52, -170)]),
    ("two in one place", [C(35.8776, -78.7875), C(35.8776, -78.7875)])]
for (name, spots) in cases {
    let f = M.fit(spots, size: size, room: room, radius: radius)!
    check(spots.allSatisfy { room.insetBy(dx: -3, dy: -3).contains(on($0, f)) }, "all in the clear part of the screen: " + name)
    let xs = spots.map { on($0, f) }, wide = (xs.map(\\.x).max()! - xs.map(\\.x).min()!) / room.width, tall = (xs.map(\\.y).max()! - xs.map(\\.y).min()!) / room.height
    check(f.range == 10 || max(wide, tall) > 0.97, "and no wider than it needs: " + name)
}
check(M.fit([], size: size, room: room, radius: radius) == nil, "none: nothing to show")
let none = M.fit(cases[1].1, size: size, room: .zero, radius: radius)!
check(cases[1].1.allSatisfy { CGRect(origin: .zero, size: size).insetBy(dx: -3, dy: -3).contains(on($0, none)) }, "no clear part: the whole screen")

let m = M(); let two = cases[1].1
m.showTogether(two, size: size, room: room, radius: radius, again: true)
check(!m.showingTogether && m.followCentred, "keeping up does nothing when they are not shown")
m.showTogether(two, size: size, room: room, radius: radius)
check(m.showingTogether && !m.followCentred && m.rangeNm > 500 && m.personMoved, "zooms out to them, off the followed one")
let r0 = m.rangeNm, c0 = m.panCentre
m.touchedAt = .distantPast
m.showTogether([C(39.6, -110.81), two[1]], size: size, room: room, radius: radius, again: true)
check(m.panCentre == c0, "a move too small to see leaves the view")
m.showTogether([C(39.6, -118), two[1]], size: size, room: room, radius: radius, again: true)
check(m.showingTogether && m.rangeNm > r0 && m.touchedAt == .distantPast, "further apart: wider, and not taken for the owner's touch")
m.leaveTogether()
check(m.rangeNm == 46 && !m.showingTogether, "to one of them: the range it had before")
m.showTogether(two, size: size, room: room, radius: radius); m.panCentre = C(0, 0)
let r1 = m.rangeNm
m.showTogether(two, size: size, room: room, radius: radius, again: true)
check(!m.showingTogether && m.panCentre == C(0, 0) && m.rangeNm == r1, "a drag ends it, and the view is not pulled back")
let far = [C(51.5, 0), C(34, -118)]
m.showTogether(far, size: size, room: room, radius: radius)
check(m.showingTogether && m.togetherTooFar, "farther apart than the widest view: said, not claimed to be shown")
m.showTogether(two, size: size, room: room, radius: radius)
check(!m.togetherTooFar, "and not said of two that fit")
let c2 = m.panCentre; m.detailsShift = 0.3
m.showTogether([C(39.6, -118), two[1]], size: size, room: room, radius: radius, again: true)
check(m.panCentre == c2, "held still while the picture is raised over the details")
m.endTogether()
check(!m.showingTogether && m.panCentre == c2, "one left in the air: over, and the view stays")
let strip = CGRect(x: 48, y: 480, width: 280, height: 40)
check(two.allSatisfy { strip.insetBy(dx: -3, dy: -3).contains(on($0, M.fit(two, size: size, room: strip, radius: radius)!)) }, "a narrow strip is still used")
exit(bad == 0 ? 0 : 1)
"""
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        (d / "main.swift").write_text(main)
        built = subprocess.run([swiftc, "-o", str(d / "t"), str(ROOT / "ios/Shared/Geo.swift"), str(d / "main.swift")], capture_output=True, text=True)
        check(built.returncode == 0, "it compiles" + built.stderr[-1500:])
        if built.returncode == 0:
            ran = subprocess.run([str(d / "t")], capture_output=True, text=True)
            print(ran.stdout, end="")
            check(ran.returncode == 0, "the view of them all")

print("\n%s" % ("all ok" if not fails else "%d FAILED" % fails))
sys.exit(1 if fails else 0)
