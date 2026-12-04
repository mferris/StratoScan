#!/usr/bin/env python3
"""The browser setup page offers this phone's own position as the radar's
location (#109, 2026-12-04).

Browsers give a position only to a secure page, so the "Use this phone's
location" button shows on the radar's https setup address (window.
isSecureContext with navigator.geolocation) and stays hidden elsewhere, where
the address search is the way, as before. A tap asks for one fix (high
accuracy, about 20 s, a fix up to a minute old); one vaguer than 100 m is
refused with a pointer to the address search; a good one is sent to the
radar as {lat, lon, source: "phone"} and handled exactly as a saved address
is, with the #107 airport question, the tick and the saved row, which then
says "From this phone's location". Refused, unavailable and slow fixes each
get a plain message and send nothing. The position never goes to a geocoder.

This runs the page's main script under node against stand-ins for the page's
own elements and for fetch and navigator.geolocation, once per kind of
browser.

Run: python3 tests/test_setup_page_phone_location.py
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

# ---- static --------------------------------------------------------------------------------
check("phoneLoc" in elements and "hide" in elements["phoneLoc"]["cls"].split(),
      "the phone button's box starts hidden, so a page whose script never runs shows none")
check(elements.get("phoneLocBtn", {}).get("tag") == "BUTTON"
      and re.search(r'id="phoneLocBtn">Use this phone\'s location</button>', html),
      "the button reads \"Use this phone's location\"")
check(re.search(r'<div id="phoneLoc"[^>]*>.*?Stand next to the radar', html, re.S) is not None,
      "with \"Stand next to the radar\" beside it")
check(html.index('id="phoneLoc"') < html.index('id="addrMode"'),
      "offered above the address search")
_start = main.find("// ---- this phone's location (#109")
_phone = main[_start:main.find("\n// ---- ", _start + 1)] if _start >= 0 else ""
check(_phone and "innerHTML" not in _phone and "insertAdjacentHTML" not in _phone,
      "the phone code builds no markup")
check("watchPosition" not in main, "the page takes one fix, never watches the phone")

node = shutil.which("node")
if not node:
    print("skip the page run (no node)")
    print("phone location checks passed" if not fails else "%d FAILED" % fails)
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

const settle = async () => { for (let i = 0; i < 30; i++) await new Promise(r => setImmediate(r)); };

// One page, in one kind of browser. geo: undefined for none, else a stand-in
// whose next answer the test sets.
function page(secure, geo) {
  const els = {};
  for (const id of Object.keys(ELEMENTS)) els[id] = new El(ELEMENTS[id].tag, ELEMENTS[id].cls);
  const document = { getElementById: id => els[id] || null, createElement: t => new El(t.toUpperCase()) };
  const sent = [];
  const answers = {};
  const answer = (path, status, body) => { answers[path] = { status, body }; };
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
  const navigator = { userAgent: 'test' };
  if (geo) navigator.geolocation = geo;
  const window = {
    document, fetch, navigator, setTimeout, clearTimeout, isSecureContext: secure,
    location: { reload() {} }, btoa: s => Buffer.from(s).toString('base64'), console,
  };
  window.window = window;
  const ctx = vm.createContext(window);
  let ran = false, runError = null;
  try { vm.runInContext(MAIN, ctx); ran = ctx.SETUP_RAN === true; } catch (e) { runError = String(e); }
  return { els, sent, answer, ran, runError,
           posts: path => sent.filter(s => s.path === path && s.method === 'POST'),
           shown: id => !els[id].classList.contains('hide') };
}

function fakeGeo() {
  const g = { calls: [], next: null };
  g.getCurrentPosition = (ok, bad, opts) => {
    g.calls.push(opts);
    const n = g.next;
    setImmediate(() => n.error ? bad(n.error) : ok({ coords: n.coords, timestamp: Date.now() }));
  };
  return g;
}

const HOME = { lat: 35.8776, lon: -78.7875 };
const near = [
  { code: 'RDU', name: 'Raleigh-Durham International Airport', country: 'US', distanceNm: 0.1 },
  { code: 'GSO', name: 'Piedmont Triad International Airport', country: 'US', distanceNm: 58.6 },
  { code: 'CLT', name: 'Charlotte Douglas International Airport', country: 'US', distanceNm: 131.2 },
];
function moved(over) {
  return Object.assign({ result: { lat: HOME.lat, lon: HOME.lon, address: null, source: 'phone', readsbRestarted: true },
                         nearestAirports: near, homeAirport: null, airportStale: false, airport: null }, over);
}
async function signIn(p) { p.els.password.value = 'pw'; await p.els.authBtn.onclick(); await settle(); }

const out = {};
(async () => {
  // Kinds of browser: plain http, https without geolocation, the https setup address.
  const insecure = page(false, fakeGeo());
  out.insecureRan = insecure.ran; out.insecureShown = insecure.shown('phoneLoc');
  const noGeo = page(true, undefined);
  out.noGeoRan = noGeo.ran; out.noGeoShown = noGeo.shown('phoneLoc');
  const oddGeo = page(true, {});
  out.oddGeoShown = oddGeo.shown('phoneLoc');

  const geo = fakeGeo();
  const p = page(true, geo);
  out.ran = p.ran; out.runError = p.runError;
  out.secureShown = p.shown('phoneLoc');
  await settle();
  await signIn(p);
  out.askedBeforeTap = geo.calls.length;

  // A good fix, far from the home airport: sent with its source, then the #107 question.
  const FIX = { lat: Math.round((HOME.lat + 0.0012345) * 1e5) / 1e5, lon: Math.round((HOME.lon - 0.0006789) * 1e5) / 1e5 };
  geo.next = { coords: { latitude: HOME.lat + 0.0012345, longitude: HOME.lon - 0.0006789, accuracy: 12 } };
  p.answer('location', 200, moved({
    result: { lat: FIX.lat, lon: FIX.lon, address: null, source: 'phone', readsbRestarted: true },
    homeAirport: { code: 'ORD', name: 'Chicago OHare International Airport', distanceNm: 552.3 },
    airportStale: true }));
  p.sent.length = 0;
  await p.els.phoneLocBtn.onclick();
  out.geoOpts = geo.calls[0] || null;
  out.goodPosts = p.posts('location').map(x => x.body);
  out.goodPaths = p.sent.map(x => x.path);
  out.goodMsg = p.els.locMsg.textContent;
  out.goodRow = p.els.locNow.textContent;
  out.goodTick = p.shown('tickLoc');
  out.goodFields = [p.els.lat.value, p.els.latHemi.value, p.els.lon.value, p.els.lonHemi.value];
  out.goodAskShown = p.shown('airAsk');
  out.goodAskText = p.els.airAskText.textContent;
  out.goodAskLabels = p.els.airAskBtns.children.map(b => b.textContent);
  out.goodNoSwitch = p.posts('airport').length === 0;
  out.btnAfter = [p.els.phoneLocBtn.disabled, p.els.phoneLocBtn.textContent];

  // Saved again untouched from the fields: still from this phone. Typed over: not.
  p.answer('location', 200, moved({ result: { lat: FIX.lat, lon: FIX.lon, address: null, source: 'phone' } }));
  p.sent.length = 0;
  await p.els.locBtn.onclick();
  out.resaveBody = p.posts('location')[0].body;
  p.els.lat.value = String(HOME.lat + 0.01); p.els.lat.fire('input');
  p.answer('location', 200, moved({ result: { lat: HOME.lat + 0.01, lon: 0, address: null, source: null } }));
  p.sent.length = 0;
  await p.els.locBtn.onclick();
  out.typedBody = p.posts('location')[0].body;
  out.typedRow = p.els.locNow.textContent;

  // A vague fix: refused, nothing sent.
  geo.next = { coords: { latitude: HOME.lat, longitude: HOME.lon, accuracy: 250.4 } };
  p.sent.length = 0;
  await p.els.phoneLocBtn.onclick();
  out.vagueSent = p.sent.length;
  out.vagueMsg = p.els.locMsg.textContent;
  out.vagueErr = p.els.locMsg.className;
  // Kilometres out, as with Precise Location off: said so (#109, 2026-12-04).
  geo.next = { coords: { latitude: HOME.lat, longitude: HOME.lon, accuracy: 2400 } };
  p.sent.length = 0;
  await p.els.phoneLocBtn.onclick();
  out.roughSent = p.sent.length;
  out.roughMsg = p.els.locMsg.textContent;
  // Exactly 100 m is enough; no accuracy at all is not.
  geo.next = { coords: { latitude: HOME.lat, longitude: HOME.lon, accuracy: 100 } };
  p.answer('location', 200, moved({}));
  p.sent.length = 0;
  await p.els.phoneLocBtn.onclick();
  out.edgePosts = p.posts('location').length;
  geo.next = { coords: { latitude: HOME.lat, longitude: HOME.lon } };
  p.sent.length = 0;
  await p.els.phoneLocBtn.onclick();
  out.noAccSent = p.sent.length;

  // Refused, unavailable, too slow: a plain message each, nothing sent, button back.
  for (const [k, code] of [['denied', 1], ['unavailable', 2], ['timeout', 3]]) {
    geo.next = { error: { code, message: 'x' } };
    p.sent.length = 0;
    await p.els.phoneLocBtn.onclick();
    out[k] = { sent: p.sent.length, msg: p.els.locMsg.textContent, cls: p.els.locMsg.className,
               btn: [p.els.phoneLocBtn.disabled, p.els.phoneLocBtn.textContent] };
  }

  // The radar refuses the source (an older radar): said so, no airport question.
  geo.next = { coords: { latitude: HOME.lat, longitude: HOME.lon, accuracy: 8 } };
  p.answer('location', 400, { error: { code: 'bad_source', message: 'This radar does not know where that location came from. Update the app, then try again.' } });
  await p.els.phoneLocBtn.onclick();
  out.refusedMsg = p.els.locMsg.textContent;
  out.refusedAskHidden = !p.shown('airAsk');

  // What status says is shown as text.
  const rows = {};
  for (const [k, loc] of [
      ['phone', { lat: HOME.lat, lon: HOME.lon, address: null, source: 'phone' }],
      ['both', { lat: HOME.lat, lon: HOME.lon, address: '1 Example Street', source: 'phone' }],
      ['other', { lat: HOME.lat, lon: HOME.lon, address: null, source: '<b>gps</b>' }],
      ['none', { lat: HOME.lat, lon: HOME.lon, address: null, source: null }]]) {
    const q = page(true, fakeGeo());
    q.answer('status', 200, { steps: {}, location: loc });
    await settle(); await signIn(q);
    rows[k] = q.els.locNow.textContent;
    if (k === 'phone') {
      q.answer('location', 200, moved({}));
      await q.els.locBtn.onclick();
      out.statusResave = q.posts('location')[0].body;
    }
  }
  out.rows = rows;
  out.markup = innerHTMLs.some(h => h.indexOf('gps') >= 0);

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

check(o.get("ran") is True and o.get("insecureRan") is True and o.get("noGeoRan") is True,
      "the main script runs to its last line in every kind of browser")
check(o.get("insecureShown") is False, "on plain http the phone button stays hidden")
check(o.get("noGeoShown") is False and o.get("oddGeoShown") is False,
      "and on a secure page without geolocation")
check(o.get("secureShown") is True, "on the https setup address it shows")
check(o.get("askedBeforeTap") == 0, "the phone is not asked for its position before the tap")

check(o.get("geoOpts") == {"enableHighAccuracy": True, "timeout": 20000, "maximumAge": 60000},
      "one high-accuracy fix, 20 s to find it, up to a minute old")
lat, lon = round(35.8776 + 0.0012345, 5), round(-78.7875 - 0.0006789, 5)
check(o.get("goodPosts") == [{"lat": lat, "lon": lon, "source": "phone"}],
      "a good fix is sent as {lat, lon, source: \"phone\"}, rounded to 5 places, with no address")
check(o.get("goodPaths") == ["location"], "and to nothing else: no geocoder, no other call")
shown_at = "%.4f°N, %.4f°W" % (lat, -lon)
check(o.get("goodMsg") == "Saved. Receiver restarted. (%s)" % shown_at,
      "saved, as a saved address says")
check(o.get("goodRow") == "Saved: %s · From this phone's location" % shown_at,
      "the row says the location is from this phone")
check(o.get("goodTick") is True, "the location tick shows")
check(o.get("goodFields") == [str(lat), "N", str(-lon), "W"],
      "the fields show the position sent, unsigned, with hemispheres")
check(o.get("goodAskShown") is True and o.get("goodNoSwitch") is True
      and o.get("goodAskText", "").startswith("Your home airport ORD is 552 nm away.")
      and o.get("goodAskLabels", [None])[-1] == "Keep ORD",
      "the #107 airport question follows, switching nothing on its own")
check(o.get("btnAfter") == [False, "Use this phone's location"], "the button is back after")

check(o.get("resaveBody") == {"lat": lat, "lon": lon, "source": "phone"},
      "saved again untouched from the fields, it is still from this phone")
b = o.get("typedBody") or {"source": 1}
check("source" not in b and "address" not in b, "typed over, it goes with no source")
check(o.get("typedRow", "").startswith("Saved: ") and "phone" not in o.get("typedRow", ""),
      "and the row no longer says phone")

check(o.get("vagueSent") == 0, "a fix vaguer than 100 m sends nothing")
check("250 m" in o.get("vagueMsg", "") and "address" in o.get("vagueMsg", "")
      and "err" in o.get("vagueErr", ""),
      "and says how vague it was, pointing to the address search")
check("Precise Location" not in o.get("vagueMsg", "x"), "a few hundred metres out says nothing of Precise Location")
check(o.get("roughSent") == 0 and "Precise Location" in o.get("roughMsg", "")
      and "address" in o.get("roughMsg", ""),
      "kilometres out sends nothing and points to Precise Location, then the address search")
check(o.get("edgePosts") == 1, "a fix to within 100 m is used")
check(o.get("noAccSent") == 0, "a fix with no accuracy is not")

for k, word in (("denied", "did not allow"), ("unavailable", "could not find"),
                ("timeout", "too long")):
    v = o.get(k) or {}
    check(v.get("sent") == 0 and word in v.get("msg", "") and "address" in v.get("msg", "")
          and "err" in v.get("cls", "") and v.get("btn") == [False, "Use this phone's location"],
          "%s: a plain message pointing to the address search, nothing sent" % k)
check(o.get("refusedMsg", "").startswith("This radar does not know where that location came from")
      and o.get("refusedAskHidden") is True,
      "a radar that refuses the source says so, with no airport question")

rows = o.get("rows") or {}
check(rows.get("phone") == "Saved: 35.8776°N, 78.7875°W · From this phone's location",
      "status with source phone shows \"From this phone's location\"")
check(o.get("statusResave") == {"lat": 35.8776, "lon": -78.7875, "source": "phone"},
      "and saving that untouched keeps the source")
check(rows.get("both") == "Saved: 35.8776°N, 78.7875°W · 1 Example Street", "an address wins")
check(rows.get("other") == "Saved: 35.8776°N, 78.7875°W" and o.get("markup") is False,
      "an unknown source shows the coordinates alone, and is never markup")
check(rows.get("none") == "Saved: 35.8776°N, 78.7875°W", "no source, coordinates alone")

print("phone location checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
