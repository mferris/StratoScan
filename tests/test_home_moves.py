#!/usr/bin/env python3
"""A location changed while the page runs reaches it within about a minute,
through one quiet reload (#105, 2026-12-04).

Seen on a set-up radar: the location was changed from the setup page,
receiver.json served the new place within seconds, and the panel kept the
old centre until the kiosk was restarted.

The page's own re-check is run under node with a stand-in fetch, clock,
location and localStorage, so this tests what the page does.

Run: python3 tests/test_home_moves.py
"""
import json
import pathlib
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


# The wiring, in the page
check("const HOME_RECHECK_MS = 60 * 1000;" in html, "the receiver is asked again about once a minute")
check("if (!HOME_OVERRIDE) setInterval(recheckHome, HOME_RECHECK_MS);" in html,
      "start() runs the re-check, and not when the home is fixed by hand")
recheck = html.split("function recheckHome(")[1].split("// ---- end of the location re-check")[0]
check("cache: 'no-store'" in recheck and "timeLimit(LOCAL_TIMEOUT_MS)" in recheck,
      "it asks with the same time limit and no cache as loadHome")

# The behaviour, run under node
block = ("//" + html.split("// ---- A reload waits for a quiet moment")[1].split("const spokenBuffers")[0]
         + "\nconst HOME_CACHE_KEY = 'stratoscan_home_v1';\n"
         + "function cachedHome()" + html.split("function cachedHome()")[1].split("function useCachedHome")[0]
         + "//" + html.split("// ---- A location change reaches a running page")[1].split("// ---- end of the location re-check")[0])

if not shutil.which("node"):
    print("skip behaviour checks (no node)")
else:
    def run(scenario, override="null"):
        js = r"""
let now = 1000; const timers = [];   // performance.now() is never 0 on a running page
const performance = { now: () => now };
function setTimeout(fn, ms) { timers.push({ at: now + ms, fn }); }
async function advance(ms) { const end = now + ms; for (;;) { timers.sort((a, b) => a.at - b.at); const t = timers[0]; if (!t || t.at > end) break; timers.shift(); now = t.at; t.fn(); await null; } now = end; }
let reloads = 0; const location = { reload: () => { reloads++; } };
const store = new Map();
const sessionStorage = { getItem: k => store.has(k) ? store.get(k) : null, setItem: (k, v) => store.set(k, v), removeItem: k => store.delete(k) };
const lstore = new Map();
const localStorage = { getItem: k => lstore.has(k) ? lstore.get(k) : null, setItem: (k, v) => lstore.set(k, v) };
const window = { addEventListener() {} };
let lightningAlerted = false; const planes = new Map();
const HOME_OVERRIDE = OVERRIDE_VALUE;
const RECEIVER_URL = '/tar1090/data/receiver.json';
const LOCAL_TIMEOUT_MS = 5000;
function timeLimit(ms) { return { ms }; }
let home = { lat: 35.8776, lon: -78.7875 }; let homeFromCache = false;
lstore.set('stratoscan_home_v1', JSON.stringify(home));
let answer = null; let asks = 0; let lastOpts = null; let hang = null;
async function fetch(url, opts) {
  asks++; lastOpts = opts;
  if (hang) return hang;
  const a = answer;
  if (a instanceof Error) throw a;
  return { ok: a.ok !== false, json: async () => { if (a.body instanceof Error) throw a.body; return a.body; } };
}
""".replace("OVERRIDE_VALUE", override) + block + r"""
const out = {};
(async () => {
SCENARIO
console.log(JSON.stringify(out));
})();
""".replace("SCENARIO", scenario)
        r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
        try:
            return json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            print(r.stderr[-800:])
            return {}

    # (a) a real move: one reload, and the new home remembered
    o = run(r"""
answer = { body: { lat: 35.9000, lon: -78.7875, refresh: 1000 } };
await recheckHome();
out.reloads = reloads; out.saved = JSON.parse(lstore.get(HOME_CACHE_KEY));
out.noStore = lastOpts && lastOpts.cache === 'no-store';
await recheckHome(); await recheckHome();
out.asksAfter = asks; out.reloadsAfter = reloads;
""")
    check(o.get("reloads") == 1, "a move of more than 0.001 degrees reloads the page")
    check(o.get("saved") == {"lat": 35.9, "lon": -78.7875}, "and remembers the new home first")
    check(o.get("noStore") is True, "asking past the browser's cache")
    check(o.get("asksAfter") == 1 and o.get("reloadsAfter") == 1,
          "once a reload is asked for, later checks neither ask nor reload again")

    # (b) the same place, or jitter under 0.001 degrees: nothing
    o = run(r"""
answer = { body: { lat: 35.8776, lon: -78.7875 } }; await recheckHome();
answer = { body: { lat: 35.8776 + 0.0008, lon: -78.7875 + 0.0007 } }; await recheckHome();
out.reloads = reloads; out.asks = asks; out.saved = JSON.parse(lstore.get(HOME_CACHE_KEY));
// the public page: the gateway rounds receiver.json to two places, every time
home = { lat: 35.88, lon: -78.79 };
answer = { body: { lat: 35.88, lon: -78.79 } }; await recheckHome(); await recheckHome();
out.publicReloads = reloads; out.publicAsks = asks;
""")
    check(o.get("asks") == 2 and o.get("reloads") == 0,
          "the same place, or jitter under 0.001 degrees, never reloads")
    check(o.get("publicAsks") == 4 and o.get("publicReloads") == 0,
          "nor does the public page's rounded answer, which is the same each time")
    check(o.get("saved") == {"lat": 35.8776, "lon": -78.7875}, "and the remembered home is left alone")

    # (c) a failed, refused, broken or position-less answer: nothing
    o = run(r"""
answer = new TypeError('Failed to fetch'); await recheckHome();
const te = new Error('No answer in time'); te.name = 'TimeoutError'; answer = te; await recheckHome();
answer = { ok: false, body: { lat: 10, lon: 10 } }; await recheckHome();
answer = { body: new SyntaxError('bad json') }; await recheckHome();
answer = { body: {} }; await recheckHome();
answer = { body: { lat: null, lon: null } }; await recheckHome();
answer = { body: { lat: '36.5', lon: '-78' } }; await recheckHome();
answer = { body: null }; await recheckHome();
out.asks = asks; out.reloads = reloads; out.inFlight = homeRecheck !== null;
""")
    check(o.get("asks") == 8 and o.get("reloads") == 0,
          "a failed, timed-out, refused, unreadable or position-less answer never reloads")
    check(o.get("inFlight") is False, "and none of them leaves a check stuck in flight")

    # (d) a home fixed by hand: never asked
    o = run(r"""
answer = { body: { lat: 40, lon: -70 } }; await recheckHome();
out.asks = asks; out.reloads = reloads;
""", override="{ lat: 35.8776, lon: -78.7875 }")
    check(o.get("asks") == 0 and o.get("reloads") == 0, "with HOME_OVERRIDE set, the receiver is not asked")

    # no live home yet (none, or only the cached one): loadHome's own retry owns that
    o = run(r"""
answer = { body: { lat: 40, lon: -70 } };
homeFromCache = true; await recheckHome();
home = null; homeFromCache = false; await recheckHome();
out.asks = asks; out.reloads = reloads;
""")
    check(o.get("asks") == 0 and o.get("reloads") == 0, "without a live home it leaves the asking to loadHome")

    # (e) one at a time, and one reload while it waits for quiet
    o = run(r"""
let release; hang = new Promise(r => { release = r; });
const p1 = recheckHome(); const p2 = recheckHome();
out.oneAsk = asks === 1 && p1 === p2;
release({ ok: true, json: async () => ({ lat: 36.5, lon: -78.7875 }) }); await p1;
hang = null;
// a chime is sounding, so the reload waits; checks in the meantime do nothing
out.reloadsAtOnce = reloads;
answer = { body: { lat: 37.0, lon: -78.7875 } };
await recheckHome(); await recheckHome();
out.asksWhileWaiting = asks;
""")
    check(o.get("oneAsk") is True, "a second check while one is in flight shares it rather than asking again")
    check(o.get("reloadsAtOnce") == 1 and o.get("asksWhileWaiting") == 1,
          "a move reloads once, and checks after it neither ask nor schedule another")

    o = run(r"""
markSoundBusy(3000);
answer = { body: { lat: 36.5, lon: -78.7875 } }; await recheckHome();
out.held = reloads === 0;
answer = { body: { lat: 37.0, lon: -78.7875 } }; await recheckHome(); await recheckHome();
out.pending = timers.length;
await advance(4000);
out.reloads = reloads;
await advance(120000);
out.reloadsLater = reloads;
""")
    check(o.get("held") is True, "a move during a chime waits for the chime to end")
    check(o.get("pending") == 1, "and further checks while it waits add no second wait")
    check(o.get("reloads") == 1 and o.get("reloadsLater") == 1, "then it reloads exactly once")

    # a reload already waiting (the memory guard's) is not doubled
    o = run(r"""
markSoundBusy(3000); reloadWhenQuiet();
answer = { body: { lat: 36.5, lon: -78.7875 } }; await recheckHome();
out.pending = timers.length; out.saved = JSON.parse(lstore.get(HOME_CACHE_KEY));
await advance(4000); out.reloads = reloads;
""")
    check(o.get("pending") == 1 and o.get("reloads") == 1,
          "a move while another reload is waiting rides on that one")
    check(o.get("saved") == {"lat": 36.5, "lon": -78.7875}, "with the new home remembered for it")

print("home moves checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
