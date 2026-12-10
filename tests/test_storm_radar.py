#!/usr/bin/env python3
"""The storm radar comes from NOAA, and lightning is gone (#130, #132; 2026-12-10).

The radar page draws the National Weather Service's base reflectivity mosaic
from NOAA's map service, as WMS images one per map tile, with the current
five-minute period in the address so a new picture comes every five
minutes. Only when NOAA fails -- tiles refused with none arriving, or no tile
at all for a while -- it draws the Iowa Environmental Mesonet's NEXRAD tiles
for half an hour, credited while they show, then asks NOAA again. Outside the
US's radars nothing is asked for and the setting says "Weather radar covers
the US". RainViewer, SSEC RealEarth's lightning layer and the lightning
alert are gone from the page, its settings and the public page's policies.

The page's own storm code runs under node with a stand-in map and clock.

Run: python3 tests/test_storm_radar.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
gateway = (ROOT / "deploy" / "funnel-gateway.py").read_text()
tar1090_conf = (ROOT / "deploy" / "88-stratoscan-tar1090.conf").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


script = max(re.findall(r"<script>(.*?)</script>", html, re.S), key=len)


def function(head):
    if head not in script:
        return ""
    start = script.index(head)
    return script[start:script.index("\n}\n", start) + 3]


def block(pattern):
    m = re.search(pattern, script, re.M | re.S)
    return m.group(0) if m else ""


# ---- what the page says --------------------------------------------------------
noaa = block(r"^const STORM_NOAA_URL = .*?;$")
check("https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer" in noaa
      and all(p in noaa for p in ("service=WMS", "request=GetMap", "version=1.3.0", "layers=0", "crs=EPSG:3857",
                                  "bbox={bbox-epsg-3857}", "width=256", "height=256", "format=image/png", "transparent=true")),
      "the storm radar is NOAA's base reflectivity WMS, one image per map tile")
check("const STORM_IEM_URL = 'https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png';" in script,
      "its fallback is the Iowa Environmental Mesonet's NEXRAD tiles")
check("setInterval(refreshStorms, STORM_CHECK_MS);" in script and "const STORM_PERIOD_MS = 5 * 60 * 1000;" in script,
      "the picture is renewed every five minutes")
defaults = block(r"^const DEFAULT_ALERT_SETTINGS = \{.*?\};$")
check("storms: true" in defaults and "lightning" not in defaults,
      "storm radar stays on by default; no lightning setting is left")
check("delete saved.lightning;" in script and "delete saved.lightningAlert;" in script,
      "a radar's stored lightning settings are dropped as they are read")
row = next((l for l in script.splitlines() if "key: 'storms'" in l), "")
check("available: () => stormsCover(home)" in row and "unavailableNote: 'Weather radar covers the US'" in row
      and "RainViewer" not in row, "outside the US the setting is grayed and says the weather radar covers the US")
check(not re.search(r"lightning", script.replace("delete saved.lightning", "").replace("lightning probe (removed since, #132)", "")
                    .replace("The lightning overlay and alert are gone (#132)", ""), re.I),
      "nothing else in the page speaks of lightning")
low = html.lower()
check("rainviewer" not in low and "realearth" not in low and "ssec.wisc" not in low,
      "the page asks neither RainViewer nor SSEC RealEarth for anything")

# ---- the public page's policies ------------------------------------------------
m = re.search(r"CSP_DIRECTIVES = \((.*?)\n\)", gateway, re.S)
csp = "".join(re.findall(r'"([^"]*)"', m.group(1))) if m else ""
connect = re.search(r"connect-src ([^\"]*?)(?=media-src|$)", csp)
connect = connect.group(1) if connect else ""
check("https://mapservices.weather.noaa.gov" in connect and "https://mesonet.agron.iastate.edu" in connect,
      "the public page may fetch NOAA's radar and its fallback (MapLibre fetches tiles)")
check("rainviewer" not in csp.lower() and "realearth" not in csp.lower(), "and neither RainViewer nor SSEC RealEarth")
t = re.search(r"TAR1090_CSP_DIRECTIVES = \((.*?)\n\)", gateway, re.S)
check(t and "rainviewer" not in t.group(1).lower(), "tar1090's public policy no longer lets it ask RainViewer")
check("https://api.rainviewer.com" not in tar1090_conf, "nor does its policy at home")

# ---- the page's storm code, run ------------------------------------------------
src = "\n".join([
    noaa, block(r"^const STORM_IEM_URL = .*?$"), block(r"^const STORM_PERIOD_MS = .*?$"),
    block(r"^const STORM_CHECK_MS = .*?$"), block(r"^const STORM_TILE_WAIT_MS = .*?$"),
    block(r"^const STORM_TILE_ERRORS = .*?$"), block(r"^const STORM_FALLBACK_MS = .*?$"),
    block(r"^const STORM_COVERAGE = \[.*?^\];$"), function("function stormsCover("),
    block(r"^let stormBuilt = .*?$"), block(r"^let stormFallbackUntil = .*?$"), block(r"^let stormTiles = .*?$"),
    function("function removeStorms("), function("function applyStormsVisibility("), function("function refreshStorms("),
    function("function armStormWait("), function("function stormFallBack("), function("function watchStormTiles("),
    block(r"^const MAP_CREDITS = \{.*?^\};$"),
    block(r"^document\.addEventListener\('visibilitychange', \(\) => \{.*?^\}\);$"),
])

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = r"""
let clock = 1_800_000_000_000;
const Date = { now: () => clock };
const timers = [];
function setTimeout(fn, ms) { const t = { at: clock + ms, fn }; timers.push(t); return t; }
function clearTimeout(t) { const i = timers.indexOf(t); if (i >= 0) timers.splice(i, 1); }
function advance(ms) { const end = clock + ms; for (;;) { timers.sort((a, b) => a.at - b.at); const t = timers[0]; if (!t || t.at > end) break; timers.shift(); clock = t.at; t.fn(); } clock = end; }
const visHandlers = [];
const document = { visibilityState: 'visible', addEventListener: (ev, fn) => { if (ev === 'visibilitychange') visHandlers.push(fn); } };
const turn = state => { document.visibilityState = state; visHandlers.forEach(f => f()); };
let mapLoadedOnce = true, mapStarting = false;
const PERF = {};
let alertSettings = { storms: true };
let home = { lat: 35.8776, lon: -78.7875 };
const sources = new Map(), layers = new Map(), handlers = {};
let builds = 0;
let map = {
  getSource: id => sources.get(id), getLayer: id => layers.get(id),
  addSource(id, s) { sources.set(id, s); builds++; }, removeSource: id => sources.delete(id),
  addLayer: l => layers.set(l.id, l), removeLayer: id => layers.delete(id),
  setLayoutProperty() {}, on(ev, fn) { (handlers[ev] = handlers[ev] || []).push(fn); },
};
const fire = (ev, e) => (handlers[ev] || []).forEach(f => f(e));
""" + src + r"""
watchStormTiles(map);
const now = () => ({ ids: [...sources.keys()], url: [...sources.values()].map(s => s.tiles[0])[0] || null,
                     layer: layers.has('storms') ? layers.get('storms').source : null,
                     credit: [...sources.keys()].flatMap(id => (MAP_CREDITS[id] || []).map(c => c[0])) });
const out = {};
refreshStorms(); out.first = now(); out.firstMax = sources.get('storms').maxzoom;
fire('sourcedata', { tile: {}, sourceId: 'storms' });
const b1 = builds; advance(60 * 1000); refreshStorms(); out.sameMinute = builds === b1;
advance(4 * 60 * 1000); refreshStorms(); out.later = now();
// NOAA refuses: three tile errors, none arriving
fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' }); out.twoErrors = now().ids;
fire('error', { sourceId: 'storms' }); out.fallback = now();
advance(10 * 60 * 1000); refreshStorms(); out.stillFallback = now().ids;
advance(21 * 60 * 1000); refreshStorms(); out.backToNoaa = now().ids;
// NOAA silent: no tile and no error in the wait
advance(46 * 1000); out.silentFallback = now().ids;
// a working NOAA with a refused tile or three stays
advance(31 * 60 * 1000); refreshStorms(); fire('sourcedata', { tile: {}, sourceId: 'storms' });
fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' });
advance(46 * 1000); out.workingStays = now().ids;
// a hidden tab asks for no tiles, so silence there is not a failure
advance(5 * 60 * 1000); document.visibilityState = 'hidden'; refreshStorms(); advance(3 * 60 * 1000); out.hiddenStays = now().ids;
// the screen wakes just before the hidden wait comes round: NOAA gets a full
// wait of visible time for its first tile, not the seconds left on the clock
removeStorms(); refreshStorms(); advance(44 * 1000); turn('visible');
advance(2 * 1000); out.wakeStays = now().ids;
advance(42 * 1000); out.wakeWaitFull = now().ids;
advance(2 * 1000); out.wakeThenSilent = now().ids;
stormFallbackUntil = 0;
// switched off: nothing on the map, and nothing asked
alertSettings.storms = false; applyStormsVisibility(); out.off = now().ids;
const b2 = builds; advance(5 * 60 * 1000); refreshStorms(); out.offAsks = builds !== b2;
alertSettings.storms = true; applyStormsVisibility(); out.onAgain = now().ids;
// where it covers
out.cover = Object.fromEntries(Object.entries({
  rdu: [35.8776, -78.7875], anchorage: [61.17, -149.99], honolulu: [21.32, -157.92], sanJuan: [18.44, -66.0],
  guam: [13.48, 144.80], seattle: [47.45, -122.31], london: [51.47, -0.45], tokyo: [35.55, 139.78], sydney: [-33.94, 151.18],
}).map(([k, [lat, lon]]) => [k, stormsCover({ lat, lon })]));
out.noHome = stormsCover(null);
home = { lat: 51.47, lon: -0.4543 }; removeStorms(); const b3 = builds; refreshStorms(); applyStormsVisibility();
out.londonAsks = builds !== b3;
out.visListener = visHandlers.length === 1;
out.period = Math.floor(clock / STORM_PERIOD_MS);
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        o = {}
        print(r.stdout[-800:], r.stderr[-1500:])
    first = o.get("first") or {}
    period0 = 1_800_000_000_000 // (5 * 60 * 1000)
    check(first.get("ids") == ["storms"] and first.get("layer") == "storms"
          and (first.get("url") or "").startswith("https://mapservices.weather.noaa.gov/")
          and (first.get("url") or "").endswith("&t=%d" % period0),
          "it draws NOAA's radar, the five-minute period in the address")
    check(first.get("credit") == ["Weather radar: NOAA National Weather Service"], "credited to the National Weather Service")
    check(o.get("firstMax") == 8, "asked for no closer than z8 (MapLibre stretches those)")
    check(o.get("sameMinute") is True, "within a period nothing is asked again")
    later = o.get("later") or {}
    check((later.get("url") or "").endswith("&t=%d" % (period0 + 1)), "a new period builds it again with the next picture")
    check(o.get("twoErrors") == ["storms"], "a refused tile or two is not yet a failure")
    fb = o.get("fallback") or {}
    check(fb.get("ids") == ["storms-iem"] and fb.get("layer") == "storms-iem"
          and (fb.get("url") or "").startswith("https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/")
          and "noaa" not in (fb.get("url") or ""),
          "NOAA refusing its tiles brings the Iowa Environmental Mesonet's in their place")
    check(fb.get("credit") == ["Weather radar: NOAA National Weather Service", "Iowa Environmental Mesonet"],
          "credited to both while the fallback draws")
    check(o.get("stillFallback") == ["storms-iem"] and o.get("backToNoaa") == ["storms"],
          "for half an hour, and then NOAA is asked again")
    check(o.get("silentFallback") == ["storms-iem"], "NOAA giving no tile at all in the wait is a failure too")
    check(o.get("workingStays") == ["storms"], "a NOAA that is sending tiles is kept, a refused one or three aside")
    check(o.get("hiddenStays") == ["storms"], "a hidden tab's silence is not taken for NOAA's")
    check(o.get("visListener") is True, "the page's visibilitychange listener is under test")
    check(o.get("wakeStays") == ["storms"] and o.get("wakeWaitFull") == ["storms"],
          "a screen waking just before the wait comes round gives NOAA a full wait of visible time")
    check(o.get("wakeThenSilent") == ["storms-iem"], "and silence through that whole wait still falls back")
    check(o.get("off") == [] and o.get("offAsks") is False, "switched off, nothing is on the map and nothing is asked")
    check(o.get("onAgain") == ["storms"], "switched back on, it is built again at once")
    cover = o.get("cover") or {}
    check(all(cover.get(k) for k in ("rdu", "anchorage", "honolulu", "sanJuan", "guam", "seattle")),
          "it covers the lower 48, Alaska, Hawaii, Puerto Rico and Guam")
    check(not any(cover.get(k) for k in ("london", "tokyo", "sydney")) and o.get("noHome") is False,
          "and nowhere else")
    check(o.get("londonAsks") is False, "outside the US nothing is asked for")

print("storm radar checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
