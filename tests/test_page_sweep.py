#!/usr/bin/env python3
"""The radar page's sweep ends at the 20 nm ring at every zoom, as the app's does.

It used to fill the whole dial whatever the zoom, so zoomed out it swept far
past the ring, over places the antenna doesn't reach. The page's own
drawSweep() and view run under node, with a stand-in canvas that records what
is drawn, at home, zoomed out and in, and with the radar moved off the middle.

Run: python3 tests/test_page_sweep.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text(encoding="utf-8")
swift = (ROOT / "ios" / "StratoScan" / "Views" / "RadarView.swift").read_text(encoding="utf-8")
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def line(start):
    return re.search("^" + re.escape(start) + ".*$", html, re.M).group(0)


def function(head):
    a = html.index(head)
    return html[a:html.index("\n}\n", a) + 3]


app = swift[swift.index("func drawSweep("):]
check("let r = CGFloat(viewModel.ringNm) * k" in app[:app.index("\n    }\n")], "the app's sweep ends at its ring")
check(re.search(r"^const RANGE_NM = 20;", html, re.M), "the page's ring is 20 nm")
# The page draws it once while it loads: what it uses must be there by then.
first = re.search(r"^ *redrawStaticLayers\(\);", html, re.M).start()
check(max(html.index("\nconst DIAL_RADIUS"), html.index("\nconst SWEEP_GLOW")) < first, "its sizes are set before the first drawing")

node = shutil.which("node")
if not node:
    print("skip the drawing (needs node)")
    sys.exit(1 if fails else 0)

js = "const W = 1080, H = 1080, CX = W / 2, CY = H / 2;\n" + "\n".join([
    line("const R = W * "), line("const DIAL_RADIUS"), line("const SWEEP_GLOW"),
    line("const view = {"), line("function viewCentre()"), function("function hexToRgba("), function("function drawSweep(")]) + """
const COLORS = { sweep: '#ffb020' };
const sweepEl = { width: 1080, height: 1080, style: {} };
const out = [];
for (const [ox, oy, scale] of VIEWS) {
  Object.assign(view, { ox, oy, scale });
  let arc = null, to = null;
  drawSweep(new Proxy({}, { set: () => true, get: (t, k) => k === 'arc' ? (...a) => { arc = a; } : k === 'lineTo' ? (...a) => { to = a; }
    : k === 'createConicGradient' ? () => ({ addColorStop() {} }) : () => {} }));
  const px = (v, of) => parseFloat(v) / 100 * of;
  out.push({ r: arc[2], line: to[0] - arc[0], size: sweepEl.width, css: px(sweepEl.style.width, W), shown: sweepEl.style.opacity !== '0',
             x: px(sweepEl.style.left, W) + arc[0], y: px(sweepEl.style.top, H) + arc[1], ring: viewCentre().r });
}
console.log(JSON.stringify(out));
"""
VIEWS = {
    "home": (0, 0, 1), "out to 40 nm": (0, 0, 0.5), "out to the world": (0, 0, 0.01), "a little closer": (0, 0, 1.2),
    "close": (0, 0, 12), "out and moved": (300, -200, 0.5), "out, the radar just off the dial": (600, 0, 0.5),
    "out, the radar far off the dial": (2000, 0, 0.5), "close, the radar off the dial": (900, 0, 12),
}
r = subprocess.run([node, "-e", js.replace("of VIEWS)", "of " + json.dumps(list(VIEWS.values())) + ")")], capture_output=True, text=True, timeout=60)
if r.returncode:
    check(False, "the page's drawing runs: " + r.stderr[-400:])
    sys.exit(1)
got = dict(zip(VIEWS, json.loads(r.stdout)))

for name, g in got.items():
    ox, oy, scale = VIEWS[name]
    d = (ox ** 2 + oy ** 2) ** 0.5
    visible = d + 540                       # the dial's far edge, from the radar
    if g["shown"]:
        check(abs(g["r"] - g["ring"]) < 0.01 or (g["ring"] > visible and g["r"] >= visible - 0.01), f"{name}: it ends at the ring, {g}")
        check(abs(g["line"] - g["r"]) < 0.01, f"{name}: so does its line")
        check(abs(g["x"] - (540 + ox)) < 0.01 and abs(g["y"] - (540 + oy)) < 0.01, f"{name}: it turns about the radar")
        check(abs(g["css"] - g["size"]) < 0.01, f"{name}: drawn at its own size")
        check(g["size"] / 2 >= min(g["r"] + 8, visible), f"{name}: the canvas holds it, glow included")
    check(g["size"] <= 2160, f"{name}: the canvas is two dials at most")
hidden = {n for n, g in got.items() if not g["shown"]}
check(hidden == {"out, the radar far off the dial", "close, the radar off the dial"}, f"hidden only with nothing of it to show, or none that fits: {hidden}")
sys.exit(1 if fails else 0)
