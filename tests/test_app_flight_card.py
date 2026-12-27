#!/usr/bin/env python3
"""A flight in the list on the Lock Screen (#172).

The first part reads the Swift: only the person starts a card, nothing of it
leaves the phone, and it says how old it is. Where swiftc is installed the
second compiles FlightCard.swift with the app's own rules and checks what the
card says through a flight.

Run: python3 tests/test_app_flight_card.py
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
MODELS = IOS / "StratoScan/Models"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


def code(p):
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", x) for x in (IOS / p).read_text().splitlines())


cards, view = code("StratoScan/Models/FlightCards.swift"), code("StratoScan/Views/WatchesView.swift")
card, shared = code("StratoScanWidget/WatchedFlightLiveActivity.swift"), code("Shared/WatchedFlightActivity.swift")
project = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
bundle = code("StratoScanWidget/StratoScanWidget.swift")

check("pushType: nil" in cards and not re.search(r"Relay|URLSession|Token|UserDefaults", cards), "a card has no push address, and nothing of it is sent or stored")
check(view.count("cards.start(") == 1 and "FlightCard.offered(w)" in view and cards.count("Card.request(") == 1, "only the button on the flight's page starts one")
check("if attached { FlightCards.shared.look { tracker.current($0) } }" in view, "the app keeps the cards up to date")
check("schedule" not in cards + card + shared + code("StratoScan/Models/FlightCard.swift"), "the airline's times are not on it")
check("note" not in (cards + shared).lower(), "the note is not on it")
check("WatchedFlightLiveActivity()" in bundle, "the widget draws it")
check(".secondary" not in card, "its quieter text is readable on the dark card")
check("isStale" in card and "Open StratoScan for the latest" in card and "last heard \\(at)" in card, "it says when it was estimated, and when it is old")
check(project.count("WatchedFlightActivity.swift in Sources */,") == 3 and project.count("FlightCards.swift in Sources */,") == 1
      and project.count("WatchedFlightLiveActivity.swift in Sources */,") == 1, "the project builds the files where the approach card's are")
check("Show on the Lock" in (ROOT / "docs/privacy.md").read_text(), "the privacy page says what it shows")

MAIN = r'''
import Foundation
var bad = 0
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what); if !ok { bad += 1 } }
let now = 1_768_050_000
func flight(_ state: Watch.State?, landed: Int? = nil) -> Watch {
    var w = Watch(id: UUID(), created: now - 9000, target: .init(kind: .flight, number: "ZZ123", date: "2026-01-10"), place: .init(kind: .open), moments: [.landed],
                  showOnRadar: false, secret: Data(count: 32))
    var m = Watch.Matched(hex: "abc123", origin: "AAA", destination: "BBB", state: state, landedAt: landed)
    m.originPos = [35, -80]; m.destinationPos = [35, -70]
    m.last = Watch.Heard(lat: 35, lon: -75, ground: false, gs: 450, at: now - 20, antenna: false)
    w.matched = m
    return w
}
let last = Double(now - 20)
func say(_ w: Watch?, _ left: Int? = 3600, at t: Int = now) -> FlightCard.Say? { FlightCard.say(w, name: "ZZ 123", left: left, now: t) }
let f = flight(.airborne)
check(FlightCard.offered(f) && ![.waiting, .lost, .landed, nil].contains { FlightCard.offered(flight($0)) }, "offered only in the air")
let s = say(f)!
check(s.phase == .flying && s.eta == last + 3600 && !s.estimated && !s.over, "it counts down to a fixed landing time")
check(abs(s.start! - (last - 3600)) < 5, "half way there, the bar is half full")
check(s.at == last && s.origin == "AAA" && s.destination == "BBB", "when it was last heard, and its route")
check(say(f, at: now + 2400)!.eta == s.eta, "the app asleep for 40 minutes does not move the landing time")
let due = say(flight(.estimated), at: now + 4000)!
check(due.eta == s.eta && due.estimated && FlightCard.stale(due) == Double(now + 4000) + 1800, "past its time it is due, not without a time")
let lost = say(flight(.lost), at: now + 9000)!
check(lost.phase == .lost && lost.eta == nil && FlightCard.stale(lost) > Double(now + 9000), "lost says so, and is not old when written")
check(say(flight(.approach))!.phase == .approach, "on approach")
let done = say(flight(.landed, landed: now - 60))!
check(done.phase == .landed && done.at == Double(now - 60) && !done.estimated && done.over, "landed, and when")
let maybe = say(flight(.probablyLanded, landed: now - 60))!
check(maybe.phase == .landed && maybe.estimated && !maybe.over, "probably landed can be taken back")
check(say(flight(.probablyLanded, landed: now - 900))!.over, "until a quarter of an hour has gone by")
check(say(nil) == nil, "taken out of the list, its card goes")
var other = f; other.matched?.elsewhere = true
check(say(other)!.phase == .ground && !say(other)!.over && say(other, at: now + 3600)!.over, "down somewhere else, it may go on")
var odd = f; odd.matched?.routeUnconfirmed = true
check(say(odd)!.origin == nil && say(odd)!.destination == nil, "a route that does not fit is not shown")
var gone = f; gone.matched = nil
check(say(gone)!.phase == .ended && say(gone)!.over, "no aircraft any more: ended")
var t = s
t.eta! += 30; t.said += 60
check(!FlightCard.changed(s, t), "an estimate that breathes is not an update")
t.eta! += 40
check(FlightCard.changed(s, t), "a minute's change is")
t = s; t.said += 300
check(FlightCard.changed(s, t), "and so is five minutes going by")
t = s; t.destination = "CCC"
check(FlightCard.changed(s, t), "and so is an edited flight")
check(FlightCard.stale(s) == s.eta!, "past its landing time it is old")
exit(bad == 0 ? 0 : 1)
'''
if platform.system() == "Darwin" and shutil.which("swiftc"):
    with tempfile.TemporaryDirectory() as d:
        d = pathlib.Path(d)
        (d / "main.swift").write_text(MAIN)
        files = [MODELS / f for f in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift", "FlightCard.swift")] + [IOS / "Shared/Geo.swift", IOS / "Shared/Aircraft.swift"]
        r = subprocess.run(["swiftc", "-Onone", "-o", str(d / "t"), str(d / "main.swift"), *map(str, files)], capture_output=True, text=True)
        check(r.returncode == 0, "the card's rules compile on their own")
        if r.returncode:
            print("\n".join(x for x in r.stderr.splitlines() if "error" in x)[:3000])
        else:
            r = subprocess.run([str(d / "t")], capture_output=True, text=True)
            print(r.stdout, end="")
            check(r.returncode == 0, "the card through a flight")
else:
    print("skip the compiled part: no swiftc here")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
