#!/usr/bin/env python3
"""Turbulence ahead of a watched flight (#256).

The relay hands out every US forecast area and pilot's report; the phone
finds which lie on a flight's way. This checks how the app asks and draws,
then, where swiftc is installed, compiles ios/StratoScan/Models/Turbulence.swift
as it stands and runs made-up flights from RDU through made-up weather.

Run: python3 tests/test_app_turbulence.py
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
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


pure = (MODELS / "Turbulence.swift").read_text()
watch = (MODELS / "TurbulenceWatch.swift").read_text()
client = (IOS / "StratoScan/Pairing/RelayClient.swift").read_text()
view = (IOS / "StratoScan/Views/WatchesView.swift").read_text()
radar = (IOS / "StratoScan/Views/RadarView.swift").read_text()
content = (IOS / "StratoScan/Views/ContentView.swift").read_text()
relay = (ROOT / "relay/src/turbulence.js").read_text()

# ---- what is asked ------------------------------------------------------------
ask = client[client.index("func turbulence()"):]
ask = ask[:ask.index("\n    }\n")]
check('"/v1/net/turbulence"' in ask and "?" not in re.search(r'let path = "([^"]*)"', ask).group(1)
      and "query" not in ask.lower() and "httpBody" not in ask, "the question names no place and no flight")
check("aviationweather" not in pure + watch + client, "the app never asks the Aviation Weather Center itself")
check("model.networkOn && !model.isDemo && !model.networkPaused" in watch and "if !flying.isEmpty { ask(now: now) }" in watch,
      "asked only with the public network on, and a flight in the air")
check("everyS = 600" in watch and "whole ? Self.everyS" in watch and "KEEP_S = 600;" in relay, "every ten minutes, as often as the relay reads it")
check("REPORT_MAX_AGE_S = 5400;" in relay and "reportLastsS = 5_400" in pure, "a report lasts as long in both")

host = view[view.index("struct WatchesHost: ViewModifier {"):]
host = host[:host.index("\n}\n")]
check("TurbulenceWatch.shared.look(list.watches, model: viewModel)" in host and "while !Task.isCancelled" in host and "Timer.publish" not in host,
      "looked at every 15 s by a task, which a redraw does not start over")

# ---- what is shown ------------------------------------------------------------
chip = view[view.index("static func chip("):]
check("urbulence" not in chip[:chip.index("\n    }\n")] and "if let rough = turbulence.next(w.id, now: now) {" in view[view.index("struct WatchChip"):],
      "a flight's row over the map says the next rough stretch on a line of its own (#259)")
check('static let turbulence = "Add a flight to see turbulence ahead of it (US only)."' in view and "Text(WatchWords.turbulence)" in view,
      "the list says a flight has to be added to see any")
check("viewModel.turbulence[m.id]" in radar and "TurbulenceWatch" not in radar, "the map only reads the stretches")
check("viewModel.keyMarks.turbulence && !colorKeyOpen" in content and "ColorKey.roughStrip(" in content and "for (i, words) in" in content,
      "its own key is on the map whenever a band is, and its rows are in the open color key")
check("ColorKey.rough[part.level.rawValue]" in radar and radar.index("ColorKey.rough[part") < radar.index("dash: [6, 5]"),
      "the map draws the bands as the key shows them, under the dashed path")
check("not for flying" in pure and "NOAA" in pure, "the page says whose it is, and that it is not for flying")
check("smooth" not in re.sub(r"//.*", "", pure).lower(), 'nothing is ever called "smooth"')

MAIN = r'''import Foundation
var bad = 0
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what); if !ok { bad += 1 } }
typealias F = TurbulenceForecast
let now = 1_798_372_800
let rdu = [35.8776, -78.7875], west = [35.8776, -100.0]          // about 1,030 nm
func box(_ s: Double, _ w: Double, _ n: Double, _ e: Double) -> [[Double]] { [[n, w], [n, e], [s, e], [s, w], [n, w]] }
func area(_ pts: [[Double]], sev: String = "moderate", kind: String = "turbulence", base: Double = 28_000, top: Double = 42_000,
          from: Int = 0, to: Int = 20_000) -> F.Area {
    F.Area(kind: kind, sev: sev, base: base, top: top, from: now + from, to: now + to, pts: pts)
}
func forecast(_ a: [F.Area] = [], reports: [F.Report] = [], missing: [String] = [], until: Int = 40_000) -> F {
    F(at: now, until: now + until, missing: missing, areas: a, reports: reports)
}
func look(_ f: F, to: [Double] = west, from: [Double] = rdu, alt: Double = 35_000, vrate: Double? = 0, gs: Double = 450, eta: Int = 9_000,
          airliner: Bool = true, age: Int = 0) -> TurbulenceAhead {
    TurbulenceAhead.look(f, from: from, to: to, alt: alt, vrate: vrate, gs: gs, airliner: airliner, heardAt: now - age, etaS: eta, now: now)!
}
let mid = box(30, -92, 42, -88)

var a = look(forecast([area(mid)]))
check(a.stretches.count == 1 && a.coverage == .whole, "one area on the way: one stretch, the whole way covered")
let s = a.stretches[0]
let full = WatchMatch.distanceNm(rdu, west)
let enter = 9_000 * WatchMatch.distanceNm(rdu, s.points.first!) / full, leave = 9_000 * WatchMatch.distanceNm(rdu, s.points.last!) / full
check(abs(Double(s.from - now) - enter) < 5 && abs(Double(s.to - now) - leave) < 5, "in and out at the times it gets there")
check(abs(s.points.first![1] + 88) < 0.3 && abs(s.points.last![1] + 92) < 0.3, "and at the area's edges")
check(s.level == .moderate && !s.reported && s.kind == "turbulence", "moderate, forecast")
check(look(forecast([area(box(40, -92, 45, -88))])).stretches.isEmpty, "an area beside the way is not on it")
check(look(forecast([area(mid, base: 0, top: 18_000)])).stretches.isEmpty, "nor one below it")
check(look(forecast([area(mid, base: 0, top: 34_500)])).stretches.count == 1, "one just under it counts")
check(look(forecast([area(mid, to: 1_800)])).stretches.isEmpty && look(forecast([area(mid, from: 8_500)])).stretches.isEmpty,
      "nor one over before it gets there, or not begun")

// climbing and coming down
let near = box(33, -80.5, 38, -78)
check(look(forecast([area(near)]), alt: 4_000, vrate: 2_000, gs: 280).stretches.isEmpty, "climbing out, it is under a high area by its origin")
check(look(forecast([area(mid)]), alt: 4_000, vrate: 2_000, gs: 280).stretches.count == 1, "and up in one farther on")
check(look(forecast([area(mid)]), alt: 4_000, vrate: 2_000, gs: 110, airliner: false).stretches.isEmpty, "a small aircraft is not taken for an airliner")
check(look(forecast([area(box(33, -101, 38, -99.4), base: 0, top: 8_000)])).stretches.count == 1, "low turbulence at its destination, on the way down")

check(look(forecast([area(mid)]), alt: 11_000, vrate: 0, gs: 290).stretches.count == 1, "held level at 11,000 ft after takeoff: what is above still counts")
check(look(forecast([area(mid)]), alt: 1_500, vrate: nil, gs: 170).stretches.count == 1, "just off the runway, slow, no climb rate heard: so too")
check(look(forecast([area(mid, base: 0, top: 12_000)]), alt: 11_000, vrate: 0, gs: 290).stretches.count == 1, "and what is at the height it is held at")
check(look(forecast([area(mid)]), alt: 20_000, vrate: 0, gs: 280).stretches.isEmpty, "level at 20,000 ft it is cruising")
let arriving = [35.8776, -80.0]
check(look(forecast([area(box(30, -81, 42, -78), base: 20_000)]), to: arriving, alt: 9_000, vrate: 0, gs: 250, eta: 900).stretches.isEmpty, "level and low near its destination, it is arriving")
let here = box(33, -80.5, 38, -78)
check(look(forecast([area(here)]), alt: 6_000, vrate: 2_000, gs: 330, age: 1_200).stretches.first?.from == now
      && look(forecast([area(here, base: 0, top: 12_000)]), alt: 6_000, vrate: 2_000, gs: 330, age: 1_200).stretches.isEmpty,
      "last heard climbing 20 minutes ago, it is at cruise now")

// what is worst is what is said
a = look(forecast([area(box(30, -95, 42, -85)), area(mid, sev: "severe")]))
check(a.stretches.map(\.level) == [.moderate, .severe, .moderate], "severe inside moderate: three stretches")
a = look(forecast([area(mid), area(mid, sev: "severe", kind: "storms", base: 0, top: 45_000)]))
check(a.stretches.map(\.kind) == ["storms"], "storms before moderate turbulence")

// reports
let told = F.Report(at: now - 600, lat: 35.9, lon: -83, alt: 34_000, sev: "moderate")
a = look(forecast(reports: [told]))
check(a.stretches.count == 1 && a.stretches[0].reported, "a pilot's report on the way")
var mild = told; mild.sev = "light"
var lit = forecast(); lit.light = [mild]
a = look(lit)
check(a.stretches.map(\.level) == [.light] && TurbulenceWords.lines(a, now: now).contains("Light turbulence reported in places."), "a light one is light")
lit.reports = [told]
check(look(lit).stretches.map(\.level) == [.moderate], "and gives way to a moderate one")
lit.reports = []; lit.areas = [area(box(30, -95, 42, -82))]
check(!look(lit).stretches.contains { $0.level == .light }, "and to a forecast")
var many: [F.Area] = (0..<7).map { area(box(30, -83 - Double($0) * 2, 42, -82 - Double($0) * 2)) }
many[6].sev = "severe"
check(TurbulenceWords.lines(look(forecast(many)), now: now).contains { $0.hasPrefix("Severe") }, "a severe stretch is said however many come before it")
var other = told; other.alt = 24_000
var old = told; old.at = now - 5_000
var far = told; far.lat = 38
check(look(forecast(reports: [other, old, far])).stretches.isEmpty, "not one at another height, too old when it gets there, or off the way")

// what is not known
check(look(forecast(), to: [51.5, -0.5], eta: 26_000).coverage == .part, "over the ocean: part")
check(look(forecast(), to: [48.0, 8.0], from: [51.5, -0.5]).coverage == .none, "abroad: none")
check(look(forecast(until: 4_000)).coverage == .part, "later than the forecast goes: part")
check(look(forecast(missing: ["gairmetHigh"])).coverage == .unread && look(forecast(missing: ["some"])).coverage == .unread, "a part not read is said")
check(look(forecast(missing: ["reports"])).coverage == .whole, "the reports are extra")
check(TurbulenceAhead.look(forecast(), from: rdu, to: rdu, alt: 0, vrate: 0, gs: 0, airliner: true, heardAt: now, etaS: 60, now: now) == nil, "there: nothing")

// the 180th meridian
let date = [[45.0, 170.0], [45, -170], [35, -170], [35, 170]]
check(TurbulenceAhead.inside([40, 179], date) && TurbulenceAhead.inside([40, -179], date) && !TurbulenceAhead.inside([40, 160], date)
      && !TurbulenceAhead.inside([40, 0], date), "an area across the 180th meridian")
for (p, on) in [(rdu, true), ([39.0, -105.0], true), ([51.5, -0.5], false), ([21.3, -157.9], false), ([25.8, -80.3], true),
                 ([25.91, -97.43], true), ([26.18, -98.24], true), ([46.69, -68.04], true), ([46.48, -84.37], true), ([48.57, -93.4], true),
                 ([32.73, -117.19], true), ([24.56, -81.76], true), ([31.8, -106.4], true), ([41.25, -70.06], true), ([42.94, -78.73], true),
                 ([47.45, -122.3], true), ([61.2, -150.0], false), ([19.4, -99.1], false)] {
    check(TurbulenceAhead.inside(p, TurbulenceAhead.covered) == on, "\(p) is \(on ? "" : "not ")covered")
}

// words
let one = TurbulenceAhead.Stretch(kind: "turbulence", level: .moderate, reported: false, from: now + 2_400, to: now + 3_600, points: [])
check(TurbulenceWords.line(one, now: now) == "Moderate turbulence forecast in about 40 min.", "in about 40 min")
check(TurbulenceWords.line(one, now: now + 2_400) == "Moderate turbulence forecast here, for about 20 min.", "here, for about 20 min")
var two = one; two.level = .severe; two.reported = true; two.from = now + 5_400
check(TurbulenceWords.line(two, now: now, spoken: true) == "Severe turbulence reported in about 1 hour 30 minutes.", "spoken in full")
two.kind = "storms"; two.reported = false
check(TurbulenceWords.line(two, now: now) == "Thunderstorms forecast in about 1 h 30 min.", "storms")
check(TurbulenceWords.lines(look(forecast()), now: now) == ["No moderate or severe turbulence forecast on the way, at its likely height."], "none, with the whole way covered")
for f in [look(forecast(missing: ["gairmetLow"])), look(forecast(until: 4_000)), look(forecast(), to: [48.0, 8.0], from: [51.5, -0.5])] {
    check(!TurbulenceWords.lines(f, now: now).contains { $0.hasPrefix("No ") }, "never \"none\" for what is not known")
}

// read
let json = #"{"at":1,"until":2,"missing":[],"areas":[{"kind":"storms","sev":"severe","base":0,"top":30000,"from":1,"to":2,"pts":[[1,2],[3,4],[5,6]]},{"kind":"storms","sev":"severe","base":0,"top":30000,"from":1,"to":2,"pts":[[100,2],[3,4],[5]]}],"reports":[],"source":{"name":"x"}}"#
let r = F.read(Data(json.utf8))
check(r?.areas.count == 1 && r?.missing == ["some"], "an area that is no place is dropped, and that is said")
check(F.read(Data("[]".utf8)) == nil, "not a forecast: nothing")

// a long flight through much weather, every 15 s on the main thread
func round(_ i: Int) -> F.Area {
    var pts: [[Double]] = []
    for k in 0..<40 {
        let turn = Double(k) / 6.4, middle = Double(i % 20) - 100
        pts.append([30 + 10 * sin(turn), middle + 8 * cos(turn)])
    }
    return area(pts)
}
let much = forecast((0..<150).map(round), reports: Array(repeating: told, count: 150))
let t0 = Date()
_ = look(much, to: [21.3, -157.9], eta: 36_000)
let took = Date().timeIntervalSince(t0)
check(took < 0.5, "a long flight through 150 areas is quick (\(Int(took * 1000)) ms, not optimized)")

if CommandLine.arguments.count > 1, let f = F.read(try! Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) {
    for (n, d) in [("Seattle", [47.45, -122.3]), ("Chicago", [41.98, -87.9]), ("Miami", [25.8, -80.3]), ("London", [51.47, -0.45])] {
        let eta = Int(WatchMatch.distanceNm(rdu, d) / 450 * 3600)
        let a = TurbulenceAhead.look(f, from: rdu, to: d, alt: 35_000, vrate: 0, gs: 450, airliner: true, heardAt: f.at, etaS: eta, now: f.at)!
        print(n, a.coverage, TurbulenceWords.lines(a, now: f.at))
    }
}
exit(bad == 0 ? 0 : 1)
'''
if not shutil.which("swiftc") or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "main.swift").write_text(MAIN)
        sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift", "Turbulence.swift")]
        sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift")]
        built = subprocess.run(["swiftc", "-D", "DEBUG", *sources, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
        check(built.returncode == 0, "the app's file compiles on its own")
        if built.returncode:
            print(built.stderr[-3000:])
        else:
            check(subprocess.run([str(work / "run"), *sys.argv[1:]]).returncode == 0, "every compiled check passes")

print("\n%s" % ("all ok" if not fails else "%d FAILED" % fails))
sys.exit(1 if fails else 0)
