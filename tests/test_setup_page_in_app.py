#!/usr/bin/env python3
"""The setup page a phone opens by itself while the app sets the radar up (#114).

On the radar's own setup network iOS shows this page in a sign-in window. Once
the app had claimed the radar it said "Signed out." over a password box, in the
middle of a setup that was going well. Now it says to carry on in the app, with
signing in a tap away. After a join that failed, and on the home network, it
is the sign-in as before.

Run: python3 tests/test_setup_page_in_app.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


page = (ROOT / "deploy" / "setup-ui.html").read_text()
card = page[page.index('id="cardInApp"'):page.index('id="cardAuth"')]
check("close this window" in card and "password" not in card.split("-->")[0].lower(), "the card says to carry on in the app, and asks no password")
host = re.search(r"const SETUP_NETWORK_HOST = '([\d.]+)';", page).group(1)
check(f"http://{host}/setup" in (ROOT / "deploy" / "99-stratoscan-captive.conf").read_text(), "it goes by the address the sign-in window is sent to")

node = shutil.which("node")
if not node:
    print("skip the page's own code: no node here")
else:
    js = page[page.index("const SETUP_NETWORK_HOST"):page.index("$('authBtn').onclick")]
    run = """
const els = {};
function $(id) { return els[id] = els[id] || (() => { const c = new Set(['cardInApp', 'claimBits', 'pwHint'].includes(id) ? ['hide'] : []);
  return { textContent: '', classList: { add: x => c.add(x), remove: x => c.delete(x), toggle: (x, on) => on ? c.add(x) : c.delete(x), contains: x => c.has(x) } }; })(); }
let HOSTNAME, HELLO = %s;
const location = { hostname: %s };
const show = (el, kind, text) => { el.said = text; };
const api = async () => HELLO;
%s
(async () => {
  await boot();
  const seen = () => ({ app: !$('cardInApp').classList.contains('hide'), auth: !$('cardAuth').classList.contains('hide'), said: $('authMsg').said || '', sub: $('sub').textContent });
  const first = seen();
  $('inAppSignIn').onclick();
  console.log(JSON.stringify([first, seen()]));
})();
"""

    def boot(hello, hostname):
        p = subprocess.run([node, "-e", run % (json.dumps(hello), json.dumps(hostname), js)], capture_output=True, text=True, timeout=30)
        if p.returncode:
            check(False, "the page's code runs: " + p.stderr[-300:])
            return [{"app": None, "auth": None, "said": "", "sub": ""}] * 2
        return json.loads(p.stdout)

    a, b = boot({"claimed": True, "join": {"state": "joining"}}, host)
    check(a["app"] and not a["auth"] and "Signed out" not in a["sub"], "claimed, on the setup network: carry on in the app")
    check(b["auth"] and not b["app"], "   and a tap gives the sign-in")
    a, _ = boot({"claimed": True, "join": {"state": "failed", "message": "wrong password."}}, host)
    check(a["auth"] and not a["app"] and "wrong password" in a["said"], "a join that failed: the sign-in, and why")
    a, _ = boot({"claimed": True}, "192.168.1.23")
    check(a["auth"] and not a["app"], "on the home network: the sign-in")
    a, _ = boot({"claimed": False}, host)
    check(a["auth"] and not a["app"], "nobody has set it up: first-time setup")

print("setup page checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
