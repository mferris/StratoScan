#!/usr/bin/env python3
"""Setting up a radar from the app offers this phone's own location first
(#109, 2026-12-04).

The name screen's "Where the radar is" used to be a switch, off by default,
beside the name. Now "Use this phone's location" is the first, suggested
choice, a prominent button that says "Stand next to the radar", with "Set it
later on the radar's screen" as the other: the app has no address search of
its own, and the radar's screen has one. iOS is asked, and the position
sent, only when the owner taps the button (SR-06 holds).

One fix is taken: the first within 100 m and a minute old. A coarser or
older one, a refused permission, or none in time sends nothing, and the
owner is told why with the way to try again or set it later. The radar gets
{lat, lon, source: "phone"} and no address, on the home network only, never
logged and never through the relay. The name screen shows "Set to this
phone's location · 35.8776°N 78.7875°W" before the setup moves on; Continue
then puts up the #107 airport question, if any, and goes on. The Done step
says "From this phone's location" beside the coordinates, as the radar's
own settings do.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the app's own fix rules and result line and runs them.

Run: python3 tests/test_app_phone_location_first.py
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


def check(label, cond):
    global fails
    print(("ok  " if cond else "FAIL") + " " + label)
    if not cond:
        fails += 1


def code(text):
    """Swift without its // comments (a // after a colon or quote is kept)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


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
    return text[i:]


def before(text, a, b):
    """`a` comes before `b` in `text`, and both are there."""
    return a in text and b in text and text.index(a) < text.index(b)


SWIFT = {p.relative_to(ROOT).as_posix(): code(p.read_text()) for p in sorted(IOS.rglob("*.swift"))
         if ".xcodeproj" not in p.parts and "build" not in p.parts}
RAW_RS = (IOS / "StratoScan/Setup/RadarSetup.swift").read_text()
rs = SWIFT["ios/StratoScan/Setup/RadarSetup.swift"]
rv = SWIFT["ios/StratoScan/Setup/RadarSetupView.swift"]
setupd = (ROOT / "deploy/setupd.py").read_text()

# ---- the name screen: the phone first, the other choice second ---------------------
name_step = body(rv, "private var nameStep")
check("the switch is gone", "Toggle(" not in name_step and "$setup.usePhoneLocation" not in rv)
check("\"Use this phone's location\" is the first choice, \"Set it later on the radar's screen\" the second",
      before(name_step, 'Text("Use this phone\'s location")', 'Button("Set it later on the radar\'s screen")'))
check("the phone's is the prominent one, and says to stand next to the radar",
      before(name_step, 'Text("Stand next to the radar")', ".buttonStyle(.borderedProminent)")
      and before(name_step, ".buttonStyle(.borderedProminent)", 'Button("Set it later')
      and name_step.count(".buttonStyle(.borderedProminent)") == 1)
check("the buttons are the owner's own: the phone's calls useThisPhone(), the other setLocationLater()",
      "Button { setup.useThisPhone() } label:" in name_step
      and 'Button("Set it later on the radar\'s screen") { setup.setLocationLater() }' in name_step)
check("the screen says what the tap sends, and where",
      "Only when you tap it, this phone's exact position is sent once to the radar, over this network" in name_step)
check("the name field no longer moves the setup on by itself, past the choice",
      ".onSubmit" not in name_step)

# ---- SR-06: iOS is asked, and the position sent, only from that tap ------------------
check("useThisPhone() is called only from the name screen's buttons",
      [f for f, t in SWIFT.items() if "useThisPhone()" in t]
      == ["ios/StratoScan/Setup/RadarSetup.swift", "ios/StratoScan/Setup/RadarSetupView.swift"]
      and len(re.findall(r"useThisPhone\(\)", rs)) == 1)
check("and is the only thing that turns the choice on, which starts off for every setup",
      len(re.findall(r"usePhoneLocation = true", rs + rv)) == 1
      and "usePhoneLocation = true" in body(rs, "func useThisPhone()")
      and "@Published private(set) var usePhoneLocation = false" in rs
      and "usePhoneLocation = false" in body(rs, "func start("))
save = body(rs, "func saveName()")
check("the position is fetched and sent only from saveName(), with the choice on",
      len(re.findall(r"sendPhoneLocation\(", rs)) == 2
      and before(save, "if usePhoneLocation {", "await sendPhoneLocation(stillWanted:")
      and len(re.findall(r"\boneLocation\(", rs)) == 2
      and "Self.oneLocation(" in body(rs, "private func sendPhoneLocation("))
check("iOS's question is put only by the permission wait, from oneLocation",
      len(re.findall(r"requestWhenInUseAuthorization\(\)", rs)) == 1
      and "let permission = PermissionWait()" in body(rs, "private static func oneLocation(")
      and "await permission.answer()" in body(rs, "private static func oneLocation(")
      and "liveUpdates" not in rs.replace(body(rs, "private static func oneLocation("), ""))
check("the other choice sends nothing about where the phone is",
      "usePhoneLocation = false" in body(rs, "func setLocationLater()")
      and "apiRaw" not in body(rs, "func setLocationLater()"))

# ---- one fix, 100 m and a minute ---------------------------------------------------
one = body(rs, "private static func oneLocation(")
check("the limits are 100 m and 60 s",
      "nonisolated static let fixAccuracyLimit = 100.0" in rs and "nonisolated static let fixAgeLimit = 60.0" in rs)
check("each fix is judged by refusal(accuracy:age:), with its age from its own timestamp",
      "refusal(accuracy: l.horizontalAccuracy, age: -l.timestamp.timeIntervalSinceNow)" in one
      and "return l.coordinate" in one)
check("a refused permission is said as such, and none in time gives the last fix's fault",
      "return .failure(.notAllowed)" in one and ".failure(last.get())" in one)
spl = body(rs, "private func sendPhoneLocation(")
check("a refused fix sends nothing, and says why",
      before(spl, "case .failure(let why):", 'apiRaw("POST", "location"')
      and "locationProblem = Self.refusalMessage(why)" in spl)
check("a radar that refuses it says so too, with its own words",
      "locationProblem = \"The radar didn't take this phone's location: \\(error.localizedDescription)" in spl)
check("Precise Location off: iOS is asked for full accuracy once, for setup, else nothing is waited for",
      before(one, "await permission.answer()", "guard await permission.precise() else { return .failure(.notPrecise) }")
      and before(one, ".failure(.notPrecise)", "liveUpdates")
      and 'requestTemporaryFullAccuracyAuthorization(withPurposeKey: "RadarSetup")' in rs
      and all("NSLocationTemporaryUsageDescriptionDictionary" in (IOS / f).read_text()
              and "RadarSetup" in (IOS / f).read_text() for f in ("project.yml", "StratoScan/App/Info.plist")))
check("refused, the choices come back with the message; a later try is open",
      "radarLocated = true" in save and "usePhoneLocation = false" in save
      and "setup.locationProblem" in name_step)

# ---- what goes to the radar --------------------------------------------------------
check("lat, lon and source \"phone\", and no address",
      '["lat": loc.latitude, "lon": loc.longitude]' in spl and 'body["source"] = "phone"' in spl
      and '"address"' not in spl and 'apiRaw("POST", "location", body)' in spl)
check("the radar knows that source: setupd takes \"phone\" and nothing else",
      'LOCATION_SOURCES = ("phone",)' in setupd and '"bad_source"' in setupd and '"address_and_source"' in setupd)
check("it goes to the radar being set up, through the setup session, and nowhere else",
      "RelayClient" not in spl and "relay" not in spl.lower() and "URLSession.shared" not in rs
      # The one other address is where the radar answered on the home
      # network, for the Done step's password (#142, 2026-12-13); the
      # location call never names one, so it goes to the link's own.
      and "(at ?? l.base) + \"/setup/api/\"" in body(rs, "private func apiRaw(")
      and not re.search(r"\bat:", spl))
check("never logged",
      not any(re.search(r"\b(print|NSLog|os_log|debugPrint|dump)\(|Logger\(|logger\.\w+\(", t)
              for f, t in SWIFT.items() if f.startswith("ios/StratoScan/Setup/")))

# ---- the result, then the airport question, then on --------------------------------
check("the radar's answer gives the result line, from its own echo when it gives one",
      "Self.phoneResult(lat: answer?.result?.lat ?? loc.latitude" in spl
      and "pendingAirport = answer.flatMap(Self.airportQuestion)" in spl
      and "let source: String?" in body(rs, "struct Located"))
check("taken, the name step stops on the result; Continue puts up the airport question, then goes on",
      before(save, "if phoneResult == nil || retakeFix {", "await sendPhoneLocation(stillWanted:")
      and before(save, "await sendPhoneLocation(stillWanted:", "airportQuestion = pendingAirport")
      and before(save, "airportQuestion = pendingAirport", "guard airportQuestion == nil else { return }")
      and before(save, "guard airportQuestion == nil else { return }", "await afterName(mine)"))
check("the screen shows the result with Continue, and a way to take a new fix",
      before(name_step, "if let result = setup.phoneResult {", 'Label(result, systemImage: "location.fill")')
      and before(name_step, 'Label(result, systemImage: "location.fill")', "Task { await setup.saveName() }")
      and 'Button("Use this phone\'s location again") { setup.useThisPhone() }' in name_step)
ut = body(rs, "func useThisPhone()")
check("a new fix keeps the earlier result and its airport question until it is taken",
      "phoneResult = nil" not in ut and "pendingAirport = nil" not in ut and "retakeFix = phoneResult != nil" in ut
      and "if phoneResult == nil || retakeFix {" in save
      and before(save, "} else if retake {", "} else {\n                    usePhoneLocation = false")
      and "The radar keeps the position from before" in save
      and all("retakeFix = false" in body(rs, f) for f in ("func start(", "func cancel()")))
check("nothing moves on while the airport question is up or the phone is busy",
      name_step.count(".disabled(setup.busy || setup.airportQuestion != nil)") == 4
      and "guard link != nil, !busy, airportQuestion == nil else { return }" in body(rs, "func useThisPhone()"))
check("a new or canceled setup forgets the result, the held question and the message",
      all(x in body(rs, f) for f in ("func start(", "func cancel()")
          for x in ("phoneResult = nil", "pendingAirport = nil", "locationProblem = nil")))
check("a setup canceled while waiting for a fix neither sends it nor moves on",
      "guard stillWanted() else { return false }" in spl
      and spl.count("guard stillWanted() else { return false }") >= 3
      and "guard mine == run else { return }" in save)

# ---- the Done step -----------------------------------------------------------------
done = body(rv, "private var doneStep")
place = body(rs, "private func readPlace(")
check("the Done step says the place is the phone's, where the radar's settings do",
      "let source: String?" in place and 'fromPhone: loc.source == "phone"' in place
      and before(done, "if let a = p.address {", "} else if p.fromPhone {")
      and 'Text("From this phone\'s location")' in done)

# ---- compiled: the fix rules, the messages and the result line ---------------------
swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled part: no swiftc here")
else:
    parts = [body(RAW_RS, "enum FixRefusal"), "nonisolated static let fixAccuracyLimit = 100.0",
             "nonisolated static let fixAgeLimit = 60.0", body(RAW_RS, "nonisolated static func refusal("),
             body(RAW_RS, "nonisolated static func refusalMessage("), body(RAW_RS, "nonisolated static func phoneResult("),
             body(RAW_RS, "struct AirportChoice"), body(RAW_RS, "struct Located")]
    if not all(parts):
        check("the fix rules are where this test looks for them", False)
    else:
        src = "import Foundation\nenum RadarSetup {\n" + "\n".join(parts).replace("nonisolated ", "") + "\n}\n" + r'''
func r(_ a: Double, _ t: Double) -> String {
    guard let why = RadarSetup.refusal(accuracy: a, age: t) else { return "take" }
    switch why {
    case .notAllowed: return "notAllowed"
    case .noFix: return "noFix"
    case .tooOld: return "tooOld"
    case .tooCoarse(let m): return "tooCoarse(\(m))"
    case .notPrecise: return "notPrecise"
    }
}
print([r(5, 2), r(100, 60), r(100.2, 1), r(65, 61), r(-1, 1), r(.nan, 1), r(5, .infinity), r(1e30, 1), r(500, 500), r(30, -2)].joined(separator: "|"))
print(RadarSetup.phoneResult(lat: 35.8776, lon: -78.7875))
print(RadarSetup.phoneResult(lat: -(35.8776 + 1), lon: 78.7875 - 1))
print(RadarSetup.refusalMessage(.tooCoarse(250)))
print(RadarSetup.refusalMessage(.notAllowed))
print(RadarSetup.refusalMessage(.tooOld))
print(RadarSetup.refusalMessage(.notPrecise))
let a = try! JSONDecoder().decode(RadarSetup.Located.self, from: #"{"result":{"lat":35.8776,"lon":-78.7875,"address":null,"source":"phone","readsbRestarted":true},"nearestAirports":[],"homeAirport":null,"airportStale":false,"airport":null}"#.data(using: .utf8)!)
print(a.result?.source ?? "nil", a.result?.lat ?? 0)
let b = try! JSONDecoder().decode(RadarSetup.Located.self, from: #"{"nearestAirports":[]}"#.data(using: .utf8)!)
print(b.result == nil ? "noresult" : "result")
'''
        with tempfile.TemporaryDirectory() as d:
            f = pathlib.Path(d) / "fix.swift"
            f.write_text(src)
            exe = pathlib.Path(d) / "fix"
            c = subprocess.run([swiftc, "-swift-version", "5", str(f), "-o", str(exe)], capture_output=True, text=True)
            if c.returncode != 0:
                check("the fix rules compile: " + c.stderr[:400], False)
            else:
                out = subprocess.run([str(exe)], capture_output=True, text=True).stdout.split("\n")
                got = out[0].split("|")
                check("a fix within 100 m and a minute is taken, at the limits too (%s)" % got[:2], got[:2] == ["take", "take"])
                check("coarser than 100 m is refused, with its accuracy rounded up (%s)" % got[2], got[2] == "tooCoarse(101)")
                check("older than a minute is refused (%s %s)" % (got[3], got[6]), got[3] == "tooOld" and got[6] == "tooOld")
                check("a fix iOS marks invalid is none (%s %s)" % (got[4], got[5]), got[4] == "noFix" and got[5] == "noFix")
                check("a huge accuracy is refused without overflowing (%s)" % got[7], got[7] == "tooCoarse(100000)")
                check("coarse and old says coarse, the fault the owner can do something about (%s)" % got[8],
                      got[8] == "tooCoarse(500)")
                check("a timestamp a little ahead of the clock is fine (%s)" % got[9], got[9] == "take")
                check("the result line: %s" % out[1], out[1] == "Set to this phone's location · 35.8776°N 78.7875°W")
                check("south and east are written as such: %s" % out[2],
                      out[2] == "Set to this phone's location · 36.8776°S 77.7875°E")
                check("too coarse says how far off, the limit, and the other way",
                      "about 250 m" in out[3] and "within 100 m" in out[3] and "nothing was sent" in out[3]
                      and "set it later on the radar's screen" in out[3])
                check("no permission says where to allow it, and the other way",
                      "Location Services" in out[4] and "set it later on the radar's screen" in out[4])
                check("none in time says to try again next to the radar, and the other way",
                      "next to the radar" in out[5] and "set it later on the radar's screen" in out[5])
                check("Precise Location off says to turn it on, and the other way",
                      "Precise Location" in out[6] and "nothing was sent" in out[6]
                      and "set it later on the radar's screen" in out[6] and "window" not in out[6])
                check("the radar's echo is read, source and all (%s)" % out[7], out[7] == "phone 35.8776")
                check("an older radar's answer, without one, still reads (%s)" % out[8], out[8] == "noresult")

print(("%d FAILED" % fails) if fails else "all app phone-location-first checks passed")
sys.exit(1 if fails else 0)
