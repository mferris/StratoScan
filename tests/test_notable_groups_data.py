#!/usr/bin/env python3
"""The notable groups table, its copies, and the fixtures built on it (#155, #152, #151, #154).

shared/notable-groups.json sorts plane-alert-db's categories, the rare type
codes and the military address blocks into ten groups, and names the
categories about private people, which are never a group and never alert.
The radar (deploy/labels.py), its screen (index.html) and the app each read a
copy scripts/notable-groups.py writes. Three fixtures are tested against by
each of them without the others: tests/fixtures/notable-cases.json (reasons,
groups and the hidden rule), hidden-sample.json (a radar's list of hidden
addresses) and watch-rules.json (docs/watch-rules.md).

This holds:
- the table to deploy/labels.py's categories and types, and its private list
  to deploy/notable-db.py's, so a new upstream category cannot go unsorted;
- the app's copy to the table, and the generator's rules about markers;
- every fixture to its own stated rules, worked out again here from the
  table, so a case's `expect` and its ready-made feed record cannot disagree;
- the fixtures to placeholders: no real address, flight or place.

Nothing here asks a network or a radar.

Run: python3 tests/test_notable_groups_data.py
"""
import base64
import calendar
import contextlib
import datetime
import importlib.util
import io
import json
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT / "deploy"))
import labels  # noqa: E402

fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        check(False, "%s parses (%s)" % (path.relative_to(ROOT), e))
        return None


# ---- the table ----------------------------------------------------------------

G = read(ROOT / "shared" / "notable-groups.json")
if G is None:
    print("1 FAILED")
    sys.exit(1)
ids = [g["id"] for g in G["groups"]]
by_id = {g["id"]: g for g in G["groups"]}
cats, ungrouped, private = G["categories"], G["ungrouped"], G["private"]

check(list(G) == ["v", "hiddenMask", "groups", "categories", "ungrouped", "private",
                  "types", "typeOverrides", "military", "first"] and G["v"] == 1,
      "the table has its ten keys, version 1")
check(G["hiddenMask"] == 12, "hiddenMask is 12 (PIA 4, LADD 8)")
check(ids == ["display_teams", "government", "military_heavy", "fast_jets", "historic", "giants",
              "airships", "emergency", "research", "first_seen"], "the ten groups, in order")
check({g["id"]: g["label"] for g in G["groups"]} == {
    "display_teams": "Display teams", "government": "Government and state transport",
    "military_heavy": "Military heavies and bombers", "fast_jets": "Fast jets",
    "historic": "Historic and warbirds", "giants": "Giants and one-offs",
    "airships": "Airships and balloons", "emergency": "Emergency services",
    "research": "Space and research", "first_seen": "Never seen here before"}, "the groups' labels")
check({i: by_id[i]["nm"] for i in ids} == dict({i: 30 for i in ids}, display_teams=100, giants=100),
      "distances: 100 nm for display teams and giants, 30 nm for the rest")
gov = by_id["government"]
check(gov["on"] is False and gov.get("antennaOnly") is True and gov.get("silent") is True
      and gov.get("comingUp") is False, "government is off, antenna only, silent, and never in Coming up")
check(all(by_id[i]["on"] is True and not ({"antennaOnly", "silent", "comingUp"} & set(by_id[i]))
          for i in ids if i != "government"), "every other group is on, with no limits of its own")

known = set(labels.NOTABLE_LABELS)
placed = list(cats) + ungrouped + private
check(len(placed) == len(set(placed)), "no category is placed twice")
check(set(placed) == known, "every NOTABLE_LABELS category is grouped, ungrouped or private, and no other: %s"
      % sorted(set(placed) ^ known))
check(set(G["types"]) == set(labels.NOTABLE_TYPES), "every NOTABLE_TYPES code has a group, and no other: %s"
      % sorted(set(G["types"]) ^ set(labels.NOTABLE_TYPES)))
check(G["typeOverrides"] == {"VC25": "government", "C32": "government"},
      "VC25 and C32 are the type overrides, to government")
check(all(k in G["types"] and G["types"][k] == v for k, v in G["typeOverrides"].items()),
      "an override type has the same group in types")
used = set(cats.values()) | set(G["types"].values()) | set(G["typeOverrides"].values()) | {G["military"], G["first"]}
check(used <= set(ids), "every mapped id is a real group: %s" % sorted(used - set(ids)))
check(used == set(ids), "every group is reached by something: %s" % sorted(set(ids) - used))
check(G["military"] == "military_heavy" and G["first"] == "first_seen",
      "a military address block is military_heavy; a first sighting is first_seen")
nd = load("nd_groups", ROOT / "deploy" / "notable-db.py")
check(set(private) == set(nd.NO_OPERATOR_CATEGORIES) and len(private) == 9,
      "private is notable-db.py's NO_OPERATOR_CATEGORIES, the nine")
check({c for c, g in cats.items() if g == "government"}
      == {"Governments", "Head of State", "Radiohead", "Royal Aircraft", "Quango"}, "the five government categories")
check(sorted(ungrouped) == ["Perfectly Serviceable Aircraft", "Watch Me Fly", "You came here in that thing?"],
      "three categories are ungrouped")
check(cats.get("Aerobatic Teams") == "display_teams" and cats.get("Zoomies") == "fast_jets"
      and cats.get("Gas Bags") == "airships" and cats.get("USAF") == "military_heavy"
      and G["types"].get("A388") == "giants" and G["types"].get("DC3") == "historic"
      and G["types"].get("C17") == "military_heavy", "a few placements, by name")

# ---- the generator and the app's copy -------------------------------------------

GEN = ROOT / "scripts" / "notable-groups.py"


def run(*args):
    return subprocess.run([sys.executable, str(GEN), *args], capture_output=True, text=True)


r = run("--check", "--only", "app")
check(r.returncode == 0, "scripts/notable-groups.py --check --only app: the app's copy is current (%s)" % r.stdout.strip())
DATASET = ROOT / "ios" / "StratoScan" / "App" / "Assets.xcassets" / "NotableGroups.dataset"
check((DATASET / "notable-groups.json").read_bytes() == (ROOT / "shared" / "notable-groups.json").read_bytes(),
      "the app's table is the shared one, byte for byte")
contents = read(DATASET / "Contents.json") or {}
check([d.get("filename") for d in contents.get("data", [])] == ["notable-groups.json"],
      "the dataset's Contents.json names the table")
check(run("--only", "nowhere").returncode == 2 and run("--frobnicate").returncode == 2,
      "an unknown copy or option is refused")

ng = load("ng", GEN)
real_root = ng.ROOT
said_by_generator = io.StringIO()
work = pathlib.Path(tempfile.mkdtemp(prefix="notable-groups-"))
try:
    doc, text = ng.load()
    check(doc == G, "the generator reads the table whole")
    sys.stdout.flush()
    real_main = ng.main

    def quiet_main(argv):
        with contextlib.redirect_stdout(said_by_generator):
            return real_main(argv)
    ng.main = quiet_main
    ng.ROOT = work
    ng.LABELS, ng.PAGE = work / "labels.py", work / "index.html"
    ng.DATASET = work / "NotableGroups.dataset"
    ng.APP_TABLE, ng.APP_CONTENTS = ng.DATASET / "notable-groups.json", ng.DATASET / "Contents.json"
    bare_py, bare_js = "A = 1\nB = 2\n", "<script>\nconst A = 1;\n</script>\n"
    ng.LABELS.write_text(bare_py)
    ng.PAGE.write_text(bare_js)

    check(ng.main(["--only", "app"]) == 0 and ng.APP_TABLE.read_text(encoding="utf-8") == text
          and ng.main(["--check", "--only", "app"]) == 0,
          "with no markers anywhere, --only app still writes and checks the app's copy")
    check(ng.main(["--only", "labels"]) == 1 and ng.LABELS.read_text() == bare_py,
          "writing labels.py without its markers fails and leaves the file alone")
    check(ng.main(["--only", "page"]) == 1 and ng.PAGE.read_text() == bare_js,
          "writing index.html without its markers fails and leaves the file alone")
    check(ng.main([]) == 1 and ng.LABELS.read_text() == bare_py and ng.PAGE.read_text() == bare_js,
          "writing all three says so (exit 1) when two have no markers")
    check(ng.main(["--check"]) == 1 and ng.main(["--check", "--only", "labels"]) == 1,
          "--check fails for a copy with no markers")
    try:
        ng.marked(ng.LABELS, "#", doc, False)
        said = ""
    except ng.Refused as e:
        said = str(e)
    check("# >>> notable-groups" in said and "# <<< notable-groups" in said and "labels.py" in said,
          "the refusal names the file and the two marker lines it needs")

    py = ("A = 1\n# >>> notable-groups (generated by scripts/notable-groups.py; don't edit)\nOLD = 1\n"
          "# <<< notable-groups\nB = 2\n")
    js = ("<script>\nconst A = 1;\n  // >>> notable-groups (generated by scripts/notable-groups.py; don't edit)\n"
          "  // <<< notable-groups\nconst B = 2;\n</script>\n")
    ng.LABELS.write_text(py)
    ng.PAGE.write_text(js)
    check(ng.main(["--check", "--only", "labels"]) == 1, "--check sees an out-of-date block")
    check(ng.main([]) == 0 and ng.main(["--check"]) == 0, "with markers, all three are written and then match")
    out_py, out_js = ng.LABELS.read_text(), ng.PAGE.read_text()
    scope = {}
    exec(out_py, scope)
    check(scope.get("NOTABLE_GROUPS") == G and scope["A"] == 1 and scope["B"] == 2 and "OLD" not in scope,
          "the Python block is the table, and only the lines between the markers changed")
    check(out_py.splitlines()[1] == py.splitlines()[1] and "# <<< notable-groups" in out_py.splitlines(),
          "the marker lines are kept as they were")
    check("const A = 1;" in out_js and "const B = 2;" in out_js and "  const NOTABLE_GROUPS = {" in out_js,
          "the page block sits between its markers, at their indent")
    if shutil.which("node"):
        inner = out_js.split("<script>\n", 1)[1].split("</script>", 1)[0]
        n = subprocess.run(["node", "-e", inner + "\nconsole.log(JSON.stringify(NOTABLE_GROUPS));"],
                           capture_output=True, text=True)
        check(n.returncode == 0 and json.loads(n.stdout or "null") == G, "the page block is the table, under node")
    else:
        print("skip the page block under node: node is not installed")
    ng.main([])
    check(ng.LABELS.read_text() == out_py and ng.PAGE.read_text() == out_js, "writing again changes nothing")
    ng.LABELS.write_text(py + "# >>> notable-groups again\n# <<< notable-groups\n")
    check(ng.main(["--only", "labels"]) == 1, "two marker pairs in one file are refused")
    ng.LABELS.write_text("# <<< notable-groups\n# >>> notable-groups\n")
    check(ng.main(["--only", "labels"]) == 1, "markers in the wrong order are refused")
finally:
    ng.ROOT = real_root
    shutil.rmtree(work, ignore_errors=True)

# ---- placeholders only ----------------------------------------------------------

PLACEHOLDER_HEX = re.compile(r"^(a000|ae00|a0f0)[0-9a-f]{2}$")
HEXLIKE = re.compile(r"^[0-9a-fA-F]{6}$")
RDU = (35.8776, -78.7875)


def walk(v):
    """Every key and value inside a JSON value."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield k
            yield from walk(x)
    elif isinstance(v, list):
        for x in v:
            yield from walk(x)
    else:
        yield v


def strange(doc):
    """What in a fixture is not a placeholder: addresses, and numbers that could be a place."""
    out = []
    for x in walk(doc):
        if isinstance(x, str) and HEXLIKE.match(x) and not PLACEHOLDER_HEX.match(x):
            out.append(x)
        if isinstance(x, float) and x not in RDU:
            out.append(x)
    return out


cases_doc = read(FIX / "notable-cases.json")
hidden_doc = read(FIX / "hidden-sample.json")
rules_doc = read(FIX / "watch-rules.json")
if None in (cases_doc, hidden_doc, rules_doc):
    print("%d FAILED" % fails)
    sys.exit(1)

# The watch rules' cases fly made-up routes between RDU and four made-up
# places, so they hold positions along those routes. Only there: a number
# that could be a place anywhere else in that file has to be RDU's or one of
# the four, by value.
AIRPORTS = {"RDU": [35.8776, -78.7875], "QQA": [33.5, -84.5], "QQB": [35.0, -81.0], "QQG": [22.0, -134.5], "QQF": [19.5, -139.0]}
ALONG_A_ROUTE = [
    r"cases\.\[\]\.frames\.\[\]\.aircraft\.\[\]\.(lat|lon|track)",
    r"apply\.\[\]\.expect\.then\.\[\]\.aircraft\.\[\]\.(lat|lon|track)",
    r"cases\.\[\]\.frames\.\[\]\.expect\.estimate\.\[\]",
    r"(cases|search|budget|apply)\.\[\](\.watches\.\[\])?(\.watch)?\.matched\.last\.(lat|lon|track)",
    r"apply\.\[\]\.expect\.matched\.last\.(lat|lon|track)",
    r"cases\.\[\]\.frames\.\[\]\.expect\.matched\.last\.(lat|lon|track)",
    r"search\.\[\]\.expect\.(waiting|firstLook)\.\[\]\.\[\]",
    r"constants\.(EARTH_NM|TOL_NM)",
]


def paths(v, at=()):
    """Every value inside a JSON value, with where it is."""
    if isinstance(v, dict):
        for k, x in v.items():
            yield from paths(x, at + (k,))
    elif isinstance(v, list):
        for x in v:
            yield from paths(x, at + ("[]",))
    else:
        yield ".".join(at), v


def strange_places(doc):
    """What in watch-rules.json could be a real place: a number that is not RDU's, away from a made-up route."""
    out = []
    for at, x in paths(doc):
        if isinstance(x, float) and x not in RDU and not any(re.fullmatch(p, at) for p in ALONG_A_ROUTE):
            out.append((at, x))
    return out


def ends(v):
    """Every originPos and destinationPos in a JSON value."""
    if isinstance(v, dict):
        for k, x in v.items():
            if k in ("originPos", "destinationPos"):
                yield x
            else:
                yield from ends(x)
    elif isinstance(v, list):
        for x in v:
            yield from ends(x)


for name, doc in (("notable-cases.json", cases_doc), ("hidden-sample.json", hidden_doc), ("watch-rules.json", rules_doc)):
    if name == "watch-rules.json":
        odd = [x for x in strange(doc) if not isinstance(x, float)]
        pinned = {k: v for k, v in doc.items() if k != "airports"}
        for pos in ends(pinned):
            if pos is not None and pos not in AIRPORTS.values():
                odd.append(pos)
        odd += [x for x in strange_places(pinned) if not x[0].endswith(("originPos.[]", "destinationPos.[]"))]
        check(doc.get("airports") == AIRPORTS, "watch-rules.json: its airports are RDU and four made-up places, by value")
        check(all(c["places"].get(k) in (None, AIRPORTS["RDU"]) for c in doc["cases"] for k in ("radar", "me"))
              and all(set(c["places"]) == {"radar", "me"} for c in doc["cases"]),
              "watch-rules.json: every case's radar and phone are at RDU or nowhere")
    else:
        odd = strange(doc)
    check(not odd, "%s holds only placeholder addresses, RDU, and for the watch rules places along made-up routes: %s" % (name, odd[:5]))
    check("about" in doc or name == "hidden-sample.json", "%s says how its fields are worked out" % name)
# the bounded exemption itself: a place pasted in anywhere else is caught
probe = {"cases": [{"places": {"radar": [40.5, -74.25], "me": None}, "frames": [{"aircraft": [{"lat": 40.5, "lon": -74.25}]}],
                    "watch": {"matched": {"originPos": [40.5, -74.25]}}}], "note": 40.5}
check([at for at, _ in strange_places(probe)] == ["cases.[].places.radar.[]", "cases.[].places.radar.[]",
                                                  "cases.[].watch.matched.originPos.[]", "cases.[].watch.matched.originPos.[]", "note"]
      and [list(x) for x in ends(probe)] == [[40.5, -74.25]],
      "a number that could be a place is let through only along a case's made-up route")
everything = "".join((FIX / n).read_text(encoding="utf-8") for n in ("notable-cases.json", "hidden-sample.json", "watch-rules.json"))
check(set(re.findall(r"\bN[0-9]{1,5}[A-Z]{0,2}\b", everything)) <= {"N12345"}, "the only tail is N12345")
check(all(re.fullmatch(r"DAL123|N12345|(XX|XXX|QQQ|YYY)[0-9A-Z]* ?|[0-9]{1,4}[A-Z]?|", f, re.I)
          for f in re.findall(r'"(?:number|callsign|flight)": "([^"]*)"', everything)),
      "the only flights are DAL123 and the made-up XX, XXX, QQQ and YYY ones; the only other callsign is the tail's")
check(set(re.findall(r"stratoscan-[0-9a-z]+", everything)) <= {"stratoscan-000000"}, "the only unit is stratoscan-000000")

# ---- notable-cases.json ---------------------------------------------------------


def parse_flags(s):
    """The flag reader, as docs/watch-rules.md states it: (value before the mask, could not be read)."""
    if not isinstance(s, str) or not 1 <= len(s) <= 4 or set(s) - {"0", "1"}:
        return 0, True
    return sum(1 << i for i, ch in enumerate(s) if ch == "1"), False


def entry_flags(entry):
    if not isinstance(entry, list) or len(entry) < 3 or len(entry) > 4:
        return 0
    return parse_flags(entry[2])[0]


listed = cases_doc["notable"]
cases = cases_doc["cases"]
check(cases_doc["v"] == 1 and isinstance(cases_doc["about"], list), "notable-cases.json: version 1, with its rules")
check(len({c["name"] for c in cases}) == len(cases) and len({c["hex"] for c in cases}) == len(cases),
      "every case has its own name and its own aircraft")
check(all(isinstance(e, list) and len(e) == 4 and all(isinstance(x, str) for x in e) for e in listed.values()),
      "every listing is [category, kind, operator, type]")
check(set(listed) <= {c["hex"] for c in cases}, "every listed aircraft is used by a case")


def derive(c):
    """`expect` and `feed` for a case, from its inputs and the table alone."""
    flags = ((c.get("dbFlags") or 0) | parse_flags(c.get("flagString"))[0]) & G["hiddenMask"]
    e, code = listed.get(c["hex"]), c["typeCode"]
    rare = None
    if flags:
        pass
    elif e:
        rare = {"kind": "notable", "label": labels.NOTABLE_LABELS.get(e[0], "Notable aircraft"), "operator": e[2] or None}
    elif labels.military_operator(c["hex"]):
        rare = {"kind": "military", "label": labels.military_operator(c["hex"]), "operator": None}
    elif code in labels.NOTABLE_TYPES:
        rare = {"kind": "type", "label": labels.NOTABLE_TYPES[code], "operator": None}
    elif c["priorVisits"] == 0 and c["catalogueBigEnough"]:
        rare = {"kind": "first", "label": "Never seen here before", "operator": None}
    if rare:
        rare["private"] = rare["kind"] == "notable" and e[0] in private
        if rare["private"]:
            rare["group"] = None
        elif code in G["typeOverrides"]:
            rare["group"] = G["typeOverrides"][code]
        else:
            rare["group"] = {"notable": lambda: cats.get(e[0]), "military": lambda: G["military"],
                             "type": lambda: G["types"][code], "first": lambda: G["first"]}[rare["kind"]]()
    expect = {"hidden": flags != 0, "kind": rare and rare["kind"], "group": rare and rare["group"],
              "private": bool(rare and rare["private"])}
    expect["alerts"] = bool(rare and not expect["private"] and (expect["group"] is None or by_id[expect["group"]]["on"]))
    feed = {"hex": c["hex"], "source": "antenna", "dbFlags": flags,
            "type": {"code": code, "name": None, "desc": None},
            "sightings": {"total": c["priorVisits"] + 1, "nearby": 0},
            "notable": {"category": e[0], "label": labels.NOTABLE_LABELS.get(e[0], e[0])} if e and not flags else None,
            "rare": rare}
    return expect, feed


INPUTS = {"name", "hex", "typeCode", "dbFlags", "flagString", "priorVisits", "catalogueBigEnough", "expect", "feed"}
wrong_expect, wrong_feed, wrong_shape, disagree = [], [], [], []
for c in cases:
    if set(c) - INPUTS or not {"name", "hex", "typeCode", "priorVisits", "catalogueBigEnough", "expect", "feed"} <= set(c):
        wrong_shape.append(c.get("name"))
        continue
    expect, feed = derive(c)
    if c["expect"] != expect or list(c["expect"]) != ["hidden", "kind", "group", "private", "alerts"]:
        wrong_expect.append(c["name"])
    if c["feed"] != feed:
        wrong_feed.append(c["name"])
    # A case's feed record and its own expect, with nothing worked out again.
    x, f = c["expect"], c["feed"]
    rare = f.get("rare")
    ok = (f.get("hex") == c["hex"] and isinstance(f.get("dbFlags"), int) and (f["dbFlags"] & 12 != 0) == x["hidden"]
          and f["dbFlags"] & ~12 == 0 and "alerts" not in set(walk(f))
          and (rare is None) == (x["kind"] is None))
    if x["hidden"]:
        ok = ok and rare is None and f.get("notable") is None and not x["alerts"]
    if rare is not None:
        ok = ok and (set(rare) == {"kind", "label", "operator", "group", "private"} and rare["kind"] == x["kind"]
                     and rare["group"] == x["group"] and rare["private"] is x["private"]
                     and isinstance(rare["label"], str) and rare["label"])
    if x["private"]:
        ok = ok and x["group"] is None and not x["alerts"]
    if x["group"] is not None:
        ok = ok and x["group"] in by_id and x["alerts"] is by_id[x["group"]]["on"]
    if not ok:
        disagree.append(c["name"])
check(not wrong_shape, "every case has its inputs, an expect and a feed record: %s" % wrong_shape)
check(not wrong_expect, "every expect follows from the inputs and the table: %s" % wrong_expect)
check(not wrong_feed, "every feed record follows from the inputs and the table: %s" % wrong_feed)
check(not disagree, "every feed record agrees with its own expect (rare null when hidden, group and private equal, "
      "no alerts key): %s" % disagree)

by_name = {c["name"]: c for c in cases}


def expect_of(name):
    return (by_name.get(name) or {}).get("expect")


def E(hidden=False, kind=None, group=None, private=False, alerts=False):
    return {"hidden": hidden, "kind": kind, "group": group, "private": private, "alerts": alerts}


vc = by_name.get("VC25 in the US military block, not listed") or {}
check(vc.get("typeCode") == "VC25" and vc.get("hex") not in listed
      and labels.military_operator(vc.get("hex", "")) == "US military"
      and vc.get("expect") == E(kind="military", group="government"),
      "a VC25 in the US military block, not listed: reason military, group government, no alert")
for name, want in (
    ("LADD in a military block", E(hidden=True)),
    ("PIA with a rare type", E(hidden=True)),
    ("LADD listed in plane-alert-db", E(hidden=True)),
    ("LADD by the radar's flag, the database says clear", E(hidden=True)),
    ("flag 1 (military) alone is not hidden", E(kind="military", group="military_heavy", alerts=True)),
    ("flag 2 (interesting) alone is not hidden", E(kind="type", group="giants", alerts=True)),
    ("flag string 10 is military, not hidden", E(kind="military", group="military_heavy", alerts=True)),
    ("flag string 001 is PIA", E(hidden=True)),
    ("a malformed flag string counts as no flags", E(kind="military", group="military_heavy", alerts=True)),
    ("a display team", E(kind="notable", group="display_teams", alerts=True)),
    ("a government category", E(kind="notable", group="government")),
    ("C32 listed under USAF", E(kind="notable", group="government")),
    ("VC25 on a civil hex", E(kind="type", group="government")),
    ("VC25 listed in a private category", E(kind="notable", private=True)),
    ("private category: a well-known person", E(kind="notable", private=True)),
    ("private category: Oligarch", E(kind="notable", private=True)),
    ("private category: Dictator Alert", E(kind="notable", private=True)),
    ("an ungrouped category", E(kind="notable", alerts=True)),
    ("an unknown upstream category", E(kind="notable", alerts=True)),
    ("a plain military block", E(kind="military", group="military_heavy", alerts=True)),
    ("a giant type", E(kind="type", group="giants", alerts=True)),
    ("a first sighting", E(kind="first", group="first_seen", alerts=True)),
    ("a first sighting with a small catalogue", E()),
    ("an ordinary aircraft", E()),
):
    check(expect_of(name) == want, "case '%s' is there and says %s" % (name, {k: v for k, v in want.items() if v}))
check(by_name.get("C32 listed under USAF", {}).get("hex") in listed
      and listed.get(by_name.get("C32 listed under USAF", {}).get("hex"), [""])[0] == "USAF",
      "the C32 case is listed under USAF, and its type still puts it in government")
check(by_name["LADD listed in plane-alert-db"]["feed"]["notable"] is None
      and by_name["LADD listed in plane-alert-db"]["hex"] in listed,
      "a hidden aircraft that is listed carries no notable record on the feed")
check(by_name["private category: a well-known person"]["feed"]["rare"]
      == {"kind": "notable", "label": "Aircraft of a well-known person", "operator": None, "group": None, "private": True},
      "a private aircraft's feed record keeps its reason, marked private, with no name")
check({c["expect"]["kind"] for c in cases} == {None, "notable", "military", "type", "first"},
      "the cases reach every kind of reason")
check(any("flagString" in c and "dbFlags" in c for c in cases) and any("flagString" in c and "dbFlags" not in c for c in cases)
      and any("dbFlags" in c and "flagString" not in c for c in cases)
      and any("dbFlags" not in c and "flagString" not in c for c in cases),
      "flags come by the record, by the database, by both and by neither")

bad = []
for row in cases_doc["flagStrings"]:
    flags, error = parse_flags(row["s"])
    if row["flags"] != flags or row["hidden"] is not (flags & 12 != 0) or row.get("error", error) is not error:
        bad.append(row["s"])
check(not bad, "flagStrings: each value reads as it says: %s" % bad)
got = {json.dumps(r["s"]): r["flags"] for r in cases_doc["flagStrings"]}
check(got.get('"0001"') == 8 and got.get('"0010"') == 4 and got.get('"10"') == 1 and got.get('"001"') == 4
      and got.get('"00"') == 0, 'flagStrings: "0001" is 8, "0010" is 4, "10" is 1, "001" is 4, "00" is 0')
check(sum(1 for r in cases_doc["flagStrings"] if r.get("error") is True) >= 4
      and any(not isinstance(r["s"], str) for r in cases_doc["flagStrings"]),
      "flagStrings: malformed values, some not strings, read as 0 and count as errors")
bad = [r["name"] for r in cases_doc["shardEntries"] if entry_flags(r["entry"]) != r["flags"]]
check(not bad, "shardEntries: each database entry reads as it says: %s" % bad)
check(any(not isinstance(r["entry"], list) for r in cases_doc["shardEntries"])
      and any(isinstance(r["entry"], list) and len(r["entry"]) == 9 for r in cases_doc["shardEntries"])
      and any(isinstance(r["entry"], list) and r["entry"][:2] == [None, None] and r["flags"] == 4
              for r in cases_doc["shardEntries"]),
      "shardEntries: an entry that is not a list, a nine-string list, and a PIA row with nothing else known")

# ---- hidden-sample.json ---------------------------------------------------------

check(list(hidden_doc) == ["v", "source", "built", "rows", "ladd", "pia"] and hidden_doc["v"] == 1
      and hidden_doc["source"] == "tar1090-db" and isinstance(hidden_doc["built"], int)
      and isinstance(hidden_doc["rows"], int), "hidden-sample.json has the six keys of a radar's hidden list")
chunks = {}
for key in ("ladd", "pia"):
    s = hidden_doc[key]
    chunks[key] = [s[i:i + 6] for i in range(0, len(s), 6)]
    check(len(s) % 6 == 0 and chunks[key] == sorted(set(chunks[key])) and chunks[key]
          and all(PLACEHOLDER_HEX.match(h) for h in chunks[key]),
          "hidden-sample.json %s: sorted lower-case placeholder addresses, none twice" % key)
sample = cases_doc["hiddenSample"]
answers = {h: (8 if h in chunks["ladd"] else 0) | (4 if h in chunks["pia"] else 0) for h in sample["expect"]}
check(sample["file"] == "hidden-sample.json" and answers == sample["expect"]
      and set(chunks["ladd"]) | set(chunks["pia"]) <= set(sample["expect"]),
      "hiddenSample says what the sample answers for every address in it, and for some not in it")
check({8, 4, 12, 0} <= set(sample["expect"].values()), "the sample has LADD, PIA, both and neither")

# ---- watch-rules.json -----------------------------------------------------------

K = rules_doc["constants"]
check(rules_doc["v"] == 1 and len(rules_doc["cases"]) >= 40 and rules_doc["airports"]["RDU"] == [35.8776, -78.7875]
      and set(rules_doc["airports"]) == {"RDU", "QQA", "QQB", "QQG", "QQF"},
      "watch-rules.json: version 1, RDU and four made-up places, and the engines' cases")
check({k: K.get(k) for k in ("HIDDEN_MASK", "FLIGHT_LANDED_KEEP_S", "FLIGHT_CANCELLED_KEEP_S", "FLIGHT_LOST_KEEP_S",
                             "FLIGHT_UNMATCHED_KEEP_S")}
      == {"HIDDEN_MASK": 12, "FLIGHT_LANDED_KEEP_S": 3600, "FLIGHT_CANCELLED_KEEP_S": 86400, "FLIGHT_LOST_KEEP_S": 172800,
          "FLIGHT_UNMATCHED_KEEP_S": 302400} and K["HIDDEN_MASK"] == G["hiddenMask"],
      "its constants: the hidden mask is the table's; an hour, a day, two days, three and a half days")

MOMENTS = ["took_off", "heard", "near", "approach", "landed"]
STATES = {"waiting", "airborne", "estimated", "approach", "landed", "probably_landed", "lost"}
TARGET_KEYS = {"kind", "number", "date", "callsign", "hex", "reg", "typeCode", "group"}
MATCHED_KEYS = {"hex", "reg", "callsign", "origin", "destination", "state", "firstMatchedAt", "lastSeenAt", "landedAt"}


def well_formed(w):
    t, p, m = w.get("target", {}), w.get("place", {}), w.get("matched") or {}
    try:
        secret = base64.b64decode(w["secret"], validate=True)
    except (KeyError, ValueError):
        return False
    return (set(w) <= {"id", "created", "target", "role", "place", "moments", "showOnRadar", "secret", "note", "matched",
                          "schedule", "scheduleAlerts", "lookup"}
            and {"id", "created", "target", "place", "moments", "showOnRadar", "secret"} <= set(w)
            and re.fullmatch(r"[0-9A-F]{8}(-[0-9A-F]{4}){3}-[0-9A-F]{12}", w["id"]) is not None
            and isinstance(w["created"], int) and len(secret) == 32
            and set(t) <= TARGET_KEYS and t.get("kind") in ("flight", "aircraft", "type", "group")
            and (("role" in w) == (t["kind"] == "flight")) and w.get("role") in (None, "on_it", "meeting", "following")
            and set(p) <= {"kind", "unit", "name", "lat", "lon"} and p.get("kind") in ("radar", "me", "saved", "open")
            and w["moments"] == [x for x in MOMENTS if x in w["moments"]]
            and w["showOnRadar"] is (t["kind"] == "flight" and w.get("role") in ("on_it", "meeting"))
            and set(m) <= MATCHED_KEYS and m.get("state") in STATES | {None}
            and all(isinstance(m[k], int) for k in ("firstMatchedAt", "lastSeenAt", "landedAt") if k in m)
            and None not in set(walk({k: v for k, v in w.items()})))


def midnight(date):
    """00:00 UTC of a YYYY-MM-DD date, or None when it is not one."""
    if not isinstance(date, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return None
    try:
        y, m, d = (int(x) for x in date.split("-"))
        datetime.date(y, m, d)
    except ValueError:
        return None
    return calendar.timegm((y, m, d, 0, 0, 0))


def expires_at(w):
    if w["target"]["kind"] != "flight":
        return None
    m = w.get("matched") or {}
    if m.get("landedAt") is not None:
        return m["landedAt"] + K["FLIGHT_LANDED_KEEP_S"]
    s = w.get("schedule") or {}
    if s.get("status") == "cancelled" and (s.get("from") or {}).get("sched") is not None:
        return s["from"]["sched"] + K["FLIGHT_CANCELLED_KEEP_S"]
    to = s.get("to") or {}
    arr = to.get("revised", to.get("sched"))
    if s.get("status") == "arrived" and arr is not None:
        return arr + K["FLIGHT_LANDED_KEEP_S"]
    seen = m.get("lastSeenAt", m.get("firstMatchedAt"))
    if seen is not None:
        return seen + K["FLIGHT_LOST_KEEP_S"]
    start = midnight(w["target"].get("date"))
    if start is None:
        start = w["created"] - w["created"] % 86400
    return start + K["FLIGHT_UNMATCHED_KEEP_S"]


expiry = rules_doc["expiry"]
check(len({e["name"] for e in expiry}) == len(expiry) and len({e["watch"]["id"] for e in expiry}) == len(expiry),
      "expiry: every case has its own name and watch")
bad = [e["name"] for e in expiry if not well_formed(e["watch"])]
check(not bad, "expiry: every watch is a whole record as the app's file holds it: %s" % bad)
bad = [e["name"] for e in expiry
       if list(e["expect"]) != ["expiresAt", "expired"] or e["expect"]["expiresAt"] != expires_at(e["watch"])
       or e["expect"]["expired"] is not (expires_at(e["watch"]) is not None and e["now"] >= expires_at(e["watch"]))]
check(not bad, "expiry: every expect follows from docs/watch-rules.md section 8: %s" % bad)
kinds = {e["watch"]["target"]["kind"]: e["expect"]["expiresAt"] for e in expiry}
check(set(kinds) == {"flight", "aircraft", "type", "group"} and kinds["aircraft"] is None and kinds["type"] is None
      and kinds["group"] is None, "expiry: a flight, a tail, a type and a group; only the flight ends")
flights = [e for e in expiry if e["watch"]["target"]["kind"] == "flight"]


def some(test):
    return [e for e in flights if test(e["watch"].get("matched") or {}, e)]


landed = some(lambda m, e: "landedAt" in m)
lost = some(lambda m, e: "landedAt" not in m and "lastSeenAt" in m)
unmatched = some(lambda m, e: not ({"landedAt", "lastSeenAt", "firstMatchedAt"} & set(m)))
for name, group in (("landed", landed), ("matched and never landed", lost), ("never matched", unmatched)):
    check({e["expect"]["expired"] for e in group} == {True, False}
          and any(e["now"] == e["expect"]["expiresAt"] and e["expect"]["expired"] for e in group)
          and any(e["now"] == e["expect"]["expiresAt"] - 1 and not e["expect"]["expired"] for e in group),
          "expiry: a flight that %s is tried before, at and after its last second" % name)
check(any(e["expect"]["expiresAt"] == midnight("2026-01-10") + 3 * 86400 + 12 * 3600 == 1768305600 for e in unmatched),
      "expiry: a flight for 2026-01-10 that never matched ends at 12:00 UTC on 2026-01-13")
check(any(midnight(e["watch"]["target"].get("date")) is None for e in unmatched),
      "expiry: a flight with no readable date is covered")

refuse = rules_doc["refuse"]


def refusal(target, a):
    """docs/watch-rules.md section 2."""
    if a is not None:
        if (a.get("dbFlags") or 0) & K["HIDDEN_MASK"]:
            return "hidden"
        if (a.get("rare") or {}).get("private") is True or (a.get("notable") or {}).get("category") in private:
            return "private_category"
    if target["kind"] == "group" and target.get("group") not in ids:
        return "unknown_group"
    return None


check(len({r["name"] for r in refuse}) == len(refuse), "refuse: every case has its own name")
check(all(list(r) == ["name", "target", "aircraft", "expect"] and set(r["target"]) <= TARGET_KEYS
          and r["target"].get("kind") in ("flight", "aircraft", "type", "group") for r in refuse),
      "refuse: every case is a target, an aircraft or none, and an answer")
bad = [r["name"] for r in refuse if r["expect"] != refusal(r["target"], r["aircraft"])]
check(not bad, "refuse: every expect follows from docs/watch-rules.md section 2: %s" % bad)
check({r["expect"] for r in refuse} == {"hidden", "private_category", "unknown_group", None},
      "refuse: hidden, private category, unknown group, and allowed")
check("alerts" not in set(walk(refuse)), "refuse: no aircraft record has an alerts key")


def rare_of(r):
    return (r["aircraft"] or {}).get("rare") or {}


def category_of(r):
    return ((r["aircraft"] or {}).get("notable") or {}).get("category")


check(any(rare_of(r).get("group") == "government" and r["target"]["kind"] == "aircraft" and r["expect"] is None
          and category_of(r) in cats for r in refuse),
      "refuse: a government aircraft watched by tail is not refused")
check(any(category_of(r) in ungrouped and rare_of(r).get("kind") == "notable" and rare_of(r).get("group") is None
          and r["expect"] is None for r in refuse), "refuse: an ungrouped aircraft is not refused")
old = [r for r in refuse if r["aircraft"] is not None and "dbFlags" not in r["aircraft"]
       and "private" not in rare_of(r) and "group" not in rare_of(r)]
check(any(category_of(r) in private and r["expect"] == "private_category" for r in old),
      "refuse: an older radar's record is refused from notable.category alone")
check(any(category_of(r) not in private and r["expect"] is None for r in old),
      "refuse: an older radar's record in no private category is allowed")
check(any(rare_of(r).get("private") is True and r["expect"] == "private_category" for r in refuse),
      "refuse: rare.private true is refused")
check(any((r["aircraft"] or {}).get("dbFlags") == 8 and rare_of(r).get("private") is True and r["expect"] == "hidden"
          for r in refuse), "refuse: hidden is the answer when an aircraft is hidden and private")
check(any((r["aircraft"] or {}).get("dbFlags") == 3 and r["expect"] is None for r in refuse),
      "refuse: flags 1 and 2 do not refuse")
check(any((r["aircraft"] or {}).get("source") == "network" and r["expect"] == "hidden" for r in refuse),
      "refuse: a hidden network aircraft is refused")
check(any(r["target"] == {"kind": "group", "group": "government"} and r["expect"] is None for r in refuse)
      and any(r["target"]["kind"] == "group" and r["target"].get("group") not in ids + [None]
              and r["expect"] == "unknown_group" for r in refuse),
      "refuse: a known group is allowed, government included; an unknown id is not")

# ---- the spec ---------------------------------------------------------------------

spec = (ROOT / "docs" / "watch-rules.md").read_text(encoding="utf-8")
check(all(("`%s`" % k) in spec for k in K), "docs/watch-rules.md names every pinned constant")
check(all(re.search(r"`%s` \| %s\b" % (k, format(v, ",")), spec) for k, v in K.items()),
      "docs/watch-rules.md gives each pinned constant the fixture's value")
check(all(("## %d. " % n) in spec for n in range(1, 10)), "docs/watch-rules.md has its nine sections")
check(all(w in spec for w in ("private_category", "unknown_group", "tests/fixtures/notable-cases.json",
                              "tests/fixtures/hidden-sample.json", "tests/fixtures/watch-rules.json")),
      "docs/watch-rules.md names the refusals and the three fixtures")
check(all(("`%s`" % s) in spec for s in STATES) and all(("`%s`" % m) in spec for m in MOMENTS),
      "docs/watch-rules.md names every state and every moment")

print("notable groups data checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
