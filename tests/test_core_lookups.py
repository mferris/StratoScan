#!/usr/bin/env python3
"""core-feed.py's route and owner lookups. Routes are asked of adsb.im
directly, on its terms (#118): plain http, a User-Agent with the project's
issue tracker, at most one question per 30 s, and a longer wait after a
refusal or failure, with the queue kept and nothing cached as "no route".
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

    def _reply(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        planes = json.loads(self.rfile.read(n) or b"{}").get("planes", [])
        Stub.hits.append(("POST", self.path, [p["callsign"] for p in planes]))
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
        airports = {"ATL": {"name": "Hartsfield Jackson Atlanta International Airport", "icao": "KATL",
                            "iata": "ATL", "location": "Atlanta"},
                    "RDU": {"name": "Raleigh Durham International Airport", "icao": "KRDU",
                            "iata": "RDU", "location": "Raleigh/Durham"},
                    "XNOI": {"name": "Somewhere Strip", "icao": "KXYZ", "iata": "", "location": "Somewhere"},
                    "XNONE": {"name": "Nameless Field", "location": ""}}
        routes = []
        for p in planes:
            cs = p["callsign"]
            if cs == "NOROUTE":
                continue
            if cs == "ONESTOP":
                routes.append({"callsign": cs, "plausible": True, "_airports": [airports["ATL"]]})
            elif cs == "ODD1":
                routes.append({"callsign": cs, "plausible": True,
                               "_airports": [airports["XNOI"], airports["XNONE"]]})
            else:
                routes.append({"callsign": cs, "plausible": cs != "IMPL1",
                               "_airport_codes_iata": "ATL-RDU",
                               "_airports": [airports["ATL"], airports["RDU"]]})
        self._reply(200, routes)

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
    "STRATOSCAN_ROUTE_API": f"http://127.0.0.1:{port}/api/0/routeset",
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
    def relay_fetch(method, path, body=None, timeout=5, limit=1 << 20):
        req = urllib.request.Request(FakeRelay.base + path, data=body, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read(limit + 1)
        except urllib.error.HTTPError as e:
            return e.code, e.read(65536)


cf.heartbeat = FakeRelay
cf.RELAY = True
L = cf.Lookups()
check(cf.relay_on() is True, "with reports on, owner lookups go through the relay")

# routes: straight to adsb.im, whatever the relay switch says
clock = [1000.0]
cf._mono = lambda: clock[0]
check(cf.ROUTE_API == f"http://127.0.0.1:{port}/api/0/routeset", "STRATOSCAN_ROUTE_API still overrides the address")
src = (root / "deploy" / "core-feed.py").read_text()
check('"http://adsb.im/api/0/routeset"' in src, "adsb.im over plain http, as its terms ask")
check("https://github.com/mferris/StratoScan/issues" in cf.USER_AGENT and "@" not in cf.USER_AGENT,
      "the User-Agent gives the public issue tracker as the contact, no address")
check("RELAY_ROUTES_PATH" not in src and "/v1/net/routes" not in src, "routes are never asked of the relay")
check(cf.ROUTE_BATCH_S >= 30, "callsigns are gathered for at least 30 s per question")

L.want_route("DAL2164", 35.85, -78.75); L.want_route("NOROUTE", 35.8, -78.7)
L.want_route("ONESTOP", 35.8, -78.7); L.want_route("ODD1", 35.8, -78.7); L.want_route("IMPL1", 35.8, -78.7)
L._flush_routes()
check([h[:2] for h in Stub.hits] == [("POST", "/api/0/routeset")]
      and Stub.hits[-1][2] == ["DAL2164", "NOROUTE", "ONESTOP", "ODD1", "IMPL1"],
      "the batch goes to adsb.im, not the relay, with the relay on")
check(Stub.agents[-1] == cf.USER_AGENT, "the question carries the User-Agent")
check(L.routes.get("DAL2164") == {
    "text": "Atlanta → Raleigh/Durham", "codes": "ATL → RDU",
    "stops": [{"code": "ATL", "city": "Atlanta", "name": "Hartsfield Jackson Atlanta International Airport"},
              {"code": "RDU", "city": "Raleigh/Durham", "name": "Raleigh Durham International Airport"}],
    "plausible": True}, "a route: cities as text, IATA codes, and every stop")
odd = L.routes.get("ODD1")
check(odd and odd["codes"] == "KXYZ → ?" and odd["text"] == "Somewhere → ?"
      and odd["stops"][1] == {"code": None, "city": None, "name": "Nameless Field"},
      "no IATA: the ICAO code; neither: '?', and a missing city is '?' in the text")
check(L.routes.get("IMPL1", {}).get("plausible") is False, "an implausible route says so")
check("NOROUTE" in L.routes and L.routes["NOROUTE"] is None and "ONESTOP" in L.routes and L.routes["ONESTOP"] is None,
      "no route, or only one stop: remembered as none")
check(not L.route_queue, "the queue is empty once answered")

# the 30 s gap, whoever calls
Stub.hits.clear()
L.want_route("UAL123", 36.0, -79.0)
clock[0] += 29
L._flush_routes(); L._flush_routes()
check(Stub.hits == [] and "UAL123" in L.route_queue, "nothing asked within 30 s of the last question")
clock[0] += 1
L._flush_routes(); L._flush_routes()
check(len(Stub.hits) == 1 and L.routes.get("UAL123") is not None, "one question once 30 s have passed, not two")

# a refusal: wait ten minutes, keep the queue, cache nothing, log once
import contextlib
import io
Stub.hits.clear(); Stub.mode["routes"] = 403
L.want_route("AAL100", 36.0, -79.0)
clock[0] += 30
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

# Retry-After is honoured (above the 30 s floor, below the cap)
Stub.hits.clear(); Stub.mode["routes"] = 429; Stub.retry_after = "1200"
clock[0] += 600
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
clock[0] += 1199
L._flush_routes()
check(len(Stub.hits) == 1, "429 with Retry-After: 1200 -- nothing asked for 20 minutes")
Stub.retry_after = None

# other failures: a shorter wait, still nothing cached
Stub.hits.clear(); Stub.mode["routes"] = 503
clock[0] += 1
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
check(len(Stub.hits) == 1 and "AAL100" in L.route_queue and "AAL100" not in L.routes, "503: queue kept, nothing cached")
clock[0] += cf.ROUTE_FAILED_S - 1
L._flush_routes()
check(len(Stub.hits) == 1, "a few minutes' wait after a 503")
Stub.mode["routes"] = 200
clock[0] += 1
out = io.StringIO()
with contextlib.redirect_stdout(out):
    L._flush_routes()
check(L.routes.get("AAL100") is not None and not L.route_queue and "answering again" in out.getvalue(),
      "answered again: the kept callsign gets its route")
saved_api = cf.ROUTE_API
cf.ROUTE_API = f"http://127.0.0.1:{dead_port}/api/0/routeset"
L.want_route("SWA100", 36.0, -79.0)
clock[0] += 30
with contextlib.redirect_stdout(io.StringIO()):
    L._flush_routes()
check("SWA100" in L.route_queue and "SWA100" not in L.routes and L.route_next == clock[0] + cf.ROUTE_FAILED_S,
      "adsb.im unreachable: queue kept, nothing cached, a few minutes' wait")
cf.ROUTE_API = saved_api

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
# services themselves (found live on RDU, 2026-10-09).
for name in ("stratoscan-network.service", "stratoscan-core.service"):
    svc = open(root / "deploy" / name).read()
    check("DynamicUser=yes" in svc and "SupplementaryGroups=stratoscan-relay" in svc,
          f"{name} may read the unit key, so it can sign for the relay's cache")
srv.shutdown()
print("core lookups checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
