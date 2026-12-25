#!/usr/bin/env python3
"""A given radar gets its public address with nothing typed (#48, 2026-12-05).

The owner's decision: "use my tailscale account, move #48 up and build it",
for radars they give away only. A radar built from an image made for giving
(/etc/stratoscan/give) asks the relay, once it is set up and online, for a
one-time key to the owner's tailnet (tag:stratoscan), joins with it and turns
its public address on, gateway guard first. Every other radar is untouched.
The flag only asks: the relay decides (relay/test/tailnet.test.js).

This checks the radar's side with Tailscale and the relay faked: setupd's
tailnet_enrol and its schedule, that the key goes only to `tailscale up`,
the erase, net-watchdog's call, what the screen, the setup page and the app
are told, and the image switch.

Run: python3 tests/test_managed_public_address.py
"""
import contextlib
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0
KEY = "tskey-auth-kTESTKEY0123456789-notsecret"   # notsecret: a made-up key's shape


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


# ---- setupd: a fake radar ---------------------------------------------------------
d = load("setupd_give", ROOT / "deploy" / "setupd.py")
tmp = tempfile.mkdtemp()
d.GIVE_FLAG = os.path.join(tmp, "give")
d.ENROL_STATE = os.path.join(tmp, "tailnet-enrol.json")
d.STATE_DIR = tmp
d.RUN_DIR = tmp
d.LOCK = os.path.join(tmp, "setupd.lock")
setup_json = os.path.join(tmp, "setup.json")
boot = {"id": "boot-1"}
d._boot_id = lambda: boot["id"]

ts = {"state": "NeedsLogin", "funnel": False, "magicDnsName": ""}
d.tailscale_status = lambda: dict(ts)
ups, funnels = [], []
up_fail = {"code": None, "joined_anyway": False}


def fake_up(authkey, hostname, enable_funnel=False):
    ups.append((authkey, hostname, enable_funnel))
    if up_fail["code"]:
        if up_fail["joined_anyway"]:
            ts.update(state="Running", magicDnsName=f"{hostname}.tailnet-test.example")
        raise d.Err(up_fail["code"], "")
    ts.update(state="Running", funnel=True, magicDnsName=f"{hostname}.tailnet-test.example")
    return {"state": "Running", "magicDnsName": ts["magicDnsName"],
            "funnel": {"enabled": True, "publicUrl": f"https://{ts['magicDnsName']}"}}


def fake_funnel(enabled):
    funnels.append(enabled)
    ts["funnel"] = enabled
    return {"enabled": enabled}


d.tailscale_up = fake_up
d.tailscale_funnel = fake_funnel

relay_asks = []
relay = {"answer": {"state": "waiting", "hostname": "stratoscan-1a2b3c", "retry": 120}}


class FakePairing:
    class RelayError(Exception):
        pass

    @staticmethod
    def _call(method, path, payload=None):
        relay_asks.append((method, path, dict(payload)))
        a = relay["answer"]
        if a is None:
            raise FakePairing.RelayError("Could not reach the StratoScan service.")
        if payload.get("ask") == "key":
            return dict(a)
        return {"state": "joined" if payload.get("ask") == "joined" else "ok"}


d._pairing = lambda: FakePairing


def claim(yes=True):
    with open(setup_json, "w") as f:
        json.dump({"claimed": yes}, f)


def flag(on=True):
    if on:
        open(d.GIVE_FLAG, "w").write("1\n")
    elif os.path.exists(d.GIVE_FLAG):
        os.unlink(d.GIVE_FLAG)


def state():
    with open(d.ENROL_STATE) as f:
        return json.load(f)


def reset_radar():
    for p in (d.ENROL_STATE,):
        with contextlib.suppress(FileNotFoundError):
            os.unlink(p)
    relay_asks.clear(); ups.clear(); funnels.clear()
    ts.update(state="NeedsLogin", funnel=False, magicDnsName="")
    up_fail.update(code=None, joined_anyway=False)


check("tailnet_enrol" in d.VERBS and "tailnet_enrol_status" in d.VERBS, "setupd has the two verbs")
check("tailnet_enrol" not in d.MUTATING, "the quick 'nothing due' answer never holds the change lock")
src = (ROOT / "deploy" / "setupd.py").read_text()
enrol_src = src[src.index("def tailnet_enrol(now=None):"):src.index("def tailnet_enrol_status():")]
check("_take_state_lock(stack, ENROL_LOCK_WAIT_S)" in enrol_src and "with state_lock():" in enrol_src,
      "but the join and a Funnel retry are done under it")

# Not a give radar: nothing at all.
claim(True)
flag(False)
check(d.tailnet_enrol(now=1000) == {"state": "not_given"} and relay_asks == [] and not os.path.exists(d.ENROL_STATE),
      "a radar not built for giving never asks, and writes nothing")
check(d.tailnet_enrol_status() == {"state": "not_given"}, "and says so")

flag(True)
claim(False)
check(d.tailnet_enrol(now=1000)["state"] == "unclaimed" and relay_asks == [],
      "a give radar nobody has set up yet doesn't ask")

# Already on someone's own tailnet: never moved.
claim(True)
ts.update(state="Running", funnel=False, magicDnsName="radar.own-tailnet.example")
r = d.tailnet_enrol(now=1000)
check(r["state"] == "own_account" and relay_asks == [] and ups == [],
      "a radar already on a tailnet (its owner's own account) is never asked for or moved")
check(d.tailnet_enrol(now=5000)["state"] == "own_account" and relay_asks == [], "and it stays that way")

# Waiting for the owner's approval, with backoff.
reset_radar()
t0 = 10_000
r = d.tailnet_enrol(now=t0)
check(r["state"] == "waiting" and r["hostname"] == "stratoscan-1a2b3c", "no approval yet: waiting, under the relay's name")
check(relay_asks == [("POST", "/v1/unit/tailnet", {"v": 1, "ask": "key"})], "it asked the relay, signed, with the closed shape")
check(state()["next"] == t0 + d.ENROL_RETRY_S, "and asks again in two minutes at first")
check(d.tailnet_enrol(now=t0 + 60)["state"] == "waiting" and len(relay_asks) == 1, "not before")
d.tailnet_enrol(now=t0 + d.ENROL_EARLY_S + 1)
check(state()["next"] == t0 + d.ENROL_EARLY_S + 1 + d.ENROL_RETRY_LATE_S, "after half an hour, every fifteen minutes")
relay["answer"] = {"state": "busy", "retry": 3600}
d.tailnet_enrol(now=t0 + 3 * 3600)
check(state()["state"] == "unavailable" and state()["why"] == "busy" and state()["next"] == t0 + 3 * 3600 + 3600,
      "a longer wait from the relay is kept")
relay["answer"] = None
d.tailnet_enrol(now=t0 + 5 * 3600)
check(state()["state"] == "unavailable" and state()["why"] == "unreachable", "an unreachable relay is no failure, just later")

# Two weeks with no approval: stop, until a restart.
relay["answer"] = {"state": "waiting", "hostname": "stratoscan-1a2b3c", "retry": 120}
late = t0 + d.ENROL_GIVE_UP_S + 10
d.tailnet_enrol(now=late)
check(state()["state"] == "gave_up", "after two weeks unapproved it stops asking")
n = len(relay_asks)
check(d.tailnet_enrol(now=late + 86400)["state"] == "gave_up" and len(relay_asks) == n, "for the rest of this boot")
boot["id"] = "boot-2"
check(d.tailnet_enrol(now=late + 2 * 86400)["state"] == "waiting" and len(relay_asks) == n + 1,
      "and asks again, from the start, after a restart")
check(state()["firstAsk"] == late + 2 * 86400, "with its two weeks starting again")

# Approved: the key goes to tailscale up, and nowhere else.
reset_radar()
relay["answer"] = {"state": "issued", "key": KEY, "hostname": "stratoscan-1a2b3c", "expires": 99999}
out = io.StringIO()
with contextlib.redirect_stdout(out):
    r = d.tailnet_enrol(now=20_000)
check(ups == [(KEY, "stratoscan-1a2b3c", True)], "an issued key is joined with, under the relay's name, Funnel on")
check(r["state"] == "on" and state()["joined"] is True and state()["reported"] is True, "it is on, and told the relay")
check(relay_asks[-1] == ("POST", "/v1/unit/tailnet", {"v": 1, "ask": "joined", "name": "stratoscan-1a2b3c"}),
      "it reports the name Tailscale actually gave it (its first label only)")
check(KEY not in open(d.ENROL_STATE).read() and KEY not in out.getvalue() and "tskey" not in json.dumps(r),
      "the key is in neither its state, its log nor its answer")
n = len(relay_asks)
for k in range(5):
    d.tailnet_enrol(now=30_000 + k * 1000)
check(len(relay_asks) == n and len(ups) == 1, "once on and reported, it never asks again")
ts["funnel"] = False
d.tailnet_enrol(now=40_000)
check(funnels == [], "and never turns the public page back on after its owner turned it off")

# The relay didn't hear "joined": it keeps telling it, then stops.
reset_radar()
relay["answer"] = {"state": "issued", "key": KEY, "hostname": "stratoscan-1a2b3c"}
real_report = d._enrol_report_joined
lost = {"n": 1}


def flaky(st, now):
    if lost["n"]:
        lost["n"] -= 1
        st["next"] = now + d.ENROL_REPORT_RETRY_S
        return st
    return real_report(st, now)


d._enrol_report_joined = flaky
d.tailnet_enrol(now=50_000)
check(state()["state"] == "on" and not state().get("reported"), "a lost report is remembered")
d.tailnet_enrol(now=50_000 + d.ENROL_REPORT_RETRY_S)
check(state().get("reported") is True and len(ups) == 1, "and sent again, without joining again")
d._enrol_report_joined = real_report

# A failed join: the relay is told (it revokes the key), and it tries again soon.
reset_radar()
up_fail["code"] = "tailscale_up_failed"
with contextlib.redirect_stdout(io.StringIO()):
    r = d.tailnet_enrol(now=60_000)
check(r["state"] == "failed" and relay_asks[-1][2] == {"v": 1, "ask": "failed", "why": "tailscale_up_failed"},
      "a failed join is reported, with a short code")
check(state()["next"] == 60_000 + d.ENROL_RETRY_S, "and tried again in two minutes")

# Joined, but the gateway guard kept Funnel off: never public by accident.
reset_radar()
up_fail.update(code="funnel_guard_failed", joined_anyway=True)
with contextlib.redirect_stdout(io.StringIO()):
    r = d.tailnet_enrol(now=70_000)
check(r["state"] == "funnel_failed" and state()["joined"] and state()["reported"],
      "a refused guard leaves Funnel off; the join is reported, as its key is spent")
up_fail.update(code=None)
d.tailnet_enrol(now=70_000 + d.ENROL_RETRY_LATE_S)
check(funnels == [True] and state()["state"] == "on", "and Funnel is tried again later, through tailscale_funnel and its guard")

# Funnel failed, then its owner turned the page on by hand: on, and done; and
# once they turn it off, it stays off (2026-12-05 review).
reset_radar()
up_fail.update(code="funnel_guard_failed", joined_anyway=True)
with contextlib.redirect_stdout(io.StringIO()):
    d.tailnet_enrol(now=72_000)
up_fail.update(code=None)
d.VERBS["tailscale_funnel"]({"enabled": True})
check(state().get("byHand") is True, "the switch used by hand is recorded on a given radar")
d.tailnet_enrol(now=72_000 + d.ENROL_RETRY_LATE_S)
check(state()["state"] == "on" and "why" not in state() and funnels == [True],
      "a page turned on by hand after a failed Funnel reads on, and nothing more is done")
n = len(funnels)
d.VERBS["tailscale_funnel"]({"enabled": False})
for k in range(3):
    d.tailnet_enrol(now=80_000 + k * d.ENROL_RETRY_LATE_S)
check(funnels[n:] == [False] and state()["state"] == "on", "and turned off again by hand, it is never turned back on")
# The same, turned on by hand without the verb being seen (Funnel simply on).
reset_radar()
up_fail.update(code="funnel_guard_failed", joined_anyway=True)
with contextlib.redirect_stdout(io.StringIO()):
    d.tailnet_enrol(now=73_000)
up_fail.update(code=None)
ts["funnel"] = True
d.tailnet_enrol(now=73_000 + d.ENROL_RETRY_LATE_S)
check(state()["state"] == "on" and funnels == [], "Funnel found on reads on, whoever turned it on")

# Joined, and Tailscale not running just now (starting after a boot, or a
# failed status): the state stays, never "used" (2026-12-05 review).
reset_radar()
up_fail.update(code="funnel_guard_failed", joined_anyway=True)
with contextlib.redirect_stdout(io.StringIO()):
    d.tailnet_enrol(now=74_000)
up_fail.update(code=None)
ts["state"] = "Starting"
n = len(relay_asks)
d.tailnet_enrol(now=74_000 + d.ENROL_RETRY_LATE_S)
check(state()["state"] == "funnel_failed" and len(relay_asks) == n and ups == [ups[0]],
      "a joined radar whose Tailscale is starting keeps its state, asks for no key")
ts["state"] = "Running"
d.tailnet_enrol(now=74_000 + 2 * d.ENROL_RETRY_LATE_S)
check(state()["state"] == "on" and funnels == [True], "and carries on once it is running")

# Bad answers from the relay are never passed on to tailscale.
reset_radar()
relay["answer"] = {"state": "issued", "key": "not-a-key --ssh", "hostname": "stratoscan-1a2b3c"}
d.tailnet_enrol(now=80_000)
check(ups == [] and state()["state"] == "failed", "a key that doesn't look like one is refused")
reset_radar()
relay["answer"] = {"state": "issued", "key": KEY, "hostname": "Bad Name"}
d.tailnet_enrol(now=80_000)
check(ups == [] and state()["state"] == "failed", "and so is a name that isn't a hostname")

# The relay says no more keys for this id: asked again hourly, so an Allow
# again on /fleet reaches it (2026-12-05 review).
reset_radar()
relay["answer"] = {"state": "used"}
d.tailnet_enrol(now=90_000)
n = len(relay_asks)
d.tailnet_enrol(now=90_000 + 600)
check(state()["state"] == "used" and len(relay_asks) == n, "'used' waits an hour")
relay["answer"] = {"state": "issued", "key": KEY, "hostname": "stratoscan-1a2b3c"}
d.tailnet_enrol(now=90_000 + d.ENROL_USED_RETRY_S)
check(state()["state"] == "on" and len(ups) == 1, "and joins once the maintainer allows it again")

# Another change holding the lock: no key is asked for (2026-12-05 review).
reset_radar()
lockf = open(d.LOCK, "w")
import fcntl
fcntl.flock(lockf, fcntl.LOCK_EX)
d.tailnet_enrol(now=91_000)
check(relay_asks == [] and ups == [] and state()["next"] == 91_000 + d.ENROL_LOCK_RETRY_S,
      "with another change under way, no key is asked for; it looks again in a minute")
# A change that starts after the key arrived: the join waits for it.
import threading
real_call = FakePairing._call
held = {}


def call_then_hold(method, path, payload=None):
    out = real_call(method, path, payload)
    if payload.get("ask") == "key" and not held:
        fcntl.flock(lockf, fcntl.LOCK_EX)
        held["t"] = threading.Timer(1.0, lambda: fcntl.flock(lockf, fcntl.LOCK_UN))
        held["t"].start()
    return out


fcntl.flock(lockf, fcntl.LOCK_UN)
FakePairing._call = staticmethod(call_then_hold)
d.tailnet_enrol(now=91_000 + d.ENROL_LOCK_RETRY_S)
check(len(ups) == 1 and state()["state"] == "on" and [a[2]["ask"] for a in relay_asks] == ["key", "joined"],
      "a key that arrives during another change waits for it, and is not spent on 'busy'")
# Still busy when the wait runs out: reported, not joined.
reset_radar()
held.clear()
wait = d.ENROL_LOCK_WAIT_S
d.ENROL_LOCK_WAIT_S = 0


def call_then_keep(method, path, payload=None):
    out = real_call(method, path, payload)
    if payload.get("ask") == "key":
        fcntl.flock(lockf, fcntl.LOCK_EX)
    return out


FakePairing._call = staticmethod(call_then_keep)
with contextlib.redirect_stdout(io.StringIO()):
    d.tailnet_enrol(now=92_000)
check(ups == [] and state()["state"] == "failed" and relay_asks[-1][2] == {"v": 1, "ask": "failed", "why": "busy"},
      "still busy when the wait runs out: the key is given back, and it tries again soon")
fcntl.flock(lockf, fcntl.LOCK_UN)
lockf.close()
FakePairing._call = staticmethod(real_call)
d.ENROL_LOCK_WAIT_S = wait

# One step at a time: a second call while one is under way asks nothing.
reset_radar()
d._enrol_write({"state": "connecting", "hostname": "stratoscan-1a2b3c", "firstAsk": 1, "at": 93_000})
d._enrol_step.acquire()
try:
    r = d.tailnet_enrol(now=93_100)
finally:
    d._enrol_step.release()
check(r["state"] == "connecting" and relay_asks == [] and ups == [],
      "a step already under way is answered with its state, and no second key is asked for")

# Unavailable for two weeks: it stops, as waiting does.
reset_radar()
relay["answer"] = {"state": "off"}
d.tailnet_enrol(now=94_000)
d.tailnet_enrol(now=94_000 + d.ENROL_GIVE_UP_S)
check(state()["state"] == "gave_up", "an answer of 'off' for two weeks stops the asking until a restart")

# A join that setupd didn't live to record is recognized, not called someone's own.
reset_radar()
d._enrol_write({"state": "connecting", "hostname": "stratoscan-1a2b3c", "firstAsk": 1})
ts.update(state="Running", funnel=True, magicDnsName="stratoscan-1a2b3c.tailnet-test.example")
d.tailnet_enrol(now=95_000)
check(state()["state"] == "on" and state()["reported"], "a join interrupted before it was recorded is reported")
reset_radar()
d._enrol_write({"state": "connecting", "hostname": "stratoscan-1a2b3c", "firstAsk": 1})
ts.update(state="Running", funnel=False, magicDnsName="stratoscan-1a2b3c.tailnet-test.example")
d.tailnet_enrol(now=95_000)
check(funnels == [True] and state()["state"] == "on", "and one interrupted before Funnel has it turned on")

# The status the web tier shows.
reset_radar()
relay["answer"] = {"state": "waiting", "hostname": "stratoscan-1a2b3c", "retry": 120}
d.tailnet_enrol(now=100_000)
st = d.tailnet_enrol_status()
check(st["state"] == "waiting" and st["hostname"] == "stratoscan-1a2b3c" and "key" not in st, "the status: state and name")

# ---- the erase ------------------------------------------------------------------------
rf = src[src.index("def reset_full():"):src.index("# ------------------------------------------------------------------- verbs")]
check('"funnel", "443", "off"' not in rf, "the erase no longer uses the old `funnel 443 off`, which newer CLIs refuse")
check('[TAILSCALE, "funnel", "reset"]' in rf and '[TAILSCALE, "serve", "reset"]' in rf, "it resets Funnel and serve")
check('[TAILSCALE, "logout"]' in src[src.index("def _leave_tailnet():"):src.index("def _empty_stores():")]
      and rf.index("tailnet_enrol_forget()") < rf.index("_leave_tailnet()") < rf.index("nm_delete_profile(")
      < rf.index("forget_everything()"),
      "a given radar tells the relay before it logs out, while it still has its id and its WiFi")
relay_asks.clear()
d.tailnet_enrol_forget()
check(relay_asks == [("POST", "/v1/unit/tailnet", {"v": 1, "ask": "reset"})] and not os.path.exists(d.ENROL_STATE),
      "the relay is told, and the state goes, so the radar set up again asks afresh")
flag(False)
relay_asks.clear()
d.tailnet_enrol_forget()
check(relay_asks == [], "an erase on any other radar tells the relay nothing")
flag(True)

# ---- net-watchdog ---------------------------------------------------------------------
w = load("netwatchdog_give", ROOT / "deploy" / "net-watchdog.py")
w.GIVE_FLAG = os.path.join(tmp, "give-wd")
calls = []
w.call_setupd = lambda verb, params=None, timeout=120: calls.append((verb, timeout)) or {"ok": True, "result": {"state": "waiting"}}
claimed = {"v": True}
w.is_claimed = lambda: claimed["v"]
w.maybe_enrol_public_address()
check(calls == [], "the watchdog asks nothing of a radar without the flag")
open(w.GIVE_FLAG, "w").write("1\n")
claimed["v"] = False
w.maybe_enrol_public_address()
check(calls == [], "nor of one nobody has set up")
claimed["v"] = True
out = io.StringIO()
with contextlib.redirect_stdout(out):
    w.maybe_enrol_public_address()
    w.maybe_enrol_public_address()
check(calls and calls[0][0] == "tailnet_enrol" and calls[0][1] > 90 + 60, "it asks setupd, waiting well past tailscale up's 90 s")
check(out.getvalue().count("public address") == 1, "one log line per change, not per check")
wd = (ROOT / "deploy" / "net-watchdog.py").read_text()
main = wd[wd.index("def main():"):]
check(main.index("maybe_enrol_public_address()") < main.index("return 0"), "only once the radar is online")

# ---- what the screen, the setup page and the app are told ------------------------------
ss = load("ss_give", ROOT / "deploy" / "setup-server.py")
ss.GIVE_FLAG = os.path.join(tmp, "give-ss")
ss.call_setupd = lambda verb, params=None, timeout=120: {"ok": True, "result": dict(enrol)}
enrol = {"state": "waiting", "hostname": "stratoscan-1a2b3c"}
check(ss.public_setup(({}, None, None)) is None, "every other radar: nothing")
open(ss.GIVE_FLAG, "w").write("1\n")


def told(st, probe=({}, None, None)):
    enrol.clear(); enrol.update(st)
    ss._public_setup_cache["at"] = float("-inf")
    return ss.public_setup(probe)


p = told({"state": "waiting", "hostname": "stratoscan-1a2b3c"})
check(p["state"] == "waiting" and "stratoscan-1a2b3c" in p["message"] and "gave you" in p["message"],
      "waiting: who to ask, and the radar's name to tell them")
check("Tailscale" not in p["message"], "the giftee's line names no service")
on = ({}, None, {"state": "Running", "funnel": True, "publicUrl": "https://stratoscan-1a2b3c.tailnet-test.example"})
p = told({"state": "on", "hostname": "stratoscan-1a2b3c"}, on)
check(p["state"] == "on" and "https://stratoscan-1a2b3c.tailnet-test.example" in p["message"]
      and "Anyone with the link" in p["message"] and "turn it off" in p["message"],
      "on: the address, that it is public, and that it can be turned off")
p = told({"state": "on"}, ({}, None, {"state": "Running", "funnel": False}))
check(p["state"] == "off" and "turned off" in p["message"], "turned off on the radar: says so")
p = told({"state": "unavailable", "why": "busy", "next": 10**10})
check("try again" in p["message"], "unavailable: when it will try again")
check(told({"state": "own_account"}) is None, "on its owner's own account: the usual lines say it all")
srv = (ROOT / "deploy" / "setup-server.py").read_text()
check(srv.count('"publicSetup": public_setup(') == 3, "hello, the signed-in status and the screen's /onboard all carry it")

ui = (ROOT / "deploy" / "setup-ui.html").read_text()
check("remAutoShow(s.publicSetup)" in ui and 'id="remManual"' in ui, "the setup page shows it, and hides the key form meanwhile")
check("api('tailscale/funnel'" in ui and 'id="remFunnelBtn"' in ui,
      "and has the switch its message promises (2026-12-05 review)")
check("var busy = ps.state === 'connecting' || ps.state === 'on';" in ui,
      "the key form is hidden only while joining or on, so an owner never approved can use their own account")
check("ps.state === 'connecting') {" in (ROOT / "index.html").read_text(),
      "and so is the screen's sign-in")
check("here at any time" not in srv, "no message promises a switch 'here'")
panel = (ROOT / "index.html").read_text()
check("deviceStatus.publicSetup" in panel and "d.publicSetup" in panel, "so does the screen's Remote access")
gw = (ROOT / "deploy" / "funnel-gateway.py").read_text()
check(re.search(r"LOCAL_ONLY_PATHS\s*=", gw) is not None and "/setup" in gw, "the public gateway still keeps setup off the address")

# ---- the image switch -----------------------------------------------------------------
BUILD = (ROOT / "image" / "build.sh").read_text()
FLOW = (ROOT / ".github" / "workflows" / "image-build.yml").read_text()
INSTALL = (ROOT / "deploy" / "install-setup-server.sh").read_text()
check(re.search(r"give:\n(.*\n){1,2}\s+type: boolean\n\s+default: false", FLOW) is not None, "the workflow's give switch, off by default")
check("INPUT_GIVE: ${{ github.event.inputs.give }}" in FLOW, "reaching the shell as an environment variable")
check('a give image is never published' in FLOW and "github.event.inputs.give != 'true'" in FLOW,
      "a give image is never published, twice over")
check("stratoscan-image-${{ env.VERSION }}${{ env.SUFFIX }}" in FLOW and 'SUFFIX="-give"' in FLOW, "and its artifact says what it is")
check('case "$GIVE" in 0|1)' in BUILD, "build.sh takes only 0 or 1")
check("mustnot /etc/stratoscan/give" in BUILD and '/etc/stratoscan/give" 2>/dev/null)" = "1" ]' in BUILD,
      "and checks the image has the flag exactly when asked")
check("/var/lib/stratoscan-relay/unit.key" in BUILD, "an image still never carries a unit key")
check("TS_OAUTH" not in BUILD + FLOW + INSTALL and "tskey-" not in BUILD + FLOW + INSTALL,
      "nothing secret is anywhere near an image")

# The installer's block, run against a scratch directory.
blk = INSTALL[INSTALL.index('echo "== given radar =="'):]
blk = blk[:blk.index('else echo "  no"; fi') + len('else echo "  no"; fi')]
etc = os.path.join(tmp, "etc-stratoscan")
os.makedirs(etc)
script = blk.replace("/etc/stratoscan/give", os.path.join(etc, "give")).replace("chown root:root", "true")


def install(give):
    env = dict(os.environ)
    env.pop("GIVE", None)
    if give is not None:
        env["GIVE"] = give
    return subprocess.run(["sh", "-ec", script], env=env, capture_output=True, text=True)


r = install("1")
check(r.returncode == 0 and open(os.path.join(etc, "give")).read() == "1\n", "GIVE=1 writes the flag")
r = install(None)
check(r.returncode == 0 and os.path.exists(os.path.join(etc, "give")), "first boot's re-run, without GIVE, keeps it")
r = install("0")
check(r.returncode == 0 and not os.path.exists(os.path.join(etc, "give")), "GIVE=0 takes it away")
r = install("yes")
check(r.returncode != 0, "anything else fails the install")

print(f"\n{fails} failed" if fails else "\nall passed")
sys.exit(1 if fails else 0)
