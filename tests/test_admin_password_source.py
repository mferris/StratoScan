#!/usr/bin/env python3
"""The radar records where its admin password came from (#142, 2026-12-13).

The StratoScan app claims with a long random password it keeps only in the
phone's Keychain, so nobody has seen it and the setup page (FlightAware
sharing, fleets, public page visitors, Change password) stays shut to its
owner. The radar now saves passwordSource with the password -- "app" for the
app's claim (which says source "app"), "page" for the setup page's claim and
its Change password, "screen" for the screen's Device setup > Admin password
-- and /onboard tells the screen, which then says so and offers to choose
one. The setup page's sign-in card points to the screen.

Covered: each way of setting the password and what it records; /onboard's
answer (never the password); and static checks on the screen's wording and
the setup page's hint.

Run: python3 tests/test_admin_password_source.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


spec = importlib.util.spec_from_file_location("ss_pwsource", ROOT / "deploy" / "setup-server.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)

tmp = tempfile.mkdtemp()
ss.STATE_DIR = tmp
ss.STATE_FILE = os.path.join(tmp, "setup.json")
ss.CLAIM_FILE = os.path.join(tmp, "claim-code")
with open(ss.CLAIM_FILE, "w") as f:
    f.write("K7Q2XM\n")
KIOSK = 1000
ss.peer_uid = lambda peer, local, tables=None: KIOSK
ss.kiosk_uid = lambda: KIOSK
ss._onboard_probe = lambda: ({"ok": False}, None, None)
ss.lan_addresses = lambda: ["192.168.1.23"]
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.actual_location = lambda: None
ss.actual_airport = lambda: None
ss.call_setupd = lambda verb, params=None, timeout=120: {
    "ok": True, "result": {"available": True, "enabled": (params or {}).get("enabled")}}


def set_state(st):
    with open(ss.STATE_FILE, "w") as f:
        json.dump(st, f)


def reset(st=None):
    ss._fail.clear()
    getattr(ss, "_good", {}).clear()
    if hasattr(ss, "_good_state"):
        ss._good_state.update(loaded=False, salt=None)
    good = os.path.join(tmp, getattr(ss, "GOOD_FILE", "-"))
    if os.path.exists(good):
        os.unlink(good)
    ss._fail_all.update(count=0, until=0.0, window=ss.time.time(), last=ss.time.time())
    set_state(st or {"schema": 1, "claimed": False})


def source():
    return ss.load_state().get("passwordSource")


page = ss.Server(("127.0.0.1", 0), ss.Handler)
screen = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
for s in (page, screen):
    threading.Thread(target=s.serve_forever, daemon=True).start()


def ask(srv, method, path, body=None, headers=None):
    h = {"Host": "127.0.0.1", "Content-Type": "application/json"}
    h.update(headers or {})
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw or b"{}")
    except ValueError:
        return r.status, {}


SCREEN = {"Host": "127.0.0.1:8090", "Origin": "http://localhost", "X-StratoScan-Claim": "K7Q2XM"}
CLAIM = {"claimCode": "K7Q2XM", "password": "hunter2hunter2"}


def onboard():
    return ask(screen, "GET", "/onboard", headers={"Host": "127.0.0.1:8090"})[1]


# ---- claims ------------------------------------------------------------------
reset()
code, body = ask(page, "POST", "/setup/api/claim", dict(CLAIM, source="app"))
check(code == 200 and source() == "app", "the app's claim (source app) records 'app'")
ob = onboard()
check(ob.get("claimed") is True and ob.get("passwordSource") == "app", "   and /onboard says so")
check("hunter2hunter2" not in json.dumps(ob) and "password" not in ob,
      "   without the password or its hash")

for extra, what in (({}, "a claim that says nothing (the setup page, an older app)"),
                    ({"source": "screen"}, "a claim claiming to be the screen"),
                    ({"source": ["app"]}, "a claim with a malformed source")):
    reset()
    code, _ = ask(page, "POST", "/setup/api/claim", dict(CLAIM, **extra))
    check(code == 200 and source() == "page", f"{what} records 'page'")

reset()
code, _ = ask(page, "POST", "/setup/api/claim", dict(CLAIM, source="app", claimCode="WRONG1"))
check(code == 403 and source() is None, "a refused claim records nothing")

# ---- the screen sets a new one ---------------------------------------------------
reset()
code, _ = ask(page, "POST", "/setup/api/claim", dict(CLAIM, source="app"))
code, body = ask(screen, "POST", "/onboard/password", {"password": "mychoice123"}, SCREEN)
check(code == 200 and source() == "screen", "the screen's Admin password on an app-claimed radar records 'screen'")
check(ss.verify_password("mychoice123", ss.load_state().get("password")),
      "   and the new password signs in")
check(onboard().get("passwordSource") == "screen", "   /onboard no longer says 'app'")

reset()
code, _ = ask(screen, "POST", "/onboard/password", {"password": "hunter2hunter2", "healthReports": True}, SCREEN)
check(code == 200 and source() == "screen", "first setup on the screen records 'screen'")

# ---- the setup page's Change password ---------------------------------------
reset()
code, body = ask(page, "POST", "/setup/api/claim", dict(CLAIM, source="app"))
tok = body.get("token")
code, _ = ask(page, "POST", "/setup/api/password",
              {"currentPassword": "hunter2hunter2", "newPassword": "pagechoice1"},
              {"Authorization": f"Bearer {tok}"})
check(code == 200 and source() == "page", "Change password on the setup page records 'page'")

# ---- before setup, and older radars --------------------------------------------
reset()
check(onboard().get("passwordSource") is None, "/onboard before setup: no source")
reset({"schema": 1, "claimed": True, "password": ss.hash_password("oldpassword1")})
check(onboard().get("passwordSource") is None, "a radar set up before this was recorded: no source")
reset({"schema": 1, "claimed": True, "password": ss.hash_password("oldpassword1"), "passwordSource": "x"})
check(onboard().get("passwordSource") is None, "an unknown recorded value reads as none")

# ---- the screen's wording ------------------------------------------------------
html = (ROOT / "index.html").read_text()
check("d.passwordSource === 'app'" in html and "Made by the phone app. Tap to choose your own, for the setup page" in html,
      "screen: the Admin password row says when the phone app made it")
check("'Set. Tap to change'" in html, "screen: otherwise 'Set. Tap to change'")
check("Use it to sign in to the setup page." in html, "screen: a new password on a set-up radar says what it is for")
check("deviceStatus.passwordSource === 'app'" in html and "The phone app will ask for it too." in html,
      "   and, replacing the app's password, that the phone app will ask for the new one")
check(html.count("${SETUP_PAGE_SIGN_IN}") >= 2 and "sign in with the admin password" in html,
      "screen: the Fleet row's setup page lines say to sign in with the admin password")
check(html.index("const SETUP_PAGE_SIGN_IN") < html.index("function renderDeviceSetup()"),
      "   defined before the Device setup view uses it")

ui = (ROOT / "deploy" / "setup-ui.html").read_text()
check('id="pwHint"' in ui and "Set up with the StratoScan app, or forgot the password?" in ui
      and "Settings &rsaquo; Device setup &rsaquo; Admin password" in ui,
      "setup page: the sign-in card points to the radar's screen")
check("$('pwHint').classList.remove('hide')" in ui, "   shown when signing in, not at first setup")

for s in (page, screen):
    s.shutdown()
print(f"\n{'FAILED' if fails else 'PASSED'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
