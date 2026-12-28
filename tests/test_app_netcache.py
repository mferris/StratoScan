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

# ---- a route asked with no position is judged later (#118, #162) -----------------------------
# A watched flight's route is asked with no position. That answer is shared
# with the map: an aircraft seen later with that callsign is judged against
# its own position, never taken as fitting because nothing was judged.
import platform
import shutil
import subprocess
import tempfile

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled route checks: no swiftc here")
else:
    aircraft = (IOS / "Shared" / "Aircraft.swift").read_text()

    def cut(text, head):
        i = text.index(head)
        j = text.index("\n}\n", i) + 3
        return text[i:j]

    main = r"""import Foundation
final class PlaneState {
    var cs = ""; var lat: Double?; var lon: Double?; var feedRoute: FeedRoute?
    var realHdg: Double?; var vrate: Double?
    init(_ cs: String, _ lat: Double, _ lon: Double) { self.cs = cs; self.lat = lat; self.lon = lon }
}
/// The relay's answer: QQA (33.5, -84.5) to RDU (35.8776, -78.7875), for any callsign asked.
struct RelayClient {
    func routes(_ callsigns: [String]) async -> (status: Int, data: Data, retryAfter: String?) {
        let one = #"{"stops":[{"iata":"QQA","lat":33.5,"lon":-84.5},{"iata":"RDU","lat":35.8776,"lon":-78.7875}]}"#
        let body = "{\"routes\":{" + callsigns.map { "\"\($0)\":" + one }.joined(separator: ",") + "}}"
        return (200, Data(body.utf8), nil)
    }
}
@MainActor func run() async {
    func asked(_ lat: Double?, _ lon: Double?) async -> RouteLookupClient {
        let c = RouteLookupClient()
        c.queueLookup(callsign: "XXX123", lat: lat, lon: lon)
        for _ in 0..<40 where c.cache["XXX123"] == nil { try? await Task.sleep(nanoseconds: 100_000_000) }
        return c
    }
    let far = PlaneState("XXX123", 45.0, -120.0), near = PlaneState("XXX123", 34.6, -81.6)
    let blind = await asked(nil, nil)
    print("BLIND_KEPT", (blind.cache["XXX123"] ?? nil)?.plausible == nil)
    print("BLIND_FAR", blind.route(for: far)?.plausible == false && blind.answer(for: far)?.plausible == false)
    print("BLIND_NEAR", blind.route(for: near)?.plausible == true)
    let seen = await asked(far.lat, far.lon)
    print("SEEN_FAR", (seen.cache["XXX123"] ?? nil)?.plausible == false && seen.route(for: near)?.plausible == true)
    print("CITIES", near.lat != nil && seen.route(for: near)?.cities == "QQA → RDU")
    struct Case: Decodable { let name: String; let stops: [[Double]?]; let at: [Double]; let track: Double?; let vrate: Double?; let fits: Bool; let leg: Int? }
    for c in try! JSONDecoder().decode([Case].self, from: Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))) {
        let got = RoutePlausibility.leg(lat: c.at[0], lon: c.at[1], track: c.track, vrate: c.vrate, stops: c.stops.map { $0.map { ($0[0], $0[1]) } })
        if got.fits != c.fits || got.leg != c.leg { print("LEGS wrong: \(c.name) \(got)"); return }
    }
    print("LEGS true")
}
await run()
"""
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "main.swift").write_text(main)
        (work / "route.swift").write_text("import Foundation\n" + cut(aircraft, "struct FeedRoute: Decodable {")
                                          + cut(aircraft, "struct FeedRouteStop: Decodable {"))
        arch = platform.machine() or "arm64"
        built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "routes"),
                                str(work / "route.swift"), str(IOS / "StratoScan" / "Networking" / "RouteLookupClient.swift"),
                                str(work / "main.swift")], capture_output=True, text=True)
        check(built.returncode == 0, "the route lookup compiles for the Mac" + ("" if built.returncode == 0 else ": " + built.stderr[-2000:]))
        if built.returncode == 0:
            ran = subprocess.run([str(work / "routes"), str(ROOT / "tests/fixtures/route-legs.json")], capture_output=True, text=True, timeout=60)
            out = dict(line.split(" ", 1) for line in ran.stdout.splitlines() if " " in line)
            check(out.get("BLIND_KEPT") == "true", "an answer asked with no position is kept as not judged yet")
            check(out.get("BLIND_FAR") == "true",
                  "an aircraft seen later far off that route shows it as unconfirmed, and 'This is my flight' would take it so")
            check(out.get("BLIND_NEAR") == "true", "one on the route shows it as fitting")
            check(out.get("SEEN_FAR") == "true", "an answer is judged by where the aircraft is now, not where it was asked from")
            check(out.get("CITIES") == "true", "a full tag has the cities, or the codes for a stop without one")
            check(out.get("LEGS") == "true", "the leg being flown is picked as the radar picks it (%s)" % out.get("LEGS"))

print("app relay-question checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
