#!/usr/bin/env python3
"""The app with no radar and no location opens a map all the same (#211, 2026-12-17).

In an airliner's seat, where GPS gets no fix, the app said "FINDING YOU..."
for good: drags and pinches did nothing, the network was never asked, and the
demo was the only way on. People must be able to open it, look round the map
and look at aircraft without the app knowing where they are.

Now the map opens at a start place when no fix has come in about 10 s, and at
once when none is coming (refused in iOS, or "Use my location" off) or with
"Look around now". The start place is the last place the map was at, kept on
the phone to a tenth of a degree, or on a first launch a large airport worked
out from the phone's time zone and region. It is a resting place like the
radar's. A fix that comes later moves the map only if the person has not.
"Go to a place" finds an airport or a city in a list that is in the app.

The first part reads the app's Swift, its asset and the privacy page. Where
swiftc is installed the second compiles the app's own PhoneLocation.swift
(the switch, the airports, the start places) and the view model's view,
follow, demo and radar code, with stand-ins for iOS's location and the rest,
and runs sessions through them. Nothing here asks a real service or a real
location.

Run: python3 tests/test_app_no_fix.py
"""
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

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


APP = IOS / "StratoScan"
raw_vm = (APP / "ViewModels/RadarViewModel.swift").read_text()
raw_loc = (APP / "Location/PhoneLocation.swift").read_text()
vm, loc = code(raw_vm), code(raw_loc)
content = code((APP / "Views/ContentView.swift").read_text())
settings = code((APP / "Views/SettingsView.swift").read_text())
sky = code((APP / "Views/SkyView.swift").read_text())
compass = code((APP / "Views/CompassView.swift").read_text())
detail = code((APP / "Views/AircraftDetailView.swift").read_text())

# ---- the airports: the app's copy is the source's ------------------------------------------
made = subprocess.run([sys.executable, "-I", str(ROOT / "scripts/app-airports.py"), "--check"], capture_output=True, text=True)
check(made.returncode == 0, "the app's airports are deploy/airports.json's: " + (made.stdout + made.stderr).strip()[-200:])
dataset = APP / "App/Assets.xcassets/Airports.dataset"
table = (dataset / "airports.tsv").read_text(encoding="utf-8")
rows = [line.split("\t") for line in table.splitlines() if not line.startswith("#")]
source = {(a["icao"] if re.fullmatch("[A-Z]{4}", a["icao"]) else "", a["code"]): a
          for a in json.loads((ROOT / "deploy/airports.json").read_text())["airports"]}
by_code = {r[0] or r[1]: r for r in rows}
check(len(rows) == len(by_code) >= len(source) - 5 and all(len(r) == 11 for r in rows), "one line an airport, %d of %d" % (len(rows), len(source)))
wrong = [r[0] or r[1] for r in rows
         if not any(a["name"].split() == r[2].split() and abs(a["lat"] - float(r[6])) < 0.001 and abs(a["lon"] - float(r[7])) < 0.001
                    and (a["size"] == "large") == (r[8] in ("L", "C")) and a["country"] == r[5]
                    for a in (source.get((r[1], r[0])), source.get((r[1], r[1])), *(v for k, v in source.items() if k[0] == r[1] or k[1] == r[0])) if a)]
check(not wrong, "each with its source's name, place, country and size" + (": not " + ", ".join(wrong[:5]) if wrong else ""))
check(all(r[3] == " ".join(a["city"].split()) for r in rows for a in [source.get((r[1], r[0]))] if a and r[0] != "CXR") and "aiurport" not in table,
      "and its city, but for the one the table has garbled")
check(len(table.encode()) < 260_000, "less than half the source's size (%d KB)" % (len(table.encode()) // 1024))
check(json.loads((dataset / "Contents.json").read_text())["data"][0]["filename"] == "airports.tsv"
      and 'NSDataAsset(name: "Airports")' in loc, "in the asset catalog, under the name the app reads")
notices = (ROOT / "THIRD_PARTY_NOTICES.md").read_text()
check("Airports.dataset/airports.tsv" in notices and "Public domain" in notices, "the second copy is in THIRD_PARTY_NOTICES.md")

# ---- the screen says so --------------------------------------------------------------------
where = body(content, "private var locationText: String")
check('return (location.notComing || !viewModel.wantsLocation ? "NOT USING YOUR LOCATION\\n" : "YOUR LOCATION NOT FOUND YET\\n")' in where
      and "(viewModel.placeName ?? viewModel.nearName).map" in where,
      "the header says it isn't using the location, or hasn't found it, and what the map is on")
check(where.index("viewModel.followCentred") < where.index("viewModel.withoutLocation") < where.index('return "FINDING YOU…"'),
      "after a view kept on a followed aircraft, before finding you")
foot = content.split("private func footer(_ geo: GeometryProxy) -> some View {")[1]
check('Label("Look around now"' in foot and "viewModel.lookAround()" in foot, "while a fix is waited for, a way on without it")
check('viewModel.aroundMe ? "PUBLIC NETWORK · AROUND YOU" : "PUBLIC NETWORK"' in foot
      and 'viewModel.aroundMe ? "FINDING AIRCRAFT AROUND YOU…" : "FINDING AIRCRAFT…"' in foot
      and 'viewModel.me == nil ? "FINDING YOU…" : "AROUND YOU' in content,
      "AROUND YOU is said only with the view on the phone")
check('viewModel.withoutLocation ? "—"' in detail, "an aircraft's distance is from the radar or the phone, or not given")
check("guard let p = viewModel.meOffset" not in content and "me.map { Geo.localOffset(of: $0, from: viewCentre) }" in vm,
      "YOU is drawn only where the phone is")

# ---- the screen tells the model -------------------------------------------------------------
check(".onChange(of: location.notComing, initial: true) { _, none in viewModel.locationOff = none }" in content,
      "refused or turned off, the map does without it at once, from the launch")
check("if phase == .background { viewModel.leaveScreen() }" in content and "viewModel.resume()" in content,
      "the wait stops in the background and starts again after")
check(".onChange(of: location.allowed) { _, on in if on && viewModel.wantsLocation && !showWelcome { location.start() } }" in content,
      "turned on again in Settings, it starts if the view wants it")
check("viewModel.placeWaitHeld = true" in content and "viewModel.placeWaitHeld = false" in body(content, "private func finishWelcome()"),
      "no wait is counted under the welcome")
welcome = body(content, "private struct WelcomeView: View {")
without = content.split("without: {")[1].split("},")[0]
check("Button(action: without)" in welcome and "Look around without my location" in welcome
      and "location.allowed = false" in without and "viewModel.lookAround()" in without and "location.start()" not in without,
      "the welcome offers going on without a location, and keeps that as a no")

# ---- opened away from home (#236) ------------------------------------------------------------
check("if viewModel.wantsLook { location.look(isAway: viewModel.isAway) }" in content
      and "if wants { location.look(isAway: viewModel.isAway) } else if !viewModel.wantsLocation { location.endLook() }" in content,
      "opened with a radar, it looks at once whether the phone is away")
check("if phase == .active, viewModel.wantsLook { location.look(isAway: viewModel.isAway) }" in content
      and "if phase == .background { location.endLook() }" in content, "and again on the way back, not going on in the background")
check('if location.looking, viewModel.mayGoToPhone { return "FINDING YOU…" }' in where, "and the header says so while it does")

# ---- the fingers -----------------------------------------------------------------------------
radar_view = code((APP / "Views/RadarView.swift").read_text())
check("viewModel.pinch(&pinchStart, to: Double(value.magnification)" in radar_view
      and "viewModel.drag(&dragStart, to: value.translation" in radar_view
      and not re.search(r"(pinchStart|dragStart) = [^n]", radar_view) and "viewModel.pan(" not in radar_view,
      "a pinch and a drag take their start from the model, once there is a map (HELD below)")
check("if showsWallButton(geo.size.width) {" in content and "canWallMode && width >= 420" in content,
      "a narrow iPad window leaves wall mode's button out rather than cut the others")
check("iPhone Settings" not in content + compass + settings and "iPhone's Settings" not in content + compass + settings,
      "on an iPad nothing new says iPhone")

# ---- "Go to a place" ------------------------------------------------------------------------
goto = body(content, "private struct GoToView: View {")
check('.accessibilityLabel("Go to a place")' in content and "showGoTo = true" in content and "viewModel.goTo(airport.place)" in content,
      "a button on the top bar opens it, radar or none, and it moves the map")
check("AirportTable.search(text)" in goto and ".searchable(" in goto and ".accessibilityLabel(" in goto
      and not re.search(r"URLSession|NetworkFeed|RelayClient|http", goto), "it searches on the phone, with words for VoiceOver")
place_code = raw_loc.split("// ---- places without a location")[1]
check(not re.search(r"URLSession|URLRequest|NetworkFeed|RelayClient|CLLocation", code(place_code)),
      "neither the search nor the start place asks a service or iOS's location")
users = [p.name for p in IOS.rglob("*.swift") if "StartPlaces" in p.read_text() or "stratoscan.lastPlace" in p.read_text()]
check(sorted(users) == ["PhoneLocation.swift", "RadarViewModel.swift"], "the kept place is read only by the map")

# ---- the switch -----------------------------------------------------------------------------
check('Toggle("Use my location", isOn: $location.inUse)' in settings, "Settings has the switch")
part = settings.split('Toggle("Use my location"')[1].split("Aircraft from the public network")[0]
check("Alerts about where you are" in part and "setting up a radar" in part and "doesn't change" in part,
      "and says it leaves the alerts and the radar's setup alone")
for name in ("Location/ApproachReporter.swift", "Setup/RadarSetup.swift", "Pairing/PushManager.swift"):
    check("useMyLocation" not in (APP / name).read_text(), "%s goes by its own" % name)
check(len(re.findall(r"requestWhenInUseAuthorization", loc)) == 1 and "guard allowed, !started else { return }" in body(loc, "func start()"),
      "iOS is asked in one place, with the switch on")
check("if location.notComing {" in sky and "location.turnOn()" in sky and "isn't using your location" in sky, "Sky view says what it needs, with a way to turn it on")
check("isn't using your location" in compass and "location.turnOn()" in compass, "so does the Compass")

# ---- the privacy page ------------------------------------------------------------------------
privacy = " ".join((ROOT / "docs/privacy.md").read_text().split())
check("rounded to a tenth of a degree" in privacy and "The app sends it nowhere" in privacy, "it says what is kept, how coarse, and that it is sent nowhere")
check("The search for an airport or a city runs on your phone" in privacy and '"Use my location" in the app\'s own Settings' in privacy,
      "and that the search is on the phone, and the switch")

# ---- compiled --------------------------------------------------------------------------------
STANDINS = r'''
import Foundation
import Combine
// iOS's location, pretended: what it was asked, and what it answers.
/// The app's settings, in memory: the Mac's own are not touched.
final class UserDefaults { static let standard = UserDefaults()
    private var kept: [String: Any] = [:]
    func set(_ v: Any?, forKey k: String) { kept[k] = v }
    func object(forKey k: String) -> Any? { kept[k] }
    func string(forKey k: String) -> String? { kept[k] as? String }
    func data(forKey k: String) -> Data? { kept[k] as? Data }
    func removeObject(forKey k: String) { kept[k] = nil } }
struct CLLocationCoordinate2D { var latitude: Double; var longitude: Double }
final class CLLocation { let coordinate: CLLocationCoordinate2D; let timestamp: Date; let horizontalAccuracy: Double
    init(_ la: Double, _ lo: Double, age: Double = 0, accuracy: Double = 10) {
        coordinate = .init(latitude: la, longitude: lo); timestamp = Date().addingTimeInterval(-age); horizontalAccuracy = accuracy } }
final class CLHeading { var trueHeading = -1.0, magneticHeading = 0.0, headingAccuracy = 5.0 }
enum CLAuthorizationStatus { case notDetermined, restricted, denied, authorizedAlways, authorizedWhenInUse }
let kCLLocationAccuracyNearestTenMeters = 10.0
protocol CLLocationManagerDelegate: AnyObject {
    func locationManagerDidChangeAuthorization(_ m: CLLocationManager)
    func locationManager(_ m: CLLocationManager, didUpdateLocations locations: [CLLocation])
}
final class CLLocationManager {
    static var status = CLAuthorizationStatus.notDetermined
    static var asked = 0
    static func headingAvailable() -> Bool { true }
    weak var delegate: CLLocationManagerDelegate?
    var desiredAccuracy = 0.0, distanceFilter = 0.0, headingFilter = 0.0
    var headingBody: UIView?
    var running = false
    /// Times it went from still to running: only that has iOS say where the phone is afresh.
    var begun = 0
    /// iOS's last fix, whoever asked for it.
    static var cached: CLLocation?
    var location: CLLocation? { CLLocationManager.cached }
    static weak var last: CLLocationManager?
    init() { CLLocationManager.last = self }
    var authorizationStatus: CLAuthorizationStatus { CLLocationManager.status }
    func requestWhenInUseAuthorization() { CLLocationManager.asked += 1 }
    func startUpdatingLocation() { if !running { begun += 1 }; running = true }
    func stopUpdatingLocation() { running = false }
    func startUpdatingHeading() {}
    func stopUpdatingHeading() {}
}
class UIView {}
@MainActor final class UIApplication {
    static let shared = UIApplication()
    static let openSettingsURLString = "app-settings:"
    static var opened = 0
    func open(_ u: URL) { UIApplication.opened += 1 }
}
final class NSDataAsset { let data: Data
    init?(name: String) { guard name == "Airports", let d = FileManager.default.contents(atPath: CommandLine.arguments[1]) else { return nil }; data = d } }
enum DemoFeed { static var isOn = false }
enum AircraftFeedClient { static var showNetwork = true }
final class WatchSync { static let shared = WatchSync(); func push() {} }
enum RunwayClient {}
enum Alt { case air; var isGround: Bool { false } }
enum WatchRules { static func isHidden(dbFlags: Int?) -> Bool { ((dbFlags ?? 0) & 12) != 0 } }     // #152: stands in for the real one
final class PlaneState { let hex: String; var cs = "TEST1", lat: Double?, lon: Double?, realHdg: Double? = 90, hdg = 90.0, speed: Double? = 400
    var dbFlags: Int?
    var alt = Alt.air, fixAt: Date? = Date(), lastSeen = Date()
    var displayCoordinate: Coordinate? { lat.flatMap { la in lon.map { Coordinate(lat: la, lon: $0) } } }
    init(_ hex: String, _ c: Coordinate) { self.hex = hex; lat = c.lat; lon = c.lon } }
'''

VIEW = r'''
@MainActor final class M: ObservableObject {
    let ringNm: Double = 20
    static let minRangeNm = 1.0
    static let maxRangeNm = 2000.0
    static let followMaxS: TimeInterval = 2 * 3600
    static let followKey = "stratoscan.test.follow"
    let staleInterval: TimeInterval = 15
    let connectGrace: TimeInterval = 0.2
    var hasRadar = true
    var isDemo = false
    var networkOn = true
    var viaAway = false
    var connected = false
    var connecting = true
    var connectingSince = Date()
    var everResumed = false
    var lastGoodFetch = Date.distantPast
    var graceTask: Task<Void, Never>?
    var needTrails = true
    var awayCentred = false
    var receiverLag: Double?
    var runwayGeoJSON: Data?
    var planes: [String: PlaneState] = [:]
    var viewNetwork: [String: PlaneState] = [:]
    var nearMe: [String: PlaneState] = [:]
    var followFix: FollowedFix?
    var followSearching = false
    /// No watched flight here (#170): an ordinary follow, kept in preferences.
    var followMark: (estimated: Bool, position: [Double]?)? { nil }
    var followTakenFromWatch: Bool { false }
    var followAskedAt = Date.distantPast
    var followSavedAt = Date.distantPast
    struct CompassOpen: Equatable { let hex: String; let onRadar: Bool }
    var compass: CompassOpen?
    func touched() {}
    func countRing() {}
    func clearViewNetwork() {}
    func loadHome() async {}
    /// What pollOnce does of this, at each of its rounds.
    func poll() { if !hasRadar && !isDemo { connected = false; connecting = false }; autoCentre(); checkPlace(); keepPlace() }
    /// What start() does of this.
    func launch(home h: Coordinate? = nil) { resume(); restoreFollow(); if let h { home = h }; poll() }
    %s
}
'''

SESSION = r'''
func say(_ tag: String, _ ok: Bool) { print(tag, ok ? "yes" : "no") }
func near(_ x: Coordinate, _ y: Coordinate, _ by: Double = 1e-6) -> Bool { abs(x.lat - y.lat) < by && abs(x.lon - y.lon) < by }
let rdu = Coordinate(lat: 35.8776, lon: -78.7875)
let far = Coordinate(lat: 51.47, lon: -0.46)
let d = UserDefaults.standard
func forget() { for k in [StartPlaces.key, "stratoscan.useMyLocation", PhoneLocation.heldKey, M.followKey] { d.removeObject(forKey: k) }
    CLLocationManager.status = .notDetermined; CLLocationManager.asked = 0; CLLocationManager.cached = nil; DemoFeed.isOn = false }
func pause(_ s: Double) async { try? await Task.sleep(for: .seconds(s)) }

/// A phone with the app open: the location and the model joined as
/// ContentView joins them.
@MainActor final class Phone {
    let location = PhoneLocation()
    let vm = M()
    var sinks: [AnyCancellable] = []
    init(radar: Bool = false) { vm.hasRadar = radar; sinks.append(location.$coordinate.sink { [vm] in vm.me = $0 }) }
    /// ContentView's onChange(of:) for what changed, as SwiftUI runs them after an update.
    /// The location is started when the view comes to want it, not at every look.
    func settle() async { for _ in 0..<3 { await Task.yield() }; await pause(0.01)
        vm.locationOff = location.notComing
        let wants = vm.wantsLocation, on = location.allowed, centred = vm.centreOnMe
        if wants && !wanted { location.startByItself(); vm.locationOff = location.notComing }      // held or not (#242)
        if on && !allowed && wants || centred && !onMe { location.start(); vm.locationOff = location.notComing }
        (wanted, allowed, onMe) = (wants, on, centred)
        let look = vm.wantsLook
        if look && !looks { location.look(isAway: vm.isAway) } else if !look && looks && !vm.wantsLocation { location.endLook() }
        looks = look }
    /// The app away and back, as ContentView's scenePhase has it.
    func leave() async { location.endLook(); vm.leaveScreen(); await settle() }
    func back() async { vm.resume(); if vm.wantsLook { location.look(isAway: vm.isAway) }; await settle() }
    /// The header says "FINDING YOU…" over the radar's sky.
    var finding: Bool { location.looking && vm.mayGoToPhone }
    var looks = false, wanted = false, allowed = true, onMe = false
    /// The location arrow, as ContentView has it.
    func arrow() async { if location.off { return }; location.start(); vm.locationOff = location.notComing; vm.tapLocationArrow(); await settle() }
    func open(home: Coordinate? = nil) async { vm.launch(home: home); await settle() }
    func status(_ s: CLAuthorizationStatus) async { CLLocationManager.status = s; location.locationManagerDidChangeAuthorization(CLLocationManager.last!); await settle() }
    func fix(_ c: Coordinate, age: Double = 0) async { location.locationManager(CLLocationManager.last!, didUpdateLocations: [CLLocation(c.lat, c.lon, age: age)]); await settle() }
}
let saved = Coordinate(lat: 40.64, lon: -73.78)

@MainActor func run() async {
    // ---- no fix: 10 s, then the start place ----
    forget(); StartPlaces.keep(saved)
    var p = Phone(); CLLocationManager.status = .authorizedWhenInUse
    await p.open()
    say("WAITS", !p.vm.hasViewCentre && p.vm.startPlace == nil)
    p.vm.pan(to: far); p.vm.poll()
    say("NOTHINGYET", p.vm.panCentre == nil && p.vm.startPlace == nil)
    await pause(0.45)
    say("TIMEOUT", p.vm.hasViewCentre && near(p.vm.viewCentre, Coordinate(lat: 40.6, lon: -73.8)) && p.vm.atStartPlace)
    say("RESTS", !p.vm.isZoomed && !p.vm.onPhone && p.vm.restsOnPhone && !p.vm.aroundMe && p.vm.withoutLocation && p.vm.meOffset == nil)
    say("NAMED", (p.vm.placeName ?? "").hasPrefix("near "))
    // a late fix, nothing touched: the map goes to the phone
    await p.fix(rdu)
    say("LATEFIX", near(p.vm.viewCentre, rdu) && p.vm.rangeNm == 20 && !p.vm.isZoomed && p.vm.onPhone && p.vm.aroundMe && !p.vm.withoutLocation)
    // the fix lost again (no more come): it stays where the phone was last
    await pause(0.4); p.vm.poll()
    say("FIXLOST", near(p.vm.viewCentre, rdu) && p.vm.startPlace == nil)

    // the clock, without sleeping: 9 s is not yet, 10 s is
    forget(); p = Phone(); CLLocationManager.status = .authorizedWhenInUse
    p.vm.hasRadar = false; p.vm.connecting = false
    let t0 = Date(); p.vm.checkPlace(now: t0); p.vm.checkPlace(now: t0.addingTimeInterval(M.fixWaitS * 0.9))
    let early = p.vm.startPlace == nil
    p.vm.checkPlace(now: t0.addingTimeInterval(M.fixWaitS + 0.001))
    say("CLOCK", early && p.vm.startPlace != nil)

    // ---- a late fix after each thing that counts as moving ----
    func late(_ act: (M) -> Void) async -> (stays: Bool, p: Phone) {
        forget(); StartPlaces.keep(saved)
        let q = Phone(); CLLocationManager.status = .authorizedWhenInUse
        await q.open(); q.vm.lookAround()
        q.vm.viewNetwork["a1"] = PlaneState("a1", Coordinate(lat: 40.7, lon: -73.5))
        act(q.vm)
        let was = q.vm.viewCentre, range = q.vm.rangeNm
        await q.fix(rdu)
        return (near(q.vm.viewCentre, was, 1e-3) && q.vm.rangeNm == range, q)
    }
    var r = await late { _ in }
    say("LOOKNOW", !r.stays && near(r.p.vm.viewCentre, rdu))
    r = await late { $0.pan(to: far) };  say("DRAGSTAYS", r.stays)
    r.p.vm.tapLocationArrow()
    say("ARROWGOES", near(r.p.vm.viewCentre, rdu) && r.p.vm.rangeNm == 20 && r.p.vm.onPhone)
    r = await late { $0.zoom(to: 10, anchor: CGPoint(x: 0, y: 0), from: ($0.rangeNm, $0.viewCentre)) }
    say("PINCHSTAYS", r.stays && r.p.vm.rangeNm == 10)
    r = await late { $0.selectedHex = "a1" }
    say("DETAILSSTAY", r.stays && r.p.vm.isZoomed)
    r = await late { $0.selectedHex = "a1"; $0.selectedHex = nil }
    say("DETAILSCLOSED", r.stays)
    r = await late { $0.selectedHex = nil }
    say("TAPONNOTHING", !r.stays)
    r = await late { $0.follow("a1") }
    say("FOLLOWSTAYS", r.stays && r.p.vm.followCentred)
    r.p.vm.resetView()
    say("FOLLOWRESET", near(r.p.vm.viewCentre, rdu) && r.p.vm.followHex == "a1")
    r = await late { $0.goTo(Place(coordinate: far, name: "London (LHR)")) }
    say("GOTOSTAYS", r.stays && r.p.vm.placeName == "London (LHR)")
    r = await late { $0.pan(to: far); $0.resetView() }
    say("RESETTHENFIX", !r.stays && near(r.p.vm.viewCentre, rdu))
    r = await late { $0.pan(to: far); $0.tapLocationArrow() }
    say("ARROWFIRST", near(r.p.vm.viewCentre, rdu) && r.p.vm.rangeNm == 20 && r.p.vm.panCentre == nil)

    r = await late { $0.tapLocationArrow(); $0.zoom(to: 5, anchor: CGPoint(x: 0.5, y: 0), from: ($0.rangeNm, $0.viewCentre)) }
    say("ARROWTHENPINCH", r.stays && r.p.vm.rangeNm == 5)
    r = await late { $0.tapLocationArrow(); $0.selectedHex = "a1" }
    say("ARROWTHENDETAILS", r.stays)

    // ---- fingers held while the map opens ----
    func held(_ act: (M) async -> Void) async -> M {
        forget(); StartPlaces.keep(saved)
        let q = Phone(); CLLocationManager.status = .authorizedWhenInUse
        await q.open(); await act(q.vm); q.vm.poll(); return q.vm
    }
    let opened = Coordinate(lat: 40.6, lon: -73.8)
    var m = await held { v in
        var s: M.DragStart?
        v.drag(&s, to: CGSize(width: 30, height: 0), radius: 180); let none = s == nil && !v.hasViewCentre
        await pause(0.45)
        v.drag(&s, to: CGSize(width: 80, height: 10), radius: 180)
        let still = near(v.viewCentre, opened)
        v.drag(&s, to: CGSize(width: 80, height: 100), radius: 180)      // 90 points down: 20 nm north
        say("HELDDRAGSTART", none && still)
    }
    say("HELDDRAG", near(m.viewCentre, Coordinate(lat: 40.6 + 20.0 / 60, lon: -73.8), 0.01) && StartPlaces.kept.map { near($0, opened, 0.5) } == true)
    m = await held { v in
        var s: M.PinchStart?
        v.pinch(&s, to: 1.5, anchor: CGPoint(x: 0.2, y: 0.1)); let none = s == nil && v.rangeNm == 20
        await pause(0.45)
        v.pinch(&s, to: 2, anchor: CGPoint(x: 0.2, y: 0.1))
        say("HELDPINCHSTART", none && near(v.viewCentre, opened, 0.005) && v.rangeNm == M.startRangeNm)
        v.pinch(&s, to: 4, anchor: CGPoint(x: 0.2, y: 0.1))
    }
    say("HELDPINCH", m.rangeNm == 20 && near(m.viewCentre, opened, 0.2) && StartPlaces.kept.map { near($0, opened, 0.5) } == true)
    forget(); p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    var hold: M.DragStart?
    p.vm.drag(&hold, to: CGSize(width: 30, height: 0), radius: 180); await p.fix(rdu)
    p.vm.drag(&hold, to: CGSize(width: 40, height: 0), radius: 180)
    say("HELDTOFIX", near(p.vm.viewCentre, rdu))
    forget(); p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    p.vm.zoom(to: 10, anchor: CGPoint(x: 0, y: 0), from: (p.vm.rangeNm, p.vm.viewCentre))          // a double tap
    say("TAPINWAIT", p.vm.rangeNm == 20 && p.vm.panCentre == nil)

    // ---- "Allow Once" over, or "Ask Next Time" ----
    forget(); StartPlaces.keep(saved)
    p = Phone(); await p.open(); await p.status(.notDetermined)
    say("PROMPTUP", CLLocationManager.asked == 1 && !p.location.lapsed && p.vm.startPlace == nil)
    await p.status(.authorizedWhenInUse)
    p.vm.leaveScreen(); await p.status(.notDetermined); p.vm.resume(); await p.settle()
    say("LAPSEDNOFIX", near(p.vm.viewCentre, opened) && CLLocationManager.asked == 1)
    await p.arrow()
    say("LAPSEDARROW", CLLocationManager.asked == 2 && p.vm.centreOnMe)
    await p.status(.authorizedWhenInUse); await p.fix(rdu)
    say("LAPSEDFIX", near(p.vm.viewCentre, rdu) && CLLocationManager.last!.running)
    p.vm.poll(); p.vm.leaveScreen(); await p.status(.notDetermined); p.vm.resume(); await p.settle()
    say("LAPSEDHAD", p.vm.me == nil && near(p.vm.viewCentre, Coordinate(lat: 35.9, lon: -78.8)) && p.vm.atStartPlace && CLLocationManager.asked == 2)
    await p.status(.authorizedWhenInUse); await p.fix(rdu)
    say("LAPSEDALLOWED", near(p.vm.viewCentre, rdu) && CLLocationManager.asked == 2)
    p.vm.poll(); await p.status(.notDetermined); p.location.turnOn()
    say("LAPSEDTURNON", CLLocationManager.asked == 3)

    // ---- everything works at the start place; RESET VIEW goes back to it ----
    forget(); StartPlaces.keep(saved)
    p = Phone(); CLLocationManager.status = .denied
    await p.status(.denied); await p.open()
    let start = Coordinate(lat: 40.6, lon: -73.8)
    say("DENIED", near(p.vm.viewCentre, start) && CLLocationManager.asked == 0 && !(CLLocationManager.last!.running))
    p.vm.pan(to: far)
    let dragged = near(p.vm.viewCentre, far) && p.vm.isZoomed
    p.vm.zoom(to: 5, anchor: CGPoint(x: 0.5, y: 0), from: (p.vm.rangeNm, p.vm.viewCentre))
    say("MOVES", dragged && p.vm.rangeNm == 5 && p.vm.withoutLocation)
    p.vm.resetView()
    say("RESET", near(p.vm.viewCentre, start) && !p.vm.isZoomed && p.vm.rangeNm == M.startRangeNm)
    p.vm.planes["a1"] = PlaneState("a1", Coordinate(lat: 41, lon: -73))
    p.vm.follow("a1")
    let on = near(p.vm.viewCentre, Coordinate(lat: 41, lon: -73))
    p.vm.goTo(Place(coordinate: far, name: "London (LHR)"))
    say("GOTO", on && near(p.vm.viewCentre, far) && p.vm.followHex == "a1" && !p.vm.followCentred && p.vm.rangeNm == 20 && p.vm.placeName == "London (LHR)" && p.vm.isZoomed)
    p.vm.pan(to: Coordinate(lat: 48, lon: 2))
    say("NAMEGOES", p.vm.placeName == nil)
    p.vm.pan(to: Coordinate(lat: 48.9, lon: 2.4)); let paris = p.vm.nearName
    p.vm.pan(to: Coordinate(lat: 35, lon: -45))
    say("NEARNAME", paris == "near Paris" && p.vm.nearName == nil)
    p.vm.goTo(Place(coordinate: far, name: "London (LHR)")); p.vm.setRange(2000)
    let named = p.vm.placeName != nil
    p.vm.pan(to: Coordinate(lat: far.lat - 15, lon: far.lon))
    say("NAMEFAR", named && p.vm.placeName == nil)
    p.vm.resetView()
    say("GOTORESET", near(p.vm.viewCentre, start) && p.vm.followHex == "a1")
    p.vm.recentreOnFollow(); p.vm.stopFollowing()
    say("STOPFOLLOW", near(p.vm.viewCentre, Coordinate(lat: 41, lon: -73)) && p.vm.followHex == nil)
    // the arrow with none to be had does nothing to the map here (ContentView
    // says why); allowed in iOS's Settings while away: a fix, and the map stays, moved
    p.vm.leaveScreen(); await p.status(.authorizedWhenInUse); p.vm.resume(); await p.settle()
    await p.fix(rdu)
    say("GRANTEDMOVED", near(p.vm.viewCentre, Coordinate(lat: 41, lon: -73)) && p.vm.startPlace == nil && p.vm.me != nil)

    forget(); StartPlaces.keep(saved)
    p = Phone(); CLLocationManager.status = .denied; await p.status(.denied); await p.open()
    p.vm.leaveScreen(); await p.status(.authorizedWhenInUse); p.vm.resume(); await p.settle(); await p.fix(rdu)
    say("GRANTED", near(p.vm.viewCentre, rdu) && !p.vm.isZoomed)
    // and taken away again, the view on the phone: the start place, the last place, coarse
    p.vm.poll()
    p.vm.leaveScreen(); await p.status(.denied); p.vm.resume(); await p.settle()
    say("REVOKED", p.vm.me == nil && p.location.coordinate == nil && near(p.vm.viewCentre, Coordinate(lat: 35.9, lon: -78.8)) && p.vm.atStartPlace)

    // ---- the switch ----
    forget(); StartPlaces.keep(saved); d.set(false, forKey: "stratoscan.useMyLocation")
    p = Phone(); await p.open(); p.location.start(); p.location.startHeading(); await p.settle()
    say("OFFATONCE", near(p.vm.viewCentre, start) && CLLocationManager.asked == 0 && !CLLocationManager.last!.running && p.location.off)
    p.location.turnOn(); await p.settle()
    say("TURNEDON", p.location.allowed && CLLocationManager.asked == 1 && near(p.vm.viewCentre, start))
    await p.status(.authorizedWhenInUse); await p.fix(rdu)
    say("ONTHENFIX", near(p.vm.viewCentre, rdu))
    p.vm.poll(); p.location.allowed = false
    say("OFFFORGETS", p.vm.me == nil && p.location.coordinate == nil && !CLLocationManager.last!.running)
    await p.settle()
    say("OFFMAP", near(p.vm.viewCentre, Coordinate(lat: 35.9, lon: -78.8)) && p.vm.meOffset == nil)
    await p.fix(rdu)
    say("OFFLATE", p.vm.me == nil && p.location.coordinate == nil)
    // a no is kept: nothing asks iOS again by itself, now or at the next launch
    CLLocationManager.status = .notDetermined; CLLocationManager.asked = 0
    p = Phone(); await p.open(); p.vm.leaveScreen(); p.vm.resume(); p.vm.showAroundMe(); await p.settle()
    say("NOTAGAIN", CLLocationManager.asked == 0 && !p.vm.centreOnMe)
    CLLocationManager.status = .denied; await p.status(.denied); p.location.turnOn()
    say("TOSETTINGS", UIApplication.opened == 1 && CLLocationManager.asked == 0)

    // ---- "Add a flight" on the first launch: held, not refused (#242) ----
    forget(); StartPlaces.keep(saved); UIApplication.opened = 0
    p = Phone(); p.vm.placeWaitHeld = true
    p.location.hold(); p.vm.placeWaitHeld = false; p.vm.lookAround()        // the welcome's button
    await p.open()
    say("HELD", CLLocationManager.asked == 0 && !CLLocationManager.last!.running && p.vm.atStartPlace && near(p.vm.viewCentre, start))
    say("HELDNOTNO", p.location.allowed && !p.location.off && d.object(forKey: "stratoscan.useMyLocation") == nil)
    p = Phone(); await p.open()
    say("HELDLATER", CLLocationManager.asked == 0 && p.vm.atStartPlace && p.location.notComing)
    await p.leave(); await p.back()
    say("HELDBACK", CLLocationManager.asked == 0)
    await p.arrow()
    say("HELDARROW", CLLocationManager.asked == 1 && !p.location.held && !p.location.notComing && d.object(forKey: PhoneLocation.heldKey) == nil)
    await p.status(.authorizedWhenInUse); await p.fix(rdu)
    say("HELDFOUND", near(p.vm.viewCentre, rdu) && p.vm.onPhone)
    for act in 0..<4 {
        forget(); StartPlaces.keep(saved)
        p = Phone(); p.location.hold(); await p.open()
        let none = CLLocationManager.asked == 0
        switch act {
        case 0: p.location.startHeading()                                       // the Compass
        case 1: p.location.start()                                              // Sky view
        case 2: p.location.allowed = false; await p.settle(); p.location.allowed = true     // the switch
        default: p.location.turnOn()                                            // the offers
        }
        await p.settle()
        say("HELDACT\(act)", none && CLLocationManager.asked == 1 && !p.location.held)
    }
    // a radar paired under the question: nothing asks later, away from it (#242)
    forget(); p = Phone(); p.location.hold(); p.vm.hasRadar = true; p.vm.connecting = false; p.vm.connected = true; await p.settle()
    let atHome = !p.vm.wantsLocation
    p.vm.connected = false; await p.settle()
    say("HELDAWAY", atHome && p.vm.wantsLocation && CLLocationManager.asked == 0 && p.location.held)
    // the switch in Settings: off while held, and one tap asks
    let shown = p.location.inUse
    p.location.inUse = true; await p.settle()
    say("HELDSWITCH", !shown && p.location.inUse && p.location.allowed && !p.location.held && CLLocationManager.asked == 1)
    // not held, it is the plain switch it was: iOS's Settings don't open
    forget(); UIApplication.opened = 0; CLLocationManager.status = .denied; p = Phone(); await p.open(); await p.status(.denied)
    let isOn = p.location.inUse
    p.location.inUse = false; let isOff = !p.location.allowed && !p.location.inUse
    p.location.inUse = true; await p.settle()
    say("SWITCHPLAIN", isOn && isOff && p.location.allowed && UIApplication.opened == 0 && CLLocationManager.asked == 0)
    // iOS asked by a radar's setup: nothing is held any more
    forget(); p = Phone(); p.location.hold(); await p.open(); await p.status(.authorizedWhenInUse)
    say("HELDELSE", !p.location.held && !p.location.notComing)
    p = Phone(); await p.open()
    say("HELDELSENEXT", CLLocationManager.last!.running)
    // a phone that has answered iOS has nothing to hold
    forget(); CLLocationManager.status = .authorizedWhenInUse; p = Phone(); p.location.hold(); await p.open()
    say("HELDNEVER", !p.location.held && CLLocationManager.last!.running)
    // and allowed there, it starts by itself on the way back
    await p.status(.authorizedWhenInUse)
    say("FROMSETTINGS", CLLocationManager.last!.running && !p.location.off)

    // ---- look around now, during the wait; the app away during the wait ----
    forget(); StartPlaces.keep(saved)
    p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    p.vm.leaveScreen(); await pause(0.45); p.vm.poll()
    let slept = p.vm.startPlace == nil
    p.vm.resume()
    let again = p.vm.startPlace == nil
    await pause(0.45)
    say("AWAYWAIT", slept && again && p.vm.atStartPlace)
    forget(); p = Phone(); p.vm.placeWaitHeld = true; await p.open(); await pause(0.45)
    let held = p.vm.startPlace == nil
    p.vm.placeWaitHeld = false
    let begun = p.vm.startPlace == nil
    p.vm.lookAround()
    say("WELCOME", held && begun && p.vm.atStartPlace)

    // moved in the wait: RESET VIEW goes to the place the map would have opened at
    forget(); p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    p.vm.goTo(Place(coordinate: far, name: "London (LHR)")); p.vm.poll(); await pause(0.45); p.vm.poll()
    let wentThere = near(p.vm.viewCentre, far) && StartPlaces.kept != nil
    p.vm.resetView()
    say("GOTOINWAIT", wentThere && near(p.vm.viewCentre, StartPlaces.first(zone: .current, region: Locale.current.region?.identifier).coordinate))

    // ---- the place kept, and the next launch ----
    forget(); p = Phone(); await p.status(.denied); await p.open()
    let first = p.vm.viewCentre
    p.vm.poll()
    say("DEFAULTNOTKEPT", StartPlaces.kept == nil && !near(first, Coordinate(lat: 0, lon: 0), 0.5))
    p.vm.pan(to: Coordinate(lat: 48.8567, lon: 2.3522)); p.vm.poll()
    say("KEPTCOARSE", d.string(forKey: StartPlaces.key) == "48.9,2.4")
    p = Phone(); await p.status(.denied); await p.open()
    say("RELAUNCH", near(p.vm.viewCentre, Coordinate(lat: 48.9, lon: 2.4)) && p.vm.placeName == "near Paris")
    p.vm.planes["a1"] = PlaneState("a1", far); p.vm.follow("a1"); p.vm.poll(); p.vm.leaveScreen()
    say("NOTTHEAIRCRAFTS", StartPlaces.kept == Coordinate(lat: 48.9, lon: 2.4))
    StartPlaces.keep(Coordinate(lat: 0.01, lon: -0.02))
    say("NEVERZERO", StartPlaces.kept == Coordinate(lat: 48.9, lon: 2.4))
    var bad = true
    for t in ["", "x,y", "0.0,0.0", "91.0,3.0", "12.0", "nan,nan", "1.0,999.0"] { d.set(t, forKey: StartPlaces.key); bad = bad && StartPlaces.kept == nil }
    say("BADKEPT", bad)

    // ---- a follow taken up again at launch ----
    func followed(centred: Bool) {
        let f = M.FollowedFix(hex: "a1", cs: "TEST1", lat: 45, lon: -40, track: 90, speed: 0, at: Date(), seenAt: Date(), searchingSince: nil, rangeNm: 5, centred: centred)
        d.set(try! JSONEncoder().encode(f), forKey: M.followKey)
    }
    let at = Coordinate(lat: 45, lon: -40)
    forget(); StartPlaces.keep(saved); followed(centred: true)
    p = Phone(); CLLocationManager.status = .denied; await p.status(.denied); await p.open()
    say("FOLLOWWINS", near(p.vm.viewCentre, at) && p.vm.followCentred && p.vm.rangeNm == 5)
    p.vm.resetView()
    say("FOLLOWTHENRESET", near(p.vm.viewCentre, start) && p.vm.followHex == "a1" && p.vm.rangeNm == M.startRangeNm)
    forget(); StartPlaces.keep(saved); followed(centred: true)
    p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    let locked = near(p.vm.viewCentre, at)
    p.vm.resetView()
    say("RESETINWAIT", locked && near(p.vm.viewCentre, start))
    forget(); StartPlaces.keep(saved); followed(centred: false)
    p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    let there = near(p.vm.viewCentre, start) && p.vm.followHex == "a1" && !p.vm.followCentred
    await p.fix(rdu)
    say("FOLLOWOFF", there && near(p.vm.viewCentre, rdu))
    // with nothing but the follow, the arrow holds the view where the aircraft is
    forget(); followed(centred: true)
    p = Phone(); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    p.vm.tapLocationArrow()
    say("ARROWHOLDS", near(p.vm.viewCentre, at) && p.vm.centreOnMe && !p.vm.followCentred)

    // ---- a radar ----
    forget(); StartPlaces.keep(saved)
    p = Phone(radar: true); CLLocationManager.status = .authorizedWhenInUse; await p.open(home: rdu)
    p.vm.connected = true; p.vm.connecting = false; p.vm.poll(); await pause(0.45)
    say("RADARRESTS", near(p.vm.viewCentre, rdu) && p.vm.startPlace == nil && !p.vm.isZoomed && StartPlaces.kept == Coordinate(lat: 35.9, lon: -78.8))
    p.vm.planes["a1"] = PlaneState("a1", far); p.vm.follow("a1"); p.vm.poll(); p.vm.leaveScreen(); p.vm.resume()
    say("NOTFOLLOWED", near(p.vm.viewCentre, far) && StartPlaces.kept == Coordinate(lat: 35.9, lon: -78.8))
    p.vm.followHex = nil
    p.vm.goTo(Place(coordinate: far, name: "London (LHR)"))
    let went = near(p.vm.viewCentre, far)
    p.vm.resetView()
    say("RADARGOTO", went && near(p.vm.viewCentre, rdu) && p.vm.rangeNm == 20)
    // unpaired: the phone is looked for, then the start place, near where the radar was
    p.vm.hasRadar = false; p.vm.radarChanged(); p.vm.poll()
    let looking = p.vm.startPlace == nil && !p.vm.hasViewCentre
    await pause(0.45)
    say("UNPAIRED", looking && near(p.vm.viewCentre, Coordinate(lat: 35.9, lon: -78.8)) && p.vm.atStartPlace)
    // paired while at a start place, the map moved: its own sky when it answers
    p.vm.pan(to: far)
    p.vm.hasRadar = true; p.vm.radarChanged()
    let until = p.vm.hasViewCentre && !near(p.vm.viewCentre, Coordinate(lat: 0, lon: 0), 0.5)
    p.vm.connected = true; p.vm.home = rdu
    say("PAIRED", until && near(p.vm.viewCentre, rdu) && p.vm.startPlace == nil && p.vm.rangeNm == 20 && !p.vm.isZoomed)
    // unpaired with the view on a followed aircraft, and no location
    forget(); StartPlaces.keep(saved)
    p = Phone(radar: true); CLLocationManager.status = .denied; await p.status(.denied); await p.open(home: rdu)
    p.vm.connected = true; p.vm.connecting = false; p.vm.poll()
    p.vm.planes["a1"] = PlaneState("a1", far); p.vm.follow("a1"); p.vm.setRange(5); p.vm.poll()
    p.vm.hasRadar = false; p.vm.radarChanged(); p.vm.poll()
    say("UNPAIREDFOLLOW", p.vm.followHex == nil && near(p.vm.viewCentre, Coordinate(lat: 35.9, lon: -78.8)) && !p.vm.isZoomed && !p.vm.personMoved)
    // away from a radar that answers: the view on the phone, and back without a location
    forget(); p = Phone(radar: true); CLLocationManager.status = .authorizedWhenInUse; await p.open(home: rdu)
    p.vm.connected = true; p.vm.connecting = false; p.vm.viaAway = true; await p.settle(); await p.fix(far); p.vm.poll()
    say("AWAY", near(p.vm.viewCentre, far) && p.vm.awayCentred && p.vm.centreOnMe && p.vm.startPlace == nil)
    p.vm.pan(to: Coordinate(lat: 48, lon: 2)); p.vm.poll()
    let stays = near(p.vm.viewCentre, Coordinate(lat: 48, lon: 2))
    p.vm.resetView(); p.vm.poll()
    say("AWAYMOVED", stays && near(p.vm.viewCentre, rdu))
    await p.arrow(); p.location.allowed = false; await p.settle(); p.vm.poll()
    say("AWAYOFF", near(p.vm.viewCentre, rdu) && !p.vm.centreOnMe && !p.vm.awayCentred && p.vm.startPlace == nil)
    // ---- opened away from home (#236): no wait for the radar not to answer ----
    func withRadar(_ status: CLAuthorizationStatus = .authorizedWhenInUse, last: CLLocation? = nil) async -> Phone {
        forget(); CLLocationManager.status = status; CLLocationManager.cached = last
        let q = Phone(radar: true); await q.open(home: rdu); return q
    }
    func onRadar(_ q: Phone) -> Bool { near(q.vm.viewCentre, rdu) && !q.vm.centreOnMe && q.vm.me == nil && !q.vm.isZoomed }
    p = await withRadar(last: CLLocation(far.lat, far.lon, age: 60))
    say("OPENAWAY", p.vm.connecting && near(p.vm.viewCentre, far) && p.vm.onPhone && !p.finding && CLLocationManager.last!.running)
    p.vm.resetView(); p.vm.poll(); await p.settle()
    say("OPENAWAYBACK", near(p.vm.viewCentre, rdu))
    p = await withRadar(last: CLLocation(rdu.lat, rdu.lon, age: 60))
    say("OPENHOME", onRadar(p) && !p.finding && !CLLocationManager.last!.running)
    // iOS's last fix is old, or miles out: neither says where the phone is now
    for (tag, old) in [("OLDAWAY", CLLocation(far.lat, far.lon, age: 7200)), ("OLDHOME", CLLocation(rdu.lat, rdu.lon, age: 7200)), ("VAGUE", CLLocation(far.lat, far.lon, accuracy: 90_000))] {
        p = await withRadar(last: old)
        let waits = p.vm.connecting && onRadar(p) && p.finding && CLLocationManager.last!.running
        await p.fix(far, age: 7200)
        let still = onRadar(p) && p.finding
        await p.fix(tag == "OLDAWAY" ? rdu : far)
        say(tag, waits && still && !p.finding && (tag == "OLDAWAY" ? onRadar(p) && !CLLocationManager.last!.running : near(p.vm.viewCentre, far)))
    }
    // the radar answers first, as at home: the look is over
    p = await withRadar(); p.vm.connected = true; p.vm.connecting = false; p.vm.poll(); await p.settle()
    let ended = !CLLocationManager.last!.running && !p.finding
    await p.fix(far)
    say("RADARFIRST", ended && onRadar(p))
    // it doesn't answer: the look goes on as the usual wait
    p = await withRadar(); await pause(0.3); await p.settle()
    let goesOn = !p.vm.connecting && p.finding && CLLocationManager.last!.running
    await p.fix(far)
    say("RADARSILENT", goesOn && near(p.vm.viewCentre, far) && !p.finding)
    // the person was quicker than the fix
    for (tag, act) in [("LOOKDRAG", { $0.pan(to: saved) }), ("LOOKDETAILS", { $0.planes["a1"] = PlaneState("a1", rdu); $0.selectedHex = "a1"; $0.selectedHex = nil }),
                       ("LOOKFOLLOW", { $0.planes["a1"] = PlaneState("a1", rdu); $0.follow("a1") })] as [(String, (M) -> Void)] {
        p = await withRadar(); act(p.vm); let was = p.vm.viewCentre
        await pause(0.3); await p.settle(); await p.fix(far); p.vm.poll()
        say(tag, near(p.vm.viewCentre, was) && !p.vm.centreOnMe && !p.finding)
    }
    // no yes from iOS, the app's switch off, or the network off: nothing asked, nothing started
    var quiet = true
    for s in [CLAuthorizationStatus.notDetermined, .denied, .restricted] {
        p = await withRadar(s, last: CLLocation(far.lat, far.lon))
        quiet = quiet && CLLocationManager.asked == 0 && !CLLocationManager.last!.running && onRadar(p) && !p.finding
    }
    for off in [true, false] {
        forget(); CLLocationManager.status = .authorizedWhenInUse; CLLocationManager.cached = CLLocation(far.lat, far.lon)
        p = Phone(radar: true); if off { p.location.allowed = false } else { p.vm.networkOn = false }
        await p.open(home: rdu)
        quiet = quiet && !CLLocationManager.last!.running && onRadar(p)
    }
    say("LOOKQUIET", quiet)
    // iOS's yes gone while it looked: not asked again
    p = await withRadar(); CLLocationManager.status = .notDetermined; await p.fix(far)
    say("LOOKREVOKED", CLLocationManager.asked == 0 && onRadar(p))
    // left at home with an aircraft looked at and closed, opened again away
    p = await withRadar(last: CLLocation(rdu.lat, rdu.lon)); p.vm.connected = true; p.vm.connecting = false; await p.settle()
    p.vm.planes["a1"] = PlaneState("a1", rdu); p.vm.selectedHex = "a1"; p.vm.selectedHex = nil; p.vm.leaveScreen()
    CLLocationManager.cached = CLLocation(far.lat, far.lon); p.vm.resume(); await p.settle()
    say("REOPENED", near(p.vm.viewCentre, far) && p.vm.onPhone)
    // the location on since an earlier opening, at home: that place is not
    // taken for where the phone is now, nor is an old one iOS begins with
    p = await withRadar(); await pause(0.3); await p.settle(); await p.fix(rdu)
    p.vm.connected = true; p.vm.connecting = false; await p.settle(); await p.leave()
    let before = CLLocationManager.last!.begun
    p.vm.connected = false; await p.back()
    let asks = p.finding && CLLocationManager.last!.begun == before + 1
    await p.fix(rdu, age: 7200); let goes = p.finding; await p.fix(far)
    say("STILLON", asks && goes && near(p.vm.viewCentre, far) && !p.finding)
    p = await withRadar(); await pause(0.3); await p.settle(); await p.fix(rdu)
    p.vm.connected = true; p.vm.connecting = false; await p.settle(); await p.leave()
    p.vm.connected = false; await p.back(); await p.fix(far, age: 7200)
    let home = near(p.vm.viewCentre, rdu) && !p.vm.centreOnMe
    await p.fix(rdu)
    say("STILLONHOME", home && near(p.vm.viewCentre, rdu) && !p.vm.centreOnMe && !p.finding && CLLocationManager.last!.running)
    // left before the radar or a fix came: no look goes on meanwhile, and a new one on the way back
    p = await withRadar(); await p.leave()
    let rested = !p.location.looking && !CLLocationManager.last!.running
    await p.back(); let anew = p.finding; await p.fix(far)
    say("LEFTEARLY", rested && anew && near(p.vm.viewCentre, far))
    // iOS's yes taken back while it looked, and no fix after it
    p = await withRadar(); await p.status(.notDetermined)
    say("LOOKLAPSED", !p.finding && !CLLocationManager.last!.running && CLLocationManager.asked == 0)

    // Control Center over the app, with a radar out of reach: no second grace
    forget(); StartPlaces.keep(saved)
    p = Phone(radar: true); CLLocationManager.status = .authorizedWhenInUse; await p.open()
    await pause(0.3); await p.settle(); p.vm.resume()
    let on1 = !p.vm.connecting && p.vm.startPlace == nil
    await pause(0.3)
    let there1 = p.vm.atStartPlace
    p.vm.leaveScreen(); p.vm.resume()
    say("NOTABSENT", on1 && there1 && p.vm.connecting)
    // a radar that never answered, its place never read
    forget(); StartPlaces.keep(saved)
    p = Phone(radar: true); CLLocationManager.status = .denied; await p.status(.denied); await p.open()
    let connecting = p.vm.startPlace == nil
    await pause(0.35)
    say("RADARGONE", connecting && near(p.vm.viewCentre, start) && p.vm.atStartPlace)
    p.vm.connected = true; p.vm.home = rdu
    say("RADARBACK", near(p.vm.viewCentre, rdu) && !p.vm.isZoomed)

    // ---- the demo, on and off ----
    forget(); StartPlaces.keep(saved)
    p = Phone(); CLLocationManager.status = .denied; await p.status(.denied); await p.open()
    p.vm.pan(to: far); p.vm.poll(); p.vm.setDemo(true); p.vm.home = rdu; p.vm.poll(); p.vm.leaveScreen(); p.vm.resume()
    say("DEMO", near(p.vm.viewCentre, rdu) && p.vm.startPlace == nil && !p.vm.isZoomed && !p.vm.withoutLocation && StartPlaces.kept == Coordinate(lat: 51.5, lon: -0.5))
    p.vm.setDemo(false); p.vm.poll()
    say("DEMOOFF", near(p.vm.viewCentre, Coordinate(lat: 51.5, lon: -0.5)) && p.vm.atStartPlace && !p.vm.isZoomed)

    // ---- the first launch's place ----
    func opens(_ zone: String, _ region: String?) -> String {
        let n = StartPlaces.first(zone: TimeZone(identifier: zone)!, region: region).name ?? ""
        return String(n.split(separator: "(").last!.prefix(3))
    }
    for (zone, region, want) in [
        ("America/New_York", "US", "JFK"), ("America/Denver", "US", "DEN"), ("America/Los_Angeles", "US", "LAX"), ("America/Phoenix", "US", "PHX"),
        ("Europe/London", "GB", "LHR"), ("Europe/London", "CA", "LHR"), ("Europe/Paris", "US", "CDG"), ("Europe/Berlin", "DE", "BER"),
        ("Asia/Tokyo", "JP", "HND"), ("Australia/Sydney", "CA", "SYD"), ("America/Sao_Paulo", "BR", "GRU"), ("Africa/Nairobi", "KE", "NBO"),
        ("Asia/Kolkata", "IN", "DEL"), ("Europe/Rome", "IT", "FCO"), ("America/Mexico_City", "MX", "MEX"), ("Asia/Taipei", "TW", "TPE"), ("Europe/Kyiv", "UA", "WAW"), ("Europe/Athens", "GR", "ATH"), ("America/Argentina/Cordoba", "AR", "COR"), ("Pacific/Auckland", "NZ", "AKL"),
        // no airport in the zone's city: the region's country
        ("America/Indiana/Vincennes", "US", "US"), ("Africa/Ceuta", "ES", "ES"), ("Antarctica/Davis", "AU", "AU"), ("GMT", "IS", "IS"),
        // a country with no large airport has its medium one
        ("Atlantic/Stanley", "FK", "FK"),
        // nor a region the list has: somewhere large, by the clock
        ("GMT", nil, "LHR"), ("Antarctica/Troll", "AQ", "LHR"), ("Etc/GMT+10", nil, "ANC"), ("Etc/GMT-9", "ZZ", "HND")] as [(String, String?, String)] {
        let got = opens(zone, region)
        let ok = want.count == 3 ? got == want : AirportTable.all.contains { $0.code == got && $0.country == want }
        if !ok { print("note", zone, region ?? "-", "gave", got, "not", want) }
        say("ZONE:\(zone.replacingOccurrences(of: " ", with: "")):\(region ?? "-")", ok)
    }
    var strange: [String] = []
    for z in TimeZone.knownTimeZoneIdentifiers {
        let zone = TimeZone(identifier: z)!
        let c = StartPlaces.first(zone: zone, region: nil).coordinate
        let lon = (Double(zone.secondsFromGMT()) - zone.daylightSavingTimeOffset()) / 240
        if abs(Geo.bearingDelta(from: lon, to: c.lon)) > 55 || near(c, Coordinate(lat: 0, lon: 0), 1) { strange.append(z) }
    }
    if !strange.isEmpty { print("note", strange) }
    say("EVERYZONE", strange.isEmpty)
    say("ZONECODES", StartPlaces.zoneAirports.values.allSatisfy { c in AirportTable.all.contains { $0.iata == c && $0.large || $0.iata == c } })
    let none = StartPlaces.first(zone: TimeZone(identifier: "Asia/Tokyo")!, region: "JP", airports: [])
    say("NOLIST", abs(none.coordinate.lat) > 1)

    // ---- the search ----
    func find(_ q: String) -> [Airport] { AirportTable.search(q) }
    func codes(_ q: String) -> [String] { find(q).map(\.code) }
    say("CODE", codes("RDU").first == "RDU" && codes("rdu").first == "RDU" && codes("krdu").first == "RDU" && codes(" lhr ").first == "LHR")
    // an exact code before a city that begins so, however large
    say("CODEFIRST", codes("man").first == "MAN" && codes("ber").first == "BER" && codes("bos").first == "BOS")
    let london = find("London")
    say("LARGEFIRST", Set(london.prefix(3).map(\.code)) == ["LGW", "LHR", "STN"] && london.contains { $0.code == "YXU" }
        && (london.firstIndex { !$0.large } ?? 0) > (london.lastIndex { $0.large } ?? 99))
    say("ACCENTS", codes("sao paulo").contains("GRU") && codes("São Paulo") == codes("SAO PAULO") && codes("zurich").first == "ZRH"
        && codes("Zürich").first == "ZRH" && codes("tromso").first == codes("Tromsø").first && codes("tromso").first == "TOS"
        && codes("malaga").first == "AGP" && codes("lodz").first == "LCJ" && codes("keflavik").first == "KEF")
    say("NAMES", codes("ohare").first == "ORD" && codes("o'hare").first == "ORD" && codes("O’Hare").first == "ORD" && codes("heathrow").first == "LHR" && codes("Charles de Gaulle").first == "CDG")
    say("WORDS", Set(codes("paris france").prefix(2)) == ["CDG", "ORY"] && codes("portland or").contains("PDX") && codes("durham").contains("RDU") && codes("iceland").contains("KEF"))
    // by the name people there use, an old one or a short one
    for (asked, want) in [("münchen", "MUC"), ("munchen", "MUC"), ("praha", "PRG"), ("lisboa", "LIS"), ("warszawa", "WAW"), ("kobenhavn", "CPH"), ("københavn", "CPH"),
        ("geneve", "GVA"), ("nyc", "JFK"), ("saint louis", "STL"), ("St. Louis", "STL"), ("bangalore", "BLR"), ("wien", "VIE"), ("roma", "FCO"), ("rome", "FCO"),
        ("bali", "DPS"), ("tokyo", "HND"), ("東京", "HND"), ("Москва", "SVO"), ("köln", "CGN"), ("saigon", "SGN"), ("ft lauderdale", "FLL"), ("saint petersburg", "LED"),
        ("athens", "ATH"), ("kuala lumpur", "KUL"), ("milano", "MXP"), ("krakow", "KRK"), ("cracow", "KRK"),
        // a city of several: its main one, where the Search key goes
        ("london", "LHR"), ("paris", "CDG"), ("chicago il", "ORD"), ("chicago", "ORD"), ("new york", "JFK"), ("mexico city", "MEX"), ("taipei", "TPE"), ("moscow", "SVO"),
        ("beijing", "PEK"), ("istanbul", "IST"), ("washington", "DCA")] {
        let got = codes(asked)
        if got.first != want { print("note", asked, "gave", got.prefix(4)) }
        say("FOUND:" + asked.replacingOccurrences(of: " ", with: "_"), got.first == want)
    }
    say("ALLOFTHEM", codes("tokyo").prefix(2) == ["HND", "NRT"] && Set(codes("roma").prefix(2)) == ["FCO", "CIA"] && Set(codes("nyc")) == ["JFK", "LGA", "EWR"])
    let roma = find("roma")
    say("COUNTRYLAST", (roma.lastIndex { $0.country != "RO" && !$0.shortCity.isEmpty && $0.country != "OM" } ?? 99) < (roma.firstIndex { $0.country == "RO" } ?? 0))
    say("LABELS", [("ATH", "Athens (ATH)"), ("BRU", "Brussels (BRU)"), ("KUL", "Kuala Lumpur (KUL)"), ("MXP", "Milan (MXP)"), ("LYS", "Lyon (LYS)"), ("ZAG", "Zagreb (ZAG)"),
        ("KRK", "Kraków (KRK)"), ("LJU", "Ljubljana (LJU)"), ("CXR", "Nha Trang (CXR)"), ("CDG", "Paris (CDG)"), ("RDU", "Raleigh/Durham (RDU)")].allSatisfy { c, n in
            AirportTable.all.first { $0.iata == c }?.place.name == n })
    say("NONE", codes("qqqzz").isEmpty && codes("").isEmpty && codes("a").isEmpty && codes("--").isEmpty && find("an").count <= 40)
    let t1 = Date(); _ = AirportTable.parse(NSDataAsset(name: "Airports")!.data); let t2 = Date(); _ = find("new york"); let t3 = Date()
    print("note parse", t2.timeIntervalSince(t1), "search", t3.timeIntervalSince(t2))
    forget()
}
await run()
'''

SAID = {
    "WAITS": "no radar, no fix: it waits first",
    "NOTHINGYET": "a drag in the wait has nothing to move",
    "TIMEOUT": "then, in time, the map opens at the place kept on the phone",
    "RESTS": "that is its resting place: no RESET VIEW, the arrow hollow, no YOU, not around you",
    "NAMED": "and it has a name",
    "LATEFIX": "a late fix, nothing touched: the map goes to the phone at the usual range",
    "FIXLOST": "no more fixes after that: it stays at the last",
    "CLOCK": "not at 9 s, at 10 s",
    "LOOKNOW": "Look around now opens it at once, and alone does not count as moving it",
    "DRAGSTAYS": "dragged: a late fix leaves the map there",
    "ARROWGOES": "and the location arrow goes to the phone",
    "PINCHSTAYS": "pinched: it stays, at its zoom",
    "DETAILSSTAY": "an aircraft's details open: it stays, with RESET VIEW as the way back",
    "DETAILSCLOSED": "opened and closed again: it stays",
    "TAPONNOTHING": "a tap on nothing is not moving it",
    "FOLLOWSTAYS": "followed: the view stays on the aircraft",
    "FOLLOWRESET": "and RESET VIEW then goes to the phone, the follow going on",
    "GOTOSTAYS": "gone to a place: it stays there, named",
    "RESETTHENFIX": "moved and put back with RESET VIEW: a fix has the view",
    "ARROWFIRST": "the arrow tapped before the fix: it goes when the fix comes",
    "ARROWTHENPINCH": "the arrow tapped, then a pinch, then a fix: the map stays where they went on to",
    "ARROWTHENDETAILS": "so it does with an aircraft's details opened after the arrow",
    "HELDDRAGSTART": "a drag held while the map opens: nothing to measure from until it has",
    "HELDDRAG": "then it drags from the start place, never from 0 N 0 E, and that is what is kept",
    "HELDPINCHSTART": "a pinch held while it opens: the same, at the start place's range",
    "HELDPINCH": "then it zooms from there by what the fingers do from then on",
    "HELDTOFIX": "held while a fix comes: from the phone",
    "TAPINWAIT": "a double tap in the wait zooms nothing",
    "PROMPTUP": "iOS's question still up is a wait, not an answer",
    "LAPSEDNOFIX": "'Allow Once' over with no fix ever had: the start place at once, iOS not asked by itself",
    "LAPSEDARROW": "and the arrow asks iOS again",
    "LAPSEDFIX": "allowed again, the fix it waited for has the view",
    "LAPSEDHAD": "over after a fix: the location forgotten, the map where it was, coarse, with no wait",
    "LAPSEDALLOWED": "allowed for good in iOS's Settings after that: it goes on",
    "LAPSEDTURNON": "the Compass's and Sky view's way to turn it on asks too",
    "NEARNAME": "moved, it is named for what it is near; with nothing near, not",
    "NAMEFAR": "zoomed far out, a place 900 nm off is not the place gone to",
    "FROMSETTINGS": "and allowed there, it starts by itself on the way back",
    "GOTOINWAIT": "gone to a place in the wait: RESET VIEW goes to the start place, not back to it",
    "UNPAIREDFOLLOW": "unpaired with the view on a followed aircraft: the start place, at rest, for a later fix to have",
    "AWAY": "away from a radar that answers: the view on the phone",
    "AWAYMOVED": "moved from there it stays, and RESET VIEW is the radar",
    "AWAYOFF": "the switch off there: the radar's sky, not a start place",
    "OPENAWAY": "opened away from home: the map is on the phone at once, by iOS's recent fix, the radar not answered yet",
    "OPENAWAYBACK": "RESET VIEW there is the radar, and stays",
    "OPENHOME": "opened at home: the radar's sky, no YOU, the location not left running",
    "OLDAWAY": "a last fix from away two hours ago, now home: the radar's sky throughout, 'finding you' meanwhile",
    "OLDHOME": "one from home two hours ago, now away: 'finding you', then the phone at the first new fix",
    "VAGUE": "nor is one that may be 50 miles out believed",
    "RADARFIRST": "the radar answers before a fix: the look is over, a late fix not used",
    "RADARSILENT": "it doesn't answer: still 'finding you', and the fix has the view at once, not at the next poll",
    "LOOKDRAG": "dragged before the fix: the map stays",
    "LOOKDETAILS": "an aircraft opened, and closed, before the fix: it stays",
    "LOOKFOLLOW": "one followed before the fix: it stays",
    "LOOKQUIET": "not allowed, switched off or without the network: iOS not asked, nothing started",
    "LOOKREVOKED": "iOS's yes gone meanwhile: not asked again",
    "REOPENED": "left at home and opened again away: the phone, whatever was looked at before",
    "STILLON": "the location on since an earlier opening at home, now away: 'finding you', asked afresh, then the phone",
    "STILLONHOME": "the same, still at home: an old fix from away moves nothing",
    "LEFTEARLY": "left before the radar or a fix: the look stops, and starts again on the way back",
    "LOOKLAPSED": "iOS's yes gone and no fix after: no 'finding you'",
    "NOTABSENT": "Control Center is no absence: the wait goes on; a real one starts again",
    "ALLOFTHEM": "a city's other airports after its main one",
    "COUNTRYLAST": "roma: what its country's name only begins so comes last",
    "LABELS": "places go by the city's name, not the suburb's",
    "DENIED": "refused in iOS: the start place at once, iOS not asked, nothing started",
    "MOVES": "there it drags and pinches",
    "RESET": "RESET VIEW goes back to the start place at its range",
    "GOTO": "Go to a place: there, at the ring's range, a follow going on with the view off it",
    "NAMEGOES": "moved well away, it no longer has that name",
    "GOTORESET": "and back to the start place, still following",
    "STOPFOLLOW": "a follow stopped there leaves the view where the aircraft was",
    "GRANTEDMOVED": "allowed in iOS's Settings while away, the map moved: it stays",
    "GRANTED": "allowed while away, the map not moved: it goes to the phone",
    "REVOKED": "taken away while away: the location forgotten, the map at its last place, coarse",
    "OFFATONCE": "the switch off: the start place at once, iOS not asked, nothing started, by the Compass either",
    "TURNEDON": "turned on from the arrow: iOS is asked, the map meanwhile stays",
    "ONTHENFIX": "and goes to the phone when it is found",
    "OFFFORGETS": "turned off: the location is gone at once and iOS's stopped",
    "OFFMAP": "and the map is at its last place, coarse, with no YOU",
    "OFFLATE": "a fix on its way then is not used",
    "HELD": "'Add a flight' on the first launch asks iOS nothing, and the map opens at the start place",
    "HELDNOTNO": "and is not kept as a no: Use my location stays on",
    "HELDLATER": "nor does a later launch ask, or wait for a fix that isn't coming",
    "HELDBACK": "nor coming back to the app",
    "HELDARROW": "the location arrow asks, and nothing is held after it",
    "HELDFOUND": "and once found the map goes to the phone, as ever",
    "HELDACT0": "the Compass asks too",
    "HELDACT1": "and Sky view",
    "HELDACT2": "and Use my location, turned on again",
    "HELDACT3": "and the offers to turn it on",
    "HELDAWAY": "with a radar that came under the question, nor does being away from it later",
    "HELDSWITCH": "while held, Settings' switch shows off, and one tap turns it on and asks iOS",
    "SWITCHPLAIN": "not held, the switch is the one it was",
    "HELDELSE": "iOS's question answered somewhere else lets it go",
    "HELDELSENEXT": "and the next launch uses the location as on any phone",
    "HELDNEVER": "a phone iOS has already asked is never held",
    "NOTAGAIN": "with it off nothing asks iOS again, at a launch, a return or 'See aircraft'",
    "TOSETTINGS": "refused in iOS, turning it on opens iOS's Settings",
    "AWAYWAIT": "the app away during the wait: the wait starts again on its return",
    "WELCOME": "no wait under the welcome; from it, the map at once",
    "DEFAULTNOTKEPT": "a first launch's place is somewhere, and is not kept as the last place",
    "KEPTCOARSE": "a place looked at is kept to a tenth of a degree",
    "RELAUNCH": "and the next launch opens there, 'near' what it is near",
    "NOTTHEAIRCRAFTS": "a followed aircraft's place is not kept",
    "NEVERZERO": "0 N 0 E is never kept",
    "BADKEPT": "nor is a kept place believed that isn't one",
    "FOLLOWWINS": "a follow taken up at launch with the view on it wins over the start place",
    "FOLLOWTHENRESET": "RESET VIEW from it goes to the start place, the follow going on",
    "RESETINWAIT": "in the wait too, at once",
    "FOLLOWOFF": "one taken up with the view off it opens where the map last was, and a fix has the view",
    "ARROWHOLDS": "the arrow, with nothing yet but the follow, holds the view where the aircraft is",
    "RADARRESTS": "with a radar the map rests on it, no start place, and its area is kept, coarse",
    "NOTFOLLOWED": "nor is it while the view is on a followed aircraft",
    "RADARGOTO": "Go to a place with a radar, and RESET VIEW back to the radar",
    "UNPAIRED": "unpaired: the phone is looked for, then the last place",
    "PAIRED": "paired at a start place: the map somewhere until it answers, then the radar's sky",
    "RADARGONE": "a radar that never answered: its time to, then the start place",
    "RADARBACK": "and the radar's sky when it does answer",
    "DEMO": "the demo is at its own place, and is not kept",
    "DEMOOFF": "after it, the last place again",
    "EVERYZONE": "every time zone iOS knows, with no region, gives a place on its side of the world",
    "ZONECODES": "each airport the zones name is in the list",
    "NOLIST": "and with no list at all there is still a place",
    "CODE": "a code finds its airport, IATA or ICAO, any case",
    "CODEFIRST": "before a city that begins with it",
    "LARGEFIRST": "London: its large airports before the medium ones",
    "ACCENTS": "with or without accents, ø and ł too",
    "NAMES": "by name, O'Hare however it is typed",
    "WORDS": "by city and country, state or another city's name",
    "NONE": "nothing found is nothing, and a long list is cut",
}

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    def decl(start):
        b = body(raw_vm, start)
        check(bool(b), "the code to compile is there: " + start.strip())
        return b

    def line(start):
        m = re.search(r"^ *%s.*$" % re.escape(start), raw_vm, re.M)
        check(m is not None, "the code to compile is there: " + start)
        return m.group(0).strip() if m else ""
    check("static let fixWaitS: TimeInterval = 10\n" in raw_vm, "a fix is waited for 10 s")
    parts = [line(s) for s in ("@Published private(set) var startPlace", "static let startRangeNm", "private var placeWaitAsleep",
                               "private var placeNeededSince", "private var fixWaitTask", "private var keptBefore", "private var lastNear", "private(set) var personMoved", "private var wentTo: Place?", "@Published private(set) var detailsShift", "private var shiftTask", "var ridingSanta = false")]
    parts.append("static let fixWaitS: TimeInterval = 0.3")       # ten seconds, hurried
    parts += [decl(s) for s in (
        "@Published var rangeNm: Double = 20", "@Published var followHex: String? {", "@Published private(set) var followCentred = false {",
        "struct FollowedFix: Codable, Equatable {", "@Published var centreOnMe = false {", "@Published var me: Coordinate? {",
        "@Published var panCentre: Coordinate? {", "@Published private(set) var home: Coordinate? {", "@Published var selectedHex: String? {",
        "var isZoomed: Bool {", "var restsOnPhone: Bool {", "var centreIsLocked: Bool {", "func setRange(_ nm: Double) {",
        "func resetView() {", "var restRangeNm: Double {", "var atStartPlace: Bool {", "var withoutLocation: Bool {", "var aroundMe: Bool {",
        "var locationOff = false {", "var placeWaitHeld = false {", "private var needsPlace: Bool {", "func checkPlace(now: Date = Date()) {",
        "private func endPlaceWait() {", "func lookAround() {", "private func openStartPlace() {", "private func leaveStartPlace() {",
        "private func phoneFound(was: Coordinate?) {", "func leaveScreen() {", "private func keepPlace() {", "func goTo(_ p: Place) {",
        "var placeName: String? {", "    func follow(_ hex: String) {", "func isHidden(_ hex: String) -> Bool {", "func recentreOnFollow() {", "func stopFollowing() {",
        "private func endFollow() {", "private func holdViewOffFollow() {", "func tapLocationArrow() {", "var onPhone: Bool {",
        "func zoom(to nm: Double, anchor: CGPoint", "private func dropWaitingArrow() {", "struct PinchStart {", "struct DragStart {", "func pinch(_ start: inout PinchStart?",
        "func drag(_ start: inout DragStart?", "private func autoCentre() {", "var nearName: String? {", "func pan(to c: Coordinate) {", "var viewCentre: Coordinate {", "var keptCentre: Coordinate {", "private func dropDetailsShift() {",
        "private var radarPlace: Coordinate? {", "var hasViewCentre: Bool {", "var meOffset: (east: Double, north: Double)? {",
        "var wantsLocation: Bool {", "var mayGoToPhone: Bool {", "var wantsLook: Bool {", "func isAway(_ c: Coordinate) -> Bool {", "func resume() {", "func radarChanged() {", "func setDemo(_ on: Bool) {", "func showAroundMe() {",
        "func followEstimate(at now: Date = Date()) -> Coordinate? {", "private func fix(of p: PlaneState) -> FollowedFix? {",
        "private func followChanged(from old: String?) {", "func keepFollow(now: Bool = true) {", "private func restoreFollow() {")]
    opened = "\n    ".join(re.sub(r"private(\(set\))? ", "", p) for p in parts)
    location_src = re.sub(r"^import (CoreLocation|UIKit)$", "", raw_loc, flags=re.M)
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(STANDINS + (IOS / "Shared/Geo.swift").read_text() + location_src + VIEW % opened + SESSION)
    built = subprocess.run([swiftc, "-O", str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    errors = "\n".join(x for x in built.stderr.splitlines() if "error:" in x)
    check(built.returncode == 0, "the app's location, places and view compile" + ("" if built.returncode == 0 else ": " + errors[-2500:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(dataset / "airports.tsv")], capture_output=True, text=True, timeout=120)
        out = {}
        for said in ran.stdout.splitlines():
            if said.startswith("note"):
                print(said)
            elif said.strip():
                tag, answer = said.rsplit(" ", 1)
                out[tag] = answer
        check(ran.returncode == 0, "they run" + ("" if ran.returncode == 0 else ": " + ran.stderr[-600:]))
        for tag, what in SAID.items():
            check(out.get(tag) == "yes", what)
        zones = [t for t in out if t.startswith("ZONE:")]
        check(len(zones) == 29, "the first launch was tried in 29 time zones and regions")
        for tag in (t for t in out if t.startswith("FOUND:")):
            check(out[tag] == "yes", "the search finds " + tag[6:].replace("_", " "))
        check(sum(t.startswith("FOUND:") for t in out) == 39, "39 names were looked for")
        for tag in zones:
            check(out[tag] == "yes", "first launch, %s, region %s" % tuple(tag[5:].rsplit(":", 1)))
    shutil.rmtree(work, ignore_errors=True)

print("no-fix checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
