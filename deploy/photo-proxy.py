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

It also answers /photo/type?q=<aircraft type> with a representative photo of
that type from Wikipedia's lead image, credited from Wikimedia Commons (#33):
the page used to ask Wikipedia and Commons itself, so every public visitor's
browser called them. Now the unit does, once per type, with a descriptive
User-Agent as Wikimedia's policy asks.

Attribution requirement per planespotters.net's terms of use (photographer
credit + link back to the original photo) is enforced by the *caller*
(index.html), not here -- this just relays photographer/link through
unchanged so the caller has what it needs to comply.
"""
import html.parser
import http.server
import json
import os
import re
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
# 2026-10-26).
FAILED_TTL = 60
MAX_BODY = 1_000_000        # an answer is a few KB; never read more than this
# The three questions behind a type's photo, in all, at most this long (#86).
TYPE_BUDGET_S = 8

cache = {}  # hex -> (timestamp, ttl, response_body_bytes)

# The cache is keyed by a caller-supplied hex code. When this was written
# the service was reachable from the public tunnel; since 2026-10-09 /photo is
# on the gateway's local-only list (and the public marker is refused below),
# so only the house reaches it, but any device on the LAN still can.
# There are 16.7M valid keys and nothing was evicting them, so a walk of
# the keyspace grew this dict without limit. Bounded, oldest-first.
CACHE_MAX = 4096

# Representative photos, keyed by the type's label. A type with no photo is
# remembered for an hour, not a day, in case the miss was a hiccup.
TYPE_PATH = "/photo/type"
TYPE_MAX_LEN = 80
TYPE_MISS_TTL = 3600
type_cache = {}  # label -> (timestamp, ttl, body)
WIKI_SEARCH = "https://en.wikipedia.org/w/api.php?action=query&list=search&srlimit=1&format=json&srsearch="
WIKI_SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/"
COMMONS_INFO = ("https://commons.wikimedia.org/w/api.php?action=query&prop=imageinfo"
                "&iiprop=extmetadata&format=json&titles=")
# Only files on Commons are freely licensed; a file on English Wikipedia
# itself may be non-free "fair use", which doesn't extend to this app.
COMMONS_FILE_RE = re.compile(r"/wikipedia/commons/(?:thumb/)?[0-9a-f]/[0-9a-f]{2}/([^/]+)")


class _Text(html.parser.HTMLParser):
    """The text of Commons' Artist field, which is HTML (often a user link)."""
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def html_text(s):
    t = _Text()
    t.feed(s or "")
    return " ".join("".join(t.parts).split())


def get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=4) as upstream:
        return json.loads(upstream.read(MAX_BODY))


def type_label(path):
    """The aircraft type asked for, or None if the request isn't a fair one."""
    parts = urllib.parse.urlsplit(path)
    if parts.path != TYPE_PATH:
        return None
    q = (urllib.parse.parse_qs(parts.query).get("q") or [""])[0].strip()
    if not q or len(q) > TYPE_MAX_LEN or not q.isprintable():
        return None
    return q


def representative_photo(label, fetch=get_json):
    """Wikipedia's lead image for the type, with its Commons credit; found
    False if there's none, it isn't on Commons, or it has no license; None
    if it couldn't ask, the three questions within TYPE_BUDGET_S in all."""
    deadline = time.monotonic() + TYPE_BUDGET_S

    def ask(url):
        if time.monotonic() > deadline:
            raise TimeoutError("out of time for this type")
        return fetch(url)

    try:
        hits = (ask(WIKI_SEARCH + urllib.parse.quote(label)).get("query") or {}).get("search") or []
        if not hits:
            return {"found": False}
        summary = ask(WIKI_SUMMARY + urllib.parse.quote(hits[0]["title"].replace(" ", "_"), safe=""))
        thumb = (summary.get("thumbnail") or {}).get("source") or ""
        m = COMMONS_FILE_RE.search(thumb)
        if not thumb.startswith("https://") or not m:
            return {"found": False}
        file = urllib.parse.unquote(m.group(1))
        pages = (ask(COMMONS_INFO + urllib.parse.quote("File:" + file)).get("query") or {}).get("pages") or {}
        info = (next(iter(pages.values()), {}).get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        licence = html_text((meta.get("LicenseShortName") or {}).get("value"))
        if not licence:
            return {"found": False}
        return {
            "found": True,
            "thumb": thumb,
            "artist": (html_text((meta.get("Artist") or {}).get("value")) or "Unknown")[:80],
            "license": licence[:40],
            "page": "https://commons.wikimedia.org/wiki/File:" + urllib.parse.quote(file),
        }
    except Exception:
        return None  # couldn't ask: not remembered as a miss for long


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
        label = type_label(self.path)
        if label is not None:
            return self._type_photo(label)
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

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        # Its body is built from a third party's answer and served on the
        # kiosk's own origin: never to be read as anything but JSON (#112).
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _type_photo(self, label):
        now = time.time()
        cached = type_cache.get(label)
        if cached and now - cached[0] < cached[1]:
            body = cached[2]
        else:
            result = representative_photo(label)
            body = json.dumps(result or {"found": False}).encode()
            ttl = CACHE_TTL if result and result["found"] else TYPE_MISS_TTL if result else 60
            bounded_put(type_cache, label, (now, ttl, body))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        # Its body is built from a third party's answer and served on the
        # kiosk's own origin: never to be read as anything but JSON (#112).
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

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
