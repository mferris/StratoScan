#!/usr/bin/env python3
"""
What an aircraft is: the one copy of the tables and rules that label it.

Shared by core-feed.py (the labeled feed every screen reads, roadmap 1.8)
and events.py (alerts), so a label can't differ between the radar, the
phone and an alert. Moved here from events.py, where they were copied from
index.html; tests/test_labels.py keeps them identical to the page's own
copies until the page reads the feed instead (roadmap 1.9).

  operator(hex, flight)  who is flying it: military / airline / other
                         company / private / unknown ("Identifying..."), with a label and a color
  TypeDb                 registration, type and privacy flags from tar1090's
                         aircraft database
  NotableDb              plane-alert-db's notable list (notable-db.py keeps it)
  HiddenDb               the radar's own list of hidden addresses, when it has one
  rare_reason            why an aircraft is notable, and which group it is in
  hidden_flags           whether its operator asked not to be tracked (LADD, PIA):
                         such an aircraft is drawn and counted, and nothing more
"""
import array
import bisect
import collections
import glob
import gzip
import json
import math
import os
import re
import time

HERE = os.path.dirname(os.path.abspath(__file__))
TAR1090_DB_GLOB = os.environ.get("STRATOSCAN_TAR1090_DB", "/usr/local/share/tar1090/html/db-*")
NOTABLE_JSON = os.environ.get("STRATOSCAN_NOTABLE_JSON", "/var/www/html/data/notable.json")
NOTABLE_PEOPLE_JSON = os.environ.get("STRATOSCAN_NOTABLE_PEOPLE_JSON", "/var/www/html/data/notable-people.json")
# The radar's own list of hidden addresses (HiddenDb). Outside the web root:
# nothing serves the file itself.
FLAGS_JSON = os.environ.get("STRATOSCAN_FLAGS_JSON", "/var/lib/stratoscan-flags/hidden.json")
AIRLINES_JSON = os.environ.get("STRATOSCAN_AIRLINES_JSON", os.path.join(HERE, "airlines.json"))

# ---- tables: tests/test_labels.py keeps them identical to index.html's ----

MILITARY_HEX_RANGES = [
    (0x33ff00, 0x33ffff, "Italian military"),
    (0x350000, 0x37ffff, "Spanish military"),
    (0x3aa000, 0x3affff, "French military"),
    (0x3b7000, 0x3bffff, "French military"),
    (0x3ea000, 0x3ebfff, "German military"),
    (0x3f4000, 0x3fbfff, "German military"),
    (0x400000, 0x40003f, "UK military"),
    (0x43c000, 0x43cfff, "UK military"),
    (0x480000, 0x480fff, "Dutch military"),
    (0x4b7000, 0x4b7fff, "Swiss military"),
    (0xadf7c8, 0xafffff, "US military"),
    (0xc20000, 0xc3ffff, "Canadian military"),
    (0xe40000, 0xe41fff, "Brazilian military"),
]

NOTABLE_TYPES = {
    "A388": "Airbus A380", "A124": "Antonov An-124", "A225": "Antonov An-225",
    "B741": "Boeing 747", "B742": "Boeing 747", "B743": "Boeing 747",
    "B744": "Boeing 747", "B748": "Boeing 747-8", "B74S": "Boeing 747SP",
    "C17": "C-17 Globemaster", "C5M": "C-5 Galaxy", "C5": "C-5 Galaxy",
    "B52": "B-52 Stratofortress", "B1": "B-1 Lancer", "B2": "B-2 Spirit",
    "K35R": "KC-135 Stratotanker", "KC46": "KC-46 Pegasus", "KC10": "KC-10 Extender",
    "E3TF": "E-3 Sentry (AWACS)", "E3CF": "E-3 Sentry (AWACS)", "P8": "P-8 Poseidon",
    "V22": "V-22 Osprey", "U2": "U-2 Dragon Lady", "R135": "RC-135",
    "VC25": "VC-25 (Air Force One)", "C32": "C-32 (Air Force Two)",
    "DC3": "Douglas DC-3", "C47": "Douglas C-47", "B17": "B-17 Flying Fortress",
    "P51": "P-51 Mustang", "B29": "B-29 Superfortress", "SPIT": "Supermarine Spitfire",
}

# plane-alert-db's category names are in-jokes, and a few pass judgment on
# people; an event only ever carries the neutral description.
NOTABLE_LABELS = {
    "Aerial Firefighter": "Firefighting aircraft", "Aerobatic Teams": "Aerobatic display team",
    "Army Air Corps": "UK Army Air Corps", "As Seen on TV": "Company aircraft",
    "Big Hello": "Heavy helicopter", "Bizjets": "Private jet", "CAP": "Civil Air Patrol",
    "Climate Crisis": "Large business jet", "Coastguard": "Coast guard or border patrol",
    "Da Comrade": "Russian- or Soviet-built aircraft", "Dictator Alert": "VIP aircraft",
    "Distinctive": "One-of-a-kind aircraft", "Dogs with Jobs": "Special-mission aircraft",
    "Don't you know who I am?": "Aircraft of a well-known person", "Flying Doctors": "Air ambulance",
    "Football": "Sports team aircraft", "GAF": "German Air Force", "Gas Bags": "Balloon or airship",
    "Governments": "Government aircraft", "Gunship": "Attack aircraft", "Head of State": "Head of state aircraft",
    "Hired Gun": "Military contractor", "Historic": "Historic aircraft",
    "Jesus he Knows me": "Religious organization aircraft", "Joe Cool": "Notable aircraft",
    "Jump Johnny Jump": "de Havilland Chipmunk", "Nuclear": "Nuclear emergency support",
    "Oligarch": "VIP private jet", "Other Air Forces": "Air force", "Other Navies": "Navy",
    "Oxcart": "Surveillance aircraft", "Perfectly Serviceable Aircraft": "Skydiving aircraft",
    "Police Forces": "Police aircraft", "Ptolemy would be proud": "Aerial survey aircraft",
    "Quango": "International organization (NATO, UN…)", "Radiohead": "Presidential or VIP transport",
    "RAF": "Royal Air Force", "Royal Aircraft": "Royal Family aircraft", "Royal Navy Fleet Air Arm": "Royal Navy",
    "Special Forces": "Special operations aircraft", "Toy Soldiers": "Army aircraft", "UAV": "Drone (UAV)",
    "UK National Police Air Service": "Police aircraft (UK NPAS)", "Ukraine": "Ukrainian aircraft",
    "United States Marine Corps": "US Marine Corps", "United States Navy": "US Navy", "USAF": "US Air Force",
    "Vanity Plate": "Distinctive registration", "Watch Me Fly": "Flight school aircraft",
    "You came here in that thing?": "Microlight or very small aircraft", "Zoomies": "Fast jet",
}

# The notable groups (#155): which group each category, type and military
# block belongs to, and the categories about private people, which are never
# a group and never alert. Copied from shared/notable-groups.json; the page
# and the app hold the same table.
# >>> notable-groups (generated by scripts/notable-groups.py from shared/notable-groups.json; do not edit)
NOTABLE_GROUPS = {
    "v": 1,
    "hiddenMask": 12,
    "groups": [
        {"id": "display_teams", "label": "Display teams", "nm": 100, "on": True},
        {"id": "government", "label": "Government and state transport", "nm": 30, "on": False, "antennaOnly": True, "silent": True, "comingUp": False},
        {"id": "military_heavy", "label": "Military heavies and bombers", "nm": 30, "on": True},
        {"id": "fast_jets", "label": "Fast jets", "nm": 30, "on": True},
        {"id": "historic", "label": "Historic and warbirds", "nm": 30, "on": True},
        {"id": "giants", "label": "Giants and one-offs", "nm": 100, "on": True},
        {"id": "airships", "label": "Airships and balloons", "nm": 30, "on": True},
        {"id": "emergency", "label": "Emergency services", "nm": 30, "on": True},
        {"id": "research", "label": "Space and research", "nm": 30, "on": True},
        {"id": "first_seen", "label": "Never seen here before", "nm": 30, "on": True},
    ],
    "categories": {
        "Aerobatic Teams": "display_teams",
        "Governments": "government",
        "Head of State": "government",
        "Quango": "government",
        "Radiohead": "government",
        "Royal Aircraft": "government",
        "Army Air Corps": "military_heavy",
        "GAF": "military_heavy",
        "Gunship": "military_heavy",
        "Hired Gun": "military_heavy",
        "Other Air Forces": "military_heavy",
        "Other Navies": "military_heavy",
        "Oxcart": "military_heavy",
        "RAF": "military_heavy",
        "Royal Navy Fleet Air Arm": "military_heavy",
        "Special Forces": "military_heavy",
        "Toy Soldiers": "military_heavy",
        "UAV": "military_heavy",
        "Ukraine": "military_heavy",
        "United States Marine Corps": "military_heavy",
        "United States Navy": "military_heavy",
        "USAF": "military_heavy",
        "Zoomies": "fast_jets",
        "Historic": "historic",
        "Jump Johnny Jump": "historic",
        "Big Hello": "giants",
        "Da Comrade": "giants",
        "Distinctive": "giants",
        "Joe Cool": "giants",
        "Gas Bags": "airships",
        "Aerial Firefighter": "emergency",
        "CAP": "emergency",
        "Coastguard": "emergency",
        "Flying Doctors": "emergency",
        "Nuclear": "emergency",
        "Police Forces": "emergency",
        "UK National Police Air Service": "emergency",
        "Dogs with Jobs": "research",
        "Ptolemy would be proud": "research",
    },
    "ungrouped": [
        "Perfectly Serviceable Aircraft",
        "Watch Me Fly",
        "You came here in that thing?",
    ],
    "private": [
        "As Seen on TV",
        "Bizjets",
        "Climate Crisis",
        "Dictator Alert",
        "Don't you know who I am?",
        "Football",
        "Jesus he Knows me",
        "Oligarch",
        "Vanity Plate",
    ],
    "types": {
        "A388": "giants",
        "A124": "giants",
        "A225": "giants",
        "B741": "giants",
        "B742": "giants",
        "B743": "giants",
        "B744": "giants",
        "B748": "giants",
        "B74S": "giants",
        "C17": "military_heavy",
        "C5M": "military_heavy",
        "C5": "military_heavy",
        "B52": "military_heavy",
        "B1": "military_heavy",
        "B2": "military_heavy",
        "K35R": "military_heavy",
        "KC46": "military_heavy",
        "KC10": "military_heavy",
        "E3TF": "military_heavy",
        "E3CF": "military_heavy",
        "P8": "military_heavy",
        "V22": "military_heavy",
        "U2": "military_heavy",
        "R135": "military_heavy",
        "VC25": "government",
        "C32": "government",
        "DC3": "historic",
        "C47": "historic",
        "B17": "historic",
        "P51": "historic",
        "B29": "historic",
        "SPIT": "historic",
    },
    "typeOverrides": {
        "VC25": "government",
        "C32": "government",
    },
    "military": "military_heavy",
    "first": "first_seen",
}
# <<< notable-groups

_GROUPS = {g["id"]: g for g in NOTABLE_GROUPS["groups"]}
_PRIVATE = frozenset(NOTABLE_GROUPS["private"])
FIRST_LABEL = "Never seen here before"

# ---- hidden aircraft (#151, #152) ---------------------------------------------
# An operator can ask the FAA to limit its aircraft's tracking data (LADD), or
# fly under a privacy address (PIA). Such an aircraft is hidden: it has no
# notable reason, and is never alerted on, watched or followed. It is still
# drawn and still counted.
#
# What says so, any of:
#   - "dbFlags" on the aircraft's own record (the relay's, for an aircraft
#     the network reports; readsb's, if it was given a database);
#   - element 2 of its row [reg, type, flags, desc] in the tar1090 database
#     this radar was installed with (TypeDb). It is as old as the install;
#   - the radar's own list of hidden addresses (HiddenDb), when it has one.
# The flags are ADS-B Exchange's, through tar1090-db; no license is stated for
# them (THIRD_PARTY_NOTICES.md).
FLAG_MILITARY, FLAG_INTERESTING, FLAG_PIA, FLAG_LADD = 1, 2, 4, 8
HIDDEN_MASK = NOTABLE_GROUPS["hiddenMask"]      # 12: PIA and LADD
# Values that should have been a flag string and could not be read. A count,
# so a database that changes shape shows up in a test or a status line.
flag_parse_errors = 0


def parse_flags(s):
    """The number a database flag string stands for: one to four characters,
    each 0 or 1, read by position (1 military, 2 interesting, 4 PIA, 8 LADD);
    a short string counts as padded with 0, so "10" is 1 and "001" is 4.
    Anything else is 0, and is counted in flag_parse_errors unless it is None
    (the row has no flags)."""
    global flag_parse_errors
    if s is None:
        return 0
    if not isinstance(s, str) or not 1 <= len(s) <= 4 or s.strip("01"):
        flag_parse_errors += 1
        return 0
    return sum(1 << i for i, c in enumerate(s) if c == "1")


def entry_flags(entry):
    """parse_flags for one database entry. Only an aircraft's row has flags:
    a list of three or four elements. Any other list (a shard also holds a
    list of other shards' names) or no entry is 0; an entry of another kind
    is 0 and counted."""
    global flag_parse_errors
    if entry is None:
        return 0
    if not isinstance(entry, list):
        flag_parse_errors += 1
        return 0
    return parse_flags(entry[2]) if 3 <= len(entry) <= 4 else 0


def _flag_number(v):
    """A flags number as a record carries it; anything else is 0."""
    if isinstance(v, bool):
        return 0
    if isinstance(v, float):
        if not math.isfinite(v) or v != int(v):
            return 0
        v = int(v)
    return v if isinstance(v, int) and v > 0 else 0


def is_private_category(category):
    """Whether a listing's category is one about private people."""
    return category in _PRIVATE


def is_hidden(flags):
    return bool(_flag_number(flags) & HIDDEN_MASK)


def hidden_flags(hex_, db_flags=None, info=None, hidden=None):
    """An aircraft's hidden flags from everything that knows them: 0, 4 (PIA),
    8 (LADD) or 12. `db_flags` is the number on its own record, `info` its
    TypeDb.lookup, `hidden` a HiddenDb. The one place they are joined, for
    the core feed and the alerts alike."""
    flags = _flag_number(db_flags) | _flag_number((info or {}).get("flags"))
    if hidden is not None:
        flags |= hidden.get(hex_)
    return flags & HIDDEN_MASK


def flag_source(types=None, hidden=None):
    """Where this radar can learn who is hidden: "installed" (the tar1090
    database it was installed with), "weekly" (its own list of hidden
    addresses), "both" or "none". With "none" it cannot tell, and notable
    alerts are held rather than risk one about a hidden aircraft."""
    installed = bool(types is not None and getattr(types, "dir", None))
    weekly = bool(hidden is not None and hidden.loaded)
    if installed and weekly:
        return "both"
    return "installed" if installed else ("weekly" if weekly else "none")


# ---- what an aircraft is --------------------------------------------------------

def rare_reason(hex_, type_code, notable, people=None, db_flags=0, first=False):
    """{"kind", "label", "operator", "group", "private"} for the strongest
    reason an aircraft is notable, or None. One copy for the phone alerts and
    the core feed (#77), in the same two steps as the page's rarityOf().

    The reason, the first that applies:
      hidden (db_flags, see hidden_flags)   none at all
      listed in plane-alert-db              "notable"
      a military address block              "military"
      a rare type                           "type"
      never seen here (first=True)          "first"; only the core feed, which
                                            has the sighting counts, passes it

    The group and the private mark, worked out apart from the reason so the
    order above cannot hide a group (#155):
      listed in a private category          private, no group; nothing overrides
      a type in the table's typeOverrides   that group, whatever the reason: a
                                            VC-25 in a military block, listed
                                            or not, is "government"
      otherwise by the reason               the category's group (None when it
                                            is ungrouped or new upstream), the
                                            military group, the type's group,
                                            the first-sighting group
    An aircraft whose type the database does not know cannot be caught by its
    type; it falls to its listing or its address block.

    Whether the reason alerts is not in the result: ask reason_alerts().

    The feed is public and never passes `people`, so a well-known person's
    name only ever reaches the owner's own screens."""
    if is_hidden(db_flags):
        return None
    e = notable.get(hex_)
    category = None
    if e:
        category = e[0]
        operator = (e[2] or None) if len(e) > 2 else None
        if not operator and people is not None:
            operator = people.get(hex_)
        reason = {"kind": "notable", "label": NOTABLE_LABELS.get(category, "Notable aircraft"), "operator": operator}
    else:
        mil = military_operator(hex_)
        if mil:
            reason = {"kind": "military", "label": mil, "operator": None}
        elif type_code and type_code in NOTABLE_TYPES:
            reason = {"kind": "type", "label": NOTABLE_TYPES[type_code], "operator": None}
        elif first:
            reason = {"kind": "first", "label": FIRST_LABEL, "operator": None}
        else:
            return None
    private = category is not None and category in _PRIVATE
    if private:
        group = None
    elif type_code and type_code in NOTABLE_GROUPS["typeOverrides"]:
        group = NOTABLE_GROUPS["typeOverrides"][type_code]
    elif reason["kind"] == "notable":
        group = NOTABLE_GROUPS["categories"].get(category)
    elif reason["kind"] == "military":
        group = NOTABLE_GROUPS["military"]
    elif reason["kind"] == "type":
        group = NOTABLE_GROUPS["types"].get(type_code)
    else:
        group = NOTABLE_GROUPS["first"]
    reason["group"] = group
    reason["private"] = private
    return reason


def reason_alerts(reason):
    """Whether a rare_reason is one to alert on: not private, and in no group
    or in a group that is on. Government and state transport is off, so it and
    the private categories never alert. The radar's own screen has its own
    switch and distance for each group (settings, Alerts); this is the
    default they start from."""
    if not reason or reason.get("private"):
        return False
    group = reason.get("group")
    return group is None or bool(_GROUPS.get(group, {}).get("on", False))


def military_operator(hex_):
    try:
        v = int(hex_, 16)
    except (TypeError, ValueError):
        return None
    for lo, hi, who in MILITARY_HEX_RANGES:
        if lo <= v <= hi:
            return who
    return None


def humanize_type(s):
    return " ".join(w[0] + w[1:].lower() if w.isalpha() and w.isupper() else w for w in s.split(" "))


class TypeDb:
    """Registration and type from tar1090's on-disk aircraft database.

    The same prefix-trie of gzipped JSON shards the kiosk reads over HTTP
    (index.html lookupType). Missing or unreadable: every lookup is empty and
    events just carry less detail; `dir` is then None, and nothing here can
    say who is hidden (flag_source).
    """
    SHARD_CACHE = 8
    HEX_CACHE = 5000

    def __init__(self, pattern=TAR1090_DB_GLOB):
        dirs = sorted(glob.glob(pattern), key=lambda d: os.path.getmtime(d))
        self.dir = dirs[-1] if dirs else None
        self.shards = collections.OrderedDict()
        self.hexes = collections.OrderedDict()
        self.types = {}
        if self.dir:
            raw = self._load("icao_aircraft_types2") or {}
            for code, e in raw.items():
                if isinstance(e, list) and e:
                    self.types[code.upper()] = (e[0], e[1] if len(e) > 1 else None)

    def _load(self, name):
        try:
            with open(os.path.join(self.dir, name + ".js"), "rb") as f:
                raw = f.read()
            return json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
        except (OSError, ValueError, EOFError):
            return None

    def _shard(self, key):
        if key in self.shards:
            self.shards.move_to_end(key)
            return self.shards[key]
        data = self._load(key)
        self.shards[key] = data
        if len(self.shards) > self.SHARD_CACHE:
            self.shards.popitem(last=False)
        return data

    def lookup(self, hex_, remember=True):
        """{"reg", "type", "type_code", "desc", "flags"}; values None when
        unknown, and flags (parse_flags of the row's own) 0. With `remember`
        false the answer is not kept: for a question about addresses that are
        not in the sky, which must not push the ones that are out of the
        cache the live feed is built from."""
        hex_ = (hex_ or "").upper()
        if hex_ in self.hexes:
            return self.hexes[hex_]
        entry = None
        level = 1
        while self.dir and hex_ and level <= len(hex_):
            bkey = hex_[:level]
            data = self._shard(bkey)
            if not isinstance(data, dict):
                break
            dkey = hex_[level:]
            if dkey in data:
                entry = data[dkey]
                break
            if dkey and bkey + dkey[0] in (data.get("children") or []):
                level += 1
                continue
            break
        out = {"reg": None, "type": None, "type_code": None, "desc": None, "flags": entry_flags(entry)}
        if isinstance(entry, list):
            reg = entry[0] if len(entry) > 0 else None
            code = (entry[1] or "").upper() if len(entry) > 1 and entry[1] else None
            long_ = entry[3] if len(entry) > 3 else None
            meta = self.types.get(code) if code else None
            out = {"reg": reg or None, "type_code": code,
                   "type": humanize_type(long_) if long_ else (humanize_type(meta[0]) if meta and meta[0] else None),
                   "desc": meta[1] if meta else None,
                   "flags": out["flags"]}
        if not remember:
            return out
        self.hexes[hex_] = out
        if len(self.hexes) > self.HEX_CACHE:
            self.hexes.popitem(last=False)
        return out


class NotableDb:
    """hex -> [category, kind, operator, type], reloaded when notable-db.py refreshes it."""

    def __init__(self, path=NOTABLE_JSON):
        self.path, self.mtime, self.ac = path, None, {}

    @property
    def loaded(self):
        """Whether the list is there to ask: with none, nobody is known not to be on it."""
        self.get(None)
        return bool(self.ac) and os.path.exists(self.path)

    def get(self, hex_):
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            return None
        if m != self.mtime:
            try:
                with open(self.path) as f:
                    self.ac = json.load(f).get("ac") or {}
            except (OSError, ValueError):
                self.ac = {}
            self.mtime = m
        return self.ac.get(hex_)


class HiddenDb:
    """The radar's own list of hidden addresses, read again when the file changes.

    {"v": 1, "source", "built", "rows", "ladd": "a0f001a0f002...", "pia": "..."}:
    each list is lower-case six-digit addresses, sorted, with nothing between
    them. Kept as two sorted arrays of numbers (about 4 bytes an address) and
    searched by bisection.

    No file is normal: `loaded` is then False and every answer is 0. A file
    that turns unreadable keeps the last good list, since forgetting who is
    hidden is the worse mistake. The file is looked at no more than once
    every CHECK_S, however often it is asked."""

    CHECK_S = 5.0

    def __init__(self, path=FLAGS_JSON):
        self.path, self.mtime = path, None
        self.ladd, self.pia = array.array("I"), array.array("I")
        self._loaded = False
        self._checked = None

    @staticmethod
    def _addresses(s):
        if not isinstance(s, str) or len(s) % 6:
            raise ValueError("not a list of addresses")
        raw = bytes.fromhex(s)
        return array.array("I", sorted(int.from_bytes(raw[i:i + 3], "big") for i in range(0, len(raw), 3)))

    def _refresh(self):
        now = time.monotonic()
        if self._checked is not None and now - self._checked < self.CHECK_S:
            return
        self._checked = now
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            self.mtime, self._loaded = None, False
            self.ladd, self.pia = array.array("I"), array.array("I")
            return
        if m == self.mtime:
            return
        self.mtime = m
        try:
            with open(self.path) as f:
                doc = json.load(f)
            ladd, pia = self._addresses(doc["ladd"]), self._addresses(doc["pia"])
        except (OSError, ValueError, KeyError, TypeError):
            return                       # the last good list stands
        self.ladd, self.pia, self._loaded = ladd, pia, True

    @property
    def loaded(self):
        self._refresh()
        return self._loaded

    @staticmethod
    def _has(addresses, v):
        i = bisect.bisect_left(addresses, v)
        return i < len(addresses) and addresses[i] == v

    def get(self, hex_):
        """8 (LADD), 4 (PIA), 12 (both) or 0 for one address."""
        self._refresh()
        try:
            v = int(hex_, 16)
        except (TypeError, ValueError):
            return 0
        return (FLAG_LADD if self._has(self.ladd, v) else 0) | (FLAG_PIA if self._has(self.pia, v) else 0)


class NotablePeople:
    """hex -> the well-known person's name (notable-db.py's PEOPLE_OUT).

    Kept apart from NotableDb on purpose: the core feed uses NotableDb and is
    public, so names must never reach it. A name is for an aircraft's details
    on the owner's own screens (rare_reason's `people`); no alert carries one,
    since the categories that have names never alert (#155)."""

    def __init__(self, path=NOTABLE_PEOPLE_JSON):
        self.path, self.mtime, self.names = path, None, {}

    def get(self, hex_):
        try:
            m = os.path.getmtime(self.path)
        except OSError:
            return None
        if m != self.mtime:
            try:
                with open(self.path) as f:
                    self.names = json.load(f).get("names") or {}
            except (OSError, ValueError):
                self.names = {}
            self.mtime = m
        return self.names.get(hex_)


# ---- who is flying it ------------------------------------------------------------
# The same rules, in the same order, as the page's airlineFor() (index.html):
#   1. an address in a military block is military, whatever the callsign says
#      -- the block can't be changed by typing a different callsign;
#   2. a callsign that is three letters then a digit, for a known airline, is
#      that airline;
#   3. three letters then a digit, but no airline we know, is another
#      company's flight: a charter, a small airline, an air ambulance;
#   4. any other real callsign is a private aircraft;
#   5. no real callsign yet: unknown, shown as "Identifying...".
# A "real" callsign has at least one letter: transponders configured with a
# placeholder send "00000000", which is not an identity.

PRIVATE_LABEL, PRIVATE_COLOR = "Private Aircraft", "#44494e"
OTHER_LABEL = "Other operator"
ACQUIRING_LABEL, ACQUIRING_COLOR = "Identifying\u2026", "#33393e"
MILITARY_COLOR = "#4b5a3c"
_AIRLINE_CS = re.compile(r"^([A-Z]{3})\d")


def _load_airlines(path=AIRLINES_JSON):
    try:
        with open(path) as f:
            return json.load(f).get("airlines") or {}
    except (OSError, ValueError):
        return {}


AIRLINES = _load_airlines()


def real_callsign(flight):
    cs = (flight or "").strip()
    return cs if re.search(r"[A-Za-z]", cs) else None


def operator(hex_, flight):
    """{"kind": military|airline|other|private|unknown, "label", "icao", "color"}."""
    mil = military_operator(hex_)
    if mil:
        return {"kind": "military", "label": mil, "icao": None, "color": MILITARY_COLOR}
    cs = real_callsign(flight)
    if not cs:
        return {"kind": "unknown", "label": ACQUIRING_LABEL, "icao": None, "color": ACQUIRING_COLOR}
    m = _AIRLINE_CS.match(cs)
    airline = AIRLINES.get(m.group(1)) if m else None
    if airline:
        return {"kind": "airline", "label": airline["name"], "icao": m.group(1), "color": airline["color"]}
    if m:
        return {"kind": "other", "label": OTHER_LABEL, "icao": None, "color": PRIVATE_COLOR}
    return {"kind": "private", "label": PRIVATE_LABEL, "icao": None, "color": PRIVATE_COLOR}
