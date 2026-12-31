#!/usr/bin/env python3
"""The app's search and the radar's are one (2026-12-31).

The magnifier on the app's map and the one on the radar's own screen offer the
same three choices in the same words, on every phone alike: never by whose
phone it is, or whether it has a radar. A flight by its route is found in the
same table by the same rules. "Add a flight" in My flights and aircraft is that
search without the place, in both. The last part holds the rules by asking both (the
app's half is compiled for the Mac, where swiftc is installed).

Run: python3 tests/test_app_search.py
"""
import gzip
import importlib.util
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "ios/StratoScan"
TABLE = ROOT / "deploy/flight-routes.tsv.gz"
COPY = APP / "App/Assets.xcassets/FlightRoutes.dataset"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


raw = (APP / "Views/SearchView.swift").read_text()
view = "\n".join(re.sub(r"(?<![:\"])//.*$", "", l) for l in raw.splitlines())
page = (ROOT / "index.html").read_text()
menu = page[page.index("function findHtml()"):page.index("function findAct(")]
words = page[page.index("const FIND_WORDS"):page.index("async function askFind(")].replace("\\u2019", "'")

# ---- the same words -------------------------------------------------------------------------
said = dict(re.findall(r'static let (\w+) = "([^"]*)"', view))
for k in ("place", "placeNote", "aircraft", "aircraftNote", "route", "routeNote", "onRecord", "onMap", "addFlight"):
    check("'%s'" % said[k] in menu or ">%s<" % said[k] in menu, "the radar says it too: " + said[k])
check("<h2>%s</h2>" % said["title"] in menu, "and both are called Search")
for k in ("none", "same", "invalid"):
    check(said[k] in words, "and when it finds nothing: " + said[k])
check("'%s'" % said["aircraftPlaceholder"] in page, "and what to type")
# "Add a flight": the same search without the place
watches = (APP / "Views/WatchesView.swift").read_text()
adds = menu[menu.index("  if (findAdds) {"):menu.index("return '<h2>Search</h2>")]
check("row('aircraft', '%s', '%s')" % (said["byNumber"], said["byNumberNote"]) in adds and "row('route', '%s', '%s')" % (said["byRoute"], said["routeNote"]) in adds
      and "row('place'" not in adds, "by its number or its route, on the radar: %s" % adds.strip()[:200])
check("<h2>%s</h2>" % re.search(r'static let addFlight = "([^"]*)"', watches).group(1) in adds and "adding ? WatchWords.addFlight : SearchWords.title" in view, "under Add a flight, in both")
offered = view[view.index("if adding {"):view.index("} else {", view.index("if adding {"))]
check(re.findall(r"choice\(SearchWords\.(\w+), SearchWords\.(\w+), \.(\w+)\)", offered) == [("byNumber", "byNumberNote", "aircraft"), ("byRoute", "routeNote", "route")], "and in the app")
check("findAdds ? '%s' : '%s'" % (said["onMapAdding"], said["onMap"]) in menu and "Follow" not in said["onMapAdding"]
      and "adding ? SearchWords.onMapAdding : SearchWords.onMap" in view, "one on the map says so, with nothing about following")
check("findAdds ? '%s' : '%s'" % (said["byRoute"], said["route"]) in menu and "adding ? SearchWords.byRoute : SearchWords.route" in view, "the route's page has the same heading")
check("if let hex, !adding { follow(hex) }" in view and "const on = findAdds ? null : onMapNow([which])" in page, "and opens the form when chosen")
check("SearchChoices(adding: true) { WatchRoute.find($0) }" in watches and "page: page, adding: true" in watches and "SearchChoices(adding: false)" in view, "My flights opens it so, and the map's search is as it was")
at = [view.index("choice(SearchWords.%s," % k) for k in ("place", "aircraft", "route")]
on = [menu.index("row('%s', 'A" % k) for k in ("place", "aircraft", "route")]
check(at == sorted(at) and on == sorted(on), "in the same order")

# ---- the same for everybody -----------------------------------------------------------------
check(not re.search(r"flightClient|hasRadar|networkOn|isMine|available", view), "it never asks whose phone it is, or whether it has a radar")
check(not re.search(r"URLSession|RelayClient|UserDefaults|AppStorage|print\(", view), "a place and a route ask nobody, and nothing typed is kept")
check(not re.search(r"N12345|XX 123", re.sub(r'static let (aircraftPlaceholder|invalid) = .*', "", view)), "no flight or tail but the examples")

# ---- the same records -----------------------------------------------------------------------
check((COPY / TABLE.name).read_bytes() == TABLE.read_bytes(), "the app's table is the radar's, byte for byte")
check(json.loads((COPY / "Contents.json").read_text())["data"][0]["filename"] == TABLE.name, "and the asset names it")

swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    tmp = pathlib.Path(tempfile.mkdtemp())
    none = str(tmp / "none.json")
    os.environ.update(STRATOSCAN_RELAY_STATE=str(tmp / "relay"), STRATOSCAN_RELAY_URL="https://relay.example.com", STRATOSCAN_EVENTS_RUN=str(tmp / "run"),
                      STRATOSCAN_EVENTS_STATE=str(tmp), STRATOSCAN_CORE_FEED="", STRATOSCAN_SHOWN_PORT="0", STRATOSCAN_TAR1090_DB=str(tmp / "db-*"),
                      STRATOSCAN_NOTABLE_JSON=none, STRATOSCAN_FLAGS_JSON=none, STRATOSCAN_RECEIVER_JSON=none, STRATOSCAN_AIRCRAFT_JSON=none,
                      STRATOSCAN_CORE_LOOKUPS="0", STRATOSCAN_NET_RELAY="0", STRATOSCAN_CORE_PORT="0")
    sys.path.insert(0, str(ROOT / "deploy"))
    spec = importlib.util.spec_from_file_location("events", ROOT / "deploy/events.py")
    ev = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ev)
    shown = ev.ShownFlights(ev.Detector(), lambda: None, unit_key=lambda: None)
    icao = [ev.Places.icao(c) for c in ("RDU", "ATL", "JFK", "LAX", "LHR", "CDG", "DUB", "STN", "IST", "MEM")]
    pairs = [(a, b) for a in icao for b in icao if a != b]
    lines = gzip.decompress(TABLE.read_bytes()).decode().splitlines()
    pairs += [(l[:4], l[4:8]) for l in (lines[0], lines[-1], *lines[::9973])]    # the table's first and last line among them
    known = sorted(c for c in ev.AIRLINES if c not in ev.SHOWN_NOT_AIRLINES)
    want = []
    rules = ev._watch_modules()[0]
    codes = {ev.Places.icao(a["code"]): a["code"] for a in ev.Places.rows() if ev.Places.icao(a["code"])}
    asked = [(a, b) for a, b in pairs if a in codes and b in codes]
    for a, b in asked:
        got = shown.find_route(codes[a], codes[b])
        want.append("%s%s %d %s" % (a, b, got["more"], ",".join(f["callsign"] for f in got["flights"])))
    (tmp / "main.swift").write_text('''import Foundation
let args = CommandLine.arguments
guard let table = FlightRoutes.unpacked(try! Data(contentsOf: URL(fileURLWithPath: args[1]))) else { print("unreadable"); exit(1) }
let known = Set(args[2].split(separator: ",").map(String.init))
for p in args[3].split(separator: ",").map(String.init) {
    let f = FlightRoutes.listed(FlightRoutes.between(String(p.prefix(4)), String(p.suffix(4)), in: table), known: known)
    print(p, f.more, f.callsigns.joined(separator: ","))
}
print(FlightRoutes.unpacked(Data("not a table".utf8)) == nil && FlightRoutes.between("KRDU", "QQQQ", in: table).isEmpty)
''')
    models = [APP / "Models" / n for n in ("FlightRoutes.swift", "Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift")]
    built = subprocess.run([swiftc, "-O", *map(str, models), str(ROOT / "ios/Shared/Aircraft.swift"), str(ROOT / "ios/Shared/Geo.swift"),
                            str(tmp / "main.swift"), "-o", str(tmp / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "the app's half compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-1500:]))
    if built.returncode == 0:
        out = subprocess.run([str(tmp / "run"), str(TABLE), ",".join(known), ",".join(a + b for a, b in asked)], capture_output=True, text=True, timeout=120).stdout.splitlines()
        differ = [(a, b) for a, b in zip(want, out) if a.strip() != b.strip()]
        check(len(out) == len(want) + 1 and not differ, "%d routes give the same flights in the same order: %r" % (len(want), differ[:1]))
        check(sum(len(w.split(" ")[2]) > 0 for w in want) > 40 and any(w.split(" ")[1] != "0" for w in want), "most with flights, one with more than are listed")
        check(out[-1] == "true", "a broken table and a pair that isn't there are nothing")

print("FAILED %d" % fails if fails else "all passed")
sys.exit(1 if fails else 0)
