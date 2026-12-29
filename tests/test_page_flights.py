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

Run: python3 tests/test_page_flights.py [folder for two screenshots]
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
check("localStorage" not in code[code.index("const FLIGHTS_URL"):code.index("function viewRangeText")],
      "nothing about them is kept")

# ---- the page, running --------------------------------------------------------
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "google-chrome", "chromium", "chromium-browser"]
chrome = next((c for c in CHROMES if shutil.which(c)), None)
node = shutil.which("node")
HOME = {"lat": 35.8776, "lon": -78.7875}
state = {"flights": [], "aircraft": [], "watch": 200, "v": 1, "credit": None}
asked = []
TYPES = {".html": "text/html", ".mjs": "text/javascript", ".css": "text/css"}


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
        self.reply(204, b"")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/test/asked":
            return self.reply(200, json.dumps(asked).encode())
        asked.append([self.headers.get("Host", "").split(":")[0], self.path])
        now = int(time.time())
        if path in ("/", "/index.html"):
            return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html")
        if path.startswith("/vendor/") and ".." not in path and (ROOT / path[1:]).is_file():
            return self.reply(200, (ROOT / path[1:]).read_bytes(), TYPES.get(pathlib.Path(path).suffix, "text/plain"))
        if path == "/tar1090/data/receiver.json":
            return self.reply(200, json.dumps(HOME).encode())
        if path == "/offline-map/meta.json":
            return self.reply(200, b'{"minzoom": 0, "maxzoom": 4}')
        if path == "/api/aircraft":
            return self.reply(200, json.dumps({"now": now, "aircraft": state["aircraft"]}).encode())
        if path == "/network/around":
            return self.reply(200, json.dumps({"ac": [{"hex": "a000f1", "lat": 40.0, "lon": -90.0, "alt": 30000, "gs": 400, "track": 90, "seen_pos": 1},
                                                      {"hex": "a00001", "lat": 38.0, "lon": -84.0, "alt": 30000, "gs": 400, "track": 90, "seen_pos": 1}],
                                               "covered": 500, "pending": 0}).encode())
        if path == "/api/watch-positions":
            if state["watch"] != 200:
                return self.reply(state["watch"], b"{}")
            out = []
            for f in state["flights"]:
                f = dict(f, at=now - f.get("ago", 0))
                f.pop("ago", None)
                f["trail"] = [[a, b, c, now - s] for a, b, c, s in f.get("trail", [])]
                out.append(f)
            return self.reply(200, json.dumps({"v": state["v"], "now": now, "credit": state["credit"], "flights": out}).encode())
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
  foot: [...flightCardEl.querySelectorAll('.fc-foot button')].map(b => b.textContent), seen: getComputedStyle(flightCardEl).display !== 'none' && !flightCardEl.hidden };`);
const reset = () => run(`hideDetailPanel(); goHome(); flightPage = 0; toastEl.classList.remove('show');`);

const F = (hex, name, lat, lon, more = {}) => ({ hex, name, callsign: name, state: 'airborne', how: 'network', lat, lon, altFt: 34000, gs: null, track: 90, etaS: 7800, from: 'ATL', to: 'RDU', dest: null, path: false, trail: [], ...more });
const FAR = [F('a00001', 'XXX101', 41.98, -87.9), F('a00002', 'XXX102', 33.94, -118.4, { state: 'estimated', how: 'estimated', etaS: null }), F('a00003', 'XXX103', 51.47, -0.45, { state: 'approach', etaS: 600 }),
             F('a00004', 'XXX104', 45, -60, { state: 'lost', how: 'estimated', etaS: null }), F('a00005', 'XXX105', 30, -90, { etaS: null })];
try {
  await send('Runtime.enable'); await send('Page.enable'); await size(1080);
  await open(base + '/?kiosk=1');
  await run(`localStorage.setItem('stratoscan_theme_v1', 'classic'); document.getElementById('splash')?.remove(); alertSettings.alertWake = false;`);
  await frame();
  out.none = await look();
  out.askedAtStart = (await (await fetch(base + '/test/asked')).json()).some(a => a[1] === '/api/watch-positions');

  // the words, the rows, more
  await show({ flights: FAR });
  out.five = await look();
  await tap('more'); out.more = (await look()).card.map(r => r[0]);
  await tap('more'); out.round = (await look()).card.map(r => r[0]);
  await tap('more'); await tap('go a00004'); out.paged = await look();
  await tap('more'); out.pagedMore = (await look()).card.map(r => r[0]);
  await reset();
  await show({ flights: FAR.slice(0, 1) }); out.one = await look();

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
  await run(`followAircraft('a00001'); planes.get('a00001').lastSeen -= 60000; `); await radar({ aircraft: [] }); await run(`applyUpdate([])`); out.plainLost = await look();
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

  // when it was last heard: the trail's end, once the place is worked out for now
  out.lastHeard = {};
  for (const [name, more] of Object.entries({ lost: { state: 'lost', how: 'estimated', trail: [[40, -91, 1, 7200]] }, silent: { trail: [[40, -91, 1, 600]] }, fresh: { trail: [[40, -91, 1, 50]] }, unknown: { state: 'estimated', how: 'estimated' }, old: { ago: 300 } })) {
    await show({ flights: [F('a00001', 'XXX101', 40, -90, more)] });
    out.lastHeard[name] = await run(`showFlight('a00001'); return [...detailPanelEl.querySelectorAll('.dp-field')].find(e => /last heard/i.test(e.textContent)).querySelector('.dp-value').textContent`);
  }
  // off the list, its details go too
  await show({ flights: [] }); out.panelGone = !(await run(`return detailPanelEl.classList.contains('show')`));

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
  const n = async () => (await (await fetch(base + '/test/asked')).json()).filter(a => a[1].startsWith('/network/around')).length;
  const idle = `lastTouchedAt = performance.now() - 301000; viewFeedLast = { at: -1e9, key: '' };`;
  const settled = () => run(`while (viewFeedAsking) await new Promise(r => setTimeout(r, 20))`);
  await settled(); await run(idle); const n0 = await n(); await run(`await refreshViewFeed();`); out.idle = { asked: (await n()) - n0, hud: (await look()).hud };
  await tapAt(560, 900); await sleep(200); out.idleOver = { asked: (await n()) - n0, hud: (await look()).hud };
  await run(`hideDetailPanel(); goHome(); setView(0, 0, 0.2);`); await settled(); await run(idle); const n1 = await n(); await run(`await refreshViewFeed();`); out.idlePlain = (await n()) - n1;
  await reset();

  // nothing overlaps, on the panel and on a small one
  out.boxes = {};
  await show({ flights: FAR });
  for (const s of [1080, 480]) {
    await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await tap('go a00001'); await tap('all'); await run(`showToast('XXX')`); await sleep(300); await frame();
    out.boxes[s] = await run(`const b = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
      const cut = [...flightCardEl.querySelectorAll('.fc-words > *, .fc-foot button')].filter(e => e.scrollWidth > e.clientWidth + 1).map(e => e.textContent);
      return { cut, card: b(flightCardEl), others: Object.fromEntries(['toast', 'gearBtn', 'zoomInBtn', 'zoomOutBtn', 'homeBtn', 'lockBtn', 'rewindBtn', 'mapKeyBtn', 'netPill', 'count', 'loc'].map(i => [i, b(document.getElementById(i))])),
        small: Math.min(...[...flightCardEl.querySelectorAll('button')].map(e => e.offsetHeight)) }`);
    await reset();
  }
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`);

  if (shots) {
    const snap = async (file) => { const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(file, Buffer.from(r.result.data, 'base64')); };
    const T = (list) => list.map(([a, b], i) => [a, b, 30000, (list.length - i) * 60]);
    await run(`ghostTracks.clear(); alertSettings.networkCompare = false; refreshViewFeed();`);
    await show({ aircraft: [heard, { ...heard, hex: 'a0000a', flight: 'N12345', lat: 35.8, lon: -78.9, alt: 3000 }], flights: [
      F('a00001', 'XXX101', 36.0, -78.6, { how: 'antenna', gs: 300 }),
      F('a00002', 'XXX2345', 38.2, -83.6, { gs: 440, track: 125, etaS: 3540, dest: [35.8776, -78.7875], path: true, trail: T([[41.9, -87.9], [41.3, -87.2], [40.5, -86.3], [39.6, -85.3], [38.8, -84.4], [38.3, -83.7]]) }),
      F('a00003', 'XXX77', 51.2, -35, { state: 'estimated', how: 'estimated', etaS: 19000 })] });
    await tap('go a00002'); await sleep(1500); await frame(); await snap(shots + '/radar-follow.png');
    await reset();
    await show({ aircraft: [heard], flights: [
      F('a00002', 'XXX2345', 44.8, -61.5, { gs: 480, track: 60, etaS: 17400, dest: [51.47, -0.45], path: true, trail: T([[40.6, -73.8], [41.6, -71.2], [42.7, -68], [43.8, -64.8], [44.6, -62.2]]) }),
      F('a00003', 'XXX77', 53.5, -31, { state: 'estimated', how: 'estimated', gs: 450, track: 260, etaS: 15000, dest: [40.64, -73.78], path: true, trail: [[52.9, -9, 34000, 5400], [53.5, -14, 34000, 5000], [53.8, -19, 34000, 4600]] })] });
    await tap('all'); await sleep(1500); await frame(); await snap(shots + '/radar-showall.png');
    await reset(); await show({ aircraft: [] , flights: FAR });
  }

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
    check([r[0] for r in five["card"]] == ["XXX101", "XXX102", "XXX103"] and five["foot"] == ["2 more", "Show all 5"], "three rows at most, then '2 more' and 'Show all 5': %s" % five["foot"])
    check([r[1] for r in five["card"]] == ["Lands in about 2 h 10 min (estimated)", "Position estimated", "On approach, about 10 min (estimated)"], "in the app's words: %s" % [r[1] for r in five["card"]])
    check(five["home"], "and the view stays home until someone touches it")
    check(o["more"] == ["XXX103", "XXX104", "XXX105"] and o["round"] == ["XXX101", "XXX102", "XXX103"], "'2 more' goes on to the rest and round again")
    check([r[0] for r in o["paged"]["card"]] == ["XXX103", "XXX104", "XXX105"] and o["paged"]["card"][1] == ["XXX104", "Lost, still looking", True], "following one of those keeps the rows where they are: %s" % o["paged"]["card"])
    check("XXX104" in o["pagedMore"] and len(o["pagedMore"]) == 3 and o["pagedMore"][0] == "XXX101", "and the followed one is on every page: %s" % o["pagedMore"])
    check(len(o["one"]["card"]) == 1 and not o["one"]["foot"], "one flight: its row alone")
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
    lu = o["lostUnseen"]
    check(lu["was"]["all"] and lu["now"]["all"] and lu["now"]["follow"] is None and lu["now"]["toast"] == "Lost XXX101"
          and near(lu["now"]["lon"], lu["was"]["lon"], 1e-9), "losing one off the middle says so and leaves the view of all the flights alone: %s" % lu["now"]["hud"])
    check(o["tagOff"] == [True, False, "a00001"], "a followed aircraft dragged off the dial takes its tag with it: %s" % o["tagOff"])
    check(not o["tagTap"], "a tag no longer shown takes no tap")
    check(0.3 < o["dashes"] < 0.85, "a short estimated path on a wide view is dashed, not solid (%.2f painted)" % o["dashes"])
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
    check(o["ghosts"] == ["a000f1"], "a flight is not drawn again as the network's")
    check(o["idle"]["asked"] == 0 and "TOUCH FOR OTHERS" in o["idle"]["hud"], "five minutes with no touch while following: the network is not asked, and the screen says so")
    check(o["idleOver"]["asked"] >= 1 and "TOUCH FOR OTHERS" not in o["idleOver"]["hud"], "a touch starts it again")
    check(o["idlePlain"] >= 1, "a view nobody is following in asks as before")
    for size, b in o["boxes"].items():
        x0, y0, x1, y1 = b["card"]
        hit = [k for k, (a, t, r, d) in b["others"].items() if r > a and x0 < r and x1 > a and y0 < d and y1 > t]
        check(not hit, "%s px: the card covers no control or words %s" % (size, hit))
        check(not b["cut"], "%s px: and none of its own are cut %s" % (size, b["cut"]))
        n = int(size)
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
