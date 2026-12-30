#!/usr/bin/env python3
"""The app's view of the public network's aircraft (#88, #127, #128).

Near home it comes through the owner's radar (2026-10-26): a view whose middle
is within 100 nm of it, and narrow enough for one disc, is asked of the radar
first while its polling answers, with the middle rounded to 0.05 degrees. A
radar read through its public address never has them (2026-12-11), and the
phone's position never goes to it.

Everything else is the relay's, and only the relay's, since 2026-12-11: the
app asks /v1/net/aircraft about an area (0.5 degrees, about 30 miles at most)
and cuts the answer to the view itself. A wide view is up to nine questions
that leave no gap. A refusal (429, 503) is kept to: Retry-After, else 15 s,
doubling to two minutes, with what is on screen left there until it is too
old. A watched flight's question (#164) is the relay's too, never the radar's:
a copy up to 120 s old, and a refusal of it is its own, which never silences
the map. Answers come every 15 s, so each aircraft is carried on from when it was
reported, and eased onto the next report, rather than jumping.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the network code and the aircraft's motion, and runs them against a
local stand-in radar and a stand-in relay: nothing here asks a real service.

Run: python3 tests/test_app_netview.py
"""
import http.server
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse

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


def body(text, start):
    """From `start` to the end of its braces; empty when it isn't there."""
    i = text.find(start)
    if i < 0:
        return ""
    j = text.index("{", i)
    depth = 0
    for k in range(j, len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


def before(text, a, b):
    """`a` comes before `b` in `text`, and both are there."""
    return a in text and b in text and text.index(a) < text.index(b)


SWIFT = {p.relative_to(ROOT).as_posix(): code(p.read_text()) for p in sorted(IOS.rglob("*.swift"))
         if ".xcodeproj" not in p.parts and "build" not in p.parts}
feed = SWIFT["ios/Shared/NetworkFeed.swift"]
vm = SWIFT["ios/StratoScan/ViewModels/RadarViewModel.swift"]
sky = SWIFT["ios/StratoScan/Views/SkyView.swift"]

# ---- the radar first, only near home ------------------------------------------------
fv = body(feed, "static func fetchView(")
check("radar: Coordinate?" in fv.split("{")[0], "the network view is told the radar's place, or none")
check(before(fv, "nearRadar(centre, halfNm: halfNm, radar: radar)", "fromRadar(around: centre, halfNm: halfNm)")
      and before(fv, "fromRadar(around:", "discs(around: centre, halfNm: halfNm)"),
      "a view near the radar is asked of it before the relay")
check("return Look(aircraft: got, fromRadar: true)" in fv.split("discs(around:")[0], "and what it answers is the view's: nothing else is asked that round")
near = body(feed, "static func nearRadar(")
m = re.search(r"static let radarNearNm = ([\d.]+)", feed)
check(m is not None and float(m.group(1)) <= 100, "near is the view's middle within 100 nm of the radar")
check("halfNm <= singleUpToNm" in near and "<= radarNearNm" in near, "and a view narrow enough for one disc (190 nm)")

fr = body(feed, "static func fromRadar(")
check("let at = rounded(centre)" in fr and '"/network/around?lat=%.2f&lon=%.2f&half=%d", at.lat, at.lon' in fr,
      "the radar gets the view's middle rounded to 0.05°, never finer")
check("centre.lat" not in fr.split("URLRequest(")[0].replace("rounded(centre)", ""),
      "and nothing but the rounded middle goes into the question")
check("Int(halfNm.rounded())" in fr, "and the half-size in whole nm")
m = re.search(r"static let radarSeconds: TimeInterval = ([\d.]+)", feed)
check("URLSession.radar.data(for: req)" in fr and "timeoutInterval: radarSeconds" in fr
      and m is not None and float(m.group(1)) <= 6, "on the radar's capped session, with a short limit (5 s)")
check("APIConfig.url(path)" in fr and "Endpoint.shared.resolve()" not in fr,
      "at the address the radar's polling is using, home or away, with no look-up of its own")
check("AircraftFeedClient.appHeader" in fr, "marked as the owner's app, as every question to the radar is")
check("statusCode == 200" in fr and "ac.isEmpty && (answer.pending ?? 0) > 0" in fr,
      "a refusal, or nothing yet with more on its way, is no answer")
check("radarKeepSeconds" in fr, "nor is an answer the radar has kept too long")
check("items(ac, plan: discs(around: centre, halfNm: halfNm)" in fr and "($0.reg, $0.type)" in fr,
      "kept to the view, with the registration and type the radar names its own way")

# ---- then the relay, and nothing else ---------------------------------------------------
rel = body(feed, "private static func fromRelay(")
check("URLRequest(" not in feed.replace(fr, "") and "https://api" not in feed, "past the radar, only the relay is asked")
check("let age = maxAge ?? (plan.isTiled ? tiledMaxAgeS : maxAgeS)" in rel and "await ask(at, nm, age)" in rel
      and "static let maxAgeS = 15" in feed and "static let tiledMaxAgeS = 60" in feed,
      "for aircraft up to 15 s old, or 60 for a wide view, unless the question names an age of its own")
check("centre" not in rel, "and the view's own middle never reaches the question")
check("for (i, d) in plan.discs.enumerated()" in fv and "viewBudgetSeconds" in fv, "a wide view is its discs, in its budget")
check("Date() < quietUntil" in rel and before(rel, "quietUntil", "await ask("), "while it has said to wait, it isn't asked")

# ---- a watched flight's question (#164) -------------------------------------------------
check("maxAge: Int? = nil, quiet: Quiet = .view" in fv.split("{")[0] and "enum Quiet { case view, watch }" in feed,
      "a question may name its own age and whose wait a refusal sets; left out, it is the view's, as before")
check("if quiet == .view, let radar, nearRadar(" in fv, "a watch's question is never asked of the radar")
check(fv.count("fromRelay(d.at, nm: d.nm, plan: plan, maxAge: maxAge, quiet: quiet)") == 2, "both go with every disc, the second try too")
watch_refused = rel[rel.index("case 429, 503:"):rel.index("default:")]
mine = watch_refused[watch_refused.index("if quiet == .watch {"):watch_refused.index("lock.withLock {\n                refusals += 1")]
check("return .refused(" in mine and "watchQuietUntil = " in mine and "refusals" not in mine
      and not re.search(r"(?<![A-Za-z])quietUntil\s*=", mine),
      "a refused watch question sets a wait of its own: the shared count and wait are not touched")
check("if quiet == .view { lock.withLock { refusals = 0; quietUntil = .distantPast } }" in rel,
      "nor does an answered one clear them")
check(before(rel, "max(quietUntil, watchQuietUntil).timeIntervalSinceNow", "await ask("),
      "and it is not asked while the views, or the watches, have been told to wait")
check('reason == "quota"' in feed and "'quota'" in (ROOT / "relay" / "src" / "aircraft.js").read_text(),
      'the month\'s allowance used up is told from "busy" by the relay\'s own word')
wl = body(vm, "func watchLook(around at: Coordinate)")
check("guard networkOn, !DemoFeed.isOn, !networkPaused else { return nil }" in wl,
      "a watched flight is asked about only with the network on, outside the demo, and not while Sky view asks")
check(re.sub(r"\s+", " ", wl).count("NetworkFeed.fetchView(around: at, halfNm: Self.followSearchMaxHalfNm, radar: nil, "
                                    "maxAge: Self.watchMaxAgeS, quiet: .watch)") == 1 and wl.count("fetchView(") == 1,
      "in one shared disc (106 nm each way), of the relay, never the radar, as its own kind of question")
relay_js = (ROOT / "relay" / "src" / "aircraft.js").read_text()
keep_s = re.search(r"export const KEEP_S = (\d+);", relay_js)
age_max = re.search(r"export const MAX_AGE_MAX_S = (\d+);", relay_js)
mine_age = re.search(r"static let watchMaxAgeS = (\d+)\b", vm)
check(None not in (keep_s, age_max, mine_age) and mine_age.group(1) == "120" == keep_s.group(1) == age_max.group(1),
      "for a copy up to 120 s old: the oldest the relay keeps or serves, so one somebody else paid for is used")
privacy = re.sub(r"\s+", " ", (ROOT / "docs" / "privacy.md").read_text())
check(mine_age is not None and int(mine_age.group(1)) == 120
      and "asked the same way as any view (above), except that it accepts a copy up to two minutes old, where the map wants a newer one. "
          "So the relay can tell these questions apart from the map's." in privacy,
      "the privacy page says a watch's question differs from the map's by its age, two minutes, as watchMaxAgeS is")
check("noteNetwork" not in wl and "viewNetwork" not in wl and "planes" not in wl,
      "nothing of its answer is put on screen, and its refusal is not said on the map")
check(vm.count("NetworkFeed.fetchView(") == 3, "the view, the followed aircraft and a watched flight are the three questions (%d)" % vm.count("NetworkFeed.fetchView("))
vc = body(vm, "func viewCovers(_ at: Coordinate, reach: Double)")
check("wantsViewNetwork" in vc and "!networkPaused" in vc and "viewNetworkShown" in vc
      and "timeIntervalSince(viewNetworkAnsweredAt) <= Self.networkDropInterval" in vc and "Self.planCovers(shown, at: at, reach: reach)" in vc,
      "the view's own question covers a place only when it reaches all round it, was answered, and lately")
check("viewNetworkShown = look.partial ? nil : shown ?? plan" in body(vm, "private func pollNetworkAroundView()")
      and "viewNetworkShown = nil" in body(vm, "private func clearViewNetwork()"),
      "by what was put on screen from a whole answer, not the wider disc asked for a follow; forgotten when the network's aircraft are put away")

# ---- only the view, only while the radar answers ---------------------------------------
callers = [f for f, s in SWIFT.items() if "fromRadar(around:" in s and f != "ios/Shared/NetworkFeed.swift"]
check(not callers and feed.count("fromRadar(around:") == 1 and "fromRadar(around:" in fv,
      "the radar is asked from the network view alone")
asks = [f for f, s in SWIFT.items() if "/network/around" in s]
check(asks == ["ios/Shared/NetworkFeed.swift"], "nothing else asks the radar for the network: %s" % asks)
views = [f for f, s in SWIFT.items() if "NetworkFeed.fetchView(" in s]
check(views == ["ios/StratoScan/ViewModels/RadarViewModel.swift"], "the radar view is the one network view: %s" % views)
check("NetworkFeed.fetch(around: me)" in sky and "fetchView" not in sky and "fromRadar" not in sky
      and "radar: nil" in body(feed, "static func fetch(around me"),
      "Sky view's aircraft round the phone come from the relay, never the radar")
pv = body(vm, "private func pollNetworkAroundView()")
check(before(pv, "guard Self.viewSettled(movedAt: viewMovedAt, now: Date()) else { return }", "viewNetworkAskedAt = Date()")
      and all("viewMovedAt = Date()" in body(vm, f) for f in ("func zoom(to nm: Double", "func pan(to c: Coordinate)")),
      "the network is asked once the view has stopped moving, not at every width a zoom passes through")
check("let radar = radarForView(centre: centre)" in pv and "NetworkFeed.fetchView(around: centre, halfNm: half, radar: radar)" in pv,
      "the radar view hands it the radar, when it may be asked")
rf = body(vm, "private func radarForView(centre: Coordinate)")
check("connected" in rf and "Date().timeIntervalSince(lastGoodFetch) < staleInterval" in rf,
      "only while the radar's polling answers")
check("!viaAway" in rf, "and not at its public address, which never has the network's aircraft")
check("!DemoFeed.isOn" in rf and "hasRadar" in rf, "never in the demo, nor with no radar")
check("!(centreOnMe && me != nil)" in rf, "never for a view on the phone: its position doesn't go to the radar")
check("return home" in rf, "and it is the radar's own place the view is measured from")
# Away from home, a view the phone is inside would say where it is: a small
# drag clears centreOnMe and leaves the middle beside the phone (review,
# 2026-10-26). At home the phone is where the radar is.
check("NetLattice.nm(home.lat, home.lon, me.lat, me.lon) > Self.phoneAwayNm" in rf
      and "NetLattice.nm(me.lat, me.lon, centre.lat, centre.lon) <= rangeNm" in rf
      and re.search(r"private static let phoneAwayNm = 3(\.0)?\b", vm) is not None,
      "nor, with the phone away from home, for any view the phone is inside")
poll = body(vm, "private func pollOnce()") + body(vm, "private func pollRadar()") + body(vm, "    func start()")
check("fromRadar" not in poll and "fetchView" not in poll, "nothing new on the way to the radar's own aircraft")


def secs(name):
    m = re.search(r"static let %s: TimeInterval = (\d+)" % name, vm)
    return int(m.group(1)) if m else None


# ---- how often, and what is shown ----------------------------------------------------------
check((secs("networkInterval"), secs("networkTiledInterval"), secs("networkIdleInterval"), secs("idleAfter")) == (15, 60, 30, 300),
      "the relay is asked every 15 s, every 60 for a wide view, every 30 with the screen untouched for 5 minutes")
for what in ("rangeNm: Double = 20 { didSet { touched()", "followHex: String? { didSet { touched()", "centreOnMe = false { didSet { touched()",
             "panCentre: Coordinate? { didSet { touched()"):
    check("@Published var " + what in vm, "touching it counts: " + what.split(":")[0].split(" ")[0])
wants = body(vm, "private var wantsViewNetwork: Bool")
check("viaAway" in wants, "through the radar's public address the app asks the relay itself, round the radar too")
# A followed aircraft being looked for is left out: nobody reports it (#147,
# 2026-12-17).
check("viewNetwork.values.filter { $0.range <= ringNm && $0.hex != lost }.count" in body(vm, "private func countRing()"), "and those count as not heard")
stale = body(vm, "private func checkStale()")
check("timeIntervalSince(viewNetworkAnsweredAt) > Self.networkDropInterval" in stale and secs("networkDropInterval") == 120,
      "with no answer the aircraft stay until they are two minutes old")
content = SWIFT["ios/StratoScan/Views/ContentView.swift"]
# Put away on purpose, the view is asked about afresh when it is back (review,
# 2026-12-11): it counted as just asked, and stayed empty for up to a minute.
clear = body(vm, "private func clearViewNetwork()")
check(before(clear, "viewNetworkPlan = nil", "guard !viewNetwork.isEmpty"), "clearing the network's aircraft forgets what was asked")
check("clearViewNetwork()" in body(vm, "private func pollOnce()") and "clearViewNetwork()" in body(vm, "@Published var networkOn: Bool")
      and "clearViewNetwork()" in body(vm, "func setDemo(") and vm.count("viewNetwork.removeAll()") == 2 and "viewNetwork = [:]" not in vm,
      "in every place that puts them away")
check("plan.isTiled && !viewNetwork.isEmpty ? 10 : 3" in pv, "and an empty wide view waits no longer than a small one")
check("let every = max(Self.networkInterval, viewNetworkInterval)" in pv and pv.count("reportedAt: item.reportedAt, every: every)") == 2,
      "each aircraft is carried on until the next answer, a minute off for a wide view")
ring = body(vm, "private func countRing()")
nh = body(vm, "func isNotHeard(")
check("!radarAnswers ? 0 :" in ring and "radarAnswers" in nh and "NetLattice.nm(r.lat, r.lon, c.lat, c.lon) <= ringNm" in nh,
      '"not heard" is said only while the radar answers, and within its ring')
check("viewModel.planes.isEmpty" in body(content, "private var countText: String"), "with the radar gone, the header counts the network's aircraft plainly")
detail_text = SWIFT["ios/StratoScan/Views/AircraftDetailView.swift"]
check(before(detail_text, "viewModel.isNotHeard(p)", "not heard by this radar") and detail_text.count("not heard by this radar") == 1,
      "and the details say it by the same rule")
check("if viewModel.viaAway && !viewModel.networkPaused {" in body(sky, "private var shown: [PlaneState]"),
      "Sky view takes the map's copies only while they are kept fresh")
check("unanswered >= 2 && viewModel.nearMe.isEmpty" in sky and "The public network isn't answering." in sky
      and "unanswered = look.busy || look.aircraft != nil ? 0 : unanswered + 1" in sky, "and says so when nothing answers")
check('Text(viewModel.rangeNm > NetworkFeed.singleUpToNm ? "Wide view is paused. Trying again soon." : "The public network is busy.")' in content and content.count("networkBusyNote") == 3
      and '"The public network is busy."' in sky, "a refusal is said on the map and in Sky view")
detail = SWIFT["ios/StratoScan/Views/AircraftDetailView.swift"]
credits = SWIFT["ios/StratoScan/Views/CreditsView.swift"]
check(all("NetworkCredit.current" in x for x in (content, detail, credits)), "the footer, the details and the credits name the source the relay gave")
check("network.url" in credits and "network.licenseURL" in credits, "and the credits link to it and to its license")
settings = SWIFT["ios/StratoScan/Views/SettingsView.swift"]
part = settings[settings.index('Toggle("Aircraft from the public network"'):]
part = part[:part.index("Airline marks")]
lines = re.findall(r'Text\("([^"]*)"\)', part)
check(lines == ["Public network", "Aircraft from \\(NetworkCredit.current.name). StratoScan's service is told only an area within about 30 miles of you or the map."],
      "Settings says it in one short line: %s" % lines)

# ---- compiled, against a stand-in radar ----------------------------------------------
RDU = (35.8776, -78.7875)
# a view panned 20 nm east of the radar; its middle, rounded, is (35.90, -78.40)
NEAR = (35.8812, -78.3987)
# a view 280 nm north-east
FAR = (40.6, -76.6)


def ghost(hexid, lat, lon, **kw):
    """An aircraft as network-compare.py's ghost_entry() sends it."""
    a = {"hex": hexid, "flight": None, "lat": lat, "lon": lon, "alt": 12000, "gs": 300.0, "track": 90.0,
         "seen_pos": 1.2, "type": None, "reg": None, "squawk": None, "vrate": 0, "emergency": None, "category": "A3"}
    a.update(kw)
    return a


IN_VIEW = [ghost("a00001", 35.95, -78.35, flight="DAL123 ", type="A321", reg="N123DL"),
           ghost("a00002", 35.85, -78.45, alt="ground")]
OUT_OF_VIEW = [ghost("a00003", 37.9, -76.0)]       # well past the 39 nm the phone would have asked for

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    mode = {"now": "normal"}
    asked = []          # (mode, query, app header) for every /network/around

    def answer(m):
        """The stand-in's answer in each mode: (status, body, seconds to wait first)."""
        whole = {"centre": {"lat": 35.9, "lon": -78.4}, "covered": 39, "discs": 1, "answered": 1, "pending": 0,
                 "partial": False, "source": {"name": "FlyItalyADSB", "credit": "x"}, "via": "relay", "at": time.time(), "fetched": 0.0}
        if m == "normal":
            return 200, dict(whole, ac=IN_VIEW + OUT_OF_VIEW), 0
        if m == "pending":      # the last answer for that place, a fresher one on its way
            return 200, {"ac": IN_VIEW[:1], "centre": {"lat": 35.9, "lon": -78.4}, "radius": 39, "source": {"name": "FlyItalyADSB", "credit": "x"},
                         "at": time.time() - 6, "fetched": 6.0, "stale": True, "pending": 1}, 0
        if m == "partial":      # some of a lattice view's discs, the rest still coming
            return 200, dict(whole, ac=IN_VIEW, discs=2, answered=1, pending=1, partial=True), 0
        if m == "clear":        # an empty sky, settled: that is an answer
            return 200, dict(whole, ac=[]), 0
        if m == "nothingyet":   # nothing yet, and more on its way
            return 200, {"ac": [], "centre": {"lat": 35.9, "lon": -78.4}, "radius": 39, "source": {"name": "FlyItalyADSB", "credit": "x"},
                         "at": time.time(), "fetched": None, "pending": 1}, 0
        if m == "old":          # a place's answer kept from long ago
            return 200, dict(whole, ac=IN_VIEW, fetched=900.0, stale=True), 0
        if m == "refused":
            return 503, {"error": "upstream unavailable", "detail": "URLError"}, 0
        if m == "toosoon":
            return 429, {"error": "asked too often; try again in a few seconds"}, 0
        if m == "notjson":
            return 200, "<html>a captive portal</html>", 0
        if m == "late":         # past the app's 5 s
            return 200, dict(whole, ac=IN_VIEW), 8
        return 404, {"error": "not found"}, 0

    class Radar(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path.startswith("/as/"):
                mode["now"] = path[4:]
                self.send_response(204)
                self.end_headers()
                return
            if path != "/network/around":
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            m = mode["now"]
            asked.append((m, query, self.headers.get("X-StratoScan-App")))
            status, out, wait = answer(m)
            time.sleep(wait)
            raw = out.encode() if isinstance(out, str) else json.dumps(out).encode()
            try:
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
            except OSError:
                pass        # the app gave up first

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Radar)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    radar_url = "http://127.0.0.1:%d" % server.server_address[1]

    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(r'''import Foundation
let a = CommandLine.arguments
APIConfig.awayURL = nil
APIConfig.baseURL = a[1]
let rdu = Coordinate(lat: %(rdu_lat)r, lon: %(rdu_lon)r)
let near = Coordinate(lat: %(near_lat)r, lon: %(near_lon)r)
let far = Coordinate(lat: %(far_lat)r, lon: %(far_lon)r)

/// The relay, standing in: what it was asked, and an answer made to order.
final class Relay: @unchecked Sendable {
    private let lock = NSLock()
    private var asked: [(Coordinate, Int, Int)] = []
    private var say: (Int, String?) = (200, nil)
    private var why = "busy"
    private var failFirst = 0
    func take() -> [(Coordinate, Int, Int)] { lock.withLock { let a = asked; asked = []; return a } }
    func set(_ status: Int, _ retry: String? = nil, failFirst n: Int = 0, why w: String = "busy") { lock.withLock { say = (status, retry); failFirst = n; why = w } }
    func answer(_ at: Coordinate, _ nm: Int, _ age: Int) -> (status: Int, data: Data, retryAfter: String?) {
        let (status, retry, reason): (Int, String?, String) = lock.withLock {
            asked.append((at, nm, age))
            if failFirst > 0 { failFirst -= 1; return (0, nil, why) }
            return (say.0, say.1, why)
        }
        guard status == 200 else { return (status, Data("{\"error\":\"x\",\"reason\":\"\(reason)\"}".utf8), retry) }
        // one at the area's middle; one at its rim, outside any view; one that doesn't parse
        let body = """
        {"now": 1, "total": 3, "age": 4, "stale": false, "ac": [
         {"hex": "b00001", "lat": \(at.lat), "lon": \(at.lon), "alt_baro": 9000, "gs": 200, "track": 90, "seen_pos": 12.5, "r": "N9RL", "t": "C172", "type": "adsb_icao"},
         {"hex": "b00002", "lat": \(at.lat + Double(nm) / 60 - 0.01), "lon": \(at.lon), "seen_pos": 1},
         {"hex": 7}],
         "source": {"id": "x", "name": "NewNet", "url": "https://example.com", "credit": "Flight data: NewNet", "license": "CC BY 4.0",
                    "license_url": "https://example.com/license"}}
        """
        return (200, Data(body.utf8), nil)
    }
}
// this Mac keeps a tool's defaults whatever its home is: none left from a run before, nor after
UserDefaults.standard.removeObject(forKey: "stratoscan.networkSource")
let relay = Relay()
NetworkFeed.relay = { at, nm, age in relay.answer(at, nm, age) }
func show(_ a: [(Coordinate, Int, Int)]) -> String { a.map { "\($0.0.lat),\($0.0.lon),\($0.1),\($0.2)" }.joined(separator: ";") }
func names(_ l: NetworkFeed.Look) -> String {
    guard let a = l.aircraft else { return "nil" }
    let items = a.map { "\($0.raw.hex):\($0.extra.r ?? "-"):\($0.extra.t ?? "-")" }.sorted().joined(separator: ",")
    return items.isEmpty ? "empty" : items
}
func look(_ name: String, around c: Coordinate, half: Double, radar: Coordinate?) async {
    _ = try? await URLSession.radar.data(for: URLRequest(url: URL(string: a[1] + "/as/" + name)!, timeoutInterval: 2))
    _ = relay.take()
    let t = Date()
    let l = await NetworkFeed.fetchView(around: c, halfNm: half, radar: radar)
    print("VIEW", name, names(l), relay.take().count, String(format: "%%.1f", Date().timeIntervalSince(t)))
}
print("CREDIT", NetworkCredit.current.name, "|", NetworkCredit.current.credit)
for m in ["normal", "pending", "partial", "clear", "nothingyet", "old", "refused", "toosoon", "notjson", "late"] {
    await look(m, around: near, half: 29.6, radar: rdu)
}
await look("far", around: far, half: 29.6, radar: rdu)
await look("unreachable", around: near, half: 29.6, radar: nil)
print("CREDIT", NetworkCredit.current.name, "|", NetworkCredit.current.credit)
NetworkCredit.keep(NetworkCredit(name: "Bad", url: "http://example.com", credit: "x", license: "y", licenseURL: "https://example.com"))
print("CREDIT", NetworkCredit.current.name)
func isNear(_ c: Coordinate, _ half: Double) -> String { NetworkFeed.nearRadar(c, halfNm: half, radar: rdu) ? "yes" : "no" }
print("NEAR", isNear(near, 30), isNear(near, 190), isNear(near, 191), isNear(Coordinate(lat: rdu.lat + 1.62, lon: rdu.lon), 30),
      isNear(Coordinate(lat: rdu.lat + 1.71, lon: rdu.lon), 30), isNear(far, 30))

// what the relay is asked
let me = Coordinate(lat: 35.9113, lon: -78.6307)
let sky = await NetworkFeed.fetch(around: me)
print("SKY", show(relay.take()), names(sky))
let age = sky.aircraft?.first.map { Date().timeIntervalSince($0.reportedAt) } ?? -1
print("AGE", age > 12.4 && age < 14)
_ = await NetworkFeed.fetchView(around: Coordinate(lat: -0.1, lon: 0.2), halfNm: 20, radar: nil)
print("ZERO", show(relay.take()))
_ = await NetworkFeed.fetchView(around: rdu, halfNm: 190, radar: nil)
print("ONE", show(relay.take()))
let wide = await NetworkFeed.fetchView(around: rdu, halfNm: 800, radar: nil)
print("WIDE", show(relay.take()), wide.partial)
relay.set(200, failFirst: 1)
let retried = await NetworkFeed.fetchView(around: rdu, halfNm: 250, radar: nil)
print("RETRY", relay.take().count, retried.partial)
relay.set(200, failFirst: 2)
let part = await NetworkFeed.fetchView(around: rdu, halfNm: 250, radar: nil)
print("PART", relay.take().count, part.partial, part.aircraft != nil)

// no gap anywhere in what a wide view covers, and every disc's place coarse
var worst = 0.0, coarse = true, most = 0
for lat in stride(from: -60.0, through: 60.0, by: 1.17) {
    for half in [191.0, 315, 400, 2000] {
        let c = Coordinate(lat: lat, lon: 171.2499 - (lat * 10).truncatingRemainder(dividingBy: 0.5))
        let plan = NetworkFeed.discs(around: c, halfNm: half)
        most = max(most, plan.discs.count)
        for d in plan.discs where d.at.lat * 2 != (d.at.lat * 2).rounded() || d.at.lon * 2 != (d.at.lon * 2).rounded() || abs(d.at.lon) > 180 || d.nm > 269 { coarse = false }
        if abs(lat) > 45 { continue }      // farther out the flat map itself is stretched
        if half <= 315, plan.coveredNm < half { coarse = false }
        for e in stride(from: -plan.coveredNm, through: plan.coveredNm, by: 15) {
            for n in stride(from: -plan.coveredNm, through: plan.coveredNm, by: 15) {
                let p = Geo.moved(c, east: e, north: n)
                worst = max(worst, plan.discs.map { NetLattice.nm($0.at.lat, $0.at.lon, p.lat, p.lon) }.min()!)
            }
        }
    }
}
print("GAPS", Int(worst.rounded(.up)), coarse, most)
// the poles: nothing the relay would refuse
for lat in [85.0, 89.9, -90] {
    for d in NetworkFeed.discs(around: Coordinate(lat: lat, lon: -179.9), halfNm: 2000).discs where !(abs(d.at.lat) <= 90 && abs(d.at.lon) <= 180) { coarse = false }
}
// every phone in one half-degree square asks the very same questions, however
// wide its view: one, four or nine discs together say no more than one
var squares = Set<String>()
for dLat in stride(from: -0.24, through: 0.24, by: 0.06) {
    for dLon in stride(from: -0.24, through: 0.24, by: 0.06) {
        let c = Coordinate(lat: 36 + dLat, lon: -79 + dLon)
        squares.insert([20.0, 250, 2000].map { h in NetworkFeed.discs(around: c, halfNm: h).discs.map { "\($0.at.lat),\($0.at.lon),\($0.nm)" }.joined(separator: ";") }.joined(separator: "|"))
    }
}
print("SQUARE", squares.count, NetworkFeed.discs(around: rdu, halfNm: 250).discs.count)
// and a single disc always holds its whole view
var short = 0
for k in 0..<4000 {
    let c = Coordinate(lat: Double(k %% 160) - 79.83 + Double(k) * 0.0137, lon: Double((k * 37) %% 359) - 179.4 + Double(k) * 0.00071)
    for half in [1.0, 20, 100, 190] {
        let plan = NetworkFeed.discs(around: c, halfNm: half)
        if NetLattice.nm(plan.discs[0].at.lat, plan.discs[0].at.lon, c.lat, c.lon) + plan.coveredNm > Double(plan.discs[0].nm) { short += 1 }
    }
}
print("HELD", short)

// when a moved view is asked about again
func within(_ c: Coordinate, _ half: Double, _ was: Coordinate, _ wasHalf: Double) -> String {
    NetworkFeed.discs(around: c, halfNm: half).isWithin(NetworkFeed.discs(around: was, halfNm: wasHalf), halfNm: half) ? "yes" : "no"
}
func east(_ nm: Double) -> Coordinate { Geo.moved(rdu, east: nm, north: 0) }
print("WITHIN", within(east(4), 20, rdu, 20), within(east(8), 20, rdu, 20), within(rdu, 60, rdu, 20), within(rdu, 10, rdu, 190),
      within(rdu, 2000, rdu, 1500), within(east(60), 2000, rdu, 2000), within(east(120), 2000, rdu, 2000))

// refusals
let W = NetworkFeed.refusedWait
print("WAITS", [W(1, nil), W(2, nil), W(3, nil), W(4, nil), W(9, nil), W(1, "40"), W(2, "40"), W(5, "40"), W(1, "300"), W(1, "99999"), W(1, "soon")].map { String(Int($0)) }.joined(separator: ","))
relay.set(503, "2")
let refused = await NetworkFeed.fetchView(around: rdu, halfNm: 800, radar: nil)
print("BUSY", relay.take().count, refused.busy, names(refused))
relay.set(200)
let held = await NetworkFeed.fetch(around: me)
print("HELDOFF", relay.take().count, held.busy)
// nor is a watched flight's question (#164), which is told how long is left
let w0 = await NetworkFeed.fetchView(around: far, halfNm: 106, radar: nil, maxAge: 120, quiet: .watch)
print("VIEWQUIET", relay.take().count, w0.busy, w0.quota, w0.aircraft == nil, (w0.retryAfterS ?? 0) > 0 && (w0.retryAfterS ?? 9) <= 2)
try? await Task.sleep(for: .seconds(2.2))
let after = await NetworkFeed.fetch(around: me)
print("AFTER", relay.take().count, after.busy, names(after))

// a watched flight's question (#164): the relay's, at its own age, and its refusals its own
func watch(_ c: Coordinate, radar: Coordinate? = nil) async -> NetworkFeed.Look {
    await NetworkFeed.fetchView(around: c, halfNm: 106, radar: radar, maxAge: 120, quiet: .watch)
}
func wait(_ l: NetworkFeed.Look) -> String { l.retryAfterS.map { String(Int($0.rounded(.up))) } ?? "-" }
_ = try? await URLSession.radar.data(for: URLRequest(url: URL(string: a[1] + "/as/normal")!, timeoutInterval: 2))
relay.set(200)
let w1 = await watch(near, radar: rdu)
print("WATCH", show(relay.take()), names(w1), w1.busy, w1.quota, w1.fromRadar, wait(w1))
relay.set(503, "2", why: "quota")
let w2 = await watch(far)
print("WATCHQUOTA", relay.take().count, names(w2), w2.busy, w2.quota, wait(w2))
// the map is not silenced by it: asked, refused in its own right, and counted from one
relay.set(200)
let v1 = await NetworkFeed.fetch(around: me)
print("WATCHVIEW", relay.take().count, v1.busy, names(v1))
// the watches wait, by what the relay said
let w3 = await watch(far)
print("WATCHHELD", relay.take().count, w3.busy, w3.quota, w3.aircraft == nil, (w3.retryAfterS ?? 0) > 0 && (w3.retryAfterS ?? 9) <= 2)
try? await Task.sleep(for: .seconds(2.2))
relay.set(429, nil)
let w4 = await watch(far)
print("WATCHBUSY", relay.take().count, w4.busy, w4.quota, wait(w4))
// refused with no time given: its own 15 s; the map is still asked
relay.set(200)
let v2 = await NetworkFeed.fetch(around: me)
let w5 = await watch(far)
print("WATCHWAIT", relay.take().count, v2.busy, w5.busy, (w5.retryAfterS ?? 0) > 12 && (w5.retryAfterS ?? 99) <= 15)
print("SECONDS", [NetworkFeed.retryAfterSeconds("40"), NetworkFeed.retryAfterSeconds(" 86400 "), NetworkFeed.retryAfterSeconds(nil),
                  NetworkFeed.retryAfterSeconds("soon"), NetworkFeed.retryAfterSeconds("0"), NetworkFeed.retryAfterSeconds("-5")]
      .map { $0.map { String(Int($0)) } ?? "-" }.joined(separator: ","), Int(NetworkFeed.watchRetryAfterMaxSeconds))
NetworkFeed.relay = nil
let none = await NetworkFeed.fetch(around: me)
print("NORELAY", none.busy, names(none))
UserDefaults.standard.removeObject(forKey: "stratoscan.networkSource")
''' % {"rdu_lat": RDU[0], "rdu_lon": RDU[1], "near_lat": NEAR[0], "near_lon": NEAR[1], "far_lat": FAR[0], "far_lon": FAR[1]})
    # Settings of this test's own: tests run side by side shared the app's on this Mac.
    (work / "APIConfig.swift").write_text(re.sub(r'(static let appGroup = )"[^"]*"', r'\1"stratoscan.test.netview"',
                                                 (IOS / "Shared" / "APIConfig.swift").read_text(encoding="utf-8")), encoding="utf-8")
    srcs = [str(work / "APIConfig.swift")] + [str(IOS / "Shared" / n) for n in ["Aircraft.swift", "AircraftFeedClient.swift", "DemoFeed.swift",
                                              "Geo.swift", "NetLattice.swift", "NetworkFeed.swift"]]
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "netview"), *srcs, str(work / "main.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the network code compiles with the radar asked first" + ("" if built.returncode == 0 else ": " + built.stderr[-600:]))
    if built.returncode == 0:
        home = work / "home"
        home.mkdir()
        # its settings in a home of its own, not this Mac's
        env = {"CFFIXED_USER_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin"}
        ran = subprocess.run([str(work / "netview"), radar_url], capture_output=True, text=True, timeout=180, env=env)
        lines = ran.stdout.splitlines()
        got = {l.split()[1]: l.split()[2:] for l in lines if l.startswith("VIEW ")}
        hits = lambda m: [q for (mm, q, _) in asked if mm == m]
        RADAR = "a00001:N123DL:A321,a00002:-:-"
        RELAY = "b00001:N9RL:C172"

        def view(m):
            v = got.get(m, ["?", "?", "99"])
            return v[0], int(v[1]) if v[1].isdigit() else -1, float(v[2])

        aircraft, relay, secs = view("normal")
        check(aircraft == RADAR, "a view near home is drawn from the radar's answer, with its names: %s" % aircraft)
        check("a00003" not in aircraft, "only what is within the disc the phone would have asked for")
        check(relay == 0, "and the relay is not asked that round (%d)" % relay)
        q = urllib.parse.parse_qs(hits("normal")[0]) if hits("normal") else {}
        check(hits("normal") == ["lat=35.90&lon=-78.40&half=30"],
              "the radar is asked once, for the middle rounded to 0.05° and the half-size in whole nm: %s" % hits("normal"))
        check(len(q) == 3 and all(re.fullmatch(r"-?\d+\.\d{2}", v[0]) and abs(float(v[0]) * 20 - round(float(v[0]) * 20)) < 1e-6
                                  for k, v in q.items() if k in ("lat", "lon")), "never more precise than that")
        check(all(h == "1" for (_, _, h) in asked), "every question says it is the owner's app")
        check(view("pending")[:2] == ("a00001:N123DL:A321", 0), "an answer with more on its way is drawn: %s" % got.get("pending"))
        check(view("partial")[:2] == (RADAR, 0), "and so is part of a view, the rest still coming: %s" % got.get("partial"))
        check(view("clear")[:2] == ("empty", 0), "an empty sky, settled, is an answer: %s" % got.get("clear"))
        for m, what in [("nothingyet", "nothing yet with more on its way"), ("refused", "a 503"), ("toosoon", "a 429"),
                        ("notjson", "an answer that isn't JSON"), ("old", "an answer kept for a quarter of an hour")]:
            aircraft, relay, secs = view(m)
            check(aircraft == RELAY and relay == 1 and len(hits(m)) == 1,
                  "%s falls back to the relay that round (%s, relay asked %d)" % (what, aircraft, relay))
        aircraft, relay, secs = view("late")
        check(aircraft == RELAY and relay == 1, "a radar that doesn't answer in time falls back too (%s)" % aircraft)
        check(4.5 <= secs <= 7.0, "within its 5 s limit, not the session's 12 (%.1f s)" % secs)
        check(view("far")[:2] == (RELAY, 1) and not hits("far"), "a view far from home never asks the radar: %s" % got.get("far"))
        check(view("unreachable")[:2] == (RELAY, 1) and not hits("unreachable"),
              "nor does any view while the radar isn't answering: %s" % got.get("unreachable"))
        nr = next((l.split()[1:] for l in lines if l.startswith("NEAR ")), None)
        check(nr == ["yes", "yes", "no", "yes", "no", "no"],
              "near home: within 100 nm of the radar, and no wider than 190 nm each way (%s)" % nr)
        said = lambda k: [l[len(k) + 1:] for l in lines if l.startswith(k + " ")]
        one = lambda k: (said(k) or [""])[0]
        check(said("CREDIT") == ["FlyItalyADSB | Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0", "NewNet | Flight data: NewNet", "NewNet"],
              "FlyItalyADSB is credited until the relay names another, and a source with a plain-http link is not taken: %s" % said("CREDIT"))
        check(one("SKY") == "36.0,-78.5,47,15 b00001:N9RL:C172",
              "the relay is told an area to half a degree and a round reach, for a phone with no radar too; its answer is cut to the view, one bad entry costs only itself: " + one("SKY"))
        check(one("AGE") == "true", "each aircraft is dated from when it was there, not when the answer came")
        check(one("ZERO").startswith("0.0,0.0,"), "0 is never sent as -0: " + one("ZERO"))
        check(one("ONE").endswith(",269,15") and ";" not in one("ONE"), "the widest single disc is 269 nm: " + one("ONE"))
        wide = one("WIDE").split(" ")[0].split(";")
        check(len(wide) == 9 and all(w.endswith(",269,60") for w in wide) and one("WIDE").endswith(" false"), "a wide view is nine, up to 60 s old (%d)" % len(wide))
        check(one("RETRY") == "5 false" and one("PART") == "5 true true", "a disc with no answer is tried once more, and a view without it says so: %s, %s" % (one("RETRY"), one("PART")))
        gaps = one("GAPS").split()
        check(len(gaps) == 3 and int(gaps[0]) <= 269 and gaps[1:] == ["true", "9"], "a wide view's discs leave no gap (worst %s nm of 269), their middles as coarse" % gaps[:1])
        check(one("SQUARE") == "1 4", "a wide view's questions say no more of where the phone is than one disc's: " + one("SQUARE"))
        check(one("HELD") == "0", "and one disc always holds its whole view, however its middle was rounded")
        check(one("WITHIN") == "yes no no yes yes yes no", "a view is asked about again at once only when it leaves what was asked for: " + one("WITHIN"))
        check(one("WAITS") == "15,30,60,120,120,40,80,120,300,600,15", "after refusals: Retry-After or 15 s, doubling to two minutes: " + one("WAITS"))
        check(one("BUSY") == "1 true nil", "a refusal ends a wide view's questions, and says busy: " + one("BUSY"))
        check(one("HELDOFF") == "0 true" and one("AFTER") == "1 false b00001:N9RL:C172", "the relay is left alone until its time, then asked: %s, %s" % (one("HELDOFF"), one("AFTER")))
        check(one("NORELAY") == "false nil", "with no relay nothing else is asked")
        check(one("WATCH") == "36.0,-78.5,160,120 b00001:N9RL:C172 false false false -" and not hits("normal")[1:],
              "a watched flight's question goes to the relay alone, near the radar too: a rounded area, 160 nm, up to 120 s old: " + one("WATCH"))
        check(one("WATCHQUOTA") == "1 nil true true 2", "refused, it says so, why, and how long the relay said to wait: " + one("WATCHQUOTA"))
        check(one("WATCHVIEW") == "1 false b00001:N9RL:C172", "and the map and Sky view are asked all the same: " + one("WATCHVIEW"))
        check(one("WATCHHELD") == "0 true false true true", "the watches are held back themselves until then, and told how long is left: " + one("WATCHHELD"))
        check(one("WATCHBUSY") == "1 true false -", 'a refusal that is not the month\'s allowance is "busy", with no time when none was given: ' + one("WATCHBUSY"))
        check(one("WATCHWAIT") == "1 false true true", "then the watches wait 15 s, and the map does not: " + one("WATCHWAIT"))
        check(one("VIEWQUIET") == "0 true false true true", "while the views have been told to wait, a watch is not asked either: " + one("VIEWQUIET"))
        check(one("SECONDS") == "40,86400,-,-,-,- 3600", "a Retry-After is read as it is; the feed's own hold is an hour at most: " + one("SECONDS"))
        if ran.returncode != 0:
            check(False, "the stand-in run ended badly: " + ran.stderr[-400:])
    server.shutdown()

    # ---- between answers -------------------------------------------------------------
    motion = work / "motion"
    motion.mkdir()
    (motion / "main.swift").write_text("""import SwiftUI
extension AircraftArt { static let shared: AircraftArt = .empty }
/// The radar screen's own limit, all the aircraft's motion needs of it.
enum RadarView { static let drMaxS: Double = 10 }
func report(_ east: Double, seen: Double, source: String = "") -> NormalizedAircraft {
    let c = Geo.moved(Coordinate(lat: 35.8776, lon: -78.7875), east: east, north: 0)
    let json = "{\\"hex\\":\\"a1\\",\\"lat\\":\\(c.lat),\\"lon\\":\\(c.lon),\\"gs\\":360,\\"track\\":90,\\"alt_baro\\":9000,\\"seen_pos\\":\\(seen)\\(source)}"
    return NormalizedAircraft.normalize(try! JSONDecoder().decode(RawAircraft.self, from: Data(json.utf8)),
                                        home: Coordinate(lat: 35.8776, lon: -78.7875), trustPrecomputed: false)!
}
func at(_ p: PlaneState, _ s: Double) -> Double { Geo.localOffset(of: p.estimated(at: Date().addingTimeInterval(s))!, from: Coordinate(lat: 35.8776, lon: -78.7875)).east }
func f(_ x: Double) -> String { String(format: "%.2f", x) }
// 360 kt is 0.1 nm a second; reported 10 s ago at 0
let p = PlaneState(hex: "a1", from: report(0, seen: 10), reportedAt: Date().addingTimeInterval(-10))
print("CARRIED", f(at(p, 0)), f(at(p, 15)), f(at(p, 20)), f(at(p, 60)), p.isNetwork)
// the next answer, half a mile off the estimate: from there, gliding
let before = at(p, 0)
p.apply(report(1.5, seen: 0), reportedAt: Date())
print("GLIDE", f(before), f(at(p, 0)), f(at(p, 3)))
// an older report than the one in hand changes nothing
p.apply(report(-3, seen: 40), reportedAt: Date().addingTimeInterval(-40))
print("OLDER", f(at(p, 3)), p.history.count)
// the radar's own: from when it came, 10 s at most
let h = PlaneState(hex: "a2", from: report(0, seen: 3))
print("HEARD", f(at(h, 5)), f(at(h, 60)), h.isNetwork)
// the network's, in the radar's own feed ("seenPos"), read again every second
// while its list comes once a minute: 56 s old on arrival
func ring(_ east: Double, _ age: Double) -> NormalizedAircraft {
    let c = Geo.moved(Coordinate(lat: 35.8776, lon: -78.7875), east: east, north: 0)
    let json = "{\\"hex\\":\\"a3\\",\\"lat\\":\\(c.lat),\\"lon\\":\\(c.lon),\\"gs\\":360,\\"track\\":90,\\"alt\\":9000,\\"seenPos\\":\\(age),\\"source\\":\\"network\\",\\"operator\\":{\\"kind\\":\\"airline\\",\\"label\\":\\"Delta\\",\\"color\\":\\"#003366\\"}}"
    return NormalizedAircraft.normalize(try! JSONDecoder().decode(RawAircraft.self, from: Data(json.utf8)),
                                        home: Coordinate(lat: 35.8776, lon: -78.7875), trustPrecomputed: true)!
}
let n = PlaneState(hex: "a3", from: ring(0, 56))
n.apply(ring(0, 56))
print("RING", f(at(n, 0)), f(at(n, 60)), f(at(n, 200)), n.isNetwork)
// the antenna's aircraft, lost to it: the network's older report moves
// nothing, but it is the network's now, and labeled
let l = PlaneState(hex: "a3", from: report(5, seen: 0))
l.apply(ring(0, 40))
print("LOST", f(at(l, 0)), f(at(l, 30)), l.airlineLabel == "Delta", l.isNetwork)
// a wide view, asked once a minute: carried until the next answer, two minutes at most
let w = PlaneState(hex: "a4", from: report(0, seen: 1), reportedAt: Date().addingTimeInterval(-1), every: 60)
w.apply(report(0, seen: 1), reportedAt: Date().addingTimeInterval(-1), every: 60)
print("WIDE", f(at(w, 60)), f(at(w, 100)), w.carryS! <= 120)
let o = PlaneState(hex: "a5", from: report(0, seen: 90), reportedAt: Date().addingTimeInterval(-90), every: 60)
print("OLDEST", f(at(o, 100)))
""")
    srcs = [str(IOS / x) for x in ["Shared/Aircraft.swift", "Shared/AirlineTable.swift", "Shared/Geo.swift", "StratoScan/Models/PlaneState.swift",
                                   "StratoScan/Models/NormalizedAircraft.swift", "StratoScan/Theme/Palette.swift"]]
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(motion / "motion"), *srcs, str(motion / "main.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the aircraft's motion compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-900:]))
    if built.returncode == 0:
        out = {l.split(" ")[0]: l.split(" ")[1:] for l in subprocess.run([str(motion / "motion")], capture_output=True, text=True, timeout=60).stdout.splitlines()}
        num = lambda k: [float(x) for x in out.get(k, []) if re.fullmatch(r"-?[\d.]+", x)]
        close = lambda a, b: len(a) == len(b) and all(abs(x - y) <= 0.06 for x, y in zip(a, b))
        check(close(num("CARRIED"), [1.0, 2.5, 3.0, 3.0]) and out["CARRIED"][-1] == "true",
              "a network aircraft is carried on from when it was reported, past the next answer, then waits: %s" % out.get("CARRIED"))
        check(close(num("GLIDE"), [1.0, 1.0, 1.8]), "a new report moves it from where it was drawn, without a jump: %s" % out.get("GLIDE"))
        check(close(num("OLDER"), [1.8, 2]), "an older report from another disc doesn't pull it back: %s" % out.get("OLDER"))
        check(close(num("HEARD"), [0.5, 1.0]) and out["HEARD"][-1] == "false", "the radar's own aircraft move as before: %s" % out.get("HEARD"))
        check(close(num("RING"), [5.6, 11.6, 12.0]) and out["RING"][-1] == "true",
              "the network's in the radar's feed are dated by it, and carried until its next list, two minutes at most: %s" % out.get("RING"))
        check(close(num("LOST"), [5.0, 8.0]) and out["LOST"][-2:] == ["true", "true"], "one the antenna lost stays where it was heard, as the network's: %s" % out.get("LOST"))
        check(close(num("WIDE"), [6.1, 6.6]) and out["WIDE"][-1] == "true", "a wide view's keep moving for its minute: %s" % out.get("WIDE"))
        check(close(num("OLDEST"), [12.0]), "and nothing is carried past two minutes: %s" % out.get("OLDEST"))
    shutil.rmtree(work, ignore_errors=True)

print("app network-view checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
