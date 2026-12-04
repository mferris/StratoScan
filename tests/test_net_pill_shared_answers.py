#!/usr/bin/env python3
"""The network pill takes every /onboard answer, so it catches up with the
WiFi within seconds of a cold boot instead of up to three minutes (#110,
2026-12-04).

Seen on the bench unit after its power was pulled: the kiosk started four
seconds before wlan0 had an address, the pill's first answer had no IPv4,
and it said NO NETWORK until its next three-minute poll. The setup screen's
poll was asking the same endpoint every five seconds all along.

noteOnboard and the pill's state are run under node with stand-ins, so this
tests what the page does.

Run: python3 tests/test_net_pill_shared_answers.py
"""
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
server = (ROOT / "deploy" / "setup-server.py").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def between(text, start, end):
    """From start up to and including end."""
    return start + text.split(start, 1)[1].split(end, 1)[0] + end


# The wiring, in the page
ask = between(html, "function askOnboard()", "\n}\n")
check(".then(noteOnboard)" in ask, "every /onboard answer goes through noteOnboard")
note = between(html, "function noteOnboard(d)", "\n}\n")
check("netInfo = d;" in note and "netInfoReachable = true;" in note and "renderNetStatus();" in note,
      "noteOnboard hands the answer to the pill and redraws it")
check("maybePlayBootSound" not in note,
      "the take-off sound stays with the pill's own poll, not every five-second answer")
check("setInterval(refreshOnboarding, ONBOARD_POLL_MS);" in html and "const ONBOARD_POLL_MS = 5000;" in html,
      "the setup screen's poll runs every five seconds for the life of the page")
check(html.count("setInterval(refreshNetStatus") == 1,
      "the pill's own three-minute poll is still the only one of its kind")
check(html.count("fetch(ONBOARD_URL") == 1,
      "no new request to /onboard: the pill only reads answers already fetched")

# The endpoint's answer has the network every time, claimed or not
onboard = between(server, 'if p not in ("/onboard", ""):', "self.send_response(200)")
check('"network": net,' in onboard and '"claimed": bool(st.get("claimed"))' in onboard,
      "GET /onboard carries the network status on a claimed radar too")

if not shutil.which("node"):
    print("skip behaviour checks (no node)")
else:
    state_fn = between(html, "function netStatusState()", "\n}\n")
    js = r"""
let connected = true, lastGoodFetch = 0; const STALE_MS = 60000;
const performance = { now: () => 1000 };
let netInfo = null, netInfoReachable = false, deviceClaimCode = null;
let renders = 0; function renderNetStatus() { renders++; }
""" + state_fn + "\n" + note + r"""
const out = [];
out.push(netStatusState().text);
// cold boot: the first answer came before the WiFi had an address
noteOnboard({ claimed: true, network: { ssid: null, ipv4: null } });
out.push(netStatusState().text);
// five seconds later the setup screen's poll gets the real one
noteOnboard({ claimed: true, network: { ssid: 'home', ipv4: '192.168.1.23', connectivity: 'full' } });
out.push(netStatusState().text);
// a failed or odd answer leaves the last good one standing
noteOnboard(null);
noteOnboard({ claimed: true, network: null });
noteOnboard({ error: 'x' });
out.push(netStatusState().text);
// the setup network comes up
noteOnboard({ claimed: false, claimCode: 'ABC', network: { hotspotActive: true } });
out.push(netStatusState().text, deviceClaimCode);
console.log(JSON.stringify({ out, renders }));
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True)
    if r.returncode != 0:
        check(False, "the page's code runs under node: " + r.stderr.strip()[-300:])
    else:
        got = json.loads(r.stdout)
        out = got["out"]
        check(out[1] == "NO NETWORK", "an answer before the WiFi is up reads NO NETWORK")
        check(out[2] == "ONLINE", "the next five-second answer turns the pill ONLINE")
        check(out[3] == "ONLINE", "a failed, empty or network-less answer leaves the last good state")
        check(out[4] == "SETUP WIFI" and out[5] == "ABC",
              "the setup network shows at once, and the claim code is still noted")
        check(got["renders"] == 3, "the pill is redrawn once per usable answer")

    # And on the old page the same answers would not have reached the pill
    old_note = ("function noteOnboard(d) {\n  if (d && typeof d === 'object' && 'claimed' in d) "
                "deviceClaimCode = (!d.claimed && d.claimCode) || null;\n  return d;\n}")
    js_old = js.replace(note, old_note)
    r = subprocess.run(["node", "-e", js_old], capture_output=True, text=True)
    if r.returncode == 0:
        old = json.loads(r.stdout)
        check(old["renders"] == 0 and old["out"][1] != "NO NETWORK",
              "the check fails on the code before #110 (the pill never saw those answers)")
    else:
        check(False, "the code before #110 runs under node: " + r.stderr.strip()[-300:])

print("\n" + ("all passed" if not fails else f"{fails} FAILED"))
sys.exit(1 if fails else 0)
