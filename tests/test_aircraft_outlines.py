#!/usr/bin/env python3
"""The drawn outlines and the rule that picks one (#216).

When there is no photo of an aircraft or of its type, the radar's screen and
the app draw an outline of its kind instead. shared/aircraft-outlines.json
holds one outline per kind: a label that says what it is, and one filled
SVG path on a 64 x 64 box, nose up, seen from above (the balloon from the
side). The paths use only absolute M, L, Q, C and Z, so the app can read
them with a few lines of Swift, and every number stays inside the box. They
are the project's own drawing (MIT); nothing is copied from tar1090's
markers (GPL) or from icon sets. Overlapping parts of one path go the same
way round, so they fill with the usual nonzero rule (SVG, canvas and
SwiftUI all default to it); the drone's rings are holes drawn the other way.

tests/fixtures/aircraft-kinds.json holds the rule as cases, one or more for
each row below. The page and the app each carry their own copy of the rule
and are held to these cases. The rows are tried in order; the first that
matches wins. desc is the ICAO Doc 8643 description (L2J: land, two
engines, jet), wtc the wake class (L, M, H, J), category the ADS-B emitter
category (A1..A7, B1..B7, C*):

     1  category A6, or military with desc L?J, wtc not H or J, and category
        not A3, A4 or A5                                    military_jet
     2  desc starts H, G or T (T is a tiltrotor), or category A7  helicopter
     3  desc B0-, or category B2                                  balloon
     4  desc D0-, or category B6                                  drone
     5  type code GLID, or category B1                            glider
     6  desc L0- (an ultralight), or category B4                  single_piston
     7  a jet (desc ends J), wtc H or J                           airliner_wide
     8  a jet, wtc L                                              business_jet
     9  a jet, wtc M, category A1 or A2                           business_jet
    10  a jet, wtc M, category A3 or A4                           airliner_narrow
    11  any other jet: with no wake class the category settles it
        (A5 wide, A3 or A4 narrow); otherwise                     business_jet
    12  desc ends T (turboprop or turboshaft)                     turboprop
    13  desc ends P or E, two or more engines (or C)              twin_piston
    14  desc ends P or E, one engine                              single_piston
    15  no desc, category A5                                      airliner_wide
    16  no desc, category A3 or A4                                airliner_narrow
    17  no desc, category A2                                      business_jet
    18  no desc, category A1                                      single_piston
    19  anything else (V0-, P0-, -0-, B3, B7, A0, C*, nothing)    unknown

The last check runs scripts/aircraft-art.py --check for the app's copy.

kind() below is this file's own copy of the rule, so the cases are checked
against something; it is not shipped anywhere.

Run: python3 tests/test_aircraft_outlines.py
"""
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
OUTLINES = ROOT / "shared/aircraft-outlines.json"
CASES = ROOT / "tests/fixtures/aircraft-kinds.json"
KINDS = ["single_piston", "twin_piston", "turboprop", "business_jet", "airliner_narrow",
         "airliner_wide", "military_jet", "helicopter", "glider", "balloon", "drone", "unknown"]
# How many numbers follow each command.
ARGS = {"M": 2, "L": 2, "Q": 4, "C": 6, "Z": 0}
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def kind(desc=None, wtc=None, category=None, typeCode=None, military=False):
    """Which outline an aircraft gets: the rule in the docstring, row by row."""
    d = desc if isinstance(desc, str) and len(desc) == 3 else None
    cat = category or None
    engine = d[2] if d else None
    if cat == "A6" or (military and d and d[0] == "L" and engine == "J"
                       and wtc not in ("H", "J") and cat not in ("A3", "A4", "A5")):
        return "military_jet"
    if (d and d[0] in "HGT") or cat == "A7":
        return "helicopter"
    if d == "B0-" or cat == "B2":
        return "balloon"
    if d == "D0-" or cat == "B6":
        return "drone"
    if typeCode == "GLID" or cat == "B1":
        return "glider"
    if d == "L0-" or cat == "B4":
        return "single_piston"
    if engine == "J":
        if wtc in ("H", "J"):
            return "airliner_wide"
        if wtc == "L":
            return "business_jet"
        if wtc == "M":
            return "airliner_narrow" if cat in ("A3", "A4") else "business_jet"
        if cat == "A5":
            return "airliner_wide"
        return "airliner_narrow" if cat in ("A3", "A4") else "business_jet"
    if engine == "T":
        return "turboprop"
    if engine in ("P", "E"):
        return "single_piston" if d[1] in "01" else "twin_piston"
    if d is None:
        return {"A5": "airliner_wide", "A3": "airliner_narrow", "A4": "airliner_narrow",
                "A2": "business_jet", "A1": "single_piston"}.get(cat, "unknown")
    return "unknown"


def tokens(path):
    """The path as (command, [numbers]) pairs, or None if it has anything else."""
    if re.search(r"[^MLQCZ0-9 .\-]", path):
        return None
    out = []
    for part in re.findall(r"[MLQCZ][^MLQCZ]*", path):
        nums = part[1:].split()
        try:
            out.append((part[0], [float(x) for x in nums]))
        except ValueError:
            return None
    return out


try:
    OUT = json.loads(OUTLINES.read_text(encoding="utf-8"))
    CASE_LIST = json.loads(CASES.read_text(encoding="utf-8"))
except (OSError, ValueError) as e:
    print("FAIL cannot read the outlines or the cases: %s" % e)
    sys.exit(1)

# --- the outlines ---
check(list(OUT) == KINDS, "aircraft-outlines.json has every kind, in order, and no other: %s" % list(OUT))
for k in KINDS:
    o = OUT.get(k, {})
    check(isinstance(o, dict) and set(o) == {"label", "path"}, "%s has a label and a path, nothing else" % k)
    label = o.get("label")
    check(isinstance(label, str) and label.strip() and label[0].isupper() and "_" not in label,
          "%s's label reads as words: %r" % (k, label))
    path = o.get("path", "")
    toks = tokens(path) if isinstance(path, str) else None
    check(toks is not None and toks and path.lstrip().startswith("M"),
          "%s's path starts with M and uses only absolute M L Q C Z (no arcs, no relative commands)" % k)
    if not toks:
        continue
    counts = all(len(n) == ARGS[c] for c, n in toks)
    check(counts, "%s: each command has the right count of numbers" % k)
    nums = [x for _, n in toks for x in n]
    check(all(0 <= x <= 64 for x in nums), "%s: every number is inside 0..64 (low %s, high %s)"
          % (k, min(nums), max(nums)))
    closed = [c for c, _ in toks].count("Z") == [c for c, _ in toks].count("M") and toks[-1][0] == "Z"
    check(closed, "%s: every part is closed (one Z for each M)" % k)
    check(len(path) < 2000, "%s: the path is small enough to inline (%d characters)" % (k, len(path)))
labels = [OUT[k]["label"] for k in KINDS if k in OUT]
check(len(set(labels)) == len(labels), "no two kinds share a label")

# --- the rule ---
check(isinstance(CASE_LIST, list) and CASE_LIST, "aircraft-kinds.json is a list of cases")
FIELDS = {"desc", "wtc", "category", "typeCode", "military"}
shape = all(isinstance(c, dict) and set(c["in"]) == FIELDS and c.get("kind") in KINDS for c in CASE_LIST)
check(shape, "every case gives desc, wtc, category, typeCode and military, and a known kind")
for c in CASE_LIST:
    got = kind(**c["in"])
    check(got == c["kind"], "row %s: %s -> %s%s" % (c.get("row"), json.dumps(c["in"]), c["kind"],
                                                   "" if got == c["kind"] else " (the rule says %s)" % got))
check(sorted({c["kind"] for c in CASE_LIST}) == sorted(KINDS),
      "the cases reach every kind: missing %s" % sorted(set(KINDS) - {c["kind"] for c in CASE_LIST}))
check(sorted({c.get("row") for c in CASE_LIST}) == list(range(1, 20)),
      "the cases cover every row, 1 to 19: missing %s" % sorted(set(range(1, 20)) - {c.get("row") for c in CASE_LIST}))


def only(field):
    others = FIELDS - {field, "military"}
    return [c for c in CASE_LIST if c["in"][field] and not any(c["in"][o] for o in others)]


check(len(only("category")) >= 5, "there are cases that know only the ADS-B category (the app with no radar)")
check(len(only("typeCode")) >= 2, "there are cases that know only the type code")
check(any(not any(c["in"][f] for f in FIELDS) for c in CASE_LIST), "there is a case that knows nothing")
check(any(c["in"]["desc"] == "T2T" and c["kind"] == "helicopter" for c in CASE_LIST),
      "a tiltrotor (desc T2T) is drawn as a helicopter")
check(not any(c["in"]["desc"] and c["in"]["desc"][0] == "R" for c in CASE_LIST),
      "no case uses an R description: Doc 8643 descriptions start L, S, A, G, H or T")
check(all(kind(**dict(c["in"], category=None, military=False)) == "helicopter"
          for c in CASE_LIST if c["in"]["desc"] and c["in"]["desc"][0] == "T"),
      "a tiltrotor never reaches the turboprop row by its engine letter")

# --- the app's copy ---
ran = subprocess.run([sys.executable, str(ROOT / "scripts/aircraft-art.py"), "--check", "--only", "app"],
                     capture_output=True, text=True)
check(ran.returncode == 0, "the app's AircraftArt.dataset is current with shared/ (%s)" % ran.stdout.strip().splitlines()[-1:])

print("aircraft outline checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
