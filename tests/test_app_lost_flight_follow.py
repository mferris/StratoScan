#!/usr/bin/env python3
"""A watched flight that is lost is not followed from its row (#314).

A lost flight (it has had time to arrive and has not been heard since) is
given up as an ordinary follow once it is quiet (followThroughGaps, tested in
tests/test_app_watch_follow.py). Its last report is old, so a follow taken up
from its row ended on the next poll, and the follow's buttons on the row, the
eye and the cross, went with it before they could be tapped. So the tracker
does not offer it for the map: a tap on its row opens its page, as it does for
one that has probably landed.

Reads the app's Swift.

Run: python3 tests/test_app_lost_flight_follow.py
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
APP = ROOT / "ios/StratoScan"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    fails += not ok


def body(text, start):
    i = text.find(start)
    if i < 0:
        return ""
    depth = 0
    for k in range(text.index("{", i), len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


vm = (APP / "ViewModels/RadarViewModel.swift").read_text()
tracker = (APP / "Models/WatchTracker.swift").read_text()
view = (APP / "Views/WatchesView.swift").read_text()

gaps = body(vm, "var followThroughGaps: Bool")
check("m.state != .lost" in gaps, "a lost flight is not followed through gaps: an old report ends its follow")

can = body(tracker, "func canOpen(_ watch: UUID) -> Bool")
check(can != "", "the tracker says whether a watch can be shown on the map")
check("w.matched?.state != .lost" in can,
      "a lost flight off the map is not offered for a follow that would end on the next poll")
check("w.matched?.state != .probablyLanded" in can, "nor, as before, one that has probably landed")
check("model.plane(address) != nil { return true }" in can,
      "one in an answer the app has is still followed as any aircraft")

tapped = body(view, "private func tapped(_ w: Watch, centred: Bool)")
check("guard tracker.canOpen(w.id) else" in tapped and "showing = true" in tapped,
      "a tap on a row that cannot be followed opens its page")

print("\n%s" % ("all ok" if not fails else "%d FAILED" % fails))
sys.exit(1 if fails else 0)
