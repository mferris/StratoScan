#!/usr/bin/env python3
"""The pinned system packages against the archives radars install them from.

deploy/os-packages.json pins exact builds of Chromium, the kernel and the
Wi-Fi firmware (docs/os-updates.md). An archive keeps only the newest build
of each, so a pin stops being installable the day it is replaced: a new radar
then can't be installed, and the ones in use stay on the old build. This says
which pins that has happened to, and what is offered now.

It reads the package lists a radar's own apt reads (Raspberry Pi OS trixie,
arm64: Raspberry Pi's archive, then Debian's), over HTTPS. Debian's are only
asked when Raspberry Pi's doesn't settle it.

Exit: 0 every pin is offered; 1 at least one is gone; 2 it can't be told,
because an archive that might have it could not be read.

Run: python3 scripts/check-os-pins.py [--commit SHA]
"""
import gzip
import json
import lzma
import pathlib
import subprocess
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
PINS = "deploy/os-packages.json"
TIMEOUT_S = 60
MAX_BYTES = 64 << 20

_DEBIAN = "https://deb.debian.org/debian/dists"
_SECURITY = "https://security.debian.org/debian-security/dists/trixie-security"
INDEXES = (
    "https://archive.raspberrypi.com/debian/dists/trixie/main/binary-arm64/Packages.gz",
    *(f"{base}/{part}/binary-arm64/Packages.xz"
      for base in (f"{_DEBIAN}/trixie", f"{_DEBIAN}/trixie-updates", _SECURITY)
      for part in ("main", "non-free-firmware")),
)


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "StratoScan-release-check/1"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
        if not r.url.startswith("https://"):
            raise ValueError("sent on to an address that is not HTTPS")
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("too big to be a package list")
    return data


def read_index(url, fetch=fetch):
    """{package: {versions}} from one archive's package list."""
    data = fetch(url)
    text = (lzma.decompress(data) if url.endswith(".xz") else gzip.decompress(data)).decode("utf-8", "replace")
    out, name = {}, None
    for line in text.splitlines():
        if line.startswith("Package: "):
            name = line[9:].strip()
        elif line.startswith("Version: ") and name:
            out.setdefault(name, set()).add(line[9:].strip())
        elif not line.strip():
            name = None
    if text.strip() and not out:     # a list may be empty; one that isn't a list may not pass
        raise ValueError("not a package list")
    return out


def check(pins, read=read_index):
    """(gone, unread): the pins no list has, as {name: [versions offered]},
    and the lists that could not be read, as {url: why}."""
    left, offered, unread = dict(pins), {}, {}
    for url in INDEXES:
        if not left:
            break
        try:
            index = read(url)
        except Exception as e:
            unread[url] = str(e) or type(e).__name__
            continue
        for name in list(left):
            versions = index.get(name, set())
            if left[name] in versions:
                del left[name]
            else:
                offered.setdefault(name, []).extend(sorted(versions))
    return {name: offered.get(name, []) for name in left}, unread


def read_pins(commit=None):
    if commit:
        raw = subprocess.run(["git", "-C", str(ROOT), "show", f"{commit}:{PINS}"],
                             capture_output=True, check=True).stdout
    else:
        raw = (ROOT / PINS).read_bytes()
    return json.loads(raw).get("packages", {})


def main(argv):
    pins = read_pins(argv[argv.index("--commit") + 1] if "--commit" in argv else None)
    gone, unread = check(pins)
    if not gone:
        print(f"  system packages: all {len(pins)} pinned builds are still offered")
        return 0
    for url, why in unread.items():
        print(f"  could not read {url}: {why}")
    for name, versions in sorted(gone.items()):
        now = f"offered now: {', '.join(versions)}" if versions else "no build found"
        print(f"  {'UNKNOWN' if unread else 'GONE'}: {name} {pins[name]} ({now})")
    return 2 if unread else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
