#!/usr/bin/env python3
"""The clock floor: a new radar must not start in the base image's past (#143, 2026-12-13).

A brand-new radar with no network and an RTC never set showed "Monday 5
October" in December: systemd and timesyncd start the clock no earlier than
the mtimes of /usr/lib/clock-epoch and /var/lib/systemd/timesync/clock, and
both carried the base image's date. The image build now stamps them, its
checks refuse an image whose floor is older than the build, and a timer keeps
timesyncd's one current on running radars, forward only.

Checks the scripts, runs build.sh's own floor check on sample files, and runs
deploy/clock-floor.py against temporary files.

Run: python3 tests/test_clock_floor.py
"""
import importlib.util
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
BUILD = (ROOT / "image" / "build.sh").read_text()
CUSTOM = (ROOT / "image" / "customize.sh").read_text()
INSTALL = (D / "install-setup-server.sh").read_text()
SERVICE = (D / "stratoscan-clock-floor.service").read_text()
TIMER = (D / "stratoscan-clock-floor.timer").read_text()
STOP = (D / "stratoscan-clock-floor-stop.service").read_text()
fails = 0
DAY = 86400


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


# ---- the image build stamps the floor ------------------------------------------
stamp = CUSTOM[CUSTOM.find("== the clock floor"):]
check("== the clock floor" in CUSTOM, "customize.sh has a clock-floor step")
check(CUSTOM.find("== the clock floor") > CUSTOM.find("sh deploy/install-setup-server.sh"),
      "it comes after the installer, so nothing in the build moves the floor after it")
check(re.search(r"^touch /usr/lib/clock-epoch$", stamp, re.M) is not None, "it touches /usr/lib/clock-epoch")
check(re.search(r"^touch /var/lib/systemd/timesync/clock$", stamp, re.M) is not None,
      "it touches timesyncd's saved time")
check(re.search(r"^install -d -m 0755 /var/lib/systemd/timesync$", stamp, re.M) is not None
      and stamp.find("install -d -m 0755 /var/lib/systemd/timesync") < stamp.find("touch /var/lib/systemd/timesync/clock"),
      "it makes timesyncd's directory first, for a base that has none")
check(re.search(r"if id systemd-timesync >/dev/null 2>&1; then\n\s+chown systemd-timesync:systemd-timesync "
                r"/var/lib/systemd/timesync /var/lib/systemd/timesync/clock", stamp) is not None,
      "timesyncd's file is its own user's, when the image has that user")
check("fake-hwclock.data" in stamp and "date -u '+%Y-%m-%d %H:%M:%S' > /etc/fake-hwclock.data" in stamp,
      "a fake-hwclock saved time, where there is one, is brought to now too")
check(re.search(r"^touch .*-d|^touch .*-t", stamp, re.M) is None, "the stamps are the build's own time, never a fixed date")

# ---- build.sh refuses an image with an old floor ------------------------------
check(re.search(r"^BUILD_DAY=\$\(date -u \+%Y%m%d\)$", BUILD, re.M) is not None
      and BUILD.find("BUILD_DAY=") < BUILD.find("customize.sh\n"),
      "build.sh takes the build's day before anything is stamped")
loop = re.search(r"^for f in /usr/lib/clock-epoch /var/lib/systemd/timesync/clock; do\n.*?\ndone$", BUILD, re.M | re.S)
check(loop is not None, "build.sh checks both floor files")
check(BUILD.find("/usr/lib/clock-epoch /var/lib/systemd/timesync/clock") < BUILD.find('IMAGE CHECKS FAILED'),
      "before its verdict")
check('stat -c %U /var/lib/systemd/timesync/clock' in BUILD and '= systemd-timesync ]' in BUILD,
      "and that timesyncd's file is systemd-timesync's")
must_loop = BUILD[BUILD.find("for f in /usr/bin/readsb"):BUILD.find('do must "$f"; done')]
for f in ("/opt/stratoscan/clock-floor.py", "/etc/systemd/system/stratoscan-clock-floor.service",
          "/etc/systemd/system/timers.target.wants/stratoscan-clock-floor.timer",
          "/etc/systemd/system/multi-user.target.wants/stratoscan-clock-floor-stop.service"):
    check(f in must_loop, f"the image must ship {f}")


def build_check(mtimes, build_day):
    """build.sh's own floor loop, run on files with the given mtimes."""
    with tempfile.TemporaryDirectory() as mnt:
        for rel, t in mtimes.items():
            p = pathlib.Path(mnt + rel)
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
            os.utime(p, (t, t))
        script = f'MNT="{mnt}"\nBUILD_DAY={build_day}\nfail=0\n{loop.group(0)}\necho "fail=$fail"\n'
        out = subprocess.run(["sh", "-c", script], capture_output=True, text=True).stdout
        return "fail=0" in out, out


if loop:
    now = time.time()
    today = time.strftime("%Y%m%d", time.gmtime(now))
    base = time.mktime((2026, 10, 5, 12, 0, 0, 0, 0, -1))
    files = ("/usr/lib/clock-epoch", "/var/lib/systemd/timesync/clock")
    ok, _ = build_check({f: now for f in files}, today)
    check(ok, "floor files stamped today pass")
    ok, out = build_check({files[0]: now, files[1]: base}, today)
    check(not ok and "older than this build" in out, "timesyncd's file left at the base image's date fails")
    ok, out = build_check({files[0]: base, files[1]: now}, today)
    check(not ok, "clock-epoch left at the base image's date fails")
    ok, out = build_check({files[0]: now}, today)
    check(not ok, "a missing timesyncd file fails")
    ok, _ = build_check({f: now + DAY for f in files}, today)
    check(ok, "a build that ran past midnight still passes (the day is the build's start)")

# ---- the units -------------------------------------------------------------------
check("ExecStart=/usr/bin/python3 /opt/stratoscan/clock-floor.py" in SERVICE, "the service runs the script")
check(re.search(r"^Type=oneshot$", SERVICE, re.M) and re.search(r"^TimeoutStartSec=", SERVICE, re.M),
      "as a oneshot with a time limit, so a hang can't stop the timer for good")
check(re.search(r"^LogLevelMax=notice$", SERVICE, re.M) is not None,
      "hourly runs add no journal lines (card writes)")
check(re.search(r"^OnUnitActiveSec=1h$", TIMER, re.M) and re.search(r"^OnBootSec=", TIMER, re.M),
      "the timer runs it hourly and soon after boot")
check(re.search(r"^WantedBy=timers.target$", TIMER, re.M) is not None, "the timer is enabled under timers.target")
check(re.search(r"^ExecStop=/usr/bin/python3 /opt/stratoscan/clock-floor.py$", STOP, re.M)
      and re.search(r"^RemainAfterExit=yes$", STOP, re.M) and re.search(r"^ExecStart=/bin/true$", STOP, re.M),
      "the shutdown unit runs the script when it stops, nothing at start")
check(re.search(r"^After=local-fs.target", STOP, re.M) and re.search(r"^Before=shutdown.target$", STOP, re.M)
      and re.search(r"^Conflicts=shutdown.target$", STOP, re.M),
      "it stops at shutdown, before /var is unmounted")
check(re.search(r"^WantedBy=multi-user.target$", STOP, re.M) is not None, "and is enabled under multi-user.target")

# ---- the installer puts them in and turns them on ------------------------------
progs = re.search(r'for f in setupd\.py (.*\n)*?.*; do\n  install -m 0755 "deploy/\$f" "/opt/stratoscan/\$f"', INSTALL)
check(progs is not None and "clock-floor.py" in progs.group(0), "the installer installs clock-floor.py, executable")
units = re.search(r'for u in stratoscan-setupd\.service (.*\n)*?.*; do\n  install -m 0644 "deploy/\$u" /etc/systemd/system/', INSTALL)
check(units is not None and all(u in units.group(0) for u in (
    "stratoscan-clock-floor.service", "stratoscan-clock-floor.timer", "stratoscan-clock-floor-stop.service")),
      "and its three units")
enable = re.search(r'for u in stratoscan-setupd\.service (.*\n)*?.*; do\n  enable_unit "\$u"',
                   INSTALL[INSTALL.find('echo "== enabling =="'):])
check(enable is not None and "stratoscan-clock-floor.timer" in enable.group(0)
      and "stratoscan-clock-floor-stop.service" in enable.group(0),
      "and enables the timer and the shutdown unit (in the image and on a running radar)")
check(enable is not None and "stratoscan-clock-floor.service " not in enable.group(0),
      "but not the hourly service itself, which the timer starts")

# ---- the script ------------------------------------------------------------------
spec = importlib.util.spec_from_file_location("clock_floor", D / "clock-floor.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


def setup(tmp, clock_at, epoch_at):
    cf.CLOCK_FILE = os.path.join(tmp, "timesync", "clock")
    cf.EPOCH_FILE = os.path.join(tmp, "clock-epoch")
    for path, t in ((cf.CLOCK_FILE, clock_at), (cf.EPOCH_FILE, epoch_at)):
        if t is None:
            continue
        os.makedirs(os.path.dirname(path), exist_ok=True)
        pathlib.Path(path).touch()
        os.utime(path, (t, t))


T0 = 1_800_000_000.0   # a fixed "build time" for the runs below
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0 - DAY)
    check(cf.run(now=T0 + 3600) == "touched" and os.stat(cf.CLOCK_FILE).st_mtime == T0 + 3600,
          "a clock later than the floor moves the saved time to it")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0 - DAY)
    check(cf.run(now=T0 - 30 * DAY) == "behind" and os.stat(cf.CLOCK_FILE).st_mtime == T0,
          "a clock behind the floor (an RTC that lost its time) never moves it back")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0 - DAY)
    check(cf.run(now=T0) == "behind" and os.stat(cf.CLOCK_FILE).st_mtime == T0, "an equal clock leaves it")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0 - DAY, T0)
    check(cf.run(now=T0 - 3600) == "behind" and os.stat(cf.CLOCK_FILE).st_mtime == T0 - DAY,
          "the floor is the later of the two: a clock behind clock-epoch is wrong, and left alone")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0 - DAY)
    check(cf.run(now=T0 + 20 * 365 * DAY) == "too far" and os.stat(cf.CLOCK_FILE).st_mtime == T0,
          "a clock decades ahead (a confused RTC) does not lock the floor into the future")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0 - DAY)
    check(cf.run(now=T0 + 200 * DAY) == "touched", "a radar back from months in a drawer still moves it")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, None, T0)
    check(cf.run(now=T0 + 60) == "created" and os.stat(cf.CLOCK_FILE).st_mtime == T0 + 60
          and os.path.getsize(cf.CLOCK_FILE) == 0,
          "a missing saved time is made, empty, at the current time")
    check(oct(os.stat(cf.CLOCK_FILE).st_mode & 0o777) == "0o644", "readable as timesyncd makes it (0644)")
with tempfile.TemporaryDirectory() as tmp:
    setup(tmp, T0, T0)
    before = pathlib.Path(cf.CLOCK_FILE).read_bytes()
    cf.run(now=T0 + 3600)
    check(pathlib.Path(cf.CLOCK_FILE).read_bytes() == before, "a touch writes no data, only the mtime (card writes)")

src = (D / "clock-floor.py").read_text()
check("print(" not in src.split("def run", 1)[1].split("if __name__", 1)[0],
      "it is silent while it works (no journal line an hour)")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
