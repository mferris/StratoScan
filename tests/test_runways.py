#!/usr/bin/env python3
"""Runway outlines come from the project's own table (2026-12-29).

They came from OpenStreetMap's Overpass service, whose public server is not
for products to lean on. scripts/runways.py now cuts OurAirports' list (public
domain) to deploy/runways.tsv and the app's identical copy; the radar hands
out the ones round it at /api/runways, and the app reads its own. Nothing asks
any server for them. This checks the script, the table, the radar's answer, the
clean-up of what an older version kept, and the app's Swift, compiled.

Run: python3 tests/test_runways.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
IOS = ROOT / "ios"
RDU = (35.8776, -78.7875)
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


tmp = pathlib.Path(tempfile.mkdtemp())
os.environ["STRATOSCAN_WEB_ROOT"] = str(tmp / "www")
os.environ["STRATOSCAN_OFFLINE_STATE"] = str(tmp / "state")
sys.path.insert(0, str(D))

# ---- the script ----------------------------------------------------------------
rw = load("runways_script", ROOT / "scripts" / "runways.py")
row = dict(airport_ident="KXYZ", length_ft="6000", surface="ASPH", closed="0", le_ident="05", he_ident="23",
           le_latitude_deg="35.0", le_longitude_deg="-78.0", he_latitude_deg="35.0117", he_longitude_deg="-77.9857")
check(rw.line(row) == "KXYZ\t05/23\t35.0000\t-78.0000\t35.0117\t-77.9857", "a runway with both ends placed is kept, to about 10 m")
for change, why in (({"closed": "1"}, "a closed runway"), ({"he_latitude_deg": ""}, "one with an end unplaced"),
                    ({"le_ident": "H1"}, "a helipad"), ({"surface": "WATER"}, "a water runway"),
                    ({"length_ft": "600"}, "one far longer than its stated length"), ({"le_latitude_deg": "95"}, "one off the globe"),
                    ({"he_latitude_deg": "35.0", "he_longitude_deg": "-78.0"}, "one whose ends are the same place")):
    check(rw.line(dict(row, **change)) is None, why + " is left out")

# ---- the table ------------------------------------------------------------------
check(rw.RADAR.read_bytes() == rw.APP.read_bytes(), "the radar's and the app's tables are the same file")
table = rw.RADAR.read_text(encoding="utf-8").splitlines()
check("OurAirports" in table[0] and "public domain" in table[0], "its first line says where it is from")
rows = [l.split("\t") for l in table[1:]]
check(len(rows) > 15000 and all(len(r) == 6 for r in rows), "%d runways, six fields each" % len(rows))
check(sorted(r[1] for r in rows if r[0] == "KRDU") == ["05L/23R", "05R/23L", "14/32"], "RDU has its three runways")
have = {r[0] for r in rows}
us = [a for a in json.loads((D / "airports.json").read_text())["airports"] if a["country"] == "US"]
drawn = sum(a["icao"] in have for a in us)
check(drawn >= 0.98 * len(us), "and %d of the %d US airports with airline flights have theirs" % (drawn, len(us)))
check(json.loads((rw.DATASET / "Contents.json").read_text())["data"][0]["filename"] == "runways.tsv", "the app's asset names it")

# ---- it reaches a radar ------------------------------------------------------------
ota = load("ota", D / "ota.py")
check(ota.dest_for("deploy/runways.tsv") == os.path.join(ota.OPT_ROOT, "runways.tsv"), "an update may install the table")
check("deploy/runways.tsv" in (D / "install-setup-server.sh").read_text(), "and the installer does")

# ---- picking the ones round a place -----------------------------------------------
core = load("core_feed", D / "core-feed.py")
made = ["# a comment\n", "NFFN\t02/20\t-17.7500\t179.9900\t-17.7400\t-179.9900\n", "broken line\n", "X\t1/2\ta\tb\tc\td\n",
        "FAR\t1/2\t35.0000\t-78.0000\t35.0100\t-78.0100\n"]
got = core.runways_round(made, (-17.75, -180.0))
check(len(got) == 1, "lines that don't read are passed over, and far ones left out")
xs = [c[0] for c in got[0]["geometry"]["coordinates"]] if got else [0, 99]
check(abs(xs[0] - xs[1]) < 1, "a runway over the 180 degree line is drawn short, not round the world")


# ---- /api/runways --------------------------------------------------------------------
def get(port, path, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path, headers=headers or {})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, body


w = tmp / "core"
w.mkdir()
receiver, mine, old = w / "receiver.json", w / "runways.tsv", w / "runways.geojson"
(w / "aircraft.json").write_text('{"now": 0, "aircraft": []}')
s = socket.socket()
s.bind(("127.0.0.1", 0))
port = s.getsockname()[1]
s.close()
env = dict(os.environ, STRATOSCAN_CORE_PORT=str(port), STRATOSCAN_CORE_LOOKUPS="0",
           STRATOSCAN_AIRCRAFT_JSON=str(w / "aircraft.json"), STRATOSCAN_RECEIVER_JSON=str(receiver),
           STRATOSCAN_RUNWAY_TABLE=str(mine), STRATOSCAN_RUNWAYS_FILE=str(old), STRATOSCAN_TAR1090_DB=str(w / "no-db-*"),
           STRATOSCAN_NOTABLE_JSON=str(w / "no-notable.json"), STRATOSCAN_NETWORK_URL="http://127.0.0.1:9/network")
proc = subprocess.Popen([sys.executable, str(D / "core-feed.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
try:
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    check(get(port, "/api/runways")[0] == 404, "no position yet: 404")
    receiver.write_text(json.dumps({"lat": RDU[0], "lon": RDU[1]}))
    check(get(port, "/api/runways")[0] == 404, "no table and nothing kept: 404")

    # The release that brings this program comes one before the one that
    # brings the table (ota.py), so the old outlines stay until then.
    old.write_text(json.dumps({"type": "FeatureCollection", "features": [], "centre": [35.9, -78.8]}))
    code, h, body = get(port, "/api/runways")
    check(code == 200 and body == old.read_bytes(), "until an update brings the table, the outlines kept before are served")
    old.write_text(json.dumps({"type": "FeatureCollection", "features": [], "centre": [51.5, -0.1]}))
    check(get(port, "/api/runways")[0] == 404, "but not ones kept for somewhere else")

    shutil.copy(rw.RADAR, mine)
    code, h, body = get(port, "/api/runways")
    doc = json.loads(body)
    refs = {(f["properties"]["airport"], f["properties"]["ref"]) for f in doc.get("features", [])}
    check(code == 200 and {("KRDU", "05L/23R"), ("KRDU", "05R/23L"), ("KRDU", "14/32"), ("KTTA", "03/21")} <= refs,
          "with the table, RDU's runways and its neighbors', no restart needed")
    check(all(f["properties"]["aeroway"] == "runway" and len(f["geometry"]["coordinates"]) == 2 for f in doc["features"]),
          "each a line between its two ends, as the page and the app draw it")
    check(doc["centre"] == [35.9, -78.8] and b"35.8776" not in body and b"78.7875" not in body,
          "it tells only the position rounded to 0.05 degrees")
    check(all(abs(c[1] - 35.9) < 0.6 and abs(c[0] + 78.8) < 0.7 for f in doc["features"] for c in f["geometry"]["coordinates"]),
          "and nothing from farther off")
    etag = h.get("etag")
    check(h.get("content-type") == "application/json" and h.get("cache-control") == "max-age=3600" and etag, "JSON, kept an hour, with an ETag")
    code, h, body = get(port, "/api/runways", {"If-None-Match": etag})
    check(code == 304 and body == b"", "the same again is a 304")
    receiver.write_text(json.dumps({"lat": 51.47, "lon": -0.45}))
    code, h, body = get(port, "/api/runways", {"If-None-Match": etag})
    check(code == 200 and b"EGLL" in body and b"KRDU" not in body, "a radar that moves gets its new place's at once")
finally:
    proc.terminate()
    proc.wait(5)

# ---- what an older version kept -----------------------------------------------------
om = load("offline_map", D / "offline-map.py")
kept = [pathlib.Path(p) for p in om.OLD_RUNWAYS]
for p in kept:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text("x")
om.RUNWAY_TABLE = str(tmp / "no-table")
om.forget_runways()
check(all(p.exists() for p in kept), "the old outlines stay while the radar has no table")
om.RUNWAY_TABLE = str(rw.RADAR)
om.forget_runways()
om.forget_runways()
check(not any(p.exists() for p in kept), "and go once it has")
check("forget_runways" in (D / "net-watchdog.py").read_text(), "net-watchdog sees to it")

# ---- nothing asks Overpass -------------------------------------------------------------
sources = [ROOT / "index.html", *D.glob("*.py"), *D.glob("*.html"), *IOS.rglob("*.swift")]
check([p.name for p in sources if "overpass-api" in p.read_text(encoding="utf-8")] == [], "no program names Overpass's server")
check("Overpass" not in (ROOT / "THIRD_PARTY_NOTICES.md").read_text() and "Runways.dataset/runways.tsv" in (ROOT / "THIRD_PARTY_NOTICES.md").read_text(),
      "the notices list the table instead")

# ---- the app ------------------------------------------------------------------------------
client = (IOS / "StratoScan" / "Networking" / "RunwayClient.swift").read_text()
check("URLSession" not in client and "URLRequest" not in client, "the app's runways ask nothing of the network")
model = (IOS / "StratoScan" / "ViewModels" / "RadarViewModel.swift").read_text()
check("await loadRunways" not in model and "await self.loadHome()" in model and "await self.pollOnce()" in model
      and "await self.loadRunways" not in model, "the first look at the radar never waits for them")
if not shutil.which("swiftc") or sys.platform != "darwin":
    print("skip the compiled checks (no swiftc)")
else:
    main = tmp / "main.swift"
    main.write_text('''import Foundation
let t = try! Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
func refs(_ lat: Double, _ lon: Double, _ nm: Double, _ d: Data) -> [[[Double]]] {
    guard let g = RunwayClient.round(Coordinate(lat: lat, lon: lon), rangeNm: nm, in: d) else { return [] }
    let o = try! JSONSerialization.jsonObject(with: g) as! [String: Any]
    return (o["features"] as! [[String: Any]]).map { ($0["geometry"] as! [String: Any])["coordinates"] as! [[Double]] }
}
let line = Data("# c\\nbad\\nNFFN\\t02/20\\t-17.7500\\t179.9900\\t-17.7400\\t-179.9900\\n".utf8)
let over = refs(-17.75, 179.95, 20, line)
let out: [String: Any] = ["rdu": refs(35.8776, -78.7875, 3, t), "sea": refs(30, -40, 20, t).count,
                          "over": over.first.map { abs($0[0][0] - $0[1][0]) } ?? 999]
print(String(decoding: try! JSONSerialization.data(withJSONObject: out), as: UTF8.self))
''')
    # NSDataAsset is UIKit's; the reading is Foundation's and is what runs here.
    (tmp / "RunwayClient.swift").write_text(client.replace("import UIKit", "import Foundation\nstruct NSDataAsset { let data = Data(); init?(name: String) { nil } }"))
    built = subprocess.run(["swiftc", "-o", str(tmp / "run"), str(main), str(tmp / "RunwayClient.swift"), str(IOS / "Shared" / "Geo.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the app's reader compiles " + built.stderr[-800:])
    if built.returncode == 0:
        o = json.loads(subprocess.run([str(tmp / "run"), str(rw.APP)], capture_output=True, text=True, timeout=60).stdout)
        want = {tuple(map(float, r[2:])) for r in rows if r[0] == "KRDU"}
        got = {(a[1], a[0], b[1], b[0]) for a, b in o["rdu"]}
        check(want <= got, "the app draws RDU's three runways, where the table has them")
        check(o["sea"] == 0, "and none in mid-ocean")
        check(o["over"] < 1, "one over the 180 degree line stays short")

shutil.rmtree(tmp, ignore_errors=True)
print("runway checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
