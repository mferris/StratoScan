#!/usr/bin/env python3
"""A watch has one look on the map (#161, #165, #171).

Whatever is watched gets one mark on the radar: a ring round its blip in the
follow color, with a small badge that says what kind of watch it is. A
watched flight also gets its own trail, solid where it was heard and dashed
across a gap, in place of the 15-minute one, and a dashed line from where it
is to where it is going, which says "estimate" and never "route": it is the
short way there, not the way it will fly. When its place is worked out and
not heard, the blip is hollow and its tag ends "ESTIMATED". When the app has
no aircraft for it at all, the mark draws a blip and a tag of its own.
VoiceOver reads each mark out, with "estimated position" in words.

RadarView only draws what the tracker hands it in `watchMarks`: it asks
nothing of any service.

The first part reads RadarView.swift. Where swiftc is installed the second
cuts `enum WatchMapShape` out of it (the worked-out part of the drawing:
plain values in and out) and compiles it for the Mac with the real record
and engine files, then checks its answers against sums done here.

Every place is RDU airport or made up; XXX123 and N12345 are placeholders.

Run: python3 tests/test_app_watch_map.py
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
MODELS = IOS / "StratoScan/Models"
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


raw = (IOS / "StratoScan/Views/RadarView.swift").read_text()
radar = code(raw)
vm = code((IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text())
dp = body(radar, "private func drawPlanes(")
trail_fn = body(radar, "private func drawWatchTrail(")
path_fn = body(radar, "private func drawWatchPath(")
lines = body(radar, "private func drawWatchLines(") + "\n" + trail_fn + "\n" + path_fn
mark = body(radar, "private func drawWatchMark(")
shape = body(radar, "enum WatchMapShape {")
view = body(radar, "struct RadarView: View {")

# ---- what it draws from ------------------------------------------------------------------
check("var watchMarks: [WatchMark] = []" in vm and "@Published var watchMarks" not in vm,
      "the marks are a plain list on the view model, not published: the canvas reads it every frame")
check("let all = viewModel.watchMarks" in dp and dp.count("viewModel.watchMarks") == 1, "read once a frame")
check("viewModel.watchMarks =" not in radar and "watchMarks.append" not in radar and "watchMarks.remove" not in radar,
      "the map only reads the marks: the tracker writes them")
for word in ("fetchView", "RelayClient", "URLSession", "WatchTracker", "WatchList", "UserDefaults", "FileManager"):
    check(word not in radar, "the map asks nothing and keeps nothing: no %s" % word)

# ---- order: under the blips, then over them -------------------------------------------------
check(bool(lines) and bool(mark) and bool(shape), "the lines, the mark and the worked-out part are there")
i_trails = dp.find("drawTrail(&context, p: p")
i_lines = dp.find("drawWatchLines(&context, s")
i_blips = dp.find("for p in inView where p !== followed { drawBlip")
i_follow = dp.find("drawFollowMark(")
i_marks = dp.find("drawWatchMark(&context, s")
i_labels = dp.find("var placed: [CGRect]")
check(0 <= i_trails < i_lines < i_blips, "each mark's trail and path are drawn after the ordinary trails, under the blips")
check(0 <= i_blips < i_follow < i_marks < i_labels, "its ring and badge over the blips, before the tags are placed")
check("for s in spots where onScreen.contains(s.at) {" in dp, "off the screen a mark draws nothing new")
check("followPointerRect" not in lines and "followPointerRect" not in mark, "the followed one keeps its own edge pointer")

# ---- the trail (#171) -----------------------------------------------------------------------
check("let ownTrail = Set(spots.filter { $0.mark.kind == .flight && !$0.mark.trail.isEmpty }.compactMap(\\.mark.hex))" in dp
      and "!ownTrail.contains(p.hex) { drawTrail(" in dp,
      "a watched flight's own trail replaces its 15-minute one, and only a flight's")
check("if m.kind == .flight, let last = m.trail.last {" in lines, "only a flight watch has a trail drawn")
check("WatchMapShape.lines(m.trail)" in lines and "WatchTrail.runs(trail)" in shape,
      "the trail is cut into runs by the engine's own rule")
check("for run in lines.solid where run.count >= 2 {" in lines and "let solid = StrokeStyle(lineWidth: 2, lineCap: .round, lineJoin: .round)" in lines,
      "solid through its points")
check("for gap in lines.gaps where gap.count == 2 {" in lines and "dash: [2, 6]" in lines, "dashed across a gap")
check("if m.estimated {" in lines and "dash: [1.5, 5]" in lines,
      "from its last point to an estimate is faint and dotted, not a flown track")
check(lines.count("WatchMapShape.crosses(") >= 4, "only what is on the screen is stroked")
check("trailFade" not in lines, "it does not fade with age: it is the whole flight")

# ---- the path (#165) ------------------------------------------------------------------------
check("guard m.pathShown, let d = m.destination, d.count == 2 else { return }" in lines,
      "the path is drawn only when the mark says so and has a destination")
check("WatchMapShape.path(from: here, to: d)" in lines and "static let pathStepNm = 20.0" in shape,
      "a great circle from where it is to the destination, a point every 20 nm")
check("let here = [s.coordinate.lat, s.coordinate.lon]" in lines, "from where the blip is drawn")
check("pal.follow.opacity(0.5)" in lines and "dash: [6, 5]" in lines, "dashed, in the follow color at lower strength")
check('Text("estimate")' in path_fn and "WatchMapShape.wordSpot(points, in: screen.insetBy(dx: 30, dy: 12), least: 90 * uiScale)" in path_fn
      and "var points = [s.at]" in path_fn and "points.append(to)" in path_fn and "WatchMapShape.middle(" not in path_fn,
      'the word "estimate" at the middle of the part of it that is on the screen')
texts = re.findall(r'"((?:[^"\\]|\\.)*)"', lines + mark + shape)
check(not any("route" in t.lower() for t in texts), 'no words on the map call it a route: %s' % [t for t in texts if "route" in t.lower()])

# ---- the mark (#161) ------------------------------------------------------------------------
check("let color = pal.follow" in mark and "watchRingPt" in mark, "a ring round the blip in the follow color")
check("private var watchRingPt: CGFloat { 16 * uiScale }" in radar and "let r = (isFollowed(p) ? 16 : 19) * uiScale" in body(radar, "private func drawBlip("),
      "inside the tapped ring, so the two do not clash")
check("let ringR = followed ? followRingPt(pulse: 1) : watchRingPt" in mark and "if !followed {" in mark,
      "the followed one has its rings already: only the badge is added, on the outer one")
check("let bc = CGPoint(x: at.x + ringR * 0.707, y: at.y - ringR * 0.707)" in mark, "the badge at the ring's upper right")
check("Image(systemName: WatchMapShape.symbol(for: m.kind))" in mark, "the badge says what kind of watch it is")
for kind, symbol in (("flight", "airplane"), ("aircraft", "scope"), ("type", "square.stack"), ("group", "sparkle")):
    check('case .%s: return "%s"' % (kind, symbol) in shape, "%s: %s" % (kind, symbol))
check("|| watched.contains($0.hex) }" in dp and "if watched.contains(p.hex) { return 0 }" in dp,
      "a watched aircraft's tag is always shown, placed first, as the followed one's is")
check("if !isFollowed(p), isWatched(p) { return watchRingPt + 9 * uiScale }" in radar, "its tag sits clear of the ring and badge")
check("&& !isWatched(p) {" in body(radar, "private func drawBlip("), "in a crowd it keeps its blip, not a dot")

# ---- an estimate ----------------------------------------------------------------------------
est = body(radar, "private func isEstimate(")
check("viewModel.followSearching && p.hex == viewModel.followHex || watchEstimate(p) != nil" in est,
      "a watched aircraft whose place is worked out is drawn as an estimate, as the followed one looked for is")
we = body(radar, "private func watchEstimate(")
check("m.estimated" in we and "let at = m.position, at.count == 2" in we, "only a mark that says estimated, with a position")
check("if !isLookedFor(p), let e = watchEstimate(p) {" in dp
      and "} else if isEstimate(p), let e = viewModel.followEstimate(at: now) {" in dp,
      "its blip is drawn at the mark's estimate; the followed one looked for stays at the follow's")
check("if isEstimate(p) {" in body(radar, "private func drawBlip(") and "dash: [2, 2]" in radar, "the blip hollow")
lc = body(radar, "private func labelContent(")
check('[LabelLine(text: "ESTIMATED", font: fontLine, color: pal.follow)]' in lc and "] + estimated)" in lc and "lines += estimated" in lc,
      'its tag ends "ESTIMATED", short or full')
check("ctx.stroke(mark.path, with: .color(color.opacity(0.7)), style: StrokeStyle(lineWidth: 1.4, dash: [2, 2]))" in mark,
      "a mark's own blip is hollow too when it is an estimate")

# ---- in none of the app's stores ---------------------------------------------------------------
check("if let h = m.hex, let p = watchedPlanes[h], let c = p.displayCoordinate {" in dp
      and "return WatchSpot(mark: m, plane: nil, coordinate: c, at: point(c, cx: cx, cy: cy, k: k))" in dp,
      "with no aircraft for it, the mark is placed at its own position")
check("m.hex == viewModel.followHex ? viewModel.followEstimate(at: now) : nil" in dp,
      "the followed one at the follow's estimate, so its rings and its blip are one place")
check("if s.plane == nil {" in mark and "guard s.plane == nil else { return nil }" in mark and "WatchMapShape.tagLines(m)" in mark,
      "and draws a blip and a tag of its own there")
check("var placed: [CGRect] = walls + watchTags" in dp, "the other tags keep off it")
fm = body(radar, "private func drawFollowMark(")
check("if !viewModel.watchMarks.contains(where: { $0.hex == viewModel.followHex && !WatchMapShape.ended($0) }) {" in fm,
      "followed as well, its name is not written twice")

# ---- a flight that is over (landed, or probably landed) -------------------------------------------
check("let marks = WatchMapShape.live(all)" in dp and "let watched = Set(marks.compactMap(\\.hex))" in dp
      and "let spots: [WatchSpot] = marks.compactMap { m in" in dp,
      "a flight that is over is bound to no aircraft: not ringed, not kept tagged, no blip or tag of its own")
check("for m in all where WatchMapShape.ended(m) { drawWatchTrail(&context, m, cx: cx, cy: cy, k: k, canvasSize: canvasSize) }" in dp,
      "only the trail kept of it is drawn")
check("s.at" not in trail_fn and "WatchSpot" not in trail_fn and "pathShown" not in trail_fn and "estimated" not in trail_fn,
      "with no line on from the trail's end to anything, and no path")
check("$0.hex == p.hex && !WatchMapShape.ended($0)" in body(radar, "private func isWatched(")
      and "!WatchMapShape.ended(m)" in body(radar, "private func watchEstimate("),
      "its aircraft, flying again as another flight, keeps its ordinary look and its ordinary trail")
check(lines.count("drawWatchTrail(&context, m,") == 1 and "drawWatchPath(&context, s," in lines,
      "a flight on its way has the trail, the line on to its blip, and the path")

# ---- VoiceOver ---------------------------------------------------------------------------------
check(".accessibilityChildren {" in view and "ForEach(spokenMarks, id: \\.id)" in view,
      "the canvas has one element for each watch mark")
check("WatchMapShape.spoken(m, centre: [c.lat, c.lon])" in radar and "let c = viewModel.viewCentre" in radar,
      "worded from the middle of the view")

# ---- what the follow's tests pin is still there ---------------------------------------------
check("if isEstimate(p), let e = viewModel.followEstimate(at: now) {" in dp
      and "$0.hex == viewModel.selectedHex || $0.hex == viewModel.followHex" in dp
      and "if blip == nil {" in fm and "viewModel.followName" in fm
      and 'let last = isEstimate(p) ? "LAST " : ""' in lc,
      "the follow's own drawing is as it was")

# ---- nothing real ------------------------------------------------------------------------------
check(not re.search(r"\b[A-Z]{3}\d{1,4}\b|\bN\d{1,5}[A-Z]{0,2}\b", lines + mark + shape),
      "no callsign or registration is written into the drawing")

# ---- compiled: the worked-out part ------------------------------------------------------------
RDU = [35.8776, -78.7875]
EARTH = 3440.065


def dist(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH * math.asin(min(1, math.sqrt(h)))


def bearing(a, b):
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    return math.degrees(math.atan2(math.sin(dl) * math.cos(p2),
                                   math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))) % 360


def moved(a, brg, nm):
    d, b = nm / EARTH, math.radians(brg)
    p1, l1 = math.radians(a[0]), math.radians(a[1])
    p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
    l2 = l1 + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1), math.cos(d) - math.sin(p1) * math.sin(p2))
    return [math.degrees(p2), (math.degrees(l2) + 540) % 360 - 180]


# made-up places, each a distance and a bearing from RDU
PATHS = {
    "far": [RDU, moved(RDU, 285, 1930)],
    "exact": [RDU, moved(RDU, 40, 100)],
    "short": [RDU, moved(RDU, 120, 12)],
    "same": [RDU, RDU],
    "dateline": [[40.0, 170.0], [45.0, -160.0]],
    "south": [RDU, moved(RDU, 180, 333)],
}
COMPASS = [0, 22, 23, 45, 67.4, 67.6, 90, 135, 180, 225, 270, 315, 337.4, 337.6, 359.9, 360, 405, -45]
SPOKEN = [
    {"kind": "flight", "name": "XX 123", "estimated": True, "position": moved(RDU, 45, 40), "centre": RDU},
    {"kind": "flight", "name": "XX 123", "estimated": False, "position": moved(RDU, 270, 312), "centre": RDU},
    {"kind": "aircraft", "name": "N12345", "estimated": False, "position": moved(RDU, 180, 1), "centre": RDU},
    {"kind": "aircraft", "name": "N12345", "estimated": True, "position": moved(RDU, 10, 0.2), "centre": RDU},
    {"kind": "group", "name": "N12345", "estimated": False, "position": moved(RDU, 135, 8.4), "centre": RDU},
    {"kind": "type", "name": "N12345", "estimated": False, "position": None, "centre": RDU},
]
TAGS = [
    {"name": "XX 123", "tag": "XXX123", "estimated": False},
    {"name": "XX 123", "tag": "XXX123", "estimated": True},
    {"name": "N12345", "tag": "", "estimated": True},
]
# heard every minute, then nothing for ten, then heard again; and one point alone
TRAIL = [[35.9 + i * 0.1, -78.8, 30000, 1000 + i * 60] for i in range(4)] \
    + [[37.5 + i * 0.1, -78.8, 31000, 1000 + 180 + 600 + i * 60] for i in range(3)]
CROSSES = [
    [[10, 10], [50, 50], True], [[-50, 10], [-5, 80], False], [[-50, 10], [5, 80], True],
    [[-10, -10], [400, 900], True], [[10, 900], [300, 900], False], [[500, 10], [450, 700], False],
    [[390, 844], [600, 900], True], [[0, 0], [0, 0], True],
]

# The word on the dashed path, for a box of x 30 to 360 and y 12 to 832: lines as screen points.
WORD = [
    [[200, 400], [200, 300], [200, 200], [200, -5000]],      # runs off the top: the middle of what is inside
    [[200, 400], [200, -5000]],                              # the same in one piece
    [[100, 100], [300, 100]],                                # all inside
    [[100, 100], [150, 100]],                                # too short to carry a word
    [[200, 20], [200, -5000]],                               # nearly all outside
    [[-500, 400], [-100, 400]],                              # wholly outside
    [[100, 500], [100, 300], [900, 300]],                    # turns, and leaves at the right
]

MAIN = r'''
import Foundation

let input = try! JSONSerialization.jsonObject(with: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) as! [String: Any]
var out: [String: Any] = [:]

var paths: [String: Any] = [:]
for (name, ends) in input["paths"] as! [String: [[Double]]] {
    paths[name] = ["points": WatchMapShape.path(from: ends[0], to: ends[1]),
                   "middle": WatchMapShape.middle(from: ends[0], to: ends[1]) as Any? ?? NSNull(),
                   "nm": WatchMapShape.distanceNm(ends[0], ends[1]),
                   "bearing": WatchMapShape.bearingDeg(ends[0], ends[1])]
}
out["paths"] = paths
out["step"] = WatchMapShape.pathStepNm
out["bad"] = [WatchMapShape.path(from: [1], to: [2, 3]).count, WatchMapShape.path(from: [1, 2], to: [2, 3], stepNm: 0).count,
              WatchMapShape.middle(from: [], to: [2, 3]) == nil ? 0 : 1]
out["compass"] = (input["compass"] as! [Double]).map { WatchMapShape.compass($0) }
out["symbols"] = Watch.Target.Kind.allCases.map { [$0.rawValue, WatchMapShape.symbol(for: $0)] }

func mark(_ d: [String: Any]) -> WatchMark {
    WatchMark(id: UUID(), kind: Watch.Target.Kind(rawValue: d["kind"] as? String ?? "flight")!, hex: "a00001",
              name: d["name"] as! String, tag: d["tag"] as? String ?? "", state: .airborne,
              position: d["position"] as? [Double], estimated: d["estimated"] as! Bool)
}
out["spoken"] = (input["spoken"] as! [[String: Any]]).map { d -> Any in
    WatchMapShape.spoken(mark(d), centre: d["centre"] as! [Double]) as Any? ?? NSNull()
}
// a flight that is over
func state(_ s: Watch.State, _ kind: Watch.Target.Kind = .flight) -> WatchMark {
    WatchMark(id: UUID(), kind: kind, hex: "a00001", name: "XX 123", tag: "XXX123", state: s, position: [35.8776, -78.7875])
}
let states: [Watch.State] = [.waiting, .airborne, .estimated, .approach, .landed, .probablyLanded, .lost]
out["ended"] = states.map { WatchMapShape.ended(state($0)) }
out["endedAircraft"] = WatchMapShape.ended(state(.landed, .aircraft))
out["live"] = WatchMapShape.live(states.map { state($0) } + [state(.landed, .aircraft)]).map { $0.state.rawValue + ":" + $0.kind.rawValue }
out["endedSpoken"] = states.map { WatchMapShape.spoken(state($0), centre: [35.0, -78.0]) != nil }
// the word on the path
let box = CGRect(x: 30, y: 12, width: 330, height: 820)
func spot(_ pts: [[Double]], least: Double = 90) -> [Double] {
    WatchMapShape.wordSpot(pts.map { CGPoint(x: $0[0], y: $0[1]) }, in: box, least: CGFloat(least)).map { [Double($0.x), Double($0.y)] } ?? []
}
out["word"] = (input["word"] as! [[[Double]]]).map { spot($0) }
out["spokenBad"] = WatchMapShape.spoken(mark(["name": "XX 123", "estimated": false, "position": [1.0, 2.0]]), centre: []) == nil
out["tags"] = (input["tags"] as! [[String: Any]]).map { WatchMapShape.tagLines(mark($0)) }

let trail = (input["trail"] as! [[Double]]).map { WatchTrail.Point(lat: $0[0], lon: $0[1], altFt: $0[2], at: Int($0[3])) }
func ats(_ runs: [[WatchTrail.Point]]) -> [[Int]] { runs.map { $0.map(\.at) } }
let drawn = WatchMapShape.lines(trail)
out["trail"] = ["solid": ats(drawn.solid), "gaps": ats(drawn.gaps), "runs": ats(WatchTrail.runs(trail)), "gapS": WatchTrail.trailGapS]
let none = WatchMapShape.lines([])
let one = WatchMapShape.lines([trail[0]])
out["trailEdges"] = [none.solid.count, none.gaps.count, one.solid.count, one.gaps.count]

let screen = CGRect(x: 0, y: 0, width: 390, height: 844)
out["crosses"] = (input["crosses"] as! [[Any]]).map { c -> Bool in
    let a = c[0] as! [Double], b = c[1] as! [Double]
    return WatchMapShape.crosses(CGPoint(x: a[0], y: a[1]), CGPoint(x: b[0], y: b[1]), screen)
}
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp())
    cut = body(raw, "enum WatchMapShape {")
    check(bool(cut) and "import" not in cut and "viewModel" not in cut and "Color" not in cut,
          "WatchMapShape is cut from RadarView.swift: plain values, nothing of the screen")
    (work / "WatchMapShape.swift").write_text("import Foundation\nimport CoreGraphics\n\n" + cut + "\n")
    (work / "main.swift").write_text(MAIN)
    (work / "in.json").write_text(json.dumps({"paths": PATHS, "compass": COMPASS, "spoken": SPOKEN, "tags": TAGS,
                                             "trail": TRAIL, "crosses": CROSSES, "word": WORD}))
    sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift")]
    sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift"), str(work / "WatchMapShape.swift")]
    built = subprocess.run([swiftc, "-D", "DEBUG", *sources, str(work / "main.swift"), "-o", str(work / "run")],
                           capture_output=True, text=True)
    check(built.returncode == 0, "it compiles for the Mac with the record and the engine"
          + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    got = None
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(work / "in.json")], capture_output=True, text=True)
        check(ran.returncode == 0, "and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        if ran.returncode == 0:
            got = json.loads(ran.stdout)
    shutil.rmtree(work, ignore_errors=True)

    if got:
        step = got["step"]
        check(step == 20, "the path has a point every 20 nm")
        for name in ("far", "exact", "short", "dateline", "south"):
            a, b = PATHS[name]
            p = got["paths"][name]
            pts = p["points"]
            d = dist(a, b)
            check(abs(p["nm"] - d) < 0.01 and abs((p["bearing"] - bearing(a, b) + 180) % 360 - 180) < 0.01,
                  "%s: distance and bearing agree with the sums here (%.1f nm)" % (name, d))
            check(pts[0] == a and pts[-1] == b, "%s: the path starts where it is and ends at the destination" % name)
            want = max(2, math.ceil(d / step - 1e-4) + 1)
            check(len(pts) == want, "%s: %d points for %.1f nm (%d)" % (name, want, d, len(pts)))
            gaps = [dist(x, y) for x, y in zip(pts, pts[1:])]
            check(all(abs(g - step) < 0.01 for g in gaps[:-1]) and 0 < gaps[-1] <= step + 0.01,
                  "%s: 20 nm apart, the last no longer" % name)
            check(all(abs(dist(a, x) + dist(x, b) - d) < 0.01 for x in pts),
                  "%s: every point is on the great circle" % name)
            check(all(-90 <= x[0] <= 90 and -180 <= x[1] <= 180 for x in pts), "%s: every point is a real place" % name)
            m = p["middle"]
            check(m is not None and abs(dist(a, m) - d / 2) < 0.01 and abs(dist(m, b) - d / 2) < 0.01,
                  "%s: the word sits halfway along" % name)
        far = got["paths"]["far"]["points"]
        flat = [RDU[0] + (PATHS["far"][1][0] - RDU[0]) * 0.5, RDU[1] + (PATHS["far"][1][1] - RDU[1]) * 0.5]
        check(dist(got["paths"]["far"]["middle"], flat) > 10, "a long path bends: it is not a straight line on the map's grid")
        check(len(got["paths"]["exact"]["points"]) == 6, "100 nm is six points, with no stub of a last segment")
        check(len(got["paths"]["short"]["points"]) == 2, "under 20 nm it is the two ends")
        check(got["paths"]["same"]["points"] == [RDU, RDU] and got["paths"]["same"]["middle"] is None,
              "at the destination there is no line to speak of, and no word")
        check(got["bad"] == [0, 0, 0], "a broken position draws nothing")
        check(any(x[1] > 170 for x in got["paths"]["dateline"]["points"]) and any(x[1] < -170 for x in got["paths"]["dateline"]["points"]),
              "a path across the date line carries on round")

        names = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"]
        want = [names[int(((b % 360) + 22.5) // 45) % 8] for b in COMPASS]
        check(got["compass"] == want, "a bearing in words, to the nearest of eight: %s" % got["compass"])
        check(got["compass"][:4] == ["north", "north", "north-east", "north-east"] and got["compass"][-1] == "north-west",
              "22 is north, 23 north-east, -45 north-west")
        check(dict(map(tuple, got["symbols"])) == {"flight": "airplane", "aircraft": "scope", "type": "square.stack", "group": "sparkle"},
              "a badge for every kind of watch")

        check(got["spoken"] == [
            "Watched flight XX 123, estimated position, 40 nautical miles north-east of the center",
            "Watched flight XX 123, 312 nautical miles west of the center",
            "Watched aircraft N12345, 1 nautical mile south of the center",
            "Watched aircraft N12345, estimated position, at the center",
            "Watched aircraft N12345, 8 nautical miles south-east of the center",
            None,
        ], "what VoiceOver reads: %s" % got["spoken"])
        check(all("estimated" in s for s, d in zip(got["spoken"], SPOKEN) if s and d["estimated"])
              and not any("estimated" in s for s, d in zip(got["spoken"], SPOKEN) if s and not d["estimated"]),
              'the word "estimated" is said for an estimate, and only for one')
        check(got["spokenBad"] is True, "with no middle of the view, nothing is read")
        check(got["ended"] == [False, False, False, False, True, True, False] and got["endedAircraft"] is False,
              "a flight that has landed, or probably has, is over; no other state is, and no watched aircraft: %s" % got["ended"])
        check(got["live"] == ["waiting:flight", "airborne:flight", "estimated:flight", "approach:flight", "lost:flight", "landed:aircraft"],
              "the marks bound to an aircraft are all but those: %s" % got["live"])
        check(got["endedSpoken"] == [True, True, True, True, False, False, True], "and VoiceOver reads no place for a flight that is over")
        check(got["word"] == [[200, 206], [200, 206], [200, 100], [], [], [], [130, 300]],
              'the word "estimate" sits halfway along the part of the path on the screen, when that is 90 pt or more: %s' % got["word"])
        check(got["tags"] == [["XXX123"], ["XXX123", "ESTIMATED"], ["N12345", "ESTIMATED"]],
              'a mark\'s own tag: its callsign (its name with none), ending "ESTIMATED" for an estimate')

        t = got["trail"]
        check(t["solid"] == t["runs"], "the solid parts are the engine's runs")
        check(t["gaps"] == [[a[-1], b[0]] for a, b in zip(t["runs"], t["runs"][1:])],
              "each dashed part joins the end of one run to the start of the next")
        check(sorted(x for run in t["solid"] for x in run) == [p[3] for p in TRAIL], "no point of the trail is lost")
        check(t["gapS"] == 180 and t["gaps"] == [[1180, 1780]],
              "ten minutes unheard is one dashed part; a minute between points is not (TRAIL_GAP_S): %s" % t["gaps"])
        check(got["trailEdges"] == [0, 0, 1, 0], "no trail and a single point have nothing dashed")
        check(got["crosses"] == [c[2] for c in CROSSES], "a line wholly to one side of the screen is not drawn: %s" % got["crosses"])

print("\n%d failed" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
