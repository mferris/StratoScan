#!/usr/bin/env python3
"""
Checks for deploy/aircraft-flags.py (tar1090-db -> a radar's own list of
hidden addresses, #151).

The list says whose operators asked not to be tracked (FAA LADD and PIA), so
that the radar leaves them alone. What matters here: the file is exactly what
labels.HiddenDb reads; nothing but addresses reaches it; and a download that
fails, is cut short or has changed shape never replaces a good list.

The source is built here, in memory, in upstream's layout: no header, and
    ICAO;registration;type;flags;description;year;owner;
Every address is a placeholder (a0f0xx, as in tests/fixtures), and no row
marked LADD or PIA carries a registration.

Run: python3 tests/test_aircraft_flags.py
"""
import builtins
import contextlib
import gzip
import importlib.util
import io
import json
import os
import pathlib
import stat
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
failures, checks = [], 0


def check(label, cond):
    global checks
    checks += 1
    if not cond:
        failures.append(label)


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


tmp = tempfile.mkdtemp()
state = os.path.join(tmp, "flags")                  # not made yet: the program makes it
os.environ["STRATOSCAN_FLAGS_JSON"] = os.path.join(state, "hidden.json")
sys.path.insert(0, str(D))
import labels  # noqa: E402
af = load("af", D / "aircraft-flags.py")
src_text = (D / "aircraft-flags.py").read_text()

check("its output is the file labels.HiddenDb reads", af.OUT == labels.FLAGS_JSON)
check("which on a radar is /var/lib/stratoscan-flags/hidden.json, outside the web root",
      '"/var/lib/stratoscan-flags/hidden.json"' in src_text and "/var/www" not in src_text)
check("the source is tar1090-db's csv, over HTTPS",
      af.SOURCE_URL == "https://raw.githubusercontent.com/wiedehopf/tar1090-db/csv/aircraft.csv.gz")
check("the limits are the designed ones",
      (af.REFRESH_EVERY_S, af.RETRY_AFTER_FAILURE_S, af.MAX_BYTES, af.MAX_ROWS) == (7 * 86400, 6 * 3600, 20_000_000, 2_000_000)
      and (af.MIN_ROWS, af.MIN_HIDDEN, af.MAX_HIDDEN) == (300_000, 20_000, 200_000))
check("a refresh has its own time limit, under the 15 minutes net-watchdog allows it",
      0 < af.BUILD_LIMIT_S + 60 < 15 * 60 and af.MAX_UNPACKED == 200_000_000)
DEFAULTS = {k: getattr(af, k) for k in ("MAX_BYTES", "MAX_ROWS", "MAX_LINE", "MAX_UNPACKED", "BUILD_LIMIT_S",
                                        "MIN_ROWS", "MIN_HIDDEN", "MAX_HIDDEN", "CHUNK")}

OWNER = "EXAMPLE AVIATION HOLDINGS"
ROWS = [
    # ordinary aircraft: no flags, or only military / interesting
    "A00001;N12345;C172;00;CESSNA 172 Skyhawk;1999;%s;" % OWNER,
    "A0F000;N12345;B738;00;BOEING 737-800;2010;%s;" % OWNER,
    "A0F004;;;10;;;%s;" % OWNER,
    "AE0001;;C17;10;BOEING C-17A Globemaster 3;;%s;" % OWNER,
    "A0F0A3;N12345;GLF6;01;GULFSTREAM G650;2015;%s;" % OWNER,
    "A0F0FF;;;;;;;",                                # no flag string at all
    # LADD (fourth character), out of order and once in lower case
    "A0F003;;GLF5;0001;GULFSTREAM G550;2008;%s;" % OWNER,
    "A0F001;;C56X;0001;CESSNA 560XL Citation Excel;2004;%s;" % OWNER,
    "a0f002;;PC12;0101;PILATUS PC-12;2012;%s;" % OWNER,
    # PIA (third character)
    "A0F0A2;;;001;;;%s;" % OWNER,
    "A0F0A1;;CL60;0010;CANADAIR Challenger 600;2001;%s;" % OWNER,
    # both
    "A0F010;;FA7X;0011;DASSAULT Falcon 7X;2011;%s;" % OWNER,
    # an address listed twice is kept once
    "A0F001;;C56X;0001;CESSNA 560XL Citation Excel;2004;%s;" % OWNER,
]
# Rows that must not be read as hidden, each for its own reason.
ODD_ROWS = [
    "~A0F0C1;;;0001;;;%s;" % OWNER,                 # not an ICAO address
    "A0F0C;;;0001;;;%s;" % OWNER,                   # five digits
    "A0F0CG1;;;0001;;;%s;" % OWNER,
    "A0F0C2;;;0x01;;;%s;" % OWNER,                  # a flag string that is not 0s and 1s
    "A0F0C3;;;00011;;;%s;" % OWNER,                 # one too long
    "A0F0C4;;;yes;;;%s;" % OWNER,
    "A0F0C5",                                       # no columns
    "A0F0C6;;",
    "",
]


def source(rows, name="aircraft.csv.gz", trailing_newline=True):
    """Write rows as upstream does and point the program at the file."""
    path = os.path.join(tmp, name)
    raw = ("\n".join(rows) + ("\n" if trailing_newline else "")).encode()
    with open(path, "wb") as f:
        f.write(gzip.compress(raw))
    af.SOURCE_URL = "file://" + path
    return path


def limits(**kw):
    for k, v in DEFAULTS.items():
        setattr(af, k, kw.get(k, v))


def run(cmd="build"):
    """(exit code, what it printed)."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = af.main(["aircraft-flags.py", cmd])
    return code, out.getvalue()


SMALL = dict(MIN_ROWS=5, MIN_HIDDEN=1, MAX_HIDDEN=100)


@contextlib.contextmanager
def watched():
    """What a run does to the card: every path opened for writing, each
    fsync and each rename, in order."""
    did = []
    real_open, real_os_open, real_fsync, real_replace = builtins.open, os.open, os.fsync, os.replace

    def open_(file, mode="r", *a, **k):
        if set(mode) & set("wax+"):
            did.append(("write", os.fspath(file)))
        return real_open(file, mode, *a, **k)

    def os_open(path, flags, *a, **k):
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            did.append(("write", os.fspath(path)))
        return real_os_open(path, flags, *a, **k)

    def fsync(fd):
        did.append(("fsync", None))
        return real_fsync(fd)

    def replace(a, b, **k):
        did.append(("replace", (a, b)))
        return real_replace(a, b, **k)

    builtins.open, os.open, os.fsync, os.replace = open_, os_open, fsync, replace
    try:
        yield did
    finally:
        builtins.open, os.open, os.fsync, os.replace = real_open, real_os_open, real_fsync, real_replace


# ---- a good source ---------------------------------------------------------------
# Under a narrow umask, as a hand run by root may have: the modes below are
# then the program's doing, not the shell's.
source(ROWS + ODD_ROWS)
limits(**SMALL)
umask_before = os.umask(0o077)
with watched() as did:
    code, said = run()
os.umask(umask_before)
check("a good source builds the list", code == 0 and os.path.isfile(af.OUT))
with open(af.OUT, "rb") as f:
    good_bytes = f.read()
doc = json.loads(good_bytes)
fixture = json.loads((ROOT / "tests" / "fixtures" / "hidden-sample.json").read_text())
cases = json.loads((ROOT / "tests" / "fixtures" / "notable-cases.json").read_text())["hiddenSample"]["expect"]
check("with the fixture's keys and no others", sorted(doc) == sorted(fixture))
check("and the fixture's addresses, sorted, lower-case, each once",
      doc["ladd"] == fixture["ladd"] and doc["pia"] == fixture["pia"])
check("v, source and a build time", doc["v"] == 1 and doc["source"] == "tar1090-db"
      and isinstance(doc["built"], int) and abs(doc["built"] - time.time()) < 120)
check("rows counts the aircraft the source held (ICAO addresses only)",
      doc["rows"] == len(ROWS) + 3)                 # the three odd rows with a real address
check("compact, on one line", b"\n" not in good_bytes and b", " not in good_bytes and b": " not in good_bytes)

hidden = labels.HiddenDb(af.OUT)
check("labels.HiddenDb loads it", hidden.loaded)
for hex_, want in cases.items():
    check(f"{hex_} reads {want} through labels.HiddenDb", hidden.get(hex_) == want)
for hex_ in ("a0f0c1", "a0f0c2", "a0f0c3", "a0f0c4", "a0f0c5", "a0f0c6", "0a0f0c"):
    check(f"{hex_} (an odd row) is not hidden", hidden.get(hex_) == 0)

check("the owner column never reaches the file", OWNER.encode() not in good_bytes
      and b"EXAMPLE" not in good_bytes.upper() and b"HOLDINGS" not in good_bytes.upper())
check("nor a registration, a type or a description",
      not any(w in good_bytes.upper() for w in (b"N12345", b"GLF", b"CESSNA", b"GULFSTREAM", b"C56X", b"PC12")))
check("the two lists are nothing but six-digit addresses",
      all(len(doc[k]) % 6 == 0 and not doc[k].strip("0123456789abcdef") for k in ("ladd", "pia")))
check("the file is world-readable and no more (0644)", stat.S_IMODE(os.stat(af.OUT).st_mode) == 0o644)
check("its folder was made, readable by the services (0755)", stat.S_IMODE(os.stat(state).st_mode) == 0o755)
check("nothing else is left on the card: no download, no temporary file",
      os.listdir(state) == ["hidden.json"])
check("the one file it opened for writing, anywhere, was the list's own temporary file",
      [what for kind, what in did if kind == "write"] == [af.OUT + ".tmp"])
check("which was synced to the card before it took the list's name",
      [kind for kind, _ in did] == ["write", "fsync", "replace"] and did[-1][1] == (af.OUT + ".tmp", af.OUT))
lines = [l for l in said.splitlines() if l]
check("one journal line", len(lines) == 1 and lines[0].startswith("aircraft-flags: "))
check("that counts and names no aircraft or owner",
      "4 LADD" in said and "3 PIA" in said and "a0f0" not in said.lower() and OWNER not in said)
check("and says how many flag strings it could not read", "3 flag strings not read" in said)
check("the row with no flag string is not one of them", labels.parse_flags(None) == 0)

# The same answer however the download is cut into pieces, and with no last newline.
for chunk in (1, 7, 64):
    source(ROWS + ODD_ROWS, trailing_newline=chunk != 7)
    limits(CHUNK=chunk, **SMALL)
    code, _ = run()
    with open(af.OUT) as f:
        again = json.load(f)
    check(f"read {chunk} byte(s) at a time: the same list",
          code == 0 and again["ladd"] == doc["ladd"] and again["pia"] == doc["pia"] and again["rows"] == doc["rows"])
check("one parser: it uses labels.parse_flags", "labels.parse_flags(" in src_text and "def parse_flags" not in src_text)
check("the download is unpacked as it arrives (the source's text; what it writes is watched above)",
      "zlib.decompressobj" in src_text and '"wb"' not in src_text and "gzip.open" not in src_text)

# ---- flag_source -----------------------------------------------------------------
class Installed:
    dir = "/usr/local/share/tar1090/html/db-example"


class NotInstalled:
    dir = None


check('a radar with only the weekly list reports "weekly"',
      labels.flag_source(NotInstalled(), labels.HiddenDb(af.OUT)) == "weekly"
      and labels.flag_source(None, labels.HiddenDb(af.OUT)) == "weekly")
check('with the installed database too, "both"', labels.flag_source(Installed(), labels.HiddenDb(af.OUT)) == "both")
check('before the first refresh, "installed" or "none"',
      labels.flag_source(Installed(), labels.HiddenDb(os.path.join(tmp, "none.json"))) == "installed"
      and labels.flag_source(NotInstalled(), labels.HiddenDb(os.path.join(tmp, "none.json"))) == "none")
check("the list hides an aircraft the installed database does not",
      labels.hidden_flags("a0f001", None, {"flags": 0}, labels.HiddenDb(af.OUT)) == 8
      and labels.hidden_flags("a0f010", None, None, labels.HiddenDb(af.OUT)) == 12
      and labels.hidden_flags("a0f000", None, None, labels.HiddenDb(af.OUT)) == 0)

# ---- what must not replace a good list ----------------------------------------------
# Start each from the same good file, a week and a bit old.
source(ROWS + ODD_ROWS)
limits(**SMALL)
run()
with open(af.OUT, "rb") as f:
    good_bytes = f.read()
old = time.time() - af.REFRESH_EVERY_S - 60
os.utime(af.OUT, (old, old))
good_mtime = os.path.getmtime(af.OUT)


def refused(what, cmd="build"):
    """Run with the stamp cleared; the old list must stand, untouched."""
    with contextlib.suppress(OSError):
        os.unlink(af.FAILED_STAMP)
    code, said = run(cmd)
    with open(af.OUT, "rb") as f:
        same = f.read() == good_bytes
    lines = [l for l in said.splitlines() if l]
    check(f"{what}: refused", code == 1)
    check(f"{what}: the old list is left byte for byte, its date too",
          same and os.path.getmtime(af.OUT) == good_mtime)
    check(f"{what}: nothing half-written is left", sorted(os.listdir(state)) == ["hidden.json", "last-failure"])
    check(f"{what}: one journal line, and a failure recorded for back-off",
          len(lines) == 1 and lines[0].startswith("aircraft-flags: refresh failed: ") and os.path.exists(af.FAILED_STAMP))
    return said


source(ROWS)
limits()                                             # the real thresholds
said = refused("a tiny source against the real thresholds")
check("it says why", "only %d aircraft" % len(ROWS) in said)
limits(MIN_ROWS=len(ROWS) + 1, MIN_HIDDEN=1, MAX_HIDDEN=100)
refused("fewer aircraft than the least expected")
limits(MIN_ROWS=5, MIN_HIDDEN=7, MAX_HIDDEN=100)
said = refused("fewer hidden addresses than the least expected (6 of 7)")
check("counting an address in both lists once", "6 hidden addresses" in said)
limits(MIN_ROWS=5, MIN_HIDDEN=1, MAX_HIDDEN=5)
refused("more hidden addresses than the most expected (a source that flags everyone)")
limits(MIN_ROWS=5, MIN_HIDDEN=6, MAX_HIDDEN=6)
check("exactly at both thresholds is accepted", run()[0] == 0)
with open(af.OUT, "wb") as f:                        # put the old list back as it was
    f.write(good_bytes)
os.utime(af.OUT, (old, old))
good_mtime = os.path.getmtime(af.OUT)

# A flag column that moved: nobody reads as hidden, so the list is refused.
source([r.replace(";", ";;", 1) for r in ROWS])
limits(**SMALL)
refused("a source whose columns moved")

source(ROWS)
limits(MAX_ROWS=len(ROWS) - 1, **SMALL)
said = refused("more rows than the cap")
check("it says so", "more rows than expected" in said)
limits(MAX_BYTES=40, **SMALL)
said = refused("a download over the size cap")
check("it says so", "larger than expected" in said)
source(ROWS + ["A0F0D1;;;0001;" + "x" * 5000 + ";;;"])
limits(**SMALL)
refused("a line far longer than any real one")

# A source of nothing but blank lines: small to download, endless to read.
source([""] * 5000)
limits(MAX_ROWS=1000, **SMALL)
said = refused("a source of blank lines past the row cap")
check("it says so", "more rows than expected" in said)
source(ROWS * 40)
limits(MAX_UNPACKED=2000, **SMALL)
said = refused("a small download that unpacks to far more than the real file")
check("it says so", "unpacks to more than expected" in said)


class Dripping:
    """A download that never fails and never finishes in time."""
    def __init__(self, data):
        self.data = io.BytesIO(data)

    def read(self, n):
        time.sleep(0.05)
        return self.data.read(8)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


whole = source(ROWS)
with open(whole, "rb") as f:
    packed = f.read()
real_urlopen = af.urllib.request.urlopen
asked = []
af.urllib.request.urlopen = lambda req, timeout=None: (asked.append(timeout), Dripping(packed))[1]
limits(BUILD_LIMIT_S=0.2, **SMALL)
started = time.time()
said = refused("a download too slow to finish inside the time limit")
check("it says so, and stops at the limit", "took too long" in said and time.time() - started < 5)
check("each read of the download has its own limit as well", asked == [60])
limits(**SMALL)
check("the same download inside the limit is accepted", run()[0] == 0)
af.urllib.request.urlopen = real_urlopen
with open(af.OUT, "wb") as f:                        # put the old list back as it was
    f.write(good_bytes)
os.utime(af.OUT, (old, old))
good_mtime = os.path.getmtime(af.OUT)

with open(whole, "rb") as f:
    packed = f.read()
for name, data in (("a gzip cut short", packed[:len(packed) // 2]),
                   ("a gzip missing its last bytes", packed[:-4]),
                   ("a gzip damaged in the middle", packed[:20] + bytes(b ^ 0xFF for b in packed[20:40]) + packed[40:]),
                   ("a page that is not a gzip", b"<html>Not Found</html>\n" * 20),
                   ("an empty answer", b"")):
    with open(os.path.join(tmp, "bad.gz"), "wb") as f:
        f.write(data)
    af.SOURCE_URL = "file://" + os.path.join(tmp, "bad.gz")
    refused(name)
af.SOURCE_URL = "file://" + os.path.join(tmp, "nothing-here.gz")
refused("a download that fails")
refused("a download that fails, asked by 'ensure'", cmd="ensure")

# ---- refresh timing ------------------------------------------------------------------
now = time.time()
os.utime(af.OUT, (now, now))
os.unlink(af.FAILED_STAMP)
check("a fresh list is left alone", af.needs_refresh(now) is False)
source(ROWS)
limits(**SMALL)
before = os.stat(af.OUT).st_mtime_ns
code, said = run("ensure")
check("'ensure' on a fresh list does nothing and says nothing",
      code == 0 and said == "" and os.stat(af.OUT).st_mtime_ns == before)
os.utime(af.OUT, (old, old))
open(af.FAILED_STAMP, "w").close()
os.utime(af.FAILED_STAMP, (now, now))
check("a recent failure backs off even when the list is stale", af.needs_refresh(now) is False)
code, said = run("ensure")
check("so 'ensure' waits", code == 0 and said == "" and os.path.getmtime(af.OUT) == old)
late = now - af.RETRY_AFTER_FAILURE_S - 10
os.utime(af.FAILED_STAMP, (late, late))
check("six hours after a failure it tries again", af.needs_refresh(now) is True)
code, said = run("ensure")
check("a stale list is refreshed, and its date is the refresh's",
      code == 0 and now - os.path.getmtime(af.OUT) < 120 and af.needs_refresh() is False)
check("a good refresh clears the recorded failure", not os.path.exists(af.FAILED_STAMP))
# A date ahead of the clock, from a refresh or a failure while the clock was wrong.
ahead = now + 400 * 86400
os.utime(af.OUT, (ahead, ahead))
check("a list dated in the future is due", af.needs_refresh(now) is True)
os.utime(af.OUT, (old, old))
open(af.FAILED_STAMP, "w").close()
os.utime(af.FAILED_STAMP, (ahead, ahead))
check("a failure dated in the future does not hold a stale list back", af.needs_refresh(now) is True)
os.utime(af.FAILED_STAMP, (now + 5, now + 5))
check("a few seconds ahead is the clock being set, and still backs off", af.needs_refresh(now) is False)
os.unlink(af.FAILED_STAMP)
os.unlink(af.OUT)
check("a missing list is due", af.needs_refresh(now) is True)

# A first run that fails under a narrow umask makes the folder; a later good
# one must still leave it open to the services.
os.rmdir(state)
umask_before = os.umask(0o077)
af.SOURCE_URL = "file://" + os.path.join(tmp, "nothing-here.gz")
code, _ = run()
check("a first run that fails makes the folder for its failure record, open to the services",
      code == 1 and os.listdir(state) == ["last-failure"] and stat.S_IMODE(os.stat(state).st_mode) == 0o755)
os.chmod(state, 0o700)                               # as an earlier version left it
source(ROWS)
limits(**SMALL)
code, _ = run()
os.umask(umask_before)
check("and a later good refresh opens a folder that was made closed",
      code == 0 and stat.S_IMODE(os.stat(state).st_mode) == 0o755
      and stat.S_IMODE(os.stat(af.OUT).st_mode) == 0o644)
os.unlink(af.OUT)
check("an unknown command changes nothing", af.main(["aircraft-flags.py", "erase"]) == 2 and not os.path.exists(af.OUT))

# ---- how it reaches a radar and is run there -------------------------------------------
ota = load("ota_flags", D / "ota.py")
check("an update may deliver it", "aircraft-flags.py" in ota.DEPLOY_ALLOWED and "labels.py" in ota.DEPLOY_ALLOWED)
check("and restarts nothing for it (net-watchdog runs it fresh)", "aircraft-flags.py" not in ota.SERVICE_FOR)
inst = (D / "install-setup-server.sh").read_text()
programs = inst[inst.index("for f in setupd.py"):]
programs = programs[:programs.index("; do")]
check("the installer installs it", "aircraft-flags.py" in programs.split())
check("and fetches the list once, with a time limit, going on without it when offline",
      "timeout 300 python3 /opt/stratoscan/aircraft-flags.py ensure && " in inst
      and '|| echo "  hidden-aircraft list: will be fetched when online"' in inst)

wd = load("netwd_flags", D / "net-watchdog.py")
ran = []
wd.run = lambda argv, timeout=45: ran.append(argv)
wd.AIRCRAFT_FLAGS = os.path.join(tmp, "not-installed-yet.py")
wd.maybe_refresh_aircraft_flags()
check("net-watchdog skips it on a radar that does not have the program yet", ran == [])
wd.AIRCRAFT_FLAGS = str(D / "aircraft-flags.py")
af_out = af.OUT
source(ROWS)
limits(**SMALL)
run()                                                # a fresh list: nothing is due
wd.maybe_refresh_aircraft_flags()
check("starts nothing while the list is fresh", ran == [])
os.utime(af_out, (old, old))
wd.maybe_refresh_aircraft_flags()
check("and starts it, when due, as a transient oneshot that cannot hold the watchdog",
      len(ran) == 1 and ran[0][0] == "systemd-run" and "--no-block" in ran[0]
      and ran[0][ran[0].index("--unit") + 1] == "stratoscan-aircraft-flags"
      and {"--property=Type=oneshot", "--property=Nice=10", "--property=TimeoutStartSec=15min"} <= set(ran[0])
      and ran[0][-3:] == ["/usr/bin/python3", wd.AIRCRAFT_FLAGS, "ensure"])
wd_src = (D / "net-watchdog.py").read_text()
loop = wd_src[wd_src.index("            maybe_refresh_notable_db()"):]
check("only when online, and a fault in it is caught",
      "maybe_refresh_aircraft_flags()" in loop[:600] and "hidden-aircraft list check failed" in loop[:800])
check("on a radar the watchdog looks for it in /opt/stratoscan",
      'AIRCRAFT_FLAGS = "/opt/stratoscan/aircraft-flags.py"' in wd_src)

# ---- what is said about it ----------------------------------------------------------------
notices = [l for l in (ROOT / "THIRD_PARTY_NOTICES.md").read_text().splitlines()
           if "tar1090-db" in l and l.startswith("|")]
row = notices[0] if notices else ""
check("the notices row says the radar fetches the list of flagged addresses weekly",
      "weekly" in row and "aircraft.csv.gz" in row and "no license is stated for them" in row)
readme = (ROOT / "README.md").read_text()
line = next((l for l in readme.splitlines() if l.startswith("- **[tar1090-db]")), "")
check("so does the README, still saying no licence is stated", "weekly" in line and "no licence stated" in line)
privacy = (ROOT / "docs" / "privacy.md").read_text()
check("the privacy page declares the weekly fetch", "tar1090-db" in privacy and "plane-alert-db" in privacy)
check("and that the radar answers, address by address, whether an aircraft is hidden",
      "whether that aircraft is hidden" in privacy and "the public address answers" in privacy)
check("the watch rules no longer say nothing writes the list",
      "nothing writes it yet" not in (ROOT / "docs" / "watch-rules.md").read_text())

print(f"{checks - len(failures)}/{checks} aircraft-flags checks passed")
for f in failures:
    print("  FAILED:", f)
sys.exit(1 if failures else 0)
