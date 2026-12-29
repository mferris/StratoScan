#!/usr/bin/env python3
"""Which relay a radar uses (heartbeat.py's RELAY_URL).

The source names none. The operator's is written into the copy a radar gets
(tests/test_operator_settings.py), STRATOSCAN_RELAY_URL in a service's
environment is used instead when it is set, and with neither a radar has no
relay and asks nothing of anyone.

Run: python3 tests/test_relay_default.py
"""
import importlib.util
import os
import pathlib
import re
import shutil
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPLOY = ROOT / "deploy"
os.environ.pop("STRATOSCAN_RELAY_URL", None)
tmp = pathlib.Path(tempfile.mkdtemp())
os.environ["STRATOSCAN_RELAY_STATE"] = str(tmp / "state")
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


SOURCE = (DEPLOY / "heartbeat.py").read_text()
URL = "https://relay.example.com"
ops = load(DEPLOY / "operator-settings.py", "ops")

hb = load(DEPLOY / "heartbeat.py", "hb")
check(hb.RELAY_DEFAULT == "" == hb.RELAY_URL, "the source has no relay")
hb.urllib.request.urlopen = lambda *a, **k: check(False, "nothing may be asked of anyone")
check(hb.relay_on() is False and hb.maybe_send() is None and hb.send() == (False, "no relay configured"), "and with none, nothing is sent")

(tmp / "heartbeat.py").write_text(ops.stamped(SOURCE, URL))
check(load(tmp / "heartbeat.py", "hb1").RELAY_URL == URL, "with the operator's address written in, that is the relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://other.example.net"
check(load(tmp / "heartbeat.py", "hb2").RELAY_URL == "https://other.example.net" == load(DEPLOY / "heartbeat.py", "hb3").RELAY_URL,
      "STRATOSCAN_RELAY_URL is used instead, with one written in or not")
os.environ["STRATOSCAN_RELAY_URL"] = ""
check(load(tmp / "heartbeat.py", "hb4").RELAY_URL == "", "and set to nothing it means none")
del os.environ["STRATOSCAN_RELAY_URL"]

for bad in ('x"\nimport os', "https://a\\b", 'https://a"b', "ftp://a"):
    try:
        ops.stamped(SOURCE, bad)
        check(False, f"{bad!r} must not be written into a program")
    except ops.Bad:
        check(True, f"{bad!r} is never written into a program")

# Every service that uses it can read the file.
inst = (DEPLOY / "install-setup-server.sh").read_text()
check("install -d -m 0755 /opt/stratoscan\n" in inst
      and 'install -m 0755 "$SETTLED/heartbeat.py" /opt/stratoscan/heartbeat.py.new\n' in inst,
      "the installer puts it where every user can read it")
for s in ("core", "network", "events", "setupd", "netwatchdog"):
    unit = (DEPLOY / f"stratoscan-{s}.service").read_text()
    check(not re.search(r"^(InaccessiblePaths|TemporaryFileSystem|RootDirectory|RootImage|BindPaths|BindReadOnlyPaths)=", unit, re.M)
          and "ExecStart=/usr/bin/python3 /opt/stratoscan/" in unit,
          f"stratoscan-{s} runs from that folder with none of it hidden")

shutil.rmtree(tmp)
print("relay default checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
