#!/usr/bin/env python3
"""The network's aircraft on the radar come only from the StratoScan relay
(2026-12-11), through network-compare.py.

- Nothing on the radar asks an aircraft network itself any more.
- The relay is never told a place finer than half a degree, and the circle
  asked for still holds the whole ring, or the whole view, round the real one.
- Nor is it told more by the questions together: they are the same from
  everywhere in one half-degree area.
- A view too wide for one circle is a grid of them that leaves no gap.
- One stream of questions, each circle at most every 15 s (a wide view's every
  55 s), and none while the relay's Retry-After runs.
- A screen that keeps asking gets a new answer every time, not every second.
- With health reports off there is no comparison, and the answers say so.
- The signature covers the path, not the query.
(What the public address gets is tests/test_network_not_public.py.)

Run: python3 tests/test_network_around.py
"""
import http.client
import importlib.util
import json
import math
import os
import pathlib
import re
import sys
import tempfile
import threading
import time
import urllib.error

os.environ["STATE_DIRECTORY"] = tempfile.mkdtemp()
root = pathlib.Path(__file__).resolve().parent.parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, root / "deploy" / file)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


nc = load("nc", "network-compare.py")
fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


sample = [
    {"hex": "A1B2C3", "flight": "UAL123 ", "lat": 36.1, "lon": -79.2, "alt_baro": 35000, "gs": 450, "track": 90,
     "seen_pos": 1.5, "t": "B738", "r": "N123UA", "squawk": "1200", "baro_rate": -500, "category": "A3"},
    {"hex": "~c0ffee1", "lat": 36.2, "lon": -79.1},        # a placeholder address: dropped
    {"hex": "a3d3f6", "lat": None, "lon": -79.0},          # no position: dropped
    {"hex": "abcdef", "lat": 35.9, "lon": -78.9, "geom_rate": 200},
]
SOURCE = {"id": "flyitalyadsb", "name": "FlyItalyADSB", "url": "https://flyitalyadsb.com",
          "credit": "Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0"}


class FakeRelay:
    """Stands in for heartbeat.py: whether the relay is on, and its answers."""
    on, asked, answer, delay = True, [], None, 0
    ac = sample

    @staticmethod
    def relay_on():
        return FakeRelay.on

    @staticmethod
    def relay_fetch(method, path, body=None, timeout=0, limit=0, with_headers=False):
        FakeRelay.asked.append((method, path))
        time.sleep(FakeRelay.delay)
        a = FakeRelay.answer
        if isinstance(a, Exception):
            raise a
        if a:
            return a
        return 200, json.dumps({"now": 1, "ac": FakeRelay.ac, "total": len(FakeRelay.ac), "age": 0, "stale": False,
                                "source": SOURCE}).encode(), {}


def reset():
    nc._tiles.update(discs={}, calls=[], busy=set(), fetching=False)
    nc._hold.update(until=0.0, reason=None)
    FakeRelay.asked.clear()
    FakeRelay.on, FakeRelay.answer, FakeRelay.delay = True, None, 0


def settle():
    for _ in range(200):
        if not nc._tiles["fetching"]:
            return
        time.sleep(0.02)


ASK = re.compile(r"/v1/net/aircraft\?near=(-?[\d.]+),(-?[\d.]+),(\d+)&max_age=(\d+)$")


def questions():
    return [tuple(float(x) for x in ASK.match(p).groups()) for _, p in FakeRelay.asked]


nc.heartbeat = FakeRelay
nc.RELAY = True
nc.TILE_PACE_S = 0
nc.TILE_IN_THREAD = False
RDU = (35.8776, -78.7875)

# ---- what is asked --------------------------------------------------------------
src = (root / "deploy" / "network-compare.py").read_text()
code = src[src.index('"""\n', 30) + 4:]                   # past the docstring
check("api.adsb.lol" not in src and not re.search(r"https://(?!github\.com)", code) and "/v1/net/disc" not in src,
      "network-compare.py names no aircraft network's address and hands no discs up")
check(code.count("relay_fetch(") == 1, "one place asks the relay")

out = nc.around_payload(*RDU, 100, now=1000.0)
check([m for m, _ in FakeRelay.asked] == ["GET"] and ASK.match(FakeRelay.asked[0][1]), "a view is one question to the relay")
check(questions()[0][:2] == (36.0, -79.0), "round a place to half a degree: %s" % (questions()[0],))
check(questions()[0][3] == 15, "at most 15 s old")
check([a["hex"] for a in out["ac"]] == ["a1b2c3", "abcdef"], "real 24-bit addresses with a position only, lower case")
a = out["ac"][0]
check(a["flight"] == "UAL123" and a["type"] == "B738" and a["reg"] == "N123UA" and a["vrate"] == -500 and a["alt"] == 35000,
      "the fields the page draws survive")
check(out["ac"][1]["vrate"] == 200, "geom_rate is the fallback vertical rate")
check(out["covered"] == 130 and out["answered"] == 1 and out["pending"] == 0 and not out["partial"] and out["fetched"] == 0.0,
      "the answer says how far it reaches and that it is whole")
check(out["source"] == "FlyItalyADSB" and out["credit"] == SOURCE["credit"], "and whose data it is")

bad = []
for lat10 in range(-840, 841, 73):
    for lon10 in range(-1800, 1801, 97):
        for half in (3, 25, 100, 123, 190):
            lat, lon = lat10 / 10 + 0.0776, lon10 / 10 * 0.999
            (c,), reach = nc.view_circles(lat, lon, half)
            off = nc.haversine(lat, lon, c[0], c[1])[0]
            assert off <= nc.PLACE_SLACK_NM
            if (c[0] * 2) % 1 or (c[1] * 2) % 1 or not (1 <= c[2] <= 269) or off + reach > c[2] + 1e-6 \
                    or reach != int(max(25, min(250, half * 1.3))) or not -180 <= c[1] <= 180:
                bad.append((lat, lon, half, c))
check(not bad, "anywhere on Earth, a view's circle is round a half-degree place, within 269 nm, and holds the view %s" % bad[:2])
check(nc.place(-0.1, 179.9) == (0.0, -180.0) and "-0" not in "%g,%g" % nc.place(-0.1, -0.1), "never -0, and the date line wraps")

# Every question is the same from everywhere in one half-degree area
# (2026-12-11): its size used to say how far the radar was from the rounded
# place, and a wide view's circles, laid round the real one, the rest.
cell = [(35.76 + 0.48 * i / 12, -79.24 + 0.48 * j / 12) for i in range(13) for j in range(13)] + [RDU]


def all_questions(lat, lon):
    reset()
    nc.around_payload(lat, lon, 25, now=500.0)
    for i, half in enumerate((30, 40, 60, 95, 100, 110, 123, 150, 190, 191, 300, 600, 900)):     # zooming out at home
        nc._tiles["calls"].clear()
        nc.around_payload(lat, lon, half, now=501.0 + i)
    return [nc.circle(lat, lon, nc.RADIUS_NM)] + questions()


told = {tuple(all_questions(*at)) for at in cell}
check(len(told) == 1 and len(next(iter(told))) > 20, "everywhere in one half-degree area the questions are identical (%d kinds)" % len(told))
check(nc.place(35.7476, -78.79) == nc.place(round(35.7476, 2), -78.79), "and the ring and a view name the same place at its edge")
check(nc.circle(36.0, -79.0, 25) == (36.0, -79.0, 47), "the room for the rounding is always added whole")
reset()
out = nc.around_payload(*RDU, 100, now=1000.0)

# ---- how often ------------------------------------------------------------------
n = len(FakeRelay.asked)
again = nc.around_payload(*RDU, 100, now=1010.0)
check(len(FakeRelay.asked) == n and again["fetched"] == 10.0, "the same view within 15 s: nothing asked")
check(again["ac"][0]["seen_pos"] == 11.5, "and each position's age is as of this answer, not the relay's")
nc.around_payload(35.95, -78.9, 95, now=1011.0)
check(len(FakeRelay.asked) == n, "a view moved or zoomed a little, still inside that circle: nothing asked")
nc.around_payload(*RDU, 100, now=1015.5)
check(len(FakeRelay.asked) == n + 1, "after 15 s it is asked for again")
far = nc.around_payload(40.7, -74.0, 30, now=1016.0)
check(len(FakeRelay.asked) == n + 2 and far["ac"] == [] and far["answered"] == 1, "another place is asked at once, cut to the view")

reset()
for i in range(30):
    nc.around_payload(10 + i * 2, 0, 50, now=2000.0 + i * 0.1)
check(len(FakeRelay.asked) == nc.TILE_CALLS and nc.TILE_CALLS * 60 / nc.TILE_WINDOW_S < 45,
      "however the view moves, %d questions in %d s at most, well under the relay's 60 a minute" % (nc.TILE_CALLS, nc.TILE_WINDOW_S))
check(nc.around_payload(80, 0, 50, now=2005.0) is None, "and past that the page is told to try again (429)")

# ---- a wide view ------------------------------------------------------------------
gaps, worst = [], 0
# the middles of areas, and near their corners, where the rounding moves a view most
for lat, lon in [(la + d, lo) for la in (-75, -60, -36, -10, 0, 12.5, 36, 48, 60, 70) for d, lo in ((0, -79.0), (0.245, -78.755), (-0.245, -79.245))]:
    for half in (191, 300, 900):
        circles, reach = nc.view_circles(lat, lon, half)
        if len(circles) > 9 or any((c[0] * 2) % 1 or (c[1] * 2) % 1 or c[2] != 269 for c in circles):
            gaps.append((lat, half, "grid"))
        for r in range(0, reach + 1, 15):
            for brg in range(0, 360, 5):
                b, d = math.radians(brg), r / 3440.065
                p1 = math.radians(lat)
                p2 = math.asin(math.sin(p1) * math.cos(d) + math.cos(p1) * math.sin(d) * math.cos(b))
                lo = math.radians(lon) + math.atan2(math.sin(b) * math.sin(d) * math.cos(p1),
                                                         math.cos(d) - math.sin(p1) * math.sin(p2))
                near = min(nc.haversine(math.degrees(p2), math.degrees(lo), c[0], c[1])[0] for c in circles)
                worst = max(worst, near)
                if near > 269:
                    gaps.append((lat, half, r, brg, round(near)))
check(not gaps, "a wide view's circles leave no gap within its reach (farthest point %.0f nm from a center) %s" % (worst, gaps[:3]))
reset()
wide = nc.around_payload(*RDU, 900, now=3000.0)
check(wide["discs"] == 9 and wide["answered"] == 9 and wide["covered"] == 495 and len(FakeRelay.asked) == 9
      and {q[3] for q in questions()} == {55.0}, "900 nm out: nine questions, each up to 55 s old, covering 495 nm")
check([a["hex"] for a in wide["ac"]] == ["a1b2c3", "abcdef"], "the same aircraft in several circles is one aircraft")
nc.around_payload(*RDU, 900, now=3050.0)
check(len(FakeRelay.asked) == 9, "asked again within a minute: nothing more")
nc.around_payload(*RDU, 900, now=3061.0)
check(len(FakeRelay.asked) == 18, "and after it, the nine again")

# In the background, as on the unit.
reset()
nc.TILE_IN_THREAD = True
FakeRelay.delay = 0.05
t0 = time.monotonic()
first = nc.around_payload(*RDU, 900)
check(first["pending"] == 9 and first["ac"] == [] and time.monotonic() - t0 < 0.5, "a new wide view answers at once: nine circles pending")
other = nc.around_payload(0, 0, 900)
check(other is None, "another wide view meanwhile starts no second stream")
settle()
check(len(FakeRelay.asked) == 9 and nc.around_payload(*RDU, 900)["answered"] == 9, "a moment later the view is whole")
reset()
FakeRelay.delay = 0.1
one = nc.around_payload(*RDU, 100)
check(one["answered"] == 1 and one["pending"] == 0, "a view of one circle waits for a quick relay, so the first answer has it")
reset()
FakeRelay.delay = nc.TILE_WAIT_S + 0.6
t0 = time.monotonic()
slow = nc.around_payload(*RDU, 100)
check(slow["pending"] == 1 and time.monotonic() - t0 < nc.TILE_WAIT_S + 0.4, "and not for a slow one: pending after %.0f s (#86)" % nc.TILE_WAIT_S)
settle()

# ---- when the relay says no ---------------------------------------------------------
nc.TILE_IN_THREAD = False


def away(fn):
    try:
        fn()
    except nc.NetworkAway as e:
        return e.reason
    return None


reset()
nc.around_payload(*RDU, 100, now=4000.0)
FakeRelay.answer = (503, b'{"error":"busy","reason":"busy"}', {"Retry-After": "40"})
kept = nc.around_payload(*RDU, 100, now=4020.0)
check(len(kept["ac"]) == 2 and kept["reason"] == "busy" and kept["error"] == "The public network is busy.",
      "503: the last answer stays, and says the network is busy")
n = len(FakeRelay.asked)
check(away(lambda: nc.around_payload(0, 0, 900, now=4021.0)) == "busy" and len(FakeRelay.asked) == n,
      "nothing is asked, for any view, while its Retry-After runs")
check(away(lambda: nc.compare(*RDU) if not setattr(nc, "get_json", lambda *a, **k: {"aircraft": []}) else None) == "busy"
      and len(FakeRelay.asked) == n, "nor for the ring")
check(35 < nc._hold["until"] - time.monotonic() <= 40, "for the 40 s it named")
check(away(lambda: nc.around_payload(*RDU, 100, now=4000.0 + nc.TILE_KEEP_S + 1)) == "busy",
      "and after %d s the old aircraft are no longer shown" % nc.TILE_KEEP_S)
for answer, reason, low, high in (
        ((429, b"{}", {}), "busy", 10, 15), ((503, b'{"reason":"quota"}', {"Retry-After": "86400"}), "quota", 500, 600),
        ((503, b'{"reason":"unconfigured"}', {"Retry-After": "300"}), "unconfigured", 200, 300),
        ((404, b"<html>", {}), "busy", 10, 15), ((200, b"[1]", {}), "busy", 10, 15),
        ((503, b'{"reason":["odd"]}', {"Retry-After": "nan"}), "busy", 10, 15),
        (urllib.error.URLError("no route"), "unreachable", 10, 15), (http.client.IncompleteRead(b""), "unreachable", 10, 15)):
    reset()
    FakeRelay.answer = answer
    got = away(lambda: nc.relay_aircraft((36.0, -79.0, 50), 60))
    left = nc._hold["until"] - time.monotonic()
    check(got == reason and low <= left <= high, "%s: %s, quiet for %.0f s" % (answer if isinstance(answer, Exception) else answer[:2], got, left))
reset()
FakeRelay.answer = (429, b"{}", {})
nc.TILE_IN_THREAD = False
away(lambda: nc.around_payload(*RDU, 900, now=5000.0))
check(len(FakeRelay.asked) == 1, "a wide view stops at the first refusal, not nine of them")

# ---- the ring comparison -------------------------------------------------------------
reset()
check(nc.circle(35.88, -78.79, nc.RADIUS_NM)[:2] == (36.0, -79.0) and nc.circle(35.88, -78.79, nc.RADIUS_NM)[2] <= 50,
      "the ring is asked for round the half-degree place, wide enough for the real one")
mine = [{"hex": "abc001", "lat": 35.9, "lon": -78.8, "seen_pos": 0.4}, {"hex": "abc002", "lat": 36.4, "lon": -78.8, "seen_pos": 0.5}]
theirs = [{"hex": "abc001", "lat": 35.9, "lon": -78.8, "seen_pos": 33.0, "alt_baro": 9000},      # heard
          {"hex": "abc002", "lat": 36.1, "lon": -78.8, "seen_pos": 40.0, "alt_baro": 9000},      # heard, and out of the ring by now
          {"hex": "abc003", "lat": 35.8, "lon": -78.7, "seen_pos": 31.0, "alt_baro": 1200},      # missed
          {"hex": "abc004", "lat": 36.5, "lon": -79.4, "seen_pos": 31.0, "alt_baro": 1200}]      # beyond the ring
nc.get_json = lambda url, **k: ({"lat": 35.8776, "lon": -78.7875} if url == nc.LOCAL_RECEIVER else {"aircraft": mine})
FakeRelay.ac, real = theirs, sample
FakeRelay.answer = (200, json.dumps({"ac": theirs, "age": 30, "source": {"name": "Another\nNetwork", "credit": "x" * 999}}).encode(), {})
nc._source.update(name=nc.SOURCE_NAME, credit=nc.SOURCE_CREDIT)
nc._store = nc.fresh_store()
p = nc.build_payload()
check(questions()[0][3] == 55, "up to 55 s old")
check([a["hex"] for a in p["ac"]] == ["abc003"] and p["network"] == 3 and p["mine"] == 1,
      "cut to the ring; an aircraft heard here that has since left the ring is not called missed")
check(p["stats"]["heard"] == 2 and p["stats"]["networkTotal"] == 3, "and counts as heard in the scorecard")
check(p["stats"]["medianAgeNetwork"] in (3.0, 10.0), "the network's freshness leaves out how long the relay kept its copy")
check(p["source"] == "FlyItalyADSB" and p["credit"] == nc.SOURCE_CREDIT, "a malformed source changes nothing; the credit has a default")

# ---- over HTTP -------------------------------------------------------------------------
srv = nc.http.server.ThreadingHTTPServer(("127.0.0.1", 0), nc.Handler)
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()


def get(path):
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("GET", path)
    r = c.getresponse()
    body = json.loads(r.read())
    c.close()
    return r.status, body


reset()
FakeRelay.ac = sample
code_, d = get("/network")
check(code_ == 200 and "public" not in d and d["credit"] == SOURCE["credit"] and isinstance(d["ac"], list), "/network answers")
check(get("/network/around?lat=35.9&lon=-78.8&half=100")[0] == 200 and get("/network/around?lat=35.9&lon=-78.8&r=130")[1]["covered"] == 130,
      "/network/around takes half, or an older caller's r")
check(get("/network/around?lat=x&lon=1")[0] == 400 and get("/network/around?lat=91&lon=1")[0] == 400
      and get("/network/around?lat=1&lon=1&half=nan")[0] == 400, "and refuses nonsense")
n = len(FakeRelay.asked)
FakeRelay.on = False
code_, d = get("/network")
check(code_ == 200 and d["ac"] == [] and d["reason"] == "off" and "health reports" in d["error"] and d["stats"]["samples"] >= 1,
      "health reports off: no aircraft, the scorecard so far, and a sentence saying why")
code_, d = get("/network/around?lat=35.9&lon=-78.8&half=100")
check(code_ == 503 and d["reason"] == "off" and d["error"] == nc.WORDS["off"] and len(FakeRelay.asked) == n,
      "the same round a view, and nothing is asked of anyone")
FakeRelay.on = True
nc._cache["at"] = time.time() - nc.NETWORK_KEEP_S - 5
FakeRelay.answer = (503, b'{"reason":"quota"}', {"Retry-After": "600"})
code_, d = get("/network")
check(code_ == 200 and d["stale"] and d["ac"] == [] and d["reason"] == "quota" and d["stats"]["ready"],
      "the network away for long: the scorecard stays, old aircraft do not")

# ---- a screen that keeps asking (2026-12-11) ----------------------------------------------
# The whole way, on a clock 40 times as fast: the page's own intervals, the
# service in its threads, and a relay that, as the real one does, keeps its
# copy dated from when the fetch landed, and takes no max_age under 15.
class Fast:
    began = time.time()
    time = staticmethod(lambda: Fast.began + (time.time() - Fast.began) * 40)
    monotonic = staticmethod(lambda: time.monotonic() * 40)
    sleep = staticmethod(lambda s: time.sleep(s / 40))


class CopyRelay:
    copies, fetched = {}, 0
    relay_on = staticmethod(lambda: True)

    @staticmethod
    def relay_fetch(method, path, **k):
        lat, lon, nm, max_age = ASK.match(path).groups()
        at = CopyRelay.copies.get((lat, lon))
        if at is None or Fast.time() - at > max(15, int(max_age)):
            Fast.sleep(0.4)                                  # the fetch
            at = CopyRelay.copies[(lat, lon)] = Fast.time()
            CopyRelay.fetched += 1
        age = Fast.time() - at
        return 200, json.dumps({"ac": [dict(sample[3], seen_pos=round(age, 1))], "age": age}).encode(), {}


page = (root / "index.html").read_text()


def every(pattern):
    n = 1
    for part in re.search(pattern, page).group(1).split("*"):
        n *= int(part)
    return n / 1000


def ask_repeatedly(path, period, times):
    """How many fetches each ask after the first causes, by the time of the next."""
    reset()
    nc._cache.update(at=0.0, payload=None, worker=None, failed_at=0.0, reason=None)
    CopyRelay.copies, CopyRelay.fetched = {}, 0
    start, counts = time.monotonic(), []
    for i in range(times):
        time.sleep(max(0, start + i * period / 40 - time.monotonic()))
        assert get(path)[0] == 200
        time.sleep(0.2)                                    # 8 s: let a wide view's stream end
        counts.append(CopyRelay.fetched)
    return [b - a for a, b in zip(counts, counts[1:])]


nc.heartbeat, nc.time, nc.TILE_IN_THREAD, nc.TILE_PACE_S = CopyRelay, Fast, True, 0.2
single = every(r"const VIEW_FEED_SINGLE_MS = ([\d *]+);")
got = ask_repeatedly("/network/around?lat=35.88&lon=-78.79&half=60", single, 6)
check(got == [1] * 5, "a view of one circle asked for every %d s is new every time: %s" % (single, got))
got = ask_repeatedly("/network", every(r"const NETWORK_POLL_MS = ([\d *]+);"), 4)
check(got == [1] * 3, "so is the ring, every minute: %s" % got)
got = ask_repeatedly("/network/around?lat=35.88&lon=-78.79&half=300", every(r"const VIEW_FEED_TILED_MS = ([\d *]+);"), 4)
check(got == [4] * 3, "and all four circles of a wide view: %s" % got)
nc.heartbeat, nc.time, nc.TILE_IN_THREAD = FakeRelay, time, False
srv.shutdown()

# ---- the signature --------------------------------------------------------------------
hb = load("hb", "heartbeat.py")
signed, sent = [], []
hb.RELAY_URL = "https://relay.example.com"     # the source names none
hb.load_key = lambda create=True: "key"
hb.sign_headers = lambda key, method, path, body, ts=None: signed.append((method, path)) or {"X-FR-Sig": "s"}


class Answer:
    status, headers = 200, {"Retry-After": "7"}

    def read(self, n=None):
        return b"{}"

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


hb.urllib.request.urlopen = lambda req, timeout=0: sent.append(req.full_url) or Answer()
hb.relay_fetch("GET", "/v1/net/aircraft?near=36,-79,60&max_age=15")
hb.relay_fetch("POST", "/v1/routes", b"{}")
check(signed == [("GET", "/v1/net/aircraft"), ("POST", "/v1/routes")] and sent[0].endswith("/v1/net/aircraft?near=36,-79,60&max_age=15"),
      "relay_fetch signs the path without its query and sends it whole")

print("network around checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
