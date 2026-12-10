#!/usr/bin/env python3
"""The app's weather comes from NOAA, and its lightning is gone (#130, #132).

The owner chose NOAA for the weather radar: the National Weather Service's
base reflectivity, drawn by its WMS for each map tile's own EPSG:3857 box,
fresh every 5 minutes. Only while NOAA's service fails does the map use the
Iowa Environmental Mesonet's NEXRAD tiles (also NOAA data). The radar covers
the US (the lower 48, Alaska, Hawaii, Puerto Rico, Guam); elsewhere there is
no weather layer and Settings says the radar covers the US. RainViewer is gone,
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
noaa = re.search(r'static let noaaTiles = "([^"]+)"', mapbg)
check(noaa is not None, "the map has NOAA's tile URL")
if noaa:
    u = noaa.group(1)
    check(u.startswith("https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer?"),
          "NOAA's base reflectivity WMS")
    for part in ("service=WMS", "request=GetMap", "version=1.3.0", "layers=0", "crs=EPSG:3857",
                 "bbox={bbox-epsg-3857}", "width=256", "height=256", "format=image/png", "transparent=true"):
        check(part in u, "  with " + part)
iem = re.search(r'static let iemTiles = "([^"]+)"', mapbg)
check(iem is not None and iem.group(1) == "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png",
      "IEM's NEXRAD tiles as the fallback")
refresh = mapbg[mapbg.index("private func refreshStorms("):]
refresh = refresh[:refresh.index("\n        }\n") + 10]
check("WeatherRadar.noaaAnswers" in refresh and "useNOAA ?" in refresh,
      "IEM only when NOAA does not answer")
check('&t=\\(bucket)' in refresh and '?t=\\(bucket)' in refresh, "a fresh t for each 5-minute bucket, both sources")
check("Int(now.timeIntervalSince1970) / 300" in mapbg, "the bucket is 5 minutes")
apply = mapbg[mapbg.index("private func applyWeather()"):mapbg.index("private func refreshStorms(")]
check("WeatherRadar.covers(" in apply and 'remove("storms"' in apply and ".outside" in apply,
      "outside the US the layer is removed and the source marked outside")
answers = mapbg[mapbg.index("static func noaaAnswers("):]
answers = answers[:answers.index("\n    }\n")]
check("statusCode == 200" in answers and 'hasPrefix("image/")' in answers and "URLSession.bounded" in answers,
      "NOAA counts as answering only with a picture, and the question has a time limit")

content = swift[ROOT / "ios/StratoScan/Views/ContentView.swift"]
check('@AppStorage("stratoscan.storms") private var showStorms = true' in content, "storms keep their switch, on by default")
check("NOAA NATIONAL WEATHER SERVICE" in content and "IOWA ENVIRONMENTAL MESONET" in content,
      "the map credits NOAA, and IEM while its tiles show")
settings = swift[ROOT / "ios/StratoScan/Views/SettingsView.swift"]
check('@AppStorage("stratoscan.storms") private var storms = true' in settings, "Settings keeps the storms switch")
check("Weather radar covers the US" in settings, "Settings says the radar covers the US")
credits = swift[ROOT / "ios/StratoScan/Views/CreditsView.swift"]
check("Weather radar: NOAA National Weather Service" in credits and "Iowa Environmental Mesonet" in credits,
      "Credits name NOAA and IEM")

# ---- the docs ---------------------------------------------------------------
for doc in ("README.md", "docs/privacy.md", "THIRD_PARTY_NOTICES.md"):
    t = (ROOT / doc).read_text()
    check("NOAA" in t, doc + " names NOAA")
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
    src = "import Foundation\nenum W {\n" + areas + bbox + "}\n" + r'''
func show(_ b: Bool) -> String { b ? "1" : "0" }
print([ (35.8776, -78.7875), (61.2, -149.9), (21.3, -157.9), (18.4, -66.1), (13.48, 144.8), (52.8, 173.2),
        (51.5, -0.1), (53.5, -113.5), (19.4, -99.1), (35.7, 139.7), (-33.9, 151.2) ]
      .map { show(W.covers(lat: $0.0, lon: $0.1)) }.joined())
print(W.bbox3857(z: 0, x: 0, y: 0))
print(W.bbox3857(z: 1, x: 1, y: 0))
'''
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

print("app weather checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
