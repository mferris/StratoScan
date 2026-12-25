#!/usr/bin/env python3
"""A location from the owner's phone says so in the settings (#109,
2026-12-04).

The location POST, on the setup page's and the app's path
(/setup/api/location) and the panel's (/onboard/location), takes an optional
"source". Only "phone" is accepted: anything else is refused with
bad_source, and an address with it with address_and_source, and nothing
changes. setupd keeps it as it keeps a #108 address, in the same root-only
file, and drops it by the same rules: coordinates without it, an address, a
reset. The owner's reads (/setup/api/status, GET /onboard) carry it as
location.source, "phone" or null, beside location.address, and the panel's
gear Location row says "From this phone's location" where an address would
be. Like the address it never reaches anything public or anything sent off
the radar.

Run against the real pieces, as tests/test_location_airport_address.py is:
setupd's verb server on a unix socket in a scratch directory, and
setup-server's two listeners in front of it, over HTTP.

Run: python3 tests/test_location_from_phone.py
"""
import http.client
import importlib.util
import io
import json
import os
import pathlib
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import traceback

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
fails = 0
out = sys.stdout


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what, file=out, flush=True)
    if not ok:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# Test positions: the RDU fixture, and offsets from it.
LAT, LON = 35.8776, -78.7875
ADDRESS = "1 Example Street, Exampletown"
OTHER_ADDRESS = "2 Example Road, Exampleville"

# ---- the scratch radar -------------------------------------------------------
tmp = pathlib.Path(tempfile.mkdtemp(prefix="sc-src-"))
private, state, run_dir, www = (tmp / n for n in ("private", "state", "run", "www"))
for p in (private, state, run_dir, www):
    p.mkdir()
private.chmod(0o700)
readsb = tmp / "readsb"
PRISTINE = 'RECEIVER_OPTIONS="--device-type rtlsdr"\nDECODER_OPTIONS="--max-range 450"\n'
readsb.write_text(PRISTINE)

logs = []                                    # every line either tier prints
d = load("setupd_src", DEPLOY / "setupd.py")
d.print = lambda *a, **k: logs.append(" ".join(map(str, a)))
d.PRIVATE_DIR = str(private)
d.ERASE_MARK = str(private / "erase-pending.json")
d.start_screen = lambda: None
d.LOCATION_ADDRESS = str(private / "location-address.json")
d.HOTSPOT_PSK = str(private / "hotspot-psk")
d.READSB_ORIG = str(private / "readsb.default.orig")
d.READSB_BACKUP = str(private / "readsb.fr-backup")
d.READSB_DEFAULT = str(readsb)
d.CONFIG_JSON = str(www / "config.json")
d.AIRPORTS_JSON = str(DEPLOY / "airports.json")
d.STATE_DIR = str(state)
d.PENDING = str(state / "pending.json")
d.RUN_DIR = str(run_dir)
d.LOCK = str(run_dir / "setupd.lock")
d.OFFLINE_MAP_DIR = str(www / "offline-map")
d.APPROACH_FILES = (str(tmp / "approaches.json"),)
for name in ("HEARTBEAT", "EVENTS", "PAIRING", "FEEDING", "OFFLINE_MAP"):
    setattr(d, name, str(tmp / "absent.py"))
d.restart_readsb_or_rollback = lambda previous: True
d.start_offline_map_build = lambda lat, lon: False


class Ran:
    returncode, stdout, stderr = 0, b"", b""


d.run = lambda argv, **k: Ran()
os.chown = lambda *a, **k: None              # not root here

sock = str(tmp / "s.sock")
setupd_srv = d.Server(sock, d.Handler)
threading.Thread(target=setupd_srv.serve_forever, daemon=True).start()

ss = load("ss_src", DEPLOY / "setup-server.py")
ss.print = lambda *a, **k: logs.append(" ".join(map(str, a)))
ss.SOCK_PATH = sock
ss.STATE_DIR = str(state)
ss.STATE_FILE = str(state / "setup.json")
ss.CLAIM_FILE = str(run_dir / "claim-code")
ss.AIRPORTS_JSON = str(DEPLOY / "airports.json")
ss.READSB_DEFAULT = str(readsb)
ss.CONFIG_JSON = str(www / "config.json")
KIOSK = 1000
ss.peer_uid = lambda peer, local, tables=None: KIOSK
ss.kiosk_uid = lambda: KIOSK
ss._onboard_probe = lambda: ({"ok": False}, None, None)
ss._probe_cached = lambda: ({"ok": False}, None, None)
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.tls_fingerprint = lambda: None
ss.unit_id = lambda: "unit"
ss.save_state({"schema": 1, "claimed": True, "password": ss.hash_password("correct horse")})

setup_srv = ss.Server(("127.0.0.1", 0), ss.Handler)
onboard_srv = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
for s in (setup_srv, onboard_srv):
    threading.Thread(target=s.serve_forever, daemon=True).start()
TOKEN = ss.new_session()

# http.server's own complaints, if any, are checked with the log lines; a
# crash of this test still shows.
stderr = io.StringIO()
sys.stderr = stderr
sys.excepthook = lambda *a: traceback.print_exception(*a, file=sys.__stderr__)


def ask(srv, method, path, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=30)
    data = json.dumps(body).encode() if body is not None else None
    c.request(method, path, body=data, headers=headers or {})
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw or b"{}")
    except ValueError:
        return r.status, {}


def page(method, path, body=None):
    return ask(setup_srv, method, path, body, {"Authorization": "Bearer " + TOKEN,
                                                "Content-Type": "application/json"})


def panel(method, path, body=None):
    return ask(onboard_srv, method, path, body, {
        "Host": "127.0.0.1:%d" % ss.ONBOARD_LISTEN[1], "Origin": "http://localhost",
        "Content-Type": "application/json"})


def config_airport():
    try:
        return json.loads((www / "config.json").read_text())["airport"]["code"]
    except (OSError, ValueError, KeyError):
        return None


def status_address():
    return page("GET", "/setup/api/status")[1]["location"]["address"]


def panel_address():
    return panel("GET", "/onboard")[1]["location"]["address"]



def status_loc():
    return page("GET", "/setup/api/status")[1]["location"]


def panel_loc():
    return panel("GET", "/onboard")[1]["location"]


def kept():
    try:
        return json.loads(pathlib.Path(d.LOCATION_ADDRESS).read_text())
    except OSError:
        return None


# ---- a location from the phone is kept, and shown to the owner as such ------
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
check(code == 200 and r["result"]["source"] == "phone" and r["result"]["address"] is None
      and (r["result"]["lat"], r["result"]["lon"]) == (LAT, LON),
      "the setup page's (and app's) location takes source phone and says so")
check(set(r) == {"result", "nearestAirports", "homeAirport", "airportStale", "airport"}
      and r["airport"]["code"] == "RDU", "with the same #107 answer as any other location")
want = {"lat": LAT, "lon": LON, "address": None, "source": "phone"}
check(status_loc() == want, "the setup page's status has location.source beside location.address")
check(panel_loc() == want, "and the panel's /onboard too")
check(kept() == {"lat": LAT, "lon": LON, "address": None, "source": "phone"}
      and stat.S_IMODE(os.stat(d.LOCATION_ADDRESS).st_mode) == 0o600,
      "kept in setupd's own address file, root only (0600)")
check(ss.load_state()["location"] == {"lat": LAT, "lon": LON}, "setup.json keeps only the coordinates")

code, r = panel("POST", "/onboard/location", {"lat": LAT + 0.01, "lon": LON, "source": "phone"})
check(code == 200 and r["result"]["source"] == "phone" and panel_loc()["source"] == "phone"
      and panel_loc()["lat"] == round(LAT + 0.01, 5), "the panel's path takes it too")

# ---- cleared by the #108 rules ------------------------------------------------
code, r = panel("POST", "/onboard/location", {"lat": LAT, "lon": LON})
check(code == 200 and r["result"]["source"] is None and status_loc()["source"] is None
      and panel_loc()["source"] is None and kept() is None, "coordinates without a source clear it")
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
check(code == 200 and r["result"]["source"] is None and status_loc() == dict(want, address=ADDRESS, source=None),
      "an address replaces it")
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
check(code == 200 and status_loc() == want and kept()["address"] is None,
      "and a phone location replaces an address")
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
check(ss.call_setupd("reset_settings").get("ok") and kept() is None
      and ss.call_setupd("location_address")["result"] == {"address": None, "source": None},
      "a settings reset clears it")
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
check(ss.call_setupd("reset_full", timeout=60).get("ok") and kept() is None, "Erase everything clears it")
ss.save_state({"schema": 1, "claimed": True, "password": ss.hash_password("correct horse")})

# readsb moved some other way: it no longer belongs to the place
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
before = readsb.read_text()
readsb.write_text(before.replace("35.87760", "35.97760"))
check(status_loc()["source"] is None, "readsb moved by hand: the source no longer applies")
readsb.write_text(before)
check(status_loc()["source"] == "phone", "and it is back once readsb is where it was kept")

# ---- refused, and nothing changes ---------------------------------------------
for label, bad in (("gps", "gps"), ("Phone", "Phone"), ("an empty string", ""), ("a number", 1),
                   ("a list", ["phone"]), ("true", True), ("' phone'", " phone")):
    for name, ask_ in (("setup page", page), ("panel", panel)):
        path = "/setup/api/location" if ask_ is page else "/onboard/location"
        code, r = ask_("POST", path, {"lat": LAT + 1.0, "lon": LON, "source": bad})
        check(code == 400 and r.get("error", {}).get("code") == "bad_source",
              f"source {label} is refused with bad_source on the {name}'s path")
for name, ask_, path in (("setup page", page, "/setup/api/location"), ("panel", panel, "/onboard/location")):
    code, r = ask_("POST", path, {"lat": LAT + 1.0, "lon": LON, "address": ADDRESS, "source": "phone"})
    check(code == 400 and r.get("error", {}).get("code") == "address_and_source"
          and "Example" not in json.dumps(r), f"an address with source phone is refused on the {name}'s path")
check(readsb.read_text() == before and status_loc() == want and kept()["source"] == "phone",
      "a refused change leaves the location and its source as they were")
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": "  ", "source": "phone"})
check(code == 200 and r["result"]["source"] == "phone", "a blank address counts as none beside a source")
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": None})
check(code == 200 and r["result"]["source"] is None and kept() is None, "a null source counts as none")

# A file from #108, before there was a source, still reads; a damaged one
# with both reads as neither.
pathlib.Path(d.LOCATION_ADDRESS).write_text(json.dumps({"lat": LAT, "lon": LON, "address": ADDRESS}))
check(ss.call_setupd("location_address")["result"] == {"address": ADDRESS, "source": None},
      "a #108 address file reads as an address and no source")
pathlib.Path(d.LOCATION_ADDRESS).write_text(json.dumps({"lat": LAT, "lon": LON, "address": ADDRESS, "source": "phone"}))
check(ss.call_setupd("location_address")["result"] == {"address": None, "source": None},
      "a file holding both is not believed")
pathlib.Path(d.LOCATION_ADDRESS).write_text(json.dumps({"lat": LAT, "lon": LON, "address": None, "source": "gps"}))
check(ss.call_setupd("location_address")["result"] == {"address": None, "source": None},
      "nor one with an unknown source")

# ---- nowhere public, nothing sent off the radar ------------------------------
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "source": "phone"})
check(status_loc() == want, "(set once more for the privacy checks)")
leaks = []
for p in tmp.rglob("*"):
    if p.is_file() and private not in p.parents and p.suffix != ".sock":
        with open(p, "rb") as f:
            if b'"source"' in f.read():
                leaks.append(str(p.relative_to(tmp)))
check(not leaks, "no file outside setupd's own directory records it" + (f" (found in {leaks})" if leaks else ""))
hello = page("GET", "/setup/api/hello")[1]
check("source" not in json.dumps(hello) and "phone" not in json.dumps(hello).lower(),
      "the LAN hello (which a fleet's report reads) does not carry it")
# receiver.json is readsb's own, and setupd only ever gives readsb the
# coordinates (checked by the file scan above), so the public copy has no
# way to hold it. The gateway refuses the owner's reads outright.
gw = load("gw_src", DEPLOY / "funnel-gateway.py")
gw_src = (DEPLOY / "funnel-gateway.py").read_text()
check("/setup" in gw.LOCAL_ONLY_PATHS and gw.UPSTREAM == "http://127.0.0.1:80"
      and "8086" not in gw_src and "setupd.sock" not in gw_src,
      "the gateway refuses /setup, passes only lighttpd, and never asks setup-server or setupd")
check(ss.ONBOARD_LISTEN[0] == "127.0.0.1" and ss.LISTEN[0] == "127.0.0.1", "both setup listeners stay on loopback")
os.environ["STRATOSCAN_RELAY_STATE"] = str(tmp / "relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example.com"
hb = load("hb_src", DEPLOY / "heartbeat.py")
hb.fleet = lambda: True
hb._local_json = lambda url: hello if url == hb.SETUP_HELLO else {"days": []}
report = json.dumps(hb.collect())
check('"source"' not in report and '"lat"' not in report, "a health report, fleet extras included, does not carry it")
for f in sorted(DEPLOY.glob("*.py")):
    s = f.read_text()
    if "LOCATION_SOURCES" in s or "v_source" in s:
        check(f.name == "setupd.py", f"{f.name} does not judge a location's source itself")
text = "\n".join(logs) + stderr.getvalue()
check(any("POST /setup/api/location" in line for line in logs), "location changes are still logged, by path")
check('"source"' not in text and "Example" not in text, "but no log line holds a request body")

# ---- the panel's gear Location row ------------------------------------------
html = (ROOT / "index.html").read_text()


def between(start, end):
    return html.split(start, 1)[1].split(end, 1)[0]


check("source" not in between("function formatLoc() {", "\n}\n"),
      "the map's top line (formatLoc) never shows where the location came from")
if not shutil.which("node"):
    print("skip panel rendering checks (no node)")
else:
    render_block = "function renderDeviceSetup()" + between("function renderDeviceSetup()", "\nlet fleetState")
    prelude = r"""
function esc(s) { return String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]); }
let deviceView = null, deviceStatus = null, deviceMsg = '', deviceBusy = false, rebootPending = false;
let locationOffer = null, fleetState = null, otaState = null, radarName = '', settingsSection = 'device';
function otaRow() { return ''; } function radiosRows() { return ''; } function healthRow() { return ''; } function deviceNetLine() { return ''; }
"""
    js = prelude + render_block + r"""
const out = {};
for (const [k, loc] of Object.entries({
  phone: { lat: 35.8776, lon: -78.7875, address: null, source: 'phone' },
  address: { lat: 35.8776, lon: -78.7875, address: '1 Example Street', source: null },
  neither: { lat: 35.8776, lon: -78.7875, address: null, source: null },
  other: { lat: 35.8776, lon: -78.7875, address: null, source: 'gps' },
})) {
  deviceStatus = { airport: { code: 'RDU' }, location: loc };
  const h = renderDeviceSetup();
  out[k] = (h.match(/data-locnow>([^]*?)<\/div>/) || [])[1];
}
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        print(r.stderr[-1500:])
        o = {}
    check(o.get("phone") == "From this phone&#39;s location<br>35.8776, -78.7875",
          "source phone: the Location row says \"From this phone's location\" above the coordinates")
    check(o.get("address") == "1 Example Street<br>35.8776, -78.7875", "an address still shows as before")
    check(o.get("neither") == "35.8776, -78.7875" and o.get("other") == "35.8776, -78.7875",
          "with neither, or an unknown source, the coordinates only")

sys.stderr = sys.__stderr__
for s in (setup_srv, onboard_srv, setupd_srv):
    s.shutdown()
print("all location-from-phone checks passed" if not fails else f"{fails} FAILED", file=out)
sys.exit(1 if fails else 0)
