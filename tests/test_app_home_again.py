#!/usr/bin/env python3
"""The app and its radar's home address (#94, #102, #117).

- A radar at home that is slow to answer doesn't make the app say Away: one
  that answered lately is given longer, and after going away on a local
  network home is asked once more (#102).
- Settings offers a home address only where a paired radar answers now (#94).
- A pairing that points the radar view at its radar ends the demo; one that
  leaves the view alone leaves the demo on and says so (#117).

Where swiftc is installed the shared address code is compiled and run against
stand-in radars on this Mac; the rest reads the app's Swift.

Run: python3 tests/test_app_home_again.py
"""
import http.server
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


finder = (IOS / "StratoScan/Pairing/RadarFinder.swift").read_text()
settings = (IOS / "StratoScan/Views/SettingsView.swift").read_text()
store = (IOS / "StratoScan/Pairing/PairingStore.swift").read_text()
setup = (IOS / "StratoScan/Setup/RadarSetup.swift").read_text()
content = (IOS / "StratoScan/Views/ContentView.swift").read_text()

# ---- the address Settings offers (#94) ----------------------------------------------
offer = finder[finder.index("static func homeToOffer("):finder.index("private static func browse(")]
check('if let h = r.host, await helloUnit("http://\\(h)") == r.unit { return h }' in offer,
      "a kept address is offered only when that radar answers there now")
check("for r in radars where r.unit != read" in offer and "await find(pairing: pairing)" in offer,
      "never the one the view already reads; and a radar that moved is looked for")
check("if let host = homeOffer" in settings and "pairedHost" not in settings
      and "homeOffer = await RadarFinder.homeToOffer(" in settings, "Settings offers that, not the pairing's record")

# ---- the demo (#117) --------------------------------------------------------------------
pair = store[store.index("func pair(_ link: Link, fromOutside"):store.index("func adopt(")]
check("if addressed { viewGiven += 1 } else { said += demoStays }" in pair and pair.count("said += demoStays") == 2,
      "a pairing that fills in the view's address ends the demo; any other says it is still on")
adopt = store[store.index("func adopt("):store.index("func setHost(")]
check("if Self.radarViewUnset { viewGiven += 1 } else" in adopt and "pairing?.gaveView()" in setup, "so does a radar set up from the phone")
change = content[content.index(".onChange(of: pairing.viewGiven)"):][:200]
check("if viewModel.isDemo { viewModel.setDemo(false) }" in change, "the radar view leaves the demo then")

# ---- home or away (#102) ----------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    waits = {"home": 0.0, "away": 0.0}

    class Radar(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            who = self.path.split("/")[1]
            if who == "slow":                   # /slow/2.5: how long home takes from now on
                waits["home"] = float(self.path.split("/")[2])
            elif waits.get(who):
                time.sleep(waits[who])
            try:
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"{}")
            except OSError:
                pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Radar)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = "http://127.0.0.1:%d" % server.server_address[1]
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text("""import Foundation
let root = CommandLine.arguments[1]
func slow(_ s: String) async { _ = try? await URLSession.shared.data(from: URL(string: root + "/slow/" + s)!) }
APIConfig.baseURL = root + "/home"
APIConfig.shared.set(root + "/away", forKey: "radome.awayURL")
let e = Endpoint.shared
try? await Task.sleep(for: .seconds(0.5))       // the network watch's first report
func look() async -> String {
    let t = Date()
    _ = await e.resolve(maxAge: 0)
    return e.whereNow.rawValue + " " + String(format: "%.1f", Date().timeIntervalSince(t))
}
// never answered yet, and slow: away at once, and home a little later
await slow("2.5")
print("FIRST", await look())
try? await Task.sleep(for: .seconds(3.5))
print("LATER", e.whereNow.rawValue, e.base == root + "/home")
// it answered lately: slow now, and still home
print("LATELY", await look())
// gone: away all the same, and no more waiting for it after that
await slow("30")
print("GONE", await look())
print("AFTER", await look())
""")
    (work / "APIConfig.swift").write_text(re.sub(r'(static let appGroup = )"[^"]*"', r'\1"stratoscan.test.homeagain"',
                                                 (IOS / "Shared/APIConfig.swift").read_text(encoding="utf-8")), encoding="utf-8")
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "again"),
                            str(work / "APIConfig.swift"), str(work / "main.swift")], capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the shared address code compiles on its own" + ("" if built.returncode == 0 else ": " + built.stderr[-600:]))
    if built.returncode == 0:
        home = work / "home"
        home.mkdir()
        ran = subprocess.run([str(work / "again"), url], capture_output=True, text=True, timeout=90,
                             env={"CFFIXED_USER_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin"})
        out = {l.split()[0]: l.split()[1:] for l in ran.stdout.splitlines() if l.strip()}
        f = out.get("FIRST", ["?", "9"])
        check(f[0] == "away" and float(f[1]) < 2.2, "a home that doesn't answer in 1.5 s: the public address, without waiting longer (%s)" % f)
        check(out.get("LATER") == ["home", "true"], "   and back to home once it has answered after all (%s)" % out.get("LATER"))
        l = out.get("LATELY", ["?", "0"])
        check(l[0] == "home" and 2 <= float(l[1]) < 3, "a home that answered lately is given longer, and stays home (%s)" % l)
        g, a = out.get("GONE", ["?", "9"]), out.get("AFTER", ["?", "9"])
        check(g[0] == "away" and float(g[1]) < 3.5, "one that is really gone is given up (%s)" % g)
        check(a[0] == "away" and float(a[1]) < 2.2, "   and doesn't hold up the looks after that (%s)" % a)
    server.shutdown()

print("home address checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
