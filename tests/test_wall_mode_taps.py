#!/usr/bin/env python3
"""Wall mode: a tap that picks an aircraft leaves the way-out button alone (#213).

In wall mode the "LEAVE WALL MODE" label comes back after a tap on the
empty map (#123), but a tester found every tap flipped it, tapping an
aircraft for its details included. Now the tap is looked at once the radar
has settled what it chose: an aircraft chosen, no label.

These read the app's Swift.

Run: python3 tests/test_wall_mode_taps.py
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
    """The Swift without its comments."""
    text = (ROOT / "ios" / path).read_text()
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


content = code("StratoScan/Views/ContentView.swift")
radar = code("StratoScan/Views/RadarView.swift")

check("TapGesture().onEnded { wallHintTick += 1 }" not in content,
      "a tap no longer names the way out unconditionally")
check(re.search(r"simultaneousGesture\(TapGesture\(\)\.onEnded \{ wallTapped\(\) \}", content) is not None,
      "wall mode's tap goes through wallTapped")
m = re.search(r"private func wallTapped\(\) \{(.*?)\n    \}", content, re.S)
body = m.group(1) if m else ""
check("guard inWallMode" in body, "wallTapped does nothing outside wall mode")
check(re.search(r"asyncAfter\(deadline: \.now\(\) \+ ContentView\.wallTapSettle\)", body) is not None,
      "it waits for the radar to settle the tap")
check(re.search(r"inWallMode && viewModel\.selectedHex == nil \{ wallHintTick \+= 1 \}", body) is not None,
      "the label comes back only when the tap left no aircraft chosen")
s = re.search(r"static let wallTapSettle = ([0-9.]+)", content)
check(s is not None and 0.35 <= float(s.group(1)) <= 1.0,
      "the wait outlasts the double-tap check but stays short")
# The radar's single tap decides the choice (an aircraft, or nothing), after
# its double tap has been ruled out: what wallTapped relies on.
check("exclusively(before: SpatialTapGesture()" in radar
      and "viewModel.selectedHex = viewModel.plane(at: tap.location)?.hex" in radar,
      "a single tap on the radar chooses the aircraft under it, or clears the choice")
# The other times the label shows are kept (#123).
check("if phase == .active { syncHasRadar(); viewModel.resume(); if inWallMode { wallHintTick += 1 } }" in content,
      "coming back to the app still names the way out")
check(re.search(r"\.onChange\(of: wallMode\).*?if on \{ wallHintTick \+= 1 \}", content, re.S) is not None,
      "starting wall mode still names the way out")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
