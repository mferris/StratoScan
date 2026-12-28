#!/usr/bin/env python3
"""The page credits its sources with links where links work (2026-12-28).

Open-Meteo's licence asks for a link beside the weather and one to the
licence, FlyItalyADSB's terms for a link with its name: links in an ordinary
browser, plain text on the kiosk, whose screen has no way back from one. And
photos are shown whole, and the page's word on where owner names come from is
right. The address screen's credit is in tests/test_address_search.py.

Run: python3 tests/test_page_credits.py
"""
import json
import pathlib
import re
import shutil
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
html = (ROOT / "index.html").read_text(encoding="utf-8")
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def function(name):
    body = "function %s(" % name + html.split("function %s(" % name)[1]
    first = body.split("\n", 1)[0]
    return first if first.endswith("}") else body.split("\n}\n", 1)[0] + "\n}"


if not shutil.which("node"):
    print("skip behavior checks (no node)")
else:
    js = "\n".join(function(n) for n in ("creditHtml", "weatherCreditHtml", "renderEmptySky", "networkCreditUrl")) + r"""
function esc(s) { return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/"/g, '&quot;'); }
let IS_KIOSK = false, weatherText = '', todayText = '';
let networkCredit = 'Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0';
let writes = 0;
const els = {};
const document = { getElementById: id => els[id] = els[id] || { _h: '', set innerHTML(v) { writes++; this._h = v; }, get innerHTML() { return this._h; } } };
const out = {};
renderEmptySky(); out.none = els.esCredit._h; writes = 0;
weatherText = '70';
renderEmptySky(); renderEmptySky(); renderEmptySky();
out.browser = els.esCredit._h; out.writes = writes;
out.net = creditHtml(networkCredit, networkCreditUrl());
IS_KIOSK = true;
renderEmptySky(); out.kiosk = els.esCredit._h;
out.netKiosk = creditHtml(networkCredit, networkCreditUrl());
networkCredit = 'Flight data: Another'; out.other = networkCreditUrl();
console.log(JSON.stringify(out));
"""
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    try:
        o = json.loads(r.stdout)
    except ValueError:
        print(r.stderr[-1500:])
        o = {}
    b = o.get("browser", "")
    check('<a href="https://open-meteo.com/"' in b and ">Weather: Open-Meteo.com</a>" in b
          and '<a href="https://creativecommons.org/licenses/by/4.0/"' in b and ">CC BY 4.0</a>" in b,
          "a browser links Open-Meteo and its licence")
    check(o.get("kiosk") == "Weather: Open-Meteo.com · CC BY 4.0", "the kiosk says the same in plain text")
    check(o.get("none") == "" and o.get("writes") == 1, "no weather, no credit; and the link is not rewritten every second")
    check('<a href="https://flyitalyadsb.com"' in o.get("net", "") and "<a" not in o.get("netKiosk", "<a"),
          "FlyItalyADSB is linked in a browser and plain on the kiosk")
    check(o.get("other", 1) is None, "another source's credit is not linked to FlyItalyADSB")

check("items.push([networkCredit, networkCreditUrl()])" in html and html.count("${creditHtml(networkCredit, networkCreditUrl())}") == 2
      and "esc(networkCredit)" not in html, "on the map, in a missed aircraft's details and on the scorecard")
check("#emptySky.show .es-credit a { pointer-events: auto; }" in html, "the weather link can be tapped, and only while it shows")
photo = re.search(r"#detailPanel \.dp-photo img \{([^}]*)\}", html)
check(photo and "object-fit: contain" in photo.group(1) and "object-fit: cover" not in html, "photos are shown whole, never cropped")
owner = html.split("// Registered owner of a confirmed-private aircraft")[1].split("function lookupOwner")[0]
check("adsbdb" in owner and "PlaneBase" in owner and "public aircraft registries" not in html,
      "the owner names' source is said as it is: adsbdb, whose data credits PlaneBase")

print("page credit checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
