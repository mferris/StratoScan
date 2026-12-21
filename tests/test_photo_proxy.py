#!/usr/bin/env python3
"""
Checks for deploy/photo-proxy.py: the type pictures (#216) and planespotters'
answer, shaped for the page.

A type's picture is answered only for a code in the table the page carries
(AIRCRAFT_ART in index.html), fetched from Wikimedia once, kept on disk under
a size cap, and served on the kiosk's own origin as the image it is, with
nosniff. Upstream answers are canned and the disk is a scratch folder;
nothing goes online.

Run: python3 tests/test_photo_proxy.py
"""
import importlib.util
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
spec = importlib.util.spec_from_file_location("photo_proxy", os.path.join(ROOT, "deploy", "photo-proxy.py"))
pp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pp)

failures = []
checks = 0


def check(label, condition):
    global checks
    checks += 1
    if not condition:
        failures.append(label)


# ---- the table, from the page ---------------------------------------------------
page = open(os.path.join(ROOT, "index.html"), encoding="utf-8").read()
shared = json.load(open(os.path.join(ROOT, "shared", "type-photos.json"), encoding="utf-8"))["types"]
table = pp.read_table(page)
check("the proxy reads the page's table, every entry as shared/type-photos.json has it",
      table == shared and len(table) > 100)
check("a page without the block has no table", pp.read_table("<html></html>") == {})
check("nor one whose block is broken", pp.read_table("// >>> aircraft-art\nconst AIRCRAFT_ART = {nope};\n// <<< aircraft-art") == {})

THUMB = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/Cessna_172.jpg/330px-Cessna_172.jpg"
ENTRY = {"thumb": THUMB, "page": "https://commons.wikimedia.org/wiki/File:Cessna_172.jpg",
         "artist": "Pat Smith", "licence": "CC BY-SA 2.0", "title": "Cessna 172"}


def block(types):
    return ("// >>> aircraft-art\nconst AIRCRAFT_ART = {\n    \"outlines\": {},\n    \"typePhotos\": {\n"
            "        \"v\": 1,\n        \"types\": {\n"
            + "".join("            %s: %s,\n" % (json.dumps(k), json.dumps(v)) for k, v in types.items())
            + "        },\n    },\n};\n// <<< aircraft-art\n")


odd = pp.read_table(block({"C172": ENTRY, "c172": ENTRY, "TOOLONG": ENTRY,
                           "EVIL": dict(ENTRY, thumb="https://example.com/x.jpg"),
                           "HTTP": dict(ENTRY, thumb=THUMB.replace("https", "http")),
                           "PAGE": dict(ENTRY, page="https://example.com/")}))
check("only fair codes with a Commons picture and page are kept", list(odd) == ["C172"])

# ---- the request ------------------------------------------------------------------
check("the code comes from ?code=", pp.type_code("/photo/type?code=C172") == "C172")
check("in any case", pp.type_code("/photo/type?code=b738") == "B738")
check("an empty one is refused", pp.type_code("/photo/type?code=") is None)
check("an overlong one is refused", pp.type_code("/photo/type?code=ABCDE") is None)
check("odd characters are refused", pp.type_code("/photo/type?code=C1%0A") is None and pp.type_code("/photo/type?code=../x") is None)
check("the old search by name is gone", pp.type_code("/photo/type?q=Cessna%20172") is None)
check("other paths aren't type lookups", pp.type_code("/photo/a1b2c3") is None and pp.type_code("/photo/typex?code=C172") is None)
check("the QR code has its own path", pp.type_code("/photo/type-qr?code=C172", pp.TYPE_QR_PATH) == "C172"
      and pp.type_code("/photo/type-qr?code=C172") is None)
check("a tail photo path still matches as before", pp.HEX_RE.search("/photo/A1B2C3"))

# ---- what a picture may be ----------------------------------------------------------
JPEG = b"\xff\xd8\xff\xe0" + b"x" * 2000
PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100
check("a JPEG is a JPEG", pp.image_kind(JPEG, "image/jpeg") == "image/jpeg")
check("a PNG is a PNG, whatever follows its type", pp.image_kind(PNG, "image/png; charset=binary") == "image/png")
check("a page is never a picture", pp.image_kind(b"<html><script>", "text/html") is None)
check("nor HTML that calls itself a JPEG", pp.image_kind(b"<html><script>", "image/jpeg") is None)
check("nor an SVG, which can carry script", pp.image_kind(b"<svg/>", "image/svg+xml") is None)

# ---- fetched once, kept on disk -----------------------------------------------------
tmp = tempfile.mkdtemp(prefix="pp-test-")
asked = []


def fetch(url):
    asked.append(url)
    return JPEG, "image/jpeg"


t = {"C172": ENTRY}
got = pp.type_image("C172", fetch, table=t, cache_dir=tmp)
check("a type in the table gets its picture", got == (JPEG, "image/jpeg"))
check("asked from the table's own address", asked == [THUMB])
again = pp.type_image("C172", fetch, table=t, cache_dir=tmp)
check("the second time it comes from disk, not Wikimedia", again == (JPEG, "image/jpeg") and len(asked) == 1)
check("kept as one file, named for the type", os.listdir(tmp) and all(n.startswith("C172-") for n in os.listdir(tmp)))
moved = {"C172": dict(ENTRY, thumb=THUMB.replace("Cessna_172", "Cessna_172S"))}
pp.type_image("C172", fetch, table=moved, cache_dir=tmp)
check("a table that changes the picture gets the new one", len(asked) == 2 and asked[-1] == moved["C172"]["thumb"])
check("a type not in the table is no picture, and nothing is asked",
      pp.type_image("ZZZZ", fetch, table=t, cache_dir=tmp) is False and len(asked) == 2)


def broken(url):
    raise OSError("offline")


tmp2 = tempfile.mkdtemp(prefix="pp-test-")
check("Wikimedia not answering is not the same as no picture",
      pp.type_image("C172", broken, table=t, cache_dir=tmp2) is None)
check("and is not asked again for a minute", pp.type_image("C172", fetch, table=t, cache_dir=tmp2) is None
      and len(asked) == 2 and pp.FAILED_TTL <= 60)
pp.type_failed.clear()
check("a server answering with a page is refused, and not kept",
      pp.type_image("C172", lambda u: (b"<html>", "text/html"), table=t, cache_dir=tmp2) is None and not os.listdir(tmp2))
pp.type_failed.clear()
check("so is an answer too big for a thumbnail",
      pp.type_image("C172", lambda u: (JPEG + b"x" * pp.MAX_IMAGE, "image/jpeg"), table=t, cache_dir=tmp2) is None)
pp.type_failed.clear()

# The cap: past it the oldest pictures go, never the one just written.
tmp3 = tempfile.mkdtemp(prefix="pp-test-")
cap, pp.DISK_CAP = pp.DISK_CAP, 5000
many = {"T%d" % i: dict(ENTRY, thumb=THUMB.replace("Cessna_172", "T%d" % i)) for i in range(6)}
for i, code in enumerate(many):
    pp.type_image(code, fetch, table=many, cache_dir=tmp3)
    os.utime(os.path.join(tmp3, [n for n in os.listdir(tmp3) if n.startswith(code + "-")][0]), (1000 + i, 1000 + i))
size = sum(os.path.getsize(os.path.join(tmp3, n)) for n in os.listdir(tmp3))
check("the pictures on disk stay under the cap", size <= pp.DISK_CAP)
check("the newest is kept", any(n.startswith("T5-") for n in os.listdir(tmp3)))
check("the oldest went first", not any(n.startswith("T0-") for n in os.listdir(tmp3)))
pp.DISK_CAP = cap

# A disk that will not take it: the picture is still served, and kept in memory.
pp.type_memory.clear()
blocked = os.path.join(tmp, "a-file-not-a-folder")
open(blocked, "w").close()
n0 = len(asked)
check("a full or read-only disk still serves the picture", pp.type_image("C172", fetch, table=t, cache_dir=blocked) == (JPEG, "image/jpeg"))
check("and does not ask again", pp.type_image("C172", fetch, table=t, cache_dir=blocked) == (JPEG, "image/jpeg") and len(asked) == n0 + 1)
check("the cache folder is the service's own, else a private temporary one",
      "CACHE_DIRECTORY" in open(os.path.join(ROOT, "deploy", "photo-proxy.py")).read()
      and "CacheDirectory=stratoscan-photo-proxy" in open(os.path.join(ROOT, "deploy", "stratoscan-photo-proxy.service")).read())

# ---- the answers ----------------------------------------------------------------------


def answer(path, headers=None):
    h = pp.Handler.__new__(pp.Handler)
    h.path, h.wfile, h.headers = path, io.BytesIO(), headers or {}
    sent = {"status": None, "headers": {}}
    h.send_response = lambda code, *a: sent.__setitem__("status", code)
    h.send_header = lambda k, v: sent["headers"].__setitem__(k, v)
    h.end_headers = lambda: None
    h.do_GET()
    return sent["status"], sent["headers"], h.wfile.getvalue()


real_table, real_image = pp.type_table, pp.type_image
pp.type_table = lambda page=None: {"C172": ENTRY}
pp.type_image = lambda code, *a, **k: (JPEG, "image/jpeg") if code == "C172" else False
st, hd, body = answer("/photo/type?code=C172")
check("the picture is served as itself", st == 200 and hd.get("Content-Type") == "image/jpeg" and body == JPEG)
check("with nosniff, and a policy that runs nothing",
      hd.get("X-Content-Type-Options") == "nosniff" and "sandbox" in hd.get("Content-Security-Policy", ""))
st, hd, body = answer("/photo/type?code=ZZZZ")
check("a type with no picture is a 404, as JSON with nosniff",
      st == 404 and hd.get("Content-Type") == "application/json" and hd.get("X-Content-Type-Options") == "nosniff")
pp.type_image = lambda code, *a, **k: None
check("a picture that could not be fetched is a 503", answer("/photo/type?code=C172")[0] == 503)
check("a request marked public is refused", answer("/photo/type?code=C172", {"X-FR-Public": "1"})[0] == 404)
check("the old search by name is refused", answer("/photo/type?q=Cessna")[0] == 404)
st, hd, body = answer("/photo/type-qr?code=C172")
if pp.qr_svg("https://commons.wikimedia.org/") is None:
    check("no python3-qrcode, no QR code", st == 404)
    print("note: python3-qrcode is not installed on this machine; the unit has it")
else:
    check("the QR code of the picture's page is an SVG, with nosniff and a sandbox",
          st == 200 and hd.get("Content-Type") == "image/svg+xml" and b"<svg" in body
          and hd.get("X-Content-Type-Options") == "nosniff" and "sandbox" in hd.get("Content-Security-Policy", ""))
check("no QR code for a type with no picture", answer("/photo/type-qr?code=ZZZZ")[0] == 404)
pp.type_table, pp.type_image = real_table, real_image

# The table is read again when the page changes, not on every request.
tmpage = os.path.join(tmp, "index.html")
open(tmpage, "w").write(block({"C172": ENTRY}))
check("the installed page's table is read", list(pp.type_table(tmpage)) == ["C172"])
open(tmpage, "w").write(block({"C172": ENTRY, "PA28": ENTRY}))
os.utime(tmpage, (2000, 2000))
check("and read again once an update replaces the page", sorted(pp.type_table(tmpage)) == ["C172", "PA28"])
check("no page, no table", pp.type_table(os.path.join(tmp, "missing.html")) == {})

# ---- the caches stay bounded -----------------------------------------------------------
store = {}
for i in range(pp.CACHE_MAX + 10):
    pp.bounded_put(store, i, (i, 0, b""))
check("the caches stay bounded", len(store) <= pp.CACHE_MAX)
check("dropping the oldest first", 0 not in store and pp.CACHE_MAX + 9 in store)

# ---- planespotters' answer, shaped for the page ------------------------------------------
# URLs unchanged, the credit, the link, and a QR code of the link for the
# kiosk (their terms, 2026-10-09). These checks used to sit after the exit
# below, so they never ran.
shaped = pp.shape_photo({"photos": [{"thumbnail": {"src": "https://cdn.planespotters.net/t.jpg"},
                                     "thumbnail_large": {"src": "https://cdn.planespotters.net/l.jpg"},
                                     "link": "https://www.planespotters.net/photo/1/x", "photographer": "Pat"}]})
check("the thumbnails are passed on unchanged", shaped["thumb"] == "https://cdn.planespotters.net/t.jpg" and shaped["thumbLarge"] == "https://cdn.planespotters.net/l.jpg")
check("the photographer and the link come with them", shaped["photographer"] == "Pat" and shaped["link"] == "https://www.planespotters.net/photo/1/x")
qr = shaped.get("qr")
check("a QR code of the link is included for the kiosk (or None without python3-qrcode here)",
      qr is None or ("<svg" in qr and "path" in qr))
check("no photo, no QR", pp.shape_photo({"photos": []}) == {"found": False})
check("the User-Agent names a contact", "+https://" in pp.USER_AGENT)

print(f"{checks - len(failures)}/{checks} photo proxy checks passed")
for f in failures:
    print("  FAILED:", f)
sys.exit(1 if failures else 0)
