#!/usr/bin/env python3
"""Santa on the map: his route from the clock, the person's own places in it,
and that he costs no requests and is kept apart from the aircraft.

Run: python3 tests/test_app_santa.py
"""
import pathlib
import platform
import shutil
import subprocess
import sys
import tempfile

IOS = pathlib.Path(__file__).resolve().parent.parent / "ios"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


vm = (IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text()
ride = (IOS / "StratoScan/Views/SantaRide.swift").read_text()
model = (IOS / "StratoScan/Models/Santa.swift").read_text()
poll = vm.split("private func pollNetworkAroundView() async {")[1][:200]
check("if ridingSanta { connecting = false; return }" in poll, "the network is not asked about the places he passes")
check("if !ridingSanta { keepPlace() }" in vm, "nor is where he is kept as the map's place")
check("URLSession" not in ride + model and "RelayClient" not in ride + model, "he asks no service, and tells none where the phone is")
settings = (IOS / "StratoScan/Views/SettingsView.swift").read_text()
check("forKey: Santa.switchKey(now)) as? Bool ?? true" in ride and "@AppStorage(SantaRide.enabledKey) private var showSanta = true" in settings,
      "on until turned off, in Settings and on the map")
check("planes" not in ride and "selectedHex" not in ride, "he is not one of the aircraft")

MAIN = r"""
import Foundation
var bad = 0
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what); if !ok { bad += 1 } }
let iso = ISO8601DateFormatter()
func t(_ s: String) -> Date { iso.date(from: s)! }
let noon = t("2026-12-24T12:00:00Z")
let rdu = Coordinate(lat: 35.8776, lon: -78.7875)
func arrival(_ own: [Santa.Stop]) -> Date { Santa(now: noon, own: own).ownArrival! }

check(!Santa.inSeason(t("2026-12-23T09:00:00Z")) && Santa.inSeason(t("2026-12-23T10:00:00Z"))
      && Santa.inSeason(t("2026-12-25T23:00:00Z")) && !Santa.inSeason(t("2026-12-26T00:00:00Z"))
      && !Santa.inSeason(t("2026-07-04T00:00:00Z")), "in season from Christmas Eve somewhere to the end of Christmas Day")
check(Santa.switchKey(noon) == "stratoscan.santa" && Santa.switchKey(t("2027-12-23T10:00:00Z")) == "stratoscan.santa.2027"
      && Santa.switchKey(t("2027-12-25T23:59:00Z")) == "stratoscan.santa.2027" && Santa.switchKey(t("2028-12-24T00:00:00Z")) == "stratoscan.santa.2028",
      "turned off, he is back on the next year, and the switch holds all season")
let r = Santa(now: noon)
check(r.fix(t("2026-12-24T08:00:00Z")).phase == .waiting && r.fix(t("2026-12-25T13:00:00Z")).phase == .home, "he starts and ends at the Pole")
check(zip(Santa.cities, Santa.cities.dropFirst()).allSatisfy { $0.zone >= $1.zone }, "the cities go west with midnight")

// each city within the hour after its own midnight
var last = t("2026-12-24T08:59:00Z"), seen: [String: Date] = [:], fastest = 0.0, back = false
while last < t("2026-12-25T13:00:00Z") {
    let f = r.fix(last)
    if let p = f.place, seen[p] == nil { seen[p] = last }
    fastest = max(fastest, f.knots)
    if !f.at.lat.isFinite || !f.at.lon.isFinite || abs(f.at.lon) > 180.001 { back = true }
    last += 10
}
check(!back, "every place on the way is on the globe")
let day = Santa.christmas(noon)
check(Santa.cities.allSatisfy { c in seen[c.name].map { let l = $0.timeIntervalSince(day) + Double(c.zone); return l >= -10 && l <= 7200 } ?? false },
      "every city is visited in the two hours after its midnight (\(seen.count) of \(Santa.cities.count))")
print("     fastest leg \(Int(fastest)) kt")

// the person's places
for (name, at, zone) in [("RDU", rdu, -5.0), ("Honolulu side", Coordinate(lat: 20.8, lon: -156.3), -10), ("Mumbai side", Coordinate(lat: 18.5, lon: 73.8), 5.5),
                         ("a zone with no city", Coordinate(lat: -43.95, lon: -176.5), 13.75), ("Azores", Coordinate(lat: 37.7, lon: -25.7), -1),
                         ("west of the last", Coordinate(lat: 0.2, lon: -176.5), -12)] {
    let own = Santa.own(phone: at, radar: nil, zone: Int(zone * 3600))
    let a = arrival(own), local = a.timeIntervalSince(day) + zone * 3600
    let f = Santa(now: noon, own: own).fix(a.addingTimeInterval(5))
    check(local >= 0 && local < 7200 && f.phase == .delivering && f.place == "YOU" && Santa.nm(f.at, at) < 0.1, "he stops at the phone after its midnight: \(name) (\(Int(local / 60)) min)")
}
check(Santa.own(phone: rdu, radar: rdu, zone: -18000).map(\.name) == ["YOU"], "a phone beside its radar is one stop")
let london = Coordinate(lat: 51.4, lon: -0.4)
let two = Santa.own(phone: london, radar: rdu, zone: 0)
check(two.map(\.name) == ["YOU", "YOUR RADAR"] && two[1].zone == -18000, "away from it, both are, the radar in its own zone")
let both = Santa(now: noon, own: two)
var places = Set<String>(); var x = t("2026-12-24T09:00:00Z")
while x < t("2026-12-25T13:00:00Z") { if let p = both.fix(x).place { places.insert(p) }; x += 10 }
check(places.contains("YOU") && places.contains("YOUR RADAR") && places.count == Santa.cities.count + 2, "and he goes to both, and still to every city")
check(Santa.own(phone: nil, radar: rdu, zone: 3600).first?.zone == -18000, "a radar alone goes by the nearest city's zone")
check(Santa.own(phone: nil, radar: nil, zone: 0).isEmpty, "with neither he keeps to the cities")
let f = both.fix(noon)
check(f.trail.count == 37 && f.trail[0] == f.at, "the trail starts at the sleigh")
exit(bad == 0 ? 0 : 1)
"""
swiftc = shutil.which("swiftc")
if swiftc and platform.system() == "Darwin":
    with tempfile.TemporaryDirectory() as d:
        main = pathlib.Path(d) / "main.swift"
        main.write_text(MAIN)
        out = pathlib.Path(d) / "santa"
        b = subprocess.run([swiftc, "-o", str(out), str(main), str(IOS / "StratoScan/Models/Santa.swift"), str(IOS / "Shared/Geo.swift")],
                           capture_output=True, text=True)
        check(b.returncode == 0, "the route compiles" + ("" if b.returncode == 0 else "\n" + b.stderr[-3000:]))
        if b.returncode == 0:
            fails += subprocess.run([str(out)]).returncode != 0
else:
    print("skip the compiled checks: no swiftc here")

print("santa checks passed" if not fails else "%d santa checks FAILED" % fails)
sys.exit(1 if fails else 0)
