#!/usr/bin/env python3
"""Flight search finds an aircraft by its tail number or address (#219).

Typing a tail number (N12345, G-ABCD) or an aircraft's address (abc123)
finds that aircraft anywhere the network sees it, on every phone, with or
without a paired radar. The app asks the relay's GET /v1/net/find, signed as
GET /v1/net/aircraft is; the relay answers a hidden aircraft (LADD or PIA)
exactly as one not seen, and the app says the same words for both.

The first part reads the app's Swift: the client's path and its two
questions, the screen's three outcomes and their words, the follow on a tap,
"Alert me when ... is near", and what is hidden. Where swiftc is installed the second
part compiles the shared network code with a main.swift of its own and reads
made-up relay answers through the same decoder the screen uses.

Nothing here asks a real service. The tail is N12345, the address abc123,
the place RDU.

Run: python3 tests/test_tail_search.py
"""
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
IOS = ROOT / "ios"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(path):
    """The Swift without its comments (a // after a colon is a URL)."""
    text = (IOS / path).read_text()
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in text.splitlines())


def block(text, start):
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
    return ""


relay = code("StratoScan/Pairing/RelayClient.swift")
feed = code("Shared/NetworkFeed.swift")
view = code("StratoScan/Views/FlightSearchView.swift")
model = code("StratoScan/ViewModels/RadarViewModel.swift")
tracker = code("StratoScan/Models/WatchTracker.swift")
watches = code("StratoScan/Views/WatchesView.swift")
search = code("StratoScan/Models/FlightSearch.swift")

# ---- the client --------------------------------------------------------------------------------
find = block(relay, "private func find(_ by: [String: String])")
net = block(relay, "func aircraft(around at: Coordinate")
check('let path = "/v1/net/find"' in find, "the client asks GET /v1/net/find")
check('func find(reg: String) async -> Find { await find(["reg": reg]) }' in relay
      and 'func find(hex: String) async -> Find { await find(["hex": hex]) }' in relay
      and "guard by.count == 1" in find,
      "by a tail number (reg) or an address (hex), exactly one of them")
check('RelayIdentity.headers(method: "GET", path: path, body: Data())' in find
      and 'RelayIdentity.headers(method: "GET", path: path, body: Data())' in net,
      "signed exactly as the network's aircraft are: the path, not the query")
check("URLSession.bounded" in find and "timeoutInterval: 10" in find and ".reloadIgnoringLocalCacheData" in find,
      "the same session, wait and cache rule as the network's aircraft")
check("hasRadar" not in find and "paired" not in find and "unit" not in find,
      "it needs no paired radar: any signed phone may ask")
check("case 200:" in find and "NetworkFeed.found(data)" in find and "return .notSeen" in find
      and "return .unavailable(retryAfter: NetworkFeed.retryAfterSeconds(" in find,
      "200 is found or not seen, read by the network's own decoder; anything else is unavailable, with its Retry-After")
check(re.search(r"case found\(NetworkFeed\.Item, at: Date\)\s*case notSeen\s*case unavailable\(retryAfter: Double\?\)",
                block(relay, "enum Find")) is not None,
      "three outcomes: found (the network's aircraft model and the copy's time), not seen, unavailable")
check("while" not in find and "Task.sleep" not in find, "nothing asks again on its own")
dec = block(feed, "static func found(_ data: Data")
check("let aircraft: Entry?" in dec and "f.found == true" in dec and "a.lat != nil, a.lon != nil" in dec
      and "Item(raw: a, extra: Extra(hex: a.hex, r: e.r, t: e.t)" in dec,
      "the answer is read into the same Item as /v1/net/aircraft's, with a position or not at all")
check("min(now," in dec and "/ 1000" in dec, "the copy's time is the relay's ms, never later than the phone's clock")

# ---- the screen: asking --------------------------------------------------------------------------
fa = block(view, "private func findAircraft(_ ask: Ask) async")
check("case .tail, .hex: return true" in block(view, "private var canSearch"), "a tail or an address can be searched")
check("case .tail, .hex:\n            searchChosen(q)" in block(view, "private func search()"),
      "Search on a tail or an address asks for the aircraft")
chosen = block(view, "private func searchChosen(_ q: FlightSearch.Query)")
check("case let .tail(reg):" in chosen and "Ask(tail: reg, hex: nil, name: reg)" in chosen
      and "case let .hex(hex):" in chosen and "Ask(tail: nil, hex: hex, name: hex.uppercased())" in chosen,
      "a tail is asked by its tail, an address by its address, each said as typed")
check("await viewModel.findAircraft(tail: ask.tail, hex: ask.hex)" in fa and "RelayClient" not in view,
      "the screen asks through the view model, never the relay itself")
vm = block(model, "func findAircraft(tail: String?, hex: String?) async -> RelayClient.Find")
check("RelayClient().find(hex: hex)" in vm and "RelayClient().find(reg: tail" in vm and "hasRadar" not in vm,
      "the view model asks the relay, radar or no radar")

# ---- the three outcomes and their words ----------------------------------------------------------
check("case let .found(item, at):" in fa and "phase = .aircraft(Spotted(item: item, at: at, ask: ask))" in fa,
      "found: one result row")
check("case .notSeen:\n            phase = .notSeen(ask)" in fa, "not seen: said so")
check("case .unavailable:\n            phase = .netUnavailable(ask)" in fa, "unavailable: said so")
check('static func notSeen(_ name: String) -> String { "\\(name) isn\'t being seen right now." }' in view,
      "the words: N12345 isn't being seen right now, with the typed tail")
check('static func keepAnEye(_ name: String) -> String { "Alert me when \\(name) is near" }' in view, "and Alert me when N12345 is near")
check('static let netUnavailable = "The network can\'t be asked just now. Try again shortly."' in view,
      "unavailable: the network can't be asked just now, try again shortly")
results = block(view, "@ViewBuilder private var results")
unav = results[results.find("case .netUnavailable(let ask):"):]
check('Button("Try again") { run { await findAircraft(ask) } }' in unav and "Task.sleep" not in fa,
      "Try again asks once more when tapped; nothing loops")
row = block(view, "static func foundRow(")
check(all(w in row for w in ("registration", "type", "callsign", "altitude", "fromYouNm", "fromRadarNm", "age(ageS)")),
      "the row has the registration, type, callsign, altitude, distances and the copy's age")
check('return min < 60 ? "Seen \\(min) min ago"' in view and "guard seconds > 60 else { return nil }" in view,
      "the copy's age is said only when over a minute")
spot = block(view, "@ViewBuilder private func spottedSection(_ s: Spotted)")
check("viewModel.me" in spot and "viewModel.hasRadar ? viewModel.home" in spot,
      "distance from the person, and from the radar only when one is paired")
check(".accessibilityLabel(([row.title] + row.lines).joined(separator: \", \"))" in spot
      and '.accessibilityHint("Shows it on the map, follows it and opens its details")' in spot,
      "VoiceOver reads the row as one, and says what a tap does")
ns = results[results.find("case .notSeen(let ask):"):results.find("case .netUnavailable")]
check("Button(FlightScreens.keepAnEye(ask.name)) { keepAnEye(ask) }" in ns and ".accessibilityHint(" in ns,
      "not seen offers Alert me when it is near, with a VoiceOver hint")
check("NetworkCredit.current.credit" in spot, "the network's credit is under the found row")

# ---- the follow on a tap --------------------------------------------------------------------------
check("Button { showAircraft(s.item) }" in spot, "tapping the row hands the aircraft over")
host = block(watches, "private func onMap(")
check(watches.count("showAircraft: { item in onMap { viewModel.showFound(item) } }") == 2 and 0 <= host.find("close()") < host.find("execute: show"),
      "the list closes, then the aircraft is shown")
show = block(model, "func showFound(_ item: NetworkFeed.Item) -> Bool")
check("viewNetwork[raw.hex] = p" in show and "p.fromView = true" in show,
      "it is put among the network's aircraft round the view, however far from the radar and the person")
check("follow(raw.hex)" in show and "selectedHex = raw.hex" in show,
      "followed with the existing follow (#147), and its details opened")
check("WatchRules.isHidden(dbFlags: raw.dbFlags)" in show and "!isHidden(raw.hex)" in show,
      "a hidden aircraft is never shown or followed")
poll = block(model, "private func pollNetworkAroundFollow() async")
check("followHex" in poll and "followSeen(p)" in poll, "the follow keeps up with it as it moves, with or without a radar")

# ---- both readings --------------------------------------------------------------------------------
chips = block(view, "@ViewBuilder private var chips")
check("case let .either(flight, aircraft):" in chips and "searchChosen(flight)" in chips and "searchChosen(aircraft)" in chips
      and "FlightSearch.choice(flight)" in chips and "FlightSearch.choice(aircraft)" in chips,
      "text that reads as both offers both, and never guesses")
check('case let .number(code, number, airline): return "Flight "' in search and 'case let .tail(t): return "Aircraft \\(t)"' in search,
      "the choices read Flight N1 2345 and Aircraft N12345")

# ---- hidden ----------------------------------------------------------------------------------------
check("if viewModel.knowsHidden(tail: ask.tail, hex: ask.hex) { phase = .notSeen(ask); return }" in fa,
      "an aircraft the phone already knows is hidden: the same not-seen words, and nothing asked")
check("WatchRules.isHidden(dbFlags: item.raw.dbFlags) || viewModel.isHidden(item.raw.hex)" in fa,
      "one the answer says is hidden: the same not-seen words")
kh = block(model, "func knowsHidden(tail: String?, hex: String?) -> Bool")
check("isHidden(hex)" in kh and "WatchTracker.tailKey" in kh and "isHidden($0.hex)" in kh,
      "known hidden by its address, or by an aircraft on hand showing that tail")

# ---- alert me when it is near ----------------------------------------------------------------------------
ke = block(view, "private func keepAnEye(_ ask: Ask)")
check("tracker.keepAnEye(reg: ask.tail, hex: ask.hex)" in ke
      and "case .refused: watchSaid = WatchWords.cantBeWatched" in ke,
      "Alert me when it is near makes an aircraft watch through the tracker, and says a refusal")
check("dbFlags" not in ke and "viewModel.plane" not in ke and "isHidden" not in ke and "knowsHidden" not in ke,
      "nothing the phone knows of the aircraft is passed: the reply is the same whether or not it is hidden")
tk = block(tracker, "func keepAnEye(reg: String?, hex: String?) -> WatchList.AddResult")
check("Self.tailWatches" in tk and "Watch.Target(kind: .aircraft, hex: address, reg: tail)" in tk
      and "list.add(target: target" in tk and "dbFlags: nil, rarePrivate: nil, category: nil, fromSearch: true" in tk,
      "the watch is an aircraft watch with its tail, through the list's own rules, with no flags, marked as from a search")
check("WatchRules.defaultMoments(target: target, role: nil)" in tk, "with an aircraft watch's own moments: near")
learn = block(tracker, "private func learnTails() -> Bool")
check("r.labelled" in learn and "WatchMatch.refused(w, r, groups: groups)" in learn and "remove(id)" in learn
      and "w.target.hex = hex" in learn,
      "a watch kept by its tail takes the address the radar's own record gives it, and one refused goes")
look = block(tracker, "private func look(_ model: RadarViewModel) -> Sky")
check("regs.insert(r)" in look and "wanted = regs.contains(Self.tailKey(r))" in look,
      "the tracker looks for an aircraft kept by its tail among what the app already has")
step = block(code("StratoScan/Models/WatchMatch.swift"), "private static func aircraftStep(")
check("labelledOnly: true" in step, "alerts for an aircraft watch keep their rules: only a radar's own record")

# ---- every phone --------------------------------------------------------------------------------
sheet = code("StratoScan/Views/SearchView.swift")
content = code("StratoScan/Views/ContentView.swift")
check("choice(SearchWords.aircraft, SearchWords.aircraftNote, .aircraft)" in sheet and "findsAircraft: true, adding: adding)" in sheet
      and "flightClient" not in sheet and "SearchSheet(viewModel: viewModel" in content and "findAircraft" not in watches,
      "the map's search opens it on every phone, flight times or not, and My flights has no copy of it")
add = block(watches, "private func openAdd(")
check("if FlightSearch.looksUpTimes && viewModel.flightClient.available {" in add and "path.append(.add)" in add
      and "static let looksUpTimes = false" in code("StratoScan/Models/FlightSearch.swift"), "Add a flight opens the same search on every phone alike")
check(re.search(r'"[^"]*\bN12345\b', view + watches) is None, "no tail is written into the screens")

# ---- a flight and an aircraft, the day, the title (#219 review) ---------------------------------
cs = block(view, "private var canSearch")
check("case .either: return true" in cs, "text that reads as a flight and an aircraft can be searched")
srch = block(view, "private func search()")
check(re.search(r"case let \.either\(flight, _\):\s*searchChosen\(flight\)", srch) is not None,
      "Search, Return, Search again and a day ask for the flight; the aircraft stays on its chip")
check(srch.find("guard canSearch else { return }") >= 0
      and srch.find("guard canSearch else { return }") < srch.find("SearchMemory.recent"),
      "nothing that can't be searched is kept in recent searches")
pk = block(view, "private func pick(_ date: String)")
check("case .idle, .asking, .aircraft, .notSeen, .asFlight, .netUnavailable: break" in pk,
      "a day picked never asks again for an aircraft, one not seen, or one the network could not be asked about")
body_ = view[view.find("var body: some View"):]
check("if !forAircraft && !findsAircraft { daySection }" in body_ and "case .tail, .hex: return true" in block(view, "private var forAircraft"),
      "the day chips are hidden for a tail or an address")
check(".navigationTitle(findsAircraft ? (adding ? SearchWords.byNumber : SearchWords.aircraft) : forAircraft ? FlightScreens.findAircraft : WatchWords.addFlight)" in view,
      "titled An aircraft from the map's search, By its number from Add a flight")
sa = block(view, "private func searchAircraft()")
check("client." not in sa and "findNumber" not in sa and "findCallsign" not in sa and "SearchMemory" not in sa
      and "if findsAircraft { searchAircraft(); return }" in srch and srch.find("searchAircraft()") < srch.find("SearchMemory.recent"),
      "from the map's search a flight's number never asks for its times, and nothing typed is kept")
check(sa.find("viewModel.onMap(") < sa.find("run {") and "if let hex = viewModel.onMap(callsigns: adding ? [] : callsigns, tail: ask?.tail) { follow(hex); return }" in sa,
      "one on the map is followed at once, and nobody is asked")
form = sa[sa.find("if adding, ask?.tail == nil, !callsigns.isEmpty || (ask == nil && unknownAirline) {"):sa.find("alsoFlight = callsigns.isEmpty")]
check("withoutChecking(text, nil)" in form and 0 <= sa.find(form) < sa.find("viewModel.onMap("), "from Add a flight a flight's number opens the form at once, before the map is looked at, and so does an airline nobody knows")
check(re.findall(r"work\?\.cancel\(\)|phase = \.idle|alsoFlight = nil|withoutChecking|return", form) == ["work?.cancel()", "phase = .idle", "alsoFlight = nil", "withoutChecking", "return"],
      "and back from it, no earlier search is left on the page: not its result, its wait or its flight")
check("if !Task.isCancelled, callsigns.isEmpty, case let .aircraft(s) = phase { showAircraft(s.item) }" in sa,
      "one found is shown at once, unless what was typed is a flight's number too")
check("where !isHidden(p.hex)" in block(model, "func onMap(callsigns: [String], tail: String?) -> String?")
      and "follow(hex)" in block(model, "func showOnMap("), "a hidden one on the map is never told of")
check("if !findsAircraft { statusSection }" in body_ and "if !findsAircraft { chips }" in view, "and nothing about the airline's times shows there")

# ---- a watch made from a search never tells that its aircraft is hidden (#219 review) -------------
wsrc = code("StratoScan/Models/Watch.swift")
check("var fromSearch: Bool? = nil" in wsrc, "a watch made from a search is marked, and older files load without the mark")
check("if fromSearch { watch.fromSearch = true }" in code("StratoScan/Models/WatchList.swift"), "the list sets the mark")
uns = block(tracker, "private func unseen(_ w: Watch, _ r: WatchAircraft) -> Bool")
check("w.fromSearch == true" in uns and "WatchRules.isHidden(dbFlags: r.dbFlags)" in uns and "WatchMatch.refused(w, r, groups: groups)" in uns,
      "for such a watch a hidden or private aircraft is never seen")
check("!unseen(w, r)" in learn, "a tail kept from a search takes no address from a hidden aircraft, and is not removed")
air = tracker[tracker.find("case .aircraft:\n            guard let hex = w.target.hex?.lowercased(), let r = sky.byHex[hex] else { return false }"):]
check(air.find("if unseen(w, r) { return false }") >= 0 and air.find("if unseen(w, r) { return false }") < air.find("remove(w.id)"),
      "an address kept from a search: a hidden match is no match, before anything is removed")
check(block(tracker, "private func onTheMap(").count("!unseen(w, r)") == 1, "no 'on the map' banner for it")
check("!unseen(w, r)" in block(tracker, "case .aircraft:\n            guard let hex = w.target.hex?.lowercased(), let r = sky.byHex[hex], r.labelled"),
      "and no mark on the map")

# ---- compiled: the decoder ------------------------------------------------------------------------
MAIN = r'''
import Foundation

func read(_ s: String) -> String {
    let now = Date(timeIntervalSince1970: 1766275200)
    guard let f = NetworkFeed.found(Data(s.utf8), now: now) else { return "none" }
    let age = Int(now.timeIntervalSince(f.at))
    let seen = Int(f.at.timeIntervalSince(f.item.reportedAt))
    return [f.item.raw.hex, f.item.registration ?? "-", f.item.extra.t ?? "-", String(age), String(seen)].joined(separator: "|")
}
let found = #"{"found":true,"aircraft":{"hex":"abc123","flight":"N12345  ","r":"N12345","t":"C172","lat":35.8776,"lon":-78.7875,"alt_baro":4500,"seen_pos":3,"dbFlags":0},"at":1766275170000,"source":{"name":"FlyItalyADSB","url":"https://flyitalyadsb.com","credit":"x","license":"CC BY-SA 4.0","license_url":"https://creativecommons.org/licenses/by-sa/4.0/"}}"#
print("FOUND", read(found))
print("NOTFOUND", read(#"{"found":false,"source":{"name":"FlyItalyADSB"}}"#))
print("NOPOS", read(#"{"found":true,"aircraft":{"hex":"abc123","r":"N12345"},"at":1766275170000}"#))
print("FUTURE", read(#"{"found":true,"aircraft":{"hex":"abc123","lat":35.8776,"lon":-78.7875},"at":1866275170000}"#))
print("GARBAGE", read("not json"))
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    work = pathlib.Path(tempfile.mkdtemp())
    (work / "main.swift").write_text(MAIN)
    # Settings of this test's own: tests run side by side shared the app's on this Mac.
    (work / "APIConfig.swift").write_text(re.sub(r'(static let appGroup = )"[^"]*"', r'\1"stratoscan.test.tail"',
                                                 (IOS / "Shared" / "APIConfig.swift").read_text(encoding="utf-8")), encoding="utf-8")
    srcs = [str(work / "APIConfig.swift")] + [str(IOS / "Shared" / n) for n in ["Aircraft.swift", "AircraftFeedClient.swift", "DemoFeed.swift",
                                              "Geo.swift", "NetLattice.swift", "NetworkFeed.swift"]]
    arch = "arm64" if platform.machine() == "arm64" else "x86_64"
    built = subprocess.run([swiftc, "-target", arch + "-apple-macos14", "-o", str(work / "find"), *srcs, str(work / "main.swift")],
                           capture_output=True, text=True, timeout=300)
    check(built.returncode == 0, "the network decoder compiles" + ("" if built.returncode == 0 else ": " + built.stderr[-600:]))
    out = {}
    if built.returncode == 0:
        home = work / "home"
        home.mkdir()
        # its settings in a home of its own, not this Mac's
        env = {"CFFIXED_USER_HOME": str(home), "HOME": str(home), "PATH": "/usr/bin:/bin"}
        ran = subprocess.run([str(work / "find")], capture_output=True, text=True, timeout=60, env=env)
        for line in ran.stdout.splitlines():
            k, _, v = line.partition(" ")
            out[k] = v
    shutil.rmtree(work, ignore_errors=True)
    if built.returncode == 0:
        check(out.get("FOUND") == "abc123|N12345|C172|30|3",
              "a found aircraft: its address, tail and type, the copy 30 s old, heard 3 s before it (%s)" % out.get("FOUND"))
        check(out.get("NOTFOUND") == "none", "not found (also the hidden answer) reads as nothing")
        check(out.get("NOPOS") == "none", "an aircraft with no position reads as nothing")
        check((out.get("FUTURE") or "").split("|")[3:4] == ["0"], "a copy from the future is taken as made now (%s)" % out.get("FUTURE"))
        check(out.get("GARBAGE") == "none", "an answer that can't be read reads as nothing")

print("all passed" if fails == 0 else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
