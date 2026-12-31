#!/usr/bin/env python3
"""A radar whose events service was installed before watch alerts gets what
its unit lacks from the root helper (deploy/setupd.py, repair_events_unit).

An update can't bring unit files. What matters: only the fixed lines are
added and only where they are missing; one reload and one restart, and none
on a radar that is current or was seen to before; a stop halfway is made good
at the next start; the service is never stopped; and a flight added at such a
radar's screen is kept from then on.

The older unit is written out below; no systemd is asked and nothing outside
a temporary folder is written.

Run: python3 tests/test_events_unit_repair.py
"""
import contextlib
import importlib.util
import io
import os
import pathlib
import re
import stat
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
D = ROOT / "deploy"
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ.update(STRATOSCAN_RELAY_STATE=str(tmp / "relay"), STRATOSCAN_EVENTS_RUN=str(tmp / "run"), STRATOSCAN_EVENTS_STATE=str(tmp / "state"),
                  STRATOSCAN_SHOWN_PORT="0")
fails = passed = 0


def check(ok, what):
    global fails, passed
    if ok:
        passed += 1
    else:
        fails += 1
        print("FAIL " + what)


def load(name):
    spec = importlib.util.spec_from_file_location(name, D / (name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


d = load("setupd")
d.os.chown = lambda *a, **k: None       # the helper runs as root; tests do not
NOW = (D / "stratoscan-events.service").read_text()
ADDED = ("StateDirectory", "StateDirectoryMode", "LimitMEMLOCK", "MemorySwapMax")
OLD = "".join(line for line in NOW.splitlines(True) if line.split("=")[0] not in ADDED)
settings = lambda text: dict(x.split("=", 1) for x in text.splitlines() if "=" in x and not x.startswith("#"))
check(set(settings(NOW)) - set(settings(OLD)) == set(ADDED) and all(settings(NOW)[x.split("=")[0]] == x.split("=")[1] for x in d.EVENTS_NEEDS),
      "what is added is what the installer's own unit says")

d.SYSTEMD_DIR = str(tmp / "system")
d.PRIVATE_DIR = str(tmp / "private")
d.EVENTS_PENDING = str(tmp / "private/events-unit-pending")
UNIT, DROPIN = tmp / "system/stratoscan-events.service", tmp / "system/stratoscan-events.service.d/50-stratoscan-watch-alerts.conf"
(tmp / "system").mkdir()
(tmp / "private").mkdir()
asked, broken = [], []


def run(cmd, *a, **k):
    asked.append(cmd[1:])
    if broken and broken[0] in cmd:
        raise d.Err("systemctl", "no")


d.run = run


def repair():
    asked.clear()
    with contextlib.redirect_stdout(io.StringIO()):
        d.repair_in_background()
    return list(asked)


ONCE = [["daemon-reload"], ["--no-block", "try-restart", "stratoscan-events.service"]]
check(repair() == [] and not DROPIN.exists(), "no such service here: nothing is done")
UNIT.write_text(NOW)
check(repair() == [] and not DROPIN.exists() and not os.path.exists(d.EVENTS_PENDING), "a radar that is current: nothing is written, reloaded or restarted")
UNIT.write_text(OLD)
check(repair() == ONCE, "an older one: one reload, and one restart that waits for nothing")
text = DROPIN.read_text()
check([x for x in text.splitlines() if not x.startswith("#")] == ["[Service]", *d.EVENTS_NEEDS], "the missing lines and nothing else: %r" % text)
check(stat.S_IMODE(DROPIN.stat().st_mode) == 0o644 and UNIT.read_text() == OLD, "beside the unit, which stays as it was")
check(all(repair() == [] for _ in range(5)), "then never again")
check(not {"User", "Group", "ProtectSystem", "ReadWritePaths", "CapabilityBoundingSet", "ExecStart", "NoNewPrivileges"} & set(settings(text)), "no limit the unit has is touched")

# stopped halfway, anywhere
for at in ("daemon-reload", "try-restart"):
    DROPIN.unlink()
    broken[:] = [at]
    repair()
    check(os.path.exists(d.EVENTS_PENDING), "stopped at %s: it is remembered" % at)
    broken.clear()
    check(repair() == ONCE and repair() == [], "and done at the next start, once")
DROPIN.write_text("[Service]\nUser=root\n")
check(repair() == ONCE and DROPIN.read_text() == text, "a file of ours that says anything else is set right")
UNIT.write_text(OLD.replace("[Service]\n", "[Service]\nMemorySwapMax=64M\n"))
DROPIN.unlink()
repair()
check("MemorySwapMax" not in DROPIN.read_text() and "LimitMEMLOCK" in DROPIN.read_text(), "a setting the unit has already is left to the unit")
UNIT.write_text(NOW)
check(repair() == [], "installed anew: nothing more")
real, d.atomic_write = d.atomic_write, lambda *a, **k: (_ for _ in ()).throw(OSError("read-only"))
UNIT.write_text(OLD)
DROPIN.unlink()
check(repair() == [], "where it can't be written nothing is restarted, and the helper goes on")
d.atomic_write = real

src = (D / "setupd.py").read_text()
body = src[src.index("def repair_events_unit"):src.index("def repair_in_background")]
check("stop" not in re.sub(r'""".*?"""', "", body, flags=re.S) and "json" not in body and "urlopen" not in body, "it stops nothing, and reads nothing but the unit")
main = src[src.index("\ndef main():"):]
check("Thread(target=repair_in_background, daemon=True)" in main and main.index("repair_in_background") < main.index("serve_forever"), "at start, beside the socket")
check(not re.search(r'"[^"]+": *(lambda[^\n]*)?repair_', src), "and no request can ask for it")
unit = settings((D / "stratoscan-setupd.service").read_text())
check(unit.get("User", "root") == "root" and not {"ProtectSystem", "ReadOnlyPaths", "CapabilityBoundingSet", "NoNewPrivileges"} & set(unit), "the helper's unit lets it write there")
check("stratoscan-events.service.d/50-stratoscan-watch-alerts.conf" in (D / "install-setup-server.sh").read_text(), "the installer, which brings the whole unit, takes the file away")

# ---- what it is for: flights added at the screen are kept --------------------------------------
ev = load("events")
rules, _ = ev._watch_modules()


class Routes:
    def look(self, callsign):
        return "known", [{"code": "QQA", "city": "", "pos": [33.5, -84.5]}, {"code": "RDU", "city": "", "pos": [35.8776, -78.7875]}]


import time  # noqa: E402
DAY = time.strftime("%Y-%m-%d", time.gmtime())


def screen():
    s = ev.ShownFlights(ev.Detector(), lambda: None, unit_key=lambda: None)
    s.routes = Routes()
    return s


a = screen()
with contextlib.redirect_stdout(io.StringIO()):
    said = a.add_own({"number": "XXX123", "callsign": "XXX123", "date": DAY}, rules)
check(said == {"ok": True} and len(a.own) == 1 and not os.path.exists(ev.SHOWN_OWN), "before: a flight added at the screen is shown, and written nowhere")
check(not screen().own, "so a restart loses it")
(tmp / "state").mkdir(mode=0o700)       # what StateDirectory= makes
with contextlib.redirect_stdout(io.StringIO()):
    a = screen()
    a.add_own({"number": "XXX124", "callsign": "XXX124", "date": DAY}, rules)
again = screen()
check(len(again.own) == 1 and next(iter(again.own.values()))["target"]["callsign"] == "XXX124", "after: one added is there when the service starts again")

print("%d checks passed, %d failed" % (passed, fails))
sys.stdout.flush()
os._exit(1 if fails else 0)
