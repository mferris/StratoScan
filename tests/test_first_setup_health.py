#!/usr/bin/env python3
"""Health reports are asked at first setup, with on pre-selected (#136).

Since 2026-12-12 first setup asks about health reports outright, ticked, with
the words about what goes out, instead of leaving them off until someone finds
a switch. The answer is saved as an explicit choice either way (setupd's
set_health_report, which writes heartbeat.json), before the claim is saved. A
managed radar (#135) shows them on there too, and an untick is kept: the #135
mark then finds heartbeat.json and does nothing. A radar already set up is
never asked and never changed.

Covered: the setup page's claim and the screen's /onboard/password (server),
setupd's answer against the #135 mark, and a static check that each first
setup (setup page, screen, app) has the step, ticked, with the same words.

Run: python3 tests/test_first_setup_health.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import re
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


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


# ---- the server: both claims carry the answer --------------------------------
ss = load("ss_firsthealth", ROOT / "deploy" / "setup-server.py")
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
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.actual_location = lambda: None
ss.actual_airport = lambda: None

calls = []          # (verb, params, claimed-at-the-time)
setupd_answer = {"ok": True, "code": "unavailable"}


def fake_setupd(verb, params=None, timeout=120):
    calls.append((verb, params or {}, bool(ss.load_state().get("claimed"))))
    if not setupd_answer["ok"]:
        return {"ok": False, "code": setupd_answer["code"]}
    return {"ok": True, "result": {"available": True, "enabled": (params or {}).get("enabled")}}


ss.call_setupd = fake_setupd


def set_state(st):
    with open(ss.STATE_FILE, "w") as f:
        json.dump(st, f)


def reset():
    calls.clear()
    ss._fail.clear()
    getattr(ss, "_good", {}).clear()
    if hasattr(ss, "_good_state"):
        ss._good_state.update(loaded=False, salt=None)
    good = os.path.join(tmp, getattr(ss, "GOOD_FILE", "-"))
    if os.path.exists(good):
        os.unlink(good)
    ss._fail_all.update(count=0, until=0.0, window=ss.time.time(), last=ss.time.time())
    set_state({"schema": 1, "claimed": False})


def claimed():
    return bool(ss.load_state().get("claimed"))


def health_calls():
    return [c for c in calls if c[0] == "set_health_report"]


page = ss.Server(("127.0.0.1", 0), ss.Handler)
screen = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
for s in (page, screen):
    threading.Thread(target=s.serve_forever, daemon=True).start()


def ask(srv, path, body, headers=None):
    h = {"Host": "127.0.0.1", "Content-Type": "application/json"}
    h.update(headers or {})
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("POST", path, body=json.dumps(body).encode(), headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw or b"{}")
    except ValueError:
        return r.status, {}


def claim(extra):
    return ask(page, "/setup/api/claim", dict({"claimCode": "K7Q2XM", "password": "hunter2hunter2"}, **extra))


SCREEN = {"Host": "127.0.0.1:8090", "Origin": "http://localhost", "X-StratoScan-Claim": "K7Q2XM"}

# setup page
for want in (True, False):
    reset()
    code, body = claim({"healthReports": want})
    hc = health_calls()
    check(code == 200 and claimed() and len(hc) == 1 and hc[0][1] == {"enabled": want},
          f"setup page: a claim with health reports {'on' if want else 'off'} saves that answer")
    check(hc and hc[0][2] is False, "   before the claim is saved (so a managed radar's #135 mark can't come between)")
    check(isinstance(body.get("health"), dict) and body.get("token"), "   and the reply carries its outcome beside the session")
reset()
code, body = claim({})
check(code == 200 and claimed() and not health_calls() and "health" not in body,
      "setup page: an older client that does not say leaves health reports as they are")
reset()
code, body = claim({"healthReports": "yes"})
check(code == 400 and body["error"]["code"] == "bad_health" and not claimed() and not calls,
      "setup page: anything but true or false is refused, and nothing is claimed")
reset()
code, _ = ask(page, "/setup/api/claim", {"claimCode": "WRONG1", "password": "hunter2hunter2", "healthReports": True})
check(code == 403 and not claimed() and not health_calls(), "setup page: a wrong code saves no answer")
reset()
code, _ = claim({"healthReports": True, "password": "short"})
check(code == 400 and not claimed() and not health_calls(), "setup page: a weak password saves no answer")
reset()
setupd_answer["ok"] = False
code, body = claim({"healthReports": True})
setupd_answer["ok"] = True
check(code == 200 and claimed() and body.get("health", {}).get("saved") is False,
      "setup page: a radar without health reporting still sets up, and says the answer wasn't saved")
for failure in ("timeout", "setupd_unavailable", "setupd_error", "internal"):
    reset()
    setupd_answer.update(ok=False, code=failure)
    code, body = claim({"healthReports": False})
    setupd_answer.update(ok=True, code="unavailable")
    check(code == 503 and body["error"]["code"] == "health_unsaved" and not claimed(),
          f"setup page: an answer setupd couldn't save ({failure}) refuses the claim, to try again")
reset()
code, body = claim({"healthReports": False})
check(code == 200 and claimed(), "   and the try again goes through")
reset()
set_state({"schema": 1, "claimed": True, "password": ss.hash_password("oldpassword1")})
code, _ = claim({"healthReports": True})
check(code == 409 and not health_calls(), "setup page: a radar already set up is not changed")

# the radar's screen
reset()
code, body = ask(screen, "/onboard/password", {"password": "hunter2hunter2", "healthReports": False}, SCREEN)
hc = health_calls()
check(code == 200 and claimed() and len(hc) == 1 and hc[0][1] == {"enabled": False} and hc[0][2] is False,
      "screen: first setup saves the answer (off here) before the claim")
check(not any(c[0] == "fleet_status" for c in calls), "   with no fleet question (a radar being set up is in none)")
check(not ss.load_state().get("screenChanges"), "   and nothing listed as a screen change on a radar not yet set up")
check(body.get("result", {}).get("health", {}).get("enabled") is False, "   and the reply says so")
reset()
code, _ = ask(screen, "/onboard/password", {"password": "hunter2hunter2", "healthReports": True}, SCREEN)
check(code == 200 and [c[1] for c in health_calls()] == [{"enabled": True}], "screen: and on")
reset()
setupd_answer.update(ok=False, code="timeout")
code, body = ask(screen, "/onboard/password", {"password": "hunter2hunter2", "healthReports": False}, SCREEN)
setupd_answer.update(ok=True, code="unavailable")
check(code == 503 and body["error"]["code"] == "health_unsaved" and not claimed()
      and not ss.load_state().get("password"),
      "screen: an answer setupd couldn't save refuses the password, and nothing is claimed")
reset()
code, body = ask(screen, "/onboard/password", {"password": "hunter2hunter2", "healthReports": 1}, SCREEN)
check(code == 400 and not claimed() and not calls, "screen: anything but true or false is refused, nothing claimed")
reset()
code, _ = ask(screen, "/onboard/password", {"password": "hunter2hunter2", "healthReports": True},
              dict(SCREEN, **{"X-StratoScan-Claim": ""}))
check(code == 403 and not claimed() and not health_calls(), "screen: without the screen's code, no answer and no claim")
reset()
set_state({"schema": 1, "claimed": True, "password": ss.hash_password("oldpassword1")})
code, body = ask(screen, "/onboard/password", {"password": "newpassword1", "healthReports": True}, SCREEN)
check(code == 200 and not health_calls() and "health" not in body.get("result", {}),
      "screen: a password change on a radar already set up never touches health reports")
# The Device setup row on a radar not yet set up: through the screen's code.
reset()
code, body = ask(screen, "/onboard/health", {"enabled": False}, dict(SCREEN, **{"X-StratoScan-Claim": ""}))
check(code == 403 and body["error"]["code"] == "claim_required" and not health_calls(),
      "screen: the health row before setup needs the screen's code")
code, _ = ask(screen, "/onboard/health", {"enabled": False}, SCREEN)
check(code == 200 and [c[1] for c in health_calls()] == [{"enabled": False}], "   and with it, goes ahead")


# ---- before setup, hello and /onboard say whether to ask, and if it's managed ------
def get(srv, path, headers=None):
    h = {"Host": "127.0.0.1"}
    h.update(headers or {})
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request("GET", path, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, json.loads(raw or b"{}")


ftmp = tempfile.mkdtemp()
ss.HEARTBEAT_PY = os.path.join(ftmp, "heartbeat.py")
ss.GIVE_FLAG = os.path.join(ftmp, "give")
ss.public_setup = lambda probe=None: None
reset()
code, h = get(page, "/setup/api/hello")
check(code == 200 and h.get("health") == {"available": False, "given": False},
      "hello: a radar without health reporting says so before setup (no question)")
open(ss.HEARTBEAT_PY, "w").write("#\n")
open(ss.GIVE_FLAG, "w").write("1\n")
code, h = get(page, "/setup/api/hello")
check(h.get("health") == {"available": True, "given": True}, "hello: a managed radar with it says both")
setupd_answer.update(ok=False, code="timeout")
code, h = get(page, "/setup/api/hello")
setupd_answer.update(ok=True, code="unavailable")
check(h.get("health") == {"available": True, "given": True}, "   from its files, so a setupd that doesn't answer changes nothing")
code, o = get(screen, "/onboard", {"Host": "127.0.0.1:8090", "Origin": "http://localhost"})
check(code == 200 and o.get("firstHealth") == {"available": True, "given": True}, "/onboard carries the same for the screen")
set_state({"schema": 1, "claimed": True, "password": ss.hash_password("oldpassword1")})
code, h = get(page, "/setup/api/hello")
check("health" in h and h["health"] is None, "hello: nothing once the radar is set up (never asked again)")
code, o = get(screen, "/onboard", {"Host": "127.0.0.1:8090", "Origin": "http://localhost"})
check(o.get("firstHealth") is None, "/onboard: nor there")

page.shutdown()
screen.shutdown()

# ---- setupd: the answer against a managed radar's #135 mark ------------------------------
d = load("setupd_firsthealth", ROOT / "deploy" / "setupd.py")
hb = load("heartbeat_firsthealth", ROOT / "deploy" / "heartbeat.py")


def radar(give):
    t = tempfile.mkdtemp()
    d.GIVE_FLAG = os.path.join(t, "give")
    d.STATE_DIR = d.RUN_DIR = d.PRIVATE_DIR = t
    d.HEALTH_DEFAULT_MARK = os.path.join(t, "health-default-pending")
    hb.STATE_DIR = os.path.join(t, "relay")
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
        return "key"
    hb.load_key = fake_key
    hb.unit_id = lambda k: "UNITIDTEST0000"
    d._heartbeat = lambda: hb
    if give:
        open(d.GIVE_FLAG, "w").write("1\n")
    set_claimed(False)
    d.ensure_claim_code()


def set_claimed(on):
    with open(os.path.join(d.STATE_DIR, "setup.json"), "w") as f:
        json.dump({"claimed": bool(on)}, f)


def config():
    try:
        with open(hb.CONFIG) as f:
            return json.load(f)
    except OSError:
        return None


radar(give=True)
check(os.path.exists(d.HEALTH_DEFAULT_MARK), "a new managed radar is marked (#135)")
d.set_health_report(False)            # its owner unticked, saved before the claim
set_claimed(True)
st = d.health_status()
d.health_default_apply()
check(st["enabled"] is False and config() == {"enabled": False},
      "a managed radar unticked at first setup stays off once claimed")
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "   and the mark is dropped, changing nothing")

radar(give=True)
d.set_health_report(True)
set_claimed(True)
check(d.health_status()["enabled"] is True and config() == {"enabled": True} and os.path.exists(hb.KEY_PATH),
      "a managed radar left ticked is on, with its key")

radar(give=True)                      # a save that failed: nothing claimed, the mark waits
d.health_default_apply()
check(config() is None and os.path.exists(d.HEALTH_DEFAULT_MARK),
      "a managed radar whose answer couldn't be saved is not set up, so nothing turns on")

radar(give=True)                      # switched later in Device setup: claimed first, answered after
set_claimed(True)
d.health_status()                     # the app's look turns them on (#135)
d.set_health_report(False)
d.health_default_apply()
check(config() == {"enabled": False}, "a managed radar claimed first, then unticked: off is kept")

radar(give=False)
check(not os.path.exists(d.HEALTH_DEFAULT_MARK), "a radar that isn't managed has no mark")
d.set_health_report(True)
set_claimed(True)
check(config() == {"enabled": True} and os.path.exists(hb.KEY_PATH) and d.health_status()["enabled"] is True,
      "not a managed radar, left ticked at first setup: on, with its key")
radar(give=False)
d.set_health_report(False)
set_claimed(True)
check(config() == {"enabled": False} and d.health_status()["enabled"] is False,
      "not a managed radar, unticked: off, saved as a choice")

# ---- every first setup asks, ticked, with the same words ----------------------------
WORDS = ("never your location, network or what flew overhead", "(from FlyItalyADSB)",
         "rounded to about 30 miles", "keeps nothing about who asked")


def flat(text):
    """Text as read: markup, escapes and runs of space gone."""
    t = re.sub(r"<[^>]+>", "", text)
    for a, b in (("&rsquo;", "\u2019"), ("\\u{2019}", "\u2019"), ("\\u2019", "\u2019"), ("'", "\u2019")):
        t = t.replace(a, b)
    return re.sub(r"\s+", " ", t).strip()


def words_ok(text):
    f = flat(text)
    return all(w in f for w in WORDS)


ui = (ROOT / "deploy" / "setup-ui.html").read_text()
m = re.search(r'<div id="claimBits".*?\n  </div>', ui, re.S)
bits = m.group(0) if m else ""
check(re.search(r'<input type="checkbox" id="claimHealth" checked>', bits) is not None,
      "setup page: the first-setup card asks, ticked")
check(words_ok(bits), "   with the words about what goes out")
check("body.healthReports = $('claimHealth').checked" in ui, "   and sends the answer with the claim")
check("$('claimHealthBits').classList.toggle('hide', !!hh && hh.available === false)" in ui,
      "   not on a radar whose hello says it has no health reporting")
check('id="claimHealthGiven"' in bits and "Untick to turn them off" in bits
      and "$('claimHealthGiven').classList.toggle('hide', !(hh && hh.given))" in ui,
      "   a managed radar's line, for a tickbox")
check("r.health && r.health.saved === false" in ui, "   and an answer that wasn't saved is said")
page_words = re.search(r'id="claimHealthBits">\s*<label>Health reports</label>\s*<p class="note">(.*?)</p>', ui, re.S)
card = re.search(r"<h2>Health reports</h2>\s*<p class=\"note\">(.*?)</p>", ui, re.S)
check(card is not None and page_words is not None and flat(card.group(1)) == flat(page_words.group(1)),
      "   the same words as the Health reports card")

idx = (ROOT / "index.html").read_text()
check("deviceView === 'healthAsk'" in idx and "let firstHealth = true;" in idx and "firstHealth = true; deviceMsg = ''; deviceView = 'healthAsk'" in idx,
      "screen: first setup's password step asks first, on pre-selected each time")
check("act === 'set-password' && firstSetup && !(offer && offer.available === false)" in idx
      and "const offer = deviceStatus && deviceStatus.firstHealth;" in idx,
      "   unless the radar says it has no health reporting, whatever /onboard/health answered")
check("healthReports: firstHealth" in idx and "'/onboard/password'" in idx, "   and sends the answer with the password")
check("hs.saved === false" in idx, "   and an answer that wasn't saved is said")
check("HEALTH_GIVEN_LINE + ' Tap to turn them off; '" in idx and "Untick" not in idx[idx.index("const HEALTH_GIVEN_LINE"):][:300],
      "   a managed radar's line, for a tap")
consent = re.search(r"const HEALTH_CONSENT = '([^']*)'", idx)
check(consent is not None and words_ok(consent.group(1)), "   with the words about what goes out")
check(idx.count("esc(HEALTH_CONSENT)") >= 2, "   the same words in the question and the Device setup row")

rs = (ROOT / "ios" / "StratoScan" / "Setup" / "RadarSetup.swift").read_text()
rv = (ROOT / "ios" / "StratoScan" / "Setup" / "RadarSetupView.swift").read_text()
conn = rs[rs.index("private func connect()"):rs.index("func answerHealth()")]
claimf = rs[rs.index("private func claim()"):rs.index("/// A radar this phone claimed earlier")]
check("@Published var sendHealthReports = true" in rs and "if first.health?.available == true" in conn
      and "step = .health" in conn and '"claim"' not in conn,
      "app: a radar it sets up is asked, on pre-selected, before the claim")
check('body["healthReports"] = sendHealthReports' in claimf and 'api("POST", "claim", body)' in claimf,
      "   and the answer goes with the claim")
check('"health"' not in rs.replace('"health_unsaved"', ""), "   never as a call of its own after it")
check('e.code == "health_unsaved"' in claimf and "step = .health" in claimf and "r.health?.saved == false" in claimf,
      "   an answer not saved asks again; one the radar couldn't keep is said")
check("case .health: healthStep" in rv and 'Toggle("Send health reports", isOn: $setup.sendHealthReports)' in rv
      and "setup.answerHealth()" in rv, "   on a step of its own")
check("Switch them off here" in rv and "Untick" not in rv, "   a managed radar's line, for a switch")
app_words = re.search(r'static let healthConsent = "([^"]*)"', rv)
check(app_words is not None and words_ok(app_words.group(1)), "   with the words about what goes out")
check(consent is not None and app_words is not None and page_words is not None
      and flat(app_words.group(1)) == flat(consent.group(1)) == flat(page_words.group(1)),
      "the app, the screen and the setup page say the very same words")

priv = (ROOT / "docs" / "privacy.md").read_text()
check("asked at first setup" in priv and "on pre-selected" in priv and "on from its first setup" in priv,
      "the privacy page says first setup asks, on pre-selected, and a managed radar has them on from it")
readme = (ROOT / "README.md").read_text()
check("asked at first setup, on pre-selected" in readme, "the README says so")
managed = (ROOT / "docs" / "managed-radars.md").read_text()
check("First setup (#136)" in managed, "the managed radar steps say the question shows ticked")

print("\n%d failure(s)" % fails)
sys.exit(1 if fails else 0)
