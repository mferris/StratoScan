#!/usr/bin/env python3
"""A WiFi chip that refuses to join is reset, not retried for good (#240, 2026-12-22).

A radar was off its network for hours with its router up. The chip saw
the network and the driver turned down every join on the spot. 154 retries
ended the same way, because the only reset (#111) looks for scans that fail
and these did not. A restart cleared it.

Now a retry reads wpa_supplicant's journal for joins turned down. If there
are some, setupd reloads the driver and tries that network once more, setup
network or not; if that is no help either, net-watchdog restarts the radar,
once, and only if its network had worked since the last restart. A router
that is off, or a wrong password, causes neither.

Run: python3 tests/test_wifi_refused.py
"""
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


w = load("netwd_refused", "net-watchdog.py")
d = load("setupd_refused", "setupd.py")
w.print = lambda *a, **k: None          # days of its log lines
check(d.wifi_retry_worst_s() < w.RETRY_TIMEOUT_S,
      "net-watchdog waits longer than the slowest retry takes (%d of %d s)" % (d.wifi_retry_worst_s(), w.RETRY_TIMEOUT_S))
HOT = d.HOTSPOT_PROFILE
tmp = pathlib.Path(tempfile.mkdtemp())
run_net = tmp / "run-net"
run_net.mkdir()
for mod in (w, d):
    mod.PENDING = str(tmp / "pending.json")
    mod.SYS_NET = str(tmp / "net")
    mod.WIFI_DRIVER_MARK = str(run_net / "wifi-driver-reloaded")
d.PRIVATE_DIR = str(tmp)
d.HOTSPOT_PSK = str(tmp / "hotspot-psk")
d.LOCK = str(tmp / "setupd.lock")
d.SYS_MODULE = str(tmp / "module")
d.WIFI_RESET_MARK = str(run_net / "wifi-reset")
d.WIFI_REFUSED_MARK = str(run_net / "wifi-refused")
w.STATE_DIR = str(tmp)
w.HOTSPOT_SINCE = str(run_net / "hotspot-since")
w.FAILCOUNT = str(run_net / "failcount")
check(w.WIFI_REFUSED_MARK == load("setupd_refused_consts", "setupd.py").WIFI_REFUSED_MARK,
      "both agree where the mark of a reload that did not help is")
w.WIFI_WORKED_MARK = str(run_net / "worked")
w.WIFI_REFUSED_MARK = d.WIFI_REFUSED_MARK
WLAN0 = tmp / "net" / "wlan0"
MODULE = tmp / "module" / "brcmfmac"
UUID = "00000000-0000-4000-8000-000000000001"
UUID2 = "00000000-0000-4000-8000-000000000002"


class Clock:
    now = 1_800_000_000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def __getattr__(self, name):
        return getattr(time, name)


CLOCK = Clock()
d.time = w.time = CLOCK
os_utime = os.utime


class Radar:
    """The chip, its router and the commands that reach them.

    refuses: the driver turns every join down. cured_by: "driver" or
    "restart". router: the home network is there. password: it is right."""

    def __init__(self, refuses=True, cured_by="driver", router=True, password=True,
                 hotspot=False, brcm=True, returns=True, saved=((UUID, "fr-Home"),), journal_rc=0):
        self.refuses, self.cured_by, self.router, self.password = refuses, cured_by, router, password
        self.active = HOT if hotspot else None
        self.returns, self.saved, self.journal_rc = returns, saved, journal_rc
        self.journal, self.argvs, self.timeouts = [], [], []
        subprocess.run(["rm", "-rf", str(WLAN0), str(MODULE)], check=True)
        WLAN0.mkdir(parents=True)
        if brcm:
            (MODULE / "holders" / "brcmfmac_cyw").mkdir(parents=True)

    def join(self):
        if not self.router:
            CLOCK.sleep(25)
            return 4                                   # never seen: nothing is logged
        if self.refuses:
            for _ in range(3):
                CLOCK.sleep(3)
                self.journal.append((CLOCK.now, "wlan0: Association request to the driver failed"))
            CLOCK.sleep(16)
            return 4
        if not self.password:
            CLOCK.sleep(20)
            self.journal.append((CLOCK.now, "wlan0: WPA: 4-Way Handshake failed - pre-shared key may be incorrect"))
            return 4
        CLOCK.sleep(4)
        return 0

    def __call__(self, argv, timeout=45, **k):
        argv = list(argv)
        self.argvs.append(argv)
        self.timeouts.append(timeout)
        out, rc = b"", 0
        a = argv[1:]
        if a[:1] == ["--wait"]:
            a = a[2:]
        if argv[0] == d.JOURNALCTL and a[-1] == "_SYSTEMD_UNIT=wpa_supplicant.service":
            rc = self.journal_rc
            since = int(a[a.index("--since") + 1].lstrip("@"))
            out = "\n".join(l for t, l in self.journal if t >= since).encode()
        elif argv[0] == d.MODPROBE:
            if a[0] == "-r":
                subprocess.run(["rm", "-rf", str(WLAN0), str(MODULE)], check=True)
                self.active = None
            elif self.returns:
                (MODULE / "holders" / "brcmfmac_cyw").mkdir(parents=True, exist_ok=True)
                WLAN0.mkdir(exist_ok=True)
                if self.cured_by == "driver":
                    self.refuses = False
            else:
                rc = 1
        elif a[:3] == ["-t", "-f", "IP4.ADDRESS"]:
            out = b"IP4.ADDRESS[1]:192.168.1.23/24\n" if self.active else b""
        elif a == ["radio", "wifi"]:
            out = b"enabled\n"
        elif a[:3] == ["-t", "-f", "NAME"]:
            out = ((self.active or "lo") + "\n").encode()
        elif a[:3] == ["-t", "-f", "NAME,TYPE"]:
            out = "".join(n + ":802-11-wireless\n" for _, n in self.saved).encode()
        elif a[:3] == ["-t", "-f", "UUID,TYPE,AUTOCONNECT-PRIORITY,TIMESTAMP,NAME"]:
            out = "".join(f"{u}:802-11-wireless:0:{9 - i}:{n}\n" for i, (u, n) in enumerate(self.saved)).encode()
        elif a[:2] == ["connection", "delete"]:
            if self.active == a[2]:
                self.active = None
        elif a[:3] == ["device", "wifi", "hotspot"]:
            self.active = HOT if WLAN0.exists() else None
        elif a[:3] == ["connection", "up", "uuid"]:
            rc = self.join() if WLAN0.exists() else 10
            self.active = a[3] if rc == 0 else None
        return subprocess.CompletedProcess(argv, rc, out, b"")

    def reloads(self):
        return sum(1 for a in self.argvs if a[:2] == [d.MODPROBE, "-r"])

    def ups(self):
        return sum(1 for a in self.argvs if a[-4:-1] == ["connection", "up", "uuid"])


def touch_mark(path):
    d_touch(path)
    os_utime(path, (CLOCK.now, CLOCK.now))


d_touch = d._touch_mark
real_touch = w.touch_runtime


def touch_runtime(path):
    real_touch(path)
    os_utime(path, (CLOCK.now, CLOCK.now))
    return path


w.touch_runtime = touch_runtime
answers, reboots = [], []


def dispatch(verb, params=None, timeout=120):
    try:
        with d.state_lock():
            r = {"ok": True, "result": d.VERBS[verb](params or {})}
    except d.Err as e:
        r = {"ok": False, "code": e.code}
    answers.append((verb, r))
    return r


def start(online=True, keep=False, **kw):
    if not keep:
        for p in run_net.iterdir():
            p.unlink()
    if online:
        touch_runtime(w.WIFI_WORKED_MARK)
    r = Radar(**kw)
    d.run = w.run = r
    d.connectivity_ok = lambda: (r.active not in (None, HOT), None)
    w.have_connectivity = lambda *a, **k: r.active not in (None, HOT)
    w.call_setupd = dispatch
    w.is_claimed = lambda: True
    w.wifi_wedged = lambda: False
    w.check_health = lambda: None
    answers.clear()
    reboots.clear()

    def reboot(why):
        reboots.append((CLOCK.now, why))
        if r.cured_by == "restart":
            r.refuses = False
        for p in run_net.iterdir():         # /run does not outlive a restart
            p.unlink()
        r.active = None
    w.watchdog_reboot = reboot
    for name in dir(w):
        if name.startswith("maybe_"):
            setattr(w, name, lambda *a, **k: None)
    return r


def live(seconds):
    """net-watchdog's loop over that long; when the radar came back, or None."""
    t0 = CLOCK.now
    while CLOCK.now - t0 < seconds:
        began = CLOCK.now
        w.main()
        if w.have_connectivity():
            return CLOCK.now - t0
        CLOCK.sleep(max(1, w.LOOP_S - (CLOCK.now - began)))
    return None


# ---- the outage, replayed ---------------------------------------------------------
r = start()
back = live(15 * 3600)
check(back is not None and back < 10 * 60 and r.reloads() == 1 and not reboots,
      "a chip that refuses to join, router up: back in %s s with one driver reload" % (back and int(back)))
check(not any(v == "hotspot_start" for v, _ in answers), "   before the setup network is even needed")

r = start(hotspot=True)
pathlib.Path(w.FAILCOUNT).write_text("40")
back = live(3600)
check(back is not None and r.reloads() == 1 and r.active == UUID,
      "and with the setup network already up, the next retry does it")

r = start(cured_by="restart")
back = live(15 * 3600)
check(back is not None and back < 15 * 60 and len(reboots) == 1 and r.reloads() == 1,
      "when the reload is no help the radar restarts, once, and is back")

# ---- no loop ------------------------------------------------------------------------
r = start(cured_by="nothing")
back = live(48 * 3600)
check(back is None and len(reboots) == 1,
      "when a restart is no help either, there is no second one in two days")
check(r.reloads() <= 50 and r.active == HOT,
      "   the driver is reloaded about hourly at most (%d) and the setup network is up" % r.reloads())
r = start(cured_by="nothing", online=False)
live(24 * 3600)
check(not reboots, "a network that has not worked since the last restart never causes one")

# ---- what is not a stuck chip ----------------------------------------------------------
r = start(router=False, refuses=True)
back = live(24 * 3600)
check(back is None and r.reloads() == 0 and not reboots, "a router that is off for a day: no reload, no restart")
r.router, r.refuses = True, False
check(live(3600) is not None and r.reloads() == 0, "   and when it is back the radar joins, as before")
r = start(refuses=False, password=False)
live(24 * 3600)
check(r.reloads() == 0 and not reboots, "nor for a password the router no longer takes")
r = start(journal_rc=1)
live(3 * 3600)
check(r.reloads() == 0 and not reboots, "nor when the journal can't be read")
r = start(brcm=False)
live(3 * 3600)
check(r.reloads() == 0 and not reboots, "nor on a WiFi chip of another make")

# ---- setupd's own limits -----------------------------------------------------------------
r = start(hotspot=True)
out = d.wifi_retry_saved(unclaimed=True)
check(r.reloads() == 0 and out["joined"] is None and r.active == HOT, "a radar nobody has set up is left alone")
r = start()
pathlib.Path(d.PENDING).write_text(json.dumps({"kind": "wifi", "ssid": "SomeNet"}))
out = d.wifi_retry_saved()
os.unlink(d.PENDING)
check(r.reloads() == 0 and out["refused"] and "confirmed" in out["why"], "so is one with a WiFi change to confirm")
r = start()
touch_mark(d.WIFI_RESET_MARK)
out = d.wifi_retry_saved()
check(r.reloads() == 0 and not out.get("stuck"), "a reset in the last ten minutes holds this one")
r = start(cured_by="nothing")
d.wifi_retry_saved()
check(os.path.exists(d.WIFI_REFUSED_MARK), "a reload that was no help is remembered")
r.refuses = False
d.wifi_retry_saved()
check(not os.path.exists(d.WIFI_REFUSED_MARK), "   and forgotten at the next join")
r = start(saved=((UUID, "fr-Home"), (UUID2, "fr-Other")))
out = d.wifi_retry_saved()
check(out["joined"] == "fr-Home" and r.ups() == 3, "with several networks saved, one is tried again after the reload")
r = start(hotspot=True, returns=False)
out = d.wifi_retry_saved()
check(out["reset"] == "driver" and not out["wlan0"] and not out["stuck"] and os.path.exists(d.WIFI_DRIVER_MARK),
      "a driver that does not come back is left to the check that loads it again (#111)")
live(20 * 60)
check(reboots and "driver" in reboots[0][1], "   which restarts the radar if it still won't")
r = start(cured_by="nothing", hotspot=True)
d.wifi_retry_saved()
check(all(isinstance(t, (int, float)) and t > 0 for t in r.timeouts), "every command has a timeout")

# ---- the gaps a review found (#240) ----------------------------------------------------------
r = start(cured_by="nothing", online=False)
d.wifi_retry_saved()
r.refuses, r.active = False, UUID            # NetworkManager gets back on by itself
w.main()
check(not os.path.exists(d.WIFI_REFUSED_MARK) and os.path.exists(w.WIFI_WORKED_MARK),
      "a rejoin made by anything else also clears the mark, so the next time is not an hour's wait")
r = start(cured_by="nothing", online=False)
w.have_connectivity = lambda *a, **k: True    # by cable
w.main()
check(not os.path.exists(w.WIFI_WORKED_MARK), "a cable is not the WiFi working, so it never leads to a restart")
r.active = HOT
w.main()
check(not os.path.exists(w.WIFI_WORKED_MARK), "   nor is the setup network")
for claimed, saved, who in ((False, ((UUID, "fr-Home"),), "a radar nobody has set up"), (True, (), "one with nothing saved")):
    for returns in (True, False):
        r = start(refuses=False, router=False, saved=saved, returns=returns)
        w.is_claimed = lambda: claimed
        d._touch_mark(d.WIFI_DRIVER_MARK)
        subprocess.run(["rm", "-rf", str(WLAN0), str(MODULE)], check=True)
        w.main()
        check((r.active == HOT and not reboots) if returns else len(reboots) == 1,
              who + (": a driver left unloaded by a join is loaded and the setup network comes up" if returns
                     else ": if it won't load, the radar restarts (the six-hour brake applies)"))

# ---- a join from the screen or a phone ------------------------------------------------------
r = start()
t0 = CLOCK.now
r.join()
check(d._join_stuck(t0) == "refused", "a join that the chip refuses is told from one the router refuses")
d._unstick_chip("refused")
check(r.reloads() == 1 and not r.refuses and not os.path.exists(d.WIFI_RESET_MARK),
      "   the driver is reloaded for it, without holding off net-watchdog's own reset")
r = start(refuses=False, password=False)
t0 = CLOCK.now
r.join()
check(d._join_stuck(t0) is None, "   a wrong password is not one")
src = (ROOT / "deploy" / "setupd.py").read_text()
check('if code not in WIFI_JOIN_OWN_REASONS or stuck == "refused":' in src,
      "   and if it still refuses, the reason given is the chip, not a missing network")

# ---- a network that is there but isn't seen (#92, 2026-10-28) ---------------------------------


class Blind(Radar):
    """A chip that misses its network until its radio is turned off and on."""
    blind, cycles, heals = True, 0, True

    def __call__(self, argv, timeout=45, **k):
        a = list(argv[1:])
        if a == ["radio", "wifi", "off"]:
            self.cycles += 1
            self.blind = not self.heals
        if a[2:5] == ["connection", "up", "uuid"] and self.blind and WLAN0.exists():
            self.argvs.append(list(argv))
            self.timeouts.append(timeout)
            return subprocess.CompletedProcess(argv, 10, b"", b"Error: The Wi-Fi network could not be found.\n")
        return super().__call__(argv, timeout=timeout, **k)


d.WIFI_UNSEEN_MARK = str(run_net / "wifi-unseen")
plain, Radar = Radar, Blind
r = start(refuses=False)
back = live(3600)
check(back is not None and back < 4 * 60 and r.cycles == 1 and r.reloads() == 0
      and not any(v == "hotspot_start" for v, _ in answers),
      "a network that isn't seen after a start: the radio is turned off and on, and it joins (%s s)" % (back and int(back)))
r = start(refuses=False)
r.heals = False
back = live(6 * 3600)
check(back is None and 2 <= r.cycles <= 13 and r.reloads() == 0 and not reboots and r.active == HOT,
      "one that really is away: at most every half hour (%d in six), and the setup network is up" % r.cycles)
r = start(refuses=False, hotspot=True)
out = d.wifi_retry_saved(unclaimed=True)
check(r.cycles == 0 and r.active == HOT, "never on a radar nobody has set up")
r = start(refuses=False)
pathlib.Path(d.PENDING).write_text(json.dumps({"kind": "wifi", "ssid": "SomeNet"}))
d.wifi_retry_saved()
os.unlink(d.PENDING)
check(r.cycles == 0, "nor with a WiFi change waiting to be confirmed")
Radar = plain

print("refused join checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
