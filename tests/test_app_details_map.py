#!/usr/bin/env python3
"""The map stays bright and live behind an aircraft's details on iPhone (#224).

The sheet no longer dims the map at half height, so everything on the map can
be tapped with the details open: another aircraft (the one sheet changes what
it shows), the top bar's buttons (the sheet goes first, SwiftUI shows one
presentation at a time), and the picture is raised when the aircraft would be
under the sheet. The rules read the app's Swift; the raise is compiled and run.

Run: python3 tests/test_app_details_map.py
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


def code(path):
    """The Swift without its comments."""
    text = (IOS / path).read_text()
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def block(text, start):
    """From `start` to the end of the braces it opens."""
    i = text.find(start)
    if i < 0:
        return ""
    depth, k = 0, text.index("{", i)
    while k < len(text):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
        k += 1
    return ""


content = code("StratoScan/Views/ContentView.swift")
vm = code("StratoScan/ViewModels/RadarViewModel.swift")

# ---- one sheet, not dimmed ------------------------------------------------------------------
check(".sheet(item:" not in content, "one sheet for the details, not one per aircraft: a switch never closes it")
start = content.index("get: { detailsInSheet },")
details = content[start:content.index(".sheet(isPresented: $showLogbook)", start)]
check(".presentationDetents([.medium, .large])" in details
      and ".presentationBackgroundInteraction(.enabled(upThrough: .medium))" in details,
      "the map is bright and live behind the details at half height")
check("if let hex = viewModel.selectedHex ?? sheetHex {" in details and ".id(hex)" in details,
      "it shows the aircraft chosen now, each afresh, and the last one while it slides away")
check(details.index(".id(hex)") < details.index(".presentationDetents("),
      "changing the aircraft leaves the sheet, and its height, alone")
check(".accessibilityAction(.escape) { viewModel.selectedHex = nil }" in details
      and ".presentationDragIndicator(.visible)" in details, "it can be closed without a dimmed map to tap")

# ---- the buttons over the live map ----------------------------------------------------------
over = block(content, "private func overDetails(")
then = block(content, "private func openAfterDetails(")
check("guard detailsUp || detailsInSheet else { open(); return }" in over
      and over.index("afterDetails = open") < over.index("viewModel.selectedHex = nil"),
      "with the details in a sheet, or still sliding away, a button closes them and waits; the last one tapped wins")
check("onDismiss: openAfterDetails)" in details and ".onAppear { detailsUp = true }" in details
      and then.index("detailsUp = false") < then.index("afterDetails = nil")
      < then.index("if detailsInSheet { viewModel.selectedHex = nil }") < then.rindex("open()"),
      "its own screen opens once the sheet has gone, whatever was tapped meanwhile")
check("if !detailsUp { openAfterDetails(); return }" in over
      and "if afterDetails != nil { openAfterDetails() }" in over, "and is never left waiting for a sheet that isn't there")
screen = block(content, "private var screen: some View {").split(".background(pal.bg)\n")[0]
for flag in ("showSky", "showSearch", "showWatches", "showLogbook", "showSettings", "showLocationOff"):
    n = len(re.findall(flag + r" = true", screen))
    ok = len(re.findall(r"overDetails \{ (?:skyFocus = nil; )?" + flag + r" = true \}", screen))
    check(n == ok == 1, "the map's own button for %s is not dead under the details" % flag)
for name, flag in (("private var mapCredit", "showCredits"), ("private var invitePill", "showInvite"),
                   ("private var watchesOverDetails", "showWatches")):
    check("overDetails { %s = true }" % flag in block(content, name), "nor is %s" % name.split()[-1])
check("cards(panelW)" in screen and "showing: watchesOverDetails" in block(content, "private func cards("), "the watched flight's chip goes the same way")

# ---- the aircraft in view -------------------------------------------------------------------
check("detailsShift == 0 ? keptCentre : Geo.moved(keptCentre, east: 0, north: -detailsShift * rangeNm)" in vm,
      "raising the picture moves the middle south, and changes nothing the view is kept on")
raise_ = block(content, "private func raiseForDetails(")
check("guard detailsInSheet, size.height > size.width" in raise_ and "shiftForDetails(to: 0" in raise_,
      "closed, or beside the map, it goes back")
check(raise_.index("viewModel.followCentred, viewModel.followHex == viewModel.selectedHex") < raise_.index("contains(at)")
      and "y: size.height / 2, height: size.height, radius: r, now: 0)" in raise_,
      "a followed one is raised from the middle, wherever the picture was")
check("viewModel.followCentred ? viewModel.followHex : nil) { _, hex in if hex != nil { raiseForDetails(full) } }" in screen
      and ".onChange(of: full) { _, size in raiseForDetails(size) }" in screen,
      "looked at again when the view goes to a followed aircraft, and when the phone is turned or folded")
check("contains(at) else { return }" in raise_, "an aircraft off the screen doesn't pull the map to it")
for name in ("func distanceFromCentre(", "var nearName:", "var viewFromRadar:", "private func pollNetworkAroundView("):
    check("keptCentre" in block(vm, name) and "viewCentre" not in block(vm, name),
          "the raise changes no count or question: " + name)

swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the raise itself: no Swift compiler here")
else:
    raw_vm = (IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text()
    raw_view = (IOS / "StratoScan/Views/ContentView.swift").read_text()
    parts = [block(raw_vm, s) for s in ("@Published var panCentre: Coordinate? {", "@Published var centreOnMe = false {", "func shiftForDetails(",
                                        "private func dropDetailsShift() {", "var viewCentre: Coordinate {")]
    rule = block(raw_view, "static func detailsShift(y:")
    check(all(parts) and bool(rule), "the code to compile is there")
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text('''import Foundation
import Combine
%s
@MainActor final class M: ObservableObject {
    var rangeNm = 20.0
    let radar = Coordinate(lat: 35.8776, lon: -78.7875)
    let phone = Coordinate(lat: 35.9, lon: -78.8)
    var followCentred = false
    var keptCentre: Coordinate { centreOnMe ? phone : panCentre ?? radar }
    func touched() {}
    @Published private(set) var detailsShift = 0.0
    private var shiftTask: Task<Void, Never>?
    %s
}
enum V { %s }
func say(_ tag: String, _ ok: Bool) { print(tag, ok ? "yes" : "no") }
@MainActor func run() async {
    let h: CGFloat = 852, r: CGFloat = 393 / 2 - 12
    func y(_ m: M, _ c: Coordinate) -> CGFloat {
        h / 2 - CGFloat(Geo.localOffset(of: c, from: m.viewCentre).north / m.rangeNm) * r
    }
    func raise(_ m: M, _ c: Coordinate) -> Double { V.detailsShift(y: y(m, c), height: h, radius: r, now: m.detailsShift) }
    let m = M()
    // high on the screen: the map stays as it is
    say("HIGH", raise(m, Geo.moved(m.radar, east: 0, north: 15)) == 0)
    // in the middle, as a followed one is, and right at the bottom
    for (tag, north) in [("MIDDLE", 0.0), ("BOTTOM", -45.0)] {
        let c = Geo.moved(m.radar, east: 3, north: north)
        m.shiftForDetails(to: raise(m, c), still: true)
        say(tag, abs(y(m, c) - h * 0.36) < 2 && raise(m, c) == m.detailsShift && m.panCentre == nil)
        // a zoom round the middle keeps it there
        if north == 0 { m.rangeNm = 5; say("ZOOM", abs(y(m, c) - h * 0.36) < 2); m.rangeNm = 20 }
        m.shiftForDetails(to: 0, still: true)
        say(tag + "BACK", m.viewCentre == m.radar)
    }
    // the owner moves the raised map: what is on screen is kept, once
    m.shiftForDetails(to: 0.6, still: true)
    let seen = m.viewCentre
    m.panCentre = seen
    say("MOVED", m.detailsShift == 0 && m.viewCentre == seen)
    // RESET VIEW and the location arrow, over details raised a long way
    m.shiftForDetails(to: 2.7, still: true)
    m.panCentre = nil
    say("RESET", m.viewCentre == m.radar)
    m.shiftForDetails(to: 2.7, still: true)
    m.centreOnMe = true
    say("ARROW", m.viewCentre == m.phone)
    m.centreOnMe = false
    // eased: it arrives, and a finger on the map stops it
    m.shiftForDetails(to: 0.6)
    try? await Task.sleep(for: .seconds(1))
    say("EASED", m.detailsShift == 0.6)
    m.shiftForDetails(to: 0)
    m.panCentre = seen
    try? await Task.sleep(for: .milliseconds(500))
    say("STOPPED", m.detailsShift == 0 && m.viewCentre == seen)
}
await run()
''' % ((IOS / "Shared/Geo.swift").read_text(), "\n    ".join(parts), rule))
    built = subprocess.run([swiftc, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "the raise compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-1500:]))
    if built.returncode == 0:
        out = subprocess.run([str(work / "run")], capture_output=True, text=True, timeout=60).stdout
        got = dict(x.split() for x in out.splitlines())
        for tag, what in (("HIGH", "an aircraft above the sheet leaves the map where it is"),
                          ("MIDDLE", "a followed one, in the middle, is raised clear of the sheet"),
                          ("ZOOM", "and stays there through a zoom"),
                          ("MIDDLEBACK", "and closing the details gives the view back"),
                          ("BOTTOM", "one at the bottom of the screen is raised into view"),
                          ("BOTTOMBACK", "and that view is given back too"),
                          ("MOVED", "a raised map the owner moves carries on from what was on screen"),
                          ("RESET", "RESET VIEW puts the radar in the middle, not off the top"),
                          ("ARROW", "and the location arrow the phone"),
                          ("EASED", "it slides there"), ("STOPPED", "and a finger on the map stops it")):
            check(got.get(tag) == "yes", what)
    shutil.rmtree(work, ignore_errors=True)

print("\n%d FAILED" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
