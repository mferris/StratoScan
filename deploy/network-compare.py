#!/usr/bin/env python3
"""
Local-only (127.0.0.1) proxy that compares this receiver against a public
ADS-B network, and keeps a running scorecard of how the two differ.

Every question goes through the StratoScan relay (2026-12-11): a signed
GET /v1/net/aircraft, which the relay answers from FlyItalyADSB's data or
from its own copy of it. Nothing here asks an aircraft network itself any
more. Until then this service asked adsb.lol, whose free access is not meant
for an app on many radars, and handed the discs up for the others.

Why a device-side service rather than fetching from the page:

  - The relay answers signed requests only, and the key is this radar's.
  - One question no matter how many people are looking. The kiosk, a laptop
    and the app at home share the same answer, and the relay shares its copy
    between radars: FlyItalyADSB allows a fixed number of questions a month
    for all of them together.
  - The receiver's position never leaves the network closer than half a
    degree (about 30 nautical miles). Every place in a question is rounded to
    0.5 degrees, which the relay insists on, and the circle asked for is wider
    by the most that rounding can move one, always the same, so its size says
    nothing about the real place. Everywhere in one half-degree area the
    questions are identical; the answer is cut to the real place here. The ring, its counts and the scorecard's bearings are worked
    out from the receiver rounded to 2 decimal places, as before (2026-10-26).

The relay's switch is the owner's health reports one (heartbeat.py). With it
off there is no network comparison, and the answers say so (reason "off").

Nothing here runs on its own. The scorecard accumulates only from requests
the page makes, and the page only makes them when the "Network comparison"
setting is on -- which is ON by default (DEFAULT_ALERT_SETTINGS in
index.html). Turning it off stops all contact.

The network's aircraft never go out on the radar's public address
(2026-12-11): they are FlyItalyADSB's, shared for this radar's own screens,
not to be published again. A request the gateway marked public gets the
scorecard with no aircraft from /network, and a refusal from /network/around.

GET /network      -> {"ac": [...], "stats": {...}, "source": name, "credit": line,
                      "fetched": age_s}
                     plus "pending": 1 while a fresh one is on its way,
                     "stale": true when the last one is kept through a failure,
                     and "reason" and "error" (a short sentence) when the
                     network can't be had: off, busy, quota, unconfigured,
                     unreachable or failed
GET /network/stats -> just the scorecard, no upstream call
GET /network/around?lat=&lon=&half=  -> the network's aircraft over a view

Every seen_pos in an answer is as of the answer.
"""
import http.client
import http.server
import json
import math
import os
import re
import signal
import sys
import threading
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
try:
    import heartbeat                       # the unit key and the relay's address
except Exception:                          # an image without it, or a test
    heartbeat = None

LISTEN = ("127.0.0.1", 8087)
STORE_PATH = os.path.join(os.environ.get("STATE_DIRECTORY", "."), "coverage.json")

LOCAL_AIRCRAFT = "http://127.0.0.1/tar1090/data/aircraft.json"
LOCAL_RECEIVER = "http://127.0.0.1/tar1090/data/receiver.json"

# A real Mode S address is 24 bits, i.e. exactly six hex digits. Anything else
# in the feed is a placeholder, not an identity -- see the ghost loop below.
ICAO_HEX = re.compile(r"[0-9a-fA-F]{6}")

# Whose data it is: the relay names its source in every answer, and the page
# shows that. These are for before the first one.
SOURCE_NAME = "FlyItalyADSB"
SOURCE_CREDIT = "Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0"
_source = {"name": SOURCE_NAME, "credit": SOURCE_CREDIT}
USER_AGENT = "StratoScan/1.0 (+https://github.com/mferris/StratoScan; coverage self-comparison)"

# ---- the relay's answer to "what is flying round here" (2026-12-11) ---------
AIRCRAFT_PATH = "/v1/net/aircraft"
PLACE_STEP = 0.5                # degrees: the relay refuses a finer place
PLACE_SLACK_NM = 22             # the farthest that moves a place (0.255 degrees each way is 21.7 nm)
RELAY_MAX_NM = 269              # the widest circle it answers for
RELAY_GRID_NM = 160             # up to this it uses discs every radar shares (no fetch of our own)
RELAY_TIMEOUT = 9
RELAY_MAX_BODY = 3_000_000      # a busy 269 nm disc is about half a megabyte
RELAY_RETRY_S = 15              # after a failure that names no time of its own
RELAY_RETRY_MAX_S = 600         # whatever Retry-After says
# While the relay says to wait, nothing is asked, for the ring or a view.
_hold = {"until": 0.0, "reason": None}
WORDS = {
    "off": "Turn on health reports (Settings, Device setup on the radar's screen, or the setup page) to see the network's aircraft.",
    "busy": "The public network is busy.",
    "quota": "The public network's monthly limit is reached.",
    "unconfigured": "The public network is not available.",
    "unreachable": "The StratoScan service can't be reached.",
    "failed": "The comparison is unavailable.",
}

# Every 60 s since 2026-10-12 (#67; it was 15 s): the comparison changes
# slowly, and the page carries the network's aircraft forward between answers.
MIN_UPSTREAM_S = 60
# An answer is dated when it lands, a moment after it was asked for, so a
# screen asking every MIN_UPSTREAM_S exactly would find it just too young and
# get it twice. It is due again this much sooner, and the relay, which dates
# its own copy the same way, is told the same (2026-12-11).
NETWORK_FRESH_S = MIN_UPSTREAM_S - 5
# Nothing a screen asks waits on the network for longer than this (#86,
# 2026-10-26). The comparison is refreshed behind the answer, one refresh at
# a time: a viewer gets the fresh one when it lands within NETWORK_WAIT_S,
# else the last one, and the next poll the new one. A slow network used to
# hold the core feed's ?network=1, so the app's whole poll, for 8 s and more.
NETWORK_WAIT_S = 3
UPSTREAM_RETRY_S = 15           # after a failed refresh, not asked again sooner
LOCAL_DEADLINE_S = 30           # one answer from this radar's own files, however slowly it trickles in
# The last comparison's aircraft go out only while it is younger than this
# (review, 2026-10-26): while a fresh one is on its way, marked "pending", and
# since 2026-12-11 through a failure too. With nothing asking for an hour, the
# first question got last night's aircraft as the current ones, and the core
# feed showed them in the app as live. Two refreshes' worth: what a screen
# asking every minute has anyway.
NETWORK_KEEP_S = 2 * MIN_UPSTREAM_S
RADIUS_NM = 25          # a little beyond the 20nm ring the radar draws
RING_NM = 20            # what the radar actually shows; stats use this
HOME_DP = 2             # the receiver's position as everything here uses it (see the docstring)

MAX_BODY = 400_000

# ---- the network round a view (roadmap 2.23 on the kiosk, 2026-10-08) -------
# A view that fits one circle is one question. A wider one (the owner's ask,
# 2026-10-08) is several, on a square grid spaced so they leave no gap, at
# most 3 x 3 of them covering the middle of the view; the rest of a continent
# stays empty, and the answer says how far it reaches. The grid is laid round
# the view's middle rounded to PLACE_STEP, never the real one, and each center
# is rounded too; the spacing leaves 269 nm room for both.
VIEW_MIN_NM, VIEW_MAX_NM = 25, 250
TILE_SPACING_NM = 330
TILE_MAX_N = 3
TILE_SINGLE_UP_TO_NM = 190      # a view this far out still fits one circle (x1.3, plus PLACE_SLACK_NM)
TILE_FRESH_S = 15               # a view's one circle is asked for again after this (the relay takes no less,
                                # so the page asks every 16 s: see NETWORK_FRESH_S)
TILE_WIDE_FRESH_S = 55          # and each of a wide view's, which the page asks for every 60 s
TILE_KEEP_S = 120               # a circle's last answer is shown this long while a fresh one is fetched
TILE_STEP_NM = 20               # a circle is asked for in these steps, so a small zoom asks nothing new
TILE_WINDOW_S, TILE_CALLS = 20, 12      # 36 a minute at most; the relay takes 60 from one radar
TILE_PACE_S = 0.2               # between questions
TILE_WAIT_S = 1.0               # an answer waits this long for its one circle, then says pending (#86)
TILE_DEADLINE_S = 30            # one stream of questions, all its circles, at most this long
TILE_DISCS_KEPT = 24
TILE_IN_THREAD = True           # the circles are fetched in the background (tests set False)
_tiles = {"discs": {}, "calls": [], "busy": set(), "fetching": False}

# Set by funnel-gateway.py, which drops a client's own: the request came from
# the public internet, and gets no network aircraft (see the docstring).
PUBLIC_MARKER = "X-FR-Public"
PUBLIC_REFUSAL = {"error": "not available for this view"}

RELAY = os.environ.get("STRATOSCAN_NET_RELAY", "1") != "0"     # tests switch it off

# Altitude bands, in feet. Chosen to separate a horizon problem from a
# sensitivity one: if the low bands are the weak ones the antenna is being
# blocked, and no amount of gain fixes that.
ALT_BANDS = [(0, 2000), (2000, 6000), (6000, 15000), (15000, 99000)]
BRG_BINS = 12           # 30-degree sectors
WINDOW_S = 24 * 3600    # scorecard covers a rolling day

lock = threading.Lock()
# The ring comparison: the last answer and when it came, and the refresh
# running behind it (worker), with the time and reason of the last failure.
_cache = {"at": 0.0, "payload": None, "worker": None, "failed_at": 0.0, "reason": None}
# The scorecard lives in memory and is written at most every FLUSH_INTERVAL,
# plus on shutdown. It used to be rewritten on every upstream fetch (every
# ~15 s, ~4,300 times a day) -- steady SD-card wear for a rolling one-day
# scorecard whose last few minutes are worth nothing after a power cut.
FLUSH_INTERVAL = 600
_store = None
_dirty = False


def band_label(lo, hi):
    return f"{lo}-{hi}" if hi < 99000 else f"{lo}+"


def load_store():
    try:
        with open(STORE_PATH) as f:
            d = json.load(f)
            return d if isinstance(d, dict) else {}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return {}


def save_store(store):
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(store, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, STORE_PATH)   # atomic: a torn scorecard is worse than a stale one


def current():
    """The in-memory scorecard. Caller must hold `lock`."""
    global _store
    if _store is None:
        _store = load_store() or fresh_store()
    return _store


def flush():
    global _dirty
    with lock:
        if not _dirty or _store is None:
            return
        save_store(_store)
        _dirty = False


# Ring questions sent to the relay, logged once an hour, so the effect of
# MIN_UPSTREAM_S can be measured on a unit (#67) rather than assumed.
_ring_asked = {"n": 0, "since": time.time()}


def note_ring_question(now=None):
    now = time.time() if now is None else now
    _ring_asked["n"] += 1
    if now - _ring_asked["since"] >= 3600:
        print(f"network-compare: {_ring_asked['n']} ring questions to the relay in the last hour",
              flush=True)
        _ring_asked.update(n=0, since=now)


def _flusher():
    while True:
        time.sleep(FLUSH_INTERVAL)
        try:
            flush()
        except OSError as e:
            print(f"network-compare: flush failed: {e}", file=sys.stderr, flush=True)


def _shutdown(signum, frame):
    flush()
    sys.exit(0)


def fresh_store():
    return {
        "since": time.time(),
        "samples": 0,
        "heard": 0, "network": 0,
        "alt": {band_label(*b): [0, 0] for b in ALT_BANDS},
        "brg": {str(i): [0, 0] for i in range(BRG_BINS)},
        "age_mine": [], "age_net": [],
    }


def get_json(url, timeout=6, limit=MAX_BODY, deadline_s=LOCAL_DEADLINE_S):
    """JSON from one of this radar's own files, by url, at most `limit` bytes. `timeout` bounds each wait on
    the socket; `deadline_s` the whole answer, which a server trickling a
    few bytes at a time could otherwise drag out for good (#86)."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    end = time.monotonic() + deadline_s
    body = b""
    with urllib.request.urlopen(req, timeout=timeout) as r:
        while len(body) < limit:
            if time.monotonic() > end:
                raise TimeoutError(f"no whole answer in {deadline_s} s")
            chunk = r.read1(min(1 << 16, limit - len(body)))
            if not chunk:
                break
            body += chunk
    return json.loads(body.decode("utf-8", "replace"))


def haversine(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    dp = p2 - p1
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    rng = 3440.065 * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return rng, (math.degrees(math.atan2(y, x)) + 360) % 360


def home():
    """The receiver's position at HOME_DP places, before anything uses it: the
    question to the network, the ring and the bearings (2026-10-26)."""
    d = get_json(LOCAL_RECEIVER, timeout=4)
    return round(float(d["lat"]), HOME_DP), round(float(d["lon"]), HOME_DP)


def median(xs):
    if not xs:
        return None
    s = sorted(xs)
    return round(s[len(s) // 2], 1)


# ---- asking the relay -------------------------------------------------------

class NetworkAway(Exception):
    """The network's aircraft can't be had now; `reason` is one of WORDS."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason if reason in WORDS else "busy"


def relay_on():
    """Whether there is a network to ask: the relay, whose switch is health reports."""
    if not RELAY or heartbeat is None:
        return False
    try:
        return bool(heartbeat.relay_on())
    except Exception:
        return False


def held():
    """Why the relay is not to be asked just now, or None."""
    return _hold["reason"] if time.monotonic() < _hold["until"] else None


def hold(reason, wait=None):
    """Ask nothing for `wait` seconds; returns the error to raise."""
    wait = RELAY_RETRY_S if wait is None else min(max(wait, 1.0), RELAY_RETRY_MAX_S)
    _hold.update(until=time.monotonic() + wait, reason=reason)
    return NetworkAway(reason)


def note_source(said):
    """Keep the name and the credit line the relay gives for its data."""
    for key in ("name", "credit"):
        text = said.get(key) if isinstance(said, dict) else None
        if isinstance(text, str) and 0 < len(text.strip()) <= 200 and text.isprintable():
            _source[key] = text.strip()


def place(lat, lon):
    """A place as the relay is told it: to PLACE_STEP degrees. By way of
    HOME_DP, as home() is, so the ring and a view round the radar never name
    two different places when it lies between them."""
    lat, lon = round(lat, HOME_DP), round(lon, HOME_DP)
    lat = max(-90.0, min(90.0, round(lat / PLACE_STEP) * PLACE_STEP))
    lon = (round(lon / PLACE_STEP) * PLACE_STEP + 180) % 360 - 180
    return lat + 0.0, lon + 0.0                 # never "-0"


def circle(lat, lon, reach):
    """What to ask for so the answer holds everything within `reach` nm of a
    point: (lat, lon, nm) round the rounded place. The slack is always added
    whole: the real distance would tell the relay how far the point is from
    the rounded one (2026-12-11)."""
    return place(lat, lon) + (min(RELAY_MAX_NM, math.ceil(reach + PLACE_SLACK_NM)),)


def relay_aircraft(c, max_age):
    """The relay's answer for a circle, at most `max_age` s old when it can:
    {"ac": [...], "age": s, ...}. Raises NetworkAway, and asks nothing while
    the last refusal's Retry-After runs."""
    if not relay_on():
        raise NetworkAway("off")
    if held():
        raise NetworkAway(held())
    path = f"{AIRCRAFT_PATH}?near={c[0]:g},{c[1]:g},{int(c[2])}&max_age={int(max_age)}"
    try:
        status, raw, headers = heartbeat.relay_fetch("GET", path, timeout=RELAY_TIMEOUT,
                                                     limit=RELAY_MAX_BODY, with_headers=True)
    except (OSError, ValueError, http.client.HTTPException):
        raise hold("unreachable") from None
    try:
        doc = json.loads(raw.decode("utf-8", "replace")) if len(raw) <= RELAY_MAX_BODY else None
    except ValueError:
        doc = None
    if status == 200 and isinstance(doc, dict) and isinstance(doc.get("ac"), list):
        note_source(doc.get("source"))
        return doc
    try:
        wait = float((headers or {}).get("Retry-After"))
    except (TypeError, ValueError):
        wait = None                             # none, or a date, which the relay never sends
    reason = doc.get("reason") if isinstance(doc, dict) else None
    raise hold(reason if reason in ("quota", "unconfigured") else "busy",
               wait if wait is not None and wait == wait else None)


def aged(entries, by):
    """Copies whose seen_pos is as of `by` seconds later."""
    return [dict(a, seen_pos=round(a["seen_pos"] + by, 1))
            if isinstance(a.get("seen_pos"), (int, float)) else a for a in entries]


def compare(lat, lon):
    """One paired sample: what this antenna heard vs what the network has."""
    local = get_json(LOCAL_AIRCRAFT, timeout=4)
    if relay_on() and not held():
        note_ring_question()
    net = relay_aircraft(circle(lat, lon, RADIUS_NM), NETWORK_FRESH_S)

    # Everything the antenna has, not only what is in the ring: the relay's
    # list can be a minute old, and an aircraft that has crossed the ring's
    # edge since is one this antenna heard all the same (2026-12-11).
    mine = {}
    for a in local.get("aircraft", []):
        if "lat" not in a or "lon" not in a:
            continue
        r, b = haversine(lat, lon, a["lat"], a["lon"])
        mine[a["hex"].strip().lower()] = (a, r, b)

    age = net.get("age")
    age = age if isinstance(age, (int, float)) else 0
    theirs = {}
    for a in net["ac"]:
        if not isinstance(a, dict) or a.get("lat") is None or a.get("lon") is None:
            continue
        r, b = haversine(lat, lon, a["lat"], a["lon"])
        if r <= RING_NM:
            if isinstance(a.get("seen_pos"), (int, float)):
                # How fresh the network itself had it, for the scorecard: the
                # relay's copy being shared is not the network being slow.
                a["net_age"] = max(0, a["seen_pos"] - age)
            theirs[str(a.get("hex", "")).strip().lower()] = (a, r, b)

    return mine, theirs


def fold(store, mine, theirs):
    """Fold one paired sample into the rolling scorecard."""
    if time.time() - store.get("since", 0) > WINDOW_S:
        store = fresh_store()

    store["samples"] += 1
    store["network"] += len(theirs)
    store["heard"] += len(set(mine) & set(theirs))

    for hexid, (a, r, b) in theirs.items():
        alt = a.get("alt_baro")
        alt = 0 if alt == "ground" else (alt if isinstance(alt, (int, float)) else None)
        heard = hexid in mine
        if alt is not None:
            for lo, hi in ALT_BANDS:
                if lo <= alt < hi:
                    key = band_label(lo, hi)
                    store["alt"][key][1] += 1
                    if heard:
                        store["alt"][key][0] += 1
                    break
        k = str(int(b // (360 / BRG_BINS)) % BRG_BINS)
        store["brg"][k][1] += 1
        if heard:
            store["brg"][k][0] += 1

    both = set(mine) & set(theirs)
    for h in both:
        am = mine[h][0].get("seen_pos")
        an = theirs[h][0].get("net_age", theirs[h][0].get("seen_pos"))
        if isinstance(am, (int, float)):
            store["age_mine"].append(round(am, 1))
        if isinstance(an, (int, float)):
            store["age_net"].append(round(an, 1))
    # bounded: these are only used for a median
    store["age_mine"] = store["age_mine"][-4000:]
    store["age_net"] = store["age_net"][-4000:]
    return store


def scorecard(store):
    if not store or not store.get("samples"):
        return {"ready": False}
    net = store["network"] or 1
    return {
        "ready": True,
        "since": store["since"],
        "samples": store["samples"],
        "coveragePct": round(100 * store["heard"] / net),
        "heard": store["heard"], "networkTotal": store["network"],
        "byAlt": {k: {"heard": v[0], "total": v[1],
                      "pct": round(100 * v[0] / v[1]) if v[1] else None}
                  for k, v in store["alt"].items()},
        "byBearing": {k: {"heard": v[0], "total": v[1],
                          "pct": round(100 * v[0] / v[1]) if v[1] else None}
                      for k, v in store["brg"].items()},
        "medianAgeMine": median(store["age_mine"]),
        "medianAgeNetwork": median(store["age_net"]),
        "source": _source["name"],
    }


def build_payload():
    lat, lon = home()
    mine, theirs = compare(lat, lon)
    global _store, _dirty
    with lock:
        # fold() may hand back a brand-new store when the day window rolls
        # over, so keep whatever it returns rather than mutating in place.
        _store = fold(current(), mine, theirs)
        _dirty = True
        card = scorecard(_store)

    # Only the aircraft this receiver did NOT hear are worth sending: the
    # page already has its own, and shipping duplicates would invite the
    # display to prefer network data over local, which is the opposite of
    # what this radar is for.
    ghosts = []
    for hexid, (a, r, b) in theirs.items():
        if hexid in mine:
            continue
        # A ghost is keyed by hex for its whole life -- the track that carries
        # its trail, its photo, its owner lookup and its sighting count. The
        # feed occasionally carries a target with a placeholder address rather
        # than a real 24-bit ICAO one, and every such target collapses into a
        # single track: one card on the radar reading "00000000 / SEEN x3",
        # merging unrelated aircraft and attributing a real registered owner
        # to an address that identifies nobody. Drop them rather than show a
        # confident answer assembled from several different airplanes.
        if not ICAO_HEX.fullmatch(hexid or ""):
            continue
        ghosts.append(ghost_entry(hexid, a))
    return {"ac": ghosts, "mine": sum(1 for m in mine.values() if m[1] <= RING_NM), "network": len(theirs),
            "stats": card, "source": _source["name"], "credit": _source["credit"], "at": time.time()}


def ghost_entry(hexid, a):
    """A network aircraft as the page draws it. The panel shows a ghost the
    same fields it shows a local contact, so the same fields have to survive
    this projection. baro_rate is the primary vertical rate for the same
    reason readsb prefers it; geom_rate is the fallback when a transponder
    only reports the GNSS-derived one."""
    return {
        "hex": hexid,
        "flight": (a.get("flight") or "").strip() or None,
        "lat": a.get("lat"), "lon": a.get("lon"),
        "alt": a.get("alt_baro"),
        "gs": a.get("gs"), "track": a.get("track"),
        "seen_pos": a.get("seen_pos"),
        "type": a.get("t"), "reg": a.get("r"),
        "squawk": a.get("squawk"),
        "vrate": a.get("baro_rate") if a.get("baro_rate") is not None
                 else a.get("geom_rate"),
        "emergency": a.get("emergency"),
        "category": a.get("category"),
        # The network's own word on whether the aircraft is hidden (LADD, PIA),
        # as the relay passes it on: the core feed joins it with what this
        # radar knows (#151), so a hidden aircraft is hidden here too.
        "dbFlags": a.get("dbFlags"),
    }


def view_circles(lat, lon, half):
    """Where to ask for a view `half` nm out from its middle, and how far the
    answer reaches: [(lat, lon, nm)], reach. One circle while the view fits
    it, else an n x n grid (n <= 3) covering the middle. The circles depend
    on the rounded middle only (see circle())."""
    if half <= TILE_SINGLE_UP_TO_NM:
        reach = int(max(VIEW_MIN_NM, min(VIEW_MAX_NM, half * 1.3)))
        c = circle(lat, lon, reach)
        # In steps, but never past RELAY_GRID_NM for the step's sake: beyond
        # it the relay needs a fetch of this radar's own.
        top = RELAY_GRID_NM if c[2] <= RELAY_GRID_NM else RELAY_MAX_NM
        return [c[:2] + (min(top, math.ceil(c[2] / TILE_STEP_NM) * TILE_STEP_NM),)], reach
    n = max(2, min(TILE_MAX_N, math.ceil(2 * half / TILE_SPACING_NM)))
    out = []
    lat, lon = place(lat, lon)
    for j in range(n):
        clat = max(-90.0, min(90.0, lat + (j - (n - 1) / 2) * TILE_SPACING_NM / 60))
        # Spaced by its own latitude, not the view's: the rows nearer the
        # equator would otherwise stand too far apart and leave gaps.
        nm_per_deg = 60 * max(0.05, math.cos(math.radians(clat)))
        for i in range(n):
            c = place(clat, lon + (i - (n - 1) / 2) * TILE_SPACING_NM / nm_per_deg) + (RELAY_MAX_NM,)
            if c not in out:                    # near a pole several are one
                out.append(c)
    return out, int(n * TILE_SPACING_NM / 2)


def fetch_circle(c, max_age):
    """One circle's aircraft as the page draws them."""
    entries = []
    for a in relay_aircraft(c, max_age)["ac"]:
        if not isinstance(a, dict) or not isinstance(a.get("lat"), (int, float)) \
                or not isinstance(a.get("lon"), (int, float)):
            continue
        hexid = str(a.get("hex", "")).strip().lower()
        if ICAO_HEX.fullmatch(hexid):
            entries.append(ghost_entry(hexid, a))
    return entries


def _kept(c, now, within):
    """The kept answer for a circle if it is younger than `within`."""
    got = _tiles["discs"].get(c)
    return got if got and now - got[0] < within else None


def around_payload(lat, lon, half, now=None):
    """The network's aircraft over a view `half` nm out from its middle: every
    circle of view_circles() the unit has an answer for, merged by hex -- with
    the ones it is still fetching counted as pending, so the page asks again
    soon and the picture fills in. A circle is fetched again after
    TILE_FRESH_S (TILE_WIDE_FRESH_S in a wide view), and its last answer shown
    TILE_KEEP_S meanwhile. Every one is fetched behind the answer (#86,
    2026-10-26), one stream of questions at a time; a view of one circle waits
    for it at most TILE_WAIT_S, which the relay nearly always beats.

    Nothing to show and nothing coming: NetworkAway when the relay said no,
    None (429) when this radar has asked enough for now."""
    if not relay_on():
        raise NetworkAway("off")
    now = time.time() if now is None else now
    circles, covered = view_circles(lat, lon, half)
    fresh_s = TILE_FRESH_S if len(circles) == 1 else TILE_WIDE_FRESH_S
    with lock:
        if len(circles) == 1 and not _kept(circles[0], now, fresh_s):
            # A fresh circle that already holds this view (it was moved or
            # zoomed a little) saves the question. Judged from the rounded
            # middle, like the questions: one left out would tell as much.
            at = circles[0]
            for c in _tiles["discs"]:
                if _kept(c, now, fresh_s) and haversine(at[0], at[1], c[0], c[1])[0] + covered + PLACE_SLACK_NM <= c[2]:
                    circles = [c]
                    break
        _tiles["calls"] = [t for t in _tiles["calls"] if now - t < TILE_WINDOW_S]
        need = [c for c in circles if not _kept(c, now, fresh_s) and c not in _tiles["busy"]]
        if held() or (_tiles["fetching"] and TILE_IN_THREAD):
            need = []
        need = need[:max(0, TILE_CALLS - len(_tiles["calls"]))]
        _tiles["calls"].extend([now] * len(need))
        _tiles["busy"].update(need)
        if need:
            _tiles["fetching"] = True
    if need and TILE_IN_THREAD:
        worker = threading.Thread(target=_fetch_circles, args=(need, now, fresh_s), daemon=True)
        worker.start()
        if len(circles) == 1:
            worker.join(TILE_WAIT_S)
    elif need:
        _fetch_circles(need, now, fresh_s)
    merged = {}
    answered, oldest = 0, 0.0
    with lock:
        pending = sum(1 for c in circles if c in _tiles["busy"])
        for c in circles:
            got = _kept(c, now, TILE_KEEP_S)
            if got:
                answered += 1
                age = max(0.0, now - got[0])
                oldest = max(oldest, age)
                for e in aged(got[1], age):
                    # Two circles can both have it; the fresher report stands.
                    other = merged.get(e["hex"])
                    if other is None or (e.get("seen_pos") or 0) < (other.get("seen_pos") or 0):
                        merged[e["hex"]] = e
    if not answered and not pending:
        if held():
            raise NetworkAway(held())
        return None
    out = {"ac": [e for e in merged.values() if haversine(lat, lon, e["lat"], e["lon"])[0] <= covered],
           "centre": {"lat": round(round(lat * 20) / 20, 2), "lon": round(round(lon * 20) / 20, 2)},
           "covered": covered, "discs": len(circles), "answered": answered, "pending": pending,
           "partial": answered < len(circles), "source": _source["name"], "credit": _source["credit"],
           "via": "relay", "at": now, "fetched": round(oldest, 1)}
    if held():
        out.update(reason=held(), error=WORDS[held()])
    return out


def _fetch_circles(need, now, max_age):
    """One question at a time, a short pause between them, in the background.
    A circle not answered keeps its last answer or stays missing; the first
    refusal ends the stream, since the next question would get the same."""
    try:
        # A deadline for the whole stream (#86): circles not asked by then stay
        # missing, the answer says partial, and the next look asks for them.
        deadline = time.monotonic() + TILE_DEADLINE_S
        for i, c in enumerate(need):
            if time.monotonic() > deadline:
                break
            if i:
                time.sleep(TILE_PACE_S)
            try:
                entries = fetch_circle(c, max_age)
            except NetworkAway:
                break
            with lock:
                _tiles["busy"].discard(c)       # pending counts only what is still to come
                discs = _tiles["discs"]
                # stamped when it lands (a fake clock in the tests): what "fresh" counts from
                discs[c] = (time.time() if TILE_IN_THREAD else now, entries)
                while len(discs) > TILE_DISCS_KEPT:
                    del discs[min(discs, key=lambda k: discs[k][0])]
    finally:
        with lock:
            _tiles["busy"].difference_update(need)
            _tiles["fetching"] = False


class Handler(http.server.BaseHTTPRequestHandler):
    # A client that connects and then sends nothing (or reads nothing) held a
    # thread for good; now the socket gives up after this many seconds
    # (security review 2026-10-04, item 7).
    timeout = 30
    protocol_version = "HTTP/1.1"

    def version_string(self):
        return "StratoScan"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass        # the page moved on before the answer arrived; not an error here

    def do_GET(self):
        path = self.path.split("?", 1)[0].rstrip("/")
        public = self.headers.get(PUBLIC_MARKER) is not None
        if path == "/network/stats":
            return self._json(200, self._card())
        if path == "/network/around":
            if public:
                return self._json(400, PUBLIC_REFUSAL)      # whatever it asked for
            return self._around()
        if path != "/network":
            return self._json(404, {"error": "not found"})
        if public:
            # The scorecard is this radar's own; the aircraft are not its to publish.
            return self._json(200, {"ac": [], "public": True, **self._card()})
        if not relay_on():
            return self._json(200, {"ac": [], "reason": "off", "error": WORDS["off"], **self._card()})

        now = time.time()
        with lock:
            fresh = _cache["payload"] is not None and now - _cache["at"] < NETWORK_FRESH_S
            worker = _cache["worker"]
            if not fresh and worker is None and now - _cache["failed_at"] >= UPSTREAM_RETRY_S:
                worker = _cache["worker"] = threading.Thread(target=_refresh_network, daemon=True)
                worker.start()
        if not fresh and worker is not None:
            worker.join(NETWORK_WAIT_S)
        with lock:
            cached, at, reason = _cache["payload"], _cache["at"], _cache["reason"]
            pending = _cache["worker"] is not None
        age = max(0.0, time.time() - at)
        if cached is None or (pending and not reason and age >= NETWORK_KEEP_S):
            out = {"error": WORDS.get(reason, "Still asking the public network."), "detail": reason or "still asking"}
            if reason:
                out["reason"] = reason
            if pending:
                out["pending"] = 1
            return self._json(503, out)
        out = dict(cached)
        out["ac"] = aged(cached["ac"], age) if age < NETWORK_KEEP_S else []
        out["fetched"] = round(age, 1)
        if pending:
            out["pending"] = 1          # the fresh one is on its way: ask again soon
        if reason:
            # The relay or the network away: the last scorecard is still
            # useful, and the radar's own data is unaffected either way.
            out.update(stale=True, reason=reason, error=WORDS[reason])
        return self._json(200, out)

    def _card(self):
        with lock:
            return {"stats": scorecard(current()), "source": _source["name"], "credit": _source["credit"]}

    def _around(self):
        q = urllib.parse.parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        try:
            lat = float(q.get("lat", [""])[0]); lon = float(q.get("lon", [""])[0])
            # The view's reach; r, the circle an older caller asks for, is 1.3 times that.
            half = float(q["half"][0]) if "half" in q else float(q.get("r", ["25"])[0]) / 1.3
        except (ValueError, IndexError):
            return self._json(400, {"error": "lat, lon, r and half must be numbers"})
        if not (-90 <= lat <= 90 and -180 <= lon <= 180 and half == half):
            return self._json(400, {"error": "lat or lon out of range"})
        try:
            out = around_payload(lat, lon, min(half, 100000.0))
        except NetworkAway as e:
            return self._json(503, {"error": WORDS[e.reason], "reason": e.reason})
        if out is None:
            return self._json(429, {"error": "asked too often; try again in a few seconds"})
        return self._json(200, out)


def _refresh_network():
    """One refresh of the ring comparison, behind the answers (#86): stored
    when it lands, or the failure noted so the next waits UPSTREAM_RETRY_S."""
    payload = reason = None
    try:
        payload = build_payload()
    except NetworkAway as e:
        reason = e.reason
    except Exception:            # offline or malformed; never the end of refreshing
        reason = "failed"
    with lock:
        if payload is not None:
            _cache.update(at=time.time(), payload=payload, reason=None)
        else:
            _cache.update(failed_at=time.time(), reason=reason)
        _cache["worker"] = None


def main():
    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    threading.Thread(target=_flusher, daemon=True).start()
    srv = http.server.ThreadingHTTPServer(LISTEN, Handler)
    srv.daemon_threads = True
    srv.serve_forever()


if __name__ == "__main__":
    main()
