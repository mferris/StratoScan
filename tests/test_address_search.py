#!/usr/bin/env python3
"""An address search that finds nothing, or fails, says so on the address
screen (#146, 2026-12-17).

On the round screen a full street address with an apartment number found
nothing, and the screen went back to the Device setup menu with one line
that was easy to miss. Now:

- setupd asks Nominatim once more without the apartment, unit or suite
  number when the full address finds nothing, and says it did (withoutUnit);
- a failure says which kind it was: timed out, no internet, or turned away;
- the screen stays on "Pick your address" with the message, "Search again"
  (opening with what was typed) and "...or enter coordinates".

The addresses here are made up (Example Street, Exampletown); the match
sits on the RDU fixture. Nothing asks the real geocoder. The screen's own code is run under node with a stand-in
device API and keyboard.

Run: python3 tests/test_address_search.py
"""
import importlib.util
import json
import pathlib
import shutil
import socket
import subprocess
import sys
import types
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what, flush=True)
    if not ok:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


d = load("setupd_addr", DEPLOY / "setupd.py")
FULL = "1 Example Street Apt 12, Exampletown"
SHORT = "1 Example Street, Exampletown"
HIT = {"label": "Example Street, Exampletown, United States",
       "lat": 35.8776, "lon": -78.7875, "country": "US"}

# ---- the unit number, taken off --------------------------------------------
STRIP = [
    (FULL, SHORT),
    ("1 Example Street Unit 3B, Exampletown", SHORT),
    ("1 Example Street Suite 200, Exampletown", SHORT),
    ("1 Example Street Ste. 200, Exampletown", SHORT),
    ("1 Example Street Ste 200, Exampletown", SHORT),
    ("1 Example Street #4, Exampletown", SHORT),
    ("1 Example Street, Apt #4, Exampletown", SHORT),
    ("1 Example Street apt. b, Exampletown", SHORT),
    ("1 Example Street Apartment 7C, Exampletown", SHORT),
    ("1 Example Street Unit B-2, Exampletown", SHORT),
    ("1 Example Street Bldg 3 Apt 12, Exampletown", SHORT),
    ("Apt 12, 1 Example Street, Exampletown", SHORT),
    ("Flat 3, 1 Example Street, Exampletown", SHORT),
    ("1 Example Street Apt 12", "1 Example Street"),
]
for q, want in STRIP:
    check(d.strip_unit(q) == want, "strip_unit(%r) -> %r (got %r)" % (q, want, d.strip_unit(q)))
KEEP = [
    SHORT,
    "100 Unity Rd, Exampletown",           # a street name, not a unit
    "100 Main St, Orlando FL 32801",       # Florida, not a floor
    "1 Rue Principale, Ste-Foy, QC",       # Sainte, not a suite
    "100 Suite Street, Exampletown",       # no number after the word
    # Words of the street itself, which a unit never comes before (#146 review):
    "100 Building A Rd, Exampletown",
    "5 Room A Dr, Exampletown",
    "123 Unit 4 Rd, Exampletown",
    "1 Hwy #54, Exampletown",              # a road's number, not a flat
    "1 Route #9, Exampletown",
    "Rue de la Ste 5",                     # no house number before it
    "Raleigh-Durham International Airport",
]
for q in KEEP:
    check(d.strip_unit(q) is None, "strip_unit(%r) leaves it alone" % q)
check(d.strip_unit("Apt 12") is None, "an address that was only a unit number is not asked again as nothing")

# ---- the retry ---------------------------------------------------------------
asked, slept = [], []
answers = {}
clock = [100.0]


def fake_nominatim(q, timeout):
    asked.append((q, timeout))
    a = answers.get(q, [])
    if isinstance(a, Exception):
        raise a
    clock[0] += 0.3
    return list(a)


d._nominatim = fake_nominatim
# setupd's own clock only, not the time module everyone shares.
d.time = types.SimpleNamespace(sleep=lambda s: slept.append(s), monotonic=lambda: clock[0])


def search(q, ans):
    asked.clear(); slept.clear(); answers.clear(); answers.update(ans)
    return d.geocode(q)


r = search(FULL, {SHORT: [HIT]})
check([a[0] for a in asked] == [FULL, SHORT], "a full address that finds nothing is asked once more without its unit")
check(r["results"] == [HIT] and r["withoutUnit"] == SHORT and r["query"] == FULL,
      "and the match comes back, marked as found without it")
check(len(slept) == 1 and 0.6 < slept[0] <= 1.0, "the second ask waits out Nominatim's one-a-second limit")
check(all(t <= d.GEOCODE_TIMEOUT_S for _, t in asked), "each ask has a limit")

r = search(FULL, {FULL: [HIT]})
check([a[0] for a in asked] == [FULL] and "withoutUnit" not in r, "one that finds its match is asked once")

r = search(SHORT, {})
check([a[0] for a in asked] == [SHORT] and r["results"] == [] and "withoutUnit" not in r,
      "one with no unit number is asked once, and nothing found is an empty list")

r = search(FULL, {})
check(len(asked) == 2 and r["results"] == [] and r["withoutUnit"] == SHORT,
      "both finding nothing says it was tried without the unit")

r = search(FULL, {SHORT: d.Err("geocode_timeout", "TimeoutError")})
check(r["results"] == [] and "withoutUnit" not in r and r["query"] == FULL,
      "a second ask that fails is still 'nothing found' (the first one answered), "
      "not said as tried without the unit")

try:
    search(FULL, {FULL: d.Err("geocode_unreachable", "URLError")})
    check(False, "a first ask that fails is said as a failure")
except d.Err as e:
    check(e.code == "geocode_unreachable" and len(asked) == 1, "a first ask that fails is said as a failure, not retried")


def slow_nominatim(q, timeout):
    asked.append((q, timeout))
    clock[0] += 23.0                           # weak WiFi: the answer took 23 s
    return []


d._nominatim = slow_nominatim
asked.clear()
r = d.geocode(FULL)
check(len(asked) == 1 and r["results"] == [],
      "with too little of the 25 s left, no second ask (setup-server waits 30 s in all)")
d._nominatim = fake_nominatim

# ---- which way it failed ----------------------------------------------------
d2 = load("setupd_addr2", DEPLOY / "setupd.py")
FAILS = [
    (urllib.error.URLError(socket.timeout("timed out")), "geocode_timeout"),
    (TimeoutError("timed out"), "geocode_timeout"),
    (urllib.error.URLError(socket.gaierror(-3, "Temporary failure in name resolution")), "geocode_unreachable"),
    (ConnectionRefusedError(), "geocode_unreachable"),
    (urllib.error.HTTPError("https://nominatim.openstreetmap.org/search", 429, "Too Many Requests", {}, None),
     "geocode_refused"),
]
real_urlopen = urllib.request.urlopen
for exc, code in FAILS:
    def boom(*a, _e=exc, **k):
        raise _e
    urllib.request.urlopen = boom           # _nominatim imports it when called
    got, detail = None, ""
    try:
        d2._nominatim(SHORT, 5)
    except d2.Err as e:
        got, detail = e.code, e.detail
    finally:
        urllib.request.urlopen = real_urlopen
    check(got == code and "Example" not in detail, "%s is %s, and its detail holds no address" % (type(exc).__name__, code))

ss = load("setup_server_addr", DEPLOY / "setup-server.py")
for code in ("geocode_timeout", "geocode_unreachable", "geocode_refused"):
    check("coordinates" in ss.FRIENDLY.get(code, ""), "%s has words, with coordinates as the way forward" % code)

# Never logged: nothing in the lookup prints or logs, the query included.
src = (DEPLOY / "setupd.py").read_text()
lookup = src.split("UNIT_RE = re.compile", 1)[1].split("# ---- Over-the-air updates", 1)[0]
check("print(" not in lookup and "log(" not in lookup and "journal" not in lookup,
      "the address lookup and its retry log nothing")

# ---- the screen --------------------------------------------------------------
html = (ROOT / "index.html").read_text()


def between(start, end):
    return html.split(start, 1)[1].split(end, 1)[0]


render_block = "function renderDeviceSetup()" + between("function renderDeviceSetup()", "\nlet fleetState")
credit_block = "function creditHtml(" + between("function creditHtml(", "\n}\n") + "\n}\n"
tap_block = "//" + between("// What a location change answers (#107", "\n// The logo markup")

PRELUDE = r"""
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]); }
let IS_KIOSK = true;
const settingsPanelEl = { classList: { contains: () => true }, scrollTop: 0 };
let settingsSection = 'device';
let deviceView = null, deviceStatus = null, deviceMsg = '', deviceBusy = false, deviceShowsNet = false;
let wifiNets = [], airportRows = [], tzRows = [], tzCurrent = '', addrRows = [], rebootPending = false;
let otaState = null, fleetState = null, radarName = '', locationOffer = null;
let AIRPORT = { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 };
const DEVICE_API_SLOW_MS = 200000;
function otaRow() { return ''; } function radiosRows() { return ''; } function healthRow() { return ''; } function deviceNetLine() { return ''; }
function pendingLocationOffer() { return null; } function setLocationOffer() {} function airportOfferFrom() { return null; }
let panelHtml = '';
function renderSettingsPanel() { panelHtml = renderDeviceSetup(); }
const calls = [];
let answer = null;
async function deviceApi(path, opts = {}) {
  calls.push(path);
  if (answer instanceof Error) throw answer;
  return answer;
}
function failure(code, message) { const e = new Error(message); e.code = code; return e; }
async function loadDeviceStatus() {} async function loadAirportConfig() {} function loadApproachPoints() {}
const keys = [], opened = [], labels = [];
async function openKeyboard(label, initial) { opened.push(initial); labels.push(label); return keys.shift(); }
function row(dataset) { return { dataset }; }
const rowsOf = h => [...h.matchAll(/data-(addr|act)="([^"]+)"/g)].map(m => m[1] + ':' + m[2]);
const msgOf = h => (h.match(/data-addrmsg style="[^"]*color:([^"]+)">([^<]*)</) || []).slice(1);
"""


def run(scenario):
    js = (PRELUDE + credit_block + render_block + tap_block
          + "\nconst out = {};\n(async () => {\n" + scenario + "\nconsole.log(JSON.stringify(out));\n})().catch(e => { console.error(e); });\n")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        print(r.stderr[-1500:])
        return {}


if not shutil.which("node"):
    print("skip screen checks (no node)")
else:
    SNAP = "out.view = deviceView; out.rows = rowsOf(panelHtml); out.msg = msgOf(panelHtml); out.calls = calls.slice(); out.html = panelHtml;"

    # nothing found, even without the apartment number
    o = run(("""
keys.push('  FULL  ');
answer = { results: [], query: 'FULL', withoutUnit: 'SHORT' };
await handleDeviceTap(row({ act: 'set-address' }));
""" + SNAP + """
keys.push(null);
await handleDeviceTap(row({ act: 'addr-again' }));
out.opened = opened;
""").replace("FULL", FULL).replace("SHORT", SHORT))
    check(o.get("view") == "address", "nothing found stays on the address screen, not the menu")
    check(o.get("msg", [None, ""])[0] == "#e3b341" and "even without the apartment or unit number" in o.get("msg", ["", ""])[1]
          and "enter coordinates" in o.get("msg", ["", ""])[1],
          "and says so in amber: nothing found, even without the unit, try street and town or coordinates")
    check(o.get("rows") == ["act:addr-again", "act:set-location"] and "or enter coordinates" in o.get("html", ""),
          "with Search again and ...or enter coordinates")
    check("Nothing found.</div>" not in o.get("html", ""), "and not a second, bare 'Nothing found.'")
    check(o.get("calls") == ["/onboard/geocode?q=" + FULL.replace(" ", "%20").replace(",", "%2C")],
          "the typed text is searched, trimmed")
    check(o.get("opened") == ["", FULL], "Search again opens the keyboard with what was typed")

    # who the address goes to, said before it is typed and on the answer (2026-12-28)
    o = run(("keys.push('SHORT'); answer = { results: [HIT] };\nawait handleDeviceTap(row({ act: 'set-address' }));\n" + SNAP
             + "out.labels = labels; IS_KIOSK = false; out.browser = renderDeviceSetup();")
            .replace("SHORT", SHORT).replace("HIT", json.dumps(HIT)))
    check("OpenStreetMap" in (o.get("labels") or [""])[0], "the keyboard says the address is sent to OpenStreetMap")
    check("Your address goes to OpenStreetMap. © OpenStreetMap contributors</div>" in o.get("html", ""),
          "the address screen says so too, with their credit, as plain text on the panel")
    check('<a href="https://www.openstreetmap.org/copyright"' in o.get("browser", ""), "and as a link in a browser")

    # nothing found, no unit number to take off
    o = run("keys.push('SHORT'); answer = { results: [], query: 'SHORT' };\nawait handleDeviceTap(row({ act: 'set-address' }));\n".replace("SHORT", SHORT) + SNAP)
    check(o.get("view") == "address" and "with no apartment or unit number" in o.get("msg", ["", ""])[1],
          "nothing found says to try the street and town without an apartment number")

    # failures, each said for what it was
    for code, words, what in (
        ("timeout", "timed out", "the screen's own 40 s limit"),
        ("geocode_timeout", "timed out", "a lookup that ran out of time"),
        ("geocode_unreachable", "No internet", "no internet"),
        ("geocode_refused", "turned the search away", "a lookup turned away"),
    ):
        msg = ss.FRIENDLY["geocode_refused"] if code == "geocode_refused" else "x"
        o = run(("keys.push('FULL'); answer = failure('CODE', 'MSG');\nawait handleDeviceTap(row({ act: 'set-address' }));\n" + SNAP)
                .replace("FULL", FULL).replace("CODE", code).replace("MSG", msg))
        check(o.get("view") == "address" and words in o.get("msg", ["", ""])[1]
              and "coordinates" in o.get("msg", ["", ""])[1] and o.get("rows") == ["act:addr-again", "act:set-location"],
              "%s: stays on the address screen and says %r, with both ways forward" % (what, words))
        if code == "geocode_refused":
            said = o.get("msg", ["", ""])[1]
            check(said == ss.FRIENDLY["geocode_refused"] and said.count("coordinates") == 1,
                  "a lookup turned away shows the radar's words once, not wrapped in a second 'try again'")

    # a code with no words of its own keeps the general wording
    o = run(("keys.push('FULL'); answer = failure('failed', 'Address lookup failed.');\n"
             "await handleDeviceTap(row({ act: 'set-address' }));\n" + SNAP).replace("FULL", FULL))
    check(o.get("msg", ["", ""])[1].startswith("The address lookup did not work (Address lookup failed.)"),
          "a failure with no words of its own is said in the general form")

    # too short to search: said, not silently dropped
    o = run("keys.push('ab');\nawait handleDeviceTap(row({ act: 'set-address' }));\n" + SNAP)
    check(o.get("view") == "address" and o.get("calls") == [] and "three characters" in o.get("msg", ["", ""])[1],
          "two letters are not searched, and the screen says why")

    # cancelled: nothing changes
    o = run("keys.push(null);\nawait handleDeviceTap(row({ act: 'set-address' }));\n" + SNAP)
    check(o.get("view") is None and o.get("calls") == [], "a cancelled keyboard searches nothing")

    # found, after the retry: the rows, and a plain note that it is the building
    o = run(("""
keys.push('FULL'); answer = { results: [HIT], query: 'FULL', withoutUnit: 'SHORT' };
await handleDeviceTap(row({ act: 'set-address' }));
""" + SNAP + """
answer = { result: { lat: 35.8776, lon: -78.7875 } };
await handleDeviceTap(row({ addr: '0' }));
out.after = deviceView; out.afterMsg = deviceMsg;
keys.push(null); await handleDeviceTap(row({ act: 'addr-again' }));
out.opened = opened;
""").replace("FULL", FULL).replace("SHORT", SHORT).replace("HIT", json.dumps(HIT)))
    check(o.get("rows") == ["addr:0", "act:addr-again", "act:set-location"],
          "matches are listed, with Search again and coordinates below them")
    check(o.get("msg", [""])[0] == "var(--text)" and "without the apartment or unit number" in o.get("msg", ["", ""])[1],
          "a match found without the unit says so, in plain text")
    check(o.get("after") is None and o.get("afterMsg") == "Location set to 35.8776, -78.7875.",
          "picking it sets the location and returns to Device setup")
    check(o.get("opened") == ["", ""], "and the typed address is forgotten once a result is picked")

    # the address view opens at its top, so the message there is seen
    o = run(("settingsPanelEl.scrollTop = 900; keys.push('FULL'); answer = { results: [], query: 'FULL' };\n"
             "await handleDeviceTap(row({ act: 'set-address' }));\nout.top = settingsPanelEl.scrollTop;\n").replace("FULL", FULL))
    check(o.get("top") == 0, "the address view opens scrolled to its top")

# The typed address is dropped when the address view or Settings is left too.
back = html.split("if (e.target.closest('.sp-back'))", 1)[1].split("return;", 1)[0]
check("addrQuery = ''" in back, "backing out of the address view forgets the typed address")
show = html.split("function showSettingsPanel()", 1)[1].split("\n}", 1)[0]
check("addrQuery = ''" in show, "opening Settings starts with no typed address")
after = html.split("async function afterLocationChange(r)", 1)[1].split("\n}", 1)[0]
check("addrQuery = ''" in after, "setting the location any way, coordinates included, forgets it")

# The setup page says a match found only without the unit is the building.
ui = (DEPLOY / "setup-ui.html").read_text()
check("r.withoutUnit ?" in ui and "so this is the building" in ui,
      "the setup page says when a match was found without the unit number")

print("all address search checks passed" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
