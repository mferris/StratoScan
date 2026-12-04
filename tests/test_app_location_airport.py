#!/usr/bin/env python3
"""The app asks before a new location changes the home airport, and shows
the radar's address only in its own settings (#107, #108, 2026-12-04).

#107: setting up a radar from the app with "Use this phone's location" on
used to send the nearest airport straight after the location, which
switched a radar that already had a home airport without asking. Now the app
sends only the location, and reads the radar's answer: when the home airport
is over 75 nm from the new place (airportStale), the name screen asks
whether to switch to the nearest (named, with its distance), with the next
two as alternatives and "Keep <code>" as the other choice. Nearer, the
airport stays and the nearest are offered a tap away, as on the radar's
screen and its setup page. A radar with no airport picks the nearest itself,
as before, and the owner is told so. The setup goes on once it is answered.

#108: a location from the phone's position carries no address, so the
radar drops any address it kept for its old place. The Done step shows the
radar's location as its settings have it, the address it was picked from
beside the coordinates, read with the setup session before the radar leaves
its setup network. The address is never logged and never goes through the
relay.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the app's own airport question and runs it.

Run: python3 tests/test_app_location_airport.py
"""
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


def check(what, ok):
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
RAW_RS = (IOS / "StratoScan/Setup/RadarSetup.swift").read_text()
rs = SWIFT["ios/StratoScan/Setup/RadarSetup.swift"]
rv = SWIFT["ios/StratoScan/Setup/RadarSetupView.swift"]
server = (ROOT / "deploy/setup-server.py").read_text()

# ---- #107: no silent switch ---------------------------------------------------------
spl = body(rs, "private func sendPhoneLocation(")
check("the location is sent with no airport after it",
      '"location"' in spl and '"airport"' not in spl and "nearestAirports?.first" not in rs)
check("the only airport the app sets is the one the owner picked",
      len(re.findall(r'"airport"', rs)) == 1 and '"airport"' in body(rs, "func answerAirport("))
check("the radar's answer is read for the question",
      "JSONDecoder().decode(Located.self, from: data)" in spl and "Self.airportQuestion" in spl)
located = body(rs, "struct Located")
check("the answer is read with the server's own names",
      all(k in located for k in ("nearestAirports", "homeAirport", "airportStale", "let airport:"))
      and all('"%s"' % k in server for k in ("nearestAirports", "homeAirport", "airportStale", "airport"))
      and "distanceNm" in body(rs, "struct AirportChoice") and '"distanceNm"' in server)
check("the server's 75 nm is the one the app's words use",
      "AIRPORT_STALE_NM = 75" in server and "75 nm" in RAW_RS)
q = body(rs, "nonisolated static func airportQuestion(")
check("a question when the radar says its airport is too far, an offer when it isn't, and a note when it picked one",
      "let stale = a.airportStale == true" in q and "let home = a.homeAirport" in q
      and "picked: !stale && a.airport?.code == home.code" in q)
check("the alternatives are the nearest three, never the home airport itself",
      "$0.code != home.code" in q and "prefix(3)" in q)

save = body(rs, "func saveName()")
check("the name step waits for the answer before moving on",
      before(save, "await sendPhoneLocation(stillWanted:", "guard airportQuestion == nil else { return }")
      and before(save, "guard airportQuestion == nil else { return }", "await afterName(mine)")
      and "guard link != nil, airportQuestion == nil else { return }" in save)
ans = body(rs, "func answerAirport(")
check("the answer is taken once, then the setup goes on",
      before(ans, "guard airportQuestion != nil else { return }", "airportQuestion = nil")
      and before(ans, '"airport"', "await afterName(mine)") and "guard mine == run" in ans)
check("keeping sends nothing", "if let c = code {" in ans)
after = body(rs, "private func afterName(")
check("the rest of the step is what saveName did before: the hello, then WiFi or pairing",
      "hello(l.base)" in after and "step = .wifi" in after and "offerAndPair()" in after)
check("a new or cancelled setup forgets the question",
      "airportQuestion = nil" in body(rs, "func start(") and "airportQuestion = nil" in body(rs, "func cancel()"))
check("the question is the app's own published state, set only inside",
      "@Published private(set) var airportQuestion: AirportQuestion?" in rs)

dialog = rv[rv.find('.confirmationDialog(Self.airportTitle(setup.airportQuestion)'):]
dialog = dialog[:dialog.find("static func airportMessage(")]
check("the name screen asks, in the app's dialog style",
      '.confirmationDialog(Self.airportTitle(setup.airportQuestion)' in rv and "titleVisibility: .visible" in dialog
      and "presenting: setup.airportQuestion" in dialog
      and '"Home airport" : "Change the home airport?"' in body(rv, "static func airportTitle("))
check("too far: switch to the nearest, named with its distance",
      'if q.stale, let first = q.nearest.first {' in dialog
      and 'Button("Switch to \\(first.short)") { setup.answerAirport(first.code) }' in dialog
      and '"\\(code), \\(Int($0.rounded())) nm"' in body(rs, "struct AirportChoice"))
check("the next two as alternatives, or, near enough, all of the nearest as one-tap choices",
      "ForEach(q.stale ? Array(q.nearest.dropFirst()) : q.nearest)" in dialog and "setup.answerAirport(a.code)" in dialog)
check("Keep <code> is the other choice, and closing the dialog keeps it",
      'Button("Keep \\(q.home.code)", role: .cancel) { setup.answerAirport(nil) }' in dialog
      and "DispatchQueue.main.async { setup.answerAirport(nil) }" in dialog)
msg = body(rv, "static func airportMessage(")
check("the message says how far the home airport is and names the nearest",
      "nm from the radar's new location" in msg and "The nearest airport is \\(named(n))" in msg and "a.name" in msg)
check("near enough, it says the airport stays, or that the radar chose the nearest itself",
      "guard q.stale else {" in msg and "The home airport stays" in msg
      and "No home airport was set, so the radar chose the nearest" in msg and "q.picked" in msg)
check("Continue waits while the question is up",
      ".disabled(setup.busy || setup.airportQuestion != nil)" in rv)

# ---- #108: the address, settings only -----------------------------------------------
check("the phone's position goes with no address, so the radar drops its old one",
      '"address"' not in spl and '["lat": loc.latitude, "lon": loc.longitude]' in spl)
place = body(rs, "private func readPlace(")
check("the radar's place is read from its status, with the setup session",
      'api("GET", "status", [:])' in place and "let address: String?" in place
      and "@Published private(set) var settingsPlace: SettingsPlace?" in rs)
check("it is read before the setup network goes",
      before(after, "await readPlace()", "step = .wifi"))
check("a GET carries no body",
      'if method != "GET" { req.httpBody' in rs)
check("a new or cancelled setup forgets it",
      "settingsPlace = nil" in body(rs, "func start(") and "settingsPlace = nil" in body(rs, "func cancel()"))
done = body(rv, "private var doneStep")
check("the Done step shows the address beside the coordinates",
      "if let p = setup.settingsPlace {" in done and 'LabeledContent("Location", value: p.coordinates)' in done
      and "if let a = p.address {" in done)
check("and says where to set a location when there is none",
      "} else if !setup.radarLocated {" in done)
check("the address is shown nowhere else in the app",
      [f for f, t in SWIFT.items() if "settingsPlace" in t or "SettingsPlace" in t]
      == ["ios/StratoScan/Setup/RadarSetup.swift", "ios/StratoScan/Setup/RadarSetupView.swift"])
check("never logged",
      not any(re.search(r"(print|NSLog|os_log|logger\.\w+)\([^)]*(address|settingsPlace|place)", t)
              for t in SWIFT.values()))
relay = SWIFT["ios/StratoScan/Pairing/RelayClient.swift"]
check("and never sent to the relay",
      "settingsPlace" not in relay and "SettingsPlace" not in relay
      and "relay" not in place.lower() and "RelayClient" not in place)
check("the status read is the server's owner-only one",
      'if path == "/setup/api/status":' in server and before(server, "if not self._authed():", 'if path == "/setup/api/status":'))

# ---- the question itself, compiled ---------------------------------------------------
swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled part: no swiftc here")
else:
    parts = [body(RAW_RS, "struct AirportChoice"), body(RAW_RS, "struct Located"),
             body(RAW_RS, "struct AirportQuestion"), body(RAW_RS, "nonisolated static func airportQuestion(")]
    if not all(parts):
        check("the airport question's code is where this test looks for it", False)
    else:
        src = "import Foundation\nenum RadarSetup {\n" + "\n".join(parts) + "\n}\n" + r'''
func show(_ json: String) {
    let a = try! JSONDecoder().decode(RadarSetup.Located.self, from: json.data(using: .utf8)!)
    guard let q = RadarSetup.airportQuestion(a) else { print("none"); return }
    print(([q.home.code] + q.nearest.map { $0.short } + [q.stale ? "stale" : q.picked ? "picked" : "near"]).joined(separator: "|"))
}
let near = #"[{"code":"RDU","name":"Raleigh-Durham International Airport","distanceNm":0.1},{"code":"TTA","distanceNm":20.4},{"code":"IGX","distanceNm":21.0}]"#
show(#"{"nearestAirports":"# + near + #","homeAirport":{"code":"CLT","distanceNm":112.3},"airportStale":true,"airport":null}"#)
show(#"{"nearestAirports":"# + near + #","homeAirport":{"code":"TTA","distanceNm":20.4},"airportStale":false,"airport":null}"#)
show(#"{"nearestAirports":"# + near + #","homeAirport":{"code":"RDU","distanceNm":0.1},"airportStale":false,"airport":{"code":"RDU"}}"#)
show(#"{"nearestAirports":[],"homeAirport":null,"airportStale":false,"airport":null}"#)
show(#"{"nearestAirports":"# + near + #","homeAirport":{"code":"IGX","distanceNm":90},"airportStale":true}"#)
show(#"{"nearestAirports":[{"code":"RDU","distanceNm":0.1}],"homeAirport":{"code":"RDU","distanceNm":0.1},"airportStale":false,"airport":{"code":"RDU"}}"#)
'''
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "q.swift"
            f.write_text(src)
            exe = pathlib.Path(d) / "q"
            c = subprocess.run([swiftc, "-swift-version", "5", str(f), "-o", str(exe)],
                               capture_output=True, text=True)
            if c.returncode != 0:
                check("the airport question compiles: " + c.stderr[:400], False)
            else:
                out = subprocess.run([str(exe)], capture_output=True, text=True).stdout.split("\n")
                check("over 75 nm: switch to the nearest, two alternatives, keep CLT (%s)" % out[0],
                      out[0] == "CLT|RDU, 0 nm|TTA, 20 nm|IGX, 21 nm|stale")
                check("under 75 nm: TTA stays, the other nearest offered (%s)" % out[1],
                      out[1] == "TTA|RDU, 0 nm|IGX, 21 nm|near")
                check("no airport before: the radar's pick is said, the next two offered (%s)" % out[2],
                      out[2] == "RDU|TTA, 20 nm|IGX, 21 nm|picked")
                check("no airports known: no question (%s)" % out[3], out[3] == "none")
                check("the home airport is never offered as its own alternative (%s)" % out[4],
                      out[4] == "IGX|RDU, 0 nm|TTA, 20 nm|stale")
                check("nothing nearer to offer: no question (%s)" % out[5], out[5] == "none")

sys.exit(1 if fails else 0)
