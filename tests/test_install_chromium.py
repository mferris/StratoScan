#!/usr/bin/env python3
"""The installer puts the kiosk's browser on a unit that has none (#103).

Raspberry Pi OS desktop images from 2026-12-04 ship no browser, and a unit
installed on one looped on a missing /usr/bin/chromium. The installer now:

- installs Chromium, when it is missing, at exactly the build
  deploy/os-packages.json pins (every chromium and chromium-* key), with
  rpi-chromium-mods beside it;
- leaves a Chromium already installed alone, at whatever version it has
  (os-update.py moves it), adding only rpi-chromium-mods if that is missing;
- refuses to finish when apt cannot install the pinned build, and when
  /usr/bin/chromium is not there before anything is enabled (an image build
  included).

The installer's own snippets are taken out of it and run here, with dpkg-query
and apt-get stood in for by scripts on PATH. Nothing is installed.

Run: python3 tests/test_install_chromium.py
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
INST = (ROOT / "deploy" / "install-setup-server.sh").read_text()
PINS = json.loads((ROOT / "deploy" / "os-packages.json").read_text())["packages"]
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


section = INST.split('echo "== browser: Chromium =="', 1)[1].split('\necho "== receiver: readsb', 1)[0]
verify = INST.split('echo "== verifying the browser =="', 1)[1].split('\necho "== enabling =="', 1)[0]
want = sorted(f"{n}={v}" for n, v in PINS.items() if n == "chromium" or n.startswith("chromium-"))
check(len(want) >= 4 and "chromium=" + PINS["chromium"] in want, "os-packages.json pins chromium and its companions")

tmp = pathlib.Path(tempfile.mkdtemp())

# dpkg-query answers from a folder of installed packages (a file per package
# holding its version, and optionally NAME.status holding dpkg's status
# letters, "ii " when absent); apt-get logs every call and fails as told.
DPKG_QUERY = r"""#!/bin/sh
# dpkg-query -W -f FORMAT NAME
fmt="$3"; name="$4"
f="$FAKE/installed/$name"
[ -f "$f" ] || exit 1
case "$fmt" in
  *Status-Abbrev*) if [ -f "$f.status" ]; then cat "$f.status"; else printf 'ii '; fi ;;
  *) cat "$f" ;;
esac
"""
APT_GET = r"""#!/bin/sh
echo "$*" >> "$FAKE/apt.log"
case "$1" in
  update) [ -f "$FAKE/update-fixes" ] && rm -f "$FAKE/fail-install"; exit 0 ;;
  install) [ -f "$FAKE/fail-install" ] && { echo "E: Version not found" >&2; exit 100; }
           for a in "$@"; do case "$a" in -*|install) ;; *) echo "${a#*=}" > "$FAKE/installed/${a%%=*}" ;; esac; done
           exit 0 ;;
esac
"""


def world(installed=None, fail_install=False, update_fixes=False, status=None):
    d = pathlib.Path(tempfile.mkdtemp(dir=tmp))
    (d / "bin").mkdir()
    (d / "installed").mkdir()
    for name, script in (("dpkg-query", DPKG_QUERY), ("apt-get", APT_GET)):
        (d / "bin" / name).write_text(script)
        (d / "bin" / name).chmod(0o755)
    for name, ver in (installed or {}).items():
        (d / "installed" / name).write_text(ver)
    for name, st in (status or {}).items():
        (d / "installed" / (name + ".status")).write_text(st)
    if fail_install:
        (d / "fail-install").write_text("")
    if update_fixes:
        (d / "update-fixes").write_text("")
    return d


def run(d, script):
    env = dict(os.environ, FAKE=str(d), PATH=f"{d / 'bin'}:{os.environ['PATH']}")
    r = subprocess.run(["sh", "-c", "set -e\n" + script], cwd=ROOT, env=env, capture_output=True, text=True)
    log = (d / "apt.log").read_text().splitlines() if (d / "apt.log").exists() else []
    return r, log


def install_lines(log):
    return [l.split() for l in log if l.startswith("install")]


def named(args):
    return sorted(a for a in args if a != "install" and not a.startswith("-"))


# (a) No Chromium: the pinned set, exactly, with rpi-chromium-mods.
d = world()
r, log = run(d, section)
ins = install_lines(log)
check(r.returncode == 0 and len(ins) == 1, "a unit without Chromium: one install" + ("" if r.returncode == 0 else ": " + r.stdout + r.stderr))
check(ins and named(ins[0]) == sorted(want + ["rpi-chromium-mods"]),
      "of exactly the pinned name=version list from os-packages.json, and rpi-chromium-mods")
check(ins and "-y" in ins[0] and "-q" in ins[0], "non-interactive and quiet")
check("installed:" in r.stdout and "REFUSING" not in r.stdout, "and it says what it installed")

# The lists on the card are older than the pin: refreshed once, then installed.
d = world(fail_install=True, update_fixes=True)
r, log = run(d, section)
check(r.returncode == 0 and [l.split()[0] for l in log] == ["install", "update", "install"],
      "lists too old for the pin: refreshed once and tried again")

# (b) Chromium already here, at another build: left alone.
d = world(installed={"chromium": "1:150.0.1-1", "rpi-chromium-mods": "1"})
r, log = run(d, section)
check(r.returncode == 0 and log == [], "Chromium at another version: nothing installed, nothing moved (os-update.py's job)")
check("already installed: chromium 1:150.0.1-1" in r.stdout, "and it says which version is there")
d = world(installed={"chromium": "1:150.0.1-1"})
r, log = run(d, section)
ins = install_lines(log)
check(r.returncode == 0 and len(ins) == 1 and named(ins[0]) == ["rpi-chromium-mods"],
      "Chromium there but rpi-chromium-mods missing: only that is added, unpinned")
d = world(installed={"chromium": "1:150.0.1-1"}, fail_install=True)
r, log = run(d, section)
check(r.returncode == 0 and "WARNING" in r.stdout, "and a failure there is a warning: a working browser is not taken away")

# A Chromium held with apt-mark ("hi") at a build other than the pin is
# installed all the same: apt is never asked, so a hold cannot stop a re-run.
d = world(installed={"chromium": "1:150.0.1-1", "rpi-chromium-mods": "1"}, status={"chromium": "hi "}, fail_install=True)
r, log = run(d, section)
check(r.returncode == 0 and log == [] and "already installed: chromium 1:150.0.1-1" in r.stdout,
      "a held Chromium (hi) at another build: taken as installed, apt never called")
# Left only as config files ("rc") it is not installed, and the pin goes on.
d = world(installed={"chromium": "1:150.0.1-1"}, status={"chromium": "rc "})
r, log = run(d, section)
ins = install_lines(log)
check(r.returncode == 0 and len(ins) == 1 and "chromium=" + PINS["chromium"] in ins[0],
      "a removed Chromium (rc): the pinned build is installed")

# (c) apt cannot provide the pinned build.
d = world(fail_install=True)
r, log = run(d, section)
check(r.returncode != 0 and "REFUSING TO FINISH" in r.stdout and "pinned build" in r.stdout,
      "apt cannot install the pinned build: a refusal line and a non-zero exit")
check([l.split()[0] for l in log] == ["install", "update", "install"], "after one refresh of the lists, not before")

# os-packages.json with no Chromium pin: refused rather than installing whatever apt has.
fake_root = pathlib.Path(tempfile.mkdtemp(dir=tmp))
(fake_root / "deploy").mkdir()
(fake_root / "deploy" / "os-packages.json").write_text(json.dumps({"packages": {"raspi-firmware": "1"}}))
d = world()
env = dict(os.environ, FAKE=str(d), PATH=f"{d / 'bin'}:{os.environ['PATH']}")
r = subprocess.run(["sh", "-c", "set -e\n" + section], cwd=fake_root, env=env, capture_output=True, text=True)
check(r.returncode != 0 and "pins no build" in r.stdout and not (d / "apt.log").exists(),
      "no Chromium pin at all: refused, and apt is never asked for an unpinned browser")

# (d) The end-of-run check.
bin_dir = pathlib.Path(tempfile.mkdtemp(dir=tmp))
r, _ = run(world(), verify.replace("/usr/bin/chromium", str(bin_dir / "chromium")))
check(r.returncode != 0 and "REFUSING TO FINISH" in r.stdout, "no /usr/bin/chromium at the end: refused")
(bin_dir / "chromium").write_text("#!/bin/sh\n")
(bin_dir / "chromium").chmod(0o755)
r, _ = run(world(), verify.replace("/usr/bin/chromium", str(bin_dir / "chromium")))
check(r.returncode == 0 and "REFUSING" not in r.stdout, "with it there, the install goes on")

# Where they sit in the installer.
check(INST.index('echo "== packages =="') < INST.index('echo "== browser: Chromium =="') < INST.index('echo "== receiver: readsb'),
      "the browser goes on right after the packages step")
check(INST.index('echo "== verifying the browser =="') < INST.index('echo "== enabling =="')
      < INST.index('echo "  enabled; nothing started (image build)'),
      "and is checked before the image build's early exit, so a factory image without one is refused too")
check("/usr/bin/chromium" in (ROOT / "deploy" / "stratoscan-kiosk.service").read_text(),
      "(the kiosk unit runs /usr/bin/chromium, the path checked)")

print("install chromium checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
