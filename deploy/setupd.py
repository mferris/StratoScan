#!/usr/bin/env python3
"""Root helper for the StratoScan setup server.

This is the privilege boundary. The HTTP server (setup-server.py) runs
unprivileged and cannot touch the system directly; it asks this process to
perform a fixed set of verbs over a unix socket. The HTTP parser is the part
most likely to be attacked and is therefore exactly the part that must not be
root.

Design rules, all of which exist because breaking them strands or exposes the
appliance:

  * Closed verb enum. There is no generic "run nmcli" or "run systemctl"
    passthrough, so a compromised web tier cannot escalate to arbitrary
    commands -- only to the specific, validated operations below.
  * Every parameter is re-validated HERE, not merely in the caller. The web
    tier's validation is a UX convenience; this is the security control.
  * No shell, ever. subprocess with an argv list, absolute paths, a fixed
    minimal environment, and an explicit timeout.
  * Secrets (WiFi PSK, Tailscale auth key) never appear in argv, where any
    local user could read them from /proc, nor in the journal. They are
    passed through 0600 files on tmpfs that are unlinked immediately.
  * Every state write is atomic and fsynced, including the directory entry.
    A power cut mid-write must never leave a half-written config that stops
    the device booting onto the network.
  * Network changes are add-then-switch with an armed rollback. The working
    profile is never edited or deleted; a new candidate profile is created
    with autoconnect off and only promoted once connectivity is proven.
"""
import contextlib
import fcntl
import hashlib
import json
import os
import re
import secrets
import select
import shutil
import shlex
import signal
import socket
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata

SOCK_PATH = "/run/stratoscan/setupd.sock"
RUN_DIR = "/run/stratoscan"
# The web tier's directory: group-writable for it by design, and systemd
# can hand everything in it to the web tier's user when that starts. So
# root never trusts a name in there (security review 2026-10-26): it writes
# only by renaming a fresh file into place, reads without following a link,
# and checks what it reads back. Its own files live in PRIVATE_DIR.
STATE_DIR = "/var/lib/stratoscan-setup"
PRIVATE_DIR = "/var/lib/stratoscan-setupd"
PENDING = os.path.join(STATE_DIR, "pending.json")    # stays: net-watchdog looks for it there
LOCK = os.path.join(RUN_DIR, "setupd.lock")
READSB_DEFAULT = "/etc/default/readsb"
READSB_ORIG = os.path.join(PRIVATE_DIR, "readsb.default.orig")
READSB_BACKUP = os.path.join(PRIVATE_DIR, "readsb.fr-backup")
HOTSPOT_PSK = os.path.join(PRIVATE_DIR, "hotspot-psk")
# The address a location was set from, with the coordinates it belongs to
# (#108, 2026-12-04). It is the owner's home, so it lives here, root's alone,
# and reaches only the owner's settings, through the location_address verb.
# A location from the owner's phone keeps "source": "phone" here instead of
# an address (#109, 2026-12-04): it says the same place is home, so it is
# kept and cleared exactly as the address is.
LOCATION_ADDRESS = os.path.join(PRIVATE_DIR, "location-address.json")
# An erase that has begun, and what one could not clear (2026-12-23); see
# "what the radar's own screen keeps" by reset_settings.
ERASE_MARK = os.path.join(PRIVATE_DIR, "erase-pending.json")
CONFIG_JSON = "/var/www/html/config.json"
OFFLINE_MAP_DIR = "/var/www/html/offline-map"
OFFLINE_MAP = "/opt/stratoscan/offline-map.py"
OFFLINE_MAP_LIMIT = "30min"     # the map download, in all (net-watchdog's too)
AIRPORTS_JSON = "/opt/stratoscan/airports.json"

CANDIDATE_PROFILE = "fr-candidate"
HOTSPOT_PROFILE = "fr-hotspot"
CONFIRM_WINDOW_S = 180

ENV = {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C"}
NMCLI = "/usr/bin/nmcli"
TAILSCALE = "/usr/bin/tailscale"
SYSTEMCTL = "/usr/bin/systemctl"

# Continental US. Deliberately not global: the airport table is CONUS-only,
# and a coordinate outside it means the user mistyped rather than that they
# are genuinely in Alaska.
# Global. These were 24..49.5 and -125..-66.5 -- the continental US -- which
# made the device unconfigurable anywhere else on Earth: a receiver in
# Europe was rejected outright as "outside the continental US". A radar has
# no reason to be US-only.
LAT_MIN, LAT_MAX = -90.0, 90.0
LON_MIN, LON_MAX = -180.0, 180.0

RE_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
RE_TS_HOSTNAME = re.compile(r"^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$")
RE_TS_AUTHKEY = re.compile(r"^tskey-[A-Za-z0-9_-]{10,200}$")
RE_ATC_MOUNT = re.compile(r"^[a-z0-9][a-z0-9_-]{2,39}$")


class Err(Exception):
    def __init__(self, code, detail=""):
        super().__init__(code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------- utilities

def run(argv, timeout=30, check=False, input_bytes=None):
    """subprocess with no shell, fixed env, absolute paths and a timeout."""
    try:
        p = subprocess.run(argv, env=ENV, timeout=timeout, capture_output=True,
                           input=input_bytes, shell=False)
    except subprocess.TimeoutExpired:
        raise Err("timeout", argv[0])
    if check and p.returncode != 0:
        raise Err("command_failed", redact(p.stderr.decode("utf-8", "replace"))[:400])
    return p


_SECRETS = []


def redact(text):
    """Strip any known secret from text before it can reach a log."""
    for s in _SECRETS:
        if s:
            text = text.replace(s, "<redacted>")
    return text


def atomic_write(path, data, mode=0o600):
    """Write + fsync the file AND its directory.

    Without the directory fsync a power cut can leave the rename unrecorded,
    which for /etc/default/readsb means the receiver may not start.

    The temporary file is a new one each time (mkstemp: O_EXCL, no link
    followed) and its mode is set on the open file, not by name (2026-10-26).
    It had one fixed name, and in STATE_DIR a link left at that name would
    have been written through.
    """
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{os.path.basename(path)}.")
    try:
        with os.fdopen(fd, "w") as f:
            f.write(data)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    dfd = os.open(d, os.O_DIRECTORY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def read_shared(path, limit=65536):
    """The text of `path` in a directory the web tier can write, or None.

    Only a plain file with no other name, opened without following a link
    (2026-10-26): whatever is at that name may have been put there by the
    web tier, and root must not read through it to a file of its own.
    """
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


@contextlib.contextmanager
def state_lock():
    # In RUN_DIR since 2026-10-26, which only root can write; it was in
    # STATE_DIR, opened for writing by name, so a link there was followed.
    os.makedirs(os.path.dirname(LOCK), exist_ok=True)
    try:
        fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as e:
        raise Err("busy", f"the change lock cannot be opened ({e.strerror})")
    with os.fdopen(fd, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Err("busy", "another change is in progress")
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def secret_file(name, value):
    """Hand a secret to a subprocess without putting it in argv."""
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    path = os.path.join(RUN_DIR, name)
    atomic_write(path, value, mode=0o600)
    return path


# --------------------------------------------------------------- validation

def v_lat(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise Err("bad_lat", "not a number")
    if v != v or v in (float("inf"), float("-inf")):
        raise Err("bad_lat", "not finite")
    if not (LAT_MIN <= v <= LAT_MAX):
        raise Err("lat_out_of_range", f"{v} is not a latitude")
    return float(v)


def v_lon(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise Err("bad_lon", "not a number")
    if v != v or v in (float("inf"), float("-inf")):
        raise Err("bad_lon", "not finite")
    if not (LON_MIN <= v <= LON_MAX):
        raise Err("lon_out_of_range", f"{v} is not a longitude")
    return float(v)


# Long enough for any geocode label (geocode() keeps 180 characters of one).
ADDRESS_MAX = 200


def is_control(c):
    """Control and format characters, and the line and paragraph breaks."""
    cat = unicodedata.category(c)
    return cat[0] == "C" or cat in ("Zl", "Zp")


def v_address(v):
    """The address search result's label a location is being set from, or
    None when it is set from bare numbers (#108, 2026-12-04).

    Never quoted in an error: the detail of one can reach the setup page and
    a log, and this is the owner's home.
    """
    if v is None:
        return None
    if not isinstance(v, str):
        raise Err("bad_address", "not text")
    v = v.strip()
    if not v:
        return None
    if len(v) > ADDRESS_MAX:
        raise Err("bad_address", f"longer than {ADDRESS_MAX} characters")
    if any(is_control(c) for c in v):
        raise Err("bad_address", "has control characters")
    return v


# Where a location came from when it has no address: only "phone", a fix
# the owner's phone took beside the radar (#109, 2026-12-04). It is never
# looked up for an address, so the settings can only say where it came from.
LOCATION_SOURCES = ("phone",)


def v_source(v):
    """None when absent, else one of LOCATION_SOURCES. Anything else is
    refused rather than dropped, so a surface that sends a new value learns
    the radar does not know it before the location moves."""
    if v is None:
        return None
    if not isinstance(v, str) or v not in LOCATION_SOURCES:
        raise Err("bad_source", "not a known location source")
    return v


def v_ssid(v):
    if not isinstance(v, str):
        raise Err("bad_ssid")
    b = v.encode("utf-8")
    if not (1 <= len(b) <= 32):
        raise Err("bad_ssid", "must be 1-32 bytes")
    if any(c in v for c in ("\x00", "\r", "\n")):
        raise Err("bad_ssid", "control characters")
    # nmcli has no reliable "--" terminator across all subcommands, so an
    # SSID that begins with a dash could be read as an option. Rejected
    # rather than risk it; genuinely rare, and documented in the UI.
    if v.startswith("-"):
        raise Err("ssid_leading_dash", "network names starting with '-' are not supported")
    return v


def v_psk(v):
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise Err("bad_psk")
    if any(c in v for c in ("\x00", "\r", "\n")):
        raise Err("bad_psk", "control characters")
    # Same reasoning as v_ssid's leading-dash rule, which this was missing:
    # the value is passed to nmcli as an argument, and nmcli has no reliable
    # "--" terminator across subcommands, so a leading dash risks being read
    # as an option. WPA allows it; no real network uses it.
    if v.startswith("-"):
        raise Err("psk_leading_dash",
                  "passwords starting with '-' are not supported")
    if re.fullmatch(r"[0-9a-fA-F]{64}", v):
        return v
    if not (8 <= len(v) <= 63):
        raise Err("bad_psk", "must be 8-63 characters")
    if any(ord(c) < 0x20 or ord(c) > 0x7e for c in v):
        raise Err("bad_psk", "unsupported characters")
    return v


def v_ts_hostname(v):
    if not isinstance(v, str) or not RE_TS_HOSTNAME.match(v):
        raise Err("bad_hostname", "lowercase letters, digits and hyphens only")
    return v


def v_authkey(v):
    if not isinstance(v, str) or not RE_TS_AUTHKEY.match(v):
        raise Err("bad_authkey", "does not look like a Tailscale auth key")
    return v


def v_atc_mount(v):
    if v in (None, ""):
        return ""
    if not isinstance(v, str) or not RE_ATC_MOUNT.match(v):
        raise Err("bad_atc_mount")
    return v


def load_airports():
    with open(AIRPORTS_JSON) as f:
        return {a["code"]: a for a in json.load(f)["airports"]}


# ------------------------------------------------------------------ readsb

def rewrite_readsb_location(lat, lon):
    """Replace --lat/--lon inside DECODER_OPTIONS, preserving everything else.

    /etc/default/readsb is shell-sourced by root, so this is a command
    execution sink: anything injected here runs as root at boot. The file is
    tokenized with shlex, only the lat/lon tokens are substituted, values are
    re-serialized from validated floats (the caller's bytes never reach the
    file), and the result is refused if any token looks like it could break
    out of its quoting.
    """
    with open(READSB_DEFAULT) as f:
        original = f.read()

    if not os.path.exists(READSB_ORIG):
        atomic_write(READSB_ORIG, original, mode=0o600)
    atomic_write(READSB_BACKUP, original, mode=0o600)

    out_lines, touched = [], False
    for line in original.splitlines():
        m = re.match(r'^(\s*DECODER_OPTIONS\s*=\s*)"(.*)"\s*$', line)
        if not m:
            out_lines.append(line)
            continue
        prefix, body = m.group(1), m.group(2)
        toks = shlex.split(body)
        new, i = [], 0
        seen_lat = seen_lon = False
        while i < len(toks):
            t = toks[i]
            if t == "--lat" and i + 1 < len(toks):
                new += ["--lat", f"{lat:.5f}"]; i += 2; seen_lat = True; continue
            if t == "--lon" and i + 1 < len(toks):
                new += ["--lon", f"{lon:.5f}"]; i += 2; seen_lon = True; continue
            if t.startswith("--lat="):
                new.append(f"--lat={lat:.5f}"); i += 1; seen_lat = True; continue
            if t.startswith("--lon="):
                new.append(f"--lon={lon:.5f}"); i += 1; seen_lon = True; continue
            new.append(t); i += 1
        if not seen_lat:
            new += ["--lat", f"{lat:.5f}"]
        if not seen_lon:
            new += ["--lon", f"{lon:.5f}"]
        for t in new:
            if any(c in t for c in ('"', "'", "`", "$", "\\", "\n", "\r")):
                raise Err("readsb_unsafe_token", "refusing to write an unsafe option")
        out_lines.append(f'{prefix}"{" ".join(new)}"')
        touched = True

    if not touched:
        raise Err("readsb_no_decoder_options", "DECODER_OPTIONS line not found")

    atomic_write(READSB_DEFAULT, "\n".join(out_lines) + "\n", mode=0o644)
    os.chown(READSB_DEFAULT, 0, 0)
    return original


def strip_readsb_location(text):
    """`text` (an /etc/default/readsb) with every --lat/--lon option removed.

    Same tokenize-and-reserialize discipline as rewrite_readsb_location: this
    file is shell-sourced by root. readsb runs fine with no position; the
    page then simply has no home to draw a map around until one is set.
    """
    out = []
    for line in text.splitlines():
        m = re.match(r'^(\s*DECODER_OPTIONS\s*=\s*)"(.*)"\s*$', line)
        if not m:
            out.append(line)
            continue
        toks, keep, i = shlex.split(m.group(2)), [], 0
        while i < len(toks):
            t = toks[i]
            if t in ("--lat", "--lon"):
                i += 2
                continue
            if t.startswith(("--lat=", "--lon=")):
                i += 1
                continue
            keep.append(t)
            i += 1
        for t in keep:
            if any(c in t for c in ('"', "'", "`", "$", "\\", "\n", "\r")):
                raise Err("readsb_unsafe_token", "refusing to write an unsafe option")
        out.append(f'{m.group(1)}"{" ".join(keep)}"')
    return "\n".join(out) + "\n"


# Comments, blank lines and readsb's four option variables, each "options"
# (or 'options', or a bare word) with nothing in them that could end the
# quoting: all an /etc/default/readsb needs to hold. Those four names and no
# others (2026-10-26): the file is readsb.service's EnvironmentFile, so any
# variable in it reaches every program that unit starts, and one of those is
# radio-select.py, run as root before readsb.
RE_READSB_LINE = re.compile(r'''^\s*(#.*)?$|^\s*(RECEIVER|DECODER|NET|JSON)_OPTIONS=("[^"'`$\\]*"|'[^']*'|[^\s"'`$\\;&|<>()]*)\s*$''')


def v_readsb_file(text):
    """`text` if it reads as an /etc/default/readsb and nothing else.

    The saved original is restored on a reset. Until 2026-10-26 it was kept
    where the web tier could rewrite it and was restored verbatim, so it is
    checked line by line before root writes it back.
    """
    if not isinstance(text, str) or len(text) > 16384:
        raise Err("readsb_unsafe_token", "not a readsb options file")
    for line in text.splitlines():
        if not RE_READSB_LINE.match(line):
            raise Err("readsb_unsafe_token", "refusing to restore an unsafe option")
    return text


def saved_readsb_original():
    """The readsb options saved before setup first set a location, or None."""
    try:
        with open(READSB_ORIG) as f:
            return v_readsb_file(f.read())
    except (OSError, UnicodeDecodeError, Err):
        return None


def restart_readsb_or_rollback(previous):
    """Restart readsb; restore the previous file if it does not come back.

    "active" alone is not proof -- readsb can be running and decoding
    nothing. aircraft.json's mtime must advance too, or the receiver is up
    but deaf, which from the owner's point of view is just as broken.
    """
    run([SYSTEMCTL, "restart", "readsb"], timeout=30)
    aircraft = "/run/readsb/aircraft.json"
    before = os.path.getmtime(aircraft) if os.path.exists(aircraft) else 0
    deadline = time.time() + 20
    ok = False
    while time.time() < deadline:
        time.sleep(1)
        active = run([SYSTEMCTL, "is-active", "readsb"], timeout=10).stdout.strip() == b"active"
        moved = os.path.exists(aircraft) and os.path.getmtime(aircraft) > before
        if active and moved:
            ok = True
            break
    if not ok:
        atomic_write(READSB_DEFAULT, previous, mode=0o644)
        os.chown(READSB_DEFAULT, 0, 0)
        run([SYSTEMCTL, "restart", "readsb"], timeout=30)
        raise Err("readsb_did_not_recover", "reverted to the previous location")
    return True


# -------------------------------------------------------------------- wifi

def nm_active_wifi_uuid():
    """The home network wlan0 is on, to go back to if a change fails; None
    when it is on none, or on the setup network (#112, 2026-12-05). Going
    "back" to the setup network by bringing its profile up and then, finding
    no router behind it, raising it afresh took it away from the phone twice;
    with None, wifi_rollback raises it once."""
    p = run([NMCLI, "-t", "-f", "UUID,TYPE,DEVICE,NAME", "connection", "show", "--active"])
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        parts = line.split(":", 3)
        if len(parts) >= 3 and parts[1] == "802-11-wireless" and parts[2] == "wlan0":
            if len(parts) == 4 and parts[3] == HOTSPOT_PROFILE:
                return None
            return parts[0]
    return None


def net_status():
    """What the device is actually on right now, for display in the UI.

    Shown so the owner can see what is already configured rather than having
    to guess whether a screen has been filled in before.
    """
    ssid = None
    # --rescan no: the list NetworkManager already has. `device wifi` alone
    # rescans when its list is half a minute old, so every few probes took
    # the radio off-channel for a scan, and the answer waited for it (#86,
    # 2026-10-26).
    p = run([NMCLI, "-t", "-f", "ACTIVE,SSID", "device", "wifi", "list", "--rescan", "no"], timeout=20)
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        parts = re.split(r"(?<!\\):", line)
        if len(parts) >= 2 and parts[0] == "yes":
            ssid = parts[1].replace("\\:", ":")
            break
    addr = None
    a = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "wlan0"], timeout=15)
    for line in a.stdout.decode().splitlines():
        if "/" in line:
            addr = line.split(":", 1)[-1].split("/")[0]
            break
    # NetworkManager already runs its own connectivity check, so ask it
    # rather than making an outbound request of our own: "full" means the
    # internet is genuinely reachable, "limited"/"portal" means associated
    # but going nowhere (the case a plain IP address cannot distinguish),
    # "none" means no usable network at all. Anything unexpected, including
    # a disabled checker reporting "unknown", is passed through verbatim for
    # the UI to treat as indeterminate rather than as a failure.
    c = run([NMCLI, "-t", "-f", "CONNECTIVITY", "general"], timeout=15)
    conn = c.stdout.decode("utf-8", "replace").strip().splitlines()
    return {"ssid": ssid, "ipv4": addr, "hotspotActive": hotspot_active(),
            "connectivity": conn[0].strip() if conn else "unknown"}


def hotspot_address():
    """The address the hotspot is actually serving on.

    Never hardcode this. NetworkManager's shared mode hands out 10.42.0.1 by
    default, but it is configurable and can differ -- and the first version of
    the setup screen printed a hardcoded address, which was simply the
    development network's router. Anyone following it reached nothing.
    """
    a = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "wlan0"], timeout=15)
    for line in a.stdout.decode().splitlines():
        if "/" in line:
            return line.split(":", 1)[-1].split("/")[0]
    return None


def nm_delete_profile(name_or_uuid):
    run([NMCLI, "connection", "delete", name_or_uuid], timeout=20)


def wifi_scan():
    run([NMCLI, "device", "wifi", "rescan"], timeout=25)
    time.sleep(2)
    p = run([NMCLI, "-t", "-f", "SSID,SIGNAL,SECURITY,IN-USE", "device", "wifi", "list"], timeout=25)
    seen, out = set(), []
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        # nmcli -t escapes literal colons as \:  -- split on unescaped ones
        parts = re.split(r"(?<!\\):", line)
        if len(parts) < 4:
            continue
        ssid = parts[0].replace("\\:", ":")
        if not ssid or ssid in seen:
            continue
        seen.add(ssid)
        try:
            signal = int(parts[1])
        except ValueError:
            signal = 0
        out.append({"ssid": ssid, "signal": signal,
                    "secured": parts[2] not in ("", "--"),
                    "inUse": parts[3].strip() == "*"})
    out.sort(key=lambda n: -n["signal"])
    return out


def write_pending(rec):
    # 0640 since 2026-11-15; it was 0660. Only setupd writes this record and
    # only root reads it (setupd here, net-watchdog for the journal line);
    # the web tier asks through the "pending" verb. A file of root's that
    # the web tier's group could write was also one it could set the time
    # on, which is what net-watchdog's reboot marker must never be.
    # With this boot's id (#112 review, 2026-12-05), so net-watchdog can
    # tell a record from before a power cut by the kernel's word rather than
    # the wall clock, which a unit with no RTC cell gets back wrong.
    rec = dict(rec)
    bid = boot_id()
    if bid:
        rec["bootId"] = bid
    atomic_write(PENDING, json.dumps(rec), mode=0o640)


BOOT_ID = "/proc/sys/kernel/random/boot_id"


def boot_id():
    """The kernel's id for this boot, or None."""
    try:
        with open(BOOT_ID) as f:
            return f.read(256).strip() or None
    except OSError:
        return None


def read_pending():
    """The unconfirmed WiFi change, or None.

    pending.json is where the web tier can write (net-watchdog looks for it
    there), and its network id goes to nmcli as root, so it is read with
    read_shared and checked as it comes back (2026-10-26).
    """
    try:
        rec = json.loads(read_shared(PENDING) or "null")
    except ValueError:
        return None
    if not isinstance(rec, dict) or rec.get("kind") != "wifi":
        return None
    try:
        v_ssid(rec.get("ssid"))
    except Err:
        return None
    known_good = rec.get("knownGoodUuid")
    if not (isinstance(known_good, str) and RE_UUID.match(known_good)):
        rec["knownGoodUuid"] = None     # nothing to switch back to, rather than anything
    return rec


def clear_pending():
    with contextlib.suppress(FileNotFoundError):
        os.unlink(PENDING)


def connectivity_ok():
    """Activated is not the same as working.

    NetworkManager reports 'activated' for an association that never got a
    DHCP lease, which is a half-brick: the device looks connected and is
    unreachable. Require an address, a default route, and a real response.
    """
    p = run([NMCLI, "-t", "-f", "IP4.ADDRESS", "device", "show", "wlan0"], timeout=10)
    if b"/" not in p.stdout:
        return False, "wifi_no_ip"
    p = run([NMCLI, "-t", "-f", "IP4.GATEWAY", "device", "show", "wlan0"], timeout=10)
    gw = p.stdout.decode().strip().split(":", 1)[-1]
    if not gw:
        return False, "wifi_no_gateway"
    ping = run(["/bin/ping", "-c", "1", "-W", "3", gw], timeout=10)
    if ping.returncode != 0:
        return False, "wifi_gateway_unreachable"
    return True, None


# Waiting for the router after a join (#112, 2026-12-05). connectivity_ok
# above sends one ping, straight after `nmcli connection up` returns, and a
# join used to be rolled back when that one ping went unanswered. On a new
# unit whose router answered every other device, every join from the setup
# page and the panel ended "the router did not respond": the first moments
# after the radio switches from the setup network to the home one are when a
# ping is likeliest to be lost (ARP not yet resolved, the chip still settling).
# So a join now waits for the router for up to GATEWAY_WAIT_S, asking every
# GATEWAY_POLL_S. Two answers count, and only these:
#   - a ping, sent out of wlan0 (-I), so a unit with Ethernet plugged in
#     tests the link it just joined and not the cable;
#   - the router's entry in wlan0's neighbor table reaching REACHABLE,
#     which needs the router to have answered the kernel's own ARP question
#     (the pings ask it): a router that drops pings but is there.
# NetworkManager's CONNECTIVITY is not asked. Nothing here sets a checking
# URI, and without one it says "full" whenever there is a default route,
# which is exactly the half-working join this check exists to catch.
# A wrong password fails inside `nmcli connection up`, before any of this,
# so the wait never slows that answer down.
GATEWAY_WAIT_S = 30
GATEWAY_POLL_S = 2
# 2026-12-13 (#139): 30 s, and counted for each field from when its own wait
# starts. At 10 s, shared by the address and the gateway, a new radar next to
# its router failed with wifi_no_ip twice: `nmcli connection up` had returned
# on IPv6 alone while DHCPv4 was still going. The candidate now makes IPv4
# required (see add_candidate), so this is the second line, for a DHCP server
# that answers slowly after NetworkManager has reported the profile up.
GATEWAY_ADDR_WAIT_S = 30            # for DHCP's address, and then for its gateway
IP = "/bin/ip"


def _neighbour_reachable(gw, iface="wlan0"):
    try:
        p = run([IP, "neigh", "show", gw, "dev", iface], timeout=10)
    except Err:
        return False
    return p.returncode == 0 and b"REACHABLE" in p.stdout


def gateway_answers(wait_s=GATEWAY_WAIT_S, iface="wlan0"):
    """(True, None) once the router on `iface` answers; otherwise (False,
    why): wifi_no_ip, wifi_no_gateway or wifi_gateway_unreachable."""

    def field(name):
        # A slow NetworkManager (common just after the AP-to-station switch)
        # reads as "nothing yet", so the loops' own retries and deadlines
        # apply and the join's rollback still runs; an Err escaping here
        # would skip it.
        try:
            p = run([NMCLI, "-t", "-f", name, "device", "show", iface], timeout=10)
        except Err:
            return ""
        return p.stdout.decode("utf-8", "replace").strip().split(":", 1)[-1]

    for want, code in (("IP4.ADDRESS", "wifi_no_ip"), ("IP4.GATEWAY", "wifi_no_gateway")):
        # Each field has its own deadline (#139, 2026-12-13): a slow address
        # used to eat the gateway's time as well.
        since = time.monotonic()
        tries = GATEWAY_ADDR_WAIT_S // GATEWAY_POLL_S + 1
        for i in range(tries):
            value = field(want)
            if value and (want != "IP4.ADDRESS" or "/" in value):
                break
            if i == tries - 1 or time.monotonic() - since >= GATEWAY_ADDR_WAIT_S:
                return False, code
            time.sleep(GATEWAY_POLL_S)
    gw = field("IP4.GATEWAY")
    if not gw:
        return False, "wifi_no_gateway"
    # The router's wait_s starts once its address is known (#139), not when
    # the join began, so a slow DHCP never shortens it.
    start = time.monotonic()
    tries = wait_s // GATEWAY_POLL_S + 1
    for i in range(tries):
        try:
            if run(["/bin/ping", "-I", iface, "-c", "1", "-W", "2", gw], timeout=10).returncode == 0:
                return True, None
        except Err:
            pass
        if _neighbour_reachable(gw, iface):
            return True, None
        if i == tries - 1 or time.monotonic() - start >= wait_s:
            break
        time.sleep(GATEWAY_POLL_S)
    return False, "wifi_gateway_unreachable"


def gateway_worst_s():
    """The longest gateway_answers can take, every command at its limit."""
    addr = 2 * (GATEWAY_ADDR_WAIT_S + 10 + GATEWAY_POLL_S)
    return addr + 10 + GATEWAY_WAIT_S + 10 + 10 + GATEWAY_POLL_S


# Where NetworkManager keeps the profiles it saves: root's, mode 0600.
NM_KEYFILE_DIR = "/etc/NetworkManager/system-connections"
NM_PSK_SECTIONS = ("[wifi-security]", "[802-11-wireless-security]")


def keyfile_value(text):
    """`text` as a keyfile string value, written as NetworkManager's own
    writer (GLib's) writes one: a backslash doubled, each leading space as backslash-s.
    Nothing else is special in a value; v_psk has already refused control
    characters."""
    out = text.replace("\\", "\\\\")
    lead = len(out) - len(out.lstrip(" "))
    return "\\s" * lead + out[lead:]


def profile_keyfile(name):
    """The keyfile NetworkManager saved profile `name` in, or None: no such
    profile, more than one, or one kept anywhere else (netplan's are under
    /run and are not NetworkManager's to reload)."""
    p = run([NMCLI, "-t", "-f", "NAME,FILENAME", "connection", "show"], timeout=20)
    if p.returncode != 0:
        return None
    found = []
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        # nmcli -t writes a literal colon as \: and a backslash as \\
        parts = [re.sub(r"\\(.)", r"\1", part) for part in re.split(r"(?<!\\):", line)]
        if len(parts) == 2 and parts[0] == name:
            found.append(parts[1])
    if len(found) != 1 or os.path.dirname(found[0]) != NM_KEYFILE_DIR:
        return None
    return found[0]


def stored_psk_is(profile, psk):
    """Whether NetworkManager holds exactly `psk` for `profile`. It answers on
    stdout (a pipe only this process reads), unescaped, so the comparison is
    character for character."""
    p = run([NMCLI, "-s", "-e", "no", "-g", "802-11-wireless-security.psk",
             "connection", "show", profile], timeout=20)
    out = p.stdout.decode("utf-8", "replace")
    return p.returncode == 0 and (out[:-1] if out.endswith("\n") else out) == psk


def wifi_psk_by_keyfile(profile, psk):
    """Give `profile` its password without it ever being a command's
    argument (2026-11-15). True only when NetworkManager then answers with
    exactly that password; False leaves the profile as it was found, for the
    caller to fall back on the old route.

    The profile is one nmcli has just made, so the file is NetworkManager's
    own writing; all that is added is one psk= line under its security
    section, and the file is put back by rename, still root's and 0600 (the
    temporary name starts with a dot, which NetworkManager does not read).
    Then NetworkManager is told to read that one file again.
    """
    try:
        path = profile_keyfile(profile)
        text = read_shared(path) if path else None
        if text is None:
            return False
        lines = text.split("\n")
        heads = [i for i, line in enumerate(lines) if line.strip() in NM_PSK_SECTIONS]
        if len(heads) != 1:
            return False
        for line in lines[heads[0] + 1:]:
            if line.startswith("["):
                break
            if line.split("=", 1)[0].strip() == "psk":
                return False
        lines.insert(heads[0] + 1, "psk=" + keyfile_value(psk))
    except Exception:
        return False
    try:
        atomic_write(path, "\n".join(lines), mode=0o600)
        if run([NMCLI, "connection", "load", path], timeout=20).returncode == 0 \
                and stored_psk_is(profile, psk):
            return True
    except Exception:
        pass
    # It did not take. NetworkManager's own file goes back, and is read again,
    # so what the caller deletes and makes afresh is a profile it knows.
    with contextlib.suppress(Exception):
        atomic_write(path, text, mode=0o600)
        run([NMCLI, "connection", "load", path], timeout=20)
    return False


def wifi_connect(ssid, psk, hidden=False, confirm=False):
    """Add a candidate profile and try it, without disturbing the working one.

    The existing profile is never edited or deleted. If anything goes wrong
    -- wrong password, out of range, no DHCP, power cut -- the device still
    has its old network to fall back to, and pending.json (written and
    fsynced BEFORE the first mutation) tells the reconciler to put it back.

    With `confirm`, a join that works is kept in this same call, under the
    same lock (#112, 2026-12-05). The radar's screen, the setup network and
    the app all ask for that: none of them can confirm from the new network
    the way a browser on the LAN does, and confirming in a second call left a
    gap in which net-watchdog could roll the join back, while the screen said
    "Connected".
    """
    ssid = v_ssid(ssid)
    psk = v_psk(psk)
    _SECRETS.append(psk or "")

    known_good = nm_active_wifi_uuid()
    started = time.time()
    record = {
        "kind": "wifi",
        "startedAt": started,
        "deadline": started + CONFIRM_WINDOW_S,
        "knownGoodUuid": known_good,
        "candidate": CANDIDATE_PROFILE,
        "ssid": ssid,
    }
    write_pending(record)

    with contextlib.suppress(Exception):
        nm_delete_profile(CANDIDATE_PROFILE)

    def add_candidate():
        # IPv4 is required, IPv6 is not (#139, 2026-12-13). NetworkManager's
        # defaults let either one fail (ipv4.may-fail and ipv6.may-fail both
        # yes), so `connection up` could report the profile up on IPv6 alone,
        # before DHCPv4 had an address, and the radar needs IPv4 to reach its
        # router. With may-fail no, `up` waits for DHCPv4 (up to
        # ipv4.dhcp-timeout, inside WIFI_UP_WAIT_S) and fails with NM's "IP
        # configuration" error if it never comes, which _up_failure reads as
        # wifi_no_ip. These are for the join only: _promote_candidate puts
        # NetworkManager's defaults back, so later reconnects behave as before.
        argv = [NMCLI, "connection", "add", "type", "wifi", "con-name", CANDIDATE_PROFILE,
                "ifname", "wlan0", "ssid", ssid,
                "connection.autoconnect", "no",
                "ipv4.method", "auto", "ipv4.may-fail", "no", "ipv4.dhcp-timeout", str(WIFI_DHCP_TIMEOUT_S),
                "ipv6.method", "auto", "ipv6.may-fail", "yes"]
        if hidden:
            argv += ["wifi.hidden", "yes"]
        run(argv, timeout=20, check=True)
        if psk:
            run([NMCLI, "connection", "modify", CANDIDATE_PROFILE,
                 "wifi-sec.key-mgmt", "wpa-psk"], timeout=20, check=True)

    add_candidate()
    if psk and not wifi_psk_by_keyfile(CANDIDATE_PROFILE, psk):
        # The password went to nmcli as an argument until 2026-11-15, where
        # any local user could read it from /proc while that nmcli ran; nmcli
        # takes a property's value no other way. It now goes into the
        # profile's own keyfile (wifi_psk_by_keyfile), and this is the old
        # route, kept for when that one does not take: a profile that is not
        # a keyfile, a file laid out differently, a NetworkManager that
        # answers with anything but the password it was given. Joining the
        # WiFi matters more than the sub-second window, so the profile is
        # made again from nothing, exactly as before.
        #
        # Each time that happens the journal gets one line at warning
        # priority (the "<4>" is systemd's prefix for it), so a unit that
        # always falls back shows up in `journalctl -p warning` instead of
        # looking as if the keyfile route worked. A journal line and not a
        # count in the health report: nothing the report reads is setupd's
        # to write. On a radar running Raspberry Pi OS trixie the WiFi profile was seen to be a
        # keyfile under /etc/NetworkManager/system-connections on
        # 2026-11-15, which is the case the keyfile route expects; a real
        # join through it has not been run on a unit yet.
        print("<4>setupd: the WiFi password could not be set through the profile's keyfile; "
              "set through nmcli's arguments instead", flush=True)
        with contextlib.suppress(Exception):
            nm_delete_profile(CANDIDATE_PROFILE)
        add_candidate()
        run([NMCLI, "connection", "modify", CANDIDATE_PROFILE,
             "wifi-sec.psk", psk], timeout=20, check=True)

    t0 = time.time()
    code = _try_candidate(psk)
    if code and WIFI_JOIN_WEDGE_RESET and (stuck := _join_stuck(t0)):
        # The chip stopped answering during this join (#111, #112). The setup
        # network is already down for the join, so resetting the chip now
        # costs whoever started it nothing more; then the join is tried once
        # again. See the notes at WIFI_JOIN_WEDGE_RESET.
        _unstick_chip(stuck)
        if WIFI_WEDGE_RETRY_WPA2 and _offers_wpa2(ssid) and psk:
            with contextlib.suppress(Err):
                run([NMCLI, "connection", "modify", CANDIDATE_PROFILE,
                     "wifi-sec.pmf", "disable"], timeout=20)
        t1 = time.time()
        code = _try_candidate(psk)
        if code and (stuck := _join_stuck(t1)):
            # Wedged again (#112 review, 2026-12-05). The rollback that
            # follows has to bring back the old network or raise the setup
            # network on this same chip, which refuses every scan until it
            # is reset, so it is reset once more first; nothing else would
            # on a unit not yet set up. The attempt's own reason is kept
            # when it is about the password or the network: the line that
            # marks a wedge comes from the WPA3 (SAE) path, which a wrong
            # password on a WPA2/WPA3 router may log as well, and "press
            # Join again" with the same wrong password would never work.
            _unstick_chip(stuck)
            # A chip that refuses to join says nothing about the network, and
            # NetworkManager calls that "not found" (#240).
            if code not in WIFI_JOIN_OWN_REASONS or stuck == "refused":
                code = "wifi_chip_wedged"
    if code:
        wifi_rollback()
        raise Err(code, "")

    if confirm:
        _promote_candidate(ssid)
        clear_pending()
        return {"state": "ok", "ssid": ssid}
    # A browser on the LAN confirms from the new network. Its three minutes
    # start now, when the join has worked, not when it began: a join that
    # took two minutes left it one (#112, 2026-12-05).
    record["deadline"] = time.time() + CONFIRM_WINDOW_S
    write_pending(record)
    return {"state": "awaiting_confirm", "ssid": ssid,
            "confirmDeadline": record["deadline"]}


# `nmcli connection up` waits for NetworkManager, and until 2026-12-05 it was
# killed at 60 s with nothing to catch the timeout: the error left wifi_connect
# with pending.json still there and the setup network down until net-watchdog
# next looked. Now nmcli is told how long to wait, and is given 15 s more.
WIFI_UP_WAIT_S = 45
# How long DHCPv4 gets inside that wait (#139, 2026-12-13): less than
# WIFI_UP_WAIT_S, so NetworkManager says why (no address) before nmcli gives up.
WIFI_DHCP_TIMEOUT_S = 30


def _up_failure(err, psk):
    """The reason for a failed `nmcli connection up`, from its stderr,
    already lowercased."""
    if "secrets" in err or "password" in err:
        # NetworkManager asked for a password: with none given, that is the
        # answer, rather than "that password was not accepted" (#112).
        return "wifi_auth_failed" if psk else "wifi_psk_required"
    if "not found" in err or "no network" in err:
        return "wifi_ssid_not_found"
    if "ip configuration" in err or "dhcp" in err:
        # "IP configuration could not be reserved (no available address,
        # timeout, etc.)": the router took the password but DHCPv4 gave no
        # address in time (#139, 2026-12-13). After the password check, so a
        # password NetworkManager refused is still called that.
        return "wifi_no_ip"
    return "wifi_failed"


def _try_candidate(psk):
    """Bring the candidate up and wait for its router. None when it works,
    otherwise the reason."""
    try:
        up = run([NMCLI, "--wait", str(WIFI_UP_WAIT_S), "connection", "up", CANDIDATE_PROFILE],
                 timeout=WIFI_UP_WAIT_S + 15)
    except Err:
        return "wifi_failed"
    if up.returncode != 0:
        return _up_failure(redact(up.stderr.decode("utf-8", "replace")).lower(), psk)
    try:
        ok, why = gateway_answers()
    except Err:
        return "wifi_failed"
    return None if ok else why


def _promote_candidate(ssid):
    # One modify, so a power cut can't leave the profile half promoted:
    # autoconnect on but still named the candidate, which net-watchdog doesn't
    # count as a saved network. autoconnect-retries 0: NetworkManager never
    # runs out of reconnect attempts after a router outage (#83). By default
    # it tries four times and then blocks the network for a while, which a
    # router that re-keys or restarts can use up. A power cut after this and
    # before clear_pending is safe: rollback deletes the candidate by its old
    # name, which this profile no longer has.
    #
    # The join's strict IPv4 settings go back to NetworkManager's defaults in
    # the same modify (#139, 2026-12-13). ipv4.may-fail no with a 30 s DHCP
    # timeout is right for the first join, where an answer is wanted fast. On
    # a saved network it would change reconnects: after a router reboot whose
    # DHCP server comes up after its WiFi, the link would drop at 30 s and
    # loop through autoconnect retries (net-watchdog counting each failed
    # probe) instead of staying up on IPv6 until DHCPv4 answers, as saved
    # networks always have. dhcp-timeout 0 means NetworkManager's default.
    run([NMCLI, "connection", "modify", CANDIDATE_PROFILE,
         "connection.autoconnect", "yes", "connection.autoconnect-retries", "0",
         "ipv4.may-fail", "yes", "ipv4.dhcp-timeout", "0",
         "connection.id", f"fr-{ssid[:24]}"], timeout=20)


def wifi_confirm():
    """Promote the candidate only once someone has proved they can still reach
    the device on the new network."""
    pend = read_pending()
    if not pend or pend.get("kind") != "wifi":
        raise Err("nothing_pending")
    _promote_candidate(pend["ssid"])
    clear_pending()
    return {"state": "ok", "ssid": pend.get("ssid")}


# ---- a chip that wedges during a join (#111 with #112, 2026-12-05) ---------
# On some routers (WPA2/WPA3 transition mode seen) the onboard BCM43455 fails
# its first association, logging "brcmf_cyw_notify_ext_auth_req ... -22", and
# then refuses every scan (-52) until it is reset (raspberrypi/linux#7730).
# net-watchdog's reset (#111) runs only on a claimed unit with the setup
# network down, so it never helped during first-run setup. A join now looks
# at the kernel log for those lines after a failure, and if they are there
# resets the chip (the same steps as wifi_reset) and tries once more.
#
# WIFI_WEDGE_RETRY_WPA2 makes that second try WPA2 only, with protected
# management frames off, which should keep NetworkManager from offering SAE
# (WPA3) to the router, so the chip's WPA3 path that wedges is not used. It
# is off until it has been checked on a bench unit: after such a join,
# `wpa_cli -i wlan0 status` must say key_mgmt=WPA2-PSK. If it still says SAE,
# the other way is the 64-digit key (the PBKDF2 of the password and network
# name), which a WPA3 join cannot use. Never for a WPA3-only network.
WIFI_JOIN_WEDGE_RESET = True
WIFI_WEDGE_RETRY_WPA2 = False
WIFI_EXT_AUTH_ERROR = re.compile(r"ext_auth_req.*-22")
WIFI_JOIN_WEDGE_MIN_ERRORS = 3
# A join's reasons that say what is wrong with the password or the network,
# kept over "the chip wedged" when both apply.
WIFI_JOIN_OWN_REASONS = ("wifi_auth_failed", "wifi_psk_required", "wifi_ssid_not_found")


def wifi_wedged_since(t0):
    """Whether the kernel log since t0 shows the chip wedged. Never raises;
    False when it is not a brcmfmac chip or the log can't be read."""
    try:
        if not os.path.isdir(os.path.join(SYS_MODULE, "brcmfmac")):
            return False
        p = run([JOURNALCTL, "-k", "--since", f"@{int(t0)}", "--no-pager", "-o", "cat"], timeout=30)
        if p.returncode != 0:
            return False
        lines = p.stdout.decode("utf-8", "replace").splitlines()
    except Exception:
        return False
    if any(WIFI_EXT_AUTH_ERROR.search(line) for line in lines):
        return True
    return sum(1 for line in lines if WIFI_SCAN_ERROR.search(line)) >= WIFI_JOIN_WEDGE_MIN_ERRORS


def _join_stuck(t0):
    """What the chip did to a join begun at t0: "scan" when it stopped
    scanning, "refused" when it refused to join (#240), None for neither."""
    if wifi_wedged_since(t0):
        return "scan"
    if os.path.isdir(os.path.join(SYS_MODULE, "brcmfmac")) and wifi_joins_refused(t0):
        return "refused"
    return None


def _unstick_chip(how):
    if how == "refused":
        _reload_chip()
    else:
        _reset_wifi_chip(mark=False)


def _offers_wpa2(ssid):
    """Whether a fresh scan shows `ssid` offering WPA2 (or WPA1) besides
    anything else. Fresh, because a wedged chip scanned nothing."""
    try:
        p = run([NMCLI, "-t", "-f", "SSID,SECURITY", "device", "wifi", "list", "--rescan", "yes"],
                timeout=30)
    except Err:
        return False
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        parts = nm_fields(line)
        if len(parts) >= 2 and parts[0] == ssid and re.search(r"\bWPA[12]\b", parts[1]):
            return True
    return False


def wifi_connect_worst_s():
    """The longest wifi_connect can take, every command at its limit: making
    the profile, two tries each with its wait for the router, the kernel log
    and wpa_supplicant's read twice, a chip reset between them and another after the second, and
    a rollback."""
    prep = 20 + 20 + 20 + 20 + 20 + 20 + 20 + 20       # delete, add, modify, keyfile, load, read back, fallback
    one_try = WIFI_UP_WAIT_S + 15 + gateway_worst_s()
    rollback = 20 + one_try + hotspot_start_worst_s()
    return prep + 2 * one_try + 4 * 30 + 30 + 20 + 2 * reset_chip_worst_s() + rollback


def wifi_rollback():
    """Undo an unconfirmed change. Must never itself throw."""
    pend = read_pending()
    # First: deleting the candidate also ends an activation a killed nmcli
    # left running in NetworkManager.
    with contextlib.suppress(Exception):
        nm_delete_profile(CANDIDATE_PROFILE)
    ok = False
    if pend and pend.get("knownGoodUuid"):
        with contextlib.suppress(Exception):
            run([NMCLI, "--wait", str(WIFI_UP_WAIT_S), "connection", "up", pend["knownGoodUuid"]],
                timeout=WIFI_UP_WAIT_S + 15)
        # As patient as a join (#112, 2026-12-05): one lost ping here took a
        # unit off the home network it had just got back onto, to its setup
        # network.
        with contextlib.suppress(Exception):
            ok, _ = gateway_answers()
    else:
        with contextlib.suppress(Exception):
            ok, _ = connectivity_ok()
    clear_pending()
    if not ok:
        # Last resort: make the device reachable by its own hotspot rather
        # than leaving it dark. This is the path that turns "unrecoverable
        # brick" into "join StratoScan-Setup from a phone".
        with contextlib.suppress(Exception):
            hotspot_start()
    return {"rolledBack": True, "connectivity": ok}


def hotspot_start():
    # An access point can't come up on a radio that is off; a WiFi reset
    # cut short could have left it so (#111, 2026-12-04).
    ensure_wifi_radio(always=True)
    run([NMCLI, "connection", "delete", HOTSPOT_PROFILE], timeout=20)
    psk = hotspot_psk()
    run([NMCLI, "device", "wifi", "hotspot", "ifname", "wlan0",
         "con-name", HOTSPOT_PROFILE, "ssid", "StratoScan-Setup",
         "password", psk], timeout=45)
    # Raised only when asked (#106, 2026-12-04): NetworkManager must never
    # choose the setup network by itself, after a reboot or a failed join,
    # over a saved home network that has come back. Whoever wants it up --
    # net-watchdog, wifi_rollback, the panel's switch -- calls this. The
    # network is up by now, so a slow nmcli here does not fail the start.
    with contextlib.suppress(Exception):
        run([NMCLI, "connection", "modify", HOTSPOT_PROFILE,
             "connection.autoconnect", "no"], timeout=20)
    return {"ssid": "StratoScan-Setup", "psk": psk}


def v_hotspot_psk(text):
    psk = v_psk(text.strip()) if isinstance(text, str) else None
    if psk is None:
        raise Err("bad_psk", "empty")
    return psk


# The setup network's password: 12 characters from 31 that are hard to
# misread (about 59 bits) for any made since 2026-11-15; it was 10. One a
# unit already has is kept as it is until that unit is erased.
HOTSPOT_PSK_CHARS = "23456789abcdefghjkmnpqrstuvwxyz"
HOTSPOT_PSK_LEN = 12


def new_hotspot_psk():
    """Make and save a new setup-network password. ONLY while the setup
    network is down, and only by a caller that holds the state lock: the
    screen and the setup QR show what this file holds, and hotspot_start
    gives the network what this file holds, so the two agree as long as the
    file never changes under a running network or between hotspot_start
    reading it and raising the network."""
    import secrets as _s
    psk = "".join(_s.choice(HOTSPOT_PSK_CHARS) for _ in range(HOTSPOT_PSK_LEN))
    atomic_write(HOTSPOT_PSK, psk, mode=0o600)
    return psk


def hotspot_psk():
    """The setup network's password: the same one every time it comes up, so
    a phone that joined once rejoins by itself and the value on the screen
    stays right. A new one is made when there is none, when the saved one is
    not a password the network could be raised with (an empty or damaged
    file would otherwise mean no setup network at all), and when the unit is
    erased for its next owner (reset_full). Because it may write, it is for
    callers that hold the state lock (hotspot_start, under every verb that
    reaches it); hotspot_info reads with saved_hotspot_psk."""
    psk = saved_hotspot_psk()
    return psk if psk is not None else new_hotspot_psk()


def saved_hotspot_psk():
    """The saved setup-network password, or None when there is none the
    network could be raised with. Never writes."""
    try:
        with open(HOTSPOT_PSK) as f:
            return v_hotspot_psk(f.read(256))
    except (FileNotFoundError, ValueError, Err):
        return None


def hotspot_info():
    """What the screen and the setup QR show: the setup network's name, its
    password, whether it is up, and its address.

    A read, so it runs without the state lock, and until 2026-11-15 it could
    still write: with no usable password saved it made one, at any moment,
    including between hotspot_start (under the lock) reading the password
    and raising the network -- the screen then showed one password and the
    network used another. Now it only reads. When there is nothing to read
    it takes the lock to make one; if a change is in progress it answers
    with no password this time (that change may be raising the network and
    making it) and the next look, a few seconds later, has it.
    """
    psk = saved_hotspot_psk()
    if psk is None:
        try:
            with state_lock():
                psk = hotspot_psk()
        except Err as e:
            if e.code != "busy":
                raise
    return {"ssid": "StratoScan-Setup", "psk": psk,
            "active": hotspot_active(), "address": hotspot_address()}


def hotspot_state():
    """True when the setup network is up, False when it is down, None when
    NetworkManager did not answer (nmcli failed), which is neither."""
    p = run([NMCLI, "-t", "-f", "NAME", "connection", "show", "--active"], timeout=15)
    if p.returncode != 0:
        return None
    return HOTSPOT_PROFILE in p.stdout.decode("utf-8", "replace")


def hotspot_active():
    """Whether the AP is actually up right now, not merely configured.

    The onboarding screen branches on this: telling an owner to join
    'StratoScan-Setup' when the device is already on their WiFi sends them
    looking for a network that does not exist.
    """
    return bool(hotspot_state())


def hotspot_stop():
    with contextlib.suppress(Exception):
        nm_delete_profile(HOTSPOT_PROFILE)
    return {"stopped": True}


# net-watchdog's retry of the saved WiFi networks (#106, 2026-12-04). It used
# to take the hotspot down and run `nmcli device connect wlan0`, and
# NetworkManager chose the hotspot's profile, still saved, every time: a bench
# unit stayed on its setup network for half an hour after its router came
# back. Now the hotspot's profile is deleted first, as hotspot_stop does, and
# each saved network is brought up by UUID, likeliest first. By UUID and not
# by name because two profiles can share one: wifi_confirm names a network
# fr-<ssid> and never removes an older profile of that name, so joining the
# same network again after a router's password changed leaves the old
# profile, with the old password, beside the new one. The whole retry is one
# verb under the change lock, so nothing from the panel or a phone runs in
# the middle of it. RETRY_JOIN_WAIT_S is how long nmcli waits for one network
# to be joined (a real join took 4 s; a slow router takes longer), and then
# the gateway is looked for up to RETRY_POLLS times, RETRY_POLL_S apart.
RETRY_JOIN_WAIT_S = 30
RETRY_POLLS = 3
RETRY_POLL_S = 5
RETRY_UNSEEN = b"could not be found"     # nmcli's words for a network no scan saw
RETRY_TIMED_OUT = 3                     # its exit code when --wait ran out
WIFI_UNSEEN_MARK = "/run/stratoscan-net/wifi-unseen"     # the radio was last turned off and on for this
MIN_UNSEEN_RESET_INTERVAL_S = 30 * 60
RETRY_MAX_PROFILES = 4      # bounds how long the setup network is away
IW = "/usr/sbin/iw"


def nm_fields(line):
    """One line of `nmcli -t` split into its fields: nmcli escapes a colon in
    a value as \\: and a backslash as \\\\."""
    fields, cur, esc = [], [], False
    for ch in line:
        if esc:
            cur.append(ch)
            esc = False
        elif ch == "\\":
            esc = True
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    fields.append("".join(cur))
    return fields


def saved_wifi_profiles():
    """The WiFi profiles NetworkManager could join, the setup hotspot and an
    unconfirmed candidate aside, as (uuid, name), in the order NetworkManager
    itself would try them: highest autoconnect priority first, then the one
    used most recently. None when nmcli can't be asked."""
    try:
        p = run([NMCLI, "-t", "-f", "UUID,TYPE,AUTOCONNECT-PRIORITY,TIMESTAMP,NAME",
                 "connection", "show"], timeout=20)
    except Err:
        return None
    if p.returncode != 0:
        return None
    found = []
    for line in p.stdout.decode("utf-8", "replace").splitlines():
        f = nm_fields(line)
        if len(f) < 5:
            continue
        uuid, kind, name = f[0], f[1], ":".join(f[4:])
        if kind != "802-11-wireless" or name in (HOTSPOT_PROFILE, CANDIDATE_PROFILE) \
                or not RE_UUID.match(uuid):
            continue
        try:
            rank = (int(f[2]), int(f[3]))
        except ValueError:
            rank = (0, 0)
        found.append((rank, uuid, name))
    found.sort(key=lambda x: x[0], reverse=True)
    return [(uuid, name) for _, uuid, name in found]


def hotspot_clients():
    """How many devices are on the setup network; None when iw can't say."""
    try:
        p = run([IW, "dev", "wlan0", "station", "dump"], timeout=10)
    except (Err, OSError):
        return None
    if p.returncode != 0:
        return None
    return sum(1 for line in p.stdout.decode("utf-8", "replace").splitlines()
               if line.startswith("Station "))


def _gateway_answers():
    for i in range(RETRY_POLLS):
        with contextlib.suppress(Err):
            if connectivity_ok()[0]:
                return True
        if i < RETRY_POLLS - 1:
            time.sleep(RETRY_POLL_S)
    return False


def wifi_retry_saved(unclaimed=False):
    """Try the saved WiFi networks; for net-watchdog, under the change lock.

    On a unit nobody has claimed (`unclaimed`), someone may be part-way
    through setting it up from a phone, and that phone loses the setup page
    whenever the setup network goes away. So while any device is on the
    setup network nothing is touched, and otherwise only the likeliest
    network is tried, which keeps the setup network away for about a minute
    at most, not several.
    """
    # No saved network can be joined on a radio that is off; a WiFi reset
    # cut short could have left it so (#111, 2026-12-04).
    ensure_wifi_radio(always=True)
    profiles = saved_wifi_profiles()
    if not profiles:
        return {"tried": 0, "joined": None,
                "why": "no saved network" if profiles == [] else "nmcli did not answer"}
    was_up = hotspot_state()
    if unclaimed:
        if was_up and (hotspot_clients() or 0) > 0:
            return {"tried": 0, "joined": None, "why": "someone is on the setup network"}
        profiles = profiles[:1]
    else:
        profiles = profiles[:RETRY_MAX_PROFILES]
    if was_up is not False:
        # Deleted, not brought down, or NetworkManager may choose it again.
        with contextlib.suppress(Exception):
            nm_delete_profile(HOTSPOT_PROFILE)
    refused = None                      # the first network the chip would not join
    unseen = None                       # the first it did not see, or got no answer from
    for n, (uuid, name) in enumerate(profiles, 1):
        t0 = time.time()
        how = {}
        if _bring_up_saved(uuid, how):
            _forget_mark(WIFI_REFUSED_MARK)
            return {"tried": n, "joined": name}
        if refused is None and not unclaimed and wifi_joins_refused(t0):
            refused = (uuid, name)
        if unseen is None and how.get("unseen"):
            unseen = (uuid, name)
    reset = {}
    if unseen and not refused and not unclaimed and _cycle_radio_unseen():
        # In its first minutes after a start the chip can miss a network that
        # is there all along (#92, 2026-10-28): raising the setup network,
        # seven minutes in, used to be what cleared it.
        if _bring_up_saved(unseen[0]):
            return {"tried": len(profiles), "joined": unseen[1], "radio": True}
    if refused:
        reset = _reload_refusing_chip()
        if reset.get("reset"):
            t0 = time.time()
            if reset.get("wlan0") and _bring_up_saved(refused[0]):
                _forget_mark(WIFI_REFUSED_MARK)
                return {"tried": len(profiles), "joined": refused[1], **reset}
            # The reload is not enough here: ask for the next one an hour from
            # now, and let net-watchdog decide on a restart.
            with contextlib.suppress(OSError):
                _touch_mark(WIFI_REFUSED_MARK)
            reset["stuck"] = bool(reset.get("wlan0")) and wifi_joins_refused(t0)
    restored = False
    if was_up:
        # It was up and must not stay away. When nmcli could not say whether
        # it was up, net-watchdog's next look raises it if it is needed.
        with contextlib.suppress(Exception):
            hotspot_start()
            restored = True
    return {"tried": len(profiles), "joined": None, "hotspot": restored,
            "refused": bool(refused), **reset}


def _cycle_radio_unseen():
    """Turn the WiFi radio off and on, for a network that isn't seen. Called
    with the setup network already down, under the change lock. True when it
    was done and the radio is back: not while a WiFi change waits to be
    confirmed, and at most every MIN_UNSEEN_RESET_INTERVAL_S, as a router that
    is simply off looks the same."""
    last = _mark_time(WIFI_UNSEEN_MARK)
    if read_pending() is not None or (
            last is not None and 0 <= time.time() - last < MIN_UNSEEN_RESET_INTERVAL_S):
        return False
    try:
        _touch_mark(WIFI_UNSEEN_MARK)
        _touch_mark(wifi_radio_mark())
        with contextlib.suppress(Err):
            run([NMCLI, "radio", "wifi", "off"], timeout=20)
        time.sleep(WIFI_RADIO_OFF_S)
        if not wifi_radio_on():
            return False
        time.sleep(WIFI_SETTLE_S)
        return True
    except Exception:
        return False                # the setup network is still to be brought back


def _bring_up_saved(uuid, how=None):
    """Bring one saved network up; True when its router answers. `how` is
    told "unseen" when no scan saw it or the wait for it ran out."""
    try:
        up = run([NMCLI, "--wait", str(RETRY_JOIN_WAIT_S), "connection", "up", "uuid", uuid],
                 timeout=RETRY_JOIN_WAIT_S + 15)
    except Err:
        return False
    if how is not None:
        how["unseen"] = up.returncode == RETRY_TIMED_OUT or RETRY_UNSEEN in (up.stderr or b"")
    return up.returncode == 0 and _gateway_answers()


def wifi_retry_worst_s():
    """The longest wifi_retry_saved can take, every command at its limit: the
    networks each tried once with the log read after, the driver reloaded (or
    the radio turned off and on, which is quicker), one network tried again
    and its log read, and the setup network back."""
    one_try = RETRY_JOIN_WAIT_S + 15 + RETRY_POLLS * 30 + (RETRY_POLLS - 1) * RETRY_POLL_S
    return (15 + _radio_on_worst_s() + 20 + 15 + 20 + RETRY_MAX_PROFILES * (one_try + 30)
            + reload_worst_s() + one_try + 30 + hotspot_start_worst_s())


# A chip that refuses to join (#240, 2026-12-22). With the router up all along,
# the chip can scan and find the network while the driver turns down every try
# to join it on the spot: wpa_supplicant logs "Association request to the
# driver failed" three times a retry, for as long as the retries go on, and a
# restart of the radar clears it. The reset above does not notice, because it
# looks for scans that fail.
#
# The line needs a network that was just seen, so a router that is off never
# causes it; nor does a wrong password, which the chip does try. In twenty
# days of journal it was logged in this state and at no other time.
# Bringing the setup network up and down did not clear it, so the driver is
# reloaded, without trying the radio first: a chip in this state scans, so
# the check that follows a radio reset would call it well.
WIFI_JOIN_REFUSED = "Association request to the driver failed"
WIFI_JOIN_REFUSED_MIN = 2
WPA_UNIT = "wpa_supplicant.service"
# Left when a reload did not help; until it is this old no other is made for
# this reason. A join by the retry removes it, and net-watchdog does once it
# sees the WiFi working, however it came back.
WIFI_REFUSED_MARK = "/run/stratoscan-net/wifi-refused"
MIN_REFUSED_RESET_INTERVAL_S = 60 * 60


def wifi_joins_refused(t0):
    """Whether the driver has turned down joins since t0, by wpa_supplicant's
    journal. False when it can't be read. Never raises."""
    try:
        p = run([JOURNALCTL, "--boot", "--since", f"@{int(t0)}", "--no-pager", "-o", "cat",
                 "_SYSTEMD_UNIT=" + WPA_UNIT], timeout=30)
        if p.returncode != 0:
            return False
        return p.stdout.decode("utf-8", "replace").count(WIFI_JOIN_REFUSED) >= WIFI_JOIN_REFUSED_MIN
    except Exception:
        return False


def _reload_refusing_chip():
    """Reload the driver of a chip that refuses to join, when one is due.
    Called with the setup network already down, under the change lock.
    {"reset": None, "why": ...} when it is not, as wifi_reset."""
    if read_pending() is not None:
        return {"reset": None, "why": "a WiFi change is waiting to be confirmed"}
    if not os.path.isdir(os.path.join(SYS_MODULE, "brcmfmac")):
        return {"reset": None, "why": "the WiFi is not a brcmfmac chip"}
    for mark, gap in ((WIFI_RESET_MARK, MIN_WIFI_RESET_INTERVAL_S),
                      (WIFI_REFUSED_MARK, MIN_REFUSED_RESET_INTERVAL_S)):
        last = _mark_time(mark)
        if last is not None and 0 <= time.time() - last < gap:
            return {"reset": None, "why": f"the last reset was {int(time.time() - last)}s ago"}
    try:
        _touch_mark(WIFI_RESET_MARK)
        return _reload_chip()
    except Exception as e:
        # The setup network is still to be brought back, whatever went wrong.
        return {"reset": None, "why": f"the reload failed ({type(e).__name__})"}


def _reload_chip():
    """Reload the driver and give NetworkManager time to take wlan0 back."""
    back = reload_wifi_driver()
    radio = wifi_radio_on() if back else None
    if back:
        time.sleep(WIFI_SETTLE_S)
    return {"reset": "driver", "wlan0": back, "radio": radio}


def reload_worst_s():
    """The longest _reload_chip can take, every command at its timeout."""
    return 30 + 30 + WIFI_IFACE_WAIT_S + 30 + WIFI_IFACE_WAIT_S + _radio_on_worst_s() + WIFI_SETTLE_S


# Resetting a WiFi chip that has stopped scanning, for net-watchdog (#111,
# 2026-12-04). The onboard BCM43455 (brcmfmac) can fail its first join and
# then refuse every scan, "brcmf_run_escan: error (-52)" about once a second,
# until something resets it: on a bench unit only raising the setup network
# did, seven minutes in. The same signature is reported upstream for the
# Pi 5, where reloading the driver cleared it at once. So this does the least
# that can work first, the radio off and on, and reloads the driver only when
# the chip still refuses a scan after that. It is a verb anything on this
# socket can ask for, so it decides for itself whether a reset is due: only
# with the errors in the kernel log right now, never while the setup network
# is up (bringing that up resets the chip anyway, and a phone may be on it)
# or a WiFi change waits to be confirmed, and no more than once every
# MIN_WIFI_RESET_INTERVAL_S. The markers for that are in net-watchdog's
# directory under /run, not RUN_DIR, which goes whenever this service
# restarts; a reboot clears them, which is right.
WIFI_SCAN_ERROR = re.compile(r"brcmf_(?:run_escan|cfg80211_scan): (?:scan )?error \(-52\)")
WIFI_WEDGE_WINDOW_S = 180
WIFI_WEDGE_MIN_ERRORS = 10
WIFI_STILL_WEDGED_ERRORS = 2        # one failed scan logs two lines
WIFI_RESET_MARK = "/run/stratoscan-net/wifi-reset"
# Left by a driver reload, so that a reload whose second half failed (the
# driver unloaded and never loaded again, no wlan0) is tried again at the
# next check rather than refused as "not a brcmfmac chip" (#111, 2026-12-04).
WIFI_DRIVER_MARK = "/run/stratoscan-net/wifi-driver-reloaded"
MIN_WIFI_RESET_INTERVAL_S = 10 * 60
WIFI_RADIO_OFF_S = 3
WIFI_RADIO_TRIES = 3
WIFI_RADIO_RETRY_S = 2
WIFI_SETTLE_S = 10                  # time for NetworkManager to take the device back
WIFI_SCAN_TRIES = 4
WIFI_SCAN_RETRY_S = 3
WIFI_IFACE_WAIT_S = 30
JOURNALCTL = "/usr/bin/journalctl"
JOURNAL_DIRS = ("/var/log/journal", "/run/log/journal")
FIRSTBOOT_LOG = "/var/log/stratoscan-firstboot.log"
MODPROBE = "/usr/sbin/modprobe"
SYS_MODULE = "/sys/module"
SYS_NET = "/sys/class/net"
RE_BRCMFMAC_VENDOR = re.compile(r"^brcmfmac_[a-z0-9_]{1,32}$")
# iw's answer to a scan it could not start yet, rather than one the chip
# refused: busy (a scan of NetworkManager's in flight) or the link not up yet.
RE_SCAN_NOT_YET = re.compile(r"\((?:-16|-100)\)")


def wifi_radio_mark():
    """Kept while a reset has the radio off (#111, 2026-12-04). It is on
    disk, not under /run, because NetworkManager keeps the radio's off state
    across a reboot too: if setupd stops or the power goes in the seconds the
    radio is off, this is how the next start knows to turn it back on. Only
    then: an owner who turned the WiFi off by hand is left alone."""
    return os.path.join(PRIVATE_DIR, "wifi-radio-off")


def wifi_scan_errors(window_s):
    """Lines in this boot's kernel log of the WiFi chip refusing to scan in
    the last window_s; None when the log could not be read."""
    try:
        p = run([JOURNALCTL, "-k", "--since", f"-{max(1, int(window_s))}s",
                 "--no-pager", "-o", "cat"], timeout=30)
    except Err:
        return None
    if p.returncode != 0:
        return None
    return sum(1 for line in p.stdout.decode("utf-8", "replace").splitlines()
               if WIFI_SCAN_ERROR.search(line))


def wifi_radio_enabled():
    """True when NetworkManager has the WiFi radio on, False when off, None
    when it did not say."""
    try:
        p = run([NMCLI, "radio", "wifi"], timeout=15)
    except Err:
        return None
    if p.returncode != 0:
        return None
    state = p.stdout.decode("utf-8", "replace").strip()
    return True if state == "enabled" else False if state == "disabled" else None


def wifi_radio_on():
    """Turn the WiFi radio on and see that it is on, trying a few times; a
    radio left off would leave the unit with no WiFi and no setup network,
    across reboots. True once it is on; the reset's mark is cleared then."""
    for i in range(WIFI_RADIO_TRIES):
        with contextlib.suppress(Err):
            run([NMCLI, "radio", "wifi", "on"], timeout=20)
        if wifi_radio_enabled():
            with contextlib.suppress(FileNotFoundError):
                os.unlink(wifi_radio_mark())
            return True
        if i < WIFI_RADIO_TRIES - 1:
            time.sleep(WIFI_RADIO_RETRY_S)
    return False


def ensure_wifi_radio(always=False):
    """Turn the radio back on if a reset left it off (its mark is still
    there), or, with `always`, whenever it is off: the setup network and a
    retry of the saved networks both need it, and nothing in StratoScan
    turns it off for good (#111, 2026-12-04). Never raises."""
    with contextlib.suppress(Exception):
        if os.path.lexists(wifi_radio_mark()) or (always and wifi_radio_enabled() is False):
            wifi_radio_on()


def _scan_accepted():
    """Ask the chip for a scan directly, so its own answer is the judge: 0
    when it starts one, the -52 a wedged chip gives back otherwise. Busy or
    not up yet is asked again a few times; no clear yes is a no."""
    for i in range(WIFI_SCAN_TRIES):
        try:
            p = run([IW, "dev", "wlan0", "scan", "trigger"], timeout=15)
        except Err:
            return False
        if p.returncode == 0:
            return True
        said = (p.stdout + p.stderr).decode("utf-8", "replace")
        if not RE_SCAN_NOT_YET.search(said):
            return False
        if i < WIFI_SCAN_TRIES - 1:
            time.sleep(WIFI_SCAN_RETRY_S)
    return False


def _still_wedged(since):
    """After a reset finished at `since`, does the chip still refuse to
    scan? Silence in the kernel log is not enough, since no scan may have
    reached the driver at all, so the chip must accept a scan asked of it,
    and nothing it logged after `since` may say otherwise. A log that can't
    be read counts as still wedged: the next step costs seconds, a chip left
    wedged costs the network."""
    time.sleep(WIFI_SETTLE_S)
    if not _scan_accepted():
        return True
    n = wifi_scan_errors(time.time() - since)
    return n is None or n >= WIFI_STILL_WEDGED_ERRORS


def _wlan0_present():
    return os.path.exists(os.path.join(SYS_NET, "wlan0"))


def _wlan0_back():
    for _ in range(WIFI_IFACE_WAIT_S):
        if _wlan0_present():
            return True
        time.sleep(1)
    return _wlan0_present()


def reload_wifi_driver():
    """Unload brcmfmac and load it again, which restarts the chip's firmware.
    True when wlan0 is back afterwards.

    On the 6.18 kernels the Infineon part of the driver is its own module
    (brcmfmac_cyw), which holds brcmfmac, so it is unloaded first; loading
    brcmfmac loads it again by itself. Only brcmfmac_* holders are unloaded;
    with anything else holding the driver the unload fails and nothing is
    lost. The country comes back from the kernel command line, where
    set_wifi_country keeps it.
    """
    _touch_mark(WIFI_DRIVER_MARK)
    try:
        holders = sorted(h for h in os.listdir(os.path.join(SYS_MODULE, "brcmfmac", "holders"))
                         if RE_BRCMFMAC_VENDOR.match(h))
    except OSError:
        holders = []
    with contextlib.suppress(Err):
        run([MODPROBE, "-r"] + holders + ["brcmfmac"], timeout=30)
    with contextlib.suppress(Err):
        run([MODPROBE, "brcmfmac"], timeout=30)
    if _wlan0_back():
        return True
    with contextlib.suppress(Err):       # once more: a load can race the unload
        run([MODPROBE, "brcmfmac"], timeout=30)
    return _wlan0_back()


def _mark_time(path):
    try:
        return os.lstat(path).st_mtime
    except OSError:
        return None


def _forget_mark(path):
    with contextlib.suppress(OSError):
        os.unlink(path)


def _touch_mark(path):
    """A fresh empty file at path, stamped now; never written through a link."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        now = time.time()
        os.utime(fd, (now, now))
    finally:
        os.close(fd)


def wifi_reset():
    """Reset a WiFi chip that has stopped scanning; for net-watchdog, under
    the change lock. Returns {"reset": None, "why": ...} when no reset was
    due, else {"reset": "radio"|"driver"|"load", "errors": n, ...}."""
    if read_pending() is not None:
        return {"reset": None, "why": "a WiFi change is waiting to be confirmed"}
    ensure_wifi_radio()
    if not _wlan0_present() and os.path.lexists(WIFI_DRIVER_MARK):
        # A reload this boot left no wlan0: load the driver again. It costs
        # nothing, as there is no WiFi to lose, and it is not held by the
        # interval, which would otherwise leave the unit with no WiFi and no
        # setup network until a reboot the brake may hold for hours.
        back = reload_wifi_driver()
        return {"reset": "load", "wlan0": back, "radio": wifi_radio_on() if back else None}
    if not os.path.isdir(os.path.join(SYS_MODULE, "brcmfmac")):
        return {"reset": None, "why": "the WiFi is not a brcmfmac chip"}
    up = hotspot_state()
    if up is not False:
        return {"reset": None, "why": "the setup network is up" if up
                else "NetworkManager did not answer"}
    errors = wifi_scan_errors(WIFI_WEDGE_WINDOW_S)
    if errors is None or errors < WIFI_WEDGE_MIN_ERRORS:
        return {"reset": None, "why": "the WiFi chip is scanning" if errors is not None
                else "the kernel log could not be read"}
    last = _mark_time(WIFI_RESET_MARK)
    if last is not None and 0 <= time.time() - last < MIN_WIFI_RESET_INTERVAL_S:
        return {"reset": None, "errors": errors,
                "why": f"the last reset was {int(time.time() - last)}s ago"}
    r = _reset_wifi_chip()
    r["errors"] = errors
    return r


def _reset_wifi_chip(mark=True):
    """The reset itself: the radio off and on, and the driver reloaded when
    the chip still refuses a scan. wifi_reset calls it once its own checks
    say a reset is due, and touches the mark that net-watchdog's interval
    counts. A join calls it directly (#112, 2026-12-05), with the setup
    network already down, and leaves that mark alone (mark=False; #112
    review, 2026-12-05): a join is started by a person, not a loop, and a
    join's reset that held the watchdog's own off for ten minutes left a
    claimed unit whose chip wedged again on the way back off its home
    network for that long."""
    if mark:
        _touch_mark(WIFI_RESET_MARK)
    _touch_mark(wifi_radio_mark())
    with contextlib.suppress(Err):
        run([NMCLI, "radio", "wifi", "off"], timeout=20)
    time.sleep(WIFI_RADIO_OFF_S)
    radio = wifi_radio_on()
    if radio and not _still_wedged(time.time()):
        return {"reset": "radio", "scanning": True, "radio": True}
    back = reload_wifi_driver()
    if not radio:
        radio = wifi_radio_on()
    # Counted from here, with wlan0 back: scans that failed while the old
    # driver was going away must not count against the new one.
    scanning = back and radio and not _still_wedged(time.time())
    return {"reset": "driver", "wlan0": back, "scanning": scanning, "radio": radio}


def _radio_on_worst_s():
    return WIFI_RADIO_TRIES * (20 + 15) + (WIFI_RADIO_TRIES - 1) * WIFI_RADIO_RETRY_S


def reset_chip_worst_s():
    """The longest _reset_wifi_chip can take, every command at its timeout."""
    radio_on = _radio_on_worst_s()
    still = WIFI_SETTLE_S + WIFI_SCAN_TRIES * 15 + (WIFI_SCAN_TRIES - 1) * WIFI_SCAN_RETRY_S + 30
    reload_ = 30 + 30 + WIFI_IFACE_WAIT_S + 30 + WIFI_IFACE_WAIT_S
    return 20 + WIFI_RADIO_OFF_S + radio_on + still + reload_ + radio_on + still


def wifi_reset_worst_s():
    """The longest wifi_reset can take, every command at its timeout."""
    return (15 + _radio_on_worst_s() + 15 + 30      # the radio's mark, hotspot_state, the log
            + reset_chip_worst_s())


def hotspot_start_worst_s():
    """The longest hotspot_start can take, every command at its timeout."""
    return 15 + _radio_on_worst_s() + 20 + 45 + 20


# --------------------------------------------------------- location/airport


# ---- Locale: timezone and WiFi regulatory domain ---------------------------
# Both were baked into the image (America/New_York, wifi country US). A unit
# set up abroad showed the wrong clock on every timestamp and ran its radio on
# the wrong channel set, and neither was reachable from the setup page.
TZ_RE = re.compile(r"\A[A-Za-z][A-Za-z0-9+_-]*(?:/[A-Za-z0-9+_-]+){0,2}\Z")
COUNTRY_RE = re.compile(r"\A[A-Z]{2}\Z")


def v_timezone(v):
    if not isinstance(v, str) or not TZ_RE.match(v):
        raise Err("bad_timezone", "not a timezone name")
    # Must be one systemd actually knows: this string reaches timedatectl.
    if v not in list_timezones():
        raise Err("unknown_timezone", f"{v} is not a known timezone")
    return v


def v_country(v):
    if not isinstance(v, str) or not COUNTRY_RE.match(v.upper()):
        raise Err("bad_country", "not a 2-letter country code")
    return v.upper()


def list_timezones():
    # run() returns BYTES. Forgetting that produced a list of b"..." here and
    # a dict of bytes in get_locale(), which json.dumps cannot serialize -- so
    # the handler raised while building its reply and the caller saw an empty
    # response with nothing in the journal to explain it.
    out = run(["timedatectl", "list-timezones"], timeout=15)
    text = out.stdout.decode("utf-8", "replace") if isinstance(out.stdout, bytes) else out.stdout
    return [ln.strip() for ln in text.splitlines() if ln.strip()]


def timezones_for_country(cc):
    """Zones tzdata associates with a country, from zone.tab."""
    cc = (cc or "").upper()
    zones = []
    try:
        with open("/usr/share/zoneinfo/zone.tab") as f:
            for line in f:
                if line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 3 and parts[0].strip().upper() == cc:
                    zones.append(parts[2].strip())
    except OSError:
        pass
    return zones


def _text(out):
    v = getattr(out, "stdout", b"") or b""
    return v.decode("utf-8", "replace") if isinstance(v, bytes) else v


def get_locale():
    tz = run(["timedatectl", "show", "-p", "Timezone", "--value"], timeout=10)
    country = ""
    try:
        country = _text(run(["raspi-config", "nonint", "get_wifi_country"],
                            timeout=15)).strip().upper()
    except Exception:
        country = ""
    return {"timezone": _text(tz).strip(), "wifiCountry": country}


def set_timezone(tz):
    tz = v_timezone(tz)
    run(["timedatectl", "set-timezone", tz], timeout=20, check=True)
    return {"timezone": tz}


def set_wifi_country(cc):
    """Set the WiFi regulatory country. Takes effect on the next boot.

    raspi-config is the right tool -- it writes cfg80211.ieee80211_regdom into
    the kernel command line, which is what actually survives -- but two things
    about it matter here, both found by running it on the device:

    1. IT EXITS NON-ZERO ON SUCCESS. Its NetworkManager/wpa_cli steps try to
       reach a session message bus, which does not exist when this runs from a
       daemon, so it prints "Failed to open connection to session message bus"
       and returns 1 having already written the setting. check=True would
       report failure for a change that worked, so the result is judged by
       READING THE VALUE BACK instead of by the exit code.

    2. THE RUNNING REGULATORY DOMAIN DOES NOT CHANGE. The Pi's Broadcom radio
       registers a custom regulatory table (phy#0 reports country 99), so the
       driver overrides `iw reg set` and the global domain reads 98 rather
       than the country asked for. Only a reboot applies it. Saying "done"
       here without saying that would be a lie the owner discovers later,
       so the caller is told.
    """
    cc = v_country(cc)
    # What it was, so the caller can tell a real change from a no-op and only
    # ask for a restart when one is actually needed. Setting NL over NL should
    # not send anyone to power-cycle a working device.
    before = _text(run(["raspi-config", "nonint", "get_wifi_country"],
                       timeout=20)).strip().upper()
    run(["raspi-config", "nonint", "do_wifi_country", cc], timeout=45)
    stored = _text(run(["raspi-config", "nonint", "get_wifi_country"],
                       timeout=20)).strip().upper()
    if stored != cc:
        raise Err("wifi_country_failed", f"asked for {cc}, device reports {stored}")
    changed = before != cc
    return {"wifiCountry": cc, "previous": before,
            "changed": changed,
            # Only true when it will actually differ after the restart.
            "appliesAfterReboot": changed}



# ---- Address lookup --------------------------------------------------------
# Typing coordinates is the reliable way in and the unfriendly one. This turns
# an address into a position using OpenStreetMap's Nominatim.
#
# Done HERE, on the device, not in the browser: during first-time setup the
# phone is joined to this device's own hotspot, which has no route to the
# internet, while the Pi has already been put on WiFi in the previous step.
# A browser-side lookup would simply fail at exactly the moment it is needed.
#
# The address is the owner's home, so it is worth being precise about where it
# goes: the query string reaches Nominatim and nothing else, it is not logged
# here, and the coordinates it returns stay on the device the same way typed
# ones do. Entering coordinates by hand remains available for anyone who would
# rather not send an address anywhere.
NOMINATIM = "https://nominatim.openstreetmap.org/search"
GEOCODE_UA = "StratoScan-kiosk/1.0 (+https://github.com/mferris/StratoScan)"


def v_query(v):
    if not isinstance(v, str):
        raise Err("bad_query", "not a string")
    q = v.strip()
    if not (3 <= len(q) <= 200):
        raise Err("bad_query", "between 3 and 200 characters")
    return q


# An apartment, unit or suite number (#146, 2026-12-17). Nominatim maps
# buildings, not the flats inside them, and a query that names one often
# finds nothing at all: an owner who typed their full address got no match.
# So a search that finds nothing is asked once more without it.
#
# Only a unit that ends its part of the address (before a comma, or at the
# end) is taken off, and only when it is a part of its own ("Apt 12, 1 Example
# Street") or follows a house number and street ("1 Example Street Apt 12").
# So "100 Building A Rd", "123 Unit 4 Rd" and "Rue de la Ste 5" keep their
# words. The number must look like one (a digit, a letter and digits, "B-2",
# or a single letter), so "Unity Rd", "Ste-Foy" and the "FL" of Florida are
# left alone.
UNIT_RE = re.compile(r"""
    (?:^|(?<=\s))
    (?:
        \b(?:apt|apartment|unit|suite|ste|rm|room|floor|bldg|building|flat)\b\.?\s*\#?\s*
      | \#\s*
    )
    (?:\d[\w-]*|[a-z]-?\d[\w-]*|[a-z])
    \s*$
""", re.I | re.X)
# A house number, then at least one word of street.
HOUSE_STREET_RE = re.compile(r"^\d+[a-z]?(?:-\d+)?\s+\S")
# "#" and digits after these is a road's number, not a unit: "1 Hwy #54".
ROAD_NUMBER_WORDS = {"hwy", "highway", "route", "rte", "sr"}


def _unit_off(part):
    """One comma-separated part without its trailing unit number: "" when the
    part was only that, the part itself when it has none to take off."""
    while True:
        m = UNIT_RE.search(part)
        if not m:
            return part
        before = part[:m.start()].strip()
        if not before:
            return ""
        if not HOUSE_STREET_RE.match(before):
            return part
        if m.group(0).lstrip().startswith("#") and before.split()[-1].lower() in ROAD_NUMBER_WORDS:
            return part
        part = before


def strip_unit(q):
    """The query without its apartment, unit or suite number, or None if it
    has none (or nothing worth asking is left)."""
    parts = [" ".join(p.split()) for p in q.split(",")]
    kept = [_unit_off(p) for p in parts]
    if kept == parts:
        return None
    s = ", ".join(p for p in kept if p)
    return s if len(s) >= 3 else None


# The whole lookup, a retry included, is kept to about 25 s, inside
# setup-server's 30 s wait for setupd (#86), so a slow first answer leaves no
# time for a second. Only about: urlopen's timeout limits each connect and
# each read, not the whole request, and not the DNS lookup. A lookup that
# runs past 30 s still comes back to the screen as "timed out".
GEOCODE_BUDGET_S = 25
GEOCODE_TIMEOUT_S = 20


def _nominatim(q, timeout):
    """Nominatim's rows for one query. A failure says which kind it was, so
    the screen can say "timed out" or "no internet" rather than one line for
    all (#146)."""
    import json as _json
    import urllib.error
    import urllib.parse
    import urllib.request
    url = NOMINATIM + "?" + urllib.parse.urlencode({
        "q": q, "format": "jsonv2", "limit": "6", "addressdetails": "1",
    })
    req = urllib.request.Request(url, headers={"User-Agent": GEOCODE_UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            # Cap the read: this is untrusted remote input parsed as root.
            raw = r.read(400_000)
    except urllib.error.HTTPError as e:
        # It answered, and said no (most often 429, too many lookups).
        raise Err("geocode_refused", "HTTP %d" % e.code)
    except Exception as e:
        # socket.timeout is TimeoutError only from Python 3.10, so both.
        slow = (TimeoutError, socket.timeout)
        if isinstance(e, slow) or isinstance(getattr(e, "reason", None), slow):
            raise Err("geocode_timeout", type(e).__name__)
        raise Err("geocode_unreachable", type(e).__name__)
    try:
        rows = _json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise Err("geocode_bad_reply", "not JSON")
    out = []
    for row in rows if isinstance(rows, list) else []:
        try:
            lat = float(row["lat"]); lon = float(row["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        cc = ((row.get("address") or {}).get("country_code") or "").upper()
        # No control characters, so a label sent back with the location it
        # was picked for passes v_address (#108, 2026-12-04).
        label = "".join(c for c in str(row.get("display_name", "")) if not is_control(c))
        out.append({
            "label": label.strip()[:180],
            "lat": round(lat, 6), "lon": round(lon, 6),
            "country": cc,
        })
    return out


def geocode(query):
    q = v_query(query)
    started = time.monotonic()
    out = _nominatim(q, GEOCODE_TIMEOUT_S)
    reply = {"results": out, "query": q}
    shorter = None if out else strip_unit(q)
    if shorter:
        left = GEOCODE_BUDGET_S - (time.monotonic() - started)
        if left >= 3:
            # Nominatim asks for no more than one lookup a second.
            time.sleep(max(0.0, 1.0 - (time.monotonic() - started)))
            try:
                out = _nominatim(shorter, min(GEOCODE_TIMEOUT_S, left - 1))
            except Err:
                # It answered the first time, so "nothing found" is still the
                # truer thing to say than a failure of the second ask. The
                # first reply goes back as it was: no withoutUnit, since the
                # search without the unit never got an answer.
                return reply
            # Said, so the screen can tell the owner the match is for the
            # building, not the flat.
            reply = {"results": out, "query": q, "withoutUnit": shorter}
    return reply



# ---- Over-the-air updates --------------------------------------------------
# setupd only shells out to ota.py; the verification, the monotonic serial and
# the rollback all live there. This keeps the privileged surface small: three
# verbs that take no arguments at all, so there is nothing here for a caller to
# steer.
OTA = "/opt/stratoscan/ota.py"
OTA_UNIT = "stratoscan-ota-apply"


def ota_status():
    r = run([OTA, "status"], timeout=30)
    try:
        return json.loads(_text(r).strip() or "{}")
    except ValueError:
        return {"state": "unknown"}


def ota_check():
    run([OTA, "check"], timeout=120)
    return ota_status()


def ota_apply():
    """Start an update and return immediately.

    This cannot be synchronous. Applying restarts the kiosk, and on the
    touchscreen the kiosk IS the page that asked for the update -- so a
    blocking call would be killed halfway by the thing it started, leaving the
    device mid-update with nobody watching. It also takes up to two minutes,
    because it waits to see whether the new build paints.

    So it runs as a transient unit, outside this process's control group and
    outside the kiosk's. The caller polls ota_status() instead; ota.py writes
    every state transition to status.json as it goes.

    --no-block (#86, 2026-10-26): systemd-run waits for a oneshot to finish
    unless told not to, so this held the state lock and answered "That took
    too long" after 30 s, every time, while the update went on. A oneshot
    has no start limit of its own, so it gets one.
    """
    if ota_status().get("state") == "applying" or _unit_word("is-active", OTA_UNIT) in ("active", "activating"):
        raise Err("ota_busy", "an update is already running")
    run(["systemd-run", "--quiet", "--collect", "--no-block",
         "--unit", OTA_UNIT,
         "--property=Type=oneshot", "--property=TimeoutStartSec=30min",
         OTA, "apply"], timeout=30, check=True)
    return {"state": "applying", "started": True}


# ---- Health reports (opt-in) ------------------------------------------------
# heartbeat.py owns the key, the report and the sending; setupd only turns it
# on and off for the setup page. A closed pair of verbs whose only parameter
# is a strict boolean -- nothing here for a caller to steer.
HEARTBEAT = "/opt/stratoscan/heartbeat.py"


def _heartbeat():
    import importlib.util
    if not os.path.exists(HEARTBEAT):
        return None
    spec = importlib.util.spec_from_file_location("heartbeat", HEARTBEAT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


EVENTS = "/opt/stratoscan/events.py"


def _events():
    import importlib.util
    if not os.path.exists(EVENTS):
        return None
    spec = importlib.util.spec_from_file_location("events", EVENTS)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def health_status():
    hb = _heartbeat()
    if hb is None:
        return {"available": False}
    with contextlib.suppress(Exception):
        health_default_apply()          # #135: a managed radar just set up
    key = hb.load_key(create=False)
    return {"available": True, "enabled": hb.enabled(),
            # A managed radar starts with them on (#135); the screen and the
            # setup page say so beside the switch.
            "given": os.path.exists(GIVE_FLAG),
            "relayConfigured": bool(hb.RELAY_URL),
            "unit": hb.unit_id(key)[:10] if key else None,
            "last": hb._json(hb.LAST) or None}


def fleet_status():
    hb = _heartbeat()
    if hb is None:
        return {"available": False}
    f = hb.fleet()
    return {"available": True, "fleet": {"name": f.get("name")} if f else None}


def _fleet_call(fn, *args):
    hb = _heartbeat()
    if hb is None:
        raise Err("unavailable", "health reporting is not installed")
    try:
        return getattr(hb, fn)(*args)
    except ValueError as e:
        raise Err("fleet", str(e))


def fleet_join(code):
    if not isinstance(code, str) or not re.match(r"^[A-Za-z0-9 -]{12,20}$", code):
        raise Err("bad_code", "That doesn't look like an invite code.")
    return _fleet_call("fleet_join", code)


def set_health_report(enabled):
    if not isinstance(enabled, bool):
        raise Err("bad_enabled", "enabled must be true or false")
    hb = _heartbeat()
    if hb is None:
        raise Err("unavailable", "health reporting is not installed")
    hb.set_enabled(enabled)
    return health_status()


# ---- Health reports start on for a managed radar (#135) --------------------
# A radar built from a give image (GIVE_FLAG) has health reports on from its
# first setup (they go to the relay's maintainer); every other radar keeps
# them off until its owner turns them on. Once only, and never over a
# choice: ensure_claim_code() marks an unclaimed managed radar (on its first
# boot, and again after an erase, which makes it a new radar), and the first
# look after it is claimed turns reports on only if heartbeat.json is still
# missing, that is, nobody has switched them either way. The mark goes
# then, so an owner who turns them off later is never overridden. A
# radar set up before this existed was claimed before any mark was made, so
# it is left as it is. The key is made here, on the radar (set_enabled).
HEALTH_DEFAULT_MARK = os.path.join(PRIVATE_DIR, "health-default-pending")
_health_default_lock = threading.Lock()


def health_default_mark():
    """On an unclaimed managed radar: reports start on once it is set up."""
    if not os.path.exists(GIVE_FLAG):
        return False
    # Only a radar positively unclaimed: no setup.json (a fresh image, or just
    # erased) or one that reads "not claimed". ensure_claim_code treats an
    # UNREADABLE one as unclaimed too, so as never to lock an owner out; that
    # must not mark a radar set up before #135, whose reports would then turn
    # on by themselves once the file reads again.
    path = os.path.join(STATE_DIR, "setup.json")
    if os.path.lexists(path):
        try:
            if json.loads(read_shared(path) or "").get("claimed"):   # unreadable: raises
                return False
        except Exception:
            return False
    atomic_write(HEALTH_DEFAULT_MARK, "1\n", mode=0o600)
    return True


def health_default_apply():
    """The once-only turn-on above; True when it turned reports on now. Asked
    by tailnet_enrol (net-watchdog, every couple of minutes on a claimed
    managed radar) and by health_status, so the setup page and the screen show
    them on from the first look after setup."""
    if not os.path.exists(HEALTH_DEFAULT_MARK):
        return False
    with _health_default_lock:
        if not os.path.exists(HEALTH_DEFAULT_MARK) or not _setup_claimed():
            return False
        hb = _heartbeat()
        if hb is None:
            return False
        turned = False
        if os.path.exists(GIVE_FLAG) and not os.path.exists(hb.CONFIG):
            hb.set_enabled(True)
            turned = True
            print("setupd: health reports on, as a managed radar starts (#135)", flush=True)
        with contextlib.suppress(FileNotFoundError):
            os.unlink(HEALTH_DEFAULT_MARK)
        return turned


# ---- The receivers' switches (2026-10-10) ----------------------------------
# The owner can turn the 1090 MHz and 978 MHz radios on and off from the
# radar's own settings screen. The switches are a file radio-select.py reads
# before readsb and the 978 decoder start; changing one restarts the two so
# it takes effect at once. Both are on unless switched off. The power
# safeguard (net-watchdog.py) may pause the 978 decoder on its own; that is
# reported, and switching 978 on again clears the pause.
RADIOS_FILE = "/etc/stratoscan/radios.json"
UAT_UNIT = "stratoscan-uat.service"
UAT_PAUSED = "/run/stratoscan-net/uat-paused"
RADIO_SELECT = "/opt/stratoscan/radio-select.py"


def _radio_switches():
    out = {"1090": True, "978": True}
    try:
        with open(RADIOS_FILE) as f:
            d = json.load(f)
        for k in out:
            if isinstance(d.get(k), bool):
                out[k] = d[k]
    except (OSError, ValueError, AttributeError):
        pass
    return out


def _unit_word(verb, unit):
    try:
        return run([SYSTEMCTL, verb, unit], timeout=15).stdout.decode().strip()
    except Exception:
        return "unknown"


def radios_status():
    """What each switch says and what is actually running."""
    on = _radio_switches()
    products = []
    try:
        import ctypes
        lib = ctypes.CDLL("librtlsdr.so.0")
        for i in range(lib.rtlsdr_get_device_count()):
            bufs = [ctypes.create_string_buffer(256) for _ in range(3)]
            if lib.rtlsdr_get_device_usb_strings(i, *bufs) == 0:
                products.append(bufs[1].value.decode("utf-8", "replace"))
    except Exception:
        pass
    uat_present = any("uat" in p.lower() or "978" in p for p in products)
    return {
        "1090": {"on": on["1090"], "running": _unit_word("is-active", "readsb") == "active"},
        "978": {"on": on["978"], "present": uat_present,
                "installed": _unit_word("is-enabled", UAT_UNIT) in ("enabled", "disabled"),
                "running": _unit_word("is-active", UAT_UNIT) == "active",
                "paused": on["978"] and os.path.exists(UAT_PAUSED)},
    }


def set_radios(params):
    """Switch the 1090 and/or 978 radio on or off: {"1090": bool, "978": bool}."""
    on = _radio_switches()
    changed = False
    for k in ("1090", "978"):
        if k in params:
            if not isinstance(params[k], bool):
                raise Err("bad_switch", f"{k} must be true or false")
            changed |= on[k] != params[k]
            on[k] = params[k]
    if not changed:
        return radios_status()
    os.makedirs(os.path.dirname(RADIOS_FILE), exist_ok=True)
    atomic_write(RADIOS_FILE, json.dumps(on) + "\n", mode=0o644)
    if on["978"]:
        try:
            os.unlink(UAT_PAUSED)    # switching it on again clears the safeguard's pause
        except OSError:
            pass
    # The 978 decoder first, so readsb's restart finds its feed as it should be.
    run([SYSTEMCTL, "restart" if on["978"] else "stop", UAT_UNIT], timeout=60)
    run([SYSTEMCTL, "restart", "readsb"], timeout=60)
    return radios_status()


# ---- Phone pairing (roadmap 2.3) ------------------------------------------
# pairing.py does the work, signing with the unit key; setupd exposes it to
# the radar's own screen (setup-server's loopback-only onboarding listener)
# and to the password-protected setup page. The only parameter anywhere is a
# phone id, checked against the exact shape of one.
PAIRING = "/opt/stratoscan/pairing.py"
RE_PHONE_ID = re.compile(r"^[A-Za-z0-9_-]{43}$")


def _pairing():
    import importlib.util
    if not os.path.exists(PAIRING):
        return None
    spec = importlib.util.spec_from_file_location("pairing", PAIRING)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _pairing_call(fn_name, *args):
    p = _pairing()
    if p is None:
        raise Err("unavailable", "phone pairing is not installed")
    try:
        return getattr(p, fn_name)(*args)
    except p.RelayError as e:
        raise Err("relay", str(e))


def pair_status():
    if _pairing() is None:
        return {"available": False}
    return {"available": True, **_pairing_call("status")}


def pair_start():
    return _pairing_call("start")


def pair_offer_hash(h, key=None):
    if not isinstance(h, str) or not re.match(r"^[0-9a-f]{64}\Z", h):
        raise Err("bad_hash", "not a SHA-256")
    # The phone's own key, kept on this radar (pairing.py): older apps send none.
    if key is not None and (not isinstance(key, str) or not re.match(r"^[A-Za-z0-9_-]{22}\Z", key)):
        raise Err("bad_hash", "not a key")
    return _pairing_call("offer_hash", h, key)


def unit_id():
    return _pairing_call("unit")


def pair_cancel():
    return _pairing_call("cancel")


def pair_remove(phone):
    if not isinstance(phone, str) or not RE_PHONE_ID.match(phone):
        raise Err("bad_phone", "not a phone id")
    return _pairing_call("remove", phone)


# ---- Opt-in feeding (FlightAware) ------------------------------------------
# feeding.py does the work; setupd exposes a closed pair of verbs whose only
# parameter is a strict boolean. Installing takes a minute or two, so turning
# it on runs as a transient unit (like ota_apply) and the page polls status.
FEEDING = "/opt/stratoscan/feeding.py"


def feeding_status():
    if not os.path.exists(FEEDING):
        return {"available": False}
    r = run(["/usr/bin/python3", FEEDING, "status"], timeout=30)
    try:
        st = json.loads(_text(r) or "{}")
    except ValueError:
        st = {}
    st["available"] = True
    return st


def set_feeding(flightaware):
    if not isinstance(flightaware, bool):
        raise Err("bad_enabled", "flightaware must be true or false")
    if not os.path.exists(FEEDING):
        raise Err("unavailable", "feeding is not installed on this unit")
    if flightaware:
        run([SYSTEMCTL, "stop", "stratoscan-feeding.service"], timeout=30)
        # --no-block, as ota_apply (#86): the switch got "That took too long"
        # after 30 s while the install went on. Its steps have their own
        # limits (feeding.py), about half an hour in all; this is the backstop.
        run(["systemd-run", "--quiet", "--collect", "--no-block", "--unit", "stratoscan-feeding",
             "--property=Type=oneshot", "--property=TimeoutStartSec=40min",
             "/usr/bin/python3", FEEDING, "enable-flightaware"],
            timeout=30, check=True)
    else:
        run(["/usr/bin/python3", FEEDING, "disable-flightaware"], timeout=90)
    return feeding_status()


def set_location(lat, lon, address=None, source=None):
    """Move the receiver. `address` is the label of the address search
    result the position was picked from, kept for the owner's settings
    (#108, 2026-12-04); without one, any address kept before is dropped,
    since it named somewhere else. `source` "phone" says the position is the
    owner's phone's own fix instead (#109, 2026-12-04): kept the same way,
    in the same file, and never with an address, since one place cannot
    have come from both."""
    # Null Island. A real receiver is never at exactly 0,0, and accepting it
    # silently centers the radar in the Gulf of Guinea with no clue why.
    if v_lat(lat) == 0.0 and v_lon(lon) == 0.0:
        raise Err("lat_out_of_range", "0,0 looks like an unset location")
    lat, lon = v_lat(lat), v_lon(lon)
    address = v_address(address)        # refused before anything changes
    source = v_source(source)
    if address is not None and source is not None:
        raise Err("address_and_source", "a location has an address or a source, not both")
    previous = rewrite_readsb_location(lat, lon)
    restart_readsb_or_rollback(previous)
    # The move has happened; a file that cannot be written only loses the
    # label. The old one stays tied to the old coordinates, so it is not
    # shown for the new place (location_address).
    try:
        save_location_address(lat, lon, address, source)
    except OSError:
        address = source = None
    return {"lat": round(lat, 5), "lon": round(lon, 5), "address": address,
            "source": source, "readsbRestarted": True,
            "offlineMap": start_offline_map_build(lat, lon)}


def save_location_address(lat, lon, address, source=None):
    if address is None and source is None:
        forget_location_address()
        return
    atomic_write(LOCATION_ADDRESS, json.dumps(
        {"lat": round(lat, 5), "lon": round(lon, 5), "address": address,
         "source": source}) + "\n", mode=0o600)


def forget_location_address():
    with contextlib.suppress(FileNotFoundError):
        os.unlink(LOCATION_ADDRESS)


def readsb_location():
    """(lat, lon) from /etc/default/readsb's options, or None. Read as
    setup-server's actual_location reads it, so both name the same place."""
    try:
        with open(READSB_DEFAULT) as f:
            body = f.read()
    except OSError:
        return None
    lat = re.search(r"--lat[= ]([-\d.]+)", body)
    lon = re.search(r"--lon[= ]([-\d.]+)", body)
    try:
        return (float(lat.group(1)), float(lon.group(1))) if lat and lon else None
    except ValueError:
        return None


def location_address():
    """The address the receiver's location was set from, for the owner's
    settings only (#108, 2026-12-04), and where it came from when it had
    none (#109, 2026-12-04): {"address": text or None, "source": "phone" or
    None}, never both.

    Only while readsb is still at the coordinates it was kept with: a
    location changed some other way (by hand, or a reset putting back the
    original options) no longer belongs to it.
    """
    none = {"address": None, "source": None}
    try:
        with open(LOCATION_ADDRESS) as f:
            rec = json.load(f)
        lat, lon, address = float(rec["lat"]), float(rec["lon"]), v_address(rec.get("address"))
        source = v_source(rec.get("source"))    # absent in a #108 file
    except (OSError, ValueError, KeyError, TypeError, AttributeError, Err):
        return none
    if (address is None) == (source is None):
        return none
    here = readsb_location()
    if here is None or abs(here[0] - lat) > 1e-5 or abs(here[1] - lon) > 1e-5:
        return none
    return {"address": address, "source": source}


def start_offline_map_build(lat, lon):
    """Fetch the offline fallback map for this location, in the background.

    A minute or so of downloads, so never inline: the setup page is waiting on
    this call. A transient unit, like ota_apply, so it survives this daemon
    restarting and a second location change cannot run two builds at once --
    systemd-run refuses a unit name that is already active. If it fails (no
    internet yet on a unit being set up on the hotspot), net-watchdog's
    periodic check notices the map does not match the location and retries.
    """
    if not os.path.exists(OFFLINE_MAP):
        return False
    # The location change has already succeeded by the time this runs; the
    # map is a nice-to-have that net-watchdog retries, so nothing here may
    # turn a good location change into a reported failure.
    try:
        # A build still running for the PREVIOUS location is now building the
        # wrong area; stop it so this one can take the unit name.
        run([SYSTEMCTL, "stop", "stratoscan-offline-map.service"], timeout=30)
        # --no-block (#86, 2026-10-26): without it systemd-run waited for the
        # whole oneshot, so every location change, from the setup page, the
        # panel or the app, waited 30 s more, holding the state lock, and
        # then reported the map not started though it was building.
        r = run(["systemd-run", "--quiet", "--collect", "--no-block",
                 "--unit", "stratoscan-offline-map",
                 "--property=Type=oneshot", "--property=Nice=10",
                 f"--property=TimeoutStartSec={OFFLINE_MAP_LIMIT}",
                 "/usr/bin/python3", OFFLINE_MAP, "build", f"{lat:.5f}", f"{lon:.5f}"],
                timeout=30)
        return r.returncode == 0
    except Exception:
        return False


def set_airport(code, atc_mount=""):
    """Write the web app's /config.json from the bundled table.

    Coordinates come from the table, never from the request: the client picks
    a code, not a position. And this file deliberately carries only the
    AIRPORT -- never the receiver's own coordinates, which are the owner's
    home address and reach the app solely via receiver.json, which the funnel
    gateway rounds before it leaves the network.
    """
    airports = load_airports()
    if not isinstance(code, str) or code not in airports:
        raise Err("unknown_airport", str(code)[:16])
    a = airports[code]
    previous = current_airport_code()
    cfg = {"airport": {
        "code": a["code"], "lat": a["lat"], "lon": a["lon"],
        "elevFt": a["elevFt"], "atcMount": v_atc_mount(atc_mount),
        # Carried so the time-zone step can offer that country's zones
        # instead of all 485, and so the WiFi region follows automatically.
        "country": a.get("country", ""),
    }}
    atomic_write(CONFIG_JSON, json.dumps(cfg, indent=1) + "\n", mode=0o644)
    os.chown(CONFIG_JSON, 0, 0)
    if previous != a["code"]:
        clear_approach_store()
    return cfg["airport"]


def current_airport_code():
    try:
        with open(CONFIG_JSON) as f:
            return ((json.load(f) or {}).get("airport") or {}).get("code")
    except (OSError, ValueError, AttributeError):
        return None


# The landing heatmap is the home airport's: its squares are that field's
# approach paths. A radar moved to another airport kept the old one's, and
# the old field's busiest squares set the scale (see approachPointsGeoJSON
# in index.html), so the new field's paths stayed under the floor for weeks
# (2026-10-23). A different airport, or a first one, starts it empty. The
# .points-v1 file is the store's copy of its pre-grid points (2026-10-14),
# never read again, so it goes too.
APPROACH_STORE = "stratoscan-approach-store.service"
APPROACH_FILES = ("/var/lib/stratoscan-approaches/approaches.json",
                  "/var/lib/stratoscan-approaches/approaches.json.points-v1")


def clear_approach_store():
    # Stopped first, as in reset_full: the store keeps its squares in memory
    # and writes them back as it stops, so a file deleted under it returns.
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "stop", APPROACH_STORE], timeout=60)
    for path in APPROACH_FILES:
        with contextlib.suppress(Exception):
            os.unlink(path)
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "start", APPROACH_STORE], timeout=60)


# --------------------------------------------------------------- tailscale

def tailscale_status():
    p = run([TAILSCALE, "status", "--json"], timeout=20)
    if p.returncode != 0:
        return {"state": "unavailable"}
    try:
        d = json.loads(p.stdout)
    except Exception:
        return {"state": "unavailable"}
    self_ = d.get("Self") or {}
    name = (self_.get("DNSName") or "").rstrip(".")
    # Whether a PUBLIC page is actually being served, not merely whether the
    # node is on the tailnet. Without this the UI cannot tell "connected" from
    # "connected and published", and offers to publish something that already
    # is -- which is how it read before this was added.
    funnel_on = False
    sp = run([TAILSCALE, "serve", "status", "--json"], timeout=20)
    if sp.returncode == 0:
        try:
            cfg = json.loads(sp.stdout or b"{}")
            funnel_on = any(bool(v) for v in (cfg.get("AllowFunnel") or {}).values())
        except Exception:
            funnel_on = False
    if not funnel_on:
        # Cross-check: serve status can report AllowFunnel null while funnel
        # status still shows it live, depending on how it was configured.
        fp = run([TAILSCALE, "funnel", "status"], timeout=20)
        if fp.returncode == 0 and b"Funnel on" in fp.stdout:
            funnel_on = True
    return {
        "state": d.get("BackendState", "unknown"),
        "hostname": self_.get("HostName"),
        "magicDnsName": name,
        "funnel": funnel_on,
        # off only because a repair turned it off and could not finish (#90)
        "funnelOwed": not funnel_on and os.path.lexists(funnel_repair_mark()),
        "publicUrl": f"https://{name}" if (funnel_on and name) else None,
    }


def tailscale_up(authkey, hostname, enable_funnel=False):
    authkey = v_authkey(authkey)
    hostname = v_ts_hostname(hostname)
    _SECRETS.append(authkey)
    keyfile = secret_file("authkey", authkey)
    try:
        p = run([TAILSCALE, "up", f"--auth-key=file:{keyfile}",
                 f"--hostname={hostname}", "--accept-dns=false"], timeout=90)
        if p.returncode != 0:
            raise Err("tailscale_up_failed",
                      redact(p.stderr.decode("utf-8", "replace"))[:300])
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(keyfile)

    result = tailscale_status()
    # A rename invalidates any existing serve/funnel config, so re-apply it
    # whenever the node was already publishing. Without this the owner ends up
    # with a device that reports itself connected and a public URL that 404s
    # at DNS, with nothing obviously wrong in either place.
    if enable_funnel or result.get("funnel"):
        result["funnel"] = tailscale_funnel(True)
    return result


# Interactive login, so nobody has to type a 50-character auth key on an
# on-screen keyboard. `tailscale up` without a key prints a short login URL
# and blocks; we capture that URL, leave the process running, and let the
# owner open it on a phone. The device polls until the backend goes Running.
_login_proc = {"p": None, "url": None, "started": 0.0}
LOGIN_URL_WAIT_S = 30           # for `tailscale up` to print its login URL
LOGIN_REUSE_S = 600             # a login URL handed out again for this long
LOGIN_URL_RE = re.compile(rb"https://login\.tailscale\.com/\S+")


def _read_login_url(proc, wait_s):
    """The login URL `tailscale up` prints, read for at most wait_s, or None.

    A real deadline (#86, 2026-10-26): this read a line at a time, and a
    readline() waits for a whole line however long that takes, so a `tailscale
    up` that printed nothing held this verb, and the state lock with it, with
    no limit: every later change -- joining WiFi, the hotspot, the location --
    answered "busy" meanwhile, and so did another try at signing in."""
    deadline = time.monotonic() + wait_s
    fd, buf = proc.stdout.fileno(), b""
    while True:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            return None
        chunk = os.read(fd, 4096)
        if chunk:
            buf += chunk
        # Whole once whitespace follows it, or the output has ended.
        m = LOGIN_URL_RE.search(buf)
        if m and (m.end() < len(buf) or not chunk):
            return m.group(0).decode("ascii", "replace").rstrip(".,)")
        if not chunk:
            return None                  # it exited without one


def _stop_login():
    """Retire the login process, if there is one, and reap it."""
    p = _login_proc["p"]
    _login_proc.update(p=None, url=None)
    if p is None:
        return
    with contextlib.suppress(Exception):
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait(timeout=5)
    with contextlib.suppress(Exception):
        p.stdout.close()


def tailscale_login_start(hostname):
    hostname = v_ts_hostname(hostname)
    # A login already in flight: hand back the same URL rather than starting
    # a second one, which would invalidate the first. Not one from long ago:
    # an owner who came back to it hours later was shown a link that no
    # longer worked; that one is retired and a fresh login started (#86).
    p = _login_proc["p"]
    if p and p.poll() is None and _login_proc["url"] and time.time() - _login_proc["started"] < LOGIN_REUSE_S:
        return {"url": _login_proc["url"], "state": tailscale_status().get("state")}
    # Signed in already: nothing to do (2026-10-26). --force-reauth below
    # would sign a connected radar out of its tailnet and in afresh, and this
    # is the on-screen setup's verb, which asks no password. Moving a
    # connected radar to another account is for /setup, signed in, with an
    # auth key.
    if tailscale_status().get("state") == "Running":
        return {"url": None, "state": "Running", "alreadyLoggedIn": True}

    _stop_login()

    proc = subprocess.Popen(
        [TAILSCALE, "up", f"--hostname={hostname}", "--accept-dns=false",
         "--force-reauth"],
        env=ENV, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, shell=False)
    _login_proc.update({"p": proc, "url": None, "started": time.time()})

    # Read only until the URL appears; the process keeps running afterwards,
    # waiting for the owner to complete the login in a browser.
    url = _read_login_url(proc, LOGIN_URL_WAIT_S)
    if not url:
        # No URL in time: stopped, so a later try starts afresh.
        _stop_login()
        # Already logged in: `up` returns immediately with no URL.
        st = tailscale_status()
        if st.get("state") == "Running":
            return {"url": None, "state": "Running", "alreadyLoggedIn": True}
        raise Err("tailscale_no_url", "could not start a login")
    _login_proc["url"] = url
    return {"url": url, "state": tailscale_status().get("state")}


def tailscale_login_status():
    st = tailscale_status()
    running = st.get("state") == "Running"
    if running and _login_proc["p"] and _login_proc["p"].poll() is None:
        with contextlib.suppress(Exception):
            _login_proc["p"].terminate()   # login finished; stop waiting
    return {"state": st.get("state"), "hostname": st.get("hostname"),
            "magicDnsName": st.get("magicDnsName"),
            "url": None if running else _login_proc["url"]}


FUNNEL_AGAIN_S = 3


def funnel_repair_mark():
    """There while a repair has the public address turned off (#90): from
    before the repair until Funnel is on again, or its owner turns it off. On
    disk, as Tailscale keeps "off" across a restart too."""
    return os.path.join(PRIVATE_DIR, "funnel-repair")


def tailscale_funnel(enabled):
    """Only ever point Funnel at the filtering gateway, never at lighttpd.

    Pointing it at :80 would publish /setup and the receiver's unrounded
    coordinates straight to the internet. The probe below is a hard gate:
    if the gateway is not actually refusing /setup and /wake right now,
    Funnel is not turned on.
    """
    if enabled:
        for path in ("/setup", "/wake", "/./wake", "/%77ake", "/x/../setup", "/api/watch-list"):
            p = run(["/usr/bin/curl", "-s", "-o", "/dev/null", "-w", "%{http_code}",
                     "--path-as-is", "-X", "POST", "-H", "Content-Length: 0",
                     f"http://127.0.0.1:8085{path}"], timeout=15)
            # 404 for a path refused by name, 400 for one refused as
            # ambiguous (a dot segment, or still encoded after one decode):
            # both are refusals. Since the gateway started answering 400 for
            # dot segments (d82c340, #98, 2026-11-04) this guard, which
            # wanted 404 for every probe, kept every new public page off; the
            # installer's own check already took both (#48, 2026-12-05).
            if p.stdout.strip() not in (b"400", b"404"):
                raise Err("funnel_guard_failed",
                          f"gateway did not refuse {path} (got {p.stdout.decode()})")
        # Clear any existing serve config first. Renaming the node (which
        # setting a hostname during setup does) leaves the old config bound to
        # the PREVIOUS name -- serve status then shows a hostname the device no
        # longer has, funnel is off, and the public URL simply does not exist.
        # Observed exactly that each time a node was renamed.
        # Tailscale 1.5x changed this CLI. The old `funnel <port> on` form now
        # exits with "the CLI for serve and funnel has changed" -- and because
        # nothing checked that exit code, the device reported success while
        # quietly staying tailnet-only. `funnel --bg <target>` sets up serve
        # and funnel together.
        run([TAILSCALE, "serve", "reset"], timeout=30)
        for again in (True, False):
            p = run([TAILSCALE, "funnel", "--bg", "http://127.0.0.1:8085"], timeout=60)
            if p.returncode == 0:
                break
            if again:                   # the reset has turned it off: once more (#90)
                time.sleep(FUNNEL_AGAIN_S)
        if p.returncode != 0:
            raise Err("funnel_failed",
                      redact(p.stderr.decode("utf-8", "replace") or
                             p.stdout.decode("utf-8", "replace"))[:300])
    else:
        run([TAILSCALE, "funnel", "reset"], timeout=45)
    _forget_mark(funnel_repair_mark())      # as it was asked to be: no repair is owed
    st = tailscale_status()
    return {"enabled": st.get("funnel", bool(enabled)),
            "publicUrl": st.get("publicUrl")}


def funnel_repair():
    """Put back the public address the owner turned on (#82): the same steps
    as the setup page's Public web address switch off and on, gateway guard
    first. Tailscale can stop publishing a radar's public name (seen during a
    run of restarts) while the radar still has Funnel on and sees nothing
    wrong; re-applying Funnel brings it back. Refused when the public address
    is off: this never turns one on, except one that an earlier repair left
    off (#90). net-watchdog calls it when the radar's own check has found the
    address down for a while."""
    st = tailscale_status()
    if not st.get("funnel") and not st.get("funnelOwed"):
        raise Err("funnel_off", "the public address is not turned on")
    if st.get("state") != "Running":
        raise Err("tailscale_not_running", "Tailscale is not connected")
    _touch_mark(funnel_repair_mark())
    try:
        return tailscale_funnel(True)
    except Exception:
        # Stopped before it was turned off (the gateway guard): nothing is
        # owed, or an owner's own "off" later would be undone.
        if tailscale_status().get("funnel"):
            _forget_mark(funnel_repair_mark())
        raise


# ----------------------------------------- a managed radar's public address
# A radar built from a give image (GIVE=1; #48, 2026-12-05) gets its
# public address with nothing typed: once it is set up and online, it asks
# the relay for a one-time Tailscale key, joins the maintainer's tailnet as
# tag:stratoscan with it, and turns Funnel on, gateway guard first. The flag
# file only asks: the relay hands a key out only when the maintainer has
# approved this radar (their phone paired with it during setup, or /fleet).
# Nothing secret is on the card before the key arrives, and the key itself
# goes straight to `tailscale up` through a 0600 file in /run (tailscale_up)
# and is never written anywhere else, logged, or kept in the state below.
#
# net-watchdog asks for this every couple of minutes on a claimed radar
# with the flag; it returns at once unless something is due.
GIVE_FLAG = "/etc/stratoscan/give"
ENROL_STATE = os.path.join(PRIVATE_DIR, "tailnet-enrol.json")
ENROL_RETRY_S = 120             # while the maintainer is likely setting it up
ENROL_RETRY_LATE_S = 900        # after ENROL_EARLY_S of asking
ENROL_EARLY_S = 30 * 60
# Asking stops after this long without an approval (a radar erased and passed
# on, a maintainer who never approved it): until the next restart or setup.
ENROL_GIVE_UP_S = 14 * 86400
ENROL_REPORT_RETRY_S = 300      # telling the relay it joined, until it hears
# A radar the relay calls "used" before it ever joined asks again this
# often, so an Allow again on /fleet reaches it (2026-12-05 review).
ENROL_USED_RETRY_S = 3600
# Another change holding the lock when a key arrives: the join waits for it
# this long (a WiFi join takes up to about 40 s) rather than spending the
# key on "busy"; the key lasts 10 minutes. With the lock busy before asking,
# the radar doesn't ask at all, and looks again in ENROL_LOCK_RETRY_S.
ENROL_LOCK_WAIT_S = 120
ENROL_LOCK_RETRY_S = 60
# States after which nothing more is asked of the relay.
ENROL_DONE = ("on", "own_account", "gave_up")
# One step at a time (2026-12-05 review). setupd serves each call on its own
# thread, and net-watchdog gives up on a call after 300 s while the slowest
# join takes longer, so its next call could otherwise start a second step
# that asks for a second key in the middle of the first one's join.
_enrol_step = threading.Lock()


def _boot_id():
    with contextlib.suppress(OSError):
        with open("/proc/sys/kernel/random/boot_id") as f:
            return f.read().strip()[:64]
    return None


def enrol_read():
    with contextlib.suppress(OSError, ValueError):
        with open(ENROL_STATE) as f:
            d = json.load(f)
        if isinstance(d, dict):
            return d
    return {}


def _enrol_write(st):
    with contextlib.suppress(OSError):
        atomic_write(ENROL_STATE, json.dumps(st, sort_keys=True), mode=0o600)
    return st


def _setup_claimed():
    try:
        return bool(json.loads(read_shared(os.path.join(STATE_DIR, "setup.json")) or "{}").get("claimed"))
    except Exception:
        return False


def _enrol_relay(body):
    """The relay's answer to a signed request, or None when it can't be had."""
    p = _pairing()
    if p is None:
        return None
    try:
        r = p._call("POST", "/v1/unit/tailnet", dict(body, v=1))
    except p.RelayError:
        return None
    return r if isinstance(r, dict) else None


def _enrol_backoff(st, now, retry=None):
    early = now - st.get("firstAsk", now) < ENROL_EARLY_S
    wait = ENROL_RETRY_S if early else ENROL_RETRY_LATE_S
    if isinstance(retry, int) and 0 < retry <= 86400:
        wait = max(wait, retry)
    return now + wait


def _first_label(name):
    label = (name or "").split(".", 1)[0]
    return label if RE_TS_HOSTNAME.match(label or "-") else None


def _enrol_report_joined(st, now):
    """Tell the relay this radar joined, so it never hands out another key
    for it; asked again until it hears. The name is the one Tailscale gave,
    which can differ from the one asked for (an old node of the same name)."""
    body = {"ask": "joined"}
    name = _first_label(st.get("dnsName"))
    if name:
        body["name"] = name
    r = _enrol_relay(body)
    if r is not None and r.get("state") in ("joined", "used"):
        st["reported"] = True
        st.pop("next", None)
    else:
        st["next"] = now + ENROL_REPORT_RETRY_S
    return st


def _lock_free():
    """Is the change lock free right now? Taken and let go at once."""
    try:
        with state_lock():
            return True
    except Err:
        return False


def _take_state_lock(stack, wait_s):
    """The change lock, entered on `stack`, waiting up to wait_s for another
    change to finish; False if it is still busy then."""
    deadline = time.monotonic() + wait_s
    while True:
        try:
            stack.enter_context(state_lock())
            return True
        except Err as e:
            if e.code != "busy" or time.monotonic() >= deadline:
                return False
        time.sleep(2)


def tailscale_funnel_by_hand(enabled):
    """The tailscale_funnel verb: the screen's or the setup page's switch.
    On a managed radar it is recorded, so the step below never turns the
    public page back on after its owner turned it off, nor keeps retrying
    one they turned on themselves (2026-12-05 review)."""
    result = tailscale_funnel(enabled)
    if os.path.exists(GIVE_FLAG):
        st = enrol_read()
        if st.get("joined"):
            st["byHand"] = True
            _enrol_write(st)
    return result


def tailnet_enrol(now=None):
    """One step of a managed radar's public address; see above. A step already
    under way answers with the state as it stands."""
    with contextlib.suppress(Exception):
        health_default_apply()          # #135: health reports start on
    if not _enrol_step.acquire(blocking=False):
        return enrol_read() or {"state": "starting"}
    try:
        return _tailnet_enrol(now)
    finally:
        _enrol_step.release()


def _tailnet_enrol(now=None):
    now = int(time.time() if now is None else now)
    if not os.path.exists(GIVE_FLAG):
        return {"state": "not_given"}
    if not _setup_claimed():
        return {"state": "unclaimed"}
    st = enrol_read()
    boot = _boot_id()
    if st.get("state") == "gave_up" and st.get("boot") != boot:
        # A restart asks again, from the start.
        st = {"hostname": st.get("hostname")}
    if st.get("state") in ENROL_DONE and (st.get("reported") or st.get("state") != "on"):
        return st
    if now < st.get("next", 0):
        return st

    ts = tailscale_status()
    if ts.get("state") == "Running":
        if not st.get("joined") and st.get("state") != "connecting":
            # On a tailnet already, by the setup page or the screen: someone's
            # own account. Never moved.
            return _enrol_write({"state": "own_account", "at": now})
        # "connecting" and running: a join this process didn't live to record.
        st["joined"] = True
        st["dnsName"] = ts.get("magicDnsName")
        if ts.get("funnel") or st.get("byHand"):
            # On, whoever turned it on; or its owner has used the switch
            # since, either way, and what they chose stands. The step is done
            # (2026-12-05 review: a page turned on by hand after a failed
            # Funnel was still called failed, and one turned off again was
            # turned back on).
            st["state"] = "on"
            st.pop("why", None)
            st.pop("next", None)
        elif st.get("state") in ("funnel_failed", "connecting"):
            # Never on yet, and nobody has touched it: Funnel again, gateway
            # guard first. A join interrupted before Funnel lands here too.
            try:
                with state_lock():
                    tailscale_funnel(True)
                st["state"] = "on"
                st.pop("why", None)
                st.pop("next", None)
            except Err as e:
                st.update(state="funnel_failed", why=e.code, next=now + ENROL_RETRY_LATE_S)
        if not st.get("reported"):
            st = _enrol_report_joined(st, now)
            if st["state"] == "funnel_failed":
                st["next"] = max(st.get("next", 0), now + ENROL_RETRY_LATE_S)
        return _enrol_write(st)
    if st.get("joined"):
        # Joined once and not running just now: starting after a boot, a
        # status that failed, or signed out by hand. The state stays as it
        # was and is looked at again later (2026-12-05 review: this was
        # "used" for good, telling a working radar's owner its setup was
        # spent). Only the relay's answer to a key ask means "used".
        if not st.get("reported"):
            st = _enrol_report_joined(st, now)
        st["next"] = max(st.get("next", 0), now + ENROL_REPORT_RETRY_S)
        return _enrol_write(st)

    if not _lock_free():
        # Another change is under way: a key asked for now could only be
        # spent on "busy" (2026-12-05 review). Not asked; looked at again
        # shortly.
        st["next"] = now + ENROL_LOCK_RETRY_S
        return _enrol_write(st)

    st.setdefault("firstAsk", now)
    st["at"] = now
    r = _enrol_relay({"ask": "key"})
    state = (r or {}).get("state")
    if state == "waiting":
        st["state"] = "waiting"
        if isinstance(r.get("hostname"), str) and RE_TS_HOSTNAME.match(r["hostname"]):
            st["hostname"] = r["hostname"]
        if now - st["firstAsk"] >= ENROL_GIVE_UP_S:
            st.update(state="gave_up", boot=boot)
            print("setupd: no public address was approved for this radar in two weeks; "
                  "asking again after the next restart", flush=True)
        else:
            st["next"] = _enrol_backoff(st, now, r.get("retry"))
        return _enrol_write(st)
    if state == "used":
        # Asked again now and then, so an Allow again on /fleet reaches it.
        st["state"] = "used"
        st["next"] = now + ENROL_USED_RETRY_S
        return _enrol_write(st)
    if state != "issued":
        st["state"] = "unavailable"
        st["why"] = state if state in ("off", "busy", "error") else "unreachable"
        if now - st["firstAsk"] >= ENROL_GIVE_UP_S:
            # As for "waiting": not for ever (2026-12-05 review).
            st.update(state="gave_up", boot=boot)
            st.pop("next", None)
        else:
            st["next"] = _enrol_backoff(st, now, (r or {}).get("retry"))
        return _enrol_write(st)

    hostname, key = r.get("hostname"), r.get("key")
    r = None
    try:
        hostname = v_ts_hostname(hostname)
        v_authkey(key)
    except Err as e:
        st.update(state="failed", why=e.code, next=now + ENROL_RETRY_S)
        _enrol_relay({"ask": "failed", "why": e.code})
        return _enrol_write(st)
    st.update(state="connecting", hostname=hostname)
    _enrol_write(st)
    try:
        with contextlib.ExitStack() as stack:
            if not _take_state_lock(stack, ENROL_LOCK_WAIT_S):
                key = None
                raise Err("busy", "another change is in progress")
            try:
                result = tailscale_up(key, hostname, enable_funnel=True)
            finally:
                key = None
    except Err as e:
        if tailscale_status().get("state") == "Running":
            # Joined, but the public address didn't come on: the gateway
            # guard refused it, or Funnel failed. Tried again later; the
            # key is spent either way.
            st.update(state="funnel_failed", joined=True, why=e.code, next=now + ENROL_RETRY_LATE_S)
            print(f"setupd: joined for a public address, but Funnel stayed off ({e.code})", flush=True)
            st = _enrol_report_joined(st, now)
            st["next"] = now + ENROL_RETRY_LATE_S
            return _enrol_write(st)
        st.update(state="failed", why=e.code, next=now + ENROL_RETRY_S)
        print(f"setupd: could not join for a public address ({e.code}); trying again", flush=True)
        _enrol_relay({"ask": "failed", "why": e.code if re.fullmatch(r"[a-z0-9_]{1,40}", e.code) else "other"})
        return _enrol_write(st)
    funnel = result.get("funnel")
    st.update(state="on" if isinstance(funnel, dict) and funnel.get("enabled") else "funnel_failed",
              joined=True, dnsName=result.get("magicDnsName"))
    st.pop("why", None)
    print("setupd: joined for a public address" +
          (" and turned it on" if st["state"] == "on" else ", but Funnel is off"), flush=True)
    st = _enrol_report_joined(st, now)
    if st["state"] == "funnel_failed":
        st["next"] = now + ENROL_RETRY_LATE_S
    return _enrol_write(st)


def tailnet_enrol_status():
    """What the screen, the setup page and the app's hello show; None-ish
    ({"state": "not_given"}) on every radar without the give flag."""
    if not os.path.exists(GIVE_FLAG):
        return {"state": "not_given"}
    st = enrol_read()
    out = {"state": st.get("state") or "starting", "hostname": st.get("hostname")}
    if st.get("why"):
        out["why"] = st["why"]
    if st.get("next"):
        out["next"] = st["next"]
    return out


def tailnet_enrol_forget():
    """For an erase: tell the relay this radar's key is finished with (its id
    is retired by the erase, so this only tidies the maintainer's list), and
    forget the state, so the radar set up again asks afresh."""
    if os.path.exists(GIVE_FLAG) and enrol_read():
        _enrol_relay({"ask": "reset"})
    with contextlib.suppress(FileNotFoundError):
        os.unlink(ENROL_STATE)


# ------------------------------------------------------------------- reset

# What the radar's own screen keeps (2026-12-23). The kiosk's Chromium has a
# profile of its own in its user's home. The page keeps the radar's position
# there (so the map stays up while the receiver is down), with the alert
# settings and quiet hours chosen on the screen, and Chromium adds its history,
# caches and session files. All of it was the last owner's, and neither reset
# touched it.
#
# It goes whole, not key by key: the page's own list of keys would have to be
# kept right here for ever, and the rest of the profile says as much.
#
#   * Chromium is stopped first, and killed if it will not stop: it writes its
#     files as it exits, and holds the page's storage in memory. The kiosk unit
#     only starts it; the browser runs in a scope outside the unit, so what
#     says it is gone is /proc, not systemd.
#   * The profile is renamed aside before it is deleted. The rename is one
#     step, so a browser that something else starts meanwhile (the frozen-screen
#     watchdog, an update) finds no old profile, and a power cut leaves either
#     the profile or a folder whose name says it is to be deleted.
#   * Root deletes inside a folder its user can write, so everything goes
#     through open directories, no link is followed, and nothing on another
#     filesystem is entered.
#   * ERASE_MARK is on the card before the first thing goes. If the power goes
#     half way, setupd finishes the job when it next starts (finish_erase).
#     It says whose radar it was, so it is never carried out on another
#     owner's (_owner).
#   * Whatever could not be cleared is said: in the answer, in the journal, and
#     on the setup screen (erase_state).
KIOSK_UNIT = "stratoscan-kiosk.service"
PROC = "/proc"
RUN_USER = "/run/user"
RECEIVER_JSON = "/run/readsb/receiver.json"
WAKE_URL = "http://127.0.0.1:8084/wake?why=erase"
ASIDE = ".stratoscan-erase-"
BROWSER_STOP_S = 15             # for systemd's stop, before the kill
BROWSER_KILL_S = 5
BROWSER_ROUNDS = 3
POSITION_GONE_S = 10
PANEL_LIT_S = 2                 # as shm-guard.sh: Chromium started on a dark panel comes up windowed
ERASE_TRIES = 3
ERASE_RETRY_S = 5
OTA_LOCK = "/var/lib/stratoscan-ota/ota.lock"       # ota.py's LOCK
TAILSCALE_STATE = "/var/lib/tailscale/tailscaled.state"
# The services that keep the owner's data. They hold it in memory and write it
# back as they stop. The gateway counts the public page's visitors.
STORES = ("stratoscan-sighting-store.service",
          "stratoscan-network.service",
          "stratoscan-approach-store.service",
          "stratoscan-funnel-gateway.service")
WAS_LINK = "the browser's folder was a link to another place, which was left alone"


def kiosk_users():
    """The users whose screens this radar runs: ota.py's answer first (the
    desktop's automatic login), then anyone else the kiosk was installed for."""
    import importlib.util
    import pwd
    first = None
    if os.path.exists(OTA):
        with contextlib.suppress(Exception):
            spec = importlib.util.spec_from_file_location("ota", OTA)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            first = mod.detect_kiosk_user()
    users = [e for e in pwd.getpwall() if e.pw_uid != 0 and (
        e.pw_name == first or (1000 <= e.pw_uid < 60000 and os.path.lexists(
            os.path.join(e.pw_dir, ".config/systemd/user", KIOSK_UNIT))))]
    return sorted(users, key=lambda e: (e.pw_name != first, e.pw_uid))


def _kiosk_systemctl(user, *args, timeout=30):
    """systemctl for the kiosk's own user manager. None when that is not
    running (nobody logged in yet): asking would start one, and the kiosk
    starts by itself at the login."""
    if not os.path.exists(os.path.join(RUN_USER, str(user.pw_uid), "systemd", "private")):
        return None
    return run([SYSTEMCTL, "--user", "-M", f"{user.pw_name}@", *args], timeout=timeout)


def browser_pids(uid):
    """The Chromium processes of `uid`, its crash handler included."""
    pids = []
    try:
        names = os.listdir(PROC)
    except OSError:
        return pids
    for name in names:
        if not name.isdigit():
            continue
        try:
            exe = os.readlink(os.path.join(PROC, name, "exe"))
            # status, not the folder's owner: a sandboxed process's belongs to root
            with open(os.path.join(PROC, name, "status")) as f:
                owner = re.search(r"^Uid:\s+(\d+)", f.read(), re.M)
        except OSError:
            continue            # it has just gone, or is a kernel thread
        if owner and int(owner.group(1)) == uid and "/chromium" in exe:
            pids.append(int(name))
    return pids


def _kill_browser(uid):
    """Kill every Chromium of `uid`. Through a pidfd, looked at again once it
    is open, so a number the kernel has given to something else is left alone."""
    for pid in browser_pids(uid):
        with contextlib.suppress(OSError):
            fd = os.pidfd_open(pid)
            try:
                if pid in browser_pids(uid):
                    signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)


def _stop_browser(user):
    """Stop the kiosk and see its browser gone. True when none is left."""
    with contextlib.suppress(Exception):
        _kiosk_systemctl(user, "stop", KIOSK_UNIT, timeout=BROWSER_STOP_S)
    deadline = time.monotonic() + BROWSER_KILL_S
    while browser_pids(user.pw_uid):
        if time.monotonic() >= deadline:
            return False
        _kill_browser(user.pw_uid)
        time.sleep(0.2)
    return True


def _remove_tree(dfd, name, errors):
    """Delete `name` in the open directory `dfd`, whatever it is, following no
    link and entering no other filesystem. Goes on past what it cannot delete
    and adds it to `errors`."""
    try:
        st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
        if not stat.S_ISDIR(st.st_mode):
            os.unlink(name, dir_fd=dfd)
            return
        if st.st_dev != os.fstat(dfd).st_dev:
            errors.append("part of it is on another disk")
            return
        fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=dfd)
        try:
            for n in os.listdir(fd):
                _remove_tree(fd, n, errors)
        finally:
            os.close(fd)
        os.rmdir(name, dir_fd=dfd)
    except FileNotFoundError:
        pass
    except OSError as e:
        errors.append(e.strerror or type(e).__name__)


def _clear_place(top, below, name, errors, delete):
    """Rename the folder `name` in top/below aside and, with `delete`, delete
    it with any an earlier erase left; only those when `name` is None. `below`
    is one name or None; the user owns it, so a link there is not followed but
    reported."""
    fds = []
    try:
        fds.append(os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC))
        if below:
            fds.append(os.open(below, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                               dir_fd=fds[-1]))
        dfd = fds[-1]
        with contextlib.suppress(FileNotFoundError):
            if name is None:
                raise FileNotFoundError
            st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            if stat.S_ISDIR(st.st_mode):
                os.rename(name, f"{ASIDE}{name}-{secrets.token_hex(6)}", src_dir_fd=dfd, dst_dir_fd=dfd)
            else:
                # The link itself goes, so the next owner's browser starts
                # clean; where it led is not this radar's to delete.
                os.unlink(name, dir_fd=dfd)
                if stat.S_ISLNK(st.st_mode):
                    errors.append(WAS_LINK)
        if delete:
            for n in os.listdir(dfd):
                if n.startswith(ASIDE):
                    _remove_tree(dfd, n, errors)
        os.fsync(dfd)
    except FileNotFoundError:
        pass                    # no such folder: nothing kept there
    except OSError as e:
        errors.append(e.strerror or type(e).__name__)
    finally:
        for fd in fds:
            os.close(fd)


def _browser_places(user):
    return ((user.pw_dir, ".config", "chromium"),
            (user.pw_dir, ".cache", "chromium"),
            (os.path.join(RUN_USER, str(user.pw_uid)), None, "chromium-cache"))   # --disk-cache-dir


def _clear_browser(user):
    """Delete everything this user's Chromium keeps. Returns what went wrong,
    a link that was met last: there, nothing is left on this radar to clear."""
    places = _browser_places(user)
    errors = []
    for _ in range(BROWSER_ROUNDS):
        _stop_browser(user)
        for place in places:
            _clear_place(*place, errors, delete=False)
        # One that started in between may have read the old files; go round.
        if not browser_pids(user.pw_uid):
            break
    # The last pass meets again whatever went wrong before it, but not a link:
    # that went when it was found.
    was_link = WAS_LINK in errors
    errors = ["the browser would not stop"] if browser_pids(user.pw_uid) else []
    for place in places:
        _clear_place(*place, errors, delete=True)
    return errors + ([WAS_LINK] if was_link else [])


def clear_screen_data():
    """Delete what the radar's own screen keeps. None once it is gone, else
    why not. Leaves the kiosk stopped: start_screen puts it back."""
    try:
        users = kiosk_users()
        if not users:
            # No ota.py either: not an installed radar, so no screen of ours.
            return "the user its screen runs as could not be found" if os.path.exists(OTA) else None
        errors = [e for u in users for e in _clear_browser(u)]
        return next((e for e in errors if e != WAS_LINK), errors[0]) if errors else None
    except Exception as e:
        return type(e).__name__


def clear_set_aside():
    """Delete only what an erase had already renamed aside, with the browser
    running: its own profile is not touched. None once that is gone."""
    try:
        errors = []
        for u in kiosk_users():
            for top, below, _ in _browser_places(u):
                _clear_place(top, below, None, errors, delete=True)
        return errors[0] if errors else None
    except Exception as e:
        return type(e).__name__


def start_screen():
    """Light the panel and start the kiosk again. Never raises, and does not
    wait: the kiosk's own start waits for the radar's page."""
    with contextlib.suppress(Exception):
        import urllib.request
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(urllib.request.Request(WAKE_URL, data=b"", method="POST"), timeout=10):
            time.sleep(PANEL_LIT_S)
    with contextlib.suppress(Exception):
        users = kiosk_users()
        if users:
            _kiosk_systemctl(users[0], "--no-block", "start", KIOSK_UNIT)


def _holds_position(path):
    """Does this file of readsb's options name a position? One that can't be
    read may."""
    try:
        with open(path) as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    return any(re.search(r"--l(at|on)\b", line) for line in lines if not line.lstrip().startswith("#"))


def position_gone(wait_s=None):
    """After readsb restarts without a position: True once receiver.json has
    none and readsb's options hold none. The page saves whatever that file
    says, so the screen must not come back before. No file yet proves nothing
    by itself: readsb writes it as it starts, from its options. If a position
    stays, the file goes, so that at least nothing reads it from there."""
    deadline = time.monotonic() + (POSITION_GONE_S if wait_s is None else wait_s)
    while True:
        try:
            with open(RECEIVER_JSON) as f:
                d = json.load(f)
            if isinstance(d, dict) and "lat" not in d and "lon" not in d and not _holds_position(READSB_DEFAULT):
                return True
        except FileNotFoundError:
            if not _holds_position(READSB_DEFAULT):
                return True
        except (OSError, ValueError):
            pass                # being written
        if time.monotonic() >= deadline:
            break
        time.sleep(0.5)
    with contextlib.suppress(OSError):
        os.unlink(RECEIVER_JSON)
    return False


def erase_mark():
    """{"erase": n} while the nth try at an erase runs, {"left": [...]} for
    what one could not clear ("screen", "location", "wifi", ...; "erase" for
    one given up on), else {}. "of" is the owner it was for (_owner), and
    "cut" is there while a settings reset clears the screen."""
    try:
        with open(ERASE_MARK) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def set_erase_mark(d):
    try:
        if d:
            atomic_write(ERASE_MARK, json.dumps(d) + "\n", mode=0o600)
        else:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(ERASE_MARK)
    except OSError as e:
        print(f"<4>setupd: erase: its mark could not be saved ({e.strerror})", flush=True)
        # Better none than an old one: {"erase": n} left behind by a full card
        # would erase the next owner's radar at its next start.
        with contextlib.suppress(OSError):
            os.unlink(ERASE_MARK)


def _owner():
    """Which owner this radar has, or None before setup: a hash of their
    password's record, whose salt is new each time one is chosen, so two
    owners never have the same."""
    try:
        st = json.loads(read_shared(os.path.join(STATE_DIR, "setup.json")) or "{}")
        if not st.get("claimed"):
            return None
        return hashlib.sha256(json.dumps(st.get("password"), sort_keys=True).encode()).hexdigest()
    except Exception:
        return None             # unreadable is not set up, as everywhere else


def set_left(left, owner=None):
    """Note what could not be cleared; nothing left, no mark."""
    set_erase_mark(dict({"left": left}, **({"of": owner} if owner else {})) if left else None)


def erase_state():
    """For the radar's screen: whether an erase left something behind. Not
    while one runs, or is about to be finished. Once the radar is set up only
    an erase that was given up on counts, and only for the owner it was for."""
    mark = erase_mark()
    left, owner = mark.get("left") or [], _owner()
    if owner:
        return {"left": "erase" in left and mark.get("of") == owner}
    return {"left": bool(left)}


def _note_screen_kept(out, why):
    out["screenData"] = "kept" if why else "cleared"
    if why:
        out["screenDataKept"] = why
        print(f"<4>setupd: erase kept what the screen's browser had saved: {why}", flush=True)
    return out


@contextlib.contextmanager
def updates_held(refuse):
    """No update starts while the erase runs: ota.py finds its lock taken and
    does nothing. With `refuse`, no erase starts while an update waits to see
    the screen paint: the erase stops the screen, the update would be rolled
    back, and the older setupd it brings back may not know ERASE_MARK."""
    fd = None
    try:
        with contextlib.suppress(OSError):          # no ota.py: nothing to hold
            fd = os.open(OTA_LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                state = None
                with contextlib.suppress(Exception):
                    state = ota_status().get("state")
                if refuse and state == "applying":
                    raise Err("ota_busy", "an update is being installed")
        yield
    finally:
        if fd is not None:
            os.close(fd)


def start_stores():
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "start", *STORES], timeout=60)
    # Apart: it may not be installed here, or not start, and the stores must.
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "start", EVENTS_UNIT], timeout=60)


def finish_erase(began):
    """At start: finish an erase the power, or a restart, cut short, or try
    again at the screen's data."""
    whole = isinstance(erase_mark().get("erase"), int)
    try:
        with state_lock():
            began.set()
            _finish_whole() if whole else _finish_screen()
    except Exception as e:      # the mark stays, for the next start
        print(f"<4>setupd: an erase could not be finished: {e or type(e).__name__}", flush=True)
    finally:
        began.set()
        if whole and not os.path.exists(os.path.join(RUN_DIR, "claim-code")):
            with contextlib.suppress(Exception):
                ensure_claim_code()


def _finish_whole():
    """The whole erase again: every step of it can be repeated. ERASE_TRIES
    times at most, in case it is the erase that stops this service. Never on a
    radar somebody has set up since: that can happen when an update is rolled
    back half way through, to a setupd that does not know the mark."""
    while True:
        mark = erase_mark()
        tries, owner = mark.get("erase"), _owner()
        if not isinstance(tries, int):
            return
        if owner and owner != mark.get("of"):
            print("<4>setupd: an erase was cut short, and the radar has been set up since; not erasing it", flush=True)
            set_left(["screen"])        # what was set aside was not this owner's
            start_stores()
            _finish_screen()
            return
        if tries >= ERASE_TRIES:
            print(f"<4>setupd: an erase was cut short {tries} times; not trying again", flush=True)
            set_left(["erase"], mark.get("of"))
            start_stores()
            start_screen()
            return
        print("setupd: an erase was cut short; finishing it", flush=True)
        with contextlib.suppress(Exception):    # the logout needs it up
            run([SYSTEMCTL, "start", "tailscaled"], timeout=60)
        try:
            reset_full()
        except Exception as e:
            print(f"<4>setupd: an erase could not be finished: {e or type(e).__name__}", flush=True)
            if erase_mark().get("erase") == tries:
                set_erase_mark(dict(mark, erase=tries + 1))
            time.sleep(ERASE_RETRY_S)


def _finish_screen():
    """The screen's data again. On a radar in use only what was already set
    aside, with the screen left running: what its browser has now was chosen
    since. All of it before setup, or when this owner's own settings reset was
    cut short."""
    mark, owner = erase_mark(), _owner()
    rest = [w for w in mark.get("left") or [] if w != "screen"]
    if owner and not (mark.get("cut") and mark.get("of") == owner):
        why = clear_set_aside()
        if why:
            _note_screen_kept({}, why)
        else:
            set_left(rest, mark.get("of"))
        return
    why = clear_screen_data()
    set_left(rest + ([] if why in (None, WAS_LINK) else ["screen"]), mark.get("of"))
    _note_screen_kept({}, why)
    start_screen()


def reset_settings():
    """Undo configuration, keep the device on the network.

    Deliberately survivable remotely: it clears what the owner chose, but
    leaves WiFi and Tailscale alone so the device is still reachable
    afterwards. If this dropped the network it would be indistinguishable
    from a brick to anyone without a keyboard.
    """
    with contextlib.suppress(FileNotFoundError):
        os.unlink(CONFIG_JSON)
    with contextlib.suppress(OSError):
        forget_location_address()           # #108, 2026-12-04
    pristine = saved_readsb_original()
    if pristine is not None:
        atomic_write(READSB_DEFAULT, pristine, mode=0o644)
        os.chown(READSB_DEFAULT, 0, 0)
        run([SYSTEMCTL, "restart", "readsb"], timeout=30)
    # What was chosen on the screen, and the position its page remembers,
    # which would go on drawing a map round the place just cleared. After
    # readsb: the page saves whatever the receiver says.
    mark, owner = erase_mark(), _owner()
    # An earlier erase's leftovers stay noted only while they are this owner's.
    left = [w for w in mark.get("left") or [] if w != "screen"] if owner and mark.get("of") == owner else []
    set_erase_mark({"left": left + ["screen"], "of": owner, "cut": True})
    why = clear_screen_data()
    set_left(left + ([] if why in (None, WAS_LINK) else ["screen"]), owner)
    start_screen()
    return _note_screen_kept({"reset": "settings"}, why)


def _wifi_profiles():
    """(uuid, name) of every saved WiFi network; raises when nmcli can't say."""
    p = run([NMCLI, "-t", "-f", "UUID,TYPE,NAME", "connection", "show"], timeout=20)
    if p.returncode != 0:
        raise Err("command_failed", "nmcli")
    rows = [line.split(":", 2) for line in p.stdout.decode("utf-8", "replace").splitlines()]
    return [(r[0], r[2] if len(r) > 2 else "") for r in rows if len(r) > 1 and r[1] == "802-11-wireless"]


def _wifi_left():
    """After the erase deleted them: is one of the owner's networks still
    saved? What is gets one more try. The setup network is not the owner's
    (its password has its own check, step 5a)."""
    def left():
        return [uuid for uuid, name in _wifi_profiles() if name != HOTSPOT_PROFILE]
    try:
        for uuid in left():
            nm_delete_profile(uuid)
        return bool(left())
    except Exception:
        return True


def _leave_tailnet():
    """Log out of Tailscale. True once this radar has no identity there.

    The logout has to reach Tailscale. When it can't, tailscaled's own state
    goes instead, with the key in it: the radar is then nobody's, though the
    owner's list of machines still shows it."""
    with contextlib.suppress(Exception):
        if run([TAILSCALE, "logout"], timeout=60).returncode == 0:
            return True
    if not os.path.lexists(TAILSCALE_STATE):
        return True             # not installed, or never joined
    print("setupd: erase: tailscale logout failed; removing its state", flush=True)
    gone = False
    with contextlib.suppress(Exception):
        if run([SYSTEMCTL, "stop", "tailscaled"], timeout=60).returncode == 0:
            os.unlink(TAILSCALE_STATE)
            gone = True
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "start", "tailscaled"], timeout=60)
    return gone


def _empty_stores():
    """Stop the services that keep the owner's data and delete it, with the
    rest of what the radar saved. Leaves them stopped. True if any stayed."""
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "stop", *STORES], timeout=60)
    paths = (os.path.join(STATE_DIR, "setup.json"),
             # the sign-in throttle's list of the owner's devices (setup-server.py)
             os.path.join(STATE_DIR, "throttle-good.json"),
             CONFIG_JSON,
             "/var/lib/stratoscan-sightings/sightings.json",
             *APPROACH_FILES,
             "/var/lib/stratoscan-visits/visits.json",
             "/var/lib/stratoscan-network/coverage.json")
    for path in paths:
        with contextlib.suppress(Exception):
            os.unlink(path)
    return any(os.path.lexists(p) for p in paths)


def _empty_events():
    """The same for the events service: the phones' lists, and the flights and
    aircraft added at the screen, which it holds in memory too. Leaves it
    stopped. True if any of it stayed."""
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "stop", EVENTS_UNIT], timeout=60)
    ev = _events()
    return bool(ev and ev.forget_watches())


def _clear_logs():
    """Delete the system's log, all of it: it names the owner's WiFi, their
    sign-ins and their devices for a month (2026-12-23). The fault history
    goes with it. Rotated first, since only closed files can be deleted, and
    by size: by age, the lines of the last second would stay. True if it, or
    the first start's own log, is still there."""
    ok = True
    for argv in (["--rotate"], ["--vacuum-size=1"]):
        try:
            ok = run([JOURNALCTL, *argv], timeout=60).returncode == 0 and ok
        except Exception:
            ok = False
    with contextlib.suppress(OSError):
        os.unlink(FIRSTBOOT_LOG)
    # A closed file is named system@....journal, or ends in ~ if it was cut short.
    closed = [f for top in JOURNAL_DIRS for _, _, files in os.walk(top) for f in files
              if ("@" in f and f.endswith(".journal")) or f.endswith(".journal~")]
    return not ok or bool(closed) or os.path.lexists(FIRSTBOOT_LOG)


def reset_full():
    """Prepare the unit to be passed on to someone else.

    Everything below is either a credential or is geolocated to the current
    owner's house, so a unit handed on with any of it still present is a
    privacy problem, not merely untidy:

      * WiFi profiles      -- their network name and password
      * Tailscale state    -- their tailnet identity
      * admin password     -- the new owner must be able to claim it
      * receiver lat/lon   -- their home address, to five decimal places
      * the address itself -- when the location was set from a search (#108),
                              or that it came from their phone (#109)
      * sighting counts    -- which aircraft have passed over their house
      * approach heatmap   -- accumulated tracks around their home airport
      * the screen's own browser -- its page keeps the receiver's position and
                              what was chosen on the screen (2026-12-23)
      * the public page's visitor counts (2026-12-23)
      * the system's log   -- their WiFi's name, sign-ins and devices (2026-12-23)

    The device is left UNCLAIMED with a fresh claim code, and the hotspot is
    raised so the next owner can reach it with no network of their own. The
    reachability pieces -- hotspot, watchdog, setup service -- are never
    removed, or the unit would arrive dead.
    """
    with updates_held(refuse=not isinstance(erase_mark().get("erase"), int)):
        return _erase_everything()


def _erase_everything():
    mark = erase_mark()
    again = isinstance(mark.get("erase"), int)      # finishing one that was cut short
    profiles = b""
    try:
        profiles = run([NMCLI, "-t", "-f", "UUID,TYPE", "connection", "show"], timeout=20).stdout
    except Exception:
        if not again:
            raise
    # From here nothing raises, so an erase that answers with an error erased
    # nothing, and one the power cuts short is finished at the next start.
    # What did not go is added to `left`.
    set_erase_mark({"erase": mark["erase"] + 1, "of": mark.get("of")} if again
                   else {"erase": 1, "of": _owner()})
    left = []

    # 1. tailscale. `funnel 443 off` is the CLI before 1.5x and newer ones
    # refuse it, so the public page stayed published until the logout below
    # (#48, 2026-12-05): reset both. A managed radar's public address is
    # finished with as well: the relay is told while this radar still has
    # its id (step 4a1 retires it), and its state goes. Before the WiFi
    # (2026-12-23): both have to reach the internet, and until then a radar
    # on WiFi had just lost it.
    for argv in ([TAILSCALE, "funnel", "reset"], [TAILSCALE, "serve", "reset"]):
        with contextlib.suppress(Exception):
            p = run(argv, timeout=30)
            if p.returncode != 0:
                print(f"setupd: erase: {' '.join(argv[1:])} exited {p.returncode}", flush=True)
    _forget_mark(funnel_repair_mark())
    with contextlib.suppress(Exception):
        tailnet_enrol_forget()
    if not _leave_tailnet():
        left.append("tailscale")

    # 2. the saved WiFi networks. Looked at again before step 5.
    for line in profiles.decode("utf-8", "replace").splitlines():
        parts = line.split(":")
        if len(parts) >= 2 and parts[1] == "802-11-wireless":
            with contextlib.suppress(Exception):
                nm_delete_profile(parts[0])

    # 3. owner-specific data. The stores are geolocated to their house.
    # The sighting and network stores keep their data in memory and write it
    # back on a timer and on shutdown, so deleting the file under a running
    # store erases nothing: its next flush puts the old owner's history
    # straight back. Stop first (the stop's own flush lands BEFORE the
    # delete), then delete. They stay stopped until the screen's browser is
    # gone too (step 4c, 2026-12-23): its page still holds the old airport and
    # half-seen landings there, and would send them to a store that listens.
    _empty_stores()

    # 4. receiver position: gone, not "back to the shipped default". The
    # saved original only exists if the location was ever set through setup
    # (a unit located by hand -- like the first one -- has none, and used to
    # skip this step and keep its owner's coordinates), and even when it does
    # exist it can carry whoever built the unit's own position. So whatever
    # is restored is stripped of --lat/--lon outright.
    with contextlib.suppress(Exception):
        original = saved_readsb_original()
        if original is None:
            with open(READSB_DEFAULT) as f:
                original = f.read()
        atomic_write(READSB_DEFAULT, strip_readsb_location(original), mode=0o644)
        os.chown(READSB_DEFAULT, 0, 0)
    # The two copies kept beside it hold positions as well (2026-12-23): the
    # file as it was before the last change of location, and the saved
    # original, which the next owner's "Reset settings" puts back.
    # One that can't be stripped is of no use to anyone, and goes.
    try:
        original = saved_readsb_original()
        if original is None:
            raise ValueError
        atomic_write(READSB_ORIG, strip_readsb_location(original), mode=0o600)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(READSB_ORIG)
    with contextlib.suppress(OSError):
        os.unlink(READSB_BACKUP)
    # The address the location was set from, if it was (#108, 2026-12-04).
    with contextlib.suppress(Exception):
        forget_location_address()
    # Restarted, not just rewritten: until readsb restarts it keeps
    # publishing the old position in receiver.json -- which the page, the
    # public Funnel and net-watchdog's offline-map check all read.
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "restart", "readsb"], timeout=30)

    # 4a0. feeding: stop, and forget the feeder id -- it is claimed by the
    # previous owner's FlightAware account.
    if os.path.exists(FEEDING):
        try:
            ok = run(["/usr/bin/python3", FEEDING, "reset"], timeout=120).returncode == 0
        except Exception:
            ok = False
        if not ok:
            left.append("feeding")

    # 4a. health reports were agreed to by the previous owner, not this one.
    # Off; on a managed radar nobody's choice at all (#135), so that its next
    # setup starts them on again, as a new managed radar's does (step 5 marks
    # it). Off until then: enabled() is false without the file.
    with contextlib.suppress(Exception):
        hb = _heartbeat()
        if hb:
            hb.set_enabled(False)
            if os.path.exists(GIVE_FLAG):
                os.unlink(hb.CONFIG)

    # 4a1. phones paired with this unit are the previous owner's. Unpair
    # them, and retire the unit's identity so that even if the relay could
    # not be reached just now, nothing this unit sends can reach them again.
    # The events service first, stopped until step 4c: it would write what it
    # holds of the owner's flights and aircraft back.
    with contextlib.suppress(Exception):
        _empty_events()
    try:
        pr = _pairing()
        if pr:
            pr.forget_everything()
    except Exception:
        left.append("phones")
    with contextlib.suppress(Exception):
        ev = _events()
        if ev:
            ev.set_enabled(False)

    # 4b. the offline map is an extract of the area around their house. Only
    # after readsb stops reporting that house: net-watchdog rebuilds a missing
    # map for whatever receiver.json says, and deleting it earlier let it come
    # straight back for the old owner's area. A build already in flight is
    # stopped first -- it would otherwise rename a fresh copy back into place
    # after the delete -- and its half-written staging dir goes too.
    with contextlib.suppress(Exception):
        run([SYSTEMCTL, "stop", "stratoscan-offline-map.service"], timeout=30)
    for d in (OFFLINE_MAP_DIR, OFFLINE_MAP_DIR + ".new", OFFLINE_MAP_DIR + ".old"):
        with contextlib.suppress(Exception):
            shutil.rmtree(d)

    # 4c. what the screen's browser keeps. Only once the receiver no longer
    # gives the old position, or its page would save it again; until then the
    # screen says it is working. It goes dark here, and comes back at 5b.
    # The stores and the events service start only now, emptied once more:
    # nothing that knew the old place is left to write to them, nor a page to
    # hand its saved aircraft over, nor the web tier to save its state.
    location_kept = (not position_gone() or any(
        _holds_position(p) for p in (READSB_ORIG, READSB_BACKUP)) or os.path.lexists(LOCATION_ADDRESS))
    screen_kept = clear_screen_data()
    if _empty_stores() or any(os.path.lexists(OFFLINE_MAP_DIR + e) for e in ("", ".new", ".old")):
        left.append("data")
    try:
        if _empty_events():
            left.append("watches")
    except Exception:
        left.append("watches")
    start_stores()
    if _wifi_left():
        left.append("wifi")
    # 4d. the log, now that all that names the owner in it has been written.
    # What this erase has to report is logged after this.
    if _clear_logs():
        left.append("log")

    with contextlib.suppress(Exception):
        clear_pending()

    # 5. a fresh claim code. Without this the device is unclaimABLE after a
    # reset: ensure_claim_code() only ran at daemon startup, and the previous
    # code was deleted when the unit was first claimed -- so the setup screen
    # said "enter the code below" with nothing below it.
    code = None
    with contextlib.suppress(Exception):
        code = ensure_claim_code()

    # 5a. a new setup-network password (2026-11-15). The old one was the
    # previous owner's to know, and it used to outlive the erase: anyone who
    # had it could join whenever the setup network was up. Only with that
    # network down (step 1 removed its profile), and before step 6 raises it
    # again with whatever the file then holds -- so if this fails, or can't
    # tell, the old password stays in the file and on the air together.
    # When it stays, the erase says so (hotspotPasswordKept, and one journal
    # line at warning priority) instead of answering as if it had changed:
    # whoever is handing the unit on needs to know the last owner's setup
    # password still works, and can erase again.
    kept = None
    try:
        up = hotspot_state()
    except Exception:
        up = None
    if up:
        kept = "the setup network was still up"
    elif up is None:
        kept = "NetworkManager could not say whether the setup network was up"
    else:
        try:
            new_hotspot_psk()
        except Exception:
            kept = "a new password could not be saved"
    if kept:
        print(f"<4>setupd: erase kept the old setup-network password: {kept}", flush=True)

    # 5b. what was looked at has gone, or is noted: from here the radar can be
    # set up again, so this erase must never be run again by itself. A browser
    # folder that was a link is only answered: nothing of it is left to retry.
    # The screen comes back now, with the code from step 5, and shows the setup
    # network as step 6 raises it.
    if left:
        print(f"<4>setupd: erase could not clear: {', '.join(left)}", flush=True)
    left += ["screen"] if screen_kept and screen_kept != WAS_LINK else []
    left += ["location"] if location_kept else []
    set_left(left)
    start_screen()

    # 6. leave it reachable and claimable by its next owner
    hs = None
    with contextlib.suppress(Exception):
        hs = hotspot_start()
    out = {"reset": "full", "hotspot": (hs or {}).get("ssid", "StratoScan-Setup"),
           "claimCode": code, "hotspotPassword": "kept" if kept else "new"}
    if kept:
        out["hotspotPasswordKept"] = kept
    if left:
        out["left"] = left
    if location_kept:
        out["locationKept"] = "the old location is still in the receiver's settings"
        print("<4>setupd: erase: the old location is still in the receiver's settings", flush=True)
    return _note_screen_kept(out, screen_kept)


# ------------------------------------------------------------------- verbs

VERBS = {
    "wifi_scan": lambda p: wifi_scan(),
    "wifi_connect": lambda p: wifi_connect(p.get("ssid"), p.get("psk"), bool(p.get("hidden")),
                                           confirm=p.get("confirm") is True),
    "wifi_confirm": lambda p: wifi_confirm(),
    "wifi_rollback": lambda p: wifi_rollback(),
    "hotspot_start": lambda p: hotspot_start(),
    "hotspot_stop": lambda p: hotspot_stop(),
    "hotspot_info": lambda p: hotspot_info(),
    "wifi_retry_saved": lambda p: wifi_retry_saved(bool(p.get("unclaimed"))),
    # Takes no parameters: it decides from the kernel log itself (#111).
    "wifi_reset": lambda p: wifi_reset(),
    "set_location": lambda p: set_location(p.get("lat"), p.get("lon"), p.get("address"),
                                           p.get("source")),
    # A read, for the owner's settings only: setup-server alone can reach
    # this socket, and gives it out only to a signed-in owner and the panel.
    "location_address": lambda p: location_address(),
    "geocode": lambda p: geocode(p.get("query")),
    "ota_status": lambda p: ota_status(),
    "ota_check": lambda p: ota_check(),
    "ota_apply": lambda p: ota_apply(),
    "get_locale": lambda p: get_locale(),
    "list_timezones": lambda p: {"timezones": list_timezones(),
                                 "forCountry": timezones_for_country(p.get("country", ""))},
    "set_timezone": lambda p: set_timezone(p.get("timezone")),
    "set_wifi_country": lambda p: set_wifi_country(p.get("country")),
    "set_airport": lambda p: set_airport(p.get("code"), p.get("atcMount", "")),
    "tailscale_status": lambda p: tailscale_status(),
    "tailscale_login_start": lambda p: tailscale_login_start(p.get("hostname")),
    "tailscale_login_status": lambda p: tailscale_login_status(),
    "tailscale_up": lambda p: tailscale_up(p.get("authKey"), p.get("hostname"),
                                           bool(p.get("enableFunnel"))),
    # The switch, by hand: recorded on a managed radar (#48, 2026-12-05 review).
    "tailscale_funnel": lambda p: tailscale_funnel_by_hand(bool(p.get("enabled"))),
    "funnel_repair": lambda p: funnel_repair(),
    # A managed radar's public address (#48, 2026-12-05). No parameters: the
    # radar decides from its own flag file, setup state and the relay's
    # answer. Not in MUTATING: it takes the change lock itself, only for the
    # join, so the quick "nothing due" answer never makes a WiFi change wait.
    "tailnet_enrol": lambda p: tailnet_enrol(),
    "tailnet_enrol_status": lambda p: tailnet_enrol_status(),
    "reboot": lambda p: (run([SYSTEMCTL, "reboot"], timeout=10), {"rebooting": True})[1],
    "pending": lambda p: read_pending(),
    "net_status": lambda p: net_status(),
    "reset_settings": lambda p: reset_settings(),
    "reset_full": lambda p: reset_full(),
    "erase_state": lambda p: erase_state(),
    "health_status": lambda p: health_status(),
    "set_health_report": lambda p: set_health_report(p.get("enabled")),
    "pair_status": lambda p: pair_status(),
    "pair_start": lambda p: pair_start(),
    "pair_cancel": lambda p: pair_cancel(),
    "pair_offer_hash": lambda p: pair_offer_hash(p.get("hash"), p.get("key")),
    "fleet_status": lambda p: fleet_status(),
    "fleet_join": lambda p: fleet_join(p.get("code")),
    "fleet_leave": lambda p: _fleet_call("fleet_leave"),
    "unit_id": lambda p: unit_id(),
    "pair_remove": lambda p: pair_remove(p.get("phone")),
    "feeding_status": lambda p: feeding_status(),
    "set_feeding": lambda p: set_feeding(p.get("flightaware")),
    "radios_status": lambda p: radios_status(),
    "set_radios": lambda p: set_radios(p),
}
# Shutdown is deliberately absent: a remote caller must never be able to
# power off an appliance that then needs a physical visit to turn back on.

MUTATING = {"wifi_connect", "wifi_confirm", "wifi_rollback", "hotspot_start",
            "hotspot_stop", "wifi_retry_saved", "wifi_reset", "set_location", "set_airport",
            "tailscale_up",
            # Only the two that change state. get_locale, list_timezones and
            # geocode are reads, and geocode in particular does up to 25s of
            # network I/O -- holding the state lock across that would block
            # WiFi operations behind an address lookup.
            "set_timezone", "set_wifi_country", "ota_apply",
            "tailscale_funnel", "funnel_repair", "reboot", "reset_settings", "reset_full",
            "tailscale_login_start", "set_health_report", "set_feeding",
            "pair_start", "pair_cancel", "pair_remove", "pair_offer_hash",
            "fleet_join", "fleet_leave", "set_radios"}


class Handler(socketserver.StreamRequestHandler):
    timeout = 180

    def handle(self):
        try:
            raw = self.rfile.readline(65536)
            req = json.loads(raw or b"{}")
            verb = req.get("verb")
            params = req.get("params") or {}
            if verb not in VERBS:
                raise Err("unknown_verb", str(verb)[:40])
            if verb in MUTATING:
                with state_lock():
                    result = VERBS[verb](params)
            else:
                result = VERBS[verb](params)
            self.reply({"ok": True, "result": result})
        except Err as e:
            self.reply({"ok": False, "code": e.code, "detail": redact(e.detail)})
        except Exception as e:
            self.reply({"ok": False, "code": "internal",
                        "detail": redact(str(e))[:200]})

    def reply(self, obj):
        with contextlib.suppress(Exception):
            self.wfile.write((json.dumps(obj) + "\n").encode())


def resolve_gid():
    """Group shared with the unprivileged web tier, so it alone can reach us."""
    import grp
    name = os.environ.get("SETUP_GROUP", "scsetup")
    try:
        return grp.getgrnam(name).gr_gid
    except KeyError:
        return 0


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def ensure_claim_code():
    """Regenerate the code that authorizes first-time setup.

    Written on every start, so an unclaimed device that has been power-cycled
    gets a fresh one. It is deliberately NOT served over HTTP: behind
    lighttpd's proxy every request looks like it came from 127.0.0.1, so a
    "localhost only" route would have been readable by the whole LAN. It goes
    to a file that the on-screen display reads, which makes claiming require
    physical sight of the unit rather than merely being on the network.

    Skipped once the device is claimed, so the code cannot be used to take
    over a device that already has an owner.
    """
    import secrets as _s
    try:
        if json.loads(read_shared(os.path.join(STATE_DIR, "setup.json")) or "{}").get("claimed"):
            # already owned -- no code, so it cannot be re-claimed
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(RUN_DIR, "claim-code"))
            return None
    except Exception:
        pass  # unreadable state => treat as unclaimed, never as locked out
    # Crockford-style alphabet: no I/L/O/U, so nothing is misread off a screen
    alphabet = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
    code = "".join(_s.choice(alphabet) for _ in range(8))
    path = os.path.join(RUN_DIR, "claim-code")
    atomic_write(path, code, mode=0o640)
    # The web tier reads it for the screen. Only main() gave it the group, so
    # the code made by an erase could not be read, and the setup screen had
    # none to show until setupd next started (2026-12-23).
    gid = resolve_gid()
    if gid:
        with contextlib.suppress(OSError):
            os.chown(path, 0, gid)
    # Unclaimed: a managed radar's health reports start on at setup (#135).
    with contextlib.suppress(Exception):
        health_default_mark()
    return code


def share_state_dir():
    """Let the unprivileged web tier reach the shared state.

    Both units declare StateDirectory=stratoscan-setup. systemd creates it
    for whichever starts first -- this one, as root -- giving 0700 root:root,
    which locks the web tier out of its OWN state file. The symptom is
    brutal and silent: load_state() fails, the device reports itself
    unclaimed, and the owner is asked to set a password they already set,
    while their real password stops working.

    Shared by group instead. The web tier legitimately reads and writes this
    file (claiming, password changes), so group write is the intent, not a
    weakening of it.

    Only setup.json, and through a descriptor opened without following a
    link (2026-10-26). This used to chown and chmod every name in the
    directory by name, which follows links, and it opened root's own files
    in here (now in PRIVATE_DIR) to the web tier as well.
    """
    gid = resolve_gid()
    if not gid:
        return
    with contextlib.suppress(Exception):
        os.chown(STATE_DIR, 0, gid)
        os.chmod(STATE_DIR, 0o2770)   # setgid: new files inherit the group
    with contextlib.suppress(OSError):
        fd = os.open(os.path.join(STATE_DIR, "setup.json"),
                     os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        try:
            st = os.fstat(fd)
            if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                os.fchown(fd, st.st_uid, gid)
                os.fchmod(fd, 0o660)
        finally:
            os.close(fd)


def take_private_files():
    """Make PRIVATE_DIR (root only) and carry root's own files into it, once.

    They were in STATE_DIR until 2026-10-26, where the web tier could write
    every one of them, so each is carried over only if it is a plain file
    whose contents pass its check, and only on the first start that has
    PRIVATE_DIR. Anything at those names later was not left there by an
    earlier setupd, so it is never taken (a unit with no saved original, one
    located by hand, would otherwise take one on every start). The old names
    go either way.
    """
    os.makedirs(PRIVATE_DIR, mode=0o700, exist_ok=True)
    os.chmod(PRIVATE_DIR, 0o700)
    carried = os.path.join(PRIVATE_DIR, "carried-over")
    first = not os.path.exists(carried)
    for name, dest, check in (("readsb.default.orig", READSB_ORIG, v_readsb_file),
                              ("hotspot-psk", HOTSPOT_PSK, v_hotspot_psk),
                              ("readsb.fr-backup", None, None),
                              ("lock", None, None)):
        old = os.path.join(STATE_DIR, name)
        text = read_shared(old) if dest and first else None
        if text is not None and not os.path.exists(dest):
            with contextlib.suppress(Err):
                atomic_write(dest, check(text), mode=0o600)
        for leftover in (old, os.path.join(STATE_DIR, f".{name}.tmp")):
            with contextlib.suppress(OSError):
                os.unlink(leftover)
    if first:
        atomic_write(carried, "", mode=0o600)


# What the events service needs that its unit did not say before watch alerts
# (#157): a directory of its own for its few small files, and the right to keep
# itself out of swap. An update can't bring unit files (ota.py), so a radar
# installed before them gets these lines from here, as a drop-in. They are
# fixed, nothing read or received goes into them, and a line whose name the
# unit has already is left to the unit. The user, the sandbox and every other
# limit stay as the unit has them.
SYSTEMD_DIR = "/etc/systemd/system"
EVENTS_UNIT = "stratoscan-events.service"
EVENTS_NEEDS = ("StateDirectory=stratoscan-events", "StateDirectoryMode=0700", "LimitMEMLOCK=infinity", "MemorySwapMax=0")
EVENTS_DROPIN = "50-stratoscan-watch-alerts.conf"      # the installer takes it away again
EVENTS_PENDING = os.path.join(PRIVATE_DIR, "events-unit-pending")


def repair_events_unit():
    """At start: whether the events service was given what its unit lacks.

    Written once; then one reload and one restart. The mark is there from
    before the write until systemd has taken the restart, so a power cut in
    between is made good at the next start, and nothing here ever waits,
    repeats or stops the service. `try-restart` leaves one that is not running
    alone: it reads its unit when it does start."""
    unit = os.path.join(SYSTEMD_DIR, EVENTS_UNIT)
    try:
        with open(unit) as f:
            has = {line.split("=", 1)[0].strip() for line in f if "=" in line and not line.lstrip().startswith(("#", ";"))}
    except OSError:
        return False                    # not installed here
    lacks = [line for line in EVENTS_NEEDS if line.split("=", 1)[0] not in has]
    if not lacks:
        return False
    want = "# Written by setupd.py: the unit here is from before these.\n[Service]\n" + "\n".join(lacks) + "\n"
    path = os.path.join(SYSTEMD_DIR, EVENTS_UNIT + ".d", EVENTS_DROPIN)
    try:
        with open(path) as f:
            there = f.read() == want
    except (OSError, UnicodeDecodeError):
        there = False
    if there and not os.path.exists(EVENTS_PENDING):
        return False
    atomic_write(EVENTS_PENDING, "", mode=0o600)
    if not there:
        atomic_write(path, want, mode=0o644)
    run([SYSTEMCTL, "daemon-reload"], timeout=90, check=True)
    run([SYSTEMCTL, "--no-block", "try-restart", EVENTS_UNIT], timeout=30, check=True)
    os.unlink(EVENTS_PENDING)
    print("setupd: the events service's unit was from before watch alerts; it has what it needs now", flush=True)
    return True


def repair_in_background():
    """Beside the socket, never before it: this service is the way back onto
    the network."""
    try:
        repair_events_unit()
    except Exception as e:
        print(f"<4>setupd: the events service's unit could not be completed: {e or type(e).__name__}", flush=True)


def main():
    os.makedirs(RUN_DIR, mode=0o700, exist_ok=True)
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    try:
        take_private_files()
    except OSError as e:
        # Not a reason to stay down: this is the recovery path for the network.
        print(f"setupd: could not move its own files out of {STATE_DIR}: {e}", flush=True)
    share_state_dir()
    # A WiFi reset that this service or the power stopped half-way leaves
    # the radio off, and NetworkManager keeps it off across a reboot; its
    # mark says so, and the radio goes back on before anything else (#111,
    # 2026-12-04).
    ensure_wifi_radio()
    # The setup network's password is made here if there is none yet, before
    # the socket exists (2026-11-15), so hotspot_info, which no longer
    # writes without the state lock, has one to read from the first request
    # and never needs that lock on a new unit's first boot, when the
    # watchdog is about to ask for the network to be raised.
    with contextlib.suppress(Exception):
        hotspot_psk()
    # An erase cut short is finished before anything else can change the
    # radar: it has the change lock before there is a socket to ask on. A whole
    # one makes the setup code itself, at its end.
    mark = erase_mark()
    whole = isinstance(mark.get("erase"), int)
    if whole or "screen" in (mark.get("left") or []):
        began = threading.Event()
        threading.Thread(target=finish_erase, args=(began,), daemon=True).start()
        began.wait(10)
    code = None if whole else ensure_claim_code()
    if code:
        # Where the code is, never the code: the journal is readable by the
        # adm group and by the maintainer's journalctl (security review
        # 2026-11-03, SR-55). An owner with shell access on a headless or
        # screen-dead unit reads the file with sudo.
        print("setupd: device is UNCLAIMED; its setup code is in " + os.path.join(RUN_DIR, "claim-code"), flush=True)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(SOCK_PATH)
    srv = Server(SOCK_PATH, Handler)
    # 0660 + the web tier's group: the unprivileged HTTP process may talk to
    # us, nothing else on the box may.
    os.chmod(SOCK_PATH, 0o660)
    gid = resolve_gid()
    if gid:
        os.chown(SOCK_PATH, 0, gid)
        os.chown(os.path.join(RUN_DIR, "claim-code"), 0, gid) if os.path.exists(
            os.path.join(RUN_DIR, "claim-code")) else None
        with contextlib.suppress(Exception):
            os.chmod(RUN_DIR, 0o750)
            os.chown(RUN_DIR, 0, gid)
    threading.Thread(target=repair_in_background, daemon=True).start()
    srv.serve_forever()


if __name__ == "__main__":
    main()
