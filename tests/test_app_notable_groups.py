#!/usr/bin/env python3
"""The app reads the radar's notable groups and hidden flags (#155, #152, #151).

The core feed (/api/aircraft) now says, for each aircraft, the aircraft
database's flags (`dbFlags`: 4 a privacy address, 8 the FAA's limited-data
list; either hides the aircraft), its listing (`notable.category`), and with
its notable reason the group it belongs to and whether the category is a
private one (`rare.group`, `rare.private`). The app decodes them, still
decodes an older radar's records without them, shows the group on the
details' Notable row, and credits where the flags come from.

The first part reads the app's Swift. Where swiftc is installed the second
compiles the real Aircraft.swift, NotableGroups.swift and WatchRules.swift
for the Mac and runs them over every ready-made feed record in
tests/fixtures/notable-cases.json (the fixture the radar's Python and its
page are held to as well) and over the app's own copy of the group table.

Run: python3 tests/test_app_notable_groups.py
"""
import json
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
MODELS = IOS / "StratoScan/Models"
CASES = ROOT / "tests/fixtures/notable-cases.json"
RULES = ROOT / "tests/fixtures/watch-rules.json"
TABLE = ROOT / "shared/notable-groups.json"
DATASET = IOS / "StratoScan/App/Assets.xcassets/NotableGroups.dataset"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def body(text, start):
    """From `start` to the end of its braces; empty when it isn't there."""
    i = text.find(start)
    if i < 0:
        return ""
    j = text.index("{", i)
    depth = 0
    for k in range(j, len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


cases = json.loads(CASES.read_text())
table = json.loads(TABLE.read_text())
by_id = {g["id"]: g for g in table["groups"]}

# ---- the app's copy of the table -------------------------------------------------------------
check((DATASET / "notable-groups.json").read_bytes() == TABLE.read_bytes(),
      "the app's copy of the group table is shared/notable-groups.json, byte for byte")
contents = json.loads((DATASET / "Contents.json").read_text())
check([d.get("filename") for d in contents.get("data", [])] == ["notable-groups.json"], "and its data set names that file")
ng = code((MODELS / "NotableGroups.swift").read_text())
check('NSDataAsset(name: "NotableGroups").flatMap { parse($0.data) } ?? .empty' in ng,
      "read from the data set NotableGroups; with none, nothing is grouped")

# ---- decoded from the feed --------------------------------------------------------------------
air = code((IOS / "Shared/Aircraft.swift").read_text())
rare = body(air, "struct FeedRare: Decodable")
check("let group: String?" in rare and "let isPrivate: Bool?" in rare and 'case isPrivate = "private"' in rare,
      "FeedRare reads the group and the private mark")
check("try? c.decodeIfPresent(String.self, forKey: .group)" in rare and "try? c.decodeIfPresent(Bool.self, forKey: .isPrivate)" in rare,
      "each as an extra: one that does not parse costs only itself")
raw_air = body(air, "struct RawAircraft: Decodable")
check("let dbFlags: Int?" in raw_air and "let notable: FeedNotable?" in raw_air
      and "struct FeedNotable: Decodable { let category: String?; let label: String? }" in air,
      "RawAircraft reads dbFlags and the listing")
check("dbFlags = (try? c.decodeIfPresent(Int.self, forKey: .dbFlags)) ?? nil" in raw_air
      and "notable = try? c.decodeIfPresent(FeedNotable.self, forKey: .notable)" in raw_air,
      "neither can cost the aircraft")
check('"alerts"' not in air and "alerts" not in rare, "the feed carries no alerts key, and the app reads none")
check("import Foundation" in air and "import UIKit" not in air and "import SwiftUI" not in air,
      "Aircraft.swift stays Foundation only: the Watch app and the widgets compile it too")

# ---- carried on the aircraft, and shown --------------------------------------------------------
ps = code((MODELS / "PlaneState.swift").read_text())
check("notable = n.raw.notable" in body(ps, "private func applyLabels(") and "var notable: FeedNotable?" in ps,
      "an aircraft keeps its listing")
detail = code((IOS / "StratoScan/Views/AircraftDetailView.swift").read_text())
grid = body(detail, "private func grid(_ p: PlaneState)")
check("NotableGroups.shared.group(rare: r, notable: p.notable)?.label" in grid and 'rows.append(("Notable", why))' in grid
      and grid.count('rows.append(("Notable"') == 1,
      "the details' Notable row says the group")
check("g != r.label" in grid, "unless it would only say the reason again (Never seen here before)")
check("NotablePeople.shared.name(for: p.hex)" in grid, "and still the well-known name, at home only, as before")

# ---- the credit --------------------------------------------------------------------------------
credits = (IOS / "StratoScan/Views/CreditsView.swift").read_text()
check('credit("Privacy flags (FAA LADD and PIA): ADS-B Exchange, via tar1090-db",' in credits
      and "No licence stated." in credits,
      "About & credits names where the privacy flags come from, and that no licence is stated")
check("Aircraft types and registrations: Mictronics aircraft database via tar1090-db (ODC-By 1.0)" in credits
      and credits.index("Aircraft types and registrations") < credits.index("Privacy flags (FAA LADD and PIA)"),
      "beside the database's own credit, which stays")

# ---- the fixture is the one the other languages use ---------------------------------------------
check(len(cases["cases"]) >= 30 and all({"expect", "feed"} <= set(c) for c in cases["cases"]),
      "the shared cases are there, each with its feed record (%d)" % len(cases["cases"]))
check(not any("alerts" in json.dumps(c["feed"]) for c in cases["cases"]), "no feed record has an alerts key")

# ---- compiled -----------------------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    # Older radars and plain readsb: none of the new keys, or a wrong one.
    OLD = [
        ("plain readsb", {"hex": "a00001", "flight": "DAL123  ", "type": "adsb_icao", "alt_baro": 35000, "lat": 35.8776, "lon": -78.7875}),
        ("an older core feed", {"hex": "a00002", "source": "antenna", "type": {"code": "EXTR", "name": None, "desc": None},
                                "rare": {"kind": "notable", "label": "Aerobatic display team", "operator": None},
                                "notable": {"category": "Aerobatic Teams", "label": "Aerobatic display team"},
                                "sightings": {"total": 3, "nearby": 0}}),
        ("an older core feed, nothing notable", {"hex": "a00003", "source": "antenna", "rare": None, "notable": None}),
        ("flags null", {"hex": "a00004", "dbFlags": None}),
        ("flags as text", {"hex": "a00005", "dbFlags": "8"}),
        ("flags not whole", {"hex": "a00006", "dbFlags": 8.5}),
        ("a group that is not text", {"hex": "a00007", "rare": {"kind": "type", "label": "Airbus A380", "operator": None, "group": 7, "private": "no"}}),
        ("a listing that is not an object", {"hex": "a00008", "notable": "Bizjets"}),
        ("readsb's own flags, as on the network's aircraft", {"hex": "a00009", "dbFlags": 9, "flight": "N12345"}),
    ]
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "old.json").write_text(json.dumps([o for _, o in OLD]))
    (work / "feeds.json").write_text(json.dumps([c["feed"] for c in cases["cases"]]))
    (work / "main.swift").write_text(r'''import Foundation

let args = CommandLine.arguments
func read(_ i: Int) -> Data { try! Data(contentsOf: URL(fileURLWithPath: args[i])) }
func emit(_ o: [String: Any]) {
    print(String(data: try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), encoding: .utf8)!)
}
func j(_ v: Any?) -> Any { v ?? NSNull() }

guard let app = NotableGroups.parse(read(1)), let shared = NotableGroups.parse(read(2)) else {
    emit(["t": "table", "parsed": false]); exit(0)
}
emit(["t": "table", "parsed": true, "same": app == shared, "hiddenMask": app.hiddenMask, "rulesMask": WatchRules.hiddenMask,
      "labels": Dictionary(uniqueKeysWithValues: app.groups.map { ($0.id, app.label(for: $0.id) ?? "") }),
      "nm": Dictionary(uniqueKeysWithValues: app.groups.map { ($0.id, $0.nm) }),
      "on": Dictionary(uniqueKeysWithValues: app.groups.map { ($0.id, $0.on) }),
      "order": app.groups.map(\.id), "private": app.privateCategories, "military": app.military, "first": app.first,
      "categories": app.categories, "types": app.types, "typeOverrides": app.typeOverrides, "ungrouped": app.ungrouped,
      "unknownLabel": j(app.label(for: "no_such_group")), "nilLabel": j(app.label(for: nil)),
      "junk": NotableGroups.parse(Data("{}".utf8)) == nil && NotableGroups.parse(Data()) == nil,
      "empty": NotableGroups.empty.groups.isEmpty && NotableGroups.empty.hiddenMask == WatchRules.hiddenMask
          && !NotableGroups.empty.isPrivate(category: "Bizjets")])

func show(_ t: String, _ i: Int, _ a: RawAircraft?) {
    guard let a else { emit(["t": t, "i": i, "decoded": false]); return }
    // the same aircraft as an older radar would send it: no group, no mark
    let bare = a.rare.map { FeedRare(kind: $0.kind, label: $0.label, operatorName: $0.operatorName) }
    emit(["t": t, "i": i, "decoded": true, "hex": a.hex, "dbFlags": j(a.dbFlags), "hidden": WatchRules.isHidden(dbFlags: a.dbFlags),
          "source": j(a.source), "typeCode": j(a.feedType?.code), "total": j(a.sightings?.total),
          "rare": a.rare.map { ["kind": $0.kind, "label": $0.label, "operator": j($0.operatorName), "group": j($0.group), "private": j($0.isPrivate)] as [String: Any] } ?? NSNull(),
          "notable": a.notable.map { ["category": j($0.category), "label": j($0.label)] as [String: Any] } ?? NSNull(),
          "shown": j(app.group(rare: a.rare, notable: a.notable)?.label),
          "shownOld": j(app.group(rare: bare, notable: a.notable)?.label),
          "refusal": j(WatchRules.refusal(target: .init(kind: .aircraft, hex: a.hex), aircraft: a, groups: app)?.rawValue)])
}
struct Lossy: Decodable { let a: RawAircraft?; init(from d: Decoder) throws { a = try? RawAircraft(from: d) } }
for (i, e) in (try! JSONDecoder().decode([Lossy].self, from: read(3))).enumerated() { show("feed", i, e.a) }
for (i, e) in (try! JSONDecoder().decode([Lossy].self, from: read(4))).enumerated() { show("old", i, e.a) }
// a whole answer, as the app reads one
let whole = Data("{\"now\":1768046400,\"aircraft\":".utf8) + read(3) + Data("}".utf8)
emit(["t": "answer", "count": (try? JSONDecoder().decode(AircraftFeedResponse.self, from: whole))?.aircraft.count ?? -1])
''')
    sources = [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift"), str(MODELS / "NotableGroups.swift"),
               str(MODELS / "WatchRules.swift"), str(MODELS / "Watch.swift")]
    built = subprocess.run([swiftc, *sources, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "the feed's types and the table compile for the Mac" + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(DATASET / "notable-groups.json"), str(TABLE), str(work / "feeds.json"), str(work / "old.json")],
                             capture_output=True, text=True)
        check(ran.returncode == 0, "and run" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        rows = [json.loads(line) for line in ran.stdout.splitlines() if line.startswith("{")]

        t = next((r for r in rows if r["t"] == "table"), {})
        check(t.get("parsed") is True and t.get("same") is True, "NotableGroups.parse reads the app's copy, the same as the shared table")
        check(t.get("order") == [g["id"] for g in table["groups"]] and len(t.get("order", [])) == 10, "ten groups, in the table's order")
        for g in table["groups"]:
            check(t.get("labels", {}).get(g["id"]) == g["label"] != "" and t.get("nm", {}).get(g["id"]) == g["nm"]
                  and t.get("on", {}).get(g["id"]) is g["on"],
                  "group %s: %s, %s nm, %s" % (g["id"], g["label"], g["nm"], "on" if g["on"] else "off"))
        check(t.get("labels", {}).get("military_heavy") == "Military heavies and bombers" and t.get("on", {}).get("government") is False,
              "the military label is as decided, and government is off")
        check(t.get("hiddenMask") == t.get("rulesMask") == table["hiddenMask"] == 12, "WatchRules.hiddenMask equals the table's (12)")
        check(t.get("private") == table["private"] and len(table["private"]) == 9, "the private list is the nine categories")
        check(all(t.get(k) == table[k] for k in ("categories", "types", "typeOverrides", "ungrouped", "military", "first")),
              "categories, types, overrides and the rest read whole")
        check(t.get("unknownLabel") is None and t.get("nilLabel") is None, "an unknown group id has no label")
        check(t.get("junk") is True and t.get("empty") is True, "a table that does not parse is none; the empty one groups nothing and keeps the mask")

        feeds = {r["i"]: r for r in rows if r["t"] == "feed"}
        check(len(feeds) == len(cases["cases"]), "every feed record was tried (%d)" % len(feeds))
        for i, case in enumerate(cases["cases"]):
            r, feed, want = feeds.get(i, {}), case["feed"], case["expect"]
            name = case["name"]
            if not r.get("decoded"):
                check(False, "decodes: " + name)
                continue
            fr, fn = feed.get("rare"), feed.get("notable")
            check(r["hex"] == feed["hex"] and r["dbFlags"] == feed["dbFlags"] and r["source"] == feed.get("source")
                  and r["typeCode"] == (feed.get("type") or {}).get("code") and r["total"] == (feed.get("sightings") or {}).get("total"),
                  "decodes: %s (flags %s)" % (name, r["dbFlags"]))
            check(r["rare"] == (None if fr is None else {k: fr.get(k) for k in ("kind", "label", "operator", "group", "private")}),
                  "        its reason, group and private mark: %s" % json.dumps(r["rare"]))
            check(r["notable"] == (None if fn is None else {"category": fn.get("category"), "label": fn.get("label")}),
                  "        its listing: %s" % json.dumps(r["notable"]))
            check(r["hidden"] is want["hidden"], "        hidden: %s" % r["hidden"])
            got_rare = r["rare"] or {}
            check(got_rare.get("kind") == want["kind"] and got_rare.get("group") == want["group"]
                  and bool(got_rare.get("private")) is want["private"],
                  "        and they are the case's own answer (kind %s, group %s, private %s)" % (want["kind"], want["group"], want["private"]))
            # what the app works out from it by the table's one line
            alerts = want["kind"] is not None and not want["private"] and (want["group"] is None or by_id[want["group"]]["on"])
            check(alerts is want["alerts"], "        alerts follows from the group and the mark by the table (%s)" % alerts)
            check(r["shown"] == (by_id[want["group"]]["label"] if want["group"] and not want["private"] else None),
                  "        the details show the group: %s" % r["shown"])
            category = (fn or {}).get("category")
            old = None if category in table["private"] or (fr or {}).get("kind") != "notable" else table["categories"].get(category)
            check(r["shownOld"] == (by_id[old]["label"] if old else None),
                  "        from a radar older than the groups: %s" % r["shownOld"])
            refusal = "hidden" if want["hidden"] else "private_category" if want["private"] else None
            check(r["refusal"] == refusal, "        watched by tail: %s" % (r["refusal"] or "allowed"))
        kinds = {c["expect"]["kind"] for c in cases["cases"]}
        check(kinds == {None, "notable", "military", "type", "first"}, "the cases cover every kind of reason")
        check(any(c["expect"]["group"] == "government" and c["feed"]["rare"]["kind"] == "military" for c in cases["cases"] if c["feed"]["rare"]),
              "a VC-25 in a military block grouped as government among them")

        old = {r["i"]: r for r in rows if r["t"] == "old"}
        for i, (name, rec) in enumerate(OLD):
            r = old.get(i, {})
            check(r.get("decoded") is True and r.get("hex") == rec["hex"], "still decodes: " + name)
        check(all(old.get(i, {}).get("dbFlags", "?") is None and old[i]["hidden"] is False for i in range(6)),
              "no flags, null, text or a fraction: no flags, and nothing hidden")
        check(old.get(1, {}).get("rare") == {"kind": "notable", "label": "Aerobatic display team", "operator": None, "group": None, "private": None}
              and old[1]["notable"] == {"category": "Aerobatic Teams", "label": "Aerobatic display team"}
              and old[1]["shown"] == "Display teams" and old[1]["total"] == 3,
              "an older core feed's reason has no group or mark; the group shown comes from its listing")
        check(old.get(6, {}).get("rare") == {"kind": "type", "label": "Airbus A380", "operator": None, "group": None, "private": None},
              "a group or mark of the wrong kind costs only itself")
        check(old.get(7, {}).get("notable", "?") is None, "a listing of the wrong kind costs only itself")
        check(old.get(8, {}).get("dbFlags") == 9 and old[8]["hidden"] is True and old[8]["refusal"] == "hidden",
              "flags 9 (military and LADD) hide the aircraft")
        check(next((r["count"] for r in rows if r["t"] == "answer"), -1) == len(cases["cases"]),
              "a whole answer of these records decodes as the app reads one")
    shutil.rmtree(work, ignore_errors=True)

print("app notable-groups checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
