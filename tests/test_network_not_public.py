#!/usr/bin/env python3
"""A public request gets no network aircraft by any route (2026-12-11).

The network's aircraft come from FlyItalyADSB for the radar's own screens.
Its terms don't allow them to be published again, and a radar's public address
is open to anyone, so nothing there may carry one: not the page, /api,
/network, the trails, nor the list of aircraft on file.

This runs the real gateway in front of the real core feed, network-compare
and sighting store. Between them stands a router for lighttpd, which passes a
request's headers on as they are (deploy/*.conf takes none away). One aircraft
is the antenna's and one the network's; at home both are there, and through
the gateway the network's is nowhere, whatever is asked and however it is
spelled.

Run: python3 tests/test_network_not_public.py
"""
import http.client
import http.server
import importlib.util
import json
import os
import pathlib
import re
import sys
import tempfile
import threading
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ.update(STATE_DIRECTORY=str(tmp), STRATOSCAN_CORE_LOOKUPS="0", STRATOSCAN_VISITS_DIR=str(tmp),
                  STRATOSCAN_AIRCRAFT_JSON=str(tmp / "aircraft.json"), STRATOSCAN_RECEIVER_JSON=str(tmp / "receiver.json"))
sys.path.insert(0, str(D))
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, D / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def serve(handler):
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv.server_address[1]


OURS, THEIRS = "abc001", "c0ffee"
RDU = {"lat": 35.8776, "lon": -78.7875}
antenna = [{"hex": OURS, "flight": "DAL1", "lat": 35.90, "lon": -78.80, "alt_baro": 9000, "seen": 1, "seen_pos": 1}]
network = [{"hex": THEIRS, "flight": "JBU2", "lat": 35.85, "lon": -78.70, "alt_baro": 4000, "gs": 200, "track": 90, "seen_pos": 3}]
(tmp / "aircraft.json").write_text(json.dumps({"now": 1, "aircraft": antenna}))
(tmp / "receiver.json").write_text(json.dumps(RDU))

nc, cf, ss, fg = (load("nc", "network-compare.py"), load("cf", "core-feed.py"),
                  load("ss", "sighting-store.py"), load("fg", "funnel-gateway.py"))


class Relay:
    asked = []

    @staticmethod
    def relay_on():
        return True

    @staticmethod
    def relay_fetch(method, path, body=None, timeout=0, limit=0, with_headers=False):
        Relay.asked.append(path)
        return 200, json.dumps({"ac": network, "age": 0}).encode(), {}


nc.heartbeat, nc.RELAY = Relay, True
nc.get_json = lambda url, **k: dict(RDU) if url == nc.LOCAL_RECEIVER else {"aircraft": antenna}
cf.FEED = cf.Feed(trails=False)
with ss.lock:
    ss.current()["ac"].update({OURS: {"t": 3, "n": 1}, THEIRS: {"g": 2}})
ports = {"/network": serve(nc.Handler), "/api/": serve(cf.Handler), "/sightings": serve(ss.Handler)}
cf.NETWORK_URL = "http://127.0.0.1:%d/network" % ports["/network"]


class Lighttpd(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        port = next((p for prefix, p in ports.items() if self.path.startswith(prefix)), None)
        if port is None:
            self.send_error(404)
            return
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
        c.request("GET", self.path, headers=dict(self.headers.items()))
        r = c.getresponse()
        body = r.read()
        self.send_response(r.status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


home = serve(Lighttpd)
fg.UPSTREAM = "http://127.0.0.1:%d" % home
public = serve(fg.Handler)


def get(port, path, headers={}):
    try:
        with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d%s" % (port, path), headers=headers), timeout=20) as r:
            return r.status, r.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


# ---- a stranger first, then the house, then a stranger again -------------------
AROUND = "/network/around?lat=35.9&lon=-78.8&half=100"
PUBLIC_ASKS = ["/network", "/network?x=1", "/network/", "/NETWORK", "/%6eetwork", "/network/stats", "/networkx",
               AROUND, "/network/around?lat=35.9&lon=-78.8&r=25", "/network/around/?lat=35.9&lon=-78.8", "/network/around",
               "/network/around?lat=x", "/Network/around?lat=35.9&lon=-78.8", "/api/aircraft", "/api/aircraft?network=1",
               "/api/aircraft?x=1&network=1", "/API/aircraft?network=1", "/api/%61ircraft?network=1", "/api/aircraft/?network=1",
               "/api/trails", "/api/trails?network=1", "/API/trails", "/sightings", "/sightings/", "/sightings/stats",
               "/sightings/year", "/sightings/unclassified", "/Sightings/unclassified"]
for path in PUBLIC_ASKS:
    get(public, path)
check(Relay.asked == [], "public requests cause no question to the relay at all")

code, body = get(home, "/api/aircraft?network=1")
check(code == 200 and {a["hex"] for a in json.loads(body)["aircraft"]} == {OURS, THEIRS} and json.loads(body)["counts"]["notHeard"] == 1,
      "at home the network's aircraft is in the feed")
check(THEIRS in get(home, "/network")[1] and THEIRS in get(home, AROUND)[1], "in /network and round the view")
# give both a trail of two points
cf.FEED.network_trails.d.clear()
for trails, hex_ in ((cf.FEED.trails, OURS), (cf.FEED.network_trails, THEIRS), (cf.FEED.network_trails, OURS)):
    for i in range(2):
        trails.note(hex_, [cf._now() - 60 + 10 * i + (30 if trails is cf.FEED.trails else 0), 35.8 + 0.01 * i, -78.8, 9000])
trails = json.loads(get(home, "/api/trails")[1])["trails"]
check(set(trails) == {OURS, THEIRS} and len(trails[OURS]) == 4 and [q[0] for q in trails[OURS]] == sorted((q[0] for q in trails[OURS]), reverse=True),
      "and in the trails, where one aircraft's points from both are one trail, oldest first")
check(THEIRS in get(home, "/sightings")[1] and THEIRS in get(home, "/sightings/unclassified")[1], "and on file as seen by the network only")

leaks = [p for p in PUBLIC_ASKS if THEIRS in get(public, p)[1].lower() or "JBU2" in get(public, p)[1]]
check(not leaks, "through the gateway, in no answer of %d%s" % (len(PUBLIC_ASKS), "" if not leaks else ": " + ", ".join(leaks)))
leaks = [p for p in PUBLIC_ASKS if THEIRS in get(public, p, {"X-FR-Public": "", "x-fr-public": "0"})[1].lower()]
check(not leaks, "nor with a marker of the caller's own")
leaks = [p for p in PUBLIC_ASKS if THEIRS in get(home, p, {"X-FR-Public": "1"})[1].lower()
         and not p.lower().startswith("/sightings")]
check(not leaks, "and the services refuse by themselves, without the gateway's own second look" + ("" if not leaks else ": " + ", ".join(leaks)))

# ---- what the public does get ---------------------------------------------------
code, body = get(public, "/network")
d = json.loads(body)
check(code == 200 and d["ac"] == [] and d["public"] is True and d["stats"]["networkTotal"] == 1 and "error" not in d,
      "/network: the scorecard, no aircraft, marked public")
a1, a2 = get(public, AROUND), get(public, "/network/around?lat=51.5&lon=-0.1&half=9999")
check(a1 == a2 and a1[0] == 400 and json.loads(a1[1]) == nc.PUBLIC_REFUSAL, "/network/around: the same refusal whatever is asked")
d = json.loads(get(public, "/api/aircraft?network=1")[1])
check([a["hex"] for a in d["aircraft"]] == [OURS] and d["counts"] is None, "/api/aircraft: the antenna's aircraft only")
d = json.loads(get(home, "/api/aircraft?network=1", {"X-FR-Public": "1"})[1])
check(d["counts"]["notHeard"] is None, "where ?network=1 is ignored, not counted as none missed")
d = json.loads(get(public, "/api/trails")[1])["trails"]
check(list(d) == [OURS] and len(d[OURS]) == 2, "/api/trails: the antenna's own points only, even for an aircraft both have seen")
check(json.loads(get(public, "/sightings")[1]) == {OURS: {"total": 3, "nearby": None}}, "/sightings: what this radar heard")
check(json.loads(get(public, "/sightings/unclassified")[1]) == {"hexes": [], "remaining": 0}, "/sightings/unclassified: nothing")

# ---- the flights the household watches (#160) ------------------------------------
# Nothing answers there yet, so that the refusal comes first is read from the source.
check(all(get(public, p)[0] == 404 and get(home, p, {"X-FR-Public": "1"})[0] == 404 for p in ("/api/watch-list", "/api/Watch-list?x=1", "/api/watch-")),
      "/api/watch-: refused to the public by the gateway, and by the core feed itself")
src = open(cf.__file__).read().split("    def do_GET(self):")[1]
check(src.index('startswith("/api/watch-")') < src.index("if url.path =="), "before the core feed looks at any path it serves")

# the gateway's second look, if a service ever forgot
check(fg.public_network({"ac": network, "stats": {}}) == {"ac": [], "stats": {}, "public": True}
      and fg.public_core_feed({"aircraft": [{"hex": OURS, "source": "antenna"}, {"hex": THEIRS, "source": "network"}]})["aircraft"]
      == [{"hex": OURS, "source": "antenna"}], "the gateway leaves them out again itself")
check(nc.PUBLIC_MARKER == cf.PUBLIC_MARKER == fg.PUBLIC_MARKER, "all on the gateway's own marker")
confs = "\n".join(l for p in D.glob("*.conf") for l in p.read_text().splitlines() if not l.lstrip().startswith("#"))
check("set-request-header" not in confs and not re.search(r"proxy\.header[^\n]*X-FR", confs, re.I),
      "and lighttpd's configuration takes no request header away")

# ---- the page ---------------------------------------------------------------------
page = (ROOT / "index.html").read_text()
check("let networkPublic = PUBLIC_PAGE;" in page and "if (d.public) networkPublic = true;" in page,
      "the page knows it is public from its address, or from the radar's answer")
check("function networkDrawn() { return networkOn() && !networkPublic; }" in page
      and page.count("!networkDrawn() ||") == 3 and "const on = networkDrawn() && (viewLooksBeyondRing() || followUnheard());" in page,
      "there it draws no network aircraft and asks for none round the view")
check("...(networkPublic ? [] : [{\n    group: 'overlays', key: 'networkCompare'" in page, "does not offer the switch")
check("networkError = networkPublic ? null : (d.error || null);" in page
      and "networkError = networkPublic ? null : 'The comparison" in page and page.count("networkError = ") == 3,
      "and says nothing about errors in it")
check("adsb.lol" not in page.lower() and "FROM THE NETWORK" in page and "${creditHtml(networkCredit, networkCreditUrl())} ·" in page,
      "the page names no adsb.lol, and credits the source the radar passes on")
sub = re.search(r"key: 'networkCompare'.*?sub: '(.*?)',\n", page, re.S).group(1)
check(sub.rstrip(".").count(". ") <= 1 and "30 miles" in sub, "the setting says in two short sentences what it does and what is sent")
# Health reports bring the network's aircraft, so the screen has their switch
# (2026-12-11), in Device setup, and the hints point there.
check("${healthRow()}" in page and "deviceApi('/onboard/health', { method: 'POST'" in page
      and "act === 'health-toggle'" in page and "await loadHealth();" in page,
      "Device setup has a Health reports switch")
check("(Device setup or the setup page)" in sub and "SEE SETTINGS" in page and "SEE THE SETUP PAGE" in page, "and the setting and the map say where it is")

print("no network aircraft in public: checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
