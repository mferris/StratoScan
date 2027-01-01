#!/usr/bin/env python3
"""core-feed.py's route and owner lookups. Routes come only from the relay's
POST /v1/routes (#118), built there from Virtual Radar Server's standing data:
signed with the unit key, callsigns only (never a position), batched at most
once per ~5 s, an omitted callsign kept for later, a refusal or failure
backed off (Retry-After honored) with the queue kept and nothing cached as
"no route". Plausibility is worked out on the radar. adsb.im is gone.
Owners go through the relay's shared cache (performance audit 2026-10-09):
asked of the relay when this radar reports to it, of adsbdb itself when the
relay cannot be reached or will not serve this unit."""
import http.server
import importlib.util
import json
import os
import pathlib
import socket
import sys
import threading
import urllib.error
import urllib.request

root = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


class Stub(http.server.BaseHTTPRequestHandler):
    """The relay and the two public services, on one port."""
    mode = {"routes": 200, "owner": 200}
    retry_after = None
    hits = []
    agents = []
    bodies = []
    omit = set()

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        sent = json.loads(self.rfile.read(n) or b"{}")
        Stub.bodies.append(sent)
        callsigns = sent.get("callsigns", [])
        Stub.hits.append(("POST", self.path, callsigns))
        Stub.agents.append(self.headers.get("User-Agent"))
        if Stub.mode["routes"] != 200:
            body = json.dumps({"error": "refused"}).encode()
            self.send_response(Stub.mode["routes"])
            if Stub.retry_after is not None:
                self.send_header("Retry-After", Stub.retry_after)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        atl = {"icao": "KATL", "iata": "ATL", "name": "Hartsfield Jackson Atlanta International Airport",
               "city": "Atlanta", "country": "US", "lat": 33.6367, "lon": -84.4281}
        rdu = {"icao": "KRDU", "iata": "RDU", "name": "Raleigh Durham International Airport",
               "city": "Raleigh/Durham", "country": "US", "lat": 35.8776, "lon": -78.7875}
        lax = {"icao": "KLAX", "iata": "LAX", "name": "Los Angeles International Airport",
               "city": "Los Angeles", "country": "US", "lat": 33.9425, "lon": -118.4081}
        routes = {}
        for cs in callsigns:
            if cs == "NOR1":
                routes[cs] = None
            elif cs in Stub.omit:
                continue
            elif cs == "ONE1":
                routes[cs] = {"callsign": cs, "stops": [atl]}
            elif cs == "ODD1":
                routes[cs] = {"callsign": cs, "stops": [{"icao": "KXYZ", "name": "Somewhere Strip",
                                                         "city": "Somewhere"}, {"icao": "KQQQ"}]}
            elif cs == "MUL1":
                routes[cs] = {"callsign": cs, "stops": [atl, rdu, lax]}
            else:
                routes[cs] = {"callsign": cs, "stops": [atl, rdu]}
        self._reply(200, {"source": "vrs", "routes": routes})

    def do_GET(self):
        Stub.hits.append(("GET", self.path, None))
        hexid = self.path.rsplit("/", 1)[-1]
        if self.path.startswith("/v1/net/owner/") and Stub.mode["owner"] != 200:
            return self._reply(Stub.mode["owner"], {"error": "away"})
        if hexid == "000001":
            return self._reply(404, {"response": "unknown aircraft"})
        self._reply(200, {"response": {"aircraft": {"registered_owner": "United States Army",
                                                     "registered_owner_country_name": "United States"}}})

    def log_message(self, *a):
        pass


srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
dead = socket.socket(); dead.bind(("127.0.0.1", 0)); dead_port = dead.getsockname()[1]; dead.close()

os.environ.update({
    "STRATOSCAN_CORE_LOOKUPS": "0",
    "STRATOSCAN_OWNER_API": f"http://127.0.0.1:{port}/v0/aircraft/{{hex}}",
})
spec = importlib.util.spec_from_file_location("cf", root / "deploy" / "core-feed.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


class FakeRelay:
    """Stands in for heartbeat.py: on, and really asking the stub (unsigned)."""
    on = True
    base = f"http://127.0.0.1:{port}"

    @staticmethod
    def relay_on():
        return FakeRelay.on

    @staticmethod
    def relay_fetch(method, path, body=None, timeout=5, limit=1 << 20, with_headers=False):
        req = urllib.request.Request(FakeRelay.base + path, data=body, method=method,
                                     headers={"Content-Type": "application/json",
                                              "User-Agent": "StratoScan-unit/1 (signed)"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                got = r.status, r.read(limit + 1), r.headers
        except urllib.error.HTTPError as e:
            got = e.code, e.read(65536), e.headers
        return got if with_headers else got[:2]


cf.heartbeat = FakeRelay
cf.RELAY = True
L = cf.Lookups()
check(cf.relay_on() is True, "with reports on, owner lookups go through the relay")

# routes: from the relay only
clock = [1000.0]
cf._mono = lambda: clock[0]
src = (root / "deploy" / "core-feed.py").read_text()
check("adsb.im" not in src and "ROUTE_API" not in src and "routeset" not in src, "adsb.im is gone from core-feed.py")
check("raw.githubusercontent" not in src and "jsdelivr" not in src, "the radar never fetches VRS files itself")
named = sorted(str(f.relative_to(root)) for f in list((root / "deploy").rglob("*")) + [root / "index.html"]
               if f.is_file() and b"adsb.im" in f.read_bytes())
check(not named, "no radar file names adsb.im (#118): %s" % (", ".join(named) or "none"))
check(cf.RELAY_ROUTES_PATH == "/v1/routes", "routes are asked of the relay's /v1/routes")
check("https://github.com/mferris/StratoScan/issues" in cf.USER_AGENT and "@" not in cf.USER_AGENT,
      "the User-Agent gives the public issue tracker as the contact, no address")
check(4.0 <= cf.ROUTE_BATCH_S <= 10.0 and cf.ROUTE_BATCH_MAX == 100, "at most one question every ~5 s, 100 callsigns")

L.want_route("DAL2164", 35.85, -78.75); L.want_route("NOR1", 35.8, -78.7)
L.want_route("ONE1", 35.8, -78.7); L.want_route("ODD1", 35.8, -78.7)
L.want_route("IMP1", 47.6, -122.3)          # over Seattle, nowhere near ATL-RDU
L.want_route("MUL1", 34.5, -100.0)         # on the RDU-LAX leg
L.want_route("N123AB", 35.8, -78.7)          # a registration: no route to ask for
check("N123AB" in L.routes and L.routes["N123AB"] is None and "N123AB" not in L.route_queue,
      "a registration is remembered as no route without asking")
L._flush_routes()
check([h[:2] for h in Stub.hits] == [("POST", "/v1/routes")]
      and Stub.hits[-1][2] == ["DAL2164", "NOR1", "ONE1", "ODD1", "IMP1", "MUL1"],
      "one batch to the relay's /v1/routes")
check(Stub.bodies[-1] == {"callsigns": ["DAL2164", "NOR1", "ONE1", "ODD1", "IMP1", "MUL1"]},
      "callsigns only: no position is sent")
check(L.routes.get("DAL2164") == {
    "text": "Atlanta → Raleigh/Durham", "codes": "ATL → RDU",
    "stops": [{"code": "ATL", "city": "Atlanta", "name": "Hartsfield Jackson Atlanta International Airport"},
              {"code": "RDU", "city": "Raleigh/Durham", "name": "Raleigh Durham International Airport"}],
    "plausible": True}, "a route: cities as text, IATA codes, every stop, the feed's shape unchanged")
odd = L.routes.get("ODD1")
check(odd and odd["codes"] == "KXYZ → KQQQ" and odd["text"] == "Somewhere → ?"
      and odd["stops"][1] == {"code": "KQQQ", "city": None, "name": None} and odd["plausible"] is True,
      "no IATA: the ICAO code; an unknown airport has its code only, '?' for its city; no positions: plausible")
check(L.routes.get("IMP1", {}).get("plausible") is False, "an aircraft far from every leg: implausible")
m = L.routes.get("MUL1")
check(m and m["codes"] == "ATL → RDU → LAX" and m["plausible"] is True, "a multi-stop route, plausible on its second leg")
check("NOR1" in L.routes and L.routes["NOR1"] is None and "ONE1" in L.routes and L.routes["ONE1"] is None,
      "no route, or only one stop: remembered as none")
check(not L.route_queue, "the queue is empty once answered")

# plausibility follows the aircraft when the feed is built
check(L.route_for("DAL2164", 47.6, -122.3)["plausible"] is False and L.route_for("DAL2164", 35.0, -81.0)["plausible"] is True,
      "route_for works plausibility out for where the aircraft is now")
check(L.routes["DAL2164"]["plausible"] is True, "without changing the cached route")
check(L.route_for("DAL2164", None, None)["plausible"] is True and L.route_for("NOR1", 35.0, -80.0) is None,
      "no position: plausible; no route: None")
check(cf.route_plausible([(33.64, -84.43), (35.88, -78.79)], 36.9, -79.0) is True,
      "about 60 nm off a short leg: within 100 nm")
check(cf.route_plausible([(33.64, -84.43), (35.88, -78.79)], 38.5, -78.8) is False,
      "about 160 nm past the end of a short leg: not")
check(cf.route_plausible([(40.64, -73.78), (33.94, -118.41)], 33.5, -96.0) is True,
      "a long leg allows 20% of its length (~430 nm on JFK-LAX)")

# the leg being flown (the app's rule too: tests/test_app_netcache.py)
import json as _json
for c in _json.loads((root / "tests/fixtures/route-legs.json").read_text()):
    points = [tuple(p) if p else None for p in c["stops"]]
    got = cf.route_leg(points, c["at"][0], c["at"][1], c["track"], c["vrate"])
    check(got == (c["fits"], c["leg"]), "leg: %s (%s)" % (c["name"], got))
cut = L.route_for("MUL1", 34.5, -100.0, 270, 0)
check(cut["codes"] == "RDU → LAX" and len(cut["stops"]) == 2 and cut["plausible"] is True
      and L.routes["MUL1"]["codes"] == "ATL → RDU → LAX", "only the leg being flown is sent; the cached route stays whole")

# an omitted callsign stays queued and is asked again
Stub.hits.clear(); Stub.omit = {"UAL5"}
L.want_route("UAL5", 36.0, -79.0); L.want_route("UAL6", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check("UAL5" in L.route_queue and "UAL5" not in L.routes and L.routes.get("UAL6") is not None,
      "a callsign the relay left out stays queued; the rest are cached")
Stub.omit = set()
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check(Stub.hits[-1][2] == ["UAL5"] and L.routes.get("UAL5") is not None, "and is asked again next time")

# left out again and again: it moves to the back and waits longer, so newer
# callsigns are never crowded out of a batch
Stub.hits.clear(); Stub.omit = {"UAL7"}
L.want_route("UAL7", 36.0, -79.0); L.want_route("UAL8", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check(list(L.route_queue) == ["UAL7"] and L.route_misses["UAL7"][0] == 1, "UAL7 left out once")
L.want_route("UAL9", 36.0, -79.0)
check(list(L.route_queue) == ["UAL7", "UAL9"], "a newer callsign queues behind it")
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check(Stub.hits[-1][2] == ["UAL7", "UAL9"] and list(L.route_queue) == ["UAL7"]
      and L.route_misses["UAL7"][0] == 2, "asked again with the newer one; left out a second time")
L.want_route("UAL10", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check(Stub.hits[-1][2] == ["UAL10"], "within its longer wait it is skipped, and UAL10 goes alone")
check(list(L.route_queue) == ["UAL7"], "only UAL7 still waits")
Stub.omit = set()
clock[0] += cf.ROUTE_BATCH_S
L._flush_routes()
check(L.routes.get("UAL7") is not None and "UAL7" not in L.route_misses, "answered once its wait is over")

# the gap, whoever calls
Stub.hits.clear()
L.want_route("UAL123", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S - 1
L._flush_routes(); L._flush_routes()
check(Stub.hits == [] and "UAL123" in L.route_queue, "nothing asked within the gap after the last question")
clock[0] += 1
L._flush_routes(); L._flush_routes()
check(len(Stub.hits) == 1 and L.routes.get("UAL123") is not None, "one question once the gap has passed, not two")

# a refusal: wait ten minutes, keep the queue, cache nothing, log once
import contextlib
import io
Stub.hits.clear(); Stub.mode["routes"] = 403
L.want_route("AAL100", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S
out = io.StringIO()
with contextlib.redirect_stdout(out):
    L._flush_routes()
check(len(Stub.hits) == 1 and "AAL100" in L.route_queue and "AAL100" not in L.routes,
      "403: the queue kept, nothing cached as 'no route'")
check(out.getvalue().count("\n") == 1 and "refused (403)" in out.getvalue(), "the refusal is one journal line")
clock[0] += 599
L._flush_routes()
check(len(Stub.hits) == 1, "nothing asked for ten minutes after a 403")
clock[0] += 1
out = io.StringIO()
with contextlib.redirect_stdout(out):
    L._flush_routes()
check(len(Stub.hits) == 2 and out.getvalue() == "", "asked again after ten minutes; a second 403 is not logged again")

# Retry-After is honored
Stub.hits.clear(); Stub.mode["routes"] = 429; Stub.retry_after = "1200"
clock[0] += 600
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
clock[0] += 1199
L._flush_routes()
check(len(Stub.hits) == 1, "429 with Retry-After: 1200 -- nothing asked for 20 minutes")
Stub.hits.clear(); Stub.mode["routes"] = 503; Stub.retry_after = "300"
clock[0] += 1
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
check(len(Stub.hits) == 1 and "AAL100" in L.route_queue and "AAL100" not in L.routes
      and L.route_next == clock[0] + 300, "503 with Retry-After: 300 (every fetch failed at the relay): queue kept, 5 minutes")
Stub.retry_after = None

# other failures: a few minutes, still nothing cached
Stub.hits.clear()
clock[0] += 300
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
check(len(Stub.hits) == 1 and L.route_next == clock[0] + cf.ROUTE_FAILED_S, "503 without Retry-After: a few minutes")
Stub.mode["routes"] = 200
clock[0] += cf.ROUTE_FAILED_S
out = io.StringIO()
with contextlib.redirect_stdout(out):
    L._flush_routes()
check(L.routes.get("AAL100") is not None and not L.route_queue and "answering again" in out.getvalue(),
      "answered again: the kept callsign gets its route")
FakeRelay.base = f"http://127.0.0.1:{dead_port}"
L.want_route("SWA100", 36.0, -79.0)
clock[0] += cf.ROUTE_BATCH_S
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
check("SWA100" in L.route_queue and "SWA100" not in L.routes and L.route_next == clock[0] + cf.ROUTE_FAILED_S,
      "relay unreachable: queue kept, nothing cached, a few minutes' wait")
FakeRelay.base = f"http://127.0.0.1:{port}"

# reports off: no route source, nothing asked, the queue waits
Stub.hits.clear(); FakeRelay.on = False
clock[0] += cf.ROUTE_FAILED_S
L._flush_routes()
check(Stub.hits == [] and "SWA100" in L.route_queue, "relay off: routes are never asked of anything else")
FakeRelay.on = True

# owners
Stub.hits.clear()
L.want_owner("ae74e8"); L.want_owner("000001")
L._flush_owners()
paths = sorted(h[1] for h in Stub.hits)
check(paths == ["/v1/net/owner/000001", "/v1/net/owner/ae74e8"], "owners asked of the relay")
check(L.owners.get("ae74e8") == {"name": "United States Army", "country": "United States"}, "an owner from the relay's answer")
check("000001" in L.owners and L.owners["000001"] is None, "404 from the relay: not in the registry, remembered")
Stub.hits.clear(); Stub.mode["owner"] = 503
L.want_owner("a1b2c3")
L._flush_owners()
check([h[1] for h in Stub.hits] == ["/v1/net/owner/a1b2c3", "/v0/aircraft/a1b2c3"] and L.owners.get("a1b2c3") is not None,
      "the relay says adsbdb refused it: adsbdb itself, from this address")
Stub.hits.clear(); Stub.mode["owner"] = 403
L.want_owner("b2c3d4")
L._flush_owners()
check([h[1] for h in Stub.hits] == ["/v1/net/owner/b2c3d4", "/v0/aircraft/b2c3d4"] and L.owners.get("b2c3d4") is not None,
      "the relay will not serve this unit: adsbdb itself")
Stub.hits.clear(); Stub.mode["owner"] = 200
FakeRelay.on = False
L.want_owner("c0ffee")
L._flush_owners()
check([h[1] for h in Stub.hits] == ["/v0/aircraft/c0ffee"], "reports off: adsbdb itself, the relay never asked")
cf.RELAY = False; FakeRelay.on = True
check(cf.relay_on() is False, "STRATOSCAN_NET_RELAY=0 keeps everything direct")
# The services that ask the relay run as dynamic users: without the key's
# group they cannot see the key and quietly fall back to asking the public
# services themselves (found on a radar, 2026-10-09).
for name in ("stratoscan-network.service", "stratoscan-core.service"):
    svc = open(root / "deploy" / name).read()
    check("DynamicUser=yes" in svc and "SupplementaryGroups=stratoscan-relay" in svc,
          f"{name} may read the unit key, so it can sign for the relay's cache")
svc = "\n".join(l for l in open(root / "deploy" / "stratoscan-core.service").read().splitlines() if not l.startswith("#"))
check("network-online" not in svc, "the feed doesn't wait for the network at a start: the antenna needs none (#95)")
srv.shutdown()
print("core lookups checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
