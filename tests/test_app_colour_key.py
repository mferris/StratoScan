#!/usr/bin/env python3
"""The app's color key on the map (#222).

The key says what the colors of the aircraft's boxes mean. The radar screen has
a small key in its lower left corner, opposite the map credits, on the iPhone,
the iPad and in wall mode:

- folded until opened, a chip with the four altitude colors; a tap opens a
  card, and open or folded is kept (AppStorage);
- its altitude rows come from Palette.altBands and are colored by
  Palette.altColor, with the same thresholds, so the key can't drift from
  the map, in any theme;
- it names the network's half-filled marks and dashed trails, the airline
  badge, the follow ring, and a watched one's ring, an estimate and a
  watched flight's dashed path only while one is drawn on the screen
  (RadarView publishes what it drew: viewModel.keyMarks);
- its words are in the theme's text color, its card nearly opaque, and it
  never says "this color";
- it is one VoiceOver element that reads every row, with a hint to open or
  fold it, and at least 44 points to tap either way;
- it sits above the words at the bottom of the screen wherever it would be
  over them, at any width; it stays clear of the iPad's details panel (on
  the right) and of wall mode's way out (top right), and tags keep out of it.

The first part reads the app's Swift. Where swiftc is installed the second
compiles Palette.swift with the ColorKey itself, and checks every theme's
key against altColor, its rows for what is drawn, and where it sits.

Run: python3 tests/test_app_colour_key.py
"""
import pathlib
import re
import platform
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


content = (IOS / "StratoScan/Views/ContentView.swift").read_text()
palette = (IOS / "StratoScan/Theme/Palette.swift").read_text()
key = body(content, "struct ColorKey: View {")
check(key != "", "the color key is in ContentView.swift")

# ---- where it is ----------------------------------------------------------------------------
overlay = content.split(".overlay(alignment: .bottomLeading) {")[1].split("\n        }\n")[0] \
    if ".overlay(alignment: .bottomLeading) {" in content else ""
check("colorKey" in overlay and "!showWelcome" in overlay,
      "it sits in the lower left corner, not under the welcome")
check("selectedHex" not in overlay
      and [l.strip().endswith("{ aircraftSwitch }") for l in overlay.splitlines() if "inWallMode" in l] == [True],
      "it stays with the iPad's details panel open (that is on the right) and in wall mode")
ck = body(content, "private var colorKey: some View")
check(".keepsTagsOut()" in ck, "tags keep out of it")
check("wall: inWallMode" in ck and "wall && !open ? 0.6 : 1" in key,
      "in wall mode, folded, it is faint, as the credits are")
check("keyRoom" not in content, "the words at the bottom are no longer pushed aside on a narrow screen")
foot = content[content.index("Measured as one, so the color key sits above these"):]
foot = foot[:foot.index(".clearOfScreenCorners()")]
check("footer(geo)" in foot and "invitePill" in foot and "FooterBoxKey.self" in foot,
      "the words at the bottom and the invite are measured together")
check("ColorKeyBoxKey.self" in ck and ".padding(.bottom, 2 + colorKeyLift)" in ck,
      "the key is measured, and raised by colorKeyLift")
lift = body(content, "private func liftColorKey()")
check("ColorKey.lift(key: colorKeyBox, raisedBy: colorKeyLift, footer: footerBox)" in lift,
      "the lift is ColorKey.lift (checked compiled below)")
check(".onPreferenceChange(FooterBoxKey.self)" in content and ".onPreferenceChange(ColorKeyBoxKey.self)" in content,
      "and worked out again whenever either moves")

# ---- open or folded, kept -------------------------------------------------------------------
check('@AppStorage("stratoscan.colorKeyOpen") private var colorKeyOpen = false' in content,
      "folded until opened, and kept open or folded (AppStorage)")
check("open: $colorKeyOpen" in content and "@Binding var open: Bool" in key and "open.toggle()" in key,
      "a tap opens or folds it")

# ---- one source for the colors --------------------------------------------------------------
check("Palette.altBands.map" in key and "pal.color($0)" in key and "ForEach(Palette.altBands)" in key,
      "its rows and its chip's dots are Palette.altBands, in the theme's colors")
check("func color(_ band: AltBand) -> Color { altColor(band.sample) }" in palette,
      "a row's color is altColor's")
alt = body(palette, "func altColor(_ alt: Altitude) -> Color")
check("ft < Self.midFromFt ? low : ft < Self.highFromFt ? mid : high" in alt,
      "altColor uses the thresholds the key's words are made from")
check("10000" not in alt and "25000" not in alt, "no threshold written twice")
check("@AppStorage(Palette.storageKey) private var themeID" in content and "ColorKey(pal: pal," in content,
      "it is drawn in the chosen theme, and changes with it")

# ---- words: in the text color ---------------------------------------------------------------
card = body(key, "private var card: some View")
check(re.findall(r"\.foregroundColor\(([^)]*)\)", card) == ["pal.text", "pal.text"],
      "the heading and every row's words are in the theme's text color; the colors are on the swatches")
check(".background(open ? pal.keyCard : pal.panel" in key, "the open card is drawn on the nearly opaque keyCard")
check("this color" not in content.lower(), "it never says 'this color'")

# ---- only what is drawn ---------------------------------------------------------------------
check("network: viewModel.notHeardCount > 0 || viewModel.networkCount > 0" in ck,
      "the network's marks are named while there are any")
check("following: viewModel.followHex != nil" in ck, "the follow ring while an aircraft is followed")
check(all(("%s: drawn.%s" % (a, b)) in ck for a, b in
          [("watched", "watched"), ("estimate", "estimate"), ("watchPath", "path"), ("badge", "badge")]),
      "a watched one's ring, an estimate, a watched path and the badge from what RadarView drew")
vm = (IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text()
check("@Published private(set) var keyMarks = KeyMarks()" in vm and "DispatchQueue.main.async" in body(vm, "func mapDrew("),
      "what was drawn is published, so the key changes with the map, after the frame, only when it changes")
radar = (IOS / "StratoScan/Views/RadarView.swift").read_text()
drew = radar[radar.index("let shownSpots = spots.filter { onScreen.contains($0.at) }"):]
drew = drew[:drew.index("// pass 3:")]
check("viewModel.mapDrew(RadarViewModel.KeyMarks(" in drew and "shownSpots.contains" in drew
      and "chosen[ObjectIdentifier($0)] != nil" in drew,
      "RadarView counts only marks on the screen, as it draws them, and badges on tags it places")
check("$0.hasAirlineBadge" in drew and "airlineLabel" not in drew,
      "the badge row counts only a real airline's badge, not the private-aircraft or military label")
plane = (IOS / "StratoScan/Models/PlaneState.swift").read_text()
labels = body(plane, "private func applyLabels(")
check('hasAirlineBadge = op.kind == "airline"' in labels and "hasAirlineBadge = false" in labels
      and "hasAirlineBadge = n.airline != nil" in labels and labels.count("hasAirlineBadge =") == 3,
      "an airline's badge from the radar's label (kind airline), never a military one, else only a known airline's")

# ---- never over the chips at the top --------------------------------------------------------
check("TopBoxKey.self" in content and ".onPreferenceChange(TopBoxKey.self) { box in topBox = box }" in content,
      "the header and the follow and watch chips are measured as one")
top = content[content.index("Measured as one, so the open color key stops below"):]
top = top[:top.index("Spacer()")]
cards = content[content.index("private func cards("):content.index("private var cardsLow")]
low = content[content.index("Spacer()\n                    // Measured as one"):]
low = low[:low.index("FooterBoxKey.self")]
check("hud(" in top and "if !cardsLow { cards(panelW) }" in top and "if cardsLow { cards(panelW) }" in low
      and "followChip" in cards and "WatchChip(" in cards, "the measured top holds the header, follow and watch chips, or the measured bottom does")
check("cardCap: ColorKey.cardCap(keyBottom: colorKeyBox.maxY, top: topBox)" in ck, "the open card is capped below them")
check("HeightCap(cap: cardCap)" in key and "ScrollView { card }" in key and "ViewThatFits(in: .vertical)" in key,
      "past the cap the card scrolls; under it, it is as tall as its rows")

# ---- VoiceOver ------------------------------------------------------------------------------
check(".accessibilityLabel(spoken)" in key and '"Color key. "' in key, "VoiceOver reads every row, open or folded")
check('.accessibilityHint(open ? "Folds the color key away" : "Opens the color key")' in key
      and '.accessibilityValue(open ? "Open" : "Folded")' in key, "and says how to open or fold it")
check(".frame(minWidth: Self.tapSide, minHeight: Self.tapSide)" in body(key, "var body: some View"),
      "the place to tap is at least tapSide either way (checked compiled below)")

# ---- compiled: every theme's key against altColor -------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp(prefix="colorkey"))
    # The ColorKey itself, lifted out of ContentView.swift with its arrow.
    (work / "ColorKey.swift").write_text("import SwiftUI\n\n" + key + "\n\n" + body(content, "private struct KeyArrow: Shape {") + "\n"
                                      + body((IOS / "StratoScan/Views/AircraftDetailView.swift").read_text(), "struct OutlineShape: Shape {") + "\n"
                                      + "extension AircraftArt { static let shared: AircraftArt = .empty }\n")
    (work / "main.swift").write_text(r"""
import SwiftUI
import AppKit
let bands = Palette.altBands
print("WORDS", bands.map(\.words).joined(separator: "|"))
print("THRESHOLDS", Int(Palette.midFromFt), Int(Palette.highFromFt))
for pal in Palette.all {
    var ok = true
    for b in bands {
        let c = pal.color(b)
        // every altitude in the row is drawn in the row's color, and only those
        var inside: [Altitude] = []
        if b.fromFt == nil && b.toFt == nil { inside = [.ground, .unknown] }
        else {
            let from = b.fromFt ?? 0
            inside = [.feet(from), .feet(from + 1)]
            if let to = b.toFt { inside += [.feet(to - 1), .feet(to - 0.5)] } else { inside += [.feet(45000)] }
        }
        for a in inside where pal.altColor(a) != c { ok = false; print("MISS", pal.id, b.id, a) }
        if let to = b.toFt, pal.altColor(.feet(to)) == c { ok = false; print("SPILL", pal.id, b.id) }
    }
    let colors = bands.map { pal.color($0) }
    let distinct = (0..<colors.count).allSatisfy { i in (0..<colors.count).allSatisfy { j in i == j || colors[i] != colors[j] } }
    print("THEME", pal.id, ok, distinct, colors[1] == pal.low && colors[2] == pal.mid && colors[3] == pal.high && colors[0] == pal.ground)
    let card = pal.keyCard.resolve(in: EnvironmentValues())
    print("CARD", pal.id, card.opacity)
}
func key(_ f: [String: Bool]) -> ColorKey {
    ColorKey(pal: .daylight, ui: 1, network: f["network"] ?? false, hasRadar: f["radar"] ?? false,
             following: f["following"] ?? false, watched: f["watched"] ?? false, estimate: f["estimate"] ?? false,
             watchPath: f["path"] ?? false, badge: f["badge"] ?? false, wall: false, open: .constant(true))
}
func ids(_ k: ColorKey) -> String { k.rows.map(\.id).joined(separator: ",") }
print("ROWS none", ids(key([:])))
print("ROWS all", ids(key(["network": true, "radar": true, "following": true, "watched": true, "estimate": true, "path": true, "badge": true])))
for f in ["network", "following", "watched", "estimate", "path", "badge"] { print("ROWS \(f)", ids(key([f: true, "radar": true]))) }
print("ROWS network-no-radar", ids(key(["network": true])))
var rough = key([:]); rough.turbulence = true
print("ROWS rough", ids(rough))
print("TEXT", key(["network": true, "radar": true, "following": true, "watched": true, "estimate": true, "path": true, "badge": true])
      .rows.dropFirst(4).map(\.words).joined(separator: "|"))
print("SPOKEN", key(["following": true]).spoken)
print("TAP", ColorKey.tapSide)
// The lift: a key 4 pt in, 56 tall, its bottom at 760; words at the bottom.
let k = CGRect(x: 4, y: 704, width: 100, height: 56)
func lift(_ key: CGRect, _ by: CGFloat, _ footer: CGRect) -> CGFloat { ColorKey.lift(key: key, raisedBy: by, footer: footer) }
let over = CGRect(x: 60, y: 690, width: 260, height: 70)
let first = lift(k, 0, over)
print("LIFT over", first, lift(k.offsetBy(dx: 0, dy: -first), first, over))
print("LIFT clear", lift(k, 0, CGRect(x: 300, y: 690, width: 200, height: 70)))
print("LIFT none", lift(k, 0, .zero))
print("LIFT above", lift(k, 0, CGRect(x: 0, y: 400, width: 300, height: 40)))
// The cap: the header and chips end at 140; the key's bottom at 760.
print("CAP", ColorKey.cardCap(keyBottom: 760, top: CGRect(x: 0, y: 40, width: 390, height: 100)) ?? -1,
      ColorKey.cardCap(keyBottom: 760, top: .zero) ?? -1, ColorKey.cardCap(keyBottom: 0, top: CGRect(x: 0, y: 0, width: 10, height: 10)) ?? -1,
      ColorKey.cardCap(keyBottom: 160, top: CGRect(x: 0, y: 40, width: 390, height: 100)) ?? -1)
// Open with every row in a short space: the card's own size, proposed the whole screen.
@MainActor func cardSize(_ cap: CGFloat?) -> CGSize {
    let k = ColorKey(pal: .daylight, ui: 1, network: true, hasRadar: true, following: true, watched: true, estimate: true,
                     watchPath: true, badge: true, wall: false, open: .constant(true), cardCap: cap)
    return NSHostingController(rootView: k).sizeThatFits(in: CGSize(width: 390, height: 844))
}
MainActor.assumeIsolated {
    let free = cardSize(nil), capped = cardSize(150), roomy = cardSize(2000)
    print("SIZE", Int(free.height), Int(capped.height), Int(roomy.height))
}
print("LIFT raised-clear", lift(k.offsetBy(dx: 0, dy: -80), 80, CGRect(x: 300, y: 690, width: 200, height: 70)))
""")
    # Palette alone, with what it needs: Altitude, and Color(hex:)
    srcs = [str(IOS / x) for x in ["Shared/Aircraft.swift", "Shared/AirlineTable.swift", "StratoScan/Theme/Palette.swift"]] + [str(work / "ColorKey.swift")]
    arch = platform.machine()
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "key"), *srcs, str(work / "main.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "Palette's key compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-900:]))
    if built.returncode == 0:
        lines = subprocess.run([str(work / "key")], capture_output=True, text=True, timeout=60).stdout.splitlines()
        out = {}
        themes = {}
        for l in lines:
            parts = l.split(" ", 1)
            if parts[0] == "THEME":
                t = parts[1].split()
                themes[t[0]] = t[1:]
            else:
                out.setdefault(parts[0], []).append(parts[1] if len(parts) > 1 else "")
        check(out.get("THRESHOLDS") == ["10000 25000"], "the thresholds are 10,000 and 25,000 ft: %s" % out.get("THRESHOLDS"))
        check(out.get("WORDS") == ["Ground or unknown|Under 10,000 ft|10,000–25,000 ft|25,000 ft and up"],
              "the rows say the thresholds exactly: %s" % out.get("WORDS"))
        check(sorted(themes) == ["classic", "daylight", "highcontrast", "radar"], "all four themes are checked")
        for t, (ok, distinct, same) in sorted(themes.items()):
            check(ok == "true", "%s: every altitude is drawn in its row's color, and none past it" % t)
            check(distinct == "true" and same == "true", "%s: four different colors, the theme's ground, low, mid and high" % t)
        for l in out.get("CARD", []):
            t, op = l.split()
            check(float(op) >= 0.92, "%s: the open card is at least 0.92 opaque (%s)" % (t, op))
        check(len(out.get("CARD", [])) == 4, "every theme's card is checked")
        rows = dict(l.split(" ", 1) if " " in l else (l, "") for l in out.get("ROWS", []))
        band_ids = "ground,low,mid,high"
        check(rows.get("none") == band_ids + ",turbulence", "with nothing else drawn, only the altitude rows and where turbulence would be: %s" % rows.get("none"))
        want = {"network": "heard,network", "following": "follow", "watched": "watched", "estimate": "estimate",
                "path": "path", "badge": "badge", "network-no-radar": "network"}
        for f, extra in want.items():
            check(rows.get(f) == band_ids + "," + extra + ",turbulence", "%s drawn: its row and no other mark's: %s" % (f, rows.get(f)))
        check(rows.get("all") == band_ids + ",heard,network,badge,follow,watched,estimate,path,turbulence", "all at once, in order: %s" % rows.get("all"))
        check(rows.get("rough") == band_ids + ",turbulence0,turbulence1,turbulence2", "with a band drawn, its three levels instead: %s" % rows.get("rough"))
        check(out.get("TEXT") == ["Filled, solid trail: heard by your radar"
                                  "|Half filled, dashed trail: from the public network, not heard by your radar"
                                  "|Badge: the airline's colors"
                                  "|Ring: the aircraft you are following"
                                  "|Ring: one of my flights or aircraft"
                                  "|Dotted outline: where it should be, not heard"
                                  "|Dashed line: the short way to its destination, an estimate"
                                  "|Turbulence ahead: only on flights you track, in the US"],
              "the rows' words: %s" % out.get("TEXT"))
        check(out.get("SPOKEN") == ["Color key. Ground or unknown. Under 10,000 ft. 10,000 to 25,000 ft. 25,000 ft and up. "
                                    "Ring: the aircraft you are following. Turbulence ahead: only on flights you track, in the US. The shape is the kind of aircraft: airliner, wide-body, business jet, turboprop, "
                                    "propeller, twin prop, helicopter, military jet, glider, balloon, drone, or an arrow when it is not known."], "VoiceOver reads: %s" % out.get("SPOKEN"))
        check(out.get("TAP") and float(out["TAP"][0]) >= 44, "at least 44 points to tap, either way")
        lifts = dict(l.split(" ", 1) for l in out.get("LIFT", []))
        check(lifts.get("over") == "76.0 76.0", "over the words, it goes just above them (6 pt), and stays there: %s" % lifts.get("over"))
        check(lifts.get("clear") == "0.0" and lifts.get("none") == "0.0" and lifts.get("above") == "0.0",
              "clear of them, with none, or with them higher up the screen, it stays in the corner")
        check(lifts.get("raised-clear") == "0.0", "raised, then clear, it comes back down")
        cap = (out.get("CAP") or [""])[0].split()
        # 760 - 6 (its padding) - 140 (the chips' bottom) - 6 (the gap) = 608
        check(cap == ["608.0", "-1.0", "-1.0", "44.0"],
              "the open card stops 6 pt below the chips; unmeasured, no cap; never less than a tap: %s" % cap)
        size = (out.get("SIZE") or [""])[0].split()
        check(len(size) == 3 and int(size[1]) <= 150 + 12 and int(size[0]) > 150 + 12 and size[0] == size[2],
              "capped, the open card is no taller than the cap (it scrolls); with room, as tall as its rows: %s" % size)
        check("MISS" not in out and "SPILL" not in out, "no row and altColor disagree: %s" % (out.get("MISS", []) + out.get("SPILL", [])))
    shutil.rmtree(work, ignore_errors=True)

print("app color key checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
