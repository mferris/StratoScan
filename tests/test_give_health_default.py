#!/usr/bin/env python3
"""A managed radar's health reports start on (#135).

A new managed radar starts with health reports on. A radar built from a give image
(/etc/stratoscan/give) turns health reports on once, at its first setup,
and only while nobody has switched them either way; every other radar
keeps them off until its owner turns them on. An owner who turns them
off is never overridden. An erase makes a managed radar new again, so its
next setup turns them on again. The image carries no key, no health
setting and no mark: the radar makes them.

setupd and heartbeat run on fake files here; the signing key is faked
(the test machine may lack the cryptography module).

Run: python3 tests/test_give_health_default.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


d = load("setupd_givehealth", ROOT / "deploy" / "setupd.py")
hb = load("heartbeat_givehealth", ROOT / "deploy" / "heartbeat.py")
made_keys = []


def radar(give, claimed=False):
    """A fresh fake radar; returns its temp dir."""
    tmp = tempfile.mkdtemp()
    d.GIVE_FLAG = os.path.join(tmp, "give")
    d.STATE_DIR = tmp
    d.RUN_DIR = tmp
    d.PRIVATE_DIR = tmp
    d.HEALTH_DEFAULT_MARK = os.path.join(tmp, "health-default-pending")
    hb.STATE_DIR = os.path.join(tmp, "relay")
    hb.CONFIG = os.path.join(hb.STATE_DIR, "heartbeat.json")
    hb.KEY_PATH = os.path.join(hb.STATE_DIR, "unit.key")
    hb.LAST = os.path.join(hb.STATE_DIR, "last-report.json")

    def fake_key(create=True):
        if os.path.exists(hb.KEY_PATH):
            return "key"
        if not create:
            return None
        os.makedirs(hb.STATE_DIR, exist_ok=True)
        open(hb.KEY_PATH, "w").write("fake")
        made_keys.append(hb.KEY_PATH)
        return "key"
    hb.load_key = fake_key
    hb.unit_id = lambda k: "UNITIDTEST0000"
    d._heartbeat = lambda: hb
    if give:
        open(d.GIVE_FLAG, "w").write("1\n")
    set_claimed(claimed)
    return tmp


def set_claimed(on):
    with open(os.path.join(d.STATE_DIR, "setup.json"), "w") as f:
        json.dump({"claimed": bool(on)}, f)


def first_boot():
    """setupd's start on an unclaimed radar: a claim code (and the mark)."""
    return d.ensure_claim_code()


def config():
    try:
        with open(hb.CONFIG) as f:
            return json.load(f)
    except OSError:
        return None


# ---- a managed radar whose setup.json can't be read is never marked ---------------------
radar(give=True, claimed=True)
with open(os.path.join(d.STATE_DIR, "setup.json"), "w") as f:
    f.write("{not json")
d.ensure_claim_code()
check(not os.path.exists(d.HEALTH_DEFAULT_MARK),
      "a managed radar whose setup.json can't be read (shown a claim code, so as never to lock it out) is not marked")

# ---- a new managed radar ---------------------------------------------------------
radar(give=True)
check(first_boot() is not None, "a new radar is unclaimed and shows a claim code")
check(os.path.exists(d.HEALTH_DEFAULT_MARK), "a new managed radar is marked to start health reports on")
check(not hb.enabled() and config() is None, "before setup: health reports off, no setting written")
check(d.health_default_apply() is False and config() is None,
      "nothing turns on before the radar is claimed")
check(d.health_status()["enabled"] is False, "the health card says off before setup")
set_claimed(True)
st = d.health_status()
check(st["enabled"] is True and st["given"] is True,
      "after setup the first look (the setup page's card or the screen) shows them on, as a managed radar")
check(config() == {"enabled": True}, "heartbeat.json says on")
check(os.path.exists(hb.KEY_PATH), "the signing key was made on the radar, at setup")
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "the mark is gone: once only")

# its owner turns them off: never turned back on
d.set_health_report(False)
for _ in range(3):
    d.health_default_apply()
    d.health_status()
check(config() == {"enabled": False}, "turned off by its owner: stays off")
d.ensure_claim_code()          # a restart (claimed: no code, no mark)
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "a restart of a claimed radar makes no new mark")
d.health_default_apply()
check(config() == {"enabled": False}, "off survives a restart and an update")

# net-watchdog's call reaches it too (tailnet_enrol, every couple of minutes)
radar(give=True)
first_boot()
set_claimed(True)
d._tailnet_enrol = lambda now=None: {"state": "starting"}
d.tailnet_enrol()
check(config() == {"enabled": True}, "net-watchdog's tailnet_enrol call turns them on after setup too")

# ---- a managed radar whose reports were switched before setup ----------------------
radar(give=True)
first_boot()
hb.set_enabled(False)          # the screen's switch, before the claim
set_claimed(True)
d.health_status()
d.health_default_apply()
check(config() == {"enabled": False}, "switched off before setup: stays off")
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "and the mark is dropped")

# ---- a managed radar from before this existed ---------------------------------------------
radar(give=True, claimed=True)
d.ensure_claim_code()          # its first start after the update: claimed already
d.health_status()
d.health_default_apply()
check(config() is None and not hb.enabled(),
      "a managed radar set up before #135 keeps health reports as they were (off)")

# ---- not a managed radar ---------------------------------------------------------------
radar(give=False)
first_boot()
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "a radar not built as a managed one is never marked")
set_claimed(True)
st = d.health_status()
check(st["enabled"] is False and st["given"] is False and config() is None,
      "a radar not built as a managed one keeps health reports off after setup")

# ---- erase -----------------------------------------------------------------------------
# reset_full step 4a, as written in setupd: off, and on a managed radar no
# setting at all, so the next setup starts them on again.
src = (ROOT / "deploy" / "setupd.py").read_text()
step = src[src.index("    # 4a. health reports were agreed"):src.index("    # 4a1.")]
check("hb.set_enabled(False)" in step and "os.path.exists(GIVE_FLAG)" in step
      and "os.unlink(hb.CONFIG)" in step,
      "the erase turns reports off and, on a managed radar, forgets the setting")
check(src.index("    # 4a. health reports") < src.index("code = ensure_claim_code()\n\n    # 5a."),
      "the erase forgets the setting before its new claim code marks the radar")
radar(give=True)
first_boot()
set_claimed(True)
d.health_status()
d.set_health_report(False)     # the first owner turned them off
exec(compile("def _step4a():\n" + "".join("    " + line[4:] + "\n" if line.strip() else "\n"
                                          for line in step.splitlines()), "step4a", "exec"),
     d.__dict__)
d._step4a()
check(config() is None and not hb.enabled(), "after an erase a managed radar has them off and no setting")
set_claimed(False)
first_boot()                   # the erase's fresh claim code
set_claimed(True)
d.health_status()
check(config() == {"enabled": True}, "an erased managed radar, set up again, starts them on again")

radar(give=False)
first_boot()
set_claimed(True)
d.set_health_report(True)
d._step4a()
check(config() == {"enabled": False}, "an erased radar not built as a managed one keeps an explicit off")

# ---- the image -------------------------------------------------------------------------
build = (ROOT / "image" / "build.sh").read_text()
mustnot = build[build.index("for f in /var/lib/stratoscan-relay/unit.key"):]
mustnot = mustnot[:mustnot.index('do mustnot "$f"; done')]
for f in ("/var/lib/stratoscan-relay/unit.key", "/var/lib/stratoscan-relay/heartbeat.json",
          "/var/lib/stratoscan-setupd/health-default-pending"):
    check(f in mustnot, f"the image must not ship {f}")
custom = (ROOT / "image" / "customize.sh").read_text()
install = (ROOT / "deploy" / "install-setup-server.sh").read_text()
check("heartbeat.json" not in custom and "heartbeat.json" not in install,
      "neither the image nor the installer writes a health setting")

# ---- the words beside the switch ---------------------------------------------------------
ui = (ROOT / "deploy" / "setup-ui.html").read_text()
page = (ROOT / "index.html").read_text()
check("st.given && st.enabled" in ui, "the setup page says why a managed radar's reports are on")
check("h.given && h.enabled" in page, "so does the screen's Device setup row")
priv = (ROOT / "docs" / "privacy.md").read_text()
check("on from its first setup" in priv, "the privacy page says a managed radar starts with them on")
managed = (ROOT / "docs" / "managed-radars.md").read_text()
check("Health reports are on from first setup (#135)" in managed, "the managed radar steps say so and how to check")

print("\n" + ("all ok" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
