#!/usr/bin/env python3
"""The screen says to keep a new radar plugged in while first boot finishes
(#137, 2026-12-12).

A radar flashed from the factory image finishes its install on the first
power-on (image/firstboot.sh, about ten minutes). The screen showed the
setup code and QR from the start, so owners took it as ready and unplugged
it part way, and the next power-on started over. Now:
- firstboot.sh keeps /run/stratoscan-firstboot.running, holding the uptime
  it began at, for as long as it runs, and removes it however it ends: done,
  failed, or stopped by systemd's timeout (TERM). A marker it cannot make is
  never fatal;
- setup-server's GET /onboard says "finishing" while that marker is there
  and younger than 35 minutes, by uptime (the clock can jump days on a radar
  starting from the image's saved time), by mtime when it holds no uptime;
- the screen, unclaimed and finishing, shows a turning ring and "Keep it
  plugged in", and no QR, steps, code or on-screen setup; ahead of the wait
  for the setup network. When finishing ends, the normal screens return.

Run: python3 tests/test_firstboot_finishing.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def between(text, start, end):
    """From start up to and including end."""
    return start + text.split(start, 1)[1].split(end, 1)[0] + end


# ---- setup-server: the marker ------------------------------------------------
spec = importlib.util.spec_from_file_location("ss_finishing", ROOT / "deploy" / "setup-server.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)

check(ss.FIRSTBOOT_RUNNING == "/run/stratoscan-firstboot.running",
      "the server looks for the marker where firstboot.sh makes it")
tmp = pathlib.Path(tempfile.mkdtemp())
marker = tmp / "firstboot.running"
uptime = tmp / "uptime"
ss.FIRSTBOOT_RUNNING = str(marker)
ss.UPTIME_FILE = str(uptime)

uptime.write_text("400.25 1200.0\n")
check(ss.firstboot_finishing() is False, "no marker: not finishing")
marker.write_text("100.10\n")
check(ss.firstboot_finishing() is True, "a marker five minutes old by uptime: finishing")
uptime.write_text(f"{100.10 + 36 * 60} 1200.0\n")
check(ss.firstboot_finishing() is False, "one 36 minutes old by uptime: stale, not finishing")
# The clock jumped days forward (a time server reached at last): the uptime
# still says the marker is young.
uptime.write_text("400.25 1200.0\n")
old = time.time() - 5 * 86400
os.utime(marker, (old, old))
check(ss.firstboot_finishing() is True, "a clock jump past the mtime changes nothing: uptime decides")
uptime.write_text("50.0 10.0\n")
check(ss.firstboot_finishing() is False, "a marker from later than now (impossible): not finishing")

# No uptime in the marker: its mtime decides.
marker.write_text("")
check(ss.firstboot_finishing() is True, "an empty marker made just now: finishing (by mtime)")
old = time.time() - 36 * 60
os.utime(marker, (old, old))
check(ss.firstboot_finishing() is False, "an empty marker 36 minutes old by mtime: stale")
marker.write_text("100.10\n")
uptime.unlink()
check(ss.firstboot_finishing() is True, "uptime unreadable, a fresh marker: finishing (by mtime)")
old = time.time() - 36 * 60
os.utime(marker, (old, old))
check(ss.firstboot_finishing() is False, "uptime unreadable, an old marker: stale")
marker.unlink()
marker.mkdir()
uptime.write_text("400.25 1200.0\n")
try:
    got = ss.firstboot_finishing()
    check(got is False, "a marker that cannot be read: not finishing")
except Exception as e:      # noqa: BLE001
    check(False, f"a marker that cannot be read raised {e!r}")
marker.rmdir()

# ---- setup-server: GET /onboard carries it -----------------------------------
ss.STATE_DIR = str(tmp)
ss.STATE_FILE = str(tmp / "setup.json")
ss.CLAIM_FILE = str(tmp / "claim-code")
(tmp / "claim-code").write_text("K7Q2XM\n")
KIOSK = 1000
ss.peer_uid = lambda peer, local, tables=None: KIOSK
ss.kiosk_uid = lambda: KIOSK
ss._onboard_probe = lambda: ({"ok": False}, None, None)
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.boot_info = lambda: {}
ss.actual_location = lambda: None
ss.actual_airport = lambda: None
ss.call_setupd = lambda verb, params=None, timeout=120: {"ok": False, "code": "unavailable"}
screen = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
threading.Thread(target=screen.serve_forever, daemon=True).start()


def onboard():
    c = http.client.HTTPConnection("127.0.0.1", screen.server_address[1], timeout=10)
    c.request("GET", "/onboard", headers={"Host": "127.0.0.1:8090", "Origin": "http://localhost"})
    r = c.getresponse()
    raw = r.read()
    c.close()
    return r.status, json.loads(raw or b"{}")


code, o = onboard()
check(code == 200 and o.get("finishing") is False, "/onboard: finishing false with no marker")
marker.write_text("100.10\n")
code, o = onboard()
check(code == 200 and o.get("finishing") is True, "/onboard: finishing true while the marker is there")
check(o.get("claimCode") == "K7Q2XM", "   (the answer is otherwise unchanged; the screen decides)")
marker.unlink()
screen.shutdown()

# ---- firstboot.sh: makes the marker, and removes it however it ends ----------
FIRSTBOOT = (ROOT / "image" / "firstboot.sh").read_text()
check("RUNNING=/run/stratoscan-firstboot.running" in FIRSTBOOT, "firstboot.sh's marker is in /run")
check("trap 'rm -f \"$RUNNING\"' EXIT" in FIRSTBOOT and "TERM" in FIRSTBOOT and "INT" in FIRSTBOOT,
      "it is removed on exit, and on TERM (systemd's timeout) and INT")
check(FIRSTBOOT.index("RUNNING=") < FIRSTBOOT.index("install-setup-server.sh"),
      "it is made before the installer runs")
check('( umask 077; : >>"$LOG" )' in FIRSTBOOT and 'chmod 0600 "$LOG"' in FIRSTBOOT,
      "the log is still root's alone (SR-55)")


def stubs(d):
    b = d / "bin"
    b.mkdir()
    for name in ("raspi-config", "rfkill", "systemctl"):
        (b / name).write_text("#!/bin/sh\nexit 0\n")
        (b / name).chmod(0o755)
    return b


def mode(p):
    return stat.S_IMODE(os.stat(p).st_mode)


def prepare(installer, run_at=None):
    """A copy of firstboot.sh with its paths in a temp dir; the installer
    stand-in notes what it saw of the marker while it ran."""
    d = pathlib.Path(tempfile.mkdtemp())
    b = stubs(d)
    src = d / "src"
    (src / "deploy").mkdir(parents=True)
    run = run_at or (d / "firstboot.running")
    seen = d / "seen"
    (src / "deploy" / "install-setup-server.sh").write_text(
        f"if [ -f '{run}' ]; then echo yes > '{seen}'; cat '{run}' >> '{seen}'; "
        f"ls -l '{run}' >> '{seen}'; fi\n" + installer)
    (d / "uptime").write_text("42.17 99.00\n")
    script = (FIRSTBOOT.replace("/var/log/stratoscan-firstboot.log", str(d / "firstboot.log"))
              .replace("/opt/stratoscan-src", str(src))
              .replace("/var/lib/stratoscan-firstboot.done", str(d / "done"))
              .replace("/run/stratoscan-firstboot.running", str(run))
              .replace("/proc/uptime", str(d / "uptime")))
    (d / "firstboot.sh").write_text(script)
    env = dict(os.environ, PATH=f"{b}:{os.environ['PATH']}")
    return d, run, seen, env


for what, installer in (("an install that finishes", "exit 0\n"),
                        ("an install that fails", "exit 3\n")):
    d, run, seen, env = prepare(installer)
    p = subprocess.run(["sh", str(d / "firstboot.sh")], env=env, capture_output=True, text=True,
                       timeout=60, preexec_fn=lambda: os.umask(0o022))
    s = seen.read_text() if seen.exists() else ""
    check(p.returncode == 0 and (d / "done").exists(), f"first boot runs ({what})")
    check(s.startswith("yes"), f"   the marker is there while the installer runs ({what})")
    check("42.17" in s, "   holding the uptime first boot began at")
    check(s.split("\n")[2:3] and s.split("\n")[2].startswith("-rw-r--r--"),
          "   readable by all (0644), as the setup service runs as its own user")
    check(not run.exists(), f"   and is gone when first boot ends ({what})")

# Stopped by systemd's timeout: TERM to the whole group, as systemd sends it
# to the unit's cgroup.
d, run, seen, env = prepare("sleep 30\n")
p = subprocess.Popen(["sh", str(d / "firstboot.sh")], env=env, start_new_session=True,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     preexec_fn=lambda: os.umask(0o022))
deadline = time.time() + 15
while not seen.exists() and time.time() < deadline:
    time.sleep(0.05)
check(run.exists(), "a long install: the marker is there while it runs")
os.killpg(p.pid, signal.SIGTERM)
try:
    rc = p.wait(timeout=20)
except subprocess.TimeoutExpired:
    os.killpg(p.pid, signal.SIGKILL)
    rc = p.wait()
check(rc != 0 and not run.exists(), f"stopped by TERM, the marker goes too (exit {rc})")

# A marker that cannot be made is never fatal.
d, run, seen, env = prepare("exit 0\n", run_at=pathlib.Path(tempfile.mkdtemp()) / "no-dir" / "x")
p = subprocess.run(["sh", str(d / "firstboot.sh")], env=env, capture_output=True, text=True,
                   timeout=60, preexec_fn=lambda: os.umask(0o022))
check(p.returncode == 0 and (d / "done").exists() and not seen.exists(),
      "no marker can be made: first boot runs all the same")

# ---- the screen, under node --------------------------------------------------
html = (ROOT / "index.html").read_text()
if not shutil.which("node"):
    print("skip overlay checks (no node)")
else:
    refresh = between(html, "async function refreshOnboarding()", "\n}\n")
    esc_fn = between(html, "function esc(s)", "\n}\n")
    consts = "\n".join(l for l in html.splitlines()
                       if l.startswith(("let onboardWaitSince", "const ONBOARD_WAIT_LONG_S",
                                         "let onboardWaitHtml", "let onboardFinishingAt",
                                         "const ONBOARD_FINISHING_HOLD_MS")))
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
const up = { claimed: false, claimCode: 'ABCD2345', setupQr: '<svg/>',
             hotspot: { ssid: 'StratoScan-Setup', psk: 'pw', active: true, address: '10.42.0.1' },
             addresses: ['10.42.0.1'] };
(async () => {
  // first boot finishing, the setup network already up
  answer = Object.assign({}, up, { finishing: true });
  await refreshOnboarding();
  out.finishing = { html: text(), shown: els.onboard.shown };
  // the next poll: not rewritten, so the ring keeps turning
  els.onboardInner.innerHTML += '<!--kept-->';
  now += 5000;
  await refreshOnboarding();
  out.kept = text().includes('<!--kept-->');
  // the installer restarts the setup service: a refused poll (no answer)
  // keeps the finishing screen up, unrewritten
  answer = null;
  now += 5000;
  await refreshOnboarding();
  out.nullKept = { shown: els.onboard.shown, kept: text().includes('<!--kept-->') };
  // ...but not forever: two minutes on with no answer, it goes
  now += 125000;
  await refreshOnboarding();
  out.nullLong = els.onboard.shown;
  // and no answer with no recent finishing answer hides it, as before
  answer = Object.assign({}, up, { finishing: true });
  await refreshOnboarding();
  answer = Object.assign({}, up, { finishing: false });
  await refreshOnboarding();
  answer = null;
  await refreshOnboarding();
  out.nullAfterDone = els.onboard.shown;
  // finishing with no network yet: finishing wins over the network wait
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [],
             finishing: true };
  await refreshOnboarding();
  out.finishingNoNet = text();
  // done, no network yet: the network wait
  answer = { claimed: false, claimCode: 'ABCD2345', hotspot: { active: false }, addresses: [],
             finishing: false };
  await refreshOnboarding();
  out.noNet = text();
  // finishing again, then done with the network up: the QR and the code
  answer = Object.assign({}, up, { finishing: true });
  await refreshOnboarding();
  answer = Object.assign({}, up, { finishing: false });
  await refreshOnboarding();
  out.done = text();
  // an older server that does not say: the normal screen
  answer = Object.assign({}, up);
  await refreshOnboarding();
  out.older = text();
  // claimed: hidden, whatever finishing says
  answer = { claimed: true, finishing: true };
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
        f = o["finishing"]["html"]
        check(o["finishing"]["shown"], "finishing: the overlay shows")
        check("SET UP THIS RADAR" in f and "Keep it plugged in" in f and 'class="ob-spin"' in f,
              "it says to keep it plugged in, with the turning ring")
        check("first power-on" in f and "10 minutes" in f and "setup steps appear here" in f,
              "and that this happens once, about how long, and what comes after")
        check("ABCD2345" not in f and 'class="ob-qr"' not in f and "<ol>" not in f,
              "no QR, no steps and no code while it finishes")
        check('id="obSetupHere"' not in f, "and no on-screen setup on a radar half installed")
        check(o["kept"], "an unchanged finishing screen is not rewritten, so the ring keeps turning")
        check(o["nullKept"]["shown"] and o["nullKept"]["kept"],
              "a refused poll while finishing keeps the screen up, as it was")
        check(not o["nullLong"], "no answer for over two minutes takes the screen down")
        check(not o["nullAfterDone"], "no answer after a done answer hides the overlay as before")
        check("Keep it plugged in" in o["finishingNoNet"] and "Starting this radar" not in o["finishingNoNet"],
              "finishing comes before the wait for the setup network")
        check("Starting this radar" in o["noNet"], "once done, the network wait shows as before")
        d = o["done"]
        check('class="ob-qr"' in d and "ABCD2345" in d and "10.42.0.1/setup" in d
              and "Keep it plugged in" not in d,
              "once done with the network up: the QR, the steps and the code")
        check('class="ob-qr"' in o["older"] and "Keep it plugged in" not in o["older"],
              "an answer without finishing shows the normal screen")
        check(not o["claimedShown"], "a claimed radar shows no overlay")

# ---- the guide tells the owner -----------------------------------------------
guide = (ROOT / "docs" / "managed-radars.md").read_text()
check("Keep it plugged" in guide and "starts it over" in guide,
      "the managed radar guide says to leave a new radar plugged in, and why")

print(f"\n{'FAILED' if fails else 'passed'}: {fails} failure(s)")
sys.exit(1 if fails else 0)
