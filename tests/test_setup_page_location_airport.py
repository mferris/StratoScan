#!/usr/bin/env python3
"""The browser setup page's location step keeps the address it was picked
from (#108) and asks before changing a far-off home airport (#107),
2026-12-04.

#108: a location saved from an address search result sends that result's
label as "address", and the step shows the saved address beside the
coordinates, as text. Typed numbers, a changed hemisphere or a position the
fields no longer show send none, so the radar drops the old one.

#107: after a move, a home airport more than 75 nm away (the server's
airportStale) is not switched silently: the page asks, offering the nearest,
the next two and "Keep <code>". Nearer than that it stays, with the three
nearest a tap away. Either way nothing is sent until someone taps.

This runs the page's main script under node against stand-ins for the page's
own elements (only the ids deploy/setup-ui.html really has) and for fetch,
so it also fails if the script stops part-way on a missing element, as it
did from 2026-09-09 on a restart button the page never had.

Run: python3 tests/test_setup_page_location_airport.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PAGE = ROOT / "deploy" / "setup-ui.html"
html = PAGE.read_text()
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
main = scripts[-1]
elements = {}
for m in re.finditer(r"<(\w+)([^>]*?)\sid=\"([^\"]+)\"([^>]*)>", html):
    attrs = m.group(2) + m.group(4)
    cls = re.search(r'class="([^"]*)"', attrs)
    elements[m.group(3)] = {"tag": m.group(1).upper(), "cls": cls.group(1) if cls else ""}

# ---- static: the address is never markup -----------------------------------------------------
check(not re.search(r"innerHTML[^;\n]*(address|label|addrPicked)", main),
      "no innerHTML is built from an address or a search result's label")
check("formatLoc" not in main, "the setup page has no map top line to put an address on")

node = shutil.which("node")
if not node:
    print("skip the page run (no node)")
    print("location/airport checks passed" if not fails else "%d FAILED" % fails)
    sys.exit(1 if fails else 0)

RUN = r"""
const vm = require('vm');
const MAIN = __MAIN__, ELEMENTS = __ELEMENTS__;
const innerHTMLs = [];

class El {
  constructor(tag, cls) {
    this.tagName = tag || 'DIV'; this.className = cls || ''; this._text = ''; this.children = [];
    this.value = ''; this.disabled = false; this.listeners = {}; this.style = {};
    const me = this;
    this.classList = {
      contains: c => me.className.split(/\s+/).indexOf(c) >= 0,
      add: c => { if (!me.classList.contains(c)) me.className = (me.className + ' ' + c).trim(); },
      remove: c => { me.className = me.className.split(/\s+/).filter(x => x && x !== c).join(' '); },
      toggle: (c, on) => { if (on === undefined) on = !me.classList.contains(c);
                           if (on) me.classList.add(c); else me.classList.remove(c); return on; },
    };
  }
  get textContent() { return this._text + this.children.map(c => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children = []; }
  get innerHTML() { return this._text; }
  set innerHTML(v) { innerHTMLs.push(String(v)); this._text = ''; this.children = []; }
  appendChild(c) { this.children.push(c); return c; }
  append() { for (const c of arguments) this.appendChild(c); }
  addEventListener(k, f) { (this.listeners[k] = this.listeners[k] || []).push(f); }
  fire(k) { (this.listeners[k] || []).forEach(f => f({ preventDefault() {} })); }
  querySelector() { return new El('A'); }
  get selectedOptions() { return this.children.filter(o => o.value === this.value).slice(0, 1); }
}

const els = {};
for (const id of Object.keys(ELEMENTS)) els[id] = new El(ELEMENTS[id].tag, ELEMENTS[id].cls);
const document = { getElementById: id => els[id] || null, createElement: t => new El(t.toUpperCase()) };

const sent = [];
const answers = {};
function answer(path, status, body) { answers[path] = { status, body }; }
answer('hello', 200, { claimed: true, hasScreen: true });
answer('login', 200, { token: 'test-session' });
answer('status', 200, { steps: {}, location: null });
answer('locale', 200, { forCountry: [], all: [], current: {} });
answer('airport', 200, { result: { code: 'RDU' } });
async function fetch(url, opts) {
  const path = url.replace('/setup/api/', '').split('?')[0];
  const method = (opts && opts.method) || 'GET';
  sent.push({ path, method, body: opts && opts.body ? JSON.parse(opts.body) : null });
  const a = answers[path] || { status: 200, body: {} };
  const body = JSON.parse(JSON.stringify(a.body));
  return { ok: a.status < 400, status: a.status, json: async () => body };
}

const window = {
  document, fetch, navigator: { userAgent: 'test' }, setTimeout, clearTimeout,
  location: { reload() {} }, btoa: s => Buffer.from(s).toString('base64'), console,
};
window.window = window;
const ctx = vm.createContext(window);
const out = {};
const settle = async () => { for (let i = 0; i < 30; i++) await new Promise(r => setImmediate(r)); };
const posts = path => sent.filter(s => s.path === path && s.method === 'POST');
const labels = () => els.airAskBtns.children.map(b => b.textContent);
const shown = id => !els[id].classList.contains('hide');

const HOME = { lat: 35.8776, lon: -78.7875 };
const ADDRESS = '1 Example Street, Exampletown';
const near = [
  { code: 'RDU', name: 'Raleigh-Durham International Airport', country: 'US', distanceNm: 0.1 },
  { code: 'GSO', name: 'Piedmont Triad International Airport', country: 'US', distanceNm: 58.6 },
  { code: 'CLT', name: 'Charlotte Douglas International Airport', country: 'US', distanceNm: 131.2 },
];
function moved(over) {
  return Object.assign({ result: { lat: HOME.lat, lon: HOME.lon, address: null, readsbRestarted: true },
                         nearestAirports: near, homeAirport: null, airportStale: false, airport: null }, over);
}

(async () => {
  try { vm.runInContext(MAIN, ctx); out.ran = ctx.SETUP_RAN === true; }
  catch (e) { out.ran = false; out.runError = String(e); }
  await settle();

  // Signed in, with a location saved from an address.
  answer('status', 200, { steps: {}, location: { lat: HOME.lat, lon: HOME.lon, address: ADDRESS } });
  els.password.value = 'pw';
  await els.authBtn.onclick();
  await settle();
  out.statusRow = els.locNow.textContent;
  out.statusFields = [els.lat.value, els.latHemi.value, els.lon.value, els.lonHemi.value];

  // Saved again untouched: the same address goes with the same numbers.
  answer('location', 200, moved({ result: { lat: HOME.lat, lon: HOME.lon, address: ADDRESS } }));
  sent.length = 0;
  await els.locBtn.onclick();
  out.resaveBody = posts('location')[0].body;

  // Typed over: bare numbers, no address.
  els.lat.value = String(HOME.lat + 0.01); els.lat.fire('input');
  answer('location', 200, moved({ result: { lat: HOME.lat + 0.01, lon: HOME.lon, address: null } }));
  sent.length = 0;
  await els.locBtn.onclick();
  out.typedBody = posts('location')[0].body;
  out.typedRow = els.locNow.textContent;

  // Picked from an address search.
  answer('geocode', 200, { results: [{ label: ADDRESS, lat: HOME.lat + 2.0, lon: HOME.lon - 1.0 }] });
  els.addr.value = 'example street';
  await els.addrBtn.onclick();
  answer('location', 200, moved({ result: { lat: HOME.lat + 2.0, lon: HOME.lon - 1.0, address: ADDRESS } }));
  sent.length = 0;
  await els.locBtn.onclick();
  out.pickedBody = posts('location')[0].body;
  out.pickedRow = els.locNow.textContent;

  // Picked, then a hemisphere changed: the numbers are someone's own now.
  await els.addrBtn.onclick();
  els.lonHemi.value = 'E'; els.lonHemi.fire('change');
  sent.length = 0;
  await els.locBtn.onclick();
  out.hemiBody = posts('location')[0].body;

  // Picked, then the fields refilled with another place (the saved one, by a refresh).
  await els.addrBtn.onclick();
  answer('status', 200, { steps: {}, location: { lat: HOME.lat, lon: HOME.lon, address: null } });
  els.radarName.value = 'x';
  answer('name', 200, { result: { name: 'x' } });
  await els.nameBtn.onclick(); await settle();
  sent.length = 0;
  await els.locBtn.onclick();
  out.refilledBody = posts('location')[0].body;

  // An address that looks like markup stays text.
  const NASTY = '<img src=x onerror=alert(1)> Example Street';
  answer('geocode', 200, { results: [{ label: NASTY, lat: HOME.lat, lon: HOME.lon }] });
  await els.addrBtn.onclick();
  answer('location', 200, moved({ result: { lat: HOME.lat, lon: HOME.lon, address: NASTY } }));
  await els.locBtn.onclick();
  out.nastyRow = els.locNow.textContent;
  out.nastyMarkup = innerHTMLs.some(h => h.indexOf('<img') >= 0);

  // Southern and eastern: the pickers follow the saved numbers, and a resave keeps them.
  answer('status', 200, { steps: {}, location: { lat: -HOME.lat, lon: -HOME.lon, address: null } });
  els.radarName.value = 'y';
  await els.nameBtn.onclick(); await settle();
  out.southEastFields = [els.lat.value, els.latHemi.value, els.lon.value, els.lonHemi.value];
  sent.length = 0;
  await els.locBtn.onclick();
  out.southEastBody = posts('location')[0].body;

  // #107: far from home. The page asks and sends nothing until a tap.
  els.lat.value = String(HOME.lat); els.latHemi.value = 'N'; els.lat.fire('input');
  els.lon.value = String(-HOME.lon); els.lonHemi.value = 'W'; els.lon.fire('input');
  const far = moved({ homeAirport: { code: 'ORD', name: 'Chicago OHare International Airport', distanceNm: 552.3 },
                      airportStale: true });
  answer('location', 200, far);
  sent.length = 0;
  await els.locBtn.onclick();
  out.staleShown = shown('airAsk');
  out.staleText = els.airAskText.textContent;
  out.staleLabels = labels();
  out.staleNoSwitch = posts('airport').length === 0;
  // Keep
  await els.airAskBtns.children[3].onclick();
  out.keepNoSwitch = posts('airport').length === 0;
  out.keepMsg = els.airAskMsg.textContent;
  out.keepCleared = els.airAskBtns.children.length === 0;
  // Again, and the third nearest.
  await els.locBtn.onclick();
  await els.airAskBtns.children[2].onclick();
  out.altPost = posts('airport').map(p => p.body);
  out.altMsg = els.airAskMsg.textContent;
  // Again, and a refusal leaves the choices to try.
  await els.locBtn.onclick();
  answer('airport', 400, { error: { code: 'unknown_airport', message: 'That airport is not in the list.' } });
  await els.airAskBtns.children[0].onclick();
  out.refusedMsg = els.airAskMsg.textContent;
  out.refusedKept = els.airAskBtns.children.length === 4 && els.airAskBtns.children.every(b => !b.disabled);
  answer('airport', 200, { result: { code: 'RDU' } });

  // Far, but the home airport is itself the nearest: nothing to switch to.
  answer('location', 200, moved({ homeAirport: Object.assign({}, near[0], { distanceNm: 80.4 }),
                                  nearestAirports: [Object.assign({}, near[0], { distanceNm: 80.4 }), near[1], near[2]],
                                  airportStale: true }));
  await els.locBtn.onclick();
  out.nearestIsHomeText = els.airAskText.textContent;

  // Near home: it stays, three one-tap choices, its own row not tappable.
  answer('location', 200, moved({ homeAirport: near[0] }));
  sent.length = 0;
  await els.locBtn.onclick();
  out.nearText = els.airAskText.textContent;
  out.nearLabels = labels();
  out.nearDisabled = els.airAskBtns.children.map(b => b.disabled);
  out.nearNoSwitch = posts('airport').length === 0;
  await els.airAskBtns.children[1].onclick();
  out.nearPost = posts('airport').map(p => p.body);

  // No airport before: the server picked the nearest.
  answer('location', 200, moved({ homeAirport: near[0], airport: { code: 'RDU' } }));
  await els.locBtn.onclick();
  out.autoText = els.airAskText.textContent;

  // A refused address: said so, and no airport question.
  answer('location', 400, { error: { code: 'bad_address', message: 'That address could not be kept. Pick it again, or enter coordinates.' } });
  await els.locBtn.onclick();
  out.badMsg = els.locMsg.textContent;
  out.badAskHidden = !shown('airAsk');

  // The airport list still sets the airport the same way.
  const o = new El('OPTION'); o.value = 'GSO'; o.textContent = 'GSO — Piedmont Triad International Airport (Greensboro, NC, US)';
  els.airSel.textContent = ''; els.airSel.appendChild(o); els.airSel.value = 'GSO';
  sent.length = 0;
  await els.airBtn.onclick();
  out.listPost = posts('airport').map(p => p.body);
  out.listMsg = els.airMsg.textContent;

  // Reset: no location, no row.
  answer('status', 200, { steps: {}, location: null });
  els.rsConfirm.value = 'RESET';
  answer('reset', 200, {});
  await els.rsBtn.onclick(); await settle();
  out.resetRow = els.locNow.textContent;

  console.log(JSON.stringify(out));
  process.exit(0);
})().catch(e => { console.log(JSON.stringify(Object.assign(out, { error: String(e.stack || e) }))); process.exit(0); });
""".replace("__MAIN__", json.dumps(main)).replace("__ELEMENTS__", json.dumps(elements))

r = subprocess.run([node, "-e", RUN], capture_output=True, text=True, timeout=120)
try:
    o = json.loads(r.stdout.strip().splitlines()[-1])
except Exception:
    print(r.stdout[-800:], r.stderr[-800:])
    o = {}
if o.get("error") or o.get("runError"):
    print("      " + (o.get("error") or o.get("runError"))[:600])

HOME = (35.8776, -78.7875)
ADDRESS = "1 Example Street, Exampletown"

check(o.get("ran") is True, "the main script runs to its last line against the page's own elements")
check(o.get("statusRow") == "Saved: 35.8776°N, 78.7875°W · " + ADDRESS,
      "the location step shows the saved address beside the coordinates")
check(o.get("statusFields") == ["35.8776", "N", "78.7875", "W"],
      "and fills the fields unsigned, with the hemispheres")

check(o.get("resaveBody") == {"lat": HOME[0], "lon": HOME[1], "address": ADDRESS},
      "saving the saved place untouched keeps its address")
b = o.get("typedBody") or {}
check("address" not in b and abs(b.get("lat", 0) - (HOME[0] + 0.01)) < 1e-9,
      "typed numbers go without an address")
check(o.get("typedRow", "").startswith("Saved: ") and "Example" not in o.get("typedRow", ""),
      "and the row then shows no address")
b = o.get("pickedBody") or {}
check(b.get("address") == ADDRESS and abs(b.get("lat", 0) - (HOME[0] + 2.0)) < 1e-5
      and abs(b.get("lon", 0) - (HOME[1] - 1.0)) < 1e-5,
      "a place picked from an address search sends the result's label with its numbers")
check(o.get("pickedRow", "").endswith(" · " + ADDRESS), "and the row shows it")
check("address" not in (o.get("hemiBody") or {"address": 1}),
      "a hemisphere changed after the pick sends no address")
b = o.get("refilledBody") or {"address": 1}
check("address" not in b and abs(b.get("lat", 0) - HOME[0]) < 1e-9,
      "nor do fields refilled with another place")
check(o.get("nastyRow", "").endswith("<img src=x onerror=alert(1)> Example Street")
      and o.get("nastyMarkup") is False,
      "an address that looks like markup is shown as text, never as HTML")
check(o.get("southEastFields") == ["35.8776", "S", "78.7875", "E"],
      "a southern, eastern location sets the pickers to S and E")
check(o.get("southEastBody") == {"lat": -HOME[0], "lon": -HOME[1]},
      "and saving it again keeps it where it is")

check(o.get("staleShown") is True and o.get("staleNoSwitch") is True,
      "far from home the page asks, and switches nothing on its own")
check(o.get("staleText") == "Your home airport ORD is 552 nm away. "
      "Switch to RDU, Raleigh-Durham International Airport (0.1 nm)?",
      "naming the home airport's distance and the nearest with its own")
check(o.get("staleLabels") == ["Switch to RDU (0.1 nm)",
                                "GSO, Piedmont Triad International Airport (59 nm)",
                                "CLT, Charlotte Douglas International Airport (131 nm)",
                                "Keep ORD"],
      "with the next two nearest and Keep as the other choices")
check(o.get("keepNoSwitch") is True and o.get("keepMsg") == "Home airport stays ORD."
      and o.get("keepCleared") is True, "Keep sends nothing and says the airport stays")
check(o.get("altPost") == [{"code": "CLT"}] and o.get("altMsg") == "Home airport set to CLT.",
      "an alternative is set with the airport call")
check(o.get("refusedMsg") == "That airport is not in the list." and o.get("refusedKept") is True,
      "a refused switch says why and leaves the choices to try again")
check(o.get("nearestIsHomeText", "").startswith("Home airport stays RDU (80 nm away)"),
      "a far home airport that is still the nearest is not offered as a switch")

check(o.get("nearText") == "Home airport stays RDU (0.1 nm away). The nearest, if you want to change it:",
      "near home the airport stays")
check(o.get("nearLabels") == ["RDU, Raleigh-Durham International Airport (0.1 nm), home airport",
                               "GSO, Piedmont Triad International Airport (59 nm)",
                               "CLT, Charlotte Douglas International Airport (131 nm)"]
      and o.get("nearDisabled") == [True, False, False] and o.get("nearNoSwitch") is True,
      "with the three nearest as one-tap choices, its own row not tappable")
check(o.get("nearPost") == [{"code": "GSO"}], "one tap sets the chosen airport")
check(o.get("autoText") == "Home airport set to RDU, the nearest (0.1 nm away). Or pick another:",
      "with no airport before, it says the nearest was picked")

check(o.get("badMsg") == "That address could not be kept. Pick it again, or enter coordinates."
      and o.get("badAskHidden") is True, "a refused address is said so, with no airport question")
check(o.get("listPost") == [{"code": "GSO"}] and o.get("listMsg") == "Home airport set to GSO.",
      "the airport list still sets the airport")
check(o.get("resetRow") == "", "after a reset the location step shows no address")

print("location/airport checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
