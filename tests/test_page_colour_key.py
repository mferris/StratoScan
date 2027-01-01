#!/usr/bin/env python3
"""The radar page's map key: what the colors and marks on the map mean (#222).

The key is a legend to the colors of the aircraft's tags. The page draws a
small key inside the circle at the lower left, folded to a chip with the four
altitude colors until a tap or click opens it. It lists what this page draws,
and only what it draws now:

- the altitude bands, from ALT_BANDS, the table altColor itself reads, in
  the theme's own colors, with the heights written out exactly;
- an unknown altitude (gray), which the page draws apart from the ground;
- the ring round an aircraft landing or taking off;
- the network's half-filled marks and dashed trails, only while some are drawn (never on
  the public page);
- the airline badge, while a tag with one is shown;
- the three colors of turbulence ahead, while a band is on the dial;
- the following ring, only while an aircraft is followed, as a ring, in the
  page's own follow color (--follow), the app's Palette.follow in every
  theme and no altitude's color in any.

While an aircraft is followed the open card goes up off its tag, blip and
reticle, but never with its top past the dial's middle; with no such place
it folds back to the chip while that lasts, the open choice kept.

It sits right of the zoom, home and lock buttons, placed from their pixel
sizes, is a 48px place to tap like them, reads button first, and tags keep
off it (tagClearOf).

The page never draws a hollow mark, so the key never says "hollow".

The page's own functions run under node with stand-ins for the key's
elements and for storage, in every theme the stylesheet defines. The bands'
heights and colors are held to the app's Palette.swift too.

Run: python3 tests/test_page_colour_key.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text(encoding="utf-8")
swift = (ROOT / "ios" / "StratoScan" / "Theme" / "Palette.swift").read_text(encoding="utf-8")
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def between(start, end):
    if start not in html or end not in html:
        return ""
    a = html.index(start)
    return html[a:html.index(end, a)]


def line(pattern):
    m = re.search(pattern, html, re.M)
    return m.group(0) if m else ""


# ---- The themes' colors, from the stylesheet --------------------------------
style = html[html.index("<style>"):html.index("</style>")]
VARS = ["low", "mid", "high", "ground", "taxi", "ghost", "sweep", "airport-highlight", "follow"]


def block_vars(head):
    i = style.index(head)
    body = style[i:style.index("}", i)]
    return {k: v.strip().lower() for k, v in re.findall(r"--([a-z-]+):\s*([^;]+);", body)}


root = block_vars(":root {")
themes = {"classic": {k: root[k] for k in VARS}}
for key in re.findall(r'^  html\[data-theme="([a-z]+)"\] \{', style, re.M):
    own = block_vars('html[data-theme="%s"] {' % key)
    themes[key] = {k: own.get(k, root[k]) for k in VARS}
themes_js = html[html.index("const THEMES = ["):]
page_theme_keys = re.findall(r"\{ key: '([a-z]+)', label:", themes_js[:themes_js.index("];")])
check(sorted(themes) == sorted(page_theme_keys) and len(themes) == 4,
      "every theme in THEMES has its colors in the stylesheet: %s" % sorted(themes))

# ---- Static checks -----------------------------------------------------------
bands = between("const ALT_LOW_TOP_FT", "// Blip size as a second altitude cue")
ui = between("// ---- The map key (#222)", "function findPlaneAtStagePoint(")
check(bool(bands) and "function altColor(alt) { return COLORS[altBand(alt).color]; }" in bands,
      "altColor colors the map from the same ALT_BANDS the key lists")
check(html.count("function altColor(") == 1, "there is one altColor")
check(bool(ui), "the page has the map key's code")

markup = line(r'^  <div id="mapKey">.*$')
check('<button type="button" id="mapKeyBtn"' in markup and 'aria-expanded="false"' in markup
      and 'aria-controls="mapKeyCard"' in markup, "the key opens from a real button that says whether it is open")
check(0 <= markup.find('id="mapKeyBtn"') < markup.find('id="mapKeyCard"'),
      "the button comes first in the markup, so a screen reader meets it before the rows")
check(re.search(r'<div id="mapKeyCard"[^>]*\bhidden\b', markup) is not None and '<ul id="mapKeyList">' in markup,
      "the rows are a list in a card, folded at first")
head = re.search(r'<h2 class="mk-head" id="mapKeyHead">([^<]*)</h2>', markup)
check(head is not None and head.group(1) == "What the colors and marks mean"
      and 'aria-labelledby="mapKeyHead"' in markup, "the card's heading is a real heading, and names it")
check('<li class="mk-head"' not in html and '<li class="mk-note"' not in html, "the heading and note are not list items")
check('aria-hidden="true"' in markup and 'aria-label="Color key"' in markup and ">Key</button>" in markup,
      "the chip's color dots are left out for a screen reader; the button is the Color key, as in the app")
check(not re.search(r"\son[a-z]+=", markup), "no inline handlers (the public page's script policy)")
check("#mapKey" in line(r"^const OVERLAY_CONTROLS = .*$"),
      "a tap on the key never picks the aircraft under it, and a press there never drags the map")
hide = line(r"^  \.stage:has\(.*\) > #mapKey \{$")
for panel in ["#settingsPanel.show", "#detailPanel.show", "#emptySky.show", "#nightDim.on",
              "#onboard.show", "#obWifi.show", "#kbd.show"]:
    check(panel in hide, "the key steps aside for %s" % panel)
status = html[html.index("function updateStatus() {"):]
status = status[:status.index("\n}\n")]
check("syncMapKey();" in status, "the key is brought up to date with each redraw of the map")
css = between("  #mapKey {", "  #mapKeyBtn {")
keycss = between("  #mapKey {", "  /* Out of the way, not lifted over them")
check("flex-direction: column-reverse;" in css, "the open card is drawn above the button")
check("bottom: 18%;" in css, "the key sits low on the left, inside the circle")


def px_rule(sel, prop):
    m = re.search(r"^  %s\s*\{[^}]*?\b%s:\s*([^;]+);" % (re.escape(sel), prop), style, re.M)
    return m.group(1).strip() if m else ""


# Home and the lock: left calc(5% + Apx), Bpx wide. The key's left edge is
# max(18%, calc(5% + Cpx)): on any stage it starts past their right edge.
home_left = re.search(r"calc\(5% \+ (\d+)px\)", px_rule("#homeBtn", "left"))
lock_left = re.search(r"calc\(5% \+ (\d+)px\)", px_rule("#lockBtn", "left"))
ctrl_w = re.search(r"(\d+)px", px_rule("#zoomInBtn, #zoomOutBtn, #homeBtn, #lockBtn, #eyeBtn, #findBtn", "width"))
key_left = re.search(r"left: max\((\d+)%, calc\(5% \+ (\d+)px\)\);", css)
check(bool(home_left and lock_left and ctrl_w and key_left), "home, lock and the key are placed in pixels from 5%")
if home_left and lock_left and ctrl_w and key_left:
    right = max(int(home_left.group(1)), int(lock_left.group(1))) + int(ctrl_w.group(1))
    for stage_px in (360, 480, 600, 800, 877, 1080):
        left = max(int(key_left.group(1)) / 100 * stage_px, 0.05 * stage_px + int(key_left.group(2)))
        check(left >= 0.05 * stage_px + right + 8,
              "a %dpx stage: the key starts at %.0fpx, clear of home and the lock (they end at %.0fpx)"
              % (stage_px, left, 0.05 * stage_px + right))
btn = between("  #mapKeyBtn {", "  #mapKeyBtn::before {")
zoom_h = re.search(r"(\d+)px", px_rule("#zoomInBtn, #zoomOutBtn, #homeBtn, #lockBtn, #eyeBtn, #findBtn", "height"))
key_h = re.search(r"min-height: (\d+)px;", btn)
check(bool(zoom_h and key_h) and int(key_h.group(1)) >= int(zoom_h.group(1)) >= 44,
      "the chip is as tall a place to tap as zoom and home: %s" % (key_h.group(1) if key_h else None))
card = between("  #mapKeyCard {", "  #mapKeyCard[hidden]")
check(re.search(r"max-width: min\(250px, \d+vmin\);", card) is not None and "clamp(" in card,
      "the open card is sized by the stage (100vmin), and its words with it")
check("text-dim" not in keycss, "the chip's label, the heading and the note are in the text color, not the dim one")
check("mk-sw.arrow {" in keycss and "stroke: var(--text)" in keycss and "--ghost" not in keycss, "the network's swatch is its arrow, in the text color")
check("#mapKeyList .mk-sw.dot { box-shadow:" in keycss, "every dot is ringed, so a dim one (altitude unknown) shows")
check(re.search(r"\.mk-sw\.(ring|dashed) \{ border: 2\.5px", keycss) is not None, "rings and dashes thick enough to read")
small = between("  @media (max-width: 760px), (max-height: 760px) {", "  /* Out of the way, not lifted over them")
check("#mapKey.open { flex-direction: row; align-items: flex-end; }" in small and ".mk-note { display: none; }" in small,
      "under 760px the open card opens beside the chip, below the middle, and drops its note")
# On a stage of 760px and up the card, above the chip, ends left of the middle.
mw = re.search(r"max-width: min\((\d+)px, (\d+)vmin\);", card)
if key_left and mw:
    for stage_px in (760, 800, 877, 1080):
        left = max(int(key_left.group(1)) / 100 * stage_px, 0.05 * stage_px + int(key_left.group(2)))
        right = left + min(int(mw.group(1)), int(mw.group(2)) / 100 * stage_px)
        check(right < stage_px / 2, "a %dpx stage: the open card ends at %.0fpx, left of the middle (%dpx)" % (stage_px, right, stage_px / 2))
# Tags keep off the key (#222): the key's rectangle is a wall to both kinds of tag.
dp = html[html.index("function drawPlanes(dt) {"):]
dp = dp[:dp.index("\n}\n")]
check("[mapKeyBtnBoxEl, squeezed ? null : mapKeyCardBoxEl].map(el => el ? keyBox(el) : null)" in dp and "getBoundingClientRect()" in dp and dp.count("offKey(p, ") == 1,
      "every tag but the followed one is moved off the key's chip and its open card")
check("const { x: lx, y: ly } = followSpot(p);" in dp and "{ ...followSpot(followedP), w: followedP.labelW, h: followedP.labelH }," in dp
      and "{ x: followedP.anchorX - reach, y: followedP.anchorY - reach, w: 2 * reach, h: 2 * reach }," in dp
      and "raise = mapKeyCardRaise(card, avoid, LABEL_MARGIN, CY * scale);" in dp
      and "mapKeyCardBoxEl.style.transform = raise ? `translateY(${-Math.round(raise)}px)` : '';" in dp,
      "the followed tag keeps its spot beside its blip; the open card goes up off it, its blip and reticle, "
      "its top never past the dial's middle")
check("setMapKeyCardSqueezed(squeezed);" in dp and "const squeezed = raise === null;" in dp,
      "with no such place the card folds back to the chip, and tags no longer keep off it")
reticle = html[html.index("function drawReticle("):]
reticle = reticle[:reticle.index("ctx.restore();")]
reach = re.search(r"const reach = \((\d+) \+ \d+\) \* scale;", dp)
outer = re.search(r"strokeRing\(x, y, (\d+) \+ (\d+) \* pulse,", reticle)
mark_k = float(re.search(r"const MARK_K = ([\d.]+);", html).group(1))
check(bool(reach) and bool(outer) and (int(outer.group(1)) + int(outer.group(2))) * mark_k <= int(reach.group(1)),
      "the card keeps off the whole reticle, at the top of its pulse")
rv = (ROOT / "ios/StratoScan/Views/RadarView.swift").read_text()
check("let inner = 20 * s" in rv and "(25 + 3 * CGFloat(pulse)) * uiScale" in rv and "watchRingPt: CGFloat { 16 * uiScale }" in rv and "(inner + 7 * s)" in rv
      and "strokeRing(x, y, 20, 2, opacity" in reticle and outer.groups() == ("25", "3") and "lineTo(x + 27 * MARK_K" in reticle
      and "strokeRing(x, y, 16, 1.5, 1, COLORS.follow)" in html and "now.timeIntervalSinceReferenceDate * 2 * .pi / 1.6" in rv and "performance.now() / 1600 * 2 * Math.PI" in reticle,
      "the rings round a followed and a tracked aircraft are the app's, size for size")
check(dp.count("placed.push({ x: lx, y: ly, w: p.labelW, h: p.labelH });") == 2 and "stageRect.height, placed, dial)" in dp
      and "const dial = { cx: cxScaled, cy: cyScaled, r: boundRadiusScaled };" in dp,
      "a tag moved off the key keeps off the tags already placed and inside the dial")
check("mapKeyBadges = badges;" in dp and dp.count("if (hasAirlineBadge(p)) badges = true;") == 2
      and "p.airlineLabel) badges" not in dp, "the badge row follows the airline badges shown")
hab = line(r"^  return !!p\.airlineIcao && .*$")
check(hab == "  return !!p.airlineIcao && ![PRIVATE_LABEL, OTHER_LABEL, ACQUIRING_LABEL].includes(p.airlineLabel);",
      "a real airline's badge: not the private-aircraft, other-operator, identifying or military label")
# Only the chip and the open card take a tap; the key's empty box passes it on.
check("pointer-events: none;" in css and "  #mapKeyBtn, #mapKeyCard { pointer-events: auto; }" in keycss,
      "a tap in the key's empty space reaches the aircraft; only the chip and the card take one")
check("hollow" not in (bands + ui).lower(), "no hollow row: the page never draws a hollow mark")

# ---- The app draws the same bands --------------------------------------------
check(re.search(r"midFromFt: Double = 10_?000\b", swift) is not None
      and re.search(r"highFromFt: Double = 25_?000\b", swift) is not None,
      "the app changes color at 10,000 and 25,000 ft, as the page does")
check("ALT_LOW_TOP_FT = 10000;" in bands and "ALT_MID_TOP_FT = 25000;" in bands,
      "the page changes color at 10,000 and 25,000 ft")
swift_ids = {"daylight": "daylight", "classic": "classic", "highcontrast": "highContrast", "radar": "radar"}
for key, name in swift_ids.items():
    m = re.search(r"static let %s = Palette\((.*?)\n\n" % name, swift, re.S)
    body = m.group(1) if m else ""
    got = {k: (re.search(r"\b%s: Color\(hex: \"(#[0-9a-fA-F]{6})\"\)" % k, body) or [None, None])[1] for k in ["low", "mid", "high", "ground"]}
    want = {k: themes.get(key, {}).get(k) for k in ["low", "mid", "high", "ground"]}
    check({k: (v or "").lower() for k, v in got.items()} == want,
          "%s: the app's altitude colors are the page's: %s" % (key, got))

# The followed aircraft's color: the app's Palette.follow, no altitude's.
fsw = swift[swift.index("    var follow: Color {"):]
fsw = fsw[:fsw.index("\n    }\n")]
app_follow = {k: v.lower() for k, v in re.findall(r'case "([a-z]+)": return Color\(hex: "(#[0-9a-fA-F]{6})"\)', fsw)}
dflt = re.search(r'default: return Color\(hex: "(#[0-9a-fA-F]{6})"\)', fsw)
for key in themes:
    want = app_follow.get(key, dflt.group(1).lower() if dflt else None)
    got = themes[key]["follow"]
    check(got == want, "%s: the page's follow color is the app's Palette.follow: %s" % (key, got))
    bands_c = {themes[key][b] for b in ("taxi", "low", "mid", "high", "ground")}
    check(got not in bands_c, "%s: the follow color is no altitude band's" % key)
tag_rule = style[style.index("  .tag.followed {"):]
tag_rule = tag_rule[:tag_rule.index("}")]
check(tag_rule.count("var(--follow)") == 2 and "border: 1px solid var(--follow);" in tag_rule
      and ".tag.followed .cs { color: var(--text); }" in style,
      "the followed tag is outlined in the follow color, its callsign still in the text color")
check(reticle.count("COLORS.follow") >= 4
      and "color: COLORS.follow, text: 'Pulsing ring: the aircraft you are following'" in html
      and "COLORS.follow = read('--follow');" in html,
      "the reticle and the key's follow swatch are drawn in the follow color")

tagclear_start = html.find("function tagClearOf(")
TAGCLEAR = html[tagclear_start:html.index("\n}\n", tagclear_start) + 2] if tagclear_start >= 0 else ""
raise_start = html.find("function mapKeyCardRaise(")
TAGCLEAR += html[raise_start:html.index("\n}\n", raise_start) + 2] if raise_start >= 0 else ""
fit_start = html.find("function mapKeyCardFitWidth(")
TAGCLEAR += html[fit_start:html.index("\n}\n", fit_start) + 2] if fit_start >= 0 else ""
check(fit_start >= 0, "the page has mapKeyCardFitWidth")
hab_start = html.find("function hasAirlineBadge(")
TAGCLEAR += html[hab_start:html.index("\n}\n", hab_start) + 2] if hab_start >= 0 else ""
TAGCLEAR = "\n".join([line(r"^const PRIVATE_LABEL = .*$"), line(r"^const OTHER_LABEL = .*$"), line(r"^const ACQUIRING_LABEL = .*$"), TAGCLEAR])
check(bool(TAGCLEAR), "the page has tagClearOf")

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = r"""
const THEMES_CSS = JSON.parse(process.argv[process.argv.length - 1]);
const out = {};
const COLORS = {};
function useTheme(key) {
  const t = THEMES_CSS[key];
  Object.assign(COLORS, { low: t.low, mid: t.mid, high: t.high, ground: t.ground, taxi: t.taxi,
                          ghost: t.ghost, sweep: t.sweep, airportHighlight: t['airport-highlight'], follow: t.follow });
}
useTheme('classic');

// Stand-ins: the key's three elements, storage, and the flags the rows read.
class El {
  constructor(id) { this.id = id; this.attrs = {}; this.listeners = {}; this.hidden = true; this._html = ''; this.dots = null; }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k]; }
  addEventListener(k, f) { (this.listeners[k] ||= []).push(f); }
  set innerHTML(v) { this._html = v; } get innerHTML() { return this._html; }
  querySelector(sel) { return sel === '.mk-dots' ? this.dots : null; }
}
const els = { mapKey: new El('mapKey'), mapKeyBtn: new El('mapKeyBtn'), mapKeyCard: new El('mapKeyCard'), mapKeyList: new El('mapKeyList'), mapKeyKinds: new El('mapKeyKinds') };
const AIRCRAFT_ART = { outlines: Object.fromEntries(['airliner_narrow', 'airliner_wide', 'business_jet', 'turboprop', 'single_piston', 'twin_piston', 'helicopter', 'military_jet', 'glider', 'balloon', 'drone'].map(k => [k, { path: 'M 0 0 Z' }])) };
els.mapKey.classList = { set: new Set(), toggle(c, on) { on ? this.set.add(c) : this.set.delete(c); }, contains(c) { return this.set.has(c); } };
els.mapKeyBtn.dots = new El('dots');
els.mapKeyBtn.attrs['aria-expanded'] = 'false';
const document = { getElementById: (id) => els[id] };
let store = {}, storageBroken = false;
const localStorage = {
  getItem(k) { if (storageBroken) throw new Error('no storage'); return k in store ? store[k] : null; },
  setItem(k, v) { if (storageBroken) throw new Error('no storage'); store[k] = String(v); },
};
let networkPublic = false, followHex = null, ghosts = [], mapKeyBadges = false, flights = [], roughShown = false;
const MAP_KEY_BADGE_SAMPLE = '#1f5fbf';
const alertSettings = { networkCompare: false };
const PERF = { noNetwork: false };
""" + "\n".join([line(r"^function networkOn\(\) .*$"), line(r"^function networkDrawn\(\) .*$")]) + "\n" + bands + "\n" + TAGCLEAR + "\n" + r"""
// The key's code runs once per "page load", against whatever storage holds.
function load() {
  for (const el of Object.values(els)) el.listeners = {};   // a new page: the last one's handlers are gone
  return new Function('document', 'localStorage', 'COLORS', 'ALT_BANDS', 'ALT_UNKNOWN', 'networkDrawn', 'getFollow', 'getGhosts', 'getBadges', 'MAP_KEY_BADGE_SAMPLE', 'getFlights', 'getRough', 'AIRCRAFT_ART',
    UI.replace(/\bfollowHex\b/g, 'getFollow()').replace(/\bghosts\b/g, 'getGhosts()').replace(/\bmapKeyBadges\b/g, 'getBadges()').replace(/\bflights\b/g, 'getFlights()').replace(/\broughShown\b/g, 'getRough()') +
    '\nreturn { mapKeyRows, syncMapKey, setMapKeyOpen, setMapKeyCardSqueezed, isOpen: () => mapKeyOpen };')(
    document, localStorage, COLORS, ALT_BANDS, ALT_UNKNOWN, networkDrawn, () => followHex, () => ghosts, () => mapKeyBadges, MAP_KEY_BADGE_SAMPLE, () => flights, () => roughShown, AIRCRAFT_ART);
}
const UI = __UI__;
function fire(el, type, e) { for (const f of el.listeners[type] || []) f(e); }
function tap(el, id) {
  let stopped = false;
  const e = { pointerId: id, detail: 1, stopPropagation() { stopped = true; } };
  fire(els.mapKey, 'pointerdown', e);
  fire(els.mapKey, 'pointerup', e);
  if (el === els.mapKeyBtn) fire(els.mapKeyBtn, 'click', e);   // a tap on the button sends a click too
  return stopped;
}

// The bands, in every theme: the key's colors are altColor's.
out.themes = {};
for (const key of Object.keys(THEMES_CSS)) {
  useTheme(key);
  const k = load();
  const rows = k.mapKeyRows();
  out.themes[key] = {
    rows,
    sample: { ground: altColor('ground'), unknown: altColor(null), zero: altColor(0), justUnder10k: altColor(9999),
              at10k: altColor(10000), justUnder25k: altColor(24999), at25k: altColor(25000), cruise: altColor(41000) },
    css: THEMES_CSS[key],
  };
}

// Folded by default; a tap opens it, says so, and is remembered.
useTheme('daylight');
store = {};
let k = load();
k.syncMapKey();
out.first = { open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded'), hidden: els.mapKeyCard.hidden, cls: els.mapKey.classList.contains('open'),
              dots: els.mapKeyBtn.dots.innerHTML };
out.tapStopped = tap(els.mapKeyBtn, 1);
out.afterTap = { open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded'), hidden: els.mapKeyCard.hidden, cls: els.mapKey.classList.contains('open'),
                 stored: store.stratoscan_map_key_open_v1, list: els.mapKeyList.innerHTML };
k = load(); k.syncMapKey();
out.reloadedOpen = { open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded'), hidden: els.mapKeyCard.hidden };
tap(els.mapKeyCard, 2);                       // a tap on the open card folds it
out.cardTap = { open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded'), stored: store.stratoscan_map_key_open_v1 };
// A drag that began elsewhere and ends on the key is not a tap.
fire(els.mapKey, 'pointerup', { pointerId: 3, stopPropagation() {} });
out.dragEnd = k.isOpen();
// A keyboard: Enter on the button sends a click with no pointer (detail 0).
fire(els.mapKeyBtn, 'click', { detail: 0 });
out.keyboard = { open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded') };
fire(els.mapKeyBtn, 'click', { detail: 0 });
out.keyboardAgain = k.isOpen();

// No room beside the followed aircraft: folded back to the chip, the choice kept.
store = {}; k = load(); k.setMapKeyOpen(true);
const keyState = () => ({ open: k.isOpen(), expanded: els.mapKeyBtn.getAttribute('aria-expanded'), hidden: els.mapKeyCard.hidden,
                          squeezed: els.mapKey.classList.contains('squeezed'), stored: store.stratoscan_map_key_open_v1 });
k.setMapKeyCardSqueezed(true);
out.squeezed = keyState();
tap(els.mapKeyBtn, 5);
out.squeezedTap = keyState();
k.setMapKeyCardSqueezed(false);
out.unsqueezed = keyState();
k.setMapKeyOpen(false); k.setMapKeyCardSqueezed(true);
out.squeezedClosed = keyState();
k.setMapKeyCardSqueezed(false);

// Storage that throws: folded, and a tap still works.
storageBroken = true;
k = load(); k.syncMapKey();
out.broken = { first: k.isOpen() };
tap(els.mapKeyBtn, 4);
out.broken.afterTap = k.isOpen();
storageBroken = false;

// Rows that come and go with what the map draws.
store = {}; k = load(); k.setMapKeyOpen(true);
const texts = () => k.mapKeyRows().map(r => r.text);
networkPublic = false; alertSettings.networkCompare = false; followHex = null;
out.homeNoNetwork = texts();
alertSettings.networkCompare = true;
out.homeNetworkNoGhosts = texts();             // on, but none of the network's aircraft drawn
ghosts = [{ hex: 'abc123' }];
out.homeNetwork = k.mapKeyRows().filter(r => r.swatch === 'arrow');
networkPublic = true;                          // the public page: never the network's aircraft
out.publicRows = texts();
networkPublic = false; alertSettings.networkCompare = false; ghosts = [];
out.noBadges = texts();
mapKeyBadges = true;
out.badges = k.mapKeyRows().filter(r => r.swatch === 'badge');
mapKeyBadges = false;
followHex = 'a12345';
out.following = k.mapKeyRows().filter(r => r.text.includes('following'));
flights = [{ hex: 'a00001' }];
out.fromPhone = k.mapKeyRows().filter(r => r.text.includes('Ring and trail: one of My'));
flights = [];
out.noPhone = k.mapKeyRows().filter(r => r.text.includes('Ring and trail: one of My'));
out.calm = k.mapKeyRows().filter(r => r.text.toLowerCase().includes('turbulence')).length;
Object.assign(COLORS, { roughLight: '#ffe14d', roughModerate: '#ff7a1a', roughSevere: '#d0021b' });
roughShown = true;
out.rough = k.mapKeyRows().slice(-3);
roughShown = false;
k.syncMapKey();
out.followingList = els.mapKeyList.innerHTML;
followHex = null;
k.syncMapKey();
out.notFollowingList = els.mapKeyList.innerHTML;

// A new theme recolors the key on the next redraw.
useTheme('daylight'); k.syncMapKey();
const before = els.mapKeyList.innerHTML;
useTheme('radar'); k.syncMapKey();
out.recolor = { before, after: els.mapKeyList.innerHTML, dots: els.mapKeyBtn.dots.innerHTML };
// Tags off the key's parts: up, or out to its right, whichever is less, on the stage.
const box = { x: 100, y: 300, w: 120, h: 50 };
const S = 480;
out.clear = {
  apart: tagClearOf(300, 100, 80, 30, [box], 4, S, S),
  under: tagClearOf(110, 310, 80, 30, [box], 4, S, S),         // up is 44, right is 114
  besideRight: tagClearOf(200, 290, 80, 100, [box], 4, S, S),  // up is 94, right is 24
  // right would leave the stage: up instead, though it is further
  atEdge: tagClearOf(200, 290, 80, 100, [{ x: 100, y: 300, w: 300, h: 50 }], 4, S, S),
  // up off the chip lands on the card above it: somewhere clear of both
  twoParts: tagClearOf(150, 340, 60, 30, [{ x: 100, y: 350, w: 90, h: 40 }, { x: 196, y: 200, w: 140, h: 190 }], 4, S, S),
  noBox: tagClearOf(110, 310, 80, 30, [{ x: 0, y: 0, w: 0, h: 0 }], 4, S, S),
  // up is taken by a tag placed already: out to the right instead
  upTaken: tagClearOf(110, 310, 80, 30, [box], 4, S, S, [{ x: 100, y: 250, w: 90, h: 30 }]),
  // up and right both taken: nowhere clear, so its own spot, not into them
  allTaken: tagClearOf(110, 310, 80, 30, [box], 4, S, S,
                       [{ x: 100, y: 250, w: 90, h: 30 }, { x: 220, y: 300, w: 100, h: 40 }, { x: 100, y: 350, w: 120, h: 60 }, { x: 0, y: 300, w: 100, h: 50 }]),
  // up would leave the dial (r 135 round the middle): to the right instead
  dial: tagClearOf(110, 310, 80, 30, [{ x: 100, y: 300, w: 120, h: 50 }], 4, S, S, [], { cx: 240, cy: 240, r: 135 }),
  // a small dial: no clear place inside it, so its own spot
  smallDial: tagClearOf(110, 310, 80, 30, [box], 4, S, S, [], { cx: 240, cy: 240, r: 100 }),
};
const TAG = { x: 260, y: 250, w: 140, h: 50 };
const RET = { x: 200, y: 190, w: 96, h: 96 };      // the blip and its reticle, above and left of the tag
out.raise = {
  apart: mapKeyCardRaise({ x: 100, y: 200, w: 120, h: 150 }, [TAG], 4, 0),
  over: mapKeyCardRaise({ x: 100, y: 200, w: 200, h: 150 }, [TAG], 4, 0),
  folded: mapKeyCardRaise({ x: 0, y: 0, w: 0, h: 0 }, [TAG], 4, 0),
  none: mapKeyCardRaise({ x: 100, y: 200, w: 200, h: 150 }, [], 4, 0),
  oneBox: mapKeyCardRaise({ x: 100, y: 200, w: 200, h: 150 }, TAG, 4, 0),
  // above the tag lands on the reticle: above the reticle too
  pastReticle: mapKeyCardRaise({ x: 150, y: 300, w: 200, h: 100 }, [TAG, RET], 4, 0),
  // a raise that keeps the card's top below the middle (240) is taken
  belowMiddle: mapKeyCardRaise({ x: 100, y: 330, w: 200, h: 60 }, [{ x: 260, y: 350, w: 140, h: 50 }], 4, 240),
  // one that would take its top past the middle is not: folded (null)
  pastMiddle: mapKeyCardRaise({ x: 100, y: 300, w: 200, h: 150 }, [TAG], 4, 240),
  // clear where it is, its top above the middle already: it stays
  stillClear: mapKeyCardRaise({ x: 100, y: 100, w: 120, h: 150 }, [TAG], 4, 240),
  // covering the reticle, which reaches up near the middle: folded
  reticleHigh: mapKeyCardRaise({ x: 150, y: 300, w: 200, h: 100 }, [TAG, RET], 4, 240),
};
// 1280x800: an 800px stage (scale 800/1080), the followed blip in its
// middle, the card's left edge at max(18%, 5% + 124px) = 164px, its stylesheet
// width min(250px, 28vmin) = 224px, its top right ~15px from the middle.
{
  const sc = 800 / 1080, reach = (42 + 6) * sc, M = 8;
  const ret = { x: 400 - reach, y: 400 - reach, w: 2 * reach, h: 2 * reach };
  const tag = { x: 400 + 46 * sc, y: 400 + 30 * sc, w: 150, h: 40 };
  const fit = mapKeyCardFitWidth(164, [tag, ret], M, 170);
  const full = { x: 164, y: 385, w: 224, h: 271 };                 // as drawn uncapped: over the reticle
  const narrow = { x: 164, y: 330, w: Math.min(224, fit || 0), h: 326 };  // narrower, so taller: wraps
  out.fit = {
    fit,
    fullRaise: mapKeyCardRaise(full, [tag, ret], M, 400),
    narrowRaise: mapKeyCardRaise(narrow, [tag, ret], M, 400),
    narrowRight: narrow.x + narrow.w, retLeft: ret.x,
    // the 480px panel: the card opens right of the chip, past the blip's left
    panel: mapKeyCardFitWidth(148 + 96, [{ x: 240 - 48 * 480 / 1080, y: 240 - 48 * 480 / 1080, w: 96 * 480 / 1080, h: 96 * 480 / 1080 }], M, 170),
    // room for only 150px, under the readable 170: not fitted...
    tooNarrow: mapKeyCardFitWidth(164, [{ x: 322, y: 360, w: 80, h: 80 }], M, 170),
    // ...so raised as before, or, with the raise past the middle, folded
    tooNarrowRaise: mapKeyCardRaise({ x: 164, y: 380, w: 224, h: 200 }, [{ x: 322, y: 360, w: 80, h: 80 }], M, 400),
    tooNarrowLow: mapKeyCardRaise({ x: 164, y: 480, w: 224, h: 100 }, [{ x: 322, y: 540, w: 80, h: 40 }], M, 400),
    none: mapKeyCardFitWidth(164, [], M, 170),
    noSize: mapKeyCardFitWidth(164, [{ x: 0, y: 0, w: 0, h: 0 }], M, 170),
  };
}
const PL = (o) => Object.assign({ airlineIcao: null, airlineLabel: PRIVATE_LABEL }, o);
out.badge = {
  airline: hasAirlineBadge(PL({ airlineIcao: 'DAL', airlineLabel: 'Delta Air Lines' })),
  feedAirline: hasAirlineBadge(PL({ airlineIcao: 'AAL', airlineLabel: 'American Airlines' })),
  private: hasAirlineBadge(PL({ airlineIcao: null, airlineLabel: PRIVATE_LABEL })),
  unknownCode: hasAirlineBadge(PL({ airlineIcao: 'TST', airlineLabel: PRIVATE_LABEL })),   // a callsign like TST101
  other: hasAirlineBadge(PL({ airlineIcao: 'TST', airlineLabel: OTHER_LABEL })),
  military: hasAirlineBadge(PL({ airlineIcao: null, airlineLabel: 'US military' })),
  identifying: hasAirlineBadge(PL({ airlineIcao: null, airlineLabel: ACQUIRING_LABEL })),
};
console.log(JSON.stringify(out));
""".replace("__UI__", json.dumps(ui))
    r = subprocess.run(["node", "-e", js, json.dumps(themes)], capture_output=True, text=True)
    if r.returncode != 0:
        print(r.stderr)
        check(False, "the key's code runs under node")
        sys.exit(1)
    out = json.loads(r.stdout)

    labels = ["Ground", "Under 10,000 ft", "10,000–25,000 ft", "25,000 ft and up", "Altitude unknown"]
    for key, t in out["themes"].items():
        rows, s, c = t["rows"], t["sample"], t["css"]
        check([r["text"] for r in rows[:5]] == labels, "%s: the bands' words, heights exact" % key)
        check([r["color"] for r in rows[:5]] == [s["ground"], s["zero"], s["at10k"], s["at25k"], s["unknown"]],
              "%s: each band's color is the one altColor gives that height" % key)
        check(s["justUnder10k"] == c["low"] and s["at10k"] == c["mid"] and s["justUnder25k"] == c["mid"]
              and s["at25k"] == c["high"] and s["cruise"] == c["high"],
              "%s: the map changes color at exactly 10,000 and 25,000 ft" % key)
        check(s["ground"] == c["taxi"] and s["unknown"] == c["ground"] and s["ground"] != s["unknown"],
              "%s: on the ground and altitude unknown are told apart, as the map draws them" % key)
        ring = [r for r in rows if r["text"].startswith("Ring: landing")]
        check(len(ring) == 1 and ring[0]["color"] == c["airport-highlight"],
              "%s: the landing and take-off ring, in its own color" % key)

    f = out["first"]
    check(not f["open"] and f["expanded"] == "false" and f["hidden"] and not f["cls"], "folded at first: a chip, the card hidden")
    check(f["dots"].count("<span") == 4 and themes["daylight"]["taxi"] in f["dots"] and themes["daylight"]["high"] in f["dots"],
          "the chip shows the four altitude colors of the theme in use")
    check(out["tapStopped"], "the tap goes no further than the key")
    a = out["afterTap"]
    check(a["open"] and a["expanded"] == "true" and not a["hidden"] and a["cls"], "a tap opens it, and the button says it is open")
    check(a["stored"] == "1", "open is remembered")
    check("<li>" in a["list"] and "mk-head" not in a["list"] and "mk-note" not in a["list"],
          "the list holds only the rows; the heading and note are outside it")
    check(out["reloadedOpen"] == {"open": True, "expanded": "true", "hidden": False}, "reloaded, it opens as it was left")
    check(out["cardTap"] == {"open": False, "expanded": "false", "stored": "0"}, "a tap on the open card folds it, remembered")
    check(out["dragEnd"] is False, "a drag that ends on the key does not open it")
    check(out["keyboard"] == {"open": True, "expanded": "true"} and out["keyboardAgain"] is False,
          "Enter or space on the button opens and folds it")
    check(out["broken"] == {"first": False, "afterTap": True}, "with no storage it starts folded and still opens")

    check(not any("network" in t.lower() for t in out["homeNoNetwork"]),
          "no network row while the network's aircraft are not drawn")
    check(not any("network" in t.lower() for t in out["homeNetworkNoGhosts"]),
          "no network row while the network is on but none of its aircraft are drawn")
    check(not any("badge" in t.lower() for t in out["noBadges"]) and len(out["badges"]) == 1
          and out["badges"][0]["text"] == "Badge: the airline's colors", "a badge row only while a tag with a badge is shown")
    hn = out["homeNetwork"]
    check(len(hn) == 1 and hn[0]["text"] == "Half filled, dashed trail: from the public network, not heard by this radar",
          "while they are drawn, a row for the network's half-filled marks, in the app's words")
    check(not any("network" in t.lower() for t in out["publicRows"]), "never a network row on the public page")
    fo = out["following"]
    check(len(fo) == 1 and fo[0]["color"] == themes["daylight"]["follow"] and fo[0]["swatch"] == "ring",
          "while following, the following ring, in the follow color, drawn as a ring")
    sq = out["squeezed"]
    check(sq == {"open": True, "expanded": "false", "hidden": False, "squeezed": True, "stored": "1"},
          "no room for the card: folded back to the chip, which says so, the open choice kept: %s" % sq)
    check(out["squeezedTap"] == sq, "a tap then changes nothing: the card is to come back by itself: %s" % out["squeezedTap"])
    check(out["unsqueezed"] == {"open": True, "expanded": "true", "hidden": False, "squeezed": False, "stored": "1"},
          "room again: the card is back, open")
    check(out["squeezedClosed"]["squeezed"] is False and out["squeezedClosed"]["hidden"] is True,
          "a folded key is not marked as folded back for room")
    check(len(out["fromPhone"]) == 1 and "estimate" in out["fromPhone"][0]["text"] and not out["noPhone"], "My flights have a row only while there are some: %s" % out["fromPhone"])
    check(out["calm"] == 0 and [(r["swatch"], r["color"]) for r in out["rough"]] == [("rough r0", "#ffe14d"), ("rough r1", "#ff7a1a"), ("rough r2", "#d0021b")]
          and all("urbulence" in r["text"] for r in out["rough"]), "turbulence has three rows, only while a band is on the dial: %s" % out["rough"])
    check("following" in out["followingList"] and "following" not in out["notFollowingList"],
          "the following row comes and goes with following")
    rc = out["recolor"]
    check(rc["before"] != rc["after"] and themes["radar"]["low"] in rc["after"] and themes["radar"]["low"] in rc["dots"]
          and themes["daylight"]["low"] not in rc["after"], "a new theme recolors the key and its chip")

    cl = out["clear"]
    check(cl["apart"] == {"x": 300, "y": 100}, "a tag clear of the key stays where it is")
    check(cl["under"] == {"x": 110, "y": 296 - 30}, "a tag over the key goes up above it, the shorter way")
    check(cl["besideRight"] == {"x": 224, "y": 290}, "or out to its right, when that is shorter")
    check(cl["noBox"] == {"x": 110, "y": 310}, "a hidden key (no size) moves nothing")
    check(cl["atEdge"] == {"x": 200, "y": 296 - 100}, "where the shorter way would leave the stage, the other way")
    check(cl["upTaken"] == {"x": 224, "y": 310}, "up taken by a tag placed already: out to the right instead: %s" % cl["upTaken"])
    check(cl["allTaken"] == {"x": 110, "y": 310}, "with every way taken by other tags, it keeps its own spot: %s" % cl["allTaken"])
    import math
    d = cl["dial"]
    check(d["y"] == 310 and all(math.hypot(x - 240, y - 240) <= 135 for x in (d["x"], d["x"] + 80) for y in (d["y"], d["y"] + 30)),
          "a place outside the dial is not taken; one inside it is: %s" % d)
    check(cl["smallDial"] == {"x": 110, "y": 310}, "no clear place inside the dial: its own spot: %s" % cl["smallDial"])
    rz = out["raise"]
    check(rz["apart"] == 0 and rz["over"] == 200 + 150 - (250 - 4) and rz["folded"] == 0 and rz["none"] == 0
          and rz["oneBox"] == rz["over"],
          "the open card goes just above the followed tag when it would cover it, else stays: %s" % rz)
    check(rz["pastReticle"] == 300 + 100 - (190 - 4), "above the reticle too, when just above the tag would cover it: %s" % rz)
    check(rz["belowMiddle"] == 330 + 60 - (350 - 4) and 330 - rz["belowMiddle"] >= 240,
          "a raise that keeps the card's top below the dial's middle is taken: %s" % rz["belowMiddle"])
    check(rz["pastMiddle"] is None and rz["reticleHigh"] is None,
          "one that would take its top past the middle is not: the card folds back to the chip")
    check(rz["stillClear"] == 0, "a card clear of them stays where it is")
    ft = out["fit"]
    check(ft["fit"] == math.floor(400 - 48 * 800 / 1080 - 8 - 164) and 170 <= ft["fit"] < 224,
          "at 1280x800, following: the card is narrowed to end short of the reticle, not under the readable width: %s" % ft)
    check(ft["fullRaise"] is None, "uncapped there it would fold, as it did: %s" % ft["fullRaise"])
    check(ft["narrowRaise"] == 0 and ft["narrowRight"] + 8 <= ft["retLeft"],
          "narrowed, it stays open where it is, clear of the reticle and the tag: %s" % ft)
    check(ft["panel"] is None, "on the 480px panel, the card right of the chip: no fit, raised or folded as before")
    check(ft["tooNarrow"] is None and ft["tooNarrowRaise"] is None and ft["tooNarrowLow"] == 480 + 100 - (540 - 8),
          "too narrow to read beside them: raised as before, or folded: %s" % ft)
    check(ft["none"] is None and ft["noSize"] is None, "nothing followed (no boxes): no width cap")
    check("setMapKeyCardFit(null);" in html and "mapKeyCardBoxEl.style.maxWidth = w == null ? ''" in html,
          "the width cap is cleared while nothing is followed or the card is closed")
    dp = html[html.find("function drawPlanes("):]
    check(dp.find("fit = mapKeyCardFitWidth(") < dp.find("raise = mapKeyCardRaise(") and "if (fit === null) {" in dp,
          "drawPlanes fits the card beside the followed aircraft first, and raises or folds it only when that is too narrow")
    bd = out["badge"]
    check(bd == {"airline": True, "feedAirline": True, "private": False, "unknownCode": False, "other": False, "military": False, "identifying": False},
          "the badge row counts an airline's badge, never the private, another operator's, military or identifying label: %s" % bd)
    tp = cl["twoParts"]
    hit = lambda b: tp["x"] < b[0] + b[2] + 4 and tp["x"] + 60 > b[0] - 4 and tp["y"] < b[1] + b[3] + 4 and tp["y"] + 30 > b[1] - 4
    check(not hit((100, 350, 90, 40)) and not hit((196, 200, 140, 190)) and 2 <= tp["x"] <= 480 - 62 and 2 <= tp["y"] <= 480 - 32,
          "off the chip and the open card both, on the stage: %s" % tp)

print("\n%d failure(s)" % fails if fails else "\nall passed")
sys.exit(1 if fails else 0)
