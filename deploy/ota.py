#!/usr/bin/env python3
"""Over-the-air updates: check, verify, apply, and roll back on its own.

The reason this is safe enough to put on a device in somebody else's house is
not the download. It is three things that happen around it:

  1. NOTHING IS TRUSTED WITHOUT A SIGNATURE. The manifest must carry an ssh
     signature from the key in /opt/stratoscan/allowed_signers, which the
     installer put there from the operator's settings (deploy/operator.conf)
     before the unit shipped. A unit with no key there takes no updates. GitHub is delivery, not trust: a
     compromised account could publish a release but could not sign one.

  2. THE SERIAL MUST INCREASE. An old release stays correctly signed forever,
     so without this a device could be walked backwards onto a version whose
     bugs are already fixed.

  3. A BAD UPDATE UNDOES ITSELF. After applying, the display has to paint a
     frame within PAINT_TIMEOUT_S or the previous files go back and the kiosk
     restarts again. The heartbeat that proves this already exists -- it is
     what the frozen-display watchdog uses -- so an update that blanks the
     screen is caught by the thing already watching the screen, with nobody
     in the room.

  4. A RELEASE REACHES UNITS IN RINGS (performance audit, 2026-10-09). The
     release carries a signed rollout policy saying how far it may go -- ring
     0 is your own test radar, 1 a few trusted radars, 2 early adopters, 3 everyone
     -- and a unit installs it only when its own ring (RING_FILE) is within
     that. The maintainer widens the policy after ring 0 has run it;
     pausing it stops the spread. A unit that already has it keeps it: there
     is no downgrade (point 2), a fix is the next release. Without a policy
     a release goes nowhere, so a hand-made one cannot reach every unit at
     once by accident.

Usage:  ota.py check         look for a newer release, verify it, stage nothing
        ota.py stage         download and verify into the staging directory
        ota.py apply         install what is staged, verify paint, roll back
        ota.py status        print what is installed and what is available
        --ignore-rollout     (check/stage/apply) take a release the rollout
                             policy holds back from this unit; for a hand on
                             the unit, never for the timer
"""
import fcntl
import filecmp
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

REPO = os.environ.get("STRATOSCAN_OTA_REPO", "mferris/StratoScan")
# Overridable so the whole path -- fetch, verify, stage, reject -- can be
# exercised against a local server in tests. The default is the real thing;
# nothing about the trust model depends on this being GitHub.
API_BASE = os.environ.get("STRATOSCAN_OTA_API", "https://api.github.com")
ALLOWED_SIGNERS = os.environ.get(
    "STRATOSCAN_ALLOWED_SIGNERS", "/opt/stratoscan/allowed_signers")
# Release signing moved to the 'stratoscan' names (2026-09-30): the
# signature's namespace, and the key's name in allowed_signers. Same key
# throughout. During the move a release carries a
# signature in each namespace: updaters from before it read only
# manifest.json.sig (the older namespace); this one prefers the new signature and
# falls back to the old. It also accepts the key under either name, because
# allowed_signers changes only when the installer runs -- never by an update,
# since an update must not be able to replace the key that vouches for it.
# Both are the same key, so neither fallback lowers the bar: a release is
# still accepted only if that private key signed it.
SIGNATURES = (                           # (release asset, namespace), preferred first
    ("manifest.stratoscan.sig", "stratoscan"),
    ("manifest.json.sig", "flightradar"),
)
SIGNER_IDS = ("stratoscan-release", "flightradar-release")
# The rollout policy (point 4 above) is signed by the same key in its own
# namespace, so a manifest can never pass as a policy or a policy as a
# manifest: ssh-keygen refuses a signature made for another purpose.
ROLLOUT_NAMESPACE = "stratoscan-rollout"
ROLLOUT_ASSETS = ("rollout.json", "rollout.json.sig")
RING_FILE = os.environ.get("STRATOSCAN_RING_FILE", "/etc/stratoscan/ring")
RINGS = (0, 1, 2, 3)
DEFAULT_RING = 3          # a unit nobody placed in a ring is the general public
IGNORE_ROLLOUT = False    # set by --ignore-rollout
STATE_DIR = os.environ.get("STRATOSCAN_OTA_STATE", "/var/lib/stratoscan-ota")
INSTALLED = os.path.join(STATE_DIR, "installed.json")
STATUS = os.path.join(STATE_DIR, "status.json")
STAGING = os.path.join(STATE_DIR, "staging")
ROLLBACK = os.path.join(STATE_DIR, "rollback")
LOCK = os.path.join(STATE_DIR, "ota.lock")
# The oldest release this build will ever install over itself (security
# review 2026-11-03). installed.json is the anti-rollback floor, and a fresh
# card, a flashed image or a rebuilt unit has none: its floor was 0, so any
# release ever signed counted as "newer", including ones with faults fixed
# since. A unit running this file is by construction running code from after
# release 2026.11.04.1 (serial 739), so nothing at or below that serial is an
# update for it, whatever installed.json says or fails to say. Raise it to a
# shipped release's serial when that release fixes something no unit should
# go back past; never above the newest release's serial, or every unit would
# refuse the next one (tests/test_ota.py checks it against the commit count).
FLOOR_SERIAL = 739
LIGHTDM_CONFS = ["/etc/lightdm/lightdm.conf"]


def detect_kiosk_user(confs=None):
    """The desktop user the kiosk runs as, without assuming a name.

    One user name was hard-coded here, which a unit built from the
    factory image (user "stratoscan") would not have -- every update would
    then have restarted a user that doesn't exist and waited for a paint that
    could never be reported. Order: explicit override, then the display
    manager's autologin user (that IS the kiosk session), then uid 1000.
    """
    override = os.environ.get("STRATOSCAN_KIOSK_USER")
    if override:
        return override
    paths = list(confs or LIGHTDM_CONFS)
    d = "/etc/lightdm/lightdm.conf.d"
    if confs is None and os.path.isdir(d):
        paths += sorted(os.path.join(d, n) for n in os.listdir(d) if n.endswith(".conf"))
    user = None
    for path in paths:
        try:
            with open(path) as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("autologin-user=") and line.split("=", 1)[1].strip():
                        user = line.split("=", 1)[1].strip()   # later files override earlier
        except OSError:
            continue
    if user:
        return user
    try:
        import pwd
        return pwd.getpwuid(1000).pw_name
    except (KeyError, ImportError):
        return "stratoscan"


def _default_heartbeat():
    """The kiosk user's runtime directory, resolved from their uid.

    Not /run/stratoscan: that belongs to setupd's RuntimeDirectory= and is
    recreated root-owned on every restart of the root helper.
    """
    try:
        import pwd
        uid = pwd.getpwnam(detect_kiosk_user()).pw_uid
        return f"/run/user/{uid}/stratoscan-painted"
    except (KeyError, ImportError):
        return "/tmp/stratoscan-painted"


HEARTBEAT = os.environ.get("STRATOSCAN_PAINT_STAMP", _default_heartbeat())

WEB_ROOT = os.environ.get("STRATOSCAN_WEB_ROOT", "/var/www/html")
OPT_ROOT = os.environ.get("STRATOSCAN_OPT_ROOT", "/opt/stratoscan")
KIOSK_UNIT = "stratoscan-kiosk.service"
KIOSK_USER = detect_kiosk_user()

HTTP_TIMEOUT_S = 30
FETCH_DEADLINE_S = 600          # one download, the 32 MB bundle on a slow line included
MAX_BUNDLE_BYTES = 32 * 1024 * 1024
PAINT_TIMEOUT_S = 90
RESTART_SETTLE_S = 8

# Where each file in the bundle is installed. A path not listed here is NOT
# written -- an update cannot invent a destination, drop a file into a systemd
# unit directory, or overwrite the allowed_signers that vouch for it.
DESTS = {
    "index.html": os.path.join(WEB_ROOT, "index.html"),
}
DEPLOY_ALLOWED = {
    "wake-listener.py", "sighting-store.py", "approach-store.py",
    "network-compare.py", "photo-proxy.py", "funnel-gateway.py",
    "setup-server.py", "setup-ui.html", "shm-guard.sh", "ota.py",
    # The screensaver's resume step (2026-10-16); swayidle runs it fresh each
    # time, so no restart is needed.
    "screen-resume.sh",
    "airports.json", "net-watchdog.py",
    # Every runway in the world, for /api/runways; core-feed.py looks at the
    # file itself, so no restart mapping (2026-12-29).
    "runways.tsv",
    # The flights on record between two airports, for the screen's "Search";
    # events.py opens the file at each search, so no restart mapping (#291).
    "flight-routes.tsv.gz",
    # Makes a unit's own TLS certificate once (run by its oneshot service).
    "tls-cert.sh",
    # Builds the on-device fallback map; run by setupd and net-watchdog.
    "offline-map.py",
    # Picks the 1090 and 978 radios by name before readsb and the 978 decoder
    # start (their units run it each time, so no restart mapping is needed).
    "radio-select.py",
    # Covers the screen with the StratoScan picture at login until the page
    # paints (run from the session's autostart, so no restart mapping).
    "boot-cover.py",
    # The control arc's dial, button and lamp (Retro with Dials, 5.1).
    "controls.py",
    # Opt-in health reports to the relay; run by net-watchdog.
    "heartbeat.py",
    # Weekly notable-aircraft list (plane-alert-db); run by net-watchdog.
    "notable-db.py",
    # Weekly list of hidden addresses (FAA LADD and PIA, from tar1090-db);
    # run by net-watchdog. It imports labels.py for the one flag parser.
    "aircraft-flags.py",
    # Spoken alerts; runs in its own Piper virtualenv (installer-only).
    "tts-service.py",
    # Opt-in FlightAware feeding; run by setupd.
    "feeding.py",
    # Unit events for paired phones; its own service (installer-only unit).
    "events.py",
    # Phone pairing; loaded fresh by setupd on each call, so no restart.
    "pairing.py",
    # The core feed (roadmap 1.8), and what it and events.py label aircraft
    # with. events.py imports labels.py, so the two must always ship together.
    "core-feed.py", "labels.py", "airlines.json",
    # The watch rules (#154), the radar's copy of docs/watch-rules.md, and the
    # seals of watch alerts (#158). events.py runs both once watch alerts are
    # on (#157), and does without them on a unit that has yet to get them.
    "watchrules.py", "watchbox.py",
    # ota-auto.sh decides whether an unattended update may proceed, running as
    # root on a timer on a device in someone else's house. Omitting it would
    # ship it in the bundle and then refuse to install it -- which is the same
    # trap setupd.py was in below, and worse here: the one file whose bugs
    # nobody can reach around is the one that installs the fixes.
    "ota-auto.sh",
    # Chromium, the kernel and Wi-Fi firmware at their tested versions (#73),
    # and the list of those versions; run by their own timer and at boot.
    "os-update.py", "os-packages.json",
    # setupd.py is the root helper, and leaving it out looked like caution but
    # bought nothing: ota.py is on this list and also runs as root, so anyone
    # who can sign a release can already run code as root. All excluding it
    # achieved was making a bug in the privileged helper unfixable on a unit
    # in someone else's house. The signature is the protection here, not the
    # file list.
    "setupd.py",
}
# Deliberately NOT installable, for reasons that are not symmetrical:
#
#   allowed_signers      the root of trust. An update must never be able to
#                        replace the key that vouches for it, or one bad
#                        release owns the device permanently, with no way back.
#   *.service, *.timer   systemd units need a daemon-reload and possibly an
#                        enable to take effect, and ota.py does neither -- so
#                        writing them would look like it worked and change
#                        nothing until the next reboot. Better to refuse than
#                        to half-apply.
#
# This list is itself shippable: ota.py can update ota.py, so widening it later
# is a normal release, not a one-way door.

# Static web assets -- audio for the sound themes, so far -- get a narrower
# rule than DEPLOY_ALLOWED's per-file list, because they are a different kind
# of thing: browser-sandboxed content with no more privilege than index.html
# already has, not code a service runs as root. Matched by extension rather
# than by name, so adding a fifth sound later is dropping a file in sounds/,
# not also a change here -- the DEPLOY_ALLOWED list is deliberately the
# opposite of this because each entry there IS a decision to make.
#
# WIDENING THIS RULE HAS A ONE-RELEASE LAG, and it is worth understanding once
# rather than re-diagnosing it from a symptom. apply() is a single process
# invocation of the ota.py ALREADY ON DISK -- the copy from the PREVIOUS
# install. If a release both widens dest_for() (or DEPLOY_ALLOWED) AND ships
# files that need the wider rule to be installed, this run's dest_for() is
# still the OLD one: it does not know the new rule exists, silently skips
# those files (dest_for returning None is not an error, just a `continue`),
# and only THEN writes the new ota.py to disk -- too late to change what this
# run decided, because Python already has the old module loaded.
#
# This happened for real the day sounds/ shipped: staged 55 files, wrote 15,
# no error anywhere, state=ok. The four .ogg files were downloaded and hash-
# verified correctly; they were just invisible to the dest_for() that was
# still running. The fix was not a bug fix -- it was a second release, which
# ran with the now-current ota.py and installed them. A release that
# introduces a new install rule and a file that needs it should assume that
# file arrives one release later, or plan to cut a trivial follow-up.
SOUNDS_EXT_ALLOWED = {".ogg", ".mp3", ".wav"}

# The page's vendored libraries (MapLibre GL JS and its stylesheet), the same
# kind of thing as sounds/: browser-sandboxed, served from the web root, no
# privilege of their own. Before 2026-10-13 nothing installed them: a release
# carried index.html, deploy/ and sounds/ only, so a radar kept the copy its
# installer put there for good, through any security advisory (#74). Only
# files directly in vendor/, and only these types; vendor/VERSIONS.json says
# what each is, and scripts/check-vendor.py checks them against GitHub's
# advisory database before a release.
# .mjs since MapLibre 6, which ships only as ES modules (#74); this rule
# goes out a release before the files that need it (the lag above).
VENDOR_EXT_ALLOWED = {".js", ".mjs", ".css"}


class Fail(Exception):
    pass


NO_KEY = "this radar has no release key, so it takes no updates"


def trusts_a_key():
    """Whether allowed_signers names any key. A radar installed without the
    operator's settings has none, and there is then nothing to ask GitHub:
    every release would be refused, and the screens would show a failed check
    for good. A file that is there but damaged still goes to ssh-keygen, whose
    refusal says what is wrong with it."""
    try:
        with open(ALLOWED_SIGNERS, "rb") as f:
            return any(l.strip() and not l.strip().startswith(b"#") for l in f)
    except FileNotFoundError:
        return False


def log(msg):
    print(f"ota: {msg}", flush=True)


def dest_for(name):
    """Install path for a bundle member, or None if it must not be written."""
    if name in DESTS:
        return DESTS[name]
    if name.startswith("deploy/"):
        base = name[len("deploy/"):]
        if base in DEPLOY_ALLOWED:
            return os.path.join(OPT_ROOT, base)
    if name.startswith("vendor/"):
        rest = name[len("vendor/"):]
        if not rest or "/" in rest or rest.startswith(".") \
                or os.path.splitext(rest)[1].lower() not in VENDOR_EXT_ALLOWED:
            return None
        return os.path.join(WEB_ROOT, "vendor", rest)
    if name.startswith("sounds/"):
        if os.path.splitext(name)[1].lower() not in SOUNDS_EXT_ALLOWED:
            return None
        # name cannot legitimately contain ".." -- it comes from walking real
        # files when the release was built -- and the tar extraction guard
        # above already refuses any member that does. This is the same
        # "two independent refusals" belt-and-braces as that guard, priced at
        # one join and one prefix check.
        dest = os.path.normpath(os.path.join(WEB_ROOT, name))
        if dest == WEB_ROOT or dest.startswith(WEB_ROOT + os.sep):
            return dest
        return None
    return None


def write_status(**kw):
    os.makedirs(STATE_DIR, exist_ok=True)
    kw["at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    # Stamped here rather than at each call site. There are eight of them and
    # "what is this device running" has to be answerable in every state --
    # including error and rolled_back, which are exactly when someone asks.
    # setdefault, so a caller that knows better still wins.
    kw.setdefault("installed_version", installed_version())
    kw.setdefault("installed_serial", installed_serial())
    tmp = STATUS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(kw, f, indent=1)
    os.replace(tmp, STATUS)


def installed_serial():
    try:
        with open(INSTALLED) as f:
            return int(json.load(f).get("serial", 0))
    except (OSError, ValueError, TypeError):
        return 0


def floor_serial():
    """The serial a release must be above to be installed.

    installed.json when the unit has one and it is higher, otherwise the
    floor built into this file. The test override can only be read from the
    environment, like the trust root's path above it.
    """
    try:
        built_in = int(os.environ.get("STRATOSCAN_OTA_FLOOR", FLOOR_SERIAL))
    except ValueError:
        built_in = FLOOR_SERIAL
    return max(installed_serial(), built_in)


def take_lock():
    """One update at a time (security review 2026-11-03).

    The nightly update and one started from the settings screen could
    overlap. The second run then saved the first run's half-checked files as
    "the previous version", so a failed paint check rolled back to the build
    it had just rejected. The lock is held until this process exits, which
    covers staging, the apply, the paint check and any rollback. Returns the
    open file, or None when another run holds it.
    """
    fd = os.open(LOCK, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    f = os.fdopen(fd, "r+")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def installed_version():
    """The version string this device is actually running.

    Recorded at install time and, until now, never reported: status carried
    installed_serial, an integer nobody can read off a screen and say out
    loud. "What version are you on" is the first question of any support call
    about a unit in someone else's house, and the answer has to be on the
    device's own settings screen, not in a file only ssh can reach.
    """
    try:
        with open(INSTALLED) as f:
            return str(json.load(f).get("version") or "")
    except (OSError, ValueError, TypeError):
        return ""


def fetch(url, limit=MAX_BUNDLE_BYTES, deadline_s=FETCH_DEADLINE_S):
    """At most limit bytes from url. HTTP_TIMEOUT_S limits each wait on the
    socket; deadline_s the whole download, which a server sending a trickle
    could otherwise stretch with no end (#86, 2026-10-26)."""
    req = urllib.request.Request(url, headers={"User-Agent": "StratoScan-OTA"})
    end = time.monotonic() + deadline_s
    data = bytearray()
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_S) as r:
        while len(data) <= limit:
            if time.monotonic() > end:
                raise Fail(f"{url} took longer than {deadline_s} s")
            chunk = r.read1(min(1 << 16, limit + 1 - len(data)))
            if not chunk:
                break
            data += chunk
    if len(data) > limit:
        raise Fail(f"{url} larger than {limit} bytes")
    return bytes(data)


def latest_release():
    data = json.loads(fetch(
        f"{API_BASE}/repos/{REPO}/releases/latest", 1 << 20))
    assets = {a["name"]: a["browser_download_url"] for a in data.get("assets", [])}
    if "manifest.json" not in assets:
        raise Fail(f"release {data.get('tag_name')} has no manifest.json")
    if not any(name in assets for name, _ in SIGNATURES):
        raise Fail(f"release {data.get('tag_name')} has no signature")
    return data.get("tag_name", "?"), assets


def verify_manifest(raw_manifest, raw_sig, namespace):
    """ssh-keygen -Y verify, or refuse. Nothing downstream runs without this."""
    errors = []
    with tempfile.TemporaryDirectory() as td:
        sig = os.path.join(td, "m.sig")
        with open(sig, "wb") as f:
            f.write(raw_sig)
        for signer in SIGNER_IDS:
            p = subprocess.run(
                ["ssh-keygen", "-Y", "verify", "-f", ALLOWED_SIGNERS,
                 "-I", signer, "-n", namespace, "-s", sig],
                input=raw_manifest, capture_output=True, timeout=30)
            if p.returncode == 0:
                return json.loads(raw_manifest.decode("utf-8"))
            errors.append((p.stderr or b"").decode("utf-8", "replace").strip())
    raise Fail("signature rejected: " + " | ".join(e for e in errors if e))


def verified_manifest(assets):
    """The release's manifest, verified by the first signature that checks
    out, in SIGNATURES order. Refuses if none does."""
    raw = fetch(assets["manifest.json"], 1 << 20)
    errors = []
    for name, namespace in SIGNATURES:
        if name not in assets:
            continue
        try:
            return verify_manifest(raw, fetch(assets[name], 1 << 16), namespace)
        except Fail as e:
            errors.append(f"{name}: {e}")
    raise Fail("; ".join(errors) or "no signature")


def unit_ring():
    """Which rollout ring this unit is in: the integer in RING_FILE, or
    DEFAULT_RING when there is no file or it does not hold one."""
    try:
        with open(RING_FILE) as f:
            ring = int(f.read().strip())
    except (OSError, ValueError):
        return DEFAULT_RING
    return ring if ring in RINGS else DEFAULT_RING


def rollout_policy(assets):
    """The release's signed rollout policy, or None when it carries none.

    A policy that is there but does not verify is a refusal (Fail), not
    "none": a release whose policy has been tampered with is not one to
    install on any reading of it.
    """
    if not all(name in assets for name in ROLLOUT_ASSETS):
        return None
    raw = fetch(assets["rollout.json"], 1 << 16)
    policy = verify_manifest(raw, fetch(assets["rollout.json.sig"], 1 << 16),
                             ROLLOUT_NAMESPACE)
    if not isinstance(policy, dict) or policy.get("kind") != "rollout":
        raise Fail("rollout.json is not a rollout policy")
    return policy


def rollout_decision(policy, serial, ring):
    """Whether a unit in `ring` may take the release with `serial`.

    Returns (allowed, reason): the reason, when held, is for the status file
    and the settings screen. Everything unexpected holds: no policy, one for
    another release, a pause, a ring this unit is outside.
    """
    if policy is None:
        return False, "the release has no rollout policy"
    try:
        for_serial, up_to = int(policy["serial"]), int(policy["ring"])
    except (KeyError, TypeError, ValueError):
        return False, "the rollout policy is malformed"
    if for_serial != serial:
        return False, f"the rollout policy is for serial {for_serial}, not {serial}"
    if policy.get("paused"):
        return False, "the rollout is paused"
    if ring > up_to:
        return False, f"the rollout is at ring {up_to}; this unit is in ring {ring}"
    return True, None


def check():
    tag, assets = latest_release()
    manifest = verified_manifest(assets)
    have, want = installed_serial(), int(manifest["serial"])
    floor = floor_serial()
    newer = want > floor
    ring = unit_ring()
    rollout = {"unit_ring": ring}
    allowed, held = True, None
    if newer:
        # Only a newer release is ever gated, so a unit that is up to date
        # makes one request fewer and the policy's state is reported only
        # when it decides something.
        policy = rollout_policy(assets)
        if policy is not None:
            rollout["ring"] = policy.get("ring")
            rollout["paused"] = bool(policy.get("paused"))
        allowed, held = rollout_decision(policy, want, ring)
        if held and IGNORE_ROLLOUT:
            log(f"rollout policy set aside on request ({held})")
            allowed, held = True, None
        rollout["held"] = held
    write_status(state="checked", tag=tag, version=manifest["version"],
                 serial=want, installed_serial=have,
                 update_available=newer and allowed, rollout=rollout)
    # ota-auto.sh acts on the words "update available"; a held release must
    # not say them, or every unit would wake its screen for nothing. The
    # rings go in the line too: the journal is where "why did this unit take
    # it" gets asked, long after status.json has moved on.
    if newer and allowed:
        outcome = "update available"
        if "ring" in rollout:
            outcome += f" (rollout at ring {rollout['ring']}, this unit in ring {ring})"
    elif newer:
        outcome = f"held: {held}"
    elif want > have:
        # Only a unit with no record of its own (a fresh card, a rebuild)
        # gets here: the release is older than the code it was built from.
        outcome = f"not an update: this build takes nothing at or below serial {floor}"
    else:
        outcome = "up to date"
    log(f"{tag} serial {want}, installed {have} -> {outcome}")
    return manifest, assets, newer and allowed


def stage():
    manifest, assets, newer = check()
    if not newer:
        return None
    name = manifest["bundle"]["name"]
    if name not in assets:
        raise Fail(f"manifest names {name} but the release has no such asset")
    blob = fetch(assets[name])
    got = hashlib.sha256(blob).hexdigest()
    if got != manifest["bundle"]["sha256"]:
        raise Fail("bundle hash does not match the signed manifest")

    shutil.rmtree(STAGING, ignore_errors=True)
    os.makedirs(STAGING, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False) as tf:
        tf.write(blob)
        arc = tf.name
    try:
        with tarfile.open(arc) as t:
            for m in t.getmembers():
                # Path traversal: a member named ../../etc/passwd would escape
                # the staging directory on extract.
                if m.name.startswith("/") or ".." in m.name.split("/"):
                    raise Fail(f"unsafe path in bundle: {m.name}")
                if not (m.isfile() or m.isdir()):
                    raise Fail(f"bundle contains a non-regular file: {m.name}")
            # Python's "data" filter rejects absolute paths, traversal,
            # links and special files on its own. The explicit checks above
            # stay -- this runs as root, and two independent refusals are
            # worth more than one -- but the filter also silences a
            # DeprecationWarning that becomes the default in 3.14. Passed
            # conditionally because it does not exist before 3.12.
            try:
                t.extractall(STAGING, filter="data")
            except TypeError:
                t.extractall(STAGING)
    finally:
        os.unlink(arc)

    # Every file, against the signed manifest. The bundle hash proved the
    # archive; this proves what came out of it.
    for name, entry in manifest["files"].items():
        # Accept both shapes: early manifests carried a bare hash string,
        # current ones carry {"sha256": ..., "exec": ...}.
        want_hash = entry["sha256"] if isinstance(entry, dict) else entry
        path = os.path.join(STAGING, name)
        if not os.path.isfile(path):
            raise Fail(f"manifest lists {name}, bundle does not contain it")
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != want_hash:
            raise Fail(f"{name} does not match the signed manifest")

    with open(os.path.join(STAGING, ".manifest.json"), "w") as f:
        json.dump(manifest, f)
    write_status(state="staged", version=manifest["version"],
                 serial=manifest["serial"])
    log(f"staged {manifest['version']} ({len(manifest['files'])} files verified)")
    return manifest


WAKE_URL = os.environ.get("STRATOSCAN_WAKE_URL", "http://127.0.0.1/wake?why=update")
WAKE_WAIT_S = 60


def wake_display():
    """Light the panel and wait until the page has painted on it.

    The paint check below needs a lit panel: a dark one paints nothing, and
    a perfectly good update is rolled back. Once the screensaver really did
    blank the panel (2026-10-10, after alert wakes stopped buying it twenty
    minutes each), an update started from the setup page or by hand found it
    dark and was undone. ota-auto.sh always woke it first; now every apply
    does. A wake that is not an alert gets the full idle time. Best effort:
    the paint check still decides."""
    before = paint_stamp()
    try:
        req = urllib.request.Request(WAKE_URL, data=b"", method="POST")
        urllib.request.urlopen(req, timeout=10).close()
    except Exception as e:
        log(f"could not ask for the panel to wake ({type(e).__name__})")
        return False
    deadline = time.time() + WAKE_WAIT_S
    while time.time() < deadline:
        if paint_stamp() > before:
            return True
        time.sleep(2)
    log("the panel was woken but the page has not painted yet; going ahead")
    return False


def paint_stamp():
    try:
        return os.stat(HEARTBEAT).st_mtime
    except OSError:
        return 0.0


# systemd-run's --on-active timers default to AccuracySec=1min, so "in 2
# seconds" meant anywhere up to a minute: measured on a Pi 5, restarts asked for
# at 13:09:17 ran at 13:09:38. Service restarts landed after this process had
# already reported success -- and, worse, see kiosk_started_at().
TIMER_ACCURACY = "--timer-property=AccuracySec=100ms"


def kiosk_started_at():
    """Monotonic start time of the kiosk unit, or None if it can't be read."""
    try:
        out = subprocess.run(
            ["/usr/bin/systemctl", "--user", "-M", f"{KIOSK_USER}@", "show",
             "-p", "ActiveEnterTimestampMonotonic", "--value", KIOSK_UNIT],
            capture_output=True, text=True, timeout=15).stdout.strip()
        return int(out) if out.isdigit() and int(out) > 0 else None
    except Exception:
        return None


def restart_kiosk():
    # Out of this process's control group, so a restart cannot kill the updater
    # mid-way and leave the device half-written with nothing watching it.
    subprocess.run(
        ["systemd-run", "--quiet", "--collect",
         "--unit", f"stratoscan-ota-restart-{os.getpid()}",
         "--on-active=2s", TIMER_ACCURACY,
         "/usr/bin/systemctl", "--user", "-M", f"{KIOSK_USER}@",
         "restart", KIOSK_UNIT],
        check=False, timeout=30)


# Long-running services load their code once at start, so writing a new file
# changes nothing until the service restarts -- and this used to restart only
# the kiosk. Found the hard way: a security fix to funnel-gateway.py was
# "installed" and reported OK while the old, leaking gateway kept running for
# hours. Timer-driven oneshots (shm-guard.sh, ota-auto.sh) and this file
# itself pick up a new version on their next run and need nothing here.
SERVICE_FOR = {
    # Long-running since 2026-10-08 (it was a timer-driven oneshot before).
    "net-watchdog.py":    ("system", "stratoscan-netwatchdog.service"),
    "sighting-store.py":  ("system", "stratoscan-sighting-store.service"),
    "approach-store.py":  ("system", "stratoscan-approach-store.service"),
    "network-compare.py": ("system", "stratoscan-network.service"),
    "photo-proxy.py":     ("system", "stratoscan-photo-proxy.service"),
    "funnel-gateway.py":  ("system", "stratoscan-funnel-gateway.service"),
    "setup-server.py":    ("system", "stratoscan-setup.service"),
    "setup-ui.html":      ("system", "stratoscan-setup.service"),
    "setupd.py":          ("system", "stratoscan-setupd.service"),
    "wake-listener.py":   ("user",   "stratoscan-wake.service"),
    "controls.py":        ("system", "stratoscan-controls.service"),
    "tts-service.py":     ("system", "stratoscan-tts.service"),
    "events.py":          ("system", "stratoscan-events.service"),
    "core-feed.py":       ("system", "stratoscan-core.service"),
    "airlines.json":      ("system", "stratoscan-core.service"),
    # Shared: both services import it at start, so both restart.
    "labels.py":          [("system", "stratoscan-core.service"),
                           ("system", "stratoscan-events.service")],
    # The relay's address is in it, and these import it at start (setupd and
    # net-watchdog load it afresh each time).
    "heartbeat.py":       [("system", "stratoscan-core.service"),
                           ("system", "stratoscan-events.service"),
                           ("system", "stratoscan-network.service")],
    # Loaded by the events service when watch alerts are on (#157).
    "watchrules.py":      ("system", "stratoscan-events.service"),
    "watchbox.py":        ("system", "stratoscan-events.service"),
}
# Where the installer puts system units. An update can deliver a program
# before the installer has put its service on that unit; restarting a unit
# that does not exist only fails the restart command it shares with the
# others, so it is left out and logged instead.
SYSTEM_UNIT_DIR = os.environ.get("STRATOSCAN_SYSTEM_UNIT_DIR", "/etc/systemd/system")


def services_to_restart(dests):
    """The (scope, unit) pairs whose code is among `dests`, deduplicated."""
    units = []
    for dest in dests:
        if os.path.dirname(dest) != OPT_ROOT:
            continue
        entry = SERVICE_FOR.get(os.path.basename(dest))
        for pair in (entry if isinstance(entry, list) else [entry] if entry else []):
            if pair not in units:
                units.append(pair)
    return units


def restart_services(units):
    """Restart services from a transient unit, like restart_kiosk.

    Never inline: this process may be verifying the update, and a restart must
    not be able to take it down with it. ota.py always runs in its own unit
    (setupd starts it via systemd-run; ota-auto has its own service), so even
    restarting setupd here cannot reach it.
    """
    missing = [u for scope, u in units
               if scope == "system" and not os.path.exists(os.path.join(SYSTEM_UNIT_DIR, u))]
    if missing:
        log("not installed yet, not restarting: " + ", ".join(missing))
    units = [(scope, u) for scope, u in units if (scope, u) not in [("system", m) for m in missing]]
    system = [u for scope, u in units if scope == "system"]
    user = [u for scope, u in units if scope == "user"]
    if system:
        subprocess.run(
            ["systemd-run", "--quiet", "--collect",
             "--unit", f"stratoscan-ota-services-{os.getpid()}",
             "--on-active=1s", TIMER_ACCURACY, "/usr/bin/systemctl", "restart", *system],
            check=False, timeout=30)
    if user:
        subprocess.run(
            ["systemd-run", "--quiet", "--collect",
             "--unit", f"stratoscan-ota-userservices-{os.getpid()}",
             "--on-active=1s", TIMER_ACCURACY, "/usr/bin/systemctl", "--user", "-M",
             f"{KIOSK_USER}@", "restart", *user],
            check=False, timeout=30)
    if units:
        log("restarting " + ", ".join(u for _, u in units))


def wait_for_new_paint(kiosk_was, timeout_s=PAINT_TIMEOUT_S):
    """True once the kiosk has restarted (its start time moved off
    `kiosk_was`) and the restarted page has painted a frame.

    Only a frame painted by the NEW page proves anything. The old page keeps
    heartbeating every 20 s until the restart actually lands, and comparing
    against the pre-install stamp accepted one of those: .14 was reported
    "installed and painting" before the kiosk had even restarted, so a build
    that could not paint would have been approved by the page it replaced.
    So wait for the kiosk unit's start time to move, and only count
    heartbeats after that. Shared with os-update.py, which proves a new
    Chromium the same way (#73).
    """
    restarted = False
    settle_until = time.time() + RESTART_SETTLE_S + 60
    while time.time() < settle_until:
        now_started = kiosk_started_at()
        if kiosk_was is None or now_started is None:
            time.sleep(RESTART_SETTLE_S)      # can't observe it; allow for the delay
            restarted = True
            break
        if now_started != kiosk_was:
            restarted = True
            break
        time.sleep(1)
    if not restarted:
        # The old page would keep "passing" the paint check; a new build that
        # was never shown has not been verified, so it does not stay.
        log("the kiosk did not restart after the update")
        return False
    baseline = time.time()
    deadline = baseline + RESTART_SETTLE_S + timeout_s
    while time.time() < deadline:
        if paint_stamp() > baseline:
            return True
        time.sleep(2)
    return False


def apply():
    manifest_path = os.path.join(STAGING, ".manifest.json")
    if not os.path.isfile(manifest_path):
        raise Fail("nothing staged")
    with open(manifest_path) as f:
        manifest = json.load(f)
    if int(manifest["serial"]) <= floor_serial():
        raise Fail("staged release is not newer than what is installed")

    plan = []
    for name, entry in manifest["files"].items():
        dest = dest_for(name)
        if dest is None:
            continue
        want_exec = bool(entry.get("exec")) if isinstance(entry, dict) else None
        plan.append((os.path.join(STAGING, name), dest, want_exec))
    if not plan:
        raise Fail("staged release installs nothing")

    shutil.rmtree(ROLLBACK, ignore_errors=True)
    os.makedirs(ROLLBACK, exist_ok=True)
    saved = []
    for _, dest, _ in plan:
        if os.path.exists(dest):
            keep = os.path.join(ROLLBACK, dest.lstrip("/").replace("/", "_"))
            shutil.copy2(dest, keep)
            saved.append((keep, dest))
    with open(os.path.join(ROLLBACK, "prev.json"), "w") as f:
        json.dump({"serial": installed_serial(), "files": saved}, f)

    wake_display()
    before = paint_stamp()
    if before == 0.0:
        # No stamp at all means the paint check cannot answer, and a check that
        # cannot answer would roll back every update including the good ones.
        # That is exactly what happened once: the stamp lived in a directory
        # another service owned, systemd recreated it root-owned, and a
        # perfectly good release was undone because nothing could write the
        # file. Refuse to start rather than install something that is
        # guaranteed to be reverted.
        raise Fail(f"no paint heartbeat at {HEARTBEAT} -- the display check "
                   f"cannot run, so an update would be rolled back whatever "
                   f"happened. Is stratoscan-wake.service running?")
    # Every allowlisted file is rewritten on every release, so "in the plan"
    # is not "changed" -- compare contents, or every update would bounce every
    # service, the setup page and remote access included.
    changed = [dest for src, dest, _ in plan
               if not os.path.exists(dest) or not filecmp.cmp(src, dest, shallow=False)]
    for src, dest, want_exec in plan:
        # Every existing DEST directory (WEB_ROOT, OPT_ROOT) is already there
        # on a device that has run any prior release. This only matters for a
        # NEW subdirectory shipping for the first time -- sounds/kitten/ did
        # not exist before this file was added -- and copy2 does not create
        # parents, it raises FileNotFoundError.
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".ota-tmp"
        shutil.copy2(src, tmp)
        # The signed manifest decides whether this is a program. Falling back
        # to whatever mode survived the tar is how a 755 script became 644.
        if want_exec is None:
            want_exec = os.access(dest, os.X_OK) if os.path.exists(dest) else False
        os.chmod(tmp, 0o755 if want_exec else 0o644)
        os.replace(tmp, dest)
    log(f"wrote {len(plan)} files, restarting to verify")
    write_status(state="applying", version=manifest["version"],
                 serial=manifest["serial"])
    services = services_to_restart(changed)
    kiosk_was = kiosk_started_at()
    restart_services(services)
    restart_kiosk()

    if wait_for_new_paint(kiosk_was):
        with open(INSTALLED, "w") as f:
            json.dump({"serial": int(manifest["serial"]),
                       "version": manifest["version"]}, f)
        write_status(state="ok", version=manifest["version"],
                     serial=manifest["serial"])
        log(f"{manifest['version']} installed and painting")
        return True

    log("no frame painted after the update -- rolling back")
    for keep, dest in saved:
        shutil.copy2(keep, dest)
    # The services restarted onto the new code must go back to the old too,
    # or a rollback would leave them running the build it just rejected.
    restart_services(services)
    restart_kiosk()
    write_status(state="rolled_back", version=manifest["version"],
                 serial=manifest["serial"],
                 message="the display did not paint after the update")
    return False


def main():
    global IGNORE_ROLLOUT
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = [a for a in sys.argv[1:] if a.startswith("--")]
    cmd = args[0] if args else "status"
    for flag in flags:
        if flag == "--ignore-rollout":
            IGNORE_ROLLOUT = True
        else:
            log(f"unknown option {flag}")
            return 2
    os.makedirs(STATE_DIR, exist_ok=True)
    try:
        if cmd == "status":
            try:
                with open(STATUS) as f:
                    print(f.read())
            except OSError:
                print(json.dumps({"state": "unknown",
                                  "installed_version": installed_version(),
                                  "installed_serial": installed_serial()}))
            return 0
        # Held until exit. Nothing is written to status.json when another run
        # has it: that file is the running update's to report in.
        lock = take_lock()
        if lock is None:
            log("another update is already running; this one did nothing")
            return 0 if cmd == "check" else 1
        if cmd in ("check", "stage", "apply") and not trusts_a_key():
            log(("" if cmd == "check" else "REFUSED: ") + NO_KEY)
            write_status(state="no_key", message=NO_KEY)
            return 0 if cmd == "check" else 1
        if cmd == "check":
            check(); return 0
        if cmd == "stage":
            stage(); return 0
        if cmd == "apply":
            if stage() is None:
                log("nothing to install"); return 0   # check() said why
            return 0 if apply() else 1
        log(f"unknown command {cmd}")
        return 2
    except Fail as e:
        log(f"REFUSED: {e}")
        write_status(state="error", message=str(e))
        return 1
    except Exception as e:
        log(f"failed: {type(e).__name__}: {e}")
        write_status(state="error", message=f"{type(e).__name__}: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
