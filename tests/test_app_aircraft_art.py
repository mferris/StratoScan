#!/usr/bin/env python3
"""The app's pictures of an aircraft when planespotters has no photo of it (#216).

The details show, in order: the photo of this aircraft from planespotters.net;
else a picture of its TYPE from the shared table (shared/type-photos.json),
badged "Type photo" and credited as the type, not this aircraft; else an
outline drawn for its kind (shared/aircraft-outlines.json). Each has a
VoiceOver label. Both tables reach the app as Assets.xcassets/AircraftArt.dataset,
written by scripts/aircraft-art.py.

The first part reads the Swift. Where swiftc is installed the second part
compiles the shared Aircraft.swift for the Mac with a main.swift of its own and
runs aircraftKind() on every case of tests/fixtures/aircraft-kinds.json (the
radar's screen is held to the same cases), reads the app's copy of the art,
reads every outline's path, and decodes the ADS-B category.

Run: python3 tests/test_app_aircraft_art.py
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
DATASET = IOS / "StratoScan/App/Assets.xcassets/AircraftArt.dataset/aircraft-art.json"
CASES = ROOT / "tests/fixtures/aircraft-kinds.json"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


detail = code((IOS / "StratoScan/Views/AircraftDetailView.swift").read_text())
plane = code((IOS / "StratoScan/Models/PlaneState.swift").read_text())
types = code((IOS / "StratoScan/Networking/AircraftTypeClient.swift").read_text())
vm = code((IOS / "StratoScan/ViewModels/RadarViewModel.swift").read_text())
credits = code((IOS / "StratoScan/Views/CreditsView.swift").read_text())
aircraft = code((IOS / "Shared/Aircraft.swift").read_text())

# ---- the details --------------------------------------------------------------------------------
pv = detail[detail.index("private func photoView("):detail.index("private func spottersPhoto(")]
check(pv.index("spottersPhoto(") < pv.index("typePhotoView(") < pv.index("outlineView("),
      "planespotters first, then the type photo, then the drawn outline")
check("photo.map { !$0.found } == true ? entry : nil" in pv, "the type photo is asked for only once planespotters has none")
check("AircraftArt.shared.typePhoto(code: p?.typeCode)" in pv, "the type photo is found by the ICAO type code")
check('NSDataAsset(name: "AircraftArt")' in detail and "static let shared: AircraftArt" in detail,
      "the art is read once from the app's own dataset")
check('"Type photo"' in detail, "the type photo carries a Type photo badge")
check('"\\(e.title) · type photo, not this aircraft · Photo: \\(e.artist) · Wikimedia Commons"' in detail
      and "Link(credit, destination: page)" in detail, "its credit names the type and the photographer, linked to the Commons page")
tpv = detail[detail.index("private func typePhotoView("):detail.index("private func outlineView(")]
check("if let licence = e.licenceLink {" in tpv and "Link(e.licenceWords, destination: licence)" in tpv
      and "Text(e.licenceWords)" in tpv, "the licence is its own link, to the licence's page; plain text when it has none fit to link")
check("var licenceLink: URL? { AircraftArt.licenceLink(licenceUrl) }" in aircraft
      and '"creativecommons.org", "commons.wikimedia.org"' in aircraft
      and '"www.nationalarchives.gov.uk", "nationalarchives.gov.uk"' in aircraft
      and 'c.scheme?.lowercased() == "https"' in aircraft, "a licence link is https on the licence hosts only")
check('"Contains public sector information licensed under the Open Government Licence v1.0"' in aircraft
      and 'licence.hasPrefix("OGL") ? oglStatement : licence' in aircraft, "an OGL picture carries the OGL statement")
check('"Type photo of \\(Self.article(e.title)) \\(e.title), not this aircraft. Photo by \\(e.artist), \\(e.licenceWords)."' in detail,
      "VoiceOver says it is a type photo, not this aircraft, and whose")
check('"Drawing of \\(Self.article(said)) \\(said). No photo of this aircraft or its type."' in detail,
      "VoiceOver says the outline is a drawing")
check('"Photo of this aircraft by \\(' in detail, "the planespotters photo is labelled too")
check('"\\(p?.typeLabel ?? kindLabel) · drawing (no photo)"' in detail, "the outline's caption says it is a drawing")
check(detail.count(".accessibilityElement(children: .ignore)") >= 3 and detail.count(".accessibilityAddTraits(.isImage)") >= 3,
      "all three are one image each to VoiceOver")
check("scaledToFit()" in detail[detail.index("private func typePhotoView("):detail.index("private func outlineView(")],
      "the type photo is shown whole, never cropped")
lt = detail[detail.index("private func loadTypePhoto("):detail.index("private struct Answer")]
check("cachePolicy: .returnCacheDataElseLoad" in lt and "URLSession.bounded.data(for: req)" in lt and "timeoutInterval: 10" in lt,
      "its picture comes through the bounded session, from the URL cache when it has it")
check('static let userAgent = "StratoScan/1.0 (iOS app; +https://github.com/mferris/StratoScan)"' in detail
      and lt.count("Self.userAgent") == 1, "with the app's descriptive User-Agent")
check("Self.typeImages[e.thumb] = img" in lt and "Self.typeImages.count >= 64" in lt, "and kept in memory, a bounded number")

# ---- the plane's type -----------------------------------------------------------------------------
check(all(f in plane for f in ("var typeCode: String?", "var typeDesc: String?", "var wtc: String?", "var category: String?",
                               "var isMilitary = false")), "a plane keeps its type code, description, wake class, category and military")
check("if let typeCode, let k = AircraftArt.shared.marks.kinds[typeCode] { return k }" in plane, "a type code in the table settles its kind, as on the page")
check("n.airlineIcao == nil ? AirlineTable.privateLabel : AirlineTable.otherLabel" in plane, "a company's callsign that is no known airline's is another operator's")
check("cs != a.hex.uppercased()" in (IOS / "StratoScan/Models/NormalizedAircraft.swift").read_text(), "an address shown for want of a callsign is not a company's")
radar = (IOS / "StratoScan/Views/RadarView.swift").read_text()
check("let mark = Self.mark(isEstimate(p) ? .unknown : p.markKind)" in radar and "turns: kind != .balloon" in radar, "the map draws each aircraft's kind")
check("aircraftKind(desc: typeDesc, wtc: wtc, category: category, typeCode: typeCode, military: isMilitary)" in plane,
      "and its kind is the shared rule")
check("AircraftArt.typeCode(n.raw.feedType?.code)" in plane and "n.raw.category" in plane, "from the core feed")
check(vm.count("if p.typeCode == nil { p.typeCode = AircraftArt.typeCode(item.extra.t) }") == 2,
      "a network aircraft's type code from its \"t\", in the view and when followed")
check("typeClient.lookupTypeInfo(hex: hex)" in vm and "p.typeDesc = d" in vm and "p.wtc = w" in vm,
      "from the radar's own type database on plain aircraft.json")
check("desc: row?.desc, wtc: row?.wtc" in types and "entry[1]" in types and "entry[2]" in types,
      "the type database keeps each type's description and wake class")
check("arr.count >= 2" in types, "a row cut short after the type code still gives the code")
check('case squawk, vrate, band, rare, sightings, dbFlags, notable, category' in aircraft
      and '#"^[A-D][0-7]$"#' in aircraft, "the ADS-B category is decoded, and only one of its shape")

# ---- credits --------------------------------------------------------------------------------------
check('credit("Type photos from Wikimedia Commons"' in credits and "each is credited where it is shown" in credits,
      "Credits name Wikimedia Commons")

# ---- compiled -------------------------------------------------------------------------------------
swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    cases = json.loads(CASES.read_text())
    art = json.loads(DATASET.read_text())
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "cases.json").write_text(json.dumps(cases))
    feeds = [
        {"hex": "a00001", "category": "A3", "type": {"code": "B738", "name": "Boeing 737-800", "desc": "L2J"}},
        {"hex": "a00002", "category": "a3"},
        {"hex": "a00003", "category": "E1"},
        {"hex": "a00004", "category": 3},
        {"hex": "a00005"},
        {"hex": "a00006", "category": "B6", "type": {"code": "DRON", "name": None, "desc": "D0-", "wtc": "L"}},
    ]
    (work / "feeds.json").write_text(json.dumps(feeds))
    (work / "main.swift").write_text(r'''import Foundation

let args = CommandLine.arguments
func read(_ i: Int) -> Data { try! Data(contentsOf: URL(fileURLWithPath: args[i])) }
func emit(_ o: [String: Any]) {
    print(String(data: try! JSONSerialization.data(withJSONObject: o, options: [.sortedKeys]), encoding: .utf8)!)
}
func j(_ v: Any?) -> Any { v ?? NSNull() }

struct Case: Decodable {
    struct In: Decodable { let desc: String?; let wtc: String?; let category: String?; let typeCode: String?; let military: Bool }
    let row: Int; let `in`: In; let kind: String
}
for (i, c) in (try! JSONDecoder().decode([Case].self, from: read(1))).enumerated() {
    let k = aircraftKind(desc: c.in.desc, wtc: c.in.wtc, category: c.in.category, typeCode: c.in.typeCode, military: c.in.military)
    emit(["t": "case", "i": i, "kind": k.rawValue])
}
emit(["t": "kinds", "all": AircraftKind.allCases.map(\.rawValue)])

guard let art = AircraftArt.parse(read(2)) else { emit(["t": "art", "parsed": false]); exit(0) }
var outlines: [String: Any] = [:]
for k in AircraftKind.allCases {
    let o = art.outline(k)
    let steps = o.flatMap { AircraftArt.steps($0.path) } ?? []
    outlines[k.rawValue] = ["label": j(o?.label), "steps": steps.count,
                            "moves": steps.filter { if case .move = $0 { return true }; return false }.count,
                            "closes": steps.filter { $0 == .close }.count]
}
let c172 = art.typePhoto(code: "c172")
emit(["t": "marks", "sizes": art.marks.sizes, "types": art.marks.kinds.mapValues(\.rawValue), "kinds": [
    art.markKind(.businessJet, typeCode: nil, airline: "DAL"), art.markKind(.unknown, typeCode: nil, airline: "DAL"),
    art.markKind(.businessJet, typeCode: nil, airline: "EJA"), art.markKind(.businessJet, typeCode: "C56X", airline: "DAL"),
    art.markKind(.businessJet, typeCode: nil, airline: nil), art.markKind(.turboprop, typeCode: nil, airline: "DAL")].map(\.rawValue),
    "old": AircraftArt.parse(Data("{\"outlines\":{}}".utf8))?.marks.sizes.isEmpty == true])
emit(["t": "art", "parsed": true, "outlines": outlines, "types": art.typePhotos.types.count,
      "codes": art.typePhotos.types.keys.filter { art.typePhoto(code: $0) != nil }.count,
      "c172": j(c172?.thumb), "nil": art.typePhoto(code: nil) == nil, "junk": art.typePhoto(code: "C1 72") == nil,
      "badPath": AircraftArt.steps("M 1 2 A 3 4") == nil && AircraftArt.steps("M 1") == nil && AircraftArt.steps("") == nil,
      "okPath": AircraftArt.steps("M 1 2 L 3 4 Q 5 6 7 8 C 1 2 3 4 5 6 Z") ?? [] == [.move(1, 2), .line(3, 4), .quad(5, 6, 7, 8), .curve(1, 2, 3, 4, 5, 6), .close],
      "codeOf": [j(AircraftArt.typeCode(" b738 ")), j(AircraftArt.typeCode("TOOLONG")), j(AircraftArt.typeCode(""))],
      "links": ["https://creativecommons.org/licenses/by/4.0", "http://creativecommons.org/licenses/by/4.0",
                "https://evil.example.com/by/4.0", "javascript:alert(1)", "https://creativecommons.org.example.com/",
                "https://www.nationalarchives.gov.uk/doc/open-government-licence/version/1/",
                "https://nationalarchives.gov.uk/x", "https://commons.wikimedia.org/wiki/Commons:Copyright_tags/Public_domain",
                "https://user@creativecommons.org/", "https://creativecommons.org:8443/", ""].map { AircraftArt.licenceLink($0) != nil },
      "nilLink": AircraftArt.licenceLink(nil) == nil,
      "ogl": AircraftArt.licenceWords("OGL v1.0"), "cc": AircraftArt.licenceWords("CC BY 4.0"),
      "linked": art.typePhotos.types.values.filter { $0.licenceLink != nil }.count,
      "oglWords": art.typePhotos.types.values.filter { $0.licence.hasPrefix("OGL") }.map(\.licenceWords),
      "noPhotos": AircraftArt.parse(Data("{\"outlines\":{},\"typePhotos\":{}}".utf8))?.typePhotos.types.isEmpty == true,
      "junkArt": AircraftArt.parse(Data("{}".utf8)) == nil])

struct Lossy: Decodable { let a: RawAircraft?; init(from d: Decoder) throws { a = try? RawAircraft(from: d) } }
for (i, e) in (try! JSONDecoder().decode([Lossy].self, from: read(3))).enumerated() {
    emit(["t": "feed", "i": i, "decoded": e.a != nil, "category": j(e.a?.category), "code": j(e.a?.feedType?.code),
          "desc": j(e.a?.feedType?.desc), "wtc": j(e.a?.feedType?.wtc)])
}
''')
    sources = [str(IOS / "Shared/Aircraft.swift")]
    built = subprocess.run([swiftc, *sources, str(work / "main.swift"), "-o", str(work / "run")], capture_output=True, text=True)
    check(built.returncode == 0, "Aircraft.swift compiles for the Mac" + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
    if built.returncode == 0:
        ran = subprocess.run([str(work / "run"), str(work / "cases.json"), str(DATASET), str(work / "feeds.json")],
                             capture_output=True, text=True)
        check(ran.returncode == 0, "and runs" + ("" if ran.returncode == 0 else ": " + ran.stderr[-1500:]))
        rows = [json.loads(line) for line in ran.stdout.splitlines() if line.startswith("{")]

        got = {r["i"]: r["kind"] for r in rows if r["t"] == "case"}
        check(len(got) == len(cases), "every case was tried (%d)" % len(got))
        for i, c in enumerate(cases):
            check(got.get(i) == c["kind"], "row %s: %s -> %s%s" % (c["row"], json.dumps(c["in"]), c["kind"],
                                                                 "" if got.get(i) == c["kind"] else " (the app says %s)" % got.get(i)))
        kinds = next((r for r in rows if r["t"] == "kinds"), {})
        check(kinds.get("all") == list(art["outlines"]), "AircraftKind names every outline, in the table's order")

        mk = next((r for r in rows if r["t"] == "marks"), {})
        check(mk.get("sizes") == art["marks"]["sizes"] and mk.get("types") == {c: k for k, v in art["marks"]["types"].items() for c in v.split()},
              "the marks' sizes and every type code's kind are read (%d codes)" % len(mk.get("types") or {}))
        check(mk.get("kinds") == ["airliner_narrow", "airliner_narrow", "business_jet", "business_jet", "business_jet", "turboprop"] and mk.get("old") is True,
              "an airline's flight of no known type is an airliner, a charter's is not: %s" % mk.get("kinds"))
        a = next((r for r in rows if r["t"] == "art"), {})
        check(a.get("parsed") is True, "AircraftArt.parse reads the app's copy")
        for k, o in art["outlines"].items():
            r = a.get("outlines", {}).get(k, {})
            n_m = o["path"].count("M")
            check(r.get("label") == o["label"] and r.get("steps", 0) > 0 and r.get("moves") == n_m == r.get("closes"),
                  "%s: its label, and its path read whole (%s parts)" % (k, n_m))
        check(a.get("types") == len(art["typePhotos"]["types"]) == a.get("codes"),
              "every type photo is read and passes the app's own checks (%s)" % a.get("types"))
        c172 = art["typePhotos"]["types"].get("C172", {}).get("thumb")
        check(a.get("c172") == c172 and c172 is not None, "a type code is looked up whatever its case (c172)")
        check(a.get("nil") is True and a.get("junk") is True, "no code, or one not of the shape, has no type photo")
        check(a.get("badPath") is True and a.get("okPath") is True, "a path with anything but M L Q C Z, or numbers missing, is refused")
        check(a.get("codeOf") == ["B738", None, None], "type codes are trimmed and uppercased; others refused")
        check(a.get("links") == [True, False, False, False, False, True, True, True, False, False, False] and a.get("nilLink") is True,
              "the app links a licence only over https on creativecommons.org, commons.wikimedia.org or nationalarchives.gov.uk")
        OGL = "Contains public sector information licensed under the Open Government Licence v1.0"
        check(a.get("ogl") == OGL and a.get("cc") == "CC BY 4.0", "OGL gets its attribution statement; others their short name")
        check(a.get("linked") == len(art["typePhotos"]["types"]), "every type photo in the table has a licence link the app accepts")
        check(a.get("oglWords") and all(w == OGL for w in a.get("oglWords")), "the table's OGL pictures say the OGL statement")
        check(a.get("noPhotos") is True and a.get("junkArt") is True,
              "a table with no type photos still draws outlines; one with no outlines is refused")

        fr = {r["i"]: r for r in rows if r["t"] == "feed"}
        check(all(fr.get(i, {}).get("decoded") for i in range(len(feeds))), "every feed record still decodes")
        check(fr[0]["category"] == "A3" and fr[0]["code"] == "B738" and fr[0]["desc"] == "L2J" and fr[0]["wtc"] is None,
              "category, type code and description are read; no wake class from today's feed")
        check([fr[i]["category"] for i in (1, 2, 3, 4)] == [None, None, None, None],
              "a category not of the shape A0..D7 is dropped, never the aircraft")
        check(fr[5]["category"] == "B6" and fr[5]["wtc"] == "L", "a wake class is read when a feed sends one")

print("app aircraft art checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
