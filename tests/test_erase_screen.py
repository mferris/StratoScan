#!/usr/bin/env python3
"""An erase clears what the radar's own screen keeps (2026-12-23).

The kiosk's Chromium has a profile in its user's home, with the radar's
position and what was chosen on the screen. Both resets now delete it, with
the browser stopped, following no link, finishing after a power cut, and
saying so when something stays.

These run setupd's own code against a temporary home, a temporary /proc and
a stand-in systemctl. What they can't show is a real Chromium on a real
radar: its processes, its panel, and the user manager.

Run: python3 tests/test_erase_screen.py
"""
import importlib.util
import json
import os
import pathlib
import shutil
import stat
import sys
import tempfile
import threading
import types

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


d = load("setupd_erase", ROOT / "deploy" / "setupd.py")
real_start_screen = d.start_screen
journal = []
d.print = lambda *a, **k: journal.append(" ".join(map(str, a)))
os.chown = lambda *a, **k: None         # not root here
UID, OTHER_UID = 1000, 1001
HOME_LINE = '{"lat":35.8776,"lon":-78.7875}'
log = []                # what happened, in order


class Ran:
    def __init__(self, rc=0, out=b""):
        self.returncode, self.stdout, self.stderr = rc, out, b""


class Radar:
    """A fresh one, with an owner. `restarts`: how many times something else
    starts the browser again behind the erase's back."""

    def __init__(self, restarts=0, immortal=False, manager=True, strip_works=True):
        self.tmp = pathlib.Path(tempfile.mkdtemp(prefix="sc-erase-"))
        self.restarts, self.immortal = restarts, immortal
        t = self.tmp
        for n in ("private", "state", "run", "home/pat/.config/systemd/user", "home/pat/.cache/chromium",
                  "proc", "user/1000/chromium-cache/Cache", "readsb", "outside"):
            (t / n).mkdir(parents=True)
        if manager:
            (t / "user/1000/systemd").mkdir()
            (t / "user/1000/systemd/private").write_text("")
        self.home = t / "home/pat"
        self.config = self.home / ".config"
        self.profile = self.config / "chromium"
        (self.config / "systemd/user/stratoscan-kiosk.service").write_text("[Unit]\n")
        (self.config / "kept.txt").write_text("not the browser's")
        self.seed_profile()
        (t / "user/1000/chromium-cache/Cache/f_000001").write_text("a map tile")
        (t / "user/1000/stratoscan-painted").write_text("1")
        (t / "outside/file").write_text("someone else's")
        (t / "readsb-default").write_text('DECODER_OPTIONS="--lat 35.8776 --lon -78.7875 --max-range 450"\n')
        (t / "private/readsb.default.orig").write_text('DECODER_OPTIONS="--lat 35.8776 --lon -78.7875 --max-range 450"\n')
        (t / "private/readsb.fr-backup").write_text('DECODER_OPTIONS="--lat 35.8776 --lon -78.7875"\n')
        (t / "readsb/receiver.json").write_text(HOME_LINE)
        (t / "state/setup.json").write_text('{"claimed": true}')
        self.user = types.SimpleNamespace(pw_name="pat", pw_uid=UID, pw_dir=str(self.home))
        self.strip_works = strip_works
        d.PRIVATE_DIR, d.STATE_DIR, d.RUN_DIR = str(t / "private"), str(t / "state"), str(t / "run")
        d.ERASE_MARK = str(t / "private/erase-pending.json")
        d.LOCK, d.PENDING = str(t / "run/setupd.lock"), str(t / "state/pending.json")
        d.HOTSPOT_PSK = str(t / "private/hotspot-psk")
        d.READSB_ORIG, d.READSB_BACKUP = str(t / "private/readsb.default.orig"), str(t / "private/readsb.fr-backup")
        d.READSB_DEFAULT, d.RECEIVER_JSON = str(t / "readsb-default"), str(t / "readsb/receiver.json")
        d.LOCATION_ADDRESS = str(t / "private/location-address.json")
        d.CONFIG_JSON, d.OFFLINE_MAP_DIR = str(t / "config.json"), str(t / "offline-map")
        d.APPROACH_FILES = (str(t / "approaches.json"),)
        d.HEALTH_DEFAULT_MARK, d.GIVE_FLAG = str(t / "private/health"), str(t / "give")
        for n in ("OTA", "HEARTBEAT", "EVENTS", "PAIRING", "FEEDING", "OFFLINE_MAP"):
            setattr(d, n, str(t / "absent.py"))
        d.PROC, d.RUN_USER = str(t / "proc"), str(t / "user")
        d.run, d.kiosk_users, d.start_screen = self.run, lambda: [self.user], self.start_screen
        d.hotspot_start = lambda: log.append("hotspot up") or {"ssid": "StratoScan-Setup"}
        d.hotspot_state = lambda: False
        d.POSITION_GONE_S, d.BROWSER_KILL_S, d.ERASE_RETRY_S = 0.2, 0.5, 0
        d.OTA_LOCK, d.TAILSCALE_STATE = str(t / "private/ota.lock"), str(t / "private/tailscaled.state")
        (t / "private/tailscaled.state").write_text("a key, notsecret")
        d.JOURNAL_DIRS, d.FIRSTBOOT_LOG = (str(t / "journal"), str(t / "journal-run")), str(t / "firstboot.log")
        (t / "journal/m").mkdir(parents=True)
        for n in ("system.journal", "system@1-2.journal", "user-1000@3.journal~"):
            (t / "journal/m" / n).write_text("joined XX123 WiFi")
        (t / "firstboot.log").write_text("joined XX123 WiFi")
        self.vacuum_rc = 0
        self.wifi = {"uuid-a": "XX123 WiFi", "uuid-b": d.HOTSPOT_PROFILE}
        self.stuck_wifi, self.logout_rc, self.stop_tailscaled_rc = set(), 0, 0
        self.process(41, UID, "/usr/lib/chromium/chromium")
        self.process(42, UID, "/usr/lib/chromium/chrome_crashpad_handler")
        self.process(43, OTHER_UID, "/usr/lib/chromium/chromium")
        self.process(44, UID, "/usr/bin/python3.13")
        log.clear()
        journal.clear()

    def seed_profile(self):
        leveldb = self.profile / "Default/Local Storage/leveldb"
        leveldb.mkdir(parents=True, exist_ok=True)
        (leveldb / "000003.log").write_text("stratoscan_home_v1 " + HOME_LINE)
        for n in ("IndexedDB", "Service Worker", "Sessions"):
            (self.profile / "Default" / n).mkdir(exist_ok=True)
            (self.profile / "Default" / n / "x").write_text("x")
        (self.profile / "Default/History").write_text("x")
        if not (self.profile / "SingletonLock").is_symlink():
            (self.profile / "SingletonLock").symlink_to("radar-41")       # Chromium makes dangling links

    def process(self, pid, uid, exe):
        p = self.tmp / "proc" / str(pid)
        p.mkdir()
        (p / "exe").symlink_to(exe)
        (p / "status").write_text(f"Name:\tx\nUid:\t{uid}\t{uid}\t{uid}\t{uid}\n")

    def pids(self):
        return sorted(int(p.name) for p in (self.tmp / "proc").iterdir())

    def run(self, argv, timeout=30, **k):
        if argv[0] == d.NMCLI and argv[-2:] == ["connection", "show"]:
            return Ran(out="".join(f"{u}:802-11-wireless" + (f":{n}" if "UUID,TYPE,NAME" in argv else "") + "\n"
                                   for u, n in self.wifi.items()).encode() + b"uuid-e:802-3-ethernet:Wired\n")
        if argv[0] == d.NMCLI and argv[1:3] == ["connection", "delete"]:
            if argv[3] in self.stuck_wifi:
                return Ran(4)
            self.wifi.pop(argv[3], None)
            log.append("wifi deleted")
        elif argv == [d.JOURNALCTL, "--rotate"]:
            log.append("log rotated")
            (self.tmp / "journal/m/system.journal").rename(self.tmp / "journal/m/system@9.journal")
            (self.tmp / "journal/m/system.journal").write_text("")
        elif argv == [d.JOURNALCTL, "--vacuum-size=1"]:
            if not self.vacuum_rc:
                for f in [*(self.tmp / "journal/m").glob("*@*")]:
                    f.unlink()
            return Ran(self.vacuum_rc)
        elif argv[0] == d.TAILSCALE and argv[1] == "logout":
            log.append("logout")
            return Ran(self.logout_rc)
        elif argv[1:] == ["stop", "tailscaled"]:
            return Ran(self.stop_tailscaled_rc)
        elif argv[1:] == ["stop", *d.STORES] or argv[1:] == ["start", *d.STORES]:
            log.append("stores " + argv[1])
        elif argv[1:] == ["restart", "readsb"]:
            log.append("readsb restarted")
            at = d.readsb_location() if self.strip_works else (35.8776, -78.7875)
            (self.tmp / "readsb/receiver.json").write_text(
                json.dumps({"refresh": 1000, **({"lat": at[0], "lon": at[1]} if at else {})}))
        elif argv[1:4] == ["--user", "-M", "pat@"]:
            log.append(" ".join(argv[4:]))
            if argv[4] == "stop":
                # it writes as it exits, and the crash handler outlives it
                if (self.tmp / "proc/41").exists() and not self.immortal:
                    if self.profile.is_dir():
                        (self.profile / "Default/Preferences").write_text("written on the way out")
                    shutil.rmtree(self.tmp / "proc/41")
        return Ran()

    def start_screen(self):
        log.append("screen started")
        self.at_start = (self.leftovers(), (self.tmp / "run/claim-code").exists(), d.erase_mark())

    def leftovers(self):
        return sorted(p.name for p in self.config.iterdir() if "chromium" in p.name) + \
               sorted(p.name for p in (self.home / ".cache").iterdir()) + \
               sorted(p.name for p in (self.tmp / "user/1000").iterdir() if "chromium" in p.name)

    def mark(self):
        return d.erase_mark()

    def text_left(self, text):
        """Every file under the radar holding `text`."""
        return [str(p.relative_to(self.tmp)) for p in self.tmp.rglob("*")
                if p.is_file() and not p.is_symlink() and text in p.read_text(errors="replace")]


# Killing, without real processes: a pidfd is any open file here.
fds = {}
radar = None


def pidfd_open(pid):
    fd = os.open("/dev/null", os.O_RDONLY)
    fds[fd] = pid
    return fd


def send(fd, sig):
    log.append(f"killed {fds[fd]}")
    if not radar.immortal:
        shutil.rmtree(radar.tmp / "proc" / str(fds[fd]))


d.os.pidfd_open = pidfd_open
d.signal = types.SimpleNamespace(pidfd_send_signal=send, SIGKILL=9)

# ---- the whole erase ---------------------------------------------------------------
radar = r = Radar()
out = d.reset_full()
check(r.leftovers() == [], "an erase deletes the browser's profile and both its caches")
check(r.text_left("35.8776") == [], "and the old position is in no file: %s" % r.text_left("35.8776"))
check((r.config / "kept.txt").exists() and (r.config / "systemd/user/stratoscan-kiosk.service").exists()
      and (r.tmp / "user/1000/stratoscan-painted").exists(), "what is not the browser's stays")
check(out.get("screenData") == "cleared" and "screenDataKept" not in out and "locationKept" not in out
      and out["claimCode"] and not journal, "it answers that the screen was cleared, with nothing at warning level")
check(r.mark() == {} and d.erase_state() == {"left": False}, "and leaves no mark")
check(log.index("readsb restarted") < log.index("stop stratoscan-kiosk.service") < log.index("screen started")
      < log.index("hotspot up"), "readsb first, then the browser, then the screen, then the setup network: %s" % log)
check(r.at_start == ([], True, {}), "the screen starts with an empty profile and the new setup code already there")
check(43 in r.pids() and 44 in r.pids() and 41 not in r.pids() and 42 not in r.pids(),
      "only this user's Chromium is stopped, its crash handler too: %s" % r.pids())
check('"--max-range 450"' in (r.tmp / "readsb-default").read_text() and not (r.tmp / "private/readsb.fr-backup").exists()
      and "--lat" not in (r.tmp / "private/readsb.default.orig").read_text(),
      "the kept copies of readsb's options lose their positions")
src = (ROOT / "deploy" / "setupd.py").read_text()
full = src[src.index("def reset_full("):src.index("# ------------------------------------------------------------------- verbs")]
stores_part = src[src.index("def _empty_stores("):src.index("def reset_full(")]
check("stratoscan-funnel-gateway.service" in d.STORES and "/var/lib/stratoscan-visits/visits.json" in stores_part
      and stores_part.index('"stop", *STORES') < stores_part.index("os.unlink"),
      "the public page's visitor counts go while the gateway that holds them is stopped")
order = [x for x in log if x.startswith("stores") or x in ("stop stratoscan-kiosk.service", "readsb restarted", "screen started")]
check(order == ["stores stop", "readsb restarted", "stop stratoscan-kiosk.service", "stores stop", "stores start", "screen started"],
      "the stores stay stopped until the old page is gone, so it can't fill them again: %s" % order)

# the events service holds the last owner's flights and aircraft in memory
radar = r = Radar()
owned = r.tmp / "screen-aircraft.json"


class Events:
    stuck = False

    def forget_watches(self):
        log.append("events' files")
        if owned.exists() and not self.stuck:
            owned.unlink()
        return owned.exists()

    def set_enabled(self, on):
        pass


owned.write_text("[]")
real_ev, real_pr, real_clear, stock_run = d._events, d._pairing, d.clear_screen_data, r.run
d._events = lambda: Events()
d._pairing = lambda: types.SimpleNamespace(forget_everything=lambda: log.append("phones forgotten"))


def page_hands_over():
    owned.write_text("[1]")             # and one that would not stop writes what it holds
    return real_clear()


def events_run(argv, **k):
    if argv[-1] == d.EVENTS_UNIT:
        log.append("events " + argv[1])
        if argv[1] == "stop" and r.stop_fails:
            raise OSError("no systemctl")
    return stock_run(argv, **k)


d.clear_screen_data, d.run = page_hands_over, events_run
r.stop_fails = False
out = d.reset_full()
order = [x for x in log if x.startswith("events") or x in ("phones forgotten", "stop stratoscan-kiosk.service", "screen started")]
check(order == ["events stop", "events' files", "phones forgotten", "stop stratoscan-kiosk.service", "events stop", "events' files", "events start", "screen started"]
      and not owned.exists() and "left" not in out, "the events service is stopped before its files go, and starts once the old page is gone: %s" % order)
for fails_to_stop, stuck in ((True, False), (False, True)):
    radar = r = Radar()
    owned, stock_run, r.stop_fails, Events.stuck = r.tmp / "screen-aircraft.json", r.run, fails_to_stop, stuck
    d.run = events_run
    out = d.reset_full()
    check(out["reset"] == "full" and out.get("left") == (["watches"] if stuck else None) and "events start" in log,
          "one that won't stop holds nothing up; what won't go is reported: %s" % out)
d._events, d._pairing, d.clear_screen_data = real_ev, real_pr, real_clear

radar = r = Radar()
d.reset_full()
check(log.index("logout") < log.index("wifi deleted"), "Tailscale is told while there is still a network to tell it over")

check(r.text_left("XX123 WiFi") == [] and (r.tmp / "journal/m/system.journal").exists(),
      "the system's log goes too, and a new one is begun: %s" % r.text_left("XX123 WiFi"))
check(log.index("wifi deleted") < log.index("log rotated") < log.index("screen started"),
      "after the last line that names the owner's WiFi")

# a page that saves while it is being closed, and a web tier that saves its state late
radar = r = Radar()
real_clear = d.clear_screen_data


def late_writes():
    why = real_clear()
    (r.tmp / "approaches.json").write_text("squares")
    (r.tmp / "state/setup.json").write_text('{"claimed": true}')
    return why


d.clear_screen_data = late_writes
out = d.reset_full()
d.clear_screen_data = real_clear
check(not (r.tmp / "approaches.json").exists() and not (r.tmp / "state/setup.json").exists() and out["claimCode"],
      "whatever was written until the browser had gone goes as well")

# ---- what did not go is said, whatever it was -----------------------------------------
radar = r = Radar()
r.stuck_wifi = {"uuid-a"}
out = d.reset_full()
check(out.get("left") == ["wifi"] and r.mark() == {"left": ["wifi"]} and d.erase_state() == {"left": True}
      and [l for l in journal if l.startswith("<4>") and "wifi" in l], "a WiFi network that won't go is reported: %s" % out)
radar = r = Radar()
r.stuck_wifi = {"uuid-b"}
check("left" not in d.reset_full(), "the setup network is not the owner's WiFi")
radar = r = Radar()
r.logout_rc = 1
out = d.reset_full()
check("left" not in out and not (r.tmp / "private/tailscaled.state").exists(),
      "a logout with no internet: Tailscale's identity is removed from the radar all the same")
radar = r = Radar()
r.logout_rc, r.stop_tailscaled_rc = 1, 1
out = d.reset_full()
check(out.get("left") == ["tailscale"] and r.mark() == {"left": ["tailscale"]}, "and when it can't be, that is reported")
radar = r = Radar()
r.logout_rc = 1
(r.tmp / "private/tailscaled.state").unlink()
check("left" not in d.reset_full(), "a radar without Tailscale has nothing to report")
radar = r = Radar()
(r.tmp / "approaches.json").mkdir()         # won't unlink
out = d.reset_full()
check(out.get("left") == ["data"], "flight data that won't go is reported")

radar = r = Radar()
r.vacuum_rc = 1
out = d.reset_full()
check(out.get("left") == ["log"] and [l for l in journal if l.startswith("<4>") and "log" in l], "so is a log that won't go")
radar = r = Radar()
d.reset_settings()
check(len(list((r.tmp / "journal/m").iterdir())) == 3, "resetting only the settings keeps the log")

# ---- something starts the browser again meanwhile ------------------------------------
radar = r = Radar()
real_place = d._clear_place
times = []


def and_again(top, below, name, errors, delete):
    real_place(top, below, name, errors, delete)
    if below == ".config" and not delete and len(times) < 2:
        times.append(1)
        r.seed_profile()
        r.process(50 + len(times), UID, "/usr/lib/chromium/chromium")


d._clear_place = and_again
out = d.reset_full()
d._clear_place = real_place
check(len(times) == 2 and out["screenData"] == "cleared" and r.leftovers() == [],
      "a browser started behind the erase's back is stopped, and its profile goes as well")

# ---- a browser that will not go -------------------------------------------------------
radar = r = Radar(immortal=True)
out = d.reset_full()
check(out.get("screenData") == "kept" and "would not stop" in out.get("screenDataKept", ""), "one that won't stop is reported")
check(len(journal) == 1 and journal[0].startswith("<4>") and "35.8" not in journal[0], "with one journal line")
check(r.mark() == {"left": ["screen"]} and d.erase_state() == {"left": True}, "and marked, for the setup screen and the next start")
check(out["reset"] == "full" and "hotspot up" in log and "screen started" in log, "the rest of the erase is done")

# ---- links ---------------------------------------------------------------------------
radar = r = Radar()
(r.profile / "Default/link").symlink_to(r.tmp / "outside")
(r.profile / "Default/filelink").symlink_to(r.tmp / "outside/file")
os.link(r.tmp / "outside/file", r.profile / "Default/hard")
out = d.reset_full()
check(out["screenData"] == "cleared" and (r.tmp / "outside/file").read_text() == "someone else's",
      "links inside the profile go; what they lead to stays")

radar = r = Radar()
shutil.rmtree(r.profile)
r.profile.symlink_to(r.tmp / "outside")
out = d.reset_full()
check((r.tmp / "outside/file").exists() and not os.path.lexists(r.profile) and out["screenData"] == "kept"
      and "link" in out["screenDataKept"], "a profile that is a link: the link goes, its target stays, and the erase says so")
check(r.mark() == {} and len(journal) == 1, "but nothing is left to try again, which would clear the next owner's screen")
errs = [d.WAS_LINK, "the browser would not stop"]
real_b, d._clear_browser = d._clear_browser, lambda u: errs
check(d.clear_screen_data() == "the browser would not stop", "a link never hides a worse reason")
d._clear_browser = real_b

radar = r = Radar()
r.config.rename(r.tmp / "outside/config")
r.config.symlink_to(r.tmp / "outside/config")
out = d.reset_full()
check((r.tmp / "outside/config/chromium/Default/History").exists() and out["screenData"] == "kept",
      "a .config that is a link is not followed, and the erase says so")

radar = r = Radar()
aside = r.config / (d.ASIDE + "chromium-0123")
aside.symlink_to(r.tmp / "outside")
out = d.reset_full()
check((r.tmp / "outside/file").exists() and not os.path.lexists(aside) and out["screenData"] == "cleared",
      "nor is a link left at a name this erase uses")

# part of it can't be deleted
if os.geteuid() != 0:
    radar = r = Radar()
    locked = r.profile / "Default/IndexedDB"
    locked.chmod(0o500)
    out = d.reset_full()
    left = [p for p in r.config.iterdir() if p.name.startswith(d.ASIDE)]
    check(out["screenData"] == "kept" and not r.profile.exists() and len(left) == 1
          and not list(left[0].rglob("*.log")), "one file that won't go is reported; the rest goes, and no browser can find it")
    for p in left[0].rglob("IndexedDB"):
        p.chmod(0o700)
    began = threading.Event()
    log.clear()
    d.finish_erase(began)
    check(began.is_set() and r.leftovers() == [] and r.mark() == {} and "screen started" in log
          and "readsb restarted" not in log and "hotspot up" not in log,
          "the next start tries that again, and only that: %s" % log)

    # the same, once the radar has its next owner
    radar = r = Radar()
    (r.profile / "Default/IndexedDB").chmod(0o500)
    d.reset_full()
    for p in next(p for p in r.config.iterdir() if p.name.startswith(d.ASIDE)).rglob("IndexedDB"):
        p.chmod(0o700)
    (r.tmp / "state/setup.json").write_text('{"claimed": true, "password": {"salt": "02"}}')
    r.seed_profile()
    log.clear()
    d.finish_erase(threading.Event())
    check(r.profile.exists() and len(r.leftovers()) == 1 and r.mark() == {} and log == [],
          "on a radar set up since, only what was set aside goes; the screen's settings stay and it doesn't go dark")

# ---- the receiver goes on giving the old position ---------------------------------------
radar = r = Radar(strip_works=False)
out = d.reset_full()
check("locationKept" in out and out["screenData"] == "cleared" and r.mark() == {"left": ["location"]},
      "a receiver that still gives the old position is reported")
check(not (r.tmp / "readsb/receiver.json").exists() and r.at_start[0] == [],
      "and its file goes before the screen comes back, so the page can't save it")

# readsb has not written its file yet, and its options still name the old place
radar = r = Radar()
real_strip, real_run2 = d.strip_readsb_location, r.run


def full(text):
    raise OSError(28, "No space left on device")


def no_file_yet(argv, **k):
    if argv[1:] == ["restart", "readsb"]:
        (r.tmp / "readsb/receiver.json").unlink()
        return Ran()
    return real_run2(argv, **k)


d.strip_readsb_location, d.run = full, no_file_yet
out = d.reset_full()
d.strip_readsb_location = real_strip
check("locationKept" in out and r.mark() == {"left": ["location"]},
      "no receiver file is no proof while readsb's options still hold the position")
radar = r = Radar()
real_run2, d.run = r.run, no_file_yet
out = d.reset_full()
check("locationKept" not in out and r.mark() == {}, "with none in its options it is")

# ---- the power goes half way ---------------------------------------------------------


class PowerCut(BaseException):
    pass


def cut(*a, **k):
    raise PowerCut


for where, name in (("before the browser is touched", "position_gone"),
                    ("with the profile set aside but not deleted", "_remove_tree"),
                    ("before the new setup code", "clear_pending"),
                    ("just after the new setup code", "hotspot_state")):
    radar = r = Radar()
    was = d._owner()
    real = getattr(d, name)
    setattr(d, name, cut)
    try:
        d.reset_full()
        check(False, "the cut happened: " + where)
    except PowerCut:
        pass
    setattr(d, name, real)
    check(r.mark() == {"erase": 1, "of": was} and d.erase_state() == {"left": False}, f"a cut {where} leaves the mark")
    shutil.rmtree(r.tmp / "run")            # memory, gone with the power
    (r.tmp / "run").mkdir()
    log.clear()
    d.finish_erase(threading.Event())
    check(r.leftovers() == [] and r.text_left("35.8776") == [] and r.mark() == {}
          and (r.tmp / "run/claim-code").exists() and log[-1] == "hotspot up",
          "and the next start finishes the erase: %s" % (r.leftovers() + r.text_left("35.8776")))

radar = r = Radar()
d.set_erase_mark({"erase": d.ERASE_TRIES, "of": d._owner()})
d.finish_erase(threading.Event())
check(r.mark() == {"left": ["erase"], "of": d._owner()} and (r.tmp / "state/setup.json").exists()
      and "screen started" in log and "stores start" in log and d.erase_state() == {"left": True},
      "an erase cut short every time is not tried for ever, and is still said to be unfinished, on a radar still its owner's too")
(r.tmp / "state/setup.json").write_text('{"claimed": true, "password": {"salt": "02"}}')
check(d.erase_state() == {"left": False}, "but not to the next owner")

radar = r = Radar()
d.set_erase_mark({"erase": 1, "of": d._owner()})
real_run = d.run


def no_nmcli(argv, **k):
    if argv[0] == d.NMCLI:
        raise d.Err("timeout", "nmcli")
    return real_run(argv, **k)


d.run = no_nmcli
d.finish_erase(threading.Event())
check(r.mark() == {"left": ["wifi"]} and r.leftovers() == [] and not (r.tmp / "state/setup.json").exists()
      and (r.tmp / "run/claim-code").exists(), "with nmcli not answering, the rest is still erased, and the WiFi is noted: %s" % r.mark())

# something raises where nothing should: the same start tries again, and stops
radar = r = Radar()
d.set_erase_mark({"erase": 1, "of": d._owner()})
goes = []
real_ee = d._erase_everything


def fails_once():
    goes.append(1)
    if len(goes) == 1:
        raise d.Err("timeout", "x")
    return real_ee()


d._erase_everything = fails_once
d.finish_erase(threading.Event())
check(len(goes) == 2 and r.mark() == {} and r.leftovers() == [], "one failure is tried again")
radar = r = Radar()
d.set_erase_mark({"erase": 1, "of": d._owner()})


def always_fails():
    raise d.Err("timeout", "x")


d._erase_everything = always_fails
d.finish_erase(threading.Event())
d._erase_everything = real_ee
check(r.mark().get("left") == ["erase"], "and not for ever")

# an old mark on a radar somebody else has set up since
radar = r = Radar()
d.set_erase_mark({"erase": 1, "of": d._owner()})
(r.tmp / "state/setup.json").write_text('{"claimed": true, "password": {"salt": "02"}}')
d.finish_erase(threading.Event())
check((r.tmp / "state/setup.json").exists() and r.profile.exists() and r.wifi and r.mark() == {}
      and "readsb restarted" not in log and "stores start" in log, "an unfinished erase is never run on the radar's next owner")
radar = r = Radar()
d.set_erase_mark({"erase": 1})
d.finish_erase(threading.Event())
check((r.tmp / "state/setup.json").exists(), "nor one that began on a radar with no owner")
radar = r = Radar()
of = d._owner()
d.set_erase_mark({"erase": 1, "of": of})
(r.tmp / "state/setup.json").write_text('{"claimed": false, "join": {}}')
d.finish_erase(threading.Event())
check(r.leftovers() == [] and r.mark() == {}, "a state file with no owner in it doesn't stop it")

# ---- an update at the same time -----------------------------------------------------
import fcntl  # noqa: E402

radar = r = Radar()
other = open(d.OTA_LOCK, "w")
fcntl.flock(other, fcntl.LOCK_EX)
real_status, d.ota_status = d.ota_status, lambda: {"state": "applying"}
try:
    d.reset_full()
    check(False, "an erase waits for an update")
except d.Err as e:
    check(e.code == "ota_busy" and r.mark() == {} and r.profile.exists(), "no erase while an update waits for the screen")
d.set_erase_mark({"erase": 1, "of": d._owner()})
d.finish_erase(threading.Event())
check(r.mark() == {} and r.leftovers() == [], "one that was cut short is finished all the same")
radar = r = Radar()
other2 = open(d.OTA_LOCK, "w")
fcntl.flock(other2, fcntl.LOCK_EX)
d.ota_status = lambda: {"state": "ok"}
check(d.reset_full()["reset"] == "full", "a check for updates does not stop one")
radar = r = Radar()
held = []
real_ee = d._erase_everything


def look():
    with open(d.OTA_LOCK, "r+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            held.append(False)
        except BlockingIOError:
            held.append(True)
    return real_ee()


d._erase_everything = look
d.reset_full()
d._erase_everything, d.ota_status = real_ee, real_status
with open(d.OTA_LOCK, "r+") as f:
    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
check(held == [True], "no update starts during one, and any may after it")
ota_src = (ROOT / "deploy" / "ota.py").read_text()
check('"/var/lib/stratoscan-ota"' in ota_src and 'LOCK = os.path.join(STATE_DIR, "ota.lock")' in ota_src
      and 'OTA_LOCK = "/var/lib/stratoscan-ota/ota.lock"' in src, "that is ota.py's own lock")

r2 = Radar()
radar = r2
d.run = lambda argv, **k: no_nmcli(argv, **k)
real_run = r2.run
try:
    d.reset_full()
    check(False, "an erase with no NetworkManager is refused")
except d.Err:
    check(r2.mark() == {} and r2.profile.exists() and (r2.tmp / "state/setup.json").exists(),
          "an erase that answers with an error erased nothing, and won't be finished later")

# a full card: no new mark, and no old one either
radar = r = Radar()
d.set_erase_mark({"erase": 1})
real_write = d.atomic_write


def full_card(path, *a, **k):
    if path == d.ERASE_MARK:
        raise OSError(28, "No space left on device")
    return real_write(path, *a, **k)


d.atomic_write = full_card
d.set_erase_mark({"left": ["screen"]})
d.atomic_write = real_write
check(r.mark() == {} and len(journal) == 1, "a mark that can't be saved doesn't leave the last one to erase the next owner's radar")


class Stop(Exception):
    pass


def started(mark):
    """main() up to its socket: the thread it made, and whether it made a code."""
    global radar
    radar = Radar()
    d.set_erase_mark(mark)
    d.SOCK_PATH = str(radar.tmp / "run/s.sock")
    held, seen = threading.Event(), {}

    def finish(began):
        with d.state_lock():
            began.set()
            held.wait(10)

    def server(*a):
        try:
            with d.state_lock():
                seen["busy"] = False
        except d.Err:
            seen["busy"] = True
        raise Stop
    real_f, real_s, real_c, real_w = d.finish_erase, d.Server, d.ensure_claim_code, d.ensure_wifi_radio
    codes = []
    d.finish_erase, d.Server, d.ensure_claim_code, d.ensure_wifi_radio = finish, server, lambda: codes.append(1), lambda: None
    try:
        d.main()
    except Stop:
        pass
    held.set()
    d.finish_erase, d.Server, d.ensure_claim_code, d.ensure_wifi_radio = real_f, real_s, real_c, real_w
    return seen["busy"], len(codes)


check(started({"erase": 1}) == (True, 0), "at start an unfinished erase holds the change lock before there is a socket, and no code is made early")
check(started({"left": ["screen"]}) == (True, 1), "one with only the screen left does the same, and the code is made as ever")
check(started({"left": ["location"]}) == (False, 1) and started(None) == (False, 1), "with nothing to finish, start is as it was")

# ---- the settings reset ------------------------------------------------------------
radar = r = Radar()
(r.tmp / "private/readsb.default.orig").write_text('DECODER_OPTIONS="--max-range 450"\n')
out = d.reset_settings()
check(out == {"reset": "settings", "screenData": "cleared"} and r.leftovers() == [] and r.mark() == {},
      "a settings reset clears the screen's browser too: its page remembers the place just cleared")
check(log == ["readsb restarted", "stop stratoscan-kiosk.service", "killed 42", "screen started"]
      and (r.tmp / "state/setup.json").exists(), "after readsb, and nothing of the network or the password: %s" % log)
radar = r = Radar(immortal=True)
out = d.reset_settings()
check(out["screenData"] == "kept" and r.mark() == {"left": ["screen"], "of": d._owner()}, "and says when it could not")

radar = r = Radar()
real_c, d.clear_screen_data = d.clear_screen_data, cut
try:
    d.reset_settings()
except PowerCut:
    pass
d.clear_screen_data = real_c
d.finish_erase(threading.Event())
check(r.leftovers() == [] and r.mark() == {} and (r.tmp / "state/setup.json").exists() and "screen started" in log,
      "a settings reset the power cut short is finished too")

# ---- whose screen, and starting it ----------------------------------------------------
import pwd  # noqa: E402

radar = r = Radar()
users = load("setupd_users", ROOT / "deploy" / "setupd.py")
users.OTA = str(r.tmp / "ota.py")
sam = types.SimpleNamespace(pw_name="sam", pw_uid=1002, pw_dir=str(r.tmp / "home/sam"))
root = types.SimpleNamespace(pw_name="root", pw_uid=0, pw_dir="/nonexistent")
real_all = pwd.getpwall
pwd.getpwall = lambda: [root, r.user, sam]
check([u.pw_name for u in users.kiosk_users()] == ["pat"], "without ota.py: whoever the kiosk was installed for")
(r.tmp / "ota.py").write_text("def detect_kiosk_user():\n    return 'sam'\n")
check([u.pw_name for u in users.kiosk_users()] == ["sam", "pat"], "with it: the desktop's own user first, and the other as well")
(r.tmp / "ota.py").write_text("def detect_kiosk_user():\n    return 'nobody-here'\n")
r.user.pw_dir = "/nonexistent"
check(users.kiosk_users() == [] and "could not be found" in (users.clear_screen_data() or ""),
      "an installed radar whose screen's user can't be found is reported, not passed over")
users.OTA = str(r.tmp / "absent.py")
check(users.clear_screen_data() is None, "with no radar installed there is no screen to clear")
pwd.getpwall = real_all

posts = []
import http.server  # noqa: E402


class Wake(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        posts.append((self.path, self.headers.get("Content-Length")))
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):
        pass


srv = http.server.HTTPServer(("127.0.0.1", 0), Wake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
radar = r = Radar()
d.WAKE_URL, d.PANEL_LIT_S = d.WAKE_URL.replace("8084", str(srv.server_port)), 0
real_start_screen()
check(posts == [("/wake?why=erase", "0")] and log == ["--no-block start stratoscan-kiosk.service"],
      "the panel is lit before the browser starts, or it comes up windowed: %s %s" % (posts, log))
srv.shutdown()
srv.server_close()
radar = r = Radar(manager=False)
real_start_screen()
check(log == [], "with nobody logged in yet the kiosk is left to start at the login, and a dead listener stops nothing")
wl = (ROOT / "deploy" / "wake-listener.py").read_text()
check('LISTEN = ("127.0.0.1", 8084)' in wl and 'path != "/wake"' in wl, "that is where the listener listens")

# ---- what an update alone brings --------------------------------------------------------
unit = (ROOT / "deploy" / "stratoscan-setupd.service").read_text()
check(not [l for l in unit.splitlines() if l.startswith(("Protect", "Private", "ReadOnly", "Inaccessible", "NoNew", "Capability", "SystemCall", "Restrict"))],
      "setupd's unit has no sandbox, so an update that brings setupd.py is enough: homes, /proc and other users' processes are in reach")
kiosk = (ROOT / "deploy" / "stratoscan-kiosk.service").read_text()
check("--user-data-dir" not in kiosk and "--disk-cache-dir=%t/chromium-cache" in kiosk, "the browser keeps its files where the erase looks")

# ---- the setup code after an erase can be read ------------------------------------------
radar = r = Radar()
owners = []
real_chown, real_gid = d.os.chown, d.resolve_gid
d.os.chown = lambda p, u, g, **k: owners.append((os.path.basename(str(p)), g))
d.resolve_gid = lambda: 990
(r.tmp / "state/setup.json").unlink()
d.ensure_claim_code()
d.os.chown, d.resolve_gid = real_chown, real_gid
code_file = r.tmp / "run/claim-code"
check(("claim-code", 990) in owners and stat.S_IMODE(code_file.stat().st_mode) == 0o640,
      "every new setup code is given to the web tier's group, which shows it")

# ---- the setup service passes it on ---------------------------------------------------
ss = load("ss_erase", ROOT / "deploy" / "setup-server.py")
for reply, want in (({"ok": True, "result": {"left": True}}, True), ({"ok": True, "result": {"left": False}}, False),
                    ({"ok": False, "code": "unknown_verb"}, False)):
    ss.call_setupd = lambda verb, params=None, timeout=120, reply=reply: reply
    check(ss.erase_left() is want, f"the screen is told: {want} for {reply}")
sv = (ROOT / "deploy" / "setup-server.py").read_text()
check('"eraseLeft": erase_left(),' in sv, "setupd decides on which radar")
check("d.eraseLeft === true ? 'Not everything was erased. Erase it again.'" in (ROOT / "index.html").read_text(),
      "an unfinished erase on a radar still set up is said where it is erased")

# the last owner's sign-ins, whatever the answer was
ss.STATE_DIR = str(radar.tmp / "state")
ss.STATE_FILE = os.path.join(ss.STATE_DIR, "setup.json")
state = pathlib.Path(ss.STATE_FILE)


def signed_in():
    state.write_text('{"claimed": true}')
    ss.load_state()
    ss.note_success("192.168.1.23")
    return ss.new_session()


for code in ("timeout", "no_response", "setupd_error"):
    tok = signed_in()
    ss.forget_owner({"ok": False, "code": code})
    check(not ss.valid_session(tok) and not ss._good and not os.path.exists(ss._good_path()),
          f"an erase with no answer ({code}) signs the last owner out")
tok = signed_in()
ss.forget_owner({"ok": False, "code": "ota_busy"})
check(ss.valid_session(tok) and ss._good, "a refused one doesn't")
state.unlink()
ss.load_state()
check(not ss.valid_session(tok) and not ss._good and not os.path.exists(ss._good_path()),
      "an erase setupd finished by itself signs them out at the next look")
ss.note_success("192.168.1.23")
ss.load_state()
check(bool(ss._good), "once only: the next owner's own sign-in while setting up is kept")
signed_in()
state.write_text("{half a fi")
ss.load_state()
check(bool(ss._good), "a state file that can't be read is not an erase")
state.unlink()
worst = 30 + d.BROWSER_ROUNDS * (d.BROWSER_STOP_S + 5) + 10 + d.PANEL_LIT_S + 30       # readsb, the browser, the panel, the start
check(worst + 20 <= ss.RESET_SETTINGS_S < 200 and "timeout=RESET_SETTINGS_S" in sv
      and "API_SLOW_MS = 200 * 1000" in (ROOT / "deploy" / "setup-ui.html").read_text(),
      "the settings reset is waited for longer than its parts can take, and the page waits longer still")
check('"erase_state"' not in src[src.index("MUTATING = {"):src.index("class Handler(")] and '"erase_state": lambda' in src,
      "asking is a read")
ui = (ROOT / "deploy" / "setup-ui.html").read_text()
check("r.result.screenData === 'kept' || (r.result.left || []).length > 0" in ui, "the setup page says when something was left")

print("erase checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
