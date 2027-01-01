#!/usr/bin/env python3
"""
The core feed (roadmap 1.8): one merged, labeled list of the aircraft this
unit knows about, for every screen -- the kiosk, the public page, the iPhone
app, the Watch, and in time the alerts.

Why it exists: the page, the app and the alerts each used to build their own
picture from readsb's aircraft.json, with their own copies of the tables that
say what an aircraft is. The copies drifted (the military badge was fixed
twice in one day; the app never showed the network's aircraft; counts
differed between the app and the kiosk), and every public visitor's browser
repeated every route and owner lookup against third-party services. Here the
labeling happens once, on the unit, from labels.py -- the same module the
alerts use -- and the lookups are made once and cached.

    GET /api/aircraft             the antenna's aircraft, labeled
    GET /api/aircraft?network=1   plus those a public ADS-B network reports in
                                  the ring that the antenna didn't hear
                                  (source "network"), fetched through
                                  network-compare.py only because a client
                                  asked -- that service's promise that nothing
                                  contacts the network on its own still holds.
                                  Never for the public address (2026-12-11):
                                  the network's aircraft are not this radar's
                                  to publish, so there it is ignored
    GET /api/trails               where each aircraft has been (#84); for the
                                  public address, as the antenna heard it
    GET /api/runways              the runways round the radar, from its own
                                  table (runways.tsv); never fetched
    GET /api/flags?hex=a00001,... whether each address is hidden (#151), for
                                  aircraft no longer in the list: a screen's
                                  rewind rows. At most FLAGS_MAX_HEXES

    GET /api/watch-heard?prefix=a2
                                  when the antenna last heard each aircraft
                                  whose address starts so, for the app's list
                                  of saved aircraft. A block of
                                  65,536 addresses, never one, so the question
                                  doesn't say which aircraft is on the list.
                                  Hidden aircraft and those in a category
                                  about private people are left out, as if
                                  never heard. At home only, like everything
                                  under /api/watch-
    GET /api/watch-trails?prefix=a2
                                  where the antenna heard each of them in the
                                  last six hours, a point every 45 s at most,
                                  by callsign (#171): for the trail of a
                                  flight the app follows, closed or not. The
                                  same block, and the same are left out
    GET /api/watch-positions      the flights a phone marked for this radar's
                                  screen (#168), as events.py works them out.
                                  For that screen alone: nobody else is
                                  answered, at home or away. Passed on, never
                                  kept and never logged
    POST /api/watch-add           the questions of that screen's "Add a
                                  flight" (events.py, ShownFlights.add_flight).
                                  From that screen alone
    POST /api/watch-find          the questions of that screen's "Search"
                                  (events.py, ShownFlights.find). From that
                                  screen alone
    POST /api/watch-remove        {"id": a row's} takes a flight off that
                                  screen, {"putBack": true} brings all of
                                  them back. From that screen alone

Hidden aircraft (#151, #152). An operator can ask the FAA to limit its
aircraft's tracking data (LADD) or fly under a privacy address (PIA). Every
aircraft here carries "dbFlags": 0, 4 (PIA), 8 (LADD) or 12, joined from its
own record, the installed aircraft database and the radar's own list of
hidden addresses (labels.hidden_flags). A hidden aircraft is still listed,
with its position, but has no "rare" and no "notable": the screens draw it
and count it and do nothing else with it. This feed is what the page and the
app go by. When the radar has nowhere to learn the flags from, "dbFlags" is
null for an aircraft whose own record has none (unknown, not clear), and the
answer's "flags" says "none".

Safe to publish: no antenna-relative field (r_dst, r_dir) and no receiver
position leaves this service, and the ring counts are worked out round the
receiver rounded to 0.01 degrees (RING_CENTRE_DP), so the feed can't locate
the receiver more closely than the public receiver.json does; the public
gateway serves it read-only like the other stores, without owners, counts or
close passes. Aircraft positions are what the aircraft broadcast to everyone.

Lookups (routes from the StratoScan relay, built from Virtual Radar Server's
standing data; registered owners from adsbdb for private aircraft) run in a
background thread, batched and cached in memory; the feed never waits on
them, it carries whatever is known so far. Nothing is written to disk, so no
SD-card wear.
"""
import email.utils
import hashlib
import http.client
import http.server
import ipaddress
import json
import math
import os
import re
import sys
import threading
import socket
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import labels  # noqa: E402
try:
    import heartbeat  # noqa: E402   the unit key and the relay's address
except Exception:                   # an image without it, or a test
    heartbeat = None

LISTEN = ("127.0.0.1", int(os.environ.get("STRATOSCAN_CORE_PORT", "8088")))
AIRCRAFT_JSON = os.environ.get("STRATOSCAN_AIRCRAFT_JSON", "/run/readsb/aircraft.json")
RECEIVER_JSON = os.environ.get("STRATOSCAN_RECEIVER_JSON", "/run/readsb/receiver.json")
RUNWAY_TABLE = os.environ.get("STRATOSCAN_RUNWAY_TABLE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "runways.tsv"))
OLD_RUNWAYS_FILE = os.environ.get("STRATOSCAN_RUNWAYS_FILE", "/var/www/html/offline-map/runways.geojson")
NETWORK_URL = os.environ.get("STRATOSCAN_NETWORK_URL", "http://127.0.0.1:8087/network")
# Routes come from the relay's POST /v1/routes (#118), signed with the unit
# key like the owner lookups below. The relay builds them from Virtual Radar
# Server's standing data (CC0), which only the relay fetches from GitHub;
# this radar sends callsigns only, never a position. With the relay off
# (health reports off, or no key yet) there is no route source at all, so the
# queue just waits. The relay answers any radar whose signed request it can
# verify, new or not: routes are CC0, so the shared cache's two-day
# membership rule does not apply. A 403 means the relay did not accept this radar's key.
RELAY_ROUTES_PATH = "/v1/routes"
OWNER_API = os.environ.get("STRATOSCAN_OWNER_API", "https://api.adsbdb.com/v0/aircraft/{hex}")
LOOKUPS = os.environ.get("STRATOSCAN_CORE_LOOKUPS", "1") != "0"   # tests switch them off
# Owners come through the relay's shared cache when this radar reports to
# the relay at all (heartbeat.py: the owner's health-reports switch): an
# aircraft's owner is the same for every radar, so the relay asks adsbdb
# once for all of them (performance audit 2026-10-09). The relay answers in
# adsbdb's own shape. Anything but an answer -- unreachable, not serving
# this unit, adsbdb refusing the relay -- and the feed asks adsbdb itself,
# which costs it one question from this address, as before.
RELAY = os.environ.get("STRATOSCAN_NET_RELAY", "1") != "0"
RELAY_OWNER_PATH = "/v1/net/owner/{hex}"
# The contact a service's operator can reach us at is the project's public
# issue tracker, never a person's address.
USER_AGENT = "StratoScan/1.0 (+https://github.com/mferris/StratoScan/issues; core feed)"

RING_NM = 20            # what the radar draws; counts use it, as the kiosk's do
# The ring the counts use is centered on the receiver rounded to this many
# decimal places (2026-10-26): the 0.01 degrees the public receiver.json gives,
# so that nothing the counts say is finer than that. At 20 nm, ~1 km off
# center changes no count anyone would notice.
RING_CENTRE_DP = 2
# Which band each aircraft was heard on (2026-10-10). readsb turns 978 MHz
# (UAT) messages into 1090-style ones before merging them, so its own list
# cannot say which came from where; the 978 decoder's JSON output can, so
# this listens to it and remembers each address it decoded for UAT_KEEP_S.
# An aircraft readsb tags ADS-R ("adsr_icao") is a 978 aircraft too, re-sent
# on 1090 by a ground station. Nothing listening on the port (no 978 radio,
# or it is switched off) is normal: every aircraft is then 1090.
UAT_JSON = ("127.0.0.1", int(os.environ.get("STRATOSCAN_UAT_JSON_PORT", "30979")))
UAT_KEEP_S = 90
UAT_RETRY_S = 30
# How long the decoder may say nothing before the connection is made again. A
# quiet 978 band is normal, and every
# reconnect costs two "accepted a connection" lines in the journal: at 120 s
# that was ~1,150 lines a day, ~70 MB of SD card writes (2026-10-16). A
# decoder that restarts closes the connection, which is seen at once anyway.
UAT_IDLE_S = 3600
STALE_S = 60            # readsb keeps an aircraft this long after its last message
AIRCRAFT_CACHE_S = 1.0  # one read of aircraft.json per second, however many clients
NETWORK_CACHE_S = 60.0  # network-compare caches upstream for 60 s itself (#67)
# How long an answer waits for a refresh of the network's aircraft before it
# goes out with the last list (#86, 2026-10-26). The list is refreshed behind
# the feed, one refresh at a time: the app's poll used to wait on the network
# through network-compare, and a slow answer there failed the whole poll,
# the antenna's aircraft too.
NETWORK_WAIT_S = 2.0
# An answer network-compare marks as not its current one, "pending" (a fresh
# one is on its way) or "stale" (the last kept through a failure), or none at
# all (a 503 while it first asks, a body cut off), is asked for again after
# NETWORK_RETRY_S instead of kept for a minute. Aircraft known for longer than
# NETWORK_OLD_S are not shown at all (review, 2026-10-26): with nothing asking
# for an hour, the first answer was last night's list, which went out to the
# app as live aircraft for a minute and into the trails.
NETWORK_RETRY_S = 5.0
NETWORK_OLD_S = 120.0
# Set by funnel-gateway.py (which drops a client's own) and passed on by
# lighttpd: the request came from the public internet, and gets no network
# aircraft, in the list or in the trails (2026-12-11).
PUBLIC_MARKER = "X-FR-Public"
# The watched flights for the radar's own screen, from the events service, and
# lighttpd's user: the one caller whose X-Forwarded-For is believed.
SHOWN_URL = os.environ.get("STRATOSCAN_SHOWN_URL", "http://127.0.0.1:8092/api/watch-positions")
SHOWN_PATH = "/api/watch-positions"
REMOVE_PATH = "/api/watch-remove"
ADD_PATH = "/api/watch-add"
FIND_PATH = "/api/watch-find"
TELL_BODY_MAX = 512
SHOWN_READ_MAX = 4 << 20
SHOWN_GONE_S = 60.0     # the events service away for longer than this: there is nothing to show
PROXY_USER = os.environ.get("STRATOSCAN_PROXY_USER", "www-data")
PROC_NET_TCP = ("/proc/net/tcp", "/proc/net/tcp6")
LOOKUP_TICK_S = 4.0     # how often the lookup thread wakes (owners go every tick)
# One /v1/routes question per ROUTE_BATCH_S at most, kept by _flush_routes
# itself whoever calls it, with up to ROUTE_BATCH_MAX callsigns (the relay's
# own limit). The answer, a few hundred bytes a route, stays far under
# ROUTE_READ_MAX. A callsign the relay leaves out of its answer (it could not
# fetch that airline's file this time) stays queued, moves to the back of the
# queue so it never crowds out newer ones, and is not asked again for
# ROUTE_BATCH_S, doubling with each miss up to ROUTE_MISS_WAIT_MAX_S.
ROUTE_BATCH_S, ROUTE_BATCH_MAX = 5.0, 100
ROUTE_MISS_WAIT_MAX_S = 300.0
ROUTE_READ_MAX = 1 << 20
# After a refusal (403, 429) nothing is asked for ROUTE_REFUSED_S, or for as
# long as a Retry-After says (up to ROUTE_RETRY_AFTER_MAX_S); after any other
# failure (503, no answer, an answer that isn't a route list) for
# ROUTE_FAILED_S, or its Retry-After. The queue is kept, and nothing is
# cached: a failure is not "no route".
ROUTE_REFUSED_S, ROUTE_FAILED_S, ROUTE_RETRY_AFTER_MAX_S = 600.0, 180.0, 6 * 3600.0
# What the relay can look up: an ICAO airline code (three letters) and a
# flight number starting with a digit. Anything else (a registration such as
# N123AB) has no route there, so it is remembered as none without asking.
ROUTE_CALLSIGN = re.compile(r"^[A-Z]{3}[0-9][0-9A-Z]{0,4}$")
# A route is "plausible" (the app and kiosk show an implausible one with a
# caution) unless the aircraft is far from every leg of it: for each leg
# between two stops whose positions are known, the distance from the aircraft
# to the great-circle segment between them; plausible if, for some leg, that
# distance is at most max(ROUTE_NEAR_NM, ROUTE_NEAR_SHARE x the leg's length).
# No leg with known ends, or no aircraft position: plausible. Worked out on
# the radar (the relay never gets positions), when the answer comes with the
# position the callsign was queued with, and again as the feed is built.
ROUTE_NEAR_NM, ROUTE_NEAR_SHARE = 100.0, 0.2
# The route data lists a flight number's whole day ("Baltimore → Raleigh →
# St Louis"), and is sometimes last season's. So the leg being flown is picked
# out where that is clear, and a leg is not counted for an aircraft well away
# from both its ends (ROUTE_OPEN_NM) and flying more than ROUTE_AWAY_DEG off
# the way to its destination. Between legs that fit: near a stop, a climb is
# the one leaving it and a descent the one arriving; away from them, the one
# it points along, if clearly so. Not clear: the whole route.
ROUTE_OPEN_NM, ROUTE_AWAY_DEG = 100.0, 100.0
ROUTE_STOP_NM, ROUTE_VRATE_FPM = 60.0, 300.0
ROUTE_ALONG_DEG, ROUTE_CLEAR_DEG = 60.0, 30.0
# Callsigns waiting while the relay is away pile up; past this the oldest go
# (most have left the sky by then, and are asked again if they come back).
ROUTE_QUEUE_MAX = 1000
OWNER_RETRY_S = 300
CACHE_MAX = 20000       # routes/owners kept; the oldest go first
# /api/flags answers for at most this many addresses a request; a longer list
# is refused whole, so a screen can tell and ask in parts. A screen's rewind
# list is 25 rows. Kept small because the public address answers it too, and
# each address can cost a walk through the database's shards.
FLAGS_MAX_HEXES = 50
FLAGS_HEX = re.compile(r"^[0-9a-f]{6}$")

# Fields copied from readsb's record, under the feed's names. Antenna-relative
# ones (r_dst, r_dir) are deliberately absent.
FIELDS = {"flight": "flight", "lat": "lat", "lon": "lon", "gs": "gs", "track": "track",
          "squawk": "squawk", "category": "category", "emergency": "emergency",
          "seen_pos": "seenPos", "seen": "seen", "nav_heading": "navHeading"}


def _now():
    return time.time()


def _mono():
    return time.monotonic()


def relay_on():
    if not RELAY or heartbeat is None:
        return False
    try:
        return bool(heartbeat.relay_on())
    except Exception:
        return False


class Cache(dict):
    """A dict that forgets its oldest entries past CACHE_MAX."""
    def put(self, k, v):
        self.pop(k, None)
        self[k] = v
        while len(self) > CACHE_MAX:
            self.pop(next(iter(self)))


class Lookups:
    """Routes and owners, fetched in the background and cached."""

    def __init__(self):
        self.routes, self.owners = Cache(), Cache()
        # Each route's stop positions [(lat, lon) or None, ...], kept beside
        # the feed-shaped route so plausibility can follow the aircraft.
        self.route_points = Cache()
        self.route_queue, self.owner_queue = {}, set()
        self.route_misses = {}       # callsign -> (times left out, monotonic time to ask again)
        self.owner_failed = {}
        self.route_next = 0.0        # monotonic time before which no route question is asked
        self.route_trouble = None    # what the last failure was, so a run of them logs once
        self.lock = threading.Lock()
        if LOOKUPS:
            threading.Thread(target=self._loop, daemon=True).start()

    def want_route(self, cs, lat, lon):
        with self.lock:
            if cs in self.routes or cs in self.route_queue:
                return
            if not ROUTE_CALLSIGN.match(cs):
                self.routes.put(cs, None)       # not an airline flight number: no route to find
                return
            self.route_queue[cs] = (lat, lon)
            while len(self.route_queue) > ROUTE_QUEUE_MAX:
                oldest = next(iter(self.route_queue))
                del self.route_queue[oldest]
                self.route_misses.pop(oldest, None)

    def route_for(self, cs, lat, lon, track=None, vrate=None):
        """The cached route for cs, cut to the leg being flown where that is
        clear, its plausibility worked out for where the aircraft is now and
        which way it flies; None while unknown or when there is none."""
        r = self.routes.get(cs)
        if r is None:
            return None
        plausible, leg = route_leg(self.route_points.get(cs), lat, lon, track, vrate)
        if leg is not None and len(r["stops"]) > 2:
            stops = r["stops"][leg:leg + 2]
            return dict(self._worded(stops), plausible=True)
        return r if r.get("plausible") == plausible else dict(r, plausible=plausible)

    def want_owner(self, hex_):
        with self.lock:
            failed = self.owner_failed.get(hex_)
            if hex_ in self.owners or (failed and _now() - failed < OWNER_RETRY_S):
                return
            self.owner_queue.add(hex_)

    def _loop(self):
        while True:
            time.sleep(LOOKUP_TICK_S)
            try:
                self._flush_routes()
                self._flush_owners()
            except Exception as e:  # a lookup must never take the feed down
                print(f"core: lookup error: {e}", flush=True)

    @staticmethod
    def _retry_after(value):
        """Seconds from a Retry-After header (seconds or an HTTP date), or None."""
        if not value:
            return None
        value = value.strip()
        try:
            return max(0.0, float(value))
        except ValueError:
            pass
        try:
            when = email.utils.parsedate_to_datetime(value)
            return max(0.0, when.timestamp() - _now())
        except (TypeError, ValueError, OverflowError):
            return None

    def _route_trouble(self, kind, wait):
        """Hold route questions for `wait` seconds; one journal line per run
        of the same trouble, since every line costs card writes."""
        with self.lock:
            self.route_next = max(self.route_next, _mono() + wait)
            first = self.route_trouble != kind
            self.route_trouble = kind
        if first:
            print(f"core: relay routes {kind}; asking again in {int(wait)} s (logged once "
                  "until it answers or fails another way)", flush=True)

    @staticmethod
    def _route(route):
        """The relay's answer for one callsign, in the feed's shape, with the
        stops' positions: (route, points), route None unless it names at
        least two airports."""
        stops = [a for a in ((route if isinstance(route, dict) else {}).get("stops") or [])
                 if isinstance(a, dict)]
        if len(stops) < 2:
            return None, None
        out, points = [], []
        for a in stops:
            code = a.get("iata") or a.get("icao") or None
            out.append({"code": code, "city": a.get("city") or None, "name": a.get("name") or None})
            lat, lon = a.get("lat"), a.get("lon")
            ok = (isinstance(lat, (int, float)) and isinstance(lon, (int, float))
                  and not isinstance(lat, bool) and not isinstance(lon, bool))
            points.append((float(lat), float(lon)) if ok else None)
        return dict(Lookups._worded(out), plausible=True), points

    @staticmethod
    def _worded(stops):
        return {"text": " → ".join(st["city"] or "?" for st in stops),
                "codes": " → ".join(st["code"] or "?" for st in stops),
                "stops": stops}

    def _flush_routes(self):
        # The gap is claimed here, before the question goes, and under the
        # lock, so no caller (the loop, a test, anything added later) can
        # make two questions closer than ROUTE_BATCH_S.
        with self.lock:
            if not self.route_queue or _mono() < self.route_next:
                return
        if not relay_on():
            return                       # no route source without the relay: the queue waits
        with self.lock:
            now = _mono()
            if not self.route_queue or now < self.route_next:
                return
            batch = []
            for cs, pos in self.route_queue.items():
                miss = self.route_misses.get(cs)
                if miss and now < miss[1]:
                    continue             # left out lately: its turn comes later
                batch.append((cs, pos))
                if len(batch) >= ROUTE_BATCH_MAX:
                    break
            if not batch:
                return
            self.route_next = now + ROUTE_BATCH_S
        body = json.dumps({"callsigns": [cs for cs, _ in batch]}).encode()
        try:
            status, raw, headers = heartbeat.relay_fetch("POST", RELAY_ROUTES_PATH, body, timeout=10,
                                                         limit=ROUTE_READ_MAX, with_headers=True)
        except (OSError, ValueError, http.client.HTTPException) as e:
            # HTTPException too: an answer cut off mid-read (IncompleteRead)
            # is not an OSError, and would otherwise escape to the loop and
            # log a line every tick instead of waiting like any failure.
            self._route_trouble(f"failed ({type(e).__name__})", ROUTE_FAILED_S)
            return
        routes = None
        if status == 200 and len(raw) <= ROUTE_READ_MAX:
            try:
                routes = json.loads(raw.decode("utf-8", "replace")).get("routes")
            except (ValueError, AttributeError):
                routes = None
        if not isinstance(routes, dict):
            refused = status in (403, 429)
            wait = self._retry_after(headers.get("Retry-After") if headers else None)
            if wait is None:
                wait = ROUTE_REFUSED_S if refused else ROUTE_FAILED_S
            wait = min(max(wait, ROUTE_BATCH_S), ROUTE_RETRY_AFTER_MAX_S)
            kind = f"{'refused' if refused else 'failed'} ({status})" if status != 200 else "failed (bad answer)"
            if status == 403:
                kind += ": the relay did not accept this radar's key"
            self._route_trouble(kind, wait)
            return   # the queue is kept and nothing cached: a refusal is not "no route"
        with self.lock:
            recovered = self.route_trouble is not None
            self.route_trouble = None
            for cs, (lat, lon) in batch:
                if cs not in routes:
                    # The relay couldn't look it up this time: ask again later,
                    # from the back of the queue, waiting longer each miss.
                    if cs in self.route_queue:
                        self.route_queue[cs] = self.route_queue.pop(cs)
                        misses = self.route_misses.get(cs, (0, 0.0))[0] + 1
                        wait = min(ROUTE_BATCH_S * 2 ** (misses - 1), ROUTE_MISS_WAIT_MAX_S)
                        self.route_misses[cs] = (misses, _mono() + wait)
                    continue
                route, points = self._route(routes[cs])
                if route is not None:
                    route["plausible"] = route_plausible(points, lat, lon)
                self.routes.put(cs, route)
                self.route_points.put(cs, points)
                self.route_queue.pop(cs, None)
                self.route_misses.pop(cs, None)
        if recovered:
            print("core: relay routes answering again", flush=True)

    @staticmethod
    def _owner_result(d):
        a = ((d if isinstance(d, dict) else {}).get("response") or {}).get("aircraft") or {}
        owner = a.get("registered_owner")
        return "found", ({"name": owner, "country": a.get("registered_owner_country_name")} if owner else None)

    def _owner(self, hex_):
        """adsbdb's registered owner of one aircraft, through the relay when
        this radar reports to it, else from adsbdb: (state, result), the
        state 'found', 'absent' (not in the registry: remember that) or
        'failed' (ask again later)."""
        if relay_on():
            try:
                status, raw = heartbeat.relay_fetch("GET", RELAY_OWNER_PATH.format(hex=hex_), timeout=8, limit=65536)
                if status == 200:
                    return self._owner_result(json.loads(raw.decode("utf-8", "replace")))
                if status == 404:
                    return "absent", None
            except (OSError, ValueError):
                pass                       # anything but an answer: ask adsbdb ourselves
        req = urllib.request.Request(OWNER_API.format(hex=hex_), headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=8) as r:
                return self._owner_result(json.load(r))
        except urllib.error.HTTPError as e:
            return ("absent", None) if e.code == 404 else ("failed", None)
        except (OSError, ValueError):
            return "failed", None

    def _flush_owners(self):
        with self.lock:
            batch = list(self.owner_queue)[:10]
            self.owner_queue.difference_update(batch)
        for hex_ in batch:
            state, result = self._owner(hex_)
            with self.lock:
                if state == "failed":
                    self.owner_failed[hex_] = _now()
                    continue
                self.owners.put(hex_, result)
                self.owner_failed.pop(hex_, None)


def _read_json(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _nm(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl, dp = math.radians(lon2 - lon1), p2 - p1
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3440.065 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _bearing(p, q):
    """The first bearing from p to q, in radians."""
    p1, p2 = math.radians(p[0]), math.radians(q[0])
    dl = math.radians(q[1] - p[1])
    return math.atan2(math.sin(dl) * math.cos(p2),
                      math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl))


def _nm_to_leg(lat, lon, a, b):
    """Distance in nm from (lat, lon) to the great-circle segment a-b."""
    R = 3440.065
    bearing = _bearing
    d13 = _nm(a[0], a[1], lat, lon) / R
    d12 = _nm(a[0], a[1], b[0], b[1]) / R
    if d12 < 1e-9:
        return d13 * R

    dt = bearing(a, (lat, lon)) - bearing(a, b)
    xt = math.asin(max(-1.0, min(1.0, math.sin(d13) * math.sin(dt))))
    if math.cos(dt) < 0:                                    # behind the start
        return d13 * R
    at = math.acos(max(-1.0, min(1.0, math.cos(d13) / max(1e-12, math.cos(xt)))))
    if at > d12:                                            # beyond the end
        return _nm(b[0], b[1], lat, lon)
    return abs(xt) * R


def route_plausible(points, lat, lon):
    """The plausibility rule (see ROUTE_NEAR_NM): True unless the aircraft is
    far from every leg whose two ends have known positions."""
    if (not points or not isinstance(lat, (int, float)) or not isinstance(lon, (int, float))
            or isinstance(lat, bool) or isinstance(lon, bool)):
        return True
    legs = [(p, q) for p, q in zip(points, points[1:]) if p and q]
    if not legs:
        return True
    for p, q in legs:
        if _nm_to_leg(lat, lon, p, q) <= max(ROUTE_NEAR_NM, ROUTE_NEAR_SHARE * _nm(p[0], p[1], q[0], q[1])):
            return True
    return False


def _number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def route_leg(points, lat, lon, track=None, vrate=None):
    """(plausible, leg): whether the route fits the aircraft, and the index of
    the leg it is flying, None when that is not clear (see ROUTE_OPEN_NM). The
    app has the same rule (RoutePlausibility.leg), held to it by
    tests/fixtures/route-legs.json."""
    if not route_plausible(points, lat, lon):
        return False, None
    if not points or not _number(lat) or not _number(lon):
        return True, None
    at, fits = (lat, lon), []
    if not any(p and q for p, q in zip(points, points[1:])):
        return True, None
    for i, (p, q) in enumerate(zip(points, points[1:])):
        if not (p and q):
            continue
        if _nm_to_leg(lat, lon, p, q) > max(ROUTE_NEAR_NM, ROUTE_NEAR_SHARE * _nm(p[0], p[1], q[0], q[1])):
            continue
        off = None
        if _number(track):
            off = abs((track - math.degrees(_bearing(at, q)) + 180) % 360 - 180)
            if off > ROUTE_AWAY_DEG and min(_nm(*at, *p), _nm(*at, *q)) > ROUTE_OPEN_NM:
                continue
        fits.append((i, off))
    if not fits:
        return False, None
    # a stop between that is not known could be where it is going
    if len(fits) == 1:
        return True, fits[0][0] if all(points) else None
    if not all(points):
        return True, None
    # by a stop it turns every way: only a climb out of it, or a descent into
    # it, says which leg
    by = {i for i, _ in fits} | {i + 1 for i, _ in fits}
    by = {i for i in by if _nm(*at, *points[i]) <= ROUTE_STOP_NM}
    if by:
        if not _number(vrate) or abs(vrate) < ROUTE_VRATE_FPM:
            return True, None
        on = [i for i, _ in fits if (i if vrate > 0 else i + 1) in by]
        return True, on[0] if len(on) == 1 else None
    if _number(track):
        best, second = sorted(fits, key=lambda f: f[1])[:2]
        if best[1] <= ROUTE_ALONG_DEG and second[1] - best[1] >= ROUTE_CLEAR_DEG:
            return True, best[0]
    return True, None


class UatHeard:
    """Addresses the 978 MHz decoder has decoded lately, from its JSON port."""

    def __init__(self, start=True):
        self.seen = {}
        self.lock = threading.Lock()
        if start and LOOKUPS:
            threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                with socket.create_connection(UAT_JSON, timeout=10) as s:
                    s.settimeout(UAT_IDLE_S)
                    buf = b""
                    while True:
                        d = s.recv(65536)
                        if not d:
                            break
                        buf += d
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            self.note(line)
            except OSError:
                pass                       # no decoder running: every aircraft is 1090
            time.sleep(UAT_RETRY_S)

    def note(self, line):
        try:
            m = json.loads(line)
        except ValueError:
            return
        a = m.get("address") if isinstance(m, dict) else None
        if isinstance(a, str) and len(a) == 6:
            with self.lock:
                self.seen[a.lower()] = _now()

    def heard(self, hex_):
        with self.lock:
            t = self.seen.get(hex_)
            if t is None:
                return False
            if _now() - t > UAT_KEEP_S:
                self.seen.pop(hex_, None)
                return False
            return True


# The sighting store's counts, for each aircraft's "sightings" and the "first
# time here" reason (#77): the app shows them as the kiosk does. Its legacy
# view is the whole store, so it is asked at most once a minute.
SIGHTINGS_URL = os.environ.get("STRATOSCAN_SIGHTINGS_URL", "http://127.0.0.1:8083/sightings")
HEARD_URL = SIGHTINGS_URL.rsplit("/", 1)[0] + "/heard"
HEARD_PREFIX = re.compile(r"[0-9a-f]{2}")
SIGHTINGS_CACHE_S = 60.0
# index.html's RARE_FIRST_MIN_CATALOGUE: until the radar has seen this many
# aircraft, "never seen here before" is true of nearly everything.
RARE_FIRST_MIN_CATALOGUE = 2000


class SightingCounts:
    """hex -> (total, nearby) from the sighting store, refreshed at most once
    a minute; the last good answer is kept through a failure.

    Refreshed behind the feed (#86, 2026-10-26): reading the whole store held
    up one feed answer a minute, the app's poll and the kiosk's included, by
    up to its time limit. Only the first answer after a start waits for it,
    and briefly, so its counts are not all zero."""

    FIRST_WAIT_S = 1.0

    def __init__(self, url=SIGHTINGS_URL):
        self.url = url
        self.counts = {}
        self.at = -1e9
        self.busy = False
        self.lock = threading.Lock()

    def get(self):
        if not LOOKUPS and self.url == SIGHTINGS_URL:
            return self.counts                # tests: no store to ask
        with self.lock:
            if self.busy or _now() - self.at < SIGHTINGS_CACHE_S:
                return self.counts
            first = self.at < 0
            self.at = _now()              # one try a minute, answered or not
            self.busy = True
        t = threading.Thread(target=self._refresh, daemon=True)
        t.start()
        if first:
            t.join(self.FIRST_WAIT_S)
        with self.lock:
            return self.counts

    def _refresh(self):
        counts = None
        try:
            with urllib.request.urlopen(self.url, timeout=3) as r:
                doc = json.load(r)
            counts = {h.lower(): (int(v.get("total") or 0), int(v.get("nearby") or 0))
                      for h, v in doc.items() if isinstance(h, str) and isinstance(v, dict)}
        except Exception:
            # The last good counts are kept, whatever went wrong. Only some
            # errors were caught at first: an answer cut off mid-body (an
            # IncompleteRead, no OSError) ended the refresh with busy still
            # set, and the counts were never refreshed again (review, 2026-10-26).
            counts = None
        finally:
            with self.lock:
                if counts is not None:
                    self.counts = counts
                self.busy = False


def band_of(a, hex_, uat):
    """'978' (decoded by this radar's 978 radio), '978 via 1090' (a 978
    aircraft re-sent on 1090 by a ground station, ADS-R), or '1090'."""
    if uat is not None and uat.heard(hex_):
        return "978"
    if str(a.get("type") or "").startswith("adsr"):
        return "978 via 1090"
    return "1090"


# ---- trails (roadmap 2.30, #84) -------------------------------------------------
# Where each aircraft has been, for a screen that has just opened. The app's
# trails started from the moment it opened while the kiosk's ran back a quarter
# of an hour (2026-10-25), so the feed keeps one per aircraft,
# from the antenna and from the network, in memory only, and serves them at
# /api/trails. Straight stretches are collapsed as they are recorded, so a long
# leg costs two points, not one every few seconds.
TRAIL_KEEP_S = 900           # as long as the app keeps one (PlaneState.historySeconds)
TRAIL_EVERY_S = 5.0          # the antenna's aircraft are sampled this often
TRAIL_STRAIGHT_NM = 0.05     # a point this close to the line through its neighbors goes,
TRAIL_LEVEL_FT = 300         # if all three are level within this: the screens color a
                             # trail by altitude, so a climb keeps its points
TRAIL_MAX_POINTS = 400       # per aircraft, whatever it does
TRAIL_MAX_AIRCRAFT = 3000
TRAIL_TIDY_S = 60            # what is older than TRAIL_KEEP_S goes this often, asked for or not (#91)


def _straight(a, b, c):
    """Whether point b lies on the way from a to c, level: within
    TRAIL_STRAIGHT_NM of the line, and all three within TRAIL_LEVEL_FT."""
    k = math.cos(math.radians(a[1]))
    bx, by = (b[2] - a[2]) * 60 * k, (b[1] - a[1]) * 60
    cx, cy = (c[2] - a[2]) * 60 * k, (c[1] - a[1]) * 60
    span = math.hypot(cx, cy)
    if span < 1e-6:
        return False
    if abs(cx * by - cy * bx) / span > TRAIL_STRAIGHT_NM:
        return False
    along = (bx * cx + by * cy) / (span * span)
    if not 0 <= along <= 1:
        return False
    alts = (a[3], b[3], c[3])
    if None in alts:
        return a[3] == b[3] == c[3]
    return max(alts) - min(alts) <= TRAIL_LEVEL_FT


def _trail_point(a, now):
    """[time, lat, lon, altitude in feet or None] for a readsb or network
    record with a position, else None."""
    lat, lon = a.get("lat"), a.get("lon")
    if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
        return None
    seen = a.get("seen_pos")
    t = now - (seen if isinstance(seen, (int, float)) and seen >= 0 else 0)
    alt = a.get("alt_baro", a.get("alt"))
    alt = 0 if alt == "ground" else (alt if isinstance(alt, (int, float)) else None)
    return [round(t, 1), round(lat, 5), round(lon, 5), alt]


def _older(records, by):
    """Copies of network records with their position's age `by` s on."""
    return [dict(a, seen_pos=round(a["seen_pos"] + by, 1))
            if isinstance(a.get("seen_pos"), (int, float)) else a for a in records]


class Trails:
    def __init__(self):
        self.lock = threading.Lock()
        self.d = {}           # hex -> [[t, lat, lon, alt], ...], oldest first

    def note(self, hex_, p):
        with self.lock:
            pts = self.d.get(hex_)
            if pts is None:
                if len(self.d) >= TRAIL_MAX_AIRCRAFT:
                    return
                pts = self.d[hex_] = []
            if pts:
                last = pts[-1]
                if p[0] <= last[0] or (p[1] == last[1] and p[2] == last[2]):
                    return                     # nothing new
                if len(pts) >= 2 and _straight(pts[-2], last, p):
                    pts[-1] = p                # still on the same straight line
                    return
            pts.append(p)
            if len(pts) > TRAIL_MAX_POINTS:
                del pts[0]

    def _tidy(self, now):
        for h in list(self.d):
            pts = [q for q in self.d[h] if now - q[0] <= TRAIL_KEEP_S]
            if pts:
                self.d[h] = pts
            else:
                del self.d[h]

    def tidy(self, now):
        """Forget what is older than TRAIL_KEEP_S."""
        with self.lock:
            self._tidy(now)

    def recent(self, now):
        """{hex: points} for the last TRAIL_KEEP_S, forgetting what is older."""
        with self.lock:
            self._tidy(now)
            return {h: list(pts) for h, pts in self.d.items()}

    def payload(self, now, more=None):
        """{"now", "trails": {hex: [[seconds ago, lat, lon, alt], ...]}} for the
        last TRAIL_KEEP_S. Ages, not times, so a screen with a different clock
        reads them right. `more`: another Trails whose points are joined in."""
        all_ = self.recent(now)
        for h, pts in (more.recent(now) if more else {}).items():
            all_[h] = sorted(all_[h] + pts, key=lambda q: q[0]) if h in all_ else pts
        out = {h: [[round(now - q[0], 1), q[1], q[2], q[3]] for q in pts]
               for h, pts in all_.items() if len(pts) >= 2}
        return {"now": round(now, 1), "keepS": TRAIL_KEEP_S, "trails": out}


# The trail of a flight somebody watches runs for hours, and the app is closed
# for most of them (#171). So the antenna's aircraft also have a long trail: a
# point every 45 s (the app's own spacing, watch-rules.md section 13), for six
# hours, in memory only. It is for every aircraft, so nothing here knows which
# are watched, and it is served at home only (/api/watch-trails).
LONG_EVERY_S = 45
LONG_KEEP_S = 6 * 3600
LONG_LEG_S = 1800            # after this long unheard, no callsign may mean another flight
LONG_MAX_POINTS = 60000      # in all; past it the aircraft silent longest goes


class LongTrails:
    """hex -> its flights, oldest first, each [callsign or None, points]. A new
    callsign begins a new one: the aircraft's next flight is not this one."""

    def __init__(self):
        self.lock = threading.Lock()
        self.d = {}           # the aircraft heard last is last
        self.count = 0

    def note(self, hex_, flight, p):
        with self.lock:
            runs = self.d.get(hex_)
            last = runs[-1] if runs else None
            if last and flight and last[0] is None:
                last[0] = flight            # its callsign came after its position
            if last and (flight == last[0] or flight is None and p[0] - last[1][-1][0] <= LONG_LEG_S):
                q = last[1][-1]
                if p[0] - q[0] < LONG_EVERY_S or (p[1], p[2]) == (q[1], q[2]):
                    return                  # too soon, or parked
                last[1].append(p)
            elif last and p[0] <= last[1][-1][0]:
                return
            else:
                self.d.setdefault(hex_, []).append([flight, [p]])
            self.d[hex_] = self.d.pop(hex_)
            self.count += 1
            while self.count > LONG_MAX_POINTS:
                self._drop(next(iter(self.d)))

    def _drop(self, hex_):
        self.count -= sum(len(pts) for _, pts in self.d.pop(hex_, []))

    def forget(self, hex_):
        with self.lock:
            self._drop(hex_)

    def tidy(self, now):
        """Forget every point older than LONG_KEEP_S."""
        with self.lock:
            for h, runs in list(self.d.items()):
                kept = [[f, [q for q in pts if now - q[0] <= LONG_KEEP_S]] for f, pts in runs]
                kept = [r for r in kept if r[1]]
                self.count += sum(len(r[1]) for r in kept) - sum(len(r[1]) for r in runs)
                if kept:
                    self.d[h] = kept
                else:
                    del self.d[h]

    def block(self, prefix, now):
        """{hex: [{"flight", "points": [[seconds ago, lat, lon, alt], ...]}]}
        for the addresses starting with `prefix`."""
        with self.lock:
            out = {}
            for h, runs in self.d.items():
                if h.startswith(prefix):
                    got = [{"flight": f, "points": [[round(now - q[0]), *q[1:]] for q in pts if now - q[0] <= LONG_KEEP_S]}
                           for f, pts in runs]
                    out[h] = [r for r in got if r["points"]]
            return {h: runs for h, runs in out.items() if runs}


# ---- runway outlines (#87) ---------------------------------------------------
# Every runway OurAirports places, both ends (runways.tsv, public domain,
# written by scripts/runways.py). The kiosk, the public page and the app get
# the ones round the receiver rounded to 0.05 degrees. Until 2026-12-29 they
# came from OpenStreetMap's Overpass service, once a month. An update brings
# this program one release before the table (ota.py's list of files), and
# until then the outlines the radar last fetched are served as they were.
RUNWAYS_MAX_AGE_S = 3600     # how long a screen may keep an answer without asking
RUNWAYS_MAX_BYTES = 32 << 20
RUNWAY_RADIUS_NM = 22.5      # the 20 nm ring, and 2.5 nm for the rounding


def ring_centre(home):
    """The center the ring counts use: the receiver at RING_CENTRE_DP places."""
    return (round(home[0], RING_CENTRE_DP), round(home[1], RING_CENTRE_DP)) if home else None


def runway_centre(lat, lon):
    """The receiver rounded to 0.05 degrees: all an answer tells of it."""
    return round(round(float(lat) * 20) / 20, 2), round(round(float(lon) * 20) / 20, 2)


def runways_round(lines, centre):
    """The table's runways with an end in the box RUNWAY_RADIUS_NM each way
    round centre, as GeoJSON lines. A line that doesn't read is passed over."""
    dlat = RUNWAY_RADIUS_NM / 60
    dlon = dlat / max(math.cos(math.radians(centre[0])), 0.01)
    features = []
    for line in lines:
        if line.startswith("#"):
            continue
        try:
            airport, ends, *at = line.rstrip("\n").split("\t")
            lat1, lon1, lat2, lon2 = map(float, at)
        except ValueError:
            continue
        # over the 180 degree line the other end is a whole turn away
        turn = lambda lon: centre[1] + (lon - centre[1] + 180) % 360 - 180  # noqa: E731
        lon1, lon2 = turn(lon1), turn(lon2)
        if any(abs(la - centre[0]) <= dlat and abs(lo - centre[1]) <= dlon for la, lo in ((lat1, lon1), (lat2, lon2))):
            features.append({"type": "Feature", "properties": {"aeroway": "runway", "ref": ends, "airport": airport},
                             "geometry": {"type": "LineString",
                                          "coordinates": [[round(lon1, 4), lat1], [round(lon2, 4), lat2]]}})
    return features


class Runways:
    """The runways round the radar, worked out once for a place and table."""

    def __init__(self, table=None, old=None):
        self.table = table or RUNWAY_TABLE
        self.old = old or OLD_RUNWAYS_FILE
        self.lock = threading.Lock()
        self.key = self.got = None

    @staticmethod
    def _stamp(path):
        try:
            st = os.stat(path)
        except OSError:
            return None
        return st.st_mtime_ns, st.st_size, st.st_ino

    def for_place(self, home):
        """(bytes, etag) for this receiver position, or None: no position
        yet, or neither a table nor outlines fetched for this place."""
        if not home:
            return None
        centre = runway_centre(*home)
        table = self._stamp(self.table)
        key = (centre, table, None if table else self._stamp(self.old))
        with self.lock:
            if key != self.key:
                try:
                    raw = self._from_table(centre) if table else self._from_old(centre)
                except (OSError, ValueError, KeyError, TypeError):
                    raw = None
                self.got = raw and (raw, '"%s"' % hashlib.sha256(raw).hexdigest()[:32])
                self.key = key
            return self.got

    def _from_table(self, centre):
        with open(self.table, encoding="utf-8") as f:
            features = runways_round(f, centre)
        return json.dumps({"type": "FeatureCollection", "features": features, "centre": list(centre),
                           "radiusNm": RUNWAY_RADIUS_NM, "source": "OurAirports", "licence": "public domain"},
                          separators=(",", ":"), ensure_ascii=False).encode()

    def _from_old(self, centre):
        with open(self.old, "rb") as f:
            raw = f.read(RUNWAYS_MAX_BYTES + 1)
        lat, lon = json.loads(raw)["centre"] if len(raw) <= RUNWAYS_MAX_BYTES else (None, None)
        same = abs(float(lat) - centre[0]) < 1e-6 and abs(float(lon) - centre[1]) < 1e-6
        return raw if same else None


class Feed:
    def __init__(self, lookups=None, uat=None, sightings=None, trails=True):
        self.types = labels.TypeDb()
        self.notable = labels.NotableDb()
        self.hidden = labels.HiddenDb()
        self.lookups = lookups or Lookups()
        self.uat = uat if uat is not None else UatHeard()
        self.sightings = sightings if sightings is not None else SightingCounts()
        self._antenna = (0.0, [])
        # readsb's own "now" in the last list that could be read; until one
        # has been, this service's start, so a receiver that never wrote a
        # list reads as stopped once that is 30 s ago, not as live
        self._heard_at = round(_now(), 1)
        self._network = (0.0, [])       # (when network-compare fetched them, the network's aircraft)
        self._network_due = 0.0         # when they are asked for again
        self._network_worker = None     # the one refresh of the network's aircraft running, if any
        self.lock = threading.Lock()
        # Kept apart, so the public address can be given the antenna's alone.
        self.trails = Trails()
        self.network_trails = Trails()
        self.long_trails = LongTrails()
        self._long_tidied = 0.0
        self._trails_tidied = 0.0
        self.runways = Runways()
        if trails:
            threading.Thread(target=self._trail_loop, daemon=True).start()

    def _trail_loop(self):
        """The antenna's aircraft into the trails every TRAIL_EVERY_S, whether
        or not a screen is asking: a trail is for the one that opens next."""
        while True:
            time.sleep(TRAIL_EVERY_S)
            try:
                self._tidy_trails()
                records = self._antenna_raw()
                self._note_trails(records)
                self._note_long(records)
            except Exception as e:      # never the end of the feed
                print(f"core: trail sample failed: {e}", flush=True)

    def _tidy_trails(self):
        """Only a screen asking for the trails used to clear them, so with the
        app closed for days they filled up and no new aircraft got one (#91)."""
        now = _now()
        if not 0 <= now - self._trails_tidied < TRAIL_TIDY_S:
            self._trails_tidied = now
            self.trails.tidy(now)
            self.network_trails.tidy(now)

    def _note_trails(self, records, trails=None):
        now = _now()
        trails = trails or self.trails
        for a in records:
            if isinstance(a, dict) and a.get("hex"):
                p = _trail_point(a, now)
                if p:
                    trails.note(a["hex"].lower().lstrip("~"), p)

    def _note_long(self, records):
        now = _now()
        if not 0 <= now - self._long_tidied < 600:
            self._long_tidied = now
            self.long_trails.tidy(now)
        for a in records:
            h = str(a.get("hex") or "").lower()
            if not FLAGS_HEX.fullmatch(h):      # a "~" address is not an aircraft's own
                continue
            if labels.hidden_flags(h, a.get("dbFlags"), None, self.hidden):
                self.long_trails.forget(h)
                continue
            p = _trail_point(a, now)
            if p:
                flight = str(a.get("flight") or "").strip() or None
                self.long_trails.note(h, flight, (p[0], round(p[1], 4), round(p[2], 4), p[3]))

    def _receiver(self):
        r = _read_json(RECEIVER_JSON) or {}
        lat, lon = r.get("lat"), r.get("lon")
        return (lat, lon) if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) else None

    def _antenna_raw(self):
        return self._antenna_heard()[0]

    def _antenna_heard(self):
        """The receiver's aircraft, and when it wrote that list (its own
        clock), from the one read."""
        with self.lock:
            at, ac = self._antenna
            if _now() - at < AIRCRAFT_CACHE_S:
                return ac, self._heard_at
            data = _read_json(AIRCRAFT_JSON) or {}
            ac = [a for a in data.get("aircraft", []) if isinstance(a, dict) and a.get("hex")
                  and (a.get("seen") is None or a.get("seen") <= STALE_S)]
            self._antenna = (_now(), ac)
            # A list that is missing or can't be read (readsb stopped: its
            # folder goes with it) leaves the last time standing, so it ages.
            heard = data.get("now")
            if isinstance(heard, (int, float)) and not isinstance(heard, bool):
                self._heard_at = round(float(heard), 1)
            return ac, self._heard_at

    def _network_raw(self):
        """The network's aircraft: the last list, refreshed behind the feed
        when it is due (NETWORK_CACHE_S after network-compare fetched a
        current one, NETWORK_RETRY_S after anything else). An answer waits at
        most NETWORK_WAIT_S for a refresh, then goes out with what is known,
        unless that is older than NETWORK_OLD_S. Each position's age
        (seen_pos) is as of now, however long the list has been kept."""
        with self.lock:
            if _now() < self._network_due:
                return self._network_now()
            worker = self._network_worker
            if worker is None:
                worker = self._network_worker = threading.Thread(target=self._refresh_network, daemon=True)
                worker.start()
        worker.join(NETWORK_WAIT_S)
        with self.lock:
            return self._network_now()

    def _network_now(self):
        """The kept list as of now (holding the lock), or none when too old."""
        at, ac = self._network
        age = _now() - at
        return _older(ac, age) if age < NETWORK_OLD_S else []

    def _refresh_network(self):
        ac, age, current = [], 0.0, False
        try:
            req = urllib.request.Request(NETWORK_URL, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=12) as r:
                doc = json.load(r)
            fetched = doc.get("fetched")            # how long ago network-compare asked the relay
            age = max(0.0, float(fetched)) if isinstance(fetched, (int, float)) else 0.0
            ac = [a for a in doc.get("ac") or [] if isinstance(a, dict)]
            current = not doc.get("pending") and not doc.get("stale") and age < NETWORK_CACHE_S
        except Exception:
            # network-compare down or still asking (503), or an answer cut
            # off (an IncompleteRead, no OSError) or of the wrong shape: none
            # for now, asked again soon. Catching only some errors let a
            # refresh die still marked running, and the list was never
            # refreshed again (review, 2026-10-26).
            ac, age, current = [], 0.0, False
        finally:
            with self.lock:
                now = _now()
                # seen_pos came as of now; kept as of when the list was fetched
                self._network = (now - age, _older(ac, -age))
                # A current list is kept until network-compare's own copy is due again.
                self._network_due = now - age + NETWORK_CACHE_S if current else now + NETWORK_RETRY_S
                self._network_worker = None
        # The network's aircraft are fetched only while a screen shows them
        # (privacy.md), so their trails grow only then, a point per fetch.
        # Only from a current answer: an old one's points were noted when it
        # was new, or are too old to be stamped with now.
        if current:
            self._note_trails(ac, self.network_trails)

    def flag_source(self):
        """Where this radar learns who is hidden (labels.flag_source)."""
        return labels.flag_source(self.types, self.hidden)

    def _flags(self, hex_, own, info, known):
        """An aircraft's hidden flags, or None when nothing can say: the
        radar has no flag source and the aircraft's record carries none."""
        if not known and not isinstance(own, (int, float)):
            return None
        return labels.hidden_flags(hex_, own, info, self.hidden)

    def flags_for(self, hexes):
        """{"flags": {hex: 0, 4, 8 or 12, or None when unknown}, "source"}
        for addresses that may no longer be in the list, from every layer."""
        source = self.flag_source()
        own = {a["hex"].lower().lstrip("~"): a.get("dbFlags") for a in self._antenna_raw()}
        # In address order, so neighbours are read from one shard, and without
        # keeping the answers: these addresses are mostly not in the sky, and
        # the cache is the live feed's.
        flags = {h: self._flags(h, own.get(h), self.types.lookup(h, remember=False), source != "none")
                 for h in sorted(hexes)}
        return {"flags": {h: flags[h] for h in hexes}, "source": source}

    def heard_for(self, prefix):
        """{"now", "heard": {hex: when the antenna last heard it}} for the
        addresses starting with `prefix`. None when the store can't be asked.
        Without a way to tell who is hidden, nobody is in it."""
        now = int(_now())
        try:
            with urllib.request.urlopen(f"{HEARD_URL}?prefix={prefix}", timeout=3) as r:
                heard = {h: int(at) for h, at in json.load(r)["heard"].items() if FLAGS_HEX.match(h)}
        except Exception:
            return None
        own = {}
        for a in self._antenna_raw():
            h = a["hex"].lower()                # a "~" address is not an aircraft's own
            if h.startswith(prefix):
                own[h] = a.get("dbFlags")
                heard[h] = now - int(a.get("seen") or 0)
        if self.flag_source() == "none":
            return {"now": now, "heard": {}}
        return {"now": now, "heard": {h: heard[h] for h in sorted(heard) if not self._left_out(h, own.get(h))}}

    def _left_out(self, h, own_flags):
        """Hidden, or in a category about private people."""
        nb = self.notable.get(h)
        return bool(labels.hidden_flags(h, own_flags, self.types.lookup(h, remember=False), self.hidden)
                    or (isinstance(nb, list) and nb and labels.is_private_category(nb[0])))

    def long_trails_for(self, prefix):
        """{"now", "everyS", "trails"} for the addresses starting with `prefix`,
        with the same aircraft left out as heard_for."""
        now = _now()
        got = {} if self.flag_source() == "none" else self.long_trails.block(prefix, now)
        own = {a["hex"].lower(): a.get("dbFlags") for a in self._antenna_raw()}
        return {"now": round(now, 1), "everyS": LONG_EVERY_S,
                "trails": {h: got[h] for h in sorted(got) if not self._left_out(h, own.get(h))}}

    def label(self, a, source, counts=None, flags_known=None):
        hex_ = a["hex"].lower().lstrip("~")
        info = self.types.lookup(hex_)
        if flags_known is None:
            flags_known = self.flag_source() != "none"
        flight = (a.get("flight") or "").strip() or None
        out = {"hex": hex_, "source": source}
        if source == "antenna":
            out["band"] = band_of(a, hex_, self.uat)
        for k, name in FIELDS.items():
            if a.get(k) is not None:
                out[name] = a[k].strip() if k == "flight" else a[k]
        alt = a.get("alt_baro", a.get("alt"))
        out["alt"] = "ground" if alt == "ground" else (alt if isinstance(alt, (int, float)) else a.get("alt_geom"))
        vrate = a.get("baro_rate", a.get("vrate"))
        out["vrate"] = vrate if vrate is not None else a.get("geom_rate")
        out["operator"] = labels.operator(hex_, flight)
        out["reg"] = info.get("reg") or a.get("r") or a.get("reg")
        # readsb's own "type" is the message type ("adsb_icao"), never the
        # aircraft's: it was shown as one when the type database had no entry
        # (2026-10-15). network-compare.py's records do put the aircraft type
        # there (the network's "t"), so only theirs is read.
        code = info.get("type_code") or a.get("t") or (a.get("type") if source == "network" else None)
        out["type"] = {"code": code, "name": info.get("type"), "desc": info.get("desc")}
        # Hidden (LADD or PIA): listed and drawn, and nothing else. No
        # notable reason and no listing leaves here for it, on any address.
        flags = self._flags(hex_, a.get("dbFlags"), info, flags_known)
        out["dbFlags"] = flags
        hidden = labels.is_hidden(flags)
        nb = None if hidden else self.notable.get(hex_)
        out["notable"] = ({"category": nb[0], "label": labels.NOTABLE_LABELS.get(nb[0], nb[0])}
                          if isinstance(nb, list) and nb else None)
        # What the kiosk shows for an aircraft and the app now does too (#77):
        # its sighting counts, and the strongest reason it is notable, worked
        # out once here (labels.rare_reason, as the phone alerts are), with
        # its group and whether it is a private category (#155). Whether that
        # reason alerts is for whoever reads it to work out (reason_alerts).
        total = nearby = None
        if source == "antenna" and counts is not None:
            total, nearby = counts.get(hex_, (0, 0))
            out["sightings"] = {"total": total, "nearby": nearby}
        first = total is not None and total <= 1 and len(counts) >= RARE_FIRST_MIN_CATALOGUE
        out["rare"] = labels.rare_reason(hex_, out["type"]["code"], self.notable, db_flags=flags, first=first)
        cs = labels.real_callsign(flight)
        route_for = getattr(self.lookups, "route_for", None)
        if cs and route_for:
            out["route"] = route_for(cs, a.get("lat"), a.get("lon"), a.get("track"), out["vrate"])
        else:
            out["route"] = self.lookups.routes.get(cs) if cs else None
        if cs and cs not in self.lookups.routes and isinstance(a.get("lat"), (int, float)):
            self.lookups.want_route(cs, a["lat"], a.get("lon"))
        out["owner"] = None
        if out["operator"]["kind"] in ("private", "other"):
            out["owner"] = self.lookups.owners.get(hex_)
            if hex_ not in self.lookups.owners:
                self.lookups.want_owner(hex_)
        return out

    def build(self, with_network=False):
        centre = ring_centre(self._receiver())
        antenna, heard_at = self._antenna_heard()
        heard = {a["hex"].lower().lstrip("~") for a in antenna}
        counts = self.sightings.get()
        flag_source = self.flag_source()
        known = flag_source != "none"
        aircraft = [self.label(a, "antenna", counts, known) for a in antenna]
        network = []
        if with_network:
            for a in self._network_raw():
                if isinstance(a, dict) and a.get("hex") and a["hex"].lower() not in heard:
                    network.append(self.label(a, "network", None, known))
            aircraft += network

        def in_ring(x):
            if not centre or not isinstance(x.get("lat"), (int, float)) or not isinstance(x.get("lon"), (int, float)):
                return False
            return _nm(centre[0], centre[1], x["lat"], x["lon"]) <= RING_NM

        # heardAt: when the receiver last wrote its list (readsb's own clock,
        # the same machine's). "now" is this answer's time, and goes on
        # ticking with the receiver stopped; a screen that says "live" needs
        # the other (2026-11-15). It stands still when the list can't be read.
        # flags: where this radar learns who is hidden: "installed",
        # "weekly", "both" or "none". With "none" it cannot tell, and a screen
        # holds its notable alerts.
        return {"now": round(_now(), 1),
                "heardAt": heard_at,
                "flags": flag_source,
                "counts": {"heard": sum(1 for x in aircraft if x["source"] == "antenna" and in_ring(x)),
                           "notHeard": sum(1 for x in network if in_ring(x)) if with_network else None,
                           "on978": sum(1 for x in aircraft if x.get("band", "").startswith("978") and in_ring(x))},
                "aircraft": aircraft}


FEED = None


# ---- who is asking, for the one answer that is the screen's alone (#168) ---------
# As setup-server.py tells it: every caller is 127.0.0.1, and the kernel's list
# of connections says which user has the far end.

def _proc_addr(host, port):
    """An address as /proc/net/tcp{,6} spells it (32-bit words, host order)."""
    packed = ipaddress.ip_address(host).packed
    words = "".join("%08X" % int.from_bytes(packed[i:i + 4], sys.byteorder) for i in range(0, len(packed), 4))
    return f"{words}:{port:04X}"


def peer_uid(peer, local, tables=None):
    """The user at the far end of the loopback connection peer -> local, or
    None when that can't be found (never a guess)."""
    try:
        want = {(_proc_addr(p + peer[0], peer[1]), _proc_addr(p + local[0], local[1])) for p in ("", "::ffff:")}
    except (ValueError, TypeError, IndexError):
        return None
    for path in tables or PROC_NET_TCP:
        try:
            with open(path) as f:
                next(f, None)
                for line in f:
                    cols = line.split()
                    if len(cols) > 7 and (cols[1], cols[2]) in want:
                        return int(cols[7])
        except (OSError, ValueError):
            continue
    return None


def proxy_uid():
    try:
        import pwd
        return pwd.getpwnam(PROXY_USER).pw_uid
    except (KeyError, ImportError):
        return None


def from_the_screen(uid, forwarded):
    """Whether the question came from this radar itself, through lighttpd,
    which adds the real address as the last entry of X-Forwarded-For. What
    comes before it a client wrote, and is not read."""
    if uid is None or uid != proxy_uid():
        return False
    try:
        ip = ipaddress.ip_address((forwarded or "").split(",")[-1].strip())
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


class Shown:
    """The events service's answer, fetched afresh each time."""

    def __init__(self):
        self.last = None        # when it last answered

    def get(self):
        """Its answer; an empty one when nothing listens there (watch alerts
        are off); None when it can't be had just now."""
        try:
            key = heartbeat.load_key(create=False)
            headers = heartbeat.sign_headers(key, "GET", SHOWN_PATH, b"") if key else {}
            with urllib.request.urlopen(urllib.request.Request(SHOWN_URL, headers=headers), timeout=3) as r:
                doc = json.loads(r.read(SHOWN_READ_MAX))
            if isinstance(doc.get("flights"), list):
                self.last = time.monotonic()
                return doc
        except urllib.error.HTTPError as e:
            e.close()
        except urllib.error.URLError as e:
            if isinstance(e.reason, ConnectionRefusedError) \
                    and (self.last is None or time.monotonic() - self.last > SHOWN_GONE_S):
                # With no "list" and no "aircraft", which every answer of that
                # service has: the page can tell it from "there are none".
                return {"v": 1, "now": int(_now()), "credit": None, "flights": []}
        except Exception:
            pass
        return None


SHOWN = Shown()


def tell_shown(path, body):
    """Hand on what the screen asked of its list of flights: the events
    service's (status, answer), 503 when it can't be had."""
    gone = 503, {"error": "not done"}
    key = heartbeat.load_key(create=False)
    if not key:
        return gone
    url = urllib.parse.urljoin(SHOWN_URL, path)
    headers = {"Content-Type": "application/json", **heartbeat.sign_headers(key, "POST", path, body)}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers, method="POST"), timeout=3) as r:
            return r.status, json.loads(r.read(1 << 16))
    except urllib.error.HTTPError as e:
        e.close()
        return (e.code, {"error": "not done"}) if e.code in (400, 404) else gone
    except (OSError, ValueError, http.client.HTTPException):
        return gone


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    server_version = "StratoScan"
    sys_version = ""

    def version_string(self):
        return "StratoScan"

    def _send(self, code, body, ctype="application/json", cache="no-store", etag=None):
        raw = json.dumps(body, separators=(",", ":")).encode() if not isinstance(body, bytes) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", cache)
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def _runways(self):
        got = FEED.runways.for_place(FEED._receiver())
        if not got:
            return self._send(404, {"error": "not built"})
        raw, etag = got
        cache = f"max-age={RUNWAYS_MAX_AGE_S}"
        asked = [t.strip() for t in (self.headers.get("If-None-Match") or "").split(",")]
        if etag in asked or "*" in asked:
            self.send_response(304)       # the copy the screen has is this one
            self.send_header("Cache-Control", cache)
            self.send_header("ETag", etag)
            self.end_headers()
            return
        return self._send(200, raw, cache=cache, etag=etag)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        public = self.headers.get(PUBLIC_MARKER) is not None
        # What the household watches (#160) is never for the public; the
        # gateway and lighttpd refuse it too.
        if public and url.path.casefold().startswith("/api/watch-"):
            return self._send(404, {"error": "not found"})
        if url.path == "/api/watch-heard":
            return self._block(url.query, FEED.heard_for)
        if url.path == "/api/watch-trails":
            return self._block(url.query, FEED.long_trails_for)
        if url.path == SHOWN_PATH:
            return self._watch_positions()
        if url.path == "/api/trails":
            return self._send(200, FEED.trails.payload(_now(), None if public else FEED.network_trails))
        if url.path == "/api/runways":
            return self._runways()
        if url.path == "/api/flags":
            return self._hidden_flags(url.query)
        if url.path != "/api/aircraft":
            return self._send(404, {"error": "not found"})
        q = urllib.parse.parse_qs(url.query)
        try:
            self._send(200, FEED.build(with_network=not public and q.get("network", ["0"])[0] == "1"))
        except Exception as e:  # never a traceback to a client
            print(f"core: build failed: {e}", flush=True)
            self._send(500, {"error": "unavailable"})

    def _block(self, query, answer):
        prefix = (urllib.parse.parse_qs(query).get("prefix") or [""])[0].lower()
        if not HEARD_PREFIX.fullmatch(prefix):
            return self._send(400, {"error": "a prefix of two hex digits"})
        try:
            got = answer(prefix)
        except Exception as e:  # never a traceback to a client
            print(f"core: a block of aircraft failed: {e}", flush=True)
            got = None
        return self._send(200, got) if got else self._send(503, {"error": "unavailable"})

    def _watch_positions(self):
        uid = peer_uid(self.client_address, self.connection.getsockname())
        if not from_the_screen(uid, ",".join(self.headers.get_all("X-Forwarded-For") or [])):
            return self._send(404, {"error": "not found"})
        got = SHOWN.get()
        return self._send(200, got) if got else self._send(503, {"error": "unavailable"})

    def _hidden_flags(self, query):
        asked = [h.strip().lower() for v in urllib.parse.parse_qs(query).get("hex", []) for h in v.split(",")]
        asked = [h for h in asked if h]
        if len(asked) > FLAGS_MAX_HEXES:
            return self._send(400, {"error": "too many", "max": FLAGS_MAX_HEXES})
        try:
            # Anything that is not an address is left out of the answer.
            self._send(200, FEED.flags_for([h for h in dict.fromkeys(asked) if FLAGS_HEX.match(h)]))
        except Exception as e:  # never a traceback to a client
            print(f"core: flags failed: {e}", flush=True)
            self._send(500, {"error": "unavailable"})

    do_HEAD = do_GET

    def do_POST(self):
        """Three things can be asked for, by the radar's own screen alone. As
        JSON: a page from elsewhere can't send that without asking first,
        which nothing here allows."""
        path = urllib.parse.urlsplit(self.path).path
        if path not in (REMOVE_PATH, ADD_PATH, FIND_PATH):
            return self._read_only()
        uid = peer_uid(self.client_address, self.connection.getsockname())
        if self.headers.get(PUBLIC_MARKER) is not None \
                or not from_the_screen(uid, ",".join(self.headers.get_all("X-Forwarded-For") or [])):
            return self._send(404, {"error": "not found"})
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if self.headers.get_content_type() != "application/json" or not 0 < size <= TELL_BODY_MAX:
            return self._send(400, {"error": "bad request"})
        self._send(*tell_shown(path, self.rfile.read(size)))

    def _read_only(self):
        self._send(405, {"error": "read only"})

    do_PUT = do_DELETE = do_PATCH = _read_only

    def log_message(self, *a):
        pass


def main():
    global FEED
    FEED = Feed()
    srv = http.server.ThreadingHTTPServer(LISTEN, Handler)
    # One line for both, since every journal line costs card writes.
    source = FEED.flag_source()
    print(f"core: serving /api/aircraft, /api/trails, /api/runways and /api/flags on {LISTEN[0]}:{LISTEN[1]}; "
          f"hidden-aircraft flags: {source}"
          + ("; no aircraft database and no list of hidden addresses, so nothing here can say who is hidden"
             if source == "none" else ""), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
