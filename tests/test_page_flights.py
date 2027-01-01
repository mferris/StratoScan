#!/usr/bin/env python3
"""A phone's flights on the radar's screen (#168).

The flights a phone shares show on the round screen as they do in the app: a
row each with when it lands, a tap to follow, a second tap for the details,
one view that holds them all. The page asks the radar for them
(/api/watch-positions, which answers its own screen only), and never looks
anything else up for them. Following far away used to put the view beside the
aircraft and to end when the antenna lost it; both are checked.

The page runs whole in headless Chrome, driven over its DevTools socket by
node, against a stand-in radar on this computer; no other host can be
reached. Without Chrome or node only the page's source is checked.

Turbulence on a flight's way (#256) shows as in the app: wide bands on the
path with their colors named, a line in the row, the rest in the details. The
words are held to the app's own (Turbulence.swift). And the count of aircraft
is of what the dial shows, each once, heard and not heard told apart.

Run: python3 tests/test_page_flights.py [folder for three screenshots]
"""
import http.server
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


code = "\n".join(l for l in html.splitlines() if not l.strip().startswith("//"))


def function(head):
    start = code.index(head)
    return code[start:code.index("\n}\n", start) + 3]


# ---- the source ---------------------------------------------------------------
ask = function("async function refreshWatchFlights(")
check(code.count("/api/watch-positions") == 1 and code.count("fetch(FLIGHTS_URL") == 1
      and ask.index("if (!ON_DEVICE || PUBLIC_PAGE || networkPublic)") < ask.index("fetch("),
      "only the radar's own screen asks for the flights, never the public page")
panel = function("function showWatchPanel(")
check(not re.search(r"loadDetailPhoto|loadOwner|lookupType|routeCache|airlineFor|fetch\(", panel),
      "the details of a flight not heard here look nothing up")
check("!flightByHex.has(t.hex)) showGhostPanel(t)" in code, "and a network aircraft's late lookup never replaces them")
check("localStorage" not in "\n".join(l for l in code[code.index("const FLIGHTS_URL"):code.index("function viewRangeText")].split("\n") if "(FLIGHTS_FOLDED_KEY" not in l),
      "nothing about them is kept, but for whether the card is folded")

# the app's words and colors for turbulence, letter for letter
swift = {n: (ROOT / "ios/StratoScan" / n).read_text() for n in ("Models/Turbulence.swift", "Views/ContentView.swift")}
words = swift["Models/Turbulence.swift"][swift["Models/Turbulence.swift"].index("static func lines("):]
said = re.findall(r'"([A-Z][^"\\]{20,}\.)"', words)
check(len(said) >= 7 and all(w in code for w in said), "every line about turbulence is the app's: %s" % [w for w in said if w not in code])
view = swift["Views/ContentView.swift"]
rows = re.findall(r'"([^"]*)"', view[view.index('for (i, words) in ["Wide band'):view.index('].enumerated()', view.index('for (i, words) in ["Wide band'))])
check(len(rows) == 3 and all("text: '%s'" % w in code for w in rows), "so are the key's rows")
rough = view[view.index("static let rough: ["):]
colors = re.findall(r'Color\(hex: "(#[0-9a-f]{6})"\)', rough[:rough.index("\n    static func")])
check(len(colors) == 3 and re.findall(r"--rough-(?:light|moderate|severe): (#[0-9a-f]{6});", html) == colors
      and html.count("--rough-edge: #") == 2 and "Turbulence ahead is a wide band on the path: yellow is light, orange is moderate, red is severe." in html,
      "and the bands' colors, the same in every theme: %s" % colors)

# ---- the page, running --------------------------------------------------------
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "google-chrome", "chromium", "chromium-browser"]
chrome = next((c for c in CHROMES if shutil.which(c)), None)
node = shutil.which("node")
HOME = {"lat": 35.8776, "lon": -78.7875}
state = {"flights": [], "aircraft": [], "watch": 200, "v": 1, "credit": None, "forecast": None, "list": None, "removed": 0, "refuse": 0}   # forecast: how long ago it was read, s
asked = []
TYPES = {".html": "text/html", ".mjs": "text/javascript", ".css": "text/css"}
# the only files the stand-in serves, listed beforehand: a request picks one, it never makes a path
VENDOR = {"/" + f.relative_to(ROOT).as_posix(): f for f in (ROOT / "vendor").rglob("*") if f.is_file()}


def saved(n, name="N12345", hex=None, reg=None, type=None, nm=10, here=True, shared=True):
    """A row of the service's saved aircraft (deploy/events.py, SavedAircraft.listed)."""
    return {"id": "%024x" % n, "name": name, "type": type, "hex": hex, "reg": reg, "nm": nm, "here": here, "shared": shared}


class Radar(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status, body=b"{}", kind="application/json"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/test/state":
            state.update(json.loads(body))
            return self.reply(200)
        if self.path == "/api/watch-remove":
            asked.append(["remove", body.decode(), self.headers.get("Content-Type")])
            if state["refuse"]:
                return self.reply(state["refuse"])
            d = json.loads(body)
            if any(r["id"] == d.get("id") for r in state.get("saved") or []):
                state["saved"] = [r for r in state["saved"] if r["id"] != d["id"]]
                return self.reply(200)
            if d.get("putBack"):
                state["list"], state["removed"] = state["whole"], 0
            else:
                state.setdefault("whole", state["list"])
                state["list"], state["removed"] = [r for r in state["list"] if r["id"] != d["id"]], state["removed"] + 1
            on = {r["hex"] for r in state["list"]}
            state["flights"] = [f for f in state["flights"] if f["hex"] in on]
            return self.reply(200)
        if self.path == "/api/watch-add":
            asked.append(["add", body.decode(), self.headers.get("Content-Type")])
            if state["refuse"]:
                return self.reply(state["refuse"])
            d = json.loads(body)
            if "aircraft" in d:
                a, rows = d["aircraft"], state.get("saved") or []
                same = next((r for r in rows if a.get("type") and r["type"] == a["type"] or a.get("hex") and r["hex"] == a["hex"] or a.get("reg") and r["reg"] == a["reg"]), None)
                out = {"problem": "full"} if state.get("full") else {"problem": "there"} if same else {"ok": True}
                if out.get("ok"):
                    state["saved"] = rows + [saved(len(asked), name=a.get("type") or a.get("reg") or a["hex"].upper(), **{k: a.get(k) for k in ("hex", "reg", "type", "nm")})]
                return self.reply(200, json.dumps(out).encode())
            if "reach" in d:
                state["saved"] = [dict(r, nm=d["reach"]["nm"]) if r["id"] == d["reach"]["id"] else r for r in state["saved"]]
                return self.reply(200, b'{"ok": true}')
            if "number" in d:
                n = "".join(d["number"].split())
                out = {"problem": "invalid"} if n == "NO" else {"choices": [{"callsign": c + n[2:], "airline": a} for c, a in ((("YYY", "Other Air"), ("ZZZ", "Third Air")) if n[:2] == "YY" else (("XXX", "Example <b>Air"),))]}
            elif "route" in d:
                n = sum(1 for a in asked if a[1] == body.decode())
                ends = ["ATL", "RDU"] if d["route"][:3] != "ZZZ" else ["LHR", "JFK", "RDU"]
                if state.get("noroute"):
                    return self.reply(200, json.dumps({"route": state["noroute"], "stops": [], "asked": True}).encode())
                out = {"route": "asking", "stops": [], "asked": True} if n < 2 else {"route": "known", "stops": [{"code": c, "city": None if c == "RDU" else "Town"} for c in ends], "asked": True}
            elif state.get("full"):
                out = {"problem": "full"}
            else:
                out = {"ok": True}
                state["list"] = state["list"] + [{"id": "ad" * 12, "hex": None, "name": "XX 123", "state": "waiting", "date": d["add"].get("date", "2026-01-10"), "landedAt": None, "from": "ATL", "to": "RDU", "here": True}]
            return self.reply(200, json.dumps(out).encode())
        self.reply(204, b"")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/test/asked":
            return self.reply(200, json.dumps(asked).encode())
        asked.append([self.headers.get("Host", "").split(":")[0], self.path])
        now = int(time.time())
        if path in ("/", "/index.html"):
            return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html")
        if path in VENDOR:
            return self.reply(200, VENDOR[path].read_bytes(), TYPES.get(VENDOR[path].suffix, "text/plain"))
        if path == "/tar1090/data/receiver.json":
            return self.reply(200, json.dumps(HOME).encode())
        if path == "/offline-map/meta.json":
            return self.reply(200, b'{"minzoom": 0, "maxzoom": 4}')
        if path == "/api/aircraft":
            return self.reply(200, json.dumps({"now": now, "aircraft": state["aircraft"]}).encode())
        if path == "/network/around":
            if state.get("around") is not None:
                return self.reply(200, json.dumps(dict({"ac": state["around"], "covered": 200, "pending": 0}, **state.get("aroundMore", {}))).encode())
            return self.reply(200, json.dumps({"ac": [{"hex": "a000f1", "lat": 40.0, "lon": -90.0, "alt": 30000, "gs": 400, "track": 90, "seen_pos": 1},
                                                      {"hex": "a00001", "lat": 38.0, "lon": -84.0, "alt": 30000, "gs": 400, "track": 90, "seen_pos": 900}],
                                               "covered": 500, "pending": 0}).encode())
        if path == "/api/watch-positions":
            if state["watch"] != 200:
                return self.reply(state["watch"], b"{}")
            out = []
            for f in state["flights"]:
                f = dict(f, at=now - f.get("ago", 0))
                f.pop("ago", None)
                if "heardAgo" in f:
                    f["heardAt"] = now - f.pop("heardAgo")
                f["trail"] = [[a, b, c, now - s] for a, b, c, s in f.get("trail", [])]
                if "ahead" in f:
                    f["ahead"] = [dict(a, **{"from": now + a["from"], "to": now + a["to"]}) if isinstance(a, dict) and "from" in a else a for a in f["ahead"]]
                out.append(f)
            top = {} if state["forecast"] is None else {"forecastAt": now - state["forecast"]}      # an older radar leaves these out
            if state["list"] is not None:
                top.update(list=[dict(x, landedAt=x.get("landedAt") and now - x["landedAt"]) for x in state["list"]], removed=state["removed"], add=state.get("add", True), routes=state.get("routes", "on"))
            if state.get("saved") is not None:
                top.update(aircraft=state["saved"], shares=state.get("shares", True), sharesAircraft=state.get("shares", True) and state.get("newApp", True))
            if state.get("gone"):       # what the core feed says for a service that isn't there
                out, top = [], {}
            return self.reply(200, json.dumps({"v": state["v"], "now": now, "credit": state["credit"], "flights": out, **top}).encode())
        self.reply(404)

    def log_message(self, *a):
        pass


DRIVER = r"""
const [base, port, shots] = process.argv.slice(1);
const out = {};
const sleep = ms => new Promise(r => setTimeout(r, ms));
const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
const ws = new WebSocket(targets.find(t => t.type === 'page').webSocketDebuggerUrl);
await new Promise((ok, no) => { ws.onopen = ok; ws.onerror = no; });
let id = 0; const waits = new Map(); out.errors = [];
ws.onmessage = (m) => {
  const d = JSON.parse(m.data);
  if (d.id) { waits.get(d.id)(d); waits.delete(d.id); }
  else if (d.method === 'Runtime.exceptionThrown') out.errors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
};
const send = (method, params = {}) => new Promise(r => { waits.set(++id, r); ws.send(JSON.stringify({ id, method, params })); });
const run = async (js) => {
  const r = await send('Runtime.evaluate', { expression: `(async () => { ${js} })()`, awaitPromise: true, returnByValue: true });
  if (r.result.exceptionDetails) throw new Error(js.slice(0, 200) + '\n' + r.result.exceptionDetails.exception.description);
  return r.result.result.value;
};
const size = (n) => send('Emulation.setDeviceMetricsOverride', { width: n, height: n, deviceScaleFactor: 1, mobile: false });
const open = async (url) => {
  await send('Page.navigate', { url });
  for (let i = 0; i < 100; i++) { await sleep(100); if (await run(`return document.readyState === 'complete' && typeof start === 'function' && !!home`).catch(() => false)) return; }
  throw new Error('the page did not start');
};
const radar = (s) => fetch(base + '/test/state', { method: 'POST', body: JSON.stringify(s) });
// The radar's answer, now, and a frame drawn with it.
const show = async (s) => { await radar(s); await run(`flightsAsking = false; await refreshWatchFlights(); await fetchAircraft();`); await frame(); };
const frame = () => run(`for (let i = 0; i < 3; i++) { canvasDirty = true; await new Promise(r => requestAnimationFrame(() => setTimeout(r, 90))); }`);
const mouse = (type, x, y, extra = {}) => send('Input.dispatchMouseEvent', { type, x, y, button: 'left', buttons: type === 'mouseReleased' ? 0 : 1, clickCount: 1, ...extra });
const tapAt = async (x, y) => { await mouse('mousePressed', x, y); await mouse('mouseReleased', x, y); await frame(); };
const tap = async (act) => {
  const b = await run(`const e = document.querySelector('#flightCard [data-act="${act}"]'); if (!e) return null; const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2];`);
  if (!b) throw new Error('no button ' + act);
  await tapAt(...b);
};
const drag = async (x, y, dx, dy) => { await mouse('mousePressed', x, y); for (let i = 1; i <= 6; i++) await mouse('mouseMoved', x + dx * i / 6, y + dy * i / 6); await mouse('mouseReleased', x + dx, y + dy); await frame(); };
const look = () => run(`const c = viewCentreLatLon(); return { lat: c.lat, lon: c.lon, nm: RANGE_NM / view.scale, home: viewIsHome(), follow: followHex, centred: followCentred, all: showingTogether(),
  returns: !!viewResetTimer, hud: locEl.textContent, toast: toastEl.classList.contains('show') ? toastEl.textContent : '',
  card: flightCardEl.hidden ? null : [...flightCardEl.querySelectorAll('.fc-row')].map(r => [r.querySelector('b').textContent, r.querySelector('.fc-words span').textContent, r.classList.contains('on')]),
  foot: [...flightCardEl.querySelectorAll('.fc-foot button')].map(b => b.textContent).filter(Boolean), seen: getComputedStyle(flightCardEl).display !== 'none' && !flightCardEl.hidden };`);
const reset = () => run(`hideDetailPanel(); goHome(); toastEl.classList.remove('show');`);

const F = (hex, name, lat, lon, more = {}) => ({ hex, name, callsign: name, state: 'airborne', how: 'network', lat, lon, altFt: 34000, gs: null, track: 90, etaS: 7800, from: 'ATL', to: 'RDU', dest: null, path: false, trail: [], ...more });
const FAR = [F('a00001', 'XXX101', 41.98, -87.9), F('a00002', 'XXX102', 33.94, -118.4, { state: 'estimated', how: 'estimated', etaS: null }), F('a00003', 'XXX103', 51.47, -0.45, { state: 'approach', etaS: 600 }),
             F('a00004', 'XXX104', 45, -60, { state: 'lost', how: 'estimated', etaS: null }), F('a00005', 'XXX105', 30, -90, { etaS: null })];
try {
  await send('Runtime.enable'); await send('Page.enable'); await size(1080);
  await open(base + '/?kiosk=1');
  await run(`localStorage.setItem('stratoscan_theme_v1', 'classic'); document.getElementById('splash')?.remove(); alertSettings.alertWake = false; alertSettings.nightDim = false;`);
  await frame();
  out.none = await look();
  out.askedAtStart = (await (await fetch(base + '/test/asked')).json()).some(a => a[1] === '/api/watch-positions');

  // the words, the rows, more
  await show({ flights: FAR });
  out.five = await look();
  await run(`followFlight('a00004')`); await frame(); out.paged = await look();
  await reset();
  await show({ flights: FAR.slice(0, 1) }); out.one = await look();

  // "My flights"
  const L = (id, name, state, more = {}) => ({ id: id.repeat(12), hex: null, name, state, date: '2026-01-10', landedAt: null, from: 'ATL', to: 'RDU', ...more });
  const whole = [L('a1', 'XXX500', 'landed', { landedAt: 600 }), L('a2', 'XXX400', 'waiting', { date: '2099-01-10' }), L('a3', 'XXX101', 'airborne', { hex: 'a00001' }), L('a4', 'XXX103', 'approach', { hex: 'a00003' }),
                 L('a5', 'XXX600', 'probably_landed', { landedAt: 60 }), L('a6', 'XXX700', 'waiting'), L('a7', 'XXX800', 'ground'), L('a8', '<b>x</b>', 'elsewhere', { from: null, to: null })];
  const flying = [F('a00001', 'XXX101', 41.98, -87.9, { dest: [35.8776, -78.7875], path: true }), FAR[2]];
  const openList = async () => { await tap('list'); await sleep(450); await frame(); };   // presses just after it opens are not taken
  const list = () => run(`return { open: !flightListEl.hidden, rows: [...flightListEl.querySelectorAll('.fl-row')].map(r => r.innerText.split('\\n').filter(Boolean)), on: flightListEl.querySelectorAll('.fl-row.on').length, end: [...flightListEl.querySelectorAll('.fl-end button')].map(b => b.textContent), note: flightListEl.querySelector(':scope > .fl-none')?.textContent ?? null }`);
  const pick = async (act, sel = '#flightList') => { const b = await run(`const e = document.querySelector('${sel} [data-act="${act}"]'); if (!e) return null; e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2];`); if (!b) throw new Error('no list button ' + act); await tapAt(...b); await sleep(700); await frame(); };
  out.list = {};
  await show({ flights: flying, list: whole }); out.list.foot = (await look()).foot;
  await show({ flights: FAR }); out.list.foot5 = (await look()).foot; await show({ flights: flying });
  await openList(); out.list.all = await list();
  await pick('follow a00001'); out.list.followed = { ...(await look()), open: (await list()).open };
  await openList(); out.list.on = await list();
  await pick('remove ' + 'a1'.repeat(12)); out.list.removed = await list();
  out.list.sent = (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'remove');
  await radar({ refuse: 503 }); await pick('remove ' + 'a2'.repeat(12)); out.list.refused = await list(); await radar({ refuse: 0 });
  await pick('remove ' + 'a3'.repeat(12)); out.list.gone = { ...(await look()), list: await list() };
  await pick('back'); out.list.back = await list();
  await pick('close'); out.list.closed = await list();
  // quick second taps: on Remove, on the way in, and on the map behind
  const at2 = (sel) => run(`const e = document.querySelector('${sel}'); e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`);
  const twice = async (x, y, gap = 60) => { for (const n of [1, 2]) { await mouse('mousePressed', x, y, { clickCount: n }); await mouse('mouseReleased', x, y, { clickCount: n }); await sleep(gap); } await sleep(700); await frame(); };
  const viewNow = () => run(`return [view.scale, view.ox, view.oy].join()`);
  await reset(); const viewWas = await viewNow();
  await twice(...await at2('#flightCard [data-act="list"]')); out.list.twiceOpen = (await list()).open;
  await twice(...await at2('#flightList .fl-row b')); out.list.zoomed = (await viewNow()) !== viewWas;
  await twice(...await at2('#flightList [data-act^="remove"]')); out.list.twiceGone = 8 - (await list()).rows.length;
  await pick('back');
  // an answer while a finger scrolls: the rows stay under it, and are written after
  await size(480); await run(`window.dispatchEvent(new Event('resize')); flightListEl.querySelector('.fl-rows').scrollTop = 0`); await sleep(400);
  const touch = (type, ...p) => send('Input.dispatchTouchEvent', { type, touchPoints: p.length ? [{ x: p[0], y: p[1] }] : [] });
  const topOf = () => run(`return flightListEl.querySelector('.fl-rows').scrollTop`);
  await touch('touchStart', 240, 280); for (let i = 1; i <= 6; i++) await touch('touchMove', 240, 280 - 10 * i); const half = await topOf();
  await radar({ flights: [{ ...flying[0], altFt: 21000 }, flying[1]] }); await run(`await refreshWatchFlights()`);
  for (let i = 7; i <= 18; i++) await touch('touchMove', 240, 280 - 10 * i); const whole2 = await topOf(); await touch('touchEnd'); await sleep(900);
  out.list.scrolled = [half, whole2, await run(`return /21,000 ft/.test(flightListEl.innerText)`)];
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`); await pick('close');
  // an alert opens over it, the settings too, and a tap beside it closes it
  await openList(); await run(`showFlight('a00003')`); out.list.under = (await list()).open; await run(`hideDetailPanel()`); await frame();
  await openList(); await run(`showSettingsPanel()`); out.list.settings = (await list()).open; await run(`hideSettingsPanel()`); await frame();
  await openList(); await tapAt(540, 30); out.list.beside = (await list()).open;
  // a finger that scrolls the list chooses nothing
  await openList();
  out.list.fromTop = await run(`return flightListEl.querySelector('.fl-rows').scrollTop === 0`);
  out.list.scrolls = await run(`const e = flightListEl.querySelector('.fl-rows'); return e.scrollHeight > e.clientHeight`);
  const at = await run(`const r = flightListEl.querySelector('[data-act^="follow"]').getBoundingClientRect(); return [r.left + 20, r.top + r.height / 2]`);
  await drag(at[0], at[1], 60, 0); out.list.slid = { open: (await list()).open, follow: (await look()).follow };
  // on every size of dial: inside it, whole, and big enough to press
  out.list.boxes = {};
  for (const s of [1080, 720, 480]) {
    await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await frame();
    out.list.boxes[s] = await run(`const r = flightListEl.getBoundingClientRect(); return { box: [r.left, r.top, r.right, r.bottom], small: Math.min(...[...flightListEl.querySelectorAll('button')].map(e => e.offsetHeight)), cut: [...flightListEl.querySelectorAll('button')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent), rows: flightListEl.querySelector('.fl-rows').clientHeight }`);
  }
  await size(1080); await run(`window.dispatchEvent(new Event('resize')); hideFlightList()`);
  // none in the air: the way to it stays, under the clock's screen too
  await show({ flights: [], list: whole.slice(1, 2) }); await run(`emptySinceAt = performance.now() - 60000;`); await frame(); await sleep(1300);
  out.list.only = { ...(await look()), clock: await run(`return emptySkyShown`), apart: {} };
  for (const s of [480, 720, 1080]) { await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await frame(); out.list.only.apart[s] = await run(`const a = flightCardEl.getBoundingClientRect(); return Math.min(...[...emptySkyEl.children].map(e => e.getBoundingClientRect()).filter(r => r.height).map(r => r.top)) - a.bottom`); }
  if (shots) { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-list-clock.png', Buffer.from(r.result.data, 'base64')); }
  await openList(); out.list.onlyOpen = await list();
  await show({ flights: [], list: [], removed: 2 }); out.list.empty = await list();
  await show({ flights: [], list: [], removed: 0 }); await run(`hideFlightList()`); await frame(); out.list.nothing = await look();
  await run(`emptySkyShown = false; emptySkyEl.classList.remove('show'); emptySinceAt = null;`);
  await show({ flights: flying, list: null }); await run(`showFlightList()`); out.list.older = (await list()).open;

  // "Add a flight", from the settings when there is none yet. This radar's
  // service has no search ("find"), so the keyboard comes up at once; with it,
  // the choices do: test_page_search.py
  out.add = {};
  const adds = async () => (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'add').map(a => JSON.parse(a[1]));
  const press = async (sel) => { const b = await run(`const e = document.querySelector('${sel}'); if (!e) return null; e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); if (!b) throw new Error('nothing at ' + sel); await tapAt(...b); };
  const type = async (text) => {
    for (const c of text) {
      if (/[0-9]/.test(c) !== await run(`return kbdState.mode === 'num'`)) await press('#kbdKeys [data-action="mode"]');
      if (/[A-Z]/.test(c) && await run(`return kbdState.mode === 'lower'`)) for (const n of [1, 2]) await press('#kbdKeys [data-action="shift"]');
      const at = await run(`const e = [...document.querySelectorAll('#kbdKeys div')].find(d => !d.dataset.action && d.textContent === '${c}' && !d.children.length); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`);
      await tapAt(...at);
    }
  };
  const form = () => run(`return { title: flightListEl.querySelector('h2')?.textContent, text: flightListEl.innerText, on: [...flightListEl.querySelectorAll('[aria-pressed="true"]')].map(b => b.textContent), picks: [...flightListEl.querySelectorAll('.fl-pick button')].map(b => b.textContent),
    save: !flightListEl.querySelector('[data-act="save"]')?.disabled, open: !flightListEl.hidden, bold: !!flightListEl.querySelector('.fl-number b') }`);
  const shoot = async (name) => { if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/' + name + '.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); } };
  await show({ flights: [], list: [], removed: 0, add: false }); await run(`showSettingsPanel()`); out.add.olderRow = await run(`return !!settingsPanelEl.querySelector('[data-group="flights"]')`); await run(`hideSettingsPanel()`);
  await show({ add: true }); await run(`showSettingsPanel()`); await frame(); await press('#settingsPanel [data-group="flights"]'); await sleep(450);
  out.add.empty = await list(); out.add.settings = await run(`return settingsPanelEl.classList.contains('show')`);
  await press('#flightList [data-act="add"]'); out.add.keys = await run(`return document.getElementById('kbd').classList.contains('show') && kbdState.mode`); await shoot('radar-add-keys');
  await press('#kbd [data-action="cancel"]'); out.add.cancelled = await form();
  // Cancel twice; an alert, or nobody there, takes the keyboard away with the list
  const kbd = () => run(`return document.getElementById('kbd').classList.contains('show')`);
  await sleep(600); await press('#flightList [data-act="add"]'); await twice(...await at2('#kbd [data-action="cancel"]')); out.add.cancelTwice = (await list()).open;
  await show({ flights: flying });
  await press('#flightList [data-act="add"]'); await run(`showFlight('a00001')`); out.add.alert = [await kbd(), (await list()).open]; await run(`hideDetailPanel()`); await show({ flights: [] });
  await run(`showFlightList()`); await sleep(450); await press('#flightList [data-act="add"]'); await run(`hideFlightList()`); await sleep(100); out.add.idle = [await kbd(), (await list()).open, await run(`return typingFlight`)];
  await run(`showFlightList()`); await sleep(450);
  await press('#flightList [data-act="add"]'); await type('NO'); await press('#kbdKeys [data-action="done"]'); await sleep(400); out.add.bad = await form();
  await press('#flightList [data-act="number"]'); await run(`kbdState.value = ''`); await type('XX123'); await press('#kbdKeys [data-action="done"]'); await sleep(300); out.add.asking = await form();
  await sleep(1500); await frame(); out.add.known = await form(); await shoot('radar-add-form');
  await press('#flightList .fl-pick button:nth-child(3)'); out.add.day = await form();
  out.add.dates = await run(`const p = (n) => { const d = new Date(Date.now() + n * 864e5); return [d.getFullYear(), d.getMonth() + 1, d.getDate()].map(v => String(v).padStart(2, '0')).join('-'); }; return [0, 1].map(p)`);
  await press('#flightList [data-act="save"]'); await sleep(700); await frame(); out.add.saved = await list(); await shoot('radar-add-list');
  out.add.asked = await adds();
  // two airlines, and a flight of two parts
  await press('#flightList [data-act="add"]'); await type('YY45'); await press('#kbdKeys [data-action="done"]'); await sleep(400); out.add.which = await form();
  await press('#flightList .fl-pick button:nth-child(2)'); await sleep(1700); await frame(); out.add.legs = await form();
  await press('#flightList [data-act="leg 1"]'); out.add.leg = await form(); await shoot('radar-add-legs');
  out.add.boxes = {};
  for (const s of [720, 480]) {
    await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await frame(); if (s === 480) await shoot('radar-add-480');
    out.add.boxes[s] = await run(`const r = flightListEl.getBoundingClientRect(); return { corner: Math.hypot(r.width, r.height) / 2, small: Math.min(...[...flightListEl.querySelectorAll('button')].map(e => e.offsetHeight)), cut: [...flightListEl.querySelectorAll('button')].filter(e => e.scrollWidth > e.clientWidth).map(e => e.textContent) }`);
  }
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`); await frame();
  await radar({ full: 1 }); await press('#flightList [data-act="save"]'); await sleep(700); out.add.full = await form(); await radar({ full: 0 });
  await radar({ refuse: 503 }); await press('#flightList [data-act="save"]'); await sleep(700); out.add.refused = await form(); await radar({ refuse: 0 });
  out.add.last = (await adds()).pop();
  // health reports off, or no relay: said before anything is typed, and the way to turn them on
  await sleep(400); await press('#flightList [data-act="cancel"]'); await sleep(400);
  await show({ routes: 'off' }); await press('#flightList [data-act="add"]'); out.add.off = { ...(await form()), kbd: await kbd() }; await shoot('radar-add-off');
  await size(480); await run(`window.dispatchEvent(new Event('resize'))`); await frame(); out.add.offFits = await run(`return [flightListEl.querySelector('.fl-rows').scrollHeight <= flightListEl.querySelector('.fl-rows').clientHeight, [...flightListEl.querySelectorAll('button')].every(e => e.scrollWidth <= e.clientWidth)]`);
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`); await sleep(400);
  await press('#flightList [data-act="setup"]'); out.add.setup = await run(`return [settingsPanelEl.classList.contains('show'), settingsSection, flightListEl.hidden]`); await run(`hideSettingsPanel()`);
  await show({ routes: 'norelay' }); await run(`showFlightList()`); await sleep(400); await press('#flightList [data-act="add"]'); out.add.noRelay = { ...(await form()), setup: await run(`return !!flightListEl.querySelector('[data-act="setup"]')`) };
  await sleep(400); await press('#flightList [data-act="cancel"]'); await sleep(400); await show({ routes: 'on' });
  await press('#flightList [data-act="add"]'); await type('YY45'); await radar({ noroute: 'off' }); await press('#kbdKeys [data-action="done"]'); await sleep(600); await press('#flightList [data-act="airline ZZZ45"]'); await sleep(500);
  out.add.offLate = { ...(await form()), setup: await run(`return !!flightListEl.querySelector('[data-act="setup"]')`) };
  // no route: why, over an older word, and asked again with the day kept
  await radar({ noroute: 'none' }); await sleep(400); await press('#flightList [data-act="airline YYY45"]'); await sleep(500); out.add.noRoute = await form();
  await radar({ noroute: 'failed' }); await press('#flightList [data-act="airline ZZZ45"]'); await sleep(500); await press('#flightList [data-act="day ' + out.add.dates[1] + '"]'); out.add.failed = await form();
  await radar({ noroute: null }); await press('#flightList [data-act="again"]'); await sleep(1700); await frame(); out.add.again = await form();
  await press('#flightList [data-act="number"]'); await press('#kbdKeys [data-action="done"]'); await sleep(600); await press('#flightList [data-act="airline YYY45"]'); await sleep(500); out.add.retyped = await form();
  await sleep(400); await press('#flightList [data-act="cancel"]'); await sleep(400); out.add.back = await list();
  await run(`hideFlightList()`);
  // whose it is, on the card and in its details
  const tagged = async (rows) => { await show({ flights: flying, list: rows, removed: 0 }); const cap = await run(`return flightCardEl.querySelector('.fc-cap').textContent`); await run(`showFlight('a00001')`); const tag = await run(`return detailPanelEl.querySelector('.dp-phone').textContent`); await run(`hideDetailPanel()`); await frame(); return [cap, tag]; };
  out.add.tags = [await tagged(whole), await tagged(whole.map(r => ({ ...r, here: r.hex === 'a00001' }))), await tagged(whole.map(r => ({ ...r, here: true })))];
  await show({ flights: flying, list: null });
  await reset();

  // the empty-sky clock and the night
  await run(`emptySinceAt = performance.now() - 60000; document.getElementById('nightDim').classList.add('on');`); await frame();
  out.night = { ...(await look()), clock: await run(`return emptySkyShown`) };
  await run(`document.getElementById('nightDim').classList.remove('on');`);
  await show({ flights: [] });
  await run(`emptySinceAt = performance.now() - 60000;`); await frame();
  out.clockBack = await run(`return emptySkyShown`);
  await run(`emptySkyShown = false; emptySkyEl.classList.remove('show'); emptySinceAt = null;`);

  // following, near and far: the view's middle is the place, on the map too
  await show({ flights: FAR });
  out.far = {};
  for (const [hex, lat, lon] of [['a00001', 41.98, -87.9], ['a00002', 33.94, -118.4], ['a00003', 51.47, -0.45]]) {
    await reset(); await run(`followFlight('${hex}')`); await frame();
    out.far[hex] = { ...(await look()), off: await run(`const c = viewCentreLatLon(); return haversineBearingRange(c.lat, c.lon, ${lat}, ${lon}).range`),
      map: await run(`if (!map) return null; const m = map.getCenter(); return haversineBearingRange(m.lat, m.lng, ${lat}, ${lon}).range`),
      match: await run(`if (!map) return null; const a = geoXY(${lat} + 1, ${lon} - 1.2), b = map.project([${lon} - 1.2, ${lat} + 1]); return Math.hypot(a.x - b.x, a.y - b.y)`),
      reticle: await run(`const m = flightMarks.find(m => m.f.hex === '${hex}'); return Math.hypot(m.x - CX, m.y - CY)`) };
  }
  // across the 180th meridian
  await show({ flights: [F('a00001', 'XXX101', 50, 175), F('a00002', 'XXX102', 52, -170, { trail: [[51, 170, 1, 400], [51.5, 179, 1, 300], [52, -172, 1, 60]] })] });
  await run(`followFlight('a00002')`); await frame();
  out.dateLine = await run(`const c = viewCentreLatLon(), a = geoXY(50, 175), b = map ? map.project([-185, 50]) : a; return { off: haversineBearingRange(c.lat, c.lon, 52, -170).range, lon: c.lon, gap: Math.hypot(a.x - b.x, a.y - b.y) }`);

  // a tap follows; again, the details, from the answer alone; the cross stays
  await reset(); await show({ flights: FAR.slice(0, 3), credit: 'Flight data: Example' });
  await tap('go a00001'); out.followed = await look();
  const before = (await (await fetch(base + '/test/asked')).json()).length;
  await tap('go a00001');
  out.details = await run(`return { shown: detailPanelEl.classList.contains('show'), text: detailPanelEl.innerText, photo: !!detailPanelEl.querySelector('.dp-photo'), card: getComputedStyle(flightCardEl).display }`);
  await sleep(300);
  out.lookups = (await (await fetch(base + '/test/asked')).json()).slice(before).map(a => a[1]).filter(p => /photo|flags|sight.*a0|tar1090\/db|a00001/.test(p));
  await run(`hideDetailPanel()`); await frame();
  await tap('stop'); out.stopped = await look();
  await tap('go a00001'); await drag(540, 700, 120, 60); out.dragged = await look();
  await tap('go a00001'); out.recentred = await look();
  await run(`goHome()`); await frame(); out.homed = await look();
  // from where the view is, not the home view: the zoom it has
  await run(`setView(0, 0, 0.5)`); await tap('go a00001'); out.zoomKept = await look();
  await reset();

  // all of them
  out.fit = {};
  const cases = { near: [[39.6, -110.8], [39.4, -110.2]], country: [[39.6, -110.8], [35.9, -78.8]], four: [[39.6, -110.8], [35.9, -78.8], [47.4, -122.3], [45, -60]],
                  dateline: [[50, 175], [52, -170]], ocean: [[40.6, -73.8], [50, -20]], same: [[35.8776, -78.7875], [35.8776, -78.7875]] };
  for (const [name, at] of Object.entries(cases)) {
    await reset(); await show({ flights: at.map((p, i) => F('a0000' + (i + 1), 'XXX10' + i, ...p)) });
    await tap('all');
    out.fit[name] = { ...(await look()), room: await run(`return togetherRoom()`), at: await run(`return flights.map(f => geoXY(f.lat, f.lon))`),
      map: await run(`return map ? Math.max(...flights.map(f => { const a = geoXY(f.lat, f.lon); const z = [-360, 0, 360].map(o => map.project([f.lon + o, f.lat])); return Math.min(...z.map(b => Math.hypot(a.x - b.x, a.y - b.y))); })) : null`) };
  }
  await reset(); await show({ flights: [F('a00001', 'XXX101', 51.5, 0), F('a00002', 'XXX102', 34, -118)] });
  await tap('all'); out.tooFar = await look();
  await tap('all'); out.tooFarBack = await look();

  const three = FAR.slice(0, 1).concat(FAR.slice(4), F('a00006', 'XXX106', 45, -70));
  await show({ flights: three });
  await tap('go a00001'); await tap('all'); out.all = await look();
  await show({ flights: [F('a00001', 'XXX101', 41.98, -87.92), ...three.slice(1)] }); out.allStill = await look();
  await show({ flights: [F('a00001', 'XXX101', 41.98, -125), ...three.slice(1)] }); out.allMoved = await look();
  await show({ flights: three });
  await tap('all'); out.allBack = await look();
  await tap('all'); await tap('go a00005'); out.allToOne = await look();
  await tap('all'); await drag(540, 700, 60, 0); out.allDragged = await look();
  await tap('all'); await run(`zoomViewAbout(1.5, CX, CY)`); out.allZoomed = await look();
  await reset(); await tap('all'); const s0 = await look(); await show({ flights: three.slice(0, 1) }); out.oneLeft = { was: s0, now: await look() };

  // the antenna's hand-over: heard here, then not, still followed
  const heard = { hex: 'a00001', flight: 'XXX101', lat: 36.0, lon: -78.6, gs: 300, track: 90, alt: 9000, seen: 0, seenPos: 0 };
  await reset(); await show({ aircraft: [heard], flights: [F('a00001', 'XXX101', 36.0, -78.6, { how: 'antenna', gs: 300, track: 90 })] });
  await sleep(1200); await tap('go a00001'); await run(`followUpdate(true)`); out.heard = { ...(await look()), marks: await run(`return document.querySelectorAll('.tag').length`) };
  await run(`planes.get('a00001').lastSeen -= 60000`); await radar({ aircraft: [] }); await run(`applyUpdate([])`); await frame();
  out.lost = { ...(await look()), planes: await run(`return planes.size`) };
  await show({ flights: [] }); out.gone = await look();
  // tags keep off the card
  await reset(); await show({ flights: FAR, aircraft: [-0.1, -0.02, 0, 0.02, 0.1].map((d, i) => ({ ...heard, hex: 'a0001' + i, flight: 'N1234' + i, lat: 36.05, lon: -78.7875 + d, gs: 0 })) });
  await sleep(2500); await frame();
  out.tags = await run(`const c = flightCardEl.getBoundingClientRect(); return [...document.querySelectorAll('.tag')].map(t => t.getBoundingClientRect()).map(r => r.left < c.right && r.right > c.left && r.top < c.bottom && r.bottom > c.top)`);
  await radar({ aircraft: [] }); await run(`planes.clear()`); await frame();
  // an aircraft of nobody's phone: a drag lets it go, and losing it says so
  await reset(); await show({ aircraft: [heard], flights: [] }); await run(`followAircraft('a00001')`); out.plain = await look();
  await drag(540, 700, 80, 0); out.plainDragged = await look();
  await run(`followAircraft('a00001'); `); await radar({ aircraft: [] }); await sleep(400); await run(`planes.get('a00001').lastSeen -= 60000; applyUpdate([])`); out.plainLost = await look();
  await reset();

  // someone else's aircraft followed, then all the flights, then it is lost: the view stays on them
  await show({ aircraft: [heard], flights: [F('a00002', 'XXX102', 41, -88), F('a00003', 'XXX103', 33, -97)] });
  await run(`followAircraft('a00001')`); await tap('all'); const wide = await look();
  await radar({ aircraft: [] }); await run(`planes.get('a00001').lastSeen -= 60000; applyUpdate([])`); await frame();
  out.lostUnseen = { was: wide, now: await look() };
  await reset();
  // the tag of a followed aircraft that a drag put off the dial goes with it
  await show({ aircraft: [heard], flights: [F('a00001', 'XXX101', 36.0, -78.6, { how: 'antenna' })] }); await sleep(1200);
  await run(`followAircraft('a00001')`); await frame();
  const tagSeen = () => run(`return Number(planes.get('a00001').node.style.opacity) > 0.1`);
  out.tagOff = [await tagSeen()];
  await drag(540, 700, 480, 0); await drag(300, 700, 600, 0); out.tagOff.push(await tagSeen(), (await look()).follow);
  // zoomed out, a tag that is no longer shown takes no tap
  await reset(); await frame();
  const tagAt = await run(`const p = planes.get('a00001'); return [p.labelX + p.labelW - 4, p.labelY + p.labelH - 4]`);
  await run(`setView(0, 0, 0.02)`); await frame(); await tapAt(...tagAt);
  out.tagTap = await run(`return detailPanelEl.classList.contains('show')`);
  await radar({ aircraft: [] }); await run(`planes.clear()`); await reset();

  // a short path on a wide view is still dashed: some of it is not painted
  await show({ flights: [F('a00001', 'XXX101', 40, -90, { dest: [40, -84], path: true }), F('a00002', 'XXX102', 60, -20)] });
  await run(`setViewAt(40, -87, 0.02)`); await frame();
  out.dashes = await run(`ctx.clearRect(0, 0, W, H); const f = flights[0]; ctx.save(); ctx.strokeStyle = '#f0f'; ctx.lineWidth = 2.5; ctx.lineCap = 'round'; strokeGeoLine(f.path, () => [9, 8]); ctx.restore();
    const a = geoXY(40, -90), b = geoXY(40, -84); let on = 0, all = 0;
    for (let x = Math.ceil(a.x); x < b.x; x++) { all++; const col = ctx.getImageData(x, Math.round(a.y) - 12, 1, 24).data; let most = 0; for (let i = 3; i < col.length; i += 4) most = Math.max(most, col[i]); if (most > 60) on++; }
    return on / all`);
  await reset();

  // the dashes start at the aircraft: none run back to where the answer had it
  await show({ aircraft: [], flights: [F('a00001', 'XXX101', 40, -90, { gs: 480, track: 90, ago: 60, dest: [40, -88], path: true }), F('a00002', 'XXX102', 40, -88, { state: 'estimated', how: 'estimated', dest: [40, -88], path: true })] });
  out.ahead = await run(`return flights.map(f => { const at = flightPlace(f), p = pathAhead(f, at); return { start: Math.abs(p[0].x - mercX(at.lon)) < 1e-12, back: p.some((q, i) => i && q.x < p[i - 1].x - 1e-9), n: p.length, end: Math.abs(p.at(-1).x - mercX(-88)) < 1e-9, moved: (at.lon - f.lon) * 60 * Math.cos(40 * Math.PI / 180) }; })`);
  // found well off the line it was thought to be on, they go straight on from there, and never sideways to it
  await show({ aircraft: [], flights: [F('a00001', 'XXX101', 40, -90, { gs: 480, track: 90, dest: [40, -84], path: true })] });
  out.aheadOff = await run(`const f = flights[0]; pathAhead(f, { lat: 40, lon: -90 }); const p = pathAhead(f, { lat: 42, lon: -88 });
    let turn = 0; for (let i = 2; i < p.length; i++) { const d = Math.atan2(p[i].y - p[i - 1].y, p[i].x - p[i - 1].x) - Math.atan2(p[i - 1].y - p[i - 2].y, p[i - 1].x - p[i - 2].x); turn = Math.max(turn, Math.abs(d) * 180 / Math.PI); }
    return { at: Math.abs(p[0].x - mercX(-88)) < 1e-12, turn, end: Math.abs(p.at(-1).x - mercX(-84)) < 1e-9 }`);
  await reset();

  // the count is of what the dial shows, each once, heard and not heard apart
  const count = async () => { await frame(); return run(`if (window.uat) planes.get('a0000a').band = '978'; drawWatchFlights(); drawPlanes(0); return [countEl.textContent, /NO LOCAL DATA HERE/.test(locEl.textContent)]`); };
  const other = { ...heard, hex: 'a0000a', flight: 'N12345', lat: 35.8, lon: -78.9 };
  const net = (on, list = '[]') => run(`alertSettings.networkCompare = ${on}; ghostTracks.clear(); viewFeedAsking = true; viewFeedOn = ${on} && viewLooksBeyondRing(); for (const [hex, lat, lon, fromView] of ${list}) ghostTracks.set(hex, { hex, alt: 30000, gs: 0, track: 0, fixLat: lat, fixLon: lon, fixAt: performance.now(), lastSeenAt: performance.now(), trail: [], fromView, bearing: 0, range: 0 }); locEl.textContent = formatLoc();`);
  // the network's aircraft: the app's half-filled arrow, or a dot with no direction
  await reset(); await show({ flights: [], aircraft: [{ ...heard, hex: 'a0000b', flight: 'N12346', lat: 35.93, lon: -78.7875, dbFlags: 0 }] });
  await net(true, `[['a000c1', 35.8776, -78.90, false], ['a000c2', 35.8776, -78.68, false], ['a000c3', 35.80, -78.7875, false]]`);
  await run(`const g = (h) => ghostTracks.get(h); g('a000c1').track = 45; g('a000c2').track = undefined; g('a000c3').track = 200; g('a000c3').alt = 3000; mapKeyOpen = true;`); await frame(); await frame();
  out.arrows = await run(`const mid = (g) => { const { x, y } = ghostXY(g); return ctx.getImageData(Math.round(x), Math.round(y), 1, 1).data[3]; };
    return { drawn: ghosts.map(g => g.hex).sort(), middle: ghosts.map(mid), kinds: [...glowSprites.keys()].filter(k => k.startsWith('n|')).map(k => k.split('|')[1]).sort(), key: mapKeyListEl.innerText }`);
  await shoot('radar-network-arrows');
  // every kind's mark, heard and from the network
  const KINDS = [['B738', 'DAL101'], ['B77W', 'UAL12'], ['C56X', 'EJA12'], ['C172', 'N12345'], ['DH8D', 'TST22'], ['EC35', 'N12346'], ['F16', 'N12347'], [null, 'DAL102'], [null, 'N12348']];
  await run(`mapKeyOpen = false; ghostTracks.clear(); planes.clear()`);
  await show({ flights: [], aircraft: KINDS.map(([, flight], i) => ({ ...heard, hex: 'a001' + (10 + i), flight, lat: 35.8776 + (i < 5 ? 0.13 : 0.03), lon: -78.7875 + ((i % 5) - 2) * 0.13, alt_baro: 20000, track: 20, dbFlags: 0, type: { code: KINDS[i][0] } })) }); await frame();
  await net(true, JSON.stringify(KINDS.map((k, i) => ['a002' + (10 + i), 35.8776 - (i < 5 ? 0.08 : 0.18), -78.7875 + ((i % 5) - 2) * 0.13, false])));
  await run(`const K = ${JSON.stringify(KINDS)}; K.forEach(([t, cs], i) => { Object.assign(ghostTracks.get('a002' + (10 + i)), { typeCode: t, flight: cs, track: 20 }); })`); await frame(); await frame();
  out.marks = await run(`return { heard: [...Array(9).keys()].map(i => { const p = planes.get('a001' + (10 + i)); return markKind(p, p.hex, p.airlineIcao); }), net: [...Array(9).keys()].map(i => { const g = ghostTracks.get('a002' + (10 + i)); return markKind(g, g.hex, callsignIcao(g.flight)); }), labels: [...Array(9).keys()].map(i => planes.get('a001' + (10 + i)).airlineLabel), sprites: [...glowSprites.keys()].filter(k => /^[bn]\\|/.test(k)).map(k => k.split('|').slice(0, 2).join('|')) }`);
  await shoot('radar-marks'); await show({ aircraft: [] }); await run(`planes.clear(); ghostTracks.clear()`);
  out.count = {};
  await net(false);
  const mine = [F('a00001', 'XXX101', 36.0, -78.6, { how: 'antenna' }), F('a00002', 'XXX102', 35.9, -78.7), F('a00003', 'XXX103', 51.2, -35)];
  await show({ aircraft: [heard, other], flights: mine }); await run(`for (const p of planes.values()) { p.range = p.targetRange; p.bearing = p.targetBearing; } window.uat = true;`);
  out.count.home = await count();                                                        // two heard, one of them tracked; one tracked not heard; one far off
  await net(true, `[['a000f1', 35.95, -78.8, false], ['a00002', 35.9, -78.7, false]]`); out.count.homeNetwork = await count();
  await run(`setView(0, 0, 6)`); out.count.zoomedIn = await count(); await reset(); await net(false);
  await tap('go a00001'); out.count.followHeard = await count();
  await tap('stop'); await tap('go a00003'); out.count.followFar = await count();
  await net(true, `[['a000f1', 51.0, -35.5, true], ['a000f2', 20, -100, true], ['a00003', 51.2, -35, true]]`); out.count.followFarNetwork = await count(); await net(false);
  await drag(540, 700, 480, 0); await drag(300, 700, 600, 0); out.count.draggedOff = await count();
  await tap('all'); out.count.all = await count();
  await reset(); await run(`window.uat = false; planes.get('a0000a').lastSeen -= 60000; planes.get('a00001').lastSeen -= 60000`); await radar({ aircraft: [] }); await run(`applyUpdate([])`);
  await show({ flights: mine.slice(2).concat(F('a00004', 'XXX104', 53, -30, { state: 'estimated', how: 'estimated' })) });
  out.count.noneHeard = await count(); await tap('all'); out.count.allFar = await count(); await reset();
  // one the antenna hears beyond its ring, drawn from the network's answer: heard
  await show({ aircraft: [{ ...other, lat: 36.8 }], flights: [] }); await run(`setView(0, 0, 0.2)`); await net(true, `[['a0000a', 36.8, -78.9, true], ['a000f1', 35.0, -78.9, true]]`);
  out.count.beyondRing = await count(); out.count.deaf = await run(`return [countText({ heard: 0, missed: 1, on978: 0 }, false)]`); await run(`viewFeedCovered = 60`); out.count.reach = await run(`return viewRangeText()`);
  await run(`viewFeedCovered = 0; alertSettings.networkCompare = true; viewFeedAsking = false; planes.clear()`); await radar({ aircraft: [] }); await reset();

  // turbulence: the row's line, the bands, their key, the details
  const legs = (a, b, n) => Array.from({ length: n + 1 }, (_, i) => [a[0] + (b[0] - a[0]) * i / n, a[1] + (b[1] - a[1]) * i / n]);
  const S = (kind, level, from, to, points, reported = false) => ({ kind, level, reported, from, to, points });
  const rough = [S('turbulence', 'light', -60, 600, legs([40, -90], [40, -89.5], 3), true), S('turbulence', 'severe', 1500, 2400, legs([40, -89], [40, -88.2], 6)), S('storms', 'moderate', 2300, 5400, legs([40, -88.3], [40, -87.6], 6))];
  const rows = () => run(`return [...flightCardEl.querySelectorAll('.fc-row')].map(r => r.querySelector('.fc-rough')?.textContent ?? null)`);
  const details = async (hex = 'a00001') => { const t = await run(`showFlight('${hex}'); return [...detailPanelEl.querySelectorAll('.dp-rough > div')].map(e => e.textContent)`); await run(`hideDetailPanel()`); return t; };
  const bandColor = (lat, lon, up) => run(`ctx.clearRect(0, 0, W, H); ctx.save(); ctx.lineCap = 'round'; drawRoughBands(performance.now()); ctx.restore(); const m = geoXY(${lat}, ${lon}); return [...ctx.getImageData(Math.round(m.x), Math.round(m.y) + ${up}, 1, 1).data]`);
  const P = (more) => F('a00001', 'XXX 101', 40, -90, { callsign: 'XXX101', dest: [40, -84], path: true, ...more });
  out.rough = { older: null };
  await net(false);
  await show({ forecast: null, flights: [P({})] }); await tap('go a00001');
  out.rough.older = { row: await rows(), details: await details(), key: await run(`return roughKeyEl.hidden`), callsign: await run(`showFlight('a00001'); const n = detailPanelEl.innerText.match(/XXX ?101/g).length; hideDetailPanel(); return n`), credit: await run(`renderMapCredits(); return document.getElementById('mapCredits')?.textContent ?? null`) };
  await show({ forecast: 60, flights: [P({ cover: 'part', ahead: rough })] });
  out.rough.row = await rows(); out.rough.details = await details();
  out.rough.key = await run(`return [roughKeyEl.hidden, roughKeyEl.textContent, mapKeyRows().map(r => r.text)]`);
  out.rough.credit = await run(`renderMapCredits(); return document.getElementById('mapCredits')?.textContent ?? null`);
  out.rough.colors = { light: await bandColor(40, -89.7, -3), severe: await bandColor(40, -88.7, -7), both: await bandColor(40, -88.27, -8), storms: await bandColor(40, -87.8, -5), edge: await bandColor(40, -88.7, -11), before: await bandColor(40, -89.2, -5) };
  await run(`setMapKeyOpen(true)`); await frame(); out.rough.keyOpen = await run(`return [roughKeyEl.hidden, [...mapKeyListEl.querySelectorAll('.rough')].map(e => Math.round(e.getBoundingClientRect().height)), mapKeyEl.classList.contains('squeezed')]`);
  await run(`setMapKeyOpen(false); document.getElementById('nightDim').classList.add('on')`); await frame(); out.rough.night = await run(`return getComputedStyle(roughKeyEl).display !== 'none'`); await run(`document.getElementById('nightDim').classList.remove('on')`);
  await drag(540, 700, 480, 0); await drag(300, 700, 600, 0); out.rough.offDial = await run(`return [roughKeyEl.hidden, mapKeyRows().some(r => /urbulence/.test(r.text))]`);
  await tap('go a00001');
  const only = async (cover, ahead = []) => { await show({ flights: [P({ cover, ahead })] }); return (await details()).slice(1, -1); };
  out.rough.words = { whole: await only('whole'), part: await only('part'), none: await only('none'), unread: await only('unread'), nothing: await only(null), odd: await only('later', [null, 5, S('turbulence', 'awful', 1, 2, legs([40, -90], [40, -89], 2)), S('turbulence', 'severe', 60, 30, legs([40, -90], [40, -89], 2)), S('turbulence', 'severe', 60, 90, [[400, 1], [40, -89]]), { kind: 'storms' }]),
    here: await only('whole', [S('turbulence', 'moderate', -300, 5400, legs([40, -90], [40, -89], 6), true)]), past: await only('whole', [S('turbulence', 'severe', -900, -5, legs([40, -90], [40, -89], 6))]),
    many: await only('whole', [1, 2, 3, 4, 5, 6, 7].map(i => S('turbulence', i === 7 ? 'severe' : 'moderate', 600 * i, 600 * i + 300, legs([40, -90 + i / 5], [40, -89.9 + i / 5], 2)))) };
  // the part flown through is left out: a stretch from an hour ago to an hour from now starts halfway
  await show({ flights: [P({ cover: 'whole', ahead: [S('turbulence', 'severe', -3600, 3600, legs([40, -91], [40, -89], 20))] })] });
  out.rough.flown = [await bandColor(40, -90.6, -7), await bandColor(40, -89.4, -7)];
  // heard here too, its own details have them
  await reset(); await show({ aircraft: [heard], forecast: null, flights: [F('a00001', 'XXX101', 36.0, -78.6, { how: 'antenna', dest: [40, -84], path: true, cover: 'none', ahead: [] })] }); out.rough.heard = await details();
  // the panel keeps its place, and its buttons theirs, whatever picture comes
  await run(`const still = fetchPhoto; window.photoHeld = new Promise(r => { window.photoCome = r; }); fetchPhoto = async (h) => { await window.photoHeld; fetchPhoto = still; return { found: false }; }`);
  await run(`showDetailPanel(planes.get('a00001'))`); await sleep(350);
  const box = () => run(`const r = (s) => detailPanelEl.querySelector(s)?.getBoundingClientRect(); return [detailPanelEl.offsetTop - detailPanelEl.offsetHeight / 2, detailPanelEl.offsetHeight, r('.dp-close').top, r('.dp-cs').top, !!detailPanelEl.querySelector('.dp-photo svg')]`);
  out.still = [await box()]; await run(`window.photoCome()`); await sleep(500); out.still.push(await box()); await run(`hideDetailPanel()`); await sleep(300);
  out.alertPanel = await run(`const n = () => detailPanelEl.querySelectorAll('.dp-rough').length, p = planes.get('a00001'); showDetailPanel(p, true); const a = n(); hideDetailPanel(); showDetailPanel(p); const b = n(); hideDetailPanel(); return [a, b]`);
  await run(`planes.clear()`); await show({ aircraft: [], forecast: null, flights: [] }); out.rough.over = await run(`return roughKeyEl.hidden`);
  await run(`alertSettings.networkCompare = true; viewFeedAsking = false`); await reset();

  // when it was last heard: the trail's end, once the place is worked out for now
  out.lastHeard = {};
  for (const [name, more] of Object.entries({ lost: { state: 'lost', how: 'estimated', trail: [[40, -91, 1, 7200]] }, silent: { trail: [[40, -91, 1, 600]] }, fresh: { trail: [[40, -91, 1, 50]] }, unknown: { state: 'estimated', how: 'estimated' }, old: { ago: 300 } })) {
    await show({ flights: [F('a00001', 'XXX101', 40, -90, more)] });
    out.lastHeard[name] = await run(`showFlight('a00001'); return [...detailPanelEl.querySelectorAll('.dp-field')].find(e => /last heard/i.test(e.textContent)).querySelector('.dp-value').textContent`);
  }
  // off the list, its details go too
  await show({ flights: [] }); out.panelGone = !(await run(`return detailPanelEl.classList.contains('show')`));

  // the line under the rows is for all of them: the eye, and the fold
  const bar = () => run(`const all = [...flightCardEl.querySelectorAll('button')], b = flightCardEl.getBoundingClientRect(); return { acts: [...flightCardEl.querySelectorAll('.fc-foot button')].map(e => e.dataset.act), row: [...flightCardEl.querySelectorAll('.fc-row button')].map(e => e.dataset.act.split(' ')[0]), eye: flightCardEl.querySelector('.fc-eye')?.getAttribute('aria-label') ?? null, away: othersAway(), folded: flightCardEl.classList.contains('fc-folded'), text: flightCardEl.innerText.trim(), size: [b.width, b.height], room: togetherRoom(), kept: localStorage.getItem(FLIGHTS_FOLDED_KEY) }`);
  await reset(); await show({ flights: FAR.slice(0, 2), list: whole }); out.bar = { plain: await bar() };
  await tap('go a00001'); out.bar.followed = await bar();
  await tap('eye'); out.bar.away = await bar(); await tap('eye'); out.bar.back = await bar();
  await tap('all'); await frame(); await shoot('radar-card-open'); await tap('fold'); out.bar.folded = await bar(); await frame(); await shoot('radar-card-folded');
  await show({ flights: FAR }); out.bar.five = await bar(); await show({ flights: [] }); out.bar.none = await bar(); await show({ flights: FAR.slice(0, 1) }); out.bar.one = await bar();
  await tap('unfold'); out.bar.opened = await bar(); await tap('fold');
  await run(`flightsFolded = false`);          // the page opened again, below, has it from storage
  await show({ list: null }); await reset();

  // the details open over the view of them all: it does not move under them
  await size(480); await run(`window.dispatchEvent(new Event('resize'))`); await reset();
  await show({ flights: FAR.slice(0, 2) }); await tap('all'); const under = await look();
  await run(`showFlight('a00001')`); await show({}); out.underDetails = { was: under, now: await look() };
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`); await reset();

  // a finger that slides off a row chooses nothing; one that stays does
  const finger = (type, ...at) => send('Input.dispatchTouchEvent', { type, touchPoints: at.length ? [{ x: at[0], y: at[1] }] : [] });
  const rowAt = await run(`const r = flightCardEl.querySelector('.fc-go').getBoundingClientRect(); return [r.left + 60, r.top + 20]`);
  await finger('touchStart', ...rowAt); await finger('touchMove', 540, 800); await finger('touchEnd'); await frame(); out.slidOff = (await look()).follow;
  await finger('touchStart', ...rowAt); await run(`flightCardDrawn = ''; renderFlightCard();`); await finger('touchEnd'); await frame(); out.touched = (await look()).follow;
  await reset();

  // a radar that does not know where it is yet: a tap shows the details
  await run(`window.keptHome = home; home = null`); await tap('go a00001');
  out.noHome = await run(`const o = [followHex, detailPanelEl.classList.contains('show')]; hideDetailPanel(); home = keptHome; return o`);
  await reset();

  // moved on by its speed; the radar not answering; an answer that is not one
  await show({ flights: [F('a00001', 'XXX101', 40, -90, { gs: 480, track: 0, ago: 60 }), F('a00002', 'XXX102', 40, -80, { gs: 480, track: 0, ago: 60, state: 'estimated', how: 'estimated' })] });
  out.carried = await run(`return flights.map(f => (flightPlace(f).lat - 40) * 60)`);
  await show({ watch: 502 }); out.away = await look();
  await run(`flightsAt -= 61000`); await show({}); out.awayLong = await look();
  await show({ watch: 200, v: 2 }); out.newer = await look();
  await show({ v: 1, flights: [F('a00001', '<b>x</b>', 40, -90), F('zz', 'BAD', 40, -90), F('a00002', 'BAD', 400, -90), F('a00003', 'BAD', 40, -90, { state: 'landed' }), F('a00001', 'TWICE', 40, -90)] });
  out.checked = await look();

  // the network's aircraft: the flight is not drawn twice, and the asking rests
  await show({ flights: FAR.slice(0, 1) }); await run(`followFlight('a00001'); lastTouchedAt = performance.now(); viewFeedLast = { at: -1e9, key: '' }; await refreshViewFeed();`); await frame();
  out.ghosts = await run(`return ghosts.map(g => g.hex)`);
  // what the view has of a flight is used while it is the newer
  const fresh = () => run(`const f = flightByHex.get('a00001'); return { lat: f.lat, alt: f.alt, how: f.how, state: f.state, estimated: f.estimated, trail: f.trail.length, age: Math.round((performance.now() - f.fixPerf) / 1000) }`);
  const V = (more = {}) => ({ hex: 'a00001', flight: 'XXX101', lat: 40.5, lon: -90, alt: 18300, gs: 390, track: 0, seen_pos: 2, dbFlags: 0, ...more });
  const ask = async (...ac) => { await radar({ around: ac }); await run(`while (viewFeedAsking) await new Promise(r => setTimeout(r, 20)); viewFeedLast = { at: -1e9, key: '' }; followAskedAt = -1e9; await refreshViewFeed();`); await frame(); };
  const heardAgo = async (s, more = {}) => show({ flights: [F('a00001', 'XXX101', 40.2, -90, { altFt: 31750, gs: 455, track: 0, trail: [[40, -90, 31750, s]], heardAgo: s, ...more })] });
  const tagWords = () => run(`const w = []; const t = ctx.fillText; ctx.fillText = function (x, ...a) { w.push(x); return t.call(this, x, ...a); }; drawWatchFlights(); delete ctx.fillText; return w`);
  await heardAgo(170); out.fresh = { old: await fresh(), oldTag: await tagWords() };
  await ask(V()); out.fresh.seen = await fresh(); out.fresh.tag = await tagWords();
  await heardAgo(170); out.fresh.kept = await fresh();
  await ask(V({ lat: 41, alt: 15000, dbFlags: 8 })); out.fresh.hidden = await fresh();
  await ask(V({ lat: 41, alt: 'ground' })); out.fresh.ground = await fresh();
  await heardAgo(170, { state: 'estimated', how: 'estimated' }); out.fresh.estimated = await fresh();
  await heardAgo(0); out.fresh.newer = await fresh();
  out.fresh.order = await run(`const t = flightByHex.get('a00001').trail; return { n: t.length, sorted: t.every((q, i) => !i || q.t > t[i - 1].t) }`);
  await heardAgo(30); await run(`toggleOthers()`); const m0 = (await (await fetch(base + '/test/asked')).json()).length; await ask(V({ seen_pos: 0, lat: 40.9 }));
  out.fresh.away = { asked: (await (await fetch(base + '/test/asked')).json()).slice(m0).filter(a => a[1].startsWith('/network/around')).map(a => a[1]), now: await fresh() };
  await run(`toggleOthers()`); await radar({ around: null });
  await show({ flights: FAR.slice(0, 1) }); out.fresh.forgotten = await run(`setFlights([]); return flightSeen.size`);
  await show({}); await run(`followFlight('a00001'); viewFeedLast = { at: -1e9, key: '' }; await refreshViewFeed();`); await frame();
  const n = async () => (await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/network/around')).length;
  const idle = `lastTouchedAt = performance.now() - 301000; viewFeedLast = { at: -1e9, key: '' };`;
  const settled = () => run(`while (viewFeedAsking) await new Promise(r => setTimeout(r, 20))`);
  await settled(); await run(idle); const n0 = await n(); await run(`await refreshViewFeed();`); out.idle = { asked: (await n()) - n0, hud: (await look()).hud };
  await tapAt(560, 900); await sleep(200); out.idleOver = { asked: (await n()) - n0, hud: (await look()).hud };
  await run(`hideDetailPanel(); goHome(); setView(0, 0, 0.2);`); await settled(); await run(idle); const n1 = await n(); await run(`await refreshViewFeed();`); out.idlePlain = (await n()) - n1;
  await reset();

  // what a tracked flight does is told, once, in the alerts' queue
  const said = `window.said = []; const s0 = speak, w0 = wakeScreenForAlert, p0 = playFlightSound; speak = (t) => said.push(t); wakeScreenForAlert = (w) => said.push('wake ' + w); playFlightSound = (m) => said.push('sound ' + m);`;
  const told = async () => { const o = await run(`const o = { said: window.said.splice(0), alert: alertPanelUp(), text: detailPanelEl.innerText.split('\\n').map(x => x.trim()).filter(Boolean), follow: !!detailPanelEl.querySelector('.dp-follow'), waiting: alertQueue.length }; return o`); return o; };
  const N = (news, more = {}) => [L('b1', 'XXX 101', 'airborne', { hex: 'a00001', news, ...more })];
  await run(`(0, eval)(${JSON.stringify(said)}); newsTold = []; sessionStorage.removeItem(NEWS_TOLD_KEY)`);
  out.news = {};
  await show({ flights: [F('a00001', 'XXX 101', 41.98, -87.9, { callsign: 'DAL101', etaS: 540, state: 'approach' })], list: N([]) }); out.news.none = await told();
  await show({ list: N([['took_off', false], ['heard', false]]) }); out.news.off = await told(); await run(`hideDetailPanel()`);
  await show({}); await show({ list: N([['took_off', false], ['heard', false]], { name: 'XXX 0101' }) }); await show({ list: N([['took_off', false], ['heard', false]], { id: 'c1'.repeat(12) }) }); out.news.once = await told();
  await run(`raiseAlert({ pl: { hex: 'other' }, show: () => detailPanelEl.classList.add('show', 'alert') })`);
  await show({ list: [L('d1', 'XXX 900', 'airborne', { news: [['took_off', false]] })] }); await show({ list: [L('d1', 'XXX 900', 'airborne', { news: [['took_off', false], ['heard', false]] })] });
  await run(`window.said.splice(0); alertOnScreen.shownAt -= 60000; soundBusyUntil = 0; showNextAlert()`); out.news.waited = await told(); await run(`hideDetailPanel()`);
  await show({ list: N([['approach', false]]) }); out.news.approach = await told();
  if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-news.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); }
  // landed while the last is still up: it takes its place; another flight's waits
  await show({ flights: [], list: [...N([['approach', false], ['landed', false]], { hex: null, state: 'landed', landedAt: 5 }), L('b2', '<b>x</b>', 'probably_landed', { landedAt: 60, news: [['landed', true]] })] });
  out.news.landed = await told(); await run(`alertOnScreen.shownAt -= 60000; soundBusyUntil = 0; showNextAlert()`); out.news.guess = await told(); await run(`hideDetailPanel()`);
  await run(`alertSettings.flightNews = false; newsTold = []`); await show({}); out.news.switched = await told(); await run(`alertSettings.flightNews = true`); await show({}); out.news.later = await told();
  out.news.kept = await run(`return JSON.parse(sessionStorage.getItem(NEWS_TOLD_KEY))`);
  await show({ flights: [], list: null }); await run(`hideDetailPanel()`); await reset();

  // any aircraft the network sees can be followed, and one heard here past the antenna
  const NET = (more = {}) => ({ hex: 'a000f9', flight: 'XXX909', lat: 40, lon: -90, alt: 30000, gs: 420, track: 90, seen_pos: 1, dbFlags: 0, ...more });
  const nets = async (...ac) => { await radar({ around: ac }); await settled(); await run(`viewFeedLast = { at: -1e9, key: '' }; await refreshViewFeed();`); await frame(); };
  const button = () => run(`return { follow: detailPanelEl.querySelector('.dp-follow')?.textContent ?? null, text: detailPanelEl.innerText }`);
  const age = (s) => run(`followFix.at -= ${s} * 1000; for (const g of ghostTracks.values()) { g.fixAt -= ${s} * 1000; g.lastSeenAt -= ${s} * 1000; }`);
  out.net = {};
  await show({ flights: [], aircraft: [] }); await radar({ around: [] }); await run(`setViewAt(40, -90, 0.2); lastTouchedAt = performance.now();`);
  await nets(NET(), NET({ hex: 'a000fa', flight: 'XXX910', lat: 40.5, dbFlags: 8 }), NET({ hex: 'a000fb', flight: 'XXX911', lat: 39.5, dbFlags: undefined }));
  await run(`showGhostPanel(ghostTracks.get('a000fa'))`); out.net.hidden = await button(); await run(`followAircraft('a000fa')`); out.net.hiddenFollow = (await look()).follow;
  await run(`showGhostPanel(ghostTracks.get('a000fb'))`); await sleep(200); out.net.unknown = await button();
  await run(`showGhostPanel(ghostTracks.get('a000f9'))`); out.net.offered = await button();
  const fb = await run(`const r0 = detailPanelEl.querySelector('.dp-follow'); r0.scrollIntoView({ block: 'center' }); const r = r0.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`);
  await tapAt(...fb); await sleep(300); await frame();
  out.net.followed = { ...(await look()), marks: await run(`return flightMarks.map(m => [m.f.hex, m.f.estimated])`), ghosts: await run(`return ghosts.map(g => g.hex)`) };
  await nets(NET({ lat: 40.2, lon: -89 })); out.net.moved = await look(); out.net.trail = await run(`return followFix.trail.length`);
  if (shots) { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-follow-network.png', Buffer.from(r.result.data, 'base64')); }
  await run(`followAircraft('a000f9'); showFlight('a000f9')`); out.net.panel = await button(); await run(`hideDetailPanel()`);
  // nobody touches the screen: it alone is still asked about, in a small circle, once a minute
  await run(idle + ` followAskedAt = -1e9; emptySinceAt = null;`); const n2 = await n(); await run(`await refreshViewFeed(); await refreshViewFeed();`);
  out.net.resting = { asked: (await n()) - n2, half: (await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/network/around')).pop()[1] };
  await run(`noteTouch()`); await settled();
  // the sky is not empty while one is followed
  await run(`emptySinceAt = performance.now() - 60000;`); await frame(); await sleep(1300); out.net.clock = await run(`return emptySkyShown`);
  // all the flights shown, far from it: it is asked about still, round itself
  await radar({ around: [NET({ lat: 40.25, lon: -88.8 })] }); await show({ flights: [F('a00002', 'XXX102', 20, 30), F('a00003', 'XXX103', 25, 40)] });
  await run(`showTogether(); followAskedAt = -1e9; followFix.at -= 5000;`); await settled(); await run(`followAskedAt = -1e9; await refreshViewFeed();`);
  out.net.aside = { ...(await look()), at: await run(`return followFix.lat`), asked: (await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/network/around')).pop()[1] };
  await run(`endTogether()`); await show({ flights: [] }); await settled();
  // the network misses it: looked for where it should be, further out, then found, then given up
  await nets(); await age(200); await frame(); out.net.missing = { ...(await look()), guess: await run(`return flightMarks[0].f.estimated`), wide: await run(`return followSearchNm()`) };
  await nets(NET({ lat: 40.3, lon: -88.5 })); out.net.found = await look();
  await nets(); await age(1900); await frame(); out.net.gaveUp = await look();
  // the antenna loses one: the network takes it from there; hidden, or with the network off, it is lost as before
  const lose = async (more, before = '') => { await reset(); await show({ aircraft: [{ ...heard, dbFlags: 0, ...more }], flights: [] }); await run(`followAircraft('a00001')`); await frame(); await run(before);
    await radar({ aircraft: [] }); await run(`planes.get('a00001').lastSeen -= 60000; if (followFix) followFix.at -= 60000; applyUpdate([])`); const at = await look(); await frame(); return [at.toast, at.follow, (await look()).follow]; };
  await radar({ around: [NET({ hex: 'a00001', flight: 'XXX101', lat: 36.1, lon: -78.5 })] });
  out.net.handed = await lose({}); await nets(NET({ hex: 'a00001', flight: 'XXX101', lat: 36.1, lon: -78.5 })); out.net.handedOn = await look();
  await show({ aircraft: [{ ...heard, dbFlags: 0 }] }); out.net.back = await run(`return [followHex, planes.has('a00001'), followUnheard(), ghosts.some(g => g.hex === 'a00001')]`);
  await drag(540, 700, 80, 0); out.net.heardDrag = (await look()).follow; await radar({ aircraft: [] }); await run(`planes.clear()`);
  out.net.lostHidden = await lose({ dbFlags: 8 });
  out.net.lostOff = await lose({}, `alertSettings.networkCompare = false`); await run(`alertSettings.networkCompare = true`);
  await lose({}); await radar({ aroundMore: { reason: 'off' } }); await nets(); out.net.reportsOff = await look(); await radar({ aroundMore: {}, around: null });
  // a drag lets one go, as any other
  await reset(); await run(`setViewAt(40, -90, 0.2)`); await nets(NET()); await run(`followAircraft('a000f9')`); await frame(); await drag(540, 700, 80, 0); out.net.dragged = (await look()).follow;
  await radar({ around: null, aircraft: [] }); await run(`planes.clear(); ghostTracks.clear()`); await reset();

  {
  // saved: an aircraft from its details, a type from the list
  out.watch = {};
  const W = async (...ac) => { await radar({ aircraft: ac }); await run(`await fetchAircraft()`); await frame(); };
  const plane = (hex, reg, type, nmNorth, more = {}) => ({ hex, flight: reg, r: reg, t: type, lat: 35.8776 + nmNorth / 60, lon: -78.7875, gs: 200, track: 90, alt: 9000, seen: 0, seenPos: 0, dbFlags: 0, ...more });
  const known = (...rows) => run(`for (const [h, r, t] of ${JSON.stringify(rows)}) { const p = planes.get(h); p.registration = r; p.typeCode = t; checkEyes(p); }`);
  const watching = () => run(`return { said: window.said.splice(0).filter(x => !/^wake nearby|sound/.test(x)), up: alertPanelUp(), tag: detailPanelEl.querySelector('.dp-alert-tag')?.textContent ?? null, eyed: [...planes.values()].filter(p => p.eyed).map(p => [p.hex, p.eyed]), stored: JSON.parse(localStorage.getItem(EYES_KEY) || '[]').map(e => [e.name, e.nm, e.quiet === undefined]) }`);
  const quiet = () => run(`hideDetailPanel(); alertQueue.length = 0; window.said.length = 0; soundBusyUntil = 0`);
  await show({ flights: [], list: [], aircraft: [] });
  await run(`planes.clear(); notableDb = { a000b3: ['Oligarch', '', '', ''], a000b4: ['Governments', '', '', ''] }; hexTypeCache.clear(); alertSettings.rareAircraft = alertSettings.nearby = false; eyes = []; saveEyes(); for (const h of ['a000b1','a000b2','a000b3','a000b4','a000b5','a000b6']) hexTypeCache.set(h, { type: 'Airbus' });`);
  await W(plane('a000b1', 'N12345', 'C172', 15)); await known(['a000b1', 'N12345', 'C172']); await quiet();
  await run(`showDetailPanel(planes.get('a000b1'))`); await sleep(500);
  const eb = (k) => run(`const b = detailPanelEl.querySelector('[data-eye=${k}]'); if (!b) return null; b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, text: b.textContent, on: b.getAttribute('aria-pressed') }`);
  out.watch.offered = [await eb('aircraft'), await eb('type')];
  if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-watch-details.png', Buffer.from(r.result.data, 'base64')); }
  const b1 = await eb('aircraft'); await tapAt(b1.x, b1.y); out.watch.pressed = await eb('aircraft'); await quiet(); out.watch.added = await watching();
  await W(plane('a000b1', 'N12345', 'C172', 8)); out.watch.near = await watching();
  await quiet(); await W(plane('a000b1', 'N12345', 'C172', 15)); await W(plane('a000b1', 'N12345', 'C172', 7)); out.watch.again = await watching();
  await run(`planes.clear(); eyes = []; loadEyes()`); await W(plane('a000b1', 'N12345', 'C172', 7)); await known(['a000b1', 'N12345', 'C172']); out.watch.reload = await watching();
  await run(`eyes[0].visits.a000b1 -= 3601000`); await W(plane('a000b1', 'N12345', 'C172', 7)); out.watch.clock = await watching(); await run(`eyes[0].seen.set('a000b1', performance.now() - 3601000)`); await W(plane('a000b1', 'N12345', 'C172', 7)); out.watch.visit = await watching(); await quiet();
  // a type: every one marked, told once in half an hour; never one of a private person, nor a government's
  const all4 = (nm) => [plane('a000b2', 'N12346', 'A388', nm), plane('a000b3', 'N12347', 'A388', nm), plane('a000b4', 'N12348', 'A388', nm), plane('a000b5', 'N12349', 'A388', nm, { dbFlags: 8 }), plane('a000b6', 'N12340', 'A388', nm + 1)];
  const ids = [['a000b2', 'N12346', 'A388'], ['a000b3', 'N12347', 'A388'], ['a000b4', 'N12348', 'A388'], ['a000b5', 'N12349', 'A388'], ['a000b6', 'N12340', 'A388']];
  await W(...all4(15)); await known(...ids); await quiet();
  await run(`addEye({ type: 'A388', name: 'A388' }); addEye({ tail: 'N12347', name: 'N12347' }); addEye({ tail: 'N12349', name: 'N12349' }); addEye({ tail: 'N12348', name: 'N12348' })`);
  await W(...all4(8)); out.watch.type = await watching(); out.watch.queued = await run(`return alertQueue.map(a => [a.label, !!a.speech])`); await quiet();
  out.watch.private = await run(`return ['a000b3', 'a000b5', 'a000b4', 'a000b2'].map(h => eyeButtons(planes.get(h)).replace(/<[^>]*>/g, '|'))`);
  await run(`showFlightList()`); await frame(); out.watch.rows = await run(`return [...flightListEl.querySelectorAll('.fl-row')].map(r => r.innerText.replace(/\\s*\\n\\s*/g, ' | '))`);
  if (shots) { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-watch-list.png', Buffer.from(r.result.data, 'base64')); }
  await run(`const id = eyes[1].id; flightListAct('reach ' + id)`); out.watch.reach = await run(`return eyes[1].nm`);
  await run(`flightListAct('unwatch ' + eyes[0].id)`); out.watch.left = await run(`return eyes.map(e => e.name)`);
  // typed: a type that isn't one, then one that is; a tail
  await run(`flightListAct('addeye')`); await frame(); out.watch.form = await run(`return flightListEl.innerText`);
  const typeIt = async (kind, text) => { await run(`window.kb0 = openKeyboard; openKeyboard = async () => ${JSON.stringify(text)}; await typeEye('${kind}'); openKeyboard = window.kb0;`); return run(`return { names: eyes.map(e => e.name), note: adding?.note ?? null }`); };
  out.watch.typed = [await typeIt('type', 'jumbo'), await typeIt('type', 'a388')]; await run(`flightListAct('addeye')`); out.watch.typed.push(await typeIt('aircraft', 'n-12345'));
  out.watch.typed.push(await typeIt('aircraft', 'n99999')); await run(`hideFlightList()`);
  // nearby goes before one that waits its turn; one alert for one aircraft
  await run(`eyes = [{ id: 'aaaa', name: 'N12346', tail: 'N12346', nm: 10, toldAt: 0, visits: {} }]; planes.clear(); alertSettings.nearby = true; lastNearbyAlertAt.clear(); raiseAlert({ pl: { hex: 'other' }, show: () => detailPanelEl.classList.add('show', 'alert') })`);
  await W(plane('a000b2', 'N12346', 'A388', 8)); await known(['a000b2', 'N12346', 'A388']); await W(plane('a000b2', 'N12346', 'A388', 1)); out.watch.rank = await run(`return alertQueue.map(a => a.label)`);
  await quiet(); await run(`planes.clear(); eyes[0].visits = {}; lastNearbyAlertAt.clear()`); await W(plane('a000b2', 'N12346', 'A388', 1)); await known(['a000b2', 'N12346', 'A388']); out.watch.one = { ...(await watching()), queue: await run(`return alertQueue.length`) };
  await quiet(); await run(`alertSettings.eyes = false; eyes[0].visits = {}; alertSettings.nearby = false`); await W(plane('a000b2', 'N12346', 'A388', 6)); out.watch.off = await watching();
  // on the way past 50 nm to 5 nothing is used up
  await run(`alertSettings.eyes = true; planes.clear(); eyes = [{ id: 'aaaa', name: 'N12346', tail: 'N12346', nm: 10, toldAt: 0, visits: {} }]`); await W(plane('a000b2', 'N12346', 'A388', 30)); await known(['a000b2', 'N12346', 'A388']);
  await run(`flightListAct('reach aaaa'); flightListAct('reach aaaa'); flightListAct('reach aaaa')`); await quiet(); await W(plane('a000b2', 'N12346', 'A388', 4)); out.watch.past = { ...(await watching()), nm: await run(`return eyes[0].nm`) }; await quiet();
  // the eye button leaves the aircraft on the dial, not a whole type
  await run(`aircraftAway = true; eyes.push({ id: 'bbbb', name: 'A388', type: 'A388', nm: 10, toldAt: 0, visits: {} })`); await W(...all4(6)); await known(...ids); await frame(); out.watch.away = await run(`return [...planes.values()].filter(p => !putAway(p)).map(p => p.hex)`); await run(`aircraftAway = false`);
  // which notable groups, and from how far
  await W(); await quiet(); await run(`planes.clear(); settingsSection = 'alerts'; alertSettings.rareAircraft = true; showSettingsPanel(); settingsSection = 'alerts'; renderSettingsPanel()`);
  if (shots) { await run(`settingsPanelEl.querySelector('[data-ngroup]').scrollIntoView({ block: 'start' })`); await frame(); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-groups.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); }
  const pressSet = async (sel) => { const b = await run(`const e = settingsPanelEl.querySelector('${sel}'); e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await tapAt(...b); return run(`return [groupChoice('giants').on, groupChoice('giants').nm, groupChoice('government').on]`); };
  out.watch.groups = [await pressSet('[data-group-step=giants][data-dir="-1"]'), await pressSet('[data-ngroup=giants] .sp-switch'), await pressSet('[data-ngroup=government] .sp-switch')];
  // a group, by distance: far off it is not used up, inside it is told; switched on over one that is there, not
  out.watch.far = await run(`alertSettings.notableGroups = {}; lastRareAlertAt = -Infinity; const r0 = raiseAlert, got = []; raiseAlert = (a) => got.push([a.label, !!a.speech]);
    const p = (nm, more = {}) => ({ hex: 'a000c1', cs: 'N1', dbFlags: 0, typeCode: 'A124', priorTotal: 1, targetRange: nm, ...more }), gov = p(80, { hex: 'a000b4', typeCode: 'C172' });
    const a = p(120); checkRareAircraft(a); const n1 = got.length; a.targetRange = 90; checkRareAircraft(a); const n2 = got.length;
    planes.set('a000b4', gov); checkRareAircraft(gov); chooseGroup('government', { on: true }); chooseGroup('government', { nm: 100 }); chooseGroup('government', { nm: 30 });
    lastRareAlertAt = -Infinity; gov.targetRange = 25; checkRareAircraft(gov); const n3 = got.length;
    const b = p(20, { hex: 'a000b4', typeCode: 'C172' }); planes.set('a000b4', b); chooseGroup('government', { on: false }); chooseGroup('government', { on: true }); lastRareAlertAt = -Infinity; checkRareAircraft(b);
    planes.delete('a000b4'); raiseAlert = r0; return [n1, n2, n3, got.length, got];`);
  await run(`alertSettings.notableGroups = { giants: { on: false, nm: 50 }, government: { on: true, nm: 30 } }; saveAlertSettings()`);
  out.watch.saved = await run(`return JSON.parse(localStorage.getItem(ALERT_SETTINGS_KEY)).notableGroups`);
  await run(`hideSettingsPanel(); alertSettings.notableGroups = {}; alertSettings.eyes = alertSettings.nearby = true; eyes = []; saveEyes(); saveAlertSettings(); planes.clear(); notableDb = null`); await quiet(); await reset();
  }

  {
  // the same list, kept by the radar's service and shared with the phones
  out.saved = {};
  const S = out.saved, names = () => run(`return eyes.map(e => [e.name, e.nm, !!e.sid])`), local = () => run(`return JSON.parse(localStorage.getItem(EYES_KEY) || '[]').map(e => e.name)`);
  const row = (n, more) => ({ id: String(n).padStart(24, '0'), name: 'N12345', type: null, hex: null, reg: null, nm: 10, here: false, shared: false, ...more });
  const W = async (...ac) => { await radar({ aircraft: ac }); await run(`await fetchAircraft()`); await frame(); };
  const plane = (hex, reg, type, nmNorth, more = {}) => ({ hex, flight: reg, r: reg, t: type, lat: 35.8776 + nmNorth / 60, lon: -78.7875, gs: 200, track: 90, alt: 9000, seen: 0, seenPos: 0, dbFlags: 0, ...more });
  const known = (...rows) => run(`for (const [h, r, t] of ${JSON.stringify(rows)}) { const p = planes.get(h); p.registration = r; p.typeCode = t; checkEyes(p); }`);
  const again = () => run(`flightsAsking = false; await refreshWatchFlights(); for (let i = 0; i < 40 && eyesMoving; i++) await new Promise(r => setTimeout(r, 25)); await new Promise(r => setTimeout(r, 60)); flightsAsking = false; await refreshWatchFlights()`);
  const quiet = () => run(`hideDetailPanel(); alertQueue.length = 0; window.said.length = 0; soundBusyUntil = 0`);
  const said = () => run(`return window.said.filter(x => !/^wake|sound/.test(x))`);
  const adds = async () => (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'add' && a[1].includes('"aircraft"')).map(a => JSON.parse(a[1]).aircraft);
  // from before: two of this page's own, moved once, and dropped here only when the service has them
  await show({ flights: [], list: [], aircraft: [] });
  await run(`planes.clear(); notableDb = { a000b3: ['Oligarch', '', '', ''] }; alertSettings.rareAircraft = alertSettings.nearby = false; for (const h of ['a000b1','a000b2','a000b3','a00001']) hexTypeCache.set(h, { type: 'Airbus' });
    localStorage.setItem(EYES_KEY, JSON.stringify([{ id: 'aaaa', name: 'N12345', hex: 'a000b1', nm: 20, toldAt: 0, visits: { a000b1: Date.now() - 1000 } }, { id: 'bbbb', name: 'A388', type: 'A388', nm: 10, toldAt: 0, visits: {} }])); localStorage.removeItem(EYE_VISITS_KEY); eyes = []; loadEyes()`);
  await again(); S.older = [await names(), await local(), (await adds()).length];
  await radar({ saved: [], refuse: 503 }); await again(); S.refused = [await names(), await local()];
  await radar({ refuse: 0 }); await run(`eyesMoveAt = -1e9`); await again(); S.moved = [await names(), await local(), await adds()];
  await again(); S.once = (await adds()).length;
  S.visits = await run(`return eyes.find(e => e.name === 'N12345').visits.a000b1 > 0`);
  await run(`eyes = []; eyesShared = false; loadEyes()`); S.reloadedAlone = await names(); await again(); S.reloaded = await names();
  await W(plane('a000b1', 'N12345', 'C172', 7)); await known(['a000b1', 'N12345', 'C172']); S.sameVisit = await said(); await quiet();
  // the service gone for a while, and one saved meanwhile
  await radar({ watch: 503 }); await run(`addEye({ tail: 'N12346', name: 'N12346' })`); await again(); S.down = [await names(), await local()];
  await radar({ watch: 200 }); await run(`eyesMoveAt = -1e9`); await again(); S.up = [await names(), await local()];
  // full there: it stays here, and works
  await radar({ full: true }); await run(`addEye({ tail: 'N12347', name: 'N12347' })`); await again(); S.full = [await names(), await local()]; await radar({ full: false }); await run(`dropEyes(e => e.name === 'N12347')`);
  // a phone's: marked and announced as one added here, and removed from this screen alone
  await run(`planes.clear()`); await quiet();
  await radar({ saved: [row(1, { hex: 'a000b2', reg: 'N12340', name: 'N12340', nm: 25 }), row(2, { hex: 'a000b1', reg: 'N12345', here: true, shared: true }), row(3, { hex: 'a00001', reg: 'N12341', name: 'N12341', shared: true }), row(4, { type: 'A388', name: 'A388', here: true, shared: true })] }); await again();
  await W(plane('a000b2', 'N12340', 'A20N', 40)); await known(['a000b2', 'N12340', 'A20N']); await quiet();
  await W(plane('a000b2', 'N12340', 'A20N', 20)); S.phones = [await run(`return planes.get('a000b2').eyed`), await said(), await run(`return detailPanelEl.querySelector('.dp-alert-tag')?.textContent ?? null`)]; await quiet();
  await run(`showFlightList()`); await frame(); S.rows = await run(`return [...flightListEl.querySelectorAll('.fl-row')].map(r => [r.innerText.replace(/\\s*\\n\\s*/g, ' | '), r.querySelector('[data-act^=unwatch]').getAttribute('aria-label')])`);
  if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-saved-list.png', Buffer.from(r.result.data, 'base64')); }
  await run(`flightListAct('reach ' + eyes.find(e => e.name === 'N12345').id)`); await again(); S.reach = (await names()).find(e => e[0] === 'N12345');
  await run(`flightListAct('unwatch ' + eyes.find(e => e.name === 'N12340').id)`); await again(); S.removed = [await names(), (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'remove').pop()[1], await run(`return planes.get('a000b2').eyed`)];
  await run(`hideFlightList()`);
  // nothing marked of one that is private, whoever saved it
  await radar({ saved: [row(5, { hex: 'a000b3', reg: 'N12342', name: 'N12342' })] }); await again(); await W(plane('a000b3', 'N12342', 'GLF6', 5)); await known(['a000b3', 'N12342', 'GLF6']);
  S.private = [await run(`return planes.get('a000b3').eyed`), await said(), await run(`return eyeButtons(planes.get('a000b3'))`), await run(`return trackButton('XXX123', 'a000b3', mayBeEyed(planes.get('a000b3')))`)];
  // saved in this page alone, and a phone shows the same one at the first answer: it goes over all the same, with its distance
  const fresh = () => run(`localStorage.setItem(EYES_KEY, JSON.stringify([{ id: 'abcdefgh', hex: 'a000b2', tail: 'N12340', name: 'N12340', nm: 20, toldAt: 0, visits: {} }])); eyes = []; eyesShared = false; loadEyes(); eyesMoveAt = -1e9`);
  const phones = row(1, { hex: 'a000b2', reg: 'N12340', name: 'N12340', nm: 5 });
  await radar({ saved: [phones], refuse: 503 }); await fresh(); const had = (await adds()).length; await again(); S.bothHeld = [await names(), await local()];
  await radar({ saved: [] }); await again(); S.bothLeft = [await names(), await local()];
  await radar({ saved: [phones], refuse: 0 }); await fresh(); await again(); S.both = [(await adds()).slice(had).pop() ?? null];
  await radar({ saved: [row(1, { hex: 'a000b2', reg: 'N12340', name: 'N12340', nm: 20, shared: true })] }); await again(); S.both.push(await names(), await local());
  // an older service again: what was added here is this page's, the phones' go
  await radar({ saved: [row(1, { hex: 'a000b2', reg: 'N12340', name: 'N12340' }), row(2, { hex: 'a000b1', reg: 'N12345', here: true, shared: true })] }); await again(); await radar({ saved: null }); await again(); S.back = [await names(), await local()];
  // it is back without that one: what it had is not added again
  let asks = (await adds()).length; await radar({ saved: [] }); await again(); S.backAgain = [await names(), await local(), (await adds()).length - asks];
  // the service away: nothing is said of them, and what a phone removed meanwhile stays removed
  await radar({ saved: [row(2, { hex: 'a000b1', reg: 'N12345', here: true, shared: true })] }); await again(); asks = (await adds()).length;
  await radar({ gone: true }); await again(); S.away = [await names(), await local()];
  await radar({ gone: false, saved: [] }); await again(); await again(); S.awayAfter = [await names(), await local(), (await adds()).length - asks];
  // Remove while it can't be reached: it is still there, and says so
  await radar({ saved: [row(2, { hex: 'a000b1', reg: 'N12345', here: true, shared: true })] }); await again();
  await radar({ gone: true, refuse: 503 }); await run(`dropEyes(e => e.name === 'N12345'); for (let i = 0; i < 40 && !flightListNote; i++) await new Promise(r => setTimeout(r, 25))`); S.notRemoved = [await names(), await run(`return flightListNote`)]; await radar({ gone: false, refuse: 0 }); await run(`flightListNote = ''`);
  // a page loaded again: one saved here and not near lately is announced, and nothing is kept of a phone's
  const mine = row(2, { hex: 'a000b1', reg: 'N12345', here: true, shared: true }), theirs = row(1, { hex: 'a000b2', reg: 'N12340', name: 'N12340' });
  await radar({ saved: [mine, theirs] }); await run(`localStorage.removeItem(EYE_VISITS_KEY); eyes = []; eyeVisits = {}`); await run(`planes.clear()`); await again();
  await W(plane('a000b2', 'N12340', 'A20N', 6)); await known(['a000b2', 'N12340', 'A20N']); await run(`saveEyes()`); await quiet(); S.stored = await run(`return JSON.stringify([localStorage.getItem(EYES_KEY), localStorage.getItem(EYE_VISITS_KEY)])`);
  await run(`planes.clear(); eyes = []; eyeVisits = {}; eyesShared = false; loadEyes()`);
  await W(plane('a000b1', 'N12345', 'C172', 6)); await known(['a000b1', 'N12345', 'C172']); await quiet(); await again(); await W(plane('a000b1', 'N12345', 'C172', 6)); S.reloadNear = await said(); await quiet();
  await radar({ saved: [theirs] }); await again(); S.pruned = await run(`return localStorage.getItem(EYE_VISITS_KEY)`);
  // a tail number that could be an address goes as it was typed
  await radar({ saved: [] }); await run(`eyes = []; planes.clear()`); await run(`addEye({ tail: 'A0B0C0', name: 'A0B0C0' })`); await again(); S.tail = [(await adds()).pop(), await run(`const p = (hex, reg) => eyeFits(eyes[0], { hex, registration: reg, cs: 'XXX1' }); return [eyes[0].name, p('899123', 'A0-B0C0'), p('a0b0c0', null), p('899124', 'A0-B0C1')]`)];
  // the words: only a phone whose app knows of aircraft gets them, and only alerts that are on are promised
  const form = () => run(`adding = { eye: true, note: '' }; const t = addEyeHtml(adding).replace(/<[^>]*>/g, '|'); adding = null; return t.replace(/&#39;/g, "'")`);
  S.words = { all: await form() }; await radar({ newApp: false }); await again(); S.words.oldApp = [await form(), await run(`return flightsPhones`)]; await radar({ newApp: true }); await again();
  await W(plane('a000b1', 'N12345', 'C172', 30)); await known(['a000b1', 'N12345', 'C172']);
  await run(`window.toasts = []; window.toast0 = showToast; showToast = (t) => toasts.push(t); eyes = []; toggleEye('aircraft', 'a000b1')`); await again();
  S.words.on = await run(`return eyeButtons(planes.get('a000b1')).replace(/<[^>]*>/g, '|')`); await run(`toggleEye('aircraft', 'a000b1')`); await again();
  await run(`alertSettings.eyes = false; toggleEye('aircraft', 'a000b1'); showToast = toast0`); S.words.off = await form(); S.words.toasts = await run(`alertSettings.eyes = true; return toasts`); await quiet();
  // an airline flight's details: each button and its line
  await run(`eyes = []; saveEyes(); planes.clear(); AIRLINES.XXX ||= { name: 'Example Air', color: '#888888' }`); await quiet(); await radar({ saved: [] }); await again();
  await W(plane('a00001', 'XXX123', 'A20N', 15)); await run(`const p = planes.get('a00001'); p.cs = 'XXX123'; p.hasCallsign = true; p.registration = 'N12345'; p.typeCode = 'A20N'; p.airlineLabel = 'Example Air'; checkEyes(p); showDetailPanel(p)`); await sleep(400);
  const acts = () => run(`return [...detailPanelEl.querySelectorAll('.dp-acts button')].map(b => { const r = b.getBoundingClientRect(); return [b.querySelector('b').textContent, b.querySelector('span').textContent, Math.round(r.height), b.scrollWidth <= b.clientWidth] })`);
  S.acts = await acts(); S.actsClear = await run(`const panel = detailPanelEl.getBoundingClientRect(); return [...detailPanelEl.querySelectorAll('.dp-acts button')].every(b => { const r = b.getBoundingClientRect(); return r.left >= panel.left && r.right <= panel.right })`);
  if (shots) { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-buttons.png', Buffer.from(r.result.data, 'base64')); }
  await run(`toggleEye('aircraft', 'a00001')`); await again(); await run(`followHex = 'a00001'; showDetailPanel(planes.get('a00001'))`); S.actsOn = await acts();
  if (shots) { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-buttons-on.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); }
  await run(`followHex = null`); await radar({ shares: false }); await again(); await run(`showDetailPanel(planes.get('a00001'))`); S.alone = (await acts())[1];
  const offers = (cs) => run(`return trackButton('${cs}', 'a00001', true) !== ''`);
  S.track = { XXX123: await offers('XXX123'), N12345: await offers('N12345'), UPS123: await offers('UPS123'), QQZ123: await offers('QQZ123') };
  await radar({ routes: 'norelay' }); await again(); S.track.norelay = await offers('XXX123'); await radar({ routes: 'on' });
  await radar({ list: [{ id: 'cd'.repeat(12), hex: null, name: 'XXX 123', state: 'waiting', date: '2026-01-10', landedAt: null }] }); await again(); S.track.there = await offers('XXX123'); await radar({ list: [] }); await again();
  S.stop = {}; await radar({ shares: true });
  for (const [k, r] of Object.entries({ here: { here: true, shared: true }, phone: { here: false, shared: false } })) {
    await radar({ list: [{ id: 'cd'.repeat(12), hex: null, name: 'XXX 123', state: 'waiting', date: '2026-01-10', landedAt: null, ...r }] }); await again(); await run(`showDetailPanel(planes.get('a00001'))`); S.stop[k] = (await acts())[1].slice(0, 2);
  }
  const stopAt = await run(`const b = detailPanelEl.querySelector('[data-untrack]'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await sleep(400); await tapAt(...stopAt); await sleep(400);
  S.stop.asked = (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'remove').pop()[1]; S.stop.left = await run(`return flightList.length`);
  await radar({ list: [{ id: 'ce'.repeat(12), hex: null, name: 'XXX 123', state: 'landed', date: '2026-01-09', landedAt: null }] }); await again(); S.track.flown = await run(`return trackButton('XXX123', 'a00001', true).includes('data-track')`);
  // a later day's flight by the same number is not this one; nor is there one to track where it has just landed
  await radar({ list: [{ id: 'ce'.repeat(12), hex: null, name: 'XXX 123', state: 'waiting', date: '2099-01-10', landedAt: null }] }); await again(); S.track.later = await run(`return trackButton('XXX123', 'a00001', true).includes('data-track')`);
  await radar({ list: [{ id: 'ce'.repeat(12), hex: null, name: 'XXX 123', state: 'landed', date: '2026-01-09', landedAt: null }] }); await again(); S.track.down = await run(`const p = planes.get('a00001'), was = p.alt; p.alt = 'ground'; const b = trackButton('XXX123', 'a00001', true); p.alt = was; return b`);
  // its row has a new id since the button was drawn: what goes is that row
  await radar({ list: [{ id: 'cf'.repeat(12), hex: 'a00001', name: 'XXX 123', state: 'airborne', date: '2026-01-10', landedAt: null, here: true, shared: true }] }); await again(); await run(`return untrackFlight('${'cd'.repeat(12)}', 'a00001')`);
  S.stop.moved = (await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'remove').pop()[1];
  await radar({ list: [] }); await again();
  // a tap on the dimmed button leaves the details open
  const dim = await run(`trackingNow = 'XXX123'; showDetailPanel(planes.get('a00001')); const b = detailPanelEl.querySelector('button:disabled'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await sleep(400); await tapAt(...dim); await sleep(200);
  S.dimmed = await run(`trackingNow = null; const on = detailPanelEl.classList.contains('show'); hideDetailPanel(); return on`);
  // the view's last fix, gone old: on to its destination and no further
  S.bent = await run(`const at = (s) => { const f = { hex: 'a0000f', lat: 35.8776, lon: -78.7875, alt: 0, gs: null, track: 90, state: 'estimated', estimated: true, trail: [], fixPerf: performance.now() - 900000, atPerf: performance.now(), path: [[0, 0]], dest: [35.8776, -78.7875] };
    flightSeen.set('a0000f', { lat: 35.8776, lon: -78.8286, alt: 1500, gs: 140, track: 90, at: performance.now() - s * 1000, trail: [] }); freshen(f); flightSeen.delete('a0000f'); const p = flightPlace(f); return haversineBearingRange(35.8776, -78.7875, p.lat, p.lon).range; }; return [at(300), at(590)]`);
  // one that a phone adds is told once; one added here is not
  const now = Math.floor(Date.now() / 1000), added = (n, more) => ({ id: n.repeat(12), hex: null, name: 'XXX 12' + n[1], state: 'waiting', date: '2026-01-10', from: 'ATL', to: 'RDU', landedAt: null, addedAt: now - 5, here: false, shared: false, ...more });
  const told = () => run(`return alertPanelUp() ? detailPanelEl.innerText.replace(/\\s*\\n\\s*/g, ' | ') : null`);
  await quiet(); await radar({ list: [added('c1', { here: true, shared: true }), added('c2', { addedAt: null })] }); await again(); S.addedHere = await told();
  await radar({ list: [added('c3')] }); await again(); S.added = await told(); await quiet(); await again(); await again(); S.addedOnce = await told();
  await run(`alertSettings.flightNews = false`); await radar({ list: [added('c4')] }); await again(); S.addedOff = await told(); await run(`alertSettings.flightNews = true`); await radar({ list: [] }); await again(); await quiet();
  // added with one tap, with where it is; with something to choose, the form
  const trackTap = async () => { const b = await run(`showDetailPanel(planes.get('a00001')); const b = detailPanelEl.querySelector('[data-track]'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await sleep(400); await tapAt(...b); for (let i = 0; i < 40 && await run(`return trackingNow !== null`); i++) await sleep(100); await sleep(300); };
  await trackTap(); S.oneTap = [JSON.parse((await (await fetch(base + '/test/asked')).json()).filter(a => a[0] === 'add' && a[1].includes('callsign')).pop()[1]), await run(`return [flightListEl.hidden, detailPanelEl.classList.contains('show'), adding]`)];
  await run(`flightRoutes = 'off'`);
  const tb = await run(`showDetailPanel(planes.get('a00001')); const b = detailPanelEl.querySelector('[data-track]'); b.scrollIntoView({ block: 'center' }); const r = b.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await sleep(400); await tapAt(...tb); await sleep(300);
  S.form = await run(`return [adding?.number, flightListEl.hidden, flightListEl.innerText.includes('Add a flight')]`);
  await run(`hideFlightList(); eyes = []; saveEyes(); eyesShared = false; localStorage.removeItem(EYE_VISITS_KEY); alertSettings.nearby = true; planes.clear(); notableDb = null; delete AIRLINES.XXX`); await radar({ saved: null, shares: true }); await quiet(); await reset();
  }

  // the eye: the others put away while following, all of them for the weather
  const eye = async () => { const b = await run(`const r = eyeEl.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); await tapAt(...b); };
  const seenNow = () => run(`return { tags: [...document.querySelectorAll('.tag .cs')].map(t => t.textContent).sort(), count: countEl.textContent, title: eyeEl.title, on: eyeEl.classList.contains('on'), marks: flightMarks.length, ghosts: ghosts.length, tap: !!findPlaneAtStagePoint(planes.get('a0000a')?.anchorX, planes.get('a0000a')?.anchorY), clock: emptySkyShown }`);
  out.eye = {};
  await show({ aircraft: [heard, other, { ...other, hex: 'a0000b', flight: 'N7700', lat: 35.95, squawk: '7700' }], flights: [], list: null }); await run(`hideDetailPanel(); alertQueue.length = 0;`); await frame(); out.eye.before = await seenNow();
  await run(`followAircraft('a00001')`); await eye(); out.eye.follow = await seenNow();
  await run(`showDetailPanel(planes.get('a0000a'))`); await frame(); out.eye.tapped = await seenNow(); await run(`hideDetailPanel()`);
  await run(`goHome()`); await frame(); out.eye.ended = await seenNow();
  await run(`followAircraft('a00001')`); await frame(); out.eye.again = await seenNow();
  await eye(); await run(`goHome()`); await eye(); await run(`emptySinceAt = performance.now() - 60000`); await frame(); await sleep(1200); out.eye.weather = await seenNow(); if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/radar-eye.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); }
  await run(`lastTouchedAt = performance.now() - 601000`); await frame(); out.eye.back = await seenNow();
  await run(`followAircraft('a00001')`); await eye(); await run(`goHome()`); await eye(); await eye(); out.eye.kept = await run(`return [followOnly, localStorage.getItem(FOLLOW_ONLY_KEY), othersAway()]`);
  await run(`followOnly = false`); await eye(); await run(`followAircraft('a00001'); lastTouchedAt = performance.now() - 601000`); await frame(); out.eye.held = await seenNow(); await run(`lastTouchedAt = performance.now()`); await eye(); await run(`goHome()`); await frame();
  await radar({ around: [NET(), NET({ hex: 'a000fc', lat: 40.4 })], aircraft: [] }); await run(`planes.clear(); setViewAt(40, -90, 0.2); lastTouchedAt = performance.now()`); await nets(NET(), NET({ hex: 'a000fc', lat: 40.4 }));
  await run(`followAircraft('a000f9')`); await eye(); await settled(); await run(`followAskedAt = -1e9`); const n3 = await n(); await run(`await refreshViewFeed(); await refreshViewFeed();`); await frame();
  out.eye.net = { ...(await seenNow()), asked: (await n()) - n3, last: (await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/network/around')).pop()[1], hud: (await look()).hud };
  await run(`followHex = null; viewFeedNote = 'NETWORK BUSY'; aircraftAway = true`); await frame(); out.eye.quiet = await run(`return locEl.textContent`);
  await run(`aircraftAway = followOnly = false`); await frame(); out.eye.noted = await run(`return locEl.textContent`);
  await radar({ around: null }); await run(`ghostTracks.clear()`); await reset();

  // nothing overlaps, on the panel and on smaller ones, with the longest line
  // of turbulence in every row; `plain`: the card as tall as it is without
  out.boxes = {};
  const long = (f, i) => ({ ...f, dest: [f.lat, f.lon + 10], path: true, cover: 'whole', ahead: [S('turbulence', 'moderate', -60, 12900 - i, legs([f.lat, f.lon], [f.lat, f.lon + 9], 9), true)] });
  for (const s of [1080, 720, 480]) {
    await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await show({ flights: FAR }); const plain = await run(`return flightCardEl.offsetHeight`);
    await show({ flights: FAR.map(long) });
    await tap('go a00001'); await tap('all'); await run(`showToast('XXX'); setMapKeyOpen(true)`); await sleep(300); await frame(); await shoot('radar-key-' + s);
    const keyOpen = await run(`const b = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }; return { card: b(mapKeyCardEl), flights: b(flightCardEl), strip: roughKeyEl.hidden, squeezed: mapKeyCardSqueezed }`);
    await run(`setMapKeyOpen(false)`); await frame();
    out.boxes[s] = await run(`const b = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
      const cut = [...flightCardEl.querySelectorAll('.fc-words > *, .fc-foot button')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent);
      return { cut, card: b(flightCardEl), others: Object.fromEntries(['toast', 'gearBtn', 'zoomInBtn', 'zoomOutBtn', 'homeBtn', 'lockBtn', 'eyeBtn', 'rewindBtn', 'mapKeyBtn', 'netPill', 'count', 'loc', 'roughKey'].map(i => [i, b(document.getElementById(i))])),
        lines: [...flightCardEl.querySelectorAll('.fc-rough')].map(e => [e.textContent, parseFloat(getComputedStyle(e).fontSize), e.offsetHeight]),
        small: Math.min(...[...flightCardEl.querySelectorAll('button')].map(e => e.offsetHeight)) }`);
    Object.assign(out.boxes[s], { plain, keyOpen });
    await reset();
  }
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`);

  if (shots) {
    const snap = async (file) => { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(file, Buffer.from(r.result.data, 'base64')); };
    const T = (list) => list.map(([a, b], i) => [a, b, 30000, (list.length - i) * 60]);
    await run(`ghostTracks.clear(); alertSettings.networkCompare = false; refreshViewFeed(); document.documentElement.dataset.theme = 'daylight'; refreshCanvasColors();`);
    await show({ credit: 'Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0', forecast: 600, aircraft: [heard, { ...heard, hex: 'a0000a', flight: 'N12345', lat: 35.8, lon: -78.9, alt: 3000 }], flights: [
      F('a00001', 'XXX 101', 36.0, -78.6, { callsign: 'XXX101', how: 'antenna', gs: 300 }),
      F('a00002', 'XXX 2345', 38.2, -83.6, { callsign: 'XXX2345', gs: 440, track: 125, etaS: 3540, dest: [35.8776, -78.7875], path: true, cover: 'whole', ahead: [S('turbulence', 'moderate', 600, 1300, legs([37.82, -82.77], [37.36, -81.8], 6)), S('turbulence', 'severe', 1300, 1700, legs([37.36, -81.8], [37.1, -81.27], 4))], trail: T([[41.9, -87.9], [41.3, -87.2], [40.5, -86.3], [39.6, -85.3], [38.8, -84.4], [38.3, -83.7]]) }),
      F('a00003', 'XXX 77', 51.2, -35, { callsign: 'XXX77', state: 'estimated', how: 'estimated', etaS: 19000 })] });
    await tap('go a00002'); await sleep(1500); await frame(); await snap(shots + '/radar-follow.png');
    await tap('go a00002'); await sleep(600); await frame(); await snap(shots + '/radar-turbulence-details.png'); await run(`hideDetailPanel()`);
    await reset();
    await show({ list: [L('a1', 'XXX 101', 'airborne', { hex: 'a00001', from: 'ATL' }), L('a2', 'XXX 2345', 'airborne', { hex: 'a00002', from: 'ORD' }), L('a3', 'XXX 77', 'estimated', { hex: 'a00003', from: 'LHR', to: 'JFK' }), L('a4', 'XXX 900', 'waiting', { date: '2027-01-09', to: 'SFO' })], removed: 1 });
    await tap('go a00002'); await tap('list'); await sleep(500); await frame(); await snap(shots + '/radar-my-flights.png'); await run(`hideFlightList()`);
    await reset();
    await show({ list: null, removed: 0, aircraft: [heard], flights: [
      F('a00002', 'XXX 2345', 44.8, -61.5, { callsign: 'XXX2345', gs: 480, track: 60, etaS: 17400, dest: [51.47, -0.45], path: true, cover: 'none', ahead: [], trail: T([[40.6, -73.8], [41.6, -71.2], [42.7, -68], [43.8, -64.8], [44.6, -62.2]]) }),
      F('a00003', 'XXX 77', 53.5, -31, { callsign: 'XXX77', state: 'estimated', how: 'estimated', gs: 450, track: 260, etaS: 15000, dest: [40.64, -73.78], path: true, trail: [[52.9, -9, 34000, 5400], [53.5, -14, 34000, 5000], [53.8, -19, 34000, 4600]] })] });
    await tap('all'); await sleep(1500); await frame(); await snap(shots + '/radar-showall.png');
    await reset(); await show({ aircraft: [] , flights: FAR });
  }

  // opened again, the card is as it was left
  await open(base + '/?kiosk=1'); await show({ flights: FAR }); out.bar.reopened = await bar();

  // the public page: the same radar has five flights, and it never asks
  const pub = base.replace('localhost', 'radar.example.ts.net');
  await open(pub + '/'); await sleep(1200); await run(`await refreshWatchFlights();`); await frame();
  out.publicPage = { ...(await look()), public: await run(`return PUBLIC_PAGE`) };
  await open(base.replace('localhost', 'radar.example.test') + '/'); await run(`await refreshWatchFlights();`); await frame();
  out.lanPage = await look();
  out.askedBy = [...new Set((await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/api/watch-')).map(a => a[0]))];
} catch (e) { out.crash = String(e.stack || e); }
console.log(JSON.stringify(out));
process.exit(0);
"""


def near(a, b, tol):
    return a is not None and abs(a - b) <= tol


def judge(o):
    check(not o.get("crash"), "the whole page ran through every step" + (": " + o["crash"][:900] if o.get("crash") else ""))
    if o.get("crash"):
        return
    check(not o["errors"], "without an error in the page %s" % o["errors"][:3])
    check(o["askedAtStart"] and o["none"]["card"] is None and o["none"]["home"], "asked from the start; with no flight nothing shows")
    five = o["five"]
    check([r[0] for r in five["card"]] == ["XXX101", "XXX102", "XXX103"] and five["foot"] == ["Show all 5"], "three rows at most, then 'Show all 5'; a radar that sends no list has no way to one: %s" % five["foot"])
    li = o["list"]
    check(li["foot"] == ["My flights", "Show both"] and li["foot5"] == ["2 more", "Show all 5"], "'My flights', which says how many have no row: %s, %s" % (li["foot"], li["foot5"]))
    names = [x[0] for x in li["all"]["rows"]]
    check(li["all"]["open"] and names == ["XXX103", "XXX101", "XXX700", "XXX800", "XXX400", "<b>x</b>", "XXX500", "XXX600"], "the list: in the air, soonest landing first; to come; over: %s" % names)
    lines = {x[0]: x[1:] for x in li["all"]["rows"]}
    check(lines["XXX101"][:3] == ["From a phone", "ATL → RDU", "Lands in about 2 h 10 min (estimated)"] and re.fullmatch(r"34,000 ft, \d+ nm to go", lines["XXX101"][3]) and lines["XXX101"][-3:] == ["Follow on map", "Hide here", "Stays on the phone that added it"], "one in the air: %s" % lines["XXX101"])
    said = {k: v[1 if k == "<b>x</b>" else 2] for k, v in lines.items()}
    check(said["XXX400"] == "Sat, Jan 10" and said["XXX700"] == "Looking for it" and said["XXX800"] == "On the ground" and said["<b>x</b>"] == "On the ground, not at its destination"
          and re.match(r"Landed \d+:\d\d", said["XXX500"]) and re.fullmatch(r"Probably landed about \d+:\d\d.*\(estimated\)", said["XXX600"]), "how each of the others stands: %s" % said)
    check(all(("Follow on map" in v) == (k in ("XXX101", "XXX103")) and (v[-2:] == ["Hide here", "Stays on the phone that added it"] if v[0] == "From a phone" else v[-1] == "Remove") for k, v in lines.items()), "Follow for one in the air; a phone's own can only be hidden, the others removed: %s" % lines)
    check(li["all"]["end"] == ["Add a flight", "Add an aircraft", "Back to the map"] and li["followed"]["follow"] == "a00001" and li["followed"]["centred"] and not li["followed"]["open"], "Follow follows it and closes the list")
    check(li["on"]["on"] == 1 and any("Stop following" in x for x in li["on"]["rows"]), "the followed one is marked, and can be let go")
    check(li["sent"] == [["remove", '{"id":"%s"}' % ("a1" * 12), "application/json"]], "Remove tells the radar which, once: %s" % li["sent"])
    check(len(li["removed"]["rows"]) == 7 and li["removed"]["end"] == ["Show 1 hidden", "Add a flight", "Add an aircraft", "Back to the map"], "it is gone, and can be put back: %s" % li["removed"]["end"])
    check(len(li["refused"]["rows"]) == 7 and li["refused"]["note"] == "Couldn't remove it. Try again.", "when it can't be done it says so")
    check(li["gone"]["follow"] is None and len(li["gone"]["list"]["rows"]) == 6 and li["gone"]["list"]["note"] is None and "XXX101" not in str(li["gone"]["card"]), "the followed one removed: let go, and off the card")
    check(len(li["back"]["rows"]) == 8 and li["back"]["end"] == ["Add a flight", "Add an aircraft", "Back to the map"] and not li["closed"]["open"], "Show hidden brings all of them back")
    check(not (li["under"] or li["settings"] or li["beside"]), "an aircraft's details and the settings take its place; a tap beside it closes it")
    check(li["twiceOpen"] and li["twiceGone"] == 1 and not li["zoomed"], "a quick second tap does not close it, remove the next flight or zoom the map: %s" % [li["twiceOpen"], li["twiceGone"], li["zoomed"]])
    check(li["scrolled"][0] > 20 and li["scrolled"][1] > li["scrolled"][0] + 60 and li["scrolled"][2], "an answer while a finger scrolls does not stop it, and shows after: %s" % li["scrolled"])
    check(li["fromTop"], "it opens at its top, wherever it was left")
    check(li["scrolls"] and li["slid"]["open"] and li["slid"]["follow"] is None, "a finger that slides chooses nothing")
    for size, b in li["boxes"].items():
        n, (x0, y0, x1, y1) = int(size), b["box"]
        check(max(((x - n / 2) ** 2 + (y - n / 2) ** 2) ** 0.5 for x in (x0, x1) for y in (y0, y1)) < n / 2 and b["small"] >= 37 and not b["cut"] and b["rows"] > 0.3 * n,
              "%s px: the list is inside the round dial, its buttons big enough: %s" % (size, b))
    check(li["only"]["card"] == [] and li["only"]["foot"] == ["My flights"] and li["only"]["clock"] and min(li["only"]["apart"].values()) > 0, "none in the air: the way to the list alone, clear of the clock: %s" % li["only"]["apart"])
    check([x[0] for x in li["onlyOpen"]["rows"]] == ["XXX400"] and li["empty"]["rows"] == [] and li["empty"]["end"][0] == "Show 2 hidden", "and with all removed, the way back")
    check(li["nothing"]["card"] is None and not li["older"], "nothing at all: no card; an older radar: no list")
    add = o["add"]
    check(not add["olderRow"], "an older radar's service: nothing offers to add one")
    check(add["empty"]["open"] and add["empty"]["rows"] == [] and not add["settings"] and "Add a flight" in add["empty"]["end"], "with no flights, the settings lead to the list: %s" % add["empty"])
    check(add["keys"] == "caps" and add["cancelled"]["open"] and add["cancelled"]["title"] == "My flights and aircraft", "the keyboard comes up in capitals, and Cancel is back to the list")
    check(add["cancelTwice"] and add["idle"] == [False, False, False] and not add["alert"][1] and not add["alert"][0], "Cancel twice leaves the list; the keyboard goes with the list: %s" % [add[k] for k in ("cancelTwice", "idle", "alert")])
    check("doesn't look like a flight number" in add["bad"]["text"] and not add["bad"]["save"] and add["bad"]["picks"] == [], "what is no flight number says so")
    check("Looking up its route." in add["asking"]["text"] and not add["asking"]["save"] and add["known"]["save"] and add["asking"]["on"] == ["Today"] and len(add["asking"]["picks"]) == 8 and add["asking"]["picks"][:3] == ["Yesterday", "Today", "Tomorrow"], "then the day, today unless said: %s" % add["asking"])
    check("From Town (ATL) to RDU, from route records, which can be out of date." in add["known"]["text"] and "Example <b>Air" in add["known"]["text"] and not add["known"]["bold"], "and the route, as text")
    check(add["day"]["on"] == ["Tomorrow"], "another day")
    check(add["asked"][-1] == {"add": {"number": "XX123", "callsign": "XXX123", "date": add["dates"][1]}}, "sent as chosen: %s" % add["asked"][-1])
    check(any("Added here" in " ".join(r) and "XX 123" in " ".join(r) for r in add["saved"]["rows"]), "it is on the list, added here: %s" % add["saved"])
    check("Which airline?" in add["which"]["text"] and add["which"]["picks"] == ["Other Air", "Third Air"] and not add["which"]["save"], "two airlines: which")
    check("Which part of the flight?" in add["legs"]["text"] and not add["legs"]["save"] and "LHR → JFK" in add["legs"]["picks"] and add["leg"]["save"], "three stops: which part")
    check(add["last"] == {"add": {"number": "YY45", "callsign": "ZZZ45", "date": add["dates"][0], "leg": 1}}, "with the part: %s" % add["last"])
    for s, b in add["boxes"].items():
        check(b["corner"] <= int(s) / 2 + 1 and b["small"] >= 38 and not b["cut"], "the form fits the round glass at %s: %s" % (s, b))
    check("as many as can be added" in add["full"]["text"] and "Couldn't add it. Try again." in add["refused"]["text"] and add["refused"]["save"] and add["back"]["open"], "too many, or no answer: it says so, and can be tried again")
    check("needs health reports on" in add["off"]["text"] and "Turn on Health reports in Device setup" in add["off"]["text"] and not add["off"]["kbd"] and all(add["offFits"]), "health reports off: said at once, and how to turn them on: %s %s" % (add["off"], add["offFits"]))
    check(add["setup"] == [True, "device", True], "and the button goes there: %s" % add["setup"])
    check("isn't set up with a relay" in add["noRelay"]["text"] and not add["noRelay"]["setup"], "no relay at all: another reason, and no button")
    check("needs health reports on" in add["offLate"]["text"] and add["offLate"]["setup"], "turned off while someone types: said too")
    check("No route on record" in add["noRoute"]["text"] and "Couldn't" not in add["noRoute"]["text"] and not add["noRoute"]["save"], "no route: it says so, over an older word: %s" % add["noRoute"])
    check("Try again in a minute" in add["failed"]["text"] and not add["failed"]["save"] and "Which part" in add["again"]["text"] and "Tomorrow" in add["again"]["on"] and "Tomorrow" in add["retyped"]["on"], "asked again, with the day kept: %s, %s" % (add["again"]["on"], add["retyped"]["on"]))
    check(add["tags"] == [["FROM A PHONE", "FROM A PHONE"], ["MY FLIGHTS", "ADDED HERE"], ["ADDED HERE", "ADDED HERE"]], "whose each is: %s" % add["tags"])
    check([r[1] for r in five["card"]] == ["Lands in about 2 h 10 min (estimated)", "Position estimated", "On approach, about 10 min (estimated)"], "in the app's words: %s" % [r[1] for r in five["card"]])
    check(five["home"], "and the view stays home until someone touches it")
    check([r[0] for r in o["paged"]["card"]] == ["XXX101", "XXX102", "XXX104"] and o["paged"]["card"][2][2], "the followed one is always among them: %s" % o["paged"]["card"])
    check(len(o["one"]["card"]) == 1 and not o["one"]["foot"], "one flight: its row alone")
    bar = o["bar"]
    check(bar["plain"]["acts"] == ["list", "all", "eye", "fold"] and bar["plain"]["row"] == ["go", "go"] and bar["followed"]["row"] == ["go", "stop", "go"], "the list, all of them, the eye and the fold are on the line under the rows; a followed row has its cross alone: %s" % bar["followed"])
    check([bar[k]["away"] for k in ("followed", "away", "back")] == [False, True, False] and bar["away"]["eye"] == "Show other aircraft" and bar["back"]["eye"] == "Hide other aircraft", "the eye there hides the others and brings them back")
    check(bar["folded"]["folded"] and bar["folded"]["text"] == "2" and bar["five"]["text"] == "5" and bar["one"]["text"] == "1" and bar["folded"]["size"][0] < 130 and bar["folded"]["size"][1] >= 38, "folded, it is a badge with how many there are: %s" % bar["folded"])
    check(bar["none"]["acts"] == ["list"] and not bar["none"]["folded"] and bar["none"]["text"] == "My flights", "none in the air: the way to the list, as before")
    check(bar["reopened"]["folded"] and bar["reopened"]["kept"] == "1" and not bar["opened"]["folded"] and bar["opened"]["row"] and bar["opened"]["kept"] == "0", "the choice is kept, and a tap opens it")
    fr = o["fresh"]
    check((fr["old"]["alt"], fr["old"]["age"]) == (31750, 170) and "estimated" in fr["oldTag"] and not any("31" in str(w) for w in fr["oldTag"]), "a height from three minutes ago is not shown as the flight's: %s" % fr["oldTag"])
    check((fr["seen"]["lat"], fr["seen"]["alt"], fr["seen"]["how"], fr["seen"]["trail"]) == (40.5, 18300, "network", 3) and fr["seen"]["age"] <= 3 and "estimated" not in fr["tag"], "what the view has of it is used when newer: %s" % fr["seen"])
    check(all((fr[k]["lat"], fr[k]["alt"]) == (40.5, 18300) for k in ("kept", "hidden", "ground", "estimated")) and not fr["estimated"]["estimated"] and fr["estimated"]["state"] == "airborne", "and kept over the radar's older answers; one hidden or on the ground changes nothing")
    check((fr["newer"]["lat"], fr["newer"]["alt"]) == (40.2, 31750), "the radar's own, newer, is used again")
    check(len(fr["away"]["asked"]) == 1 and "half=25" in fr["away"]["asked"][0] and fr["away"]["now"]["lat"] == 40.9 and fr["forgotten"] == 0, "with the others away the followed one is still asked about, in a small circle: %s" % fr["away"])
    check(o["night"]["seen"] and not o["night"]["clock"] and o["clockBack"], "the card shows at night and with an empty sky, whose clock waits until no flight is left")
    for hexa, name in (("a00001", "Chicago"), ("a00002", "Los Angeles"), ("a00003", "London")):
        f = o["far"][hexa]
        check(f["off"] < 1 and f["reticle"] < 1 and near(f["nm"], 100, 0.1), "followed over %s: in the middle (%.3f nm off), 100 nm round" % (name, f["off"]))
        if f["map"] is not None:
            check(f["map"] < 1 and f["match"] < 1, "the map is there too, and lines up away from the middle (%.2f px)" % f["match"])
        else:
            print("skip the map's own projection (no WebGL here)")
    d = o["dateLine"]
    check(d["off"] < 1 and -180 <= d["lon"] <= 180 and d["gap"] < 1, "and across the 180th meridian: %s" % d)
    fo = o["followed"]
    check(fo["follow"] == "a00001" and fo["centred"] and "FOLLOWING XXX101" in fo["hud"] and not fo["returns"] and fo["card"][0][2], "a tap follows it, its row marked, with no return after 45 s")
    de = o["details"]
    a, b = o["still"]
    check(not a[4] and b[4] and all(abs(x - y) < 2 for x, y in zip(a[:4], b[:4])), "the details keep their place when the picture comes: %s" % o["still"])
    check(de["shown"] and "XXX101" in de["text"] and "ATL → RDU" in de["text"] and "34,000 ft" in de["text"] and "Flight data: Example" in de["text"] and de["card"] == "none", "a tap on the followed one: its details, with the credit")
    check(not de["photo"] and o["lookups"] == [], "and nothing is looked up for it: %s" % o["lookups"])
    st = o["stopped"]
    check(st["follow"] is None and near(st["lat"], fo["lat"], 0.01) and near(st["nm"], 100, 0.1) and st["returns"] and "BACK IN 45 S" in st["hud"], "the cross stops there, and the view comes home by itself: %s" % st["hud"])
    dr = o["dragged"]
    check(dr["follow"] == "a00001" and not dr["centred"] and dr["card"][0][2] and not near(dr["lon"], fo["lon"], 0.5), "a drag leaves it followed, off the middle")
    check(o["recentred"]["centred"] and near(o["recentred"]["lon"], fo["lon"], 0.01), "a tap on its row takes the view back")
    check(o["homed"]["home"] and o["homed"]["follow"] is None, "home ends it")
    check(near(o["zoomKept"]["nm"], 40, 0.1), "from a view of one's own it keeps the zoom")
    for name, f in o["fit"].items():
        r = f["room"]
        inside = all(r["x"] - 3 <= p["x"] <= r["x"] + r["w"] + 3 and r["y"] - 3 <= p["y"] <= r["y"] + r["h"] + 3 for p in f["at"])
        xs, ys = [p["x"] for p in f["at"]], [p["y"] for p in f["at"]]
        tight = max((max(xs) - min(xs)) / r["w"], (max(ys) - min(ys)) / r["h"])
        check(f["all"] and inside and (near(f["nm"], 10, 0.01) or tight > 0.97), "all in the clear part of the dial, no wider than needed: %s (%d nm)" % (name, f["nm"]))
        check(f["map"] is None or f["map"] < 1.5, "and on the map's own places: %s" % f["map"])
    check(o["fit"]["near"]["foot"] == ["Showing both"], "'Showing both'")
    check(o["tooFar"]["foot"] == ["Too far apart to show both"] and near(o["tooFar"]["nm"], 2000, 1) and o["tooFarBack"]["home"], "farther than the widest view: said, and a second tap goes back")
    al = o["all"]
    check(al["all"] and al["follow"] == "a00001" and not al["centred"] and not al["returns"] and al["foot"] == ["Showing all 3"], "'Show all 3' keeps the follow, off the middle, and stays")
    check(near(o["allStill"]["lon"], al["lon"], 1e-9) and o["allStill"]["all"], "a move too small to see leaves the view")
    check(o["allMoved"]["all"] and o["allMoved"]["nm"] > al["nm"], "farther apart, it widens")
    check(o["allBack"]["centred"] and near(o["allBack"]["nm"], 100, 0.1) and not o["allBack"]["all"], "a second tap: the view before, on the followed one")
    check(o["allToOne"]["follow"] == "a00005" and o["allToOne"]["centred"] and near(o["allToOne"]["nm"], 100, 0.1), "a row from there: that flight, at the zoom before")
    check(not o["allDragged"]["all"] and o["allDragged"]["foot"] == ["Show all 3"], "a drag ends it")
    check(not o["allZoomed"]["all"], "so does a zoom")
    ol = o["oneLeft"]
    check(ol["was"]["all"] and not ol["now"]["all"] and near(ol["now"]["nm"], ol["was"]["nm"], 0.01) and ol["now"]["returns"], "one left: over, the view stays and comes home by itself")
    check(o["heard"]["follow"] == "a00001" and near(o["heard"]["nm"], 20, 0.01) and o["heard"]["marks"] == 1, "one heard here is followed at the zoom there was")
    lo = o["lost"]
    check(lo["planes"] == 0 and lo["follow"] == "a00001" and lo["toast"] == "" and "FOLLOWING XXX101" in lo["hud"], "out of the antenna's reach it is still followed, and never 'Lost'")
    check(o["gone"]["follow"] is None and o["gone"]["toast"] == "No longer following XXX101" and o["gone"]["returns"] and o["gone"]["card"] is None, "gone from the list: said, and the view comes home by itself")
    check(len(o["tags"]) == 5 and not any(o["tags"]), "aircraft to the north keep their tags off the card: %s" % o["tags"])
    check(o["plain"]["follow"] == "a00001" and near(o["plain"]["nm"], 20 / 3, 0.01) and o["plainDragged"]["follow"] is None, "any other aircraft: closer in, and a drag lets it go, as before")
    check(o["plainLost"]["toast"] == "Lost XXX101" and o["plainLost"]["follow"] is None, "and losing it says so, as before")
    wt = o["watch"]
    check([b["text"] for b in wt["offered"]] == ["Alert me when it's nearThis aircraft, on any flight, until you remove it", "Every C172Alert me when one is near, until you remove it"] and wt["pressed"]["text"] == "Stop alerts for this aircraftOn, within 10 nm" and wt["pressed"]["on"] == "true", "an aircraft's details offer it, and its type: %s" % wt["offered"])
    check(wt["added"]["stored"] == [["N12345", 10, True]] and wt["added"]["eyed"] == [["a000b1", "aircraft"]] and wt["added"]["said"] == [], "kept, marked, and not told while far off: %s" % wt["added"])
    check(wt["near"]["said"][0] == "wake flight:eye" and wt["near"]["said"][1].startswith("A saved aircraft, ") and "N12345 IS NEAR" in wt["near"]["tag"], "near, it is told: %s" % wt["near"])
    check(wt["again"]["said"] == [] == wt["reload"]["said"] and wt["reload"]["eyed"] and wt["visit"]["said"], "once a visit, a reload or not, and again an hour on: %s" % [wt["again"], wt["reload"], wt["visit"]])
    check(wt["clock"]["said"] == [], "the radar's clock put right in the middle of a visit is no new visit")
    check(wt["past"]["nm"] == 5 and wt["past"]["said"], "a longer distance passed on the way to a shorter one uses nothing up: %s" % wt["past"])
    check(wt["far"][:4] == [0, 1, 2, 2] and wt["far"][4][1][1] is False and wt["far"][4][0][1] is True, "a notable one is told once inside its group's distance, a government one without a word: %s" % wt["far"])
    check(sorted(x for x in wt["type"]["eyed"] if x[0] != "a000b1") == [["a000b2", "type"], ["a000b4", "aircraft"], ["a000b6", "type"]], "a type marks each, but never a private person's, a hidden one or a government's: %s" % wt["type"]["eyed"])
    check("A388 IS NEAR" in wt["type"]["tag"] and wt["queued"] == [["N12348 IS NEAR", False]], "one of a type is told, not the next; a government tail is told without a word: %s, %s" % (wt["type"], wt["queued"]))
    check(wt["private"][:2] == ["", ""] and "every" not in wt["private"][2].lower() and "every A388" in wt["private"][3], "nothing is offered for a private or hidden one: %s" % wt["private"])
    check(len(wt["rows"]) == 5 and "Every A388 | Added here | 2 heard, the nearest 8 nm away" in wt["rows"][1] and "Not heard now" in wt["rows"][2] and "Not heard now" in wt["rows"][3] and "8 nm away" in wt["rows"][4], "the list says how each stands, and no more of one that can't be: %s" % wt["rows"])
    check(wt["reach"] == 20 and wt["left"] == ["A388", "N12347", "N12349", "N12348"], "the distance changes with a tap, and Remove removes: %s" % [wt["reach"], wt["left"]])
    ty = wt["typed"]
    check("One aircraft" in wt["form"] and "type code" in ty[0]["note"] and "already" in ty[1]["note"] and "N-12345" in ty[2]["names"] and ty[2]["note"] is None, "typed: checked, not twice, and added: %s" % ty)
    check(wt["rank"] == ["WITHIN 2 MILES"], "within 2 miles takes the place of near while it waits: %s" % wt["rank"])
    check(wt["one"]["queue"] == 0 and "2 MILES" in wt["one"]["tag"] and wt["off"]["said"] == [] and wt["off"]["eyed"], "one alert for one aircraft; switched off, the mark alone: %s, %s" % (wt["one"], wt["off"]))
    check(wt["away"] == ["a000b2"], "with the others hidden the aircraft stays, its type doesn't: %s" % wt["away"])
    check(wt["groups"] == [[True, 50, False], [False, 50, False], [False, 50, True]] and wt["saved"]["giants"] == {"on": False, "nm": 50}, "each notable group has its switch and distance: %s" % wt["groups"])
    sv = o["saved"]
    both = [["N12345", 20, False], ["A388", 10, False]]
    check(sv["older"] == [both, ["N12345", "A388"], 0], "with an older service all stays this page's: %s" % sv["older"])
    check(sv["refused"] == [both, ["N12345", "A388"]], "refused, nothing is dropped here: %s" % sv["refused"])
    check(sv["moved"][0] == [["N12345", 20, True], ["A388", 10, True]] and sv["moved"][1] == [] and sv["moved"][2][-2:] == [{"hex": "a000b1", "reg": "N12345", "nm": 20}, {"type": "A388", "nm": 10}], "moved, and then kept there alone: %s" % sv["moved"])
    check(sv["once"] == len(sv["moved"][2]) and sv["visits"], "once, with when each was near kept here: %s" % sv["once"])
    check(sv["reloadedAlone"] == [] and sv["reloaded"] == sv["moved"][0] and sv["sameVisit"] == [], "after a reload they come from the service, and the visit goes on: %s" % [sv["reloaded"], sv["sameVisit"]])
    check(["N12346", 10, False] in sv["down"][0] and len(sv["down"][0]) == 3 and sv["down"][1] == ["N12346"], "the service away: what there was stays, and a new one waits here: %s" % sv["down"])
    check(["N12346", 10, True] in sv["up"][0] and sv["up"][1] == [], "and goes over once it is back: %s" % sv["up"])
    check(["N12347", 10, False] in sv["full"][0] and sv["full"][1] == ["N12347"], "full there: it stays here: %s" % sv["full"])
    check(sv["phones"][0] == "aircraft" and len(sv["phones"][1]) == 1 and sv["phones"][1][0].startswith("A saved aircraft, ") and "N12340 IS NEAR" in sv["phones"][2], "a phone's is marked and announced: %s" % sv["phones"])
    listed = {r[0].split(" | ")[0]: r for r in sv["rows"]}
    check("From a phone" in listed["N12340"][0] and "Alerts within 25 nm" in listed["N12340"][0] and listed["N12340"][1] == "Hide N12340 here. Stays on the phone that added it" and "Added here |" in listed["N12345"][0]
          and listed["N12345"][1] == "Remove N12345 from this radar and every phone" and "Added here and on a phone" in listed["N12341"][0] and "Every A388" in listed, "each row says where it was added: %s" % sv["rows"])
    check(sv["reach"] == ["N12345", 20, True], "the distance goes to the service: %s" % sv["reach"])
    check("N12340" not in [e[0] for e in sv["removed"][0]] and json.loads(sv["removed"][1]) == {"id": "1".zfill(24)} and sv["removed"][2] is None, "Remove goes by the service: %s" % sv["removed"])
    check(sv["private"] == [None, [], "", ""], "a private one is not marked, said or offered: %s" % sv["private"])
    check(sv["bothHeld"] == [[["N12340", 20, True]], ["N12340"]] and sv["bothLeft"][1] == ["N12340"], "one that a phone shows too stays this page's until the radar has it: %s, %s" % (sv["bothHeld"], sv["bothLeft"]))
    check(sv["both"][0] == {"hex": "a000b2", "reg": "N12340", "nm": 20} and sv["both"][1:] == [[["N12340", 20, True]], []], "it is handed over all the same, and then is the radar's: %s" % sv["both"])
    check(sv["back"] == [[["N12345", 10, False]], ["N12345"]], "an older service again: what was added here is kept, a phone's goes: %s" % sv["back"])
    check(sv["backAgain"] == [[], [], 0], "the newer one back without it: not added again: %s" % sv["backAgain"])
    check(sv["away"] == [[["N12345", 10, True]], []] and sv["awayAfter"] == [[], [], 0], "the service away: nothing is copied here, and what a phone removed meanwhile doesn't come back: %s, %s" % (sv["away"], sv["awayAfter"]))
    check(sv["notRemoved"] == [[["N12345", 10, True]], "Couldn't remove it. Try again."], "one that couldn't be removed stays in the list: %s" % sv["notRemoved"])
    check("a000b1" in sv["stored"] and "a000b2" not in sv["stored"] and "N12340" not in sv["stored"] and "a000b1" not in sv["pruned"] and "a000b2" not in sv["pruned"], "when a phone's was near is not kept on storage, nor one's no longer saved here: %s, %s" % (sv["stored"], sv["pruned"]))
    check(any("N12345" in x or x.startswith("A saved aircraft") for x in sv["reloadNear"]), "one known before the page was loaded again is announced: %s" % sv["reloadNear"])
    check(sv["tail"] == [{"reg": "A0B0C0", "nm": 10}, ["A0B0C0", True, True, False]], "a tail number that could be an address goes as typed: %s" % sv["tail"])
    wd = sv["words"]
    check("The radar alerts you when it's near. Saved here and on paired phones." in wd["all"] and "Saved on this radar." in wd["oldApp"][0] and wd["oldApp"][1] is True, "an app from before the aircraft gets flights alone, and the form says no more: %s" % wd)
    check("Stopping removes it from paired phones too" in wd["on"] and wd["toasts"] == ["The radar will alert you when it's near", "Removed here and from paired phones", "Marked on the map. These alerts are off in Settings"]
          and "alerts you" not in wd["off"] and "These alerts are off in Settings." in wd["off"], "what a tap comes to is said as it is: %s" % wd)
    check([a[:2] for a in sv["acts"]] == [["Follow on map", "Just for now, on this screen"], ["Track this flight", "Saved here and on paired phones"],
          ["Alert me when it's near", "This aircraft, on any flight, until you remove it"], ["Every A20N", "Alert me when one is near, until you remove it"]] and all(a[2] >= 44 and a[3] for a in sv["acts"]) and sv["actsClear"], "each button says what it does: %s" % sv["acts"])
    check([a[0] for a in sv["actsOn"]] == ["Stop following", "Track this flight", "Stop alerts for this aircraft", "Every A20N"] and sv["actsOn"][2][1] == "On, within 10 nm. Stopping removes it from paired phones too" and all(a[2] >= 44 and a[3] for a in sv["actsOn"]), "and when on, how to stop: %s" % sv["actsOn"])
    check(sv["alone"][:2] == ["Track this flight", "Saved on this radar"], "with no phone that takes them the line says so: %s" % sv["alone"])
    check(sv["track"] == {"XXX123": True, "N12345": False, "UPS123": False, "QQZ123": False, "norelay": False, "there": True, "flown": True, "later": True, "down": ""}, "only an airline's flight that can be added and is not there: %s" % sv["track"])
    check(sv["form"] == [None, False, True], "with health reports off the form says so: %s" % sv["form"])
    tap, after = sv["oneTap"]
    seen = tap["add"].pop("seen")
    check(tap == {"add": {"number": "XXX123", "callsign": "XXX123"}} and seen["hex"] == "a00001" and abs(seen["lat"]) <= 90 and after == [True, False, None], "one tap adds it, with where it is now: %s, %s" % (sv["oneTap"], seen))
    check(sv["dimmed"] is True, "a tap on the dimmed button leaves the details open")
    check(all(d < 0.5 for d in sv["bent"]), "a landing flight's last fix is carried on to its airport and no further: %s nm past it" % sv["bent"])
    check(json.loads(sv["stop"].pop("moved")) == {"id": "cf" * 12}, "a row whose id changed since is the one that goes")
    st = sv["stop"]
    check(st["here"] == ["Stop tracking", "Removes it here and from paired phones"] and st["phone"] == ["Hide here", "Stays on the phone that added it"], "on the list and not found yet: it says so, and how to stop: %s" % st)
    check(json.loads(st["asked"]) == {"id": "cd" * 12} and st["left"] == 0, "and a tap does: %s" % st)
    check(sv["addedHere"] is None and "ADDED FROM A PHONE" in (sv["added"] or "") and "ATL → RDU" in sv["added"] and sv["addedOnce"] is None and sv["addedOff"] is None, "a flight a phone adds is told once: %s" % [sv["addedHere"], sv["added"], sv["addedOnce"], sv["addedOff"]])
    app = "".join((ROOT / "ios/StratoScan" / n).read_text() for n in ("Views/AircraftDetailView.swift", "Views/WatchesView.swift", "Models/WatchTracker.swift"))
    check(all('"%s"' % w in app for w in ("Follow on map", "Just for now, on this screen", "Stop following", "Track this flight", "Alert me when it's near", "This aircraft, on any flight, until you remove it", "Stop alerts for this aircraft")), "in the app's words")
    ey = o["eye"]
    check(len(ey["before"]["tags"]) == 3 and ey["before"]["title"] == "Hide aircraft" and ey["before"]["tap"], "(three on the dial)")
    check(ey["follow"]["tags"] == ["N7700", "XXX101"] and ey["follow"]["count"] == "OTHERS HIDDEN" and ey["follow"]["on"] and not ey["follow"]["tap"], "the eye leaves the followed one and an emergency: %s" % ey["follow"])
    check(len(ey["tapped"]["tags"]) == 3 and ey["ended"]["tags"] == ey["before"]["tags"] and not ey["ended"]["on"], "one whose details are open shows; the end of the follow brings them back")
    check(ey["again"]["on"] and ey["again"]["count"] == "OTHERS HIDDEN", "the next follow remembers it")
    check(ey["weather"]["tags"] == ["N7700"] and ey["weather"]["count"] == "AIRCRAFT HIDDEN" and ey["weather"]["clock"] is False, "with nothing followed all go, and no clock covers the weather: %s" % ey["weather"])
    check(ey["back"]["tags"] == ey["before"]["tags"], "ten minutes on they are back by themselves")
    check(ey["kept"] == [True, "1", False], "a look at the weather leaves the choice for the next follow: %s" % ey["kept"])
    check(ey["held"]["count"] == "OTHERS HIDDEN", "nor do they come back in the middle of a follow")
    check("NETWORK" not in ey["quiet"] and "NETWORK BUSY" in ey["noted"], "no old word of the network while hidden: %s" % [ey["quiet"], ey["noted"]])
    check(ey["net"]["ghosts"] == 0 and ey["net"]["marks"] == 1 and ey["net"]["asked"] == 1 and "half=25" in ey["net"]["last"] and "TOUCH" not in ey["net"]["hud"], "hidden, the others are not asked about: %s" % ey["net"])
    nw = o["news"]
    check(nw["none"]["said"] == [] and not nw["none"]["alert"], "nothing new, nothing said")
    check(nw["off"]["said"] == ["wake flight", "sound took_off", "Delta Air Lines 1 0 1 has taken off."] and nw["off"]["alert"] and "TOOK OFF" in nw["off"]["text"] and "XXX 101" in nw["off"]["text"] and nw["off"]["follow"],
          "a takeoff wakes the screen, sounds, is said and shows the flight: %s" % nw["off"])
    check(nw["once"]["said"] == [], "once, under another name or row too")
    check("TOOK OFF" in nw["waited"]["text"], "a takeoff waiting its turn is not replaced by being in range: %s" % nw["waited"])
    check(nw["approach"]["said"][1:] == ["sound approach", "Delta Air Lines 1 0 1 is on approach. It lands in about 9 minutes."] and "ON APPROACH" in nw["approach"]["text"], "on approach, with when: %s" % nw["approach"])
    check("LANDED" in nw["landed"]["text"][1] and "Landed at RDU" in nw["landed"]["text"] and nw["landed"]["waiting"] == 1 and nw["landed"]["said"][-1] == "wake flight" and not nw["landed"]["follow"], "landed takes its place, and another flight's waits: %s" % nw["landed"])
    check("PROBABLY LANDED" in " ".join(nw["guess"]["text"]) and "<b>x</b>" in nw["guess"]["text"] and "has probably landed." in nw["guess"]["said"][-1], "a guess says so: %s" % nw["guess"])
    check(nw["switched"]["said"] == [] == nw["later"]["said"] and nw["kept"] and all(k.split("|")[0] in ("b1" * 12, "b2" * 12) for k in nw["kept"]), "switched off it says nothing, nor when it is switched on again")
    nt = o["net"]
    check(nt["hidden"]["follow"] is None and "asked not to be tracked" in nt["hidden"]["text"] and nt["hiddenFollow"] is None, "a hidden aircraft can't be followed, and the details say why")
    check(nt["unknown"]["follow"] is None and "asked not to be tracked" not in nt["unknown"]["text"], "nor one nobody has cleared, which is said to be nothing else")
    fo, mv = nt["followed"], nt["moved"]
    check(nt["offered"]["follow"].startswith("Follow on map") and fo["follow"] == "a000f9" and fo["returns"] is False and "FOLLOWING XXX909" in fo["hud"]
          and abs(fo["lat"] - 40) < 0.05 and abs(fo["lon"] + 90) < 0.1, "one only the network sees is followed from its details: %s" % fo)
    check(fo["marks"] == [["a000f9", False]] and "a000f9" not in fo["ghosts"] and fo["card"] is None, "drawn once, with the rings, and no row of its own")
    check(abs(mv["lat"] - 40.2) < 0.05 and abs(mv["lon"] + 89) < 0.1 and nt["trail"] == 2, "the view goes on with it, and its trail grows: %s" % mv)
    check(nt["panel"]["follow"].startswith("Stop following"), "its details end the follow")
    check(nt["resting"]["asked"] == 1 and "half=25" in nt["resting"]["half"], "with nobody there it alone is asked about, once a minute: %s" % nt["resting"])
    check("LOOKING FOR XXX909" in nt["missing"]["hud"] and nt["missing"]["guess"] and 40 < nt["missing"]["wide"] <= 100 and nt["missing"]["follow"] == "a000f9",
          "missing, it is looked for where it should be: %s" % nt["missing"])
    check("FOLLOWING XXX909" in nt["found"]["hud"] and abs(nt["found"]["lat"] - 40.3) < 0.05, "and found again")
    check(nt["gaveUp"]["follow"] is None and nt["gaveUp"]["toast"] == "Lost XXX909", "after half an hour it is let go, and says so")
    check(nt["handed"] == ["", "a00001", "a00001"] and "FOLLOWING XXX101" in nt["handedOn"]["hud"] and abs(nt["handedOn"]["lat"] - 36.1) < 0.05, "one the antenna loses is followed on by the network: %s" % [nt["handed"], nt["handedOn"]])
    check(nt["back"] == ["a00001", True, False, False] and nt["heardDrag"] is None, "and by the antenna again when it is heard, drawn once")
    check(nt["clock"] is False, "the clock for an empty sky does not cover it")
    ad = nt["aside"]
    check(ad["all"] and ad["follow"] == "a000f9" and "lat=40.2" in ad["asked"] and "half=25" in ad["asked"] and abs(ad["at"] - 40.25) < 0.01,
          "with all the flights shown it is still asked about, round itself: %s" % ad)
    check(nt["lostHidden"] == ["Lost XXX101", None, None] and nt["lostOff"] == ["Lost XXX101", None, None] and nt["reportsOff"]["follow"] is None,
          "hidden, with the network off or with health reports off, it is lost as before: %s" % [nt["lostHidden"], nt["lostOff"], nt["reportsOff"]["follow"]])
    check(nt["dragged"] is None, "a drag lets it go")
    lu = o["lostUnseen"]
    check(lu["was"]["all"] and lu["now"]["all"] and lu["now"]["follow"] is None and lu["now"]["toast"] == "Lost XXX101"
          and near(lu["now"]["lon"], lu["was"]["lon"], 1e-9), "losing one off the middle says so and leaves the view of all the flights alone: %s" % lu["now"]["hud"])
    check(o["tagOff"] == [True, False, "a00001"], "a followed aircraft dragged off the dial takes its tag with it: %s" % o["tagOff"])
    check(not o["tagTap"], "a tag no longer shown takes no tap")
    check(0.3 < o["dashes"] < 0.85, "a short estimated path on a wide view is dashed, not solid (%.2f painted)" % o["dashes"])
    off = o["aheadOff"]
    check(off["at"] and off["end"] and off["turn"] < 1, "found off its line, the path goes on from there with no corner: %s" % off)
    check(o["fresh"]["order"] == {"n": 3, "sorted": True}, "what the view had stays in the trail, in its place, when the radar has a newer fix: %s" % o["fresh"]["order"])
    ah = o["ahead"]
    check(all(a["start"] and a["end"] and not a["back"] and a["n"] >= 2 for a in ah) and near(ah[0]["moved"], 8, 0.6), "the path starts at the aircraft and never runs back behind it: %s" % ah)
    check(o["alertPanel"] == [0, 1], "an alert's panel is as it was; the same aircraft tapped has its turbulence: %s" % o["alertPanel"])
    check(o["lastHeard"] == {"lost": "2 h ago", "silent": "10 min ago", "fresh": "1 min ago", "unknown": "\u2014", "old": "5 min ago"},
          "last heard is when it was heard, never when its place was worked out: %s" % o["lastHeard"])
    check(o["panelGone"], "a flight off the list takes its details off the screen")
    ud = o["underDetails"]
    check(near(ud["was"]["nm"], ud["now"]["nm"], 1e-9) and near(ud["was"]["lat"], ud["now"]["lat"], 1e-9), "the view of them all stays put under open details (%d, %d nm)" % (ud["was"]["nm"], ud["now"]["nm"]))
    check(o["slidOff"] is None and o["touched"] == "a00001", "a finger that slides off a row chooses nothing; a row written again under it still does: %s, %s" % (o["slidOff"], o["touched"]))
    check(o["noHome"] == [None, True], "with no position for the radar yet, a row opens the details: %s" % o["noHome"])
    c = o["carried"]
    check(near(c[0], 8, 0.6) and near(c[1], 0, 0.6), "a fix is moved on from when it was heard, an estimate from now: %s nm" % [round(x, 1) for x in c])
    check(o["away"]["card"] and o["awayLong"]["card"] is None and o["newer"]["card"] is None, "a radar that stops answering: kept a minute, then none; a newer answer is not guessed at")
    check([r[0] for r in o["checked"]["card"]] == ["<b>x</b>"], "names are text, and entries that make no sense or come twice are left out: %s" % o["checked"]["card"])
    mk = o["marks"]
    kinds = ["airliner_narrow", "airliner_wide", "business_jet", "single_piston", "turboprop", "helicopter", "military_jet", "airliner_narrow", "unknown"]
    check(mk["heard"] == kinds and mk["net"] == kinds and {a + "|" + k for a in "bn" for k in kinds} <= set(mk["sprites"]),
          "each kind has its own mark, heard here or not; an airline's flight of no known type is an airliner: %s" % mk)
    check(mk["labels"][2] == "NetJets" and mk["labels"][4] == "Other operator" and mk["labels"][8] == "Private Aircraft",
          "a company's callsign that is not a known airline's is another operator, a tail number private: %s" % mk["labels"])
    ar = o["arrows"]
    check(ar["drawn"] == ["a000c1", "a000c2", "a000c3"] and {"dot", "unknown"} <= set(ar["kinds"]) and all(60 < a < 220 for a in ar["middle"]) and "Half filled, dashed trail" in ar["key"],
          "the network's aircraft are half-filled arrows, a dot with no direction: %s" % [ar["drawn"], ar["kinds"], ar["middle"]])
    check(o["ghosts"] == ["a000f1"], "a flight is not drawn again as the network's")
    check(o["idle"]["asked"] == 0 and "TOUCH FOR OTHERS" in o["idle"]["hud"], "five minutes with no touch while following: the network is not asked, and the screen says so")
    check(o["idleOver"]["asked"] >= 1 and "TOUCH FOR OTHERS" not in o["idleOver"]["hud"], "a touch starts it again")
    check(o["idlePlain"] >= 1, "a view nobody is following in asks as before")
    c = o["count"]
    check(c["home"][0] == "2 AIRCRAFT WITHIN 20 NM \u00b7 1 ON 978 \u00b7 1 NOT HEARD", "the count, home: two heard, a phone's flight not heard told apart, the far one not counted: %s" % c["home"][0])
    check(c["homeNetwork"][0] == "2 AIRCRAFT WITHIN 20 NM \u00b7 1 ON 978 \u00b7 2 NOT HEARD", "with the network's: that flight still once: %s" % c["homeNetwork"][0])
    check(c["zoomedIn"][0] == c["homeNetwork"][0], "zoomed in: the ring's, whose tags still show: %s" % c["zoomedIn"][0])
    check(c["followHeard"][0].startswith("2 AIRCRAFT") and not c["followHeard"][1], "following one heard here: %s" % c["followHeard"][0])
    check(c["followFar"] == ["1 AIRCRAFT", False], "following one far off: it alone, never '0', and no 'no local data': %s" % c["followFar"])
    check(c["followFarNetwork"][0] == "2 AIRCRAFT", "with one of the network's beside it, and none off the dial: %s" % c["followFarNetwork"][0])
    check(c["draggedOff"] == ["0 AIRCRAFT", True], "dragged off the dial: none, and no local data there: %s" % c["draggedOff"])
    check(c["all"] == ["4 AIRCRAFT \u00b7 1 ON 978", False], "all of them: every one on the dial, once: %s" % c["all"])
    check(c["noneHeard"][0] == "0 AIRCRAFT WITHIN 20 NM" and c["allFar"] == ["2 AIRCRAFT", False], "a pair over the ocean: %s, then %s" % (c["noneHeard"][0], c["allFar"]))
    check(c["beyondRing"][0] == "2 AIRCRAFT" and c["deaf"][0] == "0 AIRCRAFT WITHIN 20 NM \u00b7 1 NOT HEARD" and "NETWORK TO 60NM" in c["reach"], "past the ring the count is one number, as in the app, each once; home with none heard it still says so; how far the network's go is said: %s, %s, %s" % (c["beyondRing"][0], c["deaf"][0], c["reach"]))
    r = o["rough"]
    check(r["older"]["row"] == [None] and r["older"]["details"] == [] and r["older"]["key"] and "Turbulence" not in (r["older"]["credit"] or ""), "an older radar, that sends no forecast: nothing of turbulence")
    check(r["older"]["callsign"] == 1, "'XXX 101' is not followed by its callsign XXX101")
    check(r["row"] == ["Severe turbulence forecast in about 25 min."], "in its row, the next moderate or severe one: %s" % r["row"])
    d = r["details"]
    check(d[:-1] == ["Turbulence ahead", "Severe turbulence forecast in about 25 min.", "Thunderstorms forecast in about 40 min.", "Light turbulence reported in places.", "Part of the way has no forecast here."]
          and re.fullmatch(r"NOAA forecasts and pilots' reports, \d+:\d\d\s?[AP]?M?\. An estimate, not for flying\.", d[-1]), "the details say all of it, with its source: %s" % d)
    check(not r["key"][0] and r["key"][1].startswith("TURBULENCE AHEAD") and [t for t in r["key"][2] if "urbulence" in t] == rows, "the colors are named while a band is on the dial, in the key too")
    check(r["credit"] is None or "Turbulence: NOAA" in r["credit"], "and credited: %s" % r["credit"])
    near_rgb = lambda got, want: got[3] == 255 and all(abs(a - int(want[1 + 2 * i:3 + 2 * i], 16)) < 40 for i, a in enumerate(got[:3]))
    k = r["colors"]
    check(near_rgb(k["light"], colors[0]) and near_rgb(k["severe"], colors[2]) and near_rgb(k["storms"], colors[1]), "the bands, in the app's colors: %s" % k)
    check(near_rgb(k["both"], colors[2]) and near_rgb(k["edge"], "#ffffff" if k["edge"][0] > 128 else "#000000") and not any(near_rgb(k["before"], x) for x in colors), "the worst on top, an edge round them, none between them")
    check(r["keyOpen"][0] and r["keyOpen"][1] == [7, 10, 14] or r["keyOpen"][2], "the open key has them instead: %s" % r["keyOpen"])
    check(r["night"], "at night, when the key is away, the colors are still named")
    check(r["offDial"] == [True, False], "no band on the dial, no key of them: %s" % r["offDial"])
    w = r["words"]
    check(w["whole"] == ["No moderate or severe turbulence forecast on the way, at its likely height."] and w["part"][0].startswith("None forecast over") and w["none"] == ["The turbulence forecast covers only the mainland US."]
          and w["unread"] == ["Some of the forecast could not be read."] and w["nothing"] == [] and w["odd"] == [], "what is not known is said; nothing worked out, or an answer that makes no sense, says nothing: %s" % w["odd"])
    check(w["here"] == ["Moderate turbulence reported here, for about 1 h 30 min."] and w["past"] == w["whole"], "in it now: for how long; flown through: gone")
    check(len(w["many"]) == 7 and w["many"][5] == "Severe turbulence forecast in about 1 h 10 min." and w["many"][6] == "More on the way: see the map.", "five of many, and the worst always: %s" % w["many"][5:])
    check(not near_rgb(r["flown"][0], colors[2]) and near_rgb(r["flown"][1], colors[2]), "the part flown through is not drawn: %s" % r["flown"])
    check(len(r["heard"]) == 3 and "mainland US" in r["heard"][1] and "reports." in r["heard"][2], "one heard here has them in its details; with no time for the forecast none is made up: %s" % r["heard"])
    check(r["over"], "with the flights gone, so is the key of colors")
    for size, b in o["boxes"].items():
        x0, y0, x1, y1 = b["card"]
        hit = [k for k, (a, t, r, d) in b["others"].items() if r > a and x0 < r and x1 > a and y0 < d and y1 > t]
        check(not hit, "%s px: the card covers no control or words %s" % (size, hit))
        check(not b["cut"], "%s px: and none of its own are cut %s" % (size, b["cut"]))
        n = int(size)
        s0, s1, s2, s3 = b["others"]["roughKey"]
        over = [k for k, (a, t, r_, d_) in b["others"].items() if k != "roughKey" and r_ > a and s0 < r_ and s2 > a and s1 < d_ and s3 > t]
        check(s2 > s0 and not over and max(((x - n / 2) ** 2 + (y - n / 2) ** 2) ** 0.5 for x in (s0, s2) for y in (s1, s3)) < n / 2 and s1 > n / 2, "%s px: the bands' key is below the middle, inside the rim, over nothing %s" % (size, over))
        check(all(t == "Moderate turbulence reported here, for about 3 h 35 min." for t, _, _ in b["lines"]) and min(f for _, f, _ in b["lines"]) >= 0.7 * max(9, 15 * n / 1080) and max(h for _, _, h in b["lines"]) < 20,
              "%s px: the longest line whole, on one line (%s px letters)" % (size, sorted({round(f, 1) for _, f, _ in b["lines"]})))
        check(y1 - y0 - b["plain"] <= 0.04 * n, "%s px: and the card about its size, %d for %d" % (size, y1 - y0, b["plain"]))
        ko = b["keyOpen"]
        check(ko["strip"] != ko["squeezed"] and (ko["squeezed"] or ko["card"][1] >= ko["flights"][3]), "%s px: the open key stays under the flights' card %s" % (size, ko))
        worst = max(((x - n / 2) ** 2 + (y - n / 2) ** 2) ** 0.5 for x in (x0, x1) for y in (y0, y1))
        check(worst < n / 2 and b["small"] >= 37, "%s px: inside the round dial, its buttons big enough (%d px)" % (size, b["small"]))
    pu = o["publicPage"]
    check(pu["public"] and pu["card"] is None and o["lanPage"]["card"] is None, "the public page and a browser at home show none of it")
    check(o["askedBy"] == ["localhost"], "and never ask: %s" % o["askedBy"])


if not chrome or not node:
    print("skip the running page (needs Chrome and node)")
else:
    shots = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else ""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Radar)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    profile = tempfile.mkdtemp()
    browser = subprocess.Popen([chrome, "--headless=new", "--remote-debugging-port=0", "--user-data-dir=" + profile, "--no-first-run",
                                "--disable-background-networking", "--disable-component-update", "--disable-sync", "--mute-audio", "--no-proxy-server",
                                "--enable-unsafe-swiftshader", "--window-size=1080,1080",
                                "--host-resolver-rules=MAP radar.example.ts.net 127.0.0.1, MAP radar.example.test 127.0.0.1, MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
                                "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = pathlib.Path(profile) / "DevToolsActivePort"
        for _ in range(150):
            if port_file.exists() and port_file.read_text().strip():
                break
            time.sleep(0.1)
        port = port_file.read_text().split()[0]
        r = subprocess.run([node, "--input-type=module", "-e", DRIVER, "http://localhost:%d" % server.server_port, port, shots],
                           capture_output=True, text=True, timeout=300)
        try:
            result = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            result = {"crash": (r.stdout[-500:] + r.stderr[-1500:]) or "no answer"}
        judge(result)
    finally:
        browser.terminate()
        browser.wait(20)
        server.shutdown()
        shutil.rmtree(profile, ignore_errors=True)

print("flight checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
