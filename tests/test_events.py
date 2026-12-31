#!/usr/bin/env python3
"""
Checks for deploy/events.py (unit events for paired phones).

What matters:
- the rules match the kiosk's own alerts exactly;
- an aircraft whose operator asked not to be tracked (LADD, PIA) raises no
  event of any kind, and private and government aircraft no notable one;
- an event never carries a position;
- each pass is reported once, not once per poll;
- a flood is capped, but an emergency never is;
- a relay that is down loses nothing but stale events, and a relay that
  refuses a batch cannot block the ones behind it.

Run: python3 tests/test_events.py
"""
import contextlib
import gzip
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
failures, checks = [], 0


def check(label, cond):
    global checks
    checks += 1
    if not cond:
        failures.append(label)


tmp = tempfile.mkdtemp()
db = os.path.join(tmp, "db-test")
os.makedirs(db)


def gz(name, obj):
    with open(os.path.join(db, name + ".js"), "wb") as f:
        f.write(gzip.compress(json.dumps(obj).encode()))


gz("icao_aircraft_types2", {"B407": ["BELL 407", "H1T", "L"],
                            "B744": ["BOEING 747-400", "L4J", "H"],
                            "C172": ["CESSNA 172 Skyhawk", "L1P", "L"]})
# Element 2 of a row is its flags, read by position: "10" military, "0010" a
# privacy address (PIA), "0001" the FAA's limited-data list (LADD).
gz("A", {"BC123": ["N407XX", "B407", "00", None], "children": ["A9"],
         "E0001": ["00-0001", "C17", "0001", None],          # a military block, LADD
         "E0002": [None, None, "0010", None],                # a military block, PIA, nothing else known
         "E0012": ["00-0012", "VC25", "10", None]})          # a VC-25 in the US military block
gz("A9", {"0001": ["N744CK", "B744", "00", "BOEING 747-400"],
          "0002": ["N172AB", "C172", "00", None],
          "00A1": ["N12345", "B744", "0001", "BOEING 747-400"],   # a rare type, LADD
          "00A2": [None, "B407", "0010", None],               # a helicopter, PIA
          "00A3": ["N12345", "C172", "0001", None]})              # an ordinary aircraft, LADD
notable_path = os.path.join(tmp, "notable.json")
with open(notable_path, "w") as f:
    json.dump({"v": 1, "ac": {"c0ffee": ["Dictator Alert", "Civ", "", "Gulfstream G650"],
                              "b0b0b0": ["Da Comrade", "Civ", "", "Antonov An-2"],
                              "a22222": ["Governments", "Gov", "Example Government", "Gulfstream G550"],
                              "a33333": ["Don't you know who I am?", "Civ", "", "Bell 407"],
                              "a900a1": ["Distinctive", "Civ", "", "Boeing 747-400"],
                              "a11111": ["Police Forces", "Gov", "State Police", "Bell 407"]}}, f)

os.environ["STRATOSCAN_RELAY_STATE"] = os.path.join(tmp, "relay")
os.environ["STRATOSCAN_RELAY_URL"] = "https://relay.example"
os.environ["STRATOSCAN_TAR1090_DB"] = os.path.join(tmp, "db-*")
os.environ["STRATOSCAN_NOTABLE_JSON"] = notable_path
os.environ["STRATOSCAN_FLAGS_JSON"] = os.path.join(tmp, "no-hidden.json")
os.environ["STRATOSCAN_EVENTS_RUN"] = os.path.join(tmp, "run")
spec = importlib.util.spec_from_file_location("events", os.path.join(HERE, "..", "deploy", "events.py"))
ev = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ev)


class _AtHome(ev.Detector):
    """A detector whose readsb has said where the antenna is (RDU airport), so the test
    phones, all within 100 nm of it, count as within reach (2026-12-20)."""
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.home = (35.8776, -78.7875)


ev.Detector = _AtHome

# ---- the same rules as the kiosk --------------------------------------------------
page = open(os.path.join(HERE, "..", "index.html"), encoding="utf-8").read()

block = re.search(r"const MILITARY_HEX_RANGES = \[(.*?)\];", page, re.S).group(1)
page_mil = [(int(a, 16), int(b, 16), c)
            for a, b, c in re.findall(r"\[(0x[0-9a-f]+),\s*(0x[0-9a-f]+),\s*'([^']+)'\]", block)]
check("military ranges match index.html", page_mil == ev.MILITARY_HEX_RANGES and len(page_mil) > 10)

block = re.search(r"const NOTABLE_TYPES = new Map\(\[(.*?)\]\);", page, re.S).group(1)
page_types = dict(re.findall(r"\['([^']+)',\s*'([^']+)'\]", block))
check("notable types match index.html", page_types == ev.NOTABLE_TYPES and len(page_types) > 20)

block = re.search(r"const NOTABLE_LABELS = \{(.*?)\n\};", page, re.S).group(1)
page_labels = {}
for m in re.finditer(r"""(?:'(?P<k1>[^']*)'|"(?P<k2>[^"]*)")\s*:\s*'(?P<v>[^']*)'""", block):
    page_labels[m.group("k1") if m.group("k1") is not None else m.group("k2")] = m.group("v")
check("notable labels match index.html", page_labels == ev.NOTABLE_LABELS and len(page_labels) > 40)
check("the low radius is the kiosk's nearby radius",
      f"const ALERT_RADIUS_NM = {ev.LOW_RADIUS_NM};" in page)

# ---- type database ----------------------------------------------------------------
t = ev.TypeDb()
info = t.lookup("abc123")
check("a direct shard entry is found", info["reg"] == "N407XX" and info["type_code"] == "B407")
check("its type falls back to the type table", info["type"] == "Bell 407" and info["desc"] == "H1T")
info = t.lookup("a90001")
check("a child shard is descended into", info["reg"] == "N744CK" and info["type"] == "Boeing 747-400")
check("an unknown hex is empty, not an error", t.lookup("ffffff")["type"] is None)
check("a missing database is empty, not an error",
      ev.TypeDb(os.path.join(tmp, "nothing-*")).lookup("abc123")["type"] is None)


def ac(hex_, dist=None, alt=3000, **k):
    a = {"hex": hex_, "seen": 0.5, "alt_baro": alt, "lat": 35.1, "lon": -78.9, "flight": "TEST1   "}
    if dist is not None:
        a["r_dst"], a["r_dir"] = dist, 50.0
    a.update(k)
    return a


def scan(det, *aircraft, now=1_000_000):
    return det.scan({"aircraft": list(aircraft)}, now=now)


def kinds(evs):
    return sorted(e["kind"] for e in evs)


# ---- emergencies ------------------------------------------------------------------
d = ev.Detector()
out = scan(d, ac("aaaaa1", dist=200, alt=30000, squawk="7700"))
check("7700 is an emergency at any range", kinds(out) == ["emergency"])
check("it says what kind", out[0]["label"] == "emergency" and out[0]["squawk"] == "7700")
check("not again on the next poll", scan(d, ac("aaaaa1", dist=199, alt=30000, squawk="7700"), now=1_000_005) == [])
check("again once the cooldown has passed",
      kinds(scan(d, ac("aaaaa1", dist=150, alt=30000, squawk="7700"), now=1_000_000 + 31 * 60)) == ["emergency"])
out = scan(d, ac("aaaaa2", emergency="lifeguard"))
check("readsb's emergency state counts, even with no position", kinds(out) == ["emergency"]
      and out[0]["label"] == "medical")
check("7600 is a radio failure", scan(d, ac("aaaaa3", dist=50, squawk="7600"))[0]["label"] == "radio failure")

# ---- low overhead -----------------------------------------------------------------
d = ev.Detector()
check("low and close is an event", kinds(scan(d, ac("a90002", dist=1.0, alt=2000))) == ["low_overhead"])
check("close but high is not", scan(d, ac("aaaab1", dist=1.0, alt=9000)) == [])
check("low but not close is not", scan(d, ac("aaaab2", dist=3.0, alt=2000)) == [])
check("on the ground is not", scan(d, ac("aaaab3", dist=0.5, alt="ground")) == [])
check("a stale aircraft is ignored", scan(d, ac("aaaab4", dist=1.0, alt=2000, seen=60)) == [])
check("TIS-B (no real address) is ignored", scan(d, ac("~aaaab5", dist=1.0, alt=2000)) == [])

# ---- helicopters ------------------------------------------------------------------
d = ev.Detector()
out = scan(d, ac("abc123", dist=1.0, alt=1000))
check("a helicopter close by is a helicopter event, and not also a low one", kinds(out) == ["helicopter"])
check("it carries the type from the database", out[0]["type"] == "Bell 407" and out[0]["reg"] == "N407XX")
check("still only a helicopter while its own cooldown runs",
      scan(d, ac("abc123", dist=0.8, alt=900), now=1_000_010) == [])
check("category A7 is a helicopter with no database entry",
      kinds(scan(d, ac("aaaac1", dist=2.5, alt=1500, category="A7"))) == ["helicopter"])
check("a helicopter far away is not", scan(d, ac("aaaac2", dist=10, alt=1500, category="A7")) == [])

# ---- notable ----------------------------------------------------------------------
d = ev.Detector()
out = scan(d, ac("b0b0b0", dist=20, alt=40000))
check("a listed aircraft is notable", kinds(out) == ["notable"])
check("with the neutral label, never plane-alert-db's own",
      out and out[0]["label"] == "Russian- or Soviet-built aircraft" and "Comrade" not in json.dumps(out))
check("no operator unless notable-db kept one", out and "operator" not in out[0])
out = scan(d, ac("a11111", dist=20, alt=2000))
check("a kept operator is included", out and out[0].get("operator") == "State Police")
out = scan(d, ac("ae1234", dist=25, alt=20000))
check("a military address is notable", out and out[0]["label"] == "US military")
out = scan(d, ac("a90001", dist=12, alt=35000))
check("a notable type is notable", out and out[0]["label"] == "Boeing 747")
check("nothing notable beyond the radius", scan(d, ac("ae2222", dist=40, alt=20000)) == [])
check("an ordinary aircraft is nothing", scan(d, ac("a90002", dist=12, alt=8000)) == [])
check("a notable aircraft is reported once per pass", scan(d, ac("b0b0b0", dist=10, alt=40000), now=1_000_100) == [])

# ---- private people and government: no notable alert (#155) ------------------------
# A category about private people is never a group and never alerts; the
# government group is off. Neither is hidden: a helicopter or a low pass is
# still reported, as for any aircraft.
d = ev.Detector()
check("an aircraft in a private category raises no notable event", scan(d, ac("c0ffee", dist=20, alt=40000)) == [])
check("nor one in a government category", scan(d, ac("a22222", dist=20, alt=40000)) == [])
check("nor a VC-25 in a military block, which is government whatever its address",
      scan(d, ac("ae0012", dist=20, alt=40000)) == [] and ev.TypeDb().lookup("ae0012")["type_code"] == "VC25")
check("while another aircraft in that block still does",
      kinds(scan(d, ac("ae1234", dist=20, alt=40000))) == ["notable"])
check("a private aircraft low and close is still a low pass", kinds(scan(d, ac("c0ffee", dist=1.0, alt=2000))) == ["low_overhead"])
check("a government aircraft low and close is still a low pass", kinds(scan(d, ac("a22222", dist=1.0, alt=2000))) == ["low_overhead"])
check("so is the VC-25", kinds(scan(d, ac("ae0012", dist=1.0, alt=2000))) == ["low_overhead"])
out = scan(d, ac("a33333", dist=2.0, alt=1500, category="A7"))
check("a well-known person's helicopter is a helicopter event, and names nobody",
      kinds(out) == ["helicopter"] and "label" not in out[0] and "operator" not in out[0])
d = ev.Detector()
appr = [e for e in scan(d, ac("a22222", dist=8.0, alt=3000, r_dir=0, track=180, gs=180)) if e["kind"] == "approach"]
check("a government aircraft heading our way low is an approach for being low, not for whose it is",
      len(appr) == 1 and appr[0]["label"] == "Low overhead")
check("and one passing high is no approach at all",
      [e for e in scan(d, ac("c0ffee", dist=8.0, alt=30000, r_dir=0, track=180, gs=180))] == [])

# An approach is worked out farther off than the notable radius, and for a
# phone farther off than any other rule: the reason there is decided with the
# type too. A VC-25 in a military block, 15 nm from a phone (at RDU airport)
# and heading for it, is not "US military" for being too far to have been
# looked up; nor is one coming at the radar fast from beyond 30 nm.
RDU = (35.8776, -78.7875)


def toward_phone(hex_):
    d = ev.Detector()
    d.set_points({"phone-1": (RDU[0], RDU[1], 1_000_000)}, 1_000_000)
    return scan(d, ac(hex_, dist=60, alt=20000, lat=RDU[0] - 15 / 60, lon=RDU[1], track=0, gs=400))


out = toward_phone("ae1234")
check("a military aircraft 15 nm from a phone and heading for it is that phone's approach, and notable near it",
      [(e["kind"], e["label"], e.get("phone")) for e in out]
      == [("approach", "US military", "phone-1"), ("notable", "US military", "phone-1")])
check("a VC-25 in the same block on the same path is nothing to that phone", toward_phone("ae0012") == [])
check("a military aircraft coming at the radar fast from beyond the notable radius is an approach",
      [(e["kind"], e["label"]) for e in scan(ev.Detector(), ac("ae1234", dist=31, alt=30000, r_dir=0, track=180, gs=650))]
      == [("approach", "US military")])
check("the VC-25 doing the same is not", scan(ev.Detector(), ac("ae0012", dist=31, alt=30000, r_dir=0, track=180, gs=650)) == [])


class OneList:
    def __init__(self, ac): self.ac = ac
    def get(self, h): return self.ac.get(h)


class Names:
    def get(self, h): return {"a33333": "A Famous Person"}.get(h)


listed = OneList({"a33333": ["Don't you know who I am?", "Civ", "", ""], "a22222": ["Governments", "Gov", "Example Government", ""],
                  "a11111": ["Police Forces", "Gov", "State Police", ""], "a44444": ["Watch Me Fly", "Civ", "", ""],
                  "a55555": ["Brand New Category", "Civ", "", ""]})
check("notable_reason: nothing for a private category, with or without the names",
      ev.notable_reason({"hex": "a33333"}, {}, listed) is None and ev.notable_reason({"hex": "a33333"}, {}, listed, Names()) is None)
check("nothing for government", ev.notable_reason({"hex": "a22222"}, {}, listed) is None)
check("nothing for a VC-25 or a C-32, in a military block or out of it",
      all(ev.notable_reason({"hex": h}, {"type_code": t}, listed) is None
          for h in ("ae0012", "a00014") for t in ("VC25", "C32")))
check("an emergency-services aircraft, with its operator",
      ev.notable_reason({"hex": "a11111"}, {}, listed) == ("Police aircraft", "State Police"))
check("an ungrouped category and one new upstream still alert, in no group",
      ev.notable_reason({"hex": "a44444"}, {}, listed) == ("Flight school aircraft", None)
      and ev.notable_reason({"hex": "a55555"}, {}, listed) == ("Notable aircraft", None))
check("nothing for a hidden aircraft, whatever it is",
      ev.notable_reason({"hex": "a11111"}, {}, listed, db_flags=8) is None
      and ev.notable_reason({"hex": "ae1234"}, {}, listed, db_flags=4) is None
      and ev.notable_reason({"hex": "ae1234"}, {}, listed, db_flags=3) == ("US military", None))
check("and nothing at all when the radar has no flag source",
      ev.notable_reason({"hex": "a11111"}, {}, listed, source="none") is None
      and ev.notable_reason({"hex": "a11111"}, {}, listed, source="installed") is not None)
check("the detector no longer reads the names: no alert can carry one",
      not hasattr(ev.Detector(), "people") and "NotablePeople" not in open(ev.__file__).read().split('"""', 2)[2])

# ---- hidden aircraft: no event of any kind (#152) ----------------------------------
# LADD ("0001") and PIA ("0010") in the installed database. The gate is one
# line at the top of the scan, so every rule is behind it.
PHONE = "phone-1"


def hidden_everything(d, hex_, what):
    d.set_points({PHONE: (35.1, -78.9, 1_000_000)}, 1_000_000)      # a phone right under the test aircraft
    check(f"{what}: no notable event", scan(d, ac(hex_, dist=20, alt=40000)) == [])
    check(f"{what}: no emergency, by squawk or by state",
          scan(d, ac(hex_, dist=200, alt=30000, squawk="7700")) == [] and scan(d, ac(hex_, emergency="lifeguard")) == [])
    check(f"{what}: no low pass", scan(d, ac(hex_, dist=1.0, alt=2000)) == [])
    check(f"{what}: no helicopter event", scan(d, ac(hex_, dist=1.0, alt=1000, category="A7")) == [])
    check(f"{what}: no approach", scan(d, ac(hex_, dist=8.0, alt=3000, r_dir=0, track=180, gs=180)) == [])
    check(f"{what}: nothing for a phone either, near it or heading for it",
          scan(d, ac(hex_, dist=18.0, alt=900, category="A7", lat=35.1 - 2 / 60, lon=-78.9, track=0, gs=90)) == []
          and scan(d, ac(hex_, dist=18.0, alt=900, category="A7", lat=35.1 - 1 / 60, lon=-78.9, gs=0)) == [])
    check(f"{what}: nothing was recorded as reported", d.fired == {} and d.approaching == {} and d.approaching_me == {})


for hex_, what in (("ae0001", "LADD in a military block"), ("ae0002", "PIA in a military block"),
                   ("a900a1", "LADD on a rare type that is also listed"), ("a900a2", "a PIA helicopter"),
                   ("a900a3", "LADD on an ordinary aircraft")):
    hidden_everything(ev.Detector(), hex_, what)

d = ev.Detector()
d.set_points({PHONE: (35.1, -78.9, 1_000_000)}, 1_000_000)
out = scan(d, ac("abc123", dist=18.0, alt=900, lat=35.1 - 1 / 60, lon=-78.9, gs=0))
check("the same pass by an aircraft that is not hidden does reach the phone",
      [e["kind"] for e in out if e.get("phone") == PHONE] == ["helicopter"])
d = ev.Detector()
check("a flag on the aircraft's own record hides it too (LADD 8, PIA 4)",
      scan(d, ac("ae1234", dist=20, alt=20000, dbFlags=8), ac("a90002", dist=1.0, alt=2000, dbFlags=4),
           ac("aaaaa1", dist=50, squawk="7700", dbFlags=12)) == [])
check("flags 1 (military) and 2 (interesting) hide nothing",
      kinds(scan(d, ac("ae1234", dist=20, alt=20000, dbFlags=3), ac("a90002", dist=1.0, alt=2000, dbFlags=2)))
      == ["low_overhead", "notable"])

# An approach already announced ends as usual if the aircraft turns up hidden.
d = ev.Detector()
scan(d, ac("a90002", dist=8.0, alt=3000, r_dir=0, track=180, gs=180))
out = scan(d, ac("a90002", dist=1.0, alt=2000, dbFlags=8), now=1_000_000 + 160 + ev.APPROACH_END_AFTER_S + 1)
check("an approach already announced still ends, and nothing else is said",
      [e["kind"] for e in out] == ["approach_end"])

# The radar's own list of hidden addresses, with nothing else saying so.
sample = os.path.join(HERE, "fixtures", "hidden-sample.json")
d = ev.Detector(hidden=ev.HiddenDb(sample))
check("the radar's own list alone hides an aircraft: LADD, PIA and both",
      scan(d, ac("a0f001", dist=1.0, alt=2000), ac("a0f0a1", dist=1.0, alt=1000, category="A7"),
           ac("a0f010", dist=50, squawk="7700")) == [])
check("and an address that is not on it is reported as ever",
      kinds(scan(d, ac("a0f000", dist=1.0, alt=2000))) == ["low_overhead"])
hidden_everything(ev.Detector(hidden=ev.HiddenDb(sample)), "a0f002", "on the radar's own list only")

# No flag source at all: no database folder and no list. The radar cannot tell
# who is hidden, so it singles nobody out: notable events are held, the rest
# go on, and the journal gets one line, not one a scan.
said = io.StringIO()
with contextlib.redirect_stdout(said):
    d = ev.Detector(types=ev.TypeDb(os.path.join(tmp, "nothing-*")), hidden=ev.HiddenDb(os.path.join(tmp, "no-hidden.json")))
    held = scan(d, ac("ae1234", dist=25, alt=20000), ac("a11111", dist=20, alt=9000))
    still = scan(d, ac("aaaac1", dist=2.5, alt=1500, category="A7"), ac("ae1234", dist=1.0, alt=2000),
                 ac("aaaaa1", dist=200, alt=30000, squawk="7700"), now=1_000_005)
    appr = scan(d, ac("ae2222", dist=8.0, alt=3000, r_dir=0, track=180, gs=180), now=1_000_010)
check("with no flag source, no notable event is raised", held == [] and d.flag_source == "none")
check("the helicopter, low and emergency rules go on", kinds(still) == ["emergency", "helicopter", "low_overhead"])
check("and an approach gives the plain reason, not the notable one",
      [e["label"] for e in appr if e["kind"] == "approach"] == ["Low overhead"])
lines = [l for l in said.getvalue().splitlines() if l.strip()]
check("one line is logged, however many scans", len(lines) == 1 and lines[0].startswith("events: ")
      and "hidden" in lines[0] and "held" in lines[0])
with contextlib.redirect_stdout(said):
    d.hidden = ev.HiddenDb(sample)
    back = scan(d, ac("ae1234", dist=25, alt=20000), now=1_000_020)
    scan(d, now=1_000_025)
lines = [l for l in said.getvalue().splitlines() if l.strip()]
check("when a source appears the held alerts resume, with one more line",
      kinds(back) == ["notable"] and len(lines) == 2 and "weekly" in lines[1])
said = io.StringIO()
with contextlib.redirect_stdout(said):
    scan(ev.Detector(), ac("ae1234", dist=25, alt=20000))
check("a radar that has its database logs nothing about it", said.getvalue() == "")

# ---- what leaves the unit ---------------------------------------------------------
d = ev.Detector()
out = scan(d, ac("abc123", dist=1.3, alt=1049, r_dir=100.0),
           ac("aaaaa1", dist=3.2, alt=1234, squawk="7700"))
text = json.dumps(out).lower()
for word in ('"lat"', '"lon"', "latitude", "longitude", "r_dst", "r_dir"):
    check(f"no event carries {word}", word not in text)
# The aircraft's own track may leave (as "trk", whole degrees): it's what the
# aircraft broadcasts about itself, and says nothing about where the receiver
# is beyond the rounded distance and compass point already sent. It lets the
# phone say "coming from the SW, heading NE" (roadmap 3.4).
t = ev.describe({"hex": "abc123", "flight": "TEST1", "track": 45.4, "r_dst": 1.3, "r_dir": 100.0,
                 "alt_baro": 1000}, {}, 1_000_000)
check("the aircraft's track is sent as whole degrees", t.get("trk") == 45)
check("a track of 359.6 wraps to 0", ev.describe({"hex": "abc123", "track": 359.6}, {}, 1)["trk"] == 0)
check("no track, no trk", "trk" not in ev.describe({"hex": "abc123"}, {}, 1))
heli = [e for e in out if e["kind"] == "helicopter"][0]
check("distance is rounded to half a mile", heli["dist_nm"] == 1.5)
check("direction is a compass point, not a bearing", heli["dir"] == "E")
check("altitude is rounded to 100 ft", heli["alt_ft"] == 1000)
check("callsign is trimmed", heli["flight"] == "TEST1")

# ---- approaching aircraft (Live Activity) -----------------------------------------
def inbound(hex_, dist, bearing, track, gs, alt, **k):
    """An aircraft dist nm away at `bearing` from the antenna, flying `track`."""
    return ac(hex_, dist=dist, alt=alt, r_dir=bearing, track=track, gs=gs, **k)

d = ev.Detector()
out = scan(d, inbound("a90002", 8.0, 0, 180, 180, 3000))           # 8 nm north, heading straight at us
appr = [e for e in out if e["kind"] == "approach"]
check("a low plane heading our way is an approach", len(appr) == 1 and appr[0]["label"] == "Low overhead")
check("with the time to the pass (8 nm at 180 kt = 160 s)", appr and appr[0]["eta_s"] == 160)
check("an approach carries no position", appr and not any(k in appr[0] for k in ("lat", "lon", "r_dst", "r_dir")))
check("not again while it is on its way", [e for e in scan(d, inbound("a90002", 6.0, 0, 180, 180, 3000), now=1_000_040)
                                          if e["kind"] == "approach"] == [])
check("no end before the pass", not any(e["kind"] == "approach_end" for e in scan(d, now=1_000_100)))
out = scan(d, now=1_000_000 + 160 + ev.APPROACH_END_AFTER_S + 1)
check("an end shortly after the pass", [e["kind"] for e in out] == ["approach_end"] and out[0]["hex"] == "a90002")

d = ev.Detector()
check("too far out yet (8 nm at 120 kt = 240 s) is nothing",
      [e for e in scan(d, inbound("a90002", 8.0, 0, 180, 120, 3000)) if e["kind"] == "approach"] == [])
check("heading away is nothing",
      [e for e in scan(d, inbound("a90002", 5.0, 0, 0, 180, 3000)) if e["kind"] == "approach"] == [])
check("passing 3 nm wide is nothing",       # 5 nm east heading north: closest 5 nm, abeam now
      [e for e in scan(d, inbound("a90003", 5.0, 90, 0, 180, 3000)) if e["kind"] == "approach"] == [])
wide = ev.closest_approach({"r_dst": 5.0, "r_dir": 0.0, "track": 270.0, "gs": 180})
check("the geometry: crossing 5 nm north heading west never comes closer than 5 nm", wide and abs(wide[1] - 5.0) < 0.01 and wide[0] <= 0.5)
check("a high airliner overhead in 2 minutes is not an approach",
      [e for e in scan(d, inbound("a90002", 5.0, 0, 180, 180, 33000)) if e["kind"] == "approach"] == [])
out = scan(d, inbound("aaaac9", 2.8, 90, 270, 80, 1200, category="A7"))   # helicopter 2.8 nm east, heading west
appr = [e for e in out if e["kind"] == "approach"]
check("a helicopter heading our way is an approach", appr and appr[0]["label"] == "Helicopter")
check("a hovering helicopter predicts nothing",
      ev.closest_approach({"r_dst": 2.0, "r_dir": 0.0, "track": 180.0, "gs": 5}) is None)

# ---- a distance chosen instead of the time (#307) ------------------------------------
def approaches(events):
    return [(e["within_mi"], e["rules"]) for e in events if e["kind"] == "approach"]


d = ev.Detector()
check("with no distance chosen, the time rule alone, and it says so",
      approaches(scan(d, inbound("a90002", 8.0, 0, 180, 180, 3000))) == [(0, [])])
d = ev.Detector()
d.approach_mi = {"phone-1": 20, "phone-2": 5, "phone-3": 20}
at = 1_000_000
# 120 kt: 20 mi (17.38 nm) is 521 s out, 3 min is 6 nm, 5 mi (4.34 nm) is 130 s out
check("farther than the distance is nothing yet",
      approaches(scan(d, inbound("a90002", 17.5, 0, 180, 120, 3000), now=at)) == [])
out = scan(d, inbound("a90002", 17.3, 0, 180, 120, 3000), now=at + 5)
check("within 20 miles: that rule, with the rules this radar runs", approaches(out) == [(20, [5, 20])])
check("and its real countdown, over the three minutes of the time rule", out[0]["eta_s"] == 520)
check("not again on the next look", scan(d, inbound("a90002", 17.1, 0, 180, 120, 3000), now=at + 10) == [])
check("then the time rule, as ever",
      approaches(scan(d, inbound("a90002", 5.9, 0, 180, 120, 3000), now=at + 345)) == [(0, [5, 20])])
check("then within 5 miles",
      approaches(scan(d, inbound("a90002", 4.3, 0, 180, 120, 3000), now=at + 395)) == [(5, [5, 20])])
check("one pass counted once toward the hourly cap, for three rules", len(d.sent_times) == 1)
last = d.approaching["a90002"]
check("no end before the last of its rules' passes", scan(d, now=last + ev.APPROACH_END_AFTER_S) == [])
check("then one end", kinds(scan(d, now=last + ev.APPROACH_END_AFTER_S + 1)) == ["approach_end"]
      and scan(d, now=last + ev.APPROACH_END_AFTER_S + 5) == [])

d = ev.Detector()
d.approach_mi = {"phone-1": 20}
scan(d, inbound("a90002", 17.3, 0, 180, 120, 3000), now=at)              # expected at +519
scan(d, inbound("a90002", 8.0, 0, 180, 180, 3000), now=at + 100)         # faster now: expected at +260
check("a rule that expects the pass sooner doesn't bring the end forward",
      abs(d.approaching["a90002"] - (at + 519)) < 1)

d = ev.Detector()
d.approach_mi = {"phone-1": 5, "phone-2": 10, "phone-3": 20}
out = scan(d, inbound("a90002", 4.0, 0, 180, 120, 3000))
check("several rules met at once are an event each, counted once",
      approaches(out) == [(mi, [5, 10, 20]) for mi in (0, 5, 10, 20)] and len(d.sent_times) == 1)
for what, plane in (("one that is already overhead", inbound("a90003", 1.5, 0, 180, 120, 3000)),
                    ("a pass 3 nm wide", inbound("a90003", 5.0, 37, 180, 120, 3000)),
                    ("one flying away", inbound("a90003", 5.0, 0, 0, 120, 3000)),
                    ("one more than ten minutes out", inbound("a90003", 17.0, 0, 180, 90, 3000)),
                    ("one under 20 s away", inbound("a90003", 1.8, 0, 180, 400, 3000)),
                    ("high ordinary traffic", inbound("a90003", 5.0, 0, 180, 120, 33000))):
    check(f"within the distance, {what} is still nothing", approaches(scan(d, plane)) == [])
check("a helicopter within the distance is one, by the same reasons",
      [e["label"] for e in scan(d, inbound("aaaac9", 15.0, 0, 180, 120, 6000, category="A7"))] == ["Helicopter"])

d = ev.Detector()
d.approach_mi = {"phone-1": 20}
d.sent_times.extend([at] * ev.MAX_PER_HOUR)
check("the hourly cap holds back a distance rule too",
      scan(d, inbound("a90002", 17.3, 0, 180, 120, 3000), now=at) == [] and d.approaching == {})
d.sent_times.popleft()
check("a pass already told gets its other rules with the cap reached",
      len(approaches(scan(d, inbound("a90002", 17.3, 0, 180, 120, 3000), now=at + 5))) == 1
      and approaches(scan(d, inbound("a90002", 5.9, 0, 180, 120, 3000), now=at + 345)) == [(0, [20])])

check("each rule has its own cooldown, kept across a restart", d.save() is None and (lambda n: (
    n.load(now=at + 400), setattr(n, "approach_mi", {"phone-1": 20, "phone-2": 5}),
    approaches(scan(n, inbound("a90002", 4.0, 0, 180, 120, 3000), now=at + 400)))[-1])(ev.Detector()) == [(5, [5, 20])])

check("only the distances known here are taken from the relay",
      ev.approach_miles({"a": 5, "b": 10, "c": 20, "d": 7, "e": "5", "f": True, "g": None, "h": [5], "i": 5.0})
      == {"a": 5, "b": 10, "c": 20})
check("and anything else than a list of phones is none", [ev.approach_miles(x) for x in (None, [], "5", 5)] == [{}] * 4)

# ---- flood control ----------------------------------------------------------------
d = ev.Detector()
many = [ac(f"b{i:05x}", dist=1.0, alt=2000) for i in range(80)]
out = scan(d, *many)
check("at most MAX_PER_HOUR ordinary events an hour", len(out) == ev.MAX_PER_HOUR)
out = scan(d, ac("bfffff", dist=100, squawk="7700"), now=1_000_010)
check("an emergency is never capped", kinds(out) == ["emergency"])
check("the cap frees up after an hour",
      len(scan(d, ac("cccccc", dist=1.0, alt=2000), now=1_000_000 + 3601)) == 1)
scan(d, now=1_000_000 + 8 * 3600)
check("finished passes are forgotten", len(d.fired) == 0)

# ---- sending ----------------------------------------------------------------------
posted, replies = [], []


def fake_post(batch):
    posted.append(list(batch))
    return replies.pop(0) if replies else (200, b"{}")


s = ev.Sender(post=fake_post)
now = 2_000_000
s.add([{"kind": "low_overhead", "ts": now, "hex": f"{i:06x}"} for i in range(25)])
line = s.flush(now)
check("sends a batch of at most BATCH", len(posted[-1]) == ev.BATCH and len(s.queue) == 5 and "sent" in line)
check("waits the minimum gap before the next request", s.flush(now + 1) is None)
s.flush(now + ev.MIN_SEND_GAP_S)
check("then sends the rest", len(s.queue) == 0 and len(posted) == 2)

s = ev.Sender(post=fake_post)
s.add([{"kind": "notable", "ts": now, "hex": "000001"}])
replies.append((503, b""))
line = s.flush(now)
check("a relay error keeps the events", len(s.queue) == 1 and "retrying" in line)
check("and backs off", s.flush(now + 5) is None)
replies.append((None, b"URLError"))
s.flush(now + ev.BACKOFF_S[0])
check("backs off further after repeated failures", s.next_try >= now + ev.BACKOFF_S[0] + ev.BACKOFF_S[1])
s.flush(now + 10_000)
check("a stale event expires instead of arriving late", len(s.queue) == 0)

s = ev.Sender(post=fake_post)
s.add([{"kind": "notable", "ts": now, "hex": "000002"}, {"kind": "notable", "ts": now, "hex": "000003"}])
replies.append((400, b""))
s.flush(now)
check("a batch the relay refuses is dropped, so it cannot block the queue", len(s.queue) == 0)

s = ev.Sender(post=fake_post)
s.add([{"kind": "low_overhead", "ts": now, "hex": f"{i:06x}"} for i in range(ev.QUEUE_MAX + 10)])
check("the queue is bounded; overflow drops the oldest",
      len(s.queue) == ev.QUEUE_MAX and s.queue[0]["hex"] == f"{10:06x}")

s = ev.Sender(post=lambda batch: (200, b'{"ok":true,"stored":0,"phones":0}'))
s.add([{"kind": "notable", "ts": now, "hex": "000004"}, {"kind": "notable", "ts": now, "hex": "000005"}])
line = s.flush(now)
check("a relay with no paired phone turns events off", s.unpaired and "events off" in line and not s.queue)

# ---- unpaired: pause, never write (the service's storage is read-only) -------------
os.makedirs(ev.hb.STATE_DIR, exist_ok=True)
with open(ev.CONFIG, "w") as f:
    json.dump({"enabled": True}, f)
air = os.path.join(tmp, "aircraft.json")
ev.AIRCRAFT_JSON = air
posts = []
reply = {"body": b'{"ok":true,"stored":0,"phones":0}'}
svc = ev.Service(detector=ev.Detector(), sender=ev.Sender(post=lambda b: (posts.append(b), (200, reply["body"]))[1]),
                 locations=ev.PhoneLocations(call=lambda *a: (None, None)))
real_set = ev.set_enabled
ev.set_enabled = lambda on: (_ for _ in ()).throw(OSError(30, "Read-only file system"))


def feed(hex_):
    with open(air, "w") as f:
        json.dump({"aircraft": [ac(hex_, dist=1.0, alt=2000)]}, f)
    t = os.path.getmtime(air) + 1
    os.utime(air, (t, t))


try:
    feed("dd0001")
    svc.tick()
    check("an unpaired reply pauses the service without writing the setting", svc.paused_at is not False and len(posts) == 1)
    feed("dd0002")
    svc.sender.next_try = 0
    svc.tick()
    check("while paused, nothing more is sent", len(posts) == 1)
    time.sleep(0.01)
    with open(ev.CONFIG, "w") as f:
        json.dump({"enabled": True}, f)
    t = os.path.getmtime(ev.CONFIG) + 5
    os.utime(ev.CONFIG, (t, t))
    reply["body"] = b'{"ok":true,"stored":1,"phones":1}'
    feed("dd0003")
    svc.sender.next_try = 0
    svc.tick()
    check("pairing again (the setting rewritten) resumes it", svc.paused_at is False and len(posts) == 2)
finally:
    ev.set_enabled = real_set
    with open(ev.CONFIG, "w") as f:
        json.dump({"enabled": False}, f)

# ---- a restart does not report the same pass again ----------------------------------
fired = os.path.join(tmp, "fired.json")
d = ev.Detector()
scan(d, ac("abc123", dist=1.0, alt=1000))
d.save(fired)
d2 = ev.Detector()
d2.load(fired, now=1_000_060)
check("what was reported survives a restart", scan(d2, ac("abc123", dist=0.9, alt=900), now=1_000_060) == [])
d3 = ev.Detector()
d3.load(fired, now=1_000_000 + 7 * 3600)
check("but long-finished passes are not carried over", len(d3.fired) == 0)
with open(fired, "w") as f:
    f.write("not json")
d4 = ev.Detector()
d4.load(fired)
check("a damaged file is ignored, not fatal", d4.fired == {})

# ---- opt-in -----------------------------------------------------------------------
check("off until a phone is paired", ev.enabled() is False)
try:
    import cryptography  # noqa: F401
    ev.set_enabled(True)
    check("turning it on persists", ev.enabled() is True)
    ev.set_enabled(False)
    check("and off again", ev.enabled() is False)
except ImportError:
    pass

if failures:
    print(f"{len(failures)} of {checks} events checks FAILED:")
    for f in failures:
        print("  -", f)
    sys.exit(1)
print(f"{checks}/{checks} events checks passed")
