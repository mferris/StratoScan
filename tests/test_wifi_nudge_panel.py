#!/usr/bin/env python3
"""The 'Not on your WiFi yet' row never takes a tap meant for Settings
(#141, 2026-12-13).

A radar set up but still on its own setup network shows a slim row near the
bottom of the screen (#obWifi, #112). It was drawn above the settings panel,
right over the Device setup row, and stayed there until the next 5 s
/onboard poll. A tap on Device setup landed on the row, which switched to
the small WiFi card; the next tap then hit the backdrop and closed Settings.
Now:
- opening Settings, a plane's details, a ghost or the rewind list hides the
  row, and showWifiNudge leaves it hidden while Settings shows;
- the settings panel and its backdrop are layered above the row, below the
  setup overlay and the keyboard, and the night dimming still covers them;
- while Settings shows, the corner controls (gear, rewind, zoom, home, lock,
  status pill) are lifted above it, as they were before it had a z-index, so
  a rewind tap beside Settings opens the rewind list and does not close it;
- the next poll also leaves the row hidden while a plane's details show;
- a tap that reaches the row while Settings shows changes nothing there;
- a backdrop tap within 400 ms of Settings opening or changing view is
  ignored; a later one closes Settings as before.

The page's own functions and listeners run under node with stand-in
elements.

Run: python3 tests/test_wifi_nudge_panel.py
"""
import json
import pathlib
import re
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


code = "\n".join(l for l in html.splitlines() if not l.strip().startswith("//"))


def statement(start):
    """The statement beginning at index start, to its balanced end."""
    depth, i, quote = 0, start, None
    while i < len(code):
        c = code[i]
        if quote:
            if c == "\\":
                i += 2
                continue
            if c == quote:
                quote = None
        elif c == "/" and code[i + 1:i + 2] == "/":
            i = code.find("\n", i)
            continue
        elif c in "'\"`":
            quote = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0 and code[i + 1:i + 2] in (";", "\n"):
                return code[start:i + 2]
        i += 1
    return ""


def first_statement(head):
    return statement(code.index(head)) if head in code else ""


def line(pattern):
    m = re.search(pattern, code, re.M)
    return m.group(0) if m else ""


def function(head):
    if head not in code:
        return ""
    start = code.index(head)
    return code[start:code.index("\n}\n", start) + 3]


# ---- CSS: the layers ---------------------------------------------------------
def z_index(selector):
    m = re.search(r"^  " + re.escape(selector) + r" \{(.*?)^  \}", html, re.M | re.S)
    if not m:
        return None
    z = re.search(r"z-index:\s*(\d+)", m.group(1))
    return int(z.group(1)) if z else None


z = {s: z_index(s) for s in ["#obWifi", "#settingsBackdrop", "#settingsPanel", "#nightDim", "#onboard", "#kbd"]}
check(None not in z.values(), f"every layer involved has a z-index ({z})")
if None not in z.values():
    check(z["#settingsPanel"] > z["#obWifi"] and z["#settingsBackdrop"] > z["#obWifi"],
          "the settings panel and its backdrop are above the WiFi row")
    check(z["#settingsPanel"] > z["#settingsBackdrop"], "the panel is above its own backdrop")
    check(z["#onboard"] > z["#settingsPanel"] and z["#kbd"] > z["#onboard"],
          "the setup overlay and the keyboard still open over Settings")
    check(z["#nightDim"] > z["#settingsPanel"] and z["#nightDim"] < z["#onboard"],
          "night dimming still covers Settings, and still not the setup overlay")

# The corner controls, lifted only while Settings shows (#141 review).
lift = re.search(r"^  \.stage:has\(> #settingsPanel\.show\) > :is\(([^)]*)\) \{\s*z-index:\s*(\d+);", html, re.M)
check(bool(lift), "the corner controls have a rule lifting them while Settings shows")
if lift and None not in z.values():
    lifted = {x.strip() for x in lift.group(1).split(",")}
    want = {"#gearBtn", "#rewindBtn", "#zoomInBtn", "#zoomOutBtn", "#homeBtn", "#lockBtn", "#eyeBtn", "#netPill"}
    check(want <= lifted, f"every overlay control is lifted ({sorted(want - lifted)} missing)")
    zl = int(lift.group(2))
    check(z["#settingsPanel"] < zl < z["#nightDim"],
          f"they sit over Settings and its backdrop, under the night dimming ({zl})")

# ---- every panel that opens over the map hides the row -----------------------
for head in ["function showSettingsPanel(", "function showDetailPanel(", "function showGhostPanel(",
             "function showRewindPanel("]:
    check("hideWifiNudge()" in function(head), f"{head.split('(')[0][9:]} hides the WiFi row")

# ---- behavior, under node ----------------------------------------------------
src = "\n".join([
    line(r"^let settingsViewChangedAt = .*$"), line(r"^const SETTINGS_VIEW_TAP_GRACE_MS = .*$"),
    line(r"^const OVERLAY_CONTROLS = .*$"),
    function("function hideWifiNudge("), function("function showWifiNudge("),
    first_statement("document.getElementById('obWifi').addEventListener('pointerup'"),
    function("function showSettingsPanel("), function("function hideSettingsPanel("),
    function("function showRewindPanel("),
    first_statement("document.getElementById('rewindBtn').addEventListener('pointerup'"),
    first_statement("stage.addEventListener('pointerup', (e) =>"),
])

if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = r"""
class Element {
  constructor(id, parent) { this.id = id; this.parentNode = parent; this.listeners = {}; this.classes = new Set(); this.innerHTML = ''; this.scrollTop = 0; }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  closest(sel) {
    const ids = sel.split(',').map(s => s.trim().replace(/^#/, ''));
    for (let el = this; el; el = el.parentNode) if (ids.includes(el.id)) return el;
    return null;
  }
  get classList() { const c = this.classes; return { contains: k => c.has(k), add: k => c.add(k), remove: k => c.delete(k), toggle: (k, on) => on ? c.add(k) : c.delete(k) }; }
  getBoundingClientRect() { return { left: 0, top: 0, width: 1080, height: 1080 }; }
}
globalThis.Element = Element;
let now = 1000000;
Date.now = () => now;
const stage = new Element('stage', null);
const els = {};
for (const id of ['obWifi', 'settingsPanel', 'settingsBackdrop', 'detailPanel', 'gearBtn', 'rewindBtn']) els[id] = new Element(id, stage);
const document = { getElementById: id => els[id] };
const settingsPanelEl = els.settingsPanel, settingsBackdropEl = els.settingsBackdrop, detailPanelEl = els.detailPanel;
let settingsSection = null, deviceView = null, deviceMsg = '', deviceBusy = false, statsView = null, wifiNets = [];
let rewindSelected = null, rewindRows = null, wifiJoin = null;
function loadRewind() { return Promise.resolve(); }
let viewTapSuppressed = false;
const viewPointers = new Map();
const log = [];
function esc(t) { return String(t); }
function joinOutcome() { return 'wrong password'; }
function renderSettingsPanel() { log.push('render:' + settingsSection + '/' + deviceView); }
function hideDetailPanel() { detailPanelEl.classList.remove('show'); }
function stopPhonePolling() {}
function hideFlightList() {}
function loadDeviceStatus() { return Promise.resolve(); }
function findPlaneAtStagePoint() { return null; }
function findGhostAtStagePoint() { return null; }
function showDetailPanel() { log.push('detail'); }
function showGhostPanel() { log.push('ghost'); }
""" + src + r"""
function dispatch(target, type) {
  let stopped = false;
  const e = { type, target, clientX: 540, clientY: 700, pointerId: 1, stopPropagation() { stopped = true; }, preventDefault() {} };
  for (let el = target; el && !stopped; el = el.parentNode)
    for (const fn of (el.listeners[type] || [])) fn(e);
}
const stuck = { claimed: true, hotspot: { active: true, address: '10.42.0.1' }, addresses: ['10.42.0.1'],
                join: { state: 'failed' } };
const banner = () => els.obWifi.classList.contains('show');
const open = () => settingsPanelEl.classList.contains('show');
const out = {};

showWifiNudge(stuck);
out.shownWhenStuck = banner();
showSettingsPanel();
out.openHides = !banner() && open();
showWifiNudge(stuck);                       // the next /onboard poll
out.pollKeepsHidden = !banner();

// A tap that reaches the row while Settings is open changes nothing there.
els.obWifi.classList.add('show');
now += 1000;
const before = settingsSection + '/' + deviceView;
log.length = 0;
dispatch(els.obWifi, 'pointerup');
out.bannerTapOpen = { view: settingsSection + '/' + deviceView, before, open: open(), banner: banner(),
                      renders: log.length };

// A backdrop tap straight after a view change is ignored; a later one closes.
now += 1000;
showSettingsPanel();
now += 150;
dispatch(els.settingsBackdrop, 'pointerup');
out.quickBackdropIgnored = open();
now += 500;
dispatch(els.settingsBackdrop, 'pointerup');
out.laterBackdropCloses = !open();

// A rewind tap while Settings shows its top menu opens the rewind list.
showSettingsPanel();
now += 1000;
dispatch(els.rewindBtn, 'pointerup');
out.rewindWhileOpen = { section: settingsSection, open: open() };
hideSettingsPanel();

// A plane's details showing: the next poll leaves the row hidden.
detailPanelEl.classList.add('show');
showWifiNudge(stuck);
out.pollHiddenOverDetails = !banner();
detailPanelEl.classList.remove('show');

// Settings closed: the row still opens Device setup at the WiFi list.
showWifiNudge(stuck);
log.length = 0;
dispatch(els.obWifi, 'pointerup');
out.bannerTapClosed = { section: settingsSection, view: deviceView, open: open(), banner: banner() };
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=60)
    try:
        o = json.loads(r.stdout.strip().splitlines()[-1])
    except Exception:
        o = {}
        print(r.stdout[-800:], r.stderr[-1500:])
    check(o.get("shownWhenStuck") is True, "the row shows on a radar stuck on its setup network")
    check(o.get("openHides") is True, "opening Settings hides it at once, not on the next poll")
    check(o.get("pollKeepsHidden") is True, "and the next poll leaves it hidden while Settings shows")
    bt = o.get("bannerTapOpen") or {}
    check(bt.get("view") == bt.get("before") and bt.get("renders") == 0 and bt.get("open") is True,
          f"a tap on the row while Settings shows does not change the view ({bt})")
    check(bt.get("banner") is False, "and the row goes away")
    check(o.get("quickBackdropIgnored") is True, "a backdrop tap within 400 ms of opening Settings is ignored")
    check(o.get("laterBackdropCloses") is True, "a later backdrop tap closes Settings as before")
    rw = o.get("rewindWhileOpen") or {}
    check(rw.get("section") == "rewind" and rw.get("open") is True,
          f"a rewind tap with Settings open switches to the rewind list ({rw})")
    check(o.get("pollHiddenOverDetails") is True,
          "the next poll leaves the row hidden while a plane's details show")
    bc = o.get("bannerTapClosed") or {}
    check(bc.get("section") == "device" and bc.get("view") == "wifi" and bc.get("open") is True
          and bc.get("banner") is False,
          f"with Settings closed, a tap on the row opens Device setup at the WiFi list ({bc})")

print("wifi nudge checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
