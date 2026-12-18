#!/usr/bin/env python3
"""The radar's side of the notable and hidden rules (#151, #152, #155).

tests/fixtures/notable-cases.json is one set of cases for the radar
(deploy/labels.py), its screen (index.html) and the app; each is tested
against it without the others. This is the radar's test:

- labels.rare_reason and labels.reason_alerts give every case's `expect`;
- the core feed (deploy/core-feed.py, Feed.label) writes every case's
  ready-made `feed` record, from a real database folder built here;
- the flag reader gives the fixture's answer for every flag string and
  database entry, and counts the ones it could not read;
- labels.HiddenDb reads tests/fixtures/hidden-sample.json, the shape of a
  radar's own list of hidden addresses;
- labels.flag_source says where the flags come from, and a radar with no
  source says "unknown" (null), never "clear" (0);
- labels.py's copy of the group table is the one scripts/notable-groups.py
  writes.

Nothing here asks a network or a radar.

Run: python3 tests/test_notable_cases_py.py
"""
import gzip
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


doc = json.loads((FIX / "notable-cases.json").read_text())
cases = doc["cases"]
tmp = tempfile.mkdtemp()

# ---- a database folder as a radar has one --------------------------------------
# Every case with a `flagString` gets the row [reg, typeCode, flagString, desc]
# the fixture describes; the others have no row, and their type rides on the
# raw record. Every placeholder hex starts with "a", so one shard holds them.
db = os.path.join(tmp, "db-test")
os.makedirs(db)
shard = {c["hex"][1:].upper(): [None, c["typeCode"], c["flagString"], None] for c in cases if "flagString" in c}
shard["children"] = ["A00", "A01", "A02", "A03", "A04", "A05", "A06", "A07", "A08"]
for name, obj in (("A", shard), ("icao_aircraft_types2", {})):
    with open(os.path.join(db, name + ".js"), "wb") as f:
        f.write(gzip.compress(json.dumps(obj).encode()))

os.environ["STRATOSCAN_TAR1090_DB"] = os.path.join(tmp, "db-*")
os.environ["STRATOSCAN_NOTABLE_JSON"] = os.path.join(tmp, "no-notable.json")
os.environ["STRATOSCAN_FLAGS_JSON"] = os.path.join(tmp, "no-hidden.json")
os.environ["STRATOSCAN_CORE_LOOKUPS"] = "0"
sys.path.insert(0, str(ROOT / "deploy"))
import labels  # noqa: E402

spec = importlib.util.spec_from_file_location("core_feed", ROOT / "deploy" / "core-feed.py")
cf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cf)


class Notable:
    """plane-alert-db's list as NotableDb gives it."""
    def get(self, h):
        return doc["notable"].get(h)


# ---- the flag reader -----------------------------------------------------------
for row in doc["flagStrings"]:
    before = labels.flag_parse_errors
    got = labels.parse_flags(row["s"])
    counted = labels.flag_parse_errors - before
    ok = got == row["flags"] and labels.is_hidden(got) == row["hidden"]
    if "error" in row:
        ok = ok and counted == (1 if row["error"] else 0)
    check(ok, f"parse_flags({row['s']!r}) is {row['flags']}"
              + ("" if "error" not in row else (", counted as unreadable" if row["error"] else ", no error")))
check((labels.parse_flags("0001"), labels.parse_flags("0010"), labels.parse_flags("10"), labels.parse_flags("001"))
      == (8, 4, 1, 4), "0001 is LADD (8), 0010 is PIA (4), 10 is military (1), 001 is PIA (4)")
for row in doc["shardEntries"]:
    check(labels.entry_flags(row["entry"]) == row["flags"], f"a database entry, {row['name']}: {row['flags']}")
before = labels.flag_parse_errors
check(labels.entry_flags({"f": "0001"}) == 0 and labels.entry_flags("0001") == 0 and labels.flag_parse_errors == before + 2,
      "an entry that is not a list is 0, and counted")
before = labels.flag_parse_errors
check(labels.entry_flags(None) == 0 and labels.entry_flags(["N12345", "C172"]) == 0
      and labels.entry_flags(shard["children"]) == 0 and labels.flag_parse_errors == before,
      "no entry, a row without flags and a list of other shards' names are 0, and not errors")
check(labels.HIDDEN_MASK == 12 == labels.NOTABLE_GROUPS["hiddenMask"], "the hidden mask is 12, the table's")
check([labels.is_hidden(v) for v in (0, 1, 2, 3, 4, 8, 12, 15, None, "8", True, 8.0)]
      == [False, False, False, False, True, True, True, True, False, False, False, True],
      "is_hidden: PIA or LADD only, and only for a number")

types = labels.TypeDb()
before = labels.flag_parse_errors
got = {c["hex"]: types.lookup(c["hex"])["flags"] for c in cases if "flagString" in c}
check(got == {c["hex"]: labels.parse_flags(c["flagString"]) for c in cases if "flagString" in c} and len(got) >= 6,
      "TypeDb.lookup carries each row's flags")
check(types.lookup("a0ffff")["flags"] == 0 and types.lookup("a0ffff")["reg"] is None, "an aircraft with no row: flags 0")
check(labels.TypeDb(os.path.join(tmp, "nothing-*")).lookup("a00009")["flags"] == 0, "no database: flags 0, not an error")
check(labels.flag_parse_errors > before, "the rows with a malformed flag string were counted")

# ---- the radar's own list of hidden addresses ----------------------------------
sample = FIX / doc["hiddenSample"]["file"]
hidden = labels.HiddenDb(str(sample))
check(hidden.loaded, "HiddenDb loads tests/fixtures/hidden-sample.json")
check({h: hidden.get(h) for h in doc["hiddenSample"]["expect"]} == doc["hiddenSample"]["expect"],
      "and answers 8 (LADD), 4 (PIA), 12 (both) or 0 for each of the fixture's addresses")
check(hidden.get("A0F001") == 8 and hidden.get("nothex") == 0 and hidden.get(None) == 0 and hidden.get("") == 0,
      "upper case is the same address; anything that is not one is 0")
missing = labels.HiddenDb(os.path.join(tmp, "no-hidden.json"))
check(not missing.loaded and missing.get("a0f001") == 0, "no file is normal: not loaded, every answer 0")
check(labels.FLAGS_JSON == os.environ["STRATOSCAN_FLAGS_JSON"]
      and labels.HiddenDb().path == labels.FLAGS_JSON, "its path comes from STRATOSCAN_FLAGS_JSON")
src = (ROOT / "deploy" / "labels.py").read_text()
check('"/var/lib/stratoscan-flags/hidden.json"' in src, "and is /var/lib/stratoscan-flags/hidden.json on a radar, outside the web root")

own = os.path.join(tmp, "hidden.json")


def write_hidden(text, bump):
    with open(own, "w") as f:
        f.write(text)
    t = 1_700_000_000 + bump
    os.utime(own, (t, t))


labels.HiddenDb.CHECK_S = 0          # look at the file every time, for this test
live = labels.HiddenDb(own)
check(not live.loaded, "a list that is not there yet")
write_hidden(sample.read_text(), 1)
check(live.loaded and live.get("a0f001") == 8, "is read when it appears")
write_hidden(json.dumps({"v": 1, "ladd": "a0f0aa", "pia": ""}), 2)
check(live.get("a0f001") == 0 and live.get("a0f0aa") == 8, "and again when it changes")
for n, bad in enumerate(("not json", json.dumps({"v": 1, "ladd": "a0f0a", "pia": ""}),
                         json.dumps({"v": 1, "ladd": "zzzzzz", "pia": ""}), json.dumps({"v": 1, "pia": ""}),
                         json.dumps([1, 2]))):
    write_hidden(bad, 3 + n)
    check(live.loaded and live.get("a0f0aa") == 8, f"a file that cannot be read keeps the last good list ({bad[:24]})")
os.remove(own)
check(not live.loaded and live.get("a0f0aa") == 0, "a file that is gone is no list")
slow = labels.HiddenDb(own)
slow.CHECK_S = 3600
check(not slow.loaded, "a list asked about before its file exists")
write_hidden(sample.read_text(), 20)
check(not slow.loaded and slow.get("a0f001") == 0, "is not looked at again inside CHECK_S, however often it is asked")
os.remove(own)

# ---- where the flags come from --------------------------------------------------
none_types = labels.TypeDb(os.path.join(tmp, "nothing-*"))
check(labels.flag_source(none_types, missing) == "none" and labels.flag_source() == "none",
      "flag_source: no database and no list is none")
check(labels.flag_source(types, missing) == "installed", "the installed database alone is installed")
check(labels.flag_source(none_types, hidden) == "weekly", "the radar's own list alone is weekly")
check(labels.flag_source(types, hidden) == "both", "both is both")

check(labels.hidden_flags("a0f001", None, None, hidden) == 8
      and labels.hidden_flags("a0f0a1", 8, {"flags": 1}, hidden) == 12
      and labels.hidden_flags("a00001", 3, {"flags": 3}, hidden) == 0
      and labels.hidden_flags("a00001", 4, {"flags": 8}, None) == 12
      and labels.hidden_flags("a00001", "8", {"flags": None}, None) == 0,
      "hidden_flags joins the record, the database and the list, and keeps only PIA and LADD")

# ---- every case: the reason, the group, and whether it alerts -------------------
for c in cases:
    want = c["expect"]
    info = types.lookup(c["hex"])
    flags = labels.hidden_flags(c["hex"], c.get("dbFlags"), info)
    first = c["priorVisits"] == 0 and c["catalogueBigEnough"]
    r = labels.rare_reason(c["hex"], c["typeCode"], Notable(), db_flags=flags, first=first)
    got = {"hidden": labels.is_hidden(flags), "kind": r["kind"] if r else None, "group": r["group"] if r else None,
           "private": bool(r and r["private"]), "alerts": labels.reason_alerts(r)}
    check(got == want, f"rare_reason and reason_alerts: {c['name']}" + ("" if got == want else f" (got {got})"))
    if r:
        check(set(r) == {"kind", "label", "operator", "group", "private"}, f"  its keys, and no 'alerts' among them: {c['name']}")
check(len(cases) >= 30 and sum(1 for c in cases if c["expect"]["hidden"]) >= 8, "the fixture's cases were all run")

check(labels.reason_alerts(None) is False, "no reason does not alert")
check(labels.reason_alerts({"kind": "notable", "group": "no_such_group", "private": False}) is False,
      "a group this copy of the table does not know does not alert (the page agrees)")
check(labels.reason_alerts({"kind": "notable", "group": None, "private": False}) is True,
      "an ungrouped reason alerts, with no group")
check(labels.reason_alerts({"kind": "notable", "group": "government", "private": False}) is False
      and labels.reason_alerts({"kind": "notable", "group": "display_teams", "private": True}) is False,
      "government is off, and private never alerts whatever its group")
on = {g["id"]: g["on"] for g in labels.NOTABLE_GROUPS["groups"]}
check([g for g, v in on.items() if not v] == ["government"], "government is the only group that is off")


class People:
    def get(self, h):
        return {"a00016": "A Famous Person"}.get(h)


r = labels.rare_reason("a00016", "GLF6", Notable(), People())
check(r["operator"] == "A Famous Person" and r["private"] is True and not labels.reason_alerts(r),
      "a well-known person's name is still returned for the details, on a private reason that never alerts")
check(labels.rare_reason("a00016", "GLF6", Notable(), People(), db_flags=8) is None,
      "and not at all for a hidden aircraft")
check(labels.rare_reason("a00030", "B738", Notable()) is None
      and labels.rare_reason("a00030", "B738", Notable(), first=True)["kind"] == "first",
      "a first sighting is a reason only when the caller says it is one")

# ---- the core feed writes each case's record ------------------------------------


class Counts:
    def __init__(self, d): self.d = d
    def get(self): return self.d


class NoUat:
    def heard(self, hex_): return False


padding = {f"{i:06x}": (3, 0) for i in range(0x100000, 0x100000 + cf.RARE_FIRST_MIN_CATALOGUE)}
feed = cf.Feed(uat=NoUat(), sightings=Counts({}), trails=False)
feed.notable = Notable()
check(feed.flag_source() == "installed", "the feed under test has the installed database for its flags")
wrong = []
for c in cases:
    counts = dict(padding if c["catalogueBigEnough"] else {})
    counts[c["hex"]] = (c["priorVisits"] + 1, 0)
    raw = {"hex": c["hex"], "seen": 1}
    if "dbFlags" in c:
        raw["dbFlags"] = c["dbFlags"]
    if c["typeCode"]:
        raw["t"] = c["typeCode"]         # for the cases with no database row
    out = feed.label(raw, "antenna", counts)
    same = all(k in out and out[k] == v for k, v in c["feed"].items())
    exact = (json.dumps([out["dbFlags"], out["rare"], out["notable"]], sort_keys=True)
             == json.dumps([c["feed"]["dbFlags"], c["feed"]["rare"], c["feed"]["notable"]], sort_keys=True))
    if not (same and exact) or "alerts" in out or "alerts" in (out["rare"] or {}):
        wrong.append((c["name"], {k: out.get(k) for k in c["feed"]}))
    check(same and exact, f"Feed.label writes the fixture's record: {c['name']}")
for name, got in wrong:
    print("     ", name, json.dumps(got))
check(not wrong, "every record: dbFlags, rare and notable exactly, and never an 'alerts' key")

# The same aircraft from the network: the relay's flag is kept and joined.
net = feed.label({"hex": "a00032", "dbFlags": 4, "type": "B738"}, "network")
check(net["dbFlags"] == 4 and net["rare"] is None and net["notable"] is None, "a network aircraft keeps the relay's flag")
net = feed.label({"hex": "ae001b", "dbFlags": 0xfff3, "type": "H60"}, "network")
check(net["dbFlags"] == 0 and net["rare"]["kind"] == "military", "and only the PIA and LADD bits of it leave the radar")

# The radar's own list alone hides an aircraft, on the feed and by /api/flags.
feed.hidden = hidden
big = dict(padding)
out = feed.label({"hex": "a0f001", "t": "A388"}, "antenna", big)
check(out["dbFlags"] == 8 and out["rare"] is None and feed.flag_source() == "both",
      "an aircraft hidden only by the radar's own list has dbFlags 8 and no reason")
cf._read_json = lambda path: {"aircraft": [{"hex": "a00040", "dbFlags": 8, "seen": 1}]} if path == cf.AIRCRAFT_JSON else None
kept = list(feed.types.hexes)
ans = feed.flags_for(["a0f001", "a0f010", "a0f0a1", "a0000f", "a00009", "a00040", "a00032"])
check(kept and list(feed.types.hexes) == kept and list(ans["flags"])[0] == "a0f001" and cf.FLAGS_MAX_HEXES == 50,
      "asking leaves the live feed's cache of lookups as it was, answers in the order asked, and for 50 at most")
check(ans == {"flags": {"a0f001": 8, "a0f010": 12, "a0f0a1": 4, "a0000f": 8, "a00009": 4, "a00040": 8, "a00032": 0},
              "source": "both"},
      "flags_for answers from every layer: the list, the database, and the record of an aircraft being heard")

# No flag source at all: unknown is not clear.
blind = cf.Feed(uat=NoUat(), sightings=Counts({}), trails=False)
blind.types = none_types
blind.notable = Notable()
check(blind.flag_source() == "none", "a radar with no database and no list has no flag source")
out = blind.label({"hex": "ae001b", "t": "H60"}, "antenna", big)
check("dbFlags" in out and out["dbFlags"] is None, "its feed says an aircraft's flags are unknown (null), not clear (0)")
check(out["rare"] and out["rare"]["kind"] == "military", "the reason is still shown; holding the alert is the reader's part")
check(blind.label({"hex": "ae001b", "dbFlags": 8}, "antenna", big)["dbFlags"] == 8
      and blind.label({"hex": "a00032", "dbFlags": 0}, "network")["dbFlags"] == 0,
      "but a flag on the aircraft's own record is known all the same")
check(blind.flags_for(["a00032"]) == {"flags": {"a00032": None}, "source": "none"},
      "and /api/flags answers unknown too")
cf.AIRCRAFT_JSON = os.path.join(tmp, "no-aircraft.json")
check(blind.build()["flags"] == "none" and feed.build()["flags"] == "both",
      "the feed's answer says where its flags come from")

# ---- labels.py's table is the generated one --------------------------------------
gen = subprocess.run([sys.executable, str(ROOT / "scripts" / "notable-groups.py"), "--check", "--only", "labels"],
                     capture_output=True, text=True)
check(gen.returncode == 0, "scripts/notable-groups.py --check --only labels: labels.py's copy is current"
      + ("" if gen.returncode == 0 else " (" + (gen.stdout + gen.stderr).strip()[:200] + ")"))
check(labels.NOTABLE_GROUPS == json.loads((ROOT / "shared" / "notable-groups.json").read_text()),
      "and is the shared table, key for key")

# ---- the credit ------------------------------------------------------------------
CREDIT = ("Aircraft types and registrations: Mictronics aircraft database via tar1090-db, ODC-By 1.0. "
          "Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db; no licence stated.")
readme = (ROOT / "README.md").read_text()
row = [l for l in (ROOT / "THIRD_PARTY_NOTICES.md").read_text().splitlines() if "tar1090-db" in l and l.startswith("|")]
check(len(row) == 1, "THIRD_PARTY_NOTICES.md has one row for the tar1090 aircraft database")
row = row[0] if row else ""
check(CREDIT in readme and CREDIT in row, "README.md and the notices row carry the credit, word for word")
check("ADS-B Exchange" in row and "LADD" in row and "PIA" in row and "originate with ADS-B Exchange" in row,
      "the notices row names ADS-B Exchange as where the LADD and PIA flags come from")
check("no license is stated for them" in row, "and says no license is stated for them")
check("never copied" in row and "own tar1090 install" in row,
      "and that they are read from the radar's own install, never copied")

print("notable cases (radar) checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
