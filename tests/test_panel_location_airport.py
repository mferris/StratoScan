#!/usr/bin/env python3
"""The panel's settings after a location change: the home airport is asked
about, never switched silently (#107), and the address a location was picked
from shows beside its coordinates in the settings only (#108), 2026-12-04.

Past 75 nm the panel asks whether to switch to the nearest airport, with the
next two as alternatives and "Keep" as the other answer; under it the airport
stays and the three nearest are one tap each; with none set, the radar's own
pick is reported. The question survives the reload that follows a move
(#105): while it is on screen the reload waits, and it is carried across one
that comes anyway.

The page's own code is run under node with a stand-in device API, clock,
storage and panel, so this tests what the page does.

Run: python3 tests/test_panel_location_airport.py
"""
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def between(start, end):
    return html.split(start, 1)[1].split(end, 1)[0]


# The wiring, in the page
fmt = between("function formatLoc() {", "\n}\n")
render_src = between("function renderDeviceSetup()", "\nlet fleetState")
check("address" not in fmt and "deviceStatus" not in fmt,
      "the map's top line (formatLoc) never shows the address")
check("if (ON_DEVICE && restoreLocationOffer() && locationOffer.open)" in html,
      "a carried question comes back only on the radar's own screen")
check("function deviceApi(" in html and "if (!ON_DEVICE) throw new Error('Only on the radar itself.');" in html,
      "every device call, and so every question and address, is the radar's own screen only")
check("window.addEventListener('pagehide', carryLocationOffer);" in html and "reloadHold = locationQuestionShown;" in html,
      "the question is carried across any reload, and holds one while on screen")
back = between("if (e.target.closest('.sp-back')) {", "renderSettingsPanel();")
check("if (deviceView === 'locationOffer') dropLocationOffer();" in back,
      "backing out of the question keeps the airport and closes the question")
check("if (!deviceView && locationOffer) deviceView = 'locationOffer';" in render_src,
      "an unanswered question comes back first when Device setup is opened")
check(html.count("localStorage.setItem(LOCATION_OFFER_KEY") == 0,
      "the question is kept for the session only, never in localStorage")

reload_block = "//" + between("// ---- A reload waits for a quiet moment", "const spokenBuffers")
question_block = "//" + between("// ---- The home airport after a location change", "// ---- end of the airport question")
credit_block = "const IS_KIOSK = true;\nfunction creditHtml(" + between("function creditHtml(", "\n}\n") + "\n}\n"
render_block = "function renderDeviceSetup()" + between("function renderDeviceSetup()", "\nlet fleetState")
tap_block = "//" + between("// What a location change answers (#107", "\n// The logo markup")

PRELUDE = r"""
let now = 1000; const timers = [];
const performance = { now: () => now };
let wall = 1_800_000_000_000;
const Date = { now: () => wall };
function setTimeout(fn, ms) { timers.push({ at: now + ms, fn }); }
async function advance(ms) { const end = now + ms; for (;;) { timers.sort((a, b) => a.at - b.at); const t = timers[0]; if (!t || t.at > end) break; timers.shift(); now = t.at; t.fn(); await null; } now = end; }
let reloads = 0; const location = { reload: () => { reloads++; } };
const store = new Map(STORE_INIT);
const sessionStorage = { getItem: k => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) };
const listeners = {}; const window = { addEventListener: (e, f) => { listeners[e] = f; } };
const planes = new Map();
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]); }
const panelClasses = new Set(['show']);
const settingsPanelEl = { classList: { contains: c => panelClasses.has(c) } };
let settingsSection = 'device';
let deviceView = null, deviceStatus = null, deviceMsg = '', deviceBusy = false, deviceShowsNet = false;
let wifiNets = [], airportRows = [], tzRows = [], tzCurrent = '', addrRows = [], rebootPending = false;
let otaState = null, fleetState = null, radarName = '';
let AIRPORT = { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 };
const DEVICE_API_SLOW_MS = 200000;
function otaRow() { return ''; } function radiosRows() { return ''; } function healthRow() { return ''; } function deviceNetLine() { return ''; }
let panelHtml = '';
function renderSettingsPanel() { panelHtml = renderDeviceSetup(); }
const calls = [];
let answers = {};
let serverAirport = { code: 'RDU' };
let serverLocation = null;
async function deviceApi(path, opts = {}) {
  const body = opts.body ? JSON.parse(opts.body) : null;
  calls.push({ path, method: opts.method || 'GET', body });
  if (path === '/onboard/airport') { serverAirport = { code: body.code }; return { result: { code: body.code } }; }
  const a = answers[path];
  if (a instanceof Error) throw a;
  return a;
}
let configLoads = 0, approachLoads = 0, statusLoads = 0;
async function loadAirportConfig() { configLoads++; AIRPORT = { ...AIRPORT, code: serverAirport.code }; }
function loadApproachPoints() { approachLoads++; }
async function loadDeviceStatus() { statusLoads++; deviceStatus = { airport: serverAirport, location: serverLocation }; }
const keys = [];
async function openKeyboard() { return keys.shift(); }
function row(dataset) { return { dataset }; }
const rowsOf = h => [...h.matchAll(/data-(airport|act)="([^"]+)"/g)].map(m => m[1] + ':' + m[2]);
"""

near = lambda code, name, d: {"code": code, "icao": "K" + code, "name": name, "city": "Exampletown",
                              "state": "NC", "country": "US", "lat": 35.8776, "lon": -78.7875,
                              "elevFt": 400, "size": "large", "distanceNm": d}


def answer(nearest, home, stale, auto=None, address=None):
    return {"result": {"lat": 35.8776 + 2.0, "lon": -78.7875, "address": address,
                       "readsbRestarted": True, "offlineMap": False},
            "nearestAirports": nearest, "homeAirport": home, "airportStale": stale, "airport": auto}


STALE = answer([near("AAA", "Alpha Regional", 3.2), near("BBB", "Bravo Field", 18.4), near("CCC", "Charlie County", 31)],
               near("RDU", "Raleigh-Durham International Airport", 121.7), True,
               address="1 Example Street, Exampletown")
KEPT = answer([near("RDU", "Raleigh-Durham International Airport", 0.1), near("BBB", "Bravo Field", 18.4),
               near("CCC", "Charlie County", 31)], near("RDU", "Raleigh-Durham International Airport", 0.1), False)
PICKED = answer([near("RDU", "Raleigh-Durham International Airport", 0.1), near("BBB", "Bravo Field", 18.4),
                 near("CCC", "Charlie County", 31)], near("RDU", "Raleigh-Durham International Airport", 0.1), False,
                auto={"code": "RDU", "lat": 35.8776, "lon": -78.7875, "elevFt": 435, "atcMount": "", "country": "US"})
# moved far from everything: the home airport is itself the nearest there is
LONELY = answer([near("RDU", "Raleigh-Durham International Airport", 140), near("BBB", "Bravo Field", 160),
                 near("CCC", "Charlie County", 170)], near("RDU", "Raleigh-Durham International Airport", 140), True)


def run(scenario, store_init="[]"):
    js = (PRELUDE.replace("STORE_INIT", store_init) + reload_block + question_block + credit_block + render_block + tap_block
          + "\nconst out = {};\n(async () => {\n" + scenario + "\nconsole.log(JSON.stringify(out));\n})().catch(e => { console.error(e); });\n")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        print(r.stderr[-1500:])
        return {}


if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    S = json.dumps(STALE)

    # (a) an address result, 120 nm from the home airport: the label goes with
    # it, and the panel asks rather than switching
    o = run(r"""
answers['/onboard/location'] = ANSWER;
serverLocation = { lat: 35.8776 + 2.0, lon: -78.7875, address: '1 Example Street, Exampletown' };
addrRows = [{ label: '1 Example Street, Exampletown', lat: 35.8776 + 2.0, lon: -78.7875, country: 'US' }];
deviceView = 'address';
await handleDeviceTap(row({ addr: '0' }));
out.sent = calls.find(c => c.path === '/onboard/location').body;
out.switched = calls.some(c => c.path === '/onboard/airport');
out.view = deviceView; out.html = panelHtml; out.rows = rowsOf(panelHtml);
out.stored = store.get(LOCATION_OFFER_KEY) || '';
// while it is on screen, a reload for the move waits...
reloadWhenQuiet(); await advance(4 * 60 * 1000);
out.reloadsWhileAsking = reloads;
// ...and the answer goes through the airport list's own path
await handleDeviceTap(row({ airport: 'AAA' }));
out.airportPost = calls.filter(c => c.path === '/onboard/airport').map(c => c.body);
out.loads = [configLoads, approachLoads];
out.afterView = deviceView; out.afterMsg = deviceMsg; out.afterStored = store.has(LOCATION_OFFER_KEY);
out.afterHtml = panelHtml;
await advance(600);
out.reloadsAfterAnswer = reloads;
""".replace("ANSWER", S))
    check(o.get("sent") == {"lat": 35.8776 + 2.0, "lon": -78.7875, "address": "1 Example Street, Exampletown"},
          "a location picked from an address sends the result's label as the address")
    check(o.get("switched") is False, "a home airport 120 nm away is not switched on its own")
    h = o.get("html", "")
    check(o.get("view") == "locationOffer" and "Your home airport <b>RDU</b> is 122 nm away." in h
          and "Switch to <b>AAA</b> Alpha Regional (3.2 nm)?" in h,
          "the panel asks: the home airport and its distance, and the nearest with its distance")
    check(o.get("rows") == ["airport:AAA", "airport:BBB", "airport:CCC", "act:offer-keep"] and "Keep RDU" in h,
          "with the next two nearest as alternatives, and Keep RDU")
    check("Example Street" not in o.get("stored", "x") and '"RDU"' in o.get("stored", ""),
          "the question is kept for a reload, with airports only, never the address")
    check(o.get("reloadsWhileAsking") == 0, "a reload for the move waits while the question is on screen")
    check(o.get("airportPost") == [{"code": "AAA"}] and o.get("loads") == [1, 1],
          "a choice posts /onboard/airport and reloads the airport and heatmap, as the airport list does")
    check(o.get("afterView") is None and o.get("afterMsg") == "Home airport set to AAA." and o.get("afterStored") is False,
          "and closes the question, back on Device setup")
    check("1 Example Street, Exampletown<br>%.4f, -78.7875" % (35.8776 + 2.0) in o.get("afterHtml", ""),
          "whose Location row shows the address, then the coordinates")
    check(o.get("reloadsAfterAnswer") == 1, "once answered, the waiting reload goes")

    # (b) typed numbers, under 75 nm: no address, the airport kept, three nearest offered
    o = run(r"""
answers['/onboard/location'] = ANSWER;
serverLocation = { lat: 35.8776, lon: -78.7875, address: null };
keys.push('35.8776', '-78.7875');
await handleDeviceTap(row({ act: 'set-location' }));
out.sent = calls.find(c => c.path === '/onboard/location').body;
out.html = panelHtml; out.rows = rowsOf(panelHtml);
await handleDeviceTap(row({ act: 'offer-keep' }));
out.view = deviceView; out.msg = deviceMsg; out.stored = store.has(LOCATION_OFFER_KEY);
out.switched = calls.some(c => c.path === '/onboard/airport');
out.menu = panelHtml;
""".replace("ANSWER", json.dumps(KEPT)))
    check(o.get("sent") == {"lat": 35.8776, "lon": -78.7875}, "typed coordinates send no address, so the old one is cleared")
    check("Your home airport stays <b>RDU</b>, 0.1 nm away." in o.get("html", "")
          and o.get("rows") == ["airport:BBB", "airport:CCC", "act:offer-keep"],
          "under 75 nm the airport stays, the nearest offered one tap each, the current one as Keep")
    check(o.get("view") is None and o.get("msg") == "Home airport stays RDU." and o.get("stored") is False
          and o.get("switched") is False, "Keep closes the question and changes nothing")
    m = o.get("menu", "")
    check('data-locnow>35.8776, -78.7875</div>' in m, "with no address, the Location row shows the coordinates only")

    # (c) no airport set: the radar's own pick is reported, and loaded
    o = run(r"""
answers['/onboard/location'] = ANSWER;
keys.push('35.8776', '-78.7875');
await handleDeviceTap(row({ act: 'set-location' }));
out.html = panelHtml; out.loads = [configLoads, approachLoads]; out.switched = calls.some(c => c.path === '/onboard/airport');
""".replace("ANSWER", json.dumps(PICKED)))
    check("No home airport was set, so the nearest, <b>RDU</b> Raleigh-Durham International Airport (0.1 nm), was chosen." in o.get("html", ""),
          "with no airport set, the panel says the nearest was chosen")
    check(o.get("loads") == [1, 1] and o.get("switched") is False,
          "and loads it at once, with nothing posted by the panel itself")

    # (d) far from everything, the home airport the nearest there is: nothing to ask
    o = run(r"""
answers['/onboard/location'] = ANSWER;
keys.push('35.8776', '-78.7875');
await handleDeviceTap(row({ act: 'set-location' }));
out.html = panelHtml;
""".replace("ANSWER", json.dumps(LONELY)))
    check("Switch to" not in o.get("html", "x") and "stays <b>RDU</b>" in o.get("html", ""),
          "when the home airport is itself the nearest, it is not offered as a switch")

    # (e) a failed change leaves no question behind
    o = run(r"""
answers['/onboard/location'] = new Error('That address could not be kept. Pick it again, or enter coordinates.');
addrRows = [{ label: '1 Example Street, Exampletown', lat: 35.8776, lon: -78.7875 }];
deviceView = 'address';
await handleDeviceTap(row({ addr: '0' }));
out.view = deviceView; out.msg = deviceMsg; out.offer = locationOffer;
""")
    check(o.get("view") == "address" and o.get("offer") is None and "could not be kept" in o.get("msg", ""),
          "a refused change shows its message and asks nothing")

    # (f) the Location row: address escaped, above the coordinates
    o = run(r"""
deviceStatus = { airport: { code: 'RDU' }, location: { lat: 35.8776, lon: -78.7875, address: '1 <b>Example</b> Street' } };
out.html = renderDeviceSetup();
""")
    check("data-locnow>1 &lt;b&gt;Example&lt;/b&gt; Street<br>35.8776, -78.7875</div>" in o.get("html", ""),
          "the stored address is shown escaped, above the coordinates")

    # (g) a reload that comes anyway (the hold has a limit) carries the question
    o = run(r"""
answers['/onboard/location'] = ANSWER;
keys.push('35.8776', '-78.7875');
await handleDeviceTap(row({ act: 'set-location' }));
reloadWhenQuiet(); await advance(RELOAD_HOLD_MAX_MS + 1000);
out.reloads = reloads;
listeners.pagehide();
out.carried = JSON.parse(store.get(LOCATION_OFFER_KEY));
""".replace("ANSWER", S))
    check(o.get("reloads") == 1, "the hold lasts at most five minutes")
    c = o.get("carried") or {}
    check(c.get("open") is True and c.get("stale") is True and [a["code"] for a in c.get("nearest", [])] == ["AAA", "BBB", "CCC"],
          "the question goes across the reload, marked as on screen")

    carried = json.dumps(json.dumps([["stratoscan_location_offer_v1", json.dumps(c)]]))
    o = run(r"""
wall += 60 * 1000;
out.restored = restoreLocationOffer() !== null; out.open = locationOffer && locationOffer.open;
settingsSection = 'device'; deviceView = 'locationOffer'; deviceStatus = { airport: { code: 'RDU' } };
out.html = renderDeviceSetup();
// changed from the setup page meanwhile: the question no longer applies
deviceStatus = { airport: { code: 'BBB' } };
out.htmlChanged = renderDeviceSetup(); out.viewChanged = deviceView; out.left = store.has(LOCATION_OFFER_KEY);
""", store_init="JSON.parse(%s)" % carried)
    check(o.get("restored") is True and o.get("open") is True and "Switch to <b>AAA</b>" in o.get("html", ""),
          "the reloaded page asks the same question")
    check(o.get("viewChanged") is None and "Switch to" not in o.get("htmlChanged", "x") and o.get("left") is False,
          "unless the airport was changed some other way meanwhile")
    o = run(r"""
wall += 16 * 60 * 1000;
out.restored = restoreLocationOffer(); out.left = store.has(LOCATION_OFFER_KEY);
""", store_init="JSON.parse(%s)" % carried)
    check(o.get("restored") is None and o.get("left") is False, "a question a quarter of an hour old is dropped")

    # (h) a closed panel holds nothing, but keeps the question for next time
    o = run(r"""
answers['/onboard/location'] = ANSWER;
keys.push('35.8776', '-78.7875');
await handleDeviceTap(row({ act: 'set-location' }));
panelClasses.delete('show');
reloadWhenQuiet();
out.reloads = reloads;
listeners.pagehide();
out.open = JSON.parse(store.get(LOCATION_OFFER_KEY)).open;
// Device setup opened again later (enterDeviceSetup starts on the menu)
deviceView = null; renderSettingsPanel();
out.again = deviceView; out.againHtml = panelHtml;
""".replace("ANSWER", S))
    check(o.get("reloads") == 1 and o.get("open") is False,
          "with the panel closed the reload goes at once, and the question waits, unopened, for Device setup")
    check(o.get("again") == "locationOffer" and "Switch to <b>AAA</b>" in o.get("againHtml", ""),
          "where it is the first thing shown")

# An airport chosen on the setup page or in the app after a move reaches the
# running page within a minute (#107): config.json is read on the location
# re-check's beat, and a new code loads the airport and its emptied heatmap.
check("setInterval(recheckAirport, HOME_RECHECK_MS);" in html,
      "the airport is read again on the location re-check's minute")
recheck_block = "//" + between("// An airport chosen elsewhere after a move", "// ---- end of the location re-check")
if shutil.which("node"):
    js = """
let AIRPORT = { code: 'RDU' };
let served = null, loads = [], heatmaps = 0, drained = 0;
const LOCAL_TIMEOUT_MS = 1000, timeLimit = () => undefined;
const drain = () => { drained++; };
async function fetch(url) {
  if (served === 'down') throw new Error('down');
  if (served === 404) return { ok: false };
  return { ok: true, json: async () => served };
}
async function loadAirportConfig() { loads.push(served.airport.code); AIRPORT = { code: served.airport.code }; }
function loadApproachPoints() { heatmaps++; }
""" + recheck_block + """
(async () => {
  const out = {};
  served = { airport: { code: 'RDU' } }; await recheckAirport();
  out.same = [loads.length, heatmaps];
  served = { airport: { code: 'CLT' } }; await recheckAirport();
  out.changed = [loads.join(), heatmaps, AIRPORT.code];
  served = 404; await recheckAirport();
  served = 'down'; await recheckAirport();
  served = {}; await recheckAirport();
  out.bad = [loads.length, heatmaps, AIRPORT.code, drained];
  console.log(JSON.stringify(out));
})();
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        o = {}
        print(r.stderr[:400])
    check(o.get("same") == [0, 0], "the same airport changes nothing")
    check(o.get("changed") == ["CLT", 1, "CLT"], "a new one is loaded, with its heatmap")
    check(o.get("bad") == [1, 1, "CLT", 1], "a refusal, a failure or no airport changes nothing")

print("panel location airport checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
