#!/usr/bin/env python3
"""Who may use the on-screen setup listener, 127.0.0.1:8090 (security review
2026-11-03, SR-11, with SR-49).

It used to answer anything on the radar that could reach loopback, with no
credential: a new admin password, a factory reset, another WiFi network, a
tailnet join. Now:
  - only the kiosk's user, by the kernel's word (/proc/net/tcp), and only by
    the radar's own names;
  - a change only from the kiosk page's own origin;
  - on a radar not yet set up, every change carries the screen's code;
  - on one that is, nothing asks for the admin password (#112, 2026-12-05,
    the owner's rule: nothing done on the radar itself does). Until then a
    new password, another WiFi network, a tailnet, the public page and
    pairing needed it. With that gone, the boundary below IS the protection,
    so it is pinned here: who may connect, and that nothing forwards here.

Run: python3 tests/test_onboard_access.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import sys
import re
import tempfile
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("ss_onboard", ROOT / "deploy" / "setup-server.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)

fails = 0


def check(cond, msg):
    global fails
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        fails += 1


tmp = tempfile.mkdtemp()
ss.STATE_DIR = tmp
ss.STATE_FILE = os.path.join(tmp, "setup.json")
ss.CLAIM_FILE = os.path.join(tmp, "claim-code")
with open(ss.CLAIM_FILE, "w") as f:
    f.write("K7Q2XM\n")

KIOSK, OTHER = 1000, 61234          # the kiosk's uid; a DynamicUser service's
caller = {"uid": KIOSK}
ss.peer_uid = lambda peer, local, tables=None: caller["uid"]
ss.kiosk_uid = lambda: KIOSK

verbs = []


def fake_setupd(verb, params=None, timeout=120):
    verbs.append(verb)
    return {"ok": True, "result": {"verb": verb}}


ss.call_setupd = fake_setupd
ss._onboard_probe = lambda: ({"ok": False}, None, None)
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.actual_location = lambda: None
ss.actual_airport = lambda: None


def reset_throttle():
    """As after a restart: nothing in memory (and nothing signed in on disk)."""
    ss._fail.clear()
    getattr(ss, "_good", {}).clear()
    if hasattr(ss, "_good_state"):
        ss._good_state.update(loaded=False, salt=None)
    good = os.path.join(tmp, getattr(ss, "GOOD_FILE", "-"))
    if os.path.exists(good):
        os.unlink(good)
    ss._fail_all.update(count=0, until=0.0, window=ss.time.time(), last=ss.time.time())


def set_state(st):
    with open(ss.STATE_FILE, "w") as f:
        json.dump(st, f)


srv = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]


def ask(method, path, body=None, uid=KIOSK, host="127.0.0.1:8090",
        origin="http://localhost", claim=None, extra=None):
    caller["uid"] = uid
    h = {"Host": host, "Content-Type": "application/json"}
    if origin:
        h["Origin"] = origin
    if claim:
        h["X-StratoScan-Claim"] = claim
    h.update(extra or {})
    data = json.dumps(body).encode() if body is not None else None
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
    c.request(method, path, body=data, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw or b"{}"), r
    except ValueError:
        return r.status, {}, r


def claimed():
    return bool(ss.load_state().get("claimed"))


# ---- the kernel's word: only the kiosk's user --------------------------------
set_state({"schema": 1, "claimed": False})
reset_throttle()
code, body, _ = ask("GET", "/onboard", uid=OTHER, origin=None)
check(code == 403 and "claimCode" not in body,
      "another program on the radar (the gateway, say) can't read the claim code")
code, body, _ = ask("GET", "/onboard", origin=None)
check(code == 200 and body.get("claimCode") == "K7Q2XM", "the kiosk still reads it")
verbs.clear()
code, _, _ = ask("POST", "/onboard/password", {"password": "hunter2hunter2"}, uid=OTHER, claim="K7Q2XM")
check(code == 403 and not claimed(), "another program can't set the password, even with the code")
code, _, _ = ask("POST", "/onboard/reset", {"confirm": "ERASE"}, uid=OTHER, claim="K7Q2XM")
check(code == 403 and "reset_full" not in verbs, "or erase the radar")
code, _, _ = ask("POST", "/onboard/remote/start", {"hostname": "x"}, uid=None, claim="K7Q2XM")
check(code == 403 and not verbs, "a caller the kernel can't name is refused, not guessed")
code, _, _ = ask("OPTIONS", "/onboard/password", uid=OTHER)
check(code == 403, "nor answered a preflight")

# ---- the radar's own names and the page's own origin --------------------------
code, _, _ = ask("GET", "/onboard", host="attacker.example:8090", origin=None)
check(code == 403, "a request by another site's name (DNS rebinding) is refused")
code, _, _ = ask("GET", "/onboard", host="localhost:8090", origin=None)
check(code == 200, "localhost:8090 is the radar's own name")
code, _, _ = ask("POST", "/onboard/name", {"name": "Den"}, origin="http://localhost:8504", claim="K7Q2XM")
check(code == 403, "a change from another loopback page (tar1090's port) is refused")
code, _, _ = ask("POST", "/onboard/name", {"name": "Den"}, origin=None, claim="K7Q2XM")
check(code == 403, "and one with no origin at all")
check(not ss.OnboardHandler._origin_ok("http://127.0.0.1:8085")
      and ss.OnboardHandler._origin_ok("http://localhost"),
      "only the kiosk page's origin is echoed back to the browser (SR-49)")
code, _, r = ask("OPTIONS", "/onboard/password")
check(code == 204 and "X-StratoScan-Claim" in (r.getheader("Access-Control-Allow-Headers") or ""),
      "the kiosk's preflight allows the code's header")

# ---- not yet set up: the screen's code on every change ----------------------------
verbs.clear()
code, body, _ = ask("POST", "/onboard/password", {"password": "hunter2hunter2"})
check(code == 403 and body["error"]["code"] == "claim_required" and not claimed(),
      "unclaimed: setting the password without the screen's code is refused")
code, _, _ = ask("POST", "/onboard/password", {"password": "hunter2hunter2"}, claim="WRONG1")
check(code == 403 and not claimed(), "and with a wrong code")
code, _, _ = ask("POST", "/onboard/wifi/connect", {"ssid": "x", "psk": "y"})
check(code == 403 and "wifi_connect" not in verbs, "unclaimed: joining a network needs the code too")
code, _, _ = ask("POST", "/onboard/wifi/scan", {})
check(code == 200 and "wifi_scan" in verbs, "a scan changes nothing and needs no code")
reset_throttle()
code, _, _ = ask("POST", "/onboard/password", {"password": "hunter2hunter2"}, claim="k7q2xm")
check(code == 200 and claimed(), "with the code (any case), the screen claims the radar")

# ---- set up: the screen is the owner, and asks no password (#112, 2026-12-05) -----
reset_throttle()
verbs.clear()
ss.SCREEN_CHANGES_MAX = 50
ss.start_join = lambda ssid, psk, h=None, hidden=False, delay=0: (verbs.append("wifi_connect"), None)[1]
for path, b, verb, want in (("/onboard/wifi/connect", {"ssid": "x", "psk": "y"}, "wifi_connect", 202),
                            ("/onboard/remote/start", {"hostname": "x"}, "tailscale_login_start", 200),
                            ("/onboard/remote/funnel", {"enabled": True}, "tailscale_funnel", 200),
                            ("/onboard/pair", {"action": "start"}, "pair_start", 200),
                            ("/onboard/pair", {"action": "remove", "phone": "p1"}, "pair_remove", 200)):
    verbs.clear()
    code, body, _ = ask("POST", path, b)
    check(code == want and verb in verbs, f"claimed: {path} {b.get('action', '')} goes ahead with no admin password ({code})")
    verbs.clear()
    code, _, _ = ask("POST", path, dict(b, adminPassword="nope-nope"))
    check(code == want and verb in verbs, f"   and a stray wrong adminPassword in the body is ignored ({code})")
code, _, _ = ask("POST", "/onboard/password", {"password": "newpassword1"})
check(code == 200 and ss.verify_password("newpassword1", ss.load_state()["password"]),
      "claimed: the screen sets a new admin password with no proof")
tok = ss.new_session()
code, _, _ = ask("POST", "/onboard/password", {"password": "newpassword2", "adminPassword": "wrong"})
check(code == 200 and ss.verify_password("newpassword2", ss.load_state()["password"]) and not ss.valid_session(tok),
      "   a stray adminPassword is ignored, and every setup page session is signed out")
changes = [r["what"] for r in ss.load_state().get("screenChanges", [])]
check("Admin password changed" in changes and "Phone unpaired" in changes
      and isinstance(ss.load_state().get("screenPairWatch"), dict)
      and "Tailscale sign-in started" in changes and "Public page turned on" in changes
      and "WiFi network change started" in changes,
      "each such change is noted with its time, for the settings to list: %s" % changes)
code, body, _ = ask("GET", "/onboard", origin=None)
check(code == 200 and [r["what"] for r in body.get("screenChanges", [])][-1:] == ["Admin password changed"],
      "and /onboard lists them for the screen")

# ---- the log can't be flushed by harmless repeats (#112 final review) ---------------
ss.SCREEN_CHANGES_MAX = 10
st = ss.load_state()
st.pop("screenChanges", None)
st.pop("screenChangesDropped", None)
st.pop("screenPairWatch", None)
set_state(st)
funnel = {"on": False}


def funnel_setupd(verb, params=None, timeout=120):
    verbs.append(verb)
    if verb == "tailscale_status":
        return {"ok": True, "result": {"funnel": funnel["on"]}}
    if verb == "tailscale_funnel":
        funnel["on"] = bool(params.get("enabled"))
        return {"ok": True, "result": {"enabled": funnel["on"]}}
    if verb == "pair_status":
        return {"ok": True, "result": {"phones": [dict(p) for p in phones], "offer": offer["now"]}}
    if verb == "pair_start":
        offer["now"] = {"link": "https://relay.example.com/p", "expires": 0}
        return {"ok": True, "result": offer["now"]}
    if verb == "pair_cancel":
        offer["now"] = None
        return {"ok": True, "result": {}}
    return {"ok": True, "result": {"verb": verb}}


phones = [{"id": "p-owner", "name": "Owner's phone"}]
offer = {"now": None}
ss.call_setupd = funnel_setupd
ss.dress_offer = lambda o: o
ask("POST", "/onboard/remote/funnel", {"enabled": False})
check(ss.load_state().get("screenChanges") in (None, []),
      "turning off a public page that was already off is not noted")
ask("POST", "/onboard/remote/start", {"hostname": "x"})
for _ in range(12):
    ask("POST", "/onboard/remote/funnel", {"enabled": True})
    ask("POST", "/onboard/remote/funnel", {"enabled": False})
    ask("POST", "/onboard/pair", {"action": "start"})
    ask("POST", "/onboard/pair", {"action": "cancel"})
    ask("GET", "/onboard/pair", origin=None)
code, body, _ = ask("GET", "/onboard", origin=None)
shown = [r["what"] for r in body.get("screenChanges", [])]
check("Tailscale sign-in started" in shown,
      "a Tailscale sign-in stays listed however many changes follow it: %s" % shown)
check(not [w for w in shown if "Pairing" in w or "paired" in w],
      "a pairing code shown and canceled, with no phone pairing, is not noted as a pairing")
rows = body.get("screenChanges", [])
check(len(shown) == len(set(shown)) == 3 and body.get("screenChangesHidden") == 0
      and max(r.get("times") or 1 for r in rows) == 12,
      "repeats take no new lines: each change is one line with its count (%r)" % rows)
ask("POST", "/onboard/pair", {"action": "start"})
phones.append({"id": "p-new", "name": "Someone's phone"})
offer["now"] = None      # the relay spent the code
ask("GET", "/onboard/pair", origin=None)
for _ in range(12):
    ask("POST", "/onboard/remote/funnel", {"enabled": True})
    ask("POST", "/onboard/remote/funnel", {"enabled": False})
code, body, _ = ask("GET", "/onboard", origin=None)
shown = [r["what"] for r in body.get("screenChanges", [])]
check("Phone paired: Someone's phone" in shown and "Tailscale sign-in started" in shown,
      "a phone that paired with the screen's code is noted when it pairs, and stays listed: %s" % shown)
check(not isinstance(ss.load_state().get("screenPairWatch"), dict), "and the watch ends with the code")
st = ss.load_state()
st.pop("screenChanges", None)
set_state(st)
ss.note_screen_change("Public page turned off")
ss.note_screen_change("Public page turned off")
rows = ss.screen_changes(ss.load_state())
check(len(rows) == 1 and rows[0].get("times") == 2, "the same change twice is one line, counted")
st = ss.load_state()
st.pop("screenChanges", None)
set_state(st)
ss.note_screen_change("Tailscale sign-in started", key=True)
for i in range(14):
    ss.note_screen_change("Phone unpaired %d" % i)
st = ss.load_state()
rows = ss.screen_changes(st)
check(rows[0]["what"] == "Tailscale sign-in started" and len(rows) == 1 + ss.SCREEN_CHANGES_SHOWN
      and ss.screen_changes_hidden(st) == 15 - len(rows),
      "different changes past the limit push out plain lines first, and every line not shown is counted (%d)"
      % ss.screen_changes_hidden(st))
ss.call_setupd = fake_setupd

# The boundary still refuses everything that is not the kiosk page, set up or not.
for label, kw, want in (("another user's program (a DynamicUser service)", {"uid": OTHER}, 403),
                        ("root (setupd, Tailscale)", {"uid": 0}, 403),
                        ("another site's name (DNS rebinding)", {"host": "evil.example"}, 403),
                        ("another site's name on this port", {"host": "evil.example:8090"}, 403),
                        ("the radar's name on the gateway's port", {"host": "127.0.0.1:8085"}, 403)):
    verbs.clear()
    code, _, _ = ask("POST", "/onboard/pair", {"action": "start"}, **kw)
    check(code == want and not verbs, f"claimed: pairing from {label} is refused ({code})")
for label, origin in (("the gateway's loopback page", "http://localhost:8085"), ("no Origin at all", None),
                      ("an https origin", "https://localhost")):
    verbs.clear()
    code, body, _ = ask("POST", "/onboard/password", {"password": "attacker-pass"}, origin=origin)
    check(code == 403 and body.get("error", {}).get("code") == "bad_origin" and not verbs
          and ss.verify_password("newpassword2", ss.load_state()["password"]),
          f"claimed: a password change from {label} is refused as bad_origin")
verbs.clear()
caller["uid"] = KIOSK
c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=10)
c.request("POST", "/onboard/password", body=b'{"password": "attacker-pass"}',
          headers={"Host": "127.0.0.1:8090", "Origin": "http://localhost", "Content-Type": "text/plain"})
r = c.getresponse(); r.read(); c.close()
check(r.status == 415 and ss.verify_password("newpassword2", ss.load_state()["password"]),
      "and a plain-text POST (one a browser sends without asking first) is refused, 415")

# The panel's everyday settings still need nothing, and erasing stays open.
verbs.clear()
code, _, _ = ask("POST", "/onboard/name", {"name": "Den"})
check(code == 200, "claimed: the panel names the radar with no password")
code, body, _ = ask("POST", "/onboard/use", {"use": "flights"})
check(code == 200 and body["result"] == {"use": "flights"} and ss.load_state().get("use") == "flights",
      "and says what it is for (#242)")
code, _, _ = ask("POST", "/onboard/use", {"use": "aircraft"}, uid=OTHER)
check(code == 403 and ss.load_state().get("use") == "flights", "which another program on the radar can't")
code, _, _ = ask("POST", "/onboard/use", {"use": "aircraft"}, origin="http://localhost:8085")
check(code == 403 and ss.load_state().get("use") == "flights", "nor another loopback page")
code, _, _ = ask("POST", "/onboard/radios", {"1090": True})
check(code == 200 and "set_radios" in verbs, "and switches its radios")
# Health reports, from the screen too (2026-12-11): since #128 they bring the
# network's aircraft. On or off only, and the change is listed as made here.
verbs.clear()
code, _, _ = ask("POST", "/onboard/health", {"enabled": True})
check(code == 200 and verbs == ["set_health_report"], "and turns health reports on")
check(any(r.get("what") == "Health reports turned on" and r.get("key")
          for r in ss.load_state().get("screenChanges") or []),
      "and the settings list that as a change made on this screen")
verbs.clear()
verbs.clear()
code, _, _ = ask("POST", "/onboard/health", {"enabled": "yes"})
check(code == 400 and not verbs, "but only with true or false")
code, _, _ = ask("POST", "/onboard/health", {"enabled": False})
check(code == 200 and verbs == ["fleet_status", "set_health_report"], "and off, outside a fleet")
verbs.clear()
_plain = ss.call_setupd
ss.call_setupd = lambda verb, params=None, timeout=120: (verbs.append(verb), {"ok": True, "result": (
    {"available": True, "fleet": {"name": "Family"}} if verb == "fleet_status" else {"verb": verb})})[1]
code, body, _ = ask("POST", "/onboard/health", {"enabled": False})
check(code == 409 and body["error"]["code"] == "in_fleet" and "set_health_report" not in verbs,
      "but not off while in a fleet, whose administrator relies on them")
ss.call_setupd = _plain
verbs.clear()
code, body, _ = ask("GET", "/onboard/health")
check(code == 200 and verbs == ["health_status"], "and reads whether they are on")
code, _, _ = ask("POST", "/onboard/reboot", {})
check(code == 400 and "reboot" not in verbs, "restarting still needs the screen's confirm word")
code, _, _ = ask("POST", "/onboard/reset", {})
check(code == 400 and "reset_full" not in verbs, "and erasing does too")
code, _, _ = ask("POST", "/onboard/reset", {"confirm": "ERASE"})
check(code == 200 and "reset_full" in verbs, "claimed: Erase everything works without the password (the way back)")
reset_throttle()

# ---- the LAN's failures never hold up the screen (SR-25 follow-up) -------------------
# A neighbor failing /setup sign-ins from many addresses raises the global
# backstop. The kernel has already said this caller is the kiosk, so the
# screen keeps only its own count: a right code or password still works.
def flood():
    for i in range(ss.FAIL_ALL_LIMIT + 10):
        ss.note_failure("192.168.1.%d" % (100 + i % 100))


set_state({"schema": 1, "claimed": False})
reset_throttle()
flood()
verbs.clear()
code, _, _ = ask("POST", "/onboard/name", {"name": "Den"}, claim="K7Q2XM")
check(code == 200, "unclaimed, after a LAN flood: the screen still names the radar with its code (%s)" % code)
code, _, _ = ask("POST", "/onboard/wifi/connect", {"ssid": "x", "psk": "y"}, claim="K7Q2XM")
check(code == 202 and "wifi_connect" in verbs, "and joins a network (%s)" % code)
code, _, _ = ask("POST", "/onboard/password", {"password": "hunter2hunter2"}, claim="K7Q2XM")
check(code == 200 and claimed(), "and claims it (%s)" % code)
# Claimed, after a restart (nothing in memory), during a flood.
reset_throttle()
flood()
code, _, _ = ask("POST", "/onboard/wifi/connect", {"ssid": "x", "psk": "y"})
check(code == 202, "claimed, after a restart and a LAN flood: the screen still joins a network (%s)" % code)
check(ss._fail_all["count"] == ss.FAIL_ALL_LIMIT + 10,
      "and the screen's tries don't add to the LAN's count")

# A code from before setupd restarted is stale, not a guess.
set_state({"schema": 1, "claimed": False})
reset_throttle()
getattr(ss, "_codes_seen", []).clear()
code, _, _ = ask("GET", "/onboard", origin=None)          # the screen is shown K7Q2XM
with open(ss.CLAIM_FILE, "w") as f:
    f.write("P4W9RT\n")                                  # setupd restarted: a new code
for _ in range(8):
    code, body, _ = ask("POST", "/onboard/name", {"name": "Den"}, claim="K7Q2XM")
check(code == 403 and body["error"]["code"] == "claim_required",
      "a change with the previous code is refused, asking the page to fetch the new one (%s)" % code)
code, _, _ = ask("POST", "/onboard/name", {"name": "Den"}, claim="P4W9RT")
check(code == 200, "and is not counted as a guess: the new code works at once (%s)" % code)
for i in range(8):
    code, _, _ = ask("POST", "/onboard/name", {"name": "Den"}, claim="ZZZZ%02d" % i)
check(code == 429, "real wrong codes are still slowed down (%s)" % code)
with open(ss.CLAIM_FILE, "w") as f:
    f.write("K7Q2XM\n")

# ---- pairing a phone, on a claimed radar (#112, 2026-12-05) ----------------------------
set_state({"schema": 1, "claimed": True, "password": ss.hash_password("hunter2hunter2")})
reset_throttle()
verbs.clear()
for action in ("start", "remove"):
    code, body, _ = ask("POST", "/onboard/pair", {"action": action, "phone": "p1"})
    check(code == 200 and verbs, f"claimed: pair {action} asks no admin password")
    verbs.clear()
code, _, _ = ask("POST", "/onboard/pair", {"action": "cancel"})
check(code == 200 and "pair_cancel" in verbs, "canceling a pairing needs nothing")
code, _, _ = ask("GET", "/onboard/pair", origin=None)
check(code == 200, "nor does its status")

# ---- an erase forgets which devices signed in -------------------------------------------
reset_throttle()
ss.note_success("192.168.1.23")
code, _, _ = ask("POST", "/onboard/reset", {"confirm": "ERASE"})
check(code == 200 and not os.path.exists(os.path.join(tmp, getattr(ss, "GOOD_FILE", "-"))) and not ss._good,
      "Erase everything leaves the next owner's devices as strangers to the throttle")

# ---- what keeps tar1090's pages off this listener (SR-49) ---------------------------------
# tar1090 is served on the kiosk page's own origin, so the origin check can't
# tell them apart; its CSP's connect-src, which leaves :8090 out, does.
conf = (ROOT / "deploy" / "88-stratoscan-tar1090.conf").read_text()
import re as _re
m = _re.search(r"connect-src ([^;\"]*)", conf)
check(bool(m) and "8090" not in m.group(1) and "*" not in m.group(1)
      and "localhost:" not in m.group(1) and "127.0.0.1:" not in m.group(1),
      "tar1090's connect-src can't reach the on-screen listener")
src = (ROOT / "deploy" / "setup-server.py").read_text()
check("tar1090's pages and the public gateway's (SR-49)" not in src,
      "and the origin check no longer claims to be what does it")

# ---- the kiosk page's side ------------------------------------------------------------
page = (ROOT / "index.html").read_text()
fn = page[page.index("async function deviceApi("):]
fn = fn[:fn.index("\n}\n")]
check("claim_required" in fn and "retried" in fn and "deviceApi('/onboard'" in fn,
      "the page fetches the current code and retries once when its code is stale")
tap = page[page.index("async function handlePhoneTap("):]
tap = tap[:tap.index("\n}\n")]
check("openKeyboard" not in tap and "action: 'start' }" in tap and "action: 'remove', phone: unpair }" in tap
      and "phoneConfirm !== unpair" in tap,
      "pairing asks no password; unpairing still takes a second tap on the same row")

# ---- the boundary, now the whole of the protection (#112, 2026-12-05) -------------------
DEPLOY = ROOT / "deploy"
check("adminProof" not in page and "adminPassword" not in page,
      "the kiosk page asks for the admin password nowhere")
check(ss.ONBOARD_LISTEN[0] == "127.0.0.1", "the on-screen listener is bound to loopback")
check(not hasattr(ss, "ONBOARD_OWNER_ONLY") and "adminPassword" not in src[src.index("class OnboardHandler"):],
      "and reads no admin password from the screen")
confs = {f.name: f.read_text() for f in DEPLOY.glob("*.conf")}
check(not [n for n, t in confs.items() if re.search(r'"port"\s*=>\s*8090', t)],
      "no lighttpd conf proxies to 8090")
ports = sorted(int(p) for t in confs.values() for p in re.findall(r'"port"\s*=>\s*(\d+)', t))
check(ports and all(8081 <= p <= 8089 for p in ports), "lighttpd proxies only to 8081-8089: %s" % ports)
fgw = (DEPLOY / "funnel-gateway.py").read_text()
check(re.search(r'^UPSTREAM = "http://127\.0\.0\.1:80"$', fgw, re.M) is not None
      and re.search(r'^LISTEN = \("127\.0\.0\.1", 8085\)$', fgw, re.M) is not None and "8090" not in fgw.split("STATS_LISTEN")[0],
      "the public gateway listens on 8085 and forwards only to port 80")
sd = (DEPLOY / "setupd.py").read_text()
fun = sd[sd.index("def tailscale_funnel("):]
fun = fun[:fun.index("\ndef ")]
check("127.0.0.1:8085" in fun and "8090" not in fun, "Tailscale's serve and funnel point at the gateway, 8085")
setlocal = [f.name for f in DEPLOY.rglob("*") if f.is_file()
            and re.search(r"route_localnet\s*=\s*1|1\s*>\s*\S*route_localnet", f.read_text(errors="replace"))]
check(not setlocal, "nothing sets route_localnet, so no outside packet can be routed to 127.0.0.1: %s" % setlocal)
nft = "".join(f.read_text() for f in DEPLOY.glob("*.nft"))
check("8090" not in nft, "and no nft rule redirects to 8090")
kiosk = (DEPLOY / "stratoscan-kiosk.service").read_text()
execs = [l for l in kiosk.splitlines() if l.startswith("ExecStart=")]
check(len(execs) == 1 and "--remote-debugging" not in kiosk and "--remote-allow-origins" not in kiosk,
      "the kiosk browser has no remote debugging port, which would let any local user drive it as its user")
wake = (DEPLOY / "wake-listener.py").read_text()
check(not re.search(r"^\s*(import|from)\s+(urllib\.request|http\.client|socket|requests|aiohttp)\b", wake, re.M)
      and "urlopen" not in wake and "HTTPConnection" not in wake and "create_connection" not in wake,
      "wake-listener, which the LAN reaches and which runs as the kiosk user, has no HTTP client to pass a request on")
pp = (DEPLOY / "photo-proxy.py").read_text()
# Every answer goes through one _send, which always adds nosniff and a policy
# that runs nothing. What it sends is JSON, the QR code the service drew
# itself, or a type's picture (#216) whose type and first bytes both say it is
# a JPEG, PNG or WebP (image_kind): never a page.
send = pp.split("    def _send(", 1)[1].split("\n    def ", 1)[0] if "    def _send(" in pp else ""
sent = re.findall(r'self\._send\(\d+, "([^"]+)"', pp)
check(pp.count('send_header("Content-Type"') == 1 and 'self.send_header("Content-Type", ctype)' in send
      and '"X-Content-Type-Options", "nosniff"' in send and "sandbox" in send
      and set(sent) == {"application/json", "image/svg+xml"}
      and re.search(r'IMAGE_TYPES = \{"image/jpeg": "\.jpg", "image/png": "\.png", "image/webp": "\.webp"\}', pp)
      and "self._send(200, ctype, body" in pp and "image_kind(" in pp,
      "the photo proxy, which passes a third party's answer onto the kiosk's origin, sends JSON or a checked image, always with nosniff, never as a page")
check("connect-src 'self'" in ss.SECURITY_HEADERS.get("Content-Security-Policy", ""),
      "the setup page, also served on the kiosk's origin, may fetch only from its own origin, never :8090")

# ---- peer_uid reads the kernel's table ----------------------------------------------
tbl = os.path.join(tmp, "tcp")
tbl6 = os.path.join(tmp, "tcp6")
with open(tbl, "w") as f:
    f.write("  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode\n"
            "   0: 0100007F:1F9A 00000000:0000 0A 00000000:00000000 00:00000000 00000000   997        0 1 1\n"
            "   1: 0100007F:1F9A 0100007F:D431 01 00000000:00000000 00:00000000 00000000   997        0 2 1\n"
            "   2: 0100007F:D431 0100007F:1F9A 01 00000000:00000000 00:00000000 00000000  1000        0 3 1\n")
with open(tbl6, "w") as f:
    f.write("  sl  local_address                         remote_address                        st\n"
            "   0: 0000000000000000FFFF00000100007F:D432 0000000000000000FFFF00000100007F:1F9A 01"
            " 00000000:00000000 00:00000000 00000000   33        0 4 1\n")
spec2 = importlib.util.spec_from_file_location("ss_peer", ROOT / "deploy" / "setup-server.py")
real = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(real)
for fn in ("peer_uid", "detect_kiosk_user"):
    if not hasattr(real, fn):     # before SR-11
        setattr(real, fn, lambda *a, **k: "missing")
if sys.byteorder == "little":
    check(real.peer_uid(("127.0.0.1", 0xD431), ("127.0.0.1", 8090), (tbl, tbl6)) == 1000,
          "peer_uid: the client's end of the connection names its user (not the server's own row)")
    check(real.peer_uid(("127.0.0.1", 0xD432), ("127.0.0.1", 8090), (tbl, tbl6)) == 33,
          "peer_uid: a dual-stack client's end is found in tcp6")
check(real.peer_uid(("127.0.0.1", 0xD433), ("127.0.0.1", 8090), (tbl, tbl6)) is None,
      "peer_uid: a connection not in the table is None")
check(real.peer_uid(("127.0.0.1", 1), ("127.0.0.1", 8090), ("/nonexistent",)) is None,
      "peer_uid: no table, no answer")
conf = os.path.join(tmp, "lightdm.conf")
with open(conf, "w") as f:
    f.write("[Seat:*]\n#autologin-user=\nautologin-user=<user>\n")
os.environ.pop("STRATOSCAN_KIOSK_USER", None)
check(real.detect_kiosk_user([conf]) == "<user>", "the kiosk's user is the display manager's autologin user")

srv.shutdown()
print("onboard access checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
