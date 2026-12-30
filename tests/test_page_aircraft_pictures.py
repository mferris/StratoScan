#!/usr/bin/env python3
"""The radar page's aircraft pictures when there is no photo of the aircraft (#216).

In order: a planespotters photo of this aircraft; else a picture of its type
from the table the page carries (AIRCRAFT_ART, copied from shared/ by
scripts/aircraft-art.py), marked as the type on the picture, in its alt text
and in its credit; else a drawn outline of its kind, named for a screen
reader and captioned as a drawing.

The page's own functions run under node with stand-ins for the panel: the
kind rule against every case in tests/fixtures/aircraft-kinds.json (the
app's copy is held to the same cases), and the panel on the kiosk, a browser
at home and the public page.

Run: python3 tests/test_page_aircraft_pictures.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text(encoding="utf-8")
cases = json.loads((ROOT / "tests" / "fixtures" / "aircraft-kinds.json").read_text(encoding="utf-8"))
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def function(name):
    m = re.search(r"^function %s\(.*?^\}\n" % re.escape(name), html, re.M | re.S)
    return m.group(0) if m else ""


start = html.index("// >>> aircraft-art")
end = html.index("// <<< aircraft-art")
art = html[start:end]
names = ["aircraftKind", "pictureSubject", "kindOfAircraft", "withArticle", "typePhotoOf",
         "outlineSvg", "showDrawing", "creditHtml", "showTypePhoto", "esc", "typeCodeOf",
         "markKind", "licenceHref", "licenceText", "licenceHtml", "networkTypeCode"]
funcs = {n: function(n) for n in names}
check(html.count("netTypeCode: networkTypeCode(a.type ?? a.t)") == 2, "a network aircraft's type is kept, near the radar or where the map is panned to")
m = re.search(r"^const LICENCE_HOSTS = \[.*?\];\n", html, re.M | re.S)
check(bool(m), "the page lists the hosts a licence link may go to")
licence_hosts = m.group(0) if m else ""
for want in (r"^const TYPE_KIND = .*\n", r"^const callsignIcao = .*\n"):
    m = re.search(want, html, re.M)
    check(bool(m), "the page has %s" % want)
    licence_hosts += m.group(0) if m else ""
check(all(funcs.values()), "the page has every picture function: %s" % [n for n, f in funcs.items() if not f])
check("PLACEHOLDER_PHOTO_SVG" not in html and "M21 16v-2l-8-5V3.5" not in html,
      "the one generic Material Icons glyph is gone: every outline is the project's own")
check("lookupStockPhoto" not in html and "/photo/type?q=" not in html,
      "the live search for a type's picture by its name is gone")
loader = html[html.index("async function loadDetailPhoto(hex)"):]
loader = loader[:loader.index("\n}\n")]
check(loader.count("showTypePhoto(hex, photoEl)") == 2,
      "no planespotters photo, or no answer from them: the type photo, else the drawing")

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = art + "\n" + licence_hosts + "\n".join(funcs.values()) + r"""
const cases = JSON.parse(process.argv[process.argv.length - 1]);
const out = { kinds: [] };
for (const c of cases) out.kinds.push(aircraftKind(c.in));
const AIRLINES = { DAL: {}, EJA: {} };
out.marks = () => [[{ category: 'A2' }, 'DAL'], [{}, 'DAL'], [{ category: 'A2' }, 'EJA'], [{ category: 'A2', typeCode: 'C56X' }, 'DAL'], [{ category: 'A2' }, null], [{ typeDesc: 'L2T' }, 'DAL'], [{ typeCode: 'V22', typeDesc: 'R2T' }, null], [{}, 'TST']].map(([p, a]) => markKind(p, 'a00009', a));

// The panel's stand-ins: one photo frame, the maps of aircraft, the flags.
let IS_KIOSK = false, ON_DEVICE = false, networkPublic = false, detailPanelHex = null;
const planes = new Map(), ghostTracks = new Map();
function militaryOperator(hex) { return hex === 'ae0001' ? 'US' : null; }
class El {
  constructor(sel, attrs) { this.sel = sel; this.attrs = attrs || {}; this.handlers = {}; this.removed = false; this.log = []; }
  addEventListener(k, f) { this.handlers[k] = f; }
  getAttribute(k) { return this.attrs[k]; }
  set src(v) { this.log.push('src'); this.attrs.src = v; } get src() { return this.attrs.src; }
  set referrerPolicy(v) { this.log.push('referrerPolicy=' + v); this.attrs.referrerpolicy = v; }
  get referrerPolicy() { return this.attrs.referrerpolicy; }
  remove() { this.removed = true; }
}
const frame = {
  _html: '', style: {}, kids: {},
  set innerHTML(v) {
    this._html = v; this.kids = {};
    for (const [sel, cls] of [['img.dp-type-photo', 'dp-type-photo'], ['img.dp-photo-qr', 'dp-photo-qr']]) {
      const m = v.match(new RegExp('<img class="' + cls + '"[^>]*src="([^"]*)"'));
      const rp = v.match(new RegExp('<img class="' + cls + '"[^>]*referrerpolicy="([^"]*)"'));
      if (m) this.kids[sel] = new El(sel, { src: m[1].replace(/&amp;/g, '&'), referrerpolicy: rp ? rp[1] : undefined });
    }
    if (v.includes('class="dp-scan"')) this.kids['.dp-scan'] = new El('.dp-scan');
  },
  get innerHTML() { return this._html; },
  querySelector(sel) { return this.kids[sel] || null; },
  contains(el) { return Object.values(this.kids).includes(el); },
};

function show(hex, flags) {
  ({ IS_KIOSK, ON_DEVICE, networkPublic } = flags);
  detailPanelHex = hex;
  showTypePhoto(hex, frame);
  return frame;
}
const types = AIRCRAFT_ART.typePhotos.types;
const code = Object.keys(types).find(c => !types[c].family);
out.marks = out.marks();
planes.set('a12345', { hex: 'a12345', typeCode: code, typeLabel: 'Some type label', typeDesc: 'L1P', wtc: 'L', category: 'A1' });
planes.set('a00002', { hex: 'a00002', typeCode: 'ZZZZ', typeLabel: 'Gulfstream G650', typeDesc: 'L2J', wtc: 'M', category: 'A2' });
planes.set('a00003', { hex: 'a00003', typeCode: null, typeLabel: null, typeDesc: null, wtc: null, category: null });
ghostTracks.set('a00004', { hex: 'a00004', typeCode: code, typeLabel: 'From the network', typeDesc: null, wtc: null, category: null });

const home = show('a12345', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false });
out.code = code; out.entry = types[code];
out.home = { html: home.innerHTML, src: home.kids['img.dp-type-photo'].src, qr: !!home.kids['img.dp-photo-qr'] };
// The radar could not give it: a browser at home asks Wikimedia itself.
home.kids['img.dp-type-photo'].handlers.error();
out.homeRetry = home.kids['img.dp-type-photo'] ? home.kids['img.dp-type-photo'].src : null;
out.homeRetryLog = home.kids['img.dp-type-photo'].log;
out.homeRetryPolicy = home.kids['img.dp-type-photo'].referrerPolicy;
home.kids['img.dp-type-photo'].handlers.error();
out.homeGaveUp = home.innerHTML.includes('drawing (no photo)');

const kiosk = show('a12345', { IS_KIOSK: true, ON_DEVICE: true, networkPublic: false });
out.kiosk = { html: kiosk.innerHTML, src: kiosk.kids['img.dp-type-photo'].src, qr: kiosk.kids['img.dp-photo-qr'] && kiosk.kids['img.dp-photo-qr'].src };
kiosk.kids['img.dp-photo-qr'].handlers.error();
out.kioskQrGone = kiosk.kids['img.dp-photo-qr'].removed && kiosk.kids['.dp-scan'].removed;
kiosk.kids['img.dp-type-photo'].handlers.error();
out.kioskGaveUp = kiosk.innerHTML.includes('drawing (no photo)');

const pub = show('a12345', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: true });
out.pub = { html: pub.innerHTML, src: pub.kids['img.dp-type-photo'].src, qr: !!pub.kids['img.dp-photo-qr'] };

out.ghost = show('a00004', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML;
// A ghost the database does not know: the network's own type code ("t").
ghostTracks.set('a00005', { hex: 'a00005', type: code.toLowerCase(), netTypeCode: networkTypeCode(code.toLowerCase()),
                            typeCode: null, typeLabel: null, typeDesc: null, wtc: null, category: null });
out.netGhost = show('a00005', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML;
out.netCodes = ['c172', ' B738 ', 'mlat_x', 'A3', 'TOOLONG', '', null, 42, 'B7-8'].map(networkTypeCode);
// An OGL picture, and licence pages on hosts that are not on the list.
const ogl = Object.keys(types).find(c => /^OGL/.test(types[c].licence));
out.ogl = ogl ? { home: (planes.set('a00006', { hex: 'a00006', typeCode: ogl }), show('a00006', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML),
                  kiosk: show('a00006', { IS_KIOSK: true, ON_DEVICE: true, networkPublic: false }).innerHTML,
                  url: types[ogl].licenceUrl } : null;
out.hrefs = ['https://creativecommons.org/licenses/by/4.0', 'http://creativecommons.org/licenses/by/4.0',
             'https://evil.example.com/licenses/by/4.0', 'javascript:alert(1)', 'https://creativecommons.org.example.com/',
             'https://www.nationalarchives.gov.uk/doc/open-government-licence/version/1/', 'https://nationalarchives.gov.uk/x',
             'https://commons.wikimedia.org/wiki/Commons:Copyright_tags/Public_domain', 'https://user@creativecommons.org/',
             'https://creativecommons.org:8443/', '', null].map(licenceHref);
IS_KIOSK = false;
out.badLink = licenceHtml({ licence: 'CC BY 4.0', licenceUrl: 'https://evil.example.com/by/4.0' });
out.jet = show('a00002', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML;
out.nothing = show('a00003', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML;
out.fighter = (planes.set('ae0001', { hex: 'ae0001', typeCode: 'XXXX', typeLabel: null, typeDesc: 'L1J', wtc: 'M', category: null }),
               show('ae0001', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: false }).innerHTML);
// A panel that moved on before the picture failed is left alone.
const stale = show('a12345', { IS_KIOSK: false, ON_DEVICE: false, networkPublic: true });
const staleImg = stale.kids['img.dp-type-photo'];
detailPanelHex = 'a00002';
const before = stale.innerHTML;
staleImg.handlers.error();
out.staleKept = stale.innerHTML === before;
out.labels = Object.fromEntries(Object.entries(AIRCRAFT_ART.outlines).map(([k, v]) => [k, v.label]));
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js, json.dumps(cases)], capture_output=True, text=True)
    if r.returncode != 0:
        check(False, "the page's picture code runs under node: %s" % r.stderr[-800:])
    else:
        o = json.loads(r.stdout)
        wrong = [(c["row"], c["in"], c["kind"], got) for c, got in zip(cases, o["kinds"]) if got != c["kind"]]
        check(not wrong, "aircraftKind gives the fixture's kind for all %d cases%s"
              % (len(cases), "" if not wrong else ": %s" % wrong[:3]))
        e, code = o["entry"], o["code"]
        h = o["home"]
        credit = "%s · type photo, not this aircraft · Photo: %s" % (e["title"], e["artist"])
        esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
        lic_link = '<a href="%s" target="_blank" rel="noopener noreferrer license">%s</a>' % (esc(e["licenceUrl"]), esc(e["licence"]))
        check('<div class="dp-photo-badge">Type photo</div>' in h["html"], "a type photo carries a Type photo badge")
        article = "an" if re.match(r"[aeiou]", e["title"], re.I) else "a"
        check('alt="%s"' % esc("Type photo of %s %s, not this aircraft" % (article, e["title"])) in h["html"],
              "its alt text says it is the type, not this aircraft")
        check(esc(credit) in h["html"] and 'href="%s"' % esc(e["page"]) in h["html"],
              "in a browser its credit names the type and author, linked to the file page")
        check(lic_link in h["html"] and "%s · Wikimedia Commons" % lic_link in h["html"],
              "in a browser the licence is a second link, to the licence's own page, then Commons")
        check(re.search(r'<img class="dp-type-photo" referrerpolicy="no-referrer" src=', h["html"]),
              "the type photo sends no Referer (the policy comes before its address)")
        check(o["homeRetryPolicy"] == "no-referrer" and o["homeRetryLog"][:2] == ["referrerPolicy=no-referrer", "src"],
              "falling back to Wikimedia, a browser at home still sends no Referer: set before the address")
        check(h["src"] == "/photo/type?code=" + code and not h["qr"],
              "a browser at home loads it through the radar, with no QR code")
        check(o["homeRetry"] == e["thumb"] and o["homeGaveUp"],
              "if the radar cannot give it, Wikimedia's own copy; if that fails too, the drawing")
        k = o["kiosk"]
        check(k["src"] == "/photo/type?code=" + code and k["qr"] == "/photo/type-qr?code=" + code,
              "the kiosk loads it through the radar, with a QR code of its Commons page")
        check(esc(credit) in k["html"] and "<a " not in k["html"] and "SCAN FOR THE PHOTO" in k["html"]
              and "%s · %s · Wikimedia Commons" % (esc(credit), esc(e["licence"])) in k["html"],
              "on the kiosk the credit and licence are plain text, beside the QR code")
        check('referrerpolicy="no-referrer"' in k["html"] and 'referrerpolicy="no-referrer"' in o["pub"]["html"],
              "the kiosk and the public page send no Referer for it either")
        check(o["kioskQrGone"] and o["kioskGaveUp"],
              "no QR code from the radar leaves the credit alone; no picture from it, the drawing")
        p = o["pub"]
        check(p["src"] == e["thumb"] and not p["qr"] and p["src"].startswith("https://thumb.wikimedia.org/"),
              "the public page, which cannot reach /photo, loads the thumbnail from Wikimedia itself")
        check("Type photo" in o["ghost"] and "/photo/type?code=" + code in o["ghost"],
              "an aircraft only the network sees gets its type photo too")
        check("Type photo" in o["netGhost"] and "/photo/type?code=" + code in o["netGhost"],
              "a network aircraft the database does not know uses the network's type code, as the app does")
        check(o["netCodes"] == ["C172", "B738", None, "A3", None, None, None, None, None],
              "only a 2-4 letter-and-digit network type code is taken, uppercased")
        check("netTypeCode: networkTypeCode(a.type" in html, "the ghost record keeps the network's type code")
        OGL = "Contains public sector information licensed under the Open Government Licence v1.0"
        if o["ogl"]:
            check('<a href="%s" target="_blank" rel="noopener noreferrer license">%s</a>' % (esc(o["ogl"]["url"]), OGL) in o["ogl"]["home"],
                  "an OGL picture carries the OGL statement, linked to the licence, in a browser")
            check(OGL in o["ogl"]["kiosk"] and "<a " not in o["ogl"]["kiosk"], "and as plain text on the kiosk")
        else:
            check(False, "the table has an OGL picture to test")
        hr = o["hrefs"]
        check(hr[0] == "https://creativecommons.org/licenses/by/4.0" and hr[5] and hr[6] and hr[7]
              and hr[1] is None and hr[2] is None and hr[3] is None and hr[4] is None
              and hr[8] is None and hr[9] is None and hr[10] is None and hr[11] is None,
              "a licence link is https on creativecommons.org, commons.wikimedia.org or nationalarchives.gov.uk only")
        check(o["badLink"] == "CC BY 4.0", "a licence page elsewhere is shown as text, with no link")
        bj = o["labels"]["business_jet"]
        check('role="img"' in o["jet"] and 'aria-label="Drawing of a business jet. No photo of this aircraft or its type."' in o["jet"],
              "no picture of the type: the drawing of its kind, named for a screen reader")
        check("Gulfstream G650 · drawing (no photo)" in o["jet"], "captioned with its type, as a drawing")
        unk = o["labels"]["unknown"]
        check("%s · drawing (no photo)" % unk in o["nothing"]
              and "Drawing of an aircraft of unknown kind. No photo" in o["nothing"],
              "nothing known at all: the unknown outline, captioned with its kind")
        check("Drawing of a military jet." in o["fighter"], "a jet from a military address block draws as a military jet")
        check(o["marks"] == ["airliner_narrow", "airliner_narrow", "business_jet", "business_jet", "business_jet", "turboprop", "helicopter", "unknown"],
          "the map's marks, the app's rule: an airline's flight of no known type is an airliner, a charter's is not: %s" % o["marks"])
    check(o["staleKept"], "a picture failing after the panel moved on changes nothing")

print("page aircraft picture checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
