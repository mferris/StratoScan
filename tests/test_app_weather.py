#!/usr/bin/env python3
"""The app's weather is NOAA's quality-controlled radar, IEM only while NOAA
is down, and its lightning is gone (#130, #132, #134).

The owner chose NOAA's National Weather Service base reflectivity WMS (MRMS,
quality controlled, so clear-air speckle is gone and only rain and snow show)
as the weather radar's main source (2026-12-12, #134), drawn for each map
tile's own EPSG:3857 box, native to zoom 8, checked every 5 minutes, at 0.75
opacity. Only while NOAA's tiles fail does the map use the Iowa Environmental
Mesonet's NEXRAD n0q composite (native to zoom 10), for 30 minutes before
NOAA is asked again. The radar covers the US (the lower 48, Alaska, Hawaii,
Puerto Rico, Guam; NOAA's map covers all of them); elsewhere there is no
weather layer and Settings says the radar covers the US. RainViewer is gone,
and so is lightning, with no switch left: the app asks neither
rainviewer.com nor realearth.ssec.wisc.edu for anything.

The first part reads the app's Swift and docs. Where swiftc is installed the
second compiles the coverage and tile-box code and checks it.

Run: python3 tests/test_app_weather.py
"""
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


swift = {p: p.read_text() for p in (ROOT / "ios").rglob("*.swift")}
every = "\n".join(swift.values())

# ---- nothing left of RainViewer or lightning ---------------------------------
for word in ("rainviewer", "realearth", "lightning"):
    hits = [str(p.relative_to(ROOT)) for p, t in swift.items() if word in t.lower()]
    check(not hits, "no %s in the app's Swift%s" % (word, (": " + ", ".join(hits)) if hits else ""))
for name in ("Info.plist",):
    for p in (ROOT / "ios").rglob(name):
        t = p.read_text().lower()
        check("rainviewer" not in t and "realearth" not in t, "nothing in %s" % p.relative_to(ROOT))

mapbg = swift[ROOT / "ios/StratoScan/Views/MapBackgroundView.swift"]
iem = re.search(r'static let iemTiles = "([^"]+)"', mapbg)
check(iem is not None and iem.group(1) == "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png",
      "IEM's NEXRAD n0q tiles from the 5-minute cache, as the fallback")
check("/c/tile.py" not in mapbg and "-m05m" not in mapbg, "never IEM's 14-day /c/ cache or its delayed layers")
nws = re.search(r'static let nwsTiles = "([^"]+)"', mapbg)
check(nws is not None, "the map has NWS's tile URL")
if nws:
    u = nws.group(1)
    check(u.startswith("https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer?"),
          "NOAA NWS's base reflectivity WMS as the main source")
    for part in ("service=WMS", "request=GetMap", "version=1.3.0", "layers=0", "crs=EPSG:3857",
                 "bbox={bbox-epsg-3857}", "width=256", "height=256", "format=image/png", "transparent=true"):
        check(part in u, "  with " + part)
check("static let iemMaxZoom = 10.0" in mapbg, "IEM's tiles native to zoom 10, stretched beyond")
check("static let nwsMaxZoom = 8.0" in mapbg, "NOAA's 1 km tiles native to zoom 8, stretched beyond")
check("#134" in mapbg and "speckle" in mapbg and "2026-12-10" not in mapbg,
      "the code says why NOAA is first (#134: quality control removes speckle), not the old reason")
check("static let stormOpacity = 0.75" in mapbg and "0.65" not in mapbg, "the layer at 0.75 opacity")
check(".maximumZoomLevel: maxZoom" in mapbg and "useNOAA ? Self.nwsMaxZoom : Self.iemMaxZoom" in mapbg,
      "each source with its own maximum zoom")
apply = mapbg[mapbg.index("private func applyWeather()"):mapbg.index("private func coveredInView(")]
refresh = mapbg[mapbg.index("private func refreshStorms("):]
refresh = refresh[:refresh.index("\n        }\n") + 10]
check("WeatherRadar.noaaAnswers" in refresh and "useNOAA ?" in refresh and "askNOAA ?" in refresh
      and "iemAnswers" not in mapbg,
      "IEM only when NOAA does not answer")
check('useNOAA ? "\\(Self.nwsTiles)' in refresh, "NOAA's tiles when NOAA answers")
check("let askNOAA = bucket >= iemUntilBucket" in apply
      and "self.iemUntilBucket = bucket + WeatherRadar.fallbackBuckets" in refresh
      and "static let fallbackBuckets = 6" in mapbg,
      "after NOAA fails, IEM draws for 30 minutes before NOAA is asked again")
check("setSource(useNOAA ? .nws : .iem)" in refresh, "the source drawn is the one recorded for the credit")
check('remove(id, from: style)' in mapbg[mapbg.index("private func addRaster("):],
      "each period the layer is rebuilt, not re-pointed")
hold = refresh.find("self.iemUntilBucket = bucket +")
away = refresh.find("UIApplication.shared.applicationState != .active")
check(0 <= away < hold and "self.stormsCheckedBucket = -1" in refresh[away:hold],
      "a check cut off by the app leaving the screen is asked again, not taken for NOAA failing")
check('?t=\\(bucket)' in refresh and '&t=\\(bucket)' in refresh, "a fresh t for each 5-minute bucket, both sources")
check("Int(now.timeIntervalSince1970) / 300" in mapbg, "the bucket is 5 minutes")
check("coveredInView(" in apply and 'remove("storms"' in apply and ".outside" in apply,
      "with none of the US in view the layer is removed and the source marked outside")
check("WeatherRadar.covers(" not in apply and "near: covered" in apply
      and "map.visibleCoordinateBounds" in mapbg and "WeatherRadar.nearestCovered(" in mapbg,
      "what is in view decides, not the view's middle, and NOAA is asked about a covered place (#279)")
update = mapbg[mapbg.index("func updateUIView("):]
check(0 <= update.find("uiView.setCenter(") < update.find("setWeather("),
      "the map is moved before its view is asked for (#279)")
answers = mapbg[mapbg.index("static func noaaAnswers("):]
answers = answers[:answers.index("\n    }\n")]
check("statusCode == 200" in answers and 'hasPrefix("image/")' in answers and "URLSession.bounded" in answers
      and "Coordinator.nwsTiles" in answers and "bbox3857(" in answers and '"{bbox-epsg-3857}"' in answers,
      "NOAA counts as answering only with a picture for a real tile box, and the question has a time limit")
check('case iem, nws = "noaa", outside' in mapbg, "the sources: IEM, NWS, or outside")

content = swift[ROOT / "ios/StratoScan/Views/ContentView.swift"]
check('@AppStorage("stratoscan.storms") private var showStorms = true' in content, "storms keep their switch, on by default")
check("WeatherRadar.Source.nws.rawValue" in content and "Source.iem.rawValue" not in content,
      "NOAA is the source until the map says otherwise")
credit = content[content.index("private var mapCredit"):]
credit = credit[:credit.index("return Button")]
iem_line = 'case .iem: lines.append("RADAR: IOWA ENVIRONMENTAL MESONET (NWS NEXRAD)")'
check(credit.count('"RADAR: IOWA ENVIRONMENTAL MESONET (NWS NEXRAD)"') == 1 and iem_line in credit
      and credit.count('"RADAR: NOAA NATIONAL WEATHER SERVICE"') == 1
      and 'default: lines.append("RADAR: NOAA NATIONAL WEATHER SERVICE")' in credit
      and "case .outside: break" in credit,
      "the map credits whichever source draws: NOAA, or IEM only while it stands in")
settings = swift[ROOT / "ios/StratoScan/Views/SettingsView.swift"]
check('@AppStorage("stratoscan.storms") private var storms = true' in settings, "Settings keeps the storms switch")
check("Weather radar covers the US" in settings, "Settings says the radar covers the US")
subtitle = 'Text("NOAA\'s quality-controlled weather radar under the aircraft: rain and snow only (IEM\'s while NOAA is down)")'
check(subtitle in settings and "Source.nws.rawValue" in settings,
      "Settings' visible subtitle says NOAA's quality-controlled radar, rain and snow only, IEM's while NOAA is down")
credits = swift[ROOT / "ios/StratoScan/Views/CreditsView.swift"]
check("Weather radar: NOAA National Weather Service" in credits
      and "Weather radar while NOAA is down: Iowa Environmental Mesonet" in credits
      and credits.index("NOAA National Weather Service") < credits.index("Iowa Environmental Mesonet"),
      "Credits name NOAA as the main source and IEM as the fallback")

# ---- the docs ---------------------------------------------------------------
for doc in ("README.md", "docs/privacy.md", "THIRD_PARTY_NOTICES.md"):
    t = (ROOT / doc).read_text()
    check("NOAA" in t and "Iowa Environmental Mesonet" in t, doc + " names NOAA and the Iowa Environmental Mesonet")
    low = t.lower()
    check("realearth" not in low and "rainviewer.com" not in low,
          doc + " no longer lists RainViewer or RealEarth as sources")

# ---- compiled: coverage and the tile box --------------------------------------
swiftc = shutil.which("swiftc")
if not swiftc:
    print("skip the compiled checks: no swiftc")
else:
    enum = mapbg[mapbg.index("enum WeatherRadar {"):]
    areas = enum[enum.index("    /// (south, north, west, east)"):enum.index("    /// The five-minute bucket")]
    bbox = enum[enum.index("    static func bbox3857("):]
    bbox = bbox[:bbox.index("\n    }\n") + 7]
    src = "import Foundation\nstruct Coordinate { var lat: Double, lon: Double }\nenum W {\n" + areas + bbox + "}\n" + r'''
func show(_ b: Bool) -> String { b ? "1" : "0" }
print([ (35.8776, -78.7875), (61.2, -149.9), (21.3, -157.9), (18.4, -66.1), (13.48, 144.8), (52.8, 173.2),
        (51.5, -0.1), (53.5, -113.5), (19.4, -99.1), (35.7, 139.7), (-33.9, 151.2) ]
      .map { show(W.covers(lat: $0.0, lon: $0.1)) }.joined())
print(W.bbox3857(z: 0, x: 0, y: 0))
print(W.bbox3857(z: 1, x: 1, y: 0))
// A view (#279): its middle, then south, north, west, east.
func near(_ lat: Double, _ lon: Double, _ s: Double, _ n: Double, _ w: Double, _ e: Double) -> String {
    guard let p = W.nearestCovered(to: Coordinate(lat: lat, lon: lon), south: s, north: n, west: w, east: e) else { return "none" }
    return W.covers(lat: p.lat, lon: p.lon) ? String(format: "%.1f,%.1f", p.lat, p.lon) : "NOT COVERED"
}
print([ near(35.8776, -78.7875, 34, 38, -81, -76),      // over RDU
        near(38, -50, 15, 55, -95, -5),                 // half the US, the middle over the Atlantic
        near(35, -140, 10, 55, -180, -100),             // the west coast, the middle over the Pacific
        near(56, -100, 45, 65, -125, -75),              // the middle over Canada
        near(51.5, -0.1, 45, 58, -15, 15),              // Europe
        near(40, -40, 30, 50, -60, -20),                // ocean only
        near(53, 179, 45, 60, 165, 193),                // over the 180 line, east past it
        near(53, -179, 45, 60, 167, -165),              // the same, west greater than east
        near(53, -179, 45, 60, -195, -163),             // the same, west past it
        near(0, 0, -85, 85, -180, 180),                 // the world
      ].joined(separator: " "))
'''
    want_near = [None, "38.0,-65.0", "35.0,-126.0", "50.5,-100.0", "none", "none", None, None, None, None]
    with tempfile.TemporaryDirectory() as d:
        f = pathlib.Path(d) / "w.swift"
        f.write_text(src)
        exe = pathlib.Path(d) / "w"
        r = subprocess.run([swiftc, "-O", str(f), "-o", str(exe)], capture_output=True, text=True)
        check(r.returncode == 0, "the coverage code compiles" + ("" if r.returncode == 0 else ": " + r.stderr[:400]))
        if r.returncode == 0:
            out = subprocess.run([str(exe)], capture_output=True, text=True).stdout.split("\n")
            check(out[0] == "11111100000",
                  "covered: RDU, Anchorage, Honolulu, San Juan, Guam, the Aleutians; not London, Edmonton, "
                  "Mexico City, Tokyo, Sydney (got %s)" % out[0])
            check(out[1] == "-20037508.343,-20037508.343,20037508.343,20037508.343", "zoom 0 is the whole world")
            check(out[2] == "0.000,0.000,20037508.343,20037508.343", "zoom 1, x 1, y 0 is the north-east quarter")
            got = (out[3] if len(out) > 3 else "").split(" ")
            check(len(got) == len(want_near)
                  and all(g == w if w else g not in ("none", "NOT COVERED") for g, w in zip(got, want_near)),
                  "weather whenever any of the US is in view, its nearest covered place asked about, none over "
                  "Europe or open ocean (got %s)" % " ".join(got))
            check(got[0] == "35.9,-78.8", "with the middle covered, the middle itself")

print("app weather checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
