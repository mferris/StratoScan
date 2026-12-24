#!/usr/bin/env python3
"""What the person uses StratoScan for, in the app (#242).

Two answers, flight tracking and aircraft spotting. With "Aircraft
spotting", or nothing said, the app is exactly as it was; only "Flight
tracking" changes anything, and only what is shown first.

Held here: the words, the first launch's question and what each answer or a
radar arriving under it does, what may open "My flights and aircraft" at a
launch instead of the map, which flights count, the "Add a flight" pill, a
link arriving over the list, and that the answer never goes to the relay.
Where swiftc is installed the rules themselves are compiled and run: the
answer and the welcome (Use.swift) and the flights (WatchRules.swift).

Holding iOS's location question is run in tests/test_app_no_fix.py, the
flights as they are by now in tests/test_app_watch_tracker.py, and a new
radar's setup is held by tests/test_app_setup.py.

Run: python3 tests/test_app_use.py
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
APP = IOS / "StratoScan"
fails = 0


def check(ok, what):
    global fails
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        fails += 1


def code(path):
    """The Swift without its comments."""
    return "\n".join(re.sub(r"(?<![:\"])//.*$", "", line) for line in (APP / path).read_text().splitlines())


def block(text, start):
    """From `start` to the end of its braces; empty when it isn't there."""
    i = text.find(start)
    if i < 0:
        return ""
    depth = 0
    for k in range(text.index("{", i), len(text)):
        depth += {"{": 1, "}": -1}.get(text[k], 0)
        if depth == 0:
            return text[i:k + 1]
    return text[i:]


use = code("Models/Use.swift")
content = code("Views/ContentView.swift")
view = code("Views/WatchesView.swift")
settings = code("Views/SettingsView.swift")
store = code("Pairing/PairingStore.swift")
location = code("Location/PhoneLocation.swift")

# ---- the words -----------------------------------------------------------------
for words in ('"What will you use StratoScan for?"', '"What will you use this radar for?"', '"Flight tracking"',
              '"Aircraft spotting"', '"What you use it for"', '"Sets what opens first."', '"Set for \\(title.lowercased())."'):
    check(words in use, "the app says " + words)
welcome = block(content, "private struct WelcomeView: View {")
check('"Follow a flight", "Add a flight and it\'s followed while the app is open."' in welcome
      and 'static let addFlight = "Add a flight"' in view and "Button(action: addFlight)" in welcome,
      "the flight welcome says what it does, and adds one")
question = block(welcome, "private var question: some View {")
check("Text(Use.question)" in question and "ForEach(Use.allCases" in question and "answer(u)" in question
      and 'Button("Skip") { answer(nil) }' in question, "the question has the two answers and a way past")

# ---- where it is kept ----------------------------------------------------------
check('static let key = "stratoscan.use"' in use and use.startswith("import Foundation") and "import SwiftUI" not in use,
      "kept under one key, by rules that need only Foundation")
named = {str(p.relative_to(IOS)) for p in IOS.rglob("*.swift") if re.search(r"\bUse\.(key|current)\b|\"stratoscan\.use\"", p.read_text())}
check(named == {"StratoScan/Models/Use.swift", "StratoScan/Views/ContentView.swift", "StratoScan/Views/SettingsView.swift",
                "StratoScan/Setup/RadarSetup.swift"}, "read only by the main screen, Settings and a radar's setup: %s" % sorted(named))
for path in ("Pairing/RelayClient.swift", "Pairing/PushManager.swift", "Location/ApproachReporter.swift",
             "Location/WatchListReporter.swift", "Location/WatchListReporter+App.swift", "Models/WatchAlertList.swift",
             "Networking/FlightLookupClient.swift", "Networking/RouteLookupClient.swift", "../Shared/NetworkFeed.swift",
             "Watch/WatchSync.swift"):
    src = code(path)
    check(not re.search(r"\bUse\b|storedUse|\"uses?\"", src), "nothing of it in %s" % path)
check('"use"' in code("Setup/RadarSetup.swift") and "RelayClient" in store and '"use"' not in store,
      "only a radar's own claim carries it")

# ---- the first launch ----------------------------------------------------------
gate = content.split("if !welcomed {")[1].split("viewModel.start()")[0]
check("if !viewModel.hasRadar && !viewModel.isDemo && location.undecided && location.allowed {" in gate
      and "} else { welcomed = true }" in gate and content.count("showWelcome = true") == 1,
      "the question is behind the welcome's own gate: a phone in use, or once welcomed, is never asked")
check("welcome = Welcome(use: use)" in gate, "one answered before the app was closed is not asked again")
answer = block(content, "private func answerWelcome(")
check("if let answer { storedUse = answer.rawValue }" in answer and content.count("storedUse = ") == 2,
      "Skip writes nothing")
everyone = welcome.split("case .everyone:")[1].split("case .flights:")[0]
check('"The aircraft flying around you"' in everyone and "choices" in everyone and "addFlight" not in everyone,
      "Skip and Aircraft spotting see the welcome there was")
flights = welcome.split("case .flights:")[1].split("}\n                }")[0]
check(flights.index("addFlight") < flights.index("choices"), "the flight welcome adds a flight first, then the same choices")
choices = block(welcome, "private var choices: some View {")
order = ["See live aircraft around you", "iOS will ask to use your location.", "Look around without my location",
         "Live aircraft too.", "Try the demo", "Recorded traffic near Raleigh-Durham.", "I have a StratoScan radar"]
at = [choices.find(w) for w in order]
check(all(i >= 0 for i in at) and at == sorted(at), "the four choices and their explanations are there, in their order")

add = content.split("addFlight: {")[1].split("\n                            },")[0]
check(add.index("location.hold()") < add.index("finishWelcome()") < add.index("viewModel.lookAround()") < add.index("addFlight = true"),
      "Add a flight holds the location question, opens the map, then the list")
check("allowed" not in add and "location.start" not in add and "allowed" not in block(location, "func hold()"),
      "it records no refusal and asks iOS nothing")

# ---- the location question, held -----------------------------------------------
live = block(content, "private var liveScreen: some View {")
check(live.count("location.startByItself()") == 3, "the three times the app starts it by itself go through the helper")
rest = [l.strip() for l in live.splitlines() if "location.start()" in l]
check(len(rest) == 2 and all("centreOnMe" in l or "location.allowed" in l for l in rest),
      "what is left there follows the arrow or the switch: %s" % rest)
check("if !onHold { start() }" in block(location, "func startByItself()") and "letGo()" in block(location, "func start()")
      and "held && undecided" in location, "held only until iOS has been asked; anything done on purpose lets it go")

# ---- a radar under the welcome -------------------------------------------------
came = block(content, "private func radarCame()")
check("guard showWelcome else { return }" in came and "if case .setUp(let asked?) = pairing.arrival, use == nil" in came,
      "a radar's answer becomes the phone's only while the welcome is up: a phone in use stays as it was")
check(".onChange(of: pairing.radars.count) { was, now in if now > was { radarCame() } }" in live, "a radar taken away ends nothing")
check("arrival = .paired" in block(store, "func pair(_ link: Link") and "arrival = .setUp(asked)" in block(store, "func adopt(")
      and block(store, "func pair(_ link: Link").index("arrival = .paired") < block(store, "func pair(_ link: Link").index("radars.append(")
      and block(store, "func adopt(").index("arrival = .setUp(asked)") < block(store, "func adopt(").index("radars.append("),
      "the store says how it came before it is there")
check(store.count("arrival = ") == 2 and "location.start" not in block(content, "private func finishWelcomeWithRadar()"),
      "a pairing refused or a setup canceled touches nothing, and iOS isn't asked past the explanation")
check("if !welcome.explained { location.hold() }" in came and came.index("location.hold()") < came.index("welcome.came("),
      "nor later: held from when the radar comes under the question, answered after it or not")

# ---- what a launch opens on ----------------------------------------------------
opening = block(content, "private var listOpening: ListOpening {")
for name, what in (("following: viewModel.followHex != nil", "a follow taken up again"), ("welcome: showWelcome", "the welcome"),
                   ("demo: viewModel.isDemo", "the demo"), ("wall: inWallMode", "wall mode"),
                   ("PushManager.shared.openHex != nil || PushManager.shared.openWatch != nil", "an alert's tap"),
                   ("link: linksWaiting.contains(true)", "a link"), ("setup: setup.active", "a setup"),
                   ("sheet: anySheet", "another screen"), ("selected: viewModel.selectedHex != nil", "a selected aircraft"),
                   ("applicationState == .background", "a launch nobody sees")):
    check(name in opening, "the main screen tells it of " + what)
sheets = block(content, "private var anySheet: Bool {")
shown = set(re.findall(r"\$(show\w+)", block(content, "private var sheets: some View {") + block(content, "private var dialogs: some View {")))
shown |= set(re.findall(r"\.sheet\(isPresented: \$(show\w+)", content))
check(shown - {"showWatches"} == set(re.findall(r"\bshow\w+", sheets)) and "!watchesGone" in sheets and "detailsUp" in sheets,
      "every screen the app can put up counts: %s" % sorted(shown))
host = block(view, "struct WatchesHost: ViewModifier {")
once = block(host, "private func openForToday()")
check("guard !Self.decided else { return }" in once and once.index("Self.decided = true") < once.index("asyncAfter")
      and "private static var decided = false" in host and host.count("openForToday()") == 2 and "scenePhase" not in host,
      "decided once a launch, whichever way: coming back never opens it")
check("static let openAfterS = 0.6" in host and "if mayOpen(), tracker.opensList() { showing = true }" in once,
      "a moment after the tracker has the list, with nothing in the way and a flight to show")
check(host.index("tracker.attach(") < host.index("openForToday()"), "after the watches are read")

# ---- adding, from outside the list ---------------------------------------------
sheet = block(view, "private struct WatchesSheet: View {")
take = block(sheet, "private func takeAdd()")
check("tracker.addAsked = true" in host and "showing = true" in host.split("tracker.addAsked = true")[1][:60]
      and "tracker.addAsked = false" in take and "openAdd()" in take and "!list.readOnly" in take,
      "the list opens on adding one, by its own Add a flight, once")
check("onDismiss: { up = false; tracker.addAsked = false }" in host, "and never when next opened")

# ---- the pill ------------------------------------------------------------------
wants = block(content, "private var wantsAddPill: Bool {")
check(all(s in wants for s in ("use == .flights", "!addPillDismissed", "!viewModel.isDemo", "!inWallMode", "!WatchRules.hasFlightAhead("))
      and "hasRadar" not in wants, "the pill: for flights, radar or not, with none to come; never in the demo or wall mode")
check('@AppStorage("stratoscan.addPillDismissed")' in content and "close: { addPillDismissed = true }" in content
      and "close: { inviteDismissed = true }" in content, "each pill has its own cross")
check("if wantsAddPill { addPill.keepsTagsOut() } else if wantsInvite { invitePill.keepsTagsOut() }" in content,
      "it stands where the invitation does, which shows as before without it")
check("overDetails { addFlight = true }" in block(content, "private var addPill: some View {"), "it isn't dead under the details")

# ---- links over the list -------------------------------------------------------
waiting = block(content, "private var linksWaiting: [Bool] {")
for what in ("pairing.pendingLink", "setup.pendingLink", "setup.unprotectedLink", "pairing.message"):
    check(what + " != nil" in waiting, "the list closes for " + what)
    check(re.search(r"get: \{ %s != nil(?: && !showSettings)? && watchesGone \}" % re.escape(what), content) is not None,
          "which waits until it has gone")
check("contains(where: { !$0 && $1 }) { closeWatches() }" in content and "showWatches = false" in block(content, "private func closeWatches()")
      and "private var watchesGone: Bool { !showWatches && !watchesUp }" in content and ".onAppear { up = true }" in host,
      "closed when one comes, not while one is put away")

# ---- Settings ------------------------------------------------------------------
row = block(settings, "private struct UseSection: View {")
check("Picker(Use.settingsTitle" in row and "Text(Use.settingsFoot)" in row and 'Text("Not set")' in row
      and "ForEach(Use.allCases" in row and settings.count("UseSection()") == 1, "changed in Settings, where nothing said shows as that")

# ---- the project and the privacy page ------------------------------------------
project = (IOS / "StratoScan.xcodeproj/project.pbxproj").read_text()
check(project.count("/* Use.swift */") == 3 and project.count("/* Use.swift in Sources */") == 2, "the file is in the app")
privacy = " ".join((ROOT / "docs/privacy.md").read_text().split())
check("**What you use it for** (flight tracking or aircraft spotting) is kept on the phone and in its backups. It never goes to "
      "the StratoScan service. If you set up a radar from the phone, that radar gets the answer and keeps it." in privacy,
      "the privacy page says where it is kept, and who is told")

# ---- compiled ------------------------------------------------------------------
MAIN = r'''
func check(_ ok: Bool, _ what: String) { print((ok ? "ok   " : "FAIL ") + what) }

// ---- the answer ----
check(Use.read(nil) == nil && Use.read("") == nil && Use.read("something") == nil && Use.read("Flights") == nil,
      "nothing said, and an id not known, read as not said")
check(Use.read("flights") == .flights && Use.read("aircraft") == .aircraft && Use.allCases.map(\.rawValue) == ["flights", "aircraft"],
      "the two ids")
check(Use.allCases.map(\.title) == ["Flight tracking", "Aircraft spotting"]
      && Use.allCases.map(\.setLine) == ["Set for flight tracking.", "Set for aircraft spotting."], "and their words")

// ---- a new radar ----
let both = ["flights", "aircraft"]
check(Use.asks(offered: both, mine: nil), "a radar that takes it is asked about, on a phone that has not said")
check(!Use.asks(offered: nil, mine: nil) && !Use.asks(offered: [], mine: nil) && !Use.asks(offered: ["other"], mine: nil),
      "one that doesn't is not")
check(Use.allCases.allSatisfy { !Use.asks(offered: both, mine: $0) && Use.sent(offered: both, mine: $0) == $0 },
      "a phone that has said is not asked, and its answer goes")
check(Use.sent(offered: nil, mine: .flights) == nil && Use.sent(offered: ["aircraft"], mine: .flights) == nil && Use.sent(offered: both, mine: nil) == nil,
      "never to a radar that doesn't take it, nor when there is none")

// ---- the welcome ----
func after(_ use: Use?, _ steps: (inout Welcome) -> Bool...) -> (over: Bool, page: Welcome.Page) {
    var w = Welcome(use: use)
    for s in steps.dropLast() where s(&w) { return (true, w.page) }
    let over = steps.last.map { $0(&w) } ?? false
    return (over, w.page)
}
check(Welcome().page == .question && Welcome(use: .flights).page == .flights && Welcome(use: .aircraft).page == .everyone,
      "it begins with the question, or past it when that was answered")
check(!Welcome().explained && Welcome(use: .flights).explained && Welcome(use: .aircraft).explained, "location is explained on every page but the question")
check(after(nil, { $0.answer(.flights) }) == (false, .flights), "Flight tracking: the flight welcome")
check(after(nil, { $0.answer(.aircraft) }) == (false, .everyone) && after(nil, { $0.answer(nil) }) == (false, .everyone),
      "Aircraft spotting and Skip: the same welcome, the one there was")
for asked in [Use?.none, .flights, .aircraft] {
    check(after(nil, { $0.came(.setUp(asked)) }).over && after(nil, { $0.answer(.flights) }, { $0.came(.setUp(asked)) }).over,
          "a radar set up ends it, on the question or past it (\(asked?.rawValue ?? "not said"))")
}
check(after(nil, { $0.came(.paired) }) == (false, .question), "a radar paired under the question leaves it up")
for a in [Use?.none, .flights, .aircraft] {
    check(after(nil, { $0.came(.paired) }, { $0.answer(a) }) == (true, .question),
          "then any answer ends it, with no welcome after (\(a?.rawValue ?? "Skip"))")
}
for a in [Use?.none, .flights, .aircraft] {
    check(after(nil, { $0.answer(a) }, { $0.came(.paired) }).over, "a radar paired after the answer ends it (\(a?.rawValue ?? "Skip"))")
}

// ---- a launch ----
check(ListOpening(use: .flights).allowed, "with nothing in the way a launch may open the list")
let ways: [(String, (inout ListOpening) -> Void)] = [
    ("nothing said", { $0.use = nil }), ("Aircraft spotting", { $0.use = .aircraft }),
    ("a follow taken up again", { $0.following = true }), ("the welcome", { $0.welcome = true }), ("the demo", { $0.demo = true }),
    ("wall mode", { $0.wall = true }), ("an alert tapped", { $0.tapped = true }), ("a link", { $0.link = true }),
    ("a setup", { $0.setup = true }), ("another screen", { $0.sheet = true }), ("a selected aircraft", { $0.selected = true }),
    ("a launch nobody sees", { $0.background = true })]
for (what, change) in ways {
    var o = ListOpening(use: .flights)
    change(&o)
    check(!o.allowed, "the map, with " + what)
}
check(ways.count == Mirror(reflecting: ListOpening()).children.count + 1, "every condition was tried")

// ---- the flights ----
let now = WatchRules.dayStart("2026-01-10")! + 12 * 3600       // noon GMT, a Saturday
let day = 86_400
func flight(_ date: String?, _ state: Watch.State? = nil, sched: (Int?, Int?)? = nil, status: String = "scheduled", created: Int? = nil,
            _ more: (inout Watch) -> Void = { _ in }) -> Watch {
    var w = Watch(id: UUID(), created: created ?? now - 3600, target: .init(kind: .flight, number: "XX123", date: date, callsign: "XXX123"), role: .meeting,
                  place: .init(kind: .me), moments: [], showOnRadar: false, secret: Data(count: 32), note: nil, matched: nil)
    if let state { w.matched = .init(hex: "a00001", state: state, lastSeenAt: now - 60) }
    if let sched {
        w.schedule = .init(fetchedAt: now - 60, status: status, from: .init(code: "QQA", sched: sched.0), to: .init(code: "RDU", sched: sched.1))
    }
    more(&w)
    return w
}
func opens(_ w: Watch, offset: Int = 0) -> Bool { WatchRules.opensList(watches: [w], now: now, offset: offset) }
func ahead(_ w: Watch) -> Bool { WatchRules.hasFlightAhead(watches: [w], now: now) }
func both(_ w: Watch, _ o: Bool, _ a: Bool, _ what: String, offset: Int = 0) {
    check(opens(w, offset: offset) == o && ahead(w) == a, "\(what): \(o ? "the list" : "the map"), \(a ? "no pill" : "the pill")")
}
check(!WatchRules.opensList(watches: [], now: now, offset: 0) && !WatchRules.hasFlightAhead(watches: [], now: now), "no flights: the map, and the pill")
both(flight("2026-01-10"), true, true, "dated today")
both(flight("2026-01-11"), true, true, "dated tomorrow")
both(flight("2026-01-12"), false, true, "dated the day after")
both(flight("2026-02-10"), false, true, "dated next month")
both(flight("2026-01-09"), false, true, "dated yesterday, not seen")
both(flight("2026-01-08"), false, true, "dated the day before that, still under Upcoming")
both(flight("2026-01-06"), false, false, "gone from the list")
both(flight(nil), true, true, "with no date")
both(flight("2026-02-30"), true, true, "with a date that is no day")
both(flight("2026-01-12"), true, true, "the day after, where it is already tomorrow", offset: 13 * 3600)
both(flight("2026-01-11"), false, true, "tomorrow, where it is still yesterday", offset: -13 * 3600)
both(flight("2026-01-10", sched: (now + day, now + day + 7200)), true, true, "leaving in a day exactly")
both(flight("2026-01-11", sched: (now + day + 1, now + day + 7200)), false, true, "leaving a second later, though dated tomorrow")
both(flight("2026-01-10", sched: (now - 3600, now + 3600)), true, true, "in the air by the airline alone")
both(flight("2026-01-10", sched: (now - 7200, now - 300)), true, true, "due in five minutes ago by the time last kept: it may be late")
both(flight("2026-01-10", sched: (now - 7200, now - 6 * 3600 + 1)), true, true, "due in just under six hours ago")
both(flight("2026-01-10", sched: (now - 9 * 3600, now - 6 * 3600)), false, true, "due in six hours ago, and nothing said it is over")
both(flight("2026-01-10", .waiting, sched: (now - 7200, now - 300)), true, true, "at its gate past its arrival time")
both(flight("2026-01-10", .lost, sched: (now - 7200, now - 300)), true, true, "lost, and due in just now")
both(flight("2026-01-10", .landed, sched: (now - 7200, now - 300)), false, false, "landed, by what was heard")
both(flight("2026-01-09", sched: (now - day, nil)), false, true, "left a day ago, with no time of arrival")
both(flight("2026-01-10", sched: (now - 3600, nil)), true, true, "left, with no time of arrival")
both(flight("2026-01-11", sched: (nil, nil)), true, true, "a schedule with no times goes by the date")
both(flight("2026-01-10", sched: (now + 3600, now + 7200), status: "cancelled"), false, false, "cancelled")
both(flight("2026-01-10", sched: (now - 7200, now - 600), status: "arrived"), false, false, "arrived")
both(flight("2026-01-10", .airborne, sched: (now + 3600, now + 7200), status: "cancelled"), true, true, "cancelled, and an aircraft is flying it")
for s in [Watch.State.airborne, .estimated, .approach] { both(flight("2026-01-08", s), true, true, "\(s.rawValue), whatever its date") }
for s in [Watch.State.landed, .probablyLanded] { both(flight("2026-01-10", s), false, false, "\(s.rawValue), though dated today") }
both(flight("2026-01-10", .waiting), true, true, "at its gate today")
both(flight("2026-02-10", .waiting), false, true, "at a gate a month early")
both(flight("2026-01-09", .lost), false, true, "lost since yesterday")
both(flight("2026-01-10", .airborne) { $0.matched?.over = true }, false, false, "over")
both(flight("2026-01-10", .airborne) { $0.matched?.elsewhere = true }, false, false, "down somewhere else")
both(flight("2026-01-05", created: now - 6 * day), false, false, "past its keeping")
let tail = Watch(id: UUID(), created: now, target: .init(kind: .aircraft, hex: "a00002", reg: "N12345"), role: nil, place: .init(kind: .radar),
                 moments: [.near], showOnRadar: false, secret: Data(count: 32), note: nil, matched: .init(hex: "a00002", state: .airborne))
both(tail, false, false, "an aircraft, which is no flight")
check(WatchRules.opensList(watches: [flight("2026-02-10"), flight("2026-01-10")], now: now, offset: 0), "one flight today among others is enough")
print("DONE")
'''

swiftc = shutil.which("swiftc")
if not swiftc or platform.system() != "Darwin":
    print("skip the compiled rules: no Swift compiler here")
else:
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)
        (work / "main.swift").write_text("import Foundation\n" + MAIN)
        sources = [str(APP / "Models" / n) for n in ("Use.swift", "Watch.swift", "WatchRules.swift", "NotableGroups.swift")]
        sources += [str(IOS / "Shared/Aircraft.swift"), str(work / "main.swift")]
        built = subprocess.run([swiftc, "-swift-version", "5", *sources, "-o", str(work / "run")], capture_output=True, text=True)
        check(built.returncode == 0, "the rules compile" + ("" if built.returncode == 0 else ": " + built.stderr[-3000:]))
        if built.returncode == 0:
            ran = subprocess.run([str(work / "run")], capture_output=True, text=True)
            lines = ran.stdout.splitlines()
            check(bool(lines) and lines[-1] == "DONE", "and run to the end" + ("" if lines and lines[-1] == "DONE" else ": " + ran.stderr[-1000:]))
            for l in lines[:-1]:
                check(l.startswith("ok   "), l[5:])

print("app use checks passed" if not fails else "%d FAILED" % fails)
sys.exit(1 if fails else 0)
