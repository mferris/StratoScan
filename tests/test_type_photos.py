#!/usr/bin/env python3
"""
Checks for the type-photo table (#216): shared/type-photos.json, the picture
of an aircraft's TYPE shown when there is no photo of the aircraft itself,
and the licence rules in scripts/type-photos.py that built it.

The table: every licence is one the script allows, every link is https on
Wikimedia's own hosts, every picture has a short credit, and every code is
an ICAO type designator, once. The rules: run on canned Commons answers, so
a GFDL-only file, a file with Restrictions and a drawing are refused, and a
CC BY-SA photo is kept. Nothing here goes online.

Run: python3 tests/test_type_photos.py
"""
import importlib.util
import json
import os
import re
import sys
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
spec = importlib.util.spec_from_file_location("type_photos", os.path.join(ROOT, "scripts", "type-photos.py"))
tp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tp)

failures = []
checks = 0


def check(label, condition):
    global checks
    checks += 1
    if not condition:
        failures.append(label)


# --- the table ---------------------------------------------------------------

TABLE = os.path.join(ROOT, "shared", "type-photos.json")
with open(TABLE, encoding="utf-8") as f:
    text = f.read()
doc = json.loads(text, object_pairs_hook=lambda pairs: pairs)  # keeps duplicate keys
top = dict(doc)
check("the table has a version, a source line and its types", set(top) == {"v", "source", "types"} and top["v"] == 1)
pairs = top.get("types") or []
codes = [k for k, _ in pairs]
check("no code is listed twice", len(codes) == len(set(codes)))
check("codes are in order, one a line", codes == sorted(codes)
      and all(re.search(r'^    "%s": \{.*\},?$' % re.escape(c), text, re.M) for c in codes))
check("the table is what the script writes", text == tp.dump({k: dict(v) for k, v in pairs}))
check("a useful number of types", len(codes) >= 200)

FIELDS = {"title", "qid", "file", "thumb", "artist", "licence", "licenceUrl", "page"}
PIC_HOSTS = {"upload.wikimedia.org", "thumb.wikimedia.org"}
LICENCE_HOSTS = {"creativecommons.org", "commons.wikimedia.org", "nationalarchives.gov.uk"}


def https_on(url, hosts):
    parts = urllib.parse.urlsplit(url or "")
    return parts.scheme == "https" and parts.netloc in hosts and not parts.username and not parts.port


for code, pairs_of in pairs:
    rec = dict(pairs_of)
    where = "%s: " % code
    check(where + "is an ICAO type designator", re.fullmatch(r"[A-Z0-9]{2,4}", code) and re.search(r"[A-Z]", code))
    check(where + "has exactly the fields", set(rec) - {"family"} == FIELDS and rec.get("family", True) is True)
    check(where + "every field is text", all(isinstance(rec[k], str) and rec[k] for k in FIELDS))
    if not all(isinstance(rec.get(k), str) for k in FIELDS):
        continue
    check(where + "the licence is on the list", tp.licence_ok(rec["licence"]))
    check(where + "the licence is short", len(rec["licence"]) <= 20)
    check(where + "the credit is short plain text", 0 < len(rec["artist"]) <= tp.ARTIST_MAX
          and "<" not in rec["artist"] and "http" not in rec["artist"])
    check(where + "a picture that needs credit names its author",
          tp.free_of_credit(rec["licence"]) or rec["artist"] != "Unknown author")
    check(where + "the picture is on Wikimedia's servers, https", https_on(rec["thumb"], PIC_HOSTS))
    check(where + "the picture is 330 px or the original", "/330px-" in rec["thumb"] or "/thumb/" not in rec["thumb"])
    check(where + "no tracking query", "?" not in rec["thumb"])
    check(where + "the file page is on Commons, https", https_on(rec["page"], {"commons.wikimedia.org"})
          and rec["page"].startswith("https://commons.wikimedia.org/wiki/File:"))
    check(where + "the licence page is https", https_on(rec["licenceUrl"], LICENCE_HOSTS))
    check(where + "a Wikidata item", re.fullmatch(r"Q[1-9][0-9]*", rec["qid"]))
    check(where + "a raster file, not a drawing", rec["file"].lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff"))
          and not tp.DRAWING_RE.search(rec["file"]))

check("no code is in the table that the script doesn't list", set(codes) <= set(tp.TYPES))
check("every code the script lists is a designator", all(re.fullmatch(r"[A-Z0-9]{2,4}", c) for c in tp.TYPES))
check("every override is for a listed code", set(tp.OVERRIDES) <= set(tp.TYPES))
check("a code left out by hand is not in the table",
      not [c for c, f in tp.OVERRIDES.items() if f is None and c in codes])

# --- the licence rules, on canned answers -------------------------------------

def info(licence="CC BY-SA 4.0", restrictions="", mime="image/jpeg", artist='<a href="//commons.wikimedia.org/wiki/User:Pat">Pat  Smith</a>',
         url="https://creativecommons.org/licenses/by-sa/4.0", categories="Cessna 172 at RDU", description="A Cessna 172, N12345, at RDU"):
    meta = {"Restrictions": {"value": restrictions}, "Artist": {"value": artist},
            "Categories": {"value": categories}, "ImageDescription": {"value": description}}
    if licence is not None:
        meta["LicenseShortName"] = {"value": licence}
    if url:
        meta["LicenseUrl"] = {"value": url}
    return {"mime": mime,
            "thumburl": "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/N12345.jpg/330px-N12345.jpg?utm_source=x",
            "descriptionurl": "https://commons.wikimedia.org/wiki/File:N12345.jpg",
            "extmetadata": meta}


FILE = "Cessna 172 N12345 at RDU.jpg"
check("CC BY-SA 4.0 photo is kept", tp.refusal(FILE, info()) is None)
check("CC BY-SA 3.0 with a port is kept", tp.refusal(FILE, info(licence="CC BY-SA 3.0 de")) is None)
check("CC BY 2.0 is kept", tp.refusal(FILE, info(licence="CC BY 2.0")) is None)
check("CC0 is kept", tp.refusal(FILE, info(licence="CC0", url="")) is None)
check("public domain is kept, even with no author", tp.refusal(FILE, info(licence="Public domain", artist="", url="")) is None)
check("PD-USGov is kept", tp.refusal(FILE, info(licence="PD-USGov", url="")) is None)
check("OGL is kept", tp.refusal(FILE, info(licence="OGL v1.0", url="http://www.nationalarchives.gov.uk/doc/open-government-licence/version/1/")) is None)
check("GFDL alone is refused", tp.refusal(FILE, info(licence="GFDL 1.2", url="https://www.gnu.org/licenses/fdl-1.2.html")))
check("GFDL with no version is refused", tp.refusal(FILE, info(licence="GFDL")))
check("a non-commercial licence is refused", tp.refusal(FILE, info(licence="CC BY-NC-SA 2.0")))
check("CC BY 1.0 is refused", tp.refusal(FILE, info(licence="CC BY 1.0")))
check("no licence is refused", tp.refusal(FILE, info(licence=None)))
check("a licence written in HTML is read as its text", tp.refusal(FILE, info(licence="<span>CC BY-SA 2.0</span>")) is None)
check("Restrictions are refused (trademark)", tp.refusal(FILE, info(restrictions="trademarked")))
check("Restrictions are refused (personality rights)", tp.refusal(FILE, info(restrictions="<span>personality</span>")))
check("an SVG is refused", tp.refusal("Cessna 172.svg", info(mime="image/svg+xml")))
check("a GIF is refused", tp.refusal("Cessna 172.gif", info(mime="image/gif")))
check("a 3-view drawing is refused", tp.refusal("Cessna 172 3view.png", info(mime="image/png")))
check("a drawing found by its category is refused", tp.refusal(FILE, info(categories="Line drawings of aircraft")))
check("a cockpit is refused", tp.refusal("Cessna 172 cockpit.jpg", info()))
check("a cabin mock-up is refused by its description", tp.refusal(FILE, info(description="Cabin mock-up at a show")))
check("CC BY with no author to credit is refused", tp.refusal(FILE, info(artist="")))
check("CC BY with no licence page is refused", tp.refusal(FILE, info(url="")))

got = tp.entry("Cessna 172", "Q244479", FILE, info())
check("the record's credit is plain text", got["artist"] == "Pat Smith")
check("the record's thumbnail has no tracking query", got["thumb"] == "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/N12345.jpg/330px-N12345.jpg")
check("the record links the file page", got["page"] == "https://commons.wikimedia.org/wiki/File:N12345.jpg")
check("the record keeps the licence page", got["licenceUrl"] == "https://creativecommons.org/licenses/by-sa/4.0")
check("CC0 gets its licence page", tp.entry("x", "Q1", FILE, info(licence="CC0", url=""))["licenceUrl"] == tp.CC0_URL)
check("a long credit is cut to fit", len(tp.entry("x", "Q1", FILE, info(artist="A" * 200))["artist"]) == tp.ARTIST_MAX)

meta = lambda a: {"Artist": {"value": a}}
check("uploader text becomes the user's name", tp.artist_of(meta("The original uploader was Pat at English Wikipedia.")) == "Pat (English Wikipedia)")
check("a derivative file credits the original author",
      tp.artist_of(meta("Old_N12345.jpg: Pat Smith from Raleigh derivative work: Lee (talk)")) == "Pat Smith from Raleigh")
check("links are left out of the credit", tp.artist_of(meta("Pat Smith http://example.com/pat")) == "Pat Smith")

# Boilerplate in the credit names nobody; an own-work file falls back to its uploader.
cmeta = lambda a, c="": {"Artist": {"value": a}, "Credit": {"value": c}}
OWN = '<span class="int-own-work" lang="en">Own work</span>'
for junk in ("own work", "Own work", "OWN WORK.", "unknown", "Unknown author", "anonymous", "Anonymous",
             "self-photographed", "self", "see below", "See below.", "", "  ", "(unknown)",
             "http://example.com/pat", "Own work by uploader"):
    check("boilerplate %r names nobody" % junk, tp.artist_of(cmeta(junk)) == "")
check("own work with no uploader known is no author", tp.artist_of(cmeta("own work", OWN)) == "")
check("own work falls back to the uploader", tp.artist_of(cmeta("own work", OWN), "Pat Smith") == "Pat Smith")
check("an own-work Artist alone falls back to the uploader", tp.artist_of(cmeta("own work"), "Pat") == "Pat")
check("self-photographed falls back to the uploader", tp.artist_of(cmeta("", "self-photographed"), "Pat") == "Pat")
check("a named author wins over the uploader", tp.artist_of(cmeta("Lee Jones", OWN), "Pat") == "Lee Jones")
check("unknown is never credited to the uploader", tp.artist_of(cmeta("unknown", "Flickr"), "Pat") == "")
check("anonymous is never credited to the uploader", tp.artist_of(cmeta("anonymous"), "Pat") == "")
check("see below is never credited to the uploader", tp.artist_of(cmeta("see below"), "Pat") == "")
check("an IP address is no uploader to credit", tp.artist_of(cmeta("own work", OWN), "192.168.1.23") == "")
check("CC BY own work with no uploader is refused", tp.refusal(FILE, info(artist="own work")))
check("CC BY unknown author is refused", tp.refusal(FILE, info(artist="Unknown")))
check("CC BY anonymous is refused", tp.refusal(FILE, info(artist="anonymous")))
own_info = dict(info(artist="own work"), user="Pat Smith")
check("CC BY own work with its uploader is kept", tp.refusal(FILE, own_info) is None)
check("the own-work record credits the uploader", tp.entry("x", "Q1", FILE, own_info)["artist"] == "Pat Smith")
check("public domain with no author is still kept", tp.refusal(FILE, info(licence="Public domain", artist="unknown", url="")) is None)
check("no table entry has a boilerplate credit unless it needs none",
      all(not tp.no_author(dict(r)["artist"]) or tp.free_of_credit(dict(r)["licence"]) for _, r in pairs))
check("no table entry is credited 'own work'",
      not [c for c, r in pairs if "own work" in dict(r)["artist"].lower()])

claims = {"P18": [{"rank": "normal", "mainsnak": {"datavalue": {"value": "b.jpg"}}},
                  {"rank": "deprecated", "mainsnak": {"datavalue": {"value": "c.jpg"}}},
                  {"rank": "preferred", "mainsnak": {"datavalue": {"value": "a.jpg"}}}]}
check("P18 files come preferred first, deprecated left out", tp.images_of(claims) == ["a.jpg", "b.jpg"])
check("the User-Agent names the project and no person", tp.USER_AGENT == "StratoScan-type-photos/1.0 (+https://github.com/mferris/StratoScan)")
check("it asks at most about once a second", tp.GAP_S >= 1.0)
check("its cache is never in the repository by default",
      not str(tp.pathlib.Path(tp.tempfile.gettempdir()).resolve()).startswith(str(tp.ROOT)))

# --- the command line: no network, no writing, unless asked -----------------

import subprocess
import tempfile as _tempfile

SCRIPT = os.path.join(ROOT, "scripts", "type-photos.py")
with open(TABLE, "rb") as f:
    before = f.read()
with _tempfile.TemporaryDirectory() as tmp:
    out = os.path.join(tmp, "out.json")
    empty = os.path.join(tmp, "cache")
    r = subprocess.run([sys.executable, SCRIPT, "--bogus", "--out", out, "--cache", empty],
                       capture_output=True, text=True, timeout=60)
    check("an unknown option exits non-zero", r.returncode != 0)
    check("an unknown option says how to use it", "usage" in r.stderr.lower())
    check("an unknown option writes nothing", not os.path.exists(out) and not os.path.exists(empty))
    r = subprocess.run([sys.executable, SCRIPT, "--help"], capture_output=True, text=True, timeout=60)
    check("--help exits 0 and shows usage", r.returncode == 0 and "usage" in r.stdout.lower() and "--check" in r.stdout)
    r = subprocess.run([sys.executable, SCRIPT, "--check", "--cache", empty, "--out", TABLE],
                       capture_output=True, text=True, timeout=60)
    check("--check with an empty cache fails without going online", r.returncode != 0 and "cache" in r.stderr)
    check("--check makes no cache folder", not os.path.exists(empty))
    check("an empty-cache check is not mistaken for a match", "matches" not in r.stderr)
with open(TABLE, "rb") as f:
    check("none of that touched the table", f.read() == before)

print(f"{checks - len(failures)}/{checks} type photo checks passed")
for f in failures:
    print("  FAILED:", f)
sys.exit(1 if failures else 0)
