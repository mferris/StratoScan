#!/usr/bin/env python3
"""A fluid first-run setup (#112, with #111; 2026-12-05).

A new unit could not join its home WiFi from the setup page or the panel:
  - setupd sent ONE ping to the router straight after `nmcli connection up`
    and rolled the join back when it went unanswered;
  - the setup page, on the radar's setup network, joined and then tried to
    confirm, which it never could once the radar left that network, and
    net-watchdog then rolled back any unconfirmed join at its next tick,
    whatever its deadline;
  - the panel asked for the admin password before the WiFi password.

These check, with nmcli, ping, ip and journalctl stood in for:
  - setupd waits for the router (gateway_answers), and only a ping out of
    wlan0 or the router's neighbor entry counts;
  - `nmcli connection up` is bounded, and its timeout rolls back cleanly;
  - a join can keep itself (confirm) in the same call;
  - a failed join goes back to the setup network once, not twice, and a
    rollback to a home network waits for its router as patiently;
  - a chip that wedges during a join is reset and the join tried once more;
  - net-watchdog leaves an unconfirmed join alone until its deadline;
  - setup-server runs every self-keeping join in the background, one at a
    time, records its outcome without the network's name for the screen and
    hello, and locks its state file against its own threads;
  - the panel, the setup page and the app's sides of it.

Run: python3 tests/test_fluid_setup.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


d = load("setupd_fluid", "setupd.py")
tmp = pathlib.Path(tempfile.mkdtemp())
d.STATE_DIR = str(tmp / "state")
d.PENDING = str(tmp / "state" / "pending.json")
os.makedirs(d.STATE_DIR)
N = d.NMCLI
C = d.CANDIDATE_PROFILE


def done(argv, rc=0, out=b"", err=b""):
    return subprocess.CompletedProcess(argv, rc, out, err)


# ---- gateway_answers: patient, and only two kinds of answer ---------------------------
class Clock:
    def __init__(self):
        self.t = 1000.0

    def mono(self):
        return self.t

    def sleep(self, s):
        self.t += s


def gw_world(pings, neigh=b"", addr=b"IP4.ADDRESS[1]:192.168.1.23/24\n", gw=b"IP4.GATEWAY:192.168.1.23\n"):
    """A run() that answers ping from the list `pings` (True = answered)."""
    seen = []
    clock = Clock()
    d.time.monotonic = clock.mono
    d.time.sleep = clock.sleep
    pings = list(pings)

    def run(argv, timeout=30, check=False, input_bytes=None):
        seen.append(list(argv))
        clock.t += 0.1
        if argv[0] == N and "IP4.ADDRESS" in argv:
            return done(argv, out=addr)
        if argv[0] == N and "IP4.GATEWAY" in argv:
            return done(argv, out=gw)
        if argv[0] == "/bin/ping":
            clock.t += 2
            return done(argv, rc=0 if (pings.pop(0) if pings else False) else 1)
        if argv[0] == d.IP:
            return done(argv, out=neigh)
        raise AssertionError("not expected: %r" % (argv,))
    d.run = run
    return seen, clock


seen, _ = gw_world([False, False, True])
check(d.gateway_answers() == (True, None), "first two pings lost, the third answered: the join stands")
pings = [a for a in seen if a[0] == "/bin/ping"]
check(len(pings) == 3 and all(a[1:3] == ["-I", "wlan0"] for a in pings),
      "every ping goes out of wlan0, not whatever link a cable gives")
check(not any("CONNECTIVITY" in a for a in seen), "NetworkManager's CONNECTIVITY is never asked (it says full with no router)")
seen, _ = gw_world([], neigh=b"192.168.1.23 dev wlan0 REACHABLE\n")
check(d.gateway_answers() == (True, None), "a router that drops pings but answers the kernel's ARP counts (REACHABLE)")
gw_world([], neigh=b"192.168.1.23 dev wlan0 STALE\n")
check(d.gateway_answers()[0] is False, "an old (STALE) entry is not an answer")
seen, clock = gw_world([])
start = clock.t
check(d.gateway_answers() == (False, "wifi_gateway_unreachable"), "30 s of silence: the router did not answer")
check(d.GATEWAY_WAIT_S <= clock.t - start <= d.GATEWAY_WAIT_S + 15 and d.GATEWAY_WAIT_S == 30,
      "after waiting about 30 s, not one ping (%.0f s)" % (clock.t - start))
_, clock = gw_world([True], addr=b"")
start = clock.t
check(d.gateway_answers() == (False, "wifi_no_ip"), "no address within 30 s: wifi_no_ip")
check(d.GATEWAY_ADDR_WAIT_S == 30 and 30 <= clock.t - start <= 45,
      "   after waiting about 30 s for DHCP, not 10 (#139) (%.0f s)" % (clock.t - start))


def slow_fields(addr_after, gw_after, pings=()):
    """A router whose DHCP gives the address `addr_after` s into the wait,
    and the gateway `gw_after` s after that (#139)."""
    seen, clock = gw_world(pings)
    inner, t0 = d.run, clock.t
    marks = {}

    def run(argv, timeout=30, check=False, input_bytes=None):
        if argv[0] == N and "IP4.ADDRESS" in argv:
            clock.t += 0.1
            if clock.t - t0 < addr_after:
                return done(argv, out=b"IP4.ADDRESS[1]:\n")
            marks.setdefault("addr", clock.t)
            return done(argv, out=b"IP4.ADDRESS[1]:192.168.1.23/24\n")
        if argv[0] == N and "IP4.GATEWAY" in argv:
            clock.t += 0.1
            if "addr" not in marks or clock.t - marks["addr"] < gw_after:
                return done(argv, out=b"IP4.GATEWAY:\n")
            marks.setdefault("gw", clock.t)
            return done(argv, out=b"IP4.GATEWAY:192.168.1.23\n")
        return inner(argv, timeout=timeout, check=check, input_bytes=input_bytes)
    d.run = run
    return seen, clock, marks


slow_fields(25, 25, pings=[True])
check(d.gateway_answers() == (True, None),
      "address at 25 s and gateway 25 s after it: each field has its own 30 s, so the join stands (#139)")
_, clock, marks = slow_fields(25, 0)
check(d.gateway_answers() == (False, "wifi_gateway_unreachable") and clock.t - marks["gw"] >= d.GATEWAY_WAIT_S,
      "a slow address does not shorten the router's wait: its 30 s start once the gateway is known (#139) (%.0f s)"
      % (clock.t - marks["gw"]))
gw_world([True], gw=b"IP4.GATEWAY:\n")
check(d.gateway_answers() == (False, "wifi_no_gateway"), "no gateway: wifi_no_gateway")
seen, _ = gw_world([True])
inner = d.run


def slow_show(argv, timeout=30, check=False, input_bytes=None):
    if argv[0] == N and "show" in argv:
        raise d.Err("timeout", "nmcli")
    return inner(argv, timeout=timeout, check=check, input_bytes=input_bytes)


d.run = slow_show
try:
    got = d.gateway_answers()
except d.Err:
    got = "escaped"
check(got == (False, "wifi_no_ip"),
      "nmcli device show timing out reads as no address yet, and never escapes past the join's rollback (final review)")


# ---- wifi_connect --------------------------------------------------------------------------
class World:
    """nmcli as wifi_connect and wifi_rollback use it."""

    def __init__(self, up=(0,), up_err=b"", gateway=((True, None),), wedged=(), active=None):
        self.argvs, self.up, self.up_err = [], list(up), up_err
        self.gateway, self.wedged = list(gateway), list(wedged)
        self.hotspots, self.resets, self.active = 0, 0, active
        d.run = self
        d.time.sleep = lambda s: None
        d.wifi_psk_by_keyfile = lambda profile, psk: True
        d.gateway_answers = lambda *a, **k: self.gateway.pop(0) if self.gateway else (False, "wifi_gateway_unreachable")
        d.connectivity_ok = lambda: (False, "wifi_no_ip")
        d.wifi_wedged_since = lambda t0: self.wedged.pop(0) if self.wedged else False
        d._reset_wifi_chip = self.reset
        d.hotspot_start = self.hotspot
        d._SECRETS.clear()

    def reset(self, mark=True):
        self.resets += 1
        self.marked = getattr(self, "marked", 0) + (1 if mark else 0)
        self.order = getattr(self, "order", []) + ["reset"]
        return {"reset": "radio"}

    def hotspot(self):
        self.hotspots += 1
        self.order = getattr(self, "order", []) + ["hotspot"]
        return {}

    def __call__(self, argv, timeout=30, check=False, input_bytes=None):
        self.argvs.append(list(argv))
        a = argv[1:]
        if a[:3] == ["-t", "-f", "UUID,TYPE,DEVICE,NAME"]:
            return done(argv, out=self.active or b"")
        if "up" in a and "connection" in a:
            r = self.up.pop(0) if self.up else 0
            if r == "timeout":
                raise d.Err("timeout", "nmcli")
            return done(argv, rc=r, err=self.up_err)
        return done(argv)


def join(*a, **k):
    try:
        return d.wifi_connect(*a, **k), None
    except d.Err as e:
        return None, e.code


w = World(active=b"0f0e0d0c-0b0a-4908-8706-050403020100:802-11-wireless:wlan0:fr-hotspot\n")
check(d.nm_active_wifi_uuid() is None, "on the setup network there is no home network to go back to")
w.active = b"0f0e0d0c-0b0a-4908-8706-050403020100:802-11-wireless:wlan0:fr-Home\n"
check(d.nm_active_wifi_uuid() == "0f0e0d0c-0b0a-4908-8706-050403020100", "on a home network, that one is")

w = World()
r, code = join("Home", "hunter22", confirm=True)
modify = [a for a in w.argvs if a[1:3] == ["connection", "modify"] and "connection.autoconnect" in a]
check(code is None and r["state"] == "ok" and modify and modify[-1][-1] == "fr-Home" and not os.path.exists(d.PENDING),
      "confirm: a join that works is kept in the same call, with nothing left to confirm")
ups = [a for a in w.argvs if "up" in a]
check(ups and ups[0][:3] == [N, "--wait", str(d.WIFI_UP_WAIT_S)], "nmcli is told how long to wait for the join")

w = World()
before = time.time()
r, code = join("Home", "hunter22")
rec = json.loads(pathlib.Path(d.PENDING).read_text())
check(code is None and r["state"] == "awaiting_confirm" and rec["deadline"] >= before + d.CONFIRM_WINDOW_S - 1,
      "without confirm, the browser's three minutes start when the join has worked")
# Side by side: the candidate's add has a "yes" of its own (ipv6.may-fail, #139).
check(not [a for a in w.argvs if any(a[i:i + 2] == ["connection.autoconnect", "yes"] for i in range(len(a)))],
      "and nothing is promoted yet")
os.unlink(d.PENDING)

w = World(up=["timeout"])
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_failed" and not os.path.exists(d.PENDING) and w.hotspots == 1,
      "nmcli timing out rolls back (no pending record left) and puts the setup network back")
check([a for a in w.argvs if a[1:3] == ["connection", "delete"] and a[-1] == C],
      "   deleting the candidate, which also ends an activation a killed nmcli left running")

w = World(up=[4], up_err=b"Error: Connection activation failed: Secrets were required, but not provided.")
r, code = join("Home", "", confirm=True)
check(code == "wifi_psk_required", "no password on a network that needs one says so, not 'wrong password'")
w = World(up=[4], up_err=b"Error: Connection activation failed: Secrets were required, but not provided.")
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_auth_failed", "a password that was refused is still wifi_auth_failed")

# NetworkManager's own "no address" (#139, 2026-12-13): with ipv4.may-fail no,
# a DHCP that never answers fails `connection up` with this text.
w = World(up=[4], up_err=b"Error: Connection activation failed: IP configuration could not be reserved "
                         b"(no available address, timeout, etc.).")
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_no_ip" and w.hotspots == 1, "NetworkManager's IP configuration failure is wifi_no_ip, and rolls back")
check(d._up_failure("error: connection activation failed: dhcp timeout", "hunter22") == "wifi_no_ip",
      "   so is a DHCP failure, whatever the case of the words")
check(d._up_failure("error: connection activation failed: secrets were required, but not provided", "x") == "wifi_auth_failed"
      and d._up_failure("error: connection activation failed: secrets were required, but not provided", "") == "wifi_psk_required",
      "   and a refused password is still a password problem, not wifi_no_ip")
check(d._up_failure("error: connection activation failed: something else", "x") == "wifi_failed",
      "   anything else is still wifi_failed")

w = World()
join("Home", "hunter22", confirm=True)
adds = [a for a in w.argvs if a[1:3] == ["connection", "add"]]


def has(argv, key, value):
    return any(argv[i] == key and argv[i + 1] == value for i in range(len(argv) - 1))


check(adds and all(has(a, "ipv4.may-fail", "no") and has(a, "ipv4.method", "auto")
                   and has(a, "ipv4.dhcp-timeout", str(d.WIFI_DHCP_TIMEOUT_S))
                   and has(a, "ipv6.method", "auto") and has(a, "ipv6.may-fail", "yes") for a in adds),
      "the candidate needs IPv4, so `up` cannot report it up on IPv6 alone; IPv6 may fail (#139)")
check(d.WIFI_DHCP_TIMEOUT_S < d.WIFI_UP_WAIT_S, "   DHCP gives up inside nmcli's wait, so NetworkManager says why")
promote = [a for a in w.argvs if a[1:3] == ["connection", "modify"] and "connection.autoconnect" in a]
# The strict settings are for the join only (#139, 2026-12-13): a saved
# network reconnects on NetworkManager's defaults, as it always has.
check(promote and has(promote[-1], "ipv4.may-fail", "yes") and has(promote[-1], "ipv4.dhcp-timeout", "0")
      and not any(k.startswith("ipv6.") for k in promote[-1]),
      "   promoting the profile puts NetworkManager's IPv4 defaults back, so reconnects are unchanged")

w = World(gateway=[(False, "wifi_gateway_unreachable")])
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_gateway_unreachable" and w.hotspots == 1 and w.resets == 0,
      "a router that never answers rolls back with that reason, and no chip reset without the wedge's signs")

class SlowShow(World):
    """NetworkManager too slow to answer `device show` just after the switch."""

    def __init__(self, **k):
        super().__init__(**k)

        def raises(*a, **kw):
            raise d.Err("timeout", "nmcli")
        d.gateway_answers = raises


w = SlowShow()
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_failed" and not os.path.exists(d.PENDING) and w.hotspots == 1
      and [a for a in w.argvs if a[1:3] == ["connection", "delete"] and a[-1] == C],
      "an Err from the router wait still rolls back: candidate deleted, pending cleared, setup network back (final review)")

# Back to the setup network once, not twice (no 'connection up' of its profile).
w = World(gateway=[(False, "wifi_gateway_unreachable")],
          active=b"0f0e0d0c-0b0a-4908-8706-050403020100:802-11-wireless:wlan0:fr-hotspot\n")
r, code = join("Home", "hunter22", confirm=True)
ups = [a for a in w.argvs if "up" in a]
check(len(ups) == 1 and ups[0][-1] == C and w.hotspots == 1,
      "from the setup network, a failed join raises it once, rather than bringing its profile up first")
# Back to a home network: as patient as a join.
w = World(gateway=[(False, "wifi_gateway_unreachable"), (True, None)],
          active=b"0f0e0d0c-0b0a-4908-8706-050403020100:802-11-wireless:wlan0:fr-Home\n")
r, code = join("Other", "hunter22", confirm=True)
ups = [a for a in w.argvs if "up" in a]
check(len(ups) == 2 and ups[1][-1] == "0f0e0d0c-0b0a-4908-8706-050403020100" and w.hotspots == 0,
      "a rollback to the home network waits for its router (gateway_answers), and stays there")

# ---- the chip wedging during a join (#111, #112) ------------------------------------------
w = World(up=[4, 0], wedged=[True, False])
r, code = join("Home", "hunter22", confirm=True)
check(code is None and w.resets == 1 and len([a for a in w.argvs if "up" in a]) == 2,
      "a wedge during the join: the chip is reset once and the join tried once more, and it works")
check(not [a for a in w.argvs if "wifi-sec.pmf" in a], "the WPA2-only retry stays off until checked on a bench unit")
w = World(up=[4, 4], wedged=[True, True])
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_chip_wedged" and w.resets == 2 and w.hotspots == 1 and w.order == ["reset", "reset", "hotspot"],
      "wedged again: the chip is reset once more BEFORE the rollback raises the setup network on it, "
      "and the screen is told the chip stopped responding (#112 review)")
check(getattr(w, "marked", 0) == 0,
      "a join's resets leave net-watchdog's interval mark alone, so its own reset can still step in")
w = World(up=[4, 4], wedged=[True, True],
          up_err=b"Error: Connection activation failed: Secrets were required, but not provided.")
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_auth_failed" and w.resets == 2,
      "a refused password stays 'wrong password' though the wedge's lines were logged too (SAE logs them)")
w = World(up=[4], wedged=[False])
r, code = join("Home", "hunter22", confirm=True)
check(code == "wifi_failed" and w.resets == 0, "a failure without the wedge's signs is not retried")

d.WIFI_WEDGE_RETRY_WPA2 = True
for sec, want in ((b"Home:WPA2 WPA3\n", True), (b"Home:WPA3\n", False)):
    w = World(up=[4, 0], wedged=[True, False])
    real_run = w.__call__

    def scanning(argv, timeout=30, check=False, input_bytes=None, sec=sec, real=real_run):
        if "SSID,SECURITY" in argv:
            w.argvs.append(list(argv))
            return done(argv, out=sec)
        return real(argv, timeout, check, input_bytes)
    d.run = scanning
    r, code = join("Home", "hunter22", confirm=True)
    pmf = [a for a in w.argvs if "wifi-sec.pmf" in a]
    scans = [a for a in w.argvs if "SSID,SECURITY" in a]
    check(bool(pmf) == want and scans and scans[0][-1] == "yes",
          ("with it on, a network offering WPA2 is retried as WPA2 only" if want
           else "and never a WPA3-only network") + ", after a fresh scan")
d.WIFI_WEDGE_RETRY_WPA2 = False

# wifi_wedged_since reads the kernel log since the join began
real = load("setupd_wedge", "setupd.py")
real.SYS_MODULE = str(tmp / "sys")
os.makedirs(tmp / "sys" / "brcmfmac")
asked = []


def journal(lines):
    def run(argv, timeout=30, check=False, input_bytes=None):
        asked.append(list(argv))
        return done(argv, out="\n".join(lines).encode())
    real.run = run


journal(["brcmfmac: brcmf_cyw_notify_ext_auth_req: ext_auth_req failed, err=-22"])
check(real.wifi_wedged_since(1765000000.4) and asked[-1][3] == "@1765000000",
      "the first association's ext_auth -22 since the join began is the wedge")
journal(["brcmfmac: brcmf_run_escan: error (-52)"] * 2)
check(not real.wifi_wedged_since(1), "two failed scans are not yet")
journal(["brcmfmac: brcmf_run_escan: error (-52)"] * 3)
check(real.wifi_wedged_since(1), "three are")
real.SYS_MODULE = str(tmp / "nosys")
check(not real.wifi_wedged_since(1), "no brcmfmac, no wedge")

# wifi_reset's own refusals are unchanged
real.SYS_MODULE = str(tmp / "sys")
real.read_pending = lambda: None
real.ensure_wifi_radio = lambda *a, **k: None
real._wlan0_present = lambda: True
real.hotspot_state = lambda: True
check(real.wifi_reset() == {"reset": None, "why": "the setup network is up"},
      "wifi_reset still refuses while the setup network is up (net-watchdog's path)")

# ---- net-watchdog leaves a join alone until its time is up ---------------------------------
wd = load("netwd_fluid", "net-watchdog.py")
now = 2_000_000_000.0
BOOT = "11111111-2222-3333-4444-555555555555"
rec = {"startedAt": now - 60, "deadline": now + 120, "bootId": BOOT}
check(not wd.pending_due(rec, now=now, boot_id=BOOT), "a record before its deadline is left alone")
check(wd.pending_due(dict(rec, deadline=now - 1), now=now, boot_id=BOOT), "after its deadline it is rolled back")
check(wd.pending_due(rec, now=now, boot_id="66666666-7777-8888-9999-000000000000"),
      "one from another boot is rolled back")
check(wd.pending_due({"startedAt": now - 60, "deadline": now + 120}, now=now, boot_id=BOOT),
      "and one with no boot id (an older setupd's)")
# A unit with no RTC cell, after a power cut mid-join: its clock comes back
# 40 minutes behind, so the record looks newer than the boot by the clock.
# The boot id says otherwise, at the first look (#112 review, 2026-12-05).
behind = now - 40 * 60
old_rec = {"startedAt": now - 30, "deadline": now + 150, "bootId": BOOT}
check(wd.pending_due(old_rec, now=behind + 60, booted=behind, boot_id="66666666-7777-8888-9999-000000000000"),
      "a record from before a power cut is rolled back at once though the clock came back behind")
check(not wd.pending_due(dict(rec, startedAt=now - 60), now=now, booted=now, boot_id=BOOT),
      "and this boot's record is not, though a clock set forward by NTP puts the boot after it")
check(wd.pending_due(dict(rec), now=now, booted=now - 30, boot_id=""),
      "without a readable boot id, the boot time still says which boot")
check(wd.pending_due({"ssid": "x"}, now=now, boot_id=BOOT) and wd.pending_due(None, now=now)
      and wd.pending_due({"startedAt": "x", "deadline": now + 5, "bootId": BOOT}, now=now, boot_id=BOOT),
      "so is one with no usable times")
check(wd.pending_due({"startedAt": now - wd.PENDING_MAX_AGE_S - 1, "deadline": now + 1e9, "bootId": BOOT},
                     now=now, boot_id=BOOT),
      "and one older than any join could be, whatever its deadline says")
bid = tmp / "boot_id"
bid.write_text(BOOT + "\n")
check(wd.current_boot_id(str(bid)) == BOOT and wd.current_boot_id(str(tmp / "none")) is None,
      "the boot id is the kernel's")
check(wd.PENDING_MAX_AGE_S > d.wifi_connect_worst_s() + d.CONFIRM_WINDOW_S,
      "a record outlives any join and its window (%d > %d s)"
      % (wd.PENDING_MAX_AGE_S, d.wifi_connect_worst_s() + d.CONFIRM_WINDOW_S))
stat = tmp / "stat"
stat.write_text("cpu  1 2 3\nbtime 1765000000\nprocesses 5\n")
check(wd.boot_time(str(stat)) == 1765000000.0, "the boot time is the kernel's btime")
main = (ROOT / "deploy" / "net-watchdog.py").read_text()
step1 = main[main.index("# 1. roll back anything left unconfirmed"):main.index("# 2. keep the device reachable")]
check("if pending_due(rec):" in step1 and step1.index("pending_due") < step1.index('call_setupd("wifi_rollback")'),
      "the watchdog's step 1 asks pending_due before rolling back")

# ---- setup-server: one join path for the screen, the setup network and the app --------------
ss = load("ss_fluid", "setup-server.py")
st_dir = tempfile.mkdtemp()
ss.STATE_DIR = st_dir
ss.STATE_FILE = os.path.join(st_dir, "setup.json")
ss.CLAIM_FILE = os.path.join(st_dir, "claim-code")

check(ss.WIFI_CONNECT_TIMEOUT_S > d.wifi_connect_worst_s(),
      "setup-server waits for setupd's join longer than its worst case (%d > %d s)"
      % (ss.WIFI_CONNECT_TIMEOUT_S, d.wifi_connect_worst_s()))
src = (ROOT / "deploy" / "setup-server.py").read_text()
check(all("timeout=WIFI_CONNECT_TIMEOUT_S" in m for m in re.findall(r'call_setupd\("wifi_connect".{0,200}', src, re.S)),
      "every wifi_connect asked of setupd has that limit")

gate = threading.Event()
calls = []


def fake_setupd(verb, params=None, timeout=120):
    calls.append((verb, params))
    if verb == "wifi_connect":
        gate.wait(10)
        return {"ok": False, "code": "wifi_gateway_unreachable"}
    if verb == "hotspot_info":
        return {"ok": True, "result": {"active": True, "address": "10.42.0.1"}}
    return {"ok": True, "result": {}}


ss.call_setupd = fake_setupd
ss.JOIN_DELAY_S = 0
ss.save_state({"schema": 1, "claimed": True, "password": ss.hash_password("hunter2hunter2")})
check(ss.start_join("Home", "hunter22", delay=0) is None, "a join starts")
check(ss.start_join("Other", "hunter22", delay=0) == "join_in_progress",
      "a second join while the first is running is refused with a reason")
pub = ss.join_public(ss.load_state())
check(pub["state"] == "joining" and "ssid" not in pub and "Home" not in json.dumps(pub),
      "what the screen and hello see says joining, without the network's name")
gate.set()
for _ in range(100):
    if ss.load_state()["join"]["state"] != "joining":
        break
    time.sleep(0.05)
st = ss.load_state()
wc = [p for v, p in calls if v == "wifi_connect"]
check(st["join"]["state"] == "failed" and st["join"]["code"] == "wifi_gateway_unreachable"
      and wc and wc[0].get("confirm") is True,
      "the background join asks setupd to keep the network itself, and records why it failed")
pub = ss.join_public(st)
check(pub["message"] == ss.FRIENDLY["wifi_gateway_unreachable"] and "30 seconds" in pub["message"]
      and "restart the router" in pub["message"], "with a plain message saying what to do next")
st["join"] = {"ssid": "Home", "state": "joining", "at": int(time.time()) - ss.JOIN_STALE_S - 5}
ss.save_state(st)
gate.clear()
check(ss.start_join("Home", "hunter22", delay=0) is None, "a 'joining' left from long ago doesn't block a new one")
gate.set()
for _ in range(100):
    if ss.load_state()["join"]["state"] != "joining":
        break
    time.sleep(0.05)
st = ss.load_state()
st["join"] = {"ssid": "Home", "state": "joining", "at": int(time.time())}
ss.save_state(st)
ss.forget_interrupted_join()
check(ss.load_state()["join"]["state"] == "failed" and ss.load_state()["join"]["code"] == "join_interrupted",
      "at start, a join the last run never finished is marked interrupted, so it can't block one")

# ... but not while setupd is still running it (#112 review, 2026-12-05)
world = {"pending": {"kind": "wifi", "ssid": "Home"}, "net": {"ssid": "StratoScan-Setup", "hotspotActive": True}}


def settle_setupd(verb, params=None, timeout=120):
    if verb == "pending":
        return {"ok": True, "result": world["pending"]}
    if verb == "net_status":
        return {"ok": True, "result": world["net"]}
    return {"ok": True, "result": {}}


sleeps = []


def settle_sleep(sec):
    sleeps.append(sec)
    if len(sleeps) == 2:            # setupd's join ends, and the radar is on Home
        world["pending"] = None
        world["net"] = {"ssid": "Home", "hotspotActive": False, "connectivity": "full"}


st = ss.load_state()
st["join"] = {"ssid": "Home", "state": "joining", "at": int(time.time())}
ss.save_state(st)
ss.forget_interrupted_join(setupd=settle_setupd, background=False)
check(ss.load_state()["join"]["state"] == "joining",
      "at start, a join setupd still holds (its pending record) stays 'joining', so nothing reports a failure")
check(ss.start_join("Other", "hunter22", delay=0) == "join_in_progress",
      "   and a new join is refused with a reason, not let through to setupd's 'busy'")
ss._settle_join_later("Home", settle_setupd, settle_sleep)
st = ss.load_state()
check(st["join"]["state"] == "ok" and st.get("steps", {}).get("wifi") is True and len(sleeps) == 2,
      "   once setupd lets go of it and the radar is on that network, it is recorded as joined")
world.update(pending=None, net={"ssid": "StratoScan-Setup", "hotspotActive": True})
st["join"] = {"ssid": "Home", "state": "joining", "at": int(time.time())}
ss.save_state(st)
ss.forget_interrupted_join(setupd=settle_setupd, background=False)
check(ss.load_state()["join"]["code"] == "join_interrupted",
      "   one that ended with the radar back on its setup network is interrupted (failed)")
ss.call_setupd = fake_setupd

# A failure is old news once the radar is online anyway (#112 review, 2026-12-05)
old_fail = {"ssid": "Home", "state": "failed", "code": "wifi_auth_failed", "at": int(time.time()) - ss.JOIN_FAILED_SHOWN_S - 5}
online = {"ssid": "Home", "hotspotActive": False, "connectivity": "full"}
check(ss.join_public({"join": old_fail}, online) is None,
      "an old failure is not shown on a radar that is on a network now (a watchdog retry, a cable)")
check(ss.join_public({"join": old_fail}, {"ssid": None, "hotspotActive": False, "connectivity": "full"}) is None,
      "   nor on one on a cable")
check(ss.join_public({"join": old_fail}, {"ssid": "StratoScan-Setup", "hotspotActive": True})["state"] == "failed"
      and ss.join_public({"join": old_fail}, {"ssid": None, "hotspotActive": False, "connectivity": "none"})["state"] == "failed"
      and ss.join_public({"join": old_fail}, None)["state"] == "failed",
      "   but is while the setup network is up, with no network, or when it is not known")
check(ss.join_public({"join": dict(old_fail, at=int(time.time()))}, online)["state"] == "failed",
      "   and a fresh one always is, so whoever started it sees it")
own = ss.join_for_owner({"join": dict(old_fail, at=int(time.time()))}, None)
check(own["ssid"] == "Home" and own["message"] == ss.FRIENDLY["wifi_auth_failed"],
      "the signed-in setup page's status gets the reason, and the network's name")
src_ss = (ROOT / "deploy" / "setup-server.py").read_text()
stat_fn = src_ss[src_ss.index("    def _status(self, st):"):]
stat_fn = stat_fn[:stat_fn.index("\n    def ")]
check('"join": join_for_owner(st' in stat_fn and 'st.get("join")' not in stat_fn,
      "   (status sends join_for_owner, never the raw record, which has no message)")
conf_fn = src_ss[src_ss.index("    def _wifi_confirm(self):"):]
conf_fn = conf_fn[:conf_fn.index("\n    def ")]
check('"state": "ok"' in conf_fn and 'call_setupd("wifi_confirm")' in conf_fn
      and 'return self._wifi_confirm()' in src_ss,
      "a join kept by the LAN page's confirm is recorded as the last join, clearing an earlier failure")
for code in ("wifi_psk_required", "wifi_failed", "wifi_chip_wedged", "join_in_progress", "busy"):
    check(code in ss.FRIENDLY, "%s has words: %s" % (code, ss.FRIENDLY.get(code)))

# The state file under the threads' feet
ss.save_state({"schema": 1, "claimed": True})


def bump(k):
    with ss.edit_state() as s_:
        s_["k%d" % k] = k


ts = [threading.Thread(target=bump, args=(i,)) for i in range(25)]
[t.start() for t in ts]
[t.join() for t in ts]
st = ss.load_state()
check(all(st.get("k%d" % i) == i for i in range(25)), "25 threads each saving a change: none is lost")
unlocked = []
for m in re.finditer(r"\bsave_state\(", src):
    if src[m.start() - 4:m.start()] == "def ":
        continue
    fn = max(src.rfind("\n    def ", 0, m.start()), src.rfind("\ndef ", 0, m.start()))
    if "_state_mutex" not in src[fn:m.start()]:
        unlocked.append(src[fn:fn + 40].strip())
check(not unlocked, "every save of the state is under the lock (edit_state or _state_mutex): %s" % unlocked)

# via_setup_network
ss._onboard_probe = lambda: ({"ok": True, "result": {"active": True, "address": "10.42.0.1"}}, None, None)
check(ss.via_setup_network("10.42.0.23") and not ss.via_setup_network("192.168.1.23")
      and not ss.via_setup_network("proxy") and not ss.via_setup_network("local:33"),
      "a browser at a setup-network address is on the setup network; one on the LAN is not")
ss._onboard_probe = lambda: ({"ok": True, "result": {"active": False, "address": "10.42.0.1"}}, None, None)
check(not ss.via_setup_network("10.42.0.23"), "and nobody is while the setup network is down")

# hello and /onboard carry the join, never the network's name
ss._onboard_probe = lambda: ({"ok": True, "result": {"active": True, "address": "10.42.0.1"}}, None, None)
ss._probe_cached = lambda: ({}, None, None)
ss.unit_id = lambda: "u1"
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.actual_airport = lambda: None
ss.tls_fingerprint = lambda: None
ss.kiosk_uid = lambda: os.getuid()
ss.peer_uid = lambda peer, local, tables=None: os.getuid()
ss.save_state({"schema": 1, "claimed": True, "join": {"ssid": "Home", "state": "failed",
                                                      "code": "wifi_auth_failed", "at": 1}})
srv = ss.Server(("127.0.0.1", 0), ss.Handler)
osrv = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
for s_ in (srv, osrv):
    threading.Thread(target=s_.serve_forever, daemon=True).start()


def get(server, path, host):
    c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    c.request("GET", path, headers={"Host": host})
    r = c.getresponse()
    body = r.read()
    c.close()
    return r.status, json.loads(body or b"{}"), r


code, hello, r = get(srv, "/setup/api/hello", "radar.local")
check(code == 200 and hello.get("join", {}).get("state") == "failed"
      and hello["join"]["message"] == ss.FRIENDLY["wifi_auth_failed"] and "Home" not in json.dumps(hello),
      "hello says the last join failed and why, without the network's name")
check("connect-src 'self'" in (r.getheader("Content-Security-Policy") or ""),
      "and every setup-server answer limits its page's fetches to its own origin")
code, ob, _ = get(osrv, "/onboard", "127.0.0.1:8090")
check(code == 200 and ob.get("join", {}).get("code") == "wifi_auth_failed" and "Home" not in json.dumps(ob.get("join")),
      "/onboard carries it for the screen, without the network's name too")
srv.shutdown()
osrv.shutdown()

# ---- the kiosk page --------------------------------------------------------------------------
page = (ROOT / "index.html").read_text()


def js_block(start):
    i = page.index(start)
    return page[i:page.index("\n  }\n", i)]


tap = js_block("  if (wifi) {")
check("askWifiPassword(wifi)" in tap and "if (secured)" in tap and "net.secured !== false" in tap,
      "the WiFi tap asks once, for the network's own password, and not at all for an open network")
ask_fn = page[page.index("async function askWifiPassword("):]
ask_fn = ask_fn[:ask_fn.index("\n}\n")]
check('WIFI PASSWORD FOR "${ssid}"' in ask_fn and "psk !== ''" in ask_fn and "or Cancel" in ask_fn,
      "an empty answer opens the prompt again, saying to type it or Cancel")
check("timeoutMs: 5 * 60 * 1000" not in tap and "pollWifiJoin()" in tap and "Joining ${wifi}" in tap,
      "the join runs in the background: no request held for minutes, the outcome polled from /onboard")
poll = page[page.index("function pollWifiJoin("):]
poll = poll[:poll.index("\n}\n")]
check("deviceApi('/onboard'" in poll and "j.state !== 'joining'" in poll and "joinOutcome(" in poll,
      "and said on the screen when it comes")
pw = js_block("  if (toPassword || act === 'health-ask-next') {")   # #136: after the health question; #242: and what it is for
check(pw.count("openKeyboard(") == 1 and "NEW ADMIN PASSWORD" in pw, "a new admin password is one prompt")
nudge = page[page.index("function showWifiNudge("):]
nudge = nudge[:nudge.index("\n}\n")]
check("!joining && !elsewhere" in nudge and "d.addresses.some(a => a !== d.hotspot.address)" in nudge,
      "the 'not on your WiFi' row stays away from a radar on a cable, or one in the middle of a join")
check("d.claimed && d.hotspot && d.hotspot.active" in nudge and "tap to choose a network" in nudge
      and "showWifiNudge(d);" in page[page.index("async function refreshOnboarding("):],
      "a radar set up but still on its setup network keeps a row on the screen that leads to WiFi")
check('<div id="obWifi"></div>' in page, "   (and the row is on the page)")
check("screenChangesRow(d)" in page, "the settings list what was changed on this screen")

# ---- the setup page ----------------------------------------------------------------------------
ui = (ROOT / "deploy" / "setup-ui.html").read_text()
jb = ui[ui.index("$('joinBtn').onclick"):]
jb = jb[:jb.index("\n};\n")]
check("CHOSEN.secured !== false && psk === ''" in jb and jb.index("psk === ''") < jb.index("api("),
      "the setup page refuses an empty password on a secured network before asking the radar")
check("if (VIA_SETUP)" in jb and "api('setup/join'" in jb and jb.index("setup/join") < jb.index("wifi/connect")
      and "return;" in jb[jb.index("setup/join"):jb.index("wifi/connect")],
      "on the setup network it asks the radar to join and keep the network itself, never connect then confirm")
check("homeAddress()" in jb and ".local/setup" in ui, "and names where to find the radar afterwards")
check("VIA_SETUP = s.viaSetupNetwork === true" in ui and "joinShow(s.join)" in ui,
      "it learns which network it is on, and the last join's outcome, from status")
check("watchSetupJoin(CHOSEN.ssid)" in jb and "within a few minutes" in jb and "about five" in jb
      and "within about a minute" not in jb,
      "on the setup network the page then watches for the outcome, and says it may take a few minutes")
wsj = ui[ui.index("function watchSetupJoin("):]
wsj = wsj[:wsj.index("\n}\n")]
check("api('hello'" in wsj and "catch (e) { h = null; }" in wsj and "setTimeout(tick" in wsj
      and "j.state === 'failed'" in wsj and "j.message" in wsj,
      "   by asking hello (no sign-in) every few seconds, through every miss while the phone is elsewhere")
rf = ui[ui.index("async function refresh()"):]
rf = rf[:rf.index("\n}\n")]
check("if (joinWatching && !joinTimer) joinTimer = setTimeout(refresh" in rf,
      "the signed-in page's own join polling survives a missed answer")
boot = ui[ui.index("async function boot()"):]
boot = boot[:boot.index("\n}\n")]
check("h.join" in boot and "h.hostname" in boot, "and from hello, before signing in")

# ---- the app ---------------------------------------------------------------------------------
rs = (ROOT / "ios" / "StratoScan" / "Setup" / "RadarSetup.swift").read_text()
# The kept admin password goes only to the radar whose certificate it was kept
# with (#112 review, 2026-12-05): never by unit id alone.
loads = re.findall(r"AdminPassword\.load\(([^)]*)\)", rs)
saves = re.findall(r"AdminPassword\.save\(([^)]*)\)", rs)
check(loads and all("certificate: f" in a for a in loads) and saves and all("certificate: l.fingerprint" in a for a in saves),
      "the admin password is kept with the claimed radar's certificate and read back only for that certificate")
rc = rs[rs.index("    private func resumeClaimed("):]
rc = rc[:rc.index("\n    }\n")]
check("guard let f = l.fingerprint" in rc and rc.index("AdminPassword.load") < rc.index('"login"'),
      "   resuming a claimed radar checks the certificate before any password is sent")
ap = rs[rs.index("enum AdminPassword {"):]
ap = ap[:ap.index("\n}\n")]
ld = ap[ap.index("static func load("):]
check("kSecAttrGeneric" in ap and "== want" in ld and "guard !want.isEmpty" in ld,
      "   and the Keychain item gives the password back only when its kept certificate matches")
jn = rs[rs.index("    func join() async {"):]
jn = jn[:jn.index("\n    }\n")]
check("psk.isEmpty, networks.first(where: { $0.ssid == ssid })?.secured == true" in jn
      and jn.index("psk.isEmpty") < jn.index("setup/join"),
      "the app refuses an empty password on a secured network before sending the join")
check("static let pairWait: TimeInterval = 420" in rs and "Self.pairWait" in rs and "stillWaiting = true" in rs,
      "it waits about seven minutes for the radar, and offers Retry after a minute")
retry = rs[rs.index("    func retryFromRadar() async {"):]
retry = retry[:retry.index("\n    }\n")]
check("NEHotspotConfiguration(" in retry and "waitForHello(" in retry and 'j.state == "failed"' in retry
      and 'psk = ""' in retry and "step = .wifi" in retry,
      "Retry rejoins the setup network, reads the radar's join, and goes back to WiFi with the reason")
check("scan its code again to retry" not in rs and "Settings › Device setup › Wi-Fi" in rs,
      "the failure says how to finish on the radar's own screen")
check("most likely on" not in retry and "may still be trying" in retry and "about five minutes" in retry,
      "a setup network not back yet is 'may still be trying', not 'most likely on your WiFi'")
check("Retry" in (ROOT / "ios" / "StratoScan" / "Setup" / "RadarSetupView.swift").read_text(),
      "the pairing screen shows the Retry button")

print("fluid setup checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
