#!/usr/bin/env python3
"""The approach countdown card shows the route and who flies it (#225).

iPhone shows no alert text for a Live Activity push, so the route the
relay put in aps.alert never reached the card: an aircraft over the
radar showed its type and altitude but not where it was going. The
relay now sends route and operator as attributes, the app reads them
as optional (older pushes still decode), and the card shows a line
under the callsign, the route on a line of its own (#267). A hidden aircraft still raises nothing.

These read the relay's JavaScript, the app's Swift and the unit's events.py.

Run: python3 tests/test_approach_card_route.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(path):
    """The source without its // comments."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in (ROOT / path).read_text().splitlines())


apns = code("relay/src/apns.js")
start = apns[apns.index("export function approachStart"):apns.index("export function approachEnd")]
attrs = re.search(r"attributes: \{(.*?)\},\n", start, re.S)
check(attrs is not None, "approachStart sends Live Activity attributes")
attrs = attrs.group(1) if attrs else ""
check("route: e.route || ''" in attrs, "the attributes carry the route, empty when unknown")
check("operator: e.operator || ''" in attrs, "the attributes carry the operator, empty when unknown")
check("alert:" in start, "the push keeps its alert text")

shared = code("ios/Shared/ApproachActivity.swift")
check(re.search(r"var route: String\? = nil", shared) is not None,
      "ApproachAttributes.route is optional, so an older push without it still decodes")
check(re.search(r"var `operator`: String\? = nil", shared) is not None,
      "ApproachAttributes.operator is optional, so an older push without it still decodes")
check("init(from" not in shared, "no hand-written decoder that could demand the new keys")

live = code("ios/StratoScanWidget/ApproachLiveActivity.swift")
row = live[live.index("func approachRow"):]
check(re.search(r"callsign\)\.font\(\.headline\)\s*\n\s*if !context\.attributes\.identity\.isEmpty", row) is not None,
      "the lock screen card has a type · operator line right under the callsign")
lock = live[live.index("func lockScreen("):live.index("func approachRow")]
check(re.search(r"approachRow\(context\)\s*\n\s*routeLine\(context\.attributes\)", lock) is not None,
      "and the route on its own line across the card, so its end isn't cut off (#267)")
check("a.route" in live and "self.`operator`" in shared, "the card reads the route and operator")
check("AirlineLogos.airline(forCallsign:" in shared, "with no operator, the airline the callsign names")
bottom = live[live.index("DynamicIslandExpandedRegion(.bottom)"):live.index("compactLeading")]
check("routeLine(context.attributes)" in bottom and bottom.index("routeLine") < bottom.index("detail(context)"),
      "the Dynamic Island leads with the route on its own line, then type and reason")
small = live[live.index("private func small("):live.index("private func lockScreen(")]
check("identity" not in small and "route" not in small, "the small view (Watch, CarPlay) is unchanged")

events = (ROOT / "deploy/events.py").read_text()
test_approach = events[events.index('if cmd == "test-approach"'):]
test_approach = test_approach[:test_approach.index("return 0")]
check('"route":' in test_approach, "events.py test-approach gives its pretend aircraft a route")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
