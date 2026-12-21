#!/usr/bin/env python3
"""
Local-only proxy for planespotters.net's photo API.

Exists purely because planespotters.net requires a descriptive custom
User-Agent identifying the calling application ("Generic library User-Agent
strings are not accepted" -- see https://www.planespotters.net/photo/api),
and browser fetch()/XMLHttpRequest can never set that header themselves --
it's exclusively controlled by the browser. So this runs server-side on the
Pi instead, listening on 127.0.0.1 only; lighttpd proxies /photo/<hex>
requests to it (see 89-stratoscan-photo-proxy.conf), keeping the browser's
fetch same-origin exactly like aircraft.json/receiver.json already are.

It also serves the pictures of aircraft TYPES (#216): /photo/type?code=C172
answers with the picture itself, for the type codes in the table the page
carries (AIRCRAFT_ART in index.html, copied there from shared/type-photos.json
by scripts/aircraft-art.py). Each picture was chosen once, with its Wikimedia
Commons licence and credit, and is fetched from Wikimedia once, with a
descriptive User-Agent as their policy asks, and then kept on disk, so a panel
opening on the kiosk or a browser at home is never a request to Wikimedia.
/photo/type-qr?code=C172 is a QR code of that picture's Commons page, for the
kiosk, whose screen has no link to tap. Before #216 this searched Wikipedia
for the type's name each time (#33), which could land on the wrong article.

Attribution requirement per planespotters.net's terms of use (photographer
credit + link back to the original photo) is enforced by the *caller*
(index.html), not here -- this just relays photographer/link through
unchanged so the caller has what it needs to comply.
"""
import hashlib
import http.server
import json
import os
import re
import tempfile
import threading
import time
import urllib.parse
import urllib.request

LISTEN = ("127.0.0.1", 8081)
# planespotters.net requires a descriptive User-Agent with a way to reach
# whoever runs the device; a product sets STRATOSCAN_CONTACT to its own.
CONTACT = os.environ.get("STRATOSCAN_CONTACT", "https://github.com/mferris/StratoScan")
USER_AGENT = f"StratoScan/1.0 (+{CONTACT}; ADS-B radar display)"
CACHE_TTL = 24 * 3600
# The whole path, and only the path: it used to be searched for anywhere in
# the path and query, so /anything?/photo/<hex> was a photo request too
# (security review 2026-11-03, SR-01).
HEX_RE = re.compile(r"^/photo/([0-9a-fA-F]{6})$")
# Set by funnel-gateway.py on everything from the public tunnel (and dropped
# from what clients send it). Photos are for the house's own screens: the
# public page asks planespotters itself (2026-10-09), so a request carrying
# it is refused here even if the gateway's filter were ever got round.
PUBLIC_MARKER = "X-FR-Public"
# planespotters not answering is remembered this long, not as "no photo" for
# a day: one slow answer hid an aircraft's photo until the next day (#86,
# 2026-10-26). A type's picture that could not be fetched waits as long.
FAILED_TTL = 60
MAX_BODY = 1_000_000        # an answer is a few KB; never read more than this

cache = {}  # hex -> (timestamp, ttl, response_body_bytes)

# The cache is keyed by a caller-supplied hex code. When this was written
# the service was reachable from the public tunnel; since 2026-10-09 /photo is
# on the gateway's local-only list (and the public marker is refused below),
# so only the house reaches it, but any device on the LAN still can.
# There are 16.7M valid keys and nothing was evicting them, so a walk of
# the keyspace grew this dict without limit. Bounded, oldest-first.
CACHE_MAX = 4096

# Pictures of aircraft types (#216), by ICAO type code. The table is the one
# the page carries, read from the installed page and read again whenever an
# update replaces it, so the page and this service always agree on which
# types have a picture and which picture it is.
TYPE_PATH = "/photo/type"
TYPE_QR_PATH = "/photo/type-qr"
CODE_RE = re.compile(r"[A-Z0-9]{2,4}")     # always fullmatch: "$" would let a newline through
WEB_ROOT = os.environ.get("STRATOSCAN_WEB_ROOT", "/var/www/html")
PAGE = os.path.join(WEB_ROOT, "index.html")
ART_START = "// >>> aircraft-art"
ART_END = "// <<< aircraft-art"
ART_CONST = "const AIRCRAFT_ART = "
# Only Commons' own image servers: the table is checked when it is built, and
# this is checked again before anything is fetched.
THUMB_RE = re.compile(r"^https://(?:thumb|upload)\.wikimedia\.org/wikipedia/commons/[^?#\s]+")
# What a picture may be, by the type its server gives and by its first bytes:
# never anything a browser would run, whatever the server said.
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
MAX_IMAGE = 1_000_000       # a 330 px thumbnail is 20 to 60 KB
# The pictures kept on disk, in all. About 300 types at ~35 KB is ~10 MB, so
# this is room for all of them with some to spare; past it the oldest go.
DISK_CAP = 32 * 1024 * 1024
# systemd's CacheDirectory= when the service has one; a unit whose service
# file predates it (an update cannot change service files) keeps them in its
# private /tmp instead, which is still kept between panel openings.
CACHE_DIR = ((os.environ.get("CACHE_DIRECTORY") or "").split(":")[0]
             or os.path.join(tempfile.gettempdir(), "stratoscan-type-photos"))
_table = {"key": None, "types": {}}
_table_lock = threading.Lock()
type_failed = {}            # code -> when a fetch last failed (kept FAILED_TTL)
type_memory = {}            # code -> (time, ttl, (bytes, type)) when the disk would not take it
_fetch_locks = {}
_fetch_locks_lock = threading.Lock()


def read_table(text):
    """{code: entry} from a page's AIRCRAFT_ART block, or {} if it has none.
    scripts/aircraft-art.py writes one JSON value per line with a comma after
    each, so dropping the commas that close an object makes it JSON."""
    try:
        a = text.index(ART_START)
        b = text.index(ART_END, a)
    except ValueError:
        return {}
    block = text[a:b]
    i = block.find(ART_CONST)
    j = block.rfind("};")
    if i < 0 or j < i:
        return {}
    src = re.sub(r",(\s*\n\s*\})", r"\1", block[i + len(ART_CONST):j + 1])
    try:
        doc = json.loads(src)
    except ValueError:
        return {}
    types = ((doc.get("typePhotos") or {}).get("types")) if isinstance(doc, dict) else None
    if not isinstance(types, dict):
        return {}
    return {c: e for c, e in types.items()
            if isinstance(c, str) and CODE_RE.fullmatch(c) and isinstance(e, dict)
            and isinstance(e.get("thumb"), str) and THUMB_RE.fullmatch(e["thumb"])
            and isinstance(e.get("page"), str) and e["page"].startswith("https://commons.wikimedia.org/")}


def type_table(page=None):
    """The table from the installed page, read again only when the page changes."""
    path = page or PAGE
    try:
        st = os.stat(path)
    except OSError:
        return {}
    key = (path, st.st_mtime_ns, st.st_size)
    with _table_lock:
        if _table["key"] != key:
            try:
                with open(path, encoding="utf-8") as f:
                    types = read_table(f.read())
            except (OSError, ValueError):
                types = {}
            _table.update(key=key, types=types)
        return _table["types"]


def type_code(path, want=TYPE_PATH):
    """The type code asked for at `want`, or None if the request isn't a fair one."""
    parts = urllib.parse.urlsplit(path)
    if parts.path != want:
        return None
    code = (urllib.parse.parse_qs(parts.query).get("code") or [""])[0].upper()
    return code if CODE_RE.fullmatch(code) else None


def image_kind(body, ctype):
    """The picture's content type, if its server's word and its own first bytes
    agree that it is a JPEG, PNG or WebP; None for anything else."""
    ctype = (ctype or "").split(";")[0].strip().lower()
    if ctype not in IMAGE_TYPES or not body:
        return None
    if ctype == "image/jpeg" and body[:3] == b"\xff\xd8\xff":
        return ctype
    if ctype == "image/png" and body[:8] == b"\x89PNG\r\n\x1a\n":
        return ctype
    if ctype == "image/webp" and body[:4] == b"RIFF" and body[8:12] == b"WEBP":
        return ctype
    return None


def get_image(url):
    """(bytes, content type) from Wikimedia, or an exception."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=5) as upstream:
        body = upstream.read(MAX_IMAGE + 1)
        return body, upstream.headers.get("Content-Type")


def _cache_name(code, url):
    # The picture's address is in the name: a table that changes a type's
    # picture gets the new one, and the old file ages out.
    return "%s-%s" % (code, hashlib.sha256(url.encode()).hexdigest()[:16])


def _from_disk(name, cache_dir):
    for ctype, ext in IMAGE_TYPES.items():
        path = os.path.join(cache_dir, name + ext)
        try:
            with open(path, "rb") as f:
                body = f.read(MAX_IMAGE + 1)
        except OSError:
            continue
        if len(body) <= MAX_IMAGE and image_kind(body, ctype):
            return body, ctype
    return None


def _to_disk(name, body, ctype, cache_dir):
    """Keep a picture; False if the disk would not take it. Past DISK_CAP the
    least recently written pictures go first."""
    try:
        os.makedirs(cache_dir, mode=0o700, exist_ok=True)
        path = os.path.join(cache_dir, name + IMAGE_TYPES[ctype])
        tmp = path + ".part"
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, path)
        files = []
        for n in os.listdir(cache_dir):
            fp = os.path.join(cache_dir, n)
            try:
                st = os.stat(fp)
            except OSError:
                continue
            files.append((st.st_mtime, st.st_size, fp))
        total = sum(s for _, s, _ in files)
        for _, size, fp in sorted(files):
            if total <= DISK_CAP:
                break
            if fp == path:
                continue
            try:
                os.remove(fp)
                total -= size
            except OSError:
                pass
        return True
    except OSError:
        return False


def type_image(code, fetch=get_image, table=None, cache_dir=None):
    """(bytes, content type) of the type's picture; False if the table has no
    picture for it; None if it could not be fetched just now."""
    entry = (type_table() if table is None else table).get(code)
    if not entry:
        return False
    cache_dir = cache_dir or CACHE_DIR
    url = entry["thumb"]
    name = _cache_name(code, url)
    with _fetch_locks_lock:
        lock = _fetch_locks.setdefault(code, threading.Lock())
    with lock:                  # two panels at once still make one fetch
        kept = _from_disk(name, cache_dir)
        if kept:
            return kept
        now = time.time()
        mem = type_memory.get(code)
        if mem and mem[2][2] == url:
            return mem[2][:2]
        if now - type_failed.get(code, 0) < FAILED_TTL:
            return None
        try:
            body, ctype = fetch(url)
        except Exception:
            body, ctype = None, None
        kind = image_kind(body, ctype) if body and len(body) <= MAX_IMAGE else None
        if not kind:
            type_failed[code] = now
            return None
        type_failed.pop(code, None)
        if not _to_disk(name, body, kind, cache_dir):
            bounded_put(type_memory, code, (now, 0, (body, kind, url)))
        return body, kind


def bounded_put(store, key, value):
    if len(store) >= CACHE_MAX:
        for k in sorted(store, key=lambda k: store[k][0])[:CACHE_MAX // 4]:
            store.pop(k, None)
    store[key] = value


def qr_svg(text):
    """A QR code as an SVG string, or None if python3-qrcode is missing."""
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return None
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathFillImage,
                      box_size=10, border=2, error_correction=qrcode.constants.ERROR_CORRECT_M)
    return img.to_string(encoding="unicode")


def shape_photo(data):
    """planespotters' JSON, shaped for the page: the thumbnail URLs unchanged
    (their terms: used as returned, loaded by the browser that shows them),
    the photographer for the credit, the photo's page link, and a QR code of
    that link for the kiosk, whose screen has no link to tap: their terms
    accept a QR code the viewer can scan in one action, and not a URL
    printed as text."""
    photos = (data or {}).get("photos") or []
    if not photos:
        return {"found": False}
    p = photos[0]
    link = p.get("link")
    return {
        "found": True,
        "thumb": (p.get("thumbnail") or {}).get("src"),
        "thumbLarge": (p.get("thumbnail_large") or {}).get("src"),
        "link": link,
        "photographer": p.get("photographer"),
        "qr": qr_svg(link) if isinstance(link, str) and link.startswith("https://") else None,
    }


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    def version_string(self):
        return "StratoScan"  # don't advertise the Python/http.server version

    def do_GET(self):
        if self.headers.get(PUBLIC_MARKER) is not None:
            self.send_response(404)
            self.end_headers()
            return
        code = type_code(self.path)
        if code is not None:
            return self._type_photo(code)
        code = type_code(self.path, TYPE_QR_PATH)
        if code is not None:
            return self._type_qr(code)
        m = HEX_RE.search(urllib.parse.urlsplit(self.path).path)
        if not m:
            self.send_response(404)
            self.end_headers()
            return
        hexcode = m.group(1).lower()

        now = time.time()
        cached = cache.get(hexcode)
        if cached and now - cached[0] < cached[1]:
            body = cached[2]
        else:
            result = self._fetch(hexcode)
            body = json.dumps(result or {"found": False}).encode()
            # bounded_put drops the oldest entries rather than clearing: a
            # full flush would let a keyspace walk also evict the aircraft
            # the kiosk is actually showing, turning a memory bound into a
            # way to force repeated upstream fetches.
            bounded_put(cache, hexcode, (now, CACHE_TTL if result else FAILED_TTL, body))

        self._send(200, "application/json", body)

    def _send(self, status, ctype, body, cache="no-store"):
        """Every answer this service gives. Its body is built from a third
        party's answer and served on the kiosk's own origin: never to be read
        as anything but what it says it is (#112), and never run as a page."""
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; sandbox")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(body)

    def _type_photo(self, code):
        got = type_image(code)
        if got is False:
            return self._send(404, "application/json", b'{"found": false}')
        if got is None:     # Wikimedia not answering: the page draws the outline
            return self._send(503, "application/json", b'{"found": false}')
        body, ctype = got
        # A type's picture changes only with the table, so a browser may keep it a day.
        self._send(200, ctype, body, cache="max-age=86400")

    def _type_qr(self, code):
        entry = type_table().get(code)
        svg = qr_svg(entry["page"]) if entry else None
        if not svg:
            return self._send(404, "application/json", b'{"found": false}')
        self._send(200, "image/svg+xml", svg.encode(), cache="max-age=86400")

    def _fetch(self, hexcode):
        """planespotters' answer for a hex, shaped for the page (shape_photo),
        or None if it couldn't be asked."""
        try:
            req = urllib.request.Request(
                f"https://api.planespotters.net/pub/photos/hex/{hexcode}",
                headers={"User-Agent": USER_AGENT},
            )
            with urllib.request.urlopen(req, timeout=5) as upstream:
                data = json.loads(upstream.read(MAX_BODY))
        except Exception:
            return None

        return shape_photo(data)

    def log_message(self, fmt, *args):
        pass  # this gets hit on every detail-panel open; keep the journal quiet


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(LISTEN, Handler).serve_forever()
