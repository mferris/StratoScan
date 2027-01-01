#!/usr/bin/env python3
"""The watch rules, for the radar (#154).

A watch is something a person asked to keep an eye on: a flight, or one
aircraft. docs/watch-rules.md is the one statement of the rules; this is the
Python copy of them, written from that page. The app has its own copy in
Swift. Both are held to tests/fixtures/watch-rules.json, so they cannot
drift (tests/test_watch_rules_py.py is this copy's test).

On a radar the events service runs it (events.py, "watch alerts"), and only
once watch alerts have been turned on there.

Everything here is pure: the time, the aircraft, the places and the group
table are all passed in. Nothing reads a clock, a file or a network, and
nothing is printed or logged: a watch holds a person's own note and secret.

A watch is the record as the app's file holds it, a dict. An aircraft is a
record of the radar's core feed (/api/aircraft) or one of the public
network's as the relay gives it. A place is [lat, lon]. Times are whole Unix
seconds; distances are nautical miles on a sphere.
"""
import base64
import calendar
import copy
import hashlib
import hmac
import json
import math
import re

# ---- every number, by the name the spec and the fixture give it ---------------

HIDDEN_MASK = 12                  # 4 is PIA, 8 is LADD
FLIGHT_LANDED_KEEP_S = 3600
FLIGHT_CANCELLED_KEEP_S = 86400
FLIGHT_LOST_KEEP_S = 172800
FLIGHT_UNMATCHED_KEEP_S = 302400
EARTH_NM = 3440.065
MATCH_BEFORE_S = 43200
MATCH_AFTER_S = 129600
MATCH_ORIGIN_NM = 50
MATCH_ROUTE_NM = 100
MATCH_HEADING_DEG = 90
MATCH_STALE_S = 180
MATCH_CLIMB_FPM = 300
DEPART_SLACK_S = 10800
DEPART_LATE_S = 21600
EDGE_INSIDE_S = 3600
GROUND_EARLY_S = 7200
MATCH_CRUISE_KT = 450
ESTIMATE_AFTER_S = 60
ESTIMATE_BEND_S = 120
ESTIMATE_MIN_GS_KT = 40
ESTIMATE_NO_DEST_MAX_S = 7200
LOST_AFTER_S = 1800
TURNED_AWAY_DEG = 90
TURNED_AWAY_S = 300
TURNED_AWAY_OUTSIDE_NM = 30
ETA_SLOW_NM = 40
ETA_SLOW_KT = 210
ETA_FINAL_NM = 10
ETA_FINAL_KT = 150
NEAR_DEFAULT_NM = 10
NEAR_REARM_S = 3600
NEAR_ALERT_KEEP_S = 86400
TOOK_OFF_NM = 10
TOOK_OFF_LATE_S = 1800
APPROACH_NM = 50
APPROACH_DESCENT_FPM = -300
LANDED_NM = 5
LANDED_SEEN_S = 300
PROBABLY_LANDED_NM = 10
PROBABLY_LANDED_GS_KT = 200
PROBABLY_LANDED_AFTER_S = 300
PROBABLY_LANDED_ALT_FT = 2000
PROBABLY_LANDED_HIGH_AFTER_S = 900
SEARCH_STEP_NM = 250
SEARCH_ROUTE_MAX = 10
SEARCH_LOST_NM = 150
SEARCH_AFTER_S = 64800
SEARCH_GROUND_AFTER_S = 900
TRAIL_MIN_S = 45
TRAIL_GAP_S = 180
TRAIL_MAX_POINTS = 2000
BUDGET_MAX_AGE_S = 120
BUDGET_REACH_NM = 106
BUDGET_FIRST_LOOK_EVERY_S = 30
BUDGET_LOOK_AGAIN_S = 600
BUDGET_BUSY_MIN_S = 300
BUDGET_QUOTA_MAX_S = 3600
BUDGET_FIRST_LOOK_FREE_S = 3600
BUDGET_AGAIN_BUCKET = 1
BUDGET_RADAR_BUCKET = 3
BUDGET_RADAR_REFILL_S = 180
BUDGET_RADAR_DAY = 120
BUDGET_RADAR_WAITING_S = 600
BUDGET_RADAR_GROUND_S = 180
BUDGET_RADAR_AIRBORNE_S = 180
BUDGET_RADAR_ESTIMATED_S = 300
BUDGET_RADAR_LOST_S = 600
BUDGET_RADAR_FIRST_LOOK = 6
BUDGET_ALONE_BUCKET = 2
BUDGET_ALONE_REFILL_S = 360
BUDGET_ALONE_DAY = 40
BUDGET_ALONE_WAITING_S = 900
BUDGET_ALONE_GROUND_S = 360
BUDGET_ALONE_AIRBORNE_S = 360
BUDGET_ALONE_ESTIMATED_S = 600
BUDGET_ALONE_LOST_S = 900
BUDGET_ALONE_FIRST_LOOK = 4
TOL_NM = 0.1                      # comparison only
TOL_S = 1                         # comparison only

DAY_S = 86400
PATH_STEP_NM = 20                 # the projected path is drawn through points this far apart
KEY_PREFIX = "stratoscan-watch-moment-v2:"
KEY_HOUR_S = 3600
MOMENT_ORDER = ("took_off", "heard", "approach", "landed")
FINAL_ROUTE_KEYS = ("origin", "destination", "originPos", "destinationPos", "routeUnconfirmed", "rejected")
SPACES = " \t\n\r"               # the spaces the rules know; any other character is kept


def rnd(x):
    """The spec's round: floor(x + 0.5)."""
    return int(math.floor(x + 0.5))


# ---- geometry -----------------------------------------------------------------

def distance_nm(a, b):
    """Great-circle distance between two [lat, lon] places."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * EARTH_NM * math.asin(min(1.0, math.sqrt(h)))


def bearing_deg(a, b):
    """The first bearing of the great circle from a to b, 0 to 360."""
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    y = math.sin(lo2 - lo1) * math.cos(la2)
    x = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return math.degrees(math.atan2(y, x)) % 360.0


def destination(start, bearing, nm):
    """The place nm along a bearing from start."""
    la1, lo1, brg = math.radians(start[0]), math.radians(start[1]), math.radians(bearing)
    d = nm / EARTH_NM
    la2 = math.asin(max(-1.0, min(1.0, math.sin(la1) * math.cos(d) + math.cos(la1) * math.sin(d) * math.cos(brg))))
    lo2 = lo1 + math.atan2(math.sin(brg) * math.sin(d) * math.cos(la1), math.cos(d) - math.sin(la1) * math.sin(la2))
    return [math.degrees(la2), (math.degrees(lo2) + 540.0) % 360.0 - 180.0]


def angle_off(a, b):
    """How far apart two bearings are, 0 to 180."""
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d


def toward(start, end, nm):
    """The place nm from start along the great circle to end; never past end."""
    left = distance_nm(start, end)
    if nm >= left or left <= 0:
        return [float(end[0]), float(end[1])]
    if nm <= 0:
        return [float(start[0]), float(start[1])]
    return destination(start, bearing_deg(start, end), nm)


def segment_distance_nm(p, a, b):
    """Distance from p to the great-circle segment a to b: to the nearer end
    when p is beyond either."""
    d_ap = distance_nm(a, p)
    length = distance_nm(a, b)
    if length <= 0 or d_ap <= 0:
        return d_ap
    off = math.radians(bearing_deg(a, p) - bearing_deg(a, b))
    if math.cos(off) < 0:
        return d_ap                                   # behind a
    cross = math.asin(max(-1.0, min(1.0, math.sin(d_ap / EARTH_NM) * math.sin(off))))
    ratio = math.cos(d_ap / EARTH_NM) / max(1e-12, math.cos(cross))
    along = math.acos(max(-1.0, min(1.0, ratio))) * EARTH_NM
    if along > length:
        return distance_nm(p, b)                      # beyond b
    return abs(cross) * EARTH_NM


def path(start, end, step_nm=PATH_STEP_NM):
    """The projected path: points every step_nm along the great circle, both
    ends included."""
    length = distance_nm(start, end)
    out = [[float(start[0]), float(start[1])]]
    n = 1
    while n * step_nm < length:
        out.append(toward(start, end, n * step_nm))
        n += 1
    if length > 0:
        out.append([float(end[0]), float(end[1])])
    return out


# ---- small readers --------------------------------------------------------------

def _num(v):
    """A number, or None: a text, a bool and a missing value are not numbers."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if isinstance(v, float) and (math.isnan(v) or math.isinf(v)):
        return None
    return v


def _pos(v):
    """[lat, lon] or None."""
    if isinstance(v, (list, tuple)) and len(v) == 2 and _num(v[0]) is not None and _num(v[1]) is not None:
        return [float(v[0]), float(v[1])]
    return None


def day_start(date):
    """00:00 UTC of a YYYY-MM-DD date; None when it is not a real day."""
    if not isinstance(date, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", date):
        return None
    y, m, d = int(date[0:4]), int(date[5:7]), int(date[8:10])
    if y < 1970 or not 1 <= m <= 12 or not 1 <= d <= calendar.monthrange(y, m)[1]:
        return None
    return calendar.timegm((y, m, d, 0, 0, 0))


def _unspaced(text, more=""):
    """A text without the spaces the rules know (space, tab, line feed,
    carriage return), and without the characters of `more`."""
    return "".join(c for c in str(text or "") if c not in SPACES + more)


def normal_callsign(text):
    """Normal form: upper case, spaces removed, and for three letters and
    then a digit the leading zeros of what follows the letters dropped.
    Letters are A to Z and digits 0 to 9, no others."""
    s = _unspaced(text).upper()
    if re.match(r"[A-Z]{3}[0-9]", s):
        return s[:3] + _no_leading_zeros(s[3:])
    return s


def _no_leading_zeros(number):
    """A callsign's number with its leading zeros dropped. A digit always
    stays first: all zeros is "0", and "00A" is "0A"."""
    rest = number.lstrip("0")
    return rest if "0" <= rest[:1] <= "9" else "0" + rest


# ---- section 2: refusals ---------------------------------------------------------

def refusal(target, aircraft, table):
    """Why this may not be watched: 'hidden', 'private_category',
    'unknown_group', or None when it is allowed. `aircraft` is a record or
    None; `table` is the shared group table (shared/notable-groups.json)."""
    table = table or {}
    if isinstance(aircraft, dict):
        flags = aircraft.get("dbFlags")
        if isinstance(flags, int) and not isinstance(flags, bool) and flags & HIDDEN_MASK:
            return "hidden"
        rare, notable = aircraft.get("rare"), aircraft.get("notable")
        if isinstance(rare, dict) and rare.get("private") is True:
            return "private_category"
        if isinstance(notable, dict) and notable.get("category") in (table.get("private") or []):
            return "private_category"
    if isinstance(target, dict) and target.get("kind") == "group":
        ids = [g.get("id") for g in (table.get("groups") or []) if isinstance(g, dict)]
        if target.get("group") is None or target.get("group") not in ids:
            return "unknown_group"
    return None


# ---- section 14: a flight with the airline's schedule -----------------------------

def _schedule(watch):
    """The watch's schedule, or {} when it has none."""
    s = watch.get("schedule")
    return s if isinstance(s, dict) else {}


def _cancelled(watch):
    return _schedule(watch).get("status") == "cancelled"


def _end_time(end):
    """An end's revised time, else its scheduled time; None with neither."""
    end = end if isinstance(end, dict) else {}
    t = _num(end.get("revised"))
    return t if t is not None else _num(end.get("sched"))


def schedule_times(watch, origin, dest):
    """(dep, arr) when the schedule's times are used: the watch has a
    schedule with both times, arr is not before dep, and O and D are known.
    Otherwise None."""
    s = _schedule(watch)
    dep, arr = _end_time(s.get("from")), _end_time(s.get("to"))
    if not s or dep is None or arr is None or arr < dep or origin is None or dest is None:
        return None
    return (int(dep), int(arr))


# ---- section 8: expiry -----------------------------------------------------------

def expires_at(watch):
    """When a flight watch ends; None for any other watch."""
    target = watch.get("target") or {}
    if target.get("kind") != "flight":
        return None
    m = watch.get("matched") or {}
    if _num(m.get("landedAt")) is not None:
        return int(m["landedAt"]) + FLIGHT_LANDED_KEEP_S
    sched = _num((_schedule(watch).get("from") or {}).get("sched")) if _cancelled(watch) else None
    if sched is not None:
        return int(sched) + FLIGHT_CANCELLED_KEEP_S
    arr = _end_time(_schedule(watch).get("to")) if _schedule(watch).get("status") == "arrived" else None
    if arr is not None:
        return int(arr) + FLIGHT_LANDED_KEEP_S
    if m.get("hex"):
        seen = _num(m.get("lastSeenAt"))
        if seen is None:
            seen = _num(m.get("firstMatchedAt"))
        if seen is not None:
            return int(seen) + FLIGHT_LOST_KEEP_S
    start = day_start(target.get("date"))
    if start is None:
        created = int(_num(watch.get("created")) or 0)
        start = created - created % DAY_S
    return start + FLIGHT_UNMATCHED_KEEP_S


def expired(watch, now):
    at = expires_at(watch)
    return at is not None and now >= at


# ---- section 3: an aircraft, from a record ----------------------------------------

def aircraft_from(record, now, table=None):
    """What the rules use of a record."""
    def first(*keys):
        for k in keys:
            if record.get(k) is not None:
                return record[k]
        return None

    flight = record.get("flight")
    flight = flight.strip(SPACES) if isinstance(flight, str) else ""
    alt = first("alt", "alt_baro")
    kind = record.get("type")
    age = _num(first("seenPos", "seen_pos"))
    lat, lon = _num(record.get("lat")), _num(record.get("lon"))
    source = record.get("source")
    vrate = None
    for k in ("vrate", "baro_rate", "geom_rate"):
        if _num(record.get(k)) is not None:
            vrate = record[k]
            break
    return {
        "hex": _unspaced(record.get("hex")).lower(),
        "flight": flight or None,
        "reg": first("reg", "r"),
        "typeCode": kind.get("code") if isinstance(kind, dict) else record.get("t"),
        "pos": [float(lat), float(lon)] if lat is not None and lon is not None else None,
        "ground": alt == "ground",
        "altFt": _num(alt),
        "gs": _num(record.get("gs")),
        "track": _num(record.get("track")),
        "vrate": vrate,
        "at": now - rnd(age) if age is not None else now,
        "antenna": source is None or source == "antenna",
        "labelled": source != "network",
        "refused": refusal(None, record, table),
    }


def one_each(aircraft, labelled_only=False):
    """A frame brought down to one aircraft for an address (section 4): the
    one with the newest position, and for an aircraft watch only those that
    are labelled. It is refused when any of them is. In the order the
    addresses first came."""
    out = {}
    for a in aircraft:
        if labelled_only and not a["labelled"]:
            continue
        best = out.get(a["hex"])
        if best is None:
            pick = a
        elif a["pos"] is not None and (best["pos"] is None or a["at"] > best["at"]):
            pick = a
        else:
            pick = best
        out[a["hex"]] = dict(pick, refused=bool(a["refused"] or (best is not None and best["refused"])))
    return list(out.values())


# ---- section 5: estimates -----------------------------------------------------------

def eta(pos, gs, dest):
    """Seconds from a position to the destination; None when it cannot be
    worked out."""
    if pos is None or dest is None or gs is None or gs < ESTIMATE_MIN_GS_KT:
        return None
    left = distance_nm(pos, dest)
    hours = (max(0.0, left - ETA_SLOW_NM) / gs
             + (min(left, ETA_SLOW_NM) - min(left, ETA_FINAL_NM)) / min(gs, ETA_SLOW_KT)
             + min(left, ETA_FINAL_NM) / min(gs, ETA_FINAL_KT))
    return rnd(hours * 3600)


def covered(left_nm, gs, dt):
    """The distance flown in dt seconds with left_nm to go, by the three
    speed bands of the time to arrival; never more than left_nm."""
    hours = max(0.0, dt) / 3600.0
    left = max(0.0, left_nm)
    flown = 0.0
    for floor_nm, speed in ((ETA_SLOW_NM, gs), (ETA_FINAL_NM, min(gs, ETA_SLOW_KT)), (0.0, min(gs, ETA_FINAL_KT))):
        stretch = max(0.0, left - floor_nm)
        if stretch <= 0:
            continue
        if speed <= 0:
            break
        need = stretch / speed
        if hours < need:
            return flown + speed * hours
        flown += stretch
        left -= stretch
        hours -= need
    return min(flown, max(0.0, left_nm))


def turned_away(matched):
    """Heading away from the destination for TURNED_AWAY_S or more."""
    last = (matched or {}).get("last")
    since = _num((matched or {}).get("awaySince"))
    return bool(isinstance(last, dict) and since is not None and last.get("at", 0) - since >= TURNED_AWAY_S)


def estimate(last, dest, away, now):
    """Where a silent aircraft is thought to be: [lat, lon]."""
    here = [float(last["lat"]), float(last["lon"])]
    gs, track = _num(last.get("gs")), _num(last.get("track"))
    if track is None or gs is None or gs < ESTIMATE_MIN_GS_KT:
        return here
    dt = max(0, now - last["at"])
    if dest is None or away:
        return destination(here, track, gs * min(dt, ESTIMATE_NO_DEST_MAX_S) / 3600.0)
    d = covered(distance_nm(here, dest), gs, dt)
    d1 = min(d, gs * ESTIMATE_BEND_S / 3600.0)
    p1 = destination(here, track, d1) if d1 > 0 else here
    return toward(p1, dest, min(d - d1, distance_nm(p1, dest)))


# ---- section 3: matching a flight ----------------------------------------------------

def _descending(vrate):
    return vrate is not None and vrate <= APPROACH_DESCENT_FPM


def _t0(target, origin, dest):
    """The start of the watch's day, by the longitude of the airport its date
    is about; None with no real date or no such airport."""
    start = day_start(target.get("date"))
    about = dest if target.get("dateIs") == "arrival" else origin
    if start is None or about is None:
        return None
    return start - rnd(about[1] * 240)


def candidates(watch, aircraft, now):
    """A flight watch with no aircraft yet, against a frame's aircraft (as
    aircraft_from gives them). Returns (found, addresses, doubt)."""
    aircraft = one_each(aircraft)
    target = watch.get("target") or {}
    m = watch.get("matched") or {}
    origin, dest = _pos(m.get("originPos")), _pos(m.get("destinationPos"))
    start = day_start(target.get("date"))
    times = schedule_times(watch, origin, dest)       # section 14: the flight's own times
    if target.get("kind") != "flight" or dest is None or _cancelled(watch):
        return ("none", [], None)
    if start is None and times is None:
        return ("none", [], None)
    # Only the watch's own callsign picks an aircraft: nothing of the
    # schedule ever does (section 14).
    want = normal_callsign(target.get("callsign"))
    if not want:
        return ("none", [], None)
    rejected = m.get("rejected") or []
    arrival = target.get("dateIs") == "arrival"
    t0 = _t0(target, origin, dest) if times is None else None
    length = distance_nm(origin, dest) if origin is not None else None

    found = []                                        # (hex, time, how it was placed, aircraft)
    for a in aircraft:
        shows = bool(a["flight"]) and normal_callsign(a["flight"]) == want
        if a["refused"] or not shows:
            continue
        if a["hex"] in rejected or a["pos"] is None or now - a["at"] > MATCH_STALE_S:
            continue
        to_dest = bearing_deg(a["pos"], dest)
        on_course = a["track"] is not None and angle_off(a["track"], to_dest) <= MATCH_HEADING_DEG
        if origin is None:
            if (not a["ground"] and on_course
                    and start - MATCH_BEFORE_S <= now <= start + MATCH_AFTER_S):
                found.append((a["hex"], now, "d", a))
            continue
        from_origin = distance_nm(origin, a["pos"])
        if a["ground"]:
            how = "a" if from_origin <= MATCH_ORIGIN_NM else None
        elif from_origin <= MATCH_ORIGIN_NM:
            how = None if _descending(a["vrate"]) else "b"
        else:
            how = "c" if on_course and segment_distance_nm(a["pos"], origin, dest) <= MATCH_ROUTE_NM else None
        if how is None:
            continue
        if times is not None:
            dep, arr = times
            if how in ("a", "b"):
                ok = dep - GROUND_EARLY_S <= now <= dep + DEPART_LATE_S
            else:
                ok = dep - DEPART_SLACK_S <= a["at"] <= arr + DEPART_LATE_S
            if ok:
                found.append((a["hex"], now if how in ("a", "b") else a["at"], how, a))
            continue
        if not arrival:
            t = now if how in ("a", "b") else a["at"] - rnd(from_origin / MATCH_CRUISE_KT * 3600)
        elif how == "a":
            t = now + rnd(length / MATCH_CRUISE_KT * 3600)
        else:
            gs = a["gs"] if a["gs"] is not None and a["gs"] >= ESTIMATE_MIN_GS_KT else MATCH_CRUISE_KT
            t = a["at"] + eta(a["pos"], gs, dest)
        first = t0 - DEPART_SLACK_S - (GROUND_EARLY_S if how == "a" and not arrival else 0)
        if not first <= t <= t0 + DAY_S + DEPART_LATE_S:
            continue
        found.append((a["hex"], t, how, a))

    if not found:
        return ("none", [], None)
    if len(found) > 1:
        return ("doubtful", [f[0] for f in found], "several")
    one = found[0]
    if origin is None:
        return ("doubtful", [one[0]], "no_origin")
    if times is None and (one[1] < t0 + EDGE_INSIDE_S or one[1] > t0 + DAY_S - EDGE_INSIDE_S):
        return ("doubtful", [one[0]], "edge")
    if one[2] == "b" and (one[3]["vrate"] is None or one[3]["vrate"] < MATCH_CLIMB_FPM):
        return ("doubtful", [one[0]], "unclear")
    return ("match", [one[0]], None)


# ---- sections 4 to 6: one frame --------------------------------------------------------

def _state(matched):
    return (matched or {}).get("state") or "waiting"


def _is_final(matched):
    return bool(matched) and (matched.get("state") == "landed" or matched.get("over") is True)


def _due(matched, last, flying_s):
    """When a flight last heard at `last`, with `flying_s` to go, should be
    down. An alert from the radar (apply_alert) can put lastSeenAt later than
    `last`; it is never down before that."""
    due = last["at"] + (flying_s or 0)
    seen = _num(matched.get("lastSeenAt"))
    return due if seen is None else max(due, seen)


def _reached(matched, moment):
    return any(f.get("moment") == moment for f in (matched.get("fired") or []) if isinstance(f, dict))


def _heard(a):
    """A record's position, as `matched.last` holds it."""
    out = {"lat": a["pos"][0], "lon": a["pos"][1], "ground": a["ground"], "at": a["at"], "antenna": a["antenna"]}
    if a["altFt"] is not None and not a["ground"]:
        out["altFt"] = a["altFt"]
    for k in ("gs", "track", "vrate"):
        if a[k] is not None:
            out[k] = a[k]
    if a["flight"]:
        out["callsign"] = normal_callsign(a["flight"])
    return out


def _result(watch, found=("none", [], None)):
    return {"watch": watch, "found": found[0], "among": list(found[1]), "doubt": found[2], "remove": False,
            "estimate": None, "etaS": None, "leftNm": None, "pathShown": False, "raised": []}


def step(watch, records, places, table, now):
    """One frame: match if needed, then the state, the estimate and the
    moments. `records` are the frame's aircraft records (none is silence);
    `places` is {"radar": [lat, lon] or None, "me": the same}.

    Returns a dict: `watch` (a copy, with `matched` brought up to date),
    `found` ('none', 'match' or 'doubtful') with `among` and `doubt`,
    `remove`, `estimate`, `etaS`, `leftNm`, `pathShown`, and `raised`, the
    moments to tell in this frame."""
    watch = copy.deepcopy(watch)
    aircraft = [aircraft_from(r, now, table) for r in (records or []) if isinstance(r, dict)]
    kind = (watch.get("target") or {}).get("kind")
    if kind == "flight":
        return _flight_step(watch, one_each(aircraft), now)
    if kind == "aircraft":
        return _aircraft_step(watch, one_each(aircraft, labelled_only=True), places or {}, now)
    return _result(watch)


def _set_matched(watch, matched):
    if matched:
        watch["matched"] = matched
    else:
        watch.pop("matched", None)


def _flight_step(watch, aircraft, now):
    m = watch.get("matched") or {}

    # A refused aircraft leaves the list of rejected ones, in every frame.
    if m.get("rejected"):
        gone = {a["hex"] for a in aircraft if a["refused"]}
        kept = [h for h in m["rejected"] if h not in gone]
        if kept:
            m["rejected"] = kept
        else:
            m.pop("rejected")
        _set_matched(watch, m)

    if m.get("hex") and any(a["hex"] == m["hex"] and a["refused"] for a in aircraft):
        # It turned out hidden or private: the route alone is kept, and the
        # address leaves no trace. A flight that has ended is not spared.
        _set_matched(watch, {k: m[k] for k in FINAL_ROUTE_KEYS if m.get(k) is not None})
        return _result(watch)

    if _is_final(m):
        return _result(watch)

    found = ("none", [], None)
    if not m.get("hex"):
        found = candidates(watch, aircraft, now)
        if found[0] != "match":
            return _result(watch, found)
        one = next(a for a in aircraft if a["hex"] == found[1][0])
        m["hex"] = one["hex"]
        if one["reg"]:
            m["reg"] = one["reg"]
        if one["flight"]:
            m["callsign"] = normal_callsign(one["flight"])
        m["firstMatchedAt"] = now
        watch["matched"] = m

    out = _result(watch, found)
    wanted = watch.get("moments") or []
    origin, dest = _pos(m.get("originPos")), _pos(m.get("destinationPos"))
    prev = m.get("last") if isinstance(m.get("last"), dict) else None
    state_before = _state(m)
    reached_now = []                                  # (entry, told)

    def reach(moment, at, told=True, **more):
        entry = {"moment": moment, "at": at}
        entry.update({k: v for k, v in more.items() if v is not None and v is not False or k == "certain"})
        reached_now.append((entry, told))

    def finish():
        # Recorded and told in the one order: took off, heard, approach, landed.
        reached_now.sort(key=lambda e: MOMENT_ORDER.index(e[0]["moment"]))
        if reached_now:
            m["fired"] = list(m.get("fired") or []) + [e for e, _ in reached_now]
        out["raised"] = [e for e, told in reached_now if told and e["moment"] in wanted]
        watch["matched"] = m
        return out

    heard = None
    for a in aircraft:
        if a["hex"] == m["hex"] and a["pos"] is not None and (prev is None or a["at"] > prev["at"]):
            if heard is None or a["at"] > heard["at"]:
                heard = a

    if heard is not None:
        if (not heard["ground"] and m.get("airborneAt") is None and heard["flight"] and m.get("callsign")
                and normal_callsign(heard["flight"]) != normal_callsign(m["callsign"])):
            # It has not flown as this flight, and it is flying as another:
            # it is not the flight's aircraft. Back to the route alone.
            _set_matched(watch, {k: m[k] for k in FINAL_ROUTE_KEYS if m.get(k) is not None})
            return _result(watch)
        gap = heard["at"] - prev["at"] if prev else None
        prev_pos = [prev["lat"], prev["lon"]] if prev else None
        eta_prev = None
        if prev and not prev.get("ground"):
            eta_prev = eta(prev_pos, _num(prev.get("gs")), dest)
        from_dest = distance_nm(heard["pos"], dest) if dest else None
        off_course = (dest is not None and heard["track"] is not None
                      and angle_off(heard["track"], bearing_deg(heard["pos"], dest)) > TURNED_AWAY_DEG)

        # Over: the flight had time to arrive and be gone, and this is a later one.
        if (dest is not None and m.get("airborneAt") is not None and eta_prev is not None
                and heard["at"] > _due(m, prev, eta_prev) + LOST_AFTER_S):
            now_cs = normal_callsign(heard["flight"]) if heard["flight"] else None
            other = bool(now_cs and prev.get("callsign") and now_cs != normal_callsign(prev["callsign"]))
            leaving = not heard["ground"] and from_dest > TURNED_AWAY_OUTSIDE_NM and off_course
            parked = heard["ground"] and from_dest > LANDED_NM
            if other or leaving or parked:
                m["over"] = True
                m["state"] = "probably_landed"
                if not _reached(m, "landed"):
                    m["landedAt"] = _due(m, prev, eta_prev)
                    reach("landed", m["landedAt"], certain=False, timeEstimated=True)
                return finish()

        due_prev = None if eta_prev is None else _due(m, prev, eta_prev)
        # An alert may know of something later than this position.
        landed_at, seen = _num(m.get("landedAt")), _num(m.get("lastSeenAt"))
        behind = seen is not None and heard["at"] < seen
        before_landing = state_before == "probably_landed" and landed_at is not None and heard["at"] <= landed_at
        m["last"] = _heard(heard)
        m["lastSeenAt"] = heard["at"] if seen is None else max(seen, heard["at"])

        # Turned away, kept up to date on every position well outside the destination.
        if dest is not None and from_dest > TURNED_AWAY_OUTSIDE_NM:
            if off_course:
                if m.get("awaySince") is None:
                    m["awaySince"] = heard["at"]
            else:
                m.pop("awaySince", None)

        if heard["ground"] and (_num(m.get("airborneAt")) or 0) > heard["at"]:
            pass                                      # still at its gate: it has taken off since
        elif heard["ground"]:
            at_dest = dest is not None and from_dest <= LANDED_NM
            flown = m.get("airborneAt") is not None
            if at_dest and (flown or origin is None or distance_nm(heard["pos"], origin) > LANDED_NM):
                m["state"] = "landed"
                told = _reached(m, "landed")
                if not told or landed_at is None:
                    if gap is not None and gap <= LANDED_SEEN_S:
                        when, more = heard["at"], {}
                    else:
                        when, more = heard["at"] if due_prev is None else min(heard["at"], due_prev), {"timeEstimated": True}
                    m["landedAt"] = when
                    if told:                          # told too soon: this one takes its place, untold
                        m["fired"] = [{"moment": "landed", "at": when, "certain": True, **more} if f.get("moment") == "landed" else f
                                      for f in m["fired"]]
                    else:
                        reach("landed", when, certain=True, **more)
            elif flown:
                m["elsewhere"] = True                 # the state stays as it was,
                if state_before in ("estimated", "lost"):
                    m["state"] = "airborne"           # but it has been heard: no estimate any more
            else:
                m["state"] = "waiting"
        else:
            if m.get("airborneAt") is None:
                m["airborneAt"] = heard["at"]
                if origin is not None:
                    out_nm = distance_nm(origin, heard["pos"])
                    if out_nm <= TOOK_OFF_NM:
                        reach("took_off", heard["at"])
                    else:
                        when = heard["at"] - rnd(out_nm / MATCH_CRUISE_KT * 3600)
                        reach("took_off", when, told=now - when <= TOOK_OFF_LATE_S, timeEstimated=True)
            m.pop("elsewhere", None)
            if not before_landing:                    # else it was in the air before it landed: nothing new
                if state_before in ("probably_landed", "lost"):
                    m.pop("landedAt", None)
                if (behind and state_before == "approach") or dest is not None and from_dest <= APPROACH_NM and (
                        _descending(heard["vrate"]) or state_before == "approach"):
                    m["state"] = "approach"
                else:
                    m["state"] = "airborne"
                out["etaS"] = eta(heard["pos"], heard["gs"], dest)

        if heard["antenna"] and not _reached(m, "heard"):
            reach("heard", heard["at"])
        if m["state"] == "approach" and state_before != "approach" and not _reached(m, "approach"):
            reach("approach", heard["at"], etaS=eta(heard["pos"], heard["gs"], dest))
        if dest is not None:
            out["leftNm"] = from_dest

    elif state_before == "probably_landed" and _num(m.get("landedAt")) is not None \
            and (prev is None or m["landedAt"] >= prev["at"]):
        pass                                          # silence is what a landed flight does

    elif state_before in ("airborne", "approach") and m.get("elsewhere") is not True \
            and (prev is None or prev.get("ground")):
        # In the air by an alert's word alone, and where is not known: no
        # estimate, but it does not fly for ever.
        flown_at = _num(m.get("airborneAt"))
        due = max([t for t in (_num(m.get("lastSeenAt")), flown_at) if t is not None], default=now)
        if state_before == "airborne" and flown_at is not None and origin is not None and dest is not None:
            due = max(due, flown_at + rnd(distance_nm(origin, dest) / MATCH_CRUISE_KT * 3600))
        if now > due + LOST_AFTER_S:
            m["state"] = "lost"

    elif prev is not None and not prev.get("ground") and m.get("lastSeenAt") is not None \
            and now - m["lastSeenAt"] > ESTIMATE_AFTER_S:
        silence = now - m["lastSeenAt"]
        last_pos = [prev["lat"], prev["lon"]]
        gs, vrate = _num(prev.get("gs")), _num(prev.get("vrate"))
        eta_last = eta(last_pos, gs, dest)
        # Lost this low it was about to touch down. Lost higher it may be flying
        # its way around to the runway: that takes a longer silence.
        alt = _num(prev.get("altFt"))
        low = alt is not None and alt <= PROBABLY_LANDED_ALT_FT
        if (dest is not None and distance_nm(last_pos, dest) <= PROBABLY_LANDED_NM
                and gs is not None and gs < PROBABLY_LANDED_GS_KT
                and (_descending(vrate) or _reached(m, "approach"))
                and silence >= (PROBABLY_LANDED_AFTER_S if low else PROBABLY_LANDED_HIGH_AFTER_S)):
            m["state"] = "probably_landed"
            if _num(m.get("landedAt")) is None:
                # later than the last position: an alert dated by that very
                # second is not news to a phone that heard it too
                m["landedAt"] = m["lastSeenAt"] + 1 if low else max(m["lastSeenAt"] + 1, _due(m, prev, eta_last))
            if not _reached(m, "landed"):
                reach("landed", m["landedAt"], certain=False)
        elif now <= _due(m, prev, eta_last) + LOST_AFTER_S:
            m["state"] = "estimated"
        else:
            m["state"] = "lost"

    if m.get("state") in ("estimated", "lost") and prev is not None and not prev.get("ground") and heard is None:
        last = prev
        out["estimate"] = estimate(last, dest, turned_away(m), now)
        eta_last = eta([last["lat"], last["lon"]], _num(last.get("gs")), dest)
        if eta_last is not None:
            # from the position it was worked out from: an alert from the
            # radar (apply_alert) can put lastSeenAt later than that
            out["etaS"] = max(0, eta_last - (now - last["at"]))
        if dest is not None:
            out["leftNm"] = distance_nm(out["estimate"], dest)

    out["pathShown"] = (dest is not None and m.get("routeUnconfirmed") is not True
                        and m.get("state") in ("airborne", "estimated", "approach")
                        and not turned_away(m))
    return finish()


def _aircraft_step(watch, aircraft, places, now):
    """An aircraft watch by address: `near`, once a visit."""
    out = _result(watch)
    target, place = watch.get("target") or {}, watch.get("place") or {}
    want = _unspaced(target.get("hex")).lower()
    if not want:
        return out                                    # by registration or callsign: nothing yet
    mine = [a for a in aircraft if a["hex"] == want and a["labelled"]]
    if not mine:
        return out
    if any(a["refused"] for a in mine):
        out["remove"] = True
        return out
    where = _pos(places.get("radar")) if place.get("kind") == "radar" else \
        _pos(places.get("me")) if place.get("kind") == "me" else None
    if where is None:
        return out
    reach_nm = _num(place.get("nm"))
    reach_nm = NEAR_DEFAULT_NM if reach_nm is None else reach_nm
    m = watch.get("matched") or {}
    for a in sorted(mine, key=lambda a: a["at"]):
        if a["pos"] is None or now - a["at"] > MATCH_STALE_S or distance_nm(a["pos"], where) > reach_nm:
            continue
        near_at = _num(m.get("nearAt"))
        told = next((f for f in m.get("fired") or [] if f.get("moment") == "near"), None)
        if told is not None and told.get("visit") is None and near_at == told["at"] <= a["at"] \
                and a["at"] - near_at <= NEAR_ALERT_KEEP_S:
            pass                                      # the visit an alert has told of goes on
        elif near_at is None or a["at"] - near_at >= NEAR_REARM_S:
            m["visit"] = int(_num(m.get("visit")) or 0) + 1
            entry = {"moment": "near", "at": a["at"], "visit": m["visit"]}
            m["fired"] = [entry]                      # only the newest is kept
            if "near" in (watch.get("moments") or []):
                out["raised"].append(entry)
        if near_at is None or a["at"] > near_at:
            m["nearAt"] = a["at"]
    _set_matched(watch, m)
    return out


# ---- section 6: the once-only key, and applying an alert ----------------------------------

def _address(text):
    """An aircraft's address as it is compared: lower case, no spaces."""
    return _unspaced(text).lower()


def moment_key(secret_b64, moment, address, at):
    """The once-only key of a moment (#156): one moment of one aircraft for
    one watch has one key, on the phone and on the radar alike. `address` is
    the aircraft's; `at` is the moment's time, and counts for `near` alone,
    by its hour."""
    secret = base64.b64decode(secret_b64)
    if moment == "probably_landed":
        moment = "landed"
    text = KEY_PREFIX + moment + ":" + _address(address)
    if moment == "near":
        text += ":%d" % (at // KEY_HOUR_S)
    mac = hmac.new(secret, text.encode("utf-8"), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac[:16]).decode("ascii").rstrip("=")


def apply_alert(watch, alert, key):
    """What an alert from the radar tells the phone's own copy of the watch:
    the watch brought up to date, or None when the alert is not for it (it
    was edited since, or this is not its aircraft). `alert` holds `id`,
    `moment`, `at`, `hex`, and where they apply `reg`, `callsign`, `certain`,
    `timeEstimated` and `etaS`; `key` is the once-only key it came with.
    Applying one twice changes nothing more. Several go in oldest first."""
    target = watch.get("target") or {}
    kind, moment, at = target.get("kind"), alert.get("moment"), alert.get("at")
    address = _address(alert.get("hex"))
    if str(alert.get("id")).lower() != str(watch.get("id")).lower() or not address:
        return None
    if moment not in (MOMENT_ORDER if kind == "flight" else ("near",) if kind in ("aircraft", "type") else ()):
        return None
    if not hmac.compare_digest(moment_key(watch["secret"], moment, address, at).encode(), str(key).encode()):
        return None
    out = copy.deepcopy(watch)
    m = out.get("matched") or {}

    if kind != "flight":
        # A type, or a tail number whose address isn't known, was added at the
        # radar: which aircraft it is, is the radar's word, and the key's.
        if kind == "aircraft" and _address(target.get("hex")) not in ("", address):
            return None
        near_at = _num(m.get("nearAt"))
        told = any(f.get("moment") == "near" for f in m.get("fired") or [])
        if not told or near_at is None or at > near_at:
            m["fired"] = [{"moment": "near", "at": at}]     # only the newest is kept; no visit: it is an alert's
        m["nearAt"] = at if near_at is None else max(near_at, at)
        out["matched"] = m
        return out

    mine = _address(m.get("hex"))
    if address in [_address(h) for h in m.get("rejected") or []] or (mine and mine != address):
        return None
    if not mine:
        m["hex"] = address
        m["firstMatchedAt"] = at
        if alert.get("reg"):
            m["reg"] = alert["reg"]
        if alert.get("callsign"):
            m["callsign"] = normal_callsign(alert["callsign"])

    state = _state(m)
    fired = list(m.get("fired") or [])
    old = next((f for f in fired if f.get("moment") == moment), None)
    seen, landed_at = _num(m.get("lastSeenAt")), _num(m.get("landedAt"))
    newer = seen is None or at > seen
    sure = state == "landed" or (moment == "landed" and old is not None and old.get("certain") is True)
    certain = alert.get("certain") is True
    worked_out = alert.get("timeEstimated") is True

    entry = {"moment": moment, "at": at}
    if moment == "landed":
        entry["certain"] = certain
    if worked_out:
        entry["timeEstimated"] = True
    if moment == "approach" and alert.get("etaS") is not None:
        entry["etaS"] = alert["etaS"]
    if old is None:
        fired.append(entry)
    elif moment == "landed" and certain and not sure:
        fired[fired.index(old)] = entry
    m["fired"] = fired

    if moment == "landed":
        if certain and not sure:
            m["state"], m["landedAt"] = "landed", at
        elif not certain and not sure and m.get("over") is not True and (seen is None or at >= seen) \
                and not (state == "probably_landed" and landed_at is not None):
            m["state"], m["landedAt"] = "probably_landed", at
    else:
        # `heard` may have been on the ground: it says nothing of flying.
        if moment != "heard" and m.get("airborneAt") is None:
            m["airborneAt"] = at
        if newer and (landed_at is None or at > landed_at) and not _is_final(m):
            if moment != "heard":
                m["state"] = "approach" if moment == "approach" else "airborne"
                m.pop("landedAt", None)
                m.pop("elsewhere", None)
            elif state in ("estimated", "lost"):
                m["state"] = "airborne"
    # The time of a position that was heard, never one worked out.
    if newer and not worked_out and (moment != "landed" or certain):
        m["lastSeenAt"] = at
    out["matched"] = m
    return out


# ---- section 10: where to look for a flight ---------------------------------------------------

def search_window(watch):
    """[first, last] second a flight is looked for, or None for never."""
    target = watch.get("target") or {}
    m = watch.get("matched") or {}
    origin, dest = _pos(m.get("originPos")), _pos(m.get("destinationPos"))
    if target.get("kind") != "flight" or _cancelled(watch):
        return None
    times = schedule_times(watch, origin, dest)       # section 14 first, whatever the date says
    if times is not None:
        return [times[0] - GROUND_EARLY_S - 3600, times[1] + DEPART_LATE_S]
    start = day_start(target.get("date"))
    if dest is None or start is None:
        return None
    if origin is None:
        return [start - MATCH_BEFORE_S, start + MATCH_AFTER_S + SEARCH_AFTER_S]
    t0 = _t0(target, origin, dest)
    if target.get("dateIs") == "arrival":
        flight_s = rnd(distance_nm(origin, dest) / MATCH_CRUISE_KT * 3600)
        return [t0 - DEPART_SLACK_S - flight_s - GROUND_EARLY_S, t0 + DAY_S + DEPART_LATE_S]
    return [t0 - DEPART_SLACK_S - GROUND_EARLY_S, t0 + DAY_S + DEPART_LATE_S + SEARCH_AFTER_S]


def search(watch, now):
    """Which areas to ask the public network about, for a flight watch.
    Returns {"window", "waiting", "firstLook"}; an area is [lat, lon, why]."""
    window = search_window(watch)
    out = {"window": window, "waiting": [], "firstLook": []}
    m = watch.get("matched") or {}
    if window is None or not window[0] <= now <= window[1]:
        return out
    if _is_final(m) or m.get("state") == "probably_landed":
        return out
    origin, dest = _pos(m.get("originPos")), _pos(m.get("destinationPos"))
    last = m.get("last") if isinstance(m.get("last"), dict) else None

    def area(p, why):
        return [p[0], p[1], why]

    def once():
        """The areas asked once: the destination, then the route's points
        from the middle outward."""
        areas = [area(dest, "destination")]
        if origin is not None:
            length = distance_nm(origin, dest)
            n = max(0, min(SEARCH_ROUTE_MAX, int(math.ceil(length / SEARCH_STEP_NM)) - 1))
            middle = (n + 1) / 2.0
            for i in sorted(range(1, n + 1), key=lambda i: (abs(i - middle), i)):
                areas.append(area(toward(origin, dest, length * i / (n + 1)), "route"))
        return areas

    if not m.get("hex"):
        out["firstLook"] = once()
        if origin is not None:
            out["waiting"].append(area(origin, "origin"))
        return out
    if last is None:
        # Known from an alert alone, and not heard here yet: it may be
        # anywhere on its way, or near its destination when on approach.
        if m.get("state") == "approach":
            out["waiting"] = [area(dest, "destination")]
            out["firstLook"] = [area(dest, "destination")]
            return out
        out["firstLook"] = once()
        for a in once():
            out["waiting"] += ([area(origin, "origin")] if origin is not None else []) + [a]
        return out
    here = [last["lat"], last["lon"]]
    if last.get("ground"):
        if m.get("elsewhere") is True or origin is None:
            out["waiting"].append(area(here, "last"))
        elif now - last["at"] <= SEARCH_GROUND_AFTER_S:
            out["waiting"].append(area(origin, "origin"))
        else:
            # Not heard for a while: it may have left unheard. The origin
            # still, in turn with each area that is asked once.
            for a in once():
                out["waiting"] += [area(origin, "origin"), a]
        return out
    state = _state(m)
    if state not in ("estimated", "lost"):
        out["waiting"].append(area(here, "last"))
        return out
    away = turned_away(m)
    est = estimate(last, dest, away, now)
    out["waiting"].append(area(est, "estimate"))
    if state == "lost":
        track = _num(last.get("track"))
        if away:
            if track is not None:
                out["waiting"].append(area(destination(est, track, SEARCH_LOST_NM), "ahead"))
                out["waiting"].append(area(destination(est, track + 180.0, SEARCH_LOST_NM), "behind"))
        else:
            # Behind is back the way it came: a lost flight's estimate has
            # usually reached the destination, where "away" has no direction.
            out["waiting"].append(area(toward(est, dest, SEARCH_LOST_NM), "ahead"))
            out["waiting"].append(area(toward(est, here, SEARCH_LOST_NM), "behind"))
    return out


# ---- section 11: how often the network is asked ---------------------------------------------------

class Budget:
    """One budget for all of a phone's watches. It is asked "what now?" at a
    time, and answers with one question or none."""

    def __init__(self, radar, now, day=None, used=0, last=None):
        self.radar = bool(radar)
        r = self.rates()
        self.tokens = r["bucket"]
        self.since = now
        self.day = now // DAY_S if day is None else day
        self.used = used
        self._day(now)
        self.last = last                              # when the last question that counted was asked
        self.quiet_until = 0
        self.free_at = []                             # when each free first-look question was asked
        self.free_from = 0                            # no free one before this
        if last is not None:
            # Made again with the last question's time kept (the app was
            # started again): the bucket is as if it had been empty then, and
            # no question is free until an hour after it.
            whole = (now - last) // r["refill"] if last <= now else 0
            self.tokens = min(r["bucket"], whole)
            if self.tokens < r["bucket"] and last <= now:
                self.since = last + whole * r["refill"]
            self.free_from = min(last, now) + BUDGET_FIRST_LOOK_FREE_S
        elif self.used > 0:
            # Made again on a day it has already asked, with no time kept:
            # no full bucket and no free questions a second time.
            self.tokens = min(self.tokens, BUDGET_AGAIN_BUCKET)
            self.free_from = now + BUDGET_FIRST_LOOK_FREE_S
        self.last_first_look = None
        self.asked = {}                               # watch id: when it was last asked about
        self.turn = {}                                # watch id: which of its areas is next
        self.looks = {}                               # watch id: {"left": [...], "at": when taken, "asked": how many}

    def rates(self):
        p = "BUDGET_RADAR_" if self.radar else "BUDGET_ALONE_"
        g = globals()
        return {"bucket": g[p + "BUCKET"], "refill": g[p + "REFILL_S"], "day": g[p + "DAY"],
                "waiting": g[p + "WAITING_S"], "ground": g[p + "GROUND_S"], "airborne": g[p + "AIRBORNE_S"],
                "estimated": g[p + "ESTIMATED_S"], "lost": g[p + "LOST_S"], "firstLook": g[p + "FIRST_LOOK"]}

    def cap_reached(self, now):
        self._day(now)
        return self.used >= self.rates()["day"]

    def _day(self, now):
        # The day before the count's own (the clock was set back) is still its
        # own; a clock further back takes the count with it to its day.
        if now // DAY_S > self.day:
            self.day, self.used = now // DAY_S, 0
        elif now // DAY_S < self.day - 1:
            self.day = now // DAY_S

    def _refill(self, now):
        r = self.rates()
        self.since = min(self.since, now)             # never after now (the clock was set back)
        whole = (now - self.since) // r["refill"]
        self.tokens += whole
        self.since += whole * r["refill"]
        if self.tokens >= r["bucket"]:
            self.tokens, self.since = r["bucket"], now

    def _pace(self, watch):
        r = self.rates()
        m = watch.get("matched") or {}
        last = m.get("last")
        if not m.get("hex") or not isinstance(last, dict):
            return r["waiting"]
        if last.get("ground"):
            return r["ground"]
        return r[m["state"]] if m.get("state") in ("estimated", "lost") else r["airborne"]

    def next(self, watches, now, covered=None):
        """The one question to ask now, or None: {"watch": id, "area":
        [lat, lon, why], "firstLook": bool}. `covered(lat, lon, why)` says the
        app's own view already holds that area."""
        self._day(now)
        self._refill(now)
        r = self.rates()
        if now < self.quiet_until or self.used >= r["day"]:
            return None
        found = {w.get("id"): search(w, now) for w in watches}
        for w in watches:
            look = found[w.get("id")]["firstLook"]
            if look and w.get("id") not in self.looks:
                self.looks[w.get("id")] = {"left": list(look), "at": now, "asked": 0}

        for _ in range(1000):                         # each turn asks, gives up, or marks one covered area
            due = []
            for i, w in enumerate(watches):
                wid = w.get("id")
                if not found[wid]["waiting"]:
                    continue
                at = self.asked.get(wid)
                if at is None or now - at >= self._pace(w):
                    has = 0 if (w.get("matched") or {}).get("hex") else 1
                    due.append((has, at is not None, at or 0, i, w))
            if due:
                w = min(due, key=lambda d: d[:4])[4]
                wid = w.get("id")
                areas = found[wid]["waiting"]
                area = areas[self.turn.get(wid, 0) % len(areas)]
                is_covered = covered is not None and covered(area[0], area[1], area[2])
                if is_covered or self.tokens >= 1:
                    self.turn[wid] = self.turn.get(wid, 0) + 1
                    self.asked[wid] = now
                    if is_covered:
                        continue                      # marked as asked, at no cost: no token is needed
                    self.tokens -= 1
                    self.used += 1
                    self.last = now
                    return {"watch": wid, "area": area, "firstLook": False}

            if self.last_first_look is not None and now - self.last_first_look < BUDGET_FIRST_LOOK_EVERY_S:
                return None
            # Each flight's likeliest place before any one's next (the sort keeps the list's order).
            for w in sorted(watches, key=lambda w: self.looks.get(w.get("id"), {}).get("asked", 0)):
                wid = w.get("id")
                look = self.looks.get(wid)
                if not look or not look["left"] or not found[wid]["firstLook"]:
                    continue
                if covered is not None and covered(look["left"][0][0], look["left"][0][1], look["left"][0][2]):
                    look["left"].pop(0)
                    break                             # marked as asked; choose again
                # The first few in any hour cost no token, for all watches together.
                self.free_at = [t for t in self.free_at if now - t < BUDGET_FIRST_LOOK_FREE_S]
                if now >= self.free_from and len(self.free_at) < r["firstLook"]:
                    self.free_at.append(now)
                elif self.tokens >= 1:
                    self.tokens -= 1
                else:
                    return None                       # it waits for a token
                self.used += 1
                self.last = now
                self.last_first_look = now
                look["asked"] += 1
                return {"watch": wid, "area": look["left"].pop(0), "firstLook": True}
            else:
                return None
        return None

    def refused(self, why, retry_after_s, now):
        """The relay said no: 'busy' or 'quota'."""
        retry = _num(retry_after_s)
        if retry is not None and retry < 0:
            retry = None                              # a time below 0 names no time
        if why == "quota":
            wait = BUDGET_QUOTA_MAX_S if retry is None else min(BUDGET_QUOTA_MAX_S, max(BUDGET_BUSY_MIN_S, retry))
        else:
            wait = max(BUDGET_BUSY_MIN_S, retry or 0)
        self.quiet_until = max(self.quiet_until, now + int(math.ceil(wait)))

    def look_again(self, watch, now):
        """Run a watch's first look once more; False when it ran too lately."""
        wid = watch.get("id")
        look = self.looks.get(wid)
        if look is not None and now - look["at"] < BUDGET_LOOK_AGAIN_S:
            return False                              # its present first look is too new
        self.looks.pop(wid, None)
        return True

    def forget(self, watch_id):
        for book in (self.asked, self.turn, self.looks):
            book.pop(watch_id, None)


# ---- section 12: reading a flight number ---------------------------------------------------------------

_CALLSIGN_NUMBER = re.compile(r"[0-9]{1,4}|[0-9]{1,3}[A-Z]|[0-9]{1,2}[A-Z]{2}")
_AIRLINE_CODE = r"[A-Z]{2}|[A-Z][0-9]|[0-9][A-Z]"


def _typed(text):
    return _unspaced(text, "-").upper()


def read_number(text, table):
    """What a person typed, read as a callsign or an airline's flight number.
    `table` maps an airline's two-character code to the three letters its
    callsigns begin with. Returns {"kind": ...}: 'callsign' (with
    `callsign`), 'airline' (`iata`, `number`, `callsigns`), 'unknown_airline'
    (`iata`, `number`) or 'invalid'."""
    s = _typed(text)
    if re.match(r"[A-Z]{3}[0-9]", s):
        rest = _no_leading_zeros(s[3:])
        if _CALLSIGN_NUMBER.fullmatch(rest):
            return {"kind": "callsign", "callsign": s[:3] + rest}
        return {"kind": "invalid"}
    m = re.fullmatch(r"(%s)0*([0-9]{1,4}[A-Z]?)" % _AIRLINE_CODE, s)
    if not m:
        return {"kind": "invalid"}
    code, number = m.group(1), m.group(2)
    letters = (table or {}).get(code) or []
    if not letters:
        return {"kind": "unknown_airline", "iata": code, "number": number}
    return {"kind": "airline", "iata": code, "number": number, "callsigns": [x + number for x in letters]}


def display_number(text):
    """A typed number as it is shown: a space after the letters or the code."""
    s = _typed(text)
    if re.match(r"[A-Z]{3}[0-9]", s):
        return s[:3] + " " + s[3:]
    if re.match(r"(%s)[0-9]" % _AIRLINE_CODE, s):
        return s[:2] + " " + s[2:]
    return s


def is_scheduled_airline(callsign, airlines):
    """A scheduled airline's flight: the only kind ever asked about on the
    network."""
    if not isinstance(callsign, str):
        return False
    s = normal_callsign(callsign)
    return bool(re.match(r"[A-Z]{3}[0-9]", s) and s[:3] in (airlines or ())
                and _CALLSIGN_NUMBER.fullmatch(s[3:]))


# ---- section 13: a flight's trail ---------------------------------------------------------------------------

def trail_add(points, heard):
    """A trail with one heard position added, if it is due. A point is
    [lat, lon, altFt or None, at]."""
    points = list(points)
    if points and heard["at"] - points[-1][3] < TRAIL_MIN_S:
        return points
    points.append([heard["lat"], heard["lon"], heard.get("altFt"), heard["at"]])
    if len(points) > TRAIL_MAX_POINTS:
        half = len(points) // 2
        points = points[:half][::2] + points[half:]
    return points


def trail_runs(points):
    """The trail cut where two kept points are more than TRAIL_GAP_S apart;
    between two runs it is drawn dashed."""
    runs = []
    for p in points:
        if runs and p[3] - runs[-1][-1][3] <= TRAIL_GAP_S:
            runs[-1].append(p)
        else:
            runs.append([p])
    return runs


def trail_encode(points):
    rows = [[round(p[0], 4), round(p[1], 4), None if p[2] is None else rnd(p[2]), int(p[3])] for p in points]
    return json.dumps({"v": 1, "points": rows}, separators=(",", ":"))


def trail_decode(text):
    try:
        doc = json.loads(text)
        rows = doc["points"] if isinstance(doc, dict) and doc.get("v") == 1 else []
    except (ValueError, KeyError, TypeError):
        return []
    return [list(r) for r in rows
            if isinstance(r, list) and len(r) == 4 and _pos(r[:2]) and _num(r[3]) is not None
            and (r[2] is None or _num(r[2]) is not None)]


# ---- section 16: turbulence ahead of a flight ---------------------------------------------------
#
# ios/StratoScan/Models/Turbulence.swift once more, its matching without its
# words: the radar's screen shows what the app shows. tests/test_radar_turbulence.py
# compiles the app's file and holds the two to the same answers, so these
# numbers are not in the rules' own fixture.

_TURB_STEP_NM = 10.0
_TURB_CRUISE_FT, _TURB_CLIMB_FPM, _TURB_CLIMBING_FPM, _TURB_CLIMB_MIN_GS_KT = 34000.0, 1800.0, 500.0, 200.0
_TURB_SETTLED_FT = 18000.0
_TURB_DESCENT_FT_PER_NM = 1000.0 / 3
_TURB_MARGIN_FT = 1000.0
_TURB_REPORT_NM, _TURB_REPORT_FT, _TURB_REPORT_LASTS_S = 40.0, 3000.0, 5400
_TURB_LEVELS = ("light", "moderate", "severe")
# More than the relay ever sends (its MAX_AREAS, MAX_POINTS and MAX_REPORTS).
_TURB_MOST_AREAS, _TURB_MOST_POINTS, _TURB_MOST_REPORTS = 300, 400, 300
# The 48 states and the water beside them, as the app has it.
_TURB_COVERED = [
    [49, -125], [49, -95], [48.3, -88], [47, -84], [45.5, -82.3], [42, -82.5], [43.6, -79], [45, -74.8], [45.2, -71.5],
    [47.6, -69.5], [47.5, -67.6], [44.5, -66.5], [41, -69], [35, -74], [30, -78.5], [25, -78.5], [24.3, -82], [28.5, -85],
    [28.5, -96], [25.7, -96.8], [25.7, -98], [27.3, -100], [29.3, -101.5], [28.8, -103.2], [29.5, -104.8],
    [31.3, -106.5], [31.2, -111], [32.4, -117.5], [34.3, -121], [40, -125]]


def _short_way(lon):
    d = math.fmod(lon, 360.0)
    return d - 360 if d > 180 else d + 360 if d < -180 else d


def _turb_ring(pts):
    """An area's corners as `_turb_inside` takes them: each the short way
    from the last, so that one across the 180th meridian stays in one piece."""
    x, ring = 0.0, [(0.0, pts[0][0])]
    for k in range(1, len(pts) + 1):
        a, b = pts[k - 1], pts[k % len(pts)]
        x += _short_way(b[1] - a[1])
        ring.append((x, b[0]))
    return {"lon": pts[0][1], "ring": ring, "south": min(p[1] for p in ring), "north": max(p[1] for p in ring),
            "west": min(p[0] for p in ring), "east": max(p[0] for p in ring)}


def _turb_inside(p, r):
    lat, x0 = p[0], _short_way(r["lon"] - p[1])
    if not r["south"] <= lat <= r["north"] or x0 + r["east"] < 0:
        return False                    # beside it: no edge to count
    odd = False
    xa, ya = r["ring"][0][0] + x0, r["ring"][0][1] - lat
    for x, y in r["ring"][1:]:
        xb, yb = x + x0, y - lat
        if (ya > 0) != (yb > 0) and 0 < xa + (xb - xa) * ya / (ya - yb):
            odd = not odd
        xa, ya = xb, yb
    return odd


_TURB_COVERED_RING = _turb_ring(_TURB_COVERED)


def turbulence_read(doc):
    """The relay's answer (relay/src/turbulence.js) made ready, or None when
    it is not a forecast. An area that is not a place on the earth is left
    out, and said to be missing."""
    def num(v):
        if type(v) not in (int, float) or not math.isfinite(v):
            raise ValueError("not a number")
        return v

    def reports(rows):
        out = []
        for r in rows[:_TURB_MOST_REPORTS]:
            at, lat, lon, alt = (num(r[k]) for k in ("at", "lat", "lon", "alt"))
            if abs(lat) <= 90 and abs(lon) <= 180 and r["sev"] in _TURB_LEVELS:
                out.append({"at": int(at), "lat": lat, "lon": lon, "alt": alt, "sev": r["sev"]})
        return out

    try:
        areas, missing = [], [str(m) for m in doc["missing"]]
        for a in doc["areas"][:_TURB_MOST_AREAS]:
            pts = [[num(x) for x in p] for p in a["pts"][:_TURB_MOST_POINTS + 1]]
            if 3 <= len(pts) <= _TURB_MOST_POINTS and all(len(p) == 2 and abs(p[0]) <= 90 and abs(p[1]) <= 180 for p in pts) \
                    and a["kind"] in ("turbulence", "storms") and a["sev"] in ("moderate", "severe"):
                areas.append({"kind": a["kind"], "sev": a["sev"], "base": num(a["base"]), "top": num(a["top"]),
                              "from": int(num(a["from"])), "to": int(num(a["to"])), "ring": _turb_ring(pts)})
        if len(areas) != len(doc["areas"]):
            missing.append("some")
        return {"at": int(num(doc["at"])), "until": int(num(doc["until"])), "areas": areas, "missing": missing,
                "reports": reports(doc["reports"]) + reports(doc.get("light") or [])}
    except (KeyError, TypeError, ValueError, AttributeError):
        return None


def turbulence_whole(forecast):
    """Every part but the pilots' reports, which are extra, was read."""
    return all(m == "reports" for m in forecast["missing"])


def _turb_heights(alt, vrate, gs, airliner, age, far, after, left):
    """(lowest, highest) it may be `after` seconds from now, `left` nm from
    its destination. `age` is how long ago `alt` was heard, `far` how far it
    was from its destination then."""
    down = max(0.0, left * _TURB_DESCENT_FT_PER_NM)
    rate = vrate or 0.0
    held = min(alt, down)
    if not (airliner or gs >= _TURB_CLIMB_MIN_GS_KT) or alt >= _TURB_CRUISE_FT or rate <= -_TURB_CLIMBING_FPM:
        return held, held
    up = min(_TURB_CRUISE_FT, alt + _TURB_CLIMB_FPM * (after + age) / 60, down)
    if rate >= _TURB_CLIMBING_FPM:
        return up, up
    # level, or no rate heard: on its way up unless it is high enough to be
    # cruising, or low because it is arriving
    if alt < _TURB_SETTLED_FT and far * _TURB_DESCENT_FT_PER_NM > alt + 10000:
        return min(held, up), max(held, up)
    return held, held


def turbulence_ahead(forecast, here, dest, alt, vrate, gs, airliner, heard_at, eta_s, now):
    """What of a forecast (turbulence_read) lies on one flight's way, the
    short one to its destination: {"stretches", "cover"}, or None when it is
    there. A stretch is {"kind", "level", "reported", "from", "to", "points"}."""
    if eta_s <= 0:
        return None
    whole = distance_nm(here, dest)
    if not whole > _TURB_STEP_NM:
        return None
    # only what can be on the way at all
    areas = [a for a in forecast["areas"] if a["to"] > now and a["from"] < now + eta_s]
    reports = [r for r in forecast["reports"] if now - r["at"] <= _TURB_REPORT_LASTS_S]
    can_read = turbulence_whole(forecast)
    age = max(0, now - heard_at)
    out, steps, known, d = [], 0, 0, 0.0
    while d < whole:
        p = toward(here, dest, d)
        t = eta_s * d / whole
        at = now + int(t)
        low, high = _turb_heights(alt, vrate, gs, airliner, age, whole, t, whole - d)
        steps += 1
        if can_read and at <= forecast["until"] and _turb_inside(p, _TURB_COVERED_RING):
            known += 1

        hit = [a for a in areas if a["from"] <= at < a["to"] and a["base"] - _TURB_MARGIN_FT <= high
               and low <= a["top"] + _TURB_MARGIN_FT and _turb_inside(p, a["ring"])]
        worst = next((a for a in hit if a["kind"] == "turbulence" and a["sev"] == "severe"), None) \
            or next((a for a in hit if a["kind"] == "storms"), None) or (hit[0] if hit else None)
        found = (worst["kind"], worst["sev"], False) if worst else None
        if found is None or found[1] != "severe":
            told = {r["sev"] for r in reports if at - r["at"] <= _TURB_REPORT_LASTS_S
                    and low - _TURB_REPORT_FT <= r["alt"] <= high + _TURB_REPORT_FT
                    and abs(r["lat"] - p[0]) < 1            # a degree is 60 nm: farther is not near
                    and distance_nm([r["lat"], r["lon"]], p) <= _TURB_REPORT_NM}
            if "severe" in told:
                found = ("turbulence", "severe", True)
            elif found is None and told:
                found = ("turbulence", "moderate" if "moderate" in told else "light", True)
        ahead = min(d + _TURB_STEP_NM, whole)
        if found:
            end = now + int(eta_s * ahead / whole)
            end_point = toward(here, dest, ahead)
            last = out[-1] if out else None
            if last and last["to"] >= at - 1 and (last["kind"], last["level"], last["reported"]) == found:
                last["to"] = end
                last["points"].append(end_point)
            else:
                out.append({"kind": found[0], "level": found[1], "reported": found[2], "from": at, "to": end,
                            "points": [p, end_point]})
        d = ahead
    cover = "unread" if not can_read else "whole" if known == steps else "none" if known == 0 else "part"
    return {"stretches": out, "cover": cover}
