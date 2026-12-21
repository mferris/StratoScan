#!/usr/bin/env python3
"""The kiosk page (index.html, also the public page through the gateway)
reads the unit's core feed and nothing else for aircraft, routes and owners
(roadmap 1.9): no visitor's browser contacts a route service or adsbdb, and
readsb's aircraft.json is not read by the page. The old path was removed
2026-10-08. Since #118 routes come from Virtual Radar Server's standing data,
fetched by the relay alone: adsb.im is gone from the page entirely, and the
page never fetches GitHub or jsDelivr for route files itself."""
import os
import re
import sys

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
page = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
# Comments may still tell the story; code may not do it.
code = "\n".join(l for l in page.splitlines() if not l.lstrip().startswith("//"))

fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


check("'/api/aircraft'" in code, "the page polls the core feed")
for needle in ("adsb.im/api", "api.adsbdb.com", "/tar1090/data/aircraft.json", "core=0",
               "USE_CORE_FEED", "coreActive(", "ROUTE_API_URL", "fetchFrom(", "routeQueue", "queueRouteLookup("):
    check(needle not in code, "no %s in code" % needle)
check(not re.search(r"https?://[a-z0-9.-]*adsb\.im", code), "no adsb.im address in code")
check(not re.search(r"https?://[a-z0-9.-]*adsbdb", code), "no adsbdb address in code")
check("adsb.im" not in page, "adsb.im is not named anywhere in the page, comments included (#118)")
check(not re.search(r"raw\.githubusercontent|cdn\.jsdelivr|standing-data", code),
      "the page never fetches VRS standing data itself: only the relay does")
# Release 2026.10.08.2 captured the pointer on the stage for pan and zoom, and
# every control inside the stage that listens for its own pointerup (the gear,
# the rewind button, the panels) stopped answering on the panel.
check("setPointerCapture(" not in code, "the stage never captures the pointer (the gear's tap must reach the gear)")
# planespotters.net's terms (2026-10-09): a browser asks their API itself; the kiosk,
# through the unit, shows a QR code of the photo's page beside the credit.
check("https://api.planespotters.net/pub/photos/hex/" in code, "a browser asks planespotters' API directly")
check("dp-photo-qr" in code and "SCAN FOR THE PHOTO" in code, "the kiosk shows a QR code of the photo's page")
# Type photos (#216) come from the table the page carries, by type code: the
# kiosk and browsers at home load the picture through the unit, which fetches
# it from Wikimedia once; only the public page, which cannot reach /photo,
# loads it from Wikimedia itself. Nothing searches Wikipedia any more.
check("const viaUnit = !networkPublic;" in code and "`/photo/type?code=${code}`" in code
      and "viaUnit ? `/photo/type?code=${code}` : tp.thumb" in code,
      "a type photo comes through the unit, except on the public page")
check("/photo/type?q=" not in code and "wikipedia.org/w" not in code and "api/rest_v1" not in code,
      "the page never searches Wikipedia for a type's picture")
check("/photo/type-qr?code=" in code, "the kiosk shows a QR code of a type photo's Commons page too")
check("Mictronics aircraft database via tar1090-db, ODC-By 1.0" in page, "the aircraft database is credited with its license")
# The LADD and PIA flags (#151) come from somewhere else, and say so where the
# database is credited: on the statistics screen.
check("Aircraft types and registrations: Mictronics aircraft database via tar1090-db, ODC-By 1.0. "
      "Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db; no licence stated.</div>" in page,
      "the privacy flags are credited beside it, with no licence claimed")

print("kiosk core-only checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
