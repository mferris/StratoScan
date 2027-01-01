#!/usr/bin/env python3
"""A build for other people, and the relay it is built for (#125).

Every target's Release build sets PUBLIC_BUILD: it leaves out aircraft whose
operators asked to be hidden (the database flags 4 and 8), counts without
them, and names no owner or notable person, only the category. A debug build
shows what the radar's own screen does.

The relay's address is a build setting too, empty in this repository: with
none the app reads a radar at home and everything else is quietly off.

The first part reads the source. Where swiftc is installed the second
compiles the real decoders for the Mac, with PUBLIC_BUILD and without, and
the relay's address reader.

Run: python3 tests/test_app_public_build.py
"""
import json
import pathlib
import platform
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
APP = IOS / "StratoScan"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(path):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in (IOS / path).read_text().splitlines())


def body(text, start):
    """From `start` to the end of its braces; empty when it isn't there."""
    i = text.find(start)
    if i < 0:
        return ""
    depth = 0
    for k in range(text.index("{", i), len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return ""


def public(text):
    """What a public build compiles: the #if branches resolved."""
    out, stack = [], []
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#if "):
            stack.append({"#if PUBLIC_BUILD": True, "#if !PUBLIC_BUILD": False, "#if DEBUG": False}.get(s, True))
        elif s.startswith("#else"):
            stack[-1] = not stack[-1]
        elif s.startswith("#endif"):
            stack.pop()
        elif all(stack):
            out.append(line)
    return "\n".join(out)


# ---- the switch ----------------------------------------------------------------------
pbx = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
yml = (IOS / "project.yml").read_text()
configs = {m[0]: (m[1], m[2]) for m in re.findall(
    r"^\t\t(\w{24}) /\* (Debug|Release) \*/ = \{\n(.*?)^\t\t\};", pbx, re.M | re.S)}
lists = re.findall(r'/\* Build configuration list for (PBXProject|PBXNativeTarget) "(\w+)" \*/ = \{(.*?)\};', pbx, re.S)
targets = [n for kind, n, _ in lists if kind == "PBXNativeTarget"]
check(len(targets) == 5, "the project has its five targets: %s" % ", ".join(targets))


def conditions(ids, which):
    text = next(configs[i][1] for i in ids if configs[i][0] == which)
    m = re.search(r"SWIFT_ACTIVE_COMPILATION_CONDITIONS = (.*?);", text)
    return m.group(1) if m else None


ids = {(kind, n): re.findall(r"(\w{24}) /\* (?:Debug|Release) \*/", t) for kind, n, t in lists}
project = next(v for (kind, _), v in ids.items() if kind == "PBXProject")
for n in targets:
    own = ids[("PBXNativeTarget", n)]
    check((conditions(own, "Release") or conditions(project, "Release")) == "PUBLIC_BUILD", "%s: a Release build is a public one" % n)
    check("PUBLIC_BUILD" not in (conditions(own, "Debug") or conditions(project, "Debug")), "   and a debug build is not")
check(re.search(r"^settings:\n  configs:\n    Release:\n      SWIFT_ACTIVE_COMPILATION_CONDITIONS: PUBLIC_BUILD$", yml, re.M) is not None,
      "project.yml says the same, for every target")
check("DEVELOPMENT_TEAM" not in pbx, "no team is in the project")

# ---- where aircraft come in ----------------------------------------------------------
aircraft, network = code("Shared/Aircraft.swift"), code("Shared/NetworkFeed.swift")
check("self.aircraft = PublicBuild.shown(aircraft)" in aircraft and "self.init(aircraft: try c.decode([RawAircraft].self" in aircraft,
      "the radar's answers are cut down where they are decoded, however they are made")
check(all("!PublicBuild.leavesOut(a.hex, dbFlags: a.dbFlags)" in body(network, f) for f in ("static func found(", "private static func items(")),
      "and the network's, for the map, Sky view and the tail search")
decoders = [str(p.relative_to(IOS)) for p in IOS.rglob("*.swift") if "RawAircraft].self" in p.read_text() or "Result<RawAircraft" in p.read_text()]
check(decoders == ["Shared/Aircraft.swift"], "no other file decodes a list of aircraft: %s" % decoders)
model = public(code("StratoScan/ViewModels/RadarViewModel.swift"))
drop = body(model, "private func dropHidden()")
check(all(s in drop for s in ("endFollow()", "selectedHex = nil", "planes = planes.filter", "viewNetwork = viewNetwork.filter",
                              "nearMe = nearMe.filter", "countRing()")),
      "one that turns out hidden leaves the screen, with its follow and details, and the count is made again")
check(model.count("dropHidden()") == 3 and "PublicBuild.isKnownHidden(hex) { return true }" in body(model, "func isHidden("),
      "after every answer; and it can't be followed or watched")
check("PublicBuild.isKnownHidden(h)" in public(code("StratoScan/Models/WatchTracker.swift")), "a watch lets it go too")
check("PublicBuild.leavesOut(hex, dbFlags:" in code("StratoScan/Networking/AircraftTypeClient.swift"),
      "the radar's type database counts, for a radar whose feed has no flags")
check("if raw.dbFlags == nil && !DemoFeed.isOn { Task { _ = await typeClient.lookupTypeInfo(hex: hex) } }" in body(model, "private func applyUpdate("),
      "   and is read for every aircraft an older radar sends without them")

# ---- names ---------------------------------------------------------------------------
everything = "\n".join(public(p.read_text()) for p in IOS.rglob("*.swift"))
check("notable-people" not in everything and "NotablePeople" not in everything, "a public build has nothing that reads the people's names")
detail = public(code("StratoScan/Views/AircraftDetailView.swift"))
check("let who: String? = nil" in detail, "the details give the category alone")
check("!PublicBuild.isOn, let op = self.`operator`" in code("Shared/ApproachActivity.swift")
      and all("`operator`" not in code(p) for p in ("StratoScanWidget/ApproachLiveActivity.swift", "StratoScan/Views/ContentView.swift")), "the approach card leaves the listed operator out")
check("c.body = Self.unnamed(c.body" in code("StratoScanNotificationService/NotificationService.swift"), "and so does an alert, before it is shown")
credits = code("StratoScan/Views/CreditsView.swift")
check("adsbdb" in credits and "adsbdb" not in public(credits), "adsbdb, which only the owners come from, is not credited")

# ---- links ---------------------------------------------------------------------------
settings = code("StratoScan/Views/SettingsView.swift")
check('Link("Privacy policy", destination: CreditsView.privacyURL)' in settings
      and "https://github.com/mferris/StratoScan/blob/main/docs/privacy.md" in credits and (ROOT / "docs/privacy.md").exists(),
      "Settings links to the privacy policy")
pinned = re.search(r"maplibre-gl-native-distribution\n\s+\w+: \"?([\d.]+)", yml)
check(pinned is not None and "maplibre-native/blob/ios-v%s/LICENSES.core.md" % pinned.group(1) in credits,
      "the credits link to the notices of the MapLibre version in use")
hosts = set(re.findall(r'"https://([^/"]+)/', credits))
check({"www.openstreetmap.org", "openfreemap.org"} <= hosts, "and credit the map's makers")
photo = body(code("StratoScan/Views/AircraftDetailView.swift"), "private func spottersPhoto(")
check("Link(destination: link) { picture }" in photo and photo.count("destination: link)") == 2, "the photo links to its page, as its credit does")

# ---- the relay -----------------------------------------------------------------------
info = plistlib.loads((APP / "App/Info.plist").read_bytes())
check(info.get("StratoScanRelayHost") == "$(STRATOSCAN_RELAY_HOST)" and "StratoScanRelayHost: $(STRATOSCAN_RELAY_HOST)" in yml,
      "the relay's host comes from the build setting")
check("The map (OpenFreeMap) and weather (NOAA or Iowa State) services see the area on screen." in info["NSLocationWhenInUseUsageDescription"],
      "the location question names the map and weather services")
xc = (IOS / "Config/Signing.xcconfig").read_text().splitlines()
check("STRATOSCAN_RELAY_HOST =" in xc and xc.index("STRATOSCAN_RELAY_HOST =") < xc.index('#include? "Team.xcconfig"'),
      "empty here, and set by the ignored file, which is read after it")
check(not re.search(r"https?://[\w.-]*relay\.(?!example)", "\n".join(p.read_text() for p in IOS.rglob("*.swift"))), "no relay's address is in the source")
relay = code("StratoScan/Pairing/RelayClient.swift")
check("throw Failure(message: Self.missing" in relay, "with none, a request fails with a reason")
check("baseURL!" not in relay, "and nothing assumes there is one")
check("if RelayClient.isSet {" in code("StratoScan/App/StratoScanApp.swift") and "RelayClient.isSet" in body(code("StratoScan/Pairing/PushManager.swift"), "var pending: Bool")
      and "!RelayClient.isSet ||" in body(code("StratoScan/Views/ContentView.swift"), "private func syncHasRadar()"),
      "the network isn't asked, alerts don't retry, and the radar at home is looked for")
script = re.search(r'shellScript = "(.*?)";\n', pbx)
check(script is not None and "Check the relay is set" in yml and pbx.index("/* Check the relay is set */,") < pbx.index("/* Sources */,\n\t\t\t\t27AE"),
      "the app's build checks for it")
if script:
    sh = script.group(1).replace("\\n", "\n").replace('\\"', '"')
    ysh = yml.split("- name: Check the relay is set")[1].split("script: |\n")[1].split("    entitlements:")[0]
    check([l.strip() for l in sh.splitlines()] == [l.strip() for l in ysh.splitlines()], "with the same script in project.yml")
    for config, host, warns in (("Release", "", True), ("Release", "https:", True), ("Release", "relay.example.com", False), ("Debug", "", False)):
        r = subprocess.run(["/bin/sh", "-c", sh], env={"CONFIGURATION": config, "STRATOSCAN_RELAY_HOST": host}, capture_output=True, text=True)
        check(r.returncode == 0 and r.stdout.startswith("warning: ") is warns, "   %s with %r: %s" % (config, host, "a warning" if warns else "quiet"))

# ---- the real code -------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    HERE = {"lat": 35.8776, "lon": -78.7875, "seen_pos": 1, "seen": 1}
    FEED = {"now": 1767000000, "counts": {"heard": 5, "notHeard": 0}, "aircraft": [
        dict(HERE, hex="ABC001", dbFlags=8, reg="N12345"),
        dict(HERE, hex="abc002", dbFlags=4),
        dict(HERE, hex="abc003", dbFlags=0, flight="DAL123", owner={"name": "Example Owner"},
             rare={"kind": "notable", "label": "Notable aircraft", "operator": "Example Person"}),
        dict(HERE, hex="abc004"),
        dict(HERE, hex="abc005", dbFlags=1),
    ]}
    # the network knows one the radar has no flags for, and none for one the radar has
    AROUND = {"ac": [dict(HERE, hex="abc001"), dict(HERE, hex="abc004", dbFlags=8), dict(HERE, hex="abc006")]}
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "feed.json").write_text(json.dumps(FEED))
    (work / "around.json").write_text(json.dumps(AROUND))
    raw_book = (IOS / "StratoScan/Views/LogbookView.swift").read_text()
    raw_service = (IOS / "StratoScanNotificationService/NotificationService.swift").read_text()
    raw_relay = (IOS / "StratoScan/Pairing/RelayClient.swift").read_text()
    parts = [body(raw_book, "struct LogStats: Decodable {"), "struct LogCount: Decodable { var ac: Int }",
             *re.findall(r"^struct Log(?:Record|Today|Top): Decodable \{.*\}$", raw_book, re.M),
             "enum Service {\n" + body(raw_service, "static func unnamed(") + "\n}",
             "enum Relay {\n" + body(raw_relay, "static func address(host:") + "\n}",
             "struct Airline { let name: String }",
             "enum AirlineLogos { static func airline(forCallsign cs: String?) -> Airline? { cs == \"DAL123\" ? Airline(name: \"Delta\") : nil } }"]
    (work / "parts.swift").write_text("import Foundation\n" + "\n".join(parts))
    (work / "main.swift").write_text(r'''import Foundation
let args = CommandLine.arguments
func read(_ i: Int) -> Data { try! Data(contentsOf: URL(fileURLWithPath: args[i])) }
let feed = try! JSONDecoder().decode(AircraftFeedResponse.self, from: read(1))
let here = Coordinate(lat: 35.8776, lon: -78.7875)
let around = read(2)
let first = feed.aircraft.map(\.hex)
NetworkFeed.relay = { _, _, _ in (200, around, nil) }
let look = await NetworkFeed.fetch(around: here)
let again = AircraftFeedResponse(aircraft: feed.aircraft, now: nil)
func found(_ hex: String, _ flags: String) -> Bool {
    NetworkFeed.found(Data("{\"found\":true,\"aircraft\":{\"hex\":\"\(hex)\",\"lat\":35.8776,\"lon\":-78.7875\(flags)}}".utf8)) != nil
}
let stats = LogStats(records: ["fastest": LogRecord(v: 1, hex: "abc001", cs: "N12345", at: 1), "highest": LogRecord(v: 2, hex: "ABC003", cs: "DAL123", at: 1),
                               "closest": LogRecord(v: 3, hex: "abc009", cs: "X", at: 1)],
                     top: [LogTop(hex: "abc001", cs: "N12345", visits: 9), LogTop(hex: "abc003", cs: "DAL123", visits: 8), LogTop(hex: "abc009", cs: "X", visits: 7)])
let named = stats.naming(flags: ["abc001": 8, "abc003": 0, "abc009": nil])
let out: [String: Any] = [
    "first": first, "again": again.aircraft.map(\.hex), "counted": feed.counts?.heard as Any? ?? NSNull(), "now": feed.now ?? 0,
    "network": (look.aircraft ?? []).map(\.raw.hex).sorted(),
    "owner": feed.aircraft.contains { $0.owner != nil }, "operator": feed.aircraft.contains { $0.rare?.operatorName != nil },
    "category": feed.aircraft.contains { $0.rare?.label == "Notable aircraft" },
    "foundHidden": found("abc010", ",\"dbFlags\":4"), "foundKnown": found("abc010", ""), "foundClear": found("abc011", ""),
    "records": named.records!.mapValues { $0.cs ?? "" }, "values": named.records!.count, "top": named.top!.map(\.hex), "asked": stats.hexes,
    "alert": Service.unnamed("Learjet 45 · Example Person · 2,000 ft (N12345)", operator: "Example Person", flight: nil),
    "alertLast": Service.unnamed("Learjet 45 · Example Person (N12345)", operator: "Example Person", flight: nil),
    "airline": Service.unnamed("Airbus A321 · Delta · 9,000 ft (DAL123)", operator: "Delta", flight: "DAL123"),
    "plain": Service.unnamed("Learjet 45 · 2,000 ft", operator: nil, flight: nil),
    "hosts": ["relay.example.com", "relay.example.com:8443", " relay.example.com ", "", "$(STRATOSCAN_RELAY_HOST)", "https:", "https://relay.example.com", "relay.example.com/x", "a@relay.example.com"]
        .map { Relay.address(host: $0)?.absoluteString ?? "" } + [Relay.address(host: nil)?.absoluteString ?? ""],
]
print(String(data: try! JSONSerialization.data(withJSONObject: out), encoding: .utf8)!)
''')
    # settings of this test's own, not the app's on this Mac
    (work / "APIConfig.swift").write_text(re.sub(r'(static let appGroup = )"[^"]*"', r'\1"stratoscan.test.publicbuild"', (IOS / "Shared/APIConfig.swift").read_text()))
    sources = [str(work / "APIConfig.swift")] + [str(IOS / "Shared" / f) for f in (
        "Aircraft.swift", "AircraftFeedClient.swift", "DemoFeed.swift", "Geo.swift", "NetLattice.swift", "NetworkFeed.swift")]
    results = {}
    for name, flags in (("public", ["-D", "PUBLIC_BUILD"]), ("own", [])):
        exe = work / name
        built = subprocess.run([swiftc, *flags, "-target", platform.machine() + "-apple-macos14", "-o", str(exe),
                                *sources, str(work / "parts.swift"), str(work / "main.swift")],
                               capture_output=True, text=True, timeout=300)
        check(built.returncode == 0, "the %s build's code compiles" % name + ("" if built.returncode == 0 else ": " + built.stderr[-2500:]))
        if built.returncode == 0:
            ran = subprocess.run([str(exe), str(work / "feed.json"), str(work / "around.json")], capture_output=True, text=True, timeout=60,
                                 env={"HOME": str(work), "CFFIXED_USER_HOME": str(work)})
            check(ran.returncode == 0, "   and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-800:]))
            if ran.returncode == 0:
                results[name] = json.loads(ran.stdout.splitlines()[-1])
    if len(results) == 2:
        p, o = results["public"], results["own"]
        check(p["first"] == ["abc003", "abc004", "abc005"], "public: LADD and PIA aircraft are gone, no flags or others stay: %s" % p["first"])
        check(o["first"] == ["ABC001", "abc002", "abc003", "abc004", "abc005"] and o["counted"] == 5, "own: all five are there")
        check(p["counted"] is None and p["now"] == 1767000000, "public: the radar's own count, which has them, isn't taken")
        check(p["network"] == ["abc006"], "public: hidden by either source is hidden in both: %s" % p["network"])
        check(o["network"] == ["abc001", "abc004", "abc006"], "own: the network's are all there")
        check(p["again"] == ["abc003", "abc005"], "public: one the network said is hidden goes from the radar's list too")
        check(not p["owner"] and not p["operator"] and p["category"], "public: no owner or listed operator, the category stays")
        check(o["owner"] and o["operator"], "own: both are there")
        check(not p["foundHidden"] and not p["foundKnown"] and p["foundClear"], "public: a search doesn't find a hidden one")
        check(o["foundHidden"], "own: it does, and the app's own rule refuses it")
        check(p["records"] == {"highest": "DAL123", "closest": ""} and p["top"] == ["abc003"] and p["asked"] == ["abc001", "abc003", "abc009"],
              "the logbook: a hidden record goes, one that can't be checked keeps its figure and no name, and regulars must be clear")
        check(p["alert"] == "Learjet 45 · 2,000 ft (N12345)" and p["alertLast"] == "Learjet 45 · (N12345)", "public: an alert loses the listed operator")
        check(p["airline"] == o["airline"] == "Airbus A321 · Delta · 9,000 ft (DAL123)" and p["plain"] == "Learjet 45 · 2,000 ft", "   but not the airline")
        check("Example Person" in o["alert"], "own: it keeps it")
        want = "https://relay.example.com"
        check(p["hosts"] == [want, want + ":8443", want, "", "", "", "", "", "", ""], "the relay is a bare host name, or there is none: %s" % p["hosts"])

print("\n%d failed" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
