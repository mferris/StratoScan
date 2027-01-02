#!/usr/bin/env python3
"""The details of the network's aircraft ask for their route (#328).

Only the aircraft the radar sends were asked about at the relay's
POST /v1/routes, so the details of one the network reports beyond the
ring had no From and To. Opening the details of any airline flight the
radar did not send a route for now asks for it: one callsign at a time, as
the details open, so a wide view's thousands are never all asked.

These read the app's Swift.

Run: python3 tests/test_app_network_routes.py
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
VM = ROOT / "ios" / "StratoScan" / "ViewModels" / "RadarViewModel.swift"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def body(src, start):
    """The braces-balanced body that opens at the first { after `start`."""
    i = src.find("{", start)
    depth = 0
    for j in range(i, len(src)):
        depth += {"{": 1, "}": -1}.get(src[j], 0)
        if depth == 0:
            return src[i:j + 1]
    return ""


vm = code(VM.read_text())

# ---- opening the details asks ------------------------------------------------------
sel = vm.find("@Published var selectedHex")
check(sel >= 0, "RadarViewModel has selectedHex")
did = body(vm, sel)
check("askRoute()" in did, "choosing an aircraft asks for its route (selectedHex didSet calls askRoute)")

fn = vm.find("func askRoute()")
check(fn >= 0, "RadarViewModel has askRoute()")
ask = body(vm, fn) if fn >= 0 else ""
check("routeClient.queueLookup(" in ask, "askRoute queues a route lookup")
check("plane(h)" in ask, "askRoute finds the aircraft wherever it came from, the network's view included")
check("airlineIcao" in ask, "askRoute asks only for an airline flight")
check("fromFeed" in ask and "feedRoute" in ask, "askRoute never asks again for a route the radar looked up")
check("planes[h] == nil" in ask, "the radar's own aircraft are left to the feed's own lookup")

# ---- still one at a time ------------------------------------------------------------
calls = vm.count("routeClient.queueLookup(")
check(calls == 2, f"only the radar's feed and the details ask for routes (found {calls} calls)")

print("\n" + ("all passed" if not fails else f"{fails} failed"))
sys.exit(1 if fails else 0)
