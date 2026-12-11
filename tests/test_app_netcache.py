#!/usr/bin/env python3
"""What the app asks the relay for: the network's aircraft and routes.

The network's aircraft come from FlyItalyADSB, which only the relay asks
(2026-12-11, #127, #128). Any phone may ask the relay for them, paired with a
radar or not, at GET /v1/net/aircraft, naming an area: multiples of 0.5
degrees, which the relay insists on. adsb.lol, which the app asked before, is
asked by nothing. Routes come from the relay's POST /v1/routes (#118):
callsigns only, answered from Virtual Radar Server's standing data, which only
the relay fetches.

These read the app's Swift. tests/test_app_netview.py runs the network code.

Run: python3 tests/test_app_netcache.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


SWIFT = {p.relative_to(ROOT).as_posix(): code(p.read_text()) for p in sorted(IOS.rglob("*.swift"))
         if ".xcodeproj" not in p.parts and "build" not in p.parts}

# ---- the old source is gone, everywhere -------------------------------------------
shown = dict(SWIFT)
shown["project.yml"] = (IOS / "project.yml").read_text()
shown["Info.plist"] = (IOS / "StratoScan" / "App" / "Info.plist").read_text()
shown["PrivacyInfo.xcprivacy"] = (IOS / "StratoScan" / "App" / "PrivacyInfo.xcprivacy").read_text()
named = [f for f, s in shown.items() if re.search(r"adsb\.?lol", s, re.I)]
check(not named, "nothing the app asks or shows names adsb.lol" + (": " + ", ".join(named) if named else ""))
direct = [f for f, s in SWIFT.items() if "api.flyitalyadsb.com" in s or "X-Api-Key" in s]
check(not direct, "and the app never asks FlyItalyADSB itself: only the relay has the key")
check("/v1/net/disc" not in "".join(SWIFT.values()), "nor the relay's old adsb.lol discs")

# ---- the question --------------------------------------------------------------------
client = SWIFT["ios/StratoScan/Pairing/RelayClient.swift"]
ac = client[client.index("func aircraft(around"):client.index("func routes(")]
check('let path = "/v1/net/aircraft"' in ac and 'RelayIdentity.headers(method: "GET", path: path, body: Data())' in ac
      and "parts.percentEncodedQuery = " in ac, "the relay is asked at /v1/net/aircraft, signed: the path, not the query")
check('"near=%.1f,%.1f,%d&max_age=%d", at.lat, at.lon, nm, maxAge' in ac, "for an area to half a degree, a reach and an age")
check('forHTTPHeaderField: "Retry-After"' in ac and "http.statusCode" in ac, "and its refusals and Retry-After are handed back")
app = SWIFT["ios/StratoScan/App/StratoScanApp.swift"]
init = app[app.index("    init() {"):app.index("    var body: some Scene")]
check("NetworkFeed.relay = {" in init and "RelayClient().aircraft(around: at, nm: nm, maxAge: maxAge)" in init
      and "radars" not in init.split("NetworkFeed.relay = {")[1],
      "the app wires it up before its first look, for every phone, paired with a radar or not")

# ---- routes --------------------------------------------------------------------------
check('"/v1/net/routes"' not in client, "the retired /v1/net/routes is not asked")
rr = client[client.index("func routes("):client.index("private func send(")]
check('let path = "/v1/routes"' in rr and 'RelayIdentity.headers(method: "POST", path: path, body: body)' in rr,
      "routes are asked of the relay's /v1/routes, signed with the phone's key like every relay request")
check('["callsigns": callsigns]' in rr and '"Retry-After"' in rr,
      "with callsigns only, and the relay's Retry-After handed back")

routes = (IOS / "StratoScan" / "Networking" / "RouteLookupClient.swift").read_text()
flush = routes[routes.index("private func flush()"):]
check("RelayClient().routes(" in flush and "adsb.im" not in routes and "http://" not in routes,
      "the route lookup asks the relay, and nothing else")
check("$0.city ?? $0.code" in flush and "stops.count >= 2" in flush,
      "a stop without a city keeps its code and no longer throws the whole batch away")
check("private let batchMax = 100" in routes and "private let batchInterval: TimeInterval = 5" in routes,
      "up to 100 callsigns in one POST, at most one POST every 5 s")
check("retryAt[e.callsign] = Date().addingTimeInterval(omittedRetry)" in flush,
      "a callsign the relay left out is asked again later, not kept as no route")
check("RoutePlausibility.plausible(" in flush, "whether a route fits is worked out on the phone")
check("pairing" not in routes.lower(), "and a phone with no radar paired gets routes too")

# ---- the relay's side, as the app relies on it ------------------------------------
js = (ROOT / "relay" / "src" / "aircraft.js")
if js.exists():
    js = js.read_text()
    check("pathname === '/v1/net/aircraft'" in js and "export const DISC_NM = 269;" in js,
          "the relay answers there, for up to the 269 nm the app asks at most")
    check("license_url:" in js and "credit:" in js, "with the credit and license the app shows")

print("app relay-question checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
