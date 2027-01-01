#!/usr/bin/env python3
"""The app's watch screens (#161, #163, #164, #166, #179): what they say.

"My flights and aircraft", adding a flight, the pick screen, the banner and
the chip are in ios/StratoScan/Views/WatchesView.swift. This reads the
Swift, as the other screen tests do: no simulator runs on the Mac that
builds the app, so what the screens look like is checked on a phone.

Held here: the words of the list, the rows, the banners and the pick screen
(each says "on screen", "your time" and "estimated" where it should, and
never "miles" or "filed route"); no real airline, flight or person in any
string; a number's route is asked for once, when the person has finished
typing; the screens never reach the relay themselves; the three lines that
hang the watches on the main screen; when an aircraft's details offer "This
flight" and "Alert me when it's near"; and the six operators that are not
scheduled airlines, left out of what a typed number may name.

With flight times (docs/flight-lookups.md): "Add a flight" opens the search
only when flight times can be looked up, decided once each time it is
opened; the toast with Undo; the rows', page's and chip's airline times;
the form's switch for delays, gate changes and cancellations; and the credit.
The search screen itself is held by tests/test_app_flight_screens.py.

Where swiftc is installed the last part cuts the worked-out parts of the
screens out of WatchesView.swift (`enum WatchWords`, the words; `enum
WatchForm`, what the add and edit screen saves) and compiles them for the Mac
with the real record and engine files and small stand-ins, then checks what
they say for a flight in each state, each banner, and a saved flight.

Run: python3 tests/test_app_watch_screens.py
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
TRACKER = IOS / "StratoScan/Models/WatchTracker.swift"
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
        if text[k] == "{":
            depth += 1
        elif text[k] == "}":
            depth -= 1
            if depth == 0:
                return text[i:k + 1]
    return ""


raw = (VIEWS / "WatchesView.swift").read_text()
view = code(raw)
content = code((VIEWS / "ContentView.swift").read_text())
details = code((VIEWS / "AircraftDetailView.swift").read_text())
settings = code((VIEWS / "SettingsView.swift").read_text())
tracker = code((IOS / "StratoScan/Models/WatchTracker.swift").read_text())
match = code((IOS / "StratoScan/Models/WatchMatch.swift").read_text())
airlines = (IOS / "Shared/AirlineTable.swift").read_text()
strings = re.findall(r'"((?:[^"\\\n]|\\.)*)"', view)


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


words = block(view, "enum WatchWords")

# ---- the file itself -----------------------------------------------------------
check(re.findall(r"^import (\w+)", raw, re.M) == ["SwiftUI"], "the screens import SwiftUI alone")
# The day: a calendar inside the form, never the compact pop-up, which closed
# at once whenever the form redrew.
pickers = re.findall(r"DatePicker\([^\n]*\n(?:[^\n]*\n){0,3}", view)
check(pickers and all(".datePickerStyle(.graphical)" in p for p in pickers),
      "every date picker on the watch screens is the in-form calendar, not the compact pop-up")
check("showCalendar.toggle()" in view and "focus = nil" in view.split("showCalendar.toggle()")[0][-200:],
      "the Date row closes the keyboard first, then opens or closes the calendar")
check(not re.search(r"\bRelayClient\b|\bURLSession\b|\bfetchView\b|\bURLRequest\b|\bwatchLook\b|\bqueueLookup\b", view),
      "the screens never reach the relay or the network themselves")
check(not re.search(r"\bprint\(|\bNSLog\b|\bos_log\b|\bLogger\b|\bdebugPrint\(|\bdump\(", view),
      "nothing about a watch is logged")
check(not re.search(r"UNUserNotificationCenter|requestAuthorization|UserNotifications", view),
      "no notification is raised and no permission is asked")
check("UserDefaults" not in view and re.findall(r"@AppStorage\(([^)]*)\)", view) == ["Palette.storageKey", "Palette.storageKey", "Self.foldedKey"],
      "nothing about a watch is kept in preferences: only the theme, and whether the card is folded")

# ---- the list (6.3) ------------------------------------------------------------
check('static let listTitle = "My flights and aircraft"' in words, "the list is My flights and aircraft")
check('static let sections = ["Upcoming", "In the air", "Landed", "Aircraft"]' in words,
      "its sections, in order: Upcoming, In the air, Landed, Aircraft")
check('"Nothing yet. Add a flight you are taking or meeting. While StratoScan is open on screen it looks for the flight, '
      'follows it, and tells you when it takes off, is on approach and lands."' in words, "what the empty list says")
check('static let addFlight = "Add a flight"' in words, "the button is Add a flight")
check('"For now StratoScan can only tell you while it is open on screen. Keep it open, or open it to check."' in words
      and "Text(WatchWords.foot)" in view, "the foot of the list says it only works on screen")
check('static let keptHere = "Kept on this phone only. Not in backups."' in words and "Text(WatchWords.keptHere)" in view,
      "and that the list is kept on this phone only, out of backups (the privacy review, F14)")
foot = re.search(r'static let foot = "([^"]*)"', words)
check(foot is not None and "radar" not in foot.group(1).lower(), "and promises nothing about a radar")
check("if section == 3 && !WatchTracker.tailWatches && rows.isEmpty { return [] }" in view,
      "Aircraft is a section only with tail watches on, or when the list already holds one")
sheet = block(view, "private struct WatchesSheet")
check(".disabled(list.readOnly)" in sheet and "if list.readOnly { Text(WatchWords.newerFile) }" in sheet
      and '"These were saved by a newer StratoScan."' in words,
      "a newer build's list cannot be added to, and says why")
check('.swipeActions(edge: .trailing)' in sheet and 'Button("Delete", role: .destructive) { delete(w) }' in sheet
      and "if !list.readOnly {" in block(sheet, ".swipeActions(edge: .trailing)"), "a row is deleted with a swipe, where the list can be written")
check("failed = !alerts.takeOff(w, from: list) ? (" in block(sheet, "private func delete(")
      and "if let failed {" in sheet, "and a delete that was not saved is said, not shown as done")

# ---- a row ---------------------------------------------------------------------
ROWS = [
    '"Starts looking \\(dayPart(t)), your time."',
    '"Add where it flies from and to, so it can be found"',
    '"Looking for it. Usually visible from when it taxis, 20 to 40 minutes before it leaves."',
    '"Is this it?"',
    '"On the ground at \\($0)"',
    '"In the air."',
    '"Lands in about \\(duration(etaS, spoken: spoken)) (about \\(clock(now + etaS)) your time, estimated)."',
    '"\\(miles(left, spoken: spoken)) to go."',
    '"Out of coverage since \\(clock($0))."', '"Position estimated."',
    '"On approach, about \\(duration(eta, spoken: true)) (estimated)"',
    '"Landed \\(clock($0)) your time"',
    'when StratoScan was opened"', '"; it was due about \\(clock($0)) your time (estimated)."',
    '"Probably landed about \\(clock($0)) your time (estimated; StratoScan was not open)."',
    '"Probably landed about \\(clock($0)) your time (estimated)"',
    '"On the ground at \\($0), not its destination."',
    '"Lost it."', '" Still looking."',
    '"Not found. The airports or date may be wrong, it may fly under another callsign, or its operator may have asked not to be tracked."',
    '"The public network is off, so only your radar can find it."',
    '"It will show here when it is on your map."',
    '"The shared network\'s allowance is used up for now. It will look again later."',
    '"Can\'t reach the network right now"',
    '"StratoScan only searches for scheduled airline flights. This one will show when it is on your map."',
]
for row in ROWS:
    check(row in words, "a row can say " + row[:70])
check('case .evening' not in words and '"on the evening of the \\(day)"' in words,
      "looking starts on a part of a day, by this phone's clock")
check("AirportTable.nearest(Coordinate(lat: heard.lat, lon: heard.lon), within: WatchMatch.landedNm)" in words,
      "an aircraft on the ground is at the nearest airport, never taken to be the origin")
line = block(words, "static func line(")
check("case .unreachable: text = sentence(text) +" in line, "a row keeps its last state and adds that the network can't be reached")
# every line with a clock time says whose clock, once
for text in re.findall(r'"((?:[^"\\\n]|\\.)*clock\((?:[^"\\\n]|\\.)*)"', words):
    if "Out of coverage since" in text or text.startswith("Left \\(origin) about \\(clock(off.at))"):
        continue        # the same line's landing time says it
    check(text.count("your time") == 1, "a time is this phone's and says so once: " + text[:60])
check('static func clock(_ t: Int) -> String' in words and "time: .shortened" in block(words, "static func clock("),
      "times are shown on this phone's clock")
for text in strings:
    if re.search(r"\babout \\\(clock|Lands in about|On approach, about|out \(estimated\)", text):
        check("estimated" in text, "a worked-out time is called an estimate in words: " + text[:60])
check('spoken ? (n == 1 ? "1 nautical mile" : "\\(n) nautical miles") : "\\(n) nm"' in words,
      "distances are nm, and VoiceOver says nautical miles")
check(not any(re.search(r"(?<!nautical )\bmiles?\b", plain(s)) for s in strings), "no string says miles")
check(not any(re.search(r"filed route|flight plan", s, re.I) for s in strings), "a route is never called filed")
check("static func spoken(" in words and ".accessibilityLabel([WatchWords.spoken(" in sheet
      and "turbulence.next(w.id, now: now, spoken: true)]" in sheet
      and ".accessibilityElement(children: .ignore)" in sheet, "a row reads as one sentence")
check('return name(w) + " · " + note' in words and "note" not in block(words, "static func bannerTitle(")
      and "note" not in block(words, "static func bannerDetail("),
      "the note is the row's second name, and is never put in a banner")
check("WatchFlightNumber.display(n)" in block(words, "static func name("), "a flight is named as it was typed, spaced")

# ---- a tap on a row ------------------------------------------------------------
tap = block(sheet, "private func tap(")
check("if case .doubtful = tracker.status[w.id] { path.append(.pick(w.id)); return }" in tap
      and "if shows(w) { show(w.id) } else { path.append(.page(w.id)) }" in tap
      and "hasPosition(w) && !WatchWords.ended(w) && tracker.canOpen(w.id)" in block(sheet, "private func shows("),
      "every row has one tap: pick, follow on the map when it can be followed, or its page")
show = block(sheet, "private func show(")
check("close()" in show and "tracker.open(id)" in show and "asyncAfter" in show,
      "a flight with a position closes the sheet, then is followed and its details opened")
page = block(view, "private struct WatchPage")
check("if !WatchWords.ended(w), tracker.canLookAgain(w.id) {" in page
      and "lookedNote = tracker.lookAgain(w.id) ? WatchWords.lookingAgain : WatchWords.lookedLately" in page
      and '"Looked a few minutes ago. It will look again soon."' in words
      and "if let lookedNote { Text(lookedNote)" in page,
      "Look again is there only when it can do something, and says when it did not")
check('Button("Look again") {' in page
      and 'Button("Not this aircraft") { failed = tracker.reject(w.id) ? nil : notSaved }' in page
      and "Text(WatchWords.trailNote)" in page
      and '"The trail is only drawn for the time StratoScan was open; gaps are dashed."' in words,
      "a flight's page has Look again, Not this aircraft, and what the trail shows")
check("viewModel.followHex == nil, !viewModel.isDemo" in block(page, "private func centreMap(")
      and "viewModel.goTo(" in page, "the map behind a flight's page goes to its origin, leaving a follow alone")
# a flight added at the radar (#212): the radar's own, so it is asked first and can't be edited here
check('Button("Delete") { endToast(); asking = w }.tint(.red)' in sheet and "if w.fromRadar == nil { confirmDelete = true } else { asking = w }" in page
      and ".modifier(RemoveEverywhere(asking: $asking) { delete($0) })" in sheet and ".modifier(RemoveEverywhere(asking: $asking) { remove($0) })" in page
      and "Button(WatchAlertWords.removeYes, role: .destructive) { remove(w) }" in block(view, "private struct RemoveEverywhere"),
      "one added at the radar goes only after the person is told it goes everywhere, from the list and from its page")
check("w.target.kind == .flight, w.fromRadar == nil, !list.readOnly" in page and "if w.fromRadar == nil { WatchShownSection(" in page
      and "if w.fromRadar != nil { Text(WatchAlertWords.addedNote) }" in page and sheet.count("alerts.addedOn(w)") == 2 and "alerts.addedOn(w)" in page,
      "it has no Edit and no \"Show on\", and says where it was added, spoken too")
check("applicationState != .background { await alerts.look(unit: nil) }" in sheet and "if back { Task { await askRadar() } }" in sheet
      and re.search(r"\n        \}\s*\n        \.task \{\n            await askRadar\(\)\n[^}]*while !Task\.isCancelled \{[^}]*await alerts\.lookWhileOpen\(\)", view) and "WatchListReporter.lookEveryS" in sheet and "$0.id == id || ($0.fromRadar == nil && !before" in sheet,
      "the radar's flights are asked for only while the list is on screen, and Undo never takes one of them")
check(page.count(".disabled(list.readOnly)") == 4 and 'Button("Delete", role: .destructive) { remove(w) }' in page
      and 'Button("Stop alerts for this aircraft", role: .destructive) { remove(w) }' in page
      and "if !alerts.takeOff(w, from: list) {" in block(page, "private func remove(") and "failed = notSaved" in block(page, "private func remove(") and "if let failed { Text(failed)" in page,
      "Delete, Not this aircraft and Stop are off for a newer build's list, and one that was not saved says so and stays")
# A flight's page: "Tell me when it" is the form's own switches, each saved
# as it is turned (#226).
fpage = block(page, "@ViewBuilder private func flight(")
check("ForEach(WatchForm.offered(hasRadar: viewModel.hasRadar), id: \\.self) { m in" in fpage
      and "Toggle(WatchWords.moment(m), isOn: Binding(get: { w.moments.contains(m) }, set: { turn(m, on: $0) }))" in fpage
      and 'Text("Tell me when it")' in fpage and "Text(WatchWords.onScreenOnly)" in fpage
      and "ForEach(w.moments" not in fpage,
      "a flight's page shows the form's switches, the radar's only with a radar, not a list of words")
check("let locked = list.readOnly || WatchWords.ended(w)" in fpage and fpage.count(".disabled(locked)") == 2,
      "the page's switches are off for a newer build's list and for a flight that is over")
check("if w.schedule != nil {" in fpage and "Toggle(WatchWords.timesSwitch" in fpage
      and "w.scheduleAlerts ?? ((w.role ?? .following) != .following)" in fpage
      and "editing?.schedule != nil" in block(view, "struct WatchFlightForm")
      and "alerts = w.scheduleAlerts ?? (role != .following)" in block(view, "struct WatchFlightForm"),
      "the airline's times switch is on the page where Edit offers it, showing what Edit would")
turn = block(page, "private func turn(")
saved = block(page, "private func saved(")
check("WatchForm.turned(w.moments, m, on: on)" in turn and "saved(w)" in turn
      and "w.scheduleAlerts = on" in block(page, "private func turnTimes(")
      and "tracker.edited(w)" in saved and "switchFailed = notSaved" in saved
      and "AccessibilityNotification.Announcement(notSaved).post()" in saved
      and "if let switchFailed { Text(switchFailed).foregroundColor(.red) }" in fpage,
      "a switch is saved through the tracker as Edit saves, and one not saved is said under the switches and read out")
check('.accessibilityLabel("Tell me when it " + WatchWords.moment(m))' in fpage, "VoiceOver reads each switch as a whole sentence")
check('"Not seen yet"' in words and '"Last near your radar on \\(dayAndClock(at)) your time."' in words,
      "an aircraft's row says when it was last near, or that it has not been seen")

# ---- adding a flight -----------------------------------------------------------
form = block(view, "struct WatchFlightForm")
check('TextField("XX 123", text: $typed)' in form, "the number's hint is XX 123")
check('"I\'m on it"' in words and '"I\'m meeting it"' in words and '"Just following"' in words, "the three roles")
check('"the day it arrives"' in words and '"the day it leaves"' in words
      and '"The day at the arrival airport"' in words and '"The day at the departure airport"' in words,
      "the date is the day it leaves or the day it arrives, and says where")
check("if !dateIsChosen { dateIs = role == .meeting ? .arrival : .departure }" in form,
      "someone meeting a flight is asked for the arrival day by default")
check("byAdding: .day, value: -1" in form and "byAdding: .year, value: 1" in form, "from yesterday to a year ahead")
check('"Air traffic control calls it \\(cs)."' in form and 'Button("Change")' in form
      and '"Operated by another airline? Choose it."' in form, "the callsign is shown, and can be changed")
check('"From \\(Self.stop(stops[0])) to \\(Self.stop(stops[1])), from route records, which can be out of date."' in form
      and '"Not right? Choose airports"' in form and '"Which part of the flight?"' in form,
      "a route from the records says where it is from, and can be put right")
check('"We couldn\'t find a route for \\(callsign). The flight may use a different callsign. You can choose the airports, '
      "or tap the aircraft on the map and choose 'Track this flight'.\"" in words
      and '"Can\'t reach the network right now. Choose the airports, or save and StratoScan will try again."' in words,
      "no route, and no answer, are said at once with what to do")
check('static let unknownAirline = "We don\'t know that airline\'s code yet. Type what air traffic control calls the flight '
      '(three letters and the number)."' in words
      and '"Which airline?"' in form, "an unknown code and a code two airlines hold")
check("Track this flight" not in re.search(r'static let unknownAirline = "([^"]*)"', words).group(1),
      "an airline the app does not know is not sent to a button its aircraft never has (F9)")
check('"takes off"' in words and '"is picked up by my radar"' in words and '"is on approach"' in words
      and '"lands"' in words and 'Text("Tell me when it")' in form
      and "private var offered: [Watch.Moment] { WatchForm.offered(hasRadar: viewModel.hasRadar) }" in form
      and "[.tookOff, .heard, .approach, .landed].filter { $0 != .heard || hasRadar }" in block(view, "enum WatchForm"),
      "Tell me when it: four switches, the radar's only with a radar")
check("WatchRules.defaultMoments(target: Watch.Target(kind: .flight), role: role)" in form,
      "the switches start as the rules say for the role")
check('Section("Note (stays on this phone)")' in form, "the note stays on this phone, and says so")
check("@State private var showOnRadar = true" in form and "showOnRadar = w.showOnRadar" in block(form, "private func load(")
      and "Toggle(WatchAlertWords.showSwitch(radar.name), isOn: $showOnRadar)" in form and "if let radar = alertsClosed.showsOn {" in form
      and view.count("showOnRadar: showOnRadar") == 2 and "w.showOnRadar = showOnRadar" in block(form, "private func save("),
      "a flight is shown on the radar until made private, and is private from its first save (#168)")
check("w.showOnRadar = on" in block(view, "private func turnShown(") and "WatchShownSection(watch: w, locked: locked" in view,
      "its page has the same switch")
check("WatchWords.onScreenOnly" in form
      and '"For now StratoScan can only tell you while it is open on screen."' in words,
      "under the switches: only while it is open on screen")
save = block(form, "private func save(")
check("case .failed: refuse(list.readOnly ? WatchWords.newerFile : WatchWords.notSaved)" in save
      and "case .added(let w):" in save and "            done()\n" in save[save.index("case .added(let w):"):save.index("case .refused")]
      and "if tracker.edited(w) { done() } else { refuse(" in save
      and '"Couldn\'t save. Try again."' in words, "nothing is shown as saved that was not")
check("if chooseAirports, route.origin == nil, route.destination == nil { tracker.routeTurnedDown(w.id) }" in save,
      "a flight saved after 'Not right? Choose airports' with none chosen keeps no looked-up route")
refuse = block(form, "private func refuse(")
check("saveFailed = why" in refuse and "AccessibilityNotification.Announcement(why).post()" in refuse
      and "refuse(problem ?? WatchWords.chooseAirline)" in save and "if let saveFailed { Text(saveFailed)" in form,
      "a number that cannot be read is said beside the button too, and read out")
check(save.index("if changing {") < save.index("guard let cs = callsign") and "takeByHand()" in save
      and "if changing { refuse(byHandProblem ?? WatchWords.notACallsign); return }" in save,
      "a callsign typed after Change is taken when the flight is added, or the flight is not saved")
check("WatchForm.new(typed: typed, callsign: cs," in save and "WatchForm.edited(old, role: role," in save
      and "matched: made.matched" in save, "what is saved is worked out in one place a test can run")
check("dbFlags: nil, rarePrivate: nil, category: nil" in save and "Watch.Place(kind: .open)" in save
      and "groups: NotableGroups.shared" in save, "a flight is added through the list's own rules")

# the route is asked once, when the person has finished typing (the #150 review, F1)
check(len(re.findall(r"tracker\.askRoute\(", view)) == 1
      and "if mayAsk(cs) { tracker.askRoute(callsign: cs) }" in block(form, "private func use("),
      "one place asks for a route, and only for a callsign that was settled on")
check(".onChange(of: typed" not in form and "WatchFlightNumber.parse(text" in block(form, "private func finished(")
      and "guard let text = WatchForm.settle(typed, after: settled) else { return }" in block(form, "private func finished(")
      and ".onSubmit { finished() }" in form
      and ".onChange(of: focus) { was, now in if was == .number && now != .number { finished() } }" in form,
      "a number is read on leaving the field or pressing done, never for each character, and once")
may = block(form, "private func mayAsk(")
check("WatchTracker.routeLookupForAbsentFlights && viewModel.networkOn && !viewModel.isDemo" in may
      and "WatchFlightNumber.isScheduledAirline(callsign: cs, airlines: WatchTracker.airlines)" in may,
      "only with the switch and the network on, and only for a scheduled airline's flight (F5)")
check('static let airlineOnly = "StratoScan only searches for scheduled airline flights. This one will show when it is on your map."' in words
      and "case .airlineOnly: return airlineOnly" in words
      and "if !WatchFlightNumber.isScheduledAirline(callsign: cs, airlines: WatchTracker.airlines) {\n" in form
      and "Text(WatchWords.airlineOnly)" in form,
      "a flight that isn't a scheduled airline's says, on its row and as it is added, that it is found only on the map (F5)")
check("use(icao + cs.dropFirst(3))" in form and "WatchTracker.airlines.filter" in block(form, "private func partners("),
      "another airline is one the person picks, from the scheduled ones: never a batch")

# ---- the pick screen -----------------------------------------------------------
pick = block(view, "private struct WatchPick")
check('static let pickTitle = "Which one is your flight?"' in words and 'Button("This one") { choose(a.hex) }.disabled(list.readOnly)' in pick
      and 'Button("None of these") { choose(nil) }.disabled(list.readOnly)' in pick,
      "Which one is your flight? This one, or None of these")
check("if tracker.choose(id, hex: hex) {" in block(pick, "private func choose(") and "failed = list.readOnly" in block(pick, "private func choose(")
      and "if let failed { Text(failed)" in pick, "the pick screen goes back only when the choice was saved")
reason = block(words, "static func reason(")
check("case .several, .noOrigin: return nil" in reason
      and '"This one is flying level near \\(origin). It may be arriving there, not leaving."' in reason
      and 'close to midnight there, so it could be \\(which). Is it yours?"' in reason
      and 'let verb = a.ground ? "is at" : "left"' in reason, "why the person is asked, for each kind of doubt")
check('"near \\(code)"' in words and '"\\(miles(WatchMatch.distanceNm([lat, lon], d))) from \\(code)"' in words,
      "each candidate says where it is")

# ---- banners (8) ---------------------------------------------------------------
BANNERS = [
    '"\\(b.name) took off"', '"\\(b.name) has taken off"', '"\\(b.name) is picked up by your radar"',
    '"\\(b.name) is near you"', '"\\(b.name) is near your radar"', '"\\(b.name) is on approach"',
    '"\\(b.name) is on approach, picked up by your radar"', '"\\(b.name) landed"', '"\\(b.name) has landed"',
    '"\\(b.name) probably landed"', '"\\(b.name) is on the map"', '" and \\(more) more were" : " was") + " added on \\(radar ?? "your radar")"',
    '"Left \\(origin) about \\(time) your time (estimated)."',
    '"\\(miles($0, spoken: spoken)) from your radar."', '"\\(miles($0, spoken: spoken)) away."',
    '"About \\(duration($0, spoken: true)) out (estimated)."',
    '"At \\($0), \\(time) your time."',
    '"On the ground\\(at). It was due about \\(time) your time (estimated)."',
    '"\\(near) \\(time) your time (estimated)."',
    '"About \\(time) your time (estimated). StratoScan was not open."',
]
for b in BANNERS:
    check(b in words, "a banner can say " + b[:70])
chip = block(view, "struct WatchChip")
check("static let bannerS = 12" in chip and "var left = tracker.bannerTold?.left ?? Self.bannerS" in chip and "if tracker.bannerTold?.id != banner.id {" in chip and "if !Self.covered { left -= 1 }" in chip
      and "if !Task.isCancelled && !voiceOver && tracker.banner?.id == banner.id { tracker.dismissBanner() }" in chip,
      "a banner stays 12 seconds, and until dismissed while VoiceOver is running")
covered = block(chip, "private static var covered: Bool")
# a sheet at half height, an aircraft's details, leaves the banner in sight (#224)
check("let over = window.rootViewController?.presentedViewController else { return false }" in covered
      and "guard over.sheetPresentationController != nil, over.presentedViewController == nil else { return true }" in covered
      and ".minY < window.bounds.height / 3" in covered
      and "if let banner = tracker.banner {" in sheet and "Text(WatchWords.bannerTitle(banner))" in sheet,
      "its seconds are not counted under a sheet, and the list shows the same words")
check("if banner.kind != .onTheMap { UIImpactFeedbackGenerator(style: .light).impactOccurred() }" in chip
      and "AudioServices" not in view and "AVAudio" not in view, "a short haptic for a moment or a flight added, and no sound")
check("AccessibilityNotification.Announcement(" in chip
      and '.accessibilityHint(tracker.canOpen(b.watch) ? "Shows it on the map" : "Opens its page")' in chip,
      "the banner is announced, and is a button that shows it on the map, or opens its page when it cannot")
tapped = block(chip, "private func bannerView(")
check("if tracker.open(b.watch) {" in tapped and "tracker.pageAsked = b.watch" in tapped and "showing = true" in tapped
      and "path = [.page(id)]" in block(sheet, "private func takePage(") and ".onAppear { takePage() }" in sheet,
      "a tap follows it and opens its details; a flight that is over, or cannot be followed, opens its page")
check(".transition(.opacity)" in chip and ".transition(.move" not in chip, "it fades, as the follow chip does")
check('"Lands in about \\(duration(eta)) (estimated)"' in words
      and "ForEach(shown)" in block(chip, "private func card(") and "if folded && !wall { badge(all.count).transition(.opacity) } else { card(all)" in chip,
      "a row for each flight in the air, with when it lands (#259)")
check('"An aircraft was removed from your list because it can no longer be watched."' in words
      and "tracker.dismissRemovedNote()" in chip, "an aircraft removed from the list is said once")

# ---- the main screen: three lines ----------------------------------------------
check(content.count(".modifier(WatchesHost(viewModel: viewModel, showing: $showWatches, added: $addedFlight))") == 1,
      "the main screen hangs the watches on with one modifier")
check(content.count("WatchChip(viewModel: viewModel, showing: watchesOverDetails, wall: inWallMode,") == 1
      and content.index("private func cards(") < content.index("followChip\n") < content.index("WatchChip(viewModel:") < content.index("ApproachCard(pal:"),
      "the chip is one line of the cards over the map, after the follow chip")
bar = content[content.index("HStack(spacing: ContentView.barSpacing)"):content.index(".font(.system(size: 17 * ui))")]
check(bar.count("Button { overDetails { showWatches = true } }") == 1 and 'Image(systemName: "airplane")' in bar
      and '.accessibilityLabel("My flights and aircraft")' in bar
      and bar.index('"magnifyingglass"') < bar.index("showWatches = true") < bar.index('"book.closed"'),
      "the top bar has an airplane button, My flights and aircraft, on the right")
check("let group: CGFloat = 4 * 44 + 3 * Self.barSpacing + (wall ? 44 + Self.barSpacing : 0)" in content,
      "the logo is fitted with four buttons counted on the right: below the bar on every iPhone")
check("private func showsWatchButton(_ width: CGFloat) -> Bool { width >= 360 }" in content,
      "a window too narrow for the button reaches the list from Settings")
check("showSky = false; showLogbook = false; showSettings = false; showWatches = false" in content,
      "an alert that was tapped closes the list as it closes the other sheets")
host = block(view, "struct WatchesHost")
check(".sheet(isPresented: $showing)" in host and ".environmentObject(tracker)" in host
      and "tracker.attach(list: list, model: viewModel)" in host and "@StateObject private var tracker = WatchTracker()" in host,
      "the host makes the one tracker, hands it down, and shows the list")
check('Button("My flights and aircraft") { dismiss(); openWatches() }' in settings
      and "SettingsView(viewModel: viewModel, location: location, openWatches:" in content,
      "Settings has a line for the list too")

# ---- an aircraft's details -----------------------------------------------------
check("if let p, !viewModel.isHidden(hex) { WatchDetailActions(viewModel: viewModel, plane: p) }" in details,
      "the details offer the watch buttons, never for a hidden aircraft")
acts = block(view, "struct WatchDetailActions")
check("if let tracker, !viewModel.isHidden(plane.hex)" in acts, "and the buttons themselves check it again")
check("} else if tracker.canBeMyFlight(plane) {" in acts and 'LineButton("Track this flight", line: alerts.trackLine(hasRoute: tracker.knowsWhereTo(plane)))' in acts
      and "tracker.myFlight(plane)" in acts,
      "Track this flight: only when the tracker says the callsign is a scheduled airline's (F9)")
check(acts.count("if WatchTracker.tailWatches {") == 2 and "case .watch where plane.fromFeed:" in acts
      and 'LineButton("Alert me when it\'s near", line: "This aircraft, on any flight, until you remove it")' in acts and acts.index("if WatchTracker.tailWatches {") < acts.index('"Alert me when it\'s near"'),
      "Alert me when it's near: only with the switch on, for a record the radar itself identified")
check('LineButton("Stop alerts for this aircraft", line:' in acts and "said = tracker.stopAlerts(id) ? nil :" in acts
      and "Text(WatchWords.notIdentified)" in acts and "Text(WatchWords.cantBeWatched)" in acts
      and '"For alerts when it\'s near, your radar must hear it first."' in words
      and '"This aircraft can\'t be watched."' in words, "what it says once watched, not identified, or refused")
check("@Environment(\\.watchTracker) private var tracker" in acts and "static let defaultValue: WatchTracker? = nil" in view,
      "details shown where there is no tracker offer nothing")
# the answers to the privacy review's questions 1 to 4 (#150)
for name, on in (("routeLookupForAbsentFlights", True), ("asksNetwork", True), ("tailWatches", True), ("timedLandingNotice", False)):
    check(re.search(r"static let %s = %s\b" % (name, "true" if on else "false"), tracker) is not None,
          "the switch %s is %s, as the privacy review settled" % (name, "on" if on else "off"))

# ---- no real airline, flight or person in a string -----------------------------
real_codes = set(re.findall(r'^\s*"([A-Z]{3})": Airline\(', airlines, re.M))
real_iata = set(re.findall(r'iata: "([A-Z0-9]{2})"', airlines))
real_names = re.findall(r'Airline\(name: "([^"]+)"', airlines)
check(len(real_codes) == 36, "the app's table has 36 operators (%d)" % len(real_codes))
bad = []
for s in strings:
    said = plain(s)
    # a code and a number: "XX 123", "XXX123"
    for head in re.findall(r"\b([A-Z]{3}|[A-Z][A-Z0-9]|[0-9][A-Z]) ?\d{1,4}\b", said):
        if head in real_codes or head in real_iata:
            bad.append(s)
    if any(n.lower() in said.lower() for n in real_names):
        bad.append(s)
check(not bad, "no string names a real airline or its flight: %s" % bad[:3])
examples = sorted(set(re.findall(r"\b(?:[A-Z]{2,3} ?\d{2,4})\b", " ".join(plain(s) for s in strings))))
check(examples == ["XX 123", "XXX123"], "the only flights in the words are XX 123 and XXX123: %s" % examples)
check(not re.search(r"\b[NG]-?[0-9][0-9A-Z]{2,5}\b", " ".join(strings)), "no registration is in a string")
check(not re.search(r"\b(19|20)\d\d-\d\d-\d\d\b", view), "no date is written into the screens")

# ---- flight times (docs/flight-lookups.md; the design's 3.1, 3.6, 3.9, 4.3) ------
add = block(sheet, "private func openAdd(")
check("if FlightSearch.looksUpTimes && viewModel.flightClient.available {" in add and 'path.append(.search("", nil))' in add
      and "path.append(.add)" in add and "Button { openAdd() }" in sheet,
      "Add a flight opens the choices; the search for times only with looksUpTimes on, decided once as it opens")
check("case .add:\n                    SearchChoices(adding: true)" in sheet and "added: took)" in sheet[sheet.index("case .find(let page):"):sheet.index("case .addTyped(let typed")],
      "by its number or its route, and one added goes back to the list")
check("withoutChecking: { typed, day in path.append(.addTyped(typed, day)) }" in sheet
      and "path.append(.addPrefilled)" in sheet and "startTyped: typed, startDay: day" in sheet
      and "prefill: prefill, added: took" in sheet,
      "the search's Add without checking and Change alerts and add a note open the form")
check(".task { await viewModel.flightClient.refreshStatus() }" in sheet, "the list asks the relay whether flight times are on as it appears")
toastend = block(sheet, "private func endToast(")
check('Button("Undo") { undo(toast.ids) }' in sheet and "10 - Date().timeIntervalSince(shown.at)" in toastend
      and "if voiceOver || switchControl || left <= 0" in toastend
      and "endToast()" in block(sheet, "private func tap(") and "endToast()" in add and "endToast()" in block(sheet, "private func delete("),
      "Added ..., with Undo: it stays until the next action and at least 10 s; with VoiceOver or Switch Control until the next action")
check('if undoable.contains(w.id) { Button("Undo add") { undo([w.id]) } }' in sheet
      and '.accessibilityActions {' in block(sheet, "private func row(")
      and "AccessibilityNotification.Announcement(text).post()" in block(sheet, "private func took("),
      "the new row offers Undo add as a swipe and a VoiceOver action, and the adding is read out")
took = block(sheet, "private func took(")
check("$0.created >= now - 120" in took and "path.removeAll()" in took and "highlighted = id" in took,
      "Undo takes back only what was just added, and the list shows the new row marked")
check("if list.watches.contains(where: { $0.schedule != nil || $0.lookup != nil }) {" in sheet
      and "Link(WatchWords.credit, destination: URL(string: WatchWords.creditURL)!)" in sheet,
      "the list's foot credits the airline's times when a row shows them")
check('static let credit = "Flight times: AeroDataBox"' in words and 'static let creditURL = "https://aerodatabox.com"' in words
      and "noreferrer" not in view and not re.search(r"partner|powered by|official", " ".join(strings), re.I),
      "the credit is from AeroDataBox, never a partner or powered by")
times = block(page, "private func times(")
check('Button("Check again") { tracker.checkAgain(w.id) }' in times and ".disabled" not in times
      and "WatchWords.upToDate(s.fetchedAt, next: FlightSearch.nextCheck(w, now: now), now: now)" in times
      and "Link(WatchWords.credit" in times and "Text(WatchWords.notForNavigation)" in times and 'Text("Times")' in times,
      "the flight's page has its Times, Up to date as of, Check again (always there) and the credit")
check("Text(WatchWords.notInSchedule)" in times and 'Button("Search again") { path.append(.search(' in times
      and "Text(WatchWords.notLive)" in times and "Label(said.words, systemImage: said.symbol)" in times,
      "a flight no longer in the schedule says so and searches again; times not live say so; the status has words and a symbol")
endrow = block(page, "private func endRow(")
check(".strikethrough()" in endrow and r"\u{2192}" not in view and "\u2192" not in view and "->" not in "".join(strings),
      "a changed time is struck through, never an arrow")
check("plannedHex" not in view and "matched?.reg" not in times, "no screen shows the planned aircraft's address, or a registration from a lookup")
check('static let timesSwitch = "Delays, gate changes and cancellations"' in words
      and "Toggle(WatchWords.timesSwitch, isOn: Binding(get: { alerts }, set: { alerts = $0; alertsChosen = true }))" in form
      and "if !alertsChosen { alerts = role != .following }" in form,
      "the form's switch for delays, gate changes and cancellations: on for on it and meeting, off for following")
check("\"From \\(Self.end(p.leg.from)) to \\(Self.end(p.leg.to)), from the airline's schedule.\"" in form
      and "tracker.searched(p.leg, answer: p.answer, role: role, also: nil, showOnRadar: showOnRadar)" in view
      and "w.scheduleAlerts = alertsChosen ? alerts : nil" in view,
      "a result's form keeps the airline's number, day and airports, and is added by the tracker with the person's choices")
bt = block(words, "static func bannerTitle(")
check("guard case .moment(let fired) = b.kind else { return b.name }" in bt and "switch b.kind" not in bt
      and "schedule" not in bt and "schedule" not in block(words, "static func bannerDetail("),
      "a banner over the map never says the airline's times (AeroDataBox is never on the map)")
news = block(view, "private struct WatchNewsRow")
check("WatchWords.changeTitle(news.name, news.change)" in news and "WatchWords.changeDetail(news.change, schedule: news.schedule)" in news
      and "ForEach(tracker.news.reversed()) { n in WatchNewsRow(news: n) }" in sheet
      and 'Text("From the airline")' in sheet and "ForEach(airlineNews.reversed()) { n in WatchNewsRow(news: n) }" in page,
      "the airline's changes are said in the list and on the flight's page, in the airport's time")
check(view.count("Text(WatchWords.notForNavigation)") >= 3
      and 'static let notForNavigation = "Informational only. Not for navigation or safety."' in words,
      "beside each credit: informational only, not for navigation")
for text in ('"\\(name) is delayed"', '"\\(name) gate change"', '"\\(name) is cancelled"',
             "time, \\(min) min late (airline's time).", '"Now gate \\(now) (was \\(was))."',
             '"The airline lists it as cancelled. Check with the airline."'):
    check(text in words, "a change of the airline's times can say " + text[:60])
# ---- AeroDataBox never on the map (decided 2026-12-18) ----------------
# Every piece of code that draws over or on the map, and what it may not read.
ADB_FIELDS = (".schedule", "schedule?", "schedule!", ".lookup", "tracker.news", "callsignNews", "plannedHex", "FlightSearch.",
              "flightClient", "WatchNewsRow", "notForNavigation", "WatchWords.credit")
radar_view = code((VIEWS / "RadarView.swift").read_text())
map_view = code((VIEWS / "MapBackgroundView.swift").read_text())
sky_view = code((VIEWS / "SkyView.swift").read_text())
content_view = code((VIEWS / "ContentView.swift").read_text())
tracker_src = code(TRACKER.read_text())
drawing = {
    "the chip and banner over the map (WatchChip)": chip,
    "the chip's words (WatchWords.chip)": block(words, "static func chip("),
    "a banner's title (WatchWords.bannerTitle)": block(words, "static func bannerTitle("),
    "a banner's line (WatchWords.bannerDetail)": block(words, "static func bannerDetail("),
    "the marks the map draws (WatchTracker.mark(for:))": block(tracker_src, "private func mark(for w: Watch, now: Int)"),
    "a moment's banner (WatchTracker.banner(for:))": block(tracker_src, "private func banner(for fired: Watch.Fired"),
    "the radar map (RadarView.swift)": radar_view,
    "the map background (MapBackgroundView.swift)": map_view,
    "Sky view (SkyView.swift)": sky_view,
    "the main screen (ContentView.swift)": content_view,
}
for name, text in drawing.items():
    check(len(text) > 200, "found: %s" % name)
    hit = [f for f in ADB_FIELDS if f in text]
    check(not hit, "no AeroDataBox field is read by %s: %s" % (name, hit))
check("case schedule" not in block(tracker_src, "struct Banner: Identifiable, Equatable"),
      "a banner over the map has no kind for the airline's times")
add = block(tracker_src, "private func add(_ leg: FlightSearch.Leg")
take = block(tracker_src, "private func take(_ a: FlightSearch.Answer")
for name, text in (("adding from a search", add), ("a refresh", take)):
    check("w.matched" not in text.replace("w.matched?.origin", "") and "originPos" not in text and "destinationPos" not in text
          and "w.target.callsign =" not in text and "matched: nil" in add,
          "%s puts nothing of the lookup into what the map draws (airports, path, callsign)" % name)
check("raise(" not in take and "raise(" not in block(tracker_src, "private func lookedUp(") and "tell(change, of: w)" in tracker_src,
      "the airline's changes are told in the list, never raised as a banner over the map")

# ---- the six operators that are not scheduled airlines -------------------------
left = re.search(r"static let leftOut: Set<String> = \[([^\]]*)\]", match)
check(left is not None and set(re.findall(r'"([A-Z]{3})"', left.group(1))) == {"EJA", "LXJ", "FDX", "UPS", "GTI", "ABX"},
      "the two fractional operators and the four cargo airlines are left out of what a number may name")
check("static let airlines = WatchAirlines.scheduled(Array(AirlineTable.byICAO.keys))" in tracker
      and "static let iataToIcao = WatchAirlines.iataToIcao(" in tracker,
      "the screens read the airlines from the tracker's list, made less those six")
check("AirlineTable.byICAO[icao]?.name ?? icao" in form and "AirlineTable.byICAO.keys" not in view
      and "WatchTracker.iataToIcao" in form,
      "the add screen names an airline from the app's table, and offers only the scheduled ones")

# ---- compiled: what the words say, and what the form saves -----------------------
STANDINS = r'''
import Foundation

struct Airport: Equatable {
    let iata: String
    let shortCity: String
    let coordinate: Coordinate
    var code: String { iata }
}
enum AirportTable {
    // made-up airports, and RDU
    static let all = [
        Airport(iata: "QQA", shortCity: "Example City", coordinate: Coordinate(lat: 33.5, lon: -84.5)),
        Airport(iata: "RDU", shortCity: "Raleigh", coordinate: Coordinate(lat: 35.8776, lon: -78.7875)),
    ]
    static func byCode(_ code: String) -> Airport? { all.first { $0.iata == code.uppercased() } }
    static func nearest(_ c: Coordinate, within nm: Double) -> Airport? {
        all.first { WatchMatch.distanceNm([c.lat, c.lon], [$0.coordinate.lat, $0.coordinate.lon]) <= nm }
    }
}
extension NotableGroups { static let shared: NotableGroups = .empty }
'''

MAIN = r'''
import Foundation

var failed = 0
func check(_ ok: Bool, _ what: String) {
    print((ok ? "ok   " : "FAIL ") + what)
    if !ok { failed += 1 }
}
typealias W = WatchWords
let O = [33.5, -84.5], D = [35.8776, -78.7875]
let T = 1_768_066_680
let now = T + 600

func flight(_ state: Watch.State?, hex: String? = "a00001", _ more: (inout Watch.Matched) -> Void = { _ in }) -> Watch {
    var m = Watch.Matched(hex: hex, origin: "QQA", destination: "RDU")
    m.state = state
    m.originPos = O
    m.destinationPos = D
    m.lastSeenAt = T
    if hex != nil { m.last = Watch.Heard(lat: 34.6, lon: -81.7, altFt: 30000, ground: false, gs: 420, track: 60, at: T, antenna: false) }
    more(&m)
    return Watch(id: UUID(), created: T, target: .init(kind: .flight, number: "XX123", date: "2026-01-10", callsign: "XXX123"),
                 role: .meeting, place: .init(kind: .open), moments: [.tookOff, .approach, .landed], showOnRadar: false,
                 secret: Data([1, 2, 3]), note: nil, matched: m)
}
func mark(_ w: Watch, eta: Int?, left: Double? = nil, estimated: Bool = false) -> WatchMark {
    WatchMark(id: w.id, kind: .flight, hex: "a00001", name: "XX 123", tag: "XXX123", state: w.matched?.state ?? .waiting,
              position: [34.6, -81.7], estimated: estimated, leftNm: left, etaS: eta)
}
func line(_ w: Watch, _ status: WatchTracker.Status? = .found, eta: Int? = nil, left: Double? = nil, radar: Bool = true) -> String {
    W.line(w, status: status, mark: mark(w, eta: eta, left: left), hasRadar: radar, now: now)
}

// ---- durations, and the landing line
check(W.duration(4_800) == "1 h 20 min" && W.duration(4_800, spoken: true) == "1 hour 20 minutes", "80 minutes is 1 h 20 min")
check(W.duration(3_600) == "1 h" && W.duration(59) == "1 min" && W.duration(1) == "1 min" && W.duration(7_260, spoken: true) == "2 hours 1 minute"
      && W.duration(60, spoken: true) == "1 minute", "whole hours, a minute at least, and one of each said as one")
check(W.lands(4_800, now: now, spoken: false) == "Lands in about 1 h 20 min (about \(W.clock(now + 4_800)) your time, estimated)."
      && W.lands(0, now: now, spoken: false) == nil && W.lands(nil, now: now, spoken: false) == nil,
      "the landing line has the time to go first, then the clock time, and is an estimate; none without a time")
check(W.miles(312.4) == "312 nm" && W.miles(1, spoken: true) == "1 nautical mile" && W.miles(8.6, spoken: true) == "9 nautical miles",
      "distances")

// ---- which part of the list, and what is over
let upcoming = flight(nil, hex: nil), ground = flight(.waiting) { $0.last?.ground = true; $0.last?.lat = O[0]; $0.last?.lon = O[1] }
let air = flight(.airborne), est = flight(.estimated), app = flight(.approach), lost = flight(.lost)
let landed = flight(.landed) { $0.landedAt = T; $0.fired = [.init(moment: .landed, at: T, certain: true)] }
let probably = flight(.probablyLanded) { $0.landedAt = T; $0.fired = [.init(moment: .landed, at: T, certain: false)] }
let over = flight(.probablyLanded) { $0.over = true; $0.landedAt = T; $0.fired = [.init(moment: .landed, at: T, certain: false, timeEstimated: true)] }
let elsewhere = flight(.airborne) { $0.elsewhere = true; $0.last?.ground = true; $0.last?.lat = O[0]; $0.last?.lon = O[1] }
var tail = flight(nil, hex: nil)
tail.target = .init(kind: .aircraft, hex: "a00002", reg: "N12345")
check([upcoming, ground, air, est, app, lost, landed, probably, over, elsewhere, tail].map(W.section) == [0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3],
      "Upcoming, In the air, Landed, Aircraft: each state in its part of the list")
check([upcoming, ground, air, est, app, lost, landed, probably, over, elsewhere].map(W.ended)
      == [false, false, false, false, false, false, true, true, true, false], "landed, probably landed and over are ended; nothing else is")

// ---- a row in each state
check(line(upcoming, .looking) == W.looking && line(upcoming, .noRoute) == W.noRoute && line(upcoming, .notFound) == W.notFound
      && line(upcoming, .notAsking) == W.notAsking && line(upcoming, .airlineOnly) == W.airlineOnly
      && line(upcoming, .allowanceUsed) == W.allowanceUsed, "a flight not found yet says why, by its status")
check(line(upcoming, .networkOff) == W.networkOff && line(upcoming, .networkOff, radar: false) == W.networkOffNoRadar,
      "the network off, with a radar and without")
check(line(upcoming, .doubtful(.several)) == W.askPick && line(air, .doubtful(.several)) == W.askPick, "a doubt asks")
check(line(ground) == "On the ground at QQA", "on the ground: at the nearest airport")
check(line(air, eta: 4_800, left: 312) == "In the air. Lands in about 1 h 20 min (about \(W.clock(now + 4_800)) your time, estimated). 312 nm to go.",
      "in the air: the time first, then the distance")
check(line(air) == "In the air.", "in the air, with nothing worked out")
let unseen = flight(.airborne) { $0.fired = [.init(moment: .tookOff, at: T - 900, timeEstimated: true)] }
let seen = flight(.airborne) { $0.fired = [.init(moment: .tookOff, at: T - 900)] }
check(line(unseen) == "In the air. Left QQA about \(W.clock(T - 900)) (estimated)." && line(seen) == "In the air.",
      "a take-off that was not seen is told as an estimate; one that was seen is not told as one")
check(line(est, eta: 600) == "Out of coverage since \(W.clock(T)). Position estimated. Lands in about 10 min (about \(W.clock(now + 600)) your time, estimated).",
      "out of coverage: since when, and the word estimated")
check(line(app, eta: 720) == "On approach, about 12 minutes (estimated)" && line(app) == "On approach (estimated)", "on approach")
check(line(lost) == "Lost it. Last heard \(W.clock(T)) your time. Still looking.", "lost")
check(line(landed) == "Landed \(W.clock(T)) your time", "landed, seen")
let late = flight(.landed) { $0.landedAt = T; $0.fired = [.init(moment: .landed, at: T, certain: true, timeEstimated: true)] }
check(line(late) == "Landed. On the ground at RDU when StratoScan was opened; it was due about \(W.clock(T)) your time (estimated).",
      "landed, the time not seen: said as an estimate")
check(line(probably) == "Probably landed about \(W.clock(T)) your time (estimated)", "probably landed")
check(line(over) == "Probably landed about \(W.clock(T)) your time (estimated; StratoScan was not open).", "over before the app was opened")
check(line(elsewhere) == "On the ground at QQA, not its destination.", "down somewhere that is not its destination")
check(line(ground, .unreachable) == "On the ground at QQA. Can't reach the network right now."
      && line(app, .unreachable, eta: 720) == "On approach, about 12 minutes (estimated). Can't reach the network right now."
      && line(lost, .unreachable) == "Lost it. Last heard \(W.clock(T)) your time. Still looking. Can't reach the network right now.",
      "'can't reach' follows a full stop, whether or not the line had one")
check(line(est, .allowanceUsed).hasSuffix("Position estimated. " + W.allowanceUsed) && line(air, .allowanceUsed) == "In the air.",
      "the allowance is added only to a line that is not newer for it")
check(W.spoken(air, status: .found, mark: mark(air, eta: 4_800, left: 312), hasRadar: true, now: now)
      == "XX 123, In the air. Lands in about 1 hour 20 minutes (about \(W.clock(now + 4_800)) your time, estimated). 312 nautical miles to go.",
      "VoiceOver reads the row as one sentence, with hours, minutes and nautical miles in words")
var noted = air
noted.note = "  placeholder note "
check(W.title(noted) == "XX 123 · placeholder note" && W.title(air) == "XX 123" && W.name(tail) == "N12345", "the row's name, and the note beside it")

// ---- the chip
check(W.chip(air, mark: mark(air, eta: 4_800)) == "Lands in about 1 h 20 min (estimated)"
      && W.chip(air, mark: mark(air, eta: nil)) == "In the air", "the chip for a flight that is heard")
check(W.chip(est, mark: mark(est, eta: 0, estimated: true)) == "Position estimated"
      && W.chip(est, mark: mark(est, eta: nil, estimated: true)) == "Position estimated"
      && W.chip(est, mark: mark(est, eta: 600, estimated: true)) == "Lands in about 10 min (estimated)",
      "an estimated flight's chip says estimated, also once its time has run out")
check(W.chip(lost, mark: mark(lost, eta: 0, estimated: true)) == "Lost, still looking"
      && W.chip(lost, mark: mark(lost, eta: 900, estimated: true)) == "Lost, still looking", "a lost flight's chip says lost")
check(W.chip(app, mark: mark(app, eta: 720)) == "On approach, about 12 min (estimated)"
      && W.chip(app, mark: mark(app, eta: 0)) == "On approach", "on approach")
check(![W.chip(est, mark: mark(est, eta: 0)), W.chip(lost, mark: mark(lost, eta: 0))].contains { $0.contains("In the air") },
      "'in the air' is never said of a place that is worked out")

// ---- banners
func banner(_ fired: Watch.Fired, over: Bool = false, nm: Double? = nil, place: Watch.Place.Kind? = nil, near: Bool = false,
            origin: String? = "QQA", destination: String? = "RDU") -> WatchTracker.Banner {
    var b = WatchTracker.Banner(id: "k", watch: UUID(), kind: .moment(fired), hex: "a00001", name: "XX 123", origin: origin, destination: destination)
    b.over = over
    b.nm = nm
    b.place = place
    b.heardNearRadar = near
    return b
}
let at = W.clock(T)
var b = banner(.init(moment: .tookOff, at: T))
check(W.bannerTitle(b) == "XX 123 took off" && W.bannerDetail(b) == "From QQA, for RDU.", "took off, seen")
b = banner(.init(moment: .tookOff, at: T, timeEstimated: true))
check(W.bannerTitle(b) == "XX 123 has taken off" && W.bannerDetail(b) == "Left QQA about \(at) your time (estimated).", "took off, not seen: an estimate")
b = banner(.init(moment: .tookOff, at: T), origin: nil)
check(W.bannerDetail(b) == "For RDU.", "took off, with only where it is going")
b = banner(.init(moment: .heard, at: T), nm: 32.2)
check(W.bannerTitle(b) == "XX 123 is picked up by your radar" && W.bannerDetail(b) == "32 nm from your radar."
      && W.bannerDetail(b, spoken: true) == "32 nautical miles from your radar.", "picked up by the radar")
b = banner(.init(moment: .near, at: T, visit: 1), nm: 8, place: .radar)
check(W.bannerTitle(b) == "XX 123 is near your radar" && W.bannerDetail(b) == "8 nm away.", "near the radar")
b = banner(.init(moment: .near, at: T, visit: 1), nm: 8, place: .me)
check(W.bannerTitle(b) == "XX 123 is near you", "near the phone")
b = banner(.init(moment: .approach, at: T, etaS: 720))
check(W.bannerTitle(b) == "XX 123 is on approach" && W.bannerDetail(b) == "About 12 minutes out (estimated).", "on approach")
b = banner(.init(moment: .approach, at: T, etaS: 720), near: true)
check(W.bannerTitle(b) == "XX 123 is on approach, picked up by your radar", "on approach by the radar")
b = banner(.init(moment: .landed, at: T, certain: true))
check(W.bannerTitle(b) == "XX 123 landed" && W.bannerDetail(b) == "At RDU, \(at) your time.", "landed, seen")
b = banner(.init(moment: .landed, at: T, certain: true, timeEstimated: true))
check(W.bannerTitle(b) == "XX 123 has landed" && W.bannerDetail(b) == "On the ground at RDU. It was due about \(at) your time (estimated).",
      "landed, the time not seen")
b = banner(.init(moment: .landed, at: T, certain: false))
check(W.bannerTitle(b) == "XX 123 probably landed" && W.bannerDetail(b) == "Near RDU, about \(at) your time (estimated).",
      "probably landed: never titled as a landing that was seen")
b = banner(.init(moment: .landed, at: T, certain: false, timeEstimated: true), over: true)
check(W.bannerTitle(b) == "XX 123 probably landed" && W.bannerDetail(b) == "About \(at) your time (estimated). StratoScan was not open.",
      "over before the app was opened")
var onMap = banner(.init(moment: .near, at: T))
onMap.kind = .onTheMap
onMap.name = "N12345"
check(W.bannerTitle(onMap) == "N12345 is on the map" && W.bannerDetail(onMap) == "", "is on the map")

// ---- the pick screen's days
let midnightAt0 = 1_768_003_200          // 00:00 UTC of a day
let days = W.daysEitherSide(of: midnightAt0 + 1_200, lon: 0)
let west = W.daysEitherSide(of: midnightAt0 + 5 * 3_600 + 600, lon: -75)
var utc = Calendar(identifier: .gregorian)
utc.timeZone = TimeZone(identifier: "UTC")!
let day = utc.component(.day, from: Date(timeIntervalSince1970: TimeInterval(midnightAt0)))
check(days.1 == day && days.0 != days.1 && west.1 == day && west.0 == days.0,
      "the days either side of the midnight nearest a time, by the longitude: \(days), \(west)")
check(W.ordinal(1) == "1st" && W.ordinal(2) == "2nd" && W.ordinal(3) == "3rd" && W.ordinal(11) == "11th" && W.ordinal(12) == "12th"
      && W.ordinal(13) == "13th" && W.ordinal(21) == "21st" && W.ordinal(30) == "30th", "a day of the month in words")
check(W.sentence("On the ground") == "On the ground." && W.sentence("In the air.") == "In the air." && W.sentence("") == "", "a line closed with a stop")

// ---- what the form saves
typealias F = WatchForm
check(F.clean(" xx-0123 ") == "XX0123", "a number as typed, cleaned")
// A number typed one character at a time is read, and its route asked
// for, once (the #150 review, F1). The field reads nothing as each
// character comes (no onChange on it, held above); the form calls settle
// on done and on leaving the field, and asks only for what settle gives.
var settledOn: String?
var read: [String] = []
func finish(_ typed: String) {
    if let text = F.settle(typed, after: settledOn) { settledOn = text; read.append(text) }
}
var typing = ""
for ch in "xx 123" { typing.append(ch) }
finish(typing)                  // done
finish(typing)                  // and the field left
finish(" XX-123 ")              // the same number, typed again
check(read == ["XX123"], "a number typed a character at a time, finished three ways, is read once: \(read)")
finish("XX 1234")
finish("XX 1234")
check(read == ["XX123", "XX1234"], "another number is read once more, and once only")
check(F.moments(wanted: [.landed, .tookOff, .heard], offered: [.tookOff, .approach, .landed]) == [.tookOff, .landed],
      "the switches saved are those wanted, of those offered, in order: never one that was not offered")
check(F.offered(hasRadar: true) == [.tookOff, .heard, .approach, .landed] && F.offered(hasRadar: false) == [.tookOff, .approach, .landed],
      "a flight's switches: the radar's only with a radar")
check(F.turned([.landed], .tookOff, on: true) == [.tookOff, .landed] && F.turned([.tookOff, .heard, .landed], .heard, on: false) == [.tookOff, .landed]
      && F.turned([.heard, .landed], .landed, on: false) == [.heard] && F.turned([.landed], .landed, on: true) == [.landed],
      "a switch turned on a flight's page changes that moment alone, in order, never twice")
check(F.note("  ") == nil && F.note(" placeholder ") == "placeholder", "a note of spaces is no note")
let made = F.new(typed: "xx 123", callsign: "XXX123", day: "2026-01-10", dateIs: .arrival,
                 from: .init(code: "QQA", pos: O), to: .init(code: "RDU", pos: D))
check(made.target == Watch.Target(kind: .flight, number: "XX123", date: "2026-01-10", callsign: "XXX123", dateIs: .arrival),
      "a new flight's target: the number as typed, the callsign, the day and which day it is")
check(made.matched?.origin == "QQA" && made.matched?.destination == "RDU" && made.matched?.originPos == O && made.matched?.destinationPos == D
      && made.matched?.hex == nil, "and the airports just chosen, with where they are: without them it could never be found")
let one = F.new(typed: "XX123", callsign: "XXX123", day: "2026-01-10", dateIs: .departure, from: .init(), to: .init(code: "RDU", pos: D))
check(one.matched?.origin == nil && one.matched?.destinationPos == D, "one end alone is saved")
check(F.new(typed: "XX123", callsign: "XXX123", day: "2026-01-10", dateIs: .departure, from: .init(), to: .init()).matched == nil,
      "no airports: no route")
let old = flight(.airborne)
let same = F.edited(old, role: .onIt, moments: [.landed], note: "placeholder", day: "2026-01-11", dateIs: .arrival,
                    wasFrom: "QQA", from: .init(code: "QQA", pos: O), wasTo: "RDU", to: .init(code: "RDU", pos: D))
check(same.role == .onIt && same.moments == [.landed] && same.note == "placeholder" && same.target.date == "2026-01-11"
      && same.target.dateIs == .arrival && same.matched == old.matched && same.target.callsign == "XXX123",
      "an edit saves the role, the switches, the note, the day and which day it is, and leaves the airports it was given back")
let moved = F.edited(old, role: .meeting, moments: [], note: nil, day: "2026-01-10", dateIs: .departure,
                     wasFrom: "QQA", from: .init(code: "QQA", pos: O), wasTo: "RDU", to: .init(code: "QQA", pos: O))
check(moved.matched?.destination == "QQA" && moved.matched?.destinationPos == O && moved.matched?.origin == "QQA" && moved.matched?.originPos == O,
      "another destination is saved with where it is, not the old place")
let cleared = F.edited(old, role: .meeting, moments: [], note: nil, day: "2026-01-10", dateIs: .departure,
                       wasFrom: "QQA", from: nil, wasTo: "RDU", to: .init(code: "RDU", pos: D))
check(cleared.matched?.origin == nil && cleared.matched?.originPos == nil && cleared.matched?.destination == "RDU", "an airport taken away is gone")
var odd = old
odd.matched?.origin = "ZZZZ"
let kept = F.edited(odd, role: .meeting, moments: [], note: nil, day: "2026-01-10", dateIs: .departure,
                    wasFrom: nil, from: nil, wasTo: "RDU", to: .init(code: "RDU", pos: D))
check(kept.matched?.origin == "ZZZZ" && kept.matched?.originPos == O, "a code the app's list does not hold is left as it was")

// ---- the airline's times (docs/flight-lookups.md) ----
// What the words say is held to the pure half's own words (FlightSearch.Words,
// held by tests/test_app_flight_search.py): here, how the rows put them together.
let NY = TimeZone(identifier: "America/New_York")!
func sched(_ status: String, dep: Int, rev: Int? = nil, arr: Int, arrRev: Int? = nil, gate: String? = "C19",
           live: Bool = true) -> Watch.Schedule {
    Watch.Schedule(fetchedAt: T, number: "XX 123", callsign: "XXX123", airline: "Example Air", status: status,
                   from: .init(code: "QQA", city: "Exampleton", tz: "America/New_York", sched: dep, revised: rev, gate: gate, live: live),
                   to: .init(code: "RDU", city: "Raleigh", tz: "America/New_York", sched: arr, revised: arrRev, live: live),
                   model: "Example 320")
}
typealias FW = FlightSearch.Words
var up = flight(nil, hex: nil)
up.schedule = sched("boarding", dep: now + 3_600, rev: now + 4_560, arr: now + 8_100)
let us = up.schedule!
let rows = W.scheduleLines(us, now: now, phone: NY)
let day1 = FW.rowDay(now + 4_560, end: us.from, now: now)
let said1 = FW.status(us, now: now).words
check(rows.count == 2 && rows[0] == ([day1].compactMap { $0 } + ["Leaves Exampleton " + FW.time(now + 4_560, end: us.from) + " local"]
          + (said1.isEmpty || said1 == "Scheduled" ? [] : [said1]) + ["Gate C19"]).joined(separator: " · ")
      && rows[1] == "Lands Raleigh " + FW.time(now + 8_100, end: us.to) + " local",
      "a flight with the airline's times: its day unless today, when it leaves its city (local), the status, the gate; then when it lands: \(rows)")
check(W.local(now, us.from, phone: NY) == FW.time(now, end: us.from) + " local"
      && W.local(now, us.from, phone: TimeZone(identifier: "Europe/London")!)
         == FW.time(now, end: us.from) + " local" + (FW.yourTime(now, end: us.from, phone: TimeZone(identifier: "Europe/London")!).map { " (" + $0 + ")" } ?? ""),
      "'your time' follows a local time only when this phone's zone is another")
check(W.line(up, status: .looking, mark: nil, hasRadar: true, now: now) == W.scheduleLines(us, now: now).joined(separator: "\n")
      && W.spoken(up, status: .looking, mark: nil, hasRadar: true, now: now) == "XX 123, " + W.scheduleLines(us, now: now).joined(separator: ". "),
      "the row of a flight not found yet shows the airline's times, and VoiceOver reads them as one sentence")
check(W.line(up, status: .networkOff, mark: nil, hasRadar: true, now: now).hasSuffix("\n" + W.networkOff)
      && W.line(up, status: .doubtful(.several), mark: nil, hasRadar: true, now: now) == W.askPick,
      "and still says why it is not found, and still asks when in doubt")
var gone = up
gone.schedule?.notFoundAt = now
check(W.line(gone, status: .looking, mark: nil, hasRadar: true, now: now) == W.notInSchedule
      && W.notInSchedule == "No longer in the airline's schedule. The number may have changed.",
      "a flight no longer in the airline's schedule says so")
var off = up
off.schedule?.status = "cancelled"
check(W.section(off) == 2 && W.ended(off) && W.line(off, status: .looking, mark: nil, hasRadar: true, now: now) == "Cancelled by the airline"
      && W.section(up) == 0 && !W.ended(up),
      "a cancelled flight says Cancelled by the airline, and moves to Landed")
var flyingOff = flight(.airborne)
flyingOff.schedule = sched("cancelled", dep: T - 3_600, arr: T + 3_600)
check(W.section(flyingOff) == 1 && !W.ended(flyingOff), "but not one an aircraft is flying")
let lead = W.chip(up, mark: nil)
check(!lead.contains("leaves") && !lead.contains("delayed") && !lead.contains(FW.time(now + 4_560, end: us.from)),
      "before take-off the chip never says the airline's time: \(lead)")
var high = flight(.airborne)
high.schedule = sched("en_route", dep: T - 3_600, arr: T + 4_800, arrRev: T + 5_400)
let hs = high.schedule!
check(W.chip(high, mark: mark(high, eta: 4_800)) == "Lands in about 1 h 20 min (estimated)"
      && W.chip(air, mark: mark(air, eta: 4_800)) == "Lands in about 1 h 20 min (estimated)",
      "in the air the chip says only the radar's estimate: never the airline's time")
check(line(high, eta: 4_800) == "In the air. Lands in about 1 h 20 min (about \(W.clock(now + 4_800)) your time, estimated). Airline's time "
          + FW.time(T + 5_400, end: hs.to) + " Raleigh time.",
      "in the air the row has the radar's estimate first, then the airline's time")
check(W.upToDate(T, next: T + 1_800, now: T + 600) == "Up to date as of \(W.clock(T)). Next check about \(W.clock(T + 1_800))."
      && W.upToDate(T, next: nil, now: T + 30) == "Checked a moment ago." && W.upToDate(T, next: T - 5, now: T + 600) == "Up to date as of \(W.clock(T)).",
      "Up to date as of, and the next check, in real times")
check(W.changeTitle("XX 123", .delayed(31)) == "XX 123 is delayed" && W.changeTitle("XX 123", .landsLate(16)) == "XX 123 is delayed"
      && W.changeTitle("XX 123", .gateChange(from: "C19", to: "C21")) == "XX 123 gate change"
      && W.changeTitle("XX 123", .cancelled) == "XX 123 is cancelled", "the banners' titles for the airline's changes")
check(W.changeDetail(.delayed(16), schedule: us) == "Now leaves \(FW.time(now + 4_560, end: us.from)) Exampleton time, 16 min late (airline's time)."
      && W.changeDetail(.landsLate(9), schedule: hs) == "Now lands \(FW.time(T + 5_400, end: hs.to)) Raleigh time, 9 min late (airline's time)."
      && W.changeDetail(.gateChange(from: "C19", to: "C21"), schedule: us) == "Now gate C21 (was C19)."
      && W.changeDetail(.cancelled, schedule: us) == "The airline lists it as cancelled. Check with the airline.",
      "and their lines, in the airport's time, called the airline's")
let sn = WatchTracker.News(id: "s", watch: UUID(), change: .delayed(16), name: "XX 123", schedule: us)
check(W.changeTitle(sn.name, sn.change) == "XX 123 is delayed" && W.changeDetail(sn.change, schedule: sn.schedule) == W.changeDetail(.delayed(16), schedule: us),
      "the airline's news in the list and on the page says its change")
check(W.shortDay("2026-01-10") == "Sat 10 Jan" && W.shortDay("2028-02-29") == "Tue 29 Feb" && W.shortDay("nope") == nil,
      "a day as the airline's times write it")
var named = up
named.target.date = "2026-01-10"
check(W.added(named) == "Example Air 123, Sat 10 Jan" && W.added(air) == "XX 123, Sat 10 Jan", "the toast names the flight and its day")
check(W.spokenTime(us.from) == FW.time(now + 4_560, end: us.from) + ", was " + FW.time(now + 3_600, end: us.from)
      && W.spokenTime(us.to) == FW.time(now + 8_100, end: us.to), "VoiceOver hears a changed time and what it was")
check(W.city(.init(code: "RDU")) == "Raleigh" && W.city(.init(code: "QQZ")) == "QQZ" && W.city(us.from) == "Exampleton",
      "an airport is named by its city")

// an aircraft's row says the later of the two times
var eyed = tail
eyed.matched = nil
func eyedLine() -> String { WatchWords.line(eyed, status: nil, mark: nil, hasRadar: true, now: 1_798_100_000) }
check(eyedLine() == "Not seen yet", "an aircraft never heard")
eyed.matched = Watch.Matched(); eyed.matched?.nearAt = 1_797_900_000
check(eyedLine().hasPrefix("Last near your radar on "), "one that was near")
eyed.heardAt = 1_797_900_000
check(eyedLine().hasPrefix("Last near your radar on "), "heard at the same moment: near says more")
eyed.heardAt = 1_798_000_000
check(eyedLine().hasPrefix("Last heard by your radar on "), "heard since, farther out or with the app closed")

// a type saved at the radar is the radar's alone to tell of
var kind = tail
kind.target = .init(kind: .type, typeCode: "A388"); kind.matched = nil; kind.moments = [.near]; kind.fromRadar = .init(unit: "u", id: UUID())
func kindLine(_ asked: Bool) -> String { WatchWords.line(kind, status: nil, mark: nil, hasRadar: true, now: 1_798_100_000, asked: asked) }
check(kindLine(true) == "Your radar alerts you when one is near." && kindLine(false) == "No alerts while alerts with the app closed are off.", "a type's row promises an alert only when the radar is asked for it")

print(failed == 0 ? "DONE" : "DONE with \(failed) failed")
exit(failed == 0 ? 0 : 1)
'''

swiftc = shutil.which("swiftc") or (subprocess.run(["xcrun", "--find", "swiftc"], capture_output=True, text=True).stdout.strip()
                                    if shutil.which("xcrun") else "")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled checks: no swiftc here (they run on the Mac that builds the app)")
else:
    MODELS = IOS / "StratoScan/Models"
    tracker_raw = (MODELS / "WatchTracker.swift").read_text()
    cut_words = block(raw, "enum WatchWords {")
    cut_form = block(raw, "enum WatchForm {")
    cut_string = block(raw, "private extension String {")
    cut_banner = block(tracker_raw, "struct Banner: Identifiable, Equatable {")
    cut_status = block(tracker_raw, "enum Status: Equatable {")
    cut_news = block(tracker_raw, "struct News: Identifiable, Equatable {")
    check(all((cut_words, cut_form, cut_string, cut_banner, cut_status, cut_news)),
          "the words, the form's sums, and the tracker's banner and status are cut from the real files")
    check(not re.search(r"\b(View|Color|Font|Binding|EnvironmentObject|tracker\.|list\.|viewModel)\b", code(cut_words + cut_form)),
          "the words and the form's sums are plain values: nothing of the screen, the list or the tracker")
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "cut.swift").write_text("import Foundation\n\n" + cut_words + "\n\n" + cut_form + "\n\n" + cut_string
                                        + "\n\nenum WatchTracker {\n" + cut_banner + "\n" + cut_news + "\n" + cut_status + "\n}\n")
        (work / "standins.swift").write_text(STANDINS)
        (work / "main.swift").write_text(MAIN)
        sources = [str(MODELS / n) for n in ("Watch.swift", "WatchRules.swift", "NotableGroups.swift", "WatchMatch.swift",
                                             "FlightSearch.swift")]
        sources += [str(IOS / "Shared/Aircraft.swift"), str(IOS / "Shared/Geo.swift")]
        sources += [str(work / n) for n in ("cut.swift", "standins.swift", "main.swift")]
        built = subprocess.run([swiftc, "-swift-version", "5", *sources, "-o", str(work / "run")], capture_output=True, text=True)
        check(built.returncode == 0, "they compile for the Mac with the record and the engine"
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
            check(seen >= 55, "%d compiled checks ran" % seen)

print("app watch screen checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
