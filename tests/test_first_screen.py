#!/usr/bin/env python3
"""The first screen after a power-on says what is happening (#113, 2026-12-05).

A radar erased from its screen and power-cycled showed "Connect this radar to
a network, or wait for it to start its own" with a claim code and nothing to
act on, for a minute or more: net-watchdog slept out the 45 s meant for a
radar with a network to rejoin before it raised the setup network. When the
network came up the screen was rebuilt around a QR code, and the code seemed
to be lost.

Now:
- while an unclaimed radar has no address and no setup network, the overlay
  says it is starting its setup network and about how long that takes, with
  a turning ring, and shows no steps and no code; "set it up on this screen"
  stays, as it needs no network;
- a radar on a cable (an address, no setup network) keeps its own steps;
- net-watchdog's first check comes at 15 s, not 45 s, on a radar nobody has
  claimed with no saved WiFi and no cable, and comes again 20 s on when the
  setup network did not come up;
- setup-server looks again at the screen's next poll while it waits;
- the code shown with the steps is the one the QR carries.

refreshOnboarding is run under node with stand-ins; the watchdog and
setup-server are loaded as modules with their system calls replaced.

Run: python3 tests/test_first_screen.py
"""
import importlib.util
import json
import pathlib
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def between(text, start, end):
    """From start up to and including end."""
    return start + text.split(start, 1)[1].split(end, 1)[0] + end


def load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / "deploy" / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---- The overlay, under node ------------------------------------------------
if not shutil.which("node"):
    print("skip overlay checks (no node)")
else:
    refresh = between(html, "async function refreshOnboarding()", "\n}\n")
    esc_fn = between(html, "function esc(s)", "\n}\n")
    consts = "\n".join(l for l in html.splitlines()
                       if l.startswith(("let onboardWaitSince", "const ONBOARD_WAIT_LONG_S",
                                         "let onboardWaitHtml")))
    js = r"""
let now = 1000000;
const Date = { now: () => now };
const btoa = s => Buffer.from(s).toString('base64');
const els = {};
function mk(id) { return els[id] = els[id] || { id, innerHTML: '', shown: false,
  classList: { add(c) { if (c === 'show') els[id].shown = true; },
               remove(c) { if (c === 'show') els[id].shown = false; },
               contains(c) { return c === 'show' && els[id].shown; } } }; }
const document = { getElementById: mk };
const settingsPanelEl = mk('settingsPanel');
const ON_DEVICE = true;
let onboardAsking = false, radarName = '';
let answer = null;
function askOnboard() { return Promise.resolve(answer); }
function showWifiNudge() {}
function isTimeout() { return false; }
function joinOutcome(j) { return 'join failed: ' + j.reason; }
""" + consts + "\n" + esc_fn + "\n" + refresh + r"""
const text = () => els.onboardInner.innerHTML;
const out = {};
(async () => {
  // just after a power-on: no address, setup network not up yet
  answer = { claimed: false, claimCode: 'ABCD2345', setupQr: null,
             hotspot: { ssid: 'StratoScan-Setup', psk: 'pw', active: false }, addresses: [] };
  await refreshOnboarding();
  out.waiting = { html: text(), shown: els.onboard.shown };
  now += 40000;
  await refreshOnboarding();
  out.waiting40 = text();
  // the same wait at the next poll: the block (and its ring) is not rewritten
  els.onboardInner.innerHTML += '<!--kept-->';
  now += 5000;
  await refreshOnboarding();
  out.keptRing = text().includes('<!--kept-->');
  now += 200000;
  await refreshOnboarding();
  out.waitingLong = text();
  // setupd not answering at all: the same waiting screen
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: null, addresses: [] };
  await refreshOnboarding();
  out.noHotspotAnswer = text();
  // the setup network is up
  answer = { claimed: false, claimCode: 'ABCD2345', setupQr: '<svg/>',
             hotspot: { ssid: 'StratoScan-Setup', psk: 'pw', active: true, address: '10.42.0.1' },
             addresses: ['10.42.0.1'] };
  await refreshOnboarding();
  out.up = text();
  // down again later (a new wait starts its clock afresh)
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [] };
  await refreshOnboarding();
  out.againWaiting = text();
  // a join started on this screen before setup: the setup network is down
  // while it runs, and the screen says it is joining, not starting
  now += 200000;
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [],
             join: { state: 'joining' } };
  await refreshOnboarding();
  out.joining = text();
  now += 300000;
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [] };
  await refreshOnboarding();
  out.afterJoin = text();
  // a radar on a cable
  answer = { claimed: false, claimCode: 'ABCD2345', setupQr: '<svg/>',
             hotspot: { ssid: 'StratoScan-Setup', active: false }, addresses: ['192.168.1.23'] };
  await refreshOnboarding();
  out.cable = text();
  // an erase left something behind: both screens say so
  answer.eraseLeft = true;
  await refreshOnboarding();
  out.leftCable = text();
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [], eraseLeft: true };
  await refreshOnboarding();
  out.leftWaiting = text();
  // claimed: hidden
  answer = { claimed: true };
  await refreshOnboarding();
  out.claimedShown = els.onboard.shown;
  console.log(JSON.stringify(out));
})();
"""
    p = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        check(False, "the overlay code runs under node: " + p.stderr[-800:])
    else:
        o = json.loads(p.stdout)
        w = o["waiting"]["html"]
        check(o["waiting"]["shown"], "the overlay shows while the setup network starts")
        check("Starting this radar" in w and "about a minute" in w,
              "it says the radar is starting its setup network and about how long")
        check('class="ob-spin"' in w, "with a turning ring as a sign of progress")
        check("ABCD2345" not in w and "<ol>" not in w,
              "no steps and no code the owner cannot use yet")
        check("Connect this radar to a network" not in w,
              "the old 'connect this radar to a network' line is gone")
        check('id="obSetupHere"' in w, "'set it up on this screen' stays, as it needs no network")
        check("taking longer" not in o["waiting40"], "no warning after 40 s")
        check("taking longer" in o["waitingLong"],
              "after three minutes it says it is taking longer than usual")
        check("Starting this radar" in o["noHotspotAnswer"],
              "an answer with no setup network details waits the same way")
        up = o["up"]
        check("StratoScan-Setup" in up and "10.42.0.1/setup" in up and 'class="ob-qr"' in up
              and "ABCD2345" in up, "once it is up: the network, the address, the QR and the code")
        check("Starting this radar" not in up, "and the waiting line is gone")
        check("taking longer" not in o["againWaiting"],
              "a later wait starts its clock afresh")
        check("192.168.1.23/setup" in o["cable"] and "ABCD2345" in o["cable"]
              and "Starting this radar" not in o["cable"],
              "a radar on a cable keeps its own steps and code")
        check("Not everything was erased. Erase it again." in o["leftCable"]
              and "Not everything was erased. Erase it again." in o["leftWaiting"]
              and "erased" not in up + w + o["cable"],
              "an erase that left something behind says so, and no other radar does")
        check(not o["claimedShown"], "a claimed radar shows no overlay")
        check(o["keptRing"], "an unchanged wait is not rewritten, so the ring keeps turning")
        check("Joining your WiFi network" in o["joining"]
              and "Starting this radar" not in o["joining"]
              and 'class="ob-spin"' in o["joining"],
              "a join from this screen says it is joining, not starting the setup network")
        check("taking longer" not in o["joining"] and "taking longer" not in o["afterJoin"],
              "a join's time does not count toward 'taking longer than usual'")
        check("Starting this radar" in o["afterJoin"], "after the join the waiting line is back")

check("@keyframes obSpin" in html, "the ring turns")

# ---- net-watchdog: the first check after a boot ----------------------------
wd = load("netwd_first", "net-watchdog.py")
tmp = pathlib.Path(tempfile.mkdtemp())
wd.STATE_DIR = str(tmp)
wd.PENDING = str(tmp / "no-pending")
wd.ETH_CARRIER = str(tmp / "carrier")

slept = []
clock = {"up": 5.0}
wd.sleep = lambda s: (slept.append(s), clock.__setitem__("up", clock["up"] + s))
wd._uptime = lambda: clock["up"]


def boot(claimed=False, saved=0, cable=False, up=5.0):
    slept.clear()
    clock["up"] = up
    wd.is_claimed = lambda: claimed
    wd.saved_wifi_networks = lambda: saved
    (tmp / "carrier").write_text("1\n" if cable else "0\n")
    wd.boot_wait()
    return clock["up"]


check(boot() == 15, "unclaimed, no saved WiFi, no cable: first check at 15 s")
check(boot(claimed=True) == 45, "a claimed radar still waits 45 s for its network")
check(boot(saved=1) == 45, "an unclaimed radar with saved WiFi still waits 45 s")
check(boot(cable=True) == 45, "an unclaimed radar on a cable still waits 45 s for its address")
check(boot(saved=None) == 45, "nmcli not answering means wait the 45 s")
check(boot(up=30) == 30 and not slept, "already past 15 s with nothing to wait for: no sleep")
check(boot(up=90) == 90 and not slept, "a restart long after boot runs at once")
(tmp / "carrier").unlink()
wd.is_claimed = lambda: False
check(wd.eth_carrier() is False, "no eth0 at all reads as no cable")

# The setup network not up after asking: try again in 20 s, early on only
calls = []
active = {"v": False}
wd.check_health = lambda: None
wd.have_connectivity = lambda: False
wd.read_failcount = lambda: 0
wd.write_failcount = lambda n: None
wd.touch_runtime = lambda p: None
wd.hotspot_active = lambda: active["v"]


def raise_once(ok, up_after, claimed=False, up=20.0):
    wd._next_check["in"] = None
    clock["up"] = up
    wd.is_claimed = lambda: claimed
    active["v"] = False
    wd.saved_wifi_networks = lambda: 1

    def fake(verb, params=None, timeout=120):
        calls.append(verb)
        if verb == "hotspot_start":
            active["v"] = up_after
            return {"ok": True, "result": {"ssid": "StratoScan-Setup"}} if ok else {"ok": False, "code": "x"}
        return {"ok": True, "result": {}}
    wd.call_setupd = fake
    wd.main()
    return wd._next_check["in"]


check(raise_once(True, True) is None, "setup network up: next check at the usual time")
check(raise_once(True, False) == 20, "setupd said ok but it is not up: again in 20 s")
check(raise_once(False, False) == 20, "setupd failed: again in 20 s")
check(raise_once(False, False, up=400) is None, "not after the first five minutes")
check("hotspot_start" in calls, "an unclaimed radar with no network raises the setup network")

# loop() takes the shorter gap once
seen = []
wd.boot_wait = lambda: None


class Stop(Exception):
    pass


def fake_main():
    seen.append("main")
    if len(seen) == 1:
        wd._next_check["in"] = wd.HOTSPOT_RETRY_S
    return 0


gaps = []


def fake_sleep(s):
    gaps.append(round(s))
    if len(gaps) >= 2:
        raise Stop()


wd.main = fake_main
wd.sleep = fake_sleep
try:
    wd.loop()
except Stop:
    pass
check(gaps == [20, 120], f"the loop waits 20 s once, then 120 s again (got {gaps})")

# ---- setup-server: look again soon while waiting; one code throughout ------
ss = load("ss_first", "setup-server.py")
ss.STATE_DIR = str(tmp)
ss.CLAIM_FILE = str(tmp / "claim-code")
(tmp / "claim-code").write_text("ABCD2345\n")
ss.tls_fingerprint = lambda: None
link = ss.setup_link(ss.claim_code(), {"active": True, "ssid": "StratoScan-Setup",
                                        "psk": "pw", "address": "10.42.0.1"})
check(link and "c=ABCD2345" in link, "the QR's link carries the code read for the screen")

src = (ROOT / "deploy" / "setup-server.py").read_text()
onboard = between(src, 'if p not in ("/onboard", ""):', "self.send_response(200)")
check('"claimCode": None if st.get("claimed") else claim_code(),' in onboard
      and "setup_link(\n            claim_code()" in onboard,
      "the code on the screen and in the QR come from the same file")
check("_PROBE_WAITING_S" in onboard and 'not (hs.get("result") or {}).get("active")' in onboard,
      "while an unclaimed radar waits, the next poll asks setupd again")
check(ss._PROBE_WAITING_S <= 5, "within one of the screen's five-second polls")
check("_booted_lately()" in onboard, "only in the first minutes after boot")
up_file = tmp / "uptime"
real_open = open


def fake_open(path, *a, **k):
    return real_open(up_file if path == "/proc/uptime" else path, *a, **k)


ss.open = fake_open
up_file.write_text("120.5 300.0\n")
check(ss._booted_lately() is True, "two minutes after boot: look again soon")
up_file.write_text("7200.0 300.0\n")
check(ss._booted_lately() is False, "two hours after boot: the usual 20 s cache")
up_file.unlink()
check(ss._booted_lately() is False, "uptime unreadable: the usual 20 s cache")
del ss.open

# setupd: raising the setup network never makes a new code
sd = (ROOT / "deploy" / "setupd.py").read_text()
hs_start = between(sd, "def hotspot_start():", "\n\n\n")
check("claim" not in hs_start, "hotspot_start leaves the claim code alone")

print(f"\n{'FAILED' if fails else 'passed'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
