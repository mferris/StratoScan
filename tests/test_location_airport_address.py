#!/usr/bin/env python3
"""A location change, from any surface: the home airport and the address
(#107, #108, 2026-12-04).

#107: moving the radar left the home airport behind. Now every location
change answers with the three nearest airports, the home airport and its
distance, and whether it is more than AIRPORT_STALE_NM away. Past that the
radar says so and the owner is asked; it never switches by itself. With no
home airport at all, the nearest becomes it, on the panel's path as well as
the setup page's.

#108: a location set from an address search keeps the result's label, for
the owner's settings only. It is the owner's home, so it must not reach
anything public or anything sent off the radar: not the public gateway, not
the heartbeat or a fleet, not setup.json, not a log.

Run against the real pieces: setupd's verb server on a unix socket in a
scratch directory (readsb's options, config.json and setupd's own files
there too), and setup-server's two listeners in front of it, talked to over
HTTP. Only what would touch the system (systemctl, nmcli, chown) is stood in.

Run: python3 tests/test_location_airport_address.py
"""
import http.client
import importlib.util
import io
import json
import os
import pathlib
import stat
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
tmp = pathlib.Path(tempfile.mkdtemp(prefix="sc-loc-"))
private, state, run_dir, www = (tmp / n for n in ("private", "state", "run", "www"))
for p in (private, state, run_dir, www):
    p.mkdir()
private.chmod(0o700)
readsb = tmp / "readsb"
PRISTINE = 'RECEIVER_OPTIONS="--device-type rtlsdr"\nDECODER_OPTIONS="--max-range 450"\n'
readsb.write_text(PRISTINE)

logs = []                                    # every line either tier prints
d = load("setupd_loc", DEPLOY / "setupd.py")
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

ss = load("ss_loc", DEPLOY / "setup-server.py")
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


# ---- an address is kept, and shown to the owner ------------------------------
code, r = page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
check(code == 200 and r["result"]["address"] == ADDRESS
      and (r["result"]["lat"], r["result"]["lon"]) == (LAT, LON),
      "the setup page's location keeps its address and says so")
check(status_address() == ADDRESS, "the setup page's status has it beside the coordinates")
loc = panel("GET", "/onboard")[1]["location"]
check(loc == {"lat": LAT, "lon": LON, "address": ADDRESS, "source": None}, "and the panel's gear page has it too")
mode = stat.S_IMODE(os.stat(d.LOCATION_ADDRESS).st_mode)
check(mode == 0o600, "it is kept in setupd's own directory, for root only (0600)")

# ---- with no home airport, the nearest becomes it -----------------------------
check(r["airport"] and r["airport"]["code"] == "RDU" and config_airport() == "RDU",
      "no home airport yet: the nearest, RDU, becomes it")
check(r["homeAirport"]["code"] == "RDU" and r["homeAirport"]["name"]
      and r["homeAirport"]["distanceNm"] < 1 and r["airportStale"] is False,
      "and is reported as the home airport, named, with its distance")
near = r["nearestAirports"]
check(len(near) == 3 and near[0]["code"] == "RDU"
      and all(isinstance(a["distanceNm"], float) and a["name"] for a in near)
      and [a["distanceNm"] for a in near] == sorted(a["distanceNm"] for a in near),
      "the three nearest airports come back, nearest first, named, with distances")
check(ss.load_state()["location"] == {"lat": LAT, "lon": LON},
      "setup.json keeps the coordinates and nothing else of the change")

# ---- dropped when set from numbers, replaced by another address --------------
code, r = panel("POST", "/onboard/location", {"lat": LAT + 0.01, "lon": LON})
check(code == 200 and r["result"]["address"] is None, "a location from bare numbers has no address")
check(status_address() is None and panel_address() is None and not os.path.exists(d.LOCATION_ADDRESS),
      "and the old one is gone everywhere")
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
code, r = panel("POST", "/onboard/location", {"lat": LAT + 0.02, "lon": LON, "address": OTHER_ADDRESS})
check(code == 200 and r["result"]["address"] == OTHER_ADDRESS and status_address() == OTHER_ADDRESS,
      "the panel's path takes an address, and another address replaces the first")
check(panel("POST", "/onboard/location", {"lat": LAT + 0.02, "lon": LON, "address": "   "})[1]["result"]["address"] is None,
      "a blank address counts as none")

# ---- a bad address is refused, and nothing changes ---------------------------
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
before = readsb.read_text()
for label, bad in (("not text", 123), ("too long", "x" * 201), ("a control character", ADDRESS + "\x07"),
                   ("a line break", ADDRESS + "\n2 Example Road"), ("a list", [ADDRESS])):
    code, r = page("POST", "/setup/api/location", {"lat": LAT + 1.0, "lon": LON, "address": bad})
    check(code == 400 and r["error"]["code"] == "bad_address", f"an address that is {label} is refused")
code, r = panel("POST", "/onboard/location", {"lat": LAT + 1.0, "lon": LON, "address": "x" * 201})
check(code == 400 and r["error"]["code"] == "bad_address", "on the panel's path too")
check("Example" not in json.dumps(r) and "xxxx" not in json.dumps(r), "and the refusal never repeats it")
check(readsb.read_text() == before and status_address() == ADDRESS,
      "a refused change leaves the location and its address as they were")
check(d.v_address("x" * 200) == "x" * 200, "200 characters is allowed")

# ---- a location changed some other way loses it -------------------------------
readsb.write_text(before.replace("35.87760", "35.97760"))
check(status_address() is None, "readsb moved by hand: the address no longer belongs to it")
readsb.write_text(before)
check(status_address() == ADDRESS, "and it is back once readsb is where it was kept")

# ---- the home airport: kept, and judged against AIRPORT_STALE_NM ----------------
check(ss.AIRPORT_STALE_NM == 75, "stale means more than 75 nm away")
code, r = page("POST", "/setup/api/location", {"lat": LAT + 0.5, "lon": LON})
check(code == 200 and r["airport"] is None and config_airport() == "RDU"
      and r["homeAirport"]["code"] == "RDU" and 25 < r["homeAirport"]["distanceNm"] < 75
      and r["airportStale"] is False,
      "a move of about 30 nm keeps RDU and does not call it stale")
check(len(r["nearestAirports"]) == 3, "and still offers the three nearest")
code, r = panel("POST", "/onboard/location", {"lat": LAT + 2.0, "lon": LON})
check(code == 200 and r["airport"] is None and config_airport() == "RDU"
      and r["homeAirport"]["code"] == "RDU" and r["homeAirport"]["distanceNm"] > 75
      and r["airportStale"] is True,
      "a move of about 120 nm keeps RDU but says it is stale: never switched without asking")
check(r["nearestAirports"][0]["code"] != "RDU"
      and r["nearestAirports"][0]["distanceNm"] < r["homeAirport"]["distanceNm"],
      "and offers nearer airports to switch to")

# ---- both paths answer alike ----------------------------------------------
body = {"lat": LAT + 0.3, "lon": LON - 0.3, "address": ADDRESS}
a = page("POST", "/setup/api/location", body)
b = panel("POST", "/onboard/location", body)
check(a[0] == b[0] == 200 and a[1] == b[1], "/setup/api/location and /onboard/location give the same answer")
check(set(a[1]) == {"result", "nearestAirports", "homeAirport", "airportStale", "airport"},
      "with result, nearestAirports, homeAirport, airportStale and airport")

# ---- the panel's path picks an airport when there is none, too -----------------
(www / "config.json").unlink()
code, r = panel("POST", "/onboard/location", {"lat": LAT, "lon": LON})
check(code == 200 and r["airport"] and r["airport"]["code"] == "RDU" and config_airport() == "RDU"
      and r["airportStale"] is False, "the panel's location with no airport set picks the nearest")

# ---- the airport verbs, as the surfaces will use them to switch ---------------
code, r = panel("POST", "/onboard/airport", {"code": "CLT"})
check(code == 200 and r["result"]["code"] == "CLT" and config_airport() == "CLT", "/onboard/airport switches")
code, r = page("POST", "/setup/api/airport", {"code": "RDU"})
check(code == 200 and r["result"]["code"] == "RDU" and config_airport() == "RDU", "/setup/api/airport switches")

# ---- resets drop it --------------------------------------------------------
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
check(status_address() == ADDRESS, "(an address is set again)")
r = ss.call_setupd("reset_settings")
check(r.get("ok") and not os.path.exists(d.LOCATION_ADDRESS)
      and ss.call_setupd("location_address")["result"]["address"] is None,
      "a settings reset drops it")
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
check(os.path.exists(d.LOCATION_ADDRESS), "(and again)")
r = ss.call_setupd("reset_full", timeout=60)
check(r.get("ok") and not os.path.exists(d.LOCATION_ADDRESS), "Erase everything drops it")

# ---- nowhere public, nothing sent off the radar ------------------------------
ss.save_state({"schema": 1, "claimed": True, "password": ss.hash_password("correct horse")})
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS})
check(status_address() == ADDRESS, "(set once more for the privacy checks)")

leaks = []
for p in tmp.rglob("*"):
    if p.is_file() and private not in p.parents and p.suffix != ".sock":
        with open(p, "rb") as f:
            if b"Example" in f.read():
                leaks.append(str(p.relative_to(tmp)))
check(not leaks, "no file outside setupd's own directory holds it: readsb's options, "
      "config.json, setup.json, the run directory" + (f" (found in {leaks})" if leaks else ""))

hello = page("GET", "/setup/api/hello")[1]
check(hello.get("product") == "StratoScan" and "Example" not in json.dumps(hello),
      "the LAN hello (which a fleet's report reads) does not carry it")

gw = load("gw_loc", DEPLOY / "funnel-gateway.py")
rec = gw.round_receiver({"lat": LAT, "lon": LON, "address": ADDRESS, "version": "x"})
check("address" not in rec and rec["lat"] == round(LAT, 2), "the public receiver.json would lose an address field")
gw_src = (DEPLOY / "funnel-gateway.py").read_text()
check("/setup" in gw.LOCAL_ONLY_PATHS and gw.UPSTREAM == "http://127.0.0.1:80"
      and "8086" not in gw_src and "setupd.sock" not in gw_src,
      "the gateway refuses /setup, passes only lighttpd, and never asks setup-server or setupd")
check(ss.ONBOARD_LISTEN[0] == "127.0.0.1" and ss.LISTEN[0] == "127.0.0.1", "both setup listeners stay on loopback")

os.environ["STRATOSCAN_RELAY_STATE"] = str(tmp / "relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example.com"
hb = load("hb_loc", DEPLOY / "heartbeat.py")
hb.fleet = lambda: True                      # in a fleet: name and visits go too
hb._local_json = lambda url: hello if url == hb.SETUP_HELLO else {"days": []}
report = json.dumps(hb.collect())
check("Example" not in report and '"lat"' not in report, "a health report, fleet extras included, does not carry it")

# Only setupd keeps it, and only setup-server asks for it.
for f in sorted(DEPLOY.glob("*.py")):
    src = f.read_text()
    if "location-address" in src or "LOCATION_ADDRESS" in src:
        check(f.name == "setupd.py", f"{f.name} does not read setupd's address file")
    if '"location_address"' in src:
        check(f.name in ("setupd.py", "setup-server.py"), f"{f.name} does not ask setupd for the address")

# The logs: a request line only, never a body or a query. The lookup is
# stood in, so nothing here asks the real geocoder.
real_geocode = d.geocode


def unreachable(query):
    raise d.Err("geocode_unreachable", "URLError")


d.geocode = unreachable
code, _ = page("GET", "/setup/api/geocode?q=1+Example+Street")
check(code == 502, "(a failed address lookup, so the request is logged)")
code, body = panel("GET", "/onboard/geocode?q=1+Example+Street")
# The screen is told which way it failed, to say so (#146, 2026-12-17).
check(code == 502 and body.get("error", {}).get("code") == "geocode_unreachable"
      and body["error"].get("message") == ss.FRIENDLY["geocode_unreachable"],
      "the screen's failed lookup carries its code and its words")
d.geocode = real_geocode
page("POST", "/setup/api/location", {"lat": LAT, "lon": LON, "address": ADDRESS + "\x07"})
text = "\n".join(logs) + stderr.getvalue()
check(any("POST /setup/api/location" in line for line in logs),
      "location changes are still logged, by path")
check(any("/setup/api/geocode" in line for line in logs), "and the failed lookup")
check("Example" not in text and "q=" not in text,
      "but no log line holds the address, a lookup's query or a request body")

sys.stderr = sys.__stderr__
for s in (setup_srv, onboard_srv, setupd_srv):
    s.shutdown()
print(f"{'all location, airport and address checks passed' if not fails else f'{fails} FAILED'}", file=out)
sys.exit(1 if fails else 0)
