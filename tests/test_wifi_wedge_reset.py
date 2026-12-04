#!/usr/bin/env python3
"""A WiFi chip that has stopped scanning is reset, not waited out (#111, 2026-12-04).

On a cold start the bench unit's onboard WiFi (BCM43455, brcmfmac) failed
its first join and then refused every scan, logging "brcmf_run_escan: error
(-52)" about once a second. Both of net-watchdog's "reconnecting wlan0"
repairs failed the same way, because the chip could not scan; only raising
the setup network, seven minutes in, reset it, and the unit was off its home
network for 13 minutes.

Now the repair step reads the kernel log, and when the chip is refusing to
scan it has setupd reset the WiFi (a new changing verb, wifi_reset, under the
change lock) before trying the saved networks, from the first failed check.
setupd checks the evidence again itself, turns the radio off and on first,
reloads the driver only when the scan errors carry on, allows one reset every
ten minutes, and never resets while the setup network is up.

Run: python3 tests/test_wifi_wedge_reset.py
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


w = load("netwd_wedge", "net-watchdog.py")
d = load("setupd_wedge", "setupd.py")
HOT = d.HOTSPOT_PROFILE
tmp = pathlib.Path(tempfile.mkdtemp())
d.PRIVATE_DIR = str(tmp)
d.HOTSPOT_PSK = str(tmp / "hotspot-psk")
d.LOCK = str(tmp / "setupd.lock")
d.PENDING = str(tmp / "pending.json")
d.WIFI_RESET_MARK = str(tmp / "run-net" / "wifi-reset")
d.WIFI_DRIVER_MARK = str(tmp / "run-net" / "wifi-driver-reloaded")
d.SYS_MODULE = str(tmp / "sys" / "module")
d.SYS_NET = str(tmp / "sys" / "net")
w.SYS_NET = d.SYS_NET
w.WIFI_DRIVER_MARK = d.WIFI_DRIVER_MARK


class FakeClock:
    """setupd's clock, alone: sleeping moves it on at once, and the fake
    kernel log is stamped from it, so a window of "the last N seconds" means
    what it says. Everything else in the time module is the real one."""

    def __init__(self):
        self.now = 1_800_000_000.0

    def time(self):
        return self.now

    def sleep(self, s):
        self.now += s

    def __getattr__(self, name):
        return getattr(time, name)


CLOCK = FakeClock()
d.time = CLOCK

# What the bench unit's kernel logged, with the name of its network and its
# addresses left out.
FIRST_JOIN = [
    "brcmfmac: brcmf_cyw_notify_ext_auth_req: Ext Auth request to supplicant failed (-22)",
    "brcmfmac: brcmf_fweh_event_worker: event handler failed (187)",
]
SCAN_FAILED = ["brcmfmac: brcmf_run_escan: error (-52)",
               "brcmfmac: brcmf_cfg80211_scan: scan error (-52)"]
WEDGE_LINES = FIRST_JOIN + SCAN_FAILED * 15
NORMAL_LINES = [
    "brcmfmac: brcmf_fw_alloc_request: using brcm/brcmfmac43455-sdio for chip BCM4345/6",
    "brcmfmac: brcmf_c_preinit_dcmds: Firmware: BCM4345/6 wl0: <version> FWID 01-<id>",
    "brcmfmac: brcmf_vif_set_mgmt_ie: vndr ie set error : -52",       # the hotspot coming down
    "brcmfmac: brcmf_vif_set_mgmt_ie: vndr ie set error : -52",
    "cfg80211: Loading compiled-in X.509 certificates for regulatory database",
    "hwmon hwmon1: Undervoltage detected!",
    "IPv6: ADDRCONF(NETDEV_CHANGE): wlan0: link becomes ready",
] * 3


class FakeSys:
    """nmcli, iw, journalctl and modprobe, and /sys's view of the driver.

    The kernel log is a list of (time, line). A wedged chip had 15 scans
    fail in the half minute before the test starts, and from then on, while
    the radio is on and wlan0 is there, NetworkManager's own scans fail
    once a second (`autoscan`) and so does every `iw ... scan trigger`,
    until whatever fixes it. `on_fails` is how many `nmcli radio wifi on`
    fail before one works; `scan_busy` how many scan triggers are answered
    busy first; `unload_s` how long the driver takes to go away, scanning
    (and failing) all the while."""

    def __init__(self, wedged=True, radio_fixes=True, driver_fixes=True, driver_returns=True,
                 hotspot=False, stations=0, nm_rc=0, journal_rc=0, holders=("brcmfmac_cyw",),
                 autoscan=True, on_fails=0, radio=True, scan_busy=0, unload_s=0,
                 wlan0=True, module=True):
        self.wedged = wedged
        self.radio_fixes = radio_fixes
        self.driver_fixes = driver_fixes
        self.driver_returns = driver_returns
        self.hotspot = hotspot
        self.stations = stations
        self.nm_rc = nm_rc
        self.journal_rc = journal_rc
        self.autoscan = autoscan
        self.on_fails = on_fails
        self.radio = radio
        self.scan_busy = scan_busy
        self.unload_s = unload_s
        self.argvs = []
        self.timeouts = []
        t0 = CLOCK.now
        self.log = [(t0 - 100 + i, l) for i, l in enumerate(NORMAL_LINES)]
        if wedged:
            self.log += [(t0 - 31, l) for l in FIRST_JOIN]
            self.log += [(t0 - 30 + 2 * i, l) for i in range(15) for l in SCAN_FAILED]
        self.ticked = t0
        self.mod = pathlib.Path(d.SYS_MODULE) / "brcmfmac"
        self.wlan0 = pathlib.Path(d.SYS_NET) / "wlan0"
        for p in (pathlib.Path(d.SYS_MODULE), pathlib.Path(d.SYS_NET)):
            if p.exists():
                subprocess.run(["rm", "-rf", str(p)], check=True)
        pathlib.Path(d.SYS_NET).mkdir(parents=True)
        pathlib.Path(d.SYS_MODULE).mkdir(parents=True)
        if module:
            (self.mod / "holders").mkdir(parents=True)
            for h in holders:
                (self.mod / "holders" / h).mkdir()
        if wlan0:
            self.wlan0.mkdir()

    def scanning_fails(self):
        return self.wedged and self.radio and self.wlan0.exists()

    def tick(self):
        """NetworkManager's scans since the last look, failing if wedged."""
        if self.autoscan and self.scanning_fails():
            t = self.ticked + 1
            while t <= CLOCK.now:
                self.log += [(t, l) for l in SCAN_FAILED]
                t += 1
        self.ticked = CLOCK.now

    def __call__(self, argv, timeout=None, **k):
        self.tick()
        self.argvs.append(list(argv))
        self.timeouts.append(timeout)
        out, err, rc = b"", b"", 0
        if argv[0] in ("journalctl", d.JOURNALCTL):
            rc = self.journal_rc
            window = int(argv[argv.index("--since") + 1].lstrip("-").rstrip("s"))
            out = "\n".join(l for t, l in self.log if t > CLOCK.now - window).encode()
        elif argv[0] == d.IW and argv[-1] == "trigger":
            if not (self.radio and self.wlan0.exists()):
                rc, err = 240, b"command failed: Network is down (-100)\n"
            elif self.scan_busy > 0:
                self.scan_busy -= 1
                rc, err = 240, b"command failed: Device or resource busy (-16)\n"
            elif self.wedged:
                self.log += [(CLOCK.now, l) for l in SCAN_FAILED]
                rc, err = 204, b"command failed: Invalid exchange (-52)\n"
        elif argv[0] == d.IW:
            out = "".join("Station 02:00:00:00:00:%02x (on wlan0)\n" % i
                          for i in range(self.stations)).encode()
        elif argv[0] == d.MODPROBE:
            if argv[1:2] == ["-r"]:
                if not self.mod.exists():
                    rc = 1
                else:
                    CLOCK.sleep(self.unload_s)
                    self.tick()
                    if self.wlan0.exists():
                        self.wlan0.rmdir()
                    subprocess.run(["rm", "-rf", str(self.mod)], check=True)
            elif self.driver_returns:
                if self.driver_fixes:
                    self.wedged = False
                (self.mod / "holders" / "brcmfmac_cyw").mkdir(parents=True, exist_ok=True)
                self.wlan0.mkdir(exist_ok=True)
            else:
                rc = 1
        elif argv[0] == d.NMCLI:
            a = argv[1:]
            if a[:4] == ["-t", "-f", "NAME", "connection"]:
                rc = self.nm_rc
                out = ((HOT + "\n") if self.hotspot else "netplan-wlan0-<home-wifi>\n").encode()
            elif a == ["radio", "wifi"]:
                out = b"enabled\n" if self.radio else b"disabled\n"
            elif a == ["radio", "wifi", "off"]:
                self.radio = False
            elif a == ["radio", "wifi", "on"]:
                if self.on_fails > 0:
                    self.on_fails -= 1
                    rc = 1
                else:
                    self.radio = True
                    if self.radio_fixes:
                        self.wedged = False
        return subprocess.CompletedProcess(argv, rc, out, err)

    def did(self, *prefix):
        return [i for i, a in enumerate(self.argvs) if a[:len(prefix)] == list(prefix)]

    def touched(self):
        """Anything that changes the radio or the driver, or asks for a scan."""
        return [a for a in self.argvs if a[0] == d.MODPROBE
                or (a[1:3] == ["radio", "wifi"] and len(a) > 3)
                or (a[0] == d.IW and a[-1] == "trigger")]


def fresh(keep_marker=False, keep=(), **kw):
    """A new FakeSys in place of every command; setupd's marks are cleared
    unless kept (keep_marker for the rate limit's, keep for the others)."""
    marks = [d.WIFI_DRIVER_MARK, d.wifi_radio_mark()] + ([] if keep_marker else [d.WIFI_RESET_MARK])
    for mark in marks:
        if mark not in keep and os.path.lexists(mark):
            os.unlink(mark)
    fs = FakeSys(**kw)
    d.run = fs
    w.run = fs
    return fs


# ---- detection from the kernel log ------------------------------------------------
fs = fresh(wedged=True)
check(w.wifi_scan_errors(150) == 30 and d.wifi_scan_errors(150) == 30,
      "the scan errors are counted from the kernel log, both lines of each failed scan")
check(w.wifi_wedged(), "and that many mean the chip is wedged")
check(any(a[:2] == ["journalctl", "-k"] and "-150s" in a for a in fs.argvs),
      "from this boot's kernel log, over the window asked for")
fs = fresh(wedged=False)
check(w.wifi_scan_errors(150) == 0 and not w.wifi_wedged(),
      "normal kernel lines are no evidence, the hotspot's own 'vndr ie set error : -52' included")
check(not any(w.WIFI_SCAN_ERROR.search(l) for l in WEDGE_LINES[:2]),
      "nor is the failed external auth on its own: only scans that fail are counted")
fs = fresh(wedged=True, journal_rc=1)
check(w.wifi_scan_errors(150) is None and not w.wifi_wedged() and d.wifi_scan_errors(150) is None,
      "a kernel log that can't be read is no evidence")
check(w.WIFI_SCAN_ERROR.pattern == d.WIFI_SCAN_ERROR.pattern
      and w.WIFI_WEDGE_MIN_ERRORS == d.WIFI_WEDGE_MIN_ERRORS,
      "net-watchdog and setupd look for the same thing")
w2 = load("netwd_wedge_consts", "net-watchdog.py")
d2 = load("setupd_wedge_consts", "setupd.py")
check(w2.WIFI_DRIVER_MARK == d2.WIFI_DRIVER_MARK and w2.SYS_NET == d2.SYS_NET,
      "and agree on where the driver-reload mark and the network devices are")
check(d.WIFI_WEDGE_WINDOW_S >= w.WIFI_WEDGE_WINDOW_S >= w.LOOP_S,
      "the window covers the time since the last check")

# ---- setupd's reset: least first, then the driver -----------------------------------
fs = fresh(wedged=True, radio_fixes=True)
r = d.wifi_reset()
off, on = fs.did(d.NMCLI, "radio", "wifi", "off"), fs.did(d.NMCLI, "radio", "wifi", "on")
check(r.get("reset") == "radio" and r.get("scanning") and r.get("errors") == 30,
      "a radio off and on that clears it is the whole reset")
check(off and on and off[0] < on[0] and not fs.did(d.MODPROBE),
      "   the radio goes off, then on, and the driver is left alone")
check(os.path.isfile(d.WIFI_RESET_MARK), "   and the reset is noted for the rate limit")

fs = fresh(wedged=True, radio_fixes=False, driver_fixes=True)
r = d.wifi_reset()
rm, load_ = fs.did(d.MODPROBE, "-r"), fs.did(d.MODPROBE, "brcmfmac")
check(r.get("reset") == "driver" and r.get("wlan0") is True and r.get("scanning") is True,
      "when the scan errors carry on after the radio, the driver is reloaded and that clears it")
check(rm and fs.argvs[rm[0]] == [d.MODPROBE, "-r", "brcmfmac_cyw", "brcmfmac"],
      "   the Infineon module that holds brcmfmac is unloaded with it")
check(load_ and on and on[0] < rm[0] < load_[0], "   only after the radio, and loaded again after the unload")
check(any(a == [d.IW, "dev", "wlan0", "scan", "trigger"] for a in fs.argvs),
      "   the chip itself is asked for a scan before judging")

fs = fresh(wedged=True, radio_fixes=False, driver_fixes=False)
r = d.wifi_reset()
check(r.get("reset") == "driver" and r.get("wlan0") is True and r.get("scanning") is False,
      "a reload that does not help says so")

fs = fresh(wedged=True, radio_fixes=False, driver_returns=False)
r = d.wifi_reset()
check(r.get("reset") == "driver" and r.get("wlan0") is False and len(fs.did(d.MODPROBE, "brcmfmac")) == 2,
      "when wlan0 does not come back the driver is loaded once more, and the answer says it is gone")

fs = fresh(wedged=True, radio_fixes=False, holders=("brcmfmac_cyw", "brcmfmac_wcc", "evil", "brcmfmac_"))
d.wifi_reset()
rm = fs.did(d.MODPROBE, "-r")
check(rm and fs.argvs[rm[0]] == [d.MODPROBE, "-r", "brcmfmac_cyw", "brcmfmac_wcc", "brcmfmac"],
      "only brcmfmac_* holders are unloaded; any other name is never passed to modprobe")

# ---- judging the reset by what happened after it ---------------------------------------
fs = fresh(wedged=True, radio_fixes=True)
before = d.wifi_scan_errors(d.WIFI_WEDGE_WINDOW_S)
r = d.wifi_reset()
check(r.get("reset") == "radio" and not fs.did(d.MODPROBE)
      and d.wifi_scan_errors(d.WIFI_WEDGE_WINDOW_S) >= before >= d.WIFI_WEDGE_MIN_ERRORS,
      "the errors from before the reset, still inside the window, do not count against the radio")

fs = fresh(wedged=True, radio_fixes=False, autoscan=False)
r = d.wifi_reset()
check(r.get("reset") == "driver" and fs.did(d.MODPROBE, "brcmfmac") and r.get("scanning") is True,
      "a quiet kernel log is not taken for a fixed chip: the chip refusing the scan asked of it "
      "still has the driver reloaded")

fs = fresh(wedged=True, radio_fixes=True, scan_busy=2)
r = d.wifi_reset()
check(r.get("reset") == "radio" and not fs.did(d.MODPROBE)
      and len(fs.did(d.IW, "dev", "wlan0", "scan", "trigger")) == 3,
      "a scan answered busy is asked for again, not taken for a wedged chip")

fs = fresh(wedged=True, radio_fixes=True, scan_busy=99)
r = d.wifi_reset()
check(r.get("reset") == "driver" and len(fs.did(d.IW, "dev", "wlan0", "scan", "trigger")) >= d.WIFI_SCAN_TRIES,
      "and a scan never accepted is no answer, so the driver is reloaded")

fs = fresh(wedged=True, radio_fixes=False, driver_fixes=True, unload_s=8)
r = d.wifi_reset()
check(r.get("reset") == "driver" and r.get("scanning") is True,
      "scans that failed while the old driver was going away do not count against the new one")

# ---- the radio always comes back on ----------------------------------------------------
fs = fresh(wedged=True, radio_fixes=True, on_fails=1)
r = d.wifi_reset()
check(r.get("reset") == "radio" and fs.radio and len(fs.did(d.NMCLI, "radio", "wifi", "on")) == 2
      and not os.path.lexists(d.wifi_radio_mark()),
      "a `radio wifi on` that fails is tried again until the radio says it is on")

fs = fresh(wedged=True, radio_fixes=False, on_fails=99)
r = d.wifi_reset()
check(r.get("radio") is False and r.get("scanning") is False and not fs.radio
      and os.path.lexists(d.wifi_radio_mark()),
      "when it never comes on the answer says so, and the mark that it is off is kept")
fs.on_fails = 0
check(d.wifi_retry_saved().get("tried") == 0 and fs.radio and not os.path.lexists(d.wifi_radio_mark()),
      "   the next retry of the saved networks turns it on")
fs = fresh(wedged=False, radio=False, keep=(d.wifi_radio_mark(),))
d._touch_mark(d.wifi_radio_mark())
d.ensure_wifi_radio()
check(fs.radio and not os.path.lexists(d.wifi_radio_mark()),
      "   and so does setupd's next start, when a reset was cut short (the mark is on disk)")
check(d.wifi_radio_mark().startswith(d.PRIVATE_DIR + os.sep), "   on disk, in setupd's own directory")
fs = fresh(wedged=False, radio=False)
d.ensure_wifi_radio()
check(not fs.radio and not fs.touched(), "a radio the owner turned off is left off at a start")
d.hotspot_start()
check(fs.radio, "but raising the setup network turns it on, as the network needs it")
fs = fresh(wedged=False, radio=False)
d.wifi_retry_saved()
check(fs.radio, "and so does a retry of the saved networks")

# ---- a reload whose load failed is tried again -----------------------------------------
fs = fresh(wedged=True, radio_fixes=False, driver_returns=False)
r = d.wifi_reset()
check(r.get("wlan0") is False and not os.path.isdir(fs.mod) and os.path.lexists(d.WIFI_DRIVER_MARK),
      "a reload that never loads leaves no driver, and a mark that this boot reloaded it")
fs.driver_returns = True
r = d.wifi_reset()
check(r.get("reset") == "load" and r.get("wlan0") is True and fs.wlan0.exists(),
      "   the next ask loads it again, rather than refusing a unit with no brcmfmac loaded")
fs = fresh(wedged=False, wlan0=False, module=False)
r = d.wifi_reset()
check(r.get("reset") is None and not fs.touched(),
      "with no wlan0 and no reload this boot, setupd leaves the driver alone")

# ---- when no reset is due ---------------------------------------------------------------
fs = fresh(wedged=False)
r = d.wifi_reset()
check(r.get("reset") is None and not fs.touched() and not os.path.exists(d.WIFI_RESET_MARK),
      "with no scan errors setupd does nothing, whoever asks")
fs = fresh(wedged=True, journal_rc=1)
check(d.wifi_reset().get("reset") is None and not fs.touched(), "nor when the kernel log can't be read")
fs = fresh(wedged=True, hotspot=True, stations=1)
r = d.wifi_reset()
check(r.get("reset") is None and not fs.touched() and "setup network" in r.get("why", ""),
      "never while the setup network is up with a phone on it")
fs = fresh(wedged=True, hotspot=True, stations=0)
check(d.wifi_reset().get("reset") is None and not fs.touched(),
      "nor while it is up at all: an unclaimed unit's setup, and AP mode resets the chip anyway")
fs = fresh(wedged=True, nm_rc=8)
check(d.wifi_reset().get("reset") is None and not fs.touched(),
      "nor when NetworkManager can't say whether it is up")
pathlib.Path(d.PENDING).write_text(json.dumps({"kind": "wifi", "ssid": "SomeNet"}))
fs = fresh(wedged=True)
check(d.wifi_reset().get("reset") is None and not fs.touched(),
      "nor while a WiFi change waits to be confirmed")
os.unlink(d.PENDING)
fs = fresh(wedged=True)
subprocess.run(["rm", "-rf", os.path.join(d.SYS_MODULE, "brcmfmac")], check=True)
check(d.wifi_reset().get("reset") is None and not fs.touched(), "nor on a unit whose WiFi is not brcmfmac")

# ---- the rate limit -----------------------------------------------------------------------
fs = fresh(wedged=True, radio_fixes=True)
check(d.wifi_reset().get("reset") == "radio", "a first reset")
fs = fresh(wedged=True, radio_fixes=True, keep_marker=True)
r = d.wifi_reset()
check(r.get("reset") is None and "last reset" in r.get("why", "") and not fs.touched(),
      "a second within MIN_WIFI_RESET_INTERVAL_S is held, and nothing is touched")
old = CLOCK.time() - d.MIN_WIFI_RESET_INTERVAL_S - 5
os.utime(d.WIFI_RESET_MARK, (old, old))
fs = fresh(wedged=True, radio_fixes=True, keep_marker=True)
check(d.wifi_reset().get("reset") == "radio", "once the interval has passed it may reset again")
check(600 <= d.MIN_WIFI_RESET_INTERVAL_S <= 3600, "at most one reset every ten minutes or more")

os.unlink(d.WIFI_RESET_MARK)
victim = tmp / "victim"
victim.write_text("keep")
os.symlink(victim, d.WIFI_RESET_MARK)
os.utime(d.WIFI_RESET_MARK, (old, old), follow_symlinks=False)
fs = fresh(wedged=True, keep_marker=True)
check(d.wifi_reset().get("reset") == "radio" and victim.read_text() == "keep" and not os.path.islink(d.WIFI_RESET_MARK)
      and os.path.isfile(d.WIFI_RESET_MARK),
      "a link at the marker's name is replaced, never written through")

# ---- the verb, under the change lock ---------------------------------------------------------
calls = []


def dispatch(verb, params=None, timeout=120):
    """setupd's Handler, without the socket: a changing verb under the lock."""
    calls.append(verb)
    try:
        if verb in d.MUTATING:
            with d.state_lock():
                result = d.VERBS[verb](params or {})
        else:
            result = d.VERBS[verb](params or {})
        return {"ok": True, "result": result}
    except d.Err as e:
        return {"ok": False, "code": e.code}


check("wifi_reset" in d.VERBS and "wifi_reset" in d.MUTATING,
      "wifi_reset is a verb, and a changing one, run under the change lock")
fs = fresh(wedged=True)
w.call_setupd = dispatch
with d.state_lock():                    # the panel or a phone part-way through a change
    got = w.reset_wifi()
check(got is None and not fs.touched(), "with another change in progress it is answered busy and nothing is touched")
got = w.reset_wifi()
check(got and got.get("reset") == "radio", "and asked again later, it resets")

fs = fresh(wedged=True, radio_fixes=False, driver_returns=False)
d.wifi_reset()
check(fs.timeouts and all(isinstance(t, (int, float)) and t > 0 for t in fs.timeouts),
      "every command setupd runs for it has a timeout")
check(w.WIFI_RESET_TIMEOUT_S > d.wifi_reset_worst_s(),
      "net-watchdog waits longer for the answer than the slowest reset takes")
check(d.MODPROBE.startswith("/") and d.JOURNALCTL.startswith("/"), "by absolute path")

# ---- net-watchdog calls it at the repair step ------------------------------------------------
w.STATE_DIR = str(tmp)
w.PENDING = str(tmp / "pending.json")
w.HOTSPOT_SINCE = str(tmp / "hotspot-since")
counts, reboots = [], []
w.check_health = lambda: None
w.write_failcount = lambda n: counts.append(n)
w.touch_runtime = lambda p: None
w.have_connectivity = lambda *a, **k: False
w.saved_wifi_networks = lambda: 1
w.watchdog_reboot = lambda why: reboots.append(why)


def retry(unclaimed=False):
    calls.append("retry")
    return False


w.retry_known_networks = retry


def main_with(failcount, wedged=True, hotspot=False, claimed=True, **kw):
    fs = fresh(wedged=wedged, hotspot=hotspot, **kw)
    w.call_setupd = dispatch
    w.hotspot_active = lambda: hotspot
    w.is_claimed = lambda: claimed
    w.read_failcount = lambda: failcount
    calls.clear()
    counts.clear()
    reboots.clear()
    w.main()
    return fs


fs = main_with(0, wedged=True)
check(calls == ["wifi_reset", "retry"] and fs.did(d.NMCLI, "radio", "wifi", "on"),
      "claimed, first failed check, chip wedged: reset at once, then the saved networks tried")
fs = main_with(0, wedged=False)
check(calls == [] and not fs.touched(), "first failed check with the chip scanning: it still waits")
fs = main_with(1, wedged=False)
check(calls == ["retry"] and not fs.touched(), "a repair with the chip scanning only reconnects, as before")
fs = main_with(2, wedged=True)
check(calls == ["wifi_reset", "retry"], "a later repair with the chip wedged resets before reconnecting")
fs = main_with(2, wedged=True, keep_marker=True)
check(calls == ["wifi_reset", "retry"] and not fs.touched(),
      "   and the next one, inside the interval, is held by setupd but still reconnects")
fs = main_with(3, wedged=True)
check(calls == ["hotspot_start"] and not fs.touched(),
      "at AP_AFTER_FAILS the hotspot comes up as before (AP mode resets the chip itself)")
fs = main_with(7, wedged=True, hotspot=True)
check("wifi_reset" not in calls and not fs.touched(), "with the hotspot up no reset is asked for")
fs = main_with(0, wedged=True, claimed=False)
check(calls == ["hotspot_start"] and not fs.touched(), "an unclaimed unit is left to its setup network")
fs = main_with(0, wedged=True, journal_rc=1)
check(calls == [] and not fs.touched(), "an unreadable kernel log is no reason to reset")
d._touch_mark(d.WIFI_DRIVER_MARK)
fs = main_with(5, wedged=False, wlan0=False, module=False, keep=(d.WIFI_DRIVER_MARK,))
check(calls == ["wifi_reset", "hotspot_start"] and fs.did(d.MODPROBE, "brcmfmac") and not reboots,
      "no wlan0 after an earlier reload: the driver is loaded again at the next check, "
      "past AP_AFTER_FAILS too, and then the hotspot")
d._touch_mark(d.WIFI_DRIVER_MARK)
fs = main_with(5, wedged=False, wlan0=False, module=False, driver_returns=False,
               keep=(d.WIFI_DRIVER_MARK,))
check(calls == ["wifi_reset"] and len(reboots) == 1, "   and if it still won't load, the brake-limited reboot")
fs = main_with(1, wedged=True, radio_fixes=False, driver_returns=False)
check(calls == ["wifi_reset"] and len(reboots) == 1 and "driver" in reboots[0],
      "when the reloaded driver leaves no wlan0, the brake-limited reboot is asked for")

# ---- the services can do it ------------------------------------------------------------------
for unit in ("stratoscan-netwatchdog.service", "stratoscan-setupd.service"):
    text = (ROOT / "deploy" / unit).read_text()
    check(not any(k in text for k in ("ProtectKernelModules", "CapabilityBoundingSet",
                                       "SystemCallFilter", "ProtectKernelLogs")),
          f"{unit} keeps no sandboxing that would stop journalctl -k or modprobe (OTA never ships units)")

print("WiFi wedge reset checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
