#!/usr/bin/env python3
"""Keeps a StratoScan unit reachable no matter what.

Runs every couple of minutes and at boot. It is also the one root process on
a timer that updates can reach, so it carries the last-resort health checks
too -- see check_health() -- which a unit ten years into someone else's house
has no other way to get. Networking jobs:

1. RECONCILE an unconfirmed network change. setupd writes pending.json
   (fsynced) before it touches the radio and deletes it on confirm. If a
   pending record is still here, the change was never confirmed -- the new
   network did not work, or the power was cut mid-change -- so it is rolled
   back unconditionally. Without this, a reboot at the wrong moment leaves
   the device on a network that does not work, with no way in.

2. FALL BACK TO A HOTSPOT. If the device has no usable connection, raise
   'StratoScan-Setup' so someone with a phone can reach the setup page.
   This is the entire first-run story for an owner: a device fresh out of
   the box has no credentials for their WiFi and they have no SSH.

The hotspot ALTERNATES rather than latching: concurrent AP+STA is unreliable
on this chipset, and a unit that camps in AP mode after a brief router
reboot never rejoins on its own. So it retries the real networks between AP
periods.
"""
import errno
import json
import os
import re
import stat
import subprocess
import sys
import time

STATE_DIR = "/var/lib/stratoscan-setup"
PENDING = os.path.join(STATE_DIR, "pending.json")
HOTSPOT_PROFILE = "fr-hotspot"
AP_PERIOD_S = 300          # how long to hold the AP up before retrying real networks
# How many consecutive failed checks before touching the radio, for a unit
# that is already set up. At the timer's 120s cadence that is a reconnect at
# ~4 minutes and the AP at ~8. The old code went straight to AP mode on the
# FIRST failed check, and that check was a single ping with a 3s timeout --
# so one lost packet during a mesh roam or an AP reboot was enough to take a
# working radar off the network until someone power-cycled it. Confirmed on
# a Pi 5: fr-hotspot's NetworkManager timestamp showed the AP being
# raised while the WiFi was healthy (-47dBm, 0/60 packet loss).
#
# An UNCLAIMED unit keeps the old fast path. It has no network to lose, and
# its whole first-run story is the AP coming up promptly for someone holding
# a phone in front of a radar they just unboxed.
REPAIR_AFTER_FAILS = 2     # try reconnecting wlan0
AP_AFTER_FAILS = 4         # only then fall back to the setup hotspot
# Deliberately NOT under /run/stratoscan: that is stratoscan-setupd's
# RuntimeDirectory, so systemd deletes it every time that unit restarts --
# which would silently reset this watchdog's patience counter and, if setupd
# were flapping, mean the escalation below never fired at all. /run is still
# right: a reboot SHOULD start the count over. It just must not be a
# directory whose lifetime belongs to somebody else.
FAILCOUNT = "/run/stratoscan-net/failcount"
HOTSPOT_SINCE = "/run/stratoscan-net/hotspot-since"
WIFI_WORKED_MARK = "/run/stratoscan-net/wifi-worked"      # the WiFi has worked since the last restart
WIFI_REFUSED_MARK = "/run/stratoscan-net/wifi-refused"    # setupd's (#240)
ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
NMCLI = "/usr/bin/nmcli"
SYSTEMCTL = "/usr/bin/systemctl"

# ---- Last-resort health checks -------------------------------------------
# readsb rewrites this every second whether or not anything is in the sky, so
# a stale file means the receiver is wedged (SDR stick hung, USB glitch), not
# a quiet night. The service can stay "active" through that, so systemd's
# Restart= never fires and the screen says NO RECEIVER forever.
AIRCRAFT_JSON = "/run/readsb/aircraft.json"
RECEIVER_STALE_S = 180
RECEIVER_BOOT_GRACE_S = 300
RECEIVER_RESTARTS = "/run/stratoscan-net/receiver-restarts"
RECEIVER_REBOOT_AFTER = 3          # restarts that did not bring data back
# A radio whose chip has hung (seen 2026-09-28: a FlyCatcher stopped
# answering USB) needs its power cut. A Pi 5 reboot does NOT cut USB power, so
# rebooting alone left it hung. The Pi 5's four onboard hubs share one VBUS
# switch: it only goes off when every hub's ports are off (uhubctl README).
UHUBCTL = "/usr/sbin/uhubctl"
USB_HUBS = ("1", "2", "3", "4")
USB_CYCLED = "/run/stratoscan-net/usb-power-cycled"
MIN_USB_CYCLE_INTERVAL_S = 30 * 60
USB_OFF_S = 3
USB_SETTLE_S = 6
# When the radio has dropped off USB altogether (seen 2026-09-30, a loose
# connector: "Cannot enable. Maybe the USB cable is bad?"), restarting readsb
# can't help -- there is nothing for it to open -- and three restarts two
# minutes apart cost about seven minutes of NO SIGNAL before the power cycle
# that does. So a radio that is missing goes straight to the power cycle.
# Only RTL2832U radios (the FlyCatcher, FlightAware's Pro Stick) are
# recognized, and only on a unit where one has been seen since boot: a unit
# with some other receiver keeps the usual order.
USB_DEVICES = "/sys/bus/usb/devices"
RTL_SDR_IDS = {("0bda", "2832"), ("0bda", "2838")}
RTL_SEEN = "/run/stratoscan-net/rtl-sdr-seen"
sleep = time.sleep                 # patched by the tests
# wake-listener.py (the frozen-display watchdog) runs as the desktop user and
# can only restart the browser. It counts restarts that did not bring a
# painted frame back and leaves the count here; past the limit the fault is
# below Chromium (compositor, GPU driver) and only a reboot clears it.
KIOSK_STUCK_GLOB = "/run/user/*/stratoscan-kiosk-stuck"
# The count includes the restart just issued, so 4 means three restarts each
# had their full 15 minutes to bring a frame back and none did.
KIOSK_REBOOT_AFTER = 4
# However broken things are, never reboot more often than this: a fault a
# reboot cannot fix (a missing SDR stick) must degrade to "reboots a few
# times a day", not a loop that makes the unit unusable.
# The brake's own marker is in a directory only root can write (2026-11-15).
# It was in STATE_DIR, which the web tier can write: a link left at its name,
# to a file that is touched often, read as "rebooted a moment ago" for good
# and no fault was ever rebooted away; removing it took the brake off.
#
# Only this marker is the brake. The old one is looked at once, the first
# time a reboot is wanted and there is no marker here (last_reboot_time), so
# a unit that rebooted just before this arrived waits out its six hours;
# never again after that.
# Looking at it on every decision, as the first version of this did, left
# the same hole: STATE_DIR is group-writable and not sticky, so the web tier
# could rename a file of root's that its group may write (pending.json was
# one) to the old marker's name and touch it every few hours. The old one is
# still made fresh after each reboot, because the health report gives its
# age (heartbeat.py, last_watchdog_reboot_age_s).
LAST_REBOOT = "/var/lib/stratoscan-net/last-watchdog-reboot"
LAST_REBOOT_OLD = os.path.join(STATE_DIR, "last-watchdog-reboot")
OFFLINE_MAP = "/opt/stratoscan/offline-map.py"
HEARTBEAT = "/opt/stratoscan/heartbeat.py"
NOTABLE_DB = "/opt/stratoscan/notable-db.py"
AIRCRAFT_FLAGS = "/opt/stratoscan/aircraft-flags.py"
MIN_REBOOT_INTERVAL_S = 6 * 3600
# The long-running form (security review 2026-10-04, item 4): one process
# with its own cadence instead of a systemd timer, which logged three lines
# per run -- about 2,000 a day -- for a job that mostly has nothing to say.
# The public web address (#82). Tailscale can stop publishing the radar's
# public name while the radar still has Funnel on and sees nothing wrong: it
# can happen during a run of restarts, and the first sign is the app, away
# from home, saying the radar is out of reach.
# So every PUBLIC_CHECK_S the radar asks public DNS -- over HTTPS, so a
# router or ISP can't answer for it -- whether its name still resolves, and
# fetches a harmless path of its own public page through Funnel. Once that
# has failed for PUBLIC_REPAIR_AFTER_S (Tailscale's DNS can take 40 minutes to
# come back, so a slow name is not yet a broken one), it repairs it
# the way the setup page's switch does: setupd's funnel_repair, which only
# touches a public address the owner turned on and checks the gateway first.
# At most one repair every PUBLIC_REPAIR_GAP_S and PUBLIC_REPAIRS_PER_DAY a
# day, so a fault a repair doesn't clear never turns into a loop. The state
# lives in RAM for the panel and the app; a reboot starts it over.
PUBLIC_STATE = "/run/stratoscan-net/public-address.json"
PUBLIC_CHECK_S = 600
PUBLIC_REPAIR_AFTER_S = 1800
PUBLIC_REPAIR_GAP_S = 3600
PUBLIC_REPAIRS_PER_DAY = 4
FUNNEL_REPAIR_TIMEOUT_S = 400           # longer than setupd's slowest (the test checks)
PUBLIC_DOH = ("https://cloudflare-dns.com/dns-query", "https://dns.google/resolve")
PUBLIC_PATH = "/tar1090/data/receiver.json"    # not a page view: never counted as a visit
LOOP_S = 120                       # the old timer's OnUnitActiveSec
BOOT_DELAY_S = 45                  # and its OnBootSec: NetworkManager's chance first
# A radar nobody has set up, with no saved WiFi and no cable, has nothing for
# NetworkManager to bring up, so its first check comes at FIRST_SETUP_DELAY_S
# instead (#113, 2026-12-05). After an erase and a power-on its screen said
# "wait for it to start its own" network for a minute or more while this
# loop slept out the 45 s meant for a radar with a network to rejoin. The
# short wait still lets the WiFi driver and a cable's link come up first. A
# setup network that fails to start that early is tried again HOTSPOT_RETRY_S
# later rather than a whole LOOP_S, for the first few minutes only.
FIRST_SETUP_DELAY_S = 15
HOTSPOT_RETRY_S = 20
HOTSPOT_RETRY_UNTIL_S = 300
ETH_CARRIER = "/sys/class/net/eth0/carrier"
_next_check = {"in": None}


def run(argv, timeout=45):
    try:
        return subprocess.run(argv, env=ENV, timeout=timeout,
                              capture_output=True, shell=False)
    except Exception:
        return subprocess.CompletedProcess(argv, 1, b"", b"timeout")


def call_setupd(verb, params=None, timeout=120):
    import socket
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect("/run/stratoscan/setupd.sock")
        s.sendall((json.dumps({"verb": verb, "params": params or {}}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            c = s.recv(65536)
            if not c:
                break
            buf += c
        return json.loads(buf or b'{"ok":false}')
    except Exception as e:
        return {"ok": False, "code": "unreachable", "detail": str(e)[:80]}
    finally:
        s.close()


def read_small(path, limit=65536):
    """The text of `path`, or None: only a plain file with no other name, no
    larger than `limit`, opened without following a link (2026-11-15; the
    same rule as setupd's read_shared). This runs as root, and STATE_DIR is
    the web tier's and /run/user/<id> the desktop user's: a link left there
    to /dev/zero was read until the unit ran out of memory, and one to a
    file of root's was read as if it were theirs."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > limit:
            return None
        data = os.read(fd, limit + 1)
        return data.decode("utf-8") if len(data) <= limit else None
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        os.close(fd)


def is_claimed():
    """Has anyone finished setting this unit up?

    Read directly rather than asked of the web tier: this runs at boot, when
    that service may not be listening yet.
    """
    try:
        return bool(json.loads(read_small(os.path.join(STATE_DIR, "setup.json"), 1 << 20)).get("claimed"))
    except Exception:
        return False    # unreadable or absent => treat as not yet set up


# How long an unconfirmed WiFi change is left alone (#112, 2026-12-05). This
# rolled back every record it found, whatever its deadline, so a browser on
# the LAN that joined a network and was about to confirm it could lose it to
# the watchdog's next tick. A record now stays until its deadline (setupd
# sets it CONFIRM_WINDOW_S after the join worked), unless it is from before
# this boot, has no usable times, or is older than PENDING_MAX_AGE_S, which
# is longer than any join (setupd.wifi_connect_worst_s) and its window. While
# setupd is still joining it holds its change lock, and a rollback asked for
# then is refused as busy.
PENDING_MAX_AGE_S = 45 * 60


def boot_time(path="/proc/stat"):
    """When this boot began, by the kernel's btime; None if unreadable."""
    try:
        for line in (read_small(path) or "").splitlines():
            if line.startswith("btime "):
                return float(line.split()[1])
    except Exception:
        pass
    return None


BOOT_ID_PATH = "/proc/sys/kernel/random/boot_id"


def current_boot_id(path=BOOT_ID_PATH):
    """The kernel's id for this boot, or None if unreadable."""
    try:
        v = (read_small(path, 256) or "").strip()
    except Exception:
        return None
    return v or None


def pending_due(rec, now=None, booted=None, boot_id=None):
    """Whether an unconfirmed WiFi change should be rolled back now.

    Which boot a record is from is told by the kernel's boot_id, which
    setupd writes into it (#112 review, 2026-12-05), and not by comparing
    its start with the boot time: both come from the wall clock, and a unit
    with no RTC cell comes back from a power cut with its clock behind until
    NTP syncs, which needs the very network the interrupted join broke. Its
    record then looked newer than the boot and stayed for up to
    PENDING_MAX_AGE_S, holding off #111's reset all that time. A record from
    another boot, or with no boot_id (an older setupd's), is due at once.
    Only when this boot's id can't be read is the boot time used instead."""
    now = time.time() if now is None else now
    if not isinstance(rec, dict):
        return True
    try:
        started, deadline = float(rec["startedAt"]), float(rec["deadline"])
    except Exception:
        return True
    if started != started or deadline != deadline:      # NaN
        return True
    boot_id = current_boot_id() if boot_id is None else boot_id
    if boot_id:
        if rec.get("bootId") != boot_id:
            return True
    else:
        booted = boot_time() if booted is None else booted
        if booted is not None and started < booted:
            return True
    return now > deadline or abs(now - started) > PENDING_MAX_AGE_S


def hotspot_active():
    p = run([NMCLI, "-t", "-f", "NAME", "connection", "show", "--active"], timeout=15)
    return HOTSPOT_PROFILE in p.stdout.decode("utf-8", "replace")


def probe_once():
    """One look at whether this device has a working connection.

    NetworkManager reports 'activated' for an association with no DHCP lease,
    which looks connected and is unreachable -- so require an address and a
    reachable gateway before believing it.
    """
    p = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "wlan0"], timeout=15)
    if b"/" not in p.stdout:
        # wifi may legitimately be down if the unit is on ethernet
        e = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "eth0"], timeout=15)
        if b"/" not in e.stdout:
            return False
    g = run([NMCLI, "-t", "-f", "IP4.GATEWAY", "device", "show", "wlan0"], timeout=15)
    gw = g.stdout.decode().strip().split(":", 1)[-1]
    if not gw:
        g = run([NMCLI, "-t", "-f", "IP4.GATEWAY", "device", "show", "eth0"], timeout=15)
        gw = g.stdout.decode().strip().split(":", 1)[-1]
    if not gw:
        return False
    if run(["/bin/ping", "-c", "2", "-W", "3", gw], timeout=12).returncode == 0:
        return True
    # Second opinion before calling it down: NetworkManager runs its own
    # connectivity check, and a gateway that ignores ping (or is mid-roam)
    # is not the same thing as no network.
    c = run([NMCLI, "-t", "-f", "CONNECTIVITY", "general"], timeout=15)
    return c.stdout.decode("utf-8", "replace").strip() in ("full", "limited", "portal")


def have_connectivity(attempts=3, gap=4):
    """probe_once, retried -- a dropped packet is not an outage.

    WiFi loses frames for entirely ordinary reasons: a mesh steering the
    client to another AP, a channel scan, the router rebooting. Every one of
    those recovers on its own within seconds. Deciding from a single probe
    that the network is gone is what made this watchdog the cause of the
    outages it exists to prevent.
    """
    for i in range(attempts):
        if probe_once():
            return True
        if i < attempts - 1:
            time.sleep(gap)
    return False


def read_failcount():
    try:
        with open(FAILCOUNT) as f:
            return int(f.read().strip() or 0)
    except Exception:
        return 0        # absent (fresh boot) or unreadable => no failures yet


def touch_runtime(path):
    """Write a marker under /run, creating the directory if it is not there.

    Derived from the path rather than hardcoded: an earlier version wrote the
    fail counter after os.makedirs("/run/stratoscan") and swallowed any
    error, so on a system where that directory was missing the counter never
    incremented -- and a claimed unit that had genuinely lost its network
    would have sat at "1 failed check" forever and never fallen back to the
    hotspot. Silent, and only visible in the case you least want it.
    """
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    # Never through a link (security review 2026-10-26). LAST_REBOOT_OLD sits in
    # the web tier's own directory and this runs as root, so a link planted
    # there would have had root truncate whatever it named. A link in the way
    # is removed (unlinking never follows one) and the marker made fresh.
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o644)
    except OSError as e:
        if e.errno != errno.ELOOP:
            raise
        os.unlink(path)
        fd = os.open(path, flags | os.O_EXCL, 0o644)
    os.close(fd)
    return path


def write_failcount(n):
    try:
        d = os.path.dirname(FAILCOUNT)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(FAILCOUNT, "w") as f:
            f.write(str(n))
    except Exception as e:
        print(f"net-watchdog: could not record fail count: {e}", flush=True)


def saved_wifi_networks():
    """How many WiFi networks NetworkManager could join, the setup hotspot and an
    unconfirmed candidate aside; None when nmcli can't be asked (assume some).

    A power cut soon after boot can leave a radar's only saved network empty
    (NetworkManager's netplan YAML, 0 bytes; #80, 2026-10-23). With nothing
    to rejoin, waiting for the connection to come back was eight minutes of
    a dark radar for nothing.
    """
    p = run([NMCLI, "-t", "-f", "NAME,TYPE", "connection", "show"], timeout=20)
    if p.returncode != 0:
        return None
    n = 0
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        name, _, kind = line.rpartition(":")
        if kind == "802-11-wireless" and name.replace("\\:", ":") not in (HOTSPOT_PROFILE, "fr-candidate"):
            n += 1
    return n


# A retry of the saved WiFi networks (#106, 2026-12-04). It used to take the
# hotspot down here and run `nmcli device connect wlan0`, which lets
# NetworkManager pick any saved profile for the device; the hotspot's was
# still saved, and it was picked again every time. A bench unit stayed on its
# setup network for half an hour after its router came back, until someone
# switched the setup network off from the panel. Now setupd does the whole
# retry as one change, under its change lock: the hotspot's profile goes, each
# saved network is brought up by its UUID (two profiles can share a name), and
# the hotspot comes back if none of them works and it was up before. Holding
# the lock means a change from the panel or a phone is never interleaved with
# the retry: one already running makes the retry wait five minutes, and one
# asked for during it is answered busy. Trying four networks can take
# several minutes when none answers, hence the long wait for the answer.
RETRY_TIMEOUT_S = 1800              # longer than setupd.wifi_retry_worst_s (the test checks)


def note_wifi_working():
    """With the network up: note that the WiFi itself has worked since the last
    restart (a cable doesn't count), and forget that a reload was no help,
    however the radar got back on (#240)."""
    if os.path.lexists(WIFI_WORKED_MARK) and not os.path.lexists(WIFI_REFUSED_MARK):
        return
    p = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "wlan0"], timeout=15)
    if b"/" not in p.stdout or hotspot_active():
        return
    touch_runtime(WIFI_WORKED_MARK)
    if os.path.lexists(WIFI_REFUSED_MARK):
        os.unlink(WIFI_REFUSED_MARK)


def retry_known_networks(unclaimed=False):
    """Have setupd try the saved WiFi networks.

    True: one of them was joined. False: none was, and setupd raised the
    hotspot again if it had been up. None: nothing was tried and nothing was
    changed -- no saved network, setupd busy with another change, someone on
    an unclaimed unit's setup network, or setupd not answering.
    """
    r = call_setupd("wifi_retry_saved", {"unclaimed": bool(unclaimed)},
                    timeout=RETRY_TIMEOUT_S)
    if not r.get("ok"):
        if r.get("code") == "busy":
            print("net-watchdog: setupd is busy with a change; retrying later", flush=True)
        else:
            print(f"net-watchdog: could not retry the saved networks: {r.get('code')}",
                  flush=True)
        return None
    res = r.get("result") or {}
    if res.get("joined") and res.get("radio") and not res.get("reset"):
        print("net-watchdog: the WiFi wasn't seeing its network; turned the radio off and on (#92)", flush=True)
    if res.get("joined") and res.get("reset"):
        print("net-watchdog: the WiFi chip was refusing to join; reloaded its driver (#240)", flush=True)
    if res.get("joined"):
        print(f"net-watchdog: joined saved network {res['joined']!r}", flush=True)
        return True
    if not res.get("tried"):
        print(f"net-watchdog: no saved network tried ({res.get('why')})", flush=True)
        return None
    print(f"net-watchdog: none of {res['tried']} saved network(s) answered", flush=True)
    if res.get("refused"):
        why = "" if res.get("reset") else f" ({res.get('why')})"
        print("net-watchdog: the WiFi chip refuses to join a network it can see; "
              + ("reloading its driver did not help" if res.get("reset") else "not reset") + why
              + " (#240)", flush=True)
    if res.get("stuck") and os.path.lexists(WIFI_WORKED_MARK):
        # A restart is what cleared it when it was seen. Only when the WiFi
        # has worked since the last one: whatever a restart did not cure,
        # another would not either, so this can never become a loop. The
        # reboot brake holds it as well.
        watchdog_reboot("the WiFi chip refuses to join, and reloading its driver did not help (#240)")
    return False


# ---- a WiFi chip that has stopped scanning (#111, 2026-12-04) -------------
# On some starts the onboard WiFi (BCM43455, brcmfmac) fails its first join
# and then refuses every scan, logging "brcmf_run_escan: error (-52)" about
# once a second, for as long as nobody resets it. A bench unit did that for
# seven minutes, through both "reconnecting wlan0" repairs, until raising the
# setup network reset the chip as a side effect; it was off its home network
# for 13. The same signature is reported upstream for the Pi 5 with no fix
# yet, and it never cleared by itself there either. So when the repair step
# finds those errors in the kernel log since the last check, it has setupd
# reset the WiFi first (setupd's wifi_reset: the radio off and on, then the
# driver reloaded if that was not enough), and does not wait for the second
# failed check, because a chip in this state does not recover on its own.
# setupd checks the evidence again itself and allows one reset every ten
# minutes. Only the scan failures are counted: the hotspot's own "vndr ie set
# error : -52" lines are a different message and must not count.
WIFI_SCAN_ERROR = re.compile(r"brcmf_(?:run_escan|cfg80211_scan): (?:scan )?error \(-52\)")
WIFI_WEDGE_WINDOW_S = LOOP_S + 30       # since the last check, with some overlap
WIFI_WEDGE_MIN_ERRORS = 10              # the bench logged ~2 a second; a healthy chip none
WIFI_RESET_TIMEOUT_S = 900              # longer than setupd's slowest reset (the test checks)
SYS_NET = "/sys/class/net"
# setupd leaves this when it reloads the WiFi driver; it is in this service's
# directory under /run, so a reboot clears it.
WIFI_DRIVER_MARK = "/run/stratoscan-net/wifi-driver-reloaded"


def wlan0_present():
    return os.path.exists(os.path.join(SYS_NET, "wlan0"))


def wifi_scan_errors(window_s):
    """Lines in the kernel log, this boot, of the WiFi chip refusing to scan
    in the last window_s; None when the log could not be read."""
    out = run(["journalctl", "-k", "--since", f"-{int(window_s)}s", "--no-pager", "-o", "cat"],
              timeout=30)
    if out.returncode != 0:
        return None
    return sum(1 for line in out.stdout.decode("utf-8", "replace").splitlines()
               if WIFI_SCAN_ERROR.search(line))


def wifi_wedged():
    """True when the kernel log shows the WiFi chip refusing to scan. A log
    that cannot be read is no evidence, so it is False."""
    n = wifi_scan_errors(WIFI_WEDGE_WINDOW_S)
    return n is not None and n >= WIFI_WEDGE_MIN_ERRORS


def reset_wifi():
    """Have setupd reset a WiFi chip that has stopped scanning. One log line.

    Returns setupd's answer ({"reset": "radio"|"driver"|None, ...}) or None
    when it could not be asked or was busy with another change.
    """
    r = call_setupd("wifi_reset", timeout=WIFI_RESET_TIMEOUT_S)
    if not r.get("ok"):
        if r.get("code") == "busy":
            print("net-watchdog: the WiFi chip is not scanning, and setupd is busy "
                  "with a change; resetting later", flush=True)
        else:
            print(f"net-watchdog: could not reset the WiFi: {r.get('code')}", flush=True)
        return None
    res = r.get("result") or {}
    how = res.get("reset")
    if how is None:
        print(f"net-watchdog: the WiFi chip is not scanning; no reset ({res.get('why')})",
              flush=True)
    elif how == "load":
        print("net-watchdog: no WiFi device after an earlier driver reload; loaded the "
              "driver again, and " + ("wlan0 is back" if res.get("wlan0") else "wlan0 is still gone")
              + " (#111)", flush=True)
    elif how == "radio":
        print(f"net-watchdog: the WiFi chip was not scanning ({res.get('errors')} scan errors); "
              "reset it by turning the radio off and on (#111)", flush=True)
    else:
        after = ("it is scanning again" if res.get("scanning")
                 else "wlan0 did not come back" if not res.get("wlan0")
                 else "the radio did not come back on" if res.get("radio") is False
                 else "it is still not scanning")
        print(f"net-watchdog: the WiFi chip was not scanning ({res.get('errors')} scan errors) "
              f"and a radio off/on did not help; reloaded the WiFi driver, and {after} (#111)",
              flush=True)
    return res


def _uptime():
    with open("/proc/uptime") as f:
        return float(f.read().split()[0])


def _read_int(path):
    try:
        return int((read_small(path, 64) or "").strip() or 0)
    except Exception:
        return 0


def _write_int(path, n):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(str(n))


def _own_mtime(path):
    """When `path` was last touched, or 0 unless it is a plain file of root's
    with no other name. The file itself is looked at, never what a link at
    its name points to."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
        return 0
    return st.st_mtime


def _old_marker_time():
    """The time on the old marker, in the web tier's directory, or 0 when it
    is not one this watchdog could have left before the last reboot.

    The watchdog made it as root, mode 0644, and touched it a moment before
    it rebooted. So it counts only if it is a plain file of root's with no
    other name, with no permission beyond 0644 (the web tier's group cannot
    write it, so it cannot have set its time), and its time is earlier than
    this boot. Anything else in that directory may be the web tier's doing.
    """
    try:
        st = os.lstat(LAST_REBOOT_OLD)
        booted = time.time() - _uptime()
    except (OSError, ValueError, IndexError):
        return 0
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.geteuid() or st.st_nlink != 1:
        return 0
    if stat.S_IMODE(st.st_mode) & ~0o644:
        return 0
    if not 0 < st.st_mtime < booted:
        return 0
    return st.st_mtime


def last_reboot_time():
    """When this watchdog last rebooted the unit, from its own marker; 0 for
    never.

    The first time it is asked and there is no marker (after this version
    arrived, or on a new unit) the marker is made, and given the old marker's
    time if that one can be believed (_old_marker_time), otherwise 0. That is
    the only look the old marker ever gets. If the marker cannot be made this raises, and
    there is no reboot: a brake that cannot be recorded must not become a
    loop of reboots.
    """
    try:
        os.lstat(LAST_REBOOT)
    except OSError:
        t = _old_marker_time()
        touch_runtime(LAST_REBOOT)
        os.utime(LAST_REBOOT, (t, t), follow_symlinks=False)
        return t
    return _own_mtime(LAST_REBOOT)


def watchdog_reboot(reason):
    if time.time() - last_reboot_time() < MIN_REBOOT_INTERVAL_S:
        print(f"health: would reboot ({reason}) but rebooted recently; holding",
              flush=True)
        return
    print(f"health: rebooting -- {reason}", flush=True)
    touch_runtime(LAST_REBOOT)
    try:
        # Made fresh each time, so whatever the web tier left at that name
        # (a link, a second name for a file elsewhere) is dropped, not written.
        try:
            os.unlink(LAST_REBOOT_OLD)
        except FileNotFoundError:
            pass
        touch_runtime(LAST_REBOOT_OLD)
    except OSError:
        pass                        # only for the health report; the brake is the one above
    run([SYSTEMCTL, "reboot"], timeout=30)


def power_cycle_usb():
    """Cut power to every USB port for a few seconds. True if it was done.

    Everything on USB drops briefly (the radio, and a USB touchscreen or
    keyboard if there is one), which is why this comes after readsb restarts
    and is rate-limited. It is still far lighter than a reboot, and unlike a
    reboot it actually resets a hung radio.
    """
    if not os.path.exists(UHUBCTL):
        return False
    try:
        if time.time() - os.path.getmtime(USB_CYCLED) < MIN_USB_CYCLE_INTERVAL_S:
            return False
    except OSError:
        pass
    touch_runtime(USB_CYCLED)
    for hub in USB_HUBS:
        run([UHUBCTL, "-l", hub, "-a", "off"], timeout=20)
    sleep(USB_OFF_S)
    for hub in USB_HUBS:
        run([UHUBCTL, "-l", hub, "-a", "on"], timeout=20)
    sleep(USB_SETTLE_S)            # let the radio enumerate before readsb opens it
    return True


def rtl_sdr_present():
    """True if an RTL2832U radio is on USB now."""
    try:
        for dev in os.listdir(USB_DEVICES):
            try:
                with open(os.path.join(USB_DEVICES, dev, "idVendor")) as f:
                    vendor = f.read().strip()
                with open(os.path.join(USB_DEVICES, dev, "idProduct")) as f:
                    product = f.read().strip()
            except OSError:
                continue
            if (vendor, product) in RTL_SDR_IDS:
                return True
    except OSError:
        pass
    return False


def radio_missing():
    """True only when an RTL radio was here earlier this boot and is gone now."""
    if rtl_sdr_present():
        touch_runtime(RTL_SEEN)
        return False
    return os.path.exists(RTL_SEEN)


def check_receiver():
    # Noted on every run, healthy or not: the fast path below needs to know
    # the radio was here before it went missing.
    if rtl_sdr_present():
        touch_runtime(RTL_SEEN)
    if _uptime() < RECEIVER_BOOT_GRACE_S:
        return
    try:
        age = time.time() - os.path.getmtime(AIRCRAFT_JSON)
    except OSError:
        age = float("inf")
    if age < RECEIVER_STALE_S:
        if _read_int(RECEIVER_RESTARTS):
            print("health: receiver data flowing again", flush=True)
            _write_int(RECEIVER_RESTARTS, 0)
        return
    what = "missing" if age == float("inf") else f"stale for {int(age)}s"
    restarts = _read_int(RECEIVER_RESTARTS)
    if radio_missing() and power_cycle_usb():
        # Counted like a restart, so a cycle that doesn't bring it back still
        # escalates (the next cycle is rate-limited; the reboot follows).
        _write_int(RECEIVER_RESTARTS, restarts + 1)
        print(f"health: receiver data {what} and the radio is gone from USB; "
              "power-cycled USB", flush=True)
        run([SYSTEMCTL, "restart", "readsb.service"], timeout=60)
        return
    if restarts >= RECEIVER_REBOOT_AFTER:
        if power_cycle_usb():
            # One more readsb start on a freshly powered radio; if data is
            # still missing next time, the cycle is rate-limited and the
            # reboot below follows.
            print(f"health: receiver data {what} after {restarts} readsb restarts; "
                  "power-cycled USB", flush=True)
            run([SYSTEMCTL, "restart", "readsb.service"], timeout=60)
            return
        watchdog_reboot(f"receiver data {what} after {restarts} readsb restarts")
        return
    print(f"health: receiver data {what}; restarting readsb", flush=True)
    _write_int(RECEIVER_RESTARTS, restarts + 1)
    run([SYSTEMCTL, "restart", "readsb.service"], timeout=60)


def check_kiosk():
    import glob
    for path in glob.glob(KIOSK_STUCK_GLOB):
        stuck = _read_int(path)
        if stuck >= KIOSK_REBOOT_AFTER:
            watchdog_reboot(f"display frozen through {stuck} browser restarts")
            return


# ---- the core feed (#115, 2026-12-05) --------------------------------------
# Every screen draws from the core feed (stratoscan-core, /api/aircraft), the
# network's aircraft included, so with it down the panel says NO SIGNAL and
# shows nothing while the receiver under it is fine. Seen on one
# radar: after one boot it stayed down until the next power cycle, and
# Restart=always never brought it back (that acts only when a process it
# started exits; a unit whose start never ran, or failed, or a process that
# stopped answering, waits for ever). A radar may have no SSH, so this is
# its only way back. It asks the feed itself, not lighttpd, and restarts it
# after two missed checks in a row (about four minutes). Never a reboot: a
# feed that will not start is not helped by one, and the journal line below
# says why it was restarted and what systemd thought of it.
CORE_URL = "http://127.0.0.1:8088/api/aircraft"
CORE_UNIT = "stratoscan-core.service"
CORE_UNIT_FILE = "/etc/systemd/system/" + CORE_UNIT      # not installed: nothing to watch
CORE_FAILS = "/run/stratoscan-net/core-fails"
CORE_RESTART_AFTER = 2
CORE_BOOT_GRACE_S = 180


def core_answers(url=None, timeout=5):
    """None if the feed answered 200, else what went wrong."""
    import urllib.error
    import urllib.request
    try:
        req = urllib.request.Request(url or CORE_URL, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return None if r.status == 200 else f"HTTP {r.status}"
    except urllib.error.HTTPError as e:
        return f"HTTP {e.code}"
    except Exception as e:
        return type(e).__name__ + (f": {e.reason}" if getattr(e, "reason", None) else "")


def check_core():
    if _uptime() < CORE_BOOT_GRACE_S or not os.path.exists(CORE_UNIT_FILE):
        return
    problem = core_answers()
    fails = _read_int(CORE_FAILS)
    if problem is None:
        if fails:
            print("health: core feed answering again", flush=True)
            _write_int(CORE_FAILS, 0)
        return
    fails += 1
    _write_int(CORE_FAILS, fails)
    if fails % CORE_RESTART_AFTER:
        return                      # every second miss: a restart gets a check to come up
    state = run([SYSTEMCTL, "show", "-p", "ActiveState,SubState,Result,NRestarts", CORE_UNIT],
                timeout=15).stdout.decode(errors="replace").split()
    print(f"health: core feed not answering ({problem}; {' '.join(state)}) "
          f"for {fails} checks; restarting it", flush=True)
    # restart also starts a unit that is inactive and clears a failed one
    run([SYSTEMCTL, "restart", CORE_UNIT], timeout=60)


# ---- a first boot that never finished (#115, 2026-12-05) ------------------
# Radars flashed from an image built before 2026-12-05 never finish first
# boot: the installer it runs waited on a unit that waits for first boot
# itself, until the 30-minute limit killed it, so it began again at every
# boot and put the image's programs back over every update. The fixed image
# finishes; this settles radars flashed from the old one. The image build had
# already installed and enabled everything, and the run that was cut off
# started it all, so calling it done skips nothing a radar needs. Only after
# it has run at least once and is not running now. One gap is left: if this
# boot's run put the image's programs back after an update had installed,
# the radar keeps those until the next release, which installs everything.
FIRSTBOOT_DONE = "/var/lib/stratoscan-firstboot.done"
FIRSTBOOT_LOG = "/var/log/stratoscan-firstboot.log"
FIRSTBOOT_UNIT = "stratoscan-firstboot.service"


def settle_first_boot():
    if os.path.exists(FIRSTBOOT_DONE):
        return
    try:
        with open(FIRSTBOOT_LOG, "rb") as f:
            ran = b"== StratoScan first boot" in f.read(4 << 20)
    except OSError:
        return                      # not a unit made from an image
    if not ran:
        return
    state = run([SYSTEMCTL, "is-active", FIRSTBOOT_UNIT], timeout=15).stdout.decode(errors="replace").strip()
    if state not in ("failed", "inactive"):
        return                      # running now (or finished well, which leaves the file)
    try:
        os.makedirs(os.path.dirname(FIRSTBOOT_DONE), exist_ok=True)
        open(FIRSTBOOT_DONE, "w").close()
    except OSError as e:
        print(f"health: could not mark first boot done ({e})", flush=True)
        return
    run([SYSTEMCTL, "disable", FIRSTBOOT_UNIT], timeout=30)
    print(f"health: first boot had never finished ({state}); marked done, so it no longer "
          "reinstalls the image's programs at every boot", flush=True)


# ---- the 978 MHz decoder against a weak power supply (2026-10-10) --------
# The 978 radio running full-time pushed a unit whose 5 V was already
# marginal (issue #53) over the edge: the supply dipped every couple of
# minutes, faster and faster, and the unit browned out and stopped. So the
# watchdog sheds that load itself when the dips speed up, and gives it back
# once they have calmed. It pauses the decoder (systemctl stop), never
# disables it: a reboot starts it again, and an owner who turned it off
# (disabled) is left alone. Each pause waits twice as long as the last
# before resuming (30 minutes, then an hour, ... at most six hours), so a
# unit that cannot carry the load spends most of its time without 978
# rather than flapping; the count resets at boot.
UAT_UNIT = "stratoscan-uat.service"
UAT_PAUSED = "/run/stratoscan-net/uat-paused"      # "<paused at> <pauses so far>"
UAT_PAUSE_DIPS = 4               # dips in UAT_PAUSE_WINDOW_S that pause it
UAT_PAUSE_WINDOW_S = 10 * 60     # the morning ran ~0.6 in ten minutes; the half hour before
                                 # the brown-out ran 3.7, speeding up
UAT_RESUME_QUIET_S = 30 * 60     # resume only after this long with at most one dip
UAT_RESUME_MAX_DIPS = 1
UAT_COOLDOWN_S = 30 * 60         # the first pause's minimum; doubles each time
UAT_COOLDOWN_MAX_S = 6 * 3600


def undervoltage_dips(window_s):
    """How many times the kernel saw the 5 V rail dip in the last window_s."""
    out = run(["journalctl", "-k", "--since", f"-{int(window_s)}s", "--no-pager", "-o", "cat"],
              timeout=30)
    if out.returncode != 0:
        return None
    return sum(1 for line in out.stdout.decode("utf-8", "replace").splitlines()
               if "Undervoltage detected" in line)


def _uat_paused():
    try:
        with open(UAT_PAUSED) as f:
            at, n = f.read().split()
            return float(at), int(n)
    except (OSError, ValueError):
        return None


RADIOS_FILE = "/etc/stratoscan/radios.json"     # the owner's switches (radio-select.py)


def uat_switched_on():
    """False only when the owner switched the 978 radio off on the settings screen."""
    try:
        with open(RADIOS_FILE) as f:
            return json.load(f).get("978", True) is not False
    except (OSError, ValueError, AttributeError):
        return True


def check_uat_power(now=None):
    now = time.time() if now is None else now
    if not uat_switched_on():
        return                       # its owner switched it off: not the watchdog's to start
    enabled = run(["systemctl", "is-enabled", UAT_UNIT], timeout=15)
    if enabled.stdout.decode().strip() != "enabled":
        return                       # no 978 decoder here, or its owner turned it off
    paused = _uat_paused()
    if paused is None:
        dips = undervoltage_dips(UAT_PAUSE_WINDOW_S)
        if dips is None or dips < UAT_PAUSE_DIPS:
            return
        active = run(["systemctl", "is-active", UAT_UNIT], timeout=15).stdout.decode().strip()
        if active != "active":
            return                   # it is not running (a unit with no 978 radio): nothing to shed
        n = (_read_int(UAT_PAUSED + ".count") or 0) + 1
        run(["systemctl", "stop", UAT_UNIT], timeout=60)
        os.makedirs(os.path.dirname(UAT_PAUSED), exist_ok=True)
        with open(UAT_PAUSED, "w") as f:
            f.write(f"{now} {n}")
        _write_int(UAT_PAUSED + ".count", n)
        wait = min(UAT_COOLDOWN_MAX_S, UAT_COOLDOWN_S * 2 ** (n - 1))
        print(f"power: {dips} under-voltage dips in {UAT_PAUSE_WINDOW_S // 60} min; pausing the 978 MHz "
              f"decoder to shed load (pause {n}; back in {wait // 60} min at the earliest, once the supply "
              f"is quiet)", flush=True)
        return
    at, n = paused
    wait = min(UAT_COOLDOWN_MAX_S, UAT_COOLDOWN_S * 2 ** (n - 1))
    if now - at < wait:
        return
    dips = undervoltage_dips(UAT_RESUME_QUIET_S)
    if dips is None or dips > UAT_RESUME_MAX_DIPS:
        return
    run(["systemctl", "start", UAT_UNIT], timeout=60)
    try:
        os.unlink(UAT_PAUSED)
    except OSError:
        pass
    print(f"power: the supply has been quiet ({dips} dips in {UAT_RESUME_QUIET_S // 60} min); "
          f"the 978 MHz decoder is running again", flush=True)


# Alert sounds and the 5 V supply (#53, 2026-10-11). On a Pi 5 most under-voltage
# warnings came one or two seconds after a nearby-aircraft chime: the speakers
# run off the display's board, so off the Pi's 5 V, and a loud chime is a burst
# of current. While the supply has dipped LIMIT_DIPS times in LIMIT_WINDOW_S,
# the page caps its volume (POWER_JSON: {"limited": true}). Once a supply with
# margin is fitted the dips stop, and the cap lifts on its own within the window.
POWER_JSON = os.environ.get("STRATOSCAN_POWER_JSON", "/var/www/html/data/power.json")
LIMIT_DIPS = 3
LIMIT_WINDOW_S = 6 * 3600
VOLUME_CAP = 0.3
# A maintainer can set the cap by hand for a test, e.g. 0 to silence alerts
# and see whether the dips still follow them: one number in this file.
CAP_OVERRIDE = os.environ.get("STRATOSCAN_VOLUME_CAP_OVERRIDE", "/etc/stratoscan/volume-cap")


def volume_cap():
    try:
        with open(CAP_OVERRIDE) as f:
            v = float(f.read().strip())
        return min(1.0, max(0.0, v))
    except (OSError, ValueError):
        return VOLUME_CAP


def power_limited(dips):
    return dips is not None and dips >= LIMIT_DIPS


def check_power_status(now=None):
    now = time.time() if now is None else now
    dips = undervoltage_dips(LIMIT_WINDOW_S)
    doc = {"limited": power_limited(dips), "cap": volume_cap(), "dips": dips,
           "window_h": LIMIT_WINDOW_S // 3600, "at": int(now)}
    try:
        with open(POWER_JSON) as f:
            before = json.load(f)
    except (OSError, ValueError):
        before = {}
    if before.get("limited") != doc["limited"]:
        print(f"power: {dips} under-voltage dips in {LIMIT_WINDOW_S // 3600} h; alert volume "
              f"{'capped' if doc['limited'] else 'no longer capped'}", flush=True)
    os.makedirs(os.path.dirname(POWER_JSON), exist_ok=True)
    tmp = POWER_JSON + ".tmp"
    with open(tmp, "w") as f:
        json.dump(doc, f)
    os.chmod(tmp, 0o644)
    os.replace(tmp, POWER_JSON)


def check_health():
    # Independent of each other and of the networking below: a bug or an
    # odd state in one must never stop the unit staying reachable.
    for check in (check_receiver, check_core, check_kiosk, check_uat_power, check_power_status,
                  settle_first_boot):
        try:
            check()
        except Exception as e:
            print(f"health: {check.__name__} failed ({type(e).__name__}: {e})",
                  flush=True)


def maybe_build_offline_map():
    """Start an offline-map build if the stored one is wrong or missing.

    setupd starts one whenever the location changes, but that can fail -- a
    unit set up from the hotspot has no internet yet -- and a unit that was
    located before this feature existed has none at all. The decision is
    offline-map.py's own needs_build(), so the two can never disagree; it is
    cheap (two small files) and backs off for hours after a failed build.
    The build itself runs in its own transient unit so this watchdog is never
    held up by a download, and systemd refuses a second one while it runs.
    """
    if not os.path.exists(OFFLINE_MAP):
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("offline_map", OFFLINE_MAP)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    # The runway outlines an older version kept (2026-12-29).
    getattr(mod, "forget_runways", lambda: None)()
    if mod.needs_build() is None:
        return
    print("health: offline map missing or out of date; fetching", flush=True)
    # --no-block: systemd-run otherwise waits for a oneshot to finish, which
    # held this loop for its 30 s whenever a build began (#86, 2026-10-26).
    # A oneshot has no start limit of its own, so it gets one.
    run(["systemd-run", "--quiet", "--collect", "--no-block", "--unit", "stratoscan-offline-map",
         "--property=Type=oneshot", "--property=Nice=10", "--property=TimeoutStartSec=30min",
         "/usr/bin/python3", OFFLINE_MAP, "ensure"], timeout=30)


def maybe_refresh_notable_db():
    """Weekly refresh of the notable-aircraft list, in its own transient unit.

    notable-db.py decides whether it is due (and backs off after a failure);
    the download never holds up this watchdog.
    """
    if not os.path.exists(NOTABLE_DB):
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("notable_db", NOTABLE_DB)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not mod.needs_refresh():
        return
    run(["systemd-run", "--quiet", "--collect", "--no-block", "--unit", "stratoscan-notable-db",
         "--property=Type=oneshot", "--property=Nice=10", "--property=TimeoutStartSec=15min",
         "/usr/bin/python3", NOTABLE_DB, "ensure"], timeout=30)


def maybe_refresh_aircraft_flags():
    """Weekly refresh of this radar's list of hidden addresses (FAA LADD and
    PIA, #151), in its own transient unit.

    aircraft-flags.py decides whether it is due (and backs off after a
    failure); the download never holds up this watchdog. A radar updated to
    this watchdog one release before the program arrives has no file yet,
    and goes by the database it was installed with until then.
    """
    if not os.path.exists(AIRCRAFT_FLAGS):
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("aircraft_flags", AIRCRAFT_FLAGS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    if not mod.needs_refresh():
        return
    run(["systemd-run", "--quiet", "--collect", "--no-block", "--unit", "stratoscan-aircraft-flags",
         "--property=Type=oneshot", "--property=Nice=10", "--property=TimeoutStartSec=15min",
         "/usr/bin/python3", AIRCRAFT_FLAGS, "ensure"], timeout=30)


def public_name_lookup(name):
    """The IPv4 addresses public DNS gives for `name`: a list, empty when the
    name doesn't exist (the failure #82 is about), None when no DNS-over-HTTPS
    service answered (not the address's fault, so not counted against it)."""
    import urllib.parse
    import urllib.request
    q = urllib.parse.urlencode({"name": name, "type": "A"})
    for base in PUBLIC_DOH:
        try:
            req = urllib.request.Request(f"{base}?{q}", headers={
                "Accept": "application/dns-json", "User-Agent": "StratoScan-self-check"})
            with urllib.request.urlopen(req, timeout=10) as r:
                d = json.loads(r.read(65536))
        except Exception:
            continue
        status = d.get("Status")
        if status == 3:                             # NXDOMAIN
            return []
        if status == 0:
            return [a["data"] for a in d.get("Answer") or []
                    if isinstance(a, dict) and a.get("type") == 1 and isinstance(a.get("data"), str)]
    return None


def public_page_answers(name, ip):
    """Whether the public page answers through Funnel at `ip`, asked for by
    name (the certificate's) without the local resolver, which may be a
    router still holding an old "no such name"."""
    import http.client
    import socket
    import ssl
    try:
        ctx = ssl.create_default_context()
        raw = socket.create_connection((ip, 443), timeout=10)
        conn = http.client.HTTPSConnection(name, 443, timeout=10, context=ctx)
        conn.sock = ctx.wrap_socket(raw, server_hostname=name)
        conn.request("GET", PUBLIC_PATH, headers={"User-Agent": "StratoScan-self-check"})
        r = conn.getresponse()
        r.read(65536)
        conn.close()
        return r.status == 200
    except Exception:
        return False


def _read_public_state():
    try:
        with open(PUBLIC_STATE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _write_public_state(d):
    try:
        os.makedirs(os.path.dirname(PUBLIC_STATE), exist_ok=True)
        tmp = PUBLIC_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, PUBLIC_STATE)
    except Exception as e:
        print(f"net-watchdog: could not record the public address check: {e}", flush=True)


def maybe_check_public_address(now=None):
    """Check the public web address when one is due, and repair it once it has
    been down long enough (see PUBLIC_STATE). One log line per change, not
    per check: the journal is the card's biggest writer (#78)."""
    now = time.time() if now is None else now
    prev = _read_public_state()
    if now - prev.get("checkedAt", 0) < PUBLIC_CHECK_S:
        return
    r = call_setupd("tailscale_status", timeout=60)
    ts = (r.get("result") or {}) if r.get("ok") else {}
    name = ts.get("magicDnsName")
    owed = bool(ts.get("funnelOwed"))       # off, but by a repair that failed (#90)
    if ts.get("state") != "Running" or not (ts.get("funnel") or owed) or not name:
        # Off, or Tailscale not up: nothing of the owner's to check or repair.
        # The repairs made are kept: they count toward the day's most.
        _write_public_state({"checkedAt": now, "ok": None, "repairs": prev.get("repairs") or [],
                             "lastRepair": prev.get("lastRepair")})
        return
    ips = [] if owed else public_name_lookup(name)
    if ips is None:
        # Neither DNS service answered: say nothing either way.
        _write_public_state(dict(prev, checkedAt=now))
        return
    if owed:
        ok, why = False, "a repair of it did not finish"
    elif not ips:
        ok, why = False, "its name is not in public DNS"
    elif public_page_answers(name, ips[0]):
        ok, why = True, ""
    else:
        ok, why = False, "it does not answer through Funnel"
    repairs = [t for t in prev.get("repairs") or [] if now - t < 86400]
    if ok:
        if prev.get("ok") is False:
            print("net-watchdog: the public web address works again", flush=True)
        _write_public_state({"checkedAt": now, "ok": True, "repairs": repairs})
        return
    since = prev.get("failingSince") if prev.get("ok") is False else None
    if since is None:
        since = now
        print(f"net-watchdog: the public web address is down: {why} (#82)", flush=True)
    state = {"checkedAt": now, "ok": False, "reason": why, "failingSince": since,
             "repairs": repairs, "lastRepair": prev.get("lastRepair")}
    due = (now - since >= PUBLIC_REPAIR_AFTER_S
           and (not repairs or now - repairs[-1] >= PUBLIC_REPAIR_GAP_S)
           and len(repairs) < PUBLIC_REPAIRS_PER_DAY)
    if due:
        res = call_setupd("funnel_repair", timeout=FUNNEL_REPAIR_TIMEOUT_S)
        if res.get("code") == "busy":
            # another change is under way: nothing was tried, so the next check asks again
            _write_public_state(state)
            return
        state["repairs"] = repairs + [now]
        state["lastRepair"] = now
        if res.get("ok"):
            print("net-watchdog: repaired the public web address (Funnel re-applied); "
                  "its name can take a while to come back", flush=True)
        else:
            print(f"net-watchdog: could not repair the public web address: {res.get('code')}",
                  flush=True)
    _write_public_state(state)


# A managed radar's public address (#48, 2026-12-05): setupd's tailnet_enrol
# does the work and keeps its own schedule (it answers at once when nothing
# is due), so this only asks, on a radar built as a managed one that has been set
# up. Its slowest step is `tailscale up` (90 s) plus the Funnel guard and the
# relay, so the wait is well past that.
GIVE_FLAG = "/etc/stratoscan/give"
ENROL_TIMEOUT_S = 300
_enrol_last = {"state": None}


def maybe_enrol_public_address():
    if not os.path.exists(GIVE_FLAG) or not is_claimed():
        return
    r = call_setupd("tailnet_enrol", timeout=ENROL_TIMEOUT_S)
    state = (r.get("result") or {}).get("state") if r.get("ok") else r.get("code")
    # One line per change, not per check (#78).
    if state != _enrol_last["state"]:
        _enrol_last["state"] = state
        print(f"net-watchdog: public address for a managed radar: {state}", flush=True)


def maybe_send_health_report():
    """Opt-in health report to the maintainer's relay, when one is due.

    heartbeat.py decides (enabled? relay configured? due?) and does nothing
    otherwise. A 10 s cap on the request keeps a slow relay from ever holding
    up this watchdog's real job.
    """
    if not os.path.exists(HEARTBEAT):
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("heartbeat", HEARTBEAT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    line = mod.maybe_send()
    if line:
        print(f"health: {line}", flush=True)


def main():
    os.makedirs(STATE_DIR, exist_ok=True)
    check_health()

    # 1. roll back anything left unconfirmed, once its time is up
    # Anything at that name that can't be read, or has no times, is rolled
    # back, whatever it is: setupd checks the record itself. It is read here
    # only for its times and to name the network in the journal, so never
    # through a link, and no more than a record's worth (2026-11-15).
    if os.path.lexists(PENDING):
        try:
            rec = json.loads(read_small(PENDING))
        except Exception:
            rec = None
        if pending_due(rec):
            try:
                ssid = str(rec.get("ssid"))[:64]
            except Exception:
                ssid = "?"
            print(f"net-watchdog: unconfirmed change to {ssid!r}; rolling back",
                  flush=True)
            call_setupd("wifi_rollback")

    # 2. keep the device reachable
    if have_connectivity():
        write_failcount(0)
        try:
            note_wifi_working()
        except Exception as e:
            print(f"net-watchdog: could not note the WiFi as working: {e}", flush=True)
        try:
            maybe_build_offline_map()
        except Exception as e:
            print(f"health: offline map check failed ({type(e).__name__}: {e})",
                  flush=True)
        try:
            maybe_refresh_notable_db()
        except Exception as e:
            print(f"health: notable list check failed ({type(e).__name__}: {e})",
                  flush=True)
        try:
            maybe_refresh_aircraft_flags()
        except Exception as e:
            print(f"health: hidden-aircraft list check failed ({type(e).__name__}: {e})",
                  flush=True)
        try:
            maybe_send_health_report()
        except Exception as e:
            print(f"health: health report failed ({type(e).__name__}: {e})",
                  flush=True)
        try:
            maybe_check_public_address()
        except Exception as e:
            print(f"net-watchdog: public address check failed ({type(e).__name__}: {e})",
                  flush=True)
        try:
            maybe_enrol_public_address()
        except Exception as e:
            print(f"net-watchdog: public address setup failed ({type(e).__name__}: {e})",
                  flush=True)
        # An UNCLAIMED unit keeps its setup network up even when it has
        # connectivity by some other route. Plugging in an ethernet cable
        # otherwise tore the hotspot down mid-setup, stranding whoever was
        # part-way through configuring it from a phone. Once the unit is
        # claimed, setup is finished and the AP is just an open door.
        if hotspot_active() and is_claimed():
            print("net-watchdog: setup complete and online; dropping the hotspot",
                  flush=True)
            call_setupd("hotspot_stop")
        return 0

    fails = read_failcount() + 1
    write_failcount(fails)
    print(f"net-watchdog: no connectivity (consecutive failed checks: {fails})",
          flush=True)

    if hotspot_active():
        # Alternate: give the real networks another chance rather than
        # camping in AP mode forever after a transient router outage.
        age = time.time() - os.path.getmtime(HOTSPOT_SINCE) \
            if os.path.exists(HOTSPOT_SINCE) else AP_PERIOD_S + 1
        if age > AP_PERIOD_S:
            print("net-watchdog: retrying known networks", flush=True)
            # setupd has already taken the hotspot away when a network was
            # joined, and raised it again when none was (#106, 2026-12-04).
            # On a unit nobody has claimed someone may be setting it up from
            # a phone, so setupd leaves the setup network alone while a phone
            # is on it and otherwise tries only the likeliest network.
            if retry_known_networks(unclaimed=not is_claimed()):
                return 0
            touch_runtime(HOTSPOT_SINCE)
        return 0

    # A unit nobody has set up yet has no connection to lose, so it keeps the
    # original behaviour: raise the AP at once, because someone is very
    # probably standing in front of it with a phone waiting for exactly that.
    # A CLAIMED unit is the opposite case -- it had a working network a moment
    # ago, and going to AP mode takes it off that network and hides it from
    # its owner. Give the connection a chance to come back, then try to repair
    # it, and only fall back to the AP once the outage has clearly persisted.
    # ...unless there is nothing to come back to: no saved WiFi network at all.
    # Then the AP comes up at once, as for a new unit, so the owner can rejoin
    # from the panel or a phone.
    saved = saved_wifi_networks() if is_claimed() else None
    if saved in (None, 0) and os.path.lexists(WIFI_DRIVER_MARK) and not wlan0_present():
        # A join from the screen or a phone reloaded the driver and it left no
        # WiFi device (#240): on a radar nobody has set up, or with nothing
        # saved, the setup network is the only way in and needs one too.
        res = reset_wifi()
        if res and res.get("reset") in ("driver", "load") and not wlan0_present():
            watchdog_reboot("the WiFi driver did not come back after a reload (#111)")
            return 0
    if saved == 0:
        print("net-watchdog: no saved WiFi network to rejoin (lost in a power cut? #80)",
              flush=True)
    elif is_claimed():
        # A WiFi chip that has stopped scanning never recovers on its own
        # (#111, 2026-12-04), so it is reset at once, at the first failed
        # check, and the saved networks tried straight after; otherwise the
        # first failed check still waits. With no wlan0 after a driver
        # reload this boot (a reload whose load failed logs no scan errors,
        # as nothing can scan) setupd is asked at every check, past
        # AP_AFTER_FAILS too, since the setup network can't come up without
        # it either.
        gone = os.path.lexists(WIFI_DRIVER_MARK) and not wlan0_present()
        wedged = gone or (fails < AP_AFTER_FAILS and wifi_wedged())
        if fails < REPAIR_AFTER_FAILS and not wedged:
            print("net-watchdog: waiting to see if this recovers on its own",
                  flush=True)
            return 0
        if wedged:
            res = reset_wifi()
            if res and res.get("reset") in ("driver", "load") and not wlan0_present():
                # The driver was reloaded and left no WiFi device: neither a
                # saved network nor the hotspot can come up, and a restart is
                # what is left. The reboot brake holds it to one every six
                # hours; in between, each check has setupd load it again.
                watchdog_reboot("the WiFi driver did not come back after a reload (#111)")
                return 0
        if fails < AP_AFTER_FAILS:
            print("net-watchdog: reconnecting wlan0", flush=True)
            if retry_known_networks():
                print("net-watchdog: reconnected", flush=True)
                write_failcount(0)
                return 0
            return 0

    print("net-watchdog: no connectivity; raising the setup hotspot", flush=True)
    r = call_setupd("hotspot_start")
    if r.get("ok"):
        touch_runtime(HOTSPOT_SINCE)
        print(f"net-watchdog: hotspot up as {r['result'].get('ssid')}", flush=True)
    else:
        print(f"net-watchdog: could not raise hotspot: {r.get('code')}", flush=True)
    # Soon after a boot someone is probably at the screen of a radar nobody
    # has set up, waiting for its setup network (#113, 2026-12-05). setupd
    # answers ok whatever nmcli did, and a WiFi driver still loading can
    # leave the network down, so that is checked and tried again shortly.
    if (not is_claimed() and _booted_lately()
            and not (r.get("ok") and hotspot_active())):
        print(f"net-watchdog: setup network not up yet; trying again in {HOTSPOT_RETRY_S} s",
              flush=True)
        _next_check["in"] = HOTSPOT_RETRY_S
    return 0


def _booted_lately():
    try:
        return _uptime() < HOTSPOT_RETRY_UNTIL_S
    except (OSError, ValueError):
        return False


def eth_carrier():
    """Is a cable plugged in with a link? A missing or down port reads as no."""
    try:
        with open(ETH_CARRIER) as f:
            return f.read(8).strip() == "1"
    except OSError:
        return False


def nothing_to_wait_for():
    """A radar nobody has claimed, with no saved WiFi network and no cable:
    NetworkManager has nothing to bring up, so the setup network may come at
    once (#113, 2026-12-05). Any doubt (nmcli not answering) means wait."""
    return not is_claimed() and not eth_carrier() and saved_wifi_networks() == 0


def boot_wait():
    """Sleep until the first check is due after a boot."""
    up = _uptime()
    if up >= BOOT_DELAY_S:
        return
    if up < FIRST_SETUP_DELAY_S:
        sleep(FIRST_SETUP_DELAY_S - up)
    if nothing_to_wait_for():
        print("net-watchdog: not set up, no saved WiFi and no cable; "
              "starting the setup network now", flush=True)
        return
    wait = BOOT_DELAY_S - _uptime()
    if wait > 0:
        sleep(wait)


def loop():
    """Run main() every LOOP_S seconds for good; a failed run is logged, not fatal."""
    boot_wait()
    while True:
        started = time.monotonic()
        try:
            main()
        except Exception as e:
            print(f"net-watchdog: run failed ({type(e).__name__}: {e})", flush=True)
        gap = _next_check["in"] or LOOP_S
        _next_check["in"] = None
        sleep(max(1.0, gap - (time.monotonic() - started)))


if __name__ == "__main__":
    sys.exit(loop() if "--loop" in sys.argv[1:] else main())
