#!/usr/bin/env python3
"""The flights on record between two airports, for "Search" on the radar's
screen (2026-12-31, #291).

Virtual Radar Server's standing data (CC0, public domain) says which airports
a flight number serves. The relay answers the other way round from it, a route
for a callsign (relay/src/routes.js); this turns it about, once, for a table
the radar looks in itself. So a search by route asks nobody.

    python3 scripts/flight-routes.py standing-data/routes/schema-01

reads its <A>/<AAL>-all.csv files, and the <AFR>-<digit>.csv ones an airline
with more than 10,000 flights is split into (Callsign,Code,Number,AirlineCode,
AirportCodes), and writes deploy/flight-routes.tsv.gz, and the app's copy of it: a line for each pair of
airports a flight goes between without a stop, sorted,

    KATLKRDU<tab>AAL:12,34;DAL:5

the two ICAO codes, then each airline's flight numbers. It is the same file
each time for the same records. A flight with stops is under each of its legs,
as it is when it is added. The records don't say when a flight last flew, so
some no longer do; the screen says so.
"""
import collections
import csv
import gzip
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
TABLE = ROOT / "deploy" / "flight-routes.tsv.gz"
APP = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "FlightRoutes.dataset" / TABLE.name    # the app's copy
AIRPORT = re.compile(r"[A-Z]{4}")
AIRLINE = re.compile(r"[A-Z]{3}")
NUMBER = re.compile(r"\d{1,4}|\d{1,3}[A-Z]|\d{1,2}[A-Z]{2}")    # routes.js's VALID_NUMBER


def legs(row):
    """(airline, number, [(from, to)]) of a row, or None if it is no use."""
    code = row["Code"].strip()
    number = re.sub(r"^0+(?=\d)", "", row["Number"].strip())
    stops = [s.strip() for s in row["AirportCodes"].split("-")]
    if not AIRLINE.fullmatch(code) or not NUMBER.fullmatch(number) or len(stops) < 2 or not all(AIRPORT.fullmatch(s) for s in stops):
        return None
    return code, number, [(a, b) for a, b in zip(stops, stops[1:]) if a != b]


def table(folder):
    pairs = collections.defaultdict(lambda: collections.defaultdict(set))
    for path in sorted(folder.glob("*/*-*.csv")):
        with open(path, encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                code, number, ways = legs(row) or (None, None, [])
                for way in ways:
                    pairs[way][code].add(number)
    order = lambda n: (len(re.match(r"\d*", n).group()), n)
    return "".join("%s%s\t%s\n" % (*way, ";".join("%s:%s" % (c, ",".join(sorted(ns, key=order))) for c, ns in sorted(by.items())))
                   for way, by in sorted(pairs.items()))


def main(argv):
    if len(argv) != 2 or not pathlib.Path(argv[1]).is_dir():
        print("usage: flight-routes.py standing-data/routes/schema-01", file=sys.stderr)
        return 2
    text = table(pathlib.Path(argv[1]))
    if not text:
        print("no routes there", file=sys.stderr)
        return 1
    for path in (TABLE, APP):
        path.write_bytes(gzip.compress(text.encode(), 9, mtime=0))
    print("%d pairs of airports, %d KB" % (text.count("\n"), TABLE.stat().st_size // 1024))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
