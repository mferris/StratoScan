#!/usr/bin/env python3
"""
Local-only reverse proxy sitting between Tailscale Funnel and lighttpd.

Funnel makes whatever it points at reachable by anyone on the public
internet, unauthenticated -- lighttpd (127.0.0.1:80) also serves the LAN
and the kiosk itself, which both legitimately need exact data (readsb's own
signal-range/MLAT math depends on the real configured position; nothing
about that changes here). This gateway is what Funnel is pointed at instead
of lighttpd directly, so only the copy that actually leaves the house over
the public internet gets filtered -- LAN/kiosk traffic never touches this
process at all.

Public traffic only reads: GET and HEAD, and a browser's violation report to
/csp-report; anything else is refused before it is proxied (2026-10-26).
Most reads go through unchanged. The ones rewritten on the way out (see
PUBLIC_REWRITES) are the answers worked out from the receiver's position:
/tar1090/data/receiver.json (readsb's own receiver-location endpoint, which
index.html's loadHome() fetches to auto-center the radar) has its lat/lon
rounded to 2 decimal places -- about 0.7 miles of fuzz, plenty to keep the
map/radar centered correctly at the app's actual range scale, but no longer
a literal street address to anyone who curls the Funnel URL -- and the
others lose what is measured from the exact position.
"""
import base64
import hashlib
import http.server
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

UPSTREAM = "http://127.0.0.1:80"
LISTEN = ("127.0.0.1", 8085)
ROUNDED_PATH = "/tar1090/data/receiver.json"
# readsb puts every aircraft's distance and bearing FROM THE ANTENNA in
# aircraft.json (r_dst, r_dir). With the aircraft's own lat/lon, that locates
# the antenna exactly: measured 2026-09-28 against RDU's public URL, three
# aircraft put it within 54 m, which made rounding receiver.json pointless.
# Public requests get the feed without them; the page falls back to
# computing range from the (rounded) receiver position.
#
# Since 2026-12-28 it is a list of what may leave, not of what may not: only
# the fields named here, so anything else readsb writes, now or in a later
# version, stays home until someone adds it on purpose. They are what an
# aircraft says of itself, which the app reads (RawAircraft in
# ios/Shared/Aircraft.swift) or tar1090's own page needs to draw it ("type",
# "seen"). Nothing the receiver measures or counts belongs in this list.
STRIPPED_PATH = "/tar1090/data/aircraft.json"
READSB_PUBLIC_TOP = frozenset({"now", "aircraft"})
READSB_PUBLIC_FIELDS = frozenset({
    "hex", "type", "flight", "lat", "lon", "alt_baro", "alt_geom", "gs", "track", "true_heading", "mag_heading",
    "calc_track", "baro_rate", "geom_rate", "squawk", "emergency", "category", "dbFlags", "seen", "seen_pos"})
# The core feed names a private aircraft's registered owner, which for a
# private aircraft is a person. The radar's own screens show it; a stranger
# looking at the public page does not get a person's name beside a live position
# (legal audit 2026-10-09 item 10; privacy audit 2026-10-12). Stripped here,
# so the owner's screens on the LAN, which never pass this gateway, keep it.
CORE_FEED_PATH = "/api/aircraft"
CORE_FEED_PUBLIC_STRIPPED = ("owner",)
# And, as for readsb's file, only the fields named here (2026-12-28): what the
# public page (fromCore in index.html) and the app read of the core feed.
# tests/test_public_feed_fields.py holds this to both, and to what the feed sends.
CORE_PUBLIC_TOP = frozenset({"now", "heardAt", "flags", "counts", "aircraft"})
CORE_PUBLIC_FIELDS = frozenset({
    "hex", "source", "band", "flight", "lat", "lon", "alt", "gs", "track", "vrate", "squawk", "category", "emergency",
    "seen", "seenPos", "operator", "reg", "type", "dbFlags", "notable", "rare", "sightings", "route", "owner"})
# Where each aircraft has been: seconds ago, lat, lon, altitude.
TRAILS_PATH = "/api/trails"
TRAILS_PUBLIC_TOP = frozenset({"now", "keepS", "trails"})
TRAIL_POINT_PARTS = 4

# Under these, only the files named may answer publicly. readsb writes more
# than the page needs, and the rest locate the antenna exactly, which the two
# rewrites above exist to prevent (found 2026-10-04 on the live tunnel):
#   aircraft.binCraft.zst  the binary feed tar1090 prefers; its header carries
#                          the receiver's position unrounded (35.877612 where
#                          the rounded receiver.json said 35.88)
#   outline.json           the range outline, drawn around the antenna
#   history_*.json, chunks/  past aircraft.json snapshots, r_dst and r_dir intact
#   globe_history/, traces/  per-aircraft traces, likewise
#   stats.json             readsb's statistics, which include figures
#                          measured from the receiver's position; neither
#                          the page nor tar1090's own page reads it (2026-10-26)
# The three allowed are the two rewritten above and status.json (the time and
# readsb's uptime). The public receiver.json also turns binCraft, zstd,
# outlineJson and history off, so tar1090's own page asks for none of them.
TAR1090_PRIVATE_PREFIXES = ("/tar1090/data", "/tar1090/chunks", "/tar1090/globe_history")
TAR1090_PUBLIC_FILES = frozenset({"/tar1090/data/aircraft.json", "/tar1090/data/receiver.json",
                                  "/tar1090/data/status.json"})
PUBLIC_RECEIVER_FLAGS = {"binCraft": False, "zstd": False, "outlineJson": False, "history": 0}
COORD_PRECISION = 2  # decimal places -- ~0.7mi at this latitude
# The address a location was set from stays in setupd's own files and the
# owner's settings (#108, 2026-12-04); nothing the gateway passes holds it.
# Refused here as well, so a receiver.json that ever carried one still
# leaves the house without it.
PUBLIC_RECEIVER_REFUSED = ("address",)

# Paths refused for public (Funnel) traffic. /wake physically powers the
# kiosk's display on; harmless in isolation, but it is an unauthenticated
# side effect on hardware in someone's house, and nothing off-LAN has any
# business reaching it. The kiosk and the rest of the LAN talk to lighttpd
# directly and are unaffected by this.
# /tts is text-to-speech: CPU-heavy synthesis on the unit, which only the
# house needs; a public caller could otherwise keep the Pi busy talking.
# /data/notable-people.json names well-known people's aircraft (notable-db.py):
# shown on the owner's own screens, never on the public page.
# /data/power.json is the unit's own power health: nobody else's business.
# /api/watch- is kept for the flights and aircraft the household watches (#160).
# /api/watch-heard (core-feed.py) answers there: when each aircraft was last heard.
LOCAL_ONLY_PATHS = ("/wake", "/setup", "/tts", "/photo", "/data/notable-people", "/data/power", "/api/watch-")

# Paths that may be READ publicly but must not be WRITTEN publicly.
#
# The shared stores accept POSTs with no authentication -- fine when the only
# clients were on the LAN, but the Funnel makes them writable by anyone
# holding the URL. Verified: a POST through the tunnel successfully injected
# a fake sighting. A stranger could pollute the sighting counts and the
# approach heatmap, which is months of accumulated data.
#
# Reads stay open, because the page itself needs them from public viewers.
# A write to one of these is answered 403, which is what the page's storeWrite
# stops on (#67); every other path answers a write 405 (PUBLIC_METHODS).
READ_ONLY_PUBLIC_PATHS = ("/sightings", "/approaches", "/network", "/api")

# The only methods the public address answers (2026-10-26), apart from a
# browser's POST to /csp-report. The public page and the app away from home
# only ever read, and the rewrites below are for reads: a HEAD goes through
# the same rewrite as a GET and gets its headers without the body.
PUBLIC_METHODS = ("GET", "HEAD")

# A GET or HEAD carries no body, and one that claims to is refused before
# anything is read (SR-23, 2026-11-15). The gateway used to read whatever
# Content-Length a public GET named, whole, into memory, and hand it on to
# lighttpd; the tunnel passes such bodies along. Nothing is read now and
# nothing is sent upstream as a body. The one body the public address takes
# is a browser's violation report, at most CSP_REPORT_MAX_BYTES.
def claims_body(headers):
    """Whether a request's headers say a body follows: any Transfer-Encoding,
    or a Content-Length that is not plain zero."""
    if headers.get("Transfer-Encoding") is not None:
        return True
    lengths = headers.get_all("Content-Length") or []
    return any(v.strip().strip("0") != "" or not v.strip() for v in lengths)

# There is no limit on how many requests are answered at once, on purpose.
# One was tried on 2026-11-15 (48, closing the next connection unanswered)
# and taken out the same day: a few slow connections held every place, and
# the public address then answered nobody. Each connection still gives up on
# a silent client after the handler's 30 s.

# tar1090's URL parameters that point its page at another server for data or
# map tiles (aiscatcher_server, droneJson, customTiles; tar1090 reads names
# case-blind). Nothing on the public page uses them, so a public request
# carrying one is refused, on any path (2026-10-26). customTiles=remove is
# tar1090's own way to forget a stored tile address, and stays allowed.
REFUSED_PARAMS = frozenset({"aiscatcher_server", "dronejson", "customtiles"})

# A future edit that empties or mistypes this list would silently expose the
# device's privileged endpoints to the public internet. Fail loudly instead.
assert "/wake" in LOCAL_ONLY_PATHS and "/setup" in LOCAL_ONLY_PATHS \
    and "/data/notable-people" in LOCAL_ONLY_PATHS and "/api/watch-" in LOCAL_ONLY_PATHS, \
    "LOCAL_ONLY_PATHS must keep /wake, /setup, the named aircraft and the watched flights off the public tunnel"

# How a listed path is matched. This MUST mirror how lighttpd decides which
# backend a request reaches, or the two disagree and the gap is an exposure.
#
# lighttpd routes on a bare regex prefix -- $HTTP["url"] =~ "^/setup" -- so
# /setupx, /setup-ui.html and /wakeup all reach the privileged backends.
# This gateway used to match only the exact path or "<path>/", which is
# strictly narrower. The difference was live and reachable from the public
# internet: /setupx returned the setup server's own 401 (its session auth was
# the only thing left standing), /wakeup reached the wake service, and POST
# /sightingsx and /networkx sailed past the read-only guard into the stores.
#
# Prefix matching is deliberately broader than lighttpd's, not narrower:
# match_key() casefolds, so /SETUP is refused here even though lighttpd's
# regex is case-sensitive and would not have routed it. Over-refusing on the
# public tunnel costs nothing -- no legitimate public path begins with any of
# these prefixes.
def _matches(base, paths):
    return any(base.startswith(p) for p in paths)


# ---- the one path a public request names (SR-01, 2026-11-04) ----------------
# The gateway used to decide on one path and forward another. It decoded the
# path up to four times and collapsed dot segments to decide, then forwarded
# the client's own bytes, which lighttpd decodes only once. A path that is
# still encoded after one decode meant something different to each of them,
# and lighttpd's static handler also serves a file with anything after its
# name. Between the two, files and backends the filter refuses could be
# reached (security review 2026-11-03, SR-01).
#
# Now a public path is decoded exactly once, which is what lighttpd does, and
# a path that is still ambiguous after that is refused outright: one with a
# '%' left in it, a dot segment or '..' anywhere, an empty segment ('//'), a
# backslash, a ';', or any byte that is not printable ASCII or a space (a
# control character, a NUL, or anything a lax UTF-8 decoder might turn into
# a dot). No page or app asks for such a path; a space is allowed, for the
# offline map's font folders ("Noto Sans Regular"). What is left has nothing
# for lighttpd to decode or collapse, so the path decided on is byte for byte
# the path lighttpd routes on, and it is the path forwarded: the request goes
# upstream re-encoded from it, never as the client spelled it.
_REFUSED_IN_PATH = ("%", "\\", ";", "//", "..")
_UPSTREAM_SAFE = "/-._~!$&'()*+,=:@"


def canonical_path(target):
    """The path a public request-target names, decoded exactly once, or None
    when the request must be refused (400). The query is not part of it."""
    if not isinstance(target, str) or not target.startswith("/"):
        return None                              # "*", absolute-form, empty
    if any(not 0x21 <= ord(c) <= 0x7e for c in target):
        return None                              # the query too: it goes upstream as sent
    raw = target.split("#", 1)[0].partition("?")[0]
    try:
        path = urllib.parse.unquote_to_bytes(raw).decode("ascii")
    except (UnicodeDecodeError, ValueError):
        return None                              # an escape for a byte past ASCII
    if any(not 0x20 <= ord(c) <= 0x7e for c in path):
        return None                              # %00, %0a, %7f, %c0%ae ...
    if any(t in path for t in _REFUSED_IN_PATH):
        return None
    if "." in path.split("/"):                   # /./ and a trailing /.
        return None
    return path


def request_query(target):
    """The query string exactly as the client sent it (without the '?')."""
    return target.split("#", 1)[0].partition("?")[2]


def match_key(path):
    """What the deny lists and rewrites compare against: the canonical path
    without trailing slashes, casefolded (broader than lighttpd, on purpose)."""
    return (path.rstrip("/") or "/").casefold()


def upstream_target(path, query):
    """The request-target sent to lighttpd: the canonical path re-encoded, so
    that lighttpd's one decode gives back exactly `path`, and the query as
    the client sent it."""
    return urllib.parse.quote(path, safe=_UPSTREAM_SAFE) + ("?" + query if query else "")


def _only(d, keys):
    return {k: v for k, v in d.items() if k in keys}


def _public_list(data, top, fields):
    """An aircraft list with only the `top` fields, and of each aircraft only
    `fields`. An answer of any other shape is empty: nothing unknown leaves."""
    if not isinstance(data, dict) or not isinstance(data.get("aircraft"), list):
        return {}
    data = _only(data, top)
    data["aircraft"] = [_only(a, fields) for a in data["aircraft"] if isinstance(a, dict)]
    return data


def public_readsb(data):
    """aircraft.json for a public viewer: READSB_PUBLIC_FIELDS and no more."""
    return _public_list(data, READSB_PUBLIC_TOP, READSB_PUBLIC_FIELDS)


def strip_owners(data):
    """The core feed's answer without registered owners (CORE_FEED_PUBLIC_STRIPPED)."""
    if isinstance(data, dict) and isinstance(data.get("aircraft"), list):
        for a in data["aircraft"]:
            if isinstance(a, dict):
                for k in CORE_FEED_PUBLIC_STRIPPED:
                    if k in a:
                        a[k] = None
    return data


def round_receiver(data):
    """receiver.json at COORD_PRECISION, telling tar1090 to ask for none of
    the refused files."""
    if isinstance(data, dict):
        for key in ("lat", "lon"):
            if isinstance(data.get(key), (int, float)):
                data[key] = round(data[key], COORD_PRECISION)
        for key in PUBLIC_RECEIVER_REFUSED:
            data.pop(key, None)
        data.update(PUBLIC_RECEIVER_FLAGS)
    return data


# ---- what is measured from the receiver's position (2026-10-26) -------------
# Close passes ("nearby") are counted against the radar's exact position, and
# the sighting store's 'far' and 'near' records are ranges from it. Public
# answers carry neither: close-pass counts are emptied (null, as owners are,
# so the shapes stay), and the range records are whole nautical miles with
# no aircraft and no time, from a copy (PublicRangeRecords). The core feed's
# ring counts are emptied too, and core-feed.py and network-compare.py now
# work their rings out from the rounded position anyway. The radar's own
# screens and the phone at home read these services directly and keep all
# of it.
RANGE_RECORDS = ("far", "near")

# A range record moves the moment an aircraft beats it, so even in whole
# nautical miles the live value says when some aircraft crossed a range from
# the antenna. The public gets a copy taken at most once a day instead, and
# when a record moved is lost in that day (2026-10-26).
RANGE_RECORDS_REFRESH_S = 86400


def _whole_nm(records):
    """The range records as whole nautical miles: no aircraft, no time. A
    record without a number goes altogether."""
    out = {}
    for k in RANGE_RECORDS:
        r = records.get(k)
        v = r.get("v") if isinstance(r, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[k] = {"v": float(round(v))}
    return out


class PublicRangeRecords:
    """The range records a public viewer sees: a whole-nm copy of the live
    ones, taken at most once every RANGE_RECORDS_REFRESH_S and shared by
    /sightings/stats and /sightings/year, which carry the same records."""

    def __init__(self, now=time.monotonic):
        self.now = now
        self.lock = threading.Lock()
        self.copy = None
        self.taken = 0.0

    def public(self, live):
        t = self.now()
        with self.lock:
            if self.copy is None or t - self.taken >= RANGE_RECORDS_REFRESH_S:
                self.copy, self.taken = _whole_nm(live), t
            return {k: dict(v) for k, v in self.copy.items()}


PUBLIC_RANGE_RECORDS = PublicRangeRecords()


def _empty_nearby(d):
    if isinstance(d, dict) and "nearby" in d:
        d["nearby"] = None


# The network's aircraft (2026-12-11) come from FlyItalyADSB for this radar's
# own screens and are not to be published again, so a public answer has none
# of them. core-feed.py and network-compare.py leave them out of anything
# asked with the public marker; the rewrites here leave them out again, so a
# mistake in one place is not enough.

def public_core_feed(data):
    """The core feed for a public viewer: the antenna's aircraft only, with
    CORE_PUBLIC_FIELDS and no more, no owners, no ring counts, no close-pass
    counts."""
    data = strip_owners(_public_list(data, CORE_PUBLIC_TOP, CORE_PUBLIC_FIELDS))
    if "aircraft" in data:
        data["aircraft"] = [a for a in data["aircraft"] if a.get("source") != "network"]
        if "counts" in data:
            data["counts"] = None
        for a in data["aircraft"]:
            _empty_nearby(a.get("sightings"))
    return data


def public_trails(data):
    """/api/trails for a public viewer: its points, and nothing added to them."""
    if not isinstance(data, dict) or not isinstance(data.get("trails"), dict):
        return {}
    data = _only(data, TRAILS_PUBLIC_TOP)
    data["trails"] = {h: [p[:TRAIL_POINT_PARTS] for p in pts if isinstance(p, list)]
                      for h, pts in data["trails"].items() if isinstance(pts, list)}
    return data


def public_network(data):
    """/network for a public viewer: the scorecard, no aircraft."""
    if isinstance(data, dict):
        data["ac"], data["public"] = [], True
    return data


def public_sighting_counts(data):
    """GET /sightings for a public viewer: each aircraft's visits, no close
    passes, and not the aircraft the antenna never heard (no visits): those
    are on file only because the network reported them."""
    if not isinstance(data, dict):
        return {}
    data = {h: _only(v, ("total", "nearby")) for h, v in data.items() if isinstance(v, dict) and v.get("total") != 0}
    for v in data.values():
        _empty_nearby(v)
    return data


def public_unclassified(data):
    """/sightings/unclassified for a public viewer: nothing. It is the page's
    to-do list for filling in the store, which a public page can't write, and
    it names aircraft only the network reported."""
    return {"hexes": [], "remaining": 0}


def public_sighting_summary(data, range_records=None):
    """/sightings/stats or /sightings/year for a public viewer. The range
    records come from `range_records` (PUBLIC_RANGE_RECORDS unless given)."""
    if not isinstance(data, dict):
        return data
    _empty_nearby(data)
    for group in ("byOp", "byKind"):
        if isinstance(data.get(group), dict):
            for v in data[group].values():
                _empty_nearby(v)
    # Today's tally goes whole, its visits with its close passes: the app's
    # Logbook reads today as two numbers, and fails the whole screen on a null
    # (LogToday); a missing today it shows as unknown.
    if "today" in data:
        data["today"] = None
    records = data.get("records")
    if isinstance(records, dict):
        live = {k: records.pop(k, None) for k in RANGE_RECORDS}
        records.update((range_records or PUBLIC_RANGE_RECORDS).public(live))
    return data


def refused_query(path):
    """Whether a request's query names one of REFUSED_PARAMS, in any spelling
    tar1090 would read as that name."""
    query = path.split("#", 1)[0].partition("?")[2]
    for name, value in urllib.parse.parse_qsl(query, keep_blank_values=True):
        for _ in range(4):                      # as _normalise: %255F is still an underscore
            decoded = urllib.parse.unquote(name)
            if decoded == name:
                break
            name = decoded
        name = name.strip().casefold()
        if name in REFUSED_PARAMS and not (name == "customtiles" and value == "remove"):
            return True
    return False


# The answers rewritten for public viewers, by the path each is for. A GET or
# HEAD of any spelling that reaches one is served through its rewrite.
PUBLIC_REWRITES = {
    ROUNDED_PATH: round_receiver,
    STRIPPED_PATH: public_readsb,
    CORE_FEED_PATH: public_core_feed,
    TRAILS_PATH: public_trails,
    "/network": public_network,
    "/sightings": public_sighting_counts,
    "/sightings/unclassified": public_unclassified,
    "/sightings/stats": public_sighting_summary,
    "/sightings/year": public_sighting_summary,
}


def forward_headers(items):
    """Headers to send upstream: per-hop ones dropped, the public marker set.

    Split out of _proxy() so the security property is testable without a
    socket -- the marker being set is the whole point, and the previous
    version's failure was precisely that nobody could see it wasn't.
    """
    drop = HOP_BY_HOP | {PUBLIC_MARKER.lower()}
    out = {k: v for k, v in items if k.lower() not in drop}
    out[PUBLIC_MARKER] = "1"
    return out

# Headers that are per-hop or would otherwise be wrong to blindly forward
# (Content-Length is recomputed for the rewritten path; "server" is excluded
# so lighttpd's own version banner doesn't leak through this gateway on top
# of -- see version_string() below -- our own; the rest are transport-level,
# not meaningful to relay from an internal proxy hop).
HOP_BY_HOP = {"connection", "keep-alive", "transfer-encoding", "content-length", "host", "server"}

# The web server's own policy headers never reach a public caller
# (2026-11-15). lighttpd sends the radar's page to the home LAN with a
# Content-Security-Policy of its own (86-stratoscan-nocache.conf), which
# allows inline scripts because lighttpd can't hash the page, and tar1090's
# with one and a report-only one (88-stratoscan-tar1090.conf). Relayed, they
# would arrive beside the gateway's: two policies on a 200, and on a 304 the
# LAN's alone, which a browser then stores over the strict one it had. So
# these are dropped from every relayed answer, whatever its status, and the
# only ones a public caller gets are the gateway's own: SECURITY_HEADERS on
# every answer, and the policy on a 200 of the page (page_csp) or on
# tar1090's page. A 304 of the page carries no policy at all, as it never
# has, and the browser keeps the one it stored with the page.
# tests/test_funnel_gateway_upstream_policy.py.
UPSTREAM_POLICY_HEADERS = frozenset({
    "content-security-policy", "content-security-policy-report-only",
    "x-frame-options", "x-content-type-options"})

# Marks a request as having arrived from the public tunnel, so a backend can
# refuse it even if the path filter above has a gap. setup-server.py has
# checked for this header since it was written -- but nothing ever set it, so
# the "belt and braces" it documented did not exist. Demonstrated against the
# live tunnel: /setupx returned 401 (marker absent, request reached the setup
# server) and 404 only when the CLIENT supplied the header itself.
#
# So it is set here, and any client-supplied copy is dropped first: a value
# that a caller can choose is not evidence of anything. Backends may now treat
# its presence as trustworthy.
PUBLIC_MARKER = "X-FR-Public"

# Cheap, zero-risk hardening now that this is reachable from the whole
# public internet: clickjacking/MIME-sniffing/referrer-leak protections.
SECURITY_HEADERS = {
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    # No referrer (security review 2026-10-26): tiles, photos and weather were
    # told the full public address of the page that asked. The setup page
    # already sends none.
    "Referrer-Policy": "no-referrer",
}

# ---- Content-Security-Policy for the page (security review 2026-10-04, #5) --
# The last layer behind the page's own escaping: a script that slipped past
# it could still not run, because the only scripts the browser may run are
# the page's own files (vendor/, MapLibre) and its one inline block, named
# by the SHA-256 of its exact bytes -- computed here from the page lighttpd
# serves, so a release that changes the page changes the hash with it, and
# nothing is ever 'unsafe-inline' for scripts. The page has no inline event
# handlers and no javascript: links (tests/test_csp.py keeps it so).
#
# The hosts are everything the page talks to (tiles and glyphs, fonts, the
# weather and places APIs, the storm radar from NOAA's National Weather
# Service and the Iowa Environmental Mesonet, whose tiles MapLibre
# fetches); the unit's own data is 'self'.
# Styles stay 'unsafe-inline': MapLibre and the page set them from script,
# and an attacker who can inject style but not script gains little.
#
# ENFORCED since 2026-10-12. It went out report-only on 2026-10-08, with
# violations counted (never stored) at /csp-report and read on the stats
# listener's /csp; a visitor's session through the gateway then reported
# nothing, so browsers now block what the policy doesn't list. Reports are
# still counted. CSP_ENFORCE=0 in the service's environment puts it back to
# report-only, if a browser turns up that the policy breaks.
CSP_ENFORCE = os.environ.get("CSP_ENFORCE", "1") != "0"
CSP_DIRECTIVES = (
    "default-src 'none'",
    "script-src 'self' {hashes}",
    # 'self' for MapLibre 6's module worker (vendor/maplibre-gl-worker.mjs,
    # #74); blob: for 5.x's, until every radar has moved.
    "worker-src 'self' blob:",
    "child-src 'self' blob:",               # older Safari reads this for workers
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' data: https://fonts.gstatic.com",
    "img-src 'self' data: blob: https:",    # map tiles and sprites, overlay tiles, the aircraft photos
    # No Overpass since #87 (2026-10-26): the page reads the radar's runway
    # outlines from /api/runways.
    "connect-src 'self' https://tiles.openfreemap.org https://api.open-meteo.com "
    "https://mapservices.weather.noaa.gov https://mesonet.agron.iastate.edu "   # storm radar: NWS, IEM while NWS is down (#130, #134)
    "https://fonts.googleapis.com "
    "https://api.planespotters.net",   # the public page asks planespotters itself (their terms)
    "media-src 'self' blob:",
    "manifest-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "report-uri /csp-report",
)
_INLINE_SCRIPT = re.compile(rb"<script>(.*?)</script>", re.S)
_csp_cache = {}     # sha256 of the page bytes -> policy string (a few entries: the page, and its variants)
_CSP_CACHE_MAX = 4


def page_csp(page):
    """The policy for these exact page bytes."""
    digest = hashlib.sha256(page).hexdigest()
    policy = _csp_cache.get(digest)
    if policy is None:
        hashes = " ".join(
            "'sha256-%s'" % base64.b64encode(hashlib.sha256(block).digest()).decode()
            for block in _INLINE_SCRIPT.findall(page) if block.strip())
        policy = "; ".join(CSP_DIRECTIVES).format(hashes=hashes)
        if len(_csp_cache) >= _CSP_CACHE_MAX:
            _csp_cache.clear()
        _csp_cache[digest] = policy
    return policy


# ---- and for tar1090's page (2026-10-26) --------------------------------------
# tar1090 (/tar1090/, upstream's map) is not ours to rewrite: it has two inline
# scripts and inline onclick handlers, some written by its own script, so its
# scripts can't be named by hash as the radar page's are, and 'unsafe-inline'
# stays. What the policy holds tar1090 to is where it may fetch data from: the
# radar itself, the photo service its own settings use, and the OpenFreeMap
# layer. Not RainViewer (#130): no StratoScan page asks it for anything, so
# tar1090's own RainViewer layer stays empty. No route service (#118): StratoScan's routes come
# only through its own relay, so tar1090's own route lookup is not allowed. No host that serves anyone's uploads is
# listed (tar1090's optional TFR and special-use airspace overlays load from
# such hosts, and are left out publicly). Map tiles are images, from many
# hosts, as on the radar page.
TAR1090_CSP_DIRECTIVES = (
    "default-src 'none'",
    "script-src 'self' 'unsafe-inline'",
    "worker-src 'self' blob:",              # its JSON worker; OpenLayers' WebGL worker is a blob
    "child-src 'self' blob:",
    "style-src 'self' 'unsafe-inline'",
    "font-src 'self' data:",
    "img-src 'self' data: blob: https:",
    "connect-src 'self' https://api.planespotters.net "
    "https://tiles.openfreemap.org",
    "media-src 'self'",
    "manifest-src 'self'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "object-src 'none'",
    "report-uri /csp-report",
)
TAR1090_CSP = "; ".join(TAR1090_CSP_DIRECTIVES)


def is_tar1090(base):
    """Whether a normalized path is tar1090's (its page, its files)."""
    return base == "/tar1090" or base.startswith("/tar1090/")


CSP_HEADER = "Content-Security-Policy" if CSP_ENFORCE else "Content-Security-Policy-Report-Only"
CSP_REPORT_MAX_BYTES = 8192
CSP_REPORT_KEYS = 64
_csp_reports = {}   # "directive blocked-host" -> count; bounded, in memory only
_csp_lock = threading.Lock()


def note_csp_report(body):
    """Count a browser's violation report: which directive, which host. The
    report itself (it can name the visitor's page URL and more) is dropped."""
    try:
        r = json.loads(body.decode("utf-8", "replace")).get("csp-report") or {}
        directive = str(r.get("effective-directive") or r.get("violated-directive") or "?").split(" ")[0][:40]
        blocked = str(r.get("blocked-uri") or "?")
        host = blocked if blocked in ("inline", "eval", "data", "blob", "?") else (urllib.parse.urlsplit(blocked).hostname or blocked[:40])
        key = "%s %s" % (directive, host[:60])
    except Exception:
        key = "unreadable"
    with _csp_lock:
        if key != "other" and key not in _csp_reports and len(_csp_reports) >= CSP_REPORT_KEYS - 1:
            key = "other"      # the bound counts "other" itself
        _csp_reports[key] = _csp_reports.get(key, 0) + 1


def csp_summary():
    with _csp_lock:
        return {"header": CSP_HEADER, "reports": dict(_csp_reports)}


# ---- visitor counts (roadmap 1.12) -----------------------------------------
# How many people look at this radar's public page, for its owner. Counts,
# not tracking: no cookies, nothing written about any one visitor.
#
# * Unique visitors in a day: each page load's address and browser are hashed
#   with a random salt made fresh each day and kept only in memory, and the
#   hashes are held in memory only until midnight. What is saved is counts.
#   Yesterday's hashes can't be linked to today's or turned back into an
#   address, because the salt that made them is gone.
# * The address is the LAST entry of X-Forwarded-For: the one Tailscale's
#   proxy adds. Earlier entries are whatever the client sent. Without the
#   header at all, unique visitors aren't counted, only page views, and the
#   summary says so ("basis").
# * The owner's own app, away from home, sends X-StratoScan-App and is
#   counted apart: minutes it was in use, not visits.
# * Only page loads count, not the page's own polling once it is open.
#   Obvious robots (crawlers, link previews, curl) are counted as robots.
#
# Saved to VISITS_DIR (the service's StateDirectory) every few minutes, and
# 90 days are kept. If the directory isn't there -- a unit whose service file
# predates this, until the installer is re-run -- the counts live in memory
# and restart from zero when the gateway does.
VISITS_DIR = (os.environ.get("STRATOSCAN_VISITS_DIR") or os.environ.get("STATE_DIRECTORY")
              or "/var/lib/stratoscan-visits")
STATS_LISTEN = ("127.0.0.1", 8091)        # loopback only; Funnel points at LISTEN. 8081-8090 are taken
VISITS_KEEP_DAYS = 90
VISITS_SAVE_S = 600
APP_HEADER = "X-StratoScan-App"
PAGE_PATHS = ("/", "/index.html")
MAX_REFERRERS = 20                         # per day; the rest are "other"
# Today's visitor hashes are kept until midnight, and a caller can make as
# many as it likes (a new X-Forwarded-For or User-Agent each time). Past this
# many in a day no more are kept, and a visitor not already among them is
# counted as a view but not as a new visitor (SR-23, 2026-11-15).
MAX_SEEN = 20000
BOT_RE = re.compile(r"bot|crawl|spider|slurp|curl|wget|python|httpclient|okhttp|headless"
                    r"|preview|facebookexternalhit|whatsapp|discord|slack|telegram", re.I)


def device_kind(ua):
    """phone, tablet, computer, or bot -- from the browser's own description."""
    if not ua or BOT_RE.search(ua):
        return "bot"
    if "iPad" in ua or "Tablet" in ua or ("Android" in ua and "Mobile" not in ua):
        return "tablet"
    if "iPhone" in ua or "Mobile" in ua or "Android" in ua:
        return "phone"
    return "computer"


def referrer_site(ref, own_host):
    """The site a visitor came from (the host name only, never the address),
    or None for none, or this radar itself."""
    if not ref:
        return None
    try:
        host = (urllib.parse.urlsplit(ref).hostname or "").lower()
    except ValueError:
        return None
    if host.startswith("www."):
        host = host[4:]
    own = (own_host or "").split(":")[0].lower()
    if not host or host == own or not re.match(r"^[a-z0-9.-]{1,80}$", host):
        return None
    return host


def visitor_address(headers):
    xff = headers.get("X-Forwarded-For") or ""
    parts = [p.strip() for p in xff.split(",") if p.strip()]
    return parts[-1] if parts else None


def _new_day():
    return {"views": 0, "unique": 0, "bots": 0, "app_minutes": 0, "app_devices": 0,
            "hours": [0] * 24, "devices": {}, "referrers": {}, "basis": "views"}


class Visits:
    def __init__(self, directory=VISITS_DIR, now=time.time):
        self.lock = threading.Lock()
        self.dir = directory
        self.now = now
        self.days = {}
        self._day = None
        self._salt = b""
        self._seen = set()          # today's visitor hashes; memory only
        self._app_seen = set()
        self._app_minutes = set()
        self._saved_at = now()
        self._load()

    def _path(self):
        return os.path.join(self.dir, "visits.json")

    def _load(self):
        try:
            with open(self._path()) as f:
                d = json.load(f)
            if isinstance(d.get("days"), dict):
                self.days = d["days"]
        except (OSError, ValueError):
            pass

    def persistent(self):
        return os.path.isdir(self.dir) and os.access(self.dir, os.W_OK)

    def save(self):
        if not self.persistent():
            return False
        keep = sorted(self.days)[-VISITS_KEEP_DAYS:]
        self.days = {k: self.days[k] for k in keep}
        tmp = self._path() + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"days": self.days}, f, separators=(",", ":"))
        os.replace(tmp, self._path())
        return True

    def _roll(self, day):
        if day != self._day:
            self._day = day
            self._salt = secrets.token_bytes(16)
            self._seen.clear()
            self._app_seen.clear()
            self._app_minutes.clear()

    def _hash(self, addr, ua):
        if not addr:
            return None
        return hashlib.sha256(self._salt + addr.encode() + b"|" + ua.encode()).hexdigest()[:16]

    def record(self, method, path, headers):
        """One public request. `path` is already normalized."""
        is_app = headers.get(APP_HEADER) is not None
        is_page = method == "GET" and path in PAGE_PATHS
        if not (is_app or is_page):
            return
        t = self.now()
        lt = time.localtime(t)
        day = time.strftime("%Y-%m-%d", lt)
        ua = headers.get("User-Agent") or ""
        addr = visitor_address(headers)
        with self.lock:
            self._roll(day)
            d = self.days.setdefault(day, _new_day())
            if addr:
                d["basis"] = "visitors"
            v = self._hash(addr, ua)
            if is_app:
                minute = int(t // 60)
                if minute not in self._app_minutes:
                    self._app_minutes.add(minute)
                    d["app_minutes"] += 1
                if v and v not in self._app_seen and len(self._app_seen) < MAX_SEEN:
                    self._app_seen.add(v)
                    d["app_devices"] += 1
            else:
                kind = device_kind(ua)
                if kind == "bot":
                    d["bots"] += 1
                else:
                    d["views"] += 1
                    d["hours"][lt.tm_hour] += 1
                    d["devices"][kind] = d["devices"].get(kind, 0) + 1
                    if v and v not in self._seen and len(self._seen) < MAX_SEEN:
                        self._seen.add(v)
                        d["unique"] += 1
                    site = referrer_site(headers.get("Referer"), headers.get("Host"))
                    if site:
                        refs = d["referrers"]
                        if site not in refs and len(refs) >= MAX_REFERRERS:
                            site = "other"
                        refs[site] = refs.get(site, 0) + 1
            if t - self._saved_at >= VISITS_SAVE_S:
                self._saved_at = t
                try:
                    self.save()
                except OSError:
                    pass

    def summary(self, days=30):
        """For the owner: today, the last `days` days, and their totals."""
        with self.lock:
            keys = sorted(self.days)[-days:]
            rows = [{"date": k, **{f: self.days[k].get(f, 0) for f in
                     ("views", "unique", "bots", "app_minutes", "app_devices")}} for k in keys]
            hours, devices, refs = [0] * 24, {}, {}
            for k in keys[-7:]:
                for i, n in enumerate(self.days[k].get("hours", [])[:24]):
                    hours[i] += n
            for k in keys:
                for name, n in self.days[k].get("devices", {}).items():
                    devices[name] = devices.get(name, 0) + n
                for name, n in self.days[k].get("referrers", {}).items():
                    refs[name] = refs.get(name, 0) + n
            today = time.strftime("%Y-%m-%d", time.localtime(self.now()))
            basis = "visitors" if any(self.days[k].get("basis") == "visitors" for k in keys) else "views"
            return {
                "today": next((r for r in rows if r["date"] == today),
                              {"date": today, "views": 0, "unique": 0, "bots": 0, "app_minutes": 0, "app_devices": 0}),
                "days": rows,
                "hours7": hours,
                "devices": devices,
                "referrers": sorted(refs.items(), key=lambda kv: -kv[1])[:10],
                "basis": basis,
                "kept": self.persistent(),
            }


VISITS = None   # made at start-up; record() is never called before


class _StatsHandler(http.server.BaseHTTPRequestHandler):
    """Loopback-only: the setup server reads the counts from here for the
    radar's screen, its setup page and the owner's app at home."""
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/csp":
            body = json.dumps(csp_summary()).encode()
        elif path == "/visits" and VISITS is not None:
            body = json.dumps(VISITS.summary()).encode()
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Relay redirects to the client instead of following them here.

    urlopen follows 3xx by default, which made this gateway hang: lighttpd's
    captive-portal rule returns a redirect to the hotspot address, and when
    the hotspot is down that address does not exist -- so the gateway sat
    there until timeout with a worker blocked, on a PUBLIC endpoint. Enough
    such requests is a denial of service.

    A proxy has no business chasing redirects anyway: the client should see
    the 3xx and decide.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    def version_string(self):
        return "StratoScan"  # don't advertise the Python/http.server version

    def _send_security_headers(self):
        for k, v in SECURITY_HEADERS.items():
            self.send_header(k, v)

    # The checks below take a raw request-target. A target that is refused
    # outright (canonical_path() is None) counts as local-only, private and
    # read-only: it reaches nothing publicly.
    @classmethod
    def _is_read_only_public(cls, path):
        base = cls._normalise(path)
        return base is None or _matches(base, READ_ONLY_PUBLIC_PATHS)

    @classmethod
    def _is_rounded_receiver_json(cls, path):
        # Was a bare `path == ROUNDED_PATH` -- a real hole, since self.path
        # includes the query string and isn't traversal-collapsed. GET
        # /tar1090/data/receiver.json?x=1 (or a trailing slash, or any of the
        # percent-encodings _normalise() exists to defeat) failed that exact
        # match and fell through to the unfiltered _proxy(), leaking the
        # real, unrounded home coordinates to anyone with the Funnel URL.
        # Same class of bug as the /wake bypass _normalise()'s own docstring
        # documents; this call site just hadn't been switched over to it.
        # A spelling that is refused (400) is never served at all.
        return cls._normalise(path) == ROUNDED_PATH

    @classmethod
    def _is_tar1090_private(cls, path):
        base = cls._normalise(path)
        return base is None or (_matches(base, TAR1090_PRIVATE_PREFIXES) and base not in TAR1090_PUBLIC_FILES)

    def _dispatch(self):
        """Single gate for every HTTP method.

        Previously only do_GET and do_POST checked LOCAL_ONLY_PATHS, so any
        method added later would silently bypass it. Deny first, always.
        """
        # Decided once, on the path lighttpd will route on (canonical_path);
        # everything below uses self._canon, self._query and self._base, and
        # never self.path again (SR-01).
        self._canon = canonical_path(self.path)
        if self._canon is None:
            self._refuse_path()
            return
        if self.command in PUBLIC_METHODS and claims_body(self.headers):
            self._refuse_path()         # 400, the same answer; nothing is read (SR-23)
            return
        self._query = request_query(self.path)
        self._base = base = match_key(self._canon)
        if _matches(base, LOCAL_ONLY_PATHS) or (
                _matches(base, TAR1090_PRIVATE_PREFIXES) and base not in TAR1090_PUBLIC_FILES):
            self.send_error(404)  # 404, not 403 -- don't confirm it exists
            return
        if refused_query(self.path):
            self.send_error(400, "Parameter refused")
            return
        if VISITS is not None:
            try:
                VISITS.record(self.command, base, self.headers)
            except Exception:
                pass    # counting must never get in the way of serving
        # A browser reporting a policy violation (see CSP_DIRECTIVES): counted,
        # answered, never forwarded.
        if self.command == "POST" and base == "/csp-report":
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
            except ValueError:
                length = 0
            if 0 < length <= CSP_REPORT_MAX_BYTES:
                note_csp_report(self.rfile.read(length))
            self.send_response(204)
            self.end_headers()
            return
        # Public traffic only reads (PUBLIC_METHODS), and nothing else is
        # proxied. The shared stores answer a write 403, as they always did.
        if self.command not in PUBLIC_METHODS:
            if _matches(base, READ_ONLY_PUBLIC_PATHS):
                self.send_error(403, "Read-only")
            else:
                self._refuse_method()
            return
        if base in PUBLIC_REWRITES:
            self._serve_rewritten(base, PUBLIC_REWRITES[base])
        else:
            self._proxy()

    do_GET = _dispatch
    do_POST = _dispatch
    do_HEAD = _dispatch
    do_PUT = _dispatch
    do_DELETE = _dispatch
    do_PATCH = _dispatch
    do_OPTIONS = _dispatch

    @staticmethod
    def _normalise(path):
        """The match key (match_key) of the path a request-target names, or
        None when the request is refused outright (canonical_path).

        Matching the raw path was a real hole: lighttpd percent-decodes and
        collapses traversal before routing, so /%77ake, /./wake and /x/../wake
        all reached the wake service (2026-10). Decoding several times to
        catch %2577 was the next hole (SR-01, 2026-11-03): lighttpd decodes
        once, so the gateway and lighttpd no longer agreed on the path. Now
        the path is decoded once, as lighttpd does, and anything still
        ambiguous after that is refused instead of guessed at.
        """
        path = canonical_path(path)
        return None if path is None else match_key(path)

    @classmethod
    def _is_local_only(cls, path):
        base = cls._normalise(path)
        return base is None or _matches(base, LOCAL_ONLY_PATHS)

    def _refuse_path(self):
        body = b"Bad request\n"
        self.send_response(400)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _refuse_method(self):
        body = b"Method not allowed\n"
        self.send_response(405)
        self.send_header("Allow", ", ".join(PUBLIC_METHODS))
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.end_headers()
        self.wfile.write(body)

    def _serve_rewritten(self, base, rewrite):
        """A public GET or HEAD of one of PUBLIC_REWRITES: the upstream answer
        through its rewrite. Asked for by the path the rewrite is for (and the
        request's query), not the spelling the client sent, so the answer
        rewritten is the one that was decided on."""
        url = UPSTREAM + upstream_target(base, self._query)
        try:
            req = urllib.request.Request(url, headers={PUBLIC_MARKER: "1"})
            with _opener.open(req, timeout=10) as upstream:
                data = rewrite(json.loads(upstream.read()))
        except Exception:
            self.send_response(502)
            self.end_headers()
            return
        body = json.dumps(data, separators=(",", ":")).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._send_security_headers()
        self.end_headers()
        if self.command == "GET":
            self.wfile.write(body)

    def _proxy(self):
        # Only a GET or HEAD gets here, and one with a body was refused in
        # _dispatch: nothing is read from the client and no body goes
        # upstream (SR-23).
        req_headers = forward_headers(self.headers.items())
        # The canonical path, re-encoded, never self.path (SR-01).
        url = UPSTREAM + upstream_target(self._canon, self._query)
        req = urllib.request.Request(url, headers=req_headers, method=self.command)

        try:
            with _opener.open(req, timeout=10) as upstream:
                self._relay(upstream.status, upstream)
        except urllib.error.HTTPError as e:
            self._relay(e.code, e)
        except Exception:
            self.send_response(502)
            self.end_headers()

    def _relay(self, status, resp):
        body = resp.read()
        self.send_response(status)
        for k, v in resp.getheaders():
            if k.lower() not in HOP_BY_HOP and k.lower() not in UPSTREAM_POLICY_HEADERS:
                self.send_header(k, v)
        self._send_security_headers()
        # Only a GET carries the document the policy is for: a HEAD has no
        # body to hash, and would get a policy with no script hash in it.
        base = self._base
        html = (resp.headers.get("Content-Type") or "").startswith("text/html")
        if status == 200 and self.command == "GET" and base in PAGE_PATHS and html:
            self.send_header(CSP_HEADER, page_csp(body))
        elif html and is_tar1090(base):
            self.send_header(CSP_HEADER, TAR1090_CSP)    # one policy, nothing to hash
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass  # every request from every public viewer would otherwise hit the journal


def _save_and_exit(*_):
    try:
        VISITS.save()
    except Exception:
        pass
    os._exit(0)


class QuietServer(http.server.ThreadingHTTPServer):
    """A client that leaves mid-answer is not an error (#78, 2026-10-23).

    socketserver printed a traceback of some 29 journal lines for each
    BrokenPipeError: a visitor closing the page, or the kiosk restarting,
    while an answer was still going out. Anything else is reported as before.
    """
    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return
        super().handle_error(request, client_address)


if __name__ == "__main__":
    import signal
    VISITS = Visits()
    signal.signal(signal.SIGTERM, _save_and_exit)     # systemd stops it with SIGTERM
    threading.Thread(target=lambda: QuietServer(STATS_LISTEN, _StatsHandler).serve_forever(),
                     daemon=True).start()
    try:
        QuietServer(LISTEN, Handler).serve_forever()
    finally:
        try:
            VISITS.save()
        except OSError:
            pass
