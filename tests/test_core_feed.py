#!/usr/bin/env python3
"""deploy/core-feed.py: the labeled feed every screen reads (roadmap 1.8).

Runs the real service on a spare port against fixture files and a fake
network-compare, with the third-party lookups switched off, and checks what
it serves: labels by the page's rules, nothing that could locate the
receiver, correct counts, the network merged only when asked (and cached),
and no way to write.

Hidden aircraft (#151, #152): every aircraft carries dbFlags, joined from its
own record, the installed database and the radar's own list of hidden
addresses; a hidden one has no notable reason; /api/flags answers for
addresses no longer in the list.
"""
import gzip
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
CORE = os.path.join(HERE, "..", "deploy", "core-feed.py")
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


HOME = (35.7801, -78.6389)          # a receiver position that must never appear in the output
AIRCRAFT = {"now": 0, "aircraft": [
    {"hex": "ae74e8", "flight": "ZEUS41  ", "lat": 35.80, "lon": -78.70, "alt_baro": 800, "gs": 97,
     "track": 315, "r_dst": 3.4, "r_dir": 290.1, "seen": 1, "seen_pos": 1, "category": "A7"},
    {"hex": "000001", "flight": "ZEUS44  ", "lat": 35.75, "lon": -78.60, "alt_baro": 900, "seen": 1},
    {"hex": "a1b2c3", "flight": "DAL2164 ", "lat": 35.85, "lon": -78.75, "alt_baro": 1175, "gs": 132,
     "baro_rate": -704, "squawk": "4611", "r_dst": 6.0, "r_dir": 300.0, "seen": 0.2},
    {"hex": "a3d4e5", "flight": "N30521  ", "lat": 36.30, "lon": -78.00, "alt_baro": 7400, "seen": 2},   # ~40 nm: outside the ring
    {"hex": "a3711a", "lat": 35.79, "lon": -78.65, "alt_baro": "ground", "seen": 3},
    {"hex": "a00001", "flight": "00000000", "lat": 35.70, "lon": -78.55, "alt_baro": 2000, "seen": 1},
    {"hex": "a99999", "flight": "UAL1", "lat": 35.78, "lon": -78.64, "alt_baro": 3000, "seen": 90},       # stale
    # Hidden aircraft, all outside the ring so the counts above stand: LADD in
    # the installed database (one of them in a military block), PIA on the
    # radar's own list only, and LADD on readsb's own record.
    {"hex": "a000a1", "flight": "N12345  ", "lat": 36.40, "lon": -78.00, "alt_baro": 9000, "seen": 1},
    {"hex": "ae0001", "flight": "RCH001  ", "lat": 36.41, "lon": -78.00, "alt_baro": 9000, "seen": 1},
    {"hex": "a0f0a1", "lat": 36.42, "lon": -78.00, "alt_baro": 9000, "seen": 1},
    {"hex": "a000c3", "lat": 36.43, "lon": -78.00, "alt_baro": 9000, "seen": 1, "dbFlags": 8},
    {"hex": "ae0002", "flight": "RCH002  ", "lat": 36.44, "lon": -78.00, "alt_baro": 9000, "seen": 1, "dbFlags": 1},
]}
# The installed database: element 2 of a row is its flags ("0001" LADD,
# "0010" PIA, "10" military).
SHARD_A = {"000A1": ["N12345", "A388", "0001", None], "E0001": ["00-0001", "C17", "0001", None],
           "E0002": ["00-0002", "C17", "10", None], "000D4": [None, None, "0010", None]}
NETWORK = {"ac": [
    {"hex": "a1b2c3", "flight": "DAL2164", "lat": 35.85, "lon": -78.75, "alt": 1100},    # heard: must not repeat
    {"hex": "c0ffee", "flight": "JBU2084", "lat": 35.70, "lon": -78.70, "alt": 3775, "gs": 235,
     "track": 60, "seen_pos": 4, "type": "BCS3", "reg": "N3008J"},
    # outside the ring; the relay says PIA (4) among other bits, this radar knows nothing of it
    {"hex": "a000b2", "flight": "N54321", "lat": 37.00, "lon": -78.00, "alt": 9000, "seen_pos": 2,
     "type": "A388", "dbFlags": 4 | 1},
]}


class NetworkServer(http.server.BaseHTTPRequestHandler):
    hits = 0

    def do_GET(self):
        NetworkServer.hits += 1
        raw = json.dumps(NETWORK).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


class SightingServer(http.server.BaseHTTPRequestHandler):
    """The sighting store's /heard: three hidden aircraft, one in a private
    category, and three anybody may be told of."""
    HEARD = {"a000a1": 11, "a000d4": 12, "a0f0a1": 13, "a0beef": 14, "a01234": 15, "a0ffff": 16, "a1b2c3": 17}

    def do_GET(self):
        path, _, prefix = self.path.partition("?prefix=")
        raw = json.dumps({"heard": {h: t for h, t in self.HEARD.items() if h.startswith(prefix)}} if path == "/heard" else {}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def log_message(self, *a):
        pass


def get(port, path, method="GET", headers=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


with tempfile.TemporaryDirectory() as t:
    for name, data in (("aircraft.json", AIRCRAFT), ("receiver.json", {"lat": HOME[0], "lon": HOME[1]})):
        with open(os.path.join(t, name), "w") as f:
            json.dump(data, f)
    os.makedirs(os.path.join(t, "db-test"))
    for name, obj in (("icao_aircraft_types2", {}), ("A", SHARD_A)):
        with open(os.path.join(t, "db-test", name + ".js"), "wb") as f:
            f.write(gzip.compress(json.dumps(obj).encode()))
    with open(os.path.join(HERE, "fixtures", "hidden-sample.json")) as f:
        sample = f.read()
    with open(os.path.join(t, "hidden.json"), "w") as f:
        f.write(sample)
    net = http.server.ThreadingHTTPServer(("127.0.0.1", 0), NetworkServer)
    threading.Thread(target=net.serve_forever, daemon=True).start()
    store = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SightingServer)
    threading.Thread(target=store.serve_forever, daemon=True).start()
    with open(os.path.join(t, "notable.json"), "w") as f:
        json.dump({"ac": {"a0beef": ["Oligarch", "", "", ""]}}, f)
    port = free_port()
    env = dict(os.environ,
               STRATOSCAN_SIGHTINGS_URL=f"http://127.0.0.1:{store.server_address[1]}/sightings",
               STRATOSCAN_CORE_PORT=str(port), STRATOSCAN_CORE_LOOKUPS="0",
               STRATOSCAN_AIRCRAFT_JSON=os.path.join(t, "aircraft.json"),
               STRATOSCAN_RECEIVER_JSON=os.path.join(t, "receiver.json"),
               STRATOSCAN_NETWORK_URL=f"http://127.0.0.1:{net.server_address[1]}/network",
               STRATOSCAN_TAR1090_DB=os.path.join(t, "db-*"),
               STRATOSCAN_FLAGS_JSON=os.path.join(t, "hidden.json"),
               STRATOSCAN_NOTABLE_JSON=os.path.join(t, "notable.json"))
    proc = subprocess.Popen([sys.executable, CORE], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), 0.2).close()
                break
            except OSError:
                time.sleep(0.1)

        code, raw = get(port, "/api/aircraft")
        check(code == 200, f"GET /api/aircraft -> {code}")
        feed = json.loads(raw)
        by = {a["hex"]: a for a in feed["aircraft"]}
        kind = lambda h: by[h]["operator"]["kind"]

        # labels, by the page's rules
        check(kind("ae74e8") == "military" and by["ae74e8"]["operator"]["label"] == "US military",
              "ZEUS41 (ae74e8, US military block) is military")
        check(kind("000001") == "private", "ZEUS44 on a placeholder address (000001) is not military")
        check(kind("a1b2c3") == "airline" and by["a1b2c3"]["operator"]["label"] == "Delta Air Lines", "DAL2164 is Delta")
        check(kind("a3d4e5") == "private", "N30521 is private")
        check(kind("a3711a") == "unknown", "no callsign yet is unknown (Identifying...)")
        check(kind("a00001") == "unknown", "an all-digit placeholder callsign is not a callsign")
        check("a99999" not in by, "an aircraft not heard for over a minute is left out")
        check(by["a3711a"]["alt"] == "ground", "on the ground reads as ground")
        check(by["a1b2c3"]["vrate"] == -704 and by["a1b2c3"]["squawk"] == "4611", "vertical rate and squawk carried")
        check(all(a["source"] == "antenna" for a in feed["aircraft"]), "without ?network=1, only the antenna's aircraft")
        check("heardAt" in feed and feed["heardAt"] == AIRCRAFT["now"] and feed["now"] > 1e9,
              "heardAt is the receiver's own time for its list, beside the answer's now, so a screen can tell a stopped receiver")

        # hidden aircraft (#151, #152)
        check(all(isinstance(a.get("dbFlags"), int) for a in feed["aircraft"]), "every aircraft carries dbFlags, a number")
        check(by["a1b2c3"]["dbFlags"] == 0 and by["ae74e8"]["dbFlags"] == 0, "0 for an aircraft that is not hidden")
        check(by["a000a1"]["dbFlags"] == 8, "an aircraft the installed database flags LADD shows dbFlags 8")
        check(by["a000a1"]["rare"] is None and by["a000a1"]["notable"] is None and by["a000a1"]["type"]["code"] == "A388",
              "and no notable reason, though it is an A380; it is still listed, with its type")
        check(by["ae0001"]["dbFlags"] == 8 and by["ae0001"]["rare"] is None and by["ae0001"]["operator"]["kind"] == "military",
              "a hidden aircraft in a military block has no reason either; how it is drawn is unchanged")
        check(by["a0f0a1"]["dbFlags"] == 4 and by["a0f0a1"]["rare"] is None,
              "an aircraft on the radar's own list of hidden addresses only (PIA) shows dbFlags 4")
        check(by["a000c3"]["dbFlags"] == 8, "a flag on readsb's own record is kept")
        check(by["ae0002"]["dbFlags"] == 0 and by["ae0002"]["rare"]["kind"] == "military"
              and by["ae0002"]["rare"]["group"] == "military_heavy" and by["ae0002"]["rare"]["private"] is False,
              "the military flag (1) hides nothing; rare carries its group and the private mark")
        check(feed["flags"] == "both", "the answer says where the flags come from: the database and the radar's list")

        # nothing that could locate the receiver
        text = raw.decode()
        check("r_dst" not in text and "r_dir" not in text, "no antenna-relative fields (r_dst, r_dir)")
        check(str(HOME[0]) not in text and str(HOME[1]) not in text, "the receiver's position appears nowhere")

        # counts: the 20 nm ring, as the kiosk counts
        check(feed["counts"]["heard"] == 5, f"heard in the 20 nm ring = 5 (got {feed['counts']['heard']})")
        check(feed["counts"]["notHeard"] is None, "no network count unless the network was asked for")
        check(NetworkServer.hits == 0, "the network is not contacted unless a client asks")

        # the network, merged when asked
        code, raw = get(port, "/api/aircraft?network=1")
        feed = json.loads(raw)
        net_ac = [a for a in feed["aircraft"] if a["source"] == "network"]
        check([a["hex"] for a in net_ac] == ["c0ffee", "a000b2"], "network aircraft merged; one the antenna heard is not repeated")
        check(net_ac and net_ac[0]["dbFlags"] == 0 and net_ac[-1]["dbFlags"] == 4 and net_ac[-1]["rare"] is None,
              "a network aircraft the relay says is hidden (PIA) keeps that flag, masked to PIA and LADD, and has no reason")
        check(net_ac and net_ac[0]["operator"]["label"] == "JetBlue Airways", "network aircraft labeled the same way")
        check(net_ac and net_ac[0]["reg"] == "N3008J" and net_ac[0]["type"]["code"] == "BCS3", "network registration and type kept")
        check(feed["counts"]["notHeard"] == 1, "not-heard count")
        get(port, "/api/aircraft?network=1")
        check(NetworkServer.hits == 1, f"network fetched once and cached (hits {NetworkServer.hits})")

        # read-only, and nothing else served
        check(get(port, "/api/aircraft", "POST")[0] == 405, "POST refused")
        check(get(port, "/api/other")[0] == 404, "other paths 404")

        # /api/flags: for addresses no longer in the list (a screen's rewind rows)
        code, raw = get(port, "/api/flags?hex=a000a1,A000D4,a0f001,a0f010,a000c3,a1b2c3,ffffff")
        ans = json.loads(raw)
        check(code == 200 and ans == {"flags": {"a000a1": 8, "a000d4": 4, "a0f001": 8, "a0f010": 12, "a000c3": 8,
                                                "a1b2c3": 0, "ffffff": 0}, "source": "both"},
              "/api/flags answers a list of addresses from every layer: the database, the radar's list, readsb's record")
        code, raw = get(port, "/api/flags?hex=a000a1&hex=zzzzzz,12345,,a0f0a1,../etc")
        check(code == 200 and json.loads(raw)["flags"] == {"a000a1": 8, "a0f0a1": 4},
              "anything that is not an address is left out of the answer")
        check(json.loads(get(port, "/api/flags")[1]) == {"flags": {}, "source": "both"}, "no addresses, an empty answer")
        many = ",".join(f"a{i:05x}" for i in range(50))
        code, raw = get(port, "/api/flags?hex=" + many)
        check(code == 200 and len(json.loads(raw)["flags"]) == 50, "50 addresses are answered")
        code, raw = get(port, "/api/flags?hex=" + many + ",a000a1")
        check(code == 400 and "flags" not in json.loads(raw), "more than 50 are refused whole")
        check(get(port, "/api/flags?hex=a000a1", "POST")[0] == 405, "and it is read-only like the rest")
        text = raw.decode() + get(port, "/api/flags?hex=a000a1")[1].decode()
        check("N12345" not in text and "A388" not in text, "it says nothing about an aircraft but its flags")

        # /api/watch-heard: when the antenna last heard a block of aircraft
        code, raw = get(port, "/api/watch-heard?prefix=A0")
        ans = json.loads(raw)
        live = ans["heard"].pop("a00001", 0)             # in the antenna's list, and not hidden
        check(code == 200 and ans["now"] - 5 <= live <= ans["now"] and ans["heard"] == {"a01234": 15, "a0ffff": 16},
              "/api/watch-heard leaves out hidden aircraft and private categories, as if never heard")
        ans = json.loads(get(port, "/api/watch-heard?prefix=a1")[1])
        check(ans["now"] - 5 <= ans["heard"]["a1b2c3"] <= ans["now"], "one being heard now says now, not when its visit began")
        check([get(port, "/api/watch-heard" + q)[0] for q in ("", "?prefix=a01234", "?prefix=zz")] == [400] * 3,
              "only a whole block is answered: nobody has to name an aircraft")
        check(get(port, "/api/watch-heard?prefix=a0", headers={"X-FR-Public": "1"})[0] == 404, "never for the public address")
        for _ in range(80):                              # sampled every 5 s
            code, raw = get(port, "/api/watch-trails?prefix=A1")
            ans = json.loads(raw)
            if ans["trails"]:
                break
            time.sleep(0.1)
        run = ans["trails"].get("a1b2c3", [{}])[0]
        check(code == 200 and ans["everyS"] == 45 and run.get("flight") == "DAL2164" and run["points"][0][1:] == [35.85, -78.75, 1175],
              "/api/watch-trails says where the antenna heard a block of aircraft, by callsign")
        got = json.loads(get(port, "/api/watch-trails?prefix=a0")[1])["trails"]
        check(not {"a000a1", "a000d4", "a0f0a1", "a0beef", "a000c3"} & set(got) and "a00001" in got, "without the hidden and the private")
        check([get(port, "/api/watch-trails" + q)[0] for q in ("", "?prefix=a1b2c3")] == [400] * 2
              and get(port, "/api/watch-trails?prefix=a1", headers={"X-FR-Public": "1"})[0] == 404,
              "by the block only, and never for the public address")
        store.shutdown()
        store.server_close()
        check(get(port, "/api/watch-heard?prefix=a0")[0] == 503, "with the store away it says so, and names nobody")

        # The receiver stops: readsb's list is gone (its folder goes with it).
        # The answer still comes, with no aircraft, and heardAt stands where
        # the last list left it, so it falls behind "now" and a screen can
        # say the receiver has stopped. Not null, which would read as an
        # older radar that never says.
        os.remove(os.path.join(t, "aircraft.json"))
        time.sleep(1.3)
        gone = json.loads(get(port, "/api/aircraft")[1])
        check(gone["aircraft"] == [] and gone["heardAt"] == AIRCRAFT["now"] and gone["now"] - gone["heardAt"] > 30,
              "with the receiver's list gone, heardAt stands still and falls behind now")
    finally:
        proc.terminate()
        said = proc.communicate(timeout=5)[0].decode()
        net.shutdown()
    check(said.count("\n") == 1 and "/api/flags" in said and "hidden-aircraft flags: both" in said,
          "one line at start names what is served and where the flags come from")

print(f"core feed checks {'failed' if fails else 'passed'}" + (f" ({fails} failed)" if fails else ""))
sys.exit(1 if fails else 0)
