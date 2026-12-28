#!/usr/bin/env python3
"""The public aircraft feeds carry only the fields named for them (2026-12-28).

funnel-gateway.py lists what may leave the house, for readsb's aircraft.json,
the core feed, the trails and the sighting counts. So a field nobody listed,
which a later readsb or core feed may add, never leaves, and nothing the
receiver measures or counts does. And everything the page and the app read is
there: the lists are held to what fromCore() in index.html and RawAircraft in
the app read. The home network's answers do not pass the gateway.

Runs the real gateway in front of stand-in services.

Run: python3 tests/test_public_feed_fields.py
"""
import ast
import http.client
import http.server
import importlib.util
import json
import pathlib
import re
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fg", ROOT / "deploy" / "funnel-gateway.py")
fg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fg)
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


SAID = {"hex": "a00001", "type": "adsb_icao", "flight": "N12345  ", "lat": 35.9, "lon": -78.8, "alt_baro": 4500, "alt_geom": 4600,
        "gs": 110.0, "track": 90.0, "true_heading": 91.0, "mag_heading": 100.0, "calc_track": 90, "baro_rate": 0, "geom_rate": 64,
        "squawk": "1200", "emergency": "none", "category": "A1", "dbFlags": 0, "seen": 0.1, "seen_pos": 0.4}
MEASURED = {"rssi": -12.3, "messages": 4321, "r_dst": 3.2, "r_dir": 41.0, "receiverCount": 1, "a_new_field": 1}
CORE = {"hex": "a00001", "source": "antenna", "band": "1090", "flight": "N12345", "lat": 35.9, "lon": -78.8, "alt": 4500, "gs": 110.0,
        "track": 90.0, "vrate": 0, "squawk": "1200", "category": "A1", "emergency": "none", "seen": 0.1, "seenPos": 0.4,
        "operator": {"kind": "private", "label": "Private Aircraft", "icao": None, "color": "#fff"}, "reg": "N12345",
        "type": {"code": "C172", "name": "Cessna 172", "desc": "L1P"}, "dbFlags": 0, "notable": None, "rare": None,
        "route": None, "owner": None, "sightings": {"total": 3, "nearby": None}}
served = {
    "/tar1090/data/aircraft.json": {"now": 5.0, "messages": 99, "a_new_total": 1, "aircraft": [{**SAID, **MEASURED}, {"hex": "a00002"}, "odd"]},
    "/api/aircraft": {"now": 5.0, "heardAt": 4.9, "flags": "both", "counts": {"heard": 1}, "a_new_total": 1,
                      "aircraft": [{**CORE, **MEASURED, "owner": {"name": "A Private Person"}, "sightings": {"total": 3, "nearby": 2}}]},
    "/api/trails": {"now": 5.0, "keepS": 600, "a_new_total": 1, "trails": {"a00001": [[9.0, 35.9, -78.8, 4500, -12.3], [1.0, 35.9, -78.7, None]]}},
    "/sightings": {"a00001": {"total": 3, "nearby": 2, "a_new_field": 1}, "a00002": {"total": 0, "nearby": 0}},
}


class Radar(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(served[self.path.split("?")[0]]).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


up = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Radar)
threading.Thread(target=up.serve_forever, daemon=True).start()
fg.UPSTREAM = "http://127.0.0.1:%d" % up.server_address[1]
gw = fg.QuietServer(("127.0.0.1", 0), fg.Handler)
threading.Thread(target=gw.serve_forever, daemon=True).start()


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", gw.server_address[1], timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    data = r.read()
    c.close()
    return json.loads(data)


check(get("/tar1090/data/aircraft.json") == {"now": 5.0, "aircraft": [SAID, {"hex": "a00002"}]},
      "aircraft.json: what each aircraft says of itself, and nothing measured, counted, new or odd, at the top either")
check(get("/api/aircraft") == {"now": 5.0, "heardAt": 4.9, "flags": "both", "counts": None, "aircraft": [CORE]},
      "the core feed: every field the page and the app read, and no other")
check(get("/api/trails") == {"now": 5.0, "keepS": 600, "trails": {"a00001": [[9.0, 35.9, -78.8, 4500], [1.0, 35.9, -78.7, None]]}},
      "the trails: age, place and altitude")
check(get("/sightings") == {"a00001": {"total": 3, "nearby": None}}, "the sighting counts: visits")
for odd in ([1], "x", None, {"aircraft": "odd"}, {"trails": 1}):
    check(fg.public_readsb(odd) == fg.public_core_feed(odd) == fg.public_trails(odd) == {}, f"an answer like {odd!r} goes out empty")

# ---- held to what reads them ---------------------------------------------------------------
page = (ROOT / "index.html").read_text()
reads = set(re.findall(r"\ba\.(\w+)", page.split("function fromCore(a) {")[1].split("\n}\n")[0]))
reads |= set(re.findall(r"\b_core\.(\w+)", page))
check({"hex", "seenPos", "vrate", "operator"} <= reads <= fg.CORE_PUBLIC_FIELDS, "all the page reads of the core feed is kept: %s" % sorted(reads - fg.CORE_PUBLIC_FIELDS))
app = (ROOT / "ios" / "Shared" / "Aircraft.swift").read_text().split("struct RawAircraft: Decodable {")[1]
keys = set()
for names in re.findall(r"^        case (.+)$", app.split("enum CodingKeys: String, CodingKey {")[1].split("}")[0], re.M):
    for one in names.split(","):
        m = re.search(r'= "(\w+)"', one)
        keys.add(m.group(1) if m else one.strip())
check({"hex", "true_heading", "seenPos", "category"} <= keys, "the app's list of fields is read")
check(keys - {"r_dst", "r_dir"} <= fg.READSB_PUBLIC_FIELDS | fg.CORE_PUBLIC_FIELDS,
      "all the app reads is kept, but the two measured from the antenna: %s" % sorted(keys - fg.READSB_PUBLIC_FIELDS - fg.CORE_PUBLIC_FIELDS))
check(fg.READSB_PUBLIC_FIELDS == set(SAID) and fg.CORE_PUBLIC_FIELDS == set(CORE), "this test names every field on both lists")

# What the core feed sends and the public does not get is dropped knowingly.
src = (ROOT / "deploy" / "core-feed.py").read_text()
fields = ast.literal_eval(re.search(r"^FIELDS = (\{.*?\})$", src, re.M | re.S).group(1))
label = src.split("    def label(self")[1].split("\n    def ")[0]
sends = set(fields.values()) | set(re.findall(r'out\["(\w+)"\] =', label)) | {"hex", "source"}
check(sends - fg.CORE_PUBLIC_FIELDS == {"navHeading"} and fg.CORE_PUBLIC_FIELDS <= sends,
      "of the core feed's own fields only navHeading, which nothing reads, stays home: %s" % sorted(sends ^ fg.CORE_PUBLIC_FIELDS))

gw.shutdown()
up.shutdown()
print("public feed field checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
