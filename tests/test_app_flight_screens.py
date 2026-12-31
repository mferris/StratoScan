#!/usr/bin/env python3
"""The flight search screens (docs/flight-lookups.md; the design's section 3).

"Add a flight" opens ios/StratoScan/Views/FlightSearchView.swift when flight
times can be looked up: one search field, day chips, result cards with the
airline's times, a full-size card that adds the flight with one tap, and a
reason with a next step when nothing comes back. Settings has the switch
"Look up flight times", About & credits the AeroDataBox row, and
docs/privacy.md the paragraph on flight times. The list, the page and the
chip are held by tests/test_app_watch_screens.py; the pure half
(FlightSearch.swift) by tests/test_app_flight_search.py.

This reads the Swift, as the other screen tests do: no simulator runs on the
Mac that builds the app. Held here: what the screen says in each state; that
"Add without checking" is there in every state; that a search is made only
from the return key, the Search button, a chip or a paste, never as the
person types; the calendar inside the screen; the three role buttons and
"Change alerts and add a note"; VoiceOver's sentences, actions and
announcements; that no screen shows the planned aircraft's address; the
credit, which is "from", never "partner" or "powered by"; that the screens
never reach the network themselves and log nothing; and no real airline,
flight or person in a string.

Where swiftc is installed the last part cuts the worked-out part of the
screen (`enum FlightScreens`) out of FlightSearchView.swift and compiles it
for the Mac with the record and the pure half, then checks the lines for
each refusal, the days, a duplicate, and a card read as one sentence.

Every flight, airline and airport here is made up, apart from RDU.

Run: python3 tests/test_app_flight_screens.py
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
VIEWS = IOS / "StratoScan/Views"
MODELS = IOS / "StratoScan/Models"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(text):
    """The Swift without its comments (a // after a colon is a URL)."""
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


def plain(s):
    """A string without what is worked out in it: each \\( ... ) taken out."""
    out, i = "", 0
    while i < len(s):
        if s.startswith("\\(", i):
            depth, i = 1, i + 2
            while i < len(s) and depth:
                depth += {"(": 1, ")": -1}.get(s[i], 0)
                i += 1
            out += " "
        else:
            out += s[i]
            i += 1
    return out


raw = (VIEWS / "FlightSearchView.swift").read_text()
view = code(raw)
watches = code((VIEWS / "WatchesView.swift").read_text())
settings = code((VIEWS / "SettingsView.swift").read_text())
credits = code((VIEWS / "CreditsView.swift").read_text())
privacy = " ".join((ROOT / "docs/privacy.md").read_text().split())
airlines = (IOS / "Shared/AirlineTable.swift").read_text()
strings = re.findall(r'"((?:[^"\\\n]|\\.)*)"', view)
screens = block(view, "enum FlightScreens {")
search = block(view, "struct FlightSearchView: View {")
card = block(view, "struct FlightResultCard: View {")
detail = block(view, "private struct FlightResultDetail: View {")

# ---- the file ------------------------------------------------------------------
check(re.findall(r"^import (\w+)", raw, re.M) == ["SwiftUI"], "the search screen imports SwiftUI alone")
check(not any("radar_day" in (IOS / f).read_text() for f in ("StratoScan/Views/FlightSearchView.swift",
      "StratoScan/Networking/FlightLookupClient.swift", "StratoScan/Models/FlightSearch.swift", "StratoScan/Models/WatchTracker.swift")),
      "no radar's day share is left anywhere: the relay has none and never sends radar_day")
check(bool(screens) and bool(search) and bool(card) and bool(detail), "the words, the screen, the card and the full-size card are there")
check(not re.search(r"\bRelayClient\b|\bURLSession\b|\bURLRequest\b|\bfetchView\b", view),
      "the screen never reaches the relay or the network itself: it asks the view model's flight client")
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", view), "nothing is logged")
check("UserDefaults" not in view and "@AppStorage" not in view and "FileManager" not in view,
      "what is typed is never saved: no preferences and no file")
check("static var recent: [String] = []" in block(view, "private enum SearchMemory") and "@MainActor" in view,
      "the last searches are kept in memory for the session only")
check(not re.search(r"\b(19|20)\d\d-\d\d-\d\d\b", view), "no date is written into the screen")
check(not re.search(r"UNUserNotificationCenter|requestAuthorization", view), "no notification and no permission")

# ---- the field (3.2) -------------------------------------------------------------
check('static let placeholder = "Flight number or route"' in screens
      and "TextField(findsAircraft ? SearchWords.aircraftPlaceholder : FlightScreens.placeholder, text: $typed)" in search and ".submitLabel(.search)" in search,
      "one field, Flight number or route, whose return key is Search")
check("FlightSearch.read(typed, airlines: Self.airlineRefs, airports: Self.codes(for:))" in search
      and "FlightSearch.understood(query" in search and "if !line.isEmpty { Text(line)" in search,
      "the line under the field says what was understood, worked out on the phone")
check('static let examples = "Try XX 123, Example Air 123, or RDU to QQA"' in screens, "and one line of examples")
check("WatchTracker.airlines.compactMap" in search and "AirlineTable.byICAO[icao]" in search,
      "the airlines it reads are the app's scheduled ones")

# a search only from the return key, the Search button, a chip or a paste
check(".onChange(of: typed" not in search and ".onReceive" not in search, "nothing happens as each character is typed")
typing = block(search, ".task(id: typed)")
check(typing and "search(" not in typing and "client." not in typing and "Task.sleep(for: .seconds(1))" in typing
      and "AccessibilityNotification.Announcement(line).post()" in typing and "line != announced" in typing,
      "the understood line is read out a second after typing stops, when it changed, and nothing is searched")
asks = re.findall(r"client\.(find|days|route)\(", search)
check(set(asks) == {"find", "days", "route"}, "the screen asks find, days and route: %s" % sorted(set(asks)))
for fn in ("private func findNumber(", "private func findCallsign(", "private func findRoute(", "private func more(", "private func refetch("):
    check(bool(block(search, fn)), "%s is there" % fn.split()[-1])
outside = search
for fn in ("private func findNumber(", "private func findCallsign(", "private func findRoute(", "private func more(", "private func refetch("):
    outside = outside.replace(block(search, fn), "")
check(not re.search(r"client\.(find|days|route)\(", outside), "the client is asked only from those, and they only from search()")
check(".onSubmit { search() }" in search and 'Button("Search") { search() }' in search, "the return key and the Search button search")
check(search.count("search()") >= 8, "and the chips, a day after a result, a paste's Search, Try again")
check("await client.days(number: number, date: day)" in block(search, "private func findNumber(")
      and "askedDays.contains(key)" in block(search, "private func findNumber(")
      and "client.days" not in block(search, "private func findCallsign("),
      "a number not flying that day asks the days it flies, once for each number and day; a callsign never does")
cs = block(search, "private func findCallsign(")
check('by: "callsign"' in cs and 'by: "number"' in cs and cs.index('by: "callsign"') < cs.index('by: "number"'),
      "a callsign with nothing is asked once more as a number")

# paste (3.2)
check("PasteButton(payloadType: String.self)" in search
      and "FlightSearch.fromPaste(text, airlines: Self.airlineRefs, today: today, locale: .current)" in block(search, "private func paste(")
      and "use(found)" in block(search, "private func paste(") and "typed = found.number" in block(search, "private func use(")
      and "search()" not in block(search, "private func paste(") and "search()" not in block(search, "private func use("),
      "a paste takes only the number and a day, through fromPaste, and searches nothing until Search")
body_ = block(search, "var body: some View")
check("if phase == .idle { startSection } else { Section { pasteButton } }" in body_ and "pasteButton" in block(search, "private var startSection"),
      "the Paste button is there whenever the field is empty, after a search too")
find_ = block(search, "private var typedFind")
check("guard case .unreadable = query else { return nil }" in find_
      and "FlightSearch.fromPaste(typed, airlines: Self.airlineRefs, today: today, locale: .current)" in find_
      and "default: return typedFind != nil" in block(search, "private var canSearch")
      and "if let f = typedFind { return FlightScreens.pasted(f.number, f.date) }" in block(search, "private var understood"),
      "a number among other words in the field (Flight XX 123 Jan 10) is found as a paste, said as Found, and can be searched")
srch = block(search, "private func search()")
check("if let found { use(found) }" in srch and "FlightSearch.read($0.number" in srch and "client." not in find_,
      "Search on such a field takes its number and day first; working it out asks nothing")
check('"Found \\(number)" + (day.map { ", " + dayWords($0) } ?? "")' in screens, "and says Found XX 123, Sat 10 Jan")

# chips (3.3)
check('"Other airline\\u{2026}"' in search and "airlineChoices" in search and "viewModel.planes.values" in search,
      "a bare number offers the airlines this phone added before, those heard at the radar, and Other airline...")
check('"From \\(code)\\u{2026}"' in search and '"To \\(code)\\u{2026}"' in search and "AirportTable.nearest(home, within: 40)" in search,
      "starting chips From RDU... and To RDU..., from the airport nearest the radar")
check('"Choose a day\\u{2026}"' in search and ".datePickerStyle(.graphical)" in block(search, "private var daySection")
      and "byAdding: .day, value: 365" in search and "byAdding: .day, value: -1" in search
      and ".datePickerStyle(.compact)" not in view,
      "day chips end with Choose a day..., a calendar inside the screen from yesterday to 365 days ahead")
chipday = block(search, "private func dayChip(")
check(".accessibilityAddTraits(chosen ? .isSelected : [])" in chipday and ".accessibilityLabel(spoken)" in chipday
      and ".frame(minHeight: 44)" in chipday, "the chosen day chip is selected for VoiceOver, speaks its full date, and is 44 pt tall")
check("FlightSearch.dayChips(today: today)" in search and "FlightSearch.beyondReach(date: day, today: today, daysAhead: reach.daysAhead)" in search,
      "the chips are the pure half's, and a day past the reach is said without asking")
pick = block(search, "private func pick(")
check("case .idle, .asking, .aircraft, .notSeen, .asFlight, .netUnavailable: break" in pick and "default: if canSearch { search() }" in pick,
      "a new day searches again only when a flight's result was showing, never for an aircraft (#219)")

# ---- results (3.4, 3.5) ------------------------------------------------------------
check(".strikethrough()" in card and "Label(said.words, systemImage: said.symbol)" in card
      and "FlightSearch.Words.status(s, now:" in card,
      "a card: the scheduled time struck through when changed, the status in words with its symbol")
check(not any("→" in s or "->" in s or "\\u{2192}" in s for s in strings), "never an arrow in a string: not between times, not in a route")
check('"+\\(shift)"' in card and "FlightSearch.Words.dayShift(" in card and "FlightSearch.Words.yourTime(now, end: w, phone: .current)" in card
      and '"\\(FlightSearch.Words.time(now, end: w)) in \\(Self.city(e)) (\\(yours))"' in card,
      "a +1 on another day, and a quiet line with your time when the zones differ")
check("typeSize.isAccessibilitySize ? AnyLayout(VStackLayout" in card, "with large text the two ends stack")
check('e.terminal.map { "Terminal \\($0)" }, e.gate.map { "Gate \\($0)" }' in card and '"Gate –"' not in view,
      "terminal, gate and belt only when given")
check("will look for it" not in view and "leg.aircraft?.hex" not in view and "aircraft?.hex" not in view,
      "the planned aircraft is named by model only: StratoScan never looks for an aircraft by the lookup")
check("plannedHex" not in view and "plannedHex" not in watches,
      "no view has a planned aircraft's address: the lookup never gives one")
check(not re.search(r"\.reg\b", view), "no registration is shown from a lookup")
check("Text(WatchWords.notLive)" in card and 'static let notLive = "Times from the schedule. This airport doesn\'t send live updates."' in watches,
      "an airport without live updates says so once on the card")
check('"Sold by \\(seller)"' in screens and '" Flown by \\(flyer) as \\(cs)."' in screens and '" The callsign may differ."' in screens,
      "a codeshare says who sells it and who flies it")
check("if FlightScreens.bothNew(g.legs, in: list.watches) {" in block(search, "private func legsSections(")
      and "legs.count == 2 && legs.allSatisfy { already($0, in: watches) == nil }" in screens,
      "Both legs is offered only when neither leg is in the list yet")
check('"This number flies \\(n) legs that day"' in screens and 'Button("Both legs")' in search
      and "add(b.first, b.answer, role, also: b.second)" in search, "legs that chain: one card each, and Both legs")
check('"Also lands on \\(dayWords(day))"' in screens and '" (left \\(shortDay($0)))"' in screens, "a red-eye from the night before is set apart")
check('static let probablyYours = "Probably yours"' in screens and '"Probably \\(number) (sold as)"' in screens
      and 'static let searchTheNumber = "Looking for a number someone sent you? Search the number."' in screens,
      "the radar's own airport, and a route card that is probably the number searched")
check('"Departures from \\(from) to \\(to)"' in screens and '"Departures all day \\(dayWords(day))"' in screens
      and 'Button("Earlier today")' in search and 'Button("Later")' in search
      and 'part: "rest"' in search and 'part: "early"' in search and 'part: "late"' in search,
      "a route says the stretch it covers; today: the rest of the day, then Earlier today and Later; another day: all of it")

# ---- adding (3.6) --------------------------------------------------------------------
check("ForEach(Watch.Role.allCases, id: \\.self) { role in" in detail and "Button(WatchWords.role(role)) { tried(role) }" in detail
      and "add(role)" in block(detail, "private func tried(")
      and "Button(FlightScreens.changeAndAdd) { changeAndAdd() }" in detail
      and 'static let changeAndAdd = "Change alerts and add a note"' in screens,
      "the full-size card: I'm on it, I'm meeting it, Just following, each adding at once; and Change alerts and add a note")
check("Text(FlightScreens.already)" in detail and 'Button("Open") { open(mine.id) }' in detail
      and 'static let already = "Already in your flights"' in screens, "a flight already in the list says so, with Open")
addfn = block(search, "private func add(")
check("tracker.searched(leg, answer: answer, role: role, also: also)" in addfn and "case .added(let w): added(w.id)" in addfn
      and "case .failed: addFailed = list.readOnly ? WatchWords.newerFile : WatchWords.notSaved" in addfn,
      "adding goes through the tracker, and one not saved is said, not shown as done")
# A failed add from the full-size card is said on that card, not only on the
# search screen behind it (#226).
check("open: open, failed: $addFailed)" in search and "@Binding var failed: String?" in detail
      and "if let failed { Text(failed).foregroundColor(.red) }" in detail
      and ".onAppear { failed = nil }" in detail and "if let failed { AccessibilityNotification.Announcement(failed).post() }" in block(detail, "private func tried(")
      and ".onChange(of: failed)" not in detail,
      "an add not saved from the full-size card says so there, in red, and is read out")
check("Label(FlightScreens.add, systemImage: \"plus\")" in block(search, "private func card(") and "add(leg, answer, role, also: nil)" in block(search, "private func card("),
      "each result has its own Add button, which asks who the flight is for")

# ---- nothing came back (3.7) -----------------------------------------------------------
LINES = [
    "doesn't fly on \\(dayWords(day)), or isn't in the schedule yet.",
    '"It flies \\(list)."',
    '"No flight found for \\(callsign) on \\(dayWords(day)). A callsign isn\'t always the flight number."',
    '"No flight \\(number) found near that day. Airlines sometimes change numbers."',
    '"The flight service didn\'t understand that."',
    "Times for flights this far ahead aren't available yet. Add it now and StratoScan will look it up when it's within \\(days) days.",
    '"That flight can\'t be looked up."',
    '"No nonstop flights from \\(from) to \\(to)"',
    '"That airport\'s list is too long to read. Search by flight number."',
    '"Flight lookups are limited to today and tomorrow for now."',
    '" They start again on \\(dayWords($0))."',
    '"Flight lookups are paused for now."',
    '"Route search is paused for now. Search by flight number."',
    '" You can look up more after \\($0)."',
    '"The flight service didn\'t answer."',
    '"Flight times aren\'t available for this phone."',
    '"StratoScan follows one flight at a time. For a trip with a change, add each flight."',
]
for line in LINES:
    check(line in screens, "the screen can say " + line[:70])
check('Button("Try again")' in search and 'Button("Search by route")' in search and 'Button("Search a flight number")' in search,
      "with its next step: Try again, Search by route, Search a flight number")
check('static let withoutChecking = "Add without checking"' in screens, "Add without checking")
foot = search[search.index("var body: some View {"):search.index(".navigationTitle(findsAircraft ? (adding ? SearchWords.byNumber : SearchWords.aircraft) : forAircraft ? FlightScreens.findAircraft : WatchWords.addFlight)")]
last = foot[foot.index("results\n"):]
check("Button(FlightScreens.withoutChecking) { addWithoutChecking() }" in last and re.findall(r"^            if (.*?) \{", last, re.M)[:2] == ["findsAircraft, let alsoFlight, phase != .idle, phase != .asking", "!findsAircraft"],
      "Add without checking is at the foot in every state")
check("case .number, .callsign, .bare: withoutChecking(" in block(search, "private func addWithoutChecking(")
      and 'default: withoutChecking("", day)' in block(search, "private func addWithoutChecking("),
      "and opens the form with the number typed, never a route, and the day")

# while asking
asking = search[search.index("case .asking:"):search.index("case .said(let said):")]
check(".redacted(reason: .placeholder)" in asking and ".accessibilityHidden(true)" in asking and "if slow { Text(FlightScreens.slow)" in asking,
      "while asking, a placeholder card hidden from VoiceOver, and after 2 s Asking the flight service...")
run = block(search, "private func run(")
check("AccessibilityNotification.Announcement(FlightScreens.searching).post()" in run and "Task.sleep(for: .seconds(2))" in run
      and "announceResult()" in run and 'static let searching = "Searching"' in screens,
      "VoiceOver hears Searching once, then the count or the line")
check('n == 1 ? "1 flight found" : "\\(n) flights found"' in screens, "3 flights found")
check(".animation(reduceMotion ? nil : .easeOut(duration: 0.2), value: phase)" in search, "Reduce Motion turns the result animation off")

# the status this phone last had (3.8)
status = block(search, "private var statusSection")
check("case .notEnabled: return FlightScreens.notEnabled" in status and "if nearOnly { return FlightScreens.nearOnly }" in status
      and "Button(FlightScreens.withoutChecking)" in status, "a phone switched off, or near flights only, says so with Add without checking first")

# ---- the credit (3.10) -------------------------------------------------------------------
check(view.count("Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!)") >= 2
      and "if shows {" in foot, "the credit links to AeroDataBox under the results and on the full-size card")
check('credit("Flight times and schedules: AeroDataBox",\n                           "Informational only. Not for navigation or safety.", "https://aerodatabox.com")' in credits
      and "if FlightSearch.looksUpTimes {\n                    credit(\"Flight times" in credits,
      "About & credits has AeroDataBox beside the route data, only while the app has it")
everything = " ".join(strings + re.findall(r'"((?:[^"\\\n]|\\.)*)"', watches + settings + credits))
check(not re.search(r"\bpartner|powered by|\bofficial", everything, re.I) and "noreferrer" not in raw + watches,
      "never partner, powered by or official")

# ---- Settings (3.8) ---------------------------------------------------------------------
flight = block(settings, "private struct FlightTimesSection")
check("@AppStorage(FlightSearch.timesSwitchKey) private var flightTimes = true" in flight
      and 'Toggle("Look up flight times", isOn: $flightTimes)' in flight
      and settings.index('Button("My flights and aircraft")') < settings.index("FlightTimesSection()") < settings.index("ThemeSection()")
      and "if FlightSearch.looksUpTimes { FlightTimesSection() }" in settings,
      "Settings has Look up flight times, on unless turned off, under the watch lines, only while the app has flight times")

# ---- privacy (3.11) ----------------------------------------------------------------------
flat = re.sub(r"\s+", " ", privacy)
check("**Flight times.** The app no longer looks these up, and clears any it had saved. Versions before 2026-12-31 can, as this paragraph says. Flight times are only for the relay maintainer's own phones." in flat
      and "The relay keeps nothing of the answer" in flat and "never your phone, your location or your note" in flat
      and "What you typed into the search field is not saved." in flat and 'Settings, "Look up flight times"' in flat
      and "never on the map" in flat and "deleted six days after the relay got them, whatever you chose" in flat
      and "on any unpairing" in flat and "free, non-commercial account on RapidAPI" in flat
      and "deletes it within seven days" not in flat,
      "the privacy page says what flight times send, keep and delete")
check("on the relay maintainer's own phones, its number and day" in flat
      and "a flight number and day, or two airports and a day, to AeroDataBox" in privacy,
      "and the watched flights and the relay say so too")
check(not re.search(r"\$\s?\d|\bprice|\bplan\b|\bper month|\bsubscri", privacy[privacy.index("**Flight times.**"):privacy.index("**Runway outlines**")], re.I),
      "no plan or price in it: this repository is public")

# ---- no real airline, flight or person -------------------------------------------------
real_codes = set(re.findall(r'^\s*"([A-Z]{3})": Airline\(', airlines, re.M))
real_iata = set(re.findall(r'iata: "([A-Z0-9]{2})"', airlines))
real_names = re.findall(r'Airline\(name: "([^"]+)"', airlines)
bad = []
for s in strings:
    said = plain(s)
    for head in re.findall(r"\b([A-Z]{3}|[A-Z][A-Z0-9]|[0-9][A-Z]) ?\d{1,4}\b", said):
        if head in real_codes or head in real_iata:
            bad.append(s)
    if any(n.lower() in said.lower() for n in real_names):
        bad.append(s)
check(not bad, "no string names a real airline or its flight: %s" % bad[:3])
examples = sorted(set(re.findall(r"\b(?:[A-Z]{2,3} ?\d{2,4})\b", " ".join(plain(s) for s in strings))))
check(set(examples) <= {"XX 123", "XXX123", "Air 123"}, "the only flights in the words are made up: %s" % examples)
check(not re.search(r"\b[NG]-?[0-9][0-9A-Z]{2,5}\b", " ".join(strings)), "no registration is in a string")

# ---- the list opens it (3.1, 3.8) ---------------------------------------------------------
add = block(watches, "private func openAdd(")
check("if FlightSearch.looksUpTimes && viewModel.flightClient.available {" in add and "path.append(.add)" in add
      and "static let looksUpTimes = false" in (IOS / "StratoScan/Models/FlightSearch.swift").read_text(),
      "the list opens the search by number or route, the same on every phone: the one with the airline's times is off")
check("FlightSearchView(viewModel: viewModel, initial: typed, initialDay: day," in watches, "and the search only with that on")

# ---- compiled: the words ---------------------------------------------------------------------
MAIN = r'''
import Foundation

var failed = 0
func check(_ ok: Bool, _ what: String) {
    print((ok ? "ok   " : "FAIL ") + what)
    if !ok { failed += 1 }
}
typealias S = FlightScreens
let NY = "America/New_York"

// ---- days
check(S.dayWords("2026-01-10") == "Sat 10 Jan" && S.shortDay("2026-01-09") == "Fri 9" && S.spokenDay("2026-01-10") == "Saturday 10 January"
      && S.dayWords("2028-02-29") == "Tue 29 Feb" && S.dayWords("nope") == "nope", "a day in words, short and spoken")
check(S.flies(["2026-01-09", "2026-01-11"]) == "It flies Fri 9 and Sun 11." && S.flies(["2026-01-09"]) == "It flies Fri 9."
      && S.flies(["2026-01-08", "2026-01-09", "2026-01-11"]) == "It flies Thu 8, Fri 9 and Sun 11." && S.flies([]) == "",
      "the days a number flies")
check(S.notOnDay("XX 123", "2026-01-10") == "XX 123 doesn't fly on Sat 10 Jan, or isn't in the schedule yet."
      && S.callsignNone("XXX123", "2026-01-10") == "No flight found for XXX123 on Sat 10 Jan. A callsign isn't always the flight number."
      && S.alsoLands("2026-01-10", left: "2026-01-09") == "Also lands on Sat 10 Jan (left Fri 9)"
      && S.pasted("XX 123", "2026-01-10") == "Found XX 123, Sat 10 Jan" && S.pasted("XX 123", nil) == "Found XX 123",
      "the lines with a day in them")
check(S.found(1) == "1 flight found" && S.found(3) == "3 flights found" && S.legs(2) == "This number flies 2 legs that day", "counts")

// ---- every refusal (3.7)
func r(_ reason: String, words: String = "", resets: String? = nil, resumes: String? = nil, route: Bool = false) -> S.Said {
    S.refused(reason: reason, words: words, resetsAt: resets, resumes: resumes, route: route, daysAhead: 180)
}
check(r("bad_request") == .init(line: "The flight service didn't understand that.", steps: [.withoutChecking])
      && r("bad_request", words: "Placeholder words.").line == "Placeholder words.", "bad_request: the relay's words")
check(r("out_of_range") == .init(line: S.farAhead(180), steps: [.withoutChecking])
      && S.farAhead(180).hasSuffix("when it's within 180 days."), "out_of_range: too far ahead, with Add without checking")
check(r("not_available").line == "That flight can't be looked up." && r("not_enabled").line == "Flight times aren't available for this phone.",
      "not_available and not_enabled")
check(r("too_long") == .init(line: "That airport's list is too long to read. Search by flight number.", steps: [.searchNumber, .withoutChecking]),
      "too_long: search by number")
check(r("near_only", resumes: "2026-01-10").line == "Flight lookups are limited to today and tomorrow for now. They start again on Sat 10 Jan.",
      "near_only, and when they start again")
check(r("quota", resumes: "2026-01-18").line == "Flight lookups are paused for now. They start again on Sun 18 Jan."
      && r("quota", route: true) == .init(line: "Route search is paused for now. Search by flight number.", steps: [.searchNumber, .withoutChecking])
      && r("quota", resumes: "2026-01-18", route: true).line.hasPrefix("Flight lookups are paused"),
      "quota: paused, or only route search paused")
check(r("phone_day", words: "You've looked up a lot of flights today.", resets: "7:00 pm").line
        == "You've looked up a lot of flights today. You can look up more after 7:00 pm."
      && r("phone_day", resets: nil).line == "You've looked up a lot of flights today.", "a day's share: the relay's words, then when")
for reason in ["busy", "unconfigured", "something new"] {
    check(r(reason) == .init(line: "The flight service didn't answer.", steps: [.tryAgain, .withoutChecking]), "\(reason): didn't answer, Try again")
}
check(["bad_request", "out_of_range", "not_available", "too_long", "near_only", "quota", "phone_day", "busy"].allSatisfy { r($0).steps.contains(.withoutChecking) },
      "every refusal offers Add without checking")
check(S.noFlights("RDU", "QQA", between: ("7:00 pm", "7:00 am")) == "No nonstop flights from RDU to QQA between 7:00 pm and 7:00 am."
      && S.noFlights("RDU", "QQA", between: nil) == "No nonstop flights from RDU to QQA.", "no nonstop flights, in the window asked")

// ---- a leg
func end(_ code: String, city: String, sched: Int?, revised: Int? = nil, gate: String? = nil, tz: String? = NY, live: Bool? = true) -> FlightSearch.Leg.End {
    FlightSearch.Leg.End(iata: code, icao: nil, name: nil, city: city, tz: tz, offset: nil, sched: sched,
                         revised: revised, terminal: nil, gate: gate, belt: nil, live: live)
}
// 13:05 UTC on Sat 10 Jan (made up)
let dep = 1_768_050_300
var leg = FlightSearch.Leg(number: "XX 123", callsign: "XXX123", airline: .init(name: "Example Air", iata: "XX", icao: "XXX"),
                           codeshare: "operator", status: "boarding",
                           from: end("QQA", city: "Exampleton", sched: dep, revised: dep + 960, gate: "C19"),
                           to: end("RDU", city: "Raleigh", sched: dep + 4_500, revised: dep + 5_160),
                           aircraft: .init(model: "Example 320"))
check(S.title(leg) == "Example Air 123" && S.departureDay(leg) == "2026-01-10" && S.arrivalDay(leg) == "2026-01-10", "a leg's name and days")
var late = leg
late.from.sched = 1_768_106_700      // 04:45 UTC Sun 11 Jan: 23:45 Sat in New York
check(S.departureDay(late) == "2026-01-10", "its day is the local day where it leaves, as on a ticket")
check(S.aircraft(leg) == "Example 320", "the planned aircraft by its model alone")
var sold = leg
sold.codeshare = "marketing"
check(S.codeshare(sold, operatorName: { $0 == "XXX" ? "Other Air" : nil }) == "Sold by Example Air as XX 123. Flown by Other Air as XXX123."
      && S.codeshare(leg, operatorName: { _ in nil }) == nil, "a codeshare, sold by one and flown by another")
sold.callsign = nil
check(S.codeshare(sold, operatorName: { _ in nil }) == "Sold by Example Air as XX 123. The callsign may differ.", "with no callsign it may differ")
check(!S.notLive(leg), "live on both ends")
var sch = leg
sch.to.live = false
check(S.notLive(sch), "an end without live updates")
let spoken = S.spoken(leg, status: "Boarding · Delayed 16 min", city: { $0.city ?? "" })
check(spoken == "Example Air 123, Exampleton to Raleigh, Saturday 10 January, boarding, delayed 16 min, leaves "
        + FlightSearch.Words.time(dep + 960, end: leg.from.end!) + " Exampleton time, was " + FlightSearch.Words.time(dep, end: leg.from.end!)
        + ", arrives " + FlightSearch.Words.time(dep + 5_160, end: leg.to.end!) + " Raleigh time, was "
        + FlightSearch.Words.time(dep + 4_500, end: leg.to.end!) + ", gate C19, Example 320.",
      "a card reads as one sentence: \(spoken)")
check(!spoken.contains("a00001"), "and never says the address")

// ---- already in the list
func watch(_ number: String, date: String, dateIs: Watch.DateIs = .departure, origin: String? = nil) -> Watch {
    Watch(id: UUID(), created: dep, target: .init(kind: .flight, number: number, date: date, callsign: "XXX123", dateIs: dateIs),
          role: .meeting, place: .init(kind: .open), moments: [], showOnRadar: false, secret: Data([1]), note: nil,
          matched: origin.map { Watch.Matched(origin: $0) })
}
check(S.already(leg, in: [watch("XX123", date: "2026-01-10")]) != nil, "the same number on its departure day is already there")
check(S.already(leg, in: [watch("XX123", date: "2026-01-10", dateIs: .arrival)]) != nil
      && S.already(late, in: [watch("XX123", date: "2026-01-11", dateIs: .arrival)]) == nil, "a watch whose day is the arrival day is matched by it")
check(S.already(leg, in: [watch("XX123", date: "2026-01-10", origin: "QQB")]) == nil
      && S.already(leg, in: [watch("XX123", date: "2026-01-10", origin: "QQA")]) != nil, "with an origin, the same origin")
check(S.already(leg, in: [watch("XX124", date: "2026-01-10"), watch("XX123", date: "2026-01-11")]) == nil, "another number, another day: not")
var second = leg
second.from.iata = "QQB"
second.from.icao = "KQQB"
check(S.bothNew([leg, second], in: []) && !S.bothNew([leg, second], in: [watch("XX123", date: "2026-01-10")])
      && !S.bothNew([leg, second], in: [watch("XX123", date: "2026-01-10", origin: "QQB")])
      && !S.bothNew([leg, second], in: [watch("XX123", date: "2026-01-10", origin: "QQA")])
      && S.bothNew([leg, second], in: [watch("XX123", date: "2026-01-10", origin: "QQC")]) && !S.bothNew([leg], in: []),
      "Both legs: only two legs, and only when neither is in the list")
check(S.key(leg) == "XX123|QQA|\(dep)" && S.clean(" xx-0123 ") == "XX0123", "one flight, one key")

print(failed == 0 ? "DONE" : "DONE with \(failed) failed")
exit(failed == 0 ? 0 : 1)
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    cut = block(raw, "enum FlightScreens {")
    check(bool(cut) and not re.search(r"\b(View|Color|Font|Binding|EnvironmentObject|tracker\.|list\.|viewModel|AirportTable)\b", code(cut)),
          "the screen's words are plain values: nothing of the screen, the list, the tracker or the app's tables")
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "cut.swift").write_text("import Foundation\n\n" + cut + "\n")
        (work / "main.swift").write_text(MAIN)
        sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift", "FlightSearch.swift")]
        sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift")]
        sources += [str(work / n) for n in ("cut.swift", "main.swift")]
        built = subprocess.run([swiftc, "-swift-version", "5", *sources, "-o", str(work / "run")], capture_output=True, text=True)
        check(built.returncode == 0, "they compile for the Mac with the record and the pure half"
              + ("" if built.returncode == 0 else ": " + built.stderr[-4000:]))
        if built.returncode == 0:
            ran = subprocess.run([str(work / "run")], capture_output=True, text=True)
            lines = ran.stdout.splitlines()
            check(bool(lines) and lines[-1].startswith("DONE"), "and run to the end" + ("" if lines and lines[-1].startswith("DONE") else ": " + ran.stderr[-1500:]))
            seen = 0
            for l in lines:
                if l.startswith("ok   ") or l.startswith("FAIL "):
                    seen += 1
                    check(l.startswith("ok   "), l[5:])
            check(seen >= 30, "%d compiled checks ran" % seen)

print("app flight screen checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
