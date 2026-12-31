#!/usr/bin/env python3
"""Search on the radar's screen (#291): a place, an aircraft, or a flight by
its route, and "Add a flight", the same search without the place. The page runs whole in headless Chrome against a stand-in radar on
this computer, as in tests/test_page_flights.py, whose driver it borrows. What
the radar answers is tests/test_radar_search.py.

Run: python3 tests/test_page_search.py [folder for screenshots]
"""
import http.server
import json
import os
import pathlib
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


search = html[html.index("const FIND_URL"):html.index("function flightListAct(")]
check("localStorage" not in search and "sessionStorage" not in search, "nothing searched for is kept")
check(search.count("fetch(") == 1 and "fetch(FIND_URL" in search, "and only the radar is asked")

CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "google-chrome", "chromium", "chromium-browser"]
chrome = next((c for c in CHROMES if shutil.which(c)), None)
node = shutil.which("node")
HOME = {"lat": 35.8776, "lon": -78.7875}
PLACES = {"RDU": [["RDU", "Raleigh-Durham International Airport", "Raleigh, US", 35.8776, -78.7875]],
          "LONDON": [["LHR", "London Heathrow Airport", "London, GB", 51.4706, -0.4619], ["LGW", "London Gatwick Airport", "London, GB", 51.1481, -0.1903], ["STN", "London <b>Stansted", "London, GB", 51.885, 0.235]],
          "ATL": [["ATL", "Hartsfield-Jackson Atlanta International Airport", "Atlanta, US", 33.6367, -84.4281]]}
FAR = {"hex": "a000c1", "flight": "XXX900", "reg": "N12345", "type": "B738", "lat": 48.0, "lon": -30.0, "alt": 35000, "gs": 450, "track": 90, "seen_pos": 3, "dbFlags": 0}
state = {"aircraft": [], "list": [], "find": True, "routes": "on", "around": []}
asked, polls = [], {}
VENDOR = {"/" + f.relative_to(ROOT).as_posix(): f for f in (ROOT / "vendor").rglob("*") if f.is_file()}
TYPES = {".html": "text/html", ".mjs": "text/javascript", ".css": "text/css"}


def answer(d):
    if state.get("refuse"):
        return None
    if "place" in d:
        return {"places": [dict(zip(("code", "name", "where", "lat", "lon"), p)) for p in PLACES.get(d["place"].upper(), [])]}
    if "route" in d:
        if state.get("norecords"):
            return {"problem": "norecords"}
        return {"flights": [{"callsign": "XXX%d" % n, "airline": "Example <b>Air" if n % 2 else None} for n in range(101, 161)] if d["route"] == ["ATL", "RDU"] else [], "more": 7 if d["route"] == ["ATL", "RDU"] else 0}
    t = d["aircraft"].replace(" ", "")
    if t in ("XX900", "XXX123"):
        return {"callsigns": ["XXX" + t[-3:]]}
    if t == "ABC123":
        return {"callsigns": ["ABC123"], "state": "found", "aircraft": FAR}
    if t == "AA1234":
        return {"callsigns": ["AAL1234"]}
    if t == "QQ123":
        return {"problem": "invalid"}
    if t == "JA-809B":
        return {"callsigns": ["XXX809B"], "state": "unseen"}
    if t == "HELLO":
        return {"problem": "invalid"}
    if t in ("N1", "N54321"):
        return {"state": "unseen"}
    if t == "N2":
        return {"state": "off"}
    polls[t] = polls.get(t, 0) + 1
    return {"state": "asking"} if polls[t] < 2 else {"state": "found", "aircraft": FAR}


class Radar(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def reply(self, status, body=b"{}", kind="application/json"):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        d = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if self.path == "/test/state":
            state.update(d)
            return self.reply(200)
        if self.path == "/api/watch-find":
            asked.append(d)
            got = answer(d)
            return self.reply(503) if got is None else self.reply(200, got)
        if self.path == "/api/watch-add":
            asked.append(d)
            if d.get("number") == "QQ123":
                return self.reply(200, {"problem": "unknown_airline"})
            if "add" in d:
                state["list"] = [{"id": "ad" * 12, "hex": None, "name": "XXX 102", "state": "waiting", "date": d["add"]["date"], "landedAt": None, "from": "ATL", "to": "RDU", "here": True}]
            if "number" in d:
                return self.reply(200, {"choices": [{"callsign": "XXX" + "".join(c for c in d["number"] if c.isdigit()), "airline": "Example Air"}]})
            if "route" in d:
                return self.reply(200, {"route": "known", "asked": True, "stops": [{"code": c, "city": "Town"} for c in ("JFK", "ATL", "RDU")]})
            return self.reply(200, {"ok": True})
        self.reply(204, b"")

    def do_GET(self):
        path, now = self.path.split("?")[0], int(time.time())
        if path == "/test/asked":
            return self.reply(200, asked)
        if path in ("/", "/index.html"):
            return self.reply(200, (ROOT / "index.html").read_bytes(), "text/html")
        if path in VENDOR:
            return self.reply(200, VENDOR[path].read_bytes(), TYPES.get(VENDOR[path].suffix, "text/plain"))
        if path == "/tar1090/data/receiver.json":
            return self.reply(200, HOME)
        if path == "/offline-map/meta.json":
            return self.reply(200, {"minzoom": 0, "maxzoom": 4})
        if path == "/api/aircraft":
            return self.reply(200, {"now": now, "flags": "weekly", "aircraft": state["aircraft"]})
        if path == "/network/around":
            return self.reply(200, {"ac": state["around"], "covered": 500, "pending": 0})
        if path == "/api/watch-positions":
            return self.reply(200, {"v": 1, "now": now, "credit": None, "flights": [], "list": state["list"], "removed": 0, "add": True, "routes": state["routes"], "find": state["find"]})
        self.reply(404)

    def log_message(self, *a):
        pass


flights = (ROOT / "tests" / "test_page_flights.py").read_text()
start = flights.index('DRIVER = r"""') + len('DRIVER = r"""')
DRIVER = flights[start:flights.index("const F = (hex", start)] + r"""
const press = async (sel) => { const b = await run(`const e = document.querySelector('${sel}'); if (!e) return null; e.scrollIntoView({ block: 'center' }); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`); if (!b) throw new Error('nothing at ' + sel); await tapAt(...b); await sleep(450); };
const type = async (text) => {
  for (const c of text) {
    if (/[0-9]/.test(c) !== await run(`return kbdState.mode === 'num'`)) await press('#kbdKeys [data-action="mode"]');
    if (/[A-Z]/.test(c) && await run(`return kbdState.mode === 'lower'`)) for (const n of [1, 2]) await press('#kbdKeys [data-action="shift"]');
    const at = await run(`const e = [...document.querySelectorAll('#kbdKeys div')].find(d => !d.dataset.action && d.textContent === '${c}' && !d.children.length); const r = e.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]`);
    await tapAt(...at);
  }
  await press('#kbdKeys [data-action="done"], #kbd [data-action="done"]'); await sleep(500); await frame();
};
const find = async (act) => { await press(`#flightList [data-act="find ${act}"]`); };
const page = () => run(`const box = flightListEl.getBoundingClientRect(), n = innerWidth, b = [...flightListEl.querySelectorAll('button')]; return { open: !flightListEl.hidden, title: flightListEl.querySelector('h2')?.textContent, text: flightListEl.innerText, found: [...flightListEl.querySelectorAll('.fl-found button')].map(x => x.innerText.replace(/\\n/g, ' | ')), end: [...flightListEl.querySelectorAll('.fl-end button')].map(x => x.textContent),
  corner: Math.max(...[box.left, box.right].flatMap(x => [box.top, box.bottom].map(y => Math.hypot(x - n / 2, y - n / 2)))), small: Math.min(...b.map(x => x.offsetHeight)), cut: b.filter(x => x.scrollWidth > x.clientWidth + 1).map(x => x.textContent) }`);
const shoot = async (name) => { if (shots) { await run(`document.getElementById('nightDim').style.display = 'none'`); const r = await send('Page.captureScreenshot', { format: 'png' }); (await import('node:fs')).writeFileSync(shots + '/' + name + '.png', Buffer.from(r.result.data, 'base64')); await run(`document.getElementById('nightDim').style.display = ''`); } };
const search = async () => { await run(`hideFlightList(); goHome()`); await sleep(100); await press('#findBtn'); };
try {
  await send('Runtime.enable'); await send('Page.enable'); await size(1080);
  await radar({ find: false }); await open(base + '/?kiosk=1');
  await run(`localStorage.setItem('stratoscan_theme_v1', 'classic'); document.getElementById('splash')?.remove(); alertSettings.alertWake = false; alertSettings.nightDim = false;`);
  await show({}); out.older = await run(`return getComputedStyle(findEl).display`);
  const HEARD = { hex: 'a00001', flight: 'XXX123', r: 'N54321', lat: 35.9, lon: -78.7, alt_baro: 9000, gs: 250, track: 90, seen: 0.2, seen_pos: 0.2, dbFlags: 0 };
  await show({ find: true, aircraft: [HEARD] });
  out.button = await run(`const b = e => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }; return { me: b(findEl), others: Object.fromEntries(['gearBtn', 'zoomInBtn', 'zoomOutBtn', 'homeBtn', 'lockBtn', 'eyeBtn', 'rewindBtn', 'mapKeyBtn', 'netPill'].map(i => [i, b(document.getElementById(i))])) }`);
  await search(); out.menu = await page(); await shoot('search-menu');

  // a place
  await find('place'); await type('RDU'); out.rdu = { ...(await look()), open: (await page()).open };
  await search(); await find('place'); await type('LONDON'); out.london = await page(); await shoot('search-place');
  await find('go 1'); await run(`lastTouchedAt = performance.now()`); out.gatwick = { ...(await look()), locked: await run(`return viewLocked`) };
  await press('#homeBtn'); out.home = await look();
  await search(); await find('place'); await type('QQQ'); out.nowhere = await page();
  await find('menu'); out.back = await page();
  await radar({ refuse: 1 }); await find('place'); await type('RDU'); out.refused = await page(); await radar({ refuse: 0 });

  // an aircraft
  await run(`hexTypeCache.set('a00001', { type: null, reg: 'N54321', desc: null, wtc: null, typeCode: null, dbFlags: 0 }); planes.get('a00001').registration = 'N54321'`);
  await run(`notableDb = { zzzzzz: [] }`);
  await search(); await find('aircraft'); await type('N54321'); out.heard = await look(); out.heardAsked = (await (await fetch(base + '/test/asked')).json()).filter(a => a.aircraft);
  await run(`followHex = null; notableDb = { a00001: [NOTABLE_GROUPS.private[0], '', '', ''] }`); await search(); await find('aircraft'); await type('N54321'); await sleep(300); out.person = { ...(await page()), follow: (await look()).follow };
  await run(`notableDb = null`); await search(); await find('aircraft'); await type('N54321'); await sleep(300); out.uncleared = { ...(await page()), follow: (await look()).follow };
  await run(`notableDb = { zzzzzz: [] }`);
  await show({ aircraft: [HEARD, { ...HEARD, hex: 'aa1234', flight: 'XXX555' }] }); await search(); await find('aircraft'); await type('AA1234'); await sleep(300); out.notHex = { ...(await page()), follow: (await look()).follow };
  await show({ aircraft: [HEARD] }); await search(); await find('aircraft'); await type('ABC123'); await sleep(300); out.either = await page(); await find('away'); out.eitherGo = await look(); await run(`followHex = null`);
  await run(`followHex = null`); await search(); await find('aircraft'); await type('XXX123'); out.heardCall = await look();
  const n = async () => (await (await fetch(base + '/test/asked')).json()).length;
  await run(`followHex = null`); await search(); await find('aircraft'); await type('N12345'); await sleep(1800); await frame(); out.away = await look(); await shoot('search-followed');
  for (const [k, t] of [['unseen', 'N1'], ['off', 'N2'], ['bad', 'HELLO'], ['flight', 'XX900']]) { await run(`followHex = null`); await search(); await find('aircraft'); await type(t); await sleep(300); out[k] = await page(); }
  await shoot('search-aircraft');
  await find('add'); await sleep(600); out.add = await page();
  await press('#flightList [data-act="cancel"]'); out.addBack = await page();
  await show({ aircraft: [{ ...HEARD, dbFlags: 8 }] }); await run(`followHex = null`); await search(); await find('aircraft'); await type('N54321'); await sleep(1800); out.hidden = { ...(await page()), follow: (await look()).follow };
  await show({ aircraft: [HEARD] });
  await run(`window.netWas = alertSettings.networkCompare; alertSettings.networkCompare = false`); await search(); await find('aircraft'); await type('N12345'); await sleep(600); out.netoff = await page(); await run(`alertSettings.networkCompare = window.netWas`);

  // by its route
  await run(`followHex = null`); await search(); await find('route'); out.route = await page();
  await find('from'); await type('ATL'); out.from = await page();
  await find('to'); await type('LONDON'); await find('to'); await press('#kbd [data-action="cancel"]'); out.cancelled = await page(); await find('menu'); out.kept = await page();
  await find('to'); await type('RDU'); await sleep(300); out.flights = await page(); await shoot('search-route');
  out.sizes = {};
  for (const s of [1080, 720, 480]) { await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await sleep(300); out.sizes[s] = await page(); }
  await size(1080); await run(`window.dispatchEvent(new Event('resize'))`); await sleep(300);
  await find('flight XXX102'); await sleep(600); out.picked = await page(); out.leg = await run(`return [adding.leg, adding.number]`);
  await press('#flightList [data-act="cancel"]'); out.pickedBack = await page();
  await find('flight XXX123'); out.followed = await look();
  await run(`followHex = null`); await search(); await find('route'); await find('from'); await type('ATL'); await find('to'); await type('RDU'); await sleep(300); await find('from'); await type('RDU'); out.same = await page();
  await find('to'); await type('ATL'); await sleep(300); out.none = await page();
  await radar({ norecords: true }); await find('to'); await type('ATL'); await sleep(300); out.norecords = await page();

  // "Add a flight": the same without the place, back to the list it came from
  await radar({ norecords: false });
  const list = async () => { await run(`hideFlightList(); followHex = null; goHome(); showFlightList()`); await sleep(600); };
  const add = async () => { await list(); await press('#flightList [data-act="add"]'); };
  const A = out.adds = {};
  const asks = async () => (await (await fetch(base + '/test/asked')).json());
  await add(); A.menu = await page(); A.kbd = await run(`return document.getElementById('kbd').classList.contains('show')`); await shoot('add-menu');
  await press('#flightList [data-act="cancel"]'); A.cancel = await page();
  await add(); await find('aircraft'); await press('#kbd [data-action="cancel"]'); A.kbdCancel = await page();
  await find('aircraft'); await type('XXX123'); await sleep(500); A.flight = { ...(await page()), number: await run(`return adding?.number`), follow: (await look()).follow }; await shoot('add-form');
  await press('#flightList [data-act="cancel"]'); A.formCancel = await page();
  await add(); await find('aircraft'); await type('XX900'); await sleep(500); A.iata = { ...(await page()), number: await run(`return adding?.number`) };
  await add(); await find('aircraft'); await type('ABC123'); await sleep(500); A.address = { ...(await page()), number: await run(`return adding?.number`), follow: (await look()).follow };
  await add(); await find('aircraft'); await type('QQ123'); await sleep(500); A.unknown = { ...(await page()), number: await run(`return adding?.number`) };
  await add(); await find('aircraft'); await type('HELLO'); A.bad = await page(); await shoot('add-bad'); await find('menu'); A.back = await page();
  await run(`openKeyboardWas = openKeyboard; openKeyboard = async () => 'JA-809B'`); await find('aircraft'); await sleep(500); A.both = await page(); await run(`openKeyboard = openKeyboardWas`);
  let before = (await asks()).length; await add(); await find('aircraft'); await type('N54321'); A.heard = { ...(await look()), asked: (await asks()).length - before };
  await add(); await find('aircraft'); await type('N12345'); await sleep(1800); await frame(); A.away = await look();
  await add(); await find('aircraft'); await type('N1'); await sleep(300); A.unseen = await page();
  await add(); await find('route'); A.route = await page(); await find('from'); await type('ATL'); await find('to'); await type('RDU'); await sleep(300); A.flights = await page(); await shoot('add-route');
  A.sizes = {};
  for (const s of [720, 480]) { await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await sleep(300); A.sizes['route ' + s] = await page(); if (s === 480) await shoot('add-route-480'); }
  await find('menu');
  for (const s of [480, 720, 1080]) { await size(s); await run(`window.dispatchEvent(new Event('resize'))`); await sleep(300); A.sizes['menu ' + s] = await page(); if (s === 480) await shoot('add-menu-480'); }
  A.routeBack = await page();
  await find('route'); await find('from'); await type('ATL'); await find('to'); await type('RDU'); await sleep(300);
  await find('flight XXX123'); await sleep(600); A.onMap = { ...(await page()), number: await run(`return adding?.number`), leg: await run(`return adding?.leg`), ends: await run(`return adding?.ends`), follow: (await look()).follow };
  await press('#flightList [data-act="save"]'); await sleep(600); A.saved = await page();
  await radar({ norecords: true }); await add(); await find('route'); await find('from'); await type('ATL'); await find('to'); await type('RDU'); await sleep(300); A.norecords = await page();
  await find('menu'); await find('aircraft'); await type('XX900'); await sleep(500); A.numberStill = await run(`return adding?.number`);
  // turned off while the choices are up, and before
  await add(); await show({ routes: 'off' }); await find('aircraft'); await type('XX900'); await sleep(500); A.offLate = await page(); await press('#flightList [data-act="cancel"]'); A.offLateBack = await page();
  for (const r of ['off', 'norelay']) { await show({ routes: r }); before = (await asks()).length; await add(); A[r] = { ...(await page()), asked: (await asks()).length - before }; await press('#flightList [data-act="cancel"]'); A[r + 'Back'] = await page(); }
  await show({ routes: 'on', norecords: false });
  // the magnifier after it is the whole search again
  await add(); await search(); A.magnifier = await page(); await find('route'); await find('from'); await type('ATL'); await find('to'); await type('RDU'); await sleep(300); await find('flight XXX123'); A.magnifierFollows = await look();
  await run(`flightListTouchedAt = -1e9; hideFlightList()`); out.closed = await run(`return finding`);
  out.asked = await (await fetch(base + '/test/asked')).json();
} catch (e) { out.crash = String(e.stack || e); }
console.log(JSON.stringify(out));
process.exit(0);
"""


def judge(o):
    check(not o.get("crash"), "the whole page ran through every step" + (": " + o["crash"][:900] if o.get("crash") else ""))
    if o.get("crash"):
        return
    check(not o["errors"], "without an error in the page %s" % o["errors"][:3])
    check(o["older"] == "none", "an older radar's service: no search button")
    x0, y0, x1, y1 = o["button"]["me"]
    check(x1 - x0 >= 40 and all(b[2] <= x0 or b[0] >= x1 or b[3] <= y0 or b[1] >= y1 or b[2] == b[0] for b in o["button"]["others"].values()), "the button is clear of the others: %s" % o["button"])
    check(o["menu"]["found"] == ["A place | An airport or a city", "An aircraft | By tail number or flight number", "A flight by its route | From one airport to another"], "three searches: %s" % o["menu"]["found"])
    r = o["rdu"]
    check(not r["open"] and abs(r["lat"] - 35.8776) < 0.02 and abs(r["nm"] - 40) < 1 and "Raleigh-Durham" in r["toast"], "a place by its code goes straight there: %s" % r)
    check([f.split(" ")[0] for f in o["london"]["found"]] == ["LHR", "LGW", "STN", "Search"] and "<b>" in o["london"]["text"], "a city with several asks which, as text: %s" % o["london"]["found"])
    g = o["gatwick"]
    check(abs(g["lat"] - 51.1481) < 0.02 and abs(g["lon"] + 0.1903) < 0.02 and g["locked"] and g["follow"] is None, "and goes to the one chosen, and stays: %s" % g)
    check(o["home"]["home"], "Home brings the view back")
    check("Nothing found for" in o["nowhere"]["text"] and o["back"]["title"] == "Search" and "No answer. Try again." in o["refused"]["text"], "nothing found, or no answer, says so")
    check(o["heard"]["follow"] == "a00001" == o["heardCall"]["follow"], "one on the map is followed at once, by tail number or by flight")
    for k in ("person", "uncleared"):
        check(o[k]["follow"] is None and "Not seen now" in o[k]["text"], "%s: a tail number not cleared is not followed, and reads as not seen: %s" % (k, o[k]["text"]))
    check(o["notHex"]["follow"] is None and "Not on the map now" in o["notHex"]["text"], "AA 1234 is never the aircraft with that address: %s" % o["notHex"]["text"])
    check(o["either"]["found"] == ["Follow the aircraft | N12345", "Add it as a flight", "Search again"] and o["eitherGo"]["follow"] == "a000c1", "what can be both offers both: %s" % o["either"]["found"])
    check(o["cancelled"]["title"] == "To where?" and len(o["cancelled"]["found"]) == 4 and o["kept"]["title"] == "A flight by its route" and "From: ATL" in o["kept"]["text"], "a cancelled second try changes nothing: %s" % o["kept"]["title"])
    check("more." not in o["same"]["text"], "and the last route's count is gone")
    a = o["away"]
    check(a["follow"] == "a000c1" and abs(a["lat"] - 48) < 1 and abs(a["nm"] - 100) < 1, "one far away is found and followed: %s" % a)
    check("Not seen now" in o["unseen"]["text"] and "health reports on" in o["off"]["text"] and "doesn't look like" in o["bad"]["text"], "what can't be found says why")
    check("turn on network aircraft" in o["netoff"]["text"], "nor one that is found, with network aircraft off: %s" % o["netoff"]["text"])
    check("Add it as a flight" in " ".join(o["flight"]["found"]), "a flight not on the map can be added: %s" % o["flight"]["found"])
    check(o["add"]["title"] != o["flight"]["title"] and "Today" in o["add"]["text"] and o["addBack"]["title"] == "XX900", "the form comes filled in, and Cancel is back to the search: %s, %s" % (o["add"]["title"], o["addBack"]["title"]))
    check(o["hidden"]["follow"] is None and "Not seen now" in o["hidden"]["text"], "one that may not be shown reads as one not seen")
    check("From: choose" in o["route"]["text"] and "From: ATL" in o["from"]["text"] and "To: choose" in o["from"]["text"], "both ends are chosen")
    f = o["flights"]["found"]
    check(len(f) == 60 and f[0].startswith("XXX 123, Example <b>Air | On the map now") and f[1].startswith("XXX 101") and "And 7 more." in o["flights"]["text"] and "Some may no longer fly" in o["flights"]["text"],
          "the flights between them, the one in the air first: %s" % f[:3])
    for s, p in o["sizes"].items():
        check(p["corner"] <= int(s) / 2 + 1 and p["small"] >= 37 and not p["cut"], "%s px: inside the round dial, its buttons big enough (%d px, %s)" % (s, p["small"], p["cut"]))
    check(o["leg"] == [1, "XXX102"] and o["picked"]["title"] != o["flights"]["title"] and o["pickedBack"]["title"] == "A flight by its route", "one of them is added with its part chosen: %s" % o["leg"])
    check(o["followed"]["follow"] == "a00001", "the one in the air is followed")
    check("same airport" in o["same"]["text"] and "No flights on record" in o["none"]["text"] and "doesn't have the route records yet" in o["norecords"]["text"], "and when there is nothing to show it says why")
    check(o["closed"] is None, "closed, it is forgotten")
    check(o["heardAsked"] == [], "one on the map is not asked about")
    a, mine = o["adds"], "My flights and aircraft"
    check(a["menu"]["title"] == "Add a flight" and a["menu"]["found"] == ["By its number | Flight number or tail number", "By its route | From one airport to another"]
          and a["menu"]["end"] == ["Cancel"] and not a["kbd"], "Add a flight: by its number or its route: %s %s" % (a["menu"]["found"], a["menu"]["end"]))
    check(a["cancel"]["open"] and a["cancel"]["title"] == mine == a["formCancel"]["title"] and a["kbdCancel"]["title"] == "Add a flight" and len(a["kbdCancel"]["found"]) == 2,
          "Cancel is back to the list, from the form too, and of the keyboard back to the choices")
    for k, n in (("flight", "XXX123"), ("iata", "XX900"), ("address", "ABC123")):
        check(a[k]["number"] == n and "Today" in a[k]["text"] and "Add" in a[k]["end"], "%s: a flight's number is the form at once, filled in: %s" % (n, a[k]["text"][:80]))
    check(a["flight"]["follow"] is None and a["address"]["follow"] is None, "also one on the map, which is not followed")
    check(a["unknown"]["number"] == "QQ123" and "don't know that airline's code" in a["unknown"]["text"], "an airline it doesn't know: the form says what to type: %s" % a["unknown"]["text"])
    check("doesn't look like an aircraft or a flight" in a["bad"]["text"] and a["bad"]["end"] == ["Back", "Cancel"] and a["back"]["title"] == "Add a flight", "what is neither says so, and Back is the choices")
    check("Add it as a flight" in a["both"]["found"] and "Not seen now" in a["both"]["text"], "a tail number that is a flight's too is looked for, and offers both: %s" % a["both"]["found"])
    check(a["heard"]["follow"] == "a00001" and a["heard"]["asked"] == 0 and a["away"]["follow"] == "a000c1" and "Not seen now" in a["unseen"]["text"], "a tail number is found and followed as in Search")
    f = a["flights"]["found"]
    check(a["route"]["title"] == "By its route" and len(f) == 60 and f[0] == "XXX 123, Example <b>Air | On the map now" and "Follow" not in a["flights"]["text"] and a["routeBack"]["title"] == "Add a flight",
          "by its route: the same list, with nothing about following: %s" % f[:2])
    m = a["onMap"]
    check(m["number"] == "XXX123" and m["ends"] == ["ATL", "RDU"] and m["leg"] == 1 and m["follow"] is None and m["open"], "one on the map opens the form too, with both airports: %s" % [m[k] for k in ("number", "ends", "leg", "follow")])
    check(a["saved"]["open"] and a["saved"]["title"] == mine and "XXX 102" in a["saved"]["text"], "added, it is back on the list")
    check("doesn't have the route records yet" in a["norecords"]["text"] and a["numberStill"] == "XX900", "no route records: it says so, and a number still works")
    check("needs health reports on" in a["offLate"]["text"] and a["offLateBack"]["title"] == "Add a flight", "turned off meanwhile: said, and Back is the choices")
    for k, w in (("off", "needs health reports on"), ("norelay", "isn't set up with a relay")):
        check(w in a[k]["text"] and a[k]["found"] == [] and a[k]["asked"] == 0 and a[k + "Back"]["title"] == mine, "%s: said at once, before any choice" % k)
    for s, p in a["sizes"].items():
        check(p["corner"] <= int(s.split()[1]) / 2 + 1 and p["small"] >= 37 and not p["cut"], "%s px: it fits the round dial (%d px, %s)" % (s, p["small"], p["cut"]))
    check(a["magnifier"]["title"] == "Search" and len(a["magnifier"]["found"]) == 3 and a["magnifier"]["end"] == ["Back to the map"] and a["magnifierFollows"]["follow"] == "a00001", "and the magnifier is as it was")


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
                                "--enable-unsafe-swiftshader", "--window-size=1080,1080", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1",
                                "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = pathlib.Path(profile) / "DevToolsActivePort"
        for _ in range(150):
            if port_file.exists() and port_file.read_text().strip():
                break
            time.sleep(0.1)
        r = subprocess.run([node, "--input-type=module", "-e", DRIVER, "http://localhost:%d" % server.server_port, port_file.read_text().split()[0], shots],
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

print("search checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
