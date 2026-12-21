#!/usr/bin/env python3
"""The approach Live Activity's smaller text has to be readable.

The card draws on its own dark tint (activityBackgroundTint), but the
detail line under the callsign and the "to overhead" caption used the
system .secondary style. That follows the system appearance, not the
card, so with a light appearance it came out as dark gray on the dark
card: too faint to read. They now use a light color picked for the card.

These read the app's Swift.

Run: python3 tests/test_live_activity_contrast.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(path):
    """The Swift without its comments."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in (IOS / path).read_text().splitlines())


live = code("StratoScanWidget/ApproachLiveActivity.swift")

check("activityBackgroundTint(Color.black" in live, "the card keeps its own dark tint")
check(".secondary" not in live,
      "no text on the dark card uses the system .secondary style, which turns dark gray in light appearance")
check(re.search(r"Text\(detail\(context\)\)[^\n]*foregroundColor\(dim\)", live) is not None,
      "the detail line uses the card's light dim color")
check(re.search(r"\"to overhead\"\)[^\n]*foregroundColor\(dim\)", live) is not None,
      "the countdown caption uses the card's light dim color")
m = re.search(r"let dim = Color\.white\.opacity\(([0-9.]+)\)", live)
check(m is not None and float(m.group(1)) >= 0.7,
      "the dim color is white at 70% or more, readable on the dark card")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
