#!/usr/bin/env python3
"""The runway table the radar and the app draw, from OurAirports (2026-12-29).

OurAirports' runways.csv (https://ourairports.com/data/, public domain) has a
line for every landing surface in the world. This keeps the open runways whose
two ends it places, a line a runway:

    airport, ends (05L/23R), lat, lon of the first end, lat, lon of the other

separated by tabs and sorted, so a new table shows as a readable diff.
Positions are to a ten-thousandth of a degree, about 10 m. Left out: closed
runways, helipads, water, a runway with either end unplaced, and one whose
ends are nowhere near its stated length apart, which is a slip in the table.

It is written twice, the same file: deploy/runways.tsv for the radar, which
hands out the ones round it at /api/runways, and the app's own copy. So
nothing asks a server for them (OpenStreetMap's Overpass, before this).

    python3 scripts/runways.py runways.csv     # writes both, from a downloaded copy
    python3 scripts/runways.py --check         # says whether the two are the same

tests/test_runways.py fails when the two differ.
"""
import csv
import math
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RADAR = ROOT / "deploy" / "runways.tsv"
DATASET = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "Runways.dataset"
APP = DATASET / "runways.tsv"
HEAD = ("# OurAirports runways (https://ourairports.com/data/) - public domain. "
        "Written by scripts/runways.py; don't edit.\n")
ENDS = ("le_latitude_deg", "le_longitude_deg", "he_latitude_deg", "he_longitude_deg")


def feet_apart(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    h = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(h))) * 6076.12


def line(row):
    """The table's line for a row of the CSV, or None if it is left out."""
    if row["closed"] == "1" or row["surface"].strip().upper().startswith("WATER"):
        return None
    if row["le_ident"].upper().startswith("H"):
        return None                     # a helipad: H1, H2
    try:
        at = [float(row[k]) for k in ENDS]
    except ValueError:
        return None
    if not all(math.isfinite(v) for v in at) or max(abs(at[0]), abs(at[2])) > 90 or max(abs(at[1]), abs(at[3])) > 180:
        return None
    apart = feet_apart(*at)
    try:
        length = float(row["length_ft"])
    except ValueError:
        length = 0
    if not 300 <= apart <= 25000 or (length and not 0.7 < apart / length < 1.4):
        return None
    names = [" ".join(row[k].split()) for k in ("airport_ident", "le_ident", "he_ident")]
    return "\t".join([names[0], "/".join(n for n in names[1:] if n)] + ["%.4f" % v for v in at])


def table(path):
    with open(path, encoding="utf-8", newline="") as f:
        return HEAD + "".join(l + "\n" for l in sorted({l for l in map(line, csv.DictReader(f)) if l}))


def main(argv):
    if argv[1:] == ["--check"]:
        same = RADAR.read_bytes() == APP.read_bytes()
        print("the radar's and the app's runways are the same" if same else "the app's runways differ from the radar's")
        return 0 if same else 1
    if len(argv) != 2 or argv[1].startswith("-"):
        print("usage: runways.py runways.csv | --check", file=sys.stderr)
        return 2
    text = table(argv[1])
    DATASET.mkdir(parents=True, exist_ok=True)
    for path in (RADAR, APP):
        path.write_text(text, encoding="utf-8")
    (DATASET / "Contents.json").write_text(
        (DATASET.parent / "Airports.dataset" / "Contents.json").read_text(encoding="utf-8").replace("airports.tsv", "runways.tsv"),
        encoding="utf-8")
    print("%d runways, %d KB" % (text.count("\n") - 1, len(text.encode()) // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
