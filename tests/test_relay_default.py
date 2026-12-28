#!/usr/bin/env python3
"""Which relay a radar uses when none is named (2026-12-28).

The maintainer's is the default for a radar that takes the maintainer's
signed updates: its allowed_signers names the release key. A fork's radar,
which trusts another key, has none until its maker names one. Every radar in
use must keep its relay, so any doubt about that file is the maintainer's,
and the services that need the address must be able to read the file.

Run: python3 tests/test_relay_default.py
"""
import base64
import importlib.util
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
os.environ.pop("STRATOSCAN_RELAY_URL", None)
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


tmp = pathlib.Path(tempfile.mkdtemp())
n = 0


def radar(signers, folder=None):
    """heartbeat.py as a radar has it: installed beside this allowed_signers (None: no file)."""
    global n
    n += 1
    d = tmp / (folder or f"opt{n}")
    d.mkdir()
    shutil.copy(DEPLOY / "heartbeat.py", d)
    if signers is not None:
        (d / "allowed_signers").write_bytes(signers if isinstance(signers, bytes) else signers.encode())
    return load(d)


def load(d):
    spec = importlib.util.spec_from_file_location("hb%d" % n, d / "heartbeat.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


OURS_URL = "https://relay.stratoscan.io"
SHIPPED = (DEPLOY / "allowed_signers").read_text()
KEY = re.search(r"ssh-ed25519 \S+", SHIPPED).group(0)
OTHER = "ssh-ed25519 " + base64.b64encode(b"\0\0\0\x0bssh-ed25519\0\0\0\x20" + b"f" * 32).decode()

# ---- radars in use: every form the file has ever had ----------------------------
hb = radar(SHIPPED)
check(hb.RELAY_URL == OURS_URL, "a radar with the shipped allowed_signers uses the maintainer's relay")
check(radar(f"flightradar-release {KEY} flightradar release signing\n").RELAY_URL == OURS_URL,
      "so does one from before the rename, with the key under its old name only")
check(radar(f'stratoscan-release namespaces="stratoscan" {KEY}\n').RELAY_URL == OURS_URL, "and one whose line has options")
check(radar(f"stratoscan-release {OTHER} new\nstratoscan-release {KEY} old\n").RELAY_URL == OURS_URL,
      "and one that trusts the maintainer's key among others, as in a rotation")
hb_old = radar(SHIPPED, "flightradar")
(tmp / "link").symlink_to(tmp / "flightradar")
check(hb_old.RELAY_URL == OURS_URL and load(tmp / "link").RELAY_URL == OURS_URL,
      "the file is looked for beside heartbeat.py, so the old folder name and a link to it work")

# ---- any doubt is the maintainer's ------------------------------------------------
for signers, what in ((None, "no file"), ("", "an empty file"), ("# only words\n", "a file with no key"),
                      (f"stratoscan-release {OTHER}\nbroken line\n", "a damaged line"),
                      ("stratoscan-release ssh-ed25519\n", "a line cut short"),
                      (b"\xff\xfe\x00", "a file that is not text")):
    check(radar(signers).RELAY_URL == OURS_URL, f"{what}: the maintainer's relay")
check(hb.default_relay_url(str(tmp)) == OURS_URL, "a file that cannot be read (here, a folder): the maintainer's relay")

# ---- a fork ---------------------------------------------------------------------------
fork = radar(f"# a fork's\nstratoscan-release {OTHER} theirs\n")
check(fork.RELAY_URL == "", "a radar that trusts only another key has no relay")
check(fork.relay_on() is False and fork.maybe_send() is None and fork.send() == (False, "no relay configured"),
      "and sends nothing")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example.com"
check(radar(f"stratoscan-release {OTHER}\n").RELAY_URL == "https://relay.example.com" == radar(SHIPPED).RELAY_URL,
      "STRATOSCAN_RELAY_URL names one, whatever the key")
os.environ["STRATOSCAN_RELAY_URL"] = ""
check(radar(SHIPPED).RELAY_URL == "", "and set to nothing it still means none")
del os.environ["STRATOSCAN_RELAY_URL"]

# ---- the key itself --------------------------------------------------------------------
check(hb.signer_fingerprints(DEPLOY / "allowed_signers") <= hb.MAINTAINER_KEYS,
      "every key deploy/allowed_signers names is in MAINTAINER_KEYS (a fork with its own key: this fails by design, drop it)")
pin = re.search(r"^SIGNERS_FINGERPRINT=(\S+)", (DEPLOY / "install-setup-server.sh").read_text(), re.M).group(1)
check(pin in hb.MAINTAINER_KEYS, "and so is the key the installer pins")
if shutil.which("ssh-keygen"):
    out = subprocess.run(["ssh-keygen", "-l", "-f", DEPLOY / "allowed_signers"], capture_output=True, text=True).stdout
    check({l.split()[1] for l in out.splitlines()} == hb.signer_fingerprints(DEPLOY / "allowed_signers"),
          "the fingerprints are the ones ssh-keygen prints")

# ---- every service that uses it can read the file ------------------------------------------
inst = (DEPLOY / "install-setup-server.sh").read_text()
check("install -d -m 0755 /opt/stratoscan\n" in inst
      and "install -m 0644 deploy/allowed_signers /opt/stratoscan/allowed_signers" in inst
      and re.search(r"for f in [^;]*heartbeat\.py[^;]*; do\n  install -m 0755 \"deploy/\$f\" \"/opt/stratoscan/\$f\"", inst),
      "the installer puts both in one folder, readable by every user")
for s in ("core", "network", "events", "setupd", "netwatchdog"):
    unit = (DEPLOY / f"stratoscan-{s}.service").read_text()
    check(not re.search(r"^(InaccessiblePaths|TemporaryFileSystem|RootDirectory|RootImage|BindPaths|BindReadOnlyPaths)=", unit, re.M)
          and "ExecStart=/usr/bin/python3 /opt/stratoscan/" in unit,
          f"stratoscan-{s} runs from that folder with none of it hidden")

shutil.rmtree(tmp)
print("relay default checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
