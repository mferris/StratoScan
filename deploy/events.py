#!/usr/bin/env python3
"""
Unit events: the moments worth telling a paired phone about, decided here on
the unit and sent to the StratoScan relay (relay/), which fans them out to phones.

  emergency       squawk 7500 / 7600 / 7700, at any range; also to each phone within reach
  notable         a listed aircraft (plane-alert-db), a military address or a
                  notable type, within NOTABLE_RADIUS_NM
  low_overhead    within LOW_RADIUS_NM and below LOW_MAX_ALT_FT
  helicopter      a rotorcraft within HELI_RADIUS_NM

The same rules as the kiosk's own alerts (index.html): the neutral notable
labels, military ranges and notable types are copied from it, and
tests/test_events.py fails if the two ever drift apart.

Hidden aircraft (#152). An aircraft whose operator asked the FAA to limit its
tracking data (LADD), or that flies under a privacy address (PIA), raises no
event of any kind: one gate, at the top of the scan. Aircraft in a category
about private people, and government and state transport, raise no notable
event (labels.reason_alerts); a helicopter or a low pass is still reported
for them as for any aircraft. A radar with nowhere to learn who is hidden
holds its notable events and says so once.

Privacy. An event carries the aircraft only: identity, type, altitude, and
its distance from the unit rounded to half a nautical mile with an 8-point
compass direction. Never the unit's location or the aircraft's position; the
relay refuses any event carrying a lat/lon field. What remains is inherent to
the feature -- "a helicopter passed within 2 miles" says roughly where the
unit is to whoever reads it -- which is why the relay keeps events only long
enough to deliver them, and why this is off until the owner pairs a phone.

Nothing here can affect the radar: it only reads readsb's aircraft.json, and
if the relay is unreachable events wait in a small in-memory queue, then
expire. Nothing is written to storage while it runs.

Watch alerts (#157) are a second, separate job, for the phones that proved
they read this radar's own pairing code, or that root named with "watch-alerts
on": see "watch alerts" below and docs/watch-alerts.md.
The flights a phone marks for it are shown on the radar's own screen too (#168).
They run in a thread of their own, so nothing they wait for holds up an
alert above. With them on, two small files are written to storage: when each
accepted phone's last list was made, and never what is in it, and which phones
have proved themselves.

  events.py run       the service loop (stratoscan-events.service)
  events.py status    what is on, what is queued, the last send
  events.py enable    turn events on (pairing a phone does this: pairing.py)
  events.py disable   turn them off
  events.py test      send one synthetic "test" event now
  events.py test-approach   a pretend approach (and its end), to try a phone's Live Activity
  events.py watch-alerts                 whether watch alerts are on, and for how many phones
  events.py watch-alerts on <phone id>   accept that phone's watch lists (root)
  events.py watch-alerts off [phone id]  stop, for one phone or for all (root); a confirmed one must scan again
"""
import base64
import collections
import contextlib
import copy
import ctypes
import fcntl
import gzip
import hmac
import http.server
import importlib.util
import json
import math
import mmap
import os
import pwd
import random
import re
import stat
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.request
import uuid
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from labels import (MILITARY_HEX_RANGES, NOTABLE_TYPES, NOTABLE_LABELS, NOTABLE_GROUPS,  # noqa: E402
                    military_operator, humanize_type, rare_reason, reason_alerts,
                    hidden_flags, flag_source, HIDDEN_MASK, AIRLINES, TypeDb, NotableDb, HiddenDb)
AIRCRAFT_JSON = os.environ.get("STRATOSCAN_AIRCRAFT_JSON", "/run/readsb/aircraft.json")
# The core feed (core-feed.py) knows each flight's route, looked up once there
# (through the StratoScan relay, from Virtual Radar Server's standing data);
# an alert leads with the type and where it is going (#59). Asked
# only while an event is being written, at most every few seconds, and a
# feed that is down just means an alert without a route. Empty: never asked.
CORE_FEED_URL = os.environ.get("STRATOSCAN_CORE_FEED", "http://127.0.0.1:8088/api/aircraft")
RUN_DIR = os.environ.get("STRATOSCAN_EVENTS_RUN", "/run/stratoscan-events")
STATUS = os.path.join(RUN_DIR, "status.json")
# What has been reported recently, so a restart (an update, a reinstall) does
# not report the same pass again. /run: survives a service restart
# (RuntimeDirectoryPreserve=restart), never touches storage.
FIRED = os.path.join(RUN_DIR, "fired.json")

POLL_S = 5
IDLE_POLL_S = 30              # while events are off: only watch for them being turned on
STALE_S = 30                  # ignore aircraft not heard for this long

NOTABLE_RADIUS_NM = 30
LOW_RADIUS_NM = 1.738         # 2 statute miles, the kiosk's nearby-alert radius
LOW_MAX_ALT_FT = 5000
HELI_RADIUS_NM = 3.0

# Per aircraft and kind: one event per pass, not one per poll.
COOLDOWN_S = {"emergency": 30 * 60, "notable": 6 * 3600,
              "low_overhead": 30 * 60, "helicopter": 30 * 60}
COOLDOWN_S["approach"] = 30 * 60
MAX_PER_HOUR = 60             # a floor against a bad table or odd traffic; emergencies exempt

# Approaching aircraft (the phone's Live Activity, roadmap 2.4): a plane that
# qualifies (notable, helicopter or low) and, on its present speed and track,
# will pass within APPROACH_CPA_NM in the next APPROACH_WARN_S. One event
# when predicted, carrying the time to the pass (the phone counts down by
# itself), and one "approach_end" shortly after it.
APPROACH_WARN_S = 180
APPROACH_MIN_S = 20           # closer than this, the ordinary alerts already cover it
APPROACH_CPA_NM = LOW_RADIUS_NM
APPROACH_MIN_GS = 30          # kt; slower than this (hovering, taxiing) a track predicts nothing
APPROACH_END_AFTER_S = 45
# A phone can ask to be told by distance instead (#307): the relay says which
# of these, in statute miles, this radar's phones chose, and each is a rule
# of its own beside the time rule: now within that far, still outside
# APPROACH_CPA_NM, and a close pass predicted within APPROACH_MAX_S (the
# relay takes no longer countdown).
APPROACH_MILES = (5, 10, 20)
APPROACH_MAX_S = 600
NM_PER_MILE = 0.868976

QUEUE_MAX = 50
EXPIRE_S = 15 * 60            # a stale alert is worse than none
BATCH = 20
MIN_SEND_GAP_S = 5            # the relay requires each request's timestamp to advance
BACKOFF_S = (30, 60, 120, 300, 600)
TIMEOUT_S = 10

EMERGENCY_SQUAWKS = {"7500": "hijack", "7600": "radio failure", "7700": "emergency"}
# readsb's own emergency field, from the aircraft's emergency/priority status.
EMERGENCY_STATES = {"general": "emergency", "lifeguard": "medical", "minfuel": "minimum fuel",
                    "nordo": "radio failure", "unlawful": "hijack", "downed": "downed aircraft"}

COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


def _heartbeat():
    """heartbeat.py owns the unit key, the relay URL and request signing."""
    spec = importlib.util.spec_from_file_location("heartbeat", os.path.join(HERE, "heartbeat.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


hb = _heartbeat()
CONFIG = os.path.join(hb.STATE_DIR, "events.json")    # {"enabled": bool}


# ---- settings -----------------------------------------------------------------

def enabled():
    return bool(hb._json(CONFIG).get("enabled"))


def set_enabled(on):
    os.makedirs(hb.STATE_DIR, mode=0o700, exist_ok=True)
    tmp = CONFIG + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"enabled": bool(on)}, f)
    os.replace(tmp, CONFIG)
    if on:
        hb.load_key(create=True)


# ---- what an aircraft is --------------------------------------------------------
# The tables and lookups live in labels.py, the one copy shared with
# core-feed.py, so an alert can't label an aircraft differently from the
# screens. Re-exported here under their old names.

def is_rotorcraft(a, info):
    desc = info.get("desc")
    if desc and len(desc) == 3:
        return desc[0] in "HGT"      # helicopter, gyrocopter, tiltrotor
    return a.get("category") == "A7"


def notable_reason(a, info, notable, people=None, db_flags=0, source=None):
    """(label, operator) for the strongest reason to alert on this aircraft as
    notable, or None. The reasoning is labels.rare_reason, which the core
    feed shares (#77); None too when that reason is not one to alert on
    (labels.reason_alerts: a category about private people, or government and
    state transport), when the aircraft is hidden (`db_flags`), and when
    `source` (labels.flag_source) is "none": a radar that cannot tell who is
    hidden does not single anyone out.

    No alert names a well-known person any more (#155): the names cover only
    categories that never alert, so `people` changes nothing here and the
    detector no longer reads the names."""
    if source == "none":
        return None
    r = rare_reason(a["hex"], info.get("type_code"), notable, people, db_flags=db_flags)
    return (r["label"], r["operator"]) if reason_alerts(r) else None


# ---- detection -----------------------------------------------------------------------

def _alt_ft(a):
    alt = a.get("alt_baro")
    if alt == "ground":
        return 0
    if isinstance(alt, (int, float)):
        return int(alt)
    alt = a.get("alt_geom")
    return int(alt) if isinstance(alt, (int, float)) else None


def closest_approach(a):
    """(seconds until closest, distance then in nm) on the present track, or None.

    Uses readsb's own distance and bearing from the antenna, so it runs only
    here on the unit; nothing positional leaves it.
    """
    d, b, gs, trk = a.get("r_dst"), a.get("r_dir"), a.get("gs"), a.get("track")
    if not all(isinstance(v, (int, float)) for v in (d, b, gs, trk)) or gs < APPROACH_MIN_GS:
        return None
    x, y = d * math.sin(math.radians(b)), d * math.cos(math.radians(b))     # nm east, north
    vx, vy = gs * math.sin(math.radians(trk)) / 3600, gs * math.cos(math.radians(trk)) / 3600
    v2 = vx * vx + vy * vy
    t = -(x * vx + y * vy) / v2
    return t, math.hypot(x + vx * t, y + vy * t)


class Routes:
    """Where each aircraft is going, as the core feed has it: hex -> route text."""

    def __init__(self):
        self.at = 0
        self.by_hex = {}

    def get(self, hex_):
        if not CORE_FEED_URL:
            return None
        now = time.time()
        if now - self.at > 5:
            self.at = now
            try:
                with urllib.request.urlopen(CORE_FEED_URL, timeout=1.5) as r:
                    feed = json.load(r)
                self.by_hex = {
                    x["hex"]: x["route"]["text"]
                    for x in feed.get("aircraft", [])
                    if isinstance(x.get("route"), dict) and x["route"].get("text")
                    and x["route"].get("plausible") is not False
                }
            except Exception:
                pass                       # keep what we had; a route is a nicety
        return self.by_hex.get(hex_)


ROUTES = Routes()


def describe(a, info, now):
    """The aircraft part of an event: identity, type, route, altitude, rounded distance. No position."""
    ev = {"ts": int(now), "hex": a["hex"]}
    route = ROUTES.get(a["hex"])
    if route:
        ev["route"] = str(route)[:60]
    flight = (a.get("flight") or "").strip()
    if flight:
        ev["flight"] = flight[:8]
    for k in ("reg", "type", "type_code"):
        if info.get(k):
            ev[k] = str(info[k])[:40]
    alt = _alt_ft(a)
    if alt is not None:
        ev["alt_ft"] = int(round(alt / 100.0)) * 100
    if isinstance(a.get("r_dst"), (int, float)):
        ev["dist_nm"] = round(a["r_dst"] * 2) / 2
    if isinstance(a.get("r_dir"), (int, float)):
        ev["dir"] = COMPASS[int((a["r_dir"] % 360) / 45 + 0.5) % 8]
    # Which way it's traveling (roadmap 3.4): what the aircraft broadcasts, so
    # nothing about the receiver. Lets the phone say "coming from the SW,
    # heading NE" and draw it.
    if isinstance(a.get("track"), (int, float)):
        ev["trk"] = int(round(a["track"])) % 360
    return ev


# ---- where the phones are (roadmap 2.7) ------------------------------------------
# A phone that asks for alerts about aircraft approaching *it* leaves its
# location at the relay, encrypted to this unit's X25519 "box" key, which
# only this unit can read. The key is derived from the unit's Ed25519
# identity key with HKDF -- a separate key, but one this sandboxed service
# can compute without a key file of its own -- and published to the relay
# signed by that identity, so a phone can check it against the unit id it
# scanned at pairing.
#
# A blob is base64url(ephemeral X25519 public key (32) | nonce (12) |
# ChaCha20-Poly1305 ciphertext and tag); the key is HKDF-SHA256 of the shared
# secret with info "stratoscan-location-v1" + ephemeral key + this unit's box
# key, and the phone's id is the associated data, so a blob can't be passed
# off as another phone's. Inside: {"lat", "lon", "ts"}. Decrypted positions
# stay in memory: never written, never logged, never sent.

BOX_INFO = b"stratoscan-box-v1"
LOCATION_INFO = b"stratoscan-location-v1"
BOX_KEY_CONTEXT = "stratoscan-boxkey-v1:"
LOCATION_POLL_S = 60
# While none of this unit's phones share a location, ask far less often: every
# 60 s was ~1,440 relay requests a day per radar for nothing, most of the
# relay's load. A phone that turns sharing on is picked up within this.
LOCATION_IDLE_POLL_S = 600
# iOS says where the phone is only when it moves, so a still phone is where
# its last position says: kept a week, the relay's limit (2026-12-20; was 6 h).
LOCATION_MAX_AGE_S = 7 * 86400         # older than this, it no longer says where the phone is
# A phone farther than this from the antenna is out of the radar's reach
# (2026-12-20): it gets nothing about where it is, not even an emergency, so
# "Where I am" is silent away from home. readsb's receiver.json says where
# the antenna is; while it says nothing (no location set, or readsb not yet
# up), no phone counts as within reach: silence rather than an alert to a
# phone across the country. Read every five minutes, so a radar set up in a
# new place measures from there soon after.
PHONE_IN_RANGE_NM = 100
RECEIVER_JSON = os.environ.get("STRATOSCAN_RECEIVER_JSON", "/run/readsb/receiver.json")
HOME_EVERY_S = 300


def read_home(path=RECEIVER_JSON):
    """(lat, lon) of the antenna from readsb's receiver.json, or None."""
    try:
        with open(path) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    lat, lon = d.get("lat") if isinstance(d, dict) else None, d.get("lon") if isinstance(d, dict) else None
    if isinstance(lat, (int, float)) and isinstance(lon, (int, float)) and -90 <= lat <= 90 and -180 <= lon <= 180 \
            and not (lat == 0 and lon == 0):
        return float(lat), float(lon)
    return None


def distance_nm(lat1, lon1, lat2, lon2):
    """Great-circle distance in nautical miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 3440.065 * math.asin(min(1.0, math.sqrt(h)))
BOX_PUBLISH_EVERY_S = 24 * 3600


def box_private(ed_key):
    """This unit's X25519 box key, derived from its Ed25519 identity key."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    seed = ed_key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                                serialization.NoEncryption())
    return X25519PrivateKey.from_private_bytes(
        HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=BOX_INFO).derive(seed))


def box_public_raw(box_key):
    from cryptography.hazmat.primitives import serialization
    return box_key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def decrypt_location(box_key, blob, phone):
    """(lat, lon, ts) from one phone's blob, or None if it isn't genuine."""
    import base64
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    try:
        raw = base64.urlsafe_b64decode(blob + "=" * (-len(blob) % 4))
        if len(raw) < 32 + 12 + 16 + 8:
            return None
        eph, nonce, sealed = raw[:32], raw[32:44], raw[44:]
        shared = box_key.exchange(X25519PublicKey.from_public_bytes(eph))
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                   info=LOCATION_INFO + eph + box_public_raw(box_key)).derive(shared)
        d = json.loads(ChaCha20Poly1305(key).decrypt(nonce, sealed, phone.encode()))
        lat, lon, ts = float(d["lat"]), float(d["lon"]), int(d["ts"])
    except (InvalidTag, ValueError, KeyError, TypeError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon, ts


def closest_approach_to(a, lat0, lon0):
    """(now nm, bearing from the point, seconds until closest, nm then) for a
    point that isn't the antenna, from the aircraft's own position and track;
    None without them. Flat-earth: fine within the few miles that matter."""
    lat, lon, gs, trk = a.get("lat"), a.get("lon"), a.get("gs"), a.get("track")
    if not all(isinstance(v, (int, float)) for v in (lat, lon, gs, trk)) or gs < APPROACH_MIN_GS:
        return None
    x = (lon - lon0) * 60 * math.cos(math.radians(lat0))      # nm east of the point
    y = (lat - lat0) * 60                                     # nm north
    vx, vy = gs * math.sin(math.radians(trk)) / 3600, gs * math.cos(math.radians(trk)) / 3600
    v2 = vx * vx + vy * vy
    t = -(x * vx + y * vy) / v2
    return math.hypot(x, y), math.degrees(math.atan2(x, y)) % 360, t, math.hypot(x + vx * t, y + vy * t)


def approach_miles(said):
    """{phone id: statute miles} from the relay's approach_mi; whatever is
    not one of the distances known here is left out."""
    if not isinstance(said, dict):
        return {}
    return {p: mi for p, mi in said.items() if type(mi) is int and mi in APPROACH_MILES}


def approach_due(miles, dist, t, miss):
    """Whether an aircraft `dist` nm off, closest in `t` s at `miss` nm, is an
    approach by the time rule (`miles` 0) or by that distance."""
    if dist <= APPROACH_CPA_NM or miss > APPROACH_CPA_NM or t < APPROACH_MIN_S:
        return False
    if miles:
        return dist <= miles * NM_PER_MILE and t <= APPROACH_MAX_S
    return t <= APPROACH_WARN_S


class Detector:
    def __init__(self, types=None, notable=None, hidden=None):
        self.types = types or TypeDb()
        self.notable = notable or NotableDb()
        self.hidden = hidden if hidden is not None else HiddenDb()
        self.flag_source = None                # labels.flag_source, as of the last scan
        self.fired = {}                        # (hex, kind[, detail]) -> ts
        self.approaching = {}                  # hex -> expected time of the pass, the last of its rules'
        self.approach_mi = {}                  # phone id -> how many miles off its countdown starts (#307)
        self.points = {}                       # phone id -> (lat, lon, ts): opted-in phones within reach
        self.home = None                       # (lat, lon) of the antenna, from receiver.json
        self.approaching_me = {}               # (hex, phone) -> expected time of the pass
        self.sent_times = collections.deque()  # non-emergency events in the last hour

    def save(self, path=FIRED):
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w") as f:
                json.dump([[list(k), t] for k, t in self.fired.items()], f)
            os.replace(tmp, path)
        except OSError:
            pass

    def load(self, path=FIRED, now=None):
        now = now if now is not None else time.time()
        try:
            with open(path) as f:
                rows = json.load(f)
        except (OSError, ValueError):
            return
        horizon = max(COOLDOWN_S.values())
        for k, t in rows if isinstance(rows, list) else []:
            if isinstance(k, list) and isinstance(t, (int, float)) and now - t <= horizon:
                self.fired[tuple(k)] = t

    def _hidden(self, a, info):
        """Whether this aircraft is hidden (LADD or PIA), by its own record,
        the installed database or the radar's list: labels.hidden_flags, as
        the core feed works it out. Read here from readsb's list, not asked
        of the core feed, so a feed that is down hides no fewer aircraft."""
        return hidden_flags(a["hex"], a.get("dbFlags"), info, self.hidden) != 0

    def _notable(self, a, info):
        return notable_reason(a, info, self.notable, source=self.flag_source)

    def _note_flag_source(self):
        """Where the flags come from now; one journal line when that becomes
        "none", and one when it stops being."""
        source = flag_source(self.types, self.hidden)
        if source != self.flag_source:
            if source == "none":
                print("events: no aircraft database and no list of hidden addresses, so this radar cannot "
                      "tell which aircraft are hidden; notable alerts are held until it can", flush=True)
            elif self.flag_source == "none":
                print(f"events: hidden-aircraft flags available again ({source}); notable alerts resume", flush=True)
            self.flag_source = source

    def _due(self, key, kind, now):
        last = self.fired.get(key)
        return last is None or now - last >= COOLDOWN_S[kind]

    def _rate_ok(self, now):
        while self.sent_times and now - self.sent_times[0] > 3600:
            self.sent_times.popleft()
        return len(self.sent_times) < MAX_PER_HOUR

    def _emit(self, out, key, kind, ev, now, counts=True):
        if kind != "emergency" and counts:
            if not self._rate_ok(now):
                return
            self.sent_times.append(now)
        self.fired[key] = now
        ev["kind"] = kind
        out.append(ev)

    def _check_approach(self, out, a, info, dist, alt, now):
        """The time rule, and one rule for each distance a phone chose (#307).
        Each fires once a pass; the relay gives each phone the one it chose."""
        hex_ = a["hex"]
        if dist <= APPROACH_CPA_NM:
            return
        cpa = closest_approach(a)
        if not cpa:
            return
        t, miss = cpa
        rules = sorted(set(self.approach_mi.values()))
        keys = {mi: (hex_, "approach", mi) if mi else (hex_, "approach") for mi in [0] + rules}
        due = [mi for mi, key in keys.items() if approach_due(mi, dist, t, miss) and self._due(key, "approach", now)]
        reason = self._approach_reason(a, info, alt) if due else None
        if not reason:
            return
        for mi in due:
            ev = describe(a, info, now)
            ev["label"] = reason[:60]
            ev["eta_s"] = int(round(t / 10.0)) * 10
            ev["within_mi"] = mi
            ev["rules"] = rules
            # one pass counts once toward the hourly cap, by whichever rule is first
            self._emit(out, keys[mi], "approach", ev, now, counts=hex_ not in self.approaching)
            if self.fired.get(keys[mi]) == now:       # not held back by the hourly cap
                self.approaching[hex_] = max(self.approaching.get(hex_, 0), now + t)

    def _approach_reason(self, a, info, alt):
        why = self._notable(a, info)
        if why:
            return why[0]
        if is_rotorcraft(a, info):
            return "Helicopter"
        if alt is not None and 0 < alt <= LOW_MAX_ALT_FT:
            return "Low overhead"
        return None

    def _check_phone_approaches(self, out, a, info, alt, now):
        """The same rule as the radar's approach, against each phone's
        position, or by the distance that phone chose (#307) in its place.
        `info` is scan's own database lookup, at any distance: the
        reason must never be decided without the type."""
        hex_ = a["hex"]
        for phone, (lat0, lon0, _) in self.points.items():
            if (hex_, phone) in self.approaching_me:
                continue
            cpa = closest_approach_to(a, lat0, lon0)
            if not cpa:
                continue
            dist, _bearing, t, miss = cpa
            if not approach_due(self.approach_mi.get(phone, 0), dist, t, miss):
                continue
            reason = self._approach_reason(a, info, alt)
            key = (hex_, "approach", phone)
            if not reason or not self._due(key, "approach", now):
                continue
            ev = describe(a, info, now)
            # No distance or direction: those would be from the antenna, and
            # from the phone they'd say where it is. Which aircraft, and when.
            ev.pop("dist_nm", None)
            ev.pop("dir", None)
            ev["label"] = reason[:60]
            ev["eta_s"] = int(round(t / 10.0)) * 10
            ev["phone"] = phone
            self._emit(out, key, "approach", ev, now)
            if self.fired.get(key) == now:
                self.approaching_me[(hex_, phone)] = now + t

    def _check_phone_nearby(self, out, a, info, alt, now):
        """The radar's nearby rules -- notable within 30 nm, a helicopter
        within 3 nm, anything low within 2 mi -- measured from each phone's
        position as well as the antenna's (#44). The relay sends each phone
        only what it chose: the radar's, its own, or both."""
        lat, lon = a.get("lat"), a.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            return
        hex_ = a["hex"]
        for phone, (lat0, lon0, _) in self.points.items():
            d = math.hypot((lon - lon0) * 60 * math.cos(math.radians(lat0)), (lat - lat0) * 60)
            if d > NOTABLE_RADIUS_NM:
                continue

            def event(label=None, operator=None):
                ev = describe(a, info, now)
                ev.pop("dist_nm", None)     # from the antenna, and from the phone they'd say where it is
                ev.pop("dir", None)
                ev["phone"] = phone
                if label:
                    ev["label"] = label[:60]
                if operator:
                    ev["operator"] = operator[:60]
                return ev

            key = (hex_, "notable", phone)
            if self._due(key, "notable", now):
                why = self._notable(a, info)
                if why:
                    self._emit(out, key, "notable", event(why[0], why[1]), now)
            if d <= HELI_RADIUS_NM and is_rotorcraft(a, info):
                key = (hex_, "helicopter", phone)
                if self._due(key, "helicopter", now):
                    self._emit(out, key, "helicopter", event(), now)
            elif d <= LOW_RADIUS_NM and alt is not None and 0 < alt <= LOW_MAX_ALT_FT:
                key = (hex_, "low_overhead", phone)
                if self._due(key, "low_overhead", now):
                    self._emit(out, key, "low_overhead", event(), now)

    def set_points(self, points, now=None):
        """Phone positions from the relay, newest wins; stale ones dropped,
        and so are phones beyond the radar's reach: nothing is measured from
        where they are."""
        now = now if now is not None else time.time()
        self.points = {p: v for p, v in points.items()
                       if now - v[2] <= LOCATION_MAX_AGE_S and self.within_reach(v[0], v[1])}

    def within_reach(self, lat, lon):
        if self.home is None:
            return False
        return distance_nm(self.home[0], self.home[1], lat, lon) <= PHONE_IN_RANGE_NM

    def scan(self, doc, now=None):
        """New events for one aircraft.json snapshot."""
        now = now if now is not None else time.time()
        out = []
        self._note_flag_source()
        for a in doc.get("aircraft") or []:
            hex_ = a.get("hex")
            if not isinstance(hex_, str) or hex_.startswith("~"):    # ~ = TIS-B, no real address
                continue
            if not isinstance(a.get("seen"), (int, float)) or a["seen"] > STALE_S:
                continue
            # The one gate for hidden aircraft (#152): nothing below runs for
            # one, so no rule added later can alert on it: not an emergency,
            # not a notable, an approach, a helicopter or a low pass, for the
            # radar or for a phone. It costs a database lookup for every
            # aircraft heard, not only the near ones; TypeDb keeps the last
            # 5,000, as it does for the core feed.
            known = self.types.lookup(hex_)
            if self._hidden(a, known):
                continue
            dist = a.get("r_dst") if isinstance(a.get("r_dst"), (int, float)) else None
            alt = _alt_ft(a)

            squawk = str(a.get("squawk") or "")
            what = EMERGENCY_SQUAWKS.get(squawk) or EMERGENCY_STATES.get(a.get("emergency"))
            if what:
                key = (hex_, "emergency", squawk or a.get("emergency"))
                if self._due(key, "emergency", now):
                    ev = describe(a, known, now)
                    ev["label"] = what
                    if squawk in EMERGENCY_SQUAWKS:
                        ev["squawk"] = squawk
                    self._emit(out, key, "emergency", ev, now)
                # The same, once to each phone within reach: a phone whose
                # alerts are about where it is gets the radar's emergencies
                # only while it is near enough to share its sky (2026-12-20).
                for phone in self.points:
                    pkey = key + (phone,)
                    if self._due(pkey, "emergency", now):
                        pev = describe(a, known, now)
                        pev.pop("dist_nm", None)    # from the antenna, and from the phone they'd say where it is
                        pev.pop("dir", None)
                        pev["label"] = what
                        if squawk in EMERGENCY_SQUAWKS:
                            pev["squawk"] = squawk
                        pev["phone"] = phone
                        self._emit(out, pkey, "emergency", pev, now)

            if dist is None:
                continue
            near_low = dist <= LOW_RADIUS_NM and alt is not None and 0 < alt <= LOW_MAX_ALT_FT
            # What the database knows, at any distance: an approach is
            # worked out beyond NOTABLE_RADIUS_NM, and its reason needs the
            # type (a government type in a military block is not "military").
            info = known

            if dist <= NOTABLE_RADIUS_NM and self._due((hex_, "notable"), "notable", now):
                why = self._notable(a, info)
                if why:
                    ev = describe(a, info, now)
                    ev["label"] = why[0][:60]
                    if why[1]:
                        ev["operator"] = why[1][:60]
                    self._emit(out, (hex_, "notable"), "notable", ev, now)

            self._check_approach(out, a, info, dist, alt, now)
            if self.points:
                self._check_phone_approaches(out, a, known, alt, now)
                self._check_phone_nearby(out, a, known, alt, now)

            # A helicopter nearby is a helicopter event, never also a low one.
            if dist <= HELI_RADIUS_NM and is_rotorcraft(a, info):
                if self._due((hex_, "helicopter"), "helicopter", now):
                    self._emit(out, (hex_, "helicopter"), "helicopter", describe(a, info, now), now)
            elif near_low and self._due((hex_, "low_overhead"), "low_overhead", now):
                self._emit(out, (hex_, "low_overhead"), "low_overhead", describe(a, info, now), now)

        # An approach is over shortly after its predicted pass (or if the plane
        # vanished): tell the phone, which ends the Live Activity.
        for hex_, at in list(self.approaching.items()):
            if now > at + APPROACH_END_AFTER_S:
                del self.approaching[hex_]
                out.append({"kind": "approach_end", "ts": int(now), "hex": hex_})
        for (hex_, phone), at in list(self.approaching_me.items()):
            if now > at + APPROACH_END_AFTER_S:
                del self.approaching_me[(hex_, phone)]
                out.append({"kind": "approach_end", "ts": int(now), "hex": hex_, "phone": phone})

        # forget passes long over, so this never grows without bound
        horizon = max(COOLDOWN_S.values())
        for k in [k for k, t in self.fired.items() if now - t > horizon]:
            del self.fired[k]
        return out


# ---- sending ---------------------------------------------------------------------------

class Sender:
    def __init__(self, post=None):
        self.queue = collections.deque(maxlen=QUEUE_MAX)   # overflow drops the oldest
        self.post = post or self._post
        self.next_try = 0.0
        self.failures = 0
        self.last = None
        self.unpaired = False

    def add(self, events):
        self.queue.extend(events)

    def _post(self, events):
        key = _unit_key()
        if key is None:
            return 0, b"no unit key yet (nothing has paired)"
        body = json.dumps({"v": 1, "events": events}, separators=(",", ":")).encode()
        path = "/v1/events"
        headers = {"Content-Type": "application/json",
                   "User-Agent": "StratoScan-unit/1 (+https://github.com/mferris/StratoScan)"}
        headers.update(hb.sign_headers(key, "POST", path, body))
        req = urllib.request.Request(hb.RELAY_URL.rstrip("/") + path, data=body,
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
                return r.status, r.read(2048)
        except urllib.error.HTTPError as e:
            return e.code, b""
        except Exception as e:
            return None, type(e).__name__.encode()

    def flush(self, now=None):
        """Send what is queued, when allowed. Returns a log line or None."""
        now = now if now is not None else time.time()
        while self.queue and now - self.queue[0]["ts"] > EXPIRE_S:
            self.queue.popleft()
        if not self.queue or now < self.next_try or not hb.RELAY_URL:
            return None
        batch = [self.queue[i] for i in range(min(BATCH, len(self.queue)))]
        status, detail = self.post(batch)
        self.last = {"at": int(now), "status": status, "count": len(batch)}
        if status is not None and 200 <= status < 300:
            for _ in batch:
                self.queue.popleft()
            self.failures = 0
            self.next_try = now + MIN_SEND_GAP_S
            try:
                reply = json.loads(detail or b"{}")
            except ValueError:
                reply = {}
            if reply.get("phones") == 0:
                # The relay stored nothing: no phone is paired any more.
                self.queue.clear()
                self.unpaired = True
                return "no phone is paired with this unit; events off"
            sent = collections.Counter(f"{e['kind']} {e.get('flight') or e['hex']}" for e in batch)
            return "sent " + ", ".join(f"{n} {k}" for k, n in sorted(sent.items()))
        if status in (400, 401, 413):
            # The relay refused these events as such; resending the same
            # ones cannot succeed, and must not block the ones behind them.
            for _ in batch:
                self.queue.popleft()
            self.next_try = now + MIN_SEND_GAP_S
            return f"relay refused {len(batch)} events (HTTP {status})"
        self.next_try = now + BACKOFF_S[min(self.failures, len(BACKOFF_S) - 1)]
        self.failures += 1
        why = f"HTTP {status}" if status else detail.decode(errors="replace")
        return f"send failed ({why}); {len(self.queue)} queued, retrying"


def _unit_key():
    """The unit's signing key, or None before a phone has paired (pairing
    creates it, as root). The service never creates it: it runs as its own
    user with the key readable, not writable (security review 2026-10-04,
    item 1)."""
    return hb.load_key(create=False)


def _relay_request(method, path, payload=None):
    """A signed request to the relay, or None before there is a key."""
    key = _unit_key()
    if key is None:
        return None
    body = b"" if method == "GET" else json.dumps(payload or {}, separators=(",", ":")).encode()
    headers = {"Content-Type": "application/json",
               "User-Agent": "StratoScan-unit/1 (+https://github.com/mferris/StratoScan)"}
    headers.update(hb.sign_headers(key, method, path, body))
    return urllib.request.Request(hb.RELAY_URL.rstrip("/") + path, data=body if method != "GET" else None,
                                  headers=headers, method=method)


def relay_call(method, path, payload=None):
    """(status, parsed JSON or None) from a signed request to the relay."""
    req = _relay_request(method, path, payload)
    if req is None:
        return None, None
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            return r.status, json.loads(r.read(65536) or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return None, None


class PhoneLocations:
    """Publishes this unit's box key, and collects its phones' positions and
    how far out each wants its approach countdown to start (#307)."""

    def __init__(self, call=None):
        self.call = call or relay_call
        self.next_poll = 0.0
        self.next_publish = 0.0
        self.box = None
        self.count = 0

    def _box(self):
        if self.box is None:
            unit = _unit_key()
            if unit is None:
                return None
            self.box = box_private(unit)
        return self.box

    def publish(self):
        import base64
        box, unit = self._box(), _unit_key()
        if box is None or unit is None:
            return None
        key = base64.urlsafe_b64encode(box_public_raw(box)).rstrip(b"=").decode()
        sig = unit.sign((BOX_KEY_CONTEXT + key).encode())
        status, _ = self.call("POST", "/v1/unit/boxkey",
                              {"key": key, "sig": base64.urlsafe_b64encode(sig).rstrip(b"=").decode()})
        return status

    def tick(self, detector, now=None):
        """Poll when due. Returns a log line when something worth saying happened."""
        now = now if now is not None else time.time()
        if not hb.RELAY_URL or now < self.next_poll:
            return None
        self.next_poll = now + LOCATION_POLL_S
        line = None
        if now >= self.next_publish:
            status = self.publish()
            if status == 200:
                self.next_publish = now + BOX_PUBLISH_EVERY_S
            else:
                # an older relay (404) or a network fault: quietly, an hour on
                self.next_publish = self.next_poll = now + 3600
                return None
        status, reply = self.call("GET", "/v1/unit/locations")
        if status != 200 or not isinstance(reply, dict):
            self.next_poll = now + (3600 if status == 404 else 300)
            return None
        detector.approach_mi = approach_miles(reply.get("approach_mi"))
        rows = reply.get("locations") or []
        if not rows:
            self.next_poll = now + LOCATION_IDLE_POLL_S
        points = {}
        box = self._box()
        for row in rows:
            if box is None:
                break
            if not isinstance(row, dict) or not isinstance(row.get("phone"), str) or not isinstance(row.get("blob"), str):
                continue
            fix = decrypt_location(box, row["blob"], row["phone"])
            if fix:
                points[row["phone"]] = fix
        detector.set_points(points, now)
        if len(detector.points) != self.count:
            # how many, never where
            line = f"watching for approaches to {len(detector.points)} phone(s) as well as the radar"
            self.count = len(detector.points)
        return line


# ---- watch alerts (#157) -----------------------------------------------------------
# A phone may leave a sealed list of the flights and aircraft its owner
# watches, for this radar alone. The radar runs the watch rules
# (watchrules.py, docs/watch-rules.md) on what its own antenna hears and
# seals an alert back (watchbox.py). The relay carries both and opens
# neither; relay/README.md, "Watch alerts", is the contract.
#
# Only for a phone that has proved it read this radar's own pairing code ("who
# paired", below), or that root named in WATCH_SWITCH by the id on the phone's
# own screen. A list from any other phone is refused, however well it is
# signed: the relay, which says who is paired, could name a phone of its own.
#
# WatchLists  fetches the lists, decides which to believe, and holds them
# WatchEngine runs the rules on them and sends what they raise
#
# What is held is a person's flights. It is kept in memory and in WATCH_COPY
# (/run, 0600: it survives a restart of the service, not of the radar), both
# kept out of swap (stay_in_memory), and goes when the phone's list goes. On
# storage there is WATCH_SEEN: per
# phone, when its last list was made and whether that list is over, for seven
# days, so that a list the phone deleted cannot be brought back. Only counts
# are ever logged.

WATCH_SWITCH = os.path.join(hb.STATE_DIR, "watch-alerts.json")   # {"enabled": true, "phones": [id]}
WATCH_COPY = os.path.join(RUN_DIR, "watches.json")
WATCH_SEEN = os.path.join(os.environ.get("STRATOSCAN_EVENTS_STATE", "/var/lib/stratoscan-events"), "seen.json")

WATCH_POLL_S = 120                    # while an accepted phone has a list
WATCH_IDLE_POLL_S = 120              # a first flight to show must not take ten minutes to appear (#168)
WATCH_NOBODY_POLL_S = 600            # no phone accepted: a list is only looked at for its proof
WATCH_OFF_POLL_S = 3600               # after a 404: switched off, or an older relay
WATCH_FAILED_POLL_S = 300
WATCH_REPLY_MAX = 262144
WATCH_ERROR_MAX = 2048
WATCH_LIFE_S = 7 * 86400
WATCH_AHEAD_S = 600                   # how far a phone's clock may be ahead of this one
WATCH_MOST = 20                       # watches in a list
WATCH_QUEUE_MAX = 20                  # alerts waiting, per phone
WATCH_RETRY_S = (5, 30, 60, 120, 300)
WATCH_TRIES = 3                       # times one alert may find the list changed
WATCH_LIVE_S = 300                    # the receiver heard without a gap, before silence means anything
WATCH_GAP_S = 60                      # a gap, or a feed too old to use
WATCH_SAME_S = 60                     # a phone's last position this much later is still the one heard here
WATCH_HOME_NM = 30                    # a destination this near the antenna is "home"
WATCH_TEST_S = 7200
# An alert older than this is not sent: it would no longer be news.
WATCH_TOO_OLD_S = {"took_off": 1800, "landed": 6 * 3600}
WATCH_TOO_OLD_ELSE_S = 900
WATCH_FEED_MAX = 16 << 20
WATCH_NM = (1, 50)
RE_PHONE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
RE_UUID = re.compile(r"[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z")
RE_ADDRESS = re.compile(r"[0-9A-Fa-f]{6}\Z")
# What belongs to the aircraft of a watch, and so to whoever heard it last;
# the rest of `matched` is always the phone's.
WATCH_AIRCRAFT_KEYS = ("hex", "reg", "callsign", "state", "firstMatchedAt", "lastSeenAt", "landedAt", "last",
                       "airborneAt", "awaySince", "elsewhere", "over", "nearAt", "visit")
WATCH_STATES = ("waiting", "airborne", "estimated", "approach", "landed", "probably_landed", "lost")
WATCH_MOMENTS = ("took_off", "heard", "near", "approach", "landed")


def _watch_modules():
    """(watchrules, watchbox), or None on a radar that does not have them:
    an update installs only the files its updater already knows."""
    try:
        import watchbox
        import watchrules
        return watchrules, watchbox
    except ImportError:
        return None


def _write_private(path, text, mode=0o600, lasting=False, owner=None):
    """Replace a file whole. `lasting`: on storage, and there after a power cut.
    `owner`: root gives it to that user, before it is there to be read."""
    tmp = path + ".tmp"
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        os.fchmod(f.fileno(), mode)
        if owner is not None:
            with contextlib.suppress(PermissionError):      # not root: a test
                os.fchown(f.fileno(), owner, 0)
        f.write(text)
        if lasting:
            f.flush()
            os.fsync(f.fileno())
    os.replace(tmp, path)
    if lasting:
        d = os.open(os.path.dirname(path), os.O_RDONLY)
        try:
            os.fsync(d)
        finally:
            os.close(d)


def _remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def stay_in_memory():
    """Keep this process out of swap, which on a radar can be a file on the
    card: whether it is so. What it holds from then on, and the files it maps
    (WatchLists.save), are never written out. The unit file gives it the right
    (LimitMEMLOCK); its MemorySwapMax says the same, but does nothing where the
    system runs without memory accounting, as Raspberry Pi OS does unless told."""
    if sys.platform != "linux":
        return True                     # not a radar
    try:
        # MCL_CURRENT | MCL_FUTURE | MCL_ONFAULT: what is used, not all that is reserved.
        return ctypes.CDLL(None, use_errno=True).mlockall(1 | 2 | 4) == 0
    except (OSError, AttributeError):
        return False


def _waiting(until, now):
    """Whether `until` is still to come. A time further off than any wait
    here is a clock that was set back, not a wait."""
    return now < until <= now + WATCH_OFF_POLL_S


def named_phones():
    """The phones root named: none is off, and so is a file that is missing,
    unreadable or not what it should be."""
    d = hb._json(WATCH_SWITCH)
    if not isinstance(d, dict) or d.get("enabled") is not True or not isinstance(d.get("phones"), list):
        return frozenset()
    return frozenset(p for p in d["phones"] if isinstance(p, str) and RE_PHONE.match(p))


def watch_phones():
    """The phones whose lists this radar accepts."""
    return named_phones() | proved_phones()


def set_watch_phones(phones):
    """Root's: write the switch file, for the service to read and not write."""
    if not phones:
        _remove(WATCH_SWITCH)
        return
    os.makedirs(hb.STATE_DIR, mode=0o700, exist_ok=True)
    _write_private(WATCH_SWITCH, json.dumps({"enabled": True, "phones": sorted(phones)}), mode=0o640, lasting=True)
    try:
        os.chown(WATCH_SWITCH, 0, hb.grp.getgrnam(hb.STATE_GROUP).gr_gid)
    except (KeyError, PermissionError):
        pass        # no such group (the service runs as root there), or not root


def unname_phones(phone=None):
    """Root's: a phone is unpaired here, or all are: out of the switch file too."""
    if os.path.exists(WATCH_SWITCH):
        named = named_phones()
        if phone is None or phone in named:
            set_watch_phones(named - {phone} if phone is not None else ())


def forget_watches():
    """For a factory reset: the accepted phones, their lists, the note of when
    those were made, and what was added at the screen, all the last owner's.
    True if any of it stayed."""
    paths = [p + end for p in (WATCH_SWITCH, WATCH_COPY, WATCH_SEEN, SHOWN_AWAY, SHOWN_OWN, SAVED_OWN, PAIR_KEYS, PAIR_PROVED)
             for end in ("", ".tmp")]
    for path in paths:
        try:
            _remove(path)
        except OSError:
            pass
    return any(os.path.lexists(p) for p in paths)


# ---- who paired --------------------------------------------------------------------
# The relay says which phones are paired, and could say so of one of its own.
# So the radar's pairing code holds a second secret, 128 random bits that no
# part of the relay's work needs and that is never sent there (pairing.py). A
# phone shows it has read it by a proof inside its sealed list (watchbox.py,
# pair_proof), which the relay can't open, make, or use for another phone.
#
# Two files, each with one writer:
#   PAIR_KEYS    root's (setupd, through pairing.py): the keys given out, by a
#                random name. This service may read it, being the one that
#                checks the proofs, and can't change it: the directory is
#                root's, and its sandbox has it read-only.
#   PAIR_PROVED  this service's: which phone proved which key, and the names
#                of keys that are used up.
# A phone counts only while the key it proved is still in root's file. So
# taking a key out there is all it takes to forget a phone, and nothing this
# service could write brings one back. One key is good for one phone.

PAIR_KEYS = os.path.join(hb.STATE_DIR, "pair-keys.json")
PAIR_PROVED = os.path.join(os.path.dirname(WATCH_SEEN), "proved.json")
PAIR_USER = "stratoscan-events"
PAIR_FILE_MAX = 65536
PAIR_KEYS_MOST = 20                   # not used yet, and used: of each the newest
PAIR_BARRED_MOST = 20                 # phones one key is no good to
# A phone may pair long before the relay lets it leave a list.
PAIR_KEY_LIFE_S = 365 * 86400
PAIR_CODE_S = 900                     # a pairing code, ten minutes, may still be open
PAIR_FRESH_S = 3600                   # after a code was shown a list may come any minute
PAIR_LOOKS_MOST = 10                  # lists opened for their proof, in one go
PAIR_ASK_S = 6 * 3600                 # how often a phone without a list is asked about
PAIR_TELL_S, PAIR_TELL_AGAIN_S = 60, 300
RE_KEY_NAME = re.compile(r"[0-9a-f]{16}\Z")


def _read_plain(path):
    """The JSON of a small plain file, or None. Root reads this service's file
    with it, and follows no link and waits for no pipe there."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(PAIR_FILE_MAX + 1) if stat.S_ISREG(os.fstat(f.fileno()).st_mode) else b""
        return json.loads(raw) if len(raw) <= PAIR_FILE_MAX else None
    except (OSError, ValueError, RecursionError):
        return None


def _phone_ids(v):
    if not isinstance(v, list) or len(v) > PAIR_BARRED_MOST or not all(isinstance(p, str) and RE_PHONE.match(p) for p in v):
        raise ValueError("not phones")
    return v


def _pair_keys():
    """({name: {"k", "at", "not": phones it is no good to}}, the phones the relay last listed)."""
    d = _read_plain(PAIR_KEYS)
    d = d if isinstance(d, dict) else {}
    keys = {}
    for name, e in (d["keys"].items() if isinstance(d.get("keys"), dict) else ()):
        try:
            if RE_KEY_NAME.match(name):
                keys[name] = _fields(e, {"k": _raw_key(16), "at": _time, "not": _phone_ids}, ("k", "at"))
        except (ValueError, TypeError):
            pass
    phones = d.get("phones")
    return keys, {p for p in (phones if isinstance(phones, list) else ()) if isinstance(p, str) and RE_PHONE.match(p)}


def _pair_proved():
    """({phone: the name of the key it proved}, the names of used-up keys)."""
    d = _read_plain(PAIR_PROVED)
    d = d if isinstance(d, dict) else {}
    phones, used = d.get("phones"), d.get("used")
    return ({p: n for p, n in (phones.items() if isinstance(phones, dict) else ())
             if RE_PHONE.match(p) and isinstance(n, str) and RE_KEY_NAME.match(n)},
            {n for n in (used if isinstance(used, list) else ()) if isinstance(n, str)})


def proved_phones():
    """The phones that proved a key root has not taken back since."""
    phones, _ = _pair_proved()
    keys = _pair_keys()[0] if phones else {}
    return frozenset(p for p, name in phones.items() if name in keys and p not in keys[name].get("not", ()))


def _unused(keys, now):
    """Of the keys, those a phone can still prove."""
    phones, used = _pair_proved()
    used |= set(phones.values())
    return {n: e for n, e in keys.items() if n not in used and now - e["at"] <= PAIR_KEY_LIFE_S}


def _newest(keys):
    return dict(sorted(keys.items(), key=lambda x: x[1]["at"])[-PAIR_KEYS_MOST:])


@contextlib.contextmanager
def _changing_pair_keys():
    """Root's: (keys, phones) to change in place. If it can't be written, the
    whole file goes, and each phone scans the code again."""
    os.makedirs(hb.STATE_DIR, mode=0o700, exist_ok=True)
    fd = os.open(PAIR_KEYS + ".lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        keys, phones = _pair_keys()
        was = (dict(keys), set(phones))
        yield keys, phones
        unused, proved = _unused(keys, int(time.time())), set(_pair_proved()[0].values())
        kept = {**_newest(unused), **_newest({n: e for n, e in keys.items() if n in proved})}
        if (kept, phones) == was:
            return
        try:
            owner = pwd.getpwnam(PAIR_USER).pw_uid
        except KeyError:
            owner = None                # the service runs as root there
        try:
            _write_private(PAIR_KEYS, json.dumps({"v": 1, "keys": kept, "phones": sorted(phones)}), lasting=True, owner=owner)
        except OSError:
            _remove(PAIR_KEYS)
            raise
    finally:
        os.close(fd)


def issue_pair_key(k=None):
    """Root's: a key for one pairing code, or the one a phone setting this
    radar up made and handed over itself. (its name, the key)"""
    k = hb.b64url(os.urandom(16)) if k is None else _raw_key(16)(k)
    with _changing_pair_keys() as (keys, _):
        name = next((n for n, e in keys.items() if e["k"] == k), None)
        if name is None:
            name = os.urandom(8).hex()
        keys[name] = {**keys.get(name, {}), "k": k, "at": int(time.time())}      # its code is open from now
    return name, k


def drop_pair_key(name):
    """Root's: a code was withdrawn, or ran out, before a phone used it."""
    with _changing_pair_keys() as (keys, _):
        if name not in _pair_proved()[0].values():
            keys.pop(name, None)


def forget_pair_keys(phone=None, showing=None):
    """Root's: a phone is unpaired here, or all are. The key it proved goes,
    and every unused one, as it can't be told whose those are. But one given
    out in the last minutes may be that of the phone taking this one's place:
    it stays, and is no good to the one unpaired. `showing` is the key of the
    code on the screen now, which that phone may scan too."""
    if not os.path.isdir(hb.STATE_DIR) or phone is not None and not RE_PHONE.match(phone):
        return
    try:
        with _changing_pair_keys() as (keys, phones):
            proved = _pair_proved()[0] if phone is not None else {}
            mine = proved.pop(phone, None)
            others = set(proved.values()) - {mine}
            now = time.time()
            recent = {n for n, e in _unused(keys, now).items() if phone is not None and now - e["at"] <= PAIR_CODE_S}
            for n in [n for n in keys if n not in others]:
                barred = {*keys[n].get("not", ()), phone}
                if n not in recent or len(barred) > PAIR_BARRED_MOST:
                    del keys[n]
                elif n != showing:
                    keys[n] = {**keys[n], "not": sorted(barred)}
            phones.intersection_update(phones - {phone} if phone is not None else ())
    except OSError:
        if os.path.exists(PAIR_KEYS):   # gone whole, it forgets them too
            raise
    if phone is None:
        _remove(PAIR_PROVED)


def note_pair_phones(listed):
    """Root's: the phones the relay lists as paired now. One that is no longer
    among them unpaired itself, and is forgotten as above; but not a key given
    out in the last minutes, which is the one of a code still open."""
    listed, now = {p for p in listed if isinstance(p, str) and RE_PHONE.match(p)}, time.time()
    with _changing_pair_keys() as (keys, phones):
        proved = _pair_proved()[0]
        if phones - listed or proved.keys() - listed:
            stay = {n for p, n in proved.items() if p in listed}
            for n in [n for n, e in keys.items() if n not in stay and (n in proved.values() or now - e["at"] > PAIR_CODE_S)]:
                del keys[n]
        phones.clear()
        phones.update(listed)


def watch_alerts_command(args):
    phones = named_phones()
    try:
        for path in (WATCH_SWITCH, PAIR_KEYS):
            if os.path.exists(path) or not os.access(hb.STATE_DIR, os.X_OK) and os.path.isdir(hb.STATE_DIR):
                open(path).close()              # to say "off" of a file that can't be read would be wrong
        if args[:1] == ["on"] and len(args) == 2:
            # A whole Ed25519 public key, spelled the one way: anything else is a slip in copying it.
            if not RE_PHONE.match(args[1]) or hb.b64url(base64.urlsafe_b64decode(args[1] + "=")) != args[1]:
                print("that is not a phone's id: copy the 43 characters from the app", file=sys.stderr)
                return 2
            phones = phones | {args[1]}
            set_watch_phones(phones)
            if not os.path.isdir(os.path.dirname(WATCH_SEEN)):
                print("note: this radar's events service is from before watch alerts and will accept no list "
                      "until the installer has been run again")
        elif args[:1] == ["off"] and len(args) <= 2:
            phones = phones - {args[1]} if len(args) == 2 else frozenset()
            set_watch_phones(phones)
            forget_pair_keys(args[1] if len(args) == 2 else None)
            if not watch_phones():
                _remove(WATCH_COPY)
        elif args and args != ["status"]:
            print("usage: events.py watch-alerts [on PHONE-ID | off [PHONE-ID]]", file=sys.stderr)
            return 2
    except PermissionError:
        print("this needs root", file=sys.stderr)
        return 1
    phones = watch_phones()
    print(f"watch alerts: on for {len(phones)} phone(s)" if phones else "watch alerts: off")
    return 0


def _read_by(r, most, deadline):
    """Up to `most` bytes of an answer, or an error once it has taken too long:
    the timeout is for one wait, and an answer can come a byte at a time."""
    parts, size = [], 0
    while size < most:
        part = r.read1(most - size)
        if not part:
            break
        parts.append(part)
        size += len(part)
        if time.monotonic() > deadline:
            raise TimeoutError
    return b"".join(parts)


def watch_call(method, path, payload=None):
    """(status, parsed JSON or None), like relay_call, but it reads as much as
    the lists take, and an error's body too: its `reason` says what to do."""
    req = _relay_request(method, path, payload)
    if req is None:
        return None, None
    deadline = time.monotonic() + 3 * TIMEOUT_S
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            status, raw = r.status, _read_by(r, WATCH_REPLY_MAX + 1, deadline)
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            raw = _read_by(e, WATCH_ERROR_MAX, deadline)
        except Exception:
            raw = b""
    except Exception:
        return None, None
    try:
        return status, json.loads(raw) if len(raw) <= WATCH_REPLY_MAX else None
    except (ValueError, RecursionError):
        return status, None


# ---- a list's shape. All or nothing: one thing wrong and none of it is used. Every
# reader takes what is known and leaves the rest out; ValueError for what is wrong.

def _whole(v, low, high):
    if type(v) is not int or not low <= v <= high:
        raise ValueError("not a whole number in range")
    return v


def _number(v, low, high):
    if type(v) not in (int, float) or not low <= v <= high:     # False for a NaN and past either infinity
        raise ValueError("not a number in range")
    return v


def _text(v, most=40):
    if not isinstance(v, str) or len(v) > most:
        raise ValueError("not a short text")
    return v


def _flag(v):
    if not isinstance(v, bool):
        raise ValueError("not true or false")
    return v


def _one_of(*known):
    def read(v):
        if not isinstance(v, str) or v not in known:
            raise ValueError("not a known word")
        return v
    return read


def _matching(pattern):
    def read(v):
        if not isinstance(v, str) or not pattern.match(v):
            raise ValueError("not in its form")
        return v
    return read


def _listed(read, most):
    def each(v):
        if not isinstance(v, list) or len(v) > most:
            raise ValueError("not a list, or too long")
        return [read(x) for x in v]
    return each


def _fields(d, readers, need=()):
    """The known fields of an object, each read. A null is a missing one."""
    if not isinstance(d, dict):
        raise ValueError("not an object")
    out = {k: read(d[k]) for k, read in readers.items() if d.get(k) is not None}
    if any(k not in out for k in need):
        raise ValueError("a field is missing")
    return out


def _time(v):
    return _whole(v, 1, 99_999_999_999)


def _address(v):
    return _matching(RE_ADDRESS)(v).lower()


def _place_on_earth(v):
    if not isinstance(v, list) or len(v) != 2:
        raise ValueError("not a place")
    return [_number(v[0], -90, 90), _number(v[1], -180, 180)]


def _raw_key(size):
    """base64url for `size` bytes, spelled the one way."""
    def read(v):
        if hb.b64url(base64.urlsafe_b64decode(_text(v, 64) + "=" * (-len(v) % 4))) != v or len(v) != (size * 4 + 2) // 3:
            raise ValueError("not a key")
        return v
    return read


def _secret(v):
    if len(base64.b64decode(_text(v, 44), validate=True)) != 32:
        raise ValueError("not a secret")
    return v


_FIRED = {"moment": _one_of(*WATCH_MOMENTS), "at": _time, "certain": _flag, "timeEstimated": _flag,
          "etaS": lambda v: _whole(v, 0, 10 ** 7), "visit": lambda v: _whole(v, 0, 10 ** 9)}
_LAST = {"lat": lambda v: _number(v, -90, 90), "lon": lambda v: _number(v, -180, 180),
         "altFt": lambda v: _number(v, -10 ** 6, 10 ** 6), "ground": _flag, "gs": lambda v: _number(v, 0, 10 ** 5),
         "track": lambda v: _number(v, -360, 360), "vrate": lambda v: _number(v, -10 ** 6, 10 ** 6),
         "callsign": _text, "at": _time, "antenna": _flag}
_MATCHED = {"hex": _address, "reg": _text, "callsign": _text, "origin": _text, "destination": _text,
            "originPos": _place_on_earth, "destinationPos": _place_on_earth, "routeUnconfirmed": _flag,
            "confirmed": _flag, "rejected": _listed(_address, 100), "state": _one_of(*WATCH_STATES),
            "firstMatchedAt": _time, "lastSeenAt": _time, "landedAt": _time,
            "last": lambda v: _fields(v, _LAST, ("lat", "lon", "ground", "at", "antenna")),
            "airborneAt": _time, "awaySince": _time, "elsewhere": _flag, "over": _flag, "nearAt": _time,
            "visit": lambda v: _whole(v, 0, 10 ** 9),
            "fired": _listed(lambda v: _fields(v, _FIRED, ("moment", "at")), 20)}
_TARGET = {"kind": _one_of("flight", "aircraft"), "number": _text, "date": _text,
           "dateIs": _one_of("departure", "arrival"), "callsign": _text, "hex": _address, "reg": _text}
_PLACE = {"kind": _one_of("radar", "me"), "nm": lambda v: _number(v, 0, 10 ** 9)}
# The airline's departure and arrival, and when they must be gone from here.
_SCHEDULE = {"from": lambda v: _fields(v, {"sched": _time}, ("sched",)), "to": lambda v: _fields(v, {"sched": _time}, ("sched",)),
             "until": _time}
_WATCH = {"id": _matching(RE_UUID), "created": _time, "expires": _time,
          "target": lambda v: _fields(v, _TARGET, ("kind",)), "place": lambda v: _fields(v, _PLACE, ("kind",)),
          "moments": _listed(_one_of(*WATCH_MOMENTS), len(WATCH_MOMENTS)), "secret": _secret,
          "matched": lambda v: _fields(v, _MATCHED), "schedule": lambda v: _fields(v, _SCHEDULE, ("from", "to", "until")),
          "show": _flag,                # whether this radar's screen may show it, a flight or an aircraft: missing is no
          "own": _matching(RE_UUID)}    # it follows this flight, added at this radar's screen
_LIST = {"at": _time, "until": _time, "alert": lambda v: _fields(v, {"pub": _raw_key(32), "auth": _raw_key(32)}, ("pub", "auth")),
         "test": lambda v: _fields(v, {"key": _raw_key(16), "at": _time}, ("key", "at")),
         # Flights added at this radar's screen that the person took off on the
         # phone. Even when empty it says that the app shows such flights.
         "gone": _listed(_matching(RE_UUID), 40),
         # Aircraft and types saved at this radar's screen that this phone wants
         # to be told of: `own` is the radar's id for it, and what it is stays the
         # radar's to say. Beside the watches, where an older radar passes it over.
         # Even when empty it says that the app shows what was saved here.
         "nears": _listed(lambda v: _fields(v, {"id": _matching(RE_UUID), "own": _matching(RE_UUID), "secret": _secret}, ("id", "own", "secret")),
                          WATCH_MOST)}


def _clean_watch(v):
    w = _fields(v, _WATCH, ("id", "created", "target", "moments", "secret"))
    m = w.get("matched") or {}
    if w["target"]["kind"] == "flight":
        w.pop("place", None)
    else:
        w.pop("schedule", None)
        w.pop("own", None)
        if "hex" not in w["target"] or "place" not in w:
            raise ValueError("an aircraft without an address or a place")
        place = w["place"]
        if place["kind"] == "me":
            place.pop("nm", None)            # how near to the person is never said, nor used if it is
        elif "nm" in place:
            place["nm"] = min(max(place["nm"], WATCH_NM[0]), WATCH_NM[1])
        # An entry without a visit was made on the phone by an alert. The phone
        # takes it that the radar has listened ever since; this radar cannot
        # know that (watch rules, section 6).
        if "fired" in m:
            m["fired"] = [f for f in m["fired"] if f["moment"] != "near" or "visit" in f]
    return w


def clean_list(d):
    """An opened list with its known fields alone, or None when anything in it
    is not as it should be. Its dates are the caller's to judge."""
    try:
        out = _fields(d, _LIST, ("at", "until", "alert"))
        watches = d.get("watches")
        if not isinstance(watches, list) or len(watches) > WATCH_MOST:
            raise ValueError("too many watches")
        out["watches"] = [_clean_watch(w) for w in watches]
        nears = out.get("nears", [])
        if len({w["id"].lower() for w in out["watches"] + nears}) != len(watches) + len(nears):
            raise ValueError("two of one id")
        return out
    except (ValueError, TypeError, OverflowError, RecursionError):
        return None


def _last_heard(watch):
    m = watch.get("matched") or {}
    return m.get("nearAt" if watch["target"]["kind"] == "aircraft" else "lastSeenAt") or 0


def merge_watch(mine, new):
    """A watch from a newer list, with what this radar has worked out for the
    one it held. What the person chose is always the phone's; of one aircraft,
    whoever heard it last says how it is, and a moment either has told counts."""
    if mine is None or mine["secret"] != new["secret"] or mine["target"]["kind"] != new["target"]["kind"]:
        return new
    a, b = mine.get("matched") or {}, new.get("matched") or {}
    if new["target"]["kind"] == "aircraft":
        if mine["target"]["hex"] != new["target"]["hex"]:
            return new
    elif not a.get("hex") or a["hex"] in (b.get("rejected") or []) or b.get("hex") not in (None, a["hex"]):
        return new
    if new["target"]["kind"] == "flight" and not b.get("hex") or _last_heard(mine) >= _last_heard(new):
        side, other = a, b
        m = {k: v for k, v in b.items() if k not in WATCH_AIRCRAFT_KEYS}
        m.update({k: a[k] for k in WATCH_AIRCRAFT_KEYS if k in a})
    else:
        side, other, m = b, a, dict(b)
    fired = {}
    for f in (other.get("fired") or []) + (side.get("fired") or []):
        had = fired.get(f["moment"])
        if had is None or (f["at"] >= had["at"] if f["moment"] == "near" else not (had.get("certain") and not f.get("certain"))):
            fired[f["moment"]] = f
    m.pop("fired", None)
    if fired:
        m["fired"] = sorted(fired.values(), key=lambda f: WATCH_MOMENTS.index(f["moment"]))
    out = dict(new)
    out["matched"] = m
    return out


class WatchMarks:
    """When each phone's last accepted list was made, and whether that list is
    over: {phone: {"at", "closed"}}, on storage. A list no newer than its
    phone's mark is an old one, whoever hands it over."""

    def __init__(self):
        self.marks = None               # not read yet, or it can't be
        self.dirty = False

    def ready(self):
        if self.marks is None:
            try:
                with open(WATCH_SEEN) as f:
                    d = json.load(f)
            except (FileNotFoundError, ValueError, RecursionError):
                d = {}
            except OSError:
                return False
            self.marks = {p: {"at": m["at"], "closed": m.get("closed") is True}
                          for p, m in (d.items() if isinstance(d, dict) else ())
                          if RE_PHONE.match(p) and isinstance(m, dict) and type(m.get("at")) is int}
        return True

    def save(self, marks=None):
        """Whether they are on storage as given."""
        marks = self.marks if marks is None else marks
        try:
            if marks:
                _write_private(WATCH_SEEN, json.dumps(marks, separators=(",", ":")), lasting=True)
            else:
                _remove(WATCH_SEEN)
        except OSError:
            return False
        self.marks, self.dirty = marks, False
        return True

    def allows(self, phone, at):
        m = self.marks.get(phone)
        return m is None or at > m["at"] or (at == m["at"] and not m["closed"])

    def note(self, phone, at):
        """The mark for a list about to be held. False, and it must not be,
        when that cannot be written down."""
        if self.marks.get(phone) == {"at": at, "closed": False}:
            return True
        return self.save({**self.marks, phone: {"at": at, "closed": False}})

    def close_absent(self, listed):
        for phone, m in self.marks.items():
            if phone not in listed and not m["closed"]:
                m["closed"] = self.dirty = True

    def tidy(self, now):
        """Drop a mark once every list it guards against has ended by itself."""
        if not self.ready():
            return
        kept = {p: m for p, m in self.marks.items() if now <= m["at"] + WATCH_LIFE_S}
        if self.dirty or len(kept) != len(self.marks):
            self.save(kept)


class PairProofs:
    """Checks the proof in the lists the relay hands over ("who paired"), and
    answers a phone that is not accepted: sealed to it, that it is to scan this
    radar's code. An app that sends no proof gets no answer."""

    def __init__(self, lists):
        self.lists = lists
        self.may_open = lambda: True    # whether this process is kept out of swap: the engine's word
        self.forget()

    def forget(self):
        self.seen = {}                  # phone -> its list's rev, the keys it was held against, whether it was accepted
        self.refused = {}               # phone -> (rev, who to seal the answer to, when its list was made)
        self.told = {}                  # phone -> the rev that was answered
        self.pause = 0.0
        self.asked = 0.0
        self.known = frozenset()        # the unused keys at the last look

    def soon(self, now):
        """Whether a code was shown so lately that a list may come any minute.
        A new one brings the next look forward."""
        unused = _unused(_pair_keys()[0], now)
        if unused.keys() - self.known:
            self.lists.next_poll = min(self.lists.next_poll, now + WATCH_POLL_S)
        self.known = frozenset(unused)
        return any(abs(now - e["at"]) < PAIR_FRESH_S for e in unused.values())

    def judge(self, phones, listed, now, box):
        """`phones`, and those whose list proves they read a code here."""
        for had in (self.seen, self.refused, self.told):
            for p in [p for p in had if p not in listed]:
                del had[p]
        unit = self.lists.unit_key()
        if unit is None:
            return phones
        unused = _unused(_pair_keys()[0], now)
        # An accepted phone is looked at only for a code it has scanned again.
        todo = [p for p in sorted(listed) if (unused or p not in phones) and self.seen.get(p) != (listed[p].get("rev"), frozenset(unused), p in phones)]
        for phone in todo[:PAIR_LOOKS_MOST]:
            if not self.may_open():
                break
            rev = listed[phone].get("rev")
            opened = box.open_list(box_private(unit), hb.unit_id(unit), phone, listed[phone].get("blob"))
            got = clean_list(opened) if opened is not None else None
            if got is None or not self.lists.good(got, now):
                continue
            proof = opened.get("proof")
            name = next((n for n, e in unused.items() if phone not in e.get("not", ()) and box.proves(proof, box.unb64(e["k"], 16), hb.unit_id(unit), phone)), None)
            if name is not None:
                if not self.keep(phone, name):
                    continue            # nowhere to write it down: the next look tries again
                del unused[name]
                phones = phones | {phone}
                self.refused.pop(phone, None)
                print("events: watch alerts: 1 phone confirmed by this radar's pairing code", flush=True)
            elif phone not in phones and isinstance(proof, str) and "gone" in got and os.access(os.path.dirname(PAIR_PROVED), os.W_OK):
                self.refused[phone] = (rev, got["alert"], got["at"])
            self.seen[phone] = (rev, frozenset(unused), phone in phones)
        return phones

    @staticmethod
    def keep(phone, name):
        phones, used = _pair_proved()
        return PairProofs.write({**phones, phone: name}, used | {phones.get(phone, name)})

    @staticmethod
    def write(phones, used):
        there = _pair_keys()[0]         # nothing is kept of a key root has taken away
        try:
            _write_private(PAIR_PROVED, json.dumps({"v": 1, "phones": {p: n for p, n in phones.items() if n in there},
                                                    "used": sorted(used & there.keys())}), lasting=True)
        except OSError:
            return False
        return True

    def tidy(self):
        """Nothing is kept of a phone root has forgotten."""
        phones, used = _pair_proved()
        if (used | set(phones.values())) - _pair_keys()[0].keys():
            self.write(phones, used)

    def gone(self, listed, now):
        """A proved phone without a list may have unpaired itself: the relay is
        asked who is still paired, when a list has just gone and else a few
        times a day. The relay could only make this radar forget a phone."""
        phones, used = _pair_proved()
        absent = {p for p in proved_phones() if p not in listed}
        if not absent or not absent & self.lists.held.keys() and 0 <= now - self.asked < PAIR_ASK_S:
            return
        status, reply = self.lists.call("GET", "/v1/unit/phones")
        rows = reply.get("phones") if status == 200 and isinstance(reply, dict) else None
        # With no answer it is asked again with the next look.
        self.asked = now if isinstance(rows, list) else 0.0
        if not isinstance(rows, list):
            return
        left = absent - {r.get("phone") for r in rows if isinstance(r, dict)}
        if left:
            old = {n for n, e in _unused(_pair_keys()[0], now).items() if now - e["at"] > PAIR_CODE_S}
            self.write({p: n for p, n in phones.items() if p not in left}, used | {phones[p] for p in left} | old)

    def tell(self, engine, box):
        """At most one answer a minute, and one for each version of a list."""
        now = engine.clock()
        due = [p for p, (rev, _, _) in self.refused.items() if self.told.get(p) != rev and p not in engine.phones]
        unit = self.lists.unit_key()
        if not due or unit is None or _waiting(self.pause, now) or engine.busy():
            return
        phone = due[0]
        rev, to, made = self.refused[phone]
        engine.added.last = max(int(now * 1000), engine.added.last + 1)
        blob = box.seal_shown(hb.unit_id(unit), to, phone, engine.added.last, [], scan=made)
        status, _ = engine.call("POST", "/v1/unit/shown", {"phone": phone, "blob": blob})
        ok = type(status) is int and status < 500 and status != 429
        self.pause = now + (PAIR_TELL_S if ok else PAIR_TELL_AGAIN_S)
        if ok:
            self.told[phone] = rev


class WatchLists:
    """The lists held, by phone. Each is a clean list with `rev` (the relay's
    number for it), `here` (when this radar last heard each watch's aircraft
    itself), `visits` (the same for each of `nears`: when each aircraft was last
    near, and within what distance), `answered` (test keys) and `queue` (alerts to send)."""

    def __init__(self, call=None, unit_key=None):
        self.call = call or watch_call
        self.unit_key = unit_key or _unit_key
        self.marks = WatchMarks()
        self.proofs = PairProofs(self)
        self.held = {}
        self.next_poll = 0.0
        self.refused = 0
        self.reread = set()             # phones whose copy an older version left: it dropped what it didn't know
        self.recorded = True            # whether the last mark could be written down
        self.stored = None              # what WATCH_COPY holds; None is not known
        self.pinned = None              # WATCH_COPY mapped, so that it stays out of swap too

    # ---- the copy a restart of the service goes on from

    def save(self):
        if not self.held:
            if self.stored != "":
                _remove(WATCH_COPY)
                self.stored = ""
                self.pin(None)
            return
        text = json.dumps({"v": 5, "phones": self.held}, separators=(",", ":"))
        if text != self.stored:
            os.makedirs(RUN_DIR, exist_ok=True)
            _write_private(WATCH_COPY, text)
            try:
                self.pin(WATCH_COPY)
            except (OSError, ValueError):
                _remove(WATCH_COPY)     # rather no copy than one that may end up on the card
                raise
            self.stored = text

    def pin(self, path):
        """Map the copy and read it through, in place of the last one: the
        pages of a file this process maps are locked with its own."""
        new = None
        if path:
            with open(path, "rb") as f:
                new = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
            new.read()
        if self.pinned is not None:
            self.pinned.close()
        self.pinned = new

    def load(self, phones, now):
        """What was held before the service was started again: of accepted
        phones, still good, and not over by their marks."""
        try:
            with open(WATCH_COPY) as f:
                d = json.load(f)
            for phone, p in d["phones"].items():
                got = clean_list(p)
                mark = self.marks.marks.get(phone)
                if phone in phones and got and self.good(got, now) and mark == {"at": got["at"], "closed": False}:
                    ids, nears = {w["id"] for w in got["watches"]}, {n["id"] for n in got.get("nears", [])}
                    got["visits"] = {i: {"told": _whole(x["told"], 0, 99_999_999_999), "nm": _one_nm(x["nm"]), "noted": [_address(h) for h in x["noted"]],
                                         "planes": {_address(h): _time(t) for h, t in x["planes"].items()}}
                                     for i, x in p.get("visits", {}).items() if i in nears}
                    got.update(rev=_whole(p["rev"], 1, 1 << 53), here={i: _time(t) for i, t in p["here"].items() if i in ids},
                               answered={_text(k): _time(t) for k, t in p["answered"].items()},
                               queue=[_fields(q, {"id": _text, "hex": _text, "moment": _text, "key": _raw_key(16), "at": _time,
                                                  "until": _time, "tries": lambda v: _whole(v, 0, WATCH_TRIES), "alert": dict},
                                              ("moment", "key", "at", "until", "tries", "alert")) for q in p["queue"]])
                    self.held[phone] = got
                    if d.get("v") != 5:
                        self.reread.add(phone)
        except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
            pass                        # nothing to go on from: the relay still has the lists

    # ---- forgetting

    def forget(self, phone=None):
        """One phone's list and all that came of it, or everybody's."""
        if phone is None:
            self.held.clear()
        else:
            self.held.pop(phone, None)

    # ---- fetching

    @staticmethod
    def good(got, now):
        return got["at"] <= now + WATCH_AHEAD_S and got["until"] <= got["at"] + WATCH_LIFE_S and now < got["until"]

    def poll(self, phones, now, rules, box):
        """Ask the relay, when due."""
        if _waiting(self.next_poll, now):
            return
        self.next_poll = now + WATCH_FAILED_POLL_S      # whatever goes wrong below
        if not hb.RELAY_URL or not self.marks.ready():
            return
        status, reply = self.call("GET", "/v1/unit/watches")
        if status == 404:
            self.forget()
            self.next_poll = now + WATCH_OFF_POLL_S
            return
        rows = reply.get("watches") if status == 200 and isinstance(reply, dict) else None
        if not isinstance(rows, list):
            return                      # no answer: what is held stays, until its own end
        listed = {}
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("phone"), str):
                listed.setdefault(row["phone"], row)
        self.marks.close_absent(listed)
        if self.marks.dirty:
            self.marks.save()
        self.proofs.gone(listed, now)
        for phone in [p for p in self.held if p not in listed]:
            self.forget(phone)
        phones = self.proofs.judge(phones, listed, now, box)
        self.refused = 0
        mine = [p for p in listed if p in phones]
        for phone in mine:
            row, had = listed[phone], self.held.get(phone)
            if had is not None and had["rev"] == row.get("rev") and phone not in self.reread:
                continue
            self.reread.discard(phone)
            try:
                ok = self.accept(phone, row, now, rules, box)
            except Exception:
                ok = False              # one phone's list never costs another its own
            if not ok:
                self.forget(phone)
                self.refused += 1
        self.next_poll = now + (WATCH_POLL_S if mine else WATCH_IDLE_POLL_S if phones or self.proofs.soon(now) else WATCH_NOBODY_POLL_S)

    def accept(self, phone, row, now, rules, box):
        """Hold a phone's list, if every check says it is its latest."""
        unit = self.unit_key()
        if unit is None or type(row.get("rev")) is not int or not 0 < row["rev"] < 1 << 53:
            return False
        opened = box.open_list(box_private(unit), hb.unit_id(unit), phone, row.get("blob"))
        new = clean_list(opened) if opened is not None else None
        if new is None or not self.good(new, now) or not self.marks.allows(phone, new["at"]):
            return False
        self.recorded = self.marks.note(phone, new["at"])
        if not self.recorded:
            return False
        old = self.held.get(phone)
        new.update(rev=row["rev"], here={}, visits={}, answered=old["answered"] if old else {}, queue=[])
        if old:
            had = {w["id"].lower(): w for w in old["watches"]}
            merged = []
            for w in new["watches"]:
                was = had.get(w["id"].lower())
                try:
                    w = merge_watch(was, w)
                except Exception:
                    pass                # the phone's word alone, then
                t = old["here"].get(was["id"]) if was and was["secret"] == w["secret"] else None
                if t is not None and (w.get("matched") or {}).get("hex") == (was.get("matched") or {}).get("hex"):
                    new["here"][w["id"]] = t
                merged.append(w)
            for n in new.get("nears", []):
                if n in old.get("nears", []) and n["id"] in old["visits"]:
                    new["visits"][n["id"]] = old["visits"][n["id"]]
            new["queue"] = [q for q in old["queue"] if self.still_wanted(q, new, rules)]
            new["watches"] = merged
        new["watches"] = [w for w in new["watches"] if not self.ended(w, now, rules)]
        self.held[phone] = new
        return True

    def drop_times(self, now):
        """The airline's times go when the phone said they must, whatever
        becomes of the list (docs/flight-lookups.md: six days)."""
        for p in self.held.values():
            for w in p["watches"]:
                if now >= w.get("schedule", {}).get("until", now + 1):
                    del w["schedule"]

    @staticmethod
    def ended(w, now, rules):
        return now >= w.get("expires", now + 1) or rules.expired(w, now)

    @staticmethod
    def still_wanted(q, new, rules):
        """Whether an alert not sent yet is still one this newer list asks for."""
        if q["moment"] == "test":
            return new.get("test", {}).get("key") == q["key"]
        for w in new["watches"]:
            if w["id"].lower() == q["id"].lower() and q["moment"] in w["moments"]:
                m, target = w.get("matched") or {}, w["target"]
                its = target.get("hex") if target["kind"] == "aircraft" else m.get("hex")
                return its in (None, q["hex"]) and q["hex"] not in (m.get("rejected") or []) \
                    and rules.moment_key(w["secret"], q["moment"], q["hex"], q["at"]) == q["key"]
        return any(n["id"].lower() == q["id"].lower() and rules.moment_key(n["secret"], q["moment"], q["hex"], q["at"]) == q["key"] for n in new.get("nears", []))


def core_feed():
    """What the antenna hears, labeled (core-feed.py). Never the network's
    aircraft: those are asked for by name, and this does not."""
    if not CORE_FEED_URL:
        return None
    try:
        with urllib.request.urlopen(CORE_FEED_URL, timeout=3) as r:
            d = json.loads(r.read(WATCH_FEED_MAX))
    except Exception:
        return None
    return d if isinstance(d, dict) else None


class WatchEngine:
    """Runs the rules on the lists held, and sends what they raise.

    In a thread of its own, started only once the switch is on: a slow relay
    or a slow feed here must not hold up an emergency, which waits for nothing
    but the loop above. It sends nothing while one of those is due to go."""

    def __init__(self, detector, sender, call=None, feed=None, clock=None, unit_key=None):
        self.detector, self.sender = detector, sender
        self.lists = WatchLists(call=call, unit_key=unit_key)
        self.call = self.lists.call
        self.feed = feed or core_feed
        self.clock = clock or time.time
        self.table = {"groups": [], "private": NOTABLE_GROUPS["private"]}
        self.on = False                 # whether events are on and a phone is paired: the loop's word
        self.locked = False             # whether this process is kept out of swap
        self.thread = None
        self.tidied = None
        self.said = {}
        self.shown = ShownFlights(detector, lambda: self.feed(), clock=self.clock, unit_key=self.lists.unit_key)
        self.added = AddedFlights(self)
        self.lists.proofs.may_open = self.lock_in
        self.reset()

    def lock_in(self):
        self.locked = self.locked or stay_in_memory()
        return self.locked

    def reset(self):
        """As if just started: nothing held in memory, nothing known."""
        self.phones = frozenset()
        self.loaded = False
        self.lists.forget()
        self.lists.marks = WatchMarks()
        self.lists.next_poll = 0.0
        self.lists.refused = 0
        self.heard_at = self.live_since = None
        self.telling = False            # whether the radar can tell, by the feed's last answer, who is hidden
        self.pause, self.pauses = 0.0, 0
        self.retry = {}                 # phone -> (not before, failures so far)
        self.stale = {}                 # phone -> the rev the relay says is no longer its list's
        self.turn = None                # the phone served last
        self.added.forget()
        self.lists.proofs.forget()

    # ---- the thread

    def keep(self, on):
        """From the service's loop, every time around."""
        self.on = on
        self.shown.start()              # a flight can be added at the screen with no phone paired
        if self.shown.own or self.shown.saved.own:
            self.locked = self.locked or stay_in_memory()
        if self.thread is not None and self.thread.is_alive():
            return
        if on:                          # a phone is paired, and may prove itself at any time
            self.thread = threading.Thread(target=self.run, name="watches", daemon=True)
            self.thread.start()
        else:
            self.clear(self.clock())

    def run(self):
        while True:
            try:
                self.tick()
            except Exception:
                pass                    # every part below looks after itself; never a traceback with a flight in it
            time.sleep(POLL_S)

    def clear(self, now):
        """Off: nothing is held, and the marks still go when their week is up."""
        self.shown.give({})
        if self.phones or self.lists.held or self.lists.stored != "":
            self.reset()
            self.lists.save()
        if self.tidied is None or not 0 <= now - self.tidied < 3600:
            self.tidied = now
            self.lists.marks = WatchMarks()
            self.lists.marks.tidy(now)

    def say(self, about, line):
        """One line when what it says changes, never one a tick."""
        if self.said.get(about) != line:
            self.said[about] = line
            if line:
                print(f"events: watch alerts: {line}", flush=True)

    def tick(self):
        now = self.clock()
        if not self.on:
            self.clear(now)
            return self.say("held", None)
        modules = _watch_modules()
        if modules is None:
            self.shown.give({})
            return self.say("held", "the watch rules are not on this radar yet; nothing is asked for")
        rules, box = modules
        lists, phones = self.lists, watch_phones()
        if phones and not self.lock_in():
            lists.forget()
            lists.save()
            self.shown.give({})
            return self.say("held", "this radar cannot keep a list off its card, so none is accepted; run the installer again")
        if phones != self.phones:
            self.phones = phones
            lists.next_poll = 0.0
        # Also when nothing seems to have changed: a phone confirmed in the
        # last look, and taken away since, was never among self.phones.
        for phone in [p for p in lists.held if p not in phones]:
            lists.forget(phone)
        if not lists.marks.ready():
            lists.forget()
            lists.save()
            self.shown.give({})
            return self.say("held", "this radar cannot read its own record of past lists; none is accepted")
        if not self.loaded:
            self.loaded = True
            lists.load(phones, now)
        if self.tidied is None or not 0 <= now - self.tidied < 3600:
            self.tidied = now
            lists.marks.tidy(now)
            lists.proofs.tidy()
        lists.proofs.soon(now)
        for part in (lambda: lists.poll(phones, now, rules, box), self.tie, lambda: self.look(rules),
                     lambda: self.shown.give(lists.held), self.answer_tests, lambda: self.send(box), lambda: self.added.send(box),
                     lambda: lists.proofs.tell(self, box)):
            # A list is never used past its own end, however long the relay has been away.
            for phone in [p for p, got in lists.held.items() if self.clock() >= got["until"]]:
                lists.forget(phone)
            lists.drop_times(self.clock())
            try:
                part()
            except Exception:
                self.say("fault", "a step failed; the rest go on")
        try:
            lists.save()
        except OSError:
            pass
        if not lists.recorded:
            return self.say("held", "this radar has nowhere to write its record of past lists, so none is accepted; "
                                    "run the installer again")
        n, w = len(lists.held), sum(len(p["watches"]) + len(p.get("nears", [])) for p in lists.held.values())
        self.say("held", f"{w} watched for {n} phone(s)" + (f", {lists.refused} list(s) refused" if lists.refused else "")
                 if n or lists.refused else None)

    def tie(self):
        """A flight or an aircraft added at the screen is one for all: taken off
        on a phone it ends here, and ended here no phone is told of it any more."""
        self.shown.end({i.lower() for p in self.lists.held.values() for i in p.get("gone", ())})
        own, saved = self.shown.own, self.shown.saved.own
        for p in self.lists.held.values():
            over = {w["id"] for w in p["watches"] if "own" in w and w["own"].lower() not in own} \
                | {n["id"] for n in p.get("nears", []) if n["own"].lower() not in saved}
            if over:
                p["watches"] = [w for w in p["watches"] if w["id"] not in over]
                if "nears" in p:
                    p["nears"] = [n for n in p["nears"] if n["id"] not in over]
                p["visits"] = {i: x for i, x in p["visits"].items() if i not in over}
                p["queue"] = [q for q in p["queue"] if q.get("id") not in over]
                p["here"] = {i: t for i, t in p["here"].items() if i not in over}

    # ---- running the rules

    def look(self, rules):
        """One look at what the antenna hears, when there is something new to see."""
        self.telling = False
        watched = any(p["watches"] or p.get("nears") for p in self.lists.held.values())
        waiting = {q["hex"] for p in self.lists.held.values() for q in p["queue"] if q.get("hex")}
        if not watched:
            self.heard_at = self.live_since = None
        if not watched and not waiting:
            return
        doc = self.feed()
        self.shown.saw(doc)
        # With "none" the radar cannot tell who is hidden, and nothing runs or is sent at all.
        self.telling = bool(doc) and doc.get("flags") in ("installed", "weekly", "both") and isinstance(doc.get("aircraft"), list)
        if self.telling and waiting:
            # An alert can outlive its watch, so this goes by the aircraft.
            hidden = {r["hex"].lower() for r in doc["aircraft"] if isinstance(r, dict) and isinstance(r.get("hex"), str)
                      and r["hex"].lower() in waiting and rules.refusal(None, r, self.table)}
            for p in self.lists.held.values():
                p["queue"] = [q for q in p["queue"] if q.get("hex") not in hidden]
        if not watched:
            return
        now = self.clock()
        heard = doc.get("heardAt") if doc else None
        if isinstance(heard, bool) or not isinstance(heard, (int, float)) or heard == self.heard_at:
            return
        if self.heard_at is None or self.live_since is None or not 0 < heard - self.heard_at <= WATCH_GAP_S:
            self.live_since = heard
        self.heard_at = heard
        if not abs(now - heard) <= WATCH_GAP_S:
            self.live_since = None      # an old list, or a clock being set
            return
        if not self.telling:
            return
        live = heard - self.live_since >= WATCH_LIVE_S
        by_address, by_callsign, hearing = {}, {}, set()
        for r in doc["aircraft"]:
            if isinstance(r, dict) and isinstance(r.get("hex"), str) and r.get("source") == "antenna":
                by_address.setdefault(r["hex"].lower(), []).append(r)
                if type(r.get("seen")) in (int, float) and 0 <= r["seen"] <= WATCH_GAP_S:
                    hearing.add(r["hex"].lower())
                if isinstance(r.get("flight"), str):
                    by_callsign.setdefault(rules.normal_callsign(r["flight"]), set()).add(r["hex"].lower())
        failed = 0
        saved = self.shown.saved.told_of() if any(p.get("nears") for p in self.lists.held.values()) else {}
        heard_here = [(a, r) for rows in by_address.values() for a, r in self.labelled(rows, int(heard), rules)] if saved else []
        for phone, p in self.lists.held.items():
            point = self.detector.points.get(phone)
            places = {"radar": list(self.detector.home) if self.detector.home else None,
                      "me": [point[0], point[1]] if point else None}
            kept = []
            for w in p["watches"]:
                try:
                    w = self.look_for(p, w, self.records(w, by_address, by_callsign, rules), places,
                                      hearing if live else set(), int(heard), now, rules)
                except Exception:
                    failed += 1         # this one waits for the phone's next list; the others go on
                    w = None
                if w is not None:
                    kept.append(w)
            p["watches"] = kept
            ids = {w["id"] for w in kept}
            p["here"] = {i: t for i, t in p["here"].items() if i in ids}
            try:
                self.look_near(p, saved, heard_here, places["radar"], int(heard), rules)
            except Exception:
                self.say("fault", "a step failed; the rest go on")
        if failed:
            print(f"events: watch alerts: {failed} watch(es) dropped after an error", flush=True)

    @staticmethod
    def records(w, by_address, by_callsign, rules):
        """The records that can matter to one watch: its aircraft, those the
        person turned down, and whoever flies its callsign, each with every
        record of that address. The rules say the same of these as of all."""
        target, m = w["target"], w.get("matched") or {}
        if target["kind"] == "aircraft":
            want = {target["hex"]}
        else:
            want = {m.get("hex")} | set(m.get("rejected") or [])
            callsign = rules.normal_callsign(target.get("callsign"))
            if callsign:
                want |= by_callsign.get(callsign, set())
        return [r for a in sorted(want - {None}) for r in by_address.get(a, [])]

    def look_for(self, p, w, records, places, hearing, at, now, rules):
        """One watch, one look: the watch as it is now, or None when it is done
        with. `hearing`: the addresses heard in the last minute by a receiver
        that has been writing its list for five."""
        m = w.get("matched") or {}
        was, flight = m.get("hex"), w["target"]["kind"] == "flight"
        seen = [rules.aircraft_from(r, at, self.table) for r in records]
        last = (m.get("last") or {}).get("at")
        fresh = [a for a in seen if a["pos"] and (not was or a["hex"] == was and (last is None or a["at"] > last))]
        here = p["here"].get(w["id"])
        if flight and was and not fresh and not any(a["hex"] == was and a["refused"] for a in seen) \
                and not (hearing - {was} and None not in (here, last) and last - here <= WATCH_SAME_S):
            # Silence says something only of an aircraft this radar was itself
            # hearing, and only while it hears another: a receiver whose antenna
            # is off goes on writing its list. The last position may have come
            # back from the phone, by its clock and a little later; one much
            # later is not this radar's to say anything of.
            return None if self.lists.ended(w, now, rules) else w
        out = rules.step(w, records, places, self.table, at)
        w = out["watch"]
        m = w.get("matched") or {}
        if out["remove"] or was and m.get("hex") != was:
            # Hidden or private, or not the flight after all: nothing waiting goes out for it.
            p["queue"] = [q for q in p["queue"] if q.get("id") != w["id"]]
            p["here"].pop(w["id"], None)
        if out["remove"]:
            return None
        if flight and m.get("hex") and fresh and m.get("last"):
            p["here"][w["id"]] = m["last"]["at"]
        # A landing worked out because the aircraft turned up on a later flight
        # is recorded, but it is not something the antenna heard: never sent.
        tell = [e for e in out["raised"] if not (e["moment"] == "landed" and e.get("certain") is False and e.get("timeEstimated"))
                and now <= e["at"] + WATCH_TOO_OLD_S.get(e["moment"], WATCH_TOO_OLD_ELSE_S)]
        # Of several at once the latest says it all, but being picked up never
        # stands in for a takeoff: one that was seen says both, and one only
        # worked out is told beside it.
        if tell and tell[-1]["moment"] == "heard" and tell[0]["moment"] == "took_off":
            tell = tell if tell[0].get("timeEstimated") else tell[:1]
        else:
            tell = tell[-1:]
        for e in tell:
            self.queue(p, w, e, seen, places, rules)
        return None if self.lists.ended(w, now, rules) else w

    def queue(self, p, w, e, seen, places, rules):
        target, m, moment = w["target"], w.get("matched") or {}, e["moment"]
        flight = target["kind"] == "flight"
        address = m["hex"] if flight else target["hex"]
        alert = {"id": w["id"], "kind": target["kind"], "moment": moment, "at": e["at"], "hex": address}
        names = (target.get("number"), target.get("callsign"), m.get("callsign")) if flight else (target.get("reg"),)
        alert["name"] = next((n for n in names if n and n.isascii() and n.isprintable()), address.upper())
        if flight:
            # the phone says where it is going: not from a route that doesn't fit
            route = () if m.get("routeUnconfirmed") else ("origin", "destination")
            alert.update({k: m[k] for k in (*route, "reg", "callsign") if m.get(k)})
            alert.update({k: e[k] for k in ("certain", "timeEstimated", "etaS") if k in e})
            if places["radar"] and m.get("destinationPos"):
                alert["home"] = rules.distance_nm(places["radar"], m["destinationPos"]) <= WATCH_HOME_NM
        else:
            alert["place"] = w["place"]["kind"]
            if target.get("reg"):
                alert["reg"] = target["reg"]
            where = next((a["pos"] for a in seen if a["pos"] and a["at"] == e["at"]), None)
            if alert["place"] == "radar" and where:
                alert["nm"] = round(rules.distance_nm(places["radar"], where), 1)
        key = rules.moment_key(w["secret"], moment, address, e["at"])
        self.add(p, {"id": w["id"], "hex": address, "moment": moment, "key": key, "at": e["at"],
                     "until": e["at"] + WATCH_TOO_OLD_S.get(moment, WATCH_TOO_OLD_ELSE_S), "tries": 0, "alert": alert})

    # ---- what was saved at the screen, for the phones that ask to be told of it

    def labelled(self, rows, at, rules):
        """[(the aircraft as the rules have it, its record)] of one address."""
        got = rules.one_each([rules.aircraft_from(r, at, self.table) for r in rows], labelled_only=True)
        return [(a, rows[0]) for a in got]

    def look_near(self, p, saved, heard, home, at, rules):
        """One look for a phone's `nears`: the rules' `near` (section 6), for an
        aircraft or for each of a type. What is there at the first look, or
        when the distance was made longer, is no news (as on the screen,
        noteThoseHere); one aircraft is told once, by whichever names it most
        closely; and a type is told of at most every half hour."""
        if home is None:
            return
        told = {w["target"]["hex"] for w in p["watches"] if w["target"]["kind"] == "aircraft" and "near" in w["moments"]}
        for n in sorted(p.get("nears", []), key=lambda n: "type" in saved.get(n["own"].lower(), {})):
            x = saved.get(n["own"].lower())
            if x is None:
                continue                # not looked at yet, or not to be told of
            first = n["id"] not in p["visits"]
            v = p["visits"].setdefault(n["id"], {"told": 0, "nm": x["nm"], "planes": {}, "noted": []})
            planes = v["planes"] = {h: t for h, t in v["planes"].items() if at - t < rules.NEAR_REARM_S}
            near = [(a, away) for a, r in heard
                    if not a["refused"] and a["pos"] is not None and at - a["at"] <= rules.MATCH_STALE_S and saved_is(x, a, r)
                    for away in [rules.distance_nm(a["pos"], home)] if away <= x["nm"] and not self.shown.hides(a["hex"], r.get("dbFlags"))]
            quiet = first or x["nm"] > v["nm"]
            if x["nm"] != v["nm"]:
                # One only noted, on the way past a longer distance, was never
                # told: outside again, it is news when it comes.
                here = {a["hex"] for a, _ in near}
                for h in v["noted"]:
                    if h not in here:
                        planes.pop(h, None)
                v["nm"] = x["nm"]
            v["noted"] = [h for h in v["noted"] if h in planes]
            for a, away in near:
                came = a["hex"] not in planes
                planes[a["hex"]] = max(a["at"], planes.get(a["hex"], 0))
                if came and quiet:
                    v["noted"].append(a["hex"])
                if not came or quiet or a["hex"] in told or "type" in x and 0 <= at - v["told"] < SAVED_TYPE_WAIT_S:
                    if not came:
                        told.add(a["hex"])
                    continue
                told.add(a["hex"])
                v["told"] = at
                name = a["reg"] if isinstance(a["reg"], str) and a["reg"].isascii() and a["reg"].isprintable() and 0 < len(a["reg"]) <= 12 else a["hex"].upper()
                if "type" in x and len(x["type"] + name) < 12:
                    name = x["type"] + " " + name
                alert = {"id": n["id"], "kind": "aircraft", "moment": "near", "at": a["at"], "hex": a["hex"], "name": name,
                         "place": "radar", "nm": round(away, 1), "reg": a["reg"]}
                self.add(p, {"id": n["id"], "hex": a["hex"], "moment": "near", "key": rules.moment_key(n["secret"], "near", a["hex"], a["at"]),
                             "at": a["at"], "until": a["at"] + WATCH_TOO_OLD_ELSE_S, "tries": 0, "alert": alert})

    @staticmethod
    def add(p, q):
        if all(x["key"] != q["key"] for x in p["queue"]):
            p["queue"] = (p["queue"] + [q])[-WATCH_QUEUE_MAX:]

    def answer_tests(self):
        """A test the phone asks for in its list, answered once."""
        now = int(self.clock())
        for p in self.lists.held.values():
            p["answered"] = {k: t for k, t in p["answered"].items() if now - t <= 2 * WATCH_TEST_S}
            test = p.get("test")
            if test and test["key"] not in p["answered"] and now - test["at"] <= WATCH_TEST_S:
                p["answered"][test["key"]] = test["at"]
                self.add(p, {"moment": "test", "key": test["key"], "at": now, "until": test["at"] + WATCH_TEST_S,
                             "tries": 0, "alert": {"moment": "test", "at": now}})

    # ---- sending

    def busy(self):
        """Whether an ordinary alert is waiting to go this moment: it goes first."""
        return bool(self.sender.queue) and self.clock() >= self.sender.next_try

    def send(self, box):
        """At most one alert, from the next phone whose turn it is."""
        lists, now = self.lists, self.clock()
        ready = {}                      # phone -> what may go now: a test names no aircraft, all else waits to be told who is hidden
        for phone, p in lists.held.items():
            p["queue"] = [q for q in p["queue"] if now <= q["until"]]
            ready[phone] = [q for q in p["queue"] if self.telling or q["moment"] == "test"]
        for d in (self.retry, self.stale):
            for phone in [x for x in d if x not in lists.held]:
                del d[phone]
        if _waiting(self.pause, now) or self.busy() or not any(ready.values()):
            return
        unit = lists.unit_key()
        if unit is None:
            return
        order = sorted(lists.held)
        if self.turn is not None:
            order = [p for p in order if p > self.turn] + [p for p in order if p <= self.turn]
        for phone in order:
            p = lists.held[phone]
            if not ready[phone] or _waiting(self.retry.get(phone, (0, 0))[0], now) or self.stale.get(phone) == p["rev"]:
                continue
            self.turn = phone
            blob = None
            while ready[phone] and blob is None:
                q = ready[phone].pop(0)
                try:
                    blob = box.seal_alert(hb.unit_id(unit), p["alert"], q["key"], dict(q["alert"], sent=int(now)))
                except Exception:       # a ValueError for what the phone would refuse; nothing else may block those behind it
                    p["queue"].remove(q)
                    print("events: watch alerts: 1 alert could not be sealed", flush=True)
            if blob is not None:
                status, reply = self.call("POST", "/v1/unit/watch-alert",
                                          {"phone": phone, "rev": p["rev"], "key": q["key"], "blob": blob})
                self.answered(phone, p, q, status, reply if isinstance(reply, dict) else {})
                return

    def answered(self, phone, p, q, status, reply):
        lists, now = self.lists, self.clock()
        if status is None or status == 200 and not isinstance(reply.get("sent"), bool):
            # The relay is not answering, or something else is in its place: that is so for every phone.
            self.pause = now + WATCH_RETRY_S[min(self.pauses, len(WATCH_RETRY_S) - 1)]
            self.pauses += 1
            return
        self.pause, self.pauses = 0.0, 0
        if status == 404:
            lists.forget()
            lists.next_poll = now + WATCH_OFF_POLL_S
        elif status == 403:
            lists.forget(phone)
        elif status in (200, 400, 413):
            p["queue"].remove(q)
            self.retry.pop(phone, None)
            if status == 200:
                print("events: watch alerts: sent 1" if reply["sent"] else "events: watch alerts: 1 kept or had by the relay", flush=True)
            else:
                print("events: watch alerts: the relay refused 1", flush=True)
        elif status == 409 and reply.get("reason") == "list_changed":
            q["tries"] += 1
            if q["tries"] >= WATCH_TRIES:
                p["queue"].remove(q)
            self.stale[phone] = p["rev"]        # nothing more for this phone until its newer list is here
            lists.next_poll = 0.0
        else:
            n = self.retry.get(phone, (0, 0))[1]
            self.retry[phone] = (now + WATCH_RETRY_S[min(n, len(WATCH_RETRY_S) - 1)], n + 1)


# ---- the flights added at the screen, on the phones (#212) --------------------------

class AddedFlights:
    """Gives the flights and aircraft added at this radar's screen to the phones
    whose lists it holds, all of them at once and sealed to each phone. The relay keeps the
    last beside that phone's list, and the phone asks for it.

    Only to a phone whose list has "gone": an older app could do nothing with
    it. What goes wrong here never touches a list or an alert, which are the
    business of `answered` alone. What each phone has had is known in memory
    only, so after a restart it is sent once more.

    Only what a person did makes a new copy go. A flight that is over, or an
    aircraft whose address the radar has just learned or that it finds hidden,
    landed or came on the air just then: the relay, which sees when a copy
    goes, would know. Such a change goes with the next that a person makes; a
    phone ends a flight by itself meanwhile."""

    def __init__(self, engine):
        self.engine = engine
        self.forget()

    def forget(self):
        self.phones = {}                # phone -> what it has had, what it should have, and when that may go
        self.pause = 0.0
        self.saved = None               # the aircraft as last known: None says nothing of them
        self.last = 0                   # the time the last one said, in milliseconds: each says a later one

    def send(self, box):
        """At most one, to a phone that has something else than it should."""
        e, now = self.engine, self.engine.clock()
        held = {phone: p for phone, p in e.lists.held.items() if "gone" in p}
        self.phones = {phone: self.phones.get(phone) or {"had": None, "want": None, "due": 0.0, "tries": 0} for phone in sorted(held)}
        e.shown.sharing = bool(held) and not _waiting(self.pause, now)
        e.shown.sharing_aircraft = e.shown.sharing and any("nears" in p for p in held.values())     # an older app passes them over
        if not held or _waiting(self.pause, now) or e.busy():
            return
        turns = [e.shown.own_turn, e.shown.saved.turn]      # before what they count: a change since is sent again
        flights, saved = e.shown.added(), e.shown.saved.for_phones()
        self.saved = self.saved if saved is None else saved     # while it can't tell who is hidden, nothing changes
        text = json.dumps([turns, self.saved is None])
        due = []
        for phone, s in self.phones.items():
            want = (text, held[phone]["alert"]["pub"], held[phone]["alert"]["auth"])
            if want == s["had"]:
                s["want"] = None
                continue
            if s["want"] is None:       # a little later, so that several changes go as one
                s.update(due=now + random.uniform(*SHOWN_TELL_S), tries=0)
            s["want"] = want
            if not _waiting(s["due"], now):
                due.append((s["due"], phone))
        unit = e.lists.unit_key()
        if not due or unit is None:
            return
        phone = min(due)[1]
        s = self.phones[phone]
        self.last = max(int(now * 1000), self.last + 1)
        blob = box.seal_shown(hb.unit_id(unit), held[phone]["alert"], phone, self.last, flights, self.saved)
        s["had"] = None     # without an answer the relay may have it or not: then it is sent again, whatever it is by then
        status, reply = e.call("POST", "/v1/unit/shown", {"phone": phone, "blob": blob})
        if status == 200 and isinstance(reply, dict) and reply.get("ok") is True:
            s.update(had=s["want"], want=None)
            print("events: flights added here: given to 1 phone", flush=True)
        elif status in (400, 413):
            s.update(had=s["want"], want=None)      # the same would be refused again
            print("events: flights added here: the relay refused 1", flush=True)
        elif status == 404:
            self.pause = now + WATCH_OFF_POLL_S     # switched off, or an older relay
        else:
            s.update(due=now + (WATCH_POLL_S if status == 403 else WATCH_RETRY_S[min(s["tries"], len(WATCH_RETRY_S) - 1)]), tries=s["tries"] + 1)


# ---- the watched flights on the radar's own screen (#168) --------------------------
#
# A phone marks the flights the radar's screen may show ("show" in its list; a
# list without the word shows nothing). This works out where those are, with
# the same rules, on copies of its own: nothing here is written back to a list,
# and nothing here can raise, hold or change an alert.
#
# It looks further than the alerts do. Where the antenna can't hear a flight
# the public network is asked, through network-compare.py on this radar, which
# rounds the place: the relay sees an area and a time, never a flight. What the
# network says is drawn, and tells nobody anything.
#
# Turbulence ahead of them is the app's too (TurbulenceWatch): the relay hands
# out one forecast for everyone, asked for with no flight and no place, and
# what of it lies on a flight's way is worked out here.
#
# The flights are in memory only, and are handed to the core feed alone
# (ShownServer), which gives them to this radar's screen alone. None is logged.

SHOWN_LISTEN = ("127.0.0.1", int(os.environ.get("STRATOSCAN_SHOWN_PORT", "8092")))
SHOWN_PATH = "/api/watch-positions"
SHOWN_REMOVE_PATH = "/api/watch-remove"
# The flights taken off the screen at the screen: their watches' random ids and
# when each can be forgotten. No flight, phone or time of one. On storage, or a
# restart would bring them back.
SHOWN_AWAY = os.path.join(os.path.dirname(WATCH_SEEN), "screen-removed.json")
# The flights added at the screen itself: what was typed, the day and the route,
# and once one has landed, when. On storage, or a power cut would lose them.
SHOWN_ADD_PATH = "/api/watch-add"
# "Search" on the screen (#291): a place, an aircraft anywhere, or the flights
# between two airports. The first and the last are looked up on the radar.
SHOWN_FIND_PATH = "/api/watch-find"
AIRPORTS_JSON = os.environ.get("STRATOSCAN_AIRPORTS_JSON", os.path.join(os.path.dirname(os.path.abspath(__file__)), "airports.json"))
# Every flight number on record between two airports (scripts/flight-routes.py).
ROUTE_TABLE = os.environ.get("STRATOSCAN_ROUTE_TABLE", os.path.join(os.path.dirname(os.path.abspath(__file__)), "flight-routes.tsv.gz"))
FIND_PLACES_MOST = 12
FIND_FLIGHTS_MOST = 60
FIND_KEEP_S = 20                      # as long as the relay keeps one
FIND_KEPT_MOST = 20
SHOWN_OWN = os.path.join(os.path.dirname(WATCH_SEEN), "screen-flights.json")
SHOWN_OWN_MOST = 20
SHOWN_OWN_LIFE_S = 10 * 86400         # from its day, whatever becomes of it
SHOWN_OWN_AHEAD_S = 8 * 86400         # the farthest day that can be chosen, with room for any time zone
SHOWN_ROUTE_KEYS = ("origin", "destination", "originPos", "destinationPos")
SHOWN_TELL_S = (5, 20)                # how long after a change the phones are given it: somewhere between
SHOWN_TAP_S = 180                     # an aircraft tapped to be tracked is looked for where it was for this long
SHOWN_ADDED_S = 900                   # how long the screen is told that a phone added a flight
SHOWN_ROUTES_MOST = 50                # routes kept in memory
SHOWN_ROUTE_AGAIN_S = 60              # after no answer, when the person asks again
SHOWN_AWAY_MOST = 400                 # more than every phone's list can hold at once
SHOWN_BODY_MAX = 512                  # what the screen can say in one go
SHOWN_TOKEN_S = 600                   # a row the screen still has can be removed this long after it changed
AROUND_URL = os.environ.get("STRATOSCAN_AROUND_URL", "http://127.0.0.1:8087/network/around")
# How many questions this UTC day has had, and when the last was: bare numbers, in memory.
SHOWN_BOOK = os.path.join(RUN_DIR, "network-looks.json")
SHOWN_CREDIT = "Flight data: FlyItalyADSB (flyitalyadsb.com), CC BY-SA 4.0"     # until an answer names its own
SHOWN_STATES = ("airborne", "estimated", "approach", "lost")
SHOWN_OLD_S = 60                      # what is older than this is not given out
SHOWN_NEWS_S = 180                    # how long the screen is told that one took off, is on approach or landed
SHOWN_SILENT_S = 720                  # asked about, and not heard for this long: silent (the app's silentAfterS)
SHOWN_TRAIL_MOST = 200                # points
SHOWN_LEG_S = 1800                    # a trail's leg ends after this long unheard, as in the app
SHOWN_HALF_NM = 80                    # half the width asked about: one of the discs every radar shares
SHOWN_ASK_S = 60                      # how long one question may take to be answered
SHOWN_OFF_S = 60                      # before it looks again whether there is a network to ask
SHOWN_ANTENNA_S = 180                 # a flight the antenna heard this lately is not asked about
SHOWN_FAR_S, SHOWN_FAR_EVERY_S = 3600, 600      # this far from both ends, it is asked about this often
SHOWN_REFUSED_S = WATCH_LIFE_S        # an aircraft found to be hidden stays off for as long as a list can last
SHOWN_UNFOUND_MOST = 60               # with a flight in the air to ask about, the others leave it the rest of the day's questions
SHOWN_OWN_SPEED_NM = 150              # the app's shownOwnSpeedNm
SHOWN_RING_NM = 20                    # inside it the antenna answers for the sky (the app's ringNm)
SHOWN_HOLD_S = 30                     # the longest a flight not heard here waits for the network's first word of it
SHOWN_NOT_AIRLINES = ("EJA", "LXJ", "FDX", "UPS", "GTI", "ABX")     # in the badge table, but not for passengers (the app's leftOut)
TURB_EVERY_S, TURB_AGAIN_S, TURB_KEEP_S = 600, 60, 3600      # the app's everyS, againS, keepS
TURB_LOOK_S = 15                      # a flight's way is looked along this often, as in the app
TURB_READ_MAX = 2 << 20               # an answer longer than this is not one
TURB_POINTS_MOST = 60                 # of one stretch, on the screen


def around(lat, lon):
    """(status, answer or None) from this radar's own network-compare."""
    url = f"{AROUND_URL}?lat={lat:.4f}&lon={lon:.4f}&half={SHOWN_HALF_NM}"
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT_S) as r:
            status, raw = r.status, r.read(WATCH_FEED_MAX)
    except urllib.error.HTTPError as e:
        try:
            status, raw = e.code, e.read(WATCH_ERROR_MAX)
        except Exception:
            status, raw = e.code, b""
    except Exception:
        return None, None
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError):
        doc = None
    return status, doc if isinstance(doc, dict) else None


def long_trails(prefix):
    """The core feed's long trails (#171) for a block of addresses, or None."""
    if not CORE_FEED_URL.endswith("/api/aircraft"):
        return None
    try:
        with urllib.request.urlopen(CORE_FEED_URL[:-len("aircraft")] + "watch-trails?prefix=" + prefix, timeout=3) as r:
            d = json.loads(r.read(WATCH_FEED_MAX))
    except Exception:
        return None
    return d if isinstance(d, dict) and isinstance(d.get("trails"), dict) else None


def shown_eta(rules, last, origin, dest):
    """Seconds to go from the last position, as the app shows it (its
    shownEta): climbing out, an aircraft's speed says little of the flight, so
    this starts at a usual cruise speed and moves over to its own."""
    gs = last.get("gs")
    if dest is None or gs is None or gs < rules.ESTIMATE_MIN_GS_KT:
        return None
    here = [last["lat"], last["lon"]]
    if origin is not None:
        flown = rules.distance_nm(origin, here)
        own = min(1.0, flown / max(1.0, min(SHOWN_OWN_SPEED_NM, (flown + rules.distance_nm(here, dest)) / 3)))
    else:
        own = 0.0 if (last.get("vrate") or 0) >= rules.MATCH_CLIMB_FPM else 1.0
    cruise = rules.MATCH_CRUISE_KT
    return rules.eta(here, max(gs, cruise + (gs - cruise) * own), dest)


def thinned(points, most=SHOWN_TRAIL_MOST):
    """A trail with at most `most` points. The ones that go leave the shortest
    gaps, so that few are left long enough to be drawn as a gap."""
    points = list(points)
    while len(points) > most:
        i = min(range(1, len(points) - 1), key=lambda i: points[i + 1][3] - points[i - 1][3])
        del points[i]
    return points


def heard_leg(runs, callsign, since, rules):
    """Of an aircraft's long trail ([{"flight", "points": [[at, lat, lon, alt]]}])
    the leg that is this flight: the last one flown under its callsign, unless
    that had ended before `since`. [] when there is none."""
    legs, leg = [], []
    points = sorted(p for run in runs if rules.normal_callsign(run["flight"]) == callsign for p in run["points"])
    for p in points:
        if leg and p[0] - leg[-1][0] > SHOWN_LEG_S:
            legs.append(leg)
            leg = []
        if p[3] == 0:                   # on the ground: the leg before it is over
            if leg:
                legs.append([])
            leg = []
        else:
            leg.append(p)
    if leg:
        legs.append(leg)
    leg = legs[-1] if legs else []
    return leg if leg and leg[-1][0] >= since - SHOWN_LEG_S else []


def turbulence_forecast(rules):
    """(the relay's forecast read, its Retry-After in seconds), either None."""
    try:
        req = _relay_request("GET", "/v1/net/turbulence")
        if req is None:
            return None, None
        deadline = time.monotonic() + 3 * TIMEOUT_S
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:
            raw = _read_by(r, TURB_READ_MAX + 1, deadline)
        return rules.turbulence_read(json.loads(raw)) if len(raw) <= TURB_READ_MAX else None, None
    except urllib.error.HTTPError as e:
        e.close()
        wait = (e.headers.get("Retry-After") or "").strip()
        return None, int(wait) if re.match(r"[0-9]{1,6}\Z", wait) else None
    except Exception:
        return None, None


class TurbulenceWatch:
    """The app's TurbulenceWatch.swift: the forecast, read every ten minutes
    while a flight on the screen needs it, and matched to each flight's way.
    It is asked for in a thread of its own, so the flights never wait for it."""

    def __init__(self, clock, ask=None, spawn=None):
        self.clock, self.ask = clock, ask or turbulence_forecast
        self.spawn = spawn or (lambda work: threading.Thread(target=work, name="turbulence", daemon=True).start())
        self.kept = None                # (the forecast, when it was read, whether it was whole)
        self.not_before = self.misses = 0
        self.asking = False

    def look(self, f, here, dest, last, eta_s, airliner, rules, now):
        """What lies ahead of one flight (rules.turbulence_ahead), or None
        when nothing can be worked out. `f` keeps it until the next look."""
        self.read(rules, now)
        kept = self.kept
        if kept is None or not 0 <= now - kept[1] <= TURB_KEEP_S:
            return None
        key = (kept[1], tuple(dest))
        was = f.get("rough")
        if was and was[0] == key and 0 <= now - was[1] < TURB_LOOK_S:
            return was[2]
        got = rules.turbulence_ahead(kept[0], here, dest, last["altFt"], last.get("vrate"), last.get("gs") or 0,
                                     airliner, last["at"], eta_s, now)
        if got:
            got["stretches"] = [dict(s, points=[[round(x, 4) for x in p] for p in self.few(s["points"])]) for s in got["stretches"]]
        f["rough"] = (key, now, got)
        return got

    @staticmethod
    def few(points):
        """At most TURB_POINTS_MOST of a stretch's points, evenly, both ends kept."""
        n = len(points) - 1
        if n < TURB_POINTS_MOST:
            return points
        return [points[i * n // (TURB_POINTS_MOST - 1)] for i in range(TURB_POINTS_MOST)]

    def read(self, rules, now):
        if self.asking or _waiting(self.not_before, now):
            return
        self.asking = True

        def work():
            try:
                forecast, retry = self.ask(rules)
                self.took(forecast, retry, rules, int(self.clock()))
            except Exception:
                self.not_before = int(self.clock()) + TURB_EVERY_S
            finally:
                self.asking = False
        try:
            self.spawn(work)
        except RuntimeError:            # no thread to be had: again at the next look
            self.asking = False

    def took(self, forecast, retry, rules, now):
        whole = forecast is not None and rules.turbulence_whole(forecast)
        kept = self.kept
        # a whole forecast is not given up for a part of one while it is good
        if forecast is not None and (whole or kept is None or not 0 <= now - kept[1] <= TURB_KEEP_S or not kept[2]):
            self.kept = (forecast, now, whole)
        self.misses = 0 if whole else self.misses + 1
        # no answer, or part of one: again in a minute, then less often
        wait = TURB_EVERY_S if whole else min(TURB_EVERY_S, TURB_AGAIN_S << min(self.misses - 1, 4))
        self.not_before = now + max(wait, min(3600, retry or 0))


class RouteBook:
    """Where a flight number goes, for a flight added at the screen: from the
    relay's route records (POST /v1/routes), as on the map. Asked for in a
    thread of its own, one at a time, and kept for a day in memory."""

    def __init__(self, clock, ask=None, spawn=None):
        self.clock, self.ask = clock, ask or self.from_relay
        self.spawn = spawn or (lambda work: threading.Thread(target=work, name="route", daemon=True).start())
        self.kept = collections.OrderedDict()   # callsign -> (when, its stops, [] for no route, None for no answer, whether it was asked and missed)
        self.asking = None
        self.lock = threading.Lock()

    @staticmethod
    def from_relay(callsign):
        """Its stops, [] when it is known to have no route, None for no answer."""
        status, raw = hb.relay_fetch("POST", "/v1/routes", json.dumps({"callsigns": [callsign]}).encode(), timeout=10, limit=1 << 16)
        routes = json.loads(raw).get("routes") if status == 200 and len(raw) <= 1 << 16 else None
        if not isinstance(routes, dict) or callsign not in routes:
            return None
        stops = (routes[callsign] or {}).get("stops") or []
        out = []
        for s in stops[:12]:
            code = next((c for c in (s.get("iata"), s.get("icao")) if isinstance(c, str) and re.fullmatch(r"[A-Z0-9]{3,4}", c)), None)
            if code is None:
                return []
            city = s.get("city")
            try:
                pos = _place_on_earth([s.get("lat"), s.get("lon")])
            except (ValueError, TypeError):
                return []               # without its place it is no use here
            out.append({"code": code, "city": city[:40] if isinstance(city, str) and city.isprintable() else None, "pos": pos})
        return out if len(out) > 1 else []

    @staticmethod
    def can():
        """Whether a route can be asked for: "on"; "off", with health reports
        off; "norelay" on a radar built without one."""
        return "on" if hb.relay_on() else "off" if hb.RELAY_URL else "norelay"

    def look(self, callsign):
        """("known", stops), ("none", []), or ("asking" | "failed" | "off" | "norelay", [])."""
        now = self.clock()
        with self.lock:
            when, stops, missed = self.kept.get(callsign, (0, None, False))
            if stops is not None and 0 <= now - when < 86400:
                return ("known" if stops else "none"), stops
            if self.asking:
                return "asking", []
            if missed and 0 <= now - when < SHOWN_ROUTE_AGAIN_S:
                return "failed", []
            if self.can() != "on":
                return self.can(), []
            self.asking = callsign

        def work():
            got = None
            try:
                got = self.ask(callsign)
            except Exception:
                pass                    # no answer; never a line with a flight in it
            with self.lock:
                self.kept.pop(callsign, None)
                self.kept[callsign] = (self.clock(), got, got is None)
                while len(self.kept) > SHOWN_ROUTES_MOST:
                    self.kept.popitem(last=False)
                self.asking = None
        try:
            self.spawn(work)
        except RuntimeError:
            self.asking = None
        return "asking", []


def fold(text):
    """Lower case, without accents, its words a space apart (the app's
    AirportTable.fold): "São Paulo" and "SAO  PAULO" are one."""
    t = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c)).casefold()
    for a, b in (("ø", "o"), ("ł", "l"), ("đ", "d"), ("ð", "d"), ("ı", "i"), ("æ", "ae"), ("œ", "oe"), ("þ", "th"),
                 ("'", ""), ("\u2019", ""), ("\u2018", "")):
        t = t.replace(a, b)
    return " ".join("".join(c if c.isalnum() else " " for c in t).split())


class Places:
    """The airports, by code, name or city, from the radar's own table: what
    is typed goes nowhere. In the app's order (AirportTable.search)."""
    TWO_WAYS = {"saint": "st", "st": "saint", "fort": "ft", "ft": "fort", "mount": "mt", "mt": "mount"}

    @staticmethod
    def rows():
        try:
            with open(AIRPORTS_JSON, encoding="utf-8") as f:
                rows = json.load(f)["airports"]
            return [a for a in rows if isinstance(a, dict) and isinstance(a.get("code"), str) and _place_on_earth([a.get("lat"), a.get("lon")])]
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return []

    @classmethod
    def ways(cls, text):
        words = fold(text).split()
        return {" ".join(words), " ".join(cls.TWO_WAYS.get(w, w) for w in words)} - {""}

    @classmethod
    def rank(cls, a, q):
        code, icao = a["code"].lower(), str(a.get("icao") or "").lower()
        if code == q:
            return 0, 0, 0
        if icao == q:
            return 0, 0, 1
        size = 0 if a.get("size") == "large" else 1
        cities = set().union(*(cls.ways(c) for c in [a.get("city") or "", a.get("known") or "", *(a.get("also") or "").split("/")]))
        names = cls.ways(a.get("name") or "")
        if q in cities:
            return 1, size, 0
        if any(c.startswith(q) for c in cities):
            return 1, size, 1
        if any(n.startswith(q) for n in names):
            return 1, size, 2
        if code.startswith(q) or icao.startswith(q):
            return 1, size, 3
        words = {w for t in cities | names for w in t.split()} | {code, icao}
        rest = [w for w in q.split() if not any(x.startswith(w) for x in words)]
        if not rest:
            return 1, size, 4
        wide = {fold(a.get("state") or ""), fold(a.get("country") or "")}
        return (2, size, 0) if all(w in wide for w in rest) else None

    @classmethod
    def search(cls, text):
        q = fold(text)
        if len(q) < 2:
            return []
        found = [(r, not a.get("main"), a["code"], a) for a in cls.rows() for r in [cls.rank(a, q)] if r]
        found.sort(key=lambda x: x[:3])
        return [{"code": a["code"], "name": a.get("name") or a["code"], "where": ", ".join(x for x in (a.get("known") or a.get("city"), a.get("country")) if x),
                 "lat": a["lat"], "lon": a["lon"]} for _, _, _, a in found[:FIND_PLACES_MOST]]

    @classmethod
    def icao(cls, code):
        return next((a.get("icao") or None for a in cls.rows() if a["code"] == code), None)


def flights_between(a, b):
    """The callsigns on record from one airport to another, by their ICAO
    codes; None when this radar has no table."""
    want = (a + b + "\t").encode()
    try:
        with gzip.open(ROUTE_TABLE) as f:
            line = next((x for x in f if x.startswith(want)), None)
    except (OSError, EOFError, zlib.error):
        return None
    out = []
    for group in line.decode().rstrip("\n").split("\t")[1].split(";") if line else []:
        airline, _, numbers = group.partition(":")
        out += [airline + n for n in numbers.split(",")]
    return out


class FindBook:
    """One aircraft anywhere the network sees it, by its tail number or its
    address, from the relay (GET /v1/net/find), as in the app (#219). Asked
    for in a thread of its own, one at a time, once for each search."""

    def __init__(self, clock, ask=None, spawn=None):
        self.clock, self.ask = clock, ask or self.from_relay
        self.spawn = spawn or (lambda work: threading.Thread(target=work, name="find", daemon=True).start())
        self.kept = collections.OrderedDict()   # what was asked -> (when, "found" | "unseen" | "busy", the aircraft)
        self.asking = None
        self.lock = threading.Lock()

    @staticmethod
    def from_relay(kind, value):
        """(what came of it, the aircraft with its place dated `at`)."""
        status, raw = hb.relay_fetch("GET", f"/v1/net/find?{kind}={value}", timeout=10, limit=1 << 14)
        if status == 400:
            return "unseen", None
        doc = json.loads(raw) if status == 200 and len(raw) <= 1 << 14 else None
        if not isinstance(doc, dict) or type(doc.get("found")) is not bool:
            return "busy", None
        a, at = doc.get("aircraft"), doc.get("at")
        if not doc["found"]:
            return "unseen", None
        if not isinstance(a, dict) or type(at) not in (int, float):
            return "busy", None
        return "found", dict(a, at=at / 1000 - (a["seen_pos"] if type(a.get("seen_pos")) in (int, float) else 0))

    def look(self, kind, value):
        """("found", aircraft), or ("asking" | "unseen" | "busy" | "off" | "norelay", None)."""
        now, what = self.clock(), (kind, value)
        with self.lock:
            when, state, a = self.kept.get(what, (0, None, None))
            if state and 0 <= now - when < FIND_KEEP_S:
                return state, a
            if self.asking:
                return "asking", None
            if RouteBook.can() != "on":
                return RouteBook.can(), None
            self.asking = what

        def work():
            got = "busy", None
            try:
                got = self.ask(kind, value)
            except Exception:
                pass                    # no answer; never a line with an aircraft in it
            with self.lock:
                self.kept.pop(what, None)
                self.kept[what] = (self.clock(), *got)
                while len(self.kept) > FIND_KEPT_MOST:
                    self.kept.popitem(last=False)
                self.asking = None
        try:
            self.spawn(work)
        except RuntimeError:
            self.asking = None
        return "asking", None


# A tail number or an address, as the app reads one (FlightSearch.aircraftReading).
RE_US_TAIL = re.compile(r"N[1-9](?:[0-9]{0,4}|[0-9]{0,3}[A-HJ-NP-Z]|[0-9]{0,2}[A-HJ-NP-Z]{2})")
RE_DASHED_TAIL = re.compile(r"([A-Z][A-Z0-9]?|[0-9][A-Z])\s*-\s*([A-Z0-9]{1,5})")
RE_UNDASHED_TAIL = re.compile(r"[CDFGIM][A-Z]{4}|(?:VH|ZK|EI|PH|OO|HB|OE|SE|LN|OH|OY|EC|CS|SP|OK|HA|ZS|VT|TC|LX|ES|YL|LY|9H|A6|A7|9V|9M)[A-Z]{3}")


def read_aircraft(text):
    """("reg" | "hex", what to ask for), or None: it is no aircraft."""
    line = text.upper().strip()
    s = re.sub(r"[\s-]", "", line)
    dashed = RE_DASHED_TAIL.fullmatch(line)
    if RE_US_TAIL.fullmatch(s) or dashed and re.search("[A-Z]", dashed.group(2)) or RE_UNDASHED_TAIL.fullmatch(s):
        return "reg", s
    if re.fullmatch(r"[0-9A-F]{6}", s) and re.search("[0-9]", s):
        return "hex", s.lower()
    return None


class ShownFlights:
    """Where the flights are that the screen may show.

    In a thread of its own: the lists' thread can wait half a minute for a slow
    relay, and the flights would leave the screen meanwhile. That one gives it
    the lists it holds (`give`) and the antenna's aircraft (`saw`); this one
    keeps a copy of each flight, by its aircraft, and publishes what is drawn.
    One flight that several phones watch is one flight."""

    def __init__(self, detector, feed, clock=None, unit_key=None, ask=None, trails=None, rough=None, routes=None, finds=None):
        self.detector, self.feed = detector, feed
        self.clock = clock or time.time
        self.unit_key = unit_key or _unit_key
        self.around, self.trails = ask or around, trails or long_trails
        self.network_on = hb.relay_on
        self.rough = rough or TurbulenceWatch(lambda: self.clock())
        # Its own copies: these are read from another thread than the alerts'.
        self.types, self.hidden = TypeDb(), HiddenDb()
        self.table = {"groups": [], "private": NOTABLE_GROUPS["private"]}
        # whether they are here: not loaded until a flight needs them
        self.can_add = all(importlib.util.find_spec(m) for m in ("watchrules", "watchbox", "cryptography"))
        self.routes = routes or RouteBook(lambda: self.clock())
        self.finds = finds or FindBook(lambda: self.clock())
        self.find_lists, self.finding = (TypeDb(), HiddenDb()), threading.Lock()     # the search's own: it is answered in the server's threads
        self.lock = threading.Lock()    # for the next thirteen, which three threads touch
        self.phones = []                # every flight the phones' lists would show here
        self.own = self.read_own(self.clock())          # watch id -> a flight added at the screen
        self.own_turn = 0               # moves with each change a person made to them (AddedFlights)
        self.over = set()               # those that ended by themselves since: the phones weren't told
        self.offered = []               # both
        self.away = self.read_away(self.clock())        # watch id -> until when it stays off this screen
        kept = hb._json(SHOWN_AWAY)     # the same, as it is on storage: with anything else in it, it is written again
        self.away_saved = {i: t if type(t) is int else 0 for i, t in kept.items()} if isinstance(kept, dict) else {"": 0}
        self.given, self.turn = [], 0   # what is left of them, and a count of its changes
        self.away_n = 0                 # how many flights were taken off here
        self.rows = {}                  # what the screen calls a flight -> (its watches, when it last did)
        self.frame = None               # (when, the antenna's aircraft)
        self.out = None                 # (when, credit, flights, when the turbulence forecast was read, the list)
        self.ready = False
        self.saving = threading.Lock()
        self.own_saved = self.own_text() if self.own else "" if os.path.exists(SHOWN_OWN) else None     # the same, as it is on storage
        self.sharing = self.sharing_aircraft = False    # whether a phone is given the flights added here, and the aircraft
        self.salt = os.urandom(16)      # what a flight is called on the screen says nothing of it
        self.thread = self.server = None
        self.soon = threading.Event()   # a flight was added: the next look is now
        self.budget = None
        self.saved = SavedAircraft(self)
        self.forget()

    def forget(self):
        self.flights = {}               # (address, callsign) -> a flight whose aircraft is known
        self.waiting = {}               # (callsign, date, which day it is) -> the watch of one not found yet
        self.learned = {}               # the same -> the address found for it here
        self.refused = {}               # address -> when it was found to be hidden or private
        self.shut = {}                  # as `learned` -> when an aircraft flying it was: not on the list as one not found
        self.unsure = {}                # the same -> a watch whose aircraft flies something else just now: listed as not found
        self.flown = set()              # the watches of a flight that is over, once its aircraft flies the next day's
        self.tapped = {}                # a flight added from an aircraft's details -> that aircraft, and where it was
        self.question = None            # the one being answered
        self.no_network_until = 0
        self.credit = SHOWN_CREDIT

    # ---- from the lists' thread

    def give(self, held):
        """The lists as they are now: of each, the flights that may be shown,
        with no phone, no secret and nothing of what it wants to be told."""
        given = [dict({k: copy.deepcopy(w[k]) for k in ("id", "created", "target", "matched", "schedule") if k in w},
                      until=min(p["until"], w.get("expires", p["until"])))
                 for _, p in sorted(held.items()) for w in p["watches"]
                 if w.get("show") is True and w["target"]["kind"] == "flight"]
        aircraft = SavedAircraft.of_phones(held)
        with self.lock:
            self.phones, now = given, self.clock()
            self.saved.phones = aircraft
            self.away = {i: t for i, t in self.away.items() if t > now}
            if held:                    # with no list at all nothing is known of what a phone wants
                until = {w["id"].lower(): int(w["until"]) for w in given + aircraft}
                # A phone that stopped showing a flight and shows it again wants it back.
                self.away = {i: until[i] for i in self.away if i in until}
            else:
                self.sharing = self.sharing_aircraft = False
            self.offer()
            was = self.away_saved       # a list made again lasts longer; once a day is often enough to write
            changed = self.away.keys() != was.keys() or any(t - was[i] > 86400 for i, t in self.away.items())
        if changed:
            self.save_away()

    def offer(self):
        """Under the lock."""
        self.offered = self.phones + list(self.own.values())
        self.choose()

    def choose(self):
        """What is shown of what is offered. Under the lock."""
        given = [w for w in self.offered if w["id"].lower() not in self.away]
        if [w["id"] for w in given] != [w["id"] for w in self.given]:
            self.turn += 1              # a look under way was at other flights: it isn't published
        self.given = given
        off = [w for w in self.offered if w["id"].lower() in self.away]
        self.away_n = len({(w["target"].get("callsign"), w["target"].get("date")) if w["target"].get("callsign") else w["id"] for w in off}) \
            + len({x["hex"] for x in self.saved.phones if x["id"] in self.away})
        if not given:
            self.out, self.ready = None, True

    # ---- from the screen: Remove, and Put back

    def remove(self, name):
        """Take a flight or an aircraft off this screen: every phone's watch of
        it. The lists stay as they are, and so do the alerts. One added here is
        gone for good. False: no such row."""
        with self.lock:
            planes = self.saved.rows.pop(name, None)
            if planes:
                self.away.update({x["id"]: int(x["until"]) for x in self.saved.phones if x["id"] in planes})
                self.saved.own = {i: x for i, x in self.saved.own.items() if i not in planes}
                self.saved.turn += 1
                self.choose()
        if planes:
            self.save_away()
            self.saved.save()
            return True
        with self.lock:
            ids, _ = self.rows.pop(name, (None, 0))
            if not ids:
                return False
            until = {w["id"].lower(): int(w["until"]) for w in self.phones}
            self.away.update({i: until[i] for i in ids if i in until})
            if ids & (self.own.keys() | self.over):
                self.person_changed()
            self.own = {i: w for i, w in self.own.items() if i not in ids}
            out = self.out
            self.offer()
            if self.out is not None:    # gone at once, not at the next look
                at, credit, flights, forecast_at, listed = out
                gone = {r["hex"] for r in listed if r["id"] == name}
                self.out = (at, credit, [f for f in flights if f["hex"] not in gone], forecast_at, [r for r in listed if r["id"] != name])
        self.save_away()
        self.save_own()
        return True

    def put_back(self):
        with self.lock:
            self.away = {}
            self.choose()
        self.save_away()

    @staticmethod
    def read_away(now):
        d = hb._json(SHOWN_AWAY)
        d = d if isinstance(d, dict) else {}
        return {i: t for i, t in list(d.items())[:SHOWN_AWAY_MOST] if RE_UUID.match(i) and type(t) is int and now < t <= now + 2 * WATCH_LIFE_S}

    def save_away(self):
        with self.saving:
            with self.lock:
                away = self.away_saved = dict(self.away)
            try:
                if away:
                    _write_private(SHOWN_AWAY, json.dumps(away, separators=(",", ":")), lasting=True)
                else:
                    _remove(SHOWN_AWAY)
            except OSError:
                pass                    # off the screen all the same, until a restart

    # ---- from the screen: Add a flight

    @staticmethod
    def airlines():
        """The airlines the network is asked about, as in the app's form:
        their two-character codes -> their callsigns' three letters."""
        table = {}
        for icao in sorted(set(AIRLINES) - set(SHOWN_NOT_AIRLINES)):
            if AIRLINES[icao].get("iata"):
                table.setdefault(AIRLINES[icao]["iata"], []).append(icao)
        return table

    def add_flight(self, d):
        """What the screen's form asks: {"number"} for what can be meant by
        it, {"route"} for where a callsign goes, {"add"} to add one. And of
        "Add an aircraft": {"aircraft"} to add one or a type, {"reach"} for how
        near is near. None: it makes no sense."""
        if isinstance(d, dict) and len(d) == 1 and "aircraft" in d:
            return self.saved.add(d["aircraft"])
        if isinstance(d, dict) and len(d) == 1 and "reach" in d:
            return self.saved.reach(d["reach"])
        modules = _watch_modules()
        if modules is None or not isinstance(d, dict) or len(d) != 1:
            return None
        rules, (what, v) = modules[0], next(iter(d.items()))
        if what == "number" and isinstance(v, str) and len(v) <= 12:
            got = rules.read_number(v, self.airlines())
            if got["kind"] in ("invalid", "unknown_airline"):
                return {"problem": got["kind"]}
            return {"choices": [{"callsign": c, "airline": (AIRLINES.get(c[:3]) or {}).get("name")}
                                for c in got.get("callsigns") or [got["callsign"]]]}
        if what == "route" and isinstance(v, str) and rules.read_number(v, {}).get("callsign") == v:
            state, stops = self.routes.look(v)
            return {"route": state, "stops": [{"code": s["code"], "city": s["city"]} for s in stops], "asked": self.scheduled(v, rules)}
        return self.add_own(v, rules) if what == "add" else None

    def find(self, d):
        """What the screen's search asks: {"place"} for airports, {"route"}
        for the flights on record between two of them, {"aircraft"} for one by
        its tail number, its address or a flight's callsign. None: it makes no
        sense. What was typed is neither kept on storage nor logged."""
        if not isinstance(d, dict) or len(d) != 1:
            return None
        what, v = next(iter(d.items()))
        if what == "place" and isinstance(v, str) and len(v) <= 60:
            return {"places": Places.search(v)}
        if what == "route" and isinstance(v, list) and len(v) == 2 and all(isinstance(c, str) and len(c) <= 8 for c in v):
            return self.find_route(*v)
        if what == "aircraft" and isinstance(v, str) and len(v) <= 12:
            return self.find_aircraft(v)
        return None

    def find_route(self, a, b):
        modules, ends = _watch_modules(), [Places.icao(c) for c in (a, b)]
        if modules is None or a == b or not all(ends):
            return {"problem": "invalid"}
        got = flights_between(*ends)
        if got is None:
            return {"problem": "norecords"}
        rules = modules[0]
        got = [c for c in got if rules.read_number(c, {}).get("callsign") == c]
        # The airlines this radar knows first: theirs the network is asked about.
        got.sort(key=lambda c: (not self.scheduled(c, rules), c[:3], len(re.match(r"[0-9]*", c[3:]).group()), c))
        return {"flights": [{"callsign": c, "airline": (AIRLINES.get(c[:3]) or {}).get("name")} for c in got[:FIND_FLIGHTS_MOST]],
                "more": max(0, len(got) - FIND_FLIGHTS_MOST)}

    def find_aircraft(self, text):
        modules, asked, out = _watch_modules(), read_aircraft(text), {}
        if modules:
            got = modules[0].read_number(text, self.airlines())
            out["callsigns"] = got.get("callsigns") or ([got["callsign"]] if got.get("callsign") else [])
            if got["kind"] == "airline" and asked and asked[0] == "hex":
                asked = None            # "AA 1234" is that flight only, as in the app
        if asked is None:
            return out if out.get("callsigns") else {"problem": "invalid"}
        state, a = self.finds.look(*asked)
        if state == "found":
            # One that may not be shown reads as one not in the air.
            with self.finding:
                a = self.found(a) if flag_source(*self.find_lists) != "none" and self.detector.notable.loaded else None
            state = "found" if a else "unseen"
        return dict(out, state=state, **({"aircraft": a} if a else {}))

    def found(self, a):
        """What the screen is told of it, or None."""
        hex_, flags = a.get("hex"), a.get("dbFlags")
        try:
            pos = _place_on_earth([a.get("lat"), a.get("lon")])
        except (ValueError, TypeError):
            return None
        age = self.clock() - a["at"]
        if not isinstance(hex_, str) or not RE_ADDRESS.match(hex_) or not -SHOWN_OLD_S < age < WATCH_FAILED_POLL_S or self.hides(hex_.lower(), flags, *self.find_lists):
            return None
        out = {"hex": hex_.lower(), "lat": pos[0], "lon": pos[1], "seen_pos": round(max(0, age), 1), "dbFlags": hidden_flags(hex_, flags)}
        for k, v in (("flight", a.get("flight")), ("reg", a.get("r")), ("type", a.get("t"))):
            if isinstance(v, str) and v.strip() and len(v) <= 12 and v.isprintable():
                out[k] = v.strip()
        for k, v in (("alt", 0 if a.get("alt_baro") == "ground" else a.get("alt_baro")), ("gs", a.get("gs")), ("track", a.get("track"))):
            if type(v) in (int, float) and math.isfinite(v):
                out[k] = v
        return out

    @staticmethod
    def left_on(rules, origin, pos, now):
        """The day, where it left, that an aircraft in the air there now set
        out, at cruising speed: one tapped late may have left the day before."""
        left = now - rules.distance_nm(origin, pos) / rules.MATCH_CRUISE_KT * 3600
        return time.strftime("%Y-%m-%d", time.gmtime(left + origin[1] * 240))

    def add_own(self, v, rules):
        """`seen`: the aircraft it was tapped on, and where that was. It is
        looked for there first, and it says the day: none is given with it."""
        if not isinstance(v, dict) or set(v) - {"number", "callsign", "date", "leg", "seen"} or "seen" in v and "date" in v:
            return None
        # Before anything is asked about it, what was typed is a flight.
        if not all(isinstance(v.get(k), str) for k in ("number", "callsign")) or len(v["number"]) > 12:
            return None
        number, callsign = v["number"], v["callsign"]
        got = rules.read_number(number, self.airlines())
        if callsign not in (got.get("callsigns") or [got.get("callsign")]):
            return None
        seen = v.get("seen")
        if "seen" in v:
            if not isinstance(seen, dict) or set(seen) != {"hex", "lat", "lon"} or not isinstance(seen["hex"], str) or not RE_ADDRESS.match(seen["hex"]):
                return None
            try:
                seen = {"hex": seen["hex"].lower(), "pos": _place_on_earth([seen["lat"], seen["lon"]]), "asked": False}
            except (ValueError, TypeError):
                return None
            leg, stops = v.get("leg", 0), self.routes.look(callsign)[1]
            if len(stops) < 2:
                return {"problem": "route"}
            if type(leg) is not int or not 0 <= leg < len(stops):
                return None
            v = dict(v, date=self.left_on(rules, stops[leg]["pos"], seen["pos"], self.clock()))
        if not isinstance(v.get("date"), str):
            return None
        day, now = rules.day_start(v["date"]), int(self.clock())
        if day is None or not -3 * 86400 < day - now < SHOWN_OWN_AHEAD_S:
            return {"problem": "date"}
        w = {"id": str(uuid.uuid4()), "created": now, "matched": {}, "until": day + SHOWN_OWN_LIFE_S,
             "target": {"kind": "flight", "number": "".join(c for c in number.upper() if c.isalnum()), "date": v["date"], "dateIs": "departure", "callsign": callsign}}
        leg = v.get("leg", 0)
        if type(leg) is not int or leg < 0:
            return None
        stops = self.routes.look(callsign)[1]
        if len(stops) < 2:
            return {"problem": "route"}     # the rules find no flight without one
        if leg > len(stops) - 2 or len(stops) > 2 and "leg" not in v:
            return None
        a, b = stops[leg:leg + 2]
        w["matched"] = {"origin": a["code"], "destination": b["code"], "originPos": a["pos"], "destinationPos": b["pos"]}
        with self.lock:
            there = next((x for x in self.own.values() if x["target"]["callsign"] == callsign and x["target"]["date"] == v["date"]), None)
            if there and seen and (there["matched"].get("over") is True or there["matched"].get("elsewhere") is True
                                   or there["matched"].get("state") in ("landed", "probably_landed")):
                if self.frame and now - self.frame[0] < 30 and any(
                        isinstance(a, dict) and a.get("hex") == seen["hex"] and a.get("alt_baro") == "ground"
                        for a in self.frame[1].get("aircraft") or []):
                    return {"ok": True}     # it has only just landed: it is over, as its row says
                # Over, and here it is in the air: it flies again, or had not
                # landed. It starts afresh, under the same id: a phone's alerts
                # for it go by that.
                w["id"] = there["id"]
                self.learned.pop(self.day(there, rules), None)
                self.flights = {k: f for k, f in self.flights.items() if there["id"] not in f["ids"]}
                there = None
            if there:
                same = all(there["matched"].get(k) == w["matched"][k] for k in ("origin", "destination"))
                if same and seen:
                    self.tapped[there["id"]] = dict(seen, at=now)
                    self.soon.set()
                return {"ok": True} if same else {"problem": "there"}
            if len(self.own) >= SHOWN_OWN_MOST:
                return {"problem": "full"}
            self.own = {**self.own, w["id"]: w}
            if seen:
                self.tapped[w["id"]] = dict(seen, at=now)
            self.person_changed()
            at, credit, flights, forecast_at, listed = self.out or (0, None, [], None, [])
            self.offer()
            key = self.day(w, rules)
            name = self.called(key)
            if name not in self.rows:   # on the list at once, not at the next look
                row = dict(self.listed(key, w, None, True, rules), here=True, shared=True, addedAt=None)
                self.out, self.ready = (self.clock(), credit, flights, forecast_at, listed + [row]), True
                self.rows[name] = ({w["id"]}, now)
        self.save_own()
        self.soon.set()
        return {"ok": True}

    def added(self):
        """The flights added here, for the phones: what was typed, the day and
        the route. Never its aircraft, or how it stands."""
        with self.lock:
            return [{"id": i, **{k: w["target"][k] for k in ("number", "callsign", "date")},
                     "from": {"code": w["matched"]["origin"], "pos": list(w["matched"]["originPos"])},
                     "to": {"code": w["matched"]["destination"], "pos": list(w["matched"]["destinationPos"])}}
                    for i, w in sorted(self.own.items()) if w["target"].get("number") and all(k in w["matched"] for k in SHOWN_ROUTE_KEYS)]

    def person_changed(self):
        """With the lock held: the phones are to be given what there is now."""
        self.own_turn += 1
        self.over = set()

    def end(self, ids):
        """Taken off on a phone: gone here for good too, and from the other
        phones, also when it is over here already."""
        self.saved.end(ids)
        with self.lock:
            if not ids & (self.own.keys() | self.over):
                return
            self.own = {i: w for i, w in self.own.items() if i not in ids}
            self.person_changed()
            self.offer()
        self.save_own()

    def keep_own(self, rules, now):
        """After a look. A phone keeps for itself how its flight stands, and
        ends it; for one added here this radar does both."""
        known = {}
        with self.lock:
            if not self.own:
                return
            for f in self.flights.values():
                known.update({i: f["m"] for i in f["ids"] if i in self.own})
            own = {}
            for i, w in self.own.items():
                route = {k: w["matched"][k] for k in SHOWN_ROUTE_KEYS if k in w["matched"]}
                # (one tapped while that look was under way has just begun afresh)
                if i in known and i not in self.tapped:
                    w = dict(w, matched=dict(route, **known[i]))
                # One that is over is no longer followed, and is judged as it was.
                if now >= w["until"] or rules.expired(w, now) or i in self.flown:
                    continue
                # Its aircraft flies as another flight: it is looked for again.
                # Or may not be shown: it stays, as one never heard. If it went
                # just then, that would tell that a hidden aircraft flies it.
                if i not in known and w["matched"].get("hex"):
                    w = dict(w, matched=route)
                own[i] = w
            self.over |= self.own.keys() - own.keys()
            self.own = own
            self.offer()
        self.save_own()

    def own_text(self):
        """What is kept of them on storage: of its aircraft nothing, until it
        has landed, and then not where it was."""
        def kept(m):
            over = m.get("over") is True or m.get("state") in ("landed", "probably_landed")
            out = {k: v for k, v in m.items() if k in SHOWN_ROUTE_KEYS or over and k != "last"}
            # Without where it was, its aircraft's next flight can't be told from it.
            return dict(out, over=True) if m.get("state") == "probably_landed" else out
        return json.dumps([{**{k: w[k] for k in ("id", "created", "target")}, "matched": kept(w["matched"])} for w in self.own.values()],
                          separators=(",", ":"), sort_keys=True)

    @staticmethod
    def read_own(now):
        out = {}
        try:
            with open(SHOWN_OWN) as f:
                rows = json.load(f)
        except (OSError, ValueError, RecursionError):
            return out
        modules = _watch_modules()
        for d in rows[:SHOWN_OWN_MOST] if modules and isinstance(rows, list) else []:
            try:
                w = _fields(d, {k: _WATCH[k] for k in ("id", "created", "target", "matched")}, ("id", "created", "target"))
                day = modules[0].day_start(w["target"].get("date"))
                if w["target"]["kind"] != "flight" or not w["target"].get("callsign") or day is None or day - now > SHOWN_OWN_AHEAD_S \
                        or "destinationPos" not in w.get("matched", {}):
                    continue
            except (ValueError, TypeError, OverflowError, RecursionError):
                continue
            w["id"] = w["id"].lower()
            out[w["id"]] = dict(w, until=day + SHOWN_OWN_LIFE_S)
        return out

    def save_own(self):
        with self.saving:
            with self.lock:
                text = self.own_text() if self.own else None
            if text == self.own_saved:
                return
            try:
                if text:
                    _write_private(SHOWN_OWN, text, lasting=True)
                else:
                    _remove(SHOWN_OWN)
                self.own_saved = text
            except OSError:
                pass                    # on the screen all the same, until a restart

    def forgotten(self):
        """The radar was erased: its file is gone from under this program. A
        file with nothing left to show is taken away."""
        if self.own_saved == "":
            self.save_own()
        with self.saving:
            if self.own_saved is None or os.path.exists(SHOWN_OWN):
                return
            self.own_saved = None
            with self.lock:
                self.own = {}
                self.person_changed()
                self.offer()

    def saw(self, doc):
        with self.lock:
            self.frame = (self.clock(), doc)

    # ---- its own thread

    def start(self):
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self.run, name="shown", daemon=True)
            self.thread.start()

    def run(self):
        while True:
            try:
                if self.server is None:
                    self.server = ShownServer(SHOWN_LISTEN, self)
                    threading.Thread(target=self.server.serve_forever, name="shown-server", daemon=True).start()
            except OSError:
                pass                    # its port is taken: again at the next look
            try:
                self.tick()
            except Exception:
                pass                    # never a traceback with a flight in it; what is published goes by itself
            self.soon.wait(POLL_S)
            self.soon.clear()

    def tick(self):
        self.forgotten()
        try:
            self.saved.tick()
        except Exception:
            pass                        # it costs the flights nothing
        with self.lock:
            given, turn, frame = self.given, self.turn, self.frame
        if not given:
            if self.flights or self.waiting or self.refused:
                self.forget()
            return
        modules = _watch_modules()
        if modules is None:
            return
        rules, now = modules[0], int(self.clock())
        doc = frame[1] if frame and 0 <= self.clock() - frame[0] <= POLL_S + 2 else self.feed()
        if not doc:
            return                      # the core feed is down: so is the screen's way here
        if doc.get("flags") not in ("installed", "weekly", "both") or not isinstance(doc.get("aircraft"), list):
            return self.publish(turn, None, [], None, {})        # who is hidden can't be told: nothing is shown
        self.refused = {h: t for h, t in self.refused.items() if now - t < SHOWN_REFUSED_S}
        self.shut = {d: t for d, t in self.shut.items() if now - t < SHOWN_REFUSED_S}
        records = self.antenna(doc, now, rules)
        self.follow(given, records, rules, now, listening=records is not None)
        # Started again, with a flight held back for the network's word: the
        # screen keeps what it has until that is in, or the flight would leave it.
        first = not self.ready and any(self.held_back(f, rules, now) for f in self.flights.values())
        if not first:
            self.publish(turn, *self.drawn(rules, now))
        records, missed = self.look_beyond(rules, now)
        now = int(self.clock())
        if records is not None:
            self.follow(given, records, rules, now, missed=missed)
        if records is not None or first:
            self.publish(turn, *self.drawn(rules, now))
        self.keep_own(rules, now)

    def publish(self, turn, credit, flights, forecast_at, listed):
        """`listed`: {what the screen calls it: (its row in the list, its watches)}."""
        now = self.clock()
        with self.lock:
            if turn == self.turn:
                for row, ids in listed.values():
                    row["here"] = all(i in self.own for i in ids)       # added here, and no phone shows it too
                    row["shared"] = any(i in self.own for i in ids)     # added here: removed, it goes from every phone
                    made = min((w["created"] for w in self.given if w["id"].lower() in ids), default=0)
                    row["addedAt"] = made if not row["shared"] and abs(now - made) < SHOWN_ADDED_S else None       # a phone did, just now
                self.out, self.ready = (now, credit, flights, forecast_at, [row for row, _ in listed.values()]), True
                self.rows = {n: x for n, x in self.rows.items() if 0 <= now - x[1] < SHOWN_TOKEN_S}
                self.rows.update({n: (ids, now) for n, (_, ids) in listed.items()})

    def answer(self):
        """What the screen gets, or None before the first look."""
        now = self.clock()
        with self.lock:
            if not self.ready:
                return None
            at, credit, flights, forecast_at, listed = self.out or (now, None, [], None, [])
            away, aircraft = self.away_n, self.saved.listed()
        if not abs(now - at) <= SHOWN_OLD_S:
            credit, flights, forecast_at, listed = None, [], None, []
        return {"v": 1, "now": int(now), "credit": credit, "forecastAt": forecast_at, "flights": flights, "list": listed, "removed": away, "add": self.can_add,
                "routes": self.routes.can(), "find": True, "aircraft": aircraft, "shares": self.sharing, "sharesAircraft": self.sharing_aircraft}

    # ---- the aircraft records, each with its position dated by this clock

    def hides(self, hex_, flags=None, types=None, hidden=None):
        """Hidden, or in a category about private people: by the aircraft's
        own record and everything this radar has."""
        listed = self.detector.notable.get(hex_)
        return hidden_flags(hex_, flags, (types or self.types).lookup(hex_, remember=False), hidden or self.hidden) != 0 \
            or bool(isinstance(listed, list) and listed and listed[0] in self.table["private"])

    @staticmethod
    def index(records, rules):
        by_address, by_callsign = {}, {}
        for r in records:
            by_address.setdefault(r["hex"], []).append(r)
            if isinstance(r.get("flight"), str):
                by_callsign.setdefault(rules.normal_callsign(r["flight"]), set()).add(r["hex"])
        return by_address, by_callsign

    def antenna(self, doc, now, rules):
        """The antenna's aircraft, or None while the receiver says nothing."""
        heard = doc.get("heardAt")
        if type(heard) not in (int, float) or not abs(now - heard) <= SHOWN_OLD_S:
            return None
        out = []
        for r in doc["aircraft"]:
            if isinstance(r, dict) and isinstance(r.get("hex"), str) and r.get("source") == "antenna":
                age = r.get("seenPos")
                age = rules.rnd(age) if type(age) in (int, float) and math.isfinite(age) else 0
                out.append(dict(r, hex=r["hex"].lower(), seenPos=now - int(heard) + age))
        return self.index(out, rules)

    def network(self, doc, now, rules):
        out = []
        for a in doc["ac"]:
            if not isinstance(a, dict) or not isinstance(a.get("hex"), str) or not RE_ADDRESS.match(a["hex"]):
                continue
            age = a.get("seen_pos")
            if type(age) not in (int, float) or not 0 <= age <= WATCH_FAILED_POLL_S:
                continue                # a position nobody can date is no position
            r = dict(a, hex=a["hex"].lower(), source="network", seenPos=age)
            r.pop("seen_pos")
            out.append(r)
        return self.index(out, rules)

    # ---- the flights

    @staticmethod
    def day(w, rules):
        """What a flight not found yet goes by, or None: no callsign, nothing to find it by."""
        t = w["target"]
        callsign = rules.normal_callsign(t.get("callsign"))
        return (callsign, t.get("date"), t.get("dateIs") or "departure") if callsign else None

    def sort(self, given, rules, now):
        """(found, unfound): {(address, callsign): [watches]} and {day: [watches]}.
        By the aircraft first: two phones may have written one flight down
        differently. One aircraft's next flight is another flight."""
        aircraft, unfound, off = {}, {}, {}
        # What one phone knows of a flight, or this radar, is so for every phone's.
        known = dict(self.learned)
        for w in given:
            hex_ = (w.get("matched") or {}).get("hex")
            if hex_ and now < w["until"] and not rules.expired(w, now):
                known[self.day(w, rules)] = hex_
        for w in given:
            m = w.get("matched") or {}
            if now >= w["until"] or rules.expired(w, now) or w["id"].lower() in self.flown:
                continue
            day = self.day(w, rules)
            # One tapped a moment ago is the aircraft it was tapped on, not the
            # one another list of it came in on.
            hex_ = m.get("hex") or day and not self.tap({"ids": [w["id"].lower()]}, now) and known.get(day)
            if hex_ and hex_ not in (m.get("rejected") or []):
                if hex_ not in self.refused:
                    aircraft.setdefault(hex_, []).append((day[0] if day else rules.normal_callsign(m.get("callsign")), w))
                elif day:
                    off.setdefault(day, []).append(w)
            elif day:
                unfound.setdefault(day, []).append(w)
        for day, watches in off.items():        # its aircraft may not be shown: one added here goes on as not found
            if any(w["id"].lower() in self.own for w in watches + unfound.get(day, [])):
                unfound.setdefault(day, []).extend(watches)
        found = {}
        for hex_, rows in aircraft.items():
            names = list(dict.fromkeys(name for name, _ in rows if name)) or [""]
            for name, w in rows:
                found.setdefault((hex_, name or names[0]), []).append(w)
        return found, unfound

    @staticmethod
    def one(key, watches, matched):
        """The one watch that stands for all of a flight's: what a person chose
        comes from the phone that knows most of the route, and of those the
        one that heard of it last."""
        best = max(watches, key=lambda w: (bool((w.get("matched") or {}).get("destinationPos")), bool(w["target"].get("callsign")),
                                           (w.get("matched") or {}).get("lastSeenAt") or 0))
        w = {"id": "|".join(str(k) for k in key), "created": best["created"], "target": best["target"], "moments": [],
             "matched": dict({k: v for k, v in (best.get("matched") or {}).items() if k not in WATCH_AIRCRAFT_KEYS and k != "fired"},
                             **matched)}
        if "schedule" in best:
            w["schedule"] = best["schedule"]
        return w

    @staticmethod
    def newest(sides):
        """What is known of an aircraft, from whoever heard it last; the last
        position is the newest of all."""
        def seen(m):
            return max(m.get("lastSeenAt") or 0, (m.get("last") or {}).get("at") or 0)
        best = max(sides, key=seen)     # of two alike the first, which is this radar's own
        m = {k: best[k] for k in (*WATCH_AIRCRAFT_KEYS, "fired") if k in best}
        last = max((s["last"] for s in sides if s.get("last")), key=lambda p: p["at"], default=None)
        if last:
            m["last"] = last
        for k in ("airborneAt", "firstMatchedAt", "reg", "callsign") if m.get("state") in SHOWN_STATES else ():
            known = next((s[k] for s in sides if k in s), None)
            if known is not None:
                m.setdefault(k, known)
        return m

    def follow(self, given, records, rules, now, missed=None, listening=False):
        """One look: `records` are the antenna's aircraft or the network's.
        `missed` is the flight the network was asked about, when its answer
        was whole: not in it, it is silent. `listening`: they are what the
        antenna hears just now, which misses a flight inside the ring."""
        records, waiting, unsure = records or ({}, {}), {}, {}
        for day, watches in self.sort(given, rules, now)[1].items():
            w = dict(self.one(day, watches, {}), ids=[x["id"].lower() for x in watches])
            rejected = sorted({h for x in watches for h in (x.get("matched") or {}).get("rejected") or []})
            if rejected:
                w["matched"]["rejected"] = rejected
            mine = self.mine(w, records, rules)
            if any(rules.refusal(None, r, self.table) for r in mine if r["hex"] not in rejected):
                self.shut[day] = now
            if all(i in self.own for i in w["ids"]):
                self.settle(w, mine, rules, now)
            out = self.step(w, mine, rules, now)
            m = (out or w).get("matched") or {}
            if m.get("hex"):
                self.learned[day] = m["hex"]
                self.next_day((m["hex"], day[0]), m, watches)
                self.flights.setdefault((m["hex"], day[0]), dict(self.fresh(m), awaited=day in self.waiting))
                if self.budget:
                    self.budget.forget(w["id"])
            else:
                waiting[day] = w
        for w in given:
            m = w.get("matched") or {}
            if m.get("hex") and w["id"].lower() not in self.flown:
                self.next_day((m["hex"], rules.normal_callsign(w["target"].get("callsign"))), m, [w])
        self.flown &= {w["id"].lower() for w in given}
        with self.lock:
            self.tapped = {i: t for i, t in self.tapped.items() if 0 <= now - t["at"] < SHOWN_TAP_S}
        found, flights = self.sort(given, rules, now)[0], {}
        for key, watches in found.items():
            f = self.flights.get(key) or next((f for k, f in self.flights.items() if k[0] == key[0] and k not in found
                                                    and self.same_leg(f, watches)), None) \
                or dict(self.fresh(None), awaited=any(self.day(w, rules) in self.waiting for w in watches))
            try:
                f = self.move(key, f, watches, records, rules, now, missed, listening)
            except Exception:
                f = None                # this one is not shown; the others are
            if f:
                flights[key] = f
            elif key[0] not in self.refused or any(w["id"].lower() in self.own for w in watches):
                for w in watches:
                    day = self.day(w, rules) or (w["id"],)
                    unsure[day] = dict(self.one(day, [w], {}), ids=[*unsure.get(day, {}).get("ids", []), w["id"].lower()])
        self.shut.update({d: now for d, h in self.learned.items() if h in self.refused})
        days = {self.day(w, rules) for w in given}
        self.learned = {d: h for d, h in self.learned.items() if d in days and h not in self.refused}
        self.flights, self.waiting, self.unsure = flights, waiting, unsure

    def settle(self, w, mine, rules, now):
        """One that left within an hour of midnight could be the day before's
        or after's (watch rules, section 3). A phone asks its person; for one
        added here it is this one if it left on the day itself. And one added
        from an aircraft's details is that aircraft, while it flies as this."""
        air = [rules.aircraft_from(r, now, self.table) for r in mine]
        tap = self.tap(w, now)
        if tap and not w["matched"].get("hex"):
            want = rules.normal_callsign(w["target"].get("callsign"))
            a = next((a for a in air if a["hex"] == tap["hex"] and not a["refused"] and a["pos"] and not a["ground"]
                      and now - a["at"] <= rules.MATCH_STALE_S and a["flight"] and rules.normal_callsign(a["flight"]) == want), None)
            if a:
                w["matched"].update({"hex": a["hex"], "callsign": want, "firstMatchedAt": now}, **({"reg": a["reg"]} if a.get("reg") else {}))
                with self.lock:             # found: the tap has done its work
                    self.tapped = {i: t for i, t in self.tapped.items() if i not in w["ids"]}
                return
        try:
            _, found, doubt = rules.candidates(w, air, now)
        except Exception:
            return
        if doubt != "edge":
            return
        a = next(a for a in air if a["hex"] == found[0])
        origin = w["matched"]["originPos"]
        away = rules.distance_nm(origin, a["pos"])
        left = now if a["ground"] or away <= rules.MATCH_ORIGIN_NM else a["at"] - away / rules.MATCH_CRUISE_KT * 3600
        start = rules.day_start(w["target"]["date"]) - origin[1] * 240
        if start <= left < start + 86400:
            w["matched"].update({"hex": a["hex"], "callsign": rules.normal_callsign(a["flight"]), "firstMatchedAt": now},
                                **({"reg": a["reg"]} if a.get("reg") else {}))

    def tap(self, w, now):
        """The aircraft this flight was tapped on a moment ago, or None."""
        return next((t for t in (self.tapped.get(i) for i in w.get("ids") or []) if t and 0 <= now - t["at"] < SHOWN_TAP_S), None)

    def next_day(self, key, m, watches):
        """An airline can fly one number with one aircraft day after day.
        `watches` are found on an aircraft (as `m` says) whose flight under
        this number is kept here: when that one is over, was another watch's
        and was heard before, this is the next, and starts afresh."""
        f = self.flights.get(key)
        was = f and f["m"]
        if not was or f["ids"] & {w["id"].lower() for w in watches}:
            return
        over = ("landed", "probably_landed", "lost")
        if (was.get("over") is True or was.get("state") in over) and m.get("over") is not True and m.get("state") not in over \
                and (m.get("lastSeenAt") or 0) > (was.get("lastSeenAt") or 0):
            self.flown |= f["ids"]
            del self.flights[key]

    @staticmethod
    def same_leg(f, watches):
        """Whether what is kept of an aircraft is of these watches' flight, now
        under another number, and not of the one it flew before."""
        def flown(m):
            return (m.get("last") or {}).get("callsign") or m.get("callsign")
        was = flown(f["m"] or {})
        return any(flown(w.get("matched") or {}) in (None, was) for w in watches)

    @staticmethod
    def fresh(m):
        return {"m": m, "ids": set(), "watch": None, "trail": [], "network": False, "seeded": False, "seed_at": 0,
                "since": None, "told": False,       # when it was first looked at, and whether anybody has spoken of it since
                "news": {}}                         # each moment it has reached, and when this found out: None when it is old news

    @staticmethod
    def news(f, now):
        """What it has reached, with when that was found out. What it had
        reached before it was first looked at here is no news, unless it has
        only just happened; and a phone's rules say how old is too old."""
        out, first = dict(f["news"]), f["watch"] is None and not f.get("awaited")
        for x in f["m"].get("fired") or []:
            word = x["moment"]
            if word in out or word not in ("took_off", "heard", "approach", "landed"):
                continue
            old = SHOWN_NEWS_S if first else WATCH_TOO_OLD_S.get(word, WATCH_TOO_OLD_ELSE_S)
            # worked out from a later flight of the same aircraft: nobody saw it land
            guessed = word == "landed" and x.get("certain") is False and x.get("timeEstimated")
            out[word] = None if guessed or now - x["at"] > old else now
        return out

    def mine(self, w, records, rules):
        """The records that matter to one flight, marked when hidden by
        anything this radar knows."""
        return [dict(r, dbFlags=HIDDEN_MASK) if r["hex"] in self.refused or self.hides(r["hex"], r.get("dbFlags")) else r
                for r in WatchEngine.records(w, *records, rules)]

    def step(self, w, mine, rules, now):
        try:
            return rules.step(w, mine, {}, self.table, now)["watch"]
        except Exception:
            return None

    def in_ring(self, last, m, rules, now):
        """Whether it should be where this antenna hears everything."""
        home = self.detector.home
        return home is not None and rules.distance_nm(
            list(home), rules.estimate(last, m.get("destinationPos"), rules.turned_away(m), now)) <= SHOWN_RING_NM

    def move(self, key, f, watches, records, rules, now, missed, listening=False):
        """A flight brought up to date, or None when it isn't one to show."""
        hex_ = key[0]
        sides = ([f["m"]] if f["m"] else []) + [w["matched"] for w in watches if (w.get("matched") or {}).get("hex") == hex_]
        if self.hides(hex_):
            self.refuse(hex_, now)
            return None
        if not sides:
            self.learned = {d: h for d, h in self.learned.items() if h != hex_}
            return None                 # nothing left to know it by: it is looked for again
        w, was = self.one(key, watches, self.newest(sides)), f["watch"]
        mine = self.mine(w, records, rules)
        last = w["matched"].get("last")
        seen = [rules.aircraft_from(r, now, self.table) for r in mine if r["hex"] == hex_]
        if any(a["refused"] for a in seen):
            self.refuse(hex_, now)
            return None
        if last and last["antenna"] and now - last["at"] <= rules.ESTIMATE_AFTER_S:
            # The antenna hears it: an answer about its neighbor doesn't take its place.
            mine = [r for r in mine if r["source"] == "antenna"]
            seen = [a for a in seen if a["antenna"]]
        newer = any(a["pos"] and (last is None or a["at"] > last["at"]) for a in seen)
        # Between two answers it flies on, as in the app: silence counts once
        # something has looked where it should be (the antenna, inside its
        # ring), when nothing will, or after a long while. Only then is it
        # "estimated", here as there.
        if newer or not last or last["ground"] or missed == w["id"] or now - last["at"] > SHOWN_SILENT_S \
                or listening and self.in_ring(last, w["matched"], rules, now) or not self.looked_for(w, rules, now):
            w = self.step(w, mine, rules, now)
            if w is None:
                return None
            if (w.get("matched") or {}).get("hex") != hex_:
                self.learned = {d: h for d, h in self.learned.items() if h != hex_}
                return None             # it flies as another flight
        m = w["matched"]
        f = dict(f, m={k: m[k] for k in (*WATCH_AIRCRAFT_KEYS, "fired") if k in m}, watch=w, ids={x["id"].lower() for x in watches},
                 since=now if f["since"] is None else f["since"], told=f["told"] or bool(seen) or missed == w["id"])
        f["news"] = self.news(dict(f, watch=was), now)
        last = m.get("last")
        if last and not last["ground"]:
            f["network"] = f["network"] or not last["antenna"]
            if not f["trail"] or last["at"] > f["trail"][-1][3]:
                f["trail"] = thinned(rules.trail_add(f["trail"], last))
            if m.get("state") in SHOWN_STATES:
                self.seed(f, key, rules, now)
        return f

    def refuse(self, hex_, now):
        """Hidden or private: off the screen, and no trace of it kept but the
        address, so that it does not come back when nobody mentions it."""
        self.refused[hex_] = now

    def seed(self, f, key, rules, now):
        """Once: what the antenna heard of the flight before it was followed
        here (a restart, or a phone that has only just asked)."""
        if f["seeded"] or now < f["seed_at"]:
            return
        f["seed_at"] = now + SHOWN_OLD_S
        got = self.trails(key[0][:2])
        if got is None:
            return                      # again in a minute
        f["seeded"] = True
        m = f["m"]
        off = next((x["at"] for x in m.get("fired") or [] if x["moment"] == "took_off"), None)
        began = off or m.get("airborneAt") or m["last"]["at"]
        try:
            runs = [{"flight": r["flight"], "points": [[int(got["now"] - p[0]), p[1], p[2], p[3]] for p in r["points"]]}
                    for r in got["trails"].get(key[0]) or []]
            leg = heard_leg(runs, rules.normal_callsign(m.get("callsign")) or key[1], began, rules)
        except (KeyError, IndexError, TypeError, ValueError):
            return
        kept = [p[3] for p in f["trail"]]
        f["trail"] = thinned(sorted(f["trail"] + [[p[1], p[2], p[3], p[0]] for p in leg
                                                  if all(abs(p[0] - t) >= rules.TRAIL_MIN_S for t in kept)], key=lambda p: p[3]))

    # ---- what is drawn

    def drawn(self, rules, now):
        """(the credit line or None, the flights as the screen gets them,
        when the forecast of turbulence on their way was read, or None, and
        the whole list as `publish` takes it: those not in the air too)."""
        rows, network, on, listed, chosen, shared = {}, False, self.network_on(), {}, {}, {}
        for key, f in self.flights.items():
            wait = self.held_back(f, rules, now)
            row = None if wait else self.row(key, f, rules, now, on)
            if not row:
                listed[self.called(key)] = (self.listed(key, f["watch"], None, wait, rules), set(f["ids"]))
                continue
            shared[key[0]] = shared.get(key[0], set()) | f["ids"]
            # one aircraft once: as the flight it says it is
            if key[0] not in rows or f["m"]["last"].get("callsign") == key[1]:
                rows[key[0]], chosen[key[0]] = row, key
                network = network or f["network"]
        for hex_, key in chosen.items():        # one row, and Remove is for every flight it stands for
            listed[self.called(key)] = (self.listed(key, self.flights[key]["watch"], rows[hex_], False, rules), shared[hex_])
        for day, w in {**self.unsure, **self.waiting}.items():
            if day in self.shut and not any(i in self.own for i in w["ids"]):
                continue                # what flies it may not be shown: nothing is said of a phone's; one added here is as one never heard
            listed[self.called(day)] = (self.listed(day, w, None, True, rules), set(w["ids"]))
        for key, f in self.flights.items():
            entry = listed.get(self.called(key))
            if entry and not self.held_back(f, rules, now):
                entry[0]["news"] = self.fresh_news(f, now)
        read = self.rough.kept[0]["at"] if any(r["cover"] for r in rows.values()) else None
        return self.credit if network else None, list(rows.values()), read, listed

    @staticmethod
    def fresh_news(f, now):
        """[[the moment, whether it is a guess]], in their order."""
        out = []
        for x in f["m"].get("fired") or []:
            at = f["news"].get(x["moment"])
            if at is not None and 0 <= now - at < SHOWN_NEWS_S:
                out.append([x["moment"], x.get("certain") is False if x["moment"] == "landed" else x.get("timeEstimated") is True])
        return out

    def called(self, key):
        return hmac.new(self.salt, repr(key).encode(), "sha256").hexdigest()[:24]

    @staticmethod
    def spoken_name(w, other, rules):
        """Spaced as the app's rows are (WatchWords.name): what the person typed."""
        m, target = w.get("matched") or {}, w["target"]
        names = (rules.display_number(target.get("number") or ""), target.get("callsign"), m.get("callsign"), m.get("reg"))
        return next((n for n in names if n and n.isascii() and n.isprintable()), other)

    def listed(self, key, w, row, waiting, rules):
        """A flight's row in "My flights". One in the air is `row`'s, which
        says the rest; of another, how it stands: never the airline's times
        (docs/flight-lookups.md), and no address while it waits for the
        network's word."""
        m, target = w.get("matched") or {}, w["target"]
        sure = m.get("routeUnconfirmed") is not True
        state, landed_at = "waiting", None
        if row:
            state = row["state"]
        elif not waiting:
            landing = next((x for x in m.get("fired") or [] if x["moment"] == "landed"), {})
            if m.get("over") is True or m.get("state") == "probably_landed":
                state, landed_at = "probably_landed", m.get("landedAt")
            elif m.get("state") == "landed":
                state = "landed"
                landed_at = None if landing.get("timeEstimated") else m.get("landedAt") or landing.get("at")
            elif m.get("elsewhere") is True:
                state = "elsewhere"
            elif (m.get("last") or {}).get("ground"):
                state = "ground"
        return {"id": self.called(key), "hex": key[0] if row else None,
                "name": self.spoken_name(w, "Flight" if waiting else key[0].upper(), rules),
                "state": state, "date": target.get("date"), "landedAt": landed_at, "news": [],
                "from": m.get("origin") if sure else None, "to": m.get("destination") if sure else None}

    def held_back(self, f, rules, now):
        """A flight nobody has spoken of here yet, while the network is about
        to be asked: only the network may know that it is hidden."""
        return not f["told"] and 0 <= now - f["since"] < SHOWN_HOLD_S and not _waiting(self.no_network_until, now) \
            and self.looked_for(f["watch"], rules, now) and not _waiting(self.count(rules, now).quiet_until, now)

    def row(self, key, f, rules, now, network_on=False):
        m, target = f["watch"]["matched"], f["watch"]["target"]
        state, last = m.get("state"), m.get("last")
        if state not in SHOWN_STATES or m.get("over") is True or m.get("elsewhere") is True or not last:
            return None
        origin, dest = m.get("originPos"), m.get("destinationPos")
        away, flying = rules.turned_away(m), not last["ground"]
        # `at` is the time of the position given. One that is worked out is for now.
        pos, at, track, gs = [last["lat"], last["lon"]], last["at"], last.get("track"), last.get("gs")
        if flying and (state in ("estimated", "lost") or now - at > rules.ESTIMATE_AFTER_S):
            pos, at = rules.estimate(last, dest, away, now), now
            left = rules.distance_nm(pos, dest) if dest and not away else None
            if left is not None and left > 1:
                track = rules.bearing_deg(pos, dest)
            elif left is not None:
                gs = None               # it should be there: it goes no further
        eta = shown_eta(rules, last, origin, dest) if flying else None
        sure = m.get("routeUnconfirmed") is not True
        left_s = max(0, eta - max(0, now - last["at"])) if eta is not None else None
        path = bool(dest and sure and not away and state != "lost")
        # The app's own gates (TurbulenceWatch.look).
        rough = self.rough.look(f, pos, dest, last, left_s, self.scheduled(target.get("callsign"), rules), rules, now) \
            if network_on and path and left_s and last.get("altFt") is not None else None
        return {"hex": key[0],
                "name": self.spoken_name(f["watch"], key[0].upper(), rules),
                "callsign": m.get("callsign") or key[1] or None,
                "state": state,
                "how": "estimated" if state in ("estimated", "lost") else "antenna" if last["antenna"] else "network",
                "lat": round(pos[0], 4), "lon": round(pos[1], 4), "at": at, "heardAt": last["at"],
                "altFt": rules.rnd(last["altFt"]) if last.get("altFt") is not None else None,
                "gs": rules.rnd(gs) if gs is not None and flying else None,
                "track": rules.rnd(track) % 360 if track is not None else None,
                "etaS": left_s,
                "from": m.get("origin") if sure else None, "to": m.get("destination") if sure else None,
                "dest": dest if sure else None,
                "path": path,
                "ahead": rough["stretches"] if rough else [], "cover": rough["cover"] if rough else None,
                "trail": [[round(p[0], 4), round(p[1], 4), None if p[2] is None else rules.rnd(p[2]), p[3]] for p in f["trail"]]}

    # ---- where the antenna can't hear

    def looked_for(self, w, rules, now):
        """Whether the network will be asked about this flight."""
        return bool(self.asks(w, rules) and self.network_on() and not self.count(rules, now).cap_reached(now)
                    and rules.search(self.ahead(w, rules, now), now)["waiting"])

    @staticmethod
    def ahead(w, rules, now):
        """The flight as the search takes it. One with no known destination is
        looked for straight on, as far as its place can be worked out."""
        m = w.get("matched") or {}
        last = m.get("last")
        if m.get("destinationPos") or not last or last["ground"] or last.get("track") is None \
                or now - last["at"] > rules.ESTIMATE_NO_DEST_MAX_S:
            return w
        far = rules.destination([last["lat"], last["lon"]], last["track"], 3000)
        return dict(w, matched=dict(m, destinationPos=far))

    @staticmethod
    def asks(w, rules):
        """Only a scheduled airline's flight is ever asked about, as in the app."""
        return ShownFlights.scheduled(w["target"].get("callsign") or (w.get("matched") or {}).get("callsign"), rules)

    @staticmethod
    def scheduled(callsign, rules):
        return rules.is_scheduled_airline(callsign, AIRLINES) and rules.normal_callsign(callsign)[:3] not in SHOWN_NOT_AIRLINES

    def due(self, w, rules, now, first=False):
        """Whether it is a flight to ask about just now, before the budget is
        asked. `first`: it is held back until the network has been asked."""
        m = w.get("matched") or {}
        last = m.get("last")
        if not self.asks(w, rules):
            return False
        if not last or first:
            return True
        if now - last["at"] < (SHOWN_ANTENNA_S if last["antenna"] else rules.ESTIMATE_AFTER_S):
            return False
        # Far from both its ends little happens, and a day's questions must last a long flight.
        asked = self.budget.asked.get(w["id"])
        if asked is None or now - asked >= SHOWN_FAR_EVERY_S or not m.get("airborneAt"):
            return True
        off = next((x["at"] for x in m.get("fired") or [] if x["moment"] == "took_off"), m["airborneAt"])
        eta = shown_eta(rules, last, m.get("originPos"), m.get("destinationPos"))
        return now - off <= SHOWN_FAR_S or eta is not None and eta - (now - last["at"]) <= SHOWN_FAR_S

    def count(self, rules, now):
        """The one budget (watch rules, section 11), going on from the day's
        count when the service was started again."""
        if self.budget is None:
            d = hb._json(SHOWN_BOOK)
            d = d if isinstance(d, dict) and all(type(d.get(k)) is int and d[k] >= 0 for k in ("day", "used", "last")) else None
            self.budget = rules.Budget(True, now, **({k: d[k] for k in ("day", "used", "last")} if d else {}))
        return self.budget

    def note_count(self):
        b = self.budget
        try:
            os.makedirs(RUN_DIR, exist_ok=True)
            _write_private(SHOWN_BOOK, json.dumps({"day": int(b.day), "used": b.used, "last": int(b.last or 0)}))
        except OSError:
            pass

    def look_beyond(self, rules, now):
        """(the network's aircraft as `antenna` gives them, the id of the
        flight asked about if the answer was whole), or (None, None). One
        question at a time, and one answer serves every flight in it."""
        first = self.question is None
        if first:
            if _waiting(self.no_network_until, now):
                return None, None
            if not self.network_on():
                self.no_network_until = now + SHOWN_OFF_S
                return None, None
            budget = self.count(rules, now)
            watches = [f["watch"] for f in self.flights.values()] + list(self.waiting.values())
            flying = [w for w in watches if (w.get("matched") or {}).get("state") in ("airborne", "estimated", "approach")]
            if budget.used >= SHOWN_UNFOUND_MOST and any(self.looked_for(w, rules, now) for w in flying):
                watches = flying + [w for w in watches if w not in flying and any(not t["asked"] for t in [self.tap(w, now)] if t)]
            first_word = {f["watch"]["id"] for f in self.flights.values() if self.held_back(f, rules, now)}
            watches = [self.ahead(w, rules, now) for w in watches if self.due(w, rules, now, w["id"] in first_word)]
            if not watches:
                return None, None
            before = copy.deepcopy(budget)
            # One just tapped is asked for where it was: a question of the
            # day's like any other, but it waits for no turn.
            tapped = None if budget.cap_reached(now) or now < budget.quiet_until else \
                next(((w, t) for w in watches for t in [self.tap(w, now)] if t and not t["asked"] and not w["matched"].get("hex")), None)
            if tapped:
                w, t = tapped
                q = {"watch": w["id"], "area": [*t["pos"], "tapped"]}
                budget.tokens, budget.used, budget.last = max(0, budget.tokens - 1), budget.used + 1, now
            else:
                q = budget.next(watches, now)
            if q is None:
                return None, None
            self.question = {"id": q["watch"], "area": q["area"], "at": now}
        q = self.question
        status, doc = self.around(q["area"][0], q["area"][1])
        reason = (doc or {}).get("reason")
        if first and (status == 429 or status == 503 and reason == "off"):
            # Not asked: this radar is busy with its screen's own view, or
            # there is no network. The question is still to come.
            self.question, self.budget = None, before
            if status == 503:
                self.no_network_until = now + SHOWN_OFF_S
            return None, None
        if first:
            self.note_count()
            if tapped:
                t["asked"] = True
        if reason and status in (200, 503):
            self.budget.refused("quota" if reason == "quota" else "busy", None, now)
        if status != 200 or not doc or not isinstance(doc.get("ac"), list):
            self.question = None
            for f in self.flights.values():
                f["told"] = True        # it can't be asked: no flight waits for its word
            return None, None
        coming = bool(doc.get("pending"))
        if not coming or not 0 <= now - q["at"] < SHOWN_ASK_S:
            self.question = None        # else it is asked for again at the next look, at no cost
            for f in self.flights.values():
                f["told"] = f["told"] or f["watch"]["id"] == q["id"]
        credit = doc.get("credit")
        if isinstance(credit, str) and 0 < len(credit) <= 200 and credit.isprintable():
            self.credit = credit
        now = int(self.clock())
        records = self.network(doc, now, rules)
        for key, f in self.flights.items():
            if key[0] in records[0]:
                self.budget.asked[f["watch"]["id"]] = now       # this answer has it too
        return records, None if coming or doc.get("partial") or reason else q["id"]


# ---- the aircraft and types saved here and on the phones ---------------------------

SAVED_OWN = os.path.join(os.path.dirname(WATCH_SEEN), "screen-aircraft.json")
SAVED_MOST = 20
SAVED_NM = (5, 10, 20, 50)              # what can be chosen at the screen
SAVED_NM_USUAL = 10
SAVED_LOOK_S = 60                       # how often each is held against who is hidden, when nothing changed
SAVED_TYPE_WAIT_S = 1800                # a type is told of no more often, as on the screen (EYE_TYPE_WAIT_MS)
RE_SAVED_TAIL = re.compile(r"[A-Z0-9][A-Z0-9-]{1,9}\Z")
RE_SAVED_TYPE = re.compile(r"[A-Z][A-Z0-9]{1,3}\Z")


def plain_tail(v):
    """A tail number as it is compared: capitals and digits alone."""
    return re.sub(r"[^A-Z0-9]", "", v.upper()) if isinstance(v, str) else ""


def saved_same(a, b):
    """Whether two entries are one aircraft, or one type."""
    if "type" in a or "type" in b:
        return a.get("type") == b.get("type")
    if a.get("hex") and b.get("hex"):
        return a["hex"] == b["hex"]
    return bool(a.get("reg") and b.get("reg")) and plain_tail(a["reg"]) == plain_tail(b["reg"])


def saved_is(x, a, record):
    """Whether an aircraft (the rules' reading, and its record) is that entry's.
    Never a government's as one of a type: only its own tail names it."""
    if "type" in x:
        rare, notable = record.get("rare"), record.get("notable")
        group = (rare.get("group") if isinstance(rare, dict) else None) \
            or NOTABLE_GROUPS["categories"].get(notable.get("category") if isinstance(notable, dict) else None)
        return a["typeCode"] == x["type"] and not any(g["id"] == group and g.get("silent") for g in NOTABLE_GROUPS["groups"])
    if x.get("hex"):
        return x["hex"] == a["hex"]
    typed = plain_tail(x["reg"])        # a tail number, or an address typed in its place
    return typed in (plain_tail(a["reg"]), a["hex"].upper())


class SavedAircraft:
    """The aircraft and types this radar's screen marks and announces: those
    added at it, kept here in a small file, and those the phones show on it.
    The marks and the alerts on the screen are the page's.

    It goes by ShownFlights' lock, thread and list of what was removed here.
    An aircraft that may not be shown is in no answer, and one added here goes
    for good if this radar had ever said which aircraft it is. One known only
    by the tail number that was typed stays as it is, a row that says nothing:
    if it went, that would tell that the tail is hidden, and near. Until the
    radar can tell, only what was added here is listed."""

    def __init__(self, shown):
        self.shown = shown
        self.phones = []                # what the phones' lists would show here
        self.own = self.read()          # id -> what was added here: id, created, nm, and hex, reg or both, or type
        self.cleared = None             # the ids that may be shown, by the last look; None: it can't be told
        self.looked = (None, 0)         # what that look was at, and when
        self.rows = {}                  # what the screen calls a row -> the ids in it
        self.turn = 0                   # moves with each change a person made to `own` (AddedFlights)
        self.saving = threading.Lock()
        self.kept = self.text() if self.own else "" if os.path.exists(SAVED_OWN) else None      # as it is on storage

    @staticmethod
    def of_phones(held):
        """Of each list the aircraft marked for this screen, with nothing of whose it is."""
        out = []
        for _, p in sorted(held.items()):
            for w in p["watches"]:
                t = w["target"]
                if w.get("show") is not True or t["kind"] != "aircraft":
                    continue
                x = {"id": w["id"].lower(), "hex": t["hex"], "nm": w["place"].get("nm", SAVED_NM_USUAL), "until": p["until"]}
                if RE_SAVED_TAIL.match((t.get("reg") or "").upper()):
                    x["reg"] = t["reg"].upper()
                out.append(x)
        return out

    # ---- storage

    @staticmethod
    def read():
        out = {}
        try:
            with open(SAVED_OWN) as f:
                rows = json.load(f)
        except (OSError, ValueError, RecursionError):
            return out
        for d in rows[:SAVED_MOST] if isinstance(rows, list) else []:
            try:
                x = _fields(d, {"id": _matching(RE_UUID), "created": _time, "nm": _one_nm, "hex": _address, "reg": _matching(RE_SAVED_TAIL),
                                "type": _matching(RE_SAVED_TYPE)}, ("id", "created", "nm"))
            except (ValueError, TypeError, OverflowError, RecursionError):
                continue
            if ("type" in x) != ("hex" in x or "reg" in x):
                x["id"] = x["id"].lower()
                out[x["id"]] = x
        return out

    def text(self):
        return json.dumps(list(self.own.values()), separators=(",", ":"), sort_keys=True)

    def save(self):
        with self.saving:
            with self.shown.lock:
                text = self.text() if self.own else None
            if text == self.kept:
                return
            try:
                if text:
                    _write_private(SAVED_OWN, text, lasting=True)
                else:
                    _remove(SAVED_OWN)
                self.kept = text
            except OSError:
                pass                    # on the screen all the same, until a restart

    def forgotten(self):
        """As ShownFlights.forgotten: the radar was erased."""
        with self.saving:
            if not self.kept or os.path.exists(SAVED_OWN):
                return
            self.kept = None
            with self.shown.lock:
                self.own = {}
                self.turn += 1

    # ---- from the screen

    def add(self, v):
        if not isinstance(v, dict) or set(v) - {"hex", "reg", "type", "nm"}:
            return None
        try:
            x = _fields(v, {"nm": _one_nm, "hex": _address, "reg": _matching(RE_SAVED_TAIL), "type": _matching(RE_SAVED_TYPE)})
        except (ValueError, TypeError):
            return None
        if ("type" in x) == ("hex" in x or "reg" in x):
            return None
        x = dict(x, id=str(uuid.uuid4()), created=int(self.shown.clock()), nm=x.get("nm", SAVED_NM_USUAL))
        with self.shown.lock:
            if any(saved_same(x, y) for y in self.own.values()):
                return {"problem": "there"}
            if len(self.own) >= SAVED_MOST:
                return {"problem": "full"}
            self.own = {**self.own, x["id"]: x}
            self.turn += 1
        self.save()
        return {"ok": True}

    def reach(self, v):
        """How near is near, for a row added here. Written at the next look:
        a few taps go through all the distances."""
        if not isinstance(v, dict) or set(v) != {"id", "nm"} or not isinstance(v["id"], str) or v["nm"] not in SAVED_NM:
            return None
        with self.shown.lock:
            mine = [i for i in self.rows.get(v["id"], ()) if i in self.own]
            self.own = {i: dict(x, nm=int(v["nm"])) if i in mine else x for i, x in self.own.items()}
            self.turn += bool(mine)
        return {"ok": True} if mine else {"problem": "gone"}

    def end(self, ids):
        with self.shown.lock:
            if not ids & self.own.keys():
                return
            self.own = {i: x for i, x in self.own.items() if i not in ids}
            self.turn += 1
        self.save()

    # ---- its own look

    def tick(self):
        self.forgotten()
        self.save()
        shown = self.shown
        with shown.lock:
            every, frame, now = self.phones + list(self.own.values()), shown.frame, shown.clock()
        at = sorted((x["id"], x.get("hex") or "", x.get("reg") or "") for x in every)
        if not every:
            self.cleared, self.looked = frozenset(), (at, now)
            return
        if at == self.looked[0] and 0 <= now - self.looked[1] < SAVED_LOOK_S:
            return
        doc = frame[1] if frame and 0 <= now - frame[0] <= POLL_S + 2 else shown.feed()
        if not doc:
            return                      # as for the flights: the screen's way here is down too
        modules = _watch_modules()
        if modules is None or doc.get("flags") not in ("installed", "weekly", "both") or not isinstance(doc.get("aircraft"), list) \
                or not shown.detector.notable.loaded:
            self.cleared, self.looked = None, (None, 0)
            return
        records, tails = {}, {}
        for r in doc["aircraft"]:
            if isinstance(r, dict) and isinstance(r.get("hex"), str) and RE_ADDRESS.match(r["hex"]):
                records.setdefault(r["hex"].lower(), []).append(r)
                if plain_tail(r.get("reg")):
                    tails.setdefault(plain_tail(r["reg"]), set()).add(r["hex"].lower())

        def hidden(hex_):
            return shown.hides(hex_) or any(shown.hides(hex_, r.get("dbFlags")) or modules[0].refusal(None, r, shown.table) for r in records.get(hex_, []))
        cleared, learned = set(), {}
        for x in every:
            if "type" in x:
                cleared.add(x["id"])
                continue
            if "hex" in x:
                whose = {x["hex"]}
            else:                       # by its tail number, or an address typed in its place
                typed = plain_tail(x["reg"])
                whose = tails.get(typed) or {typed.lower()} & records.keys()
            hide = any(hidden(h) for h in whose)
            if hide and "hex" in x:
                continue
            cleared.add(x["id"])
            if hide or len(whose) != 1:
                continue                # not known which: it stays as it was typed
            hex_ = min(whose)
            reg = next((r["reg"].upper() for r in records.get(hex_, []) if RE_SAVED_TAIL.match(str(r.get("reg") or "").upper())), None)
            learned[x["id"]] = {"hex": hex_, **({"reg": reg} if reg and "reg" not in x else {})}
        with shown.lock:
            bad = {x["id"] for x in every} - cleared
            self.own = {i: {**x, **learned.get(i, {})} for i, x in self.own.items() if i not in bad}
            self.cleared, self.looked = frozenset(cleared), (at, now)
        self.save()

    # ---- what the others get

    def listed(self):
        """The screen's rows, each aircraft or type once, whoever added it.
        Under the lock."""
        groups = []
        for x in [*sorted(self.own.values(), key=lambda x: x["created"]), *self.phones]:
            here = x["id"] in self.own
            if not here and (self.cleared is None or x["id"] not in self.cleared or x["id"] in self.shown.away):
                continue
            g = next((g for g in groups if any(saved_same(x, y) for y in g)), None)
            if g is None:
                groups.append([x])
            else:
                g.append(x)
        rows, self.rows = [], {}
        for g in groups:
            own = [x for x in g if x["id"] in self.own]
            hex_, reg, kind = (next((x[k] for x in g if x.get(k)), None) for k in ("hex", "reg", "type"))
            name = self.shown.called(("aircraft", g[0]["id"]))
            self.rows[name] = {x["id"] for x in g}
            rows.append({"id": name, "name": kind or reg or hex_.upper(), "type": kind, "hex": hex_, "reg": reg,
                         "nm": own[0]["nm"] if own else max(x["nm"] for x in g), "here": len(own) == len(g), "shared": bool(own)})
        # The phones' by name: they come phone by phone, which would tell whose go together.
        return [x for x in rows if x["shared"]] + sorted((x for x in rows if not x["shared"]), key=lambda x: (x["name"], x["hex"]))

    def for_phones(self):
        """What was added here, for the phones, or None while it can't be told
        which of it may be shown. Never what a phone's own list holds."""
        with self.shown.lock:
            if self.own and self.cleared is None:
                return None
            return [{k: x[k] for k in ("id", "hex", "reg", "type", "nm") if k in x} for i, x in sorted(self.own.items()) if i in self.cleared] \
                if self.own else []

    def told_of(self):
        """The same, for the alerts the phones asked for: {id: it}."""
        return {x["id"]: x for x in self.for_phones() or []}


def _one_nm(v):
    if type(v) is not int or v not in SAVED_NM:
        raise ValueError("not a distance")
    return v


class ShownServer(http.server.ThreadingHTTPServer):
    """Hands the flights to the core feed, on loopback. The caller signs its
    question with the radar's own key, which only the radar's own services can
    read. That keeps no program on the radar out: the core feed signs for
    whoever passes for the screen, and another program here can."""
    daemon_threads = True

    def __init__(self, address, shown):
        self.shown = shown
        super().__init__(address, ShownHandler)

    def handle_error(self, request, client_address):
        pass

    def is_ours(self, headers, method="GET", path=SHOWN_PATH, body=b""):
        key = self.shown.unit_key()
        try:
            ts = int(headers.get("X-FR-Time"))
        except (TypeError, ValueError):
            return False
        if key is None or not abs(time.time() - ts) <= SHOWN_OLD_S:
            return False
        want = hb.sign_headers(key, method, path, body, ts=ts)["X-FR-Sig"]
        return hmac.compare_digest(want.encode(), str(headers.get("X-FR-Sig")).encode())


class ShownHandler(http.server.BaseHTTPRequestHandler):
    timeout = 10

    def version_string(self):
        return "StratoScan"

    def log_message(self, *a):
        pass

    def do_GET(self):
        doc = None
        if self.path != SHOWN_PATH or not self.server.is_ours(self.headers):
            status, doc = 404, {"error": "not found"}
        else:
            doc = self.server.shown.answer()
            status, doc = (200, doc) if doc else (503, {"error": "unavailable"})
        self.reply(status, doc)

    def do_POST(self):
        """{"id": a row's} takes that flight off the screen; {"putBack": true}
        brings back all that were taken off. On the other path, the questions
        of "Add a flight" (ShownFlights.add_flight) and of "Search" (find)."""
        shown = self.server.shown
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = -1
        body = self.rfile.read(size) if 0 < size <= SHOWN_BODY_MAX else b""
        if self.path not in (SHOWN_REMOVE_PATH, SHOWN_ADD_PATH, SHOWN_FIND_PATH) or not body or not self.server.is_ours(self.headers, "POST", self.path, body):
            return self.reply(404, {"error": "not found"})
        try:
            d = json.loads(body)
        except (ValueError, RecursionError):
            d = None
        if self.path in (SHOWN_ADD_PATH, SHOWN_FIND_PATH):
            doc = shown.add_flight(d) if self.path == SHOWN_ADD_PATH else shown.find(d)
            return self.reply(200 if doc else 400, doc or {"error": "bad request"})
        if d == {"putBack": True}:
            shown.put_back()
        elif not isinstance(d, dict) or set(d) != {"id"} or not isinstance(d["id"], str):
            return self.reply(400, {"error": "bad request"})
        elif not shown.remove(d["id"]):
            return self.reply(404, {"error": "no such flight"})
        self.reply(200, {"ok": True})

    def reply(self, status, doc):
        raw = json.dumps(doc, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)


def write_status(detector, sender, on):
    try:
        os.makedirs(RUN_DIR, exist_ok=True)
        tmp = STATUS + ".tmp"
        with open(tmp, "w") as f:
            json.dump({"at": int(time.time()), "enabled": on, "queued": len(sender.queue),
                       "last_send": sender.last, "tracked": len(detector.fired)}, f)
        os.replace(tmp, STATUS)
    except OSError:
        pass


def config_mtime():
    try:
        return os.path.getmtime(CONFIG)
    except OSError:
        return None


class Service:
    """The run loop, one tick at a time (testable without sleeping).

    The service's sandbox makes storage read-only (stratoscan-events.service,
    ProtectSystem=strict), so it never writes the on/off setting itself. When
    the relay says no phone is paired it pauses instead, until the setting
    changes: pairing.py, via setupd, owns that file and rewrites it when a
    phone pairs again.
    """

    def __init__(self, detector=None, sender=None, locations=None, watches=None):
        self.detector = detector or Detector()
        self.sender = sender or Sender()
        self.locations = locations or PhoneLocations()
        self.watches = watches or WatchEngine(self.detector, self.sender)
        self.last_mtime = None
        self.paused_at = False      # config mtime when paused; False = not paused
        self.home_at = None         # when receiver.json was last read

    def refresh_home(self, now=None):
        now = now if now is not None else time.time()
        # Every five minutes; each minute while readsb has not said where it
        # is. A location taken away is forgotten here too.
        every = HOME_EVERY_S if self.detector.home is not None else 60
        if self.home_at is None or now - self.home_at >= every:
            self.home_at = now
            home = read_home()
            if home != self.detector.home:
                self.detector.home = home
                # Measured again from the new place at once, not at the next poll.
                self.detector.points = {p: v for p, v in self.detector.points.items()
                                        if self.detector.within_reach(v[0], v[1])}

    def tick(self):
        on = enabled()
        if self.paused_at is not False and config_mtime() != self.paused_at:
            self.paused_at = False  # the setting was rewritten: a phone paired again
        active = on and self.paused_at is False
        if active:
            self.refresh_home()
            try:
                m = os.path.getmtime(AIRCRAFT_JSON)
                if m != self.last_mtime:
                    self.last_mtime = m
                    with open(AIRCRAFT_JSON) as f:
                        doc = json.load(f)
                    new = self.detector.scan(doc)
                    if new:
                        self.detector.save()
                    # Not logged one by one: the line that sends them names
                    # each, and two lines per alert were a sixth of the
                    # journal (#78, 2026-10-23).
                    self.sender.add(new)
            except (OSError, ValueError):
                pass    # readsb mid-write or restarting; next poll
            # The alerts go first: they used to wait behind the phones'
            # locations, a relay call each minute (#86, 2026-10-26).
            line = self.sender.flush()
            if line:
                print(f"events: {line}", flush=True)
            try:
                said = self.locations.tick(self.detector)
                if said:
                    print(f"events: {said}", flush=True)
            except Exception:
                pass    # approaches to phones are extra; never let them stop the alerts
            if self.sender.unpaired:
                self.sender.unpaired = False
                self.sender.queue.clear()
                self.paused_at = config_mtime()
                print("events: paused until a phone is paired", flush=True)
                active = False
        else:
            self.sender.queue.clear()
            if self.watches.shown.own or self.watches.shown.saved.own:
                self.refresh_home()     # a flight added at the screen is looked for all the same
        try:
            self.watches.keep(active)       # never waits: the work is in its own thread
        except Exception:
            pass    # watch alerts are extra too
        write_status(self.detector, self.sender, active)
        return POLL_S if active else IDLE_POLL_S


def run():
    svc = Service()
    svc.detector.load()
    print(f"events: watching {AIRCRAFT_JSON}; relay {hb.RELAY_URL or '(none)'}", flush=True)
    while True:
        time.sleep(svc.tick())


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "run":
        run()
        return 0
    if cmd == "status":
        print(json.dumps({"enabled": enabled(), "relay": hb.RELAY_URL or None,
                          "service": hb._json(STATUS) or None}, indent=1))
        return 0
    if cmd in ("enable", "disable"):
        set_enabled(cmd == "enable")
        print(f"events {cmd}d")
        return 0
    if cmd == "test":
        sender = Sender()
        sender.add([{"kind": "test", "ts": int(time.time()), "label": "Test event from this unit"}])
        print(sender.flush() or "nothing sent (no relay configured)")
        return 0 if sender.last and sender.last["status"] and 200 <= sender.last["status"] < 300 else 1
    if cmd == "test-approach":
        # A pretend aircraft "passing in 90 s", then its end, through the real
        # path: relay, Apple, the phone's Live Activity. For checking a phone
        # works without waiting for real traffic.
        sender = Sender()
        now = int(time.time())
        sender.add([{"kind": "approach", "ts": now, "hex": "abcdef", "flight": "TEST1",
                     "type": "Test aircraft", "label": "Test approach", "alt_ft": 2000,
                     "route": "Miami → Newark",
                     "dist_nm": 4.0, "dir": "N", "eta_s": 90}])
        print(sender.flush() or "nothing sent (no relay configured)")
        if not (sender.last and sender.last["status"] and 200 <= sender.last["status"] < 300):
            return 1
        print("ending it in 100 s...", flush=True)
        time.sleep(100)
        sender.next_try = 0
        sender.add([{"kind": "approach_end", "ts": int(time.time()), "hex": "abcdef"}])
        print(sender.flush() or "end not sent")
        return 0
    if cmd == "watch-alerts":
        return watch_alerts_command(argv[2:])
    print("usage: events.py run|status|enable|disable|test|test-approach|watch-alerts", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
