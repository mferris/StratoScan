#!/usr/bin/env python3
"""Keeps the radar's saved time current, without the network (#143, 2026-12-13).

A radar with no network and an RTC that was never set starts its clock from
a floor: systemd and systemd-timesyncd will not let the clock start earlier
than the mtime of /usr/lib/clock-epoch or of timesyncd's
/var/lib/systemd/timesync/clock. A brand-new radar showed "Monday 5 October"
in December, because both still carried the base image's date. The image
build now stamps them with the build time (image/customize.sh); this keeps
timesyncd's one moving on a running radar, so a unit unplugged for a while
with no network comes back no earlier than when it was last on.

timesyncd saves the time itself while it runs, but nothing does while it is
stopped (polkit lets an administrator stop it), and its saves are its own
business. This is the floor's own keeper: hourly, at boot and at shutdown
(stratoscan-clock-floor.timer, stratoscan-clock-floor-stop.service).

It only ever moves the floor forward, and only on a clock that looks right:
never when the clock is at or behind the floor (an RTC that lost its time
reads earlier), and never by more than FUTURE_LIMIT_S at once (an RTC that
reads garbage far ahead would otherwise lock every later boot into that
future, as the floor never goes back). A touch is a metadata write only,
which is nothing for the card even hourly. Silent unless something fails.
"""
import os
import pwd
import sys
import time

CLOCK_FILE = os.environ.get("STRATOSCAN_CLOCK_FILE", "/var/lib/systemd/timesync/clock")
EPOCH_FILE = os.environ.get("STRATOSCAN_EPOCH_FILE", "/usr/lib/clock-epoch")
TIMESYNC_USER = "systemd-timesync"
# Ten years: far more than any radar sits in a drawer between power-ons, far
# less than the 2038/2106 dates a confused RTC can come up with.
FUTURE_LIMIT_S = 10 * 365 * 86400


def mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return None


def floor_now():
    """The floor systemd starts the clock from: the later of the two files."""
    times = [t for t in (mtime(CLOCK_FILE), mtime(EPOCH_FILE)) if t is not None]
    return max(times) if times else None


def owner():
    """timesyncd's user and group, or None where there is no such user."""
    try:
        p = pwd.getpwnam(TIMESYNC_USER)
        return p.pw_uid, p.pw_gid
    except KeyError:
        return None


def create(path):
    """An empty clock file, timesyncd's as it would make it."""
    d = os.path.dirname(path)
    made_dir = not os.path.isdir(d)
    os.makedirs(d, mode=0o755, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    os.close(fd)
    who = owner()
    if who and os.geteuid() == 0:
        if made_dir:
            os.chown(d, *who)
        os.chown(path, *who)


def run(now=None):
    """Touch the clock file if the clock is later than the floor. Returns
    what it did: "touched", "created", "behind" or "too far"."""
    now = time.time() if now is None else now
    floor = floor_now()
    if floor is not None and now <= floor:
        return "behind"          # the clock looks wrong, or nothing has passed
    if floor is not None and now - floor > FUTURE_LIMIT_S:
        return "too far"         # an RTC reading garbage: leave the floor be
    did = "touched"
    if mtime(CLOCK_FILE) is None:
        create(CLOCK_FILE)
        did = "created"
    os.utime(CLOCK_FILE, (now, now))
    return did


if __name__ == "__main__":
    try:
        run()
    except OSError as e:
        print(f"<4>clock floor: could not update {CLOCK_FILE}: {e}", file=sys.stderr)
        sys.exit(1)
