#!/usr/bin/env python3
"""
This radar's own list of hidden addresses, from tar1090-db (#151, #152).

An operator can ask the FAA to limit its aircraft's tracking data (LADD), or
fly under a privacy address (PIA). StratoScan leaves such an aircraft alone:
no notable mark, no alert, no watch, no follow. The tar1090 database a radar
was installed with says who they are, but only as of the day of the install;
an aircraft that joined LADD since would be alerted on. This keeps a current
list beside it, and labels.HiddenDb reads it.

The source is tar1090-db's aircraft.csv.gz (github.com/wiedehopf/tar1090-db,
branch "csv"), about 9 MB for about 650,000 aircraft. It has no header; each
line is

    ICAO;registration;type;flags;description;year;owner;

with the address in upper case and the flags as a string of 0 and 1 read by
position: military, interesting, PIA, LADD (labels.parse_flags, the one
parser). The flags originate with ADS-B Exchange; no license is stated for
them, by ADS-B Exchange or by tar1090-db (THIRD_PARTY_NOTICES.md). So the
list is fetched by each radar, never copied into this repository.

Privacy, decided here:
  - only the address of a PIA or LADD row is kept, and only to leave that
    aircraft alone. The registration, the type and the owner are read past
    and never stored, logged or sent anywhere;
  - the file is outside the web root, so nothing serves it;
  - the request carries nothing about this radar but its IP address.

The card: the download is unpacked as it arrives and never written to disk.
A refresh is one write of about half a megabyte and one journal line, weekly.
A fetch that fails or takes over ten minutes, or a source that looks cut
short or reshaped, leaves the previous list in place and backs off;
tar1090-db rewrites its history, so it can't be pinned to a commit and is
checked by size instead.

Refreshed weekly by net-watchdog when online.

  aircraft-flags.py ensure   refresh if missing or older than a week
  aircraft-flags.py build    refresh now
"""
import json
import os
import re
import sys
import time
import urllib.request
import zlib

SOURCE_URL = "https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/aircraft.csv.gz"
# The same path labels.HiddenDb reads (labels.FLAGS_JSON); a test keeps the
# two in step. labels itself is imported only for a refresh, because
# net-watchdog loads this file each time it asks whether one is due.
OUT = os.environ.get("STRATOSCAN_FLAGS_JSON", "/var/lib/stratoscan-flags/hidden.json")
FAILED_STAMP = os.path.join(os.path.dirname(OUT), "last-failure")
REFRESH_EVERY_S = 7 * 86400
RETRY_AFTER_FAILURE_S = 6 * 3600
MAX_BYTES = 20_000_000          # compressed; the file is about 9 MB
MAX_ROWS = 2_000_000            # it has about 650,000
MAX_LINE = 4096                 # a line is about 40 bytes
MAX_UNPACKED = 200_000_000      # unpacked; the file is about 30 MB
# A whole refresh, connecting included. Under the 15 minutes net-watchdog
# allows it, so that a slow download ends here, as a failure that is recorded
# and backed off from, and is not killed and started again two minutes later.
BUILD_LIMIT_S = 600
# A list from a source cut short or reshaped must not replace a good one.
MIN_ROWS = 300_000
MIN_HIDDEN = 20_000
MAX_HIDDEN = 200_000
CHUNK = 65536
USER_AGENT = "StratoScan/1.0 (+https://github.com/mferris/StratoScan; weekly hidden-aircraft refresh)"

HEX_RE = re.compile(r"^[0-9a-f]{6}$")


def log(msg):
    print(f"aircraft-flags: {msg}", flush=True)


def _labels():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import labels
    return labels


def lines_of(stream, deadline=None):
    """The lines of a gzip read from `stream` a piece at a time, as bytes.
    Nothing is kept but the piece in hand. Raises ValueError for a source
    over MAX_BYTES, one that unpacks to over MAX_UNPACKED, a line over
    MAX_LINE, a gzip that is damaged or ends early, or a read still going at
    `deadline` (on time.monotonic's clock)."""
    unpack = zlib.decompressobj(zlib.MAX_WBITS | 16)
    taken, unpacked, tail = 0, 0, b""
    while not unpack.eof:
        if deadline is not None and time.monotonic() > deadline:
            raise ValueError("the download took too long")
        piece = stream.read(CHUNK)
        if not piece:
            raise ValueError("the download ended early")
        taken += len(piece)
        if taken > MAX_BYTES:
            raise ValueError("source larger than expected")
        while piece and not unpack.eof:
            try:
                # At most CHUNK at a time, however much a piece unpacks to.
                text = unpack.decompress(piece, CHUNK)
            except zlib.error as e:
                raise ValueError(f"not a gzip ({e})")
            piece = unpack.unconsumed_tail
            unpacked += len(text)
            if unpacked > MAX_UNPACKED:
                raise ValueError("source unpacks to more than expected")
            if deadline is not None and time.monotonic() > deadline:
                raise ValueError("the download took too long")
            found = (tail + text).split(b"\n")
            tail = found.pop()
            if len(tail) > MAX_LINE or any(len(line) > MAX_LINE for line in found):
                raise ValueError("a line longer than expected")
            yield from found
    if tail:
        yield tail


def collect(lines):
    """Lines of the csv -> (rows, ladd, pia, unread): how many aircraft the
    source held, the two sets of hidden addresses as numbers, and how many
    rows had a flag string that could not be read.

    Only the first four columns are looked at, and only the address is kept."""
    labels = _labels()
    errors_before = labels.flag_parse_errors
    rows, seen = 0, 0
    ladd, pia = set(), set()
    for line in lines:
        seen += 1                       # blank lines too, or a source of nothing else has no end
        if seen > MAX_ROWS:
            raise ValueError("more rows than expected")
        if not line.strip():
            continue
        cols = line.split(b";", 4)
        if len(cols) < 4:
            continue
        try:
            hex_ = cols[0].decode("ascii").strip().lower()
            flag_text = cols[3].decode("ascii").strip()
        except UnicodeDecodeError:
            continue
        if not HEX_RE.match(hex_):
            continue                    # "~" rows and the like are not ICAO addresses
        rows += 1
        flags = labels.parse_flags(flag_text or None)
        if flags & labels.FLAG_LADD:
            ladd.add(int(hex_, 16))
        if flags & labels.FLAG_PIA:
            pia.add(int(hex_, 16))
    return rows, ladd, pia, labels.flag_parse_errors - errors_before


def document(rows, ladd, pia, now=None):
    """The file labels.HiddenDb reads: sorted lower-case six-digit addresses,
    joined with nothing between them."""
    return {
        "v": 1,
        "source": "tar1090-db",
        "built": int(now if now is not None else time.time()),
        "rows": rows,
        "ladd": "".join("%06x" % v for v in sorted(ladd)),
        "pia": "".join("%06x" % v for v in sorted(pia)),
    }


def open_folder(path):
    """Make the folder `path` is in, open to the core feed and the alerts,
    which read the list as their own users. Set each time, not only when it
    is made: a run under a narrow umask may have made it first."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    os.chmod(folder, 0o755)


def write_json(path, doc):
    open_folder(path)
    tmp = path + ".tmp"
    try:
        with open(tmp, "w") as f:
            json.dump(doc, f, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def build():
    deadline = time.monotonic() + BUILD_LIMIT_S
    req = urllib.request.Request(SOURCE_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        rows, ladd, pia, unread = collect(lines_of(r, deadline))
    hidden = len(ladd | pia)
    if rows < MIN_ROWS:
        raise ValueError(f"only {rows} aircraft; keeping the previous list")
    if not MIN_HIDDEN <= hidden <= MAX_HIDDEN:
        raise ValueError(f"{hidden} hidden addresses, outside {MIN_HIDDEN} to {MAX_HIDDEN}; keeping the previous list")
    doc = document(rows, ladd, pia)
    write_json(OUT, doc)
    try:
        os.unlink(FAILED_STAMP)
    except OSError:
        pass
    log(f"{rows} aircraft, {len(ladd)} LADD, {len(pia)} PIA"
        + (f", {unread} flag strings not read" if unread else ""))
    return doc


def needs_refresh(now=None):
    # A date well ahead of the clock (written while the clock was wrong)
    # counts as due, or the list would wait until real time caught up with
    # it. A minute ahead is only the clock being set.
    now = now or time.time()
    try:
        if -60 <= now - os.path.getmtime(OUT) < REFRESH_EVERY_S:
            return False
    except OSError:
        pass
    try:
        if -60 <= now - os.path.getmtime(FAILED_STAMP) < RETRY_AFTER_FAILURE_S:
            return False
    except OSError:
        pass
    return True


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "ensure"
    if cmd == "ensure" and not needs_refresh():
        return 0
    if cmd not in ("ensure", "build"):
        print("usage: aircraft-flags.py ensure|build", file=sys.stderr)
        return 2
    try:
        build()
        return 0
    except Exception as e:
        log(f"refresh failed: {type(e).__name__}: {e}")
        try:
            open_folder(FAILED_STAMP)
            open(FAILED_STAMP, "w").close()
        except OSError:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
