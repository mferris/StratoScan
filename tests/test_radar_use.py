#!/usr/bin/env python3
"""What a radar is used for: flight tracking or aircraft spotting (#242).

Asked at first setup on the radar's screen and its setup page (and by the
app), with a way past, and sent with the claim, never before it. With
nothing said, or "aircraft", the radar is exactly as it was. With "flights"
its own screen names one aircraft arriving at the home airport, under the
aircraft count, and nothing else changes: no alert, chime, wake or setting.

Covered: saving it (both claims, an unknown word, a password change, the
later change from the screen, both resets), who is told it (/onboard only;
hello says only that there is a question, and only before setup), every rule
for the line, and the questions and the Device setup row. The page's own code
runs under node with stand-ins.

Run: python3 tests/test_radar_use.py
"""
import http.client
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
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


# ==== the server ==============================================================
spec = importlib.util.spec_from_file_location("ss_use", ROOT / "deploy" / "setup-server.py")
ss = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ss)
tmp = tempfile.mkdtemp()
ss.STATE_DIR = tmp
ss.STATE_FILE = os.path.join(tmp, "setup.json")
ss.CLAIM_FILE = os.path.join(tmp, "claim-code")
with open(ss.CLAIM_FILE, "w") as f:
    f.write("K7Q2XM\n")
ss.peer_uid = lambda peer, local, tables=None: 1000
ss.kiosk_uid = lambda: 1000
ss._onboard_probe = lambda: ({"ok": False}, None, None)
ss.lan_addresses = lambda: []
ss.public_address_check = lambda: {"ok": None}
ss.public_setup = lambda probe=None: None
ss.boot_info = lambda: {}
ss.actual_location = lambda: None
ss.actual_airport = lambda: None
health_ok = {"ok": True}
PW = "test-only-notsecret"
PW2 = "test-only-notsecret-2"


def fake_setupd(verb, params=None, timeout=120):
    if verb == "set_health_report" and not health_ok["ok"]:
        return {"ok": False, "code": "timeout"}
    if verb == "reset_full":                  # what setupd does to this file (checked below)
        os.unlink(ss.STATE_FILE)
    return {"ok": True, "result": {"verb": verb}}


ss.call_setupd = fake_setupd
saves = []
_save = ss.save_state


def save_state(st):
    saves.append(json.loads(json.dumps(st)))
    _save(st)


ss.save_state = save_state


def state():
    return ss.load_state()


def reset(st=None):
    ss._fail.clear()
    ss._good.clear()
    ss._good_state.update(loaded=False, salt=None)
    ss._fail_all.update(count=0, until=0.0, last=ss.time.time())
    with open(ss.STATE_FILE, "w") as f:
        json.dump(st or {"schema": 1, "claimed": False}, f)
    saves.clear()


page = ss.Server(("127.0.0.1", 0), ss.Handler)
screen = ss.Server(("127.0.0.1", 0), ss.OnboardHandler)
for s in (page, screen):
    threading.Thread(target=s.serve_forever, daemon=True).start()
SCREEN = {"Host": "127.0.0.1:8090", "Origin": "http://localhost", "X-StratoScan-Claim": "K7Q2XM"}


def ask(srv, method, path, body=None, headers=None):
    h = {"Host": "127.0.0.1", "Content-Type": "application/json"}
    h.update(headers or (SCREEN if srv is screen else {}))
    c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=10)
    c.request(method, path, body=json.dumps(body).encode() if body is not None else None, headers=h)
    r = c.getresponse()
    raw = r.read()
    c.close()
    try:
        return r.status, json.loads(raw or b"{}")
    except ValueError:
        return r.status, {}


def claim_page(extra):
    return ask(page, "POST", "/setup/api/claim", dict({"claimCode": "K7Q2XM", "password": PW}, **extra))


def claim_screen(extra):
    return ask(screen, "POST", "/onboard/password", dict({"password": PW}, **extra))


ODD = ("planes", "", "FLIGHTS", None, 7, True, ["flights"], {"use": "flights"})
for where, claim in (("setup page and app", claim_page), ("radar's screen", claim_screen)):
    for use in ("flights", "aircraft"):
        reset()
        code, body = claim({"use": use, "healthReports": True})
        check(code == 200 and state().get("claimed") is True and state().get("use") == use,
              f"{where}: a claim with {use} keeps it")
        check(len(saves) == 1 and saves[0]["claimed"] is True and saves[0]["use"] == use,
              "   in the same save as the claim")
        check(use not in json.dumps(body), "   and the reply doesn't repeat it")
    ok = []
    for odd in ODD:
        reset()
        code, _ = claim({"use": odd})
        ok.append(code == 200 and state().get("claimed") is True and "use" not in state())
    check(all(ok), f"{where}: an unknown value is ignored and never blocks the claim ({ok.count(True)} of {len(ODD)})")
    reset()
    code, _ = claim({})
    check(code == 200 and state().get("claimed") is True and "use" not in state(),
          f"{where}: Skip, or an older client, claims with none stored")
    reset({"schema": 1, "claimed": False, "use": "flights"})
    claim({})
    check("use" not in state(), f"{where}: and a stray one from before the claim doesn't count")
    reset()
    health_ok["ok"] = False
    code, _ = claim({"use": "flights", "healthReports": True})
    health_ok["ok"] = True
    check(code == 503 and not state().get("claimed") and "use" not in state(),
          f"{where}: a claim refused for its health answer stores nothing")
reset()
code, _ = ask(page, "POST", "/setup/api/claim", {"claimCode": "WRONG1", "password": PW, "use": "flights"})
check(code == 403 and "use" not in state(), "a wrong code stores nothing")

SET_UP = {"schema": 1, "claimed": True, "password": ss.hash_password(PW)}
for before in (None, "aircraft"):
    reset(dict(SET_UP, **({"use": before} if before else {})))
    code, _ = ask(screen, "POST", "/onboard/password", {"password": PW2, "use": "flights"})
    check(code == 200 and state().get("use") == before and ss.verify_password(PW2, state()["password"]),
          f"a password change on a radar already set up ignores the field (it stays {before})")
code, _ = claim_page({"use": "flights"})
check(code == 409 and state().get("use") == "aircraft", "and so does a second claim")

# changed later, on the radar's screen
reset(SET_UP)
code, body = ask(screen, "POST", "/onboard/use", {"use": "flights"})
check(code == 200 and body == {"result": {"use": "flights"}} and state().get("use") == "flights",
      "Device setup changes it")
before = json.dumps(state(), sort_keys=True)
codes = [ask(screen, "POST", "/onboard/use", {"use": odd})[0] for odd in ODD] + [ask(screen, "POST", "/onboard/use", {})[0]]
check(set(codes) == {400} and json.dumps(state(), sort_keys=True) == before, "an unknown value there is refused, 400, and changes nothing")
code, _ = ask(page, "POST", "/onboard/use", {"use": "aircraft"})
check(code != 200 and state().get("use") == "flights", "the setup page's listener has no such route")
reset()
code, body = ask(screen, "POST", "/onboard/use", {"use": "flights"})
check(code == 409 and body["error"]["code"] == "not_claimed" and "use" not in state() and not saves,
      "nor before the radar is set up: it goes with the claim")

# who is told
for st, uses in (({"schema": 1, "claimed": False}, ["flights", "aircraft"]), (dict(SET_UP, use="flights"), None),
                 (SET_UP, None)):
    reset(st)
    code, h = ask(page, "GET", "/setup/api/hello")
    check(code == 200 and h.get("uses") == uses and ("uses" in h) == (uses is not None) and "use" not in h
          and (uses or "flights" not in json.dumps(h)),
          f"hello {'offers the question' if uses else 'says nothing'} on a radar {'not set up' if uses else 'set up, with ' + str(st.get('use'))}")
for stored, told in (("flights", "flights"), ("aircraft", "aircraft"), (None, None), ("planes", None), (["flights"], None)):
    reset(dict(SET_UP, **({"use": stored} if stored else {})))
    code, o = ask(screen, "GET", "/onboard")
    check(code == 200 and "use" in o and o["use"] == told, f"/onboard gives the radar's screen {told} for a stored {stored}")
reset(dict(SET_UP, use="flights"))
code, tok = ask(page, "POST", "/setup/api/login", {"password": PW})
code, st = ask(page, "GET", "/setup/api/status", headers={"Host": "127.0.0.1", "Authorization": "Bearer " + tok["token"]})
check("use" not in st, "the setup page's status doesn't give it either")
check('"use"' not in (ROOT / "deploy" / "heartbeat.py").read_text(), "and no health report carries it")

# both resets
AUTH = {"Host": "127.0.0.1", "Authorization": "Bearer " + tok["token"]}
code, _ = ask(page, "POST", "/setup/api/reset", {"currentPassword": PW, "scope": "settings", "confirm": "RESET"}, AUTH)
check(code == 200 and "use" not in state() and state().get("claimed") is True,
      "a settings reset drops it, and the radar stays set up (so it isn't asked again)")
reset(dict(SET_UP, use="flights"))
code, _ = ask(screen, "POST", "/onboard/reset", {"confirm": "ERASE"})
check(code == 200 and not os.path.exists(ss.STATE_FILE) and "use" not in state(), "an erase does too")
erase = (ROOT / "deploy" / "setupd.py").read_text()
check(re.search(r'(for path in|paths =) \(os\.path\.join\(STATE_DIR, "setup\.json"\)', erase) is not None,
      "   (setupd's erase deletes the file it is in)")
page.shutdown()
screen.shutdown()

# ==== the pages =================================================================
html = (ROOT / "index.html").read_text()
ui = (ROOT / "deploy" / "setup-ui.html").read_text()


def between(text, start, end):
    assert text.count(start) >= 1, start
    return start + text.split(start, 1)[1].split(end, 1)[0] + end


def fn(name):
    return between(html, name, "\n}\n")


arrivals = "//" + between(html, "// ---- The next arrival, for flight tracking", "// ---- end of the next arrival")
# "aircraft" and not said are today's radar: only the arrival line reads it.
outside = html.replace(arrivals[2:], "").replace(fn("function noteOnboard(d)"), "")
outside = "\n".join(l for l in outside.splitlines() if not l.strip().startswith("//"))
check(re.findall(r"^.*\bradarUse\b.*$", outside, re.M) == ["let radarUse = null;",
      "      radarUse = useId(r && r.result && r.result.use);"],
      "nothing but the arrival line reads what the radar is for, so alerts and settings are the same in both")
code_only = re.sub(r"//[^\n]*", "", arrivals)
check(not re.search(r"alertSettings|play|chime|speak|/wake|wakeScreen|showToast|localStorage|sessionStorage|addEventListener|ghost", code_only),
      "and the line touches no alert, sound, wake, stored setting, tap or network aircraft")
check("radarUse" not in "".join(re.findall(r"localStorage\.setItem\([^\n]*", html)), "the page keeps no copy of its own")
hud = between(html, '<div class="hud">', "\n  </div>")
check(re.search(r'id="count">0 AIRCRAFT</div>\s*<div class="arrive" id="arrive" hidden></div>', hud) is not None,
      "the line is under the aircraft count, hidden until it has something to say")
check("pointer-events: none" in between(html, "  .hud {", "}"), "taps still pass through that block")
check("if (ON_DEVICE) setInterval(arrivalTick, ARRIVAL_TICK_MS);" in html and "const ARRIVAL_TICK_MS = 1000;" in html
      and html.count("arrivalTick") == 2 and html.count("arrivalText()") == 2,
      "worked out once a second, on the radar only, and never in the draw loop")

if not shutil.which("node"):
    print("skip page behavior (no node)")
    print(f"\n{fails} failure(s)")
    sys.exit(1 if fails else 0)


def node(js):
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        print(r.stdout[-1500:], r.stderr[-3000:])
        return {}


# ---- the line ------------------------------------------------------------------
airport = between(html, "let AIRPORT = {", "\n};\n") + between(html, "let airportGiven = null;", "const AIRPORT_PROXIMITY_NM")
airport = airport.rsplit("const AIRPORT_PROXIMITY_NM", 1)[0]
LINE = r"""
let clock = 100000; const performance = { now: () => clock };
const out = {};
let ON_DEVICE = true, STALE_MS = 15000, LOCAL_TIMEOUT_MS = 1;
const timeLimit = () => undefined, drain = () => {};
let lastGoodFetch = clock, connected = true;
const planes = new Map(), hexTypeCache = new Map();
const NOTABLE_GROUPS = { hiddenMask: 12 };
let deviceClaimCode = null, netInfo, netInfoReachable; function renderNetStatus() {}
let config = { status: 200, body: { airport: { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 } } };
async function fetch() { return { ok: config.status === 200, status: config.status, json: async () => config.body }; }
let approachLoads = 0; function loadApproachPoints() { approachLoads++; }
let healthAnswer = { available: true, enabled: true }, healthAsks = 0;
async function deviceApi(path) { if (path !== '/onboard/health') throw new Error(path); healthAsks++; if (healthAnswer instanceof Error) throw healthAnswer; return healthAnswer; }
const el = { hidden: true, textContent: '' }; let writes = 0;
const document = { getElementById: () => el };
function setText(node, e, v) { if (e._text === v) return; e._text = v; e.textContent = v; writes++; }
let radarUse = null;
""" + airport + between(html, "const APPROACH_MAX_OFF_DEG", "\n") + between(html, "const APPROACH_ANY_HEADING_NM", "\n") \
    + between(html, "const APPROACH_MAX_CLIMB_FPM", "\n") \
    + "".join(fn(f) for f in ("function haversineBearingRange(", "function onApproachLeg(", "function shardDbFlags(",
                              "function hiddenOf(", "function flagsKnown(", "function noteOnboard(d)")) \
    + between(html, "let airportRecheck = null;", "\n}\n") + arrivals + r"""
// 14 nm south of RDU, heading north to it, descending.
const at = (nm, over = {}) => ({ hex: 'aaaaaa', cs: 'XXX123', lat: 35.8776 - nm / 60, lon: -78.7875, alt: 4000,
  realHdg: 0, vrate: -700, category: 'A3', dbFlags: 0,
  feedRoute: { plausible: true, stops: [{ code: 'ATL', city: 'Atlanta' }, { code: 'RDU', city: 'Raleigh/Durham' }] }, ...over });
const route = (codes, plausible = true) => ({ feedRoute: { plausible, stops: codes.map(code => ({ code })) } });
const settle = async () => { for (let i = 0; i < 8; i++) await null; };
async function show(...list) {
  planes.clear(); list.forEach((p, i) => { p = p.hex === 'aaaaaa' && i ? { ...p, hex: 'bbbbb' + i } : p; planes.set(p.hex, p); });
  lastGoodFetch = clock; arrivalTick(); await settle(); arrivalTick();
  return el.hidden ? '' : el.textContent;
}
(async () => {
  await loadAirportConfig();
"""
r = node(LINE + r"""
  for (const use of [undefined, null, 'aircraft', 'planes']) {
    noteOnboard({ claimed: true, use });
    (out.off ||= []).push(await show(at(14)));
  }
  out.offAsks = healthAsks; out.offWrites = writes;
  noteOnboard({ claimed: true, use: 'flights' });
  out.on = await show(at(14));
  noteOnboard(null); noteOnboard({ error: 'x' });
  out.kept = await show(at(14));
  const no = out.no = {};
  no.hidden = await show(at(14, { dbFlags: 8 }));
  no.hiddenPia = await show(at(14, { dbFlags: 4 }));
  no.unknownFlags = await show(at(14, { dbFlags: null }));
  hexTypeCache.set('aaaaaa', { dbFlags: 8 });
  no.hiddenByDatabase = await show(at(14)); hexTypeCache.clear();
  no.unconfirmed = await show(at(14, route(['ATL', 'RDU'], false)));
  no.noRoute = await show(at(14, { feedRoute: null }));
  no.threeStops = await show(at(14, route(['ATL', 'CLT', 'RDU'])));
  no.oneStop = await show(at(14, route(['RDU'])));
  no.departure = await show(at(14, route(['RDU', 'ATL'])));
  no.elsewhere = await show(at(14, route(['ATL', 'BWI'])));
  no.noOrigin = await show(at(14, route([null, 'RDU'])));
  no.oldRouteOnReturn = await show(at(14, { realHdg: 180 }));
  no.climbing = await show(at(14, { vrate: 1500 }));
  no.helicopter = await show(at(14, { category: 'A7' }));
  no.low = await show(at(1, { alt: 935 }));
  no.ground = await show(at(0.2, { alt: 'ground' }));
  no.noAltitude = await show(at(14, { alt: null }));
  no.noPosition = await show(at(14, { lat: null, lon: null }));
  no.none = await show();
  out.justAbove = await show(at(1, { alt: 936 }));
  out.last = await show(at(0.3, { alt: 936 }));
  // several: the nearest, then the same one until it no longer qualifies
  const near = at(9, { hex: 'cccccc', cs: 'XXX9' }), far = at(30, { hex: 'dddddd', cs: 'XXX30' });
  out.nearest = await show(far, near);
  far.lat = 35.8776 - 5 / 60;
  out.same = await show(far, near);
  near.alt = 'ground';
  out.next = await show(far, near);
  out.gone = await show(near);
  // no signal: nothing named from old positions
  planes.set('aaaaaa', at(14)); clock += 20000; arrivalTick(); out.stale = el.hidden;
  // the radar refuses or errors: NO SIGNAL at once, so the line goes at once, though the last good answer is recent
  out.beforeError = await show(at(14)); connected = false; arrivalTick(); out.refused = el.hidden;
  connected = true; arrivalTick(); out.answered = el.hidden ? '' : el.textContent;
  // elsewhere than on the radar itself
  ON_DEVICE = false; const asks = healthAsks; clock += 200000; out.browser = await show(at(14)); out.browserAsks = healthAsks - asks; ON_DEVICE = true;
  // text is written, and laid out, only when it changes
  await show(at(14)); const w = writes; for (let i = 0; i < 20; i++) arrivalTick(); out.rewrites = writes - w;
  // back to today
  noteOnboard({ claimed: true, use: 'aircraft' }); out.back = await show(at(14));
  noteOnboard({ claimed: true, use: 'flights' }); await show(at(14));
  noteOnboard({ claimed: false, use: null }); out.erased = await show(at(14));
  console.log(JSON.stringify(out));
})();
""")
LINE_14 = "ARRIVING AT RDU: XXX123 FROM ATL, 14 NM TO GO"
check(r.get("off") == ["", "", "", ""] and r.get("offAsks") == 0 and r.get("offWrites") <= 1,
      "nothing said, \"aircraft\" or an unknown word: no line, and nothing extra is asked of the radar")
check(r.get("on") == LINE_14, f"flights: {r.get('on')}")
check(r.get("kept") == LINE_14, "an answer that fails or says nothing leaves it")
for k, v in (r.get("no") or {"missing": "?"}).items():
    check(v == "", f"   not named: {k}")
check(r.get("justAbove", "").endswith(", 1 NM TO GO") and r.get("last", "").endswith(", 1 NM TO GO"),
      "named until 500 ft above the field, and never 0 to go")
check(" XXX9 " in r.get("nearest", ""), "of several, the nearest the airport")
check(" XXX9 " in r.get("same", ""), "kept while it qualifies, though another is nearer")
check(" XXX30 " in r.get("next", ""), "then the next")
check(r.get("gone") == "", "none left: no line")
check(r.get("stale") is True, "no line from old positions with NO SIGNAL")
check(r.get("beforeError") == LINE_14 and r.get("refused") is True and r.get("answered") == LINE_14,
      "nor from the first failed answer, when NO SIGNAL shows at once; back with the next good one")
check("const stale = !connected || (now - lastGoodFetch) > STALE_MS;" in fn("function updateStatus()")
      and "if (!connected || performance.now() - lastGoodFetch > STALE_MS) return '';" in arrivals,
      "by the same rule as NO SIGNAL itself")
check(r.get("browser") == "" and r.get("browserAsks") == 0, "a browser at home or on the public page never shows it, and asks nothing")
check(r.get("rewrites") == 0, "the text is written only when it changes")
check(r.get("back") == "" and r.get("erased") == "", "set back to aircraft, or erased: gone")

r = node(LINE + r"""
  noteOnboard({ claimed: true, use: 'flights' });
  // the page starts with RDU standing in: it is not the airport until config.json says so
  config = { status: 503 }; airportGiven = null; await loadAirportConfig(); out.unknown = await show(at(14));
  config = { status: 404 }; await loadAirportConfig(); out.none = await show(at(14));
  config = { status: 200, body: {} }; airportGiven = null; await loadAirportConfig(); out.empty = await show();
  config = { status: 200, body: { airport: { lat: 1, lon: 2 } } }; await loadAirportConfig(); out.noCode = await show(at(14));
  // RDU chosen elsewhere, the very airport standing in: the minute's re-check sees it
  AIRPORT = { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 }; airportGiven = '';
  config = { status: 200, body: { airport: { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 } } };
  await recheckAirport(); out.chosen = await show(at(14)); out.chosenLoads = approachLoads;
  config = { status: 404 }; await recheckAirport(); out.cleared = await show(at(14));
  // a field with no IATA code: both sides use its ICAO code
  config = { status: 200, body: { airport: { code: 'XXYY', lat: 35.8776, lon: -78.7875, elevFt: 435 } } };
  await recheckAirport(); out.icao = await show(at(14, route(['ATL', 'XXYY']))); out.icaoOther = await show(at(14));
  // health reports
  config = { status: 200, body: { airport: { code: 'RDU', lat: 35.8776, lon: -78.7875, elevFt: 435 } } }; await recheckAirport();
  healthAnswer = { available: true, enabled: false }; clock += 61000; out.healthOff = await show(at(14));
  airportGiven = ''; out.healthOffNoAirport = await show(at(14)); airportGiven = 'RDU';
  const asks = healthAsks; clock += 30000; await show(at(14)); out.asksIn30 = healthAsks - asks;
  healthAnswer = { available: true, enabled: true }; clock += 61000; out.healthOn = await show(at(14));
  healthAnswer = { available: false }; clock += 61000; out.busy = await show(at(14));
  healthAnswer = new Error('timeout'); clock += 61000; out.failed = await show(at(14));
  arrivalHealthOn = null; out.neverSaid = await show(at(14));
  console.log(JSON.stringify(out));
})();
""")
NO_AIRPORT = "SET YOUR HOME AIRPORT TO SEE ARRIVALS"
check(r.get("unknown") == "", "config.json not answering: no line, not RDU's arrivals")
check(r.get("none") == NO_AIRPORT and r.get("empty") == NO_AIRPORT, "no airport set: the line says to set one")
check(r.get("noCode") == "", "an airport with no code to go by: no line, never RDU's name")
check(r.get("chosen") == LINE_14 and r.get("chosenLoads") == 0, "RDU chosen on a radar that had none: picked up within the minute")
check(r.get("cleared") == NO_AIRPORT, "and cleared by a settings reset, too")
check(r.get("icao") == "ARRIVING AT XXYY: XXX123 FROM ATL, 14 NM TO GO" and r.get("icaoOther") == "",
      "a field with only an ICAO code matches by it, and only it")
check(r.get("healthOff") == "" and r.get("healthOffNoAirport") == "", "health reports off: no line of either kind, though old routes are kept")
check(r.get("asksIn30") == 0, "asked at most once a minute")
check(r.get("healthOn") == LINE_14, "back on: the line is back")
check(r.get("busy") == LINE_14 and r.get("failed") == LINE_14 and r.get("neverSaid") == "",
      "a radar too busy to say leaves the last word standing; with none yet, no line")
upd = between(html, "function applyUpdate(list) {", "\n}\n")
check("if (pl) pl.feedRoute = (n.hasCallsign && c.route) || null;" in upd, "the route is this poll's own, only with a real callsign")

# ---- the tags beside it -----------------------------------------------------------
# The page's own passes 3 and 4 on a 1080 px screen: the line makes the HUD
# taller and wider, and the tags it moves must not land on the others.
draw = html[html.index("function drawPlanes(dt) {"):]
passes = "  const sorted = inRange" + between(draw, "  const sorted = inRange", "  mapKeyBadges = badges;")[len("  const sorted = inRange"):].replace("  mapKeyBadges = badges;", "")
consts = "".join(re.search(rf"^const {c}\b[^\n]*\n", html, re.M).group(0) for c in (
    "R", "CX", "LABEL_RING_RADIUS", "LABEL_MARGIN", "LABEL_SEPARATION_PASSES", "LABEL_BOUND_RADIUS"))
size = re.search(r"^const W\b[^\n]*\n", html, re.M).group(0)
r = node(re.sub(r"canvas\.(width|height)", re.search(r'id="radar" width="(\d+)"', html).group(1), size) + consts + "".join(fn(f) for f in ("function ringPointForAngle(", "function tagClearOf(", "function tagBelowHud(")) + r"""
const S = 1080, scale = S / W, stageRect = { left: 0, top: 0, width: S, height: S };
const arriveEl = { hidden: true }, viewFeedOn = false, RANGE_NM = 50, view = { scale: 1 }, leaderNodes = new Map();
const NONE = { left: 0, top: 0, width: 0, height: 0 };
const mapKeyBtnBoxEl = { getBoundingClientRect: () => NONE }, mapKeyCardBoxEl = { hidden: true, getBoundingClientRect: () => NONE };
let mapKeyCardRaised = 0, followHex = null, hud;
const setMapKeyCardFit = () => {}, setMapKeyCardSqueezed = () => {}, setStyle = () => {}, placeLeader = () => {}, hasAirlineBadge = () => false;
const hudEl = { getBoundingClientRect: () => hud };
const HUD = { today: { left: 412, right: 668, top: 65, bottom: 94 }, line: { left: 380, right: 700, top: 65, bottom: 111 } };
function place(tags, up) {
  arriveEl.hidden = !up; hud = up ? HUD.line : HUD.today;
  const inRange = tags.map(([bearing, w, h], i) => ({ hex: 'h' + i, bearing, labelAngle: bearing, labelW: w, labelH: h, anchorX: 540, anchorY: 540, node: {}, opacity: 1 }));
""" + passes + r"""
  return inRange.map(p => ({ x: p.labelX, y: p.labelY, w: p.labelW, h: p.labelH }));
}
const over = (a, b) => Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x) > 3 && Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y) > 3;
const inside = b => [[b.x, b.y], [b.x + b.w, b.y], [b.x, b.y + b.h], [b.x + b.w, b.y + b.h]].every(([x, y]) => Math.hypot(x - 540, y - 540) <= LABEL_BOUND_RADIUS * scale + 0.01);
const onHud = b => b.y < hud.bottom && b.x < hud.right && b.x + b.w > hud.left;
const out = { pairs: 0, over: 0, overToday: 0, outside: 0, hud: 0 };
out.near330 = [];
for (const [w, h] of [[110, 44], [130, 50]]) for (const order of [[323, 335], [335, 323], [324, 336], [336, 324]]) {
  const [a, b] = place(order.map(d => [d, w, h]), true);
  out.near330.push(!over(a, b) && inside(a) && inside(b) && !onHud(a) && !onHud(b));
}
for (const [w, h] of [[110, 44], [130, 50], [110, 80]]) for (let i = -60; i <= 60; i++) for (let j = -60; j <= 60; j++) {
  if (i === j) continue;
  const tags = [[(i + 360) % 360, w, h], [(j + 360) % 360, w, h]];
  out.overToday += over(...place(tags, false));
  const got = place(tags, true);
  out.pairs++; out.over += over(...got); out.outside += got.some(b => !inside(b)); out.hud += got.some(onHud);
}
// a crowd
let seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
out.crowd = 0; out.crowdToday = 0; out.crowdHud = 0;
const count = bs => bs.reduce((n, a, i) => n + bs.slice(i + 1).filter(b => over(a, b)).length, 0);
for (let k = 0; k < 300; k++) {
  const tags = Array.from({ length: 12 }, () => [rnd() * 360, 90 + rnd() * 50, 30 + rnd() * 50]);
  out.crowdToday += count(place(tags, false));
  const got = place(tags, true); out.crowd += count(got); out.crowdHud += got.some(onHud);
}
// without the line, exactly as before it: straight down, in the order they come
const alone = place([[0, 110, 44]], false)[0]; out.alone = [alone.x, alone.y];
const lone = place([[0, 110, 44]], true)[0]; out.lone = [lone.x, lone.y];
console.log(JSON.stringify(out));
""")
print("     ", r)
check(r.get("near330") == [True] * 8, "two tags 12 degrees apart by bearing 330, the line up: apart, in the circle, off the line, whichever comes first")
check(r.get("pairs", 0) > 40000 and r.get("over") == 0 and r.get("outside") == 0 and r.get("hud") == 0,
      "and so for every pair within 60 degrees of north")
check(r.get("overToday", 0) > 0, "   (the sweep does see tags that cover each other: today's, with no line, are left as they are)")
check(r.get("crowdHud") == 0 and r.get("crowd", 1e9) <= r.get("crowdToday", 0), "with twelve in the air, no more of them than without the line, and none on it")
check(r.get("alone") == [485, 102] and r.get("lone") == [485, 119], "one due north goes straight down, as ever")
check(passes.count("arrivalUp") == 3 and "let order = inRange;" in passes
      and "else ly = Math.max(2, Math.min(stageRect.height - p.labelH - 2, hudBottom));" in passes,
      "no line: the same order and the same move as before")

# ---- the screen's questions and row ----------------------------------------------
render = "function renderDeviceSetup()" + html.split("function renderDeviceSetup()", 1)[1].split("\nlet fleetState", 1)[0]
tap = "async function handleDeviceTap(row)" + html.split("async function handleDeviceTap(row)", 1)[1].split("\n// The logo markup", 1)[0]
words = between(html, "const HEALTH_CONSENT = ", "\n") + between(html, "const HEALTH_GIVEN_LINE = ", "\n") + between(html, "const HEALTH_KEPT_OFF = ", "\n")
FLOW = r"""
const out = {};
const esc = s => String(s);
const settingsPanelEl = {};
let deviceView = null, deviceStatus = null, deviceMsg = '', deviceBusy = false, wifiNets = [], airportRows = [], rebootPending = false;
let deviceClaimCode = null, healthState = null, fleetState = null, locationOffer = null, radarUse = null, arrivalHealthAt = 0;
let firstHealth = true, firstUse = null, asked = [];
const SETUP_PAGE_SIGN_IN = '';
function otaRow() { return ''; } function radiosRows() { return ''; } function healthRow() { return ''; } function deviceNetLine() { return ''; }
function refreshOnboarding() {} function refreshNetworkCompare() {} async function loadHealth() {}
""" + between(html, "const USE_NAMES = ", "\n") + between(html, "const useId = ", "\n") + words + render + tap + r"""
let panel = ''; const seen = [];
function renderSettingsPanel() { panel = renderDeviceSetup(); if (!deviceBusy) seen.push(deviceView); }
const posts = []; let refuse = null; let typed = 'test-only-notsecret';
async function openKeyboard() { return typed; }
async function deviceApi(path, opts) {
  posts.push([path, JSON.parse(opts.body)]);
  if (refuse) throw new Error(refuse);
  return { result: path === '/onboard/use' ? JSON.parse(opts.body) : { claimed: true } };
}
let status = null; async function loadDeviceStatus() { deviceStatus = status; }
const rows = () => [...panel.matchAll(/<div class="sp-menu-row" data-act="([^"]*)"(?: data-use="([^"]*)")?>\s*<div><div class="sp-label">([^<]*)/g)].map(m => [m[1], m[2], m[3]]);
const tapRow = label => { const r = rows().find(x => x[2] === label); return handleDeviceTap({ dataset: { act: r[0], use: r[1] } }); };
const row = () => { const m = /data-dev="use">(.*?)<div class="sp-chevron">/s.exec(panel); return m ? m[1].replace(/<[^>]+>/g, '|').replace(/[|\s]*\|[|\s]*/g, '|') : null; };
const fresh = (over = {}) => { deviceStatus = { claimed: false, firstHealth: { available: true }, ...over }; status = { claimed: true, use: null }; deviceView = null; posts.length = 0; seen.length = 0; typed = 'test-only-notsecret'; refuse = null; };
(async () => {
  for (const [key, label] of [['flights', 'Flight tracking'], ['aircraft', 'Aircraft spotting'], ['skip', 'Skip']]) {
    fresh();
    await handleDeviceTap({ dataset: { act: 'set-password' } });
    out[key] = { rows: rows(), title: /sp-title">([^<]*)/.exec(panel)[1], before: posts.length };
    await tapRow(label); out[key].next = deviceView;
    await handleDeviceTap({ dataset: { act: 'health-ask-next' } });
    out[key].posts = posts.slice(); out[key].end = deviceView;
  }
  fresh({ firstHealth: { available: false } });
  await handleDeviceTap({ dataset: { act: 'set-password' } }); const v = deviceView;
  await tapRow('Flight tracking'); out.noHealth = { view: v, seen: seen.slice(), posts: posts.slice() };
  // said once, then backed out and skipped: nothing left over
  fresh(); await handleDeviceTap({ dataset: { act: 'set-password' } }); await tapRow('Flight tracking');
  deviceView = null; await handleDeviceTap({ dataset: { act: 'set-password' } }); await tapRow('Skip');
  await handleDeviceTap({ dataset: { act: 'health-ask-next' } }); out.backThenSkip = posts.slice();
  // a radar in use: just the password
  fresh(); deviceStatus = { claimed: true, use: null }; firstUse = 'flights';
  await handleDeviceTap({ dataset: { act: 'set-password' } }); out.inUse = { seen: seen.slice(), posts: posts.slice() };
  // status not known yet: asked only if the screen has a setup code
  fresh(); deviceStatus = null; await handleDeviceTap({ dataset: { act: 'set-password' } }); out.unknown = deviceView;
  fresh(); deviceStatus = null; deviceClaimCode = 'K7Q2XM'; await handleDeviceTap({ dataset: { act: 'set-password' } }); out.unknownNew = deviceView; deviceClaimCode = null;
  // Device setup's row
  const at = (d, h) => { deviceStatus = d; healthState = h; deviceView = null; renderSettingsPanel(); return row(); };
  const on = { available: true, enabled: true }, off = { available: true, enabled: false };
  out.row = [at({ claimed: false }, on), at({ claimed: true, use: null }, off), at({ claimed: true, use: 'aircraft' }, off),
             at({ claimed: true, use: 'flights' }, on), at({ claimed: true, use: 'flights' }, off), at({ claimed: true, use: 'flights' }, null)];
  healthState = on; deviceStatus = { claimed: true, use: 'aircraft' }; posts.length = 0;
  await handleDeviceTap({ dataset: { dev: 'use' } });
  out.pick = { rows: rows(), title: /sp-title">([^<]*)/.exec(panel)[1], ticks: (panel.match(/&#10003;/g) || []).length };
  status = { claimed: true, use: 'flights' };
  await tapRow('Flight tracking'); out.changed = { posts: posts.slice(), radarUse, deviceView, row: row() };
  await handleDeviceTap({ dataset: { dev: 'use' } }); refuse = 'No.'; await tapRow('Aircraft spotting');
  out.refused = { radarUse, deviceView, said: panel.includes('No.'), busy: deviceBusy };
  console.log(JSON.stringify(out));
})();
"""
r = node(FLOW)
QUESTION = "What will you use this radar for?"
for key, label, use in (("flights", "Flight tracking", "flights"), ("aircraft", "Aircraft spotting", "aircraft"), ("skip", "Skip", None)):
    f = r.get(key) or {}
    if key == "flights":
        check(f.get("title") == QUESTION and f.get("rows") == [["use-ask", "flights", "Flight tracking"],
              ["use-ask", "aircraft", "Aircraft spotting"], ["use-ask", "", "Skip"]],
              "screen: first setup's password asks what the radar is for first: two choices and Skip")
    want = {"password": PW, "healthReports": True, **({"use": use} if use else {})}
    check(f.get("before") == 0 and f.get("next") == "healthAsk" and f.get("posts") == [["/onboard/password", want]]
          and f.get("end") is None,
          f"   {label}: then health reports, then {'the answer goes with' if use else 'nothing about it goes with'} the password")
f = r.get("noHealth") or {}
check(f.get("view") == "useAsk" and "healthAsk" not in f.get("seen", []) and f.get("posts") == [["/onboard/password", {"password": PW, "use": "flights"}]],
      "   without health reporting installed, straight to the password")
check(r.get("backThenSkip") == [["/onboard/password", {"password": PW, "healthReports": True}]], "   an answer backed out of, then skipped, isn't sent")
f = r.get("inUse") or {}
check(f.get("posts") == [["/onboard/password", {"password": PW}]] and not set(f.get("seen", [])) & {"useAsk", "healthAsk"},
      "screen: a radar in use is never asked when its password changes")
check(r.get("unknown") == "healthAsk" and r.get("unknownNew") == "useAsk", "   nor one that hasn't said whether it is set up")
row = r.get("row") or [None] * 6
check(row[0] is None, "Device setup: no row before setup")
check(row[1:4] == ["|What you use it for|Not set|", "|What you use it for|Aircraft spotting|", "|What you use it for|Flight tracking|"],
      f"   then the row says which: {row[1:4]}")
check(row[4] == "|What you use it for|Flight tracking|Arrivals need health reports on.|" and row[5] == row[3],
      "   and, with health reports off, that arrivals need them")
f = r.get("pick") or {}
check(f.get("title") == QUESTION and [x[2] for x in f.get("rows", [])] == ["Flight tracking", "Aircraft spotting"] and f.get("ticks") == 1,
      "   it opens on the two choices, the current one ticked")
f = r.get("changed") or {}
check(f.get("posts") == [["/onboard/use", {"use": "flights"}]] and f.get("radarUse") == "flights" and f.get("deviceView") is None
      and f.get("row") == "|What you use it for|Flight tracking|", "   and a tap changes it")
f = r.get("refused") or {}
check(f == {"radarUse": "flights", "deviceView": "use", "said": True, "busy": False}, "   a change the radar refused says so and changes nothing")

# ---- the setup page ----------------------------------------------------------------
bits = between(ui, '<div id="claimUseBits"', "\n    </div>")
check(QUESTION in bits and re.findall(r'<input type="radio" name="claimUse" value="(\w+)"> ([^<]+)<', bits)
      == [("flights", "Flight tracking"), ("aircraft", "Aircraft spotting")] and "checked" not in bits,
      "setup page: the claim card asks with two radio buttons, none selected")
check('class="hide"' in bits and ui.index('id="claimBits"') < ui.index('id="claimUseBits"') < ui.index('id="claimHealthBits"'),
      "   hidden until the radar says it can be asked, and before health reports")
boot = between(ui, "async function boot() {", "\n}\n")
auth = between(ui, "$('authBtn').onclick = async () => {", "\n};\n")
r = node(r"""
const els = {}; const $ = id => els[id] ||= { cls: new Set(['hide']), value: '', textContent: '', classList: null };
const el = $; const wrap = id => { const e = el(id); e.classList = { add: c => e.cls.add(c), remove: c => e.cls.delete(c), contains: c => e.cls.has(c), toggle: (c, on) => on ? e.cls.add(c) : e.cls.delete(c) }; return e; };
for (const id of ['authTitle','pwLabel','pwHint','claimBits','password','claimHealthBits','claimHealthGiven','claimUseBits','authMsg','sub','authBtn','claimCode','claimHealth','cardAuth','panels','healthMsg']) wrap(id);
let picked = null, HOSTNAME, TOKEN; const show = () => {}, hide = () => {}, refresh = () => {};
const otaLoad = refresh, healthLoad = refresh, faLoad = refresh, pairLoad = refresh, visitsLoad = refresh, fleetLoad = refresh;
const document = { querySelector: q => q === 'input[name="claimUse"]:checked' && picked ? { value: picked } : null };
let hello = {}; const posts = [];
async function api(path, opts) { if (path === 'hello') return hello; posts.push([path, JSON.parse(opts.body)]); return { token: 't-notsecret' }; }
""" + boot + auth + r"""
(async () => {
  const out = {};
  const go = async (h, p) => { els.claimBits.cls.add('hide'); els.claimUseBits.cls.add('hide'); hello = h; picked = p; await boot(); els.password.value = 'test-only-notsecret'; els.claimHealth.checked = true; posts.length = 0;
    const shown = !els.claimBits.cls.has('hide') && !els.claimUseBits.cls.has('hide'); await els.authBtn.onclick(); return [shown, posts[0]]; };
  const uses = ['flights', 'aircraft'];
  out.flights = await go({ claimed: false, uses }, 'flights');
  out.skip = await go({ claimed: false, uses }, null);
  out.old = await go({ claimed: false }, null);
  out.signIn = await go({ claimed: true }, 'flights');
  console.log(JSON.stringify(out));
})();
""")
first = {"password": PW, "claimCode": "", "healthReports": True}
check(r.get("flights") == [True, ["claim", dict(first, use="flights")]], "   and sends a choice with the claim")
check(r.get("skip") == [True, ["claim", first]], "   no choice: nothing sent")
check(r.get("old") == [False, ["claim", first]], "   a radar that doesn't offer it isn't asked about")
check(r.get("signIn") == [False, ["login", {"password": PW}]], "   and signing in never carries it")

print(f"\n{fails} failure(s)")
sys.exit(1 if fails else 0)
