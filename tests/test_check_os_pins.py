#!/usr/bin/env python3
"""scripts/check-os-pins.py says which pinned builds an archive has replaced (2026-12-28).

A pin the archives no longer offer stops every new install and leaves radars
in use on the old build. The check must say so, must not say it when an
archive simply couldn't be read, and must read the lists a radar's apt reads.
Nothing here asks the network: the package lists are small ones made up below.

Run: python3 tests/test_check_os_pins.py
"""
import contextlib
import gzip
import importlib.util
import io
import json
import lzma
import pathlib
import sys
import urllib.parse

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("pins", ROOT / "scripts" / "check-os-pins.py")
cp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cp)
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def listing(url, *packages):
    text = "\n".join(f"Package: {n}\nVersion: {v}\nArchitecture: arm64\nDepends: chromium-common (= 1:9)\n" for n, v in packages)
    return (lzma.compress if url.endswith(".xz") else gzip.compress)(text.encode())


PI, *DEBIAN = cp.INDEXES
LISTS = {u: listing(u) for u in DEBIAN}
LISTS[PI] = listing(PI, ("chromium", "1:2+rpt1"), ("linux-image-rpi-v8", "1:6.1"), ("linux-image-rpi-v8", "1:6.2"))
LISTS[DEBIAN[1]] = listing(DEBIAN[1], ("firmware-realtek", "2025-1"), ("chromium", "2~deb"))
asked = []


def serve(lists):
    def fetch(url):
        asked.append(url)
        if url not in lists:
            raise OSError("no answer")
        return lists[url]
    del asked[:]
    return lambda url: cp.read_index(url, fetch)


def run(pins, lists):
    """(exit code, what it prints) for these pins against these lists."""
    real = cp.read_pins, cp.check
    cp.read_pins, cp.check = (lambda commit=None: pins), (lambda p: real[1](p, serve(lists)))
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            return cp.main(["check-os-pins.py"]), out.getvalue()
    finally:
        cp.read_pins, cp.check = real


rc, said = run({"chromium": "1:2+rpt1", "linux-image-rpi-v8": "1:6.1"}, LISTS)
check(rc == 0 and "all 2 pinned builds" in said and asked == [PI],
      "every pin offered, an older one kept beside a newer included: 0, and Debian is not asked")
rc, said = run({"chromium": "1:2+rpt1", "firmware-realtek": "2025-1"}, LISTS)
check(rc == 0, "a pin only Debian offers is offered")
rc, said = run({"chromium": "1:1+rpt1", "linux-image-rpi-v8": "1:6.2"}, LISTS)
check(rc == 1 and "GONE: chromium 1:1+rpt1 (offered now: 1:2+rpt1, 2~deb)" in said and "linux-image" not in said,
      "a replaced build: 1, naming it and what is offered now, and not the pins that are fine")
rc, said = run({"never-heard-of": "1"}, LISTS)
check(rc == 1 and "no build found" in said, "a package no archive has is gone too")
rc, said = run({"chromium": "1:1+rpt1"}, {PI: LISTS[PI]})
check(rc == 2 and "could not read" in said and "UNKNOWN: chromium" in said and "GONE" not in said,
      "with an archive unread, a pin not found is unknown, not gone: 2")
check(run({"chromium": "1:2+rpt1"}, {PI: b"<html>"})[0] == 2 and run({"chromium": "1:2"}, {**LISTS, PI: gzip.compress(b"<html>")})[0] == 2,
      "an answer that is not a package list counts as unread")

check(all(u.startswith("https://") and "/trixie" in u and "binary-arm64" in u for u in cp.INDEXES) and urllib.parse.urlsplit(PI).hostname == "archive.raspberrypi.com",
      "the lists are a radar's own (trixie, arm64), over HTTPS, Raspberry Pi's first")
check(cp.read_pins() == json.loads((ROOT / "deploy" / "os-packages.json").read_text())["packages"], "it reads the pins a release ships")
rel = (ROOT / "scripts" / "release.sh").read_text()
check('scripts/check-os-pins.py" --commit "$SHA"' in rel and "|| guard" in rel.split("check-os-pins.py")[1][:80],
      "release.sh runs it on the commit it builds, as a guard (tests/test_release_signing.py)")

print("pinned package checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
