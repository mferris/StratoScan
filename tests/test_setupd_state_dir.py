#!/usr/bin/env python3
"""The root helper and the web tier's directory (security review 2026-10-26).

setupd.py runs as root. /var/lib/stratoscan-setup belongs to the web tier,
which can put anything at any name in it, and systemd hands everything in it
to the web tier's user whenever that starts. So root keeps its own files in
a directory of its own, and in the shared one it never writes through a
name, never reads through a link, never changes a file's owner or mode by
name, and checks what it reads back. Its files in the old place it carries
over once, on the first start, and a saved readsb original it restores
holds readsb's own options and nothing else.

These run setupd's own code against a temporary directory laid out as the
web tier could leave it. (They run as an ordinary user; the links point at
files of that user's, standing in for root's.)

Run: python3 tests/test_setupd_state_dir.py
"""
import importlib.util
import json
import os
import pathlib
import stat
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


spec = importlib.util.spec_from_file_location("setupd", ROOT / "deploy" / "setupd.py")
d = importlib.util.module_from_spec(spec)
spec.loader.exec_module(d)

# ---- where root keeps what -------------------------------------------------------
private = getattr(d, "PRIVATE_DIR", None)
check(private is not None and not private.startswith(d.STATE_DIR + "/") and private != d.STATE_DIR,
      "root's own files have a directory of their own, not the web tier's")
for name in ("READSB_ORIG", "READSB_BACKUP", "HOTSPOT_PSK"):
    path = getattr(d, name, "")
    check(bool(private) and path.startswith(private + "/"), "%s is in it (%s)" % (name, path or "missing"))
check(d.LOCK.startswith(d.RUN_DIR + "/"), "the change lock is under %s, which only root can write" % d.RUN_DIR)
check(d.PENDING.startswith(d.STATE_DIR + "/"), "pending.json stays where net-watchdog looks for it")

tmp = pathlib.Path(tempfile.mkdtemp())
state, priv, run, elsewhere = tmp / "state", tmp / "private", tmp / "run", tmp / "elsewhere"
for p in (state, priv, run, elsewhere):
    p.mkdir()
d.STATE_DIR, d.RUN_DIR = str(state), str(run)
d.PRIVATE_DIR = str(priv)
d.ERASE_MARK = str(priv / "erase-pending.json")
d.start_screen = lambda: None
d.PENDING = str(state / "pending.json")
d.LOCK = str(run / "setupd.lock")
d.READSB_ORIG = str(priv / "readsb.default.orig")
d.READSB_BACKUP = str(priv / "readsb.fr-backup")
d.HOTSPOT_PSK = str(priv / "hotspot-psk")


def victim(name, body="root's own file\n"):
    """A file outside the directory, standing in for one of root's."""
    p = elsewhere / name
    p.write_text(body)
    p.chmod(0o600)
    return p


def untouched(p, body="root's own file\n"):
    return p.read_text() == body and stat.S_IMODE(p.stat().st_mode) == 0o600


# ---- writing: never through a name the web tier chose -----------------------------
v = victim("written")
(state / ".pending.json.tmp").symlink_to(v)        # the old fixed temporary name
d.write_pending({"kind": "wifi", "ssid": "HomeNet", "knownGoodUuid": None})
check(untouched(v), "writing pending.json never writes through a link at a temporary name")
check(json.loads((state / "pending.json").read_text()).get("ssid") == "HomeNet"
      and not (state / "pending.json").is_symlink(), "and pending.json is written, as a file of its own")
check(not [n for n in os.listdir(state) if n.startswith(".pending.json.") and n != ".pending.json.tmp"],
      "leaving no temporary file behind")
# 0640 since 2026-11-15 (it was 0660): a file of root's that the web tier's
# group can write is one it can rename and set the time on, which is how the
# watchdog's old reboot marker could be forged. Nothing in the web tier
# writes or opens this file; it asks setupd's "pending" verb.
check(stat.S_IMODE((state / "pending.json").stat().st_mode) == 0o640,
      "pending.json is 0640: the web tier's group cannot write it")
check(d.read_pending() is not None and d.read_pending()["ssid"] == "HomeNet", "and setupd still reads it back")
server = (ROOT / "deploy" / "setup-server.py").read_text()
check("pending.json" not in server and 'call_setupd("pending")' in server,
      "the web tier never opens pending.json itself; it asks setupd")

# ---- the lock ----------------------------------------------------------------------
v = victim("locked")
d.LOCK = str(state / "lock")                        # where it was, with a link in its place
os.symlink(v, d.LOCK)
try:
    with d.state_lock():
        pass
except d.Err:
    pass
check(untouched(v), "taking the change lock never opens a link for writing (it used to empty its target)")
d.LOCK = str(run / "setupd.lock")
try:
    with d.state_lock():
        took = True
except d.Err:
    took = False
check(took and os.path.isfile(d.LOCK), "and in its own place the lock is taken as before")

# ---- reading pending.json back -----------------------------------------------------
good = {"kind": "wifi", "ssid": "HomeNet", "candidate": "fr-candidate",
        "knownGoodUuid": "6f1b9c2e-3a4d-4e5f-8a9b-0c1d2e3f4a5b"}
(state / "pending.json").unlink()
v = victim("pending-elsewhere", json.dumps(good))
(state / "pending.json").symlink_to(v)
check(d.read_pending() is None, "pending.json is not read through a link")
(state / "pending.json").unlink()
(state / "pending.json").write_text(json.dumps(good))
check(d.read_pending() == good, "a pending change root wrote reads back as written")
(state / "pending.json").write_text(json.dumps(dict(good, knownGoodUuid="--help")))
got = d.read_pending()
check(got is not None and got["knownGoodUuid"] is None,
      "a network id that is not a UUID never reaches nmcli; the change is still pending")
(state / "pending.json").write_text(json.dumps(dict(good, ssid="-x")))
check(d.read_pending() is None, "a network name setupd would never have written is no pending change")

# ---- the ownership pass at start --------------------------------------------------
d.resolve_gid = lambda: os.getgid()
v1, v2 = victim("shared-1"), victim("shared-2")
(state / "setup.json").symlink_to(v1)
(state / "anything").symlink_to(v2)
d.share_state_dir()
check(untouched(v1) and untouched(v2),
      "sharing the directory changes no file through a link (setup.json or any other name)")
(state / "setup.json").unlink()
(state / "setup.json").write_text('{"claimed": true}')
(state / "setup.json").chmod(0o600)
own = state / "kept-private"
own.write_text("x")
own.chmod(0o600)
d.share_state_dir()
check(stat.S_IMODE((state / "setup.json").stat().st_mode) == 0o660, "setup.json itself is shared with the web tier")
check(stat.S_IMODE(own.stat().st_mode) == 0o600, "and nothing else in there is opened up")

# ---- root's files leave the shared directory --------------------------------------
take = getattr(d, "take_private_files", None)
check(take is not None, "setupd carries its own files out of the shared directory at start")
ORIG = 'RECEIVER_OPTIONS="--device 0 --gain -10"\nDECODER_OPTIONS="--max-range 450 --write-json-every 1"\n'
# What setupd may restore into /etc/default/readsb: readsb's own four option
# variables, and nothing else (2026-10-26). The file is readsb.service's
# EnvironmentFile, and that unit runs radio-select.py as root first.
STOCK = ('# readsb configuration\n\n'
         'RECEIVER_OPTIONS="--device 0 --device-type rtlsdr --gain auto --ppm 0"\n'
         'DECODER_OPTIONS="--max-range 450 --write-json-every 1"\n'
         'NET_OPTIONS="--net --net-bind-address 127.0.0.1 --net-ri-port 30001 --net-ro-port 30002"\n'
         'JSON_OPTIONS="--json-location-accuracy 2 --range-outline-hours 24"\n')
NOT_READSB = (("a link in its place", None),
              ("unsafe options", 'DECODER_OPTIONS="--lat 1 $(id)"\n'),
              ("a Python variable", ORIG + 'PYTHONPATH=/var/lib/stratoscan-setup\n'),
              ("a library preload", 'LD_PRELOAD=/var/lib/stratoscan-setup/x.so\n' + ORIG),
              ("radio-select's own settings", ORIG + 'STRATOSCAN_RADIOS_FILE="/var/lib/stratoscan-setup/r.json"\n'),
              ("any other variable", ORIG + 'ENABLED=yes\n'))


def fresh_private():
    """A new PRIVATE_DIR, as on the first start of a setupd that has one."""
    global priv
    priv = pathlib.Path(tempfile.mkdtemp(dir=tmp)) / "private"
    d.PRIVATE_DIR = str(priv)
    d.READSB_ORIG = str(priv / "readsb.default.orig")
    d.READSB_BACKUP = str(priv / "readsb.fr-backup")
    d.HOTSPOT_PSK = str(priv / "hotspot-psk")


if take:
    (state / "readsb.default.orig").write_text(ORIG)
    (state / "hotspot-psk").write_text("23456789ab")
    (state / "readsb.fr-backup").write_text(ORIG)
    (state / "lock").unlink()
    (state / "lock").write_text("")
    take()
    check((priv / "readsb.default.orig").read_text() == ORIG and (priv / "hotspot-psk").read_text() == "23456789ab",
          "the saved readsb options and the hotspot password are carried over")
    check(all(stat.S_IMODE((priv / n).stat().st_mode) == 0o600 for n in ("readsb.default.orig", "hotspot-psk"))
          and stat.S_IMODE(priv.stat().st_mode) == 0o700, "root's only")
    check(not any((state / n).exists() for n in ("readsb.default.orig", "hotspot-psk", "readsb.fr-backup", "lock")),
          "and gone from the shared directory")
    check(d.hotspot_psk() == "23456789ab", "the hotspot keeps its password (the label stays right)")
    for label, body in NOT_READSB:
        fresh_private()
        if body is None:
            (state / "readsb.default.orig").symlink_to(victim("orig-elsewhere", ORIG))
        else:
            (state / "readsb.default.orig").write_text(body)
        take()
        check(not (priv / "readsb.default.orig").exists() and not os.path.lexists(state / "readsb.default.orig"),
              "a saved original with %s is not carried over, and is removed" % label)
    fresh_private()
    (state / "readsb.default.orig").write_text(STOCK)
    take()
    check((priv / "readsb.default.orig").read_text() == STOCK,
          "readsb's stock options, comments and all, are carried over")

    # Once: on the first start that has PRIVATE_DIR, and never after. A unit
    # located by hand has no saved original, so one that turns up in the
    # shared directory later was not left there by setupd.
    fresh_private()
    take()
    (state / "readsb.default.orig").write_text(ORIG)
    (state / "hotspot-psk").write_text("23456789ab")
    take()
    check(not (priv / "readsb.default.orig").exists() and not (priv / "hotspot-psk").exists(),
          "files that turn up in the shared directory after the first start are never carried over")
    check(not os.path.lexists(state / "readsb.default.orig") and not os.path.lexists(state / "hotspot-psk"),
          "and are removed")

# ---- restoring the saved original on a reset ---------------------------------------
calls = []


class Done:
    returncode = 0
    stdout = stderr = b""


d.run = lambda argv, **k: (calls.append(argv), Done())[1]
d.os.chown = lambda *a, **k: None
d.CONFIG_JSON = str(tmp / "config.json")
d.READSB_DEFAULT = str(tmp / "readsb")
current = 'DECODER_OPTIONS="--lat 35.87760 --lon -78.78750 --max-range 450"\n'
for label, saved, want in (("unsafe options", 'DECODER_OPTIONS="--max-range 450"\nX=`id`\n', current),
                           ("a variable that is not readsb's", 'DECODER_OPTIONS="--max-range 450"\nPYTHONPATH=/tmp\n', current),
                           ("a sound original", ORIG, ORIG),
                           ("readsb's stock options", STOCK, STOCK)):
    pathlib.Path(d.READSB_DEFAULT).write_text(current)
    pathlib.Path(d.READSB_ORIG).write_text(saved)
    d.reset_settings()
    check(pathlib.Path(d.READSB_DEFAULT).read_text() == want,
          "reset_settings with %s %s" % (label, "restores it" if want == saved else "leaves readsb as it is"))
pathlib.Path(d.READSB_ORIG).write_text('DECODER_OPTIONS="--lat 1 $(id)"\n')
check(d.saved_readsb_original() is None if hasattr(d, "saved_readsb_original") else False,
      "a saved original is checked line by line before root writes it back")
for label, body in NOT_READSB[1:]:
    pathlib.Path(d.READSB_ORIG).write_text(body)
    check(d.saved_readsb_original() is None if hasattr(d, "saved_readsb_original") else False,
          "a saved original with %s is never written back" % label)

# ---- root's python3 before readsb ---------------------------------------------------
# radio-select.py runs as root with readsb.service's environment, which
# /etc/default/readsb sets: isolated, so no PYTHON* variable there counts.
dropin = (ROOT / "deploy" / "readsb-stratoscan-radio.conf").read_text()
pre = [l for l in dropin.splitlines() if l.startswith("ExecStartPre=") and "python3" in l]
check(pre and all(" -I " in l for l in pre), "readsb's drop-in runs root's python3 isolated (-I)")

print("setupd state checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
