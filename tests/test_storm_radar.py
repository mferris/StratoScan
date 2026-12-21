#!/usr/bin/env python3
"""The storm radar is NOAA's quality-controlled weather radar, with the Iowa
Environmental Mesonet only while NOAA is down, and lightning is gone (#130,
#132, #134; 2026-12-12).

The radar page draws NOAA's National Weather Service base reflectivity WMS
(MRMS, quality controlled, so clear-air speckle is gone and only rain and
snow show), one image per map tile, the five-minute period in its address
(t=, so a rebuild is never served the browser's cached picture), built again
every five minutes, asked for to z8, at 0.75 opacity, credited to the
National Weather Service. When NOAA fails -- tiles refused with none
arriving, or no tile at all for a while -- it draws IEM's n0q composite from
its five-minute /cache/ endpoint for half an hour, the period in its address,
credited to IEM while it shows, then asks NOAA again. Outside the US's
radars nothing is asked for and the setting says "Weather radar covers the
US". RainViewer, SSEC RealEarth's lightning layer and the lightning alert are
gone from the page, its settings and the public page's policies.

The half hour is counted on the page's own clock, so a wall clock stepped
back cannot keep IEM up until a restart, and each fallback (its reason, time
and NOAA's last refusal) and each return goes out with the paint heartbeat:
wake-listener.py keeps it and logs it, heartbeat.py reports it, and the
relay keeps it in the stored report (#145, 2026-12-17).

The page's own storm code runs under node with a stand-in map and clock.

Run: python3 tests/test_storm_radar.py
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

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
nws = block(r"^const STORM_NWS_URL = .*?;$")
check("const STORM_IEM_URL = 'https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png';" in script,
      "its stand-in is the Iowa Environmental Mesonet's NEXRAD n0q tiles, from its five-minute /cache/ endpoint")
check("/c/tile.py" not in script and "-m05m" not in script,
      "never its 14-day /c/ endpoint, nor an aged layer")
check("https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer" in nws
      and all(p in nws for p in ("service=WMS", "request=GetMap", "version=1.3.0", "layers=0", "crs=EPSG:3857",
                                 "bbox={bbox-epsg-3857}", "width=256", "height=256", "format=image/png", "transparent=true")),
      "its main source is NOAA's base reflectivity WMS, one image per map tile")
check("q2-hsr" not in script and "mrms::" not in script, "never IEM's stale q2-hsr layer or its mrms:: names")
check("setInterval(refreshStorms, STORM_CHECK_MS);" in script and "const STORM_PERIOD_MS = 5 * 60 * 1000;" in script,
      "the picture is renewed every five minutes")
defaults = block(r"^const DEFAULT_ALERT_SETTINGS = \{.*?\};$")
check("storms: true" in defaults and "lightning" not in defaults,
      "storm radar stays on by default; no lightning setting is left")
check("delete saved.lightning;" in script and "delete saved.lightningAlert;" in script,
      "a radar's stored lightning settings are dropped as they are read")
row = next((l for l in script.splitlines() if "key: 'storms'" in l), "")
check("NOAA" in row and "quality-controlled" in row and "rain and snow only" in row
      and "Iowa Environmental Mesonet" in row and "while NOAA is down" in row,
      "the setting says it is NOAA's quality-controlled radar, rain and snow only, IEM only while NOAA is down")
check( "available: () => stormsCover(home)" in row and "unavailableNote: 'Weather radar covers the US'" in row
      and "RainViewer" not in row, "outside the US the setting is grayed and says the weather radar covers the US")
# The type photos' table (#216) is aircraft names, one of them the F-35 Lightning II.
no_art = re.sub(r"// >>> aircraft-art.*?// <<< aircraft-art", "", script, flags=re.S)
check(not re.search(r"lightning", no_art.replace("delete saved.lightning", "").replace("lightning probe (removed since, #132)", "")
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
      "the public page may fetch IEM's radar tiles and NOAA's (MapLibre fetches tiles)")
check("rainviewer" not in csp.lower() and "realearth" not in csp.lower(), "and neither RainViewer nor SSEC RealEarth")
t = re.search(r"TAR1090_CSP_DIRECTIVES = \((.*?)\n\)", gateway, re.S)
check(t and "rainviewer" not in t.group(1).lower(), "tar1090's public policy no longer lets it ask RainViewer")
check("https://api.rainviewer.com" not in tar1090_conf, "nor does its policy at home")

# ---- the page's storm code, run ------------------------------------------------
src = "\n".join([
    block(r"^const STORM_IEM_URL = .*?$"), nws, block(r"^const STORM_PERIOD_MS = .*?$"),
    block(r"^const STORM_CHECK_MS = .*?$"), block(r"^const STORM_TILE_WAIT_MS = .*?$"),
    block(r"^const STORM_TILE_ERRORS = .*?$"), block(r"^const STORM_FALLBACK_MS = .*?$"),
    block(r"^const STORM_OPACITY = .*?$"),
    block(r"^const STORM_COVERAGE = \[.*?^\];$"), function("function stormRegion("), function("function stormsCover("),
    block(r"^const STORM_IEM_MAXZOOM = .*?$"), block(r"^const STORM_NWS_MAXZOOM = .*?$"),
    block(r"^let stormBuilt = .*?$"), block(r"^let stormFallbackUntil = .*?$"), block(r"^let stormTiles = .*?$"), block(r"^let stormWaitDrawn = .*?$"),
    block(r"^const stormLog = .*?$"), block(r"^let stormAway = .*?$"), function("function stormErrWord("),
    block(r"^const STORM_NWS_PREFIX = .*?$"), block(r"^let stormAsked = .*?$"), function("function stormCountRequest("),
    function("function stormReport("),
    function("function removeStorms("), function("function applyStormsVisibility("), function("function refreshStorms("),
    function("function armStormWait("), function("function stormFallBack("), function("function watchStormTiles("),
    block(r"^const MAP_CREDITS = \{.*?^\};$"),
    block(r"^document\.addEventListener\('visibilitychange', \(\) => \{.*?^\}\);$"),
])

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = r"""
let clock = 1_800_000_000_000, wallStep = 0;
const START = clock;
// The wall clock (Date.now) can be stepped; the page's own clock cannot.
const Date = { now: () => clock + wallStep };
const performance = { now: () => clock - START + 5000 };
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
out.reportBefore = stormReport();
refreshStorms(); out.first = now(); out.reportFirst = stormReport(); out.firstMax = sources.get('storms').maxzoom; out.opacity = layers.get('storms').paint['raster-opacity'];
fire('sourcedata', { tile: {}, sourceId: 'storms' });
const b1 = builds; advance(60 * 1000); refreshStorms(); out.sameMinute = builds === b1;
advance(4 * 60 * 1000); refreshStorms(); out.later = now(); out.rebuilt = builds !== b1;
// MapLibre starts three NOAA tile requests (and asks IEM, and NOAA for
// something that is not a tile, neither of which counts)
const nwsTile = sources.get('storms').tiles[0].replace('{bbox-epsg-3857}', '0,0,1,1');
out.askedPasses = [stormCountRequest(nwsTile, 'Tile'), stormCountRequest(nwsTile, 'Tile')];
stormCountRequest(nwsTile, 'Tile'); stormCountRequest(STORM_IEM_URL, 'Tile'); stormCountRequest(nwsTile, 'Source');
// NOAA refuses: three tile errors, none arriving
fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' }); out.twoErrors = now().ids;
fire('error', { sourceId: 'storms', error: { status: 503 } }); out.fallback = now(); out.fallbackMax = (sources.get('storms-iem') || {}).maxzoom;
out.reportRefused = stormReport(); out.refusedAt = clock;
advance(10 * 60 * 1000); refreshStorms(); out.stillFallback = now().ids;
// IEM's own refusals change nothing while it stands in
fire('error', { sourceId: 'storms-iem' }); fire('error', { sourceId: 'storms-iem' }); fire('error', { sourceId: 'storms-iem' });
advance(46 * 1000); out.iemErrorsStay = now().ids;
advance(21 * 60 * 1000); refreshStorms(); out.backToNoaa = now().ids;
out.reportRetry = stormReport();   // asked again, nothing back yet
// NOAA silent: no tile and no error in the wait, the map drawing all along
fire('render'); advance(20 * 1000); fire('render'); advance(26 * 1000); out.silentFallback = now().ids;
out.reportSilent = stormReport(); out.silentAt = clock;
// a working NOAA with a refused tile or three stays
advance(31 * 60 * 1000); refreshStorms(); fire('sourcedata', { tile: {}, sourceId: 'storms' });
out.reportBack = stormReport();
fire('sourcedata', { tile: {}, sourceId: 'storms' }); out.oneReturn = stormReport();
fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' }); fire('error', { sourceId: 'storms' });
advance(46 * 1000); out.workingStays = now().ids;
// a hidden tab asks for no tiles, so silence there is not a failure
advance(5 * 60 * 1000); document.visibilityState = 'hidden'; refreshStorms(); advance(3 * 60 * 1000); out.hiddenStays = now().ids;
// the screen wakes just before the hidden wait comes round: NOAA gets a full
// wait of visible time for its first tile, not the seconds left on the clock
removeStorms(); refreshStorms(); advance(44 * 1000); turn('visible');
advance(2 * 1000); out.wakeStays = now().ids;
fire('render'); advance(42 * 1000); out.wakeWaitFull = now().ids;
advance(4 * 1000); out.wakeThenSilent = now().ids;   // a full wait from the first frame
stormFallbackUntil = 0;
// the screensaver switches the panel off: the page stays "visible" but draws
// nothing, so it asks for nothing, and that silence is not NOAA's
removeStorms(); refreshStorms(); advance(30 * 60 * 1000); refreshStorms(); out.asleepStays = now().ids;
// woken, the map draws; NOAA still silent through a full wait of drawing falls back
fire('render'); advance(46 * 1000); out.awakeSilent = now().ids;
stormFallbackUntil = 0;
// woken near the end of a wait: NOAA gets a full wait from the first frame, not the second left
removeStorms(); refreshStorms(); advance(44 * 1000); fire('render'); advance(2 * 1000); out.lateWakeStays = now().ids;
fire('render'); advance(44 * 1000); out.lateWakeSilent = now().ids;
stormFallbackUntil = 0;
// #145: fallen back, then the wall clock is stepped back six hours (a clock
// that ran ahead, corrected). Half an hour on the page's own clock still
// brings NOAA back, and NOAA's first tile counts as its return.
const fallsBefore = stormLog.fallbacks, backsBefore = stormLog.returns;
removeStorms(); refreshStorms(); fire('render'); advance(46 * 1000); out.stepFell = now().ids;
wallStep = -6 * 3600 * 1000;
advance(29 * 60 * 1000); refreshStorms(); out.stepStill = now().ids; out.stepReport = stormReport();
advance(2 * 60 * 1000); refreshStorms(); out.stepBack = now().ids;
fire('sourcedata', { tile: {}, sourceId: 'storms' });
out.stepCounts = [stormLog.fallbacks - fallsBefore, stormLog.returns - backsBefore];
// and a clock stepped forward does not cut a fallback short, nor make one longer
fire('render'); removeStorms(); refreshStorms(); fire('render'); advance(46 * 1000);
wallStep += 12 * 3600 * 1000; advance(60 * 1000); refreshStorms(); out.forwardStill = now().ids;
wallStep = 0; stormFallbackUntil = 0;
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
// NOAA draws first in every region it covers, Hawaii, Alaska and Guam included
out.regions = [[21.32, -157.92], [61.17, -149.99], [13.48, 144.80], [18.44, -66.0]].map(([lat, lon]) => {
  home = { lat, lon }; removeStorms(); refreshStorms(); return now().ids; });
home = { lat: 35.8776, lon: -78.7875 }; removeStorms(); refreshStorms();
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
    iem = "https://mesonet.agron.iastate.edu/cache/tile.py/1.0.0/nexrad-n0q-900913/{z}/{x}/{y}.png"
    noaa = "https://mapservices.weather.noaa.gov/eventdriven/services/radar/radar_base_reflectivity/MapServer/WMSServer?"
    iem_credit = "Weather radar: NOAA NEXRAD via Iowa Environmental Mesonet"
    noaa_credit = "Weather radar: NOAA National Weather Service"
    def is_noaa(url, period):
        url = url or ""
        return url.startswith(noaa) and "{bbox-epsg-3857}" in url and url.endswith("&t=%d" % period)
    check(first.get("ids") == ["storms"] and first.get("layer") == "storms" and is_noaa(first.get("url"), period0),
          "it draws NOAA's quality-controlled radar, the five-minute period in the address")
    check(first.get("credit") == [noaa_credit], "credited to NOAA's National Weather Service alone while NOAA draws")
    check(o.get("firstMax") == 8, "NOAA's images, rendered to order from 1 km data, are asked for no closer than z8")
    check(o.get("opacity") == 0.75, "drawn at 0.75 opacity")
    check(o.get("sameMinute") is True, "within a period nothing is asked again")
    later = o.get("later") or {}
    check(o.get("rebuilt") is True and is_noaa(later.get("url"), period0 + 1),
          "a new period builds it again with the next picture, never one the browser cached last period")
    check(o.get("twoErrors") == ["storms"], "a refused tile or two is not yet a failure")
    fb = o.get("fallback") or {}
    check(fb.get("ids") == ["storms-iem"] and fb.get("layer") == "storms-iem"
          and fb.get("url") == iem + "?t=%d" % (period0 + 1),
          "NOAA refusing its tiles brings IEM's NEXRAD tiles, the five-minute period in the address")
    check(o.get("fallbackMax") == 10, "IEM's tiles are asked for no closer than z10 (MapLibre stretches those)")
    check(fb.get("credit") == [iem_credit],
          "credited to NOAA NEXRAD via the Iowa Environmental Mesonet while IEM stands in, and to it alone")
    check(o.get("iemErrorsStay") == ["storms-iem"], "IEM's own refusals or silence while it stands in change nothing")
    check(o.get("stillFallback") == ["storms-iem"] and o.get("backToNoaa") == ["storms"],
          "for half an hour, and then NOAA is asked again")
    check(o.get("silentFallback") == ["storms-iem"], "NOAA giving no tile at all in the wait is a failure too")
    check(o.get("workingStays") == ["storms"], "a NOAA that is sending tiles is kept, a refused one or three aside")
    check(o.get("hiddenStays") == ["storms"], "a hidden tab's silence is not taken for NOAA's")
    check(o.get("visListener") is True, "the page's visibilitychange listener is under test")
    check(o.get("wakeStays") == ["storms"] and o.get("wakeWaitFull") == ["storms"],
          "a screen waking just before the wait comes round gives NOAA a full wait of visible time")
    check(o.get("wakeThenSilent") == ["storms-iem"], "and silence through that whole wait still falls back")
    check(o.get("asleepStays") == ["storms"],
          "a panel the screensaver switched off draws no frames and asks for no tiles: half an hour of that is not NOAA failing")
    check(o.get("awakeSilent") == ["storms-iem"], "woken and drawing, NOAA silent through a full wait still falls back")
    check(o.get("lateWakeStays") == ["storms"], "woken a second before the wait comes round, NOAA gets a full wait from the first frame")
    check(o.get("lateWakeSilent") == ["storms-iem"], "and silence through that full wait still falls back")
    check(o.get("stepFell") == ["storms-iem"] and o.get("stepStill") == ["storms-iem"] and o.get("stepBack") == ["storms"],
          "a wall clock stepped back six hours after a fallback still has NOAA asked again after half an hour (#145)")
    check(o.get("stepCounts") == [1, 1], "that fallback and NOAA's return are both counted")
    check(o.get("forwardStill") == ["storms-iem"], "a clock stepped forward does not cut the half hour short")

    # ---- what the heartbeat carries (#145) ----------------------------------
    def query(q):
        return dict(kv.split("=", 1) for kv in (q or "?").lstrip("?").split("&") if kv)
    check(o.get("reportBefore") == "?storm=off&falls=0&backs=0", "before the layer is built: off, no fallbacks")
    check(o.get("reportFirst") == "?storm=noaa&falls=0&backs=0", "NOAA drawing, no fallbacks: no reason or time sent")
    r = query(o.get("reportRefused"))
    check(r == {"storm": "iem", "falls": "1", "backs": "0", "why": "refused",
                "at": str(o.get("refusedAt", 0) // 1000), "ago": "0", "err": "http503", "asked": "3"},
          "a refusal: IEM draws, one fallback, 'refused', its time in unix seconds, its age, NOAA's last refusal "
          "(http503) and the three NOAA tiles asked for")
    check(o.get("askedPasses") == [None, None], "counting NOAA's requests changes none of them (#145)")
    step = query(o.get("stepReport"))
    check(29 * 60 <= int(step.get("ago") or -1) <= 29 * 60 + 2,
          "with the wall clock stepped back six hours, the fallback's age is still its true age: "
          + str(step.get("ago")))
    check(query(o.get("reportRetry")).get("storm") == "noaa" and query(o.get("reportRetry")).get("backs") == "0",
          "NOAA asked again after the half hour: NOAA built, not yet counted back")
    r = query(o.get("reportSilent"))
    silent_at = o.get("silentAt", 0) // 1000
    check(r.get("storm") == "iem" and r.get("falls") == "2" and r.get("why") == "silent" and r.get("err") == ""
          and silent_at - 46 <= int(r.get("at") or 0) <= silent_at,
          "NOAA silent: a second fallback, 'silent', with no refusal to name")
    check(r.get("asked") == "0", "and the count starts again with each build: none asked says MapLibre never asked")
    check(query(o.get("reportBack")).get("backs") == "1" and query(o.get("reportBack")).get("storm") == "noaa",
          "NOAA's first tile after a fallback is a return")
    check(query(o.get("oneReturn")).get("backs") == "1", "and its next tiles are not more returns")
    check(o.get("regions") == [["storms"]] * 4,
          "NOAA draws first in Hawaii, Alaska, Guam and Puerto Rico too (its service covers them all)")
    check(o.get("off") == [] and o.get("offAsks") is False, "switched off, nothing is on the map and nothing is asked")
    check(o.get("onAgain") == ["storms"], "switched back on, it is built again at once")
    cover = o.get("cover") or {}
    check(all(cover.get(k) for k in ("rdu", "anchorage", "honolulu", "sanJuan", "guam", "seattle")),
          "it covers the lower 48, Alaska, Hawaii, Puerto Rico and Guam")
    check(not any(cover.get(k) for k in ("london", "tokyo", "sydney")) and o.get("noHome") is False,
          "and nowhere else")
    check(o.get("londonAsks") is False, "outside the US nothing is asked for")

# ---- the page sends it with the paint heartbeat ---------------------------------
painted = function("function reportPainted(")
check("fetch('/wake/alive' + stormReport()," in painted, "the paint heartbeat carries the storm layer's state (#145)")
refresh = function("function refreshStorms(")
check("performance.now() >= stormFallbackUntil" in refresh and "Math.floor(Date.now() / STORM_PERIOD_MS)" in refresh,
      "the fallback is timed on the page's own clock; the shared five-minute period stays on the wall clock")
check("stormFallbackUntil = performance.now() + STORM_FALLBACK_MS;" in function("function stormFallBack("),
      "and set on it")
check("stormFallbackUntil = Date.now()" not in script, "never on the wall clock")
check("transformRequest: stormCountRequest," in function("function createMap("),
      "each map counts NOAA's tile requests as they start (#145)")
check("stormAsked = 0;" in refresh and "stormLog.asked = stormAsked;" in function("function stormFallBack("),
      "counted from each build, and kept with the fallback")

# ---- wake-listener.py keeps it and logs each fallback and return --------------
import time as _time
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ["XDG_RUNTIME_DIR"] = str(tmp)
spec = importlib.util.spec_from_file_location("wake_listener", ROOT / "deploy" / "wake-listener.py")
wl = importlib.util.module_from_spec(spec)
spec.loader.exec_module(wl)
listener = (ROOT / "deploy" / "wake-listener.py").read_text()
check('_note_storm(self.path.split("?", 1)[1])' in listener
      and listener.index("_note_storm(self.path") > listener.index('if path == "/wake/alive":'),
      "the listener reads it from the paint heartbeat")
alive = listener[listener.index('if path == "/wake/alive":'):listener.index("if _take_reload_request():")]
check(re.search(r"try:\s*\n\s*_note_storm\(self\.path\.split\(\"\?\", 1\)\[1\]\)\s*\n\s*except Exception:", alive),
      "a fault in it can never keep the shm guard's reload from that beat")
check(wl.STORM_FILE == str(tmp / "stratoscan-storm.json"), "and keeps it in the runtime directory (memory, not the card)")


def note(q):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        wl._note_storm(q, str(tmp / "storm.json"))
    try:
        kept = json.loads((tmp / "storm.json").read_text())
    except (OSError, ValueError):
        kept = None
    return out.getvalue(), kept


log, kept = note("storm=noaa&falls=0&backs=0")
check(log == "" and kept == {"source": "noaa", "fallbacks": 0, "returns": 0}, "NOAA drawing: kept, nothing logged")
log, kept = note("storm=noaa&falls=0&backs=0")
check(log == "", "the same state again logs nothing")
mono0 = _time.monotonic()
log, kept = note("storm=iem&falls=1&backs=0&why=refused&at=1800000000&ago=30&err=http503&asked=3")
mono = kept.pop("last_fallback_mono", None)
check(kept == {"source": "iem", "fallbacks": 1, "returns": 0, "last_why": "refused",
               "last_fallback_at": 1800000000, "last_error": "http503", "last_asked": 3},
      "a fallback is kept with its reason, time, NOAA's last refusal and the NOAA tiles asked")
check(isinstance(mono, int) and mono0 - 31 <= mono <= _time.monotonic() - 29,
      "and its time on the monotonic clock, from the page's own age of it")
check(log.count("\n") == 1 and "refused (http503), 3 NOAA tiles asked" in log and "fallback 1" in log,
      "and logged once: " + log.strip())
log, kept = note("storm=iem&falls=1&backs=0&why=refused&at=1800000000&ago=95&err=http503&asked=3")
check(log == "" and kept["last_fallback_mono"] == mono, "not again on the next heartbeat, and its time stays as it was")
log, kept = note("storm=noaa&falls=1&backs=1&why=refused&at=1800000000&ago=99&err=http503&asked=3")
check("NOAA is back" in log and log.count("\n") == 1 and kept["returns"] == 1 and kept["last_fallback_mono"] == mono,
      "NOAA's return is logged once")
# the listener restarts: the page's fallback is not logged a second time
wl._storm = {}
log, kept = note("storm=noaa&falls=1&backs=1&why=refused&at=1800000000&ago=120&err=http503&asked=3")
check(log == "" and kept["fallbacks"] == 1 and isinstance(kept.get("last_fallback_mono"), int),
      "a listener restarted does not log the page's last fallback again, and still keeps its time")
log, _ = note("storm=noaa&falls=0&backs=0")
check(log == "", "a reloaded page, its counts back at nought, is neither a fallback nor a return")
log, kept = note("storm=iem&falls=1&backs=0&why=silent&at=1800000600&ago=1&err=&asked=0")
check("NOAA silent, 0 NOAA tiles asked" in log and "fallback 1" in log and kept["last_why"] == "silent"
      and kept["last_error"] == "" and kept["last_asked"] == 0,
      "its first fallback is logged as one, with none asked: " + log.strip())
# reloaded again, and the first beat seen already has one fallback, a new one
log, kept = note("storm=iem&falls=1&backs=0&why=refused&at=1800003000&ago=2&err=fetch&asked=5")
check("NOAA refused (fetch), 5 NOAA tiles asked" in log and kept["last_fallback_at"] == 1800003000,
      "a new page's fallback is logged even when the count is the old page's")
before = (tmp / "storm.json").read_text()
for junk in ("storm=elsewhere&falls=1&backs=0", "storm=iem&falls=x&backs=0", "storm=iem&backs=0", "",
             "storm=iem&falls=%C2%B2&backs=0"):
    log, _ = note(junk)
    check(log == "" and (tmp / "storm.json").read_text() == before, "a heartbeat that does not parse changes nothing: %r" % junk)
_, kept = note("storm=iem&falls=1&backs=0&why=silent&at=%C2%B2")
check(kept["fallbacks"] == 1 and kept["last_fallback_at"] is None, "a time that is not plain digits is kept as unknown")
log, kept = note("storm=iem&falls=2&backs=0&why=<b>&at=1800000900&err=$(reboot)&asked=x&ago=x")
check(kept["last_why"] == "?" and kept["last_error"] == "?" and kept["last_asked"] is None
      and kept["last_fallback_mono"] is None,
      "unknown reasons and refusals are kept as '?', counts and ages that do not parse as unknown, never as sent")
check("storm: NOAA failed (?) (?)" in log, "and an unknown reason reads as a failure: " + log.strip())
_, kept = note("storm=iem&falls=3&backs=0&why=refused&at=1800001900&err=http%D9%A5%D9%A0%D9%A3")
check(kept["last_error"] == "?", "a refusal with digits that are not plain ASCII is kept as '?'")

# ---- heartbeat.py reports it ----------------------------------------------------
run = tmp / "run-user"
(run / "1000").mkdir(parents=True)
os.environ["STRATOSCAN_USER_RUNTIME"] = str(run)
os.environ["STRATOSCAN_RELAY_STATE"] = str(tmp / "relay")
spec = importlib.util.spec_from_file_location("hb", ROOT / "deploy" / "heartbeat.py")
hb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hb)
check(hb.storm_state() is None, "no record from the page: no storm state in the report")
(run / "1000" / "stratoscan-storm.json").write_text(json.dumps(
    {"source": "iem", "fallbacks": 3, "returns": 2, "last_why": "silent",
     "last_fallback_at": int(_time.time()) - 600, "last_error": "fetch", "last_asked": 0}))
st = hb.storm_state()
check(st and st["source"] == "iem" and st["fallbacks"] == 3 and st["returns"] == 2 and st["last_why"] == "silent"
      and st["last_error"] == "fetch" and st["last_asked"] == 0 and 598 <= st["last_fallback_age_s"] <= 610,
      "the report says which source draws, its fallbacks and returns, the last one's reason, refusal and NOAA "
      "tiles asked, and how long ago")
check(hb.collect()["display"].get("storm") == st, "under display, beside the paint age")
# the wall clock stepped back six hours since: 'at' is in the future, the
# monotonic time the listener kept is not
(run / "1000" / "stratoscan-storm.json").write_text(json.dumps(
    {"source": "iem", "fallbacks": 1, "returns": 0, "last_why": "silent", "last_error": "",
     "last_fallback_at": int(_time.time()) + 6 * 3600, "last_fallback_mono": round(_time.monotonic()) - 900}))
check(898 <= hb.storm_state()["last_fallback_age_s"] <= 905,
      "with the wall clock stepped back, the age is read on the monotonic clock and stays right")
(run / "1000" / "stratoscan-storm.json").write_text(json.dumps({"source": "noaa", "fallbacks": 0, "returns": 0}))
check(hb.storm_state() == {"source": "noaa", "fallbacks": 0, "returns": 0}, "with no fallback, no reason or age")
limits = (ROOT / "relay" / "src" / "limits.js").read_text()
check(re.search(r"display: \{ painted_age_s: numv,\s*storm: \{ source: str\(8\), fallbacks: intv, returns: intv, "
                r"last_why: str\(16\), last_error: str\(16\), last_asked: intv, last_fallback_age_s: numv \} \}", limits),
      "the relay keeps those fields in the stored report")

print("storm radar checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
