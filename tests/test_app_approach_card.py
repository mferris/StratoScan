#!/usr/bin/env python3
"""The approach countdown stays up in the app (#307).

iOS shows its own banner for a countdown for a few seconds and no app can
keep it there; an iPad then has it only on the Lock Screen. While the app is
open, a card under the header now counts down to the aircraft until it is
overhead.

The rules (which countdown is shown, until when, what it says) are compiled
from the app's own Swift and run, where there is a Swift compiler; where the
card sits and what it is wired to is read from the source.

Run: python3 tests/test_app_approach_card.py
"""
import pathlib
import platform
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


def body(src, start):
    """The text of the declaration that begins with `start`, to its closing brace."""
    i = src.index(start)
    depth = 0
    for j in range(src.index("{", i), len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    raise ValueError(start)


push = (IOS / "StratoScan/Pairing/PushManager.swift").read_text()
content = (IOS / "StratoScan/Views/ContentView.swift").read_text()
shared = (IOS / "Shared/ApproachActivity.swift").read_text()
card = body(content, "struct ApproachCard: View")

# ---- where it is ---------------------------------------------------------------------
top = content[content.index("// Measured as one, so the open color key stops below"):content.index("value: g.size == .zero ? .zero : g.frame(in: .global))")]
cards = body(content, "private func cards(")
order = [top.index(x) for x in ("hud(", "SantaChip(", "cards(panelW)")] + [10**6 + cards.index(x) for x in ("followChip\n", "WatchChip(", "ApproachCard(")]
check(order == sorted(order), "the card is the last under the header: it moves no button, follow chip or alert banner")
check(".padding(.trailing, isPad && viewModel.selectedHex != nil ? panelW + 16 : 0)" in cards[cards.index("ApproachCard("):]
      and ".keepsTagsOut()" in cards[cards.index("ApproachCard("):],
      "beside the iPad's details panel, not under it, and the tags keep clear of it")
check(".frame(maxWidth: 380 * ui)" in card and ".padding(.horizontal, 16)" in card, "it is no wider than a card on an iPad, and inside a phone's edges")

check("if !cardsLow { cards(panelW) }" in top and content.index("if cardsLow { cards(panelW) }") < content.index("if wantsInvite { invitePill"),
      "dragged down, the cards are above the words at the bottom, and only there (#321)")
check(".highPriorityGesture(DragGesture(minimumDistance: 20" in cards and "inWallMode ? .subviews : .all" in cards
      and ".accessibilityAction(named: move.name)" in card, "a drag moves them, a tap still presses, and VoiceOver can too")
check("up.prefix(most)" in card and "typeSize.isAccessibilitySize ? 1 : 2" in card, "two cards at most, one with large text, then how many more")
check('Text("Turned away")' in card and 'Text("Not on the map now")' in card, "it says so when the aircraft turned away or is not on the map")

look = body(content, "private func seen(")
check(all(x in look for x in ("!viewModel.connecting", "!viewModel.isStale", "!viewModel.isDemo", "main != a.unit", "p.lastSeen")),
      "it is judged only by a fresh answer, of the radar that sent it, never the demo's")

# ---- what it is wired to -------------------------------------------------------------
check("push.openHex = c.attributes.hex.lowercased()" in card, "a tap opens the aircraft, as a tapped alert does")
check("push.hideCountdown(c.id)" in card and ".end(" not in card and ".end(" not in body(push, "func hideCountdown("),
      "its cross hides that countdown here and ends nothing on the Lock Screen")
check("Text(timerInterval:" in card and 'Text("Overhead")' in card and 'Text("and \\(more) more")' in card,
      "a live countdown, then Overhead, and how many more there are")
check(card.count(".accessibilityLabel(") == 2 and "typeSize.isAccessibilitySize" in card and ".dynamicTypeSize(..." in card,
      "both buttons are named for VoiceOver, and it is laid out for large text")
words = body(card, "private func words(")
check(".lineLimit(2)" in words and "lineLimit(1)" not in words and ".fixedSize(horizontal: false, vertical: true)" in words,
      "large text wraps, so a route keeps where it goes")
check("c.attributes.identity" in card and "a.identity" in card and "`operator`" not in card, "who flies it is as on the lock-screen card")
report = body(push, "private func report(_ activity: Activity<ApproachAttributes>)")
check("readCountdowns()" in report and "for await _ in activity.activityStateUpdates { readCountdowns() }" in report
      and "for activity in Activity<ApproachAttributes>.activities { report(activity) }" in push,
      "countdowns already running at launch, new ones and ended ones are all read")
app = (IOS / "StratoScan/App/StratoScanApp.swift").read_text()
check("readCountdowns()" in body(push, "func endFinishedActivities()")
      and "PushManager.shared.endFinishedActivities()" in app[app.index("didBecomeActiveNotification"):],
      "and again when the app comes to the front")
check("activityState == .active" in body(push, "private func readCountdowns()"), "a stale or ended one is left out")
detail = body(push, "func detail(_ kind: Kind) -> String")
check("userInterfaceIdiom == .pad" in detail and "It stays in the app and on the Lock Screen" in detail
      and detail.index("if paused(kind)") < detail.index("userInterfaceIdiom"),
      "on an iPad, Settings says where the countdown stays")

# ---- the rules, run ------------------------------------------------------------------
MAIN = """
import Foundation
protocol ActivityAttributes: Codable { associatedtype ContentState }
enum PublicBuild { static var isOn = false }
enum AirlineLogos {
    struct Airline { let name: String }
    static func airline(forCallsign cs: String?) -> Airline? { cs?.hasPrefix("XXX") == true ? Airline(name: "Example Air") : nil }
}
""" + shared.replace("import ActivityKit", "") + body(push, "struct ApproachCountdown: Identifiable") + """
var bad = 0
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what); if !ok { bad += 1 } }
let now = Date(timeIntervalSince1970: 1_800_000_000)
func a(_ cs: String, type: String = "Boeing 737-800", op: String? = nil) -> ApproachAttributes {
    ApproachAttributes(unit: "u", hex: "a90002", callsign: cs, type: type, reason: "Low overhead", operator: op)
}
func c(_ id: String, _ s: Double, passed: Bool = false) -> ApproachCountdown {
    ApproachCountdown(id: id, attributes: a("N12345"), state: .init(etaUnix: now.timeIntervalSince1970 + s, passed: passed))
}
func ids(_ all: [ApproachCountdown], hidden: Set<String> = [], after s: Double = 0) -> [String] {
    ApproachCountdown.showing(all, hidden: hidden, at: now.addingTimeInterval(s)).map(\\.id)
}
let two = [c("late", 300), c("soon", 90)]
check(ids(two) == ["soon", "late"], "the soonest is first")
func seen(_ nm: Double, _ kt: Double?, _ left: Double, trk: Double? = 270, from: Double = 270) -> ApproachCountdown.Seen {
    ApproachCountdown.seen(bearing: from, distanceNm: nm, track: trk, speedKt: kt, left: left)
}
check(seen(5, 100, 180) == .coming && seen(1.5, 100, 10) == .coming && seen(16, 480, 120) == .coming, "one on its way is coming")
check(seen(14, 110, 10) == .turned && seen(9, 100, 60) == .turned, "one too far off to make it has turned away")
check(seen(14, nil, 10) == .coming && seen(14, 0, 10) == .coming && seen(14, 110, 10, trk: nil) == .coming, "with no speed or track, nothing is said")
check(seen(9.4, 180, 89, trk: 90) == .coming && seen(9.4, 180, 89, trk: 450) == .coming, "one only late, straight at it, is still coming")
check(seen(9.4, 180, 89, trk: 0) == .turned && seen(5, 180, 89, trk: 270) == .coming, "one off to the side is not; one still near enough is not given up")
check(ids(two, hidden: ["soon"]) == ["late"], "one closed here gives way to the next")
check(ids(two, after: 90) == ["soon", "late"] && ids(two, after: 94.9) == ["soon", "late"], "it stays, overhead, for five seconds")
check(ids(two, after: 95) == ["late"], "then the next")
check(ids(two, after: 305).isEmpty, "and then none")
check(ids([c("x", 60, passed: true), c("old", -30)]).isEmpty, "one that has passed is never shown")
check(a("N12345", op: "Example Operator").identity == "Boeing 737-800 · Example Operator", "type and operator")
check(a("XXX123").identity == "Boeing 737-800 · Example Air", "with no operator, the airline")
check(a("N12345", type: "").identity == "", "nothing known, no line")
PublicBuild.isOn = true
check(a("N12345", op: "Example Operator").identity == "Boeing 737-800", "a public build names no operator")
check(a("XXX123", op: "Example Operator").identity == "Boeing 737-800 · Example Air", "only the airline")
check([130, 60.4, 60, 1, 0, -3].map(ApproachCountdown.spoken) ==
      ["overhead in 2 minutes 10 seconds", "overhead in 1 minute 1 second", "overhead in 1 minute", "overhead in 1 second",
       "overhead now", "overhead now"], "VoiceOver hears the time left")
exit(bad == 0 ? 0 : 1)
"""
swiftc = shutil.which("swiftc")
if swiftc and platform.system() == "Darwin":
    with tempfile.TemporaryDirectory() as d:
        main = pathlib.Path(d) / "main.swift"
        main.write_text(MAIN)
        out = pathlib.Path(d) / "card"
        b = subprocess.run([swiftc, "-o", str(out), str(main)], capture_output=True, text=True)
        check(b.returncode == 0, "the rules compile" + ("" if b.returncode == 0 else "\n" + b.stderr[-3000:]))
        if b.returncode == 0:
            fails += subprocess.run([str(out)]).returncode != 0
else:
    print("skip the compiled checks: no swiftc here")

print("approach card checks passed" if not fails else "%d approach card checks FAILED" % fails)
sys.exit(1 if fails else 0)
