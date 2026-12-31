#!/usr/bin/env python3
"""Search on the radar's own screen (#291): a place, an aircraft anywhere, or
the flights between two airports. "ShownFlights.find" in deploy/events.py
answers it (POST /api/watch-find, through the core feed, that screen alone).

Places and flights on record are in the radar. Only a tail number or an
address goes to the relay, and one that may not be shown reads as one that is
not seen. The screen's half is tests/test_page_search.py.

Run: python3 tests/test_radar_search.py   (needs the cryptography package)
"""
import gzip
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

try:
    import cryptography  # noqa: F401
except ImportError:
    print("skip: no cryptography package")
    sys.exit(0)

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
tmp = tempfile.mkdtemp()
none = os.path.join(tmp, "none.json")
TABLE = os.path.join(tmp, "flight-routes.tsv.gz")
os.environ.update(STRATOSCAN_RELAY_STATE=os.path.join(tmp, "relay"), STRATOSCAN_RELAY_URL="https://relay.example.com",
                  STRATOSCAN_EVENTS_RUN=os.path.join(tmp, "run"), STRATOSCAN_EVENTS_STATE=tmp, STRATOSCAN_CORE_FEED="",
                  STRATOSCAN_SHOWN_PORT="0", STRATOSCAN_TAR1090_DB=os.path.join(tmp, "db-*"), STRATOSCAN_NOTABLE_JSON=none,
                  STRATOSCAN_FLAGS_JSON=os.path.join(tmp, "flags.json"), STRATOSCAN_RECEIVER_JSON=none, STRATOSCAN_AIRCRAFT_JSON=none,
                  STRATOSCAN_CORE_LOOKUPS="0", STRATOSCAN_NET_RELAY="0", STRATOSCAN_CORE_PORT="0", STRATOSCAN_ROUTE_TABLE=TABLE)


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem.replace("-", "_"), path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ev, fr = load(D / "events.py"), load(ROOT / "scripts" / "flight-routes.py")
ev.AIRLINES = {"XXX": {"iata": "XX", "name": "Example Air"}, "YYY": {"iata": "YY", "name": "Other Air"}, "QAA": {"iata": "AA", "name": "Hex Air"}, "FDX": {"iata": "FX", "name": "Cargo"}}
passed = fails = 0


def check(ok, what):
    global passed, fails
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


T0 = 1_768_068_000
clock = [float(T0)]
listed, asked, answer = {}, [], []


class NoNotable:
    loaded = True

    def get(self, h):
        return listed.get(h)


det = ev.Detector()
det.notable = NoNotable()
s = ev.ShownFlights(det, lambda: None, clock=lambda: clock[0], unit_key=lambda: None)
find = s.find

# ---- a place ----------------------------------------------------------------------
codes = lambda text: [p["code"] for p in find({"place": text})["places"]]
first = lambda text: (codes(text) or [None])[0]
for typed, want in {"RDU": "RDU", "rdu": "RDU", "KRDU": "RDU", "Raleigh": "RDU", "raleigh durham": "RDU", "london": "LHR", "LHR": "LHR", "New York": "JFK", "nyc": "JFK", "tokyo": "HND",
                    "são paulo": "GRU", "SAO PAULO": "GRU", "ohare": "ORD", "O'Hare": "ORD", "munchen": "MUC", "münchen": "MUC", "st thomas": "STT", "Saint Thomas": "STT",
                    "washington dc": "DCA", "chicago ohare": "ORD"}.items():
    check(first(typed) == want, "%r finds %s first: %s" % (typed, want, codes(typed)[:4]))
check(codes("london")[:4] != [] and {"LHR", "LGW", "STN"} <= set(codes("london")), "and a city's others are after it")
check(codes("x") == [] == codes("  ") == codes("qqqqqqq") == codes("-"), "one letter, nothing or nonsense finds nothing")
check(len(codes("international")) == ev.FIND_PLACES_MOST, "never more than fit")
rdu = find({"place": "RDU"})["places"][0]
check(rdu["name"] == "Raleigh-Durham International Airport" and abs(rdu["lat"] - 35.88) < 0.01 and "US" in rdu["where"], "a place has its name and where it is")
names = [json.loads((D / "airports.json").read_text())["airports"]]
check(sum(1 for a in names[0] if a.get("known")) > 100 and any(a.get("main") for a in names[0]), "the radar's list has the names people use")
check(subprocess.run([sys.executable, str(ROOT / "scripts" / "app-airports.py"), "--check"], capture_output=True).returncode == 0, "and they are the app's")

# ---- between two airports -----------------------------------------------------------
folder = pathlib.Path(tmp) / "schema-01"
HEAD = "\ufeffCallsign,Code,Number,AirlineCode,AirportCodes\r\n"
for code, rows in {"XXX": ["XXX12,XXX,12,XXX,KATL-KRDU", "XXX5,XXX,0005,XXX,KATL-KRDU", "XXX7,XXX,7,XXX,KJFK-KATL-KRDU", "XXX8,XXX,8,XXX,KRDU-KATL", "XXX9,XXX,9,XXX,KATL", "XXX1,XXX,99999,XXX,KATL-KRDU",
                           "XXX3,XXX,3,XXX,KATL-??-KRDU", "XXX4,XXX,4,XXX,KATL-KATL"],
                   "QQQ": ["QQQ1AB,QQQ,1AB,QQQ,KATL-KRDU"], "FDX": ["FDX2,FDX,2,FDX,KATL-KRDU"]}.items():
    (folder / code[0]).mkdir(parents=True, exist_ok=True)
    (folder / code[0] / (code + "-all.csv")).write_bytes((HEAD + "\r\n".join(rows) + "\r\n").encode())
check(find({"route": ["ATL", "RDU"]}) == {"problem": "norecords"}, "before the table has come, it says so")
text = fr.table(folder)
check(text.splitlines() == ["KATLKRDU\tFDX:2;QQQ:1AB;XXX:5,7,12", "KJFKKATL\tXXX:7", "KRDUKATL\tXXX:8"], "the table: each leg, sorted, what can't be read left out: %r" % text)
(folder / "X" / "XXX-1.csv").write_bytes((HEAD + "XXX10,XXX,10,XXX,KATL-KRDU\r\n").encode())    # an airline with over 10,000 is in a file for each first digit
check(fr.table(folder).startswith("KATLKRDU\tFDX:2;QQQ:1AB;XXX:5,7,10,12\n"), "a big airline's split files are read too")
(folder / "X" / "XXX-1.csv").unlink()
pathlib.Path(TABLE).write_bytes(gzip.compress(text.encode(), mtime=0))
got = find({"route": ["ATL", "RDU"]})
check([f["callsign"] for f in got["flights"]] == ["XXX5", "XXX7", "XXX12", "FDX2", "QQQ1AB"] and got["more"] == 0, "the airlines this radar knows first, then the rest: %s" % got)
check(got["flights"][0]["airline"] == "Example Air" and got["flights"][-1]["airline"] is None, "with their airlines")
check([f["callsign"] for f in find({"route": ["RDU", "ATL"]})["flights"]] == ["XXX8"], "the way back is another question")
check(find({"route": ["RDU", "LHR"]}) == {"flights": [], "more": 0}, "nothing on record is nothing")
check(find({"route": ["RDU", "RDU"]}) == {"problem": "invalid"} == find({"route": ["RDU", "ZZZZ"]}), "one airport twice, or one that isn't, makes no sense")
pathlib.Path(TABLE).write_bytes(gzip.compress(("KATLKRDU\tXXX:" + ",".join(str(n) for n in range(1, 101)) + "\n").encode()))
got = find({"route": ["ATL", "RDU"]})
check(len(got["flights"]) == ev.FIND_FLIGHTS_MOST and got["more"] == 100 - ev.FIND_FLIGHTS_MOST, "a long list says how many more")
pathlib.Path(TABLE).write_bytes(b"not a table")
check(find({"route": ["ATL", "RDU"]}) == {"problem": "norecords"}, "a broken table is none")

# ---- an aircraft -------------------------------------------------------------------
for typed, want in {"N12345": ("reg", "N12345"), "n123ab": ("reg", "N123AB"), "N1": ("reg", "N1"), "G-ABCD": ("reg", "GABCD"), "gabcd": ("reg", "GABCD"), "VH-ABC": ("reg", "VHABC"), "a00001": ("hex", "a00001"),
                    "XXX123": None, "N123ABC": None, "N0123": None, "N12I": None, "DOVER": ("reg", "DOVER"), "ABCDEF": None, "": None, "HELLO": None}.items():
    check(ev.read_aircraft(typed) == want, "%r reads as %s: %s" % (typed, want, ev.read_aircraft(typed)))
AC = {"hex": "a00001", "flight": "XXX123  ", "r": "N12345", "t": "B738", "lat": 51.0, "lon": -30.0, "alt_baro": 35000, "gs": 450, "track": 90, "seen_pos": 2, "dbFlags": 0}


def relay(kind, value):
    asked.append((kind, value))
    got = answer.pop(0)
    if isinstance(got, Exception):
        raise got
    return got


s.finds.ask, s.finds.spawn = relay, lambda work: work()
relay_was, ev.hb.relay_on = ev.hb.relay_on, lambda: True


def look(typed, *given):
    clock[0] += 60
    answer[:] = given
    out = find({"aircraft": typed})
    return find({"aircraft": typed}) if out and out.get("state") == "asking" else out


seen = lambda **kw: ("found", {**AC, "at": clock[0] + 58, **kw})
got = look("N12345", seen())
check(got.get("state") == "unseen", "with no list of who may not be shown, none is shown: %s" % got)
(pathlib.Path(tmp) / "flags.json").write_text(json.dumps({"v": 1, "source": "test", "built": T0, "rows": 1, "ladd": "a0f001", "pia": ""}))
s.find_lists = (ev.TypeDb(), ev.HiddenDb())
got = look("N12345", seen())
check(got["state"] == "found" and got["aircraft"] == {"hex": "a00001", "lat": 51.0, "lon": -30.0, "seen_pos": 2, "dbFlags": 0, "flight": "XXX123", "reg": "N12345", "type": "B738", "alt": 35000, "gs": 450, "track": 90},
      "an aircraft anywhere, as the screen is told of it: %s" % got)
check(asked[-1] == ("reg", "N12345"), "asked by its tail number alone")
n = len(asked)
find({"aircraft": "N12345"})
check(len(asked) == n, "the same search again within %d s asks nothing" % ev.FIND_KEEP_S)
unseen = look("N12345", ("unseen", None))
for why, kw in {"its record says so": {"dbFlags": 8}, "the radar's list says so": {"hex": "a0f001"}, "it has no place": {"lat": None}, "its place is old": {"at": clock[0] - 900}, "its address is none": {"hex": "~12345"}}.items():
    check(look("N12345", seen(**kw)) == unseen, "not shown, and it reads as one not seen, when " + why)
listed["a00001"] = [ev.NOTABLE_GROUPS["private"][0], "", "", ""]
check(look("N12345", seen()) == unseen, "nor one of a private person")
listed.clear()
check(look("N12345", OSError("down"))["state"] == "busy" and look("a00002", ("busy", None))["state"] == "busy", "no answer says to try again")
check(look("XX 123") == {"callsigns": ["XXX123"]} and look("xxx0123") == {"callsigns": ["XXX123"]}, "a flight's number is looked for on the map, not asked about")
n = len(asked)
check(look("AA 1234") == {"callsigns": ["QAA1234"]} and len(asked) == n, "an airline's flight that could be an address is that flight only")
got = look("ABC123", seen(hex="abc123"))
check(got["callsigns"] == ["ABC123"] and got["state"] == "found", "three letters and three digits can be either: both are answered")
NoNotable.loaded = False
check(look("N12345", seen()) == unseen, "with no list of private people's aircraft none is shown")
NoNotable.loaded = True
db = ev.NotableDb(os.path.join(tmp, "notable-here.json"))
gone = db.loaded
pathlib.Path(db.path).write_text('{"ac": {"a00009": ["x"]}}')
check(not gone and db.loaded, "the list knows whether it is there")
check(look("hello world") == {"problem": "invalid"}, "nonsense says so")
ev.hb.relay_on = lambda: False
n = len(asked)
check(look("N12345")["state"] == "off" and len(asked) == n, "health reports off: nothing is asked")
ev.hb.relay_on = lambda: True

# the relay's own answer
ANSWERS = {"one": (200, {"found": True, "aircraft": {k: v for k, v in AC.items()}, "at": T0 * 1000, "source": "x"}), "none": (200, {"found": False, "source": "x"}), "bad": (400, {}), "busy": (503, {}), "odd": (200, [1])}
went = []


def fetch(method, path, body=None, timeout=0, limit=0):
    went.append((method, path, body))
    return ANSWERS[went_as[0]][0], json.dumps(ANSWERS[went_as[0]][1]).encode()


fetch_was, ev.hb.relay_fetch = ev.hb.relay_fetch, fetch
says = {}
for went_as in (["one"], ["none"], ["bad"], ["busy"], ["odd"]):
    says[went_as[0]] = ev.FindBook.from_relay("reg", "N12345")
check(says["one"][0] == "found" and says["one"][1]["at"] == T0 - 2 and [says[k] for k in ("none", "bad", "busy", "odd")] == [("unseen", None), ("unseen", None), ("busy", None), ("busy", None)],
      "the relay's answers: %s" % says)
check(set(went) == {("GET", "/v1/net/find?reg=N12345", None)}, "and the question has the tail number and nothing else")
ev.hb.relay_fetch, ev.hb.relay_on = fetch_was, relay_was

for bad in (None, [], {}, 5, {"place": 5}, {"place": "x" * 61}, {"route": "RDU"}, {"route": ["RDU"]}, {"route": ["RDU", 5]}, {"aircraft": None}, {"aircraft": "x" * 13}, {"place": "a", "route": []}, {"else": 1}):
    check(find(bad) is None, "refused: %r" % (bad,))

# ---- how it gets there ---------------------------------------------------------------
src, core = (D / "events.py").read_text(), (D / "core-feed.py").read_text()
check('path not in (REMOVE_PATH, ADD_PATH, FIND_PATH)' in core and 'FIND_PATH = "%s"' % ev.SHOWN_FIND_PATH in core and ev.SHOWN_FIND_PATH.startswith("/api/watch-"), "the core feed passes it on, from the radar's own screen alone")
s.ready = True
check(s.answer()["find"] is True, "the screen is told that this radar can")
ota = load(D / "ota.py")
check(ota.dest_for("deploy/flight-routes.tsv.gz") == os.path.join(ota.OPT_ROOT, "flight-routes.tsv.gz") and "deploy/flight-routes.tsv.gz" in (D / "install-setup-server.sh").read_text(), "an update may install the table, and the installer does")
made = D / "flight-routes.tsv.gz"
check(made.is_file(), "the table is in the repository")
if made.is_file():
    raw = gzip.decompress(made.read_bytes()).decode().splitlines()
    check(len(raw) > 20000 and raw == sorted(raw) and all(len(l.split("\t")[0]) == 8 for l in raw), "%d pairs of airports" % len(raw))
    pair = next((l for l in raw if l.startswith("KRDUKATL\t")), "")
    check("DAL:" in pair, "RDU to Atlanta is among them")
    check(all(any(code + ":" in l for l in raw) for code in ("AFR", "RYR", "EZY", "THY")), "and the biggest airlines, whose files are split")

print("%d checks passed" % passed if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
