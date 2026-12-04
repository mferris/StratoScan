#!/usr/bin/env python3
"""After a WiFi outage the radar rejoins its home network (#106, 2026-12-04).

A bench unit's router restarted; after four failed checks net-watchdog
raised the setup hotspot, and every five minutes after that it "retried the
known networks" by taking the hotspot down and running `nmcli device connect
wlan0`. That lets NetworkManager choose any saved profile for the device,
the hotspot's was still saved, and it was chosen again every time: the home
network was never tried, and the unit stayed on its setup network until the
owner switched that off from the panel (it then rejoined in four seconds).

Now net-watchdog asks setupd for the retry, which runs as one change under
setupd's change lock: the hotspot's profile is deleted, as the panel's switch
does, each saved WiFi network is brought up by UUID (two profiles can share
a name), and the hotspot comes back when none of them works. On a unit
nobody has claimed, the setup network is left alone while a phone is on it,
and only the likeliest network is tried. setupd makes the hotspot with
autoconnect off, so NetworkManager never chooses it by itself.

Run: python3 tests/test_net_watchdog_retry.py
"""
import importlib.util
import pathlib
import subprocess
import sys
import tempfile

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


w = load("netwd_retry", "net-watchdog.py")
d = load("setupd_retry", "setupd.py")
HOT = d.HOTSPOT_PROFILE
tmp = pathlib.Path(tempfile.mkdtemp())
d.PRIVATE_DIR = str(tmp)
d.HOTSPOT_PSK = str(tmp / "hotspot-psk")
d.LOCK = str(tmp / "setupd.lock")
d.time.sleep = lambda s: None


def esc(name):
    """As nmcli -t writes a value: a backslash doubled, a colon escaped."""
    return name.replace("\\", "\\\\").replace(":", "\\:")


def uuid(n):
    return "00000000-0000-4000-8000-%012d" % n


class FakeNM:
    """Just enough NetworkManager: saved profiles, one active on wlan0, and
    `device connect` choosing the most recently used profile it has, as the
    real one did with the hotspot's."""

    def __init__(self, profiles, works=(), list_rc=0, active=HOT, stations=0):
        self.profiles = list(profiles)       # (uuid, name, type, priority, timestamp)
        self.works = set(works)              # uuids whose network is back
        self.list_rc = list_rc
        self.active = active                 # uuid, or HOT for the hotspot
        self.stations = stations
        self.argvs = []
        self.activated = []                  # every profile brought up, in order
        self.during_up = None                # run while a profile is coming up

    def _bring_up(self, key):
        self.activated.append(key)
        if self.during_up:
            self.during_up()
        self.active = key
        return 0 if key == HOT or key in self.works else 4

    def __call__(self, argv, timeout=45, **k):
        self.argvs.append(list(argv))
        if argv[0] == d.IW:
            out = "".join("Station 02:00:00:00:00:%02x (on wlan0)\n" % i for i in range(self.stations))
            return subprocess.CompletedProcess(argv, 0, out.encode(), b"")
        a = list(argv[1:])
        if a[:1] == ["--wait"]:
            a = a[2:]
        out, rc = b"", 0
        if a[:4] == ["-t", "-f", "NAME,TYPE", "connection"]:
            rc = self.list_rc
            out = "".join("%s:%s\n" % (esc(n), t) for _, n, t, _, _ in self.profiles).encode()
        elif a[:4] == ["-t", "-f", "UUID,TYPE,AUTOCONNECT-PRIORITY,TIMESTAMP,NAME", "connection"]:
            rc = self.list_rc
            out = "".join("%s:%s:%d:%d:%s\n" % (u, t, p, ts, esc(n))
                          for u, n, t, p, ts in self.profiles).encode()
        elif a[:4] == ["-t", "-f", "NAME", "connection"] and "--active" in a:
            names = {u: n for u, n, _, _, _ in self.profiles}
            out = ((HOT if self.active == HOT else names.get(self.active, "")) + "\n").encode()
        elif a[:2] == ["connection", "delete"] and a[2] == HOT:
            self.profiles = [x for x in self.profiles if x[1] != HOT]
            if self.active == HOT:
                self.active = None
        elif a[:3] == ["device", "wifi", "hotspot"]:
            self.profiles.append((uuid(999), HOT, "802-11-wireless", 0, 1765000000))
            self.activated.append(HOT)
            self.active = HOT
        elif a[:3] == ["connection", "up", "uuid"]:
            rc = self._bring_up(a[3])
        elif a[:2] == ["connection", "up"]:
            rc = self._bring_up(a[2])
        elif a[:2] == ["device", "connect"]:
            wifi = sorted((x for x in self.profiles if x[2] == "802-11-wireless"), key=lambda x: -x[4])
            rc = self._bring_up(HOT if wifi and wifi[0][1] == HOT else wifi[0][0]) if wifi else 10
        return subprocess.CompletedProcess(argv, rc, out, b"")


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


def setup(nm):
    calls.clear()
    d.run = nm
    w.run = nm
    w.call_setupd = dispatch
    d.connectivity_ok = lambda: (nm.active in nm.works, None)
    w.have_connectivity = lambda *a, **k: nm.active in nm.works
    return nm


HOME = (uuid(1), "netplan-wlan0-<home-wifi>", "802-11-wireless", 0, 1764000000)
OLD = (uuid(2), "fr-Old\\Net:2", "802-11-wireless", 0, 1700000000)
HOTSPOT = (uuid(999), HOT, "802-11-wireless", 0, 1764900000)     # the most recently used
WIRED = (uuid(3), "Wired connection 1", "802-3-ethernet", 0, 1764000000)


def ups(nm):
    return [a[-1] for a in nm.argvs if a[-4:-1] == ["connection", "up", "uuid"]]


# ---- (a), (b) the router is back -------------------------------------------------
nm = setup(FakeNM([HOTSPOT, WIRED, OLD, HOME], works={HOME[0]}))
got = w.retry_known_networks()
check(got is True and calls == ["wifi_retry_saved"], "with the home network back, a retry succeeds, through setupd")
dels = [i for i, a in enumerate(nm.argvs) if a[1:3] == ["connection", "delete"] and a[3] == HOT]
check(dels and dels[0] < min(i for i, a in enumerate(nm.argvs) if "up" in a),
      "setupd deletes the hotspot's profile first, as the panel's switch does")
check(HOT not in nm.activated, "and never brings the hotspot itself up again")
check(not any(a[1:3] == ["device", "connect"] for a in nm.argvs),
      "it does not leave the choice to NetworkManager")
check(nm.activated == [HOME[0]] and nm.active == HOME[0],
      "it brings the home profile up, most recently used first, and the unit is on it")
check(any(a[-4:] == ["connection", "up", "uuid", HOME[0]] and "--wait" in a for a in nm.argvs),
      "with `nmcli --wait N connection up uuid <uuid>`")

nm = setup(FakeNM([HOTSPOT, (uuid(4), "fr-Second", "802-11-wireless", 0, 1764800000), HOME], works={HOME[0]}))
check(w.retry_known_networks() is True and nm.activated == [uuid(4), HOME[0]],
      "one that fails is passed over for the next")
nm = setup(FakeNM([HOTSPOT, (uuid(5), "fr-Low", "802-11-wireless", 0, 1764800000),
                   (uuid(6), "fr-High", "802-11-wireless", 5, 1700000000)]))
w.retry_known_networks()
check(ups(nm) == [uuid(6), uuid(5)], "a higher autoconnect priority goes before a more recent one")

# Joining the same network again after its password changed leaves two
# profiles called fr-HomeNet: the old one (more recently used, wrong password)
# and the new one.
STALE = (uuid(7), "fr-HomeNet", "802-11-wireless", 0, 1764800000)
FRESH = (uuid(8), "fr-HomeNet", "802-11-wireless", 0, 1764700000)
nm = setup(FakeNM([HOTSPOT, STALE, FRESH], works={FRESH[0]}))
check(w.retry_known_networks() is True and ups(nm) == [STALE[0], FRESH[0]] and nm.active == FRESH[0],
      "two profiles with one name are each tried, by UUID, and the one that works is joined")

nm = setup(FakeNM([HOTSPOT] + [(uuid(10 + i), "fr-N%d" % i, "802-11-wireless", 0, 1764000000 - i)
                               for i in range(6)]))
check(w.retry_known_networks() is False and len(ups(nm)) == d.RETRY_MAX_PROFILES,
      "no more than RETRY_MAX_PROFILES are tried")
check(nm.active == HOT and calls == ["wifi_retry_saved"],
      "and when none works setupd raises the hotspot again, itself")

# ---- (c) the change lock ------------------------------------------------------------
nm = setup(FakeNM([HOTSPOT, HOME], works={HOME[0]}))
check("wifi_retry_saved" in d.MUTATING, "the retry is a changing verb, run under setupd's change lock")
with d.state_lock():                    # the panel or a phone part-way through a change
    got = w.retry_known_networks()
check(got is None and nm.active == HOT and nm.activated == [] and not any("delete" in a for a in nm.argvs),
      "with another change in progress the retry is answered busy and nothing is touched")

nm = setup(FakeNM([HOTSPOT, (uuid(4), "fr-Second", "802-11-wireless", 0, 1764800000), HOME], works={HOME[0]}))
panel = []
nm.during_up = lambda: panel.append(dispatch("hotspot_start")) if not panel else None
check(w.retry_known_networks() is True and panel and panel[0].get("code") == "busy" and nm.active == HOME[0],
      "a change asked for during the retry (the panel's setup-network switch) is answered busy")

# ---- (d) a unit nobody has claimed ---------------------------------------------------
nm = setup(FakeNM([HOTSPOT, OLD, HOME], works={HOME[0]}, stations=1))
check(w.retry_known_networks(unclaimed=True) is None and nm.active == HOT and nm.activated == []
      and not any("delete" in a for a in nm.argvs),
      "unclaimed, with a phone on the setup network, nothing is touched")
nm = setup(FakeNM([HOTSPOT, OLD, (uuid(4), "fr-Second", "802-11-wireless", 0, 1764800000)]))
check(w.retry_known_networks(unclaimed=True) is False and ups(nm) == [uuid(4)] and nm.active == HOT,
      "unclaimed with nobody on it, only the likeliest network is tried, and the hotspot comes back")
nm = setup(FakeNM([HOTSPOT, HOME], works={HOME[0]}))
d.run = lambda argv, **k: (_ for _ in ()).throw(FileNotFoundError(argv[0])) if argv[0] == d.IW else nm(argv, **k)
check(w.retry_known_networks(unclaimed=True) is True, "a unit without iw still retries, one network")

# ---- (e) the callers -----------------------------------------------------------------
w.STATE_DIR = str(tmp)
w.PENDING = str(tmp / "pending.json")
w.HOTSPOT_SINCE = str(tmp / "hotspot-since")
touched, counts = [], []
w.check_health = lambda: None
w.write_failcount = lambda n: counts.append(n)
w.touch_runtime = lambda p: touched.append(p)


def caller_with(router_back, hotspot_up=True, claimed=True, failcount=7, stations=0):
    nm = setup(FakeNM([HOTSPOT, HOME] if hotspot_up else [HOME], works={HOME[0]} if router_back else (),
                      active=HOT if hotspot_up else HOME[0], stations=stations))
    first = [True]

    def conn(*a, **k):                 # main's own first look finds nothing
        if first[0]:
            first[0] = False
            return False
        return nm.active in nm.works
    w.have_connectivity = conn
    w.hotspot_active = lambda: nm.active == HOT
    w.is_claimed = lambda: claimed
    w.read_failcount = lambda: failcount
    touched.clear()
    counts.clear()
    w.main()
    return nm


nm = caller_with(router_back=True)
check(calls == ["wifi_retry_saved"] and touched == [] and nm.active == HOME[0],
      "hotspot up: when the retry works the unit is on its home network and the hotspot not raised again")
nm = caller_with(router_back=False)
check(calls == ["wifi_retry_saved"] and touched == [w.HOTSPOT_SINCE] and nm.active == HOT,
      "when nothing works the hotspot is back and its time noted, as before")
nm = caller_with(router_back=True, claimed=False, stations=2)
check(calls == ["wifi_retry_saved"] and nm.activated == [] and nm.active == HOT and touched == [w.HOTSPOT_SINCE],
      "unclaimed with someone on the setup network: main leaves it up and looks again in five minutes")

nm = caller_with(router_back=True, hotspot_up=False, failcount=2)
check(calls == ["wifi_retry_saved"] and ups(nm) == [HOME[0]] and counts[-1:] == [0],
      "claimed, hotspot down, a few failed checks: the home profile is brought up by UUID and the count reset")
check(HOT not in nm.activated and not any(a[1:3] == ["device", "wifi"] for a in nm.argvs),
      "   and the hotspot is not raised")
nm = caller_with(router_back=False, hotspot_up=False, failcount=2)
check(calls == ["wifi_retry_saved"] and HOT not in nm.activated and counts == [3],
      "   when that fails the hotspot still waits for AP_AFTER_FAILS")
nm = setup(FakeNM([HOME], active=HOME[0]))
w.call_setupd = lambda verb, params=None, timeout=120: (calls.append(verb), {"ok": False, "code": "busy"})[1]
w.have_connectivity = lambda *a, **k: False
w.hotspot_active = lambda: False
w.is_claimed = lambda: True
w.read_failcount = lambda: 2
counts.clear()
w.main()
check(calls == ["wifi_retry_saved"] and counts == [3], "   and when setupd is busy nothing else is done")

# ---- (f) nothing saved, or nmcli can't say -------------------------------------------
nm = setup(FakeNM([HOTSPOT, WIRED]))
check(w.retry_known_networks() is None and nm.active == HOT and not any("delete" in a for a in nm.argvs),
      "with no saved WiFi network there is nothing to try, and the hotspot is left up")
nm = setup(FakeNM([HOTSPOT, HOME], works={HOME[0]}, list_rc=8))
check(w.retry_known_networks() is None and nm.active == HOT and nm.activated == [],
      "when nmcli can't list the profiles nothing is touched")

# ---- every nmcli call has a timeout, and names survive escaping ----------------------
timeouts = []
nm = setup(FakeNM([HOTSPOT, OLD, HOME]))
d.run = lambda argv, timeout=None, **k: (timeouts.append(timeout), nm(argv))[1]
check(d.wifi_retry_saved()["tried"] == 2, "setupd's retry runs on its own")
check(timeouts and all(isinstance(t, (int, float)) and t > 0 for t in timeouts), "every nmcli call has a timeout")
d.run = FakeNM([HOTSPOT, WIRED, OLD, HOME])
check(d.saved_wifi_profiles() == [(HOME[0], HOME[1]), (OLD[0], OLD[1])],
      "a backslash or colon in a name survives nmcli's escaping, and the hotspot and wired are left out")
w.run = FakeNM([HOTSPOT, WIRED, OLD, HOME])
check(w.saved_wifi_networks() == 2, "net-watchdog's saved_wifi_networks still counts them")
check(w.RETRY_TIMEOUT_S > d.RETRY_MAX_PROFILES * (d.RETRY_JOIN_WAIT_S + 15 + d.RETRY_POLLS * (30 + d.RETRY_POLL_S)),
      "net-watchdog waits longer for the answer than the slowest retry takes")

# ---- (g) setupd makes the hotspot with autoconnect off --------------------------------
argvs = []
d.run = lambda argv, **k: (argvs.append(list(argv)), subprocess.CompletedProcess(argv, 0, b"", b""))[1]
d.hotspot_start()
made = next((i for i, a in enumerate(argvs) if a[1:4] == ["device", "wifi", "hotspot"]), None)
off = next((i for i, a in enumerate(argvs)
            if a[1:] == ["connection", "modify", d.HOTSPOT_PROFILE, "connection.autoconnect", "no"]), None)
check(made is not None and off is not None and off > made,
      "setupd's hotspot_start sets fr-hotspot's autoconnect off once it is made")


def slow(argv, **k):
    if argv[1:3] == ["connection", "modify"]:
        raise d.Err("timeout", argv[0])
    return subprocess.CompletedProcess(argv, 0, b"", b"")


d.run = slow
check(d.hotspot_start()["ssid"] == "StratoScan-Setup", "and a slow nmcli there does not fail a hotspot that is up")

print("net-watchdog retry checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
